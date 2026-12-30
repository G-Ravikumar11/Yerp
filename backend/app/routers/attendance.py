"""The attendance endpoints."""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.db import get_db, get_read_db

from app.constants.common import PAYROLL_EXCLUDED_STATUSES
from app.constants.projects import JOB_CLOSED_STATUSES
from app.core.audit import log_audit
from app.core.auth import get_client_user, require_erp_read, require_items_access
from app.core.auth import holds_master_or, master_or  # noqa: F401
from app.core.permissions import clocks_in
from app.core.queries import by_id, prime
from app.core.dates import DEFAULT_WORKING_DAYS
from app.services.employee_portal import (attendance_settings_for, check_clock_in_location, end_shift, is_late,
                                          late_rule_for_reports, running_shift)
from app.services.attendance_days import person_days
from app.services.attendance_sites import asked_site, site_label, site_list
from app.services.holidays import custom_holidays
from app.services.payroll_month import clean_month
from app.validators.common import clean_working_days


router = APIRouter()

DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@router.post("/api/attendance/clock-in")
def clock_in(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = get_client_user(request, db)
    if not body or not body.get("employee_id"):
        raise HTTPException(status_code=400, detail="employee_id required")
    emp_id = body["employee_id"]
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if not clocks_in(emp):
        raise HTTPException(status_code=400, detail="%s's role does not clock in." % emp.first_name)
    going = running_shift(db, emp_id, client.id)
    if going and going.clock_in and not going.clock_out and going.date != datetime.now().strftime("%Y-%m-%d"):
        raise HTTPException(status_code=400, detail="%s is still clocked in from last night. Clock them out first." % emp.first_name)
    lat, lng = body.get("latitude"), body.get("longitude")
    check_clock_in_location(db, client.id, attendance_settings_for(db, client.id), lat, lng)
    here = {"location_lat": float(lat), "location_lng": float(lng)} if lat and lng else {}
    today = datetime.now().strftime("%Y-%m-%d")
    existing = db.query(models.DBAttendance).filter(
        models.DBAttendance.employee_id == emp_id,
        models.DBAttendance.date == today,
        models.DBAttendance.client_id == client.id,
    ).first()
    if existing:
        if existing.clock_in:
            raise HTTPException(status_code=400, detail="Already clocked in today")
        existing.clock_in = datetime.now().strftime("%H:%M:%S")
        existing.status = "present"
        for key, val in here.items():
            setattr(existing, key, val)
        db.commit()
        return {"message": "Clocked in", "clock_in": existing.clock_in}
    att = models.DBAttendance(
        client_id=client.id, employee_id=emp_id, date=today,
        clock_in=datetime.now().strftime("%H:%M:%S"), status="present", **here,
    )
    db.add(att)
    db.commit()
    return {"message": "Clocked in", "clock_in": att.clock_in}


@router.post("/api/attendance/clock-out")
def clock_out(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = get_client_user(request, db)
    if not body or not body.get("employee_id"):
        raise HTTPException(status_code=400, detail="employee_id required")
    emp_id = body["employee_id"]
    now = datetime.now()
    # Today's record; failing that, a shift opened yesterday and still running (it ran past midnight).
    att = None
    for day in (now.strftime("%Y-%m-%d"), (now - timedelta(days=1)).strftime("%Y-%m-%d")):
        att = db.query(models.DBAttendance).filter(
            models.DBAttendance.employee_id == emp_id,
            models.DBAttendance.date == day,
            models.DBAttendance.client_id == client.id,
        ).first()
        if att and att.clock_in and (day == now.strftime("%Y-%m-%d") or not att.clock_out):
            break
        att = None
    if not att:
        raise HTTPException(status_code=400, detail="Not clocked in today")
    if att.clock_out:
        raise HTTPException(status_code=400, detail="Already clocked out today")
    end_shift(db, att, client.id, now)       # takes off the breaks and carries a shift past midnight
    db.commit()
    return {"message": "Clocked out", "clock_out": att.clock_out, "total_hours": att.total_hours,
            "overtime_hours": att.overtime_hours, "break_minutes": att.break_minutes}


@router.get("/api/attendance/sites")
def get_attendance_sites(request: Request, db: Session = Depends(get_read_db)):
    """The sites the People pages can be narrowed to, for whoever may open them."""
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    return {"sites": site_list(db, client.id)}


@router.get("/api/attendance")
def get_attendance(request: Request, employee_id: int = 0, date: str = "", site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    query = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client.id)
    if employee_id:
        query = query.filter(models.DBAttendance.employee_id == employee_id)
    if date:
        query = query.filter(models.DBAttendance.date == date)
    at = asked_site(db, client.id, site)
    if at:
        query = at.records(query)
    records = query.order_by(models.DBAttendance.date.desc(), models.DBAttendance.clock_in.desc()).limit(200).all()
    prime(db, models.DBEmployee, [a.employee_id for a in records])
    prime(db, models.DBJob, [a.job_id for a in records])
    result = []
    for a in records:
        emp = by_id(db, models.DBEmployee, a.employee_id)
        job = by_id(db, models.DBJob, a.job_id)
        result.append({
            "id": a.id, "employee_id": a.employee_id, "site": site_label(job) if job else "",
            "employee_name": f"{emp.first_name} {emp.last_name}" if emp else "",
            "employee_email": emp.email if emp else "",
            "date": a.date, "clock_in": a.clock_in, "clock_out": a.clock_out,
            "total_hours": a.total_hours, "status": a.status, "notes": a.notes,
            "created_at": a.created_at,
        })
    return result


@router.get("/api/attendance/person/{employee_id}")
def get_person_days(employee_id: int, request: Request, month: str = "", db: Session = Depends(get_read_db)):
    """One person's days over a pay month: in, out and hours, days off, leave and absences, and what payroll counts."""
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == employee_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return person_days(db, client.id, emp, clean_month(month) if month.strip() else "")


@router.get("/api/attendance/today")
def get_today_attendance(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    today = datetime.now().strftime("%Y-%m-%d")
    records = db.query(models.DBAttendance).filter(
        models.DBAttendance.client_id == client.id,
        models.DBAttendance.date == today,
    ).all()
    prime(db, models.DBEmployee, [a.employee_id for a in records])
    result = []
    for a in records:
        emp = by_id(db, models.DBEmployee, a.employee_id)
        result.append({
            "id": a.id, "employee_id": a.employee_id,
            "employee_name": f"{emp.first_name} {emp.last_name}" if emp else "",
            "date": a.date, "clock_in": a.clock_in, "clock_out": a.clock_out,
            "total_hours": a.total_hours, "status": a.status,
        })
    return result


@router.get("/api/attendance/stats")
def get_attendance_stats(request: Request, site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    today = datetime.now().strftime("%Y-%m-%d")
    staff = {i for (i,) in db.query(models.DBEmployee.id).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status.in_(["active", "onboarding"]),
    ).all()}
    at = asked_site(db, client.id, site)
    today_records = db.query(models.DBAttendance).filter(
        models.DBAttendance.client_id == client.id,
        models.DBAttendance.date == today,
    ).all()
    # Present = clocked in today, late or not, still in or gone home (late was left out, so a late person showed absent).
    came = [r for r in today_records if r.employee_id in staff and r.clock_in and (r.status or "") not in ("absent", "leave", "on_leave")]
    elsewhere = 0
    if at:
        in_at_all = {r.employee_id for r in came}
        came = [r for r in came if at.here(r)]
        in_here = {r.employee_id for r in came}
        staff = (staff & at.posted) | in_here
        elsewhere = len((staff & in_at_all) - in_here)      # put on this site, working at another today: not absent
    total_employees = len(staff)
    present = len({r.employee_id for r in came})
    # Nobody is absent on a day the business has marked as a holiday.
    holiday = custom_holidays(db, client.id, today, today).get(today)
    absent = 0 if holiday else total_employees - present - elsewhere
    # Hours so far: a finished day's hours, and for someone still in, the time since they clocked in. Averaging the
    # zero of everybody still at work gave "0.01h" at midday.
    now = datetime.now()
    hours = []
    for r in came:
        if r.clock_out:
            hours.append(float(r.total_hours or 0))
            continue
        try:
            started = datetime.strptime("%s %s" % (today, r.clock_in[:8]), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        hours.append(max(0.0, (now - started).total_seconds() / 3600))
    avg_hours = round(sum(hours) / len(hours), 1) if hours else 0.0
    return {
        "total_employees": total_employees,
        "present": present,
        "absent": max(0, absent),
        "elsewhere": elsewhere,
        "holiday": holiday or "",
        "avg_hours": avg_hours,
        "date": today,
    }


@router.get("/api/attendance/live")
def get_live_attendance(request: Request, site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    today = datetime.now().strftime("%Y-%m-%d")
    all_active = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status.in_(["active", "onboarding"]),
    ).all()
    today_records = db.query(models.DBAttendance).filter(
        models.DBAttendance.client_id == client.id,
        models.DBAttendance.date == today,
    ).all()
    record_map = {r.employee_id: r for r in today_records}
    at = asked_site(db, client.id, site)
    if at:
        all_active = [e for e in all_active if e.id in at.posted
                      or (e.id in record_map and record_map[e.id].clock_in and at.here(record_map[e.id]))]
    prime(db, models.DBJob, [r.job_id for r in today_records])
    prime(db, models.DBDepartment, [e.department_id for e in all_active])
    result = []
    for emp in all_active:
        rec = record_map.get(emp.id)
        dept_name = ""
        if emp.department_id:
            dept = by_id(db, models.DBDepartment, emp.department_id)
            dept_name = dept.name if dept else ""
        job = by_id(db, models.DBJob, rec.job_id) if rec else None
        result.append({
            "site": site_label(job) if job else "",
            # On the site asked for, but clocked in somewhere else today.
            "elsewhere": bool(at and rec and rec.clock_in and not at.here(rec)),
            "id": emp.id, "employee_id": emp.employee_id,
            "full_name": f"{emp.first_name} {emp.last_name}",
            "email": emp.email, "job_title": emp.job_title,
            "department": dept_name, "status": emp.status,
            "clock_in": rec.clock_in if rec else "",
            "clock_out": rec.clock_out if rec else "",
            "total_hours": rec.total_hours if rec else 0,
            "attendance_status": rec.status if rec else "absent",
            "location_label": rec.location_label if rec else "",
            "ip_address": rec.ip_address if rec else "",
            "check_type": rec.check_type if rec else "",
        })
    return result


@router.get("/api/attendance/analytics")
def get_attendance_analytics(request: Request, days: int = 30, site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    from datetime import timedelta
    start_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    at = asked_site(db, client.id, site)
    query = db.query(models.DBAttendance).filter(
        models.DBAttendance.client_id == client.id,
        models.DBAttendance.date >= start_date,
    )
    records = (at.records(query) if at else query).all()
    staff = {i for (i,) in db.query(models.DBEmployee.id).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status.in_(["active", "onboarding"]),
    ).all()}
    if at:
        staff = (staff & at.posted) | {r.employee_id for r in records}
    total_employees = len(staff)
    rule = late_rule_for_reports(attendance_settings_for(db, client.id))      # the company's own start time and grace
    daily_stats = {}
    late_count = 0
    overtime_count = 0
    total_hours_all = 0
    remote_count = 0
    for r in records:
        d = r.date
        if d not in daily_stats:
            daily_stats[d] = {"present": 0, "absent": 0, "hours": 0}
        daily_stats[d]["present"] += 1
        daily_stats[d]["hours"] += r.total_hours or 0
        total_hours_all += r.total_hours or 0
        if r.status != "absent" and is_late(r, rule):
            late_count += 1
        if r.overtime_hours and r.overtime_hours > 0:
            overtime_count += 1
        if r.location_label and "remote" in r.location_label.lower():
            remote_count += 1
    days_with_data = max(len(daily_stats), 1)
    for d in daily_stats:
        daily_stats[d]["absent"] = total_employees - daily_stats[d]["present"]
    return {
        "period_days": days,
        "total_records": len(records),
        "avg_daily_hours": round(total_hours_all / max(len(records), 1), 2),
        "late_arrivals": late_count,
        "overtime_sessions": overtime_count,
        "remote_sessions": remote_count,
        "avg_attendance_rate": round(sum(d["present"] for d in daily_stats.values()) / (days_with_data * max(total_employees, 1)) * 100, 1),
        "daily": dict(sorted(daily_stats.items())),
    }


@router.get("/api/attendance/export")
def export_attendance(request: Request, start_date: str = "", end_date: str = "", site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    query = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client.id)
    if start_date:
        query = query.filter(models.DBAttendance.date >= start_date)
    if end_date:
        query = query.filter(models.DBAttendance.date <= end_date)
    at = asked_site(db, client.id, site)
    if at:
        query = at.records(query)
    records = query.order_by(models.DBAttendance.date.desc()).limit(1000).all()
    prime(db, models.DBJob, [r.job_id for r in records])
    prime(db, models.DBEmployee, [r.employee_id for r in records])      # one read, not one per row (up to 1000)
    rows = []
    for r in records:
        emp = by_id(db, models.DBEmployee, r.employee_id)
        job = by_id(db, models.DBJob, r.job_id)
        rows.append({
            "Employee": f"{emp.first_name} {emp.last_name}" if emp else "",
            "Email": emp.email if emp else "",
            "Site": site_label(job) if job else "", "Date": r.date, "Clock In": r.clock_in, "Clock Out": r.clock_out,
            "Hours": r.total_hours, "Status": r.status, "Type": r.check_type,
            "Location": r.location_label, "IP": r.ip_address,
            "Overtime": r.overtime_hours, "Notes": r.notes,
        })
    return rows


@router.post("/api/attendance/overtime/announce")
def announce_overtime(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    if not body or not body.get("employee_id") or not body.get("hours"):
        raise HTTPException(status_code=400, detail="employee_id and hours required")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == body["employee_id"],
        models.DBEmployee.client_id == client.id,
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    date = body.get("date", datetime.now().strftime("%Y-%m-%d"))
    hours = float(body["hours"])
    reason = body.get("reason", "")
    att = db.query(models.DBAttendance).filter(
        models.DBAttendance.employee_id == emp.id,
        models.DBAttendance.date == date,
        models.DBAttendance.client_id == client.id,
    ).first()
    if att:
        att.overtime_hours = hours
        att.overtime_announced = True
        att.overtime_announced_by = client.company_name or client.contact_name or "HR"
    announced_by = client.company_name or client.contact_name or "HR"
    # One entry per person per day: announcing again for the same day replaces the earlier one.
    log = db.query(models.DBOvertimeLog).filter(
        models.DBOvertimeLog.employee_id == emp.id,
        models.DBOvertimeLog.date == date,
    ).first()
    if log:
        log.hours, log.reason, log.announced_by, log.status = hours, reason, announced_by, "announced"
    else:
        db.add(models.DBOvertimeLog(
            client_id=client.id, employee_id=emp.id, date=date,
            hours=hours, reason=reason, announced_by=announced_by, status="announced",
        ))
    db.commit()
    return {"message": f"Overtime of {hours}h announced for {emp.first_name} {emp.last_name}"}


@router.get("/api/attendance/overtime/logs")
def get_overtime_logs(request: Request, site: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    query = db.query(models.DBOvertimeLog).filter(models.DBOvertimeLog.client_id == client.id)
    at = asked_site(db, client.id, site)
    if at:                          # overtime is announced to a person, not at a place: the site's people
        query = query.filter(models.DBOvertimeLog.employee_id.in_(at.posted))
    logs = query.order_by(models.DBOvertimeLog.created_at.desc()).limit(100).all()
    prime(db, models.DBEmployee, [l.employee_id for l in logs])
    result = []
    for l in logs:
        emp = by_id(db, models.DBEmployee, l.employee_id)
        result.append({
            "id": l.id, "employee_id": l.employee_id,
            "employee_name": f"{emp.first_name} {emp.last_name}" if emp else "",
            "date": l.date, "hours": l.hours, "reason": l.reason,
            "announced_by": l.announced_by, "status": l.status,
            "created_at": l.created_at,
        })
    return result


def _number_between(value, label, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="%s must be a number." % label)
    if not low <= number <= high:
        raise HTTPException(status_code=400, detail="%s must be between %g and %g." % (label, low, high))
    return number


def _whole_number(value, label, low, high):
    number = _number_between(value, label, low, high)
    if number != int(number):
        raise HTTPException(status_code=400, detail="%s must be a whole number." % label)
    return int(number)


def _office_position(settings, body):
    """The head office's place, the way a site's is given: `office_position` as "17.4239, 78.3413" or a Google Maps link
    (empty takes it away), or `office_lat` / `office_lng` as numbers. Checked, so a clock-in is never measured against a
    place that is not on the earth or is 0, 0 off Africa. Taken out of `body` once used."""
    from app.services.projects import parse_position
    if "office_position" in body:
        text = str(body.pop("office_position") or "").strip()
        body.pop("office_lat", None)
        body.pop("office_lng", None)
        if not text:
            settings.office_lat, settings.office_lng = 0.0, 0.0
        else:
            got = parse_position(text)
            if not got or got == (0.0, 0.0):
                raise HTTPException(400, "Paste the head office's position as 17.4239, 78.3413 or a Google Maps link with the position in it, or press Here while at the office.")
            settings.office_lat, settings.office_lng = round(got[0], 6), round(got[1], 6)
    elif "office_lat" in body or "office_lng" in body:
        lat = _number_between(body.pop("office_lat", settings.office_lat or 0), "Office latitude", -90, 90)
        lng = _number_between(body.pop("office_lng", settings.office_lng or 0), "Office longitude", -180, 180)
        if bool(lat) != bool(lng):
            raise HTTPException(400, "Give both the office latitude and longitude, or neither.")
        settings.office_lat, settings.office_lng = round(lat, 6), round(lng, 6)
    if "geofence_radius" in body:
        settings.geofence_radius = _number_between(body.pop("geofence_radius"), "Head office radius", 50, 5000)
    if "office_name" in body:
        settings.office_name = " ".join(str(body.pop("office_name") or "").split())[:80] or "Head Office"


@router.put("/api/attendance/settings")
def update_attendance_settings(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    settings = db.query(models.DBAttendanceSettings).filter(models.DBAttendanceSettings.client_id == client.id).first()
    if not settings:
        settings = models.DBAttendanceSettings(client_id=client.id)
        db.add(settings)
    if body:
        body = dict(body)
        if "working_days" in body:
            body["working_days"] = clean_working_days(body["working_days"])
            if body["working_days"] != clean_working_days(settings.working_days or DEFAULT_WORKING_DAYS):
                # The weekly off is on everybody's pay, so it is the Master's to change, or whoever they gave the holidays to.
                master_or(request, db, "settings.holidays")
                off = [DAY_NAMES[d - 1] for d in range(1, 8) if str(d) not in body["working_days"].split(",")]
                log_audit(db, client.id, "weekly_off_changed", "settings", None, "working_days", "Weekly off: " + (", ".join(off) or "none"), request)
        _office_position(settings, body)
        for key, val in body.items():
            # signed_clock_only has its own door, which is the Master's alone (PUT /api/attendance/signed-clock).
            if not hasattr(settings, key) or key in ("id", "client_id", "created_at", "signed_clock_only"):
                continue
            if key == "late_threshold":
                val = _whole_number(val, "Lates before a penalty", 1, 31)
            elif key == "late_penalty_lop":
                val = _number_between(val, "Late penalty", 0, 1)
            elif key in ("auto_email_on_approval", "job_lock"):
                val = bool(val)
            elif key == "max_gps_accuracy":
                val = _number_between(val, "Weakest GPS accepted", 10, 5000)
            setattr(settings, key, val)
    db.commit()
    return {"message": "Settings saved"}


@router.get("/api/attendance/settings")
def get_attendance_settings(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    settings = db.query(models.DBAttendanceSettings).filter(models.DBAttendanceSettings.client_id == client.id).first()
    if not settings:
        return {
            "office_name": "Head Office", "office_lat": 0.0, "office_lng": 0.0, "office_set": False, "office_map": "",
            "geofence_radius": 200.0, "work_start": "09:00", "work_end": "17:30",
            "grace_minutes": 15.0, "auto_clockout_hours": 10.0, "max_overtime_hours": 4.0,
            "allow_remote": True, "require_location": True,
            "working_days": DEFAULT_WORKING_DAYS,
            "late_threshold": 3, "late_penalty_lop": 0.5, "auto_email_on_approval": False,
            "job_lock": True, "max_gps_accuracy": 150.0, "signed_clock_only": True,
        }
    return {
        "office_name": settings.office_name, "office_lat": settings.office_lat,
        "office_lng": settings.office_lng, "geofence_radius": settings.geofence_radius,
        "office_set": bool(settings.office_lat and settings.office_lng),
        "office_map": ("https://www.google.com/maps?q=%s,%s" % (settings.office_lat, settings.office_lng)) if settings.office_lat and settings.office_lng else "",
        "work_start": settings.work_start, "work_end": settings.work_end,
        "grace_minutes": settings.grace_minutes,
        "auto_clockout_hours": settings.auto_clockout_hours,
        "max_overtime_hours": settings.max_overtime_hours,
        "allow_remote": settings.allow_remote, "require_location": settings.require_location,
        "working_days": clean_working_days(settings.working_days),
        "late_threshold": settings.late_threshold if settings.late_threshold is not None else 3,
        "late_penalty_lop": settings.late_penalty_lop if settings.late_penalty_lop is not None else 0.5,
        "auto_email_on_approval": bool(settings.auto_email_on_approval),
        "job_lock": settings.job_lock is not False, "max_gps_accuracy": settings.max_gps_accuracy or 150.0,
        "signed_clock_only": True,                  # always now: device_clock.signed_required
    }


@router.get("/api/attendance/job-lock")
def job_lock_view(request: Request, db: Session = Depends(get_read_db)):
    """Job Lock at a glance: sites people cannot be checked on yet, who may clock in where, who was turned away, and the
    punches that went through but are worth a second look."""
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    settings = attendance_settings_for(db, client.id)
    people = db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client.id,
                                                models.DBEmployee.status.notin_(PAYROLL_EXCLUDED_STATUSES)).all()
    names = {e.id: ("%s %s" % (e.first_name or "", e.last_name or "")).strip() for e in people}
    jobs = {j.id: j for j in db.query(models.DBJob).filter(models.DBJob.client_id == client.id).all()}
    fenced = {g.job_id for g in db.query(models.DBSiteGeofence).filter(models.DBSiteGeofence.client_id == client.id).all() if g.lat and g.lng}
    sites_of = {}
    for row in db.query(models.DBEmployeeSite).filter(models.DBEmployeeSite.employee_id.in_(list(names) or [0])).all():
        sites_of.setdefault(row.employee_id, []).append(row.job_id)
    staff = [{"id": e.id, "name": names[e.id], "job_title": e.job_title or "", "exempt": bool(e.job_lock_exempt),
              "sites": [jobs[j].name or jobs[j].number or "" for j in sites_of.get(e.id, []) if j in jobs]}
             for e in sorted(people, key=lambda x: names[x.id].lower())]
    open_jobs = [j for j in jobs.values() if (j.status or "") not in JOB_CLOSED_STATUSES]
    exempt_ids = {e.id for e in db.query(models.DBEmployee.id, models.DBEmployee.job_lock_exempt).filter(
        models.DBEmployee.client_id == client.id, models.DBEmployee.job_lock_exempt.is_(True)).all()}
    refused = db.query(models.DBClockRefusal).filter(models.DBClockRefusal.client_id == client.id).order_by(
        models.DBClockRefusal.id.desc()).limit(100).all()
    flagged = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client.id, models.DBAttendance.location_flag != "",
                                                   models.DBAttendance.location_flag.isnot(None)).order_by(models.DBAttendance.id.desc()).limit(100).all()
    return {
        "on": settings is None or settings.job_lock is not False,
        "office_set": bool(settings and settings.office_lat and settings.office_lng),
        "sites_without_location": [{"id": j.id, "name": ("%s %s" % (j.number or "", j.name or "")).strip()} for j in open_jobs if j.id not in fenced],
        "staff": staff,
        "refused": [{"id": r.id, "at": r.at, "employee_id": r.employee_id, "employee": names.get(r.employee_id, ""),
                     "exempt": r.employee_id in exempt_ids, "reason": r.reason, "lat": r.lat, "lng": r.lng,
                     "accuracy": r.accuracy, "distance_m": r.distance_m, "nearest": r.nearest} for r in refused],
        "flagged": [{"id": a.id, "date": a.date, "clock_in": a.clock_in or "", "employee": names.get(a.employee_id, ""),
                     "flag": a.location_flag, "lat": a.location_lat, "lng": a.location_lng} for a in flagged],
    }


@router.get("/api/attendance/{attendance_id}/selfie")
def clock_selfie(attendance_id: int, request: Request, db: Session = Depends(get_read_db)):
    """The selfie sent with that day's clock-in: HR's and the Master's alone."""
    from fastapi.responses import Response
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    row = db.query(models.DBClockSelfie).filter(models.DBClockSelfie.client_id == client.id,
                                                models.DBClockSelfie.attendance_id == attendance_id).first()
    if row is None:
        raise HTTPException(404, "No selfie with that clock-in.")
    return Response(content=row.data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=0, no-store"})


@router.get("/api/attendance/job-lock/weekly")
def job_lock_weekly_view(request: Request, week_ending: str = "", db: Session = Depends(get_read_db)):
    """The week's Site Lock refusals read as a summary - totals against the week before, by day, by person, by place -
    for the seven days ending on `week_ending` (today unless given). The same summary HR is told on Monday morning."""
    from app.services import job_lock_summary
    client = require_items_access(request, db, ("attendance.view_team", "people.manage"))
    end = date.today()
    if week_ending.strip():
        try:
            end = date.fromisoformat(week_ending.strip()[:10])
        except ValueError:
            raise HTTPException(400, "Give the day as YYYY-MM-DD.")
    return job_lock_summary.summary(db, client.id, end)


@router.put("/api/attendance/job-lock/exempt/{employee_id}")
def job_lock_exempt(employee_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Field staff with no fixed site - a surveyor, a driver - are let off the lock by name, by whoever manages people."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == employee_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(404, "Employee not found")
    emp.job_lock_exempt = bool((body or {}).get("exempt"))
    log_audit(db, client.id, "job_lock_exempt", "employee", emp.id, emp.first_name or "", str(emp.job_lock_exempt), request)
    db.commit()
    return {"ok": True, "message": "%s can clock in and out anywhere: no location, approved phone or biometric needed." % emp.first_name if emp.job_lock_exempt else "%s is back under Site Lock." % emp.first_name}


@router.get("/api/attendance/by-site")
def attendance_by_site(request: Request, day: str = "", db: Session = Depends(get_read_db)):
    """Who clocked in where on a day: each site with the people inside its
    circle, and anybody who clocked in outside every site."""
    client = require_erp_read(request, db)
    day = (day or date.today().isoformat())[:10]
    jobs = {j.id: j for j in db.query(models.DBJob).filter(models.DBJob.client_id == client.id).all()}
    fenced = {g.job_id: g for g in db.query(models.DBSiteGeofence).filter(
        models.DBSiteGeofence.client_id == client.id).all()}
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client.id).all()}
    sites, elsewhere = {}, []
    for a in db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client.id,
                                                  models.DBAttendance.date == day).all():
        if not a.clock_in:
            continue
        e = people.get(a.employee_id)
        row = {"employee": ("%s %s" % (e.first_name or "", e.last_name or "")).strip() if e else "",
               "job_title": (e.job_title or "") if e else "", "clock_in": a.clock_in or "",
               "clock_out": a.clock_out or "", "hours": a.total_hours or 0, "check_type": a.check_type or "",
               "located": bool(a.location_lat and a.location_lng)}
        if a.job_id and a.job_id in jobs:
            j = jobs[a.job_id]
            sites.setdefault(a.job_id, {"job_id": j.id, "project": "%s %s" % (j.number or "", j.name or ""),
                                        "fenced": a.job_id in fenced, "people": []})["people"].append(row)
        else:
            elsewhere.append(row)
    for jid, g in fenced.items():
        if jid in jobs and jid not in sites:
            j = jobs[jid]
            sites[jid] = {"job_id": j.id, "project": "%s %s" % (j.number or "", j.name or ""),
                          "fenced": True, "people": []}
    return {"day": day, "sites": sorted(sites.values(), key=lambda x: -len(x["people"])),
            "elsewhere": elsewhere, "fenced_sites": len(fenced),
            "summary": {"on_site": sum(len(x["people"]) for x in sites.values()),
                        "elsewhere": len(elsewhere)}}
