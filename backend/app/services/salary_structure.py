"""The salary structure: what a month's pay is made of, kept by HR in the database.

A company lists its components once - Basic is 40% of the monthly salary, Conveyance 10%, PF 12% - and every payslip made
afterwards gets its own lines worked out from that list and saved on it. Nothing is recalculated when a payslip is viewed
or downloaded, and changing the structure never touches a payslip already issued.

The earnings always add up to the salary on the employee's record, for the days paid. One of them (Spcl allowance, unless
HR chooses another) is the balance: whatever the others leave. A list with no balance gets a line for the difference, so a
component left blank can never quietly cut somebody's pay.
"""
from app import models
from app.core.currency import money
from app.services import statutory

# What a company starts with, taken from the office's own payslip sheet: name, kind, basis, percent, where it counts.
# HRA has no formula there, so it is typed by HR on a payslip that needs it; Spcl allowance is what the rest leave.
DEFAULT_COMPONENTS = (
    ("Basic", "earning", "percent", 40.0, "basic"),
    ("HRA", "earning", "manual", 0.0, "allowance"),
    ("Conveyance", "earning", "percent", 10.0, "allowance"),
    ("Medical allowance", "earning", "percent", 20.0, "allowance"),
    ("Spcl allowance", "earning", "balance", 0.0, "allowance"),
    ("PF", "deduction", "percent", 12.0, "pf"),
)
SEEDED_KEY = "salary_structure_seeded"
SEEDED = "2"                   # "1" is a list from before there was a balance: see give_balance_all
REST_NAME = "Special allowance"
ROUNDING = 1.0                 # rupees: percentages that make 100 can still miss the salary by paise
KINDS = ("earning", "deduction")
BASES = ("percent", "manual", "balance")
COUNTS_AS = {"earning": ("basic", "allowance"), "deduction": ("pf", "esi", "other")}


def default_counts_as(kind):
    return "allowance" if kind == "earning" else "other"


def ensure_structure(db, client_id):
    """Gives a company the starting list the first time it is needed, and never again: a company that removes
    everything is left with nothing rather than having the list put back."""
    mark = db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client_id, models.DBSettings.key == SEEDED_KEY).first()
    if mark:
        return
    for order, (name, kind, basis, percent, counts_as) in enumerate(DEFAULT_COMPONENTS, start=1):
        db.add(models.DBPayComponent(client_id=client_id, name=name, kind=kind, basis=basis, percent=percent,
                                     counts_as=counts_as, sort_order=order, is_active=True))
    db.add(models.DBSettings(client_id=client_id, key=SEEDED_KEY, value=SEEDED))
    db.flush()


def give_balance_all():
    """Once for each company whose list is from before there was a balance: its special allowance, left to be typed on
    every payslip and so usually nothing, becomes the rest of the salary. Run at start-up."""
    from app.db import SessionLocal
    with SessionLocal() as db:
        for mark in db.query(models.DBSettings).filter(models.DBSettings.key == SEEDED_KEY, models.DBSettings.value != SEEDED).all():
            earnings = [c for c in components(db, mark.client_id, active_only=True) if c.kind == "earning"]
            typed = [c for c in earnings if c.basis == "manual" and c.name.strip().lower().startswith(("spcl", "special", "spl"))]
            if typed and percent_total(earnings) < 100 and not any(c.basis == "balance" for c in earnings):
                typed[0].basis = "balance"
            mark.value = SEEDED
        db.commit()


def percent_total(rows):
    """What the active earnings worked out as a percentage come to."""
    return round(sum(c.percent or 0 for c in rows if c.kind == "earning" and c.basis == "percent" and c.is_active), 4)


def components(db, client_id, active_only=False):
    query = db.query(models.DBPayComponent).filter(models.DBPayComponent.client_id == client_id)
    if active_only:
        query = query.filter(models.DBPayComponent.is_active.is_(True))
    return query.order_by(models.DBPayComponent.sort_order, models.DBPayComponent.id).all()


def _is_seeded(db, client_id):
    return db.query(models.DBSettings.id).filter(
        models.DBSettings.client_id == client_id, models.DBSettings.key == SEEDED_KEY).first() is not None


def _earned(amount, kind, factor):
    """An earning's monthly amount over the share of the month the person is paid for."""
    return money(amount * factor) if kind == "earning" and factor < 1 else amount


def structure_lines(db, client_id, emp, preview=False, factor=1.0, typed=None):
    """The lines a new payslip gets for this employee, or None when the structure does not apply to them: it is worked out
    from a monthly salary, so somebody paid by the hour or the week is paid the way they always were.

    `preview` only reads: a company that has no list yet is shown the starting one without it being saved.
    `factor` is the fraction of the month's working days the person is paid for (see services.lop): the earnings come to that
    fraction of the salary, and the statutory lines follow from them. `typed` is {component id: amount} for the components
    HR types by hand; they are the amounts paid, not reduced, and come out of the balance."""
    if (emp.salary or 0) <= 0 or (emp.pay_frequency or "monthly") != "monthly":
        return None
    if preview and not _is_seeded(db, client_id):
        parts = [(None, *c) for c in DEFAULT_COMPONENTS]
    else:
        if not preview:
            ensure_structure(db, client_id)
        parts = [(c.id, c.name, c.kind, c.basis, c.percent or 0.0, c.counts_as or default_counts_as(c.kind))
                 for c in components(db, client_id, active_only=True)]
    if not parts:
        return None
    lines = []
    for cid, name, kind, basis, percent, counts_as in parts:
        if basis == "percent":
            amount = _earned(money(emp.salary * percent / 100.0), kind, factor)
        else:
            amount = money((typed or {}).get(cid) or 0) if basis == "manual" else 0.0
        lines.append({"component_id": cid, "name": name, "kind": kind, "basis": basis, "percent": percent, "counts_as": counts_as,
                      "amount": amount, "sort_order": 0})
    lines = _with_balance(lines, money(emp.salary * factor))
    for order, line in enumerate(lines, start=1):
        line["sort_order"] = order
    return apply_statutory(lines, emp)


def _with_balance(lines, payable):
    """The earnings made up to `payable`, the salary for the days paid: by the balance, or by a line of its own where the
    list has none."""
    earnings = [l for l in lines if l["kind"] == "earning"]
    rest = money(max(payable - sum(l["amount"] for l in earnings), 0.0))
    balance = next((l for l in earnings if l["basis"] == "balance"), None)
    if balance is not None:
        balance["amount"] = rest
    elif rest >= ROUNDING:
        # With no earnings listed at all the salary is all basic pay, as it is for a company with no list.
        name, counts_as = (REST_NAME, "allowance") if earnings else ("Basic", "basic")
        at = lines.index(earnings[-1]) + 1 if earnings else 0
        lines.insert(at, {"component_id": None, "name": name, "kind": "earning", "basis": "balance", "percent": 0.0,
                          "counts_as": counts_as, "amount": rest, "sort_order": 0})
    return lines


def refilled(db, client_id, emp, lines, factor):
    """A payslip's lines worked out again from the structure as it is now, keeping the amounts typed by hand on them."""
    typed = {l.component_id: l.amount for l in lines if l.component_id and l.basis == "manual"}
    return structure_lines(db, client_id, emp, factor=factor, typed=typed)


def _set(line, key, value):
    if isinstance(line, dict):
        line[key] = value
    else:
        setattr(line, key, value)


def apply_statutory(lines, emp, extra_gross=0.0, create=True):
    """PF and ESI are set by law, not by a percentage HR types, so they are worked out last, from what the earnings came to.

    In order: the earnings lines are resolved first (Basic, HRA, the allowances); the Basic they make and the gross -
    those earnings plus `extra_gross`, the overtime and bonus on top - are then handed to the statutory calculator, which
    gives PF (12% of the basic to 15,000) and ESI (0.75% of the gross, for a salary of 21,000 or less). Those lines' amounts
    are set from that, whatever percent they carry, and a person's own switches (pf_enabled, esi_enabled) turn them off.
    `create` also adds a PF or ESI line to a structure that has none when the law asks for one; `lines` may be dicts
    (a new payslip) or a payslip's own lines."""
    earnings = [l for l in lines if _get(l, "kind") == "earning"]
    basic = sum(float(_get(l, "amount") or 0) for l in earnings if _get(l, "counts_as") == "basic")
    gross = sum(float(_get(l, "amount") or 0) for l in earnings) + float(extra_gross or 0)
    pf, _epf, _eps = statutory.provident_fund(emp, basic)
    esi, _employer_esi = statutory.state_insurance(emp, gross)
    for counts_as, name, amount in (("pf", "PF", pf), ("esi", "ESI", esi)):
        own = [l for l in lines if _get(l, "kind") == "deduction" and _get(l, "counts_as") == counts_as]
        for l in own:
            _set(l, "amount", amount)
            _set(l, "basis", "manual")          # not a percentage of anything HR can change
        if not own and create and amount > 0:
            lines.append({"component_id": None, "name": name, "kind": "deduction", "basis": "manual", "percent": 0.0,
                          "counts_as": counts_as, "amount": amount, "sort_order": len(lines) + 1})
    return lines


def _get(line, key):
    return line[key] if isinstance(line, dict) else getattr(line, key)


def line_totals(lines):
    """The payslip's own totals that a set of lines adds up to."""
    out = {"basic_salary": 0.0, "allowances": 0.0, "retirement": 0.0, "insurance": 0.0, "other_deductions": 0.0}
    for line in lines:
        amount, kind, counts = float(_get(line, "amount") or 0), _get(line, "kind"), _get(line, "counts_as")
        if kind == "earning":
            out["basic_salary" if counts == "basic" else "allowances"] += amount
        else:
            out[{"pf": "retirement", "esi": "insurance"}.get(counts, "other_deductions")] += amount
    return {k: money(v) for k, v in out.items()}


def attach_lines(ps, emp, lines):
    """Gives a payslip its own lines, replacing any it had."""
    ps.lines = [models.DBPayslipLine(client_id=ps.client_id, employee_id=emp.id, **{k: v for k, v in line.items()})
                for line in lines]
