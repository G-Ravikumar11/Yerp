"""The Master's own clock in and clock out.

The Master signs in as the company, not as a member of staff, so there was no record for their attendance to go on. The
first time they clock in one is made: the Master's own attendance record (DBEmployee.is_master). It signs in to nothing (no
password, attendance-only access), clocks in anywhere (no location, no phone, no site asked for), is never marked absent by
the nightly check and is never on the payroll. It is always a record of its own, never a member of staff's: taking a paid
person's record would take them off the payroll.
"""
from datetime import datetime

from fastapi import HTTPException

from app import models
from app.core.permissions import NO_ACCESS_ROLE
from app.services.employee_portal import ANYWHERE_LABEL, end_shift, running_shift


def _name_parts(client):
    words = (client.contact_name or "").split()
    if not words:
        return "Master", ""
    return words[0], " ".join(words[1:])


def master_record(db, client, create=False):
    """The Master's own attendance record, or None (made when `create`)."""
    E = models.DBEmployee
    row = db.query(E).filter(E.client_id == client.id, E.is_master.is_(True)).first()
    if row is not None or not create:
        return row
    first, last = _name_parts(client)
    row = E(client_id=client.id, first_name=first, last_name=last, email="", job_title="Master",
            permission_role=NO_ACCESS_ROLE, password_hash="", salary=0.0, status="active",
            is_master=True, job_lock_exempt=True)
    db.add(row)
    db.flush()
    return row


def _now():
    return datetime.now()


def today(db, client):
    """Where the Master's clock stands: clocked in or not, since when, and the time worked so far, to the second."""
    emp = master_record(db, client)
    att = running_shift(db, emp.id, client.id) if emp is not None else None
    out = {"clocked_in": bool(att and att.clock_in), "clock_in": "", "clock_out": "", "total_hours": 0.0,
           "elapsed_seconds": 0, "is_on_break": False}
    if not att or not att.clock_in:
        return out
    out.update(clock_in=att.clock_in or "", clock_out=att.clock_out or "", total_hours=float(att.total_hours or 0))
    if not att.clock_out:
        try:
            began = datetime.strptime("%s %s" % (att.date, att.clock_in[:8]), "%Y-%m-%d %H:%M:%S")
            out["elapsed_seconds"] = max(0, int((_now().replace(microsecond=0) - began).total_seconds()
                                              - (att.break_minutes or 0) * 60))
        except ValueError:
            pass
    return out


def _position(body):
    try:
        lat, lng = float((body or {}).get("latitude") or 0.0), float((body or {}).get("longitude") or 0.0)
    except (TypeError, ValueError):
        return 0.0, 0.0
    return lat, lng


def clock_in(db, client, body=None, ip=""):
    emp = master_record(db, client, create=True)
    now = _now()
    day, at = now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S")
    going = running_shift(db, emp.id, client.id)
    if going and going.clock_in and not going.clock_out:
        raise HTTPException(400, "You are still clocked in from %s. Clock out first." % ("last night" if going.date != day else "today"))
    if going and going.clock_in and going.date == day:
        raise HTTPException(400, "Already clocked in today")
    lat, lng = _position(body)
    att = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client.id,
                                               models.DBAttendance.employee_id == emp.id,
                                               models.DBAttendance.date == day).first()
    if att is None:
        att = models.DBAttendance(client_id=client.id, employee_id=emp.id, date=day)
        db.add(att)
    att.clock_in, att.clock_out, att.status, att.check_type = at, "", "present", "manual"
    att.ip_address, att.location_lat, att.location_lng = ip or "", lat, lng
    att.location_label = str((body or {}).get("location_label") or "")[:200] or ANYWHERE_LABEL
    att.device_info = str((body or {}).get("device_info") or "")[:200]
    db.commit()
    return {"message": "Clocked in", "clock_in": at}


def clock_out(db, client, body=None):
    emp = master_record(db, client)
    att = running_shift(db, emp.id, client.id) if emp is not None else None
    if not att or not att.clock_in:
        raise HTTPException(400, "No clock-in found for today")
    if att.clock_out:
        raise HTTPException(400, "Already clocked out")
    end_shift(db, att, client.id)
    db.commit()
    return {"message": "Clocked out", "total_hours": att.total_hours}
