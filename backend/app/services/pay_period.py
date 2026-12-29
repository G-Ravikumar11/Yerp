"""Which days a month's payroll covers: the calendar month, or a cycle such as the 26th to the 25th.

A pay month is named after the month it ends in: with a start day of 26, December 2026 is 26 November to 25 December.

The start day can change, so it is kept as dated changes: [{"from_month", "start_day", "first_start"}]. A month takes
the last change at or before it, and months before the first change are calendar months, so changing the start day never
moves a month already paid. `first_start` is the first day of the month the change begins with: it is where the old
cycle and the new one are joined, so that no day is left out and none already on a payslip is counted twice.
"""
import calendar
import json
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from app import models
from app.core.dates import _parse_date
from app.services import payroll_month

KEY = "payroll_pay_periods"
DONE_KEY = "payroll_cycle_done"        # the last month drafted by itself for a company whose month is not the calendar's
LAST_START_DAY = 28                    # every month has a 28th
MONTHS_BACK, MONTHS_AHEAD = 3, 2       # how far around today's pay month a change may begin
SETTLING_DAYS = 10                     # a month that ended this recently is still the one being worked on


def _setting(db, client_id, key):
    return db.query(models.DBSettings).filter(models.DBSettings.client_id == client_id, models.DBSettings.key == key).first()


def put_setting(db, client_id, key, value):
    row = _setting(db, client_id, key)
    if row:
        row.value = value
    else:
        db.add(models.DBSettings(client_id=client_id, key=key, value=value))


def read_setting(db, client_id, key):
    row = _setting(db, client_id, key)
    return (row.value or "") if row else ""


def changes(db, client_id):
    """The company's changes of start day, oldest first."""
    try:
        rows = json.loads(read_setting(db, client_id, KEY) or "[]")
        return sorted(({"from_month": str(r["from_month"]), "start_day": int(r["start_day"]), "first_start": str(r["first_start"])}
                       for r in rows), key=lambda r: r["from_month"])
    except (TypeError, ValueError, KeyError):
        return []


def shift(month, by):
    n = int(month[:4]) * 12 + int(month[5:7]) - 1 + by
    return "%04d-%02d" % (n // 12, n % 12 + 1)


def rule_for(rows, month):
    """The change that applies to a month, or None for a plain calendar month."""
    found = None
    for r in rows:
        if r["from_month"] <= month:
            found = r
    return found


def cycle(month, start_day):
    """(first day, last day) of a pay month whose days start on `start_day`, as dates."""
    year, mon = int(month[:4]), int(month[5:7])
    if start_day <= 1:
        return date(year, mon, 1), date(year, mon, calendar.monthrange(year, mon)[1])
    before = shift(month, -1)
    return date(int(before[:4]), int(before[5:7]), start_day), date(year, mon, start_day - 1)


def bounds_in(rows, month):
    """(first day, last day) of a pay month under these changes, as dates."""
    rule = rule_for(rows, month)
    start, end = cycle(month, rule["start_day"] if rule else 1)
    if rule and rule["from_month"] == month:
        start = _parse_date(rule["first_start"]) or start
    return start, end


def bounds(db, client_id, month):
    start, end = bounds_in(changes(db, client_id), month)
    return start.isoformat(), end.isoformat()


def month_containing(rows, day):
    """The pay month a day falls in; the later one where a new cycle was started inside the month before it."""
    month = day.strftime("%Y-%m")
    return shift(month, 1) if bounds_in(rows, shift(month, 1))[0] <= day else month


def last_finished(rows, today):
    """The latest pay month whose last day is over."""
    month = today.strftime("%Y-%m")
    return month if bounds_in(rows, month)[1] < today else shift(month, -1)


def as_dict(rows, month):
    start, end = bounds_in(rows, month)
    return {"month": month, "period_start": start.isoformat(), "period_end": end.isoformat(), "days": (end - start).days + 1}


def _closed_months(db, client_id):
    M = models.DBPayrollMonth
    return [m for (m,) in db.query(M.month).filter(M.client_id == client_id, M.status != payroll_month.DRAFT).all()]


def choices(db, client_id, today):
    """The months a change may begin with: none already approved, or before one that is."""
    now = month_containing(changes(db, client_id), today)
    closed = max(_closed_months(db, client_id), default="")
    return [m for m in (shift(now, n) for n in range(-MONTHS_BACK, MONTHS_AHEAD + 1)) if m > closed]


def overview(db, client_id, today=None):
    """What the Payroll screen needs: the start day now, any change still to come, and the dates of the months around today."""
    today = today or datetime.now().date()
    rows = changes(db, client_id)
    now = month_containing(rows, today)
    rule = rule_for(rows, now)
    allowed = choices(db, client_id, today)
    drafts = {payroll_month.month_of(e, s, p) for e, s, p in db.query(
        models.DBPayslip.period_end, models.DBPayslip.period_start, models.DBPayslip.pay_date).filter(
        models.DBPayslip.client_id == client_id, models.DBPayslip.status != "Void").all()}
    return {
        "start_day": rule["start_day"] if rule else 1,
        "upcoming": [r for r in rows if r["from_month"] > now],
        "months": [as_dict(rows, shift(now, n)) for n in range(1, -7, -1)],
        "working_month": month_containing(rows, today - timedelta(days=SETTLING_DAYS)),
        "can_start_from": allowed,
        # The first month being worked on, so its drafts can follow the new dates; else the one running now.
        "suggested_from": next((m for m in allowed if m in drafts), now if now in allowed else (allowed[0] if allowed else "")),
    }


def plan(db, client_id, start_day, from_month, first_start="", today=None):
    """What a change would do, checked: the new list of changes and the dates of its first two months.

    With no `first_start` the first month runs its full cycle, unless that would leave out days after the month before,
    or count days again that an earlier month's payslips already cover: it then starts the day after those."""
    today = today or datetime.now().date()
    try:
        start_day = int(start_day)
    except (TypeError, ValueError):
        start_day = 0
    if not 1 <= start_day <= LAST_START_DAY:
        raise HTTPException(status_code=400, detail="Choose a start day from 1 to %d." % LAST_START_DAY)
    month = payroll_month.clean_month(from_month)
    allowed = choices(db, client_id, today)
    if month not in allowed:
        closed = max(_closed_months(db, client_id), default="")
        if month <= closed:
            raise HTTPException(status_code=409, detail="Payroll for %s is already approved, so the pay period can only change for a month after it." % closed)
        raise HTTPException(status_code=400, detail="Choose a month from %s to %s." % (allowed[0], allowed[-1]) if allowed
                            else "There is no open month to change yet.")
    kept = [r for r in changes(db, client_id) if r["from_month"] < month]
    joined = bounds_in(kept, shift(month, -1))[1] + timedelta(days=1)          # the day after the month before
    start, end = cycle(month, start_day)
    earliest, latest = min(start, joined), joined
    P = models.DBPayslip
    paid_to = max((_parse_date(e) for (e,) in db.query(P.period_end).filter(
        P.client_id == client_id, P.status != "Void", P.period_end < month + "-01").all() if _parse_date(e or "")), default=None)
    if first_start:
        first = _parse_date(first_start)
        if not first:
            raise HTTPException(status_code=400, detail="The first day must be a date, like 2026-11-26.")
        if not earliest <= first <= latest:
            raise HTTPException(status_code=400, detail="The first day must be from %s to %s: later would leave days nobody is paid for."
                                % (earliest.strftime("%d-%m-%Y"), latest.strftime("%d-%m-%Y")))
    else:
        first = earliest
        if paid_to and paid_to >= first:
            first = min(paid_to + timedelta(days=1), latest)
    if first > end:
        raise HTTPException(status_code=400, detail="%s would end before it starts. Begin with the month after it." % month)
    rows = kept + [{"from_month": month, "start_day": start_day, "first_start": first.isoformat()}]
    return {"changes": rows, "first": as_dict(rows, month), "next": as_dict(rows, shift(month, 1)),
            "earliest": earliest.isoformat(), "latest": latest.isoformat(),
            "overlaps": bool(paid_to and paid_to >= first)}


def save(db, client_id, start_day, from_month, first_start="", today=None):
    done = plan(db, client_id, start_day, from_month, first_start, today)
    put_setting(db, client_id, KEY, json.dumps(done["changes"]))
    return done


def off_dates(rows, month, slips):
    """The month's draft payslips made for other dates than its pay period, once the company has set one."""
    if not rule_for(rows, month):
        return []
    want = tuple(d.isoformat() for d in bounds_in(rows, month))
    return [p for p in slips if p.status == "Draft" and not p.sent and (p.pay_frequency or "monthly") == "monthly"
            and (p.period_start, p.period_end) != want]
