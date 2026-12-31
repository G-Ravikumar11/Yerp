"""The PF, ESI and professional tax rules a company's payslips are made on, by pay month.

What the government has set is in statutory.LAW. When it changes, or a company does something of its own (contributing
above the ceiling, say), HR writes the new rules here from the pay month they start with; every month takes the latest
at or before it, so a payslip already made and the months before keep the rules of their time.
"""
import copy
import json
from datetime import datetime

from fastapi import HTTPException

from app import models
from app.services import pay_period, payroll_month, statutory

KEY = "statutory_rules"
MONTHS_AHEAD = 12
_SEEN = "statutory_rules_of"           # the company's own, as read in this request
ABOVE = ("none", "employee", "both")


def own(db, client_id):
    """{from_month: rules} the company has written. Read once a request: a review works out every payslip on them."""
    seen = db.info.setdefault(_SEEN, {})
    if client_id not in seen:
        try:
            rows = json.loads(pay_period.read_setting(db, client_id, KEY) or "{}")
            seen[client_id] = {m: r for m, r in rows.items() if payroll_month.MONTH_RE.match(m)}
        except (TypeError, ValueError, AttributeError):
            seen[client_id] = {}
    return seen[client_id]


def _versions(db, client_id):
    """[(from month, rules, whether the company's own)], oldest first; the company's own in place of the law's of that month."""
    rows = {m: (m, r, False) for m, r in statutory.LAW}
    rows.update({m: (m, r, True) for m, r in own(db, client_id).items()})
    return [rows[m] for m in sorted(rows)]


def for_month(db, client_id, month):
    """The rules a pay month's payslips are worked out on."""
    found = statutory.BEFORE
    for start, rules, _own in _versions(db, client_id):
        if start <= (month or ""):
            found = rules
    return found


def for_period(db, client_id, period_end, period_start="", pay_date=""):
    return for_month(db, client_id, payroll_month.month_of(period_end, period_start, pay_date))


def _open_months(db, client_id, today):
    """The months new rules may start with: none approved already, up to a year ahead."""
    rows = pay_period.changes(db, client_id)
    now = pay_period.month_containing(rows, today)
    closed = max(pay_period._closed_months(db, client_id), default="")
    return [m for m in (pay_period.shift(now, n) for n in range(-pay_period.MONTHS_BACK, MONTHS_AHEAD + 1)) if m > closed]


def overview(db, client_id, today=None):
    """The rules in force for the pay month being worked on, every version, and where a change may start."""
    today = today or datetime.now().date()
    rows = pay_period.changes(db, client_id)
    from datetime import timedelta
    month = pay_period.month_containing(rows, today - timedelta(days=pay_period.SETTLING_DAYS))
    allowed = _open_months(db, client_id, today)
    versions = [{"from_month": "" if m == "0000-00" else m, "rules": r, "own": mine, "can_remove": mine and m in allowed}
                for m, r, mine in _versions(db, client_id)]
    return {"month": month, "rules": for_month(db, client_id, month), "versions": versions, "can_start_from": allowed,
            "suggested_from": month if month in allowed else (allowed[0] if allowed else ""),
            "states": [{"code": c, "name": statutory.PT_STATE_NAMES[c]} for c in statutory.PT_STATES]}


def _number(value, what, top):
    try:
        number = float(value if value not in (None, "") else 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="%s must be a number." % what)
    if not 0 <= number <= top:                         # also refuses not-a-number
        raise HTTPException(status_code=400, detail="%s must be from 0 to %s." % (what, format(top, ",.0f")))
    return round(number, 4)


def clean(raw, base):
    """The rules HR sent, checked; what they leave out is as in `base`."""
    raw = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(base)
    pf, esi = raw.get("pf") or {}, raw.get("esi") or {}
    money_top = 10000000
    for part, key, what, top in (
            ("pf", "employee", "The employee's PF", 100), ("pf", "employer", "The employer's PF", 100), ("pf", "max_wage", "The most PF counts", money_top),
            ("pf", "min_percent", "The least share of the gross", 100), ("pf", "eps", "The pension's share", 100),
            ("pf", "eps_max_wage", "The most the pension counts", money_top), ("esi", "employee", "The employee's ESI", 100),
            ("esi", "employer", "The employer's ESI", 100), ("esi", "salary_limit", "The ESI salary limit", money_top)):
        given = pf if part == "pf" else esi
        if key in given:
            out[part][key] = _number(given[key], what, top)
    if "above" in pf:
        if pf["above"] not in ABOVE:
            raise HTTPException(status_code=400, detail="Say who contributes above the PF maximum: nobody, the employee, or both.")
        out["pf"]["above"] = pf["above"]
    for part, given in (("pf", pf), ("esi", esi)):
        if "whole" in given:
            out[part]["whole"] = bool(given["whole"])
    if out["pf"]["eps"] > out["pf"]["employer"]:
        raise HTTPException(status_code=400, detail="The pension comes out of the employer's PF, so it cannot be more than it.")
    for state, slabs in (raw.get("pt") or {}).items():
        if state in statutory.PT_STATES:
            out["pt"][state] = _clean_slabs(slabs, statutory.PT_STATE_NAMES[state])
    return out


def _clean_slabs(slabs, state):
    if not isinstance(slabs, list) or not 1 <= len(slabs) <= 12:
        raise HTTPException(status_code=400, detail="Give %s from 1 to 12 professional tax slabs." % state)
    out, last = [], 0.0
    for i, slab in enumerate(slabs):
        limit, tax = (list(slab) + [None, None])[:2] if isinstance(slab, (list, tuple)) else (None, None)
        final = i == len(slabs) - 1
        limit = None if final else _number(limit, "%s: each slab's limit" % state, 10000000)
        if not final and limit <= last:
            raise HTTPException(status_code=400, detail="%s: each professional tax slab must go higher than the one before it." % state)
        out.append([limit, _number(tax, "%s: the tax a month" % state, 10000)])
        last = limit or last
    return out


def _keep(db, client_id, rows):
    pay_period.put_setting(db, client_id, KEY, json.dumps(rows))
    db.info.setdefault(_SEEN, {})[client_id] = rows


def _check_month(db, client_id, from_month, today):
    month = payroll_month.clean_month(from_month)
    allowed = _open_months(db, client_id, today or datetime.now().date())
    if month not in allowed:
        raise HTTPException(status_code=400, detail="Rules can start with a month from %s to %s: one already approved keeps the rules it was paid on."
                            % (allowed[0], allowed[-1]) if allowed else "There is no open month to change yet.")
    return month


def save(db, client_id, from_month, raw, today=None):
    """Keeps the rules from a pay month on, until the next version. Does not commit."""
    month = _check_month(db, client_id, from_month, today)
    rules = clean(raw, for_month(db, client_id, month))
    _keep(db, client_id, {**own(db, client_id), month: rules})
    return month, rules


def remove(db, client_id, from_month, today=None):
    """Takes a version of the company's own away, so its months go back to the one before it. Does not commit."""
    month = _check_month(db, client_id, from_month, today)
    if month not in own(db, client_id):
        raise HTTPException(status_code=404, detail="There are no rules of your own from that month.")
    _keep(db, client_id, {m: r for m, r in own(db, client_id).items() if m != month})
    return month


def in_words(rules):
    """The rules in a line, for the audit log."""
    pf, esi = rules["pf"], rules["esi"]
    return "PF %g%% + %g%% up to %s, at least %g%% of gross, above it: %s, pension %g%% up to %s; ESI %g%% + %g%% to a salary of %s; %s" % (
        pf["employee"], pf["employer"], format(pf["max_wage"], ",.0f") if pf["max_wage"] else "any", pf["min_percent"], pf["above"], pf["eps"],
        format(pf["eps_max_wage"], ",.0f") if pf["eps_max_wage"] else "any", esi["employee"], esi["employer"], format(esi["salary_limit"], ",.0f"),
        "; ".join("PT %s %s" % (s, ", ".join("%s: %g" % ("above" if l is None else format(l, ",.0f"), t) for l, t in slabs)) for s, slabs in sorted(rules["pt"].items())))
