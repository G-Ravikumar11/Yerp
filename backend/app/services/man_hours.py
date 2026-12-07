"""The company website's live man-hours counter: every hour our employees have worked, from the first record on, still
running for anyone at work right now - 10 people at work for 8 hours add 80.

The owner's rules: counted from the first record; a lost-time injury does NOT start it again (the Safety page keeps its
own since-the-last-injury figure, services/safety_hours.py). For now (8 Dec 2026) it counts our employees' attendance -
at a site or in the office - and nothing else; it is to count labour later.

`worked_hours` is the one place the figure comes from. To count labour, change it and nothing else: the endpoint and the
website only read its two numbers.
"""
from datetime import datetime

from app import models

DEFAULT_CAP = 10.0      # hours a forgotten clock-out may run before it stops counting (as the auto clock-out does)


def worked_hours(db, client_id, now=None):
    """{"hours": man-hours worked up to `now`, "working_now": how many people's time is still running}.

    A finished day counts its hours; a day still open today counts from its clock-in to now (up to the auto clock-out);
    an open day from before today counts what it holds."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    settings = db.query(models.DBAttendanceSettings.auto_clockout_hours).filter(
        models.DBAttendanceSettings.client_id == client_id).scalar()
    cap = float(settings or DEFAULT_CAP)
    A = models.DBAttendance
    hours, working = 0.0, 0
    for on, clock_in, clock_out, done in db.query(A.date, A.clock_in, A.clock_out, A.total_hours).filter(
            A.client_id == client_id, A.date <= today).all():
        done = float(done or 0)
        if on != today or clock_out or not clock_in:
            hours += max(0.0, done)
            continue
        try:
            started = datetime.strptime("%s %s" % (today, clock_in[:8]), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                started = datetime.strptime("%s %s" % (today, clock_in[:5]), "%Y-%m-%d %H:%M")
            except ValueError:
                hours += max(0.0, done)
                continue
        so_far = min(max(0.0, (now - started).total_seconds() / 3600), cap)
        hours += max(so_far, done)
        working += 1 if 0 < so_far < cap else 0
    return {"hours": hours, "working_now": working}
