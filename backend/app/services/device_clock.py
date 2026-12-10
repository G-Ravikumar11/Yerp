"""Device-locked clock-in.

Everyone who is paid clocks in from one phone the Master has approved, and every punch carries that phone's own unlock
(fingerprint, face, or the phone's PIN, pattern or passcode):

* Android: the app makes a key inside the phone's secure hardware and sends the server its public half. A punch is the
  server's one-time code, with the position the server saved for it, signed by that key.
* iPhone: the website makes a passkey (WebAuthn). A punch is that passkey's answer to the server's one-time code.

Nothing here trusts the phone for where it is: the position that counts is the one saved when the code was asked for.
Everything that is turned away is written down with its reason (the same list Job Lock keeps), so HR can read it.
"""
import base64
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException

from app import models
from app.constants.common import PAYROLL_EXCLUDED_STATUSES
from app.core.notifications import notify_employee, tell_approvers
from app.core.permissions import is_no_access

STAMP = "%Y-%m-%d %H:%M:%S"
CODE_SECONDS = 120            # a clock-in code is good for two minutes, and once
REGISTER_SECONDS = 300        # a passkey registration is good for five
SKEW_SECONDS = 120            # how far a signature's own time may be from the server's clock

PENDING, APPROVED, REJECTED, REVOKED = "PENDING", "APPROVED", "REJECTED", "REVOKED"
ANDROID, PASSKEY = "android_key", "passkey"

# EVERY CLOCK IS SIGNED (owner, 2026-12-10). A staff clock-in or clock-out counts only when the person's own approved phone
# signed it: the Y ERP app's key on Android, Face ID (a passkey) on an iPhone. There is no switch to turn it off: a browser
# can call itself an iPhone, but it cannot sign without the phone the Master approved. People who clock in anywhere, and the
# Master's own clock, never come here. UNSIGNED_ALLOWED is for the test suite's older tests alone (conftest.py); nothing
# in the application sets it.
UNSIGNED_ALLOWED = False


def signed_required() -> bool:
    return not UNSIGNED_ALLOWED


# A website passkey must be an iPhone's own (iCloud Keychain). Its maker's number (AAGUID) comes with it; Apple's are below,
# and an older iPhone sends all zeros. Windows Hello, Google's or Samsung's password managers, 1Password and the rest send
# their own, and are turned away - so a computer cannot be set up as an "iPhone".
APPLE_AAGUIDS = frozenset({
    "fbfc3007-154e-4ecc-8c0b-6e020557d7bd",     # iCloud Keychain
    "dd4ec289-e01d-41c9-bb89-70fa845d4bf2",     # iCloud Keychain (managed)
    "00000000-0000-0000-0000-000000000000",     # older iPhones, which do not say
    "",
})
NOT_AN_IPHONE = "This passkey was not made by an iPhone. Clock-in on the website is set up with Face ID on an iPhone only; on Android, use the Y ERP app."


def apple_passkey(aaguid) -> bool:
    return str(aaguid or "").strip().lower() in APPLE_AAGUIDS
KIND_LABEL = {ANDROID: "Android app", PASSKEY: "iPhone (website)"}


# ---- the address a passkey belongs to -----------------------------------------------------------------------------------
# A passkey is tied to the exact address it was made on, so there is only one: https://yalavartiinfra.com.

def rp_id() -> str:
    return os.getenv("WEBAUTHN_RP_ID", "yalavartiinfra.com")


def rp_name() -> str:
    return "Y ERP"


def origin() -> str:
    return os.getenv("WEBAUTHN_ORIGIN", "https://" + rp_id())


# ---- small helpers ------------------------------------------------------------------------------------------------------

def now() -> datetime:
    return datetime.now()


def stamp(at: Optional[datetime] = None) -> str:
    return (at or now()).strftime(STAMP)


def b64d(text) -> bytes:
    """Base64, standard or URL-safe, with or without the padding: what the three kinds of phone send."""
    raw = str(text or "").strip()
    if not raw:
        return b""
    raw = raw.replace("-", "+").replace("_", "/")
    raw += "=" * (-len(raw) % 4)
    return base64.b64decode(raw)


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def new_nonce() -> str:
    return b64url(secrets.token_bytes(32))


def person(emp) -> str:
    return ("%s %s" % (emp.first_name or "", emp.last_name or "")).strip() or (emp.email or "")


def refuse(db, client_id, emp, why, challenge=None, ip="", device=""):
    """Turned away, and written down: the reason goes in the list HR reads (Job Lock's refusals)."""
    from app.services.employee_portal import job_lock_refuse
    lat = getattr(challenge, "lat", 0.0) or 0.0
    lng = getattr(challenge, "lng", 0.0) or 0.0
    accuracy = getattr(challenge, "accuracy", 0.0) or 0.0
    job_lock_refuse(db, client_id, emp, why, lat, lng, accuracy, ip=ip, device=device)


# ---- the Android key ----------------------------------------------------------------------------------------------------

def parse_android_key(text):
    """The phone's public key (an EC P-256 key, base64 of its X.509 form, as Android hands it over)."""
    try:
        key = serialization.load_der_public_key(b64d(text))
    except Exception:
        raise HTTPException(400, "That is not a public key this server can read.")
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise HTTPException(400, "The phone's key must be an EC P-256 key.")
    return key


def key_text(key) -> str:
    return b64(key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


def clock_text(purpose, client_id, employee_id, device_id, nonce, lat, lng, signed_at) -> str:
    """The exact text the phone signs. Latitude and longitude are the ones the server saved with the code."""
    return "yerp-clock|%s|%s|%s|%s|%s|%.6f|%.6f|%s" % (purpose, client_id, employee_id, device_id, nonce, float(lat or 0.0), float(lng or 0.0), signed_at)


def seconds_from_now(text) -> float:
    """How far the time a phone signed with is from the server's own clock."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("no time")
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    at = datetime.fromisoformat(raw)
    if at.tzinfo is not None:
        return abs((at - datetime.now(timezone.utc)).total_seconds())
    return abs((at - now()).total_seconds())


# ---- devices ------------------------------------------------------------------------------------------------------------

def approved_device(db, client_id, employee_id):
    return db.query(models.DBEmployeeDevice).filter(
        models.DBEmployeeDevice.client_id == client_id, models.DBEmployeeDevice.employee_id == employee_id,
        models.DBEmployeeDevice.status == APPROVED).order_by(models.DBEmployeeDevice.id.desc()).first()


def device_view(d) -> dict:
    return {
        "id": d.id, "employee_id": d.employee_id, "kind": d.kind, "kind_label": KIND_LABEL.get(d.kind, d.kind), "status": d.status,
        "model": d.model or "", "os_version": d.os_version or "", "app_version": d.app_version or "", "browser": d.browser or "",
        "device_id": d.device_id or "", "public_key": d.public_key if d.kind == ANDROID else "",
        "requested_at": d.requested_at or "", "approved_by_name": d.approved_by_name or "", "approved_at": d.approved_at or "",
        "revoked_at": d.revoked_at or "", "revoke_reason": d.revoke_reason or "", "last_used_at": d.last_used_at or "",
        "note": d.request_note or "",
    }


def my_status(db, client_id, employee_id) -> dict:
    """What the phone is told about itself: the approved phone if there is one, else the latest request."""
    row = approved_device(db, client_id, employee_id) or db.query(models.DBEmployeeDevice).filter(
        models.DBEmployeeDevice.client_id == client_id, models.DBEmployeeDevice.employee_id == employee_id
    ).order_by(models.DBEmployeeDevice.id.desc()).first()
    # Every clock is signed: without an approved phone the screens show no clock buttons, only how to get one.
    signed_only = signed_required()
    if row is None:
        return {"status": "none", "signed_only": signed_only}
    out = device_view(row)
    out["revoke_reason"] = row.revoke_reason or ""
    out["signed_only"] = signed_only
    return out


def clean_note(body) -> str:
    """What the person wrote about why their phone is changing: one line of plain words, kept short."""
    return " ".join(str((body or {}).get("note") or "").split())[:300]


def _tell_master(db, client_id, emp, d):
    why = (" Reason: %s" % d.request_note) if d.request_note else ""
    tell_approvers(db, client_id, "Phone registration: %s" % person(emp),
                   "%s asks to clock in from this %s (%s). Approve it or turn it down.%s" % (person(emp), KIND_LABEL.get(d.kind, d.kind).lower(), d.model or "phone", why),
                   link="/next/approvals")


def _supersede_waiting(db, emp_id, keep_id=None):
    """A newer request replaces one still waiting: the Master has one thing to decide for a person, not three."""
    for old in db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == emp_id, models.DBEmployeeDevice.status == PENDING).all():
        if old.id != keep_id:
            old.status, old.revoked_at, old.revoke_reason = REJECTED, stamp(), "Replaced by a newer request."


def clean_hardware(body) -> str:
    """The phone's own id as the app sends it (a hash in hex); anything else is dropped."""
    return "".join(c for c in str((body or {}).get("hardware_id") or "").strip().lower() if c in "0123456789abcdef")[:64]


def register_android(db, client_id, emp, body) -> dict:
    body = body or {}
    device_id = str(body.get("device_id") or "").strip()[:64]
    if not device_id:
        raise HTTPException(400, "The app did not say which phone this is.")
    key = key_text(parse_android_key(body.get("public_key")))
    hardware_id = clean_hardware(body)
    details = {"model": str(body.get("model") or "")[:80], "os_version": str(body.get("os_version") or "")[:40],
               "app_version": str(body.get("app_version") or "")[:40]}
    mine = db.query(models.DBEmployeeDevice).filter(
        models.DBEmployeeDevice.client_id == client_id, models.DBEmployeeDevice.employee_id == emp.id,
        models.DBEmployeeDevice.kind == ANDROID, models.DBEmployeeDevice.device_id == device_id).order_by(models.DBEmployeeDevice.id.desc()).all()
    same = next((d for d in mine if d.status in (APPROVED, PENDING) and d.public_key == key), None)
    if same is not None:
        for k, v in details.items():
            setattr(same, k, v or getattr(same, k))
        # Sent again with a reason (a second tap, or a better word for the Master): the latest one is kept.
        if clean_note(body):
            same.request_note = clean_note(body)
        if hardware_id and not same.hardware_id:
            same.hardware_id = hardware_id
        db.commit()
        return device_view(same)
    # The same phone with a new key (the app was reinstalled, or a fingerprint was added): the old key is dead, and the
    # phone is waiting for approval again.
    for d in mine:
        if d.status == APPROVED:
            d.status, d.revoked_at, d.revoke_reason = REVOKED, stamp(), "The phone made a new key (the app was reinstalled or a fingerprint was added)."
    row = models.DBEmployeeDevice(client_id=client_id, employee_id=emp.id, kind=ANDROID, device_id=device_id, public_key=key, status=PENDING, request_note=clean_note(body), hardware_id=hardware_id, **details)
    db.add(row)
    db.flush()
    # The app was uninstalled and put on again on the very phone the Master approved: Android made a new key and a new install id,
    # but the phone's own id is the same. Nothing changed that the Master decided about, so the approval carries over and nobody
    # is asked. (A key killed by a new fingerprint keeps its install id, so it took the branch above and is still asked.)
    if hardware_id and not mine:
        before = next((d for d in db.query(models.DBEmployeeDevice).filter(
            models.DBEmployeeDevice.client_id == client_id, models.DBEmployeeDevice.employee_id == emp.id, models.DBEmployeeDevice.kind == ANDROID,
            models.DBEmployeeDevice.status == APPROVED, models.DBEmployeeDevice.hardware_id == hardware_id,
            models.DBEmployeeDevice.id != row.id).order_by(models.DBEmployeeDevice.id.desc()).all()), None)
        if before is not None:
            before.status, before.revoked_at, before.revoke_reason = REVOKED, stamp(), "The app was put on again on the same phone; the new key took over."
            row.status, row.approved_by_name, row.approved_at = APPROVED, before.approved_by_name or "Approved before", before.approved_at or stamp()
            row.request_note = ""
            _supersede_waiting(db, emp.id, keep_id=row.id)
            db.commit()
            return device_view(row)
    _supersede_waiting(db, emp.id, keep_id=row.id)
    _tell_master(db, client_id, emp, row)
    db.commit()
    return device_view(row)


def handle_for(db, emp) -> bytes:
    """The passkey's user handle: random, made once, and nothing to do with the email or the employee number."""
    if not (emp.webauthn_user_handle or "").strip():
        emp.webauthn_user_handle = b64url(secrets.token_bytes(32))
        db.flush()
    return b64d(emp.webauthn_user_handle)


def _save_code(db, client_id, emp, purpose, seconds, device=None, lat=0.0, lng=0.0, accuracy=0.0, mock=False) -> models.DBClockChallenge:
    at = now()
    # A code is dead within minutes. A day later this person's old ones are cleared, so the table does not grow for ever.
    db.query(models.DBClockChallenge).filter(
        models.DBClockChallenge.client_id == client_id, models.DBClockChallenge.employee_id == emp.id,
        models.DBClockChallenge.expires_at < stamp(now() - timedelta(days=1))).delete(synchronize_session=False)
    row = models.DBClockChallenge(
        nonce=new_nonce(), client_id=client_id, employee_id=emp.id, device_record_id=device.id if device else None, purpose=purpose,
        lat=lat, lng=lng, accuracy=accuracy, mock_location=bool(mock), created_at=stamp(at), expires_at=stamp(at + timedelta(seconds=seconds)))
    db.add(row)
    db.flush()
    return row


def passkey_registration_options(db, client_id, emp) -> dict:
    import webauthn
    from webauthn.helpers import base64url_to_bytes
    from webauthn.helpers.structs import (AttestationConveyancePreference, AuthenticatorAttachment, AuthenticatorSelectionCriteria,
                                          PublicKeyCredentialDescriptor, ResidentKeyRequirement, UserVerificationRequirement)
    # An iPhone told to skip a passkey it already holds refuses to make one at all, so only a passkey still in play is
    # listed: one that was turned down or taken off must not stop that iPhone asking again.
    have = db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == emp.id, models.DBEmployeeDevice.kind == PASSKEY,
                                                   models.DBEmployeeDevice.status.in_((APPROVED, PENDING)),
                                                   models.DBEmployeeDevice.credential_id.isnot(None)).all()
    code = _save_code(db, client_id, emp, "register", REGISTER_SECONDS)
    options = webauthn.generate_registration_options(
        rp_id=rp_id(), rp_name=rp_name(), user_id=handle_for(db, emp), user_name=emp.email or person(emp), user_display_name=person(emp),
        challenge=b64d(code.nonce), attestation=AttestationConveyancePreference.NONE,
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM, resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED),
        exclude_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(d.credential_id)) for d in have])
    db.commit()
    return json.loads(webauthn.options_to_json(options))


def _verify_reason(error: Exception) -> str:
    text = str(error).lower()
    if "verification required" in text or "not verified" in text:
        return "Your phone's unlock (fingerprint, face or passcode) was not confirmed."
    if "origin" in text:
        return "This is not the website the passkey was made for."
    if "rp id" in text or "rpid" in text:
        return "This is not the website the passkey was made for."
    if "challenge" in text:
        return "That code does not match this clock-in. Try again."
    if "sign count" in text or "counter" in text:
        return "This passkey's counter went backwards, which means it was copied. It was not accepted."
    return "The passkey could not be checked."


def register_passkey(db, client_id, emp, body) -> dict:
    import webauthn
    from webauthn.helpers import bytes_to_base64url
    body = body or {}
    credential = body.get("credential") if isinstance(body.get("credential"), dict) else (body if body.get("id") else None)
    if not credential:
        raise HTTPException(400, "No passkey came with that.")
    code = db.query(models.DBClockChallenge).filter(
        models.DBClockChallenge.client_id == client_id, models.DBClockChallenge.employee_id == emp.id, models.DBClockChallenge.purpose == "register",
        models.DBClockChallenge.used_at == "").order_by(models.DBClockChallenge.id.desc()).first()
    if code is None or code.expires_at < stamp():
        raise HTTPException(400, "That registration took too long. Start again.")
    if not claim(db, code):
        db.commit()
        raise HTTPException(400, "That registration was already used. Start again.")
    try:
        done = webauthn.verify_registration_response(
            credential=credential, expected_challenge=b64d(code.nonce), expected_rp_id=rp_id(), expected_origin=origin(), require_user_verification=True)
    except Exception as error:
        db.commit()
        raise HTTPException(400, _verify_reason(error))
    if not apple_passkey(done.aaguid):
        db.commit()
        raise HTTPException(403, NOT_AN_IPHONE)
    credential_id = bytes_to_base64url(done.credential_id)
    if db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.credential_id == credential_id).first():
        db.commit()
        raise HTTPException(409, "This passkey is already registered.")
    row = models.DBEmployeeDevice(
        client_id=client_id, employee_id=emp.id, kind=PASSKEY, credential_id=credential_id, public_key=b64(done.credential_public_key),
        sign_count=done.sign_count or 0, aaguid=str(done.aaguid or ""), backup_state=str(getattr(done, "credential_backed_up", "") or ""),
        model=str(body.get("model") or "")[:80], browser=str(body.get("browser") or "")[:80], status=PENDING, request_note=clean_note(body))
    db.add(row)
    db.flush()
    _supersede_waiting(db, emp.id, keep_id=row.id)
    _tell_master(db, client_id, emp, row)
    db.commit()
    return device_view(row)


# ---- the one-time code --------------------------------------------------------------------------------------------------

def _number(value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number == number and abs(number) != float("inf") else 0.0


def issue_challenge(db, client_id, emp, body, ip="", device_info="") -> dict:
    body = body or {}
    purpose = str(body.get("purpose") or "").strip().lower()
    if purpose not in ("in", "out"):
        raise HTTPException(400, "Clocking in or out?")
    dev = approved_device(db, client_id, emp.id)
    if dev is None:
        refuse(db, client_id, emp, "No approved phone: register this phone and ask the Master to approve it before you clock in.", ip=ip, device=device_info)
    lat, lng, accuracy = _number(body.get("lat")), _number(body.get("lng")), _number(body.get("accuracy"))
    code = _save_code(db, client_id, emp, purpose, CODE_SECONDS, device=dev, lat=lat, lng=lng, accuracy=accuracy, mock=body.get("mock_location") is True)
    db.commit()
    if dev.kind == ANDROID:
        # What the phone puts in the text it signs, exactly as the server will rebuild it (position as saved, to six places).
        return {"kind": ANDROID, "nonce": code.nonce, "expires_at": code.expires_at, "client_id": client_id, "employee_id": emp.id,
                "device_id": dev.device_id or "", "lat": "%.6f" % float(code.lat or 0.0), "lng": "%.6f" % float(code.lng or 0.0)}
    import webauthn
    from webauthn.helpers import base64url_to_bytes
    from webauthn.helpers.structs import PublicKeyCredentialDescriptor, UserVerificationRequirement
    options = webauthn.generate_authentication_options(
        rp_id=rp_id(), challenge=b64d(code.nonce), allow_credentials=[PublicKeyCredentialDescriptor(id=base64url_to_bytes(dev.credential_id))],
        user_verification=UserVerificationRequirement.REQUIRED)
    return {"kind": PASSKEY, "nonce": code.nonce, "expires_at": code.expires_at, "options": json.loads(webauthn.options_to_json(options))}


def claim(db, code) -> bool:
    """Mark a one-time code used, only if nobody has before. True for the one caller that got it."""
    won = db.query(models.DBClockChallenge).filter(models.DBClockChallenge.id == code.id, models.DBClockChallenge.used_at == "").update(
        {"used_at": stamp()}, synchronize_session=False)
    db.flush()
    return won == 1


class Signed:
    """A punch that passed: where the server saved the phone to be, and what came with it."""

    def __init__(self, challenge, device, selfie=b""):
        self.lat, self.lng, self.accuracy, self.mock = challenge.lat or 0.0, challenge.lng or 0.0, challenge.accuracy or 0.0, bool(challenge.mock_location)
        self.device = device
        self.challenge = challenge
        # Android says which phone it is; an iPhone has no install id, so its passkey stands for it.
        self.device_id = device.device_id if device.kind == ANDROID else ""
        self.selfie = selfie


def gate(db, client_id, emp, purpose, body, settings, ip="", device_info="", selfie=b"") -> Optional[Signed]:
    """Is this punch signed by the person's approved phone? A Signed when it is signed and right; else it is refused, and
    written down. (None, for an unsigned punch, only in the older tests: see UNSIGNED_ALLOWED.)"""
    body = body or {}
    nonce = str(body.get("nonce") or "").strip()
    if not nonce:
        if signed_required():
            refuse(db, client_id, emp, "Clocking in now needs your approved phone's own unlock: use the Y ERP app on Android, or the website on your registered iPhone. A password alone is not enough.", ip=ip, device=device_info)
        return None
    dev = approved_device(db, client_id, emp.id)
    if dev is None:
        refuse(db, client_id, emp, "No approved phone: ask the Master to approve this phone before you clock in.", ip=ip, device=device_info)
    if dev.kind == PASSKEY and not apple_passkey(dev.aaguid):
        # Approved before only an iPhone's passkey was taken: it no longer counts, and the person sets up their iPhone again.
        refuse(db, client_id, emp, NOT_AN_IPHONE, ip=ip, device=device_info)
    code = db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == nonce).first()
    if code is None:
        refuse(db, client_id, emp, "That code is not valid. Ask for a new one and try again.", ip=ip, device=device_info)
    if code.client_id != client_id or code.employee_id != emp.id:
        refuse(db, client_id, emp, "That code was not made for you.", ip=ip, device=device_info)
    if code.purpose != purpose:
        refuse(db, client_id, emp, "That code was made for clocking %s, not %s." % ("in" if code.purpose == "in" else "out", "in" if purpose == "in" else "out"), code, ip, device_info)
    if code.used_at:
        refuse(db, client_id, emp, "That code has been used already. Ask for a new one.", code, ip, device_info)
    if code.expires_at < stamp():
        refuse(db, client_id, emp, "That code has run out (it lasts two minutes). Ask for a new one.", code, ip, device_info)
    if code.device_record_id != dev.id:
        refuse(db, client_id, emp, "That code was made for a phone that is no longer the approved one.", code, ip, device_info)

    if dev.kind == ANDROID:
        device_id = str(body.get("device_id") or "").strip()[:64]
        if not device_id or device_id != (dev.device_id or ""):
            refuse(db, client_id, emp, "This is not the phone that was approved for you.", code, ip, device_info)
        signed_at = str(body.get("signed_at") or "")
        try:
            far = seconds_from_now(signed_at)
        except (ValueError, TypeError):
            refuse(db, client_id, emp, "The phone did not say when it signed. Check its date and time.", code, ip, device_info)
        if far > SKEW_SECONDS:
            refuse(db, client_id, emp, "The time on your phone is more than two minutes out from the server's. Set it to automatic.", code, ip, device_info)
        try:
            signature = b64d(body.get("signature"))
            key = serialization.load_der_public_key(b64d(dev.public_key))
            text = clock_text(purpose, client_id, emp.id, device_id, nonce, code.lat, code.lng, signed_at)
            key.verify(signature, text.encode(), ec.ECDSA(hashes.SHA256()))
        except (InvalidSignature, ValueError, TypeError):
            refuse(db, client_id, emp, "The phone's unlock could not be checked: the signature is wrong.", code, ip, device_info)
    else:
        import webauthn
        response = body.get("webauthn_response")
        if not isinstance(response, dict) or not response.get("response"):
            refuse(db, client_id, emp, "No passkey answer came with the clock-in.", code, ip, device_info)
        if str(response.get("id") or "") != (dev.credential_id or ""):
            refuse(db, client_id, emp, "This is not the passkey that was approved for you.", code, ip, device_info)
        try:
            done = webauthn.verify_authentication_response(
                credential=response, expected_challenge=b64d(nonce), expected_rp_id=rp_id(), expected_origin=origin(),
                credential_public_key=b64d(dev.public_key), credential_current_sign_count=dev.sign_count or 0, require_user_verification=True)
        except Exception as error:
            refuse(db, client_id, emp, _verify_reason(error), code, ip, device_info)
        dev.sign_count = done.new_sign_count or 0
    # Used up in one step, so two punches racing with the same code cannot both win: the database lets exactly one UPDATE
    # find it unused, and the other is told it has been used.
    if not claim(db, code):
        refuse(db, client_id, emp, "That code has been used already. Ask for a new one.", code, ip, device_info)
    dev.last_used_at = stamp()
    # A phone approved before the app told the server its own id learns it here, from a punch only that phone's key could sign, so
    # putting the app on again later is recognised too.
    if dev.kind == ANDROID and not dev.hardware_id and clean_hardware(body):
        dev.hardware_id = clean_hardware(body)
    db.flush()
    return Signed(code, dev, selfie)


# ---- the Master's side --------------------------------------------------------------------------------------------------

def device_or_404(db, client_id, device_id):
    d = db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.id == device_id, models.DBEmployeeDevice.client_id == client_id).first()
    if d is None:
        raise HTTPException(404, "Phone not found")
    return d


def listing(db, client_id, status="", employee_id=0):
    q = db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.client_id == client_id)
    if status:
        q = q.filter(models.DBEmployeeDevice.status == status.upper())
    if employee_id:
        q = q.filter(models.DBEmployeeDevice.employee_id == employee_id)
    rows = q.order_by(models.DBEmployeeDevice.id.desc()).limit(500).all()
    names = {e.id: person(e) for e in db.query(models.DBEmployee).filter(models.DBEmployee.id.in_({d.employee_id for d in rows} or {0})).all()}
    return [dict(device_view(d), employee=names.get(d.employee_id, "")) for d in rows]


def approve(db, client_id, d, actor) -> str:
    if d.status != PENDING:
        raise HTTPException(409, "Only a phone that is waiting for approval can be approved.")
    for other in db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == d.employee_id, models.DBEmployeeDevice.status == APPROVED,
                                                         models.DBEmployeeDevice.id != d.id).all():
        other.status, other.revoked_at, other.revoke_reason = REVOKED, stamp(), "Replaced by a newly approved phone."
    d.status, d.approved_by_name, d.approved_at = APPROVED, actor, stamp()
    notify_employee(db, client_id, d.employee_id, "Your phone is approved", "You can clock in from this phone now.", link="/next/")
    return "Approved. %s can clock in from this phone now." % person_of(db, d)


def reject(db, client_id, d, reason, actor) -> str:
    if d.status != PENDING:
        raise HTTPException(409, "Only a phone that is waiting for approval can be turned down.")
    d.status, d.revoked_at, d.revoke_reason = REJECTED, stamp(), reason
    notify_employee(db, client_id, d.employee_id, "Your phone was not approved", reason[:300], link="/next/")
    return "Turned down. %s has been told." % person_of(db, d)


def revoke(db, client_id, d, reason, actor) -> str:
    if d.status != APPROVED:
        raise HTTPException(409, "Only an approved phone can be revoked.")
    d.status, d.revoked_at, d.revoke_reason = REVOKED, stamp(), reason
    notify_employee(db, client_id, d.employee_id, "Your phone was taken off clock-in", reason[:300], link="/next/")
    return "Revoked. %s cannot clock in from that phone any more." % person_of(db, d)


def person_of(db, d) -> str:
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == d.employee_id).first()
    return person(emp) if emp else "They"


def revoke_on_leaving(db, emp) -> int:
    """Somebody who has left clocks in from no phone. Called with the store assignments, when their status says they have left."""
    rows = db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == emp.id,
                                                    models.DBEmployeeDevice.status.in_((APPROVED, PENDING))).all()
    for d in rows:
        d.status, d.revoked_at, d.revoke_reason = REVOKED, stamp(), "They have left."
    return len(rows)


def without_phone(db, client_id) -> list:
    """Paid people who have no approved phone yet: the list the Master must see empty before signed punches can be required."""
    people = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id, models.DBEmployee.status.notin_(PAYROLL_EXCLUDED_STATUSES)).all()
    have = {r[0] for r in db.query(models.DBEmployeeDevice.employee_id).filter(
        models.DBEmployeeDevice.client_id == client_id, models.DBEmployeeDevice.status == APPROVED).all()}
    return [e for e in people if e.id not in have and not is_no_access(e)]


def inbox_rows(db, client_id, row_builder):
    """The phones waiting for the Master, as rows for the approvals inbox."""
    out = []
    for d in listing(db, client_id, PENDING):
        out.append(row_builder(
            "device", "Phone registration", d["id"], d["employee"], 0, party=d["employee"], raised_by=d["employee"], since=d["requested_at"],
            what="%s: %s" % (d["kind_label"], d["model"] or "phone") + (" (%s)" % d["os_version"] if d["os_version"] else "") + ((" - Reason: %s" % d["note"]) if d["note"] else ""),
            reject_label="Turn down", note_to_approve=False, mine=True, waiting_on="the Master", doc_id=d["employee_id"]))
    return out
