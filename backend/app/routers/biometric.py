"""Attendance from the biometric machines: where the office program sends punches, and HR's page for it."""
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import models
from app.core.audit import log_audit
from app.core.auth import require_items_access, require_owner
from app.core.sheets import sheet_response
from app.db import get_db, get_read_db
from app.models.biometric import DBBiometricDevice
from app.services import biometric as bio
from app.services import biometric_push as push

router = APIRouter()
HR = ("people.manage", "attendance.view_team")


# --- the office program ---------------------------------------------------------------------------------------------------

@router.post("/api/biometric/punches")
def receive_punches(body: dict = Body(...), x_biometric_key: str = Header(default=""), db: Session = Depends(get_db)):
    """Punches from the office's sync program. It signs in with the key made on the Biometric tab, not as a person."""
    client = bio.client_for_key(db, x_biometric_key)
    rows = body.get("punches")
    if not isinstance(rows, list):
        raise HTTPException(400, 'Send {"punches": [{"employee_code", "time", "device", "direction"}]}.')
    report = body.get("report") if isinstance(body.get("report"), dict) else None
    result = bio.take_punches(db, client, [r for r in rows if isinstance(r, dict)], agent=body.get("agent") or "", report=report)
    if report is not None:
        push.note_machines(db, client, report.get("machine_list"))     # from version 11: the machines' serial numbers
    resend = bio.hand_out_resend(db, client.id)            # the Master's "send again from", handed over once
    db.commit()
    # The version of the office program this server has: one that differs fetches it from /api/biometric/program and
    # updates itself, so a fix reaches the office without anybody reinstalling.
    out = {**result, "program": bio.program()["version"]}
    if resend:
        out["resend_from"] = resend
    return out


@router.get("/api/biometric/program")
def office_program(x_biometric_key: str = Header(default=""), db: Session = Depends(get_read_db)):
    """The office program's source, for it to update itself. Only with the company's key."""
    bio.client_for_key(db, x_biometric_key)
    return bio.program()


@router.get("/api/biometric/ping")
def ping(x_biometric_key: str = Header(default=""), db: Session = Depends(get_read_db)):
    """The office program's first call: is the key right, and whose company is it."""
    client = bio.client_for_key(db, x_biometric_key)
    return {"ok": True, "company": client.company_name or ""}


# --- the machines themselves (ADMS / iClock "cloud server") ------------------------------------------------------------------

@router.api_route("/iclock/{rest:path}", methods=["GET", "POST"], include_in_schema=False)
async def machine_calls(rest: str, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """A biometric machine given Y ERP as its cloud server. It signs in with nothing but its serial number, so only a
    serial a company has added (on its Biometric tab, or from eTimeTrackLite by the office program) is taken in."""
    body = await request.body()
    params = dict(request.query_params)
    (status, content, media), flush_for = await run_in_threadpool(
        push.handle, db, request.method, request.url.path, request.url.query, params, body,
        request.headers.get("content-type", ""), request.headers.get("user-agent", ""), bool(request.headers.get(push.LOOP_HEADER)))
    if flush_for:
        background_tasks.add_task(push.flush_later, flush_for)
    return Response(content, status_code=status, media_type=(media or "text/plain").split(";")[0])


# --- HR's page --------------------------------------------------------------------------------------------------------------

@router.get("/api/biometric/status")
def biometric_status(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, HR)
    from app.core.static import _public_base
    return {**bio.status(db, client.id), "push": push.push_status(db, client.id, _public_base(request))}


@router.put("/api/biometric/forward")
def set_forward(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """Where Y ERP passes on what the machines send it: the server they sent to before (the office's eTimeTrackLite).
    The Master's to set."""
    require_owner(request, db)
    client = require_items_access(request, db, HR)
    from app.core.static import _public_base
    from urllib.parse import urlsplit
    url = push.clean_forward(body.get("url"), (request.headers.get("host", ""), urlsplit(_public_base()).hostname or ""))
    bio.put_setting(db, client.id, push.FORWARD, url)
    log_audit(db, client.id, "biometric_forward", "settings", None, "biometric",
              "Machine messages passed on to %s" % url if url else "Machine messages no longer passed on", request)
    db.commit()
    sent = push.flush(db, client.id, force=True) if url else 0
    return {"forward": url, "message": ("Y ERP passes every machine message on to %s." % url + (" %d waiting passed on." % sent if sent else ""))
            if url else "Machine messages are no longer passed on."}


@router.post("/api/biometric/key")
def make_key(request: Request, db: Session = Depends(get_db)):
    """A new key for the office program. Shown once; the one before it stops working. The Master's to make."""
    require_owner(request, db)
    client = require_items_access(request, db, HR)
    key = bio.new_key(db, client.id)
    log_audit(db, client.id, "biometric_key_made", "settings", None, "biometric", "A new key for the attendance sync program", request)
    db.commit()
    return {"key": key, "message": "Copy this key into the sync program's settings now. It is not shown again."}


@router.post("/api/biometric/setup-package")
def setup_package(request: Request, db: Session = Depends(get_db)):
    """The office program with this company's address and a new key already in its config.ini - unzip, double-click
    SETUP.bat. The key before it stops working, so this is the Master's to press."""
    require_owner(request, db)
    client = require_items_access(request, db, HR)
    from app.core.static import _public_base
    data = bio.setup_package(db, client, _public_base(request))
    log_audit(db, client.id, "biometric_key_made", "settings", None, "biometric", "A new key, in the downloaded set-up package", request)
    db.commit()
    return Response(data, media_type="application/zip", headers={
        "Content-Disposition": 'attachment; filename="YERP-biometric-setup.zip"', "Content-Length": str(len(data)), "Cache-Control": "no-store"})


@router.post("/api/biometric/resend")
def resend(request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """The Master asks the office program to send every punch again from a day (it takes it within a minute)."""
    require_owner(request, db)
    client = require_items_access(request, db, HR)
    day = bio.ask_resend(db, client.id, body.get("from"))
    log_audit(db, client.id, "biometric_resend", "settings", None, "biometric", "Office program asked to send every punch again from %s" % day, request)
    db.commit()
    return {"from": day, "message": "The office computer sends every punch from %s again within a minute or two." % day}


@router.put("/api/biometric/devices/{device_id}")
def set_device(device_id: int, request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    d = db.query(DBBiometricDevice).filter(DBBiometricDevice.id == device_id, DBBiometricDevice.client_id == client.id).first()
    if not d:
        raise HTTPException(404, "Machine not found")
    job = int(body.get("job_id") or 0) or None
    if job and not db.query(models.DBJob.id).filter(models.DBJob.id == job, models.DBJob.client_id == client.id).first():
        raise HTTPException(404, "Project not found")
    d.name, d.job_id = (body.get("name") or d.name or "").strip()[:80], job
    taken = push.set_serial(db, client, d, body["serial"]) if "serial" in body else 0
    db.commit()
    return {"ok": True, "message": "%s saved." % (d.name or "Machine") + (" %d punches it sent before were taken in." % taken if taken else "")}


@router.put("/api/biometric/employees/{employee_id}")
def set_biometric_id(employee_id: int, request: Request, body: dict = Body(...), db: Session = Depends(get_db)):
    """A person's number on the machines, where it is not their employee code. Punches waiting for it are applied."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == employee_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(404, "Employee not found")
    number = str(body.get("biometric_id") or "").strip()[:40]
    if number and not bio.usable(bio.norm_id(number)):
        raise HTTPException(400, "%s cannot be a number on the machine: it is what the attendance system shows for "
                                 "nobody, so it would take other people's punches. Leave it empty." % number)
    if number:
        taken = bio.employee_index(db, client.id).get(bio.norm_id(number))
        if taken is not None and taken.id != emp.id:
            raise HTTPException(409, "%s is %s %s's number." % (number, taken.first_name, taken.last_name))
    emp.biometric_id = number
    db.flush()
    found = bio.rematch(db, client.id)
    db.commit()
    return {"ok": True, "matched": found,
            "message": "Saved." + (" %d punch%s now counted for the right person." % (found, "" if found == 1 else "es") if found else "")}


@router.post("/api/biometric/rematch")
def rematch(request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    found = bio.rematch(db, client.id)
    db.commit()
    return {"ok": True, "matched": found, "message": "%d punch%s matched to their people." % (found, "" if found == 1 else "es")}


@router.get("/api/biometric/employees/{employee_id}/punches")
def employee_punches(employee_id: int, request: Request, start: Optional[str] = None, end: Optional[str] = None, db: Session = Depends(get_read_db)):
    """Every punch one person made between two days (30 days to today by default), and the days they make up."""
    client = require_items_access(request, db, HR)
    if not db.query(models.DBEmployee.id).filter(models.DBEmployee.id == employee_id, models.DBEmployee.client_id == client.id).first():
        raise HTTPException(404, "No such employee.")
    return bio.punch_history(db, client.id, employee_id, start, end)


@router.get("/api/biometric/punches.xlsx")
def punches_sheet(request: Request, employee_id: int = 0, start: Optional[str] = None, end: Optional[str] = None, db: Session = Depends(get_read_db)):
    """The punches as a workbook: one person's, or everybody's. Each punch, then each day with its first and last punch."""
    client = require_items_access(request, db, HR)
    if employee_id and not db.query(models.DBEmployee.id).filter(models.DBEmployee.id == employee_id, models.DBEmployee.client_id == client.id).first():
        raise HTTPException(404, "No such employee.")
    h = bio.punch_history(db, client.id, employee_id or None, start, end)
    who = h["days"][0]["employee"] if employee_id and h["days"] else ("" if employee_id else "Everybody")
    if employee_id and not who:
        e = db.get(models.DBEmployee, employee_id)
        who = ("%s %s" % (e.first_name or "", e.last_name or "")).strip()
    preamble = [("BIOMETRIC PUNCHES", client.company_name or ""), ("Who", who, "From", h["from"], "To", h["to"]), ()]
    rows = [(p["employee"], p["code"], p["at"][:10], p["at"][11:19], p["machine"], p["site"], p["direction"].capitalize(), p["name_on_machine"])
            for p in h["punches"]]
    closing = [(), ("EACH DAY",), ("Employee", "Date", "First punch", "Last punch", "Punches", "Clock-in", "Clock-out", "Hours", "Status")]
    closing += [(d["employee"], d["date"], d["first"], d["last"], d["punches"], d["clock_in"], d["clock_out"], d["hours"], d["status"]) for d in h["days"]]
    name = "punches_%s_%s_to_%s.xlsx" % ((who or "employee").replace(" ", "_")[:40], h["from"], h["to"])
    return sheet_response(("Employee", "Code", "Date", "Time", "Machine", "Site", "In / out", "Name on the machine"), rows, name,
                          preamble=preamble, closing=closing)
