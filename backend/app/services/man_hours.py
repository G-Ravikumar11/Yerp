"""The company website's live man-hours counter: every hour worked on our sites, from the first record on, still running
for anyone at work right now.

The owner's rules (8 Dec 2026): counted from the first record; a lost-time injury does NOT start it again (the Safety
page keeps its own since-the-last-injury figure, services/safety_hours.py); the hours are what that page counts -
contractors' labour from the site diaries and staff attendance tagged to a site - and, live, the time so far of staff
clocked in at a site today.

`worked_hours` is the one place the figure comes from. To count other hours (all labour, office staff), change it and
nothing else: the endpoint and the website only read its two numbers.
"""
from datetime import datetime

from app import models
from app.services.safety_hours import hours_by_day

DEFAULT_CAP = 10.0      # hours a forgotten clock-out may run before it stops counting (as the auto clock-out does)


def worked_hours(db, client_id, now=None):
    """{"hours": man-hours worked up to `now`, "working_now": how many people's time is still running}."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    hours = sum(a + b for a, b in hours_by_day(db, client_id).values())
    settings = db.query(models.DBAttendanceSettings.auto_clockout_hours).filter(
        models.DBAttendanceSettings.client_id == client_id).scalar()
    cap = float(settings or DEFAULT_CAP)
    A = models.DBAttendance
    working = 0
    for clock_in, done in db.query(A.clock_in, A.total_hours).filter(
            A.client_id == client_id, A.job_id.isnot(None), A.date == today,
            A.clock_in.isnot(None), A.clock_in != "", (A.clock_out.is_(None)) | (A.clock_out == "")).all():
        try:
            started = datetime.strptime("%s %s" % (today, clock_in[:8]), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                started = datetime.strptime("%s %s" % (today, clock_in[:5]), "%Y-%m-%d %H:%M")
            except ValueError:
                continue
        so_far = min(max(0.0, (now - started).total_seconds() / 3600), cap)
        hours += max(0.0, so_far - float(done or 0))     # hours_by_day already has whatever the open row holds
        working += 1 if so_far < cap else 0
    return {"hours": hours, "working_now": working}
