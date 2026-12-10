"""Device-locked clock-in: a member of staff's phone, and the Master's say over which phone it is.

The rules and the checks are in services/device_clock.py; this file is the doors. Staff register a phone and ask for a
one-time code here; the punch itself is still POST /api/employee/attendance/clock-in (and -out), which asks the service
whether it is signed.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.core.audit import log_audit
from app.core.auth import get_client_user, get_employee_user, refuse_colleague
from app.core.permissions import clocks_in
from app.db import get_db, get_read_db
from app.services import device_clock
from app.services.employee_portal import attendance_settings_for

router = APIRouter()


# ---- staff: their own phone ---------------------------------------------------------------------------------------------

def _me(request, db):
    emp = get_employee_user(request, db)
    return emp, emp.client_id


def _clocker(request, db):
    """Who is setting up a phone to clock in from, or asking for a punch's code: never somebody who keeps no attendance."""
    emp, client_id = _me(request, db)
    if not clocks_in(emp):
        raise HTTPException(status_code=403, detail="Your role does not clock in.")
    return emp, client_id


def _iphone_only(request):
    """A Face ID passkey is set up only from an iPhone's browser: the website clocks in on nothing else."""
    from app.services.employee_portal import is_ios_browser
    if not is_ios_browser(request):
        raise HTTPException(status_code=403, detail="Face ID clock-in is set up from an iPhone. On an Android phone, use the Y ERP app.")


@router.post("/api/employee/device/register")
def register_android_phone(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Android app has made a key in the phone and sends the public half. It waits for the Master."""
    emp, client_id = _clocker(request, db)
    return device_clock.register_android(db, client_id, emp, body)


@router.post("/api/employee/device/passkey/options")
def passkey_options(request: Request, db: Session = Depends(get_db)):
    emp, client_id = _clocker(request, db)
    _iphone_only(request)
    return device_clock.passkey_registration_options(db, client_id, emp)


@router.post("/api/employee/device/passkey/verify")
def passkey_verify(request: Request, body: dict = None, db: Session = Depends(get_db)):
    emp, client_id = _clocker(request, db)
    _iphone_only(request)
    return device_clock.register_passkey(db, client_id, emp, body)


@router.get("/api/employee/device")
def my_phone(request: Request, db: Session = Depends(get_read_db)):
    emp, client_id = _me(request, db)
    out = device_clock.my_status(db, client_id, emp.id)
    # Somebody who clocks in anywhere is never held to the phone: their clock shows the plain buttons.
    from app.services.employee_portal import clocks_anywhere
    out["anywhere"] = clocks_anywhere(emp)
    if out["anywhere"]:
        out["signed_only"] = False
    return out


@router.post("/api/employee/attendance/challenge")
def clock_challenge(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The one-time code for a clock-in or clock-out, with the phone's position saved against it."""
    emp, client_id = _clocker(request, db)
    from app.services.employee_portal import refuse_web_clock
    refuse_web_clock(request, emp)
    ip = request.client.host if request.client else ""
    return device_clock.issue_challenge(db, client_id, emp, body, ip=ip, device_info=(request.headers.get("user-agent") or "")[:200])


# ---- the Master -----------------------------------------------------------------------------------------------------------

def _master(request, db):
    """The Master alone. Somebody the Master invited, even an admin, is not: they would sign for the Master."""
    client = get_client_user(request, db)
    refuse_colleague(request)
    return client


# ---- the Master's own clock ------------------------------------------------------------------------------------------------

@router.get("/api/master/attendance/today")
def master_today(request: Request, db: Session = Depends(get_read_db)):
    from app.services import master_clock
    return master_clock.today(db, _master(request, db))


@router.post("/api/master/attendance/clock-in")
def master_clock_in(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Master clocks in from wherever they are: nothing is checked."""
    from app.services import master_clock
    client = _master(request, db)
    return master_clock.clock_in(db, client, body, request.client.host if request.client else "")


@router.post("/api/master/attendance/clock-out")
def master_clock_out(request: Request, body: dict = None, db: Session = Depends(get_db)):
    from app.services import master_clock
    return master_clock.clock_out(db, _master(request, db), body)


def _who(client) -> str:
    return client.contact_name or client.email or "the Master"


def decide(db, client, request, device_id, decision, reason="") -> dict:
    """Approve, reject or revoke one phone, and write it down. Used by this page and by the approvals inbox."""
    d = device_clock.device_or_404(db, client.id, device_id)
    reason = (reason or "").strip()
    if decision in ("reject", "revoke") and not reason:
        raise HTTPException(400, "Say why, so the person is told.")
    actor = _who(client)
    if decision == "approve":
        message = device_clock.approve(db, client.id, d, actor)
    elif decision == "reject":
        message = device_clock.reject(db, client.id, d, reason, actor)
    else:
        message = device_clock.revoke(db, client.id, d, reason, actor)
    log_audit(db, client.id, {"approve": "phone_approved", "reject": "phone_rejected", "revoke": "phone_revoked"}[decision], "employee_device", d.id,
              "%s: %s (%s)" % (device_clock.person_of(db, d), d.model or d.kind, d.kind), reason, request)
    db.commit()
    return {"ok": True, "message": message, "device": device_clock.device_view(d)}


@router.get("/api/devices")
def list_phones(request: Request, status: str = "", employee_id: int = 0, db: Session = Depends(get_read_db)):
    client = _master(request, db)
    return {"devices": device_clock.listing(db, client.id, status, employee_id)}


@router.post("/api/devices/{device_id}/approve")
def approve_phone(device_id: int, request: Request, db: Session = Depends(get_db)):
    return decide(db, _master(request, db), request, device_id, "approve")


@router.post("/api/devices/{device_id}/reject")
def reject_phone(device_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    return decide(db, _master(request, db), request, device_id, "reject", (body or {}).get("reason"))


@router.post("/api/devices/{device_id}/revoke")
def revoke_phone(device_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    return decide(db, _master(request, db), request, device_id, "revoke", (body or {}).get("reason"))


@router.get("/api/attendance/signed-clock")
def signed_clock_view(request: Request, db: Session = Depends(get_read_db)):
    """Whether only signed punches count, and who still has no approved phone (which must be nobody to switch it on)."""
    client = _master(request, db)
    settings = attendance_settings_for(db, client.id)
    waiting = device_clock.without_phone(db, client.id)
    return {"on": bool(settings and settings.signed_clock_only), "without_phone": len(waiting),
            "people": [device_clock.person(e) for e in waiting[:50]]}


@router.put("/api/attendance/signed-clock")
def signed_clock_set(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Master's switch. It cannot be turned on while somebody paid has no approved phone, unless the Master says to go
    ahead anyway - those people cannot clock in until their phone is approved."""
    client = _master(request, db)
    body = body or {}
    on = body.get("on") is True
    settings = attendance_settings_for(db, client.id)
    if settings is None:
        settings = models.DBAttendanceSettings(client_id=client.id)
        db.add(settings)
    waiting = device_clock.without_phone(db, client.id)
    if on and waiting and body.get("anyway") is not True:
        raise HTTPException(409, "%d paid %s still no approved phone, and could not clock in. Approve their phones first." % (
            len(waiting), "person has" if len(waiting) == 1 else "people have"))
    settings.signed_clock_only = on
    log_audit(db, client.id, "signed_clock_on" if on else "signed_clock_off", "attendance_settings", settings.id, "", "%d without a phone" % len(waiting), request)
    db.commit()
    return {"ok": True, "on": on, "without_phone": len(waiting),
            "message": "Only punches signed by an approved phone count now." if on else "Punches without a phone's unlock count again."}
