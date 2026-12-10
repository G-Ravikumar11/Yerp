"""Device-locked clock-in: everyone paid clocks in from one phone the Master approved, and every punch carries that phone's unlock.

Nothing in the checks is mocked. The Android phone is a real EC P-256 key signing the exact text the server expects; the
iPhone is a software authenticator that builds real WebAuthn registration and assertion responses (what Safari hands over
after Face ID), so the server's own verification runs on them.
"""
import base64
import hashlib
import json
import struct
import uuid
from datetime import datetime, timedelta

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

import main
from app import db as database, models
from app.services import device_clock as dc
from conftest import make_employee
from test_job_lock import HOME, PASSWORD, SITE, project, staff_on

SELFIE = base64.b64encode(b"\xff\xd8\xff\xe0" + b"selfie" * 20).decode()


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---- an Android phone: a key that signs ---------------------------------------------------------------------------------

class AndroidPhone:
    def __init__(self, device_id=None):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.device_id = device_id or uuid.uuid4().hex[:16]
        self.public = base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()

    def register(self, browser):
        return browser.post("/api/employee/device/register", json={
            "device_id": self.device_id, "public_key": self.public, "model": "Pixel 8", "os_version": "14", "app_version": "1.0"})

    def signed(self, browser, purpose, at=SITE, signed_at=None, text_for=None, sign_with=None, **over):
        """Ask for a code, sign it as the phone would, and return the body of the punch."""
        code = browser.post("/api/employee/attendance/challenge", json={"purpose": purpose, "lat": at[0], "lng": at[1], "accuracy": 20}).json()
        return self.sign_code(browser, purpose, code["nonce"], at, signed_at, text_for, sign_with, **over)

    def sign_code(self, browser, purpose, nonce, at=SITE, signed_at=None, text_for=None, sign_with=None, **over):
        me = browser.get("/api/employee/device").json()
        signed_at = signed_at or datetime.now().astimezone().isoformat()
        client_id, emp_id = self._ids(browser)
        text = text_for or dc.clock_text(purpose, client_id, emp_id, self.device_id, nonce, at[0], at[1], signed_at)
        sig = (sign_with or self.key).sign(text.encode(), ec.ECDSA(hashes.SHA256()))
        body = {"nonce": nonce, "device_id": self.device_id, "signed_at": signed_at, "signature": base64.b64encode(sig).decode(),
                "device_info": "test", **over}
        assert me is not None
        return body

    @staticmethod
    def _ids(browser):
        with database.SessionLocal() as db:
            row = db.query(models.DBEmployeeDevice).order_by(models.DBEmployeeDevice.id.desc()).first()
            # The employee behind this browser: the session says, the server's own tables confirm.
            who = browser.get("/api/employee/auth/me").json()
            emp = db.query(models.DBEmployee).filter(models.DBEmployee.email == who.get("email")).first()
            assert row is not None and emp is not None
            return emp.client_id, emp.id


# ---- an iPhone: a passkey -----------------------------------------------------------------------------------------------

class IPhone:
    def __init__(self, origin="https://yalavartiinfra.com", rp="yalavartiinfra.com", uv=True, aaguid=b"\x00" * 16):
        self.aaguid = aaguid
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cred_id = uuid.uuid4().bytes + uuid.uuid4().bytes
        self.origin, self.rp, self.uv, self.count = origin, rp, uv, 0

    def _flags(self, attested):
        return 0x01 | (0x04 if self.uv else 0) | (0x40 if attested else 0)

    def register(self, browser, options=None):
        options = options or browser.post("/api/employee/device/passkey/options").json()
        numbers = self.key.public_key().public_numbers()
        cose = cbor2.dumps({1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")})
        auth = (hashlib.sha256(self.rp.encode()).digest() + bytes([self._flags(True)]) + struct.pack(">I", 0) + self.aaguid
                + struct.pack(">H", len(self.cred_id)) + self.cred_id + cose)
        data = json.dumps({"type": "webauthn.create", "challenge": options["challenge"], "origin": self.origin, "crossOrigin": False}).encode()
        return browser.post("/api/employee/device/passkey/verify", json={"credential": {
            "id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key", "clientExtensionResults": {},
            "response": {"clientDataJSON": b64u(data), "attestationObject": b64u(cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth}))}},
            "model": "iPhone", "browser": "Safari"})

    def assertion(self, nonce, origin=None):
        self.count += 1
        auth = hashlib.sha256(self.rp.encode()).digest() + bytes([self._flags(False)]) + struct.pack(">I", self.count)
        data = json.dumps({"type": "webauthn.get", "challenge": nonce, "origin": origin or self.origin, "crossOrigin": False}).encode()
        sig = self.key.sign(auth + hashlib.sha256(data).digest(), ec.ECDSA(hashes.SHA256()))
        return {"id": b64u(self.cred_id), "rawId": b64u(self.cred_id), "type": "public-key", "clientExtensionResults": {},
                "response": {"authenticatorData": b64u(auth), "clientDataJSON": b64u(data), "signature": b64u(sig), "userHandle": ""}}

    def punch(self, browser, purpose, at=SITE, selfie=SELFIE, **kw):
        code = browser.post("/api/employee/attendance/challenge", json={"purpose": purpose, "lat": at[0], "lng": at[1], "accuracy": 20}).json()
        body = {"nonce": code["nonce"], "webauthn_response": self.assertion(code["nonce"], **kw), "device_info": "test"}
        if selfie:
            body["selfie"] = selfie
        return body


# ---- the setting: a site, somebody on it, a browser each ----------------------------------------------------------------

def url(purpose):
    return "/api/employee/attendance/clock-%s" % purpose


def device_of(emp_id, status=None):
    with database.SessionLocal() as db:
        q = db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == emp_id)
        if status:
            q = q.filter(models.DBEmployeeDevice.status == status)
        return [(d.id, d.status, d.kind) for d in q.order_by(models.DBEmployeeDevice.id).all()]


def approve(tenant, emp_id):
    pending = [d for d in device_of(emp_id, "PENDING")]
    assert pending, "nothing waiting for approval"
    res = tenant.post("/api/devices/%d/approve" % pending[-1][0])
    assert res.status_code == 200, res.text
    return pending[-1][0]


def refusals(tenant):
    return [r["reason"] for r in tenant.get("/api/attendance/job-lock").json()["refused"]]


@pytest.fixture
def staff(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    return staff_on(tenant, portal, [site])


@pytest.fixture
def android(tenant, portal, staff):
    phone = AndroidPhone()
    assert phone.register(portal).status_code == 200
    approve(tenant, staff["id"])
    return phone


@pytest.fixture
def iphone(tenant, portal, staff):
    phone = IPhone()
    res = phone.register(portal)
    assert res.status_code == 200, res.text
    approve(tenant, staff["id"])
    return phone


def second_person(tenant, site=None):
    other = make_employee(tenant, permission_role="staff", password=PASSWORD, emergency_contact="Asha", emergency_phone="9999999999")
    tenant.put("/api/employees/%d" % other["id"], json={"status": "active"})
    c = TestClient(main.app)
    c.__enter__()
    assert c.post("/api/employee/auth/login", json={"email": other["email"], "password": PASSWORD}).status_code == 200
    return other, c


@pytest.fixture
def colleague(tenant):
    main.rate_limiter._hits.clear()
    email = "mate-%s@example.com" % uuid.uuid4().hex[:8]
    assert tenant.post("/api/team/invite", json={"email": email, "role": "admin", "name": "Colleague", "password": "Colleague123"}).status_code == 200
    with TestClient(main.app) as c:
        assert c.post("/api/client/login", json={"email": email, "password": "Colleague123"}).status_code == 200
        yield c


# ---- Android ------------------------------------------------------------------------------------------------------------

def test_no_phone_no_challenge(portal, staff, tenant):
    res = portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]})
    assert res.status_code == 403 and "No approved phone" in res.json()["detail"]
    assert any("No approved phone" in r for r in refusals(tenant))


def test_a_phone_waiting_for_approval_cannot_clock_in(portal, staff, tenant):
    phone = AndroidPhone()
    got = phone.register(portal).json()
    assert got["status"] == "PENDING"
    assert portal.get("/api/employee/device").json()["status"] == "PENDING"
    assert portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).status_code == 403


def test_a_phone_the_master_turned_down_cannot_clock_in(portal, staff, tenant):
    phone = AndroidPhone()
    phone.register(portal)
    (dev_id, _, _), = device_of(staff["id"])
    assert tenant.post("/api/devices/%d/reject" % dev_id, json={}).status_code == 400      # a reason is needed
    assert tenant.post("/api/devices/%d/reject" % dev_id, json={"reason": "Not your own phone"}).status_code == 200
    me = portal.get("/api/employee/device").json()
    assert me["status"] == "REJECTED" and me["revoke_reason"] == "Not your own phone"
    assert portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).status_code == 403


def test_a_signed_clock_in_and_out_go_through(portal, staff, android):
    body = android.signed(portal, "in", selfie=SELFIE)
    res = portal.post(url("in"), json=body)
    assert res.status_code == 200, res.text
    assert res.json()["check_type"] == "site"
    out = portal.post(url("out"), json=android.signed(portal, "out"))
    assert out.status_code == 200, out.text


def test_the_saved_position_wins_over_the_one_in_the_body(tenant, portal, staff, android):
    # The phone was at home when it asked for the code. Sending the site's coordinates with the punch changes nothing.
    body = android.signed(portal, "in", at=HOME, latitude=SITE[0], longitude=SITE[1])
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "km from" in res.json()["detail"]


def test_a_signature_over_another_position_is_refused(tenant, portal, staff, android):
    # Asked at home, but signed as if at the site: the text the server rebuilds has the saved (home) position.
    code = portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": HOME[0], "lng": HOME[1], "accuracy": 20}).json()
    body = android.sign_code(portal, "in", code["nonce"], at=SITE)
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "signature is wrong" in res.json()["detail"]


def test_a_bad_signature_is_refused_and_written_down(tenant, portal, staff, android):
    stranger = ec.generate_private_key(ec.SECP256R1())
    res = portal.post(url("in"), json=android.signed(portal, "in", sign_with=stranger))
    assert res.status_code == 403 and "signature is wrong" in res.json()["detail"]
    assert any("signature is wrong" in r for r in refusals(tenant))


def test_a_code_works_once(portal, staff, android):
    body = android.signed(portal, "in")
    assert portal.post(url("in"), json=body).status_code == 200
    portal.post(url("out"), json=android.signed(portal, "out"))
    again = portal.post(url("in"), json=body)
    assert again.status_code in (400, 403)
    # Reused after a clock-in is turned away for the day; reused code alone is the refusal.
    other = android.signed(portal, "in")
    with database.SessionLocal() as db:
        db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == other["nonce"]).update({"used_at": dc.stamp()})
        db.commit()
    res = portal.post(url("in"), json=other)
    assert res.status_code in (400, 403)


def test_a_used_code_is_refused_with_its_reason(tenant, portal, staff, android):
    body = android.signed(portal, "in")
    with database.SessionLocal() as db:
        db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == body["nonce"]).update({"used_at": dc.stamp()})
        db.commit()
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "used already" in res.json()["detail"]


def test_an_expired_code_is_refused(portal, staff, android):
    body = android.signed(portal, "in")
    old = dc.stamp(datetime.now() - timedelta(minutes=5))
    with database.SessionLocal() as db:
        db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == body["nonce"]).update({"expires_at": old})
        db.commit()
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "run out" in res.json()["detail"]


def test_a_code_made_for_clocking_out_does_not_clock_in(portal, staff, android):
    code = portal.post("/api/employee/attendance/challenge", json={"purpose": "out", "lat": SITE[0], "lng": SITE[1]}).json()
    body = android.sign_code(portal, "in", code["nonce"])
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "made for clocking out" in res.json()["detail"]


def test_a_code_that_never_existed_is_refused(portal, staff, android):
    body = android.sign_code(portal, "in", "not-a-real-code")
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "not valid" in res.json()["detail"]


def test_somebody_elses_code_is_refused(tenant, portal, staff, android):
    other, theirs = second_person(tenant)
    try:
        mine = android.signed(portal, "in")
        res = theirs.post(url("in"), json=mine)
        assert res.status_code == 403
        assert "No approved phone" in res.json()["detail"] or "not made for you" in res.json()["detail"]
    finally:
        theirs.__exit__(None, None, None)


def test_somebody_elses_phone_and_key_are_refused(tenant, portal, staff, android):
    # The other person has an approved phone of their own, and tries to use the first person's code and key.
    other, theirs = second_person(tenant)
    try:
        phone2 = AndroidPhone()
        assert phone2.register(theirs).status_code == 200
        approve(tenant, other["id"])
        mine = android.signed(portal, "in")
        res = theirs.post(url("in"), json=mine)
        assert res.status_code == 403 and "not made for you" in res.json()["detail"]
        # With their own code but my phone's id and key.
        code = theirs.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).json()
        forged = {"nonce": code["nonce"], "device_id": android.device_id, "signed_at": datetime.now().astimezone().isoformat(), "signature": "AAAA"}
        res = theirs.post(url("in"), json=forged)
        assert res.status_code == 403 and "not the phone" in res.json()["detail"]
    finally:
        theirs.__exit__(None, None, None)


def test_a_signed_time_too_far_out_is_refused(portal, staff, android):
    late = (datetime.now().astimezone() - timedelta(minutes=10)).isoformat()
    res = portal.post(url("in"), json=android.signed(portal, "in", signed_at=late))
    assert res.status_code == 403 and "more than two minutes" in res.json()["detail"]


def test_a_missing_signing_time_is_refused(portal, staff, android):
    body = android.signed(portal, "in")
    body["signed_at"] = ""
    assert portal.post(url("in"), json=body).status_code == 403


def test_the_wrong_phone_id_is_refused(portal, staff, android):
    body = android.signed(portal, "in")
    body["device_id"] = "another-phone"
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "not the phone" in res.json()["detail"]


def test_a_revoked_phone_cannot_clock_in(tenant, portal, staff, android):
    body = android.signed(portal, "in")
    (dev_id, _, _), = device_of(staff["id"], "APPROVED")
    assert tenant.post("/api/devices/%d/revoke" % dev_id, json={}).status_code == 400
    assert tenant.post("/api/devices/%d/revoke" % dev_id, json={"reason": "Lost phone"}).status_code == 200
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "No approved phone" in res.json()["detail"]
    assert portal.get("/api/employee/device").json()["status"] == "REVOKED"


def test_clock_out_has_the_same_checks(tenant, portal, staff, android):
    assert portal.post(url("in"), json=android.signed(portal, "in")).status_code == 200
    stranger = ec.generate_private_key(ec.SECP256R1())
    res = portal.post(url("out"), json=android.signed(portal, "out", sign_with=stranger))
    assert res.status_code == 403 and "signature is wrong" in res.json()["detail"]
    # A clock-out with no code at all is refused only once signed punches are required (below); with the code it works.
    assert portal.post(url("out"), json=android.signed(portal, "out")).status_code == 200


def test_a_clock_out_code_does_not_serve_a_second_clock_out(portal, staff, android):
    portal.post(url("in"), json=android.signed(portal, "in"))
    body = android.signed(portal, "out")
    assert portal.post(url("out"), json=body).status_code == 200
    assert portal.post(url("out"), json=body).status_code in (400, 403)


# ---- registering a phone ------------------------------------------------------------------------------------------------

def test_registering_the_same_key_twice_is_one_request(portal, staff):
    phone = AndroidPhone()
    a, b = phone.register(portal).json(), phone.register(portal).json()
    assert a["id"] == b["id"]
    assert len(device_of(staff["id"])) == 1


def test_a_key_that_is_not_p256_is_refused(portal, staff):
    other = ec.generate_private_key(ec.SECP384R1())
    pub = base64.b64encode(other.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    assert portal.post("/api/employee/device/register", json={"device_id": "x", "public_key": pub}).status_code == 400
    assert portal.post("/api/employee/device/register", json={"device_id": "x", "public_key": "nonsense"}).status_code == 400


def test_a_new_request_replaces_one_still_waiting(portal, staff):
    AndroidPhone().register(portal)
    AndroidPhone().register(portal)
    rows = device_of(staff["id"])
    assert [r[1] for r in rows] == ["REJECTED", "PENDING"]


def test_approving_a_second_phone_revokes_the_first(tenant, portal, staff, android):
    new = AndroidPhone()
    assert new.register(portal).status_code == 200
    approve(tenant, staff["id"])
    rows = device_of(staff["id"])
    assert [r[1] for r in rows] == ["REVOKED", "APPROVED"]
    # The old phone's key is dead; the new one works.
    assert portal.post(url("in"), json=android.signed(portal, "in")).status_code == 403
    assert portal.post(url("in"), json=new.signed(portal, "in")).status_code == 200


def test_the_phone_gets_a_bell_when_approved(tenant, portal, staff):
    AndroidPhone().register(portal)
    approve(tenant, staff["id"])
    with database.SessionLocal() as db:
        titles = [n.title for n in db.query(models.DBNotification).filter(models.DBNotification.employee_id == staff["id"]).all()]
    assert "Your phone is approved" in titles


def test_a_request_shows_in_the_masters_inbox(tenant, portal, staff):
    AndroidPhone().register(portal)
    items = [i for i in tenant.get("/api/approvals/inbox").json()["items"] if i["kind"] == "device"]
    assert len(items) == 1 and items[0]["kind_label"] == "Phone registration"
    assert items[0]["doc_id"] == staff["id"]  # "Open" goes to the person, not back to the inbox
    (dev_id, _, _), = device_of(staff["id"])
    res = tenant.post("/api/approvals/decide", json={"kind": "device", "id": dev_id, "decision": "approve", "note": ""})
    assert res.status_code == 200, res.text
    assert device_of(staff["id"])[0][1] == "APPROVED"


def test_the_master_sees_phones_with_the_people(tenant, portal, staff, android):
    rows = tenant.get("/api/devices").json()["devices"]
    assert len(rows) == 1 and rows[0]["status"] == "APPROVED" and rows[0]["employee"]
    assert tenant.get("/api/devices?status=pending").json()["devices"] == []


def test_a_deactivated_employees_phone_is_revoked(tenant, portal, staff, android):
    assert tenant.put("/api/employees/%d" % staff["id"], json={"status": "terminated"}).status_code == 200
    assert device_of(staff["id"])[0][1] == "REVOKED"


def test_a_deleted_employees_phone_goes_with_them(tenant, portal, staff, android):
    emp_id = staff["id"]
    res = tenant.delete("/api/employees/%d" % emp_id)
    assert res.status_code == 200, res.text
    assert device_of(emp_id) == []


def test_a_password_reset_does_not_change_the_phone(tenant, portal, staff, android):
    tenant.put("/api/employees/%d" % staff["id"], json={"password": "Another1234"})
    assert device_of(staff["id"])[0][1] == "APPROVED"


def test_a_phone_of_another_company_is_not_visible(tenant, portal, staff, android, second_tenant):
    assert second_tenant.get("/api/devices").json()["devices"] == []
    (dev_id, _, _), = device_of(staff["id"])
    assert second_tenant.post("/api/devices/%d/revoke" % dev_id, json={"reason": "x"}).status_code == 404


# ---- a colleague is not the Master --------------------------------------------------------------------------------------

def test_a_colleague_cannot_decide_about_phones(tenant, portal, staff, colleague):
    AndroidPhone().register(portal)
    (dev_id, _, _), = device_of(staff["id"])
    assert colleague.post("/api/devices/%d/approve" % dev_id).status_code == 403
    assert colleague.post("/api/devices/%d/reject" % dev_id, json={"reason": "no"}).status_code == 403
    assert colleague.get("/api/devices").status_code == 403
    assert colleague.get("/api/attendance/signed-clock").status_code == 403
    assert device_of(staff["id"])[0][1] == "PENDING"
    approve(tenant, staff["id"])
    assert colleague.post("/api/devices/%d/revoke" % dev_id, json={"reason": "no"}).status_code == 403
    assert device_of(staff["id"])[0][1] == "APPROVED"


def test_a_colleague_cannot_approve_through_the_inbox(tenant, portal, staff, colleague):
    AndroidPhone().register(portal)
    (dev_id, _, _), = device_of(staff["id"])
    res = colleague.post("/api/approvals/decide", json={"kind": "device", "id": dev_id, "decision": "approve", "note": ""})
    assert res.status_code in (400, 403)
    assert device_of(staff["id"])[0][1] == "PENDING"


# ---- every clock is signed ---------------------------------------------------------------------------------------------

def test_an_unsigned_clock_in_is_always_refused(tenant, portal, staff, android, signed_only):
    res = portal.post(url("in"), json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20, "device_info": "test"})
    assert res.status_code == 403 and "phone's own unlock" in res.json()["detail"]
    assert any("phone's own unlock" in r for r in refusals(tenant))
    assert portal.post(url("in"), json=android.signed(portal, "in")).status_code == 200
    assert portal.post(url("out"), json={"latitude": SITE[0], "longitude": SITE[1]}).status_code == 403


def test_without_an_approved_phone_nobody_clocks_in(tenant, portal, staff, signed_only):
    res = portal.post(url("in"), json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20, "device_info": "test"})
    assert res.status_code == 403


def test_there_is_no_switch_to_turn_signing_off(tenant, portal, staff, signed_only):
    view = tenant.get("/api/attendance/signed-clock").json()
    assert view["on"] is True and view["without_phone"] == 1
    assert tenant.put("/api/attendance/signed-clock", json={"on": False}).status_code in (404, 405)
    assert tenant.get("/api/attendance/settings").json()["signed_clock_only"] is True
    AndroidPhone().register(portal)
    approve(tenant, staff["id"])
    assert tenant.get("/api/attendance/signed-clock").json()["without_phone"] == 0


def test_approving_is_written_to_the_audit_log(tenant, portal, staff):
    AndroidPhone().register(portal)
    approve(tenant, staff["id"])
    with database.SessionLocal() as db:
        assert "phone_approved" in [a.action for a in db.query(models.DBAuditLog).all()]


# ---- iPhone -------------------------------------------------------------------------------------------------------------

def test_an_iphone_registers_a_passkey_and_waits(tenant, portal, staff):
    phone = IPhone()
    res = phone.register(portal)
    assert res.status_code == 200, res.text
    got = res.json()
    assert got["kind"] == "passkey" and got["status"] == "PENDING"
    assert portal.get("/api/employee/device").json()["kind"] == "passkey"
    assert portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).status_code == 403


def test_a_passkey_registration_code_works_once(portal, staff):
    phone = IPhone()
    options = portal.post("/api/employee/device/passkey/options").json()
    assert phone.register(portal, options).status_code == 200
    assert phone.register(portal, options).status_code == 400


def test_a_passkey_made_on_another_address_is_refused(portal, staff):
    phone = IPhone(origin="https://evil.example.com")
    res = phone.register(portal)
    assert res.status_code == 400 and "not the website" in res.json()["detail"]
    assert device_of(staff["id"]) == []


def test_a_passkey_without_the_phones_unlock_is_refused_at_registration(portal, staff):
    phone = IPhone(uv=False)
    res = phone.register(portal)
    assert res.status_code == 400 and "unlock" in res.json()["detail"]


def test_a_passkey_clock_in_and_out_with_a_selfie(portal, staff, iphone):
    res = portal.post(url("in"), json=iphone.punch(portal, "in"))
    assert res.status_code == 200, res.text
    out = portal.post(url("out"), json=iphone.punch(portal, "out", selfie=""))
    assert out.status_code == 200, out.text


def test_the_iphone_selfie_is_kept(portal, staff, iphone):
    assert portal.post(url("in"), json=iphone.punch(portal, "in")).status_code == 200
    with database.SessionLocal() as db:
        emp = db.get(models.DBEmployee, staff["id"])
        att = db.query(models.DBAttendance).filter(models.DBAttendance.employee_id == emp.id).all()
        assert db.query(models.DBClockSelfie).filter(models.DBClockSelfie.attendance_id.in_([a.id for a in att])).count() == 1


def test_an_iphone_clocks_in_with_face_id_alone(tenant, portal, staff, iphone):
    # The owner's choice (2026-12-10): no selfie on the iPhone, its Face ID (the passkey's unlock) is the check.
    res = portal.post(url("in"), json=iphone.punch(portal, "in", selfie=""))
    assert res.status_code == 200, res.text


def test_an_iphone_assertion_without_the_phones_unlock_is_refused(portal, staff, iphone):
    iphone.uv = False
    res = portal.post(url("in"), json=iphone.punch(portal, "in"))
    assert res.status_code == 403 and "unlock" in res.json()["detail"]


def test_an_iphone_assertion_from_another_address_is_refused(portal, staff, iphone):
    res = portal.post(url("in"), json=iphone.punch(portal, "in", origin="https://evil.example.com"))
    assert res.status_code == 403 and "not the website" in res.json()["detail"]


def test_an_iphone_assertion_signed_by_another_key_is_refused(portal, staff, iphone):
    iphone.key = ec.generate_private_key(ec.SECP256R1())
    res = portal.post(url("in"), json=iphone.punch(portal, "in"))
    assert res.status_code == 403


def test_a_passkey_cannot_answer_a_different_code(portal, staff, iphone):
    other = portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).json()["nonce"]
    body = iphone.punch(portal, "in")
    body["webauthn_response"] = iphone.assertion(other)
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "does not match" in res.json()["detail"]


def test_a_passkey_counter_that_goes_backwards_is_refused(portal, staff, iphone):
    assert portal.post(url("in"), json=iphone.punch(portal, "in")).status_code == 200
    iphone.count = 0
    res = portal.post(url("out"), json=iphone.punch(portal, "out"))
    assert res.status_code == 403


def test_the_iphones_saved_position_wins_too(portal, staff, iphone):
    body = iphone.punch(portal, "in", at=HOME)
    body.update(latitude=SITE[0], longitude=SITE[1])
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "km from" in res.json()["detail"]


def test_somebody_elses_passkey_is_refused(tenant, portal, staff, iphone):
    other, theirs = second_person(tenant)
    try:
        phone2 = IPhone()
        assert phone2.register(theirs).status_code == 200
        approve(tenant, other["id"])
        body = iphone.punch(portal, "in")                  # my code, my passkey ...
        res = theirs.post(url("in"), json=body)            # ... sent from their session
        assert res.status_code == 403
        # Their own code answered with my passkey.
        code = theirs.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).json()["nonce"]
        res = theirs.post(url("in"), json={"nonce": code, "webauthn_response": iphone.assertion(code), "selfie": SELFIE})
        assert res.status_code == 403 and "not the passkey" in res.json()["detail"]
    finally:
        theirs.__exit__(None, None, None)


def test_approving_an_android_phone_revokes_an_iphone_for_the_same_person(tenant, portal, staff, iphone):
    new = AndroidPhone()
    assert new.register(portal).status_code == 200
    approve(tenant, staff["id"])
    assert [r[1:] for r in device_of(staff["id"])] == [("REVOKED", "passkey"), ("APPROVED", "android_key")]
    assert portal.post(url("in"), json=iphone.punch(portal, "in")).status_code == 403
    assert portal.post(url("in"), json=new.signed(portal, "in")).status_code == 200


def test_and_the_other_way_round(tenant, portal, staff, android):
    phone = IPhone()
    assert phone.register(portal).status_code == 200
    approve(tenant, staff["id"])
    assert [r[1:] for r in device_of(staff["id"])] == [("REVOKED", "android_key"), ("APPROVED", "passkey")]
    assert portal.post(url("in"), json=android.signed(portal, "in")).status_code == 403


def test_the_passkey_user_handle_is_random_and_not_the_email(tenant, portal, staff):
    options = portal.post("/api/employee/device/passkey/options").json()
    handle = unb64u(options["user"]["id"])
    assert len(handle) == 32 and staff["email"].encode() not in handle
    again = portal.post("/api/employee/device/passkey/options").json()
    assert again["user"]["id"] == options["user"]["id"] and again["challenge"] != options["challenge"]


def test_the_website_tells_which_kind_of_phone_is_approved(portal, staff, iphone):
    me = portal.get("/api/employee/device").json()
    assert me["kind"] == "passkey" and me["status"] == "APPROVED" and me["public_key"] == ""


def test_an_android_phone_never_sees_a_passkey_kind(portal, staff, android):
    me = portal.get("/api/employee/device").json()
    assert me["kind"] == "android_key"


# ---- one address ---------------------------------------------------------------------------------------------------------

def test_www_goes_to_the_one_address(client):
    res = client.get("/api/auth/me?x=1", headers={"host": "www.yalavartiinfra.com"}, follow_redirects=False)
    assert res.status_code == 308 and res.headers["location"] == "https://yalavartiinfra.com/api/auth/me?x=1"


def test_passkeys_are_allowed_for_this_site_only(client):
    policy = client.get("/api/health").headers.get("permissions-policy", "")
    assert "publickey-credentials-create=(self)" in policy and "publickey-credentials-get=(self)" in policy


# ---- a code cannot be used twice, even at the same moment ------------------------------------------------------------------

def test_two_punches_racing_with_one_code_cannot_both_win(tenant, portal, staff, android):
    from concurrent.futures import ThreadPoolExecutor
    code = portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1], "accuracy": 20}).json()
    with database.SessionLocal() as db:
        row = db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == code["nonce"]).first()
        row_id = row.id

    def attempt(_):
        with database.SessionLocal() as db:
            got = dc.claim(db, db.get(models.DBClockChallenge, row_id))
            db.commit()
            return got
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(attempt, range(8)))
    assert results.count(True) == 1


def test_a_punch_with_a_code_somebody_just_used_is_refused(portal, staff, android):
    body = android.signed(portal, "in")
    with database.SessionLocal() as db:
        row = db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == body["nonce"]).first()
        assert dc.claim(db, row)          # somebody else got there between the checks and the claim
        db.commit()
    res = portal.post(url("in"), json=body)
    assert res.status_code == 403 and "used already" in res.json()["detail"]


def test_the_same_phone_with_a_new_key_revokes_the_old_key_and_waits(tenant, portal, staff, android):
    # What happens after a fingerprint is added: the app makes a new key but keeps its id for the phone.
    again = AndroidPhone(device_id=android.device_id)
    assert again.register(portal).json()["status"] == "PENDING"
    assert [r[1] for r in device_of(staff["id"])] == ["REVOKED", "PENDING"]
    assert portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1]}).status_code == 403
    approve(tenant, staff["id"])
    assert portal.post(url("in"), json=again.signed(portal, "in")).status_code == 200


def test_the_phone_is_told_every_clock_is_signed(tenant, portal, staff, android, signed_only):
    assert portal.get("/api/employee/device").json()["signed_only"] is True


def test_old_one_time_codes_are_cleared_when_a_new_one_is_made(tenant, portal, staff, android):
    def ask():
        res = portal.post("/api/employee/attendance/challenge", json={"purpose": "in", "lat": SITE[0], "lng": SITE[1], "accuracy": 20})
        assert res.status_code == 200, res.text
        return res.json()["nonce"]

    def nonces():
        with database.SessionLocal() as db:
            return {c.nonce for c in db.query(models.DBClockChallenge).filter(models.DBClockChallenge.employee_id == staff["id"])}

    def expired(nonce, ago):
        with database.SessionLocal() as db:
            db.query(models.DBClockChallenge).filter(models.DBClockChallenge.nonce == nonce).update({"expires_at": dc.stamp(dc.now() - ago)})
            db.commit()

    old, recent = ask(), ask()
    expired(old, timedelta(days=2))
    expired(recent, timedelta(hours=1))
    new = ask()
    assert nonces() == {recent, new}


def test_a_new_starter_still_onboarding_counts_as_without_a_phone(tenant, portal, staff):
    # Payroll pays them and they can sign in and clock in, so the switch would lock them out like anybody else.
    AndroidPhone().register(portal)
    approve(tenant, staff["id"])
    with database.SessionLocal() as db:
        db.query(models.DBEmployee).filter(models.DBEmployee.id == staff["id"]).update({"status": "onboarding"})
        db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == staff["id"]).update({"status": "REVOKED"})
        db.commit()
    assert tenant.get("/api/attendance/signed-clock").json()["without_phone"] == 1


# ---- edges ----------------------------------------------------------------------------------------------------------------

def offered_to_skip(browser):
    return [c["id"] for c in browser.post("/api/employee/device/passkey/options").json().get("excludeCredentials", [])]


def test_an_iphone_that_was_turned_down_or_revoked_can_ask_again(tenant, portal, staff):
    phone = IPhone()
    assert phone.register(portal).status_code == 200
    # Waiting: the same iPhone is not asked to make a second passkey.
    assert offered_to_skip(portal) == [b64u(phone.cred_id)]
    (dev_id, _, _), = device_of(staff["id"], "PENDING")
    assert tenant.post("/api/devices/%d/reject" % dev_id, json={"reason": "Not now"}).status_code == 200
    # Turned down: an iPhone told to skip a passkey it holds refuses to register, so a dead one must not be listed.
    assert offered_to_skip(portal) == []
    again = IPhone()
    assert again.register(portal).status_code == 200
    approved = approve(tenant, staff["id"])
    assert offered_to_skip(portal) == [b64u(again.cred_id)]
    assert tenant.post("/api/devices/%d/revoke" % approved, json={"reason": "Lost"}).status_code == 200
    assert offered_to_skip(portal) == []


def test_deleting_someone_takes_their_clock_selfies_too(tenant, portal, staff):
    res = portal.post(url("in"), json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20, "selfie": SELFIE})
    assert res.status_code == 200, res.text
    att_id = res.json()["attendance_id"]
    with database.SessionLocal() as db:
        assert db.query(models.DBClockSelfie).filter(models.DBClockSelfie.attendance_id == att_id).count() == 1
    assert tenant.delete("/api/employees/%d" % staff["id"]).status_code == 200
    with database.SessionLocal() as db:
        # SQLite lets it stand; Postgres refuses the delete of the attendance a selfie still points at.
        assert db.query(models.DBClockSelfie).filter(models.DBClockSelfie.attendance_id == att_id).count() == 0


def test_a_terminated_person_still_signed_in_cannot_clock(tenant, portal, staff):
    assert tenant.put("/api/employees/%d" % staff["id"], json={"status": "terminated"}).status_code == 200
    res = portal.post(url("in"), json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20})
    assert res.status_code == 403, res.text


def test_a_deleted_person_still_signed_in_cannot_clock(tenant, portal, staff):
    assert tenant.delete("/api/employees/%d" % staff["id"]).status_code == 200
    res = portal.post(url("in"), json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20})
    assert res.status_code == 401, res.text
    with database.SessionLocal() as db:
        assert db.query(models.DBAttendance).filter(models.DBAttendance.employee_id == staff["id"]).count() == 0


# ---- the reason a person gives for changing their phone -----------------------------------------------------------------

def test_the_reason_for_a_new_phone_reaches_the_master(tenant, portal, staff, android):
    new = AndroidPhone()
    res = portal.post("/api/employee/device/register", json={
        "device_id": new.device_id, "public_key": new.public, "model": "Pixel 9", "os_version": "15", "app_version": "1.0",
        "note": "  My old phone\n broke   yesterday "})
    assert res.status_code == 200
    assert res.json()["note"] == "My old phone broke yesterday"
    listed = [d for d in tenant.get("/api/devices?status=pending").json()["devices"] if d["device_id"] == new.device_id]
    assert listed and listed[0]["note"] == "My old phone broke yesterday"
    pending = tenant.get("/api/approvals/inbox")
    assert pending.status_code == 200
    assert "Reason: My old phone broke yesterday" in str(pending.json())


def test_the_reason_is_optional_and_kept_short(portal, staff):
    plain = AndroidPhone()
    assert plain.register(portal).json()["note"] == ""
    long = AndroidPhone()
    res = portal.post("/api/employee/device/register", json={"device_id": long.device_id, "public_key": long.public, "note": "x" * 900})
    assert len(res.json()["note"]) == 300


def test_sending_the_same_key_again_keeps_the_latest_reason(portal, staff):
    phone = AndroidPhone()
    body = {"device_id": phone.device_id, "public_key": phone.public, "note": "old phone broke"}
    first = portal.post("/api/employee/device/register", json=body).json()
    again = portal.post("/api/employee/device/register", json={**body, "note": "old phone broke and was thrown away"}).json()
    assert first["id"] == again["id"]
    assert again["note"] == "old phone broke and was thrown away"
    # No reason in the repeat: the one given is not wiped.
    assert portal.post("/api/employee/device/register", json={**body, "note": ""}).json()["note"] == "old phone broke and was thrown away"


# ---- the app put on again on the phone the Master approved ---------------------------------------------------------------

HW = "a1b2c3d4e5f60718293a4b5c6d7e8f90"


def register_with(portal, phone, hardware_id=HW, **more):
    return portal.post("/api/employee/device/register", json={"device_id": phone.device_id, "public_key": phone.public, "model": "SM-A576B",
                                                              "os_version": "15", "app_version": "1.0", "hardware_id": hardware_id, **more})


def test_the_app_put_on_again_on_the_same_phone_needs_no_new_approval(tenant, portal, staff):
    first = AndroidPhone()
    assert register_with(portal, first).status_code == 200
    approve(tenant, staff["id"])
    # Uninstalled and installed again: a new key and a new install id, the same phone.
    again = AndroidPhone()
    res = register_with(portal, again)
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "APPROVED" and res.json()["device_id"] == again.device_id
    assert [s for _, s, _ in device_of(staff["id"])] == ["REVOKED", "APPROVED"]
    # It can clock in at once, and nothing is waiting for the Master.
    assert portal.post(url("in"), json=again.signed(portal, "in")).status_code == 200
    assert device_of(staff["id"], "PENDING") == []
    # The old key is dead.
    assert portal.post(url("out"), json=first.signed(portal, "out")).status_code >= 400


def test_a_different_phone_is_still_asked_about(tenant, portal, staff):
    assert register_with(portal, AndroidPhone()).status_code == 200
    approve(tenant, staff["id"])
    res = register_with(portal, AndroidPhone(), hardware_id="ffffffffffffffffffffffffffffffff")
    assert res.json()["status"] == "PENDING"
    # An app that does not say which phone it is (an older one) is asked about too.
    res = portal.post("/api/employee/device/register", json={"device_id": AndroidPhone().device_id, "public_key": AndroidPhone().public})
    assert res.json()["status"] == "PENDING"


def test_a_new_fingerprint_is_still_asked_about_even_with_the_same_phone_id(tenant, portal, staff):
    phone = AndroidPhone()
    assert register_with(portal, phone).status_code == 200
    approve(tenant, staff["id"])
    # Same install id, new key: Android killed the old one (a fingerprint was added), which is the Master's call.
    killed = AndroidPhone(device_id=phone.device_id)
    assert register_with(portal, killed).json()["status"] == "PENDING"


def test_another_persons_phone_id_does_not_carry_an_approval(tenant, portal, staff):
    # Somebody else's approved phone with the same id must not approve this person's new phone.
    with database.SessionLocal() as db:
        other = db.query(models.DBEmployee).filter(models.DBEmployee.id == staff["id"]).first()
        db.add(models.DBEmployeeDevice(client_id=other.client_id, employee_id=other.id + 1000, kind="android_key", device_id="x", public_key="k",
                                       status="APPROVED", hardware_id=HW))
        db.commit()
    assert register_with(portal, AndroidPhone()).json()["status"] == "PENDING"


def test_a_phone_approved_before_it_sent_its_id_learns_it_from_a_punch(tenant, portal, staff, android):
    with database.SessionLocal() as db:
        assert db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == staff["id"]).first().hardware_id in ("", None)
    assert portal.post(url("in"), json={**android.signed(portal, "in"), "hardware_id": HW}).status_code == 200
    again = AndroidPhone()
    assert register_with(portal, again).json()["status"] == "APPROVED"


def test_putting_the_app_on_again_clears_a_request_still_waiting(tenant, portal, staff):
    first = AndroidPhone()
    assert register_with(portal, first).status_code == 200
    approve(tenant, staff["id"])
    assert register_with(portal, AndroidPhone(), hardware_id="ee" * 16).json()["status"] == "PENDING"   # some other phone asked meanwhile
    assert register_with(portal, AndroidPhone()).json()["status"] == "APPROVED"
    assert device_of(staff["id"], "PENDING") == []


# ---- a website passkey must be an iPhone's ------------------------------------------------------------------------------

WINDOWS_HELLO = uuid.UUID("08987058-cadc-4b81-b6e1-30de50dcbe96").bytes
ICLOUD_KEYCHAIN = uuid.UUID("fbfc3007-154e-4ecc-8c0b-6e020557d7bd").bytes


def test_a_computer_calling_itself_an_iphone_cannot_set_up_a_passkey(tenant, portal, staff):
    # The browser says "iPhone", but the passkey was made by Windows Hello: turned away, and nothing is waiting for the Master.
    res = IPhone(aaguid=WINDOWS_HELLO).register(portal)
    assert res.status_code == 403 and "not made by an iPhone" in res.json()["detail"]
    assert device_of(staff["id"]) == []


def test_an_iphones_icloud_keychain_passkey_is_taken(tenant, portal, staff):
    assert IPhone(aaguid=ICLOUD_KEYCHAIN).register(portal).status_code == 200


def test_a_non_apple_passkey_approved_before_no_longer_clocks_in(tenant, portal, staff, iphone, signed_only):
    with database.SessionLocal() as db:
        db.query(models.DBEmployeeDevice).filter(models.DBEmployeeDevice.employee_id == staff["id"]).update(
            {"aaguid": "08987058-cadc-4b81-b6e1-30de50dcbe96"})
        db.commit()
    res = portal.post(url("in"), json=iphone.punch(portal, "in"))
    assert res.status_code == 403 and "not made by an iPhone" in res.json()["detail"]
