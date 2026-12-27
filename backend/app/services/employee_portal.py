"""The rules and workings behind the employee portal endpoints."""
from datetime import date, datetime, timedelta
import math
from types import SimpleNamespace
from typing import Any, Dict, Optional, Set, Tuple

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models
from app.constants.approvals import GONE_STATUSES
from app.core.audit import log_audit
from app.core.config import logger
from app.core.currency import money
from app.core.dates import DEFAULT_WORKING_DAYS, _parse_date, parse_working_days
from app.core.permissions import employee_can
from app.core.queries import primed_staff
from app.services.approvals import get_approval_chain_history
from app.services.hr import employee_name
from app.services.projects import job_label_for


# -------------------------------------------------------------------------
# ATTENDANCE & WORKING DAYS
# -------------------------------------------------------------------------

def attendance_settings_for(db: Session, client_id: int) -> Optional[models.DBAttendanceSettings]:
    """Retrieve attendance settings for a tenant client."""
    if not client_id:
        return None
    return db.query(models.DBAttendanceSettings).filter(
        models.DBAttendanceSettings.client_id == client_id
    ).first()


def is_working_day(settings: Optional[models.DBAttendanceSettings], on_date: Any = None, holidays: Any = ()) -> bool:
    """Check whether a given date is a working day under tenant settings, and not one of `holidays` (YYYY-MM-DD)."""
    if on_date is None:
        target = datetime.now().date()
    elif isinstance(on_date, str):
        target = _parse_date(on_date) or datetime.now().date()
    elif isinstance(on_date, datetime):
        target = on_date.date()
    elif isinstance(on_date, date):
        target = on_date
    else:
        target = datetime.now().date()

    if target.isoformat() in holidays:
        return False
    raw = getattr(settings, "working_days", None) if settings else None
    return target.isoweekday() in parse_working_days(raw or DEFAULT_WORKING_DAYS)


def target_hours_for(settings: Optional[models.DBAttendanceSettings]) -> float:
    """How long a working day is meant to be: the gap between the configured start and end, or 8 hours."""
    try:
        start = datetime.strptime(settings.work_start, "%H:%M")
        end = datetime.strptime(settings.work_end, "%H:%M")
        hours = (end - start).total_seconds() / 3600
        if 0 < hours <= 24:
            return round(hours, 2)
    except Exception:
        pass
    return 8.0


def minutes_late(att: Any, settings: Optional[models.DBAttendanceSettings]) -> int:
    """How many minutes after the start of the day plus the grace period this clock-in was, or 0.

    Worked out from the clock-in time itself, not from the record's status: the status says "late" only until the
    person clocks out, when end_shift marks the day "completed", so a count of statuses missed everybody who left."""
    if not settings or not getattr(att, "clock_in", "") or not settings.work_start:
        return 0
    try:
        start = datetime.strptime(settings.work_start, "%H:%M")
        came = datetime.strptime(att.clock_in[:8], "%H:%M:%S")
    except (TypeError, ValueError):
        return 0
    late_by = (came - start).total_seconds() / 60 - float(settings.grace_minutes or 0)
    return int(round(late_by)) if late_by > 0 else 0


def is_late(att: Any, settings: Optional[models.DBAttendanceSettings]) -> bool:
    return minutes_late(att, settings) > 0


# What a report calls late for a company that has never saved its attendance settings: after 09:15, as these screens
# always did. Payroll does not use it: a company that has set no rule is not docked pay for lateness.
REPORT_LATE_RULE = SimpleNamespace(work_start="09:00", grace_minutes=15.0)


def late_rule_for_reports(settings: Optional[models.DBAttendanceSettings]) -> Any:
    return settings if settings is not None else REPORT_LATE_RULE


def minutes_since(clock_time: str, now: datetime) -> float:
    """Minutes from a time of day (HH:MM:SS) to `now`, wrapping past midnight.

    A break that begins before midnight and ends after it, or one that begins after midnight in a shift dated the day
    before, is measured round the clock rather than against a single date, which came out negative or a day too long."""
    start = datetime.strptime(clock_time[:8], "%H:%M:%S")
    end = datetime.strptime(now.strftime("%H:%M:%S"), "%H:%M:%S")
    minutes = (end - start).total_seconds() / 60
    return round(minutes + 1440 if minutes < 0 else minutes, 3)


def shift_limit_hours(settings: Optional[models.DBAttendanceSettings]) -> float:
    """The longest a shift is allowed to run before it is closed for the person (the company's auto clock-out)."""
    hours = float(getattr(settings, "auto_clockout_hours", None) or 10.0)
    return min(max(hours, 1.0), 23.5)


def running_shift(db: Session, emp_id: int, client_id: int, now: Optional[datetime] = None,
                  settings: Optional[models.DBAttendanceSettings] = None) -> Optional[models.DBAttendance]:
    """The attendance record of the shift a person is on, or failing that today's record (None if there is none).

    Today's record once they have clocked in; otherwise a shift that began yesterday and has not yet run the company's
    longest length - an evening shift carried past midnight. The nightly check closes shifts only after that length, so
    the two never disagree about whether somebody is still working."""
    now = now or datetime.now()
    A = models.DBAttendance
    today, yesterday = now.strftime("%Y-%m-%d"), (now - timedelta(days=1)).strftime("%Y-%m-%d")
    by_day = {r.date: r for r in db.query(A).filter(
        A.employee_id == emp_id, A.client_id == client_id, A.date.in_((today, yesterday))).all()}
    mine = by_day.get(today)
    if mine and mine.clock_in:
        return mine
    prev = by_day.get(yesterday)
    if prev and prev.clock_in and not prev.clock_out:
        try:
            began = datetime.strptime("%s %s" % (prev.date, prev.clock_in[:8]), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return mine
        if began + timedelta(hours=shift_limit_hours(settings or attendance_settings_for(db, client_id))) > now:
            return prev
    return mine


def end_shift(db: Session, att: models.DBAttendance, client_id: int, now: Optional[datetime] = None) -> models.DBAttendance:
    """Stop the clock on an open shift: end any break, set the clock-out and work out the hours.

    The one place a shift ends, so pressing Clock out and signing out can never
    disagree about the hours, the overtime or a shift that ran past midnight.
    Does not commit.
    """
    now = now or datetime.now()
    today = att.date or now.strftime("%Y-%m-%d")
    now_str = now.strftime("%H:%M:%S")
    if att.is_on_break:
        try:
            att.break_minutes = (att.break_minutes or 0) + minutes_since(att.break_start, now)
        except Exception:
            pass
        att.is_on_break = False
        att.break_start = ""
    att.clock_out = now_str
    try:
        cin = datetime.strptime(today + " " + att.clock_in, "%Y-%m-%d %H:%M:%S")
        cout = datetime.strptime(today + " " + now_str, "%Y-%m-%d %H:%M:%S")
        # A clock-out earlier than the clock-in means the shift ran past
        # midnight. Without this, total_hours went negative and silently
        # corrupted the hours that payroll reads.
        if cout < cin:
            cout += timedelta(days=1)
        raw_hours = (cout - cin).total_seconds() / 3600
        break_hours = (att.break_minutes or 0) / 60
        att.total_hours = max(0.0, round(raw_hours - break_hours, 2))
        settings = attendance_settings_for(db, client_id)
        if settings:
            try:
                wh_start = datetime.strptime(settings.work_start, "%H:%M")
                wh_end = datetime.strptime(settings.work_end, "%H:%M")
                work_hours = (wh_end - wh_start).total_seconds() / 3600
            except Exception:
                work_hours = 8.0
            if att.total_hours > work_hours:
                overtime = round(att.total_hours - work_hours, 2)
                # Respect the configured overtime ceiling so a forgotten
                # clock-out cannot book an unbounded overtime claim.
                cap = settings.max_overtime_hours or 0
                att.overtime_hours = min(overtime, cap) if cap > 0 else overtime
        att.status = "completed"
    except Exception:
        logger.exception("Failed to compute hours for attendance %s", att.id)
    return att


def stop_the_clock(db: Session, emp_id: Optional[int], client_id: Optional[int]) -> Optional[models.DBAttendance]:
    """If this person is clocked in and still working today, clock them out.

    Called wherever somebody's session ends - signing out, signing in as
    somebody else on the same browser - so a shift cannot go on counting after
    the person has left. Nothing to do if they never clocked in or already
    clocked out. Does not commit.
    """
    if not emp_id:
        return None
    att = running_shift(db, emp_id, client_id)          # today's, or last night's if it is still going
    if att and att.clock_in and not att.clock_out:
        # A shift held to its place is clocked out there, never by signing out somewhere else (signing out carries no
        # position). It runs on until they clock out at the place, or the nightly check closes it and says so.
        emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id).first()
        if clock_out_place(db, client_id, emp, attendance_settings_for(db, client_id), att) is not None:
            return None
        return end_shift(db, att, client_id)
    return None


# -------------------------------------------------------------------------
# BILLS & PROCUREMENT
# -------------------------------------------------------------------------

def bill_money_from(body: Optional[Dict[str, Any]]) -> Tuple[float, float, float]:
    """Extract and validate amount, tax, and recompute total from a form body.

    Guards against NaN, Inf, negatives, and ensures total exactly reconciles.
    """
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid request body")

    try:
        raw_amount = body.get("amount")
        raw_tax = body.get("tax_amount")
        amount = float(0 if raw_amount in (None, "") else raw_amount)
        tax = float(0 if raw_tax in (None, "") else raw_tax)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Amount and tax must be numbers")

    if math.isnan(amount) or math.isnan(tax) or math.isinf(amount) or math.isinf(tax):
        raise HTTPException(status_code=400, detail="Amount and tax must be valid finite numbers")

    if amount < 0 or tax < 0:
        raise HTTPException(status_code=400, detail="Amount and tax cannot be negative")
    if amount <= 0:
        raise HTTPException(status_code=400, detail="Enter what this cost")
    if amount > 100_000_000 or tax > 100_000_000:
        raise HTTPException(status_code=400, detail="That amount is unrealistically large")

    amount_m = money(amount)
    tax_m = money(tax)
    total_m = money(amount_m + tax_m)
    return amount_m, tax_m, total_m


def bill_to_employee_dict(db: Session, b: models.DBBill, include_chain: bool = False) -> Dict[str, Any]:
    """Serialize a bill for employee portal consumption with tenant isolation."""
    submitter = None
    if b.submitted_by:
        submitter = db.query(models.DBEmployee).filter(
            models.DBEmployee.id == b.submitted_by,
            models.DBEmployee.client_id == b.client_id,
        ).first()

    order = None
    if b.purchase_order_id:
        order = db.query(models.DBPurchaseOrder).filter(
            models.DBPurchaseOrder.id == b.purchase_order_id,
            models.DBPurchaseOrder.client_id == b.client_id,
        ).first()

    row = {
        "id": b.id,
        "number": b.number,
        "vendor_name": b.vendor_name or "",
        "issue_date": b.issue_date or "",
        "due_date": b.due_date or "",
        "amount": b.amount or 0.0,
        "tax_amount": b.tax_amount or 0.0,
        "total": b.total or 0.0,
        "amount_paid": b.amount_paid or 0.0,
        "status": b.status or "Draft",
        "category": b.category or "general",
        "reference": b.reference or "",
        "notes": b.notes or "",
        "approval_status": b.approval_status or "none",
        "current_step": b.current_approval_step or 0,
        "rejection_reason": b.rejection_reason or "",
        "submitted_by": b.submitted_by,
        "submitted_by_name": employee_name(submitter) if submitter else "",
        "job_id": b.job_id,
        "job_name": job_label_for(db, b.job_id),
        "purchase_order_id": b.purchase_order_id,
        "purchase_order_number": order.number if order else "",
        "purchase_order_total": (order.total or 0.0) if order else 0.0,
        "over_order": bool(order and money(b.total or 0) > money(order.total or 0) + 0.005),
        "created_at": b.created_at or "",
    }
    if include_chain:
        row["chain"] = get_approval_chain_history("bill", b.id, db)
    return row


def employee_bill_or_404(db: Session, emp: models.DBEmployee, bill_id: int) -> models.DBBill:
    """Retrieve a bill ensuring tenant ownership."""
    if not emp:
        raise HTTPException(status_code=401, detail="Employee authentication required")
    bill = db.query(models.DBBill).filter(
        models.DBBill.id == bill_id,
        models.DBBill.client_id == emp.client_id,
    ).first()
    if not bill:
        raise HTTPException(status_code=404, detail="Bill not found")
    return bill


# -------------------------------------------------------------------------
# LEAVE & ENTITLEMENTS
# -------------------------------------------------------------------------

def working_days_between(
    start_date: Any,
    end_date: Any,
    settings: Optional[models.DBAttendanceSettings] = None,
    holidays: Any = (),
) -> float:
    """Calculate working days between two dates under tenant attendance rules.

    `holidays` are YYYY-MM-DD dates the business has marked off: they are not working days even on a weekday."""
    start = _parse_date(start_date) if isinstance(start_date, str) else start_date
    end = _parse_date(end_date) if isinstance(end_date, str) else end_date

    if isinstance(start, datetime):
        start = start.date()
    if isinstance(end, datetime):
        end = end.date()

    if not start or not end or end < start:
        return 0.0

    raw = getattr(settings, "working_days", None) if settings else None
    allowed_days = parse_working_days(raw or DEFAULT_WORKING_DAYS)

    days = 0
    cursor = start
    while cursor <= end:
        if cursor.isoweekday() in allowed_days and cursor.isoformat() not in holidays:
            days += 1
        cursor += timedelta(days=1)
    return float(days)


def leave_balance_for(db: Session, emp: models.DBEmployee, for_year: Optional[int] = None, leaves=None) -> Dict[str, float]:
    """Calculate leave entitlement and remaining balance bounded to the calendar year.
    `leaves` is the person's leave requests when the caller has already read them (any years: only this one counts)."""
    if not emp:
        return {
            "annual_total": 0.0, "annual_taken": 0.0, "annual_pending": 0.0, "annual_remaining": 0.0,
            "sick_total": 0.0, "sick_taken": 0.0, "sick_pending": 0.0, "sick_remaining": 0.0,
        }

    year = for_year or datetime.now().year
    year_prefix = f"{year}-"

    if leaves is None:
        leaves = db.query(models.DBLeaveRequest).filter(
            models.DBLeaveRequest.employee_id == emp.id,
            models.DBLeaveRequest.client_id == emp.client_id,
            models.DBLeaveRequest.start_date.like(f"{year_prefix}%"),
        ).all()
    else:
        leaves = [l for l in leaves if l.client_id == emp.client_id and (l.start_date or "").startswith(year_prefix)]

    def taken(kind: str, statuses: tuple) -> float:
        return round(sum(float(l.days or 0) for l in leaves if l.leave_type == kind and l.status in statuses), 2)

    annual_total = float(emp.annual_leave_entitlement if emp.annual_leave_entitlement is not None else 25.0)
    sick_total = float(emp.sick_leave_entitlement if emp.sick_leave_entitlement is not None else 10.0)
    # A company that accrues leave month by month: the year's credits so far, carried-over days included.
    from app.services.leave_accrual import totals as accrued
    ledger = accrued(db, emp, year)
    if ledger is not None:
        annual_total, sick_total = ledger["annual"], ledger["sick"]

    annual_taken = taken("annual", ("approved",))
    annual_pending = taken("annual", ("pending",))
    sick_taken = taken("sick", ("approved",))
    sick_pending = taken("sick", ("pending",))

    return {
        "annual_total": annual_total,
        "annual_taken": annual_taken,
        "annual_pending": annual_pending,
        "annual_remaining": round(max(0.0, annual_total - annual_taken - annual_pending), 2),
        "sick_total": sick_total,
        "sick_taken": sick_taken,
        "sick_pending": sick_pending,
        "sick_remaining": round(max(0.0, sick_total - sick_taken - sick_pending), 2),
    }


def leave_approvers(db: Session, client_id: int, employee_id: int) -> list:
    """Who may decide this person's leave, by the rule the decision itself applies: they hold the leave right and are
    either above the person in the reporting line or HR (who manage people)."""
    from app.core.permissions import employee_can
    from app.services.approvals import build_approval_chain, holders_of
    above = {step["employee_id"] for step in build_approval_chain(employee_id, client_id, db) if step["employee_id"]}
    return [e.id for e in holders_of(db, client_id, "leave.approve", exclude=[employee_id])
            if e.id in above or employee_can(e, "people.manage")]


def decide_leave(
    db: Session,
    client_id: int,
    leave: models.DBLeaveRequest,
    action: str,
    approver: str,
    request: Any = None,
) -> Dict[str, str]:
    """Approve or reject a leave request within the entitlement, with tenant isolation."""
    if not leave:
        raise HTTPException(status_code=404, detail="Leave request not found")

    if leave.client_id != client_id:
        raise HTTPException(status_code=403, detail="Access denied to this leave request")

    action_clean = (action or "").strip().lower()
    if action_clean not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Action must be 'approve' or 'reject'")
    if leave.status != "pending":
        raise HTTPException(status_code=409, detail=f"This request has already been {leave.status}")

    if action_clean == "approve":
        emp = db.query(models.DBEmployee).filter(
            models.DBEmployee.id == leave.employee_id,
            models.DBEmployee.client_id == client_id,
        ).first()

        if emp:
            try:
                leave_year = int(str(leave.start_date)[:4]) if leave.start_date else datetime.now().year
            except ValueError:
                leave_year = datetime.now().year
            balance = leave_balance_for(db, emp, for_year=leave_year)
            leave_days = float(leave.days or 0)

            if leave.leave_type == "annual":
                available = balance["annual_total"] - balance["annual_taken"]
                if leave_days > available:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Approving this would exceed annual entitlement ({balance['annual_total']:g} days, {available:g} available)",
                    )
            elif leave.leave_type == "sick":
                available = balance["sick_total"] - balance["sick_taken"]
                if leave_days > available:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Approving this would exceed sick entitlement ({balance['sick_total']:g} days, {available:g} available)",
                    )

    leave.status = "approved" if action_clean == "approve" else "rejected"
    leave.approved_by = approver or "HR"
    leave.decided_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    leave_type_label = (leave.leave_type or "leave").title()
    db.add(models.DBNotification(
        client_id=client_id,
        employee_id=leave.employee_id,
        title=f"Leave Request {leave.status.title()}",
        message=f"Your {leave_type_label} leave request for {leave.start_date} to {leave.end_date} has been {leave.status}.",
        type="success" if leave.status == "approved" else "warning",
    ))

    log_audit(
        db,
        client_id=client_id,
        action=f"leave_{leave.status}",
        entity_type="leave",
        entity_id=leave.id,
        entity_name=f"{leave.leave_type} ({leave.days}d)",
        details=f"Employee ID: {leave.employee_id}",
        request=request,
        user_type="employee",
        user_name=approver or "HR",
    )

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to save leave decision")

    return {"message": f"Leave {leave.status}", "status": leave.status}


# -------------------------------------------------------------------------
# GEOLOCATION & SITE GEOFENCING
# -------------------------------------------------------------------------

def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate distance in meters between two coordinates using Haversine formula."""
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (math.sin(dlat / 2) ** 2) + (
        math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * (math.sin(dlng / 2) ** 2)
    )
    # Clamp to [0.0, 1.0] to eliminate domain errors
    a = max(0.0, min(1.0, a))
    return 2 * 6371000 * math.asin(math.sqrt(a))


def check_clock_in_location(db: Session, client_id: int, settings: Optional[models.DBAttendanceSettings], lat: Any, lng: Any) -> None:
    """Refuse a clock-in the company's location rules do not allow.

    `require_location`: the clock-in must carry coordinates. Not `allow_remote`: the coordinates must also fall inside the
    office's circle or a project site's, since a person clocking in from anywhere else is working remotely. A company
    that never saved attendance settings is not held to either."""
    if settings is None:
        return                      # attendance never set up for this company: nothing has been required of anybody
    require = True if settings.require_location is None else bool(settings.require_location)
    remote = True if settings.allow_remote is None else bool(settings.allow_remote)
    try:
        point = (float(lat), float(lng)) if lat and lng else None
    except (TypeError, ValueError):
        point = None
    if point is not None and not (math.isfinite(point[0]) and math.isfinite(point[1])):
        point = None
    if point is None:
        if require or not remote:
            raise HTTPException(status_code=400, detail="Your location is needed to clock in. Allow location access and try again.")
        return
    if remote:
        return
    office_set = bool(settings and settings.office_lat and settings.office_lng)
    at_office = office_set and distance_m(settings.office_lat, settings.office_lng, *point) <= float(settings.geofence_radius or 0)
    site, _ = site_for_point(db, client_id, *point)
    if not (at_office or site):
        if not office_set and not db.query(models.DBSiteGeofence.id).filter(models.DBSiteGeofence.client_id == client_id).first():
            raise HTTPException(status_code=400, detail="Remote clock-in is off, but no office or site location has been set to check against. Ask HR to set one.")
        raise HTTPException(status_code=400, detail="You are not at the office or on a project site. Remote clock-in is switched off.")


def job_lock_places(db: Session, client_id: int, emp: models.DBEmployee, settings) -> Tuple[list, list]:
    """Where this person may clock in: [(name, lat, lng, radius, job or None)] - the office, and the fence of each site they
    are assigned to, or of every site for somebody on no particular site - and the assigned sites with no fence yet."""
    places = []
    if settings is not None and settings.office_lat and settings.office_lng:
        places.append((settings.office_name or "the office", settings.office_lat, settings.office_lng,
                       float(settings.geofence_radius or 200.0), None))
    allowed = accessible_job_ids_for(db, emp)
    jobs = {j.id: j for j in db.query(models.DBJob).filter(models.DBJob.client_id == client_id).all()}
    fenced = set()
    for g in db.query(models.DBSiteGeofence).filter(models.DBSiteGeofence.client_id == client_id).all():
        if not g.lat or not g.lng or g.job_id not in jobs:
            continue
        fenced.add(g.job_id)
        if allowed is None or g.job_id in allowed:
            j = jobs[g.job_id]
            places.append((("%s %s" % (j.number or "", j.name or "")).strip(), g.lat, g.lng, float(g.radius_m or 300.0), j))
    unfenced = [jobs[i] for i in (allowed or []) if i in jobs and i not in fenced]
    return places, unfenced


def _say_distance(metres: float) -> str:
    return ("%.1f km" % (metres / 1000.0)) if metres >= 1000 else ("%d m" % metres)


def job_lock_refuse(db, client_id, emp, why, lat=0.0, lng=0.0, accuracy=0.0, distance=None, nearest="", ip="", device=""):
    """Written down before it is refused: the refusal rolls the request back, and HR needs to see it was tried."""
    db.add(models.DBClockRefusal(client_id=client_id, employee_id=emp.id, lat=lat or 0.0, lng=lng or 0.0, accuracy=accuracy or 0.0,
                                 distance_m=distance, nearest=nearest, reason=why[:300], ip_address=ip, device_info=(device or "")[:200]))
    db.commit()
    raise HTTPException(status_code=403, detail=why)


# WHERE A CLOCK IS PRESSED. Staff clock in and out from the Y ERP app on an Android phone, or from the website on an iPhone
# (which has no app) with Face ID - never from the website on a computer or an Android phone. People who clock in anywhere
# are not held to it, and nor is the Master's own clock (services/master_clock.py). An iPhone is told by its browser's own
# description, which anybody can imitate: the lock that counts is the Face ID passkey, which only an iPhone can set up.
_IOS_AGENT = ("iphone", "ipad", "ipod")
WEB_CLOCK_REFUSAL = ("Clocking in and out is not on the website. Use the Y ERP app on your Android phone, or this website on "
                     "your iPhone with Face ID.")


def is_ios_browser(request) -> bool:
    agent = (request.headers.get("user-agent") or "").lower() if request is not None else ""
    return any(k in agent for k in _IOS_AGENT)


def refuse_web_clock(request, emp) -> None:
    """403 for a clock-in or clock-out (or its Face ID code) sent from the website on anything but an iPhone."""
    from app.core.app_limits import channel_of
    if clocks_anywhere(emp) or channel_of(request) == "app" or is_ios_browser(request):
        return
    raise HTTPException(status_code=403, detail=WEB_CLOCK_REFUSAL)


# Where a clock-in from anywhere says it was, when the phone gave no place of its own.
ANYWHERE_LABEL = "Anywhere (travelling)"


def clocks_anywhere(emp) -> bool:
    """Whoever clocks in and out wherever they are, with nothing checked: no Site Lock, no location, no approved phone. The
    people who travel (HR's "Clock in anywhere", on the Job Lock tab) and the Master's own record. Their punches are still
    written down with whatever position the phone gave."""
    return bool(emp is not None and (getattr(emp, "job_lock_exempt", False) or getattr(emp, "is_master", False)))


def job_lock_check(db, client_id, emp, settings, lat, lng, accuracy=None, ip="", device="", mock=False):
    """Job Lock, on the server where a phone cannot talk its way past it. Returns (the site they are on, or None; anything
    worth a second look). Refuses a clock-in with no position, with a position too unsure to trust, or outside every place
    this person may clock in. Nobody is locked out by a set-up not finished: with no fence to check against the clock-in
    goes through and says so, and HR sees it in Job Lock."""
    if settings is not None and settings.job_lock is False:
        return None, ""
    if clocks_anywhere(emp):
        return None, ""
    if mock:
        # The phone itself says its position is being supplied by a mock-location app. Refused and written down, like
        # any other turned-away clock-in, so HR sees it was tried.
        try:
            at = (float(lat or 0.0), float(lng or 0.0))
        except (TypeError, ValueError):
            at = (0.0, 0.0)
        job_lock_refuse(db, client_id, emp, "Your phone says its location is being faked by a mock-location app. Turn that off and try again.",
                        at[0], at[1], accuracy if isinstance(accuracy, (int, float)) else 0.0, ip=ip, device=device)
    places, unfenced = job_lock_places(db, client_id, emp, settings)
    if not places:
        return None, "No site location set to check against"
    try:
        point = (float(lat), float(lng)) if lat and lng else None
    except (TypeError, ValueError):
        point = None
    if point is not None and not (math.isfinite(point[0]) and math.isfinite(point[1])):
        point = None
    if point is None:
        job_lock_refuse(db, client_id, emp, "Your location is needed to clock in. Turn on location for this app and try again.", ip=ip, device=device)
    try:
        sure = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        sure = None
    limit = float((settings.max_gps_accuracy if settings is not None else None) or 150.0)
    if sure is not None and sure > limit:
        job_lock_refuse(db, client_id, emp, "Your phone could only place you to within %d m. Step outside, wait a moment and try again." % sure,
                        point[0], point[1], sure, ip=ip, device=device)
    best = None
    for name, plat, plng, radius, job in places:
        d = distance_m(plat, plng, *point)
        if d <= radius and (best is None or d < best[0]):
            best = (d, job)
    flags = []
    if sure is None:
        flags.append("No GPS accuracy reported")
    elif sure <= 1:
        flags.append("GPS accuracy too perfect (%.1f m): possible fake location" % sure)
    if best is not None:
        return best[1], "; ".join(flags)
    if unfenced:
        # Their own site has no fence, so nothing says they are not on it. Let through, and shown to HR.
        flags.append("Outside every fence, but %s has no location set" % (unfenced[0].name or "their site"))
        return None, "; ".join(flags)
    nearest = min(places, key=lambda p: distance_m(p[1], p[2], *point))
    away = distance_m(nearest[1], nearest[2], *point)
    other, _ = site_for_point(db, client_id, *point)
    if other is not None:
        why = "You are at %s, which is not one of your sites. Ask HR to add you to it." % (other.name or "another site")
    else:
        why = "You are %s from %s. You can only clock in at your own site." % (_say_distance(away), nearest[0])
    job_lock_refuse(db, client_id, emp, why, point[0], point[1], sure or 0.0, round(away, 1), nearest[0], ip, device)


def same_device_flag(db, client_id, emp_id, device_id, today) -> str:
    """Two people clocking in from one phone on one day: often a friend punching for somebody who is not there."""
    if not device_id:
        return ""
    other = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client_id, models.DBAttendance.date == today,
                                                 models.DBAttendance.device_id == device_id, models.DBAttendance.employee_id != emp_id).first()
    if other is None:
        return ""
    who = db.query(models.DBEmployee).filter(models.DBEmployee.id == other.employee_id).first()
    return "Same phone as %s today" % (("%s %s" % (who.first_name or "", who.last_name or "")).strip() if who else "someone else")


def clock_out_place(db, client_id, emp, settings, att):
    """(name, lat, lng, radius) where this shift has to be clocked out - the site or the office it was clocked in at - or
    None when anywhere will do: Site Lock off, somebody who clocks in anywhere, or a clock-in let through with no fence to
    check it against."""
    if att is None or (settings is not None and settings.job_lock is False) or clocks_anywhere(emp):
        return None
    if att.job_id:
        g = db.query(models.DBSiteGeofence).filter(models.DBSiteGeofence.client_id == client_id,
                                                   models.DBSiteGeofence.job_id == att.job_id).first()
        if g is not None and g.lat and g.lng:
            j = db.query(models.DBJob).filter(models.DBJob.id == att.job_id).first()
            name = ("%s %s" % (j.number or "", j.name or "")).strip() if j else "your site"
            return (name, g.lat, g.lng, float(g.radius_m or 300.0))
        return None
    if (att.check_type or "") == "office" and settings is not None and settings.office_lat and settings.office_lng:
        return (settings.office_name or "the office", settings.office_lat, settings.office_lng, float(settings.geofence_radius or 200.0))
    return None


def clock_out_check(db, client_id, emp, settings, att, lat, lng, accuracy=None, ip="", device="") -> str:
    """A shift is clocked out where it was clocked in: at the same site's fence, or the office. Refused anywhere else, with
    no position, or with one too unsure to trust - and written down, like a refused clock-in. Where anywhere will do (see
    clock_out_place) it goes through as before, with anything worth a second look returned."""
    place = clock_out_place(db, client_id, emp, settings, att)
    if place is None:
        return clock_out_flag(db, client_id, emp, settings, lat, lng)
    try:
        point = (float(lat), float(lng)) if lat and lng else None
    except (TypeError, ValueError):
        point = None
    if point is not None and not (math.isfinite(point[0]) and math.isfinite(point[1])):
        point = None
    if point is None:
        job_lock_refuse(db, client_id, emp, "Clock-out: your location is needed to clock out. Turn on location for this app and try again.",
                        ip=ip, device=device)
    try:
        sure = float(accuracy) if accuracy is not None else None
    except (TypeError, ValueError):
        sure = None
    limit = float((settings.max_gps_accuracy if settings is not None else None) or 150.0)
    if sure is not None and sure > limit:
        job_lock_refuse(db, client_id, emp, "Clock-out: your phone could only place you to within %d m. Step outside, wait a moment and try again." % sure,
                        point[0], point[1], sure, ip=ip, device=device)
    away = distance_m(place[1], place[2], *point)
    if away <= place[3]:
        return ""
    job_lock_refuse(db, client_id, emp, "Clock-out: you clocked in at %s, so clock out there. You are %s from it." % (place[0], _say_distance(away)),
                    point[0], point[1], sure or 0.0, round(away, 1), place[0], ip, device)


def clock_out_flag(db, client_id, emp, settings, lat, lng) -> str:
    """Clocking out is never refused - nobody is held on the clock - but leaving from somewhere else is shown to HR."""
    if (settings is not None and settings.job_lock is False) or clocks_anywhere(emp):
        return ""
    places, unfenced = job_lock_places(db, client_id, emp, settings)
    if not places or unfenced:
        return ""
    try:
        point = (float(lat), float(lng)) if lat and lng else None
    except (TypeError, ValueError):
        point = None
    if point is None:
        return "Clocked out with no location"
    if any(distance_m(p[1], p[2], *point) <= p[3] for p in places):
        return ""
    away = min(distance_m(p[1], p[2], *point) for p in places)
    return "Clocked out %s from site" % _say_distance(away)


def site_for_point(
    db: Session,
    client_id: int,
    lat: Any,
    lng: Any,
) -> Tuple[Optional[models.DBJob], Optional[float]]:
    """Return (job, distance_meters) for the nearest site whose circle the point is inside."""
    if lat is None or lng is None:
        return None, None

    try:
        user_lat = float(lat)
        user_lng = float(lng)
    except (ValueError, TypeError):
        return None, None
    if not (math.isfinite(user_lat) and math.isfinite(user_lng)):
        return None, None

    best_fence = None
    best_dist: Optional[float] = None
    nearest_dist: Optional[float] = None

    fences = db.query(models.DBSiteGeofence).filter(
        models.DBSiteGeofence.client_id == client_id
    ).all()

    for g in fences:
        if g.lat is None or g.lng is None:
            continue
        # Skip unconfigured dummy fences
        if g.lat == 0.0 and g.lng == 0.0:
            continue

        d = distance_m(g.lat, g.lng, user_lat, user_lng)
        nearest_dist = d if nearest_dist is None else min(nearest_dist, d)
        radius = float(g.radius_m or 300.0)

        if d <= radius and (best_dist is None or d < best_dist):
            best_fence, best_dist = g, d

    if not best_fence:
        return None, round(nearest_dist, 1) if nearest_dist is not None else None

    job = db.query(models.DBJob).filter(
        models.DBJob.id == best_fence.job_id,
        models.DBJob.client_id == client_id,
    ).first()

    return job, round(best_dist, 1) if best_dist is not None else None


# -------------------------------------------------------------------------
# ROLE-BASED PROJECT ACCESS (RBAC)
# -------------------------------------------------------------------------

GLOBAL_PROJECT_ROLES = {
    "owner",
    "head_projects",
    "executive",
    "planning_billing",
    "accounts",
    "finance",
}

# A person's access role (permission_role) and org role (role) are set
# independently, so each of these is matched against both.
PROJECT_MANAGER_ROLES = {"project_manager", "manager"}
CREW_LEAD_ROLES = {"team_lead", "manager", "construction", "supervisor"}

MAX_REPORT_DEPTH = 8


def all_report_ids_for(db: Session, emp: models.DBEmployee) -> Set[int]:
    """Everyone below this employee in the reporting line, however many levels down."""
    found: Set[int] = set()
    frontier = [emp.id]
    held = primed_staff(db, emp.client_id)
    for _ in range(MAX_REPORT_DEPTH):
        if not frontier:
            break
        rows = [(e.id,) for boss in frontier for e in held["reports"].get(boss, []) if e.status not in GONE_STATUSES] \
            if held is not None else db.query(models.DBEmployee.id).filter(
            models.DBEmployee.client_id == emp.client_id,
            models.DBEmployee.reports_to.in_(frontier),
            or_(models.DBEmployee.status.is_(None), models.DBEmployee.status.notin_(GONE_STATUSES)),
        ).all()
        frontier = [r[0] for r in rows if r[0] != emp.id and r[0] not in found]
        found.update(frontier)
    return found


def accessible_job_ids_for(db: Session, emp: models.DBEmployee) -> Optional[Set[int]]:
    """Determine the job IDs an employee is authorized to access based on their role.

    Returns:
        - None: Unrestricted (sees all tenant projects).
        - Set[int]: Authorized job IDs.
        - set() (empty set): No project access (no employee).
    """
    if not emp:
        return set()

    role = (getattr(emp, "permission_role", "") or "staff").lower()
    org_role = (getattr(emp, "role", "") or "employee").lower()
    roles = {role, org_role}

    # 1. Global visibility: Executive / Finance / Head of Projects / Owner
    # Every site is its own right ("sites.all"), held by every access level that has billing, reports or all bills - except
    # the site QS (Deputy Manager Q.S., Jr. QS), who works on the sites HR puts them on.
    if roles & GLOBAL_PROJECT_ROLES or employee_can(emp, "sites.all"):
        return None

    allowed_job_ids: Set[int] = set()

    # 2. Directly assigned sites
    held = primed_staff(db, emp.client_id)      # the chart reads everybody's sites at once
    assigned_rows = [(j,) for j in held["sites"].get(emp.id, ())] if held is not None else db.query(models.DBEmployeeSite.job_id).filter(
        models.DBEmployeeSite.employee_id == emp.id,
        models.DBEmployeeSite.client_id == emp.client_id,
    ).all()
    for row in assigned_rows:
        allowed_job_ids.add(row[0])
    # Nobody assigned to a site is not restricted to none: "assigned to nothing"
    # and "allowed everything" are different answers, and treating them alike
    # would lock every existing employee out of every job.

    # 3. Project Managers: Include projects where manager_id == emp.id
    if roles & PROJECT_MANAGER_ROLES:
        managed_jobs = [(j,) for j in held["manages"].get(emp.id, ())] if held is not None else db.query(models.DBJob.id).filter(
            models.DBJob.client_id == emp.client_id,
            models.DBJob.manager_id == emp.id,
        ).all()
        for j in managed_jobs:
            allowed_job_ids.add(j[0])

    # 4. Team Leads / Supervisors: Include sites assigned to anyone below them,
    # not just their direct crew
    if roles & CREW_LEAD_ROLES:
        report_ids = all_report_ids_for(db, emp)
        if report_ids:
            crew_sites = [(j,) for r in report_ids for j in held["sites"].get(r, ())] if held is not None else db.query(models.DBEmployeeSite.job_id).filter(
                models.DBEmployeeSite.employee_id.in_(report_ids),
                models.DBEmployeeSite.client_id == emp.client_id,
            ).all()
            for row in crew_sites:
                allowed_job_ids.add(row[0])

    if not allowed_job_ids and not assigned_rows:
        return None
    return allowed_job_ids


def employee_can_access_job(db: Session, emp: models.DBEmployee, job_id: int) -> bool:
    """Validate whether an employee can access a specific job."""
    if job_id is None:
        return True
    allowed = accessible_job_ids_for(db, emp)
    if allowed is None:
        exists = db.query(models.DBJob.id).filter(
            models.DBJob.id == job_id,
            models.DBJob.client_id == emp.client_id,
        ).first()
        return bool(exists)
    return job_id in allowed


def filter_jobs_for_employee(query, emp: models.DBEmployee, db: Session):
    """Apply the role-based filter to an existing SQLAlchemy DBJob query."""
    allowed = accessible_job_ids_for(db, emp)
    if allowed is not None:
        if not allowed:
            return query.filter(models.DBJob.id == -1)
        return query.filter(models.DBJob.id.in_(allowed))
    return query
