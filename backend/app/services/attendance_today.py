"""Who is in today. The cards on Attendance and the people they open are both read from here, so they cannot disagree."""
from datetime import datetime

from app import models
from app.core.permissions import clocks_in
from app.services.attendance_sites import asked_site
from app.services.employee_portal import attendance_settings_for, is_working_day
from app.services.holidays import custom_holidays

NOT_IN = ("absent", "leave", "on_leave")      # a record that says so is not a clock-in


def _hours(rec, now):
    """A finished day's hours; for somebody still in, the time since they clocked in. None when the time cannot be read."""
    if rec.clock_out:
        return float(rec.total_hours or 0)
    try:
        started = datetime.strptime("%s %s" % (rec.date, rec.clock_in[:8]), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None
    return max(0.0, (now - started).total_seconds() / 3600)


def today_board(db, client_id, site="", now=None):
    """{date, holiday, weekly_off, people}: everybody at work for the business (or on one site), each `counted` once:
    present, absent, elsewhere (on this site, clocked in at another), off (a holiday or the weekly day off) or exempt
    (keeps no attendance: the MD). `leave` names the approved leave of somebody not in, who is still among the absent."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    E, A, L = models.DBEmployee, models.DBAttendance, models.DBLeaveRequest
    staff = db.query(E).filter(E.client_id == client_id, E.status.in_(["active", "onboarding"])).all()
    records = {r.employee_id: r for r in db.query(A).filter(A.client_id == client_id, A.date == today).all()}
    # Present = clocked in today, late or not, still in or gone home.
    came = {i for i, r in records.items() if r.clock_in and (r.status or "") not in NOT_IN}
    at = asked_site(db, client_id, site)
    here = {i for i in came if at.here(records[i])} if at else came
    if at:
        staff = [e for e in staff if e.id in at.posted or e.id in here]
    holidays = custom_holidays(db, client_id, today, today)
    working = is_working_day(attendance_settings_for(db, client_id), now.date())
    leave = {i: (kind or "leave").replace("_", " ").strip().capitalize() for i, kind in db.query(L.employee_id, L.leave_type).filter(
        L.client_id == client_id, L.status == "approved", L.start_date <= today, L.end_date >= today).all()}
    people = []
    for e in staff:
        if e.id in here:
            counted = "present"
        elif e.id in came:
            counted = "elsewhere"
        elif not clocks_in(e) or getattr(e, "is_master", False):
            counted = "exempt"
        elif today in holidays or not working:
            counted = "off"
        else:
            counted = "absent"
        name = leave.get(e.id, "") if counted == "absent" else ""
        people.append({"employee": e, "record": records.get(e.id), "counted": counted,
                       "leave": name + ("" if not name or "leave" in name.lower() else " leave"),
                       "hours_so_far": _hours(records[e.id], now) if e.id in came else None})
    return {"date": today, "holiday": holidays.get(today) or "", "weekly_off": not working, "people": people}
