"""One person's attendance, day by day, over a pay month: when they came and left, the hours, and why a day has none.

The days off, the leave and the count at the end are payroll's own (services.lop), so what HR reads here is what the
payslip is made on.
"""
from collections import defaultdict
from datetime import datetime, timedelta

from app import models
from app.core.dates import _parse_date
from app.services import lop, pay_period
from app.services.attendance_sites import site_label
from app.services.employee_portal import attendance_settings_for, is_working_day, late_rule_for_reports, minutes_late
from app.services.holidays import custom_holidays

MONTHS_BACK = 11            # pay months offered before the one running now
CLOCKED = ("present", "absent", "leave", "holiday", "off", "unrecorded")


def _one_day(records):
    """A day's records as one: the first in, the last out and the hours of all of them. A day is nearly always one."""
    came = sorted((r for r in records if (r.status or "") != "absent" and r.clock_in), key=lambda r: r.clock_in)
    if not came:
        # Hours entered without times (a timesheet) are still a day worked, as payroll counts it.
        came = [r for r in records if (r.status or "") != "absent"]
    if not came:
        return None
    last = came[-1]
    return {"first": came[0], "clock_in": came[0].clock_in or "", "clock_out": last.clock_out or "",
            "hours": round(sum(r.total_hours or 0 for r in came), 2), "overtime": round(sum(r.overtime_hours or 0 for r in came), 2)}


def person_days(db, client_id, emp, month="", today=None):
    """{employee, month, months, days, counts, pay, payslip} for one pay month; the one being worked on when none is named."""
    today = today or datetime.now().date()
    rows = pay_period.changes(db, client_id)
    now = pay_period.month_containing(rows, today)
    month = month or pay_period.month_containing(rows, today - timedelta(days=pay_period.SETTLING_DAYS))
    start, end = pay_period.bounds_in(rows, month)
    settings = attendance_settings_for(db, client_id)
    rule = late_rule_for_reports(settings)
    holidays = custom_holidays(db, client_id, start.replace(month=1, day=1), end.replace(month=12, day=31))
    joined, left = _parse_date(emp.start_date or ""), _parse_date(emp.end_date or "")

    A, L, P = models.DBAttendance, models.DBLeaveRequest, models.DBPayslip
    by_day = defaultdict(list)
    for r in db.query(A).filter(A.client_id == client_id, A.employee_id == emp.id, A.date >= start.isoformat(), A.date <= end.isoformat()).all():
        by_day[r.date].append(r)
    leave_on = {}
    for r in db.query(L).filter(L.client_id == client_id, L.employee_id == emp.id, L.status == "approved",
                                L.start_date <= end.isoformat(), L.end_date >= start.isoformat()).all():
        a, b = _parse_date(r.start_date), _parse_date(r.end_date)
        while a and b and a <= b:
            leave_on.setdefault(a, (r.leave_type or "leave").replace("_", " ").strip().capitalize())
            a += timedelta(days=1)
    jobs = {r.job_id for rs in by_day.values() for r in rs if r.job_id}
    sites = {j.id: site_label(j) for j in db.query(models.DBJob).filter(models.DBJob.id.in_(jobs)).all()} if jobs else {}
    pay = lop.pay_days(db, client_id, emp, start.isoformat(), end.isoformat(), today=today, settings=settings, holidays=holidays)

    days, day = [], start
    while day <= end:
        iso, working = day.isoformat(), is_working_day(settings, day, holidays)
        got = _one_day(by_day.get(iso, ()))
        d = {"date": iso, "working": working, "kind": "", "label": "", "clock_in": "", "clock_out": "", "hours": 0.0, "overtime": 0.0,
             "late_minutes": 0, "no_clock_out": False, "site": "", "place": "", "note": ""}
        if got:
            first = got["first"]
            d.update(kind="present", clock_in=got["clock_in"], clock_out=got["clock_out"], hours=got["hours"], overtime=got["overtime"],
                     late_minutes=minutes_late(first, rule), no_clock_out=bool(got["clock_in"] and not got["clock_out"] and day < today),
                     site=sites.get(first.job_id, ""), place=first.location_label or "", note=(first.notes or "").strip(),
                     label=holidays.get(iso, "") or ("" if working else "Weekly off"))
        elif (joined and day < joined) or (left and day > left):
            d.update(kind="away", label="Before joining" if joined and day < joined else "After leaving")
        elif iso in holidays:
            d.update(kind="holiday", label=holidays[iso] or "Holiday")
        elif not working:
            d.update(kind="off", label="Weekly off")
        elif day in leave_on:
            d.update(kind="leave", label=leave_on[day] + ("" if "leave" in leave_on[day].lower() else " leave"))
        elif day >= today:
            d.update(kind="ahead", label="Not in yet" if day == today else "")
        else:
            # Somebody who has never clocked in is not kept by attendance, so payroll holds no day against them.
            d.update(kind="absent" if pay["tracked"] else "unrecorded", label="" if pay["tracked"] else "No record")
        days.append(d)
        day += timedelta(days=1)

    here = [d for d in days if d["kind"] == "present"]
    timed = [d for d in here if d["hours"] > 0]
    counts = {k: sum(1 for d in days if d["kind"] == k) for k in CLOCKED}
    counts.update(late=sum(1 for d in here if d["late_minutes"] > 0), no_clock_out=sum(1 for d in here if d["no_clock_out"]),
                  on_days_off=sum(1 for d in here if not d["working"]), hours=round(sum(d["hours"] for d in here), 2),
                  overtime=round(sum(d["overtime"] for d in here), 2),
                  average_hours=round(sum(d["hours"] for d in timed) / len(timed), 2) if timed else 0.0)
    slip = db.query(P).filter(P.client_id == client_id, P.employee_id == emp.id, P.status != "Void", P.period_start == start.isoformat(),
                              P.period_end == end.isoformat()).order_by(P.id.desc()).first()
    return {
        "employee": {"id": emp.id, "name": ("%s %s" % (emp.first_name or "", emp.last_name or "")).strip(), "job_title": emp.job_title or "",
                     "employee_id": emp.employee_id or ""},
        "month": month, "period_start": start.isoformat(), "period_end": end.isoformat(),
        "months": [pay_period.as_dict(rows, pay_period.shift(now, -n)) for n in range(MONTHS_BACK + 1)],
        "days": days, "counts": counts,
        # How payroll counts the month so far; not for somebody paid by the hour or the week.
        "pay": {k: pay[k] for k in ("working_days", "paid_days", "lop_days", "unpaid_leave", "excess_leave", "absent", "late_count", "late_penalty", "tracked")}
        if (emp.pay_frequency or "monthly") == "monthly" else None,
        # What the month's payslip pays, which HR may have corrected.
        "payslip": {"number": slip.number, "status": slip.status, "paid_days": slip.paid_days or 0.0, "working_days": slip.working_days}
        if slip and (slip.working_days or 0) > 0 else None,
    }
