"""The company website's live man-hours counter: every hour worked for us, from the first record on, still running for
the people at work right now - 10 people at work for 8 hours add 80.

The owner's rules: counted from the first record; a lost-time injury does NOT start it again (the Safety page keeps its
own since-the-last-injury figure, services/safety_hours.py). Since 9 Dec 2026 it counts two things, simply added (the
diaries' labour lines are gangs, never staff who clock in):
    our employees' attendance   at a site or in the office
    the site diaries' labour    each labour line's headcount x its hours, from every saved day, draft or signed off
Today's diary labour runs through the working day - from the company's work start, for each line's hours - so the
website counts it second by second rather than all at once when the diary is entered.

`worked_hours` is the one place the figure comes from: the endpoint and the website only read its two numbers.
"""
from datetime import datetime

from app import models

DEFAULT_CAP = 10.0      # hours a forgotten clock-out may run before it stops counting (as the auto clock-out does)
DEFAULT_START = "09:00"  # when the working day starts, where the company has not set it
LINE_HOURS = 8.0        # a diary labour line with no hours of its own


def worked_hours(db, client_id, now=None):
    """{"hours": man-hours worked up to `now`, "working_now": how many people's time is still running}.

    Attendance: a finished day counts its hours; a day still open today counts from its clock-in to now (up to the auto
    clock-out); an open day from before today counts what it holds. Diaries: see `_diary_hours`."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    settings = db.query(models.DBAttendanceSettings.auto_clockout_hours, models.DBAttendanceSettings.work_start).filter(
        models.DBAttendanceSettings.client_id == client_id).first()
    cap = float((settings and settings[0]) or DEFAULT_CAP)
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
    labour, gangs = _diary_hours(db, client_id, now, (settings and settings[1]) or DEFAULT_START)
    return {"hours": hours + labour, "working_now": working + gangs}


def _diary_hours(db, client_id, now, work_start):
    """(hours, heads at work now) from the site diaries' labour lines: a past day counts headcount x hours in full; today's
    lines count from the work start to now, up to their hours; a day still to come counts nothing."""
    today = now.strftime("%Y-%m-%d")
    try:
        start = datetime.strptime("%s %s" % (today, (work_start or DEFAULT_START)[:5]), "%Y-%m-%d %H:%M")
    except ValueError:
        start = datetime.strptime("%s %s" % (today, DEFAULT_START), "%Y-%m-%d %H:%M")
    since_start = max(0.0, (now - start).total_seconds() / 3600)
    D, L = models.DBSiteDiary, models.DBDiaryLabour
    hours, heads_now = 0.0, 0.0
    for on, heads, line_hours in db.query(D.diary_date, L.headcount, L.hours).join(L, L.site_diary_id == D.id).filter(
            D.client_id == client_id, D.diary_date <= today).all():
        heads = max(0.0, float(heads or 0))
        length = max(0.0, float(line_hours if line_hours is not None else LINE_HOURS))
        if (on or "")[:10] < today:
            hours += heads * length
            continue
        hours += heads * min(since_start, length)
        heads_now += heads if 0 < since_start < length else 0
    return hours, heads_now
