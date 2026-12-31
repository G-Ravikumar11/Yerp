"""The salary structure: what a month's pay is made of, kept by HR in the database.

A company lists its components once - Basic is 40% of the monthly salary, Conveyance 10%, PF 12% - and every payslip made
afterwards gets its own lines worked out from that list and saved on it. Nothing is recalculated when a payslip is viewed
or downloaded, and changing the structure never touches a payslip already issued.

The earnings always add up to the salary on the employee's record, for the days paid. One of them (Spcl allowance, unless
HR chooses another) is the balance: whatever the others leave. A list with no balance gets a line for the difference, so a
component left blank can never quietly cut somebody's pay.

HR may give one person a structure of their own (DBEmployeePayPart), used instead of the company's list from then on. A
payslip can also carry add-ons and deductions for that month alone: they are on top of the salary, or off it, and are not
part of anybody's structure.
"""
from fastapi import HTTPException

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
OWN_BASES = ("percent", "fixed", "balance")     # how a part of a person's own structure is worked out
ONCE = "once"                                   # the basis of an add-on or deduction for one payslip alone
MAX_PARTS = 30
# What a payslip and the register already have a place for, so a part of the same name would be counted into it.
TAKEN_NAMES = {"pf": "PF", "esi": "ESI", "prof tax": "Prof Tax", "professional tax": "Prof Tax", "tds": "TDS", "tds deduction": "TDS",
               "bonus": "Bonus", "overtime": "Overtime", "reimbursement": "Reimbursement", "salary advance": "Salary Advance",
               "standing deduction": "Standing Deduction"}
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


def parts_of(db, client_id, emp_ids, preview=False):
    """{employee id: the parts their salary is made of}, their own or the company's, in two reads for any number of people.
    A part is (component id, name, kind, basis, percent, counts_as, fixed amount)."""
    if preview and not _is_seeded(db, client_id):
        company = [(None, *c, 0.0) for c in DEFAULT_COMPONENTS]
    else:
        if not preview:
            ensure_structure(db, client_id)
        company = [(c.id, c.name, c.kind, c.basis, c.percent or 0.0, c.counts_as or default_counts_as(c.kind), 0.0)
                   for c in components(db, client_id, active_only=True)]
    E, own = models.DBEmployeePayPart, {}
    ids = [i for i in emp_ids if i]
    if ids:
        for r in db.query(E).filter(E.client_id == client_id, E.employee_id.in_(ids)).order_by(E.sort_order, E.id).all():
            own.setdefault(r.employee_id, []).append(
                (None, r.name, r.kind, r.basis, r.percent or 0.0, r.counts_as or default_counts_as(r.kind), r.amount or 0.0))
    return {i: own.get(i, company) for i in emp_ids}


def structure_lines(db, client_id, emp, preview=False, factor=1.0, typed=None, extras=(), parts=None, rules=None):
    """The lines a new payslip gets for this employee, or None when the structure does not apply to them: it is worked out
    from a monthly salary, so somebody paid by the hour or the week is paid the way they always were.

    `preview` only reads: a company that has no list yet is shown the starting one without it being saved.
    `factor` is the fraction of the month's working days the person is paid for (see services.lop): the earnings come to that
    fraction of the salary, and the statutory lines follow from them. `typed` is {component id: amount} for the components
    HR types by hand; they are the amounts paid, not reduced, and come out of the balance. `extras` (clean_extras) are for
    this payslip alone, on top. `parts` is the person's own entry of parts_of, when the caller has read them for many.
    `rules` are the statutory rules of the pay month (statutory_rules.for_month)."""
    if (emp.salary or 0) <= 0 or (emp.pay_frequency or "monthly") != "monthly":
        return None
    if parts is None:
        emp_id = getattr(emp, "id", None)
        parts = parts_of(db, client_id, [emp_id], preview=preview)[emp_id]
    if not parts:
        return None
    lines = []
    for cid, name, kind, basis, percent, counts_as, fixed in parts:
        if basis == "percent":
            amount = _earned(money(emp.salary * percent / 100.0), kind, factor)
        elif basis == "fixed":
            amount = _earned(money(fixed), kind, factor)
        else:
            amount = money((typed or {}).get(cid) or 0) if basis == "manual" else 0.0
        lines.append({"component_id": cid, "name": name, "kind": kind, "basis": basis, "percent": percent, "counts_as": counts_as,
                      "amount": amount, "sort_order": 0})
    lines = _with_balance(lines, money(emp.salary * factor)) + [once_line(x) for x in extras]
    for order, line in enumerate(lines, start=1):
        line["sort_order"] = order
    return apply_statutory(lines, emp, rules=rules)


def once_line(extra):
    """An add-on or deduction for one payslip, as one of its lines."""
    return {"component_id": None, "name": extra["name"], "kind": extra["kind"], "basis": ONCE, "percent": 0.0,
            "counts_as": default_counts_as(extra["kind"]), "amount": extra["amount"], "sort_order": 0}


def extras_on(lines):
    """The add-ons and deductions a payslip carries for its month alone."""
    return [{"name": _get(l, "name"), "kind": _get(l, "kind"), "amount": _get(l, "amount") or 0.0} for l in lines if _get(l, "basis") == ONCE]


def _clean_name(value, what):
    name = " ".join(str(value or "").split())
    if not name or len(name) > 60:
        raise HTTPException(status_code=400, detail="Give %s a name of up to 60 characters." % what)
    if name.lower() in TAKEN_NAMES:
        raise HTTPException(status_code=400, detail="%s already has a place of its own on the payslip. Use another name." % TAKEN_NAMES[name.lower()])
    return name


def _clean_number(value, what, top):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="%s must be a number." % what)
    if not 0 <= number <= top:                     # also refuses not-a-number
        raise HTTPException(status_code=400, detail="%s must be from 0 to %s." % (what, format(top, ",.0f")))
    return number


def clean_extras(rows):
    """The add-ons and deductions HR typed for one payslip, checked. A row with nothing in it is left out."""
    out = []
    if rows is not None and not isinstance(rows, list):
        raise HTTPException(status_code=400, detail="Send the add-ons and deductions as a list.")
    for r in rows or []:
        r = r if isinstance(r, dict) else {}
        if not str(r.get("name") or "").strip() and not r.get("amount"):
            continue
        kind = r.get("kind")
        if kind not in KINDS:
            raise HTTPException(status_code=400, detail="Say whether it is an add-on or a deduction.")
        name = _clean_name(r.get("name"), "each add-on and deduction")
        amount = money(_clean_number(r.get("amount"), name, 10000000))
        if amount <= 0:
            raise HTTPException(status_code=400, detail="Give %s an amount." % name)
        out.append({"name": name, "kind": kind, "amount": amount})
    if len(out) > MAX_PARTS:
        raise HTTPException(status_code=400, detail="At most %d add-ons and deductions on one payslip." % MAX_PARTS)
    return out


def clean_parts(rows, salary):
    """A person's own structure as HR sent it, checked against their monthly salary: the parts share it out and never pass it."""
    if not isinstance(rows, list) or not rows:
        raise HTTPException(status_code=400, detail="Give the salary at least one earning.")
    if len(rows) > MAX_PARTS:
        raise HTTPException(status_code=400, detail="At most %d parts." % MAX_PARTS)
    out, seen = [], set()
    for r in rows:
        r = r if isinstance(r, dict) else {}
        name, kind, basis = _clean_name(r.get("name"), "each part"), r.get("kind", "earning"), r.get("basis", "percent")
        if name.lower() in seen:
            raise HTTPException(status_code=400, detail="%s is there twice." % name)
        seen.add(name.lower())
        if kind not in KINDS or basis not in OWN_BASES:
            raise HTTPException(status_code=400, detail="%s must be an earning or a deduction, worked out as a percentage, a fixed amount or the rest." % name)
        if basis == "balance" and kind != "earning":
            raise HTTPException(status_code=400, detail="Only an earning can be the rest of the salary.")
        out.append({"name": name, "kind": kind, "basis": basis,
                    "percent": _clean_number(r.get("percent"), "%s's percentage" % name, 100) if basis == "percent" else 0.0,
                    "amount": money(_clean_number(r.get("amount"), name, 10000000)) if basis == "fixed" else 0.0,
                    "counts_as": "other" if kind == "deduction" else "basic" if r.get("counts_as") == "basic" else "allowance"})
    earnings = [p for p in out if p["kind"] == "earning"]
    if not any(p["counts_as"] == "basic" for p in earnings):
        raise HTTPException(status_code=400, detail="Mark one of the earnings as basic pay: PF is worked on it.")
    if sum(1 for p in earnings if p["basis"] == "balance") > 1:
        raise HTTPException(status_code=400, detail="Only one part can take the rest of the salary.")
    total = sum(money(salary * p["percent"] / 100.0) + p["amount"] for p in earnings)
    if total > salary + ROUNDING:
        raise HTTPException(status_code=400, detail="The earnings come to %s, more than the salary of %s. Lower one of them; for something on top of the salary, use an add-on for the month."
                            % (format(total, ",.2f"), format(salary, ",.2f")))
    return out


def save_own(db, client_id, emp_id, parts):
    """Puts a person's own structure in place of any they had; none puts them back on the company's list."""
    E = models.DBEmployeePayPart
    db.query(E).filter(E.client_id == client_id, E.employee_id == emp_id).delete(synchronize_session=False)
    for order, p in enumerate(parts, start=1):
        db.add(E(client_id=client_id, employee_id=emp_id, sort_order=order, **p))
    db.flush()


def person_structure(db, client_id, emp):
    """What a person's salary is made of, for HR to change: their own parts, or the company's as a start."""
    E = models.DBEmployeePayPart
    own = db.query(E.id).filter(E.client_id == client_id, E.employee_id == emp.id).first() is not None
    parts = [{"name": name, "kind": kind, "basis": "fixed" if basis == "manual" else basis, "percent": percent, "amount": fixed, "counts_as": counts_as}
             for _cid, name, kind, basis, percent, counts_as, fixed in parts_of(db, client_id, [emp.id], preview=True)[emp.id]
             if counts_as not in ("pf", "esi")]
    if not any(p["kind"] == "earning" for p in parts):
        parts.insert(0, {"name": "Basic", "kind": "earning", "basis": "balance", "percent": 0.0, "amount": 0.0, "counts_as": "basic"})
    on = lambda flag: getattr(emp, flag, None) is not False
    return {"employee_id": emp.id, "name": ("%s %s" % (emp.first_name or "", emp.last_name or "")).strip(), "own": own, "salary": emp.salary or 0.0,
            "monthly": (emp.pay_frequency or "monthly") == "monthly", "parts": parts,
            "pf_enabled": on("pf_enabled"), "esi_enabled": on("esi_enabled"), "pt_enabled": on("pt_enabled")}


def _with_balance(lines, payable):
    """The earnings made up to `payable`, the salary for the days paid: by the balance, or by a line of its own where the
    list has none."""
    earnings = [l for l in lines if l["kind"] == "earning"]
    # Fixed amounts set for a higher salary than the one now on the record give way, the last first: the pay is the salary.
    over = money(sum(l["amount"] for l in earnings) - payable)
    for l in reversed([l for l in earnings if l["basis"] == "fixed"]):
        if over <= 0:
            break
        cut = min(l["amount"], over)
        l["amount"], over = money(l["amount"] - cut), money(over - cut)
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


def refilled(db, client_id, emp, lines, factor, rules=None, parts=None):
    """A payslip's lines worked out again from the structure as it is now, keeping the amounts typed by hand on them and the
    add-ons and deductions of the month."""
    typed = {l.component_id: l.amount for l in lines if l.component_id and l.basis == "manual"}
    return structure_lines(db, client_id, emp, factor=factor, typed=typed, extras=extras_on(lines), parts=parts, rules=rules)


def made_of(lines):
    """What a payslip's pay is made of, to tell whether the structure has changed since: its parts, without the law's and the
    month's own. A fixed part has no percentage to go by, so its amount is told instead."""
    return sorted((_get(l, "name"), _get(l, "kind"), _get(l, "basis"), round(_get(l, "percent") or 0.0, 4),
                   _get(l, "counts_as") or default_counts_as(_get(l, "kind")), money(_get(l, "amount") or 0.0) if _get(l, "basis") == "fixed" else 0.0)
                  for l in lines if _get(l, "basis") != ONCE and _get(l, "counts_as") not in ("pf", "esi"))


def _set(line, key, value):
    if isinstance(line, dict):
        line[key] = value
    else:
        setattr(line, key, value)


def apply_statutory(lines, emp, extra_gross=0.0, create=True, rules=None):
    """PF and ESI are set by law, not by a percentage HR types, so they are worked out last, from what the earnings came to.

    In order: the earnings lines are resolved first (Basic, HRA, the allowances); the Basic they make and the gross -
    those earnings plus `extra_gross`, the overtime and bonus on top - are then handed to the statutory calculator, which
    gives PF and ESI by the `rules` of the pay month (rates, limits: services.statutory). Those lines' amounts
    are set from that, whatever percent they carry, and a person's own switches (pf_enabled, esi_enabled) turn them off.
    `create` also adds a PF or ESI line to a structure that has none when the law asks for one; `lines` may be dicts
    (a new payslip) or a payslip's own lines."""
    earnings = [l for l in lines if _get(l, "kind") == "earning"]
    basic = sum(float(_get(l, "amount") or 0) for l in earnings if _get(l, "counts_as") == "basic")
    gross = sum(float(_get(l, "amount") or 0) for l in earnings) + float(extra_gross or 0)
    pf, _epf, _eps = statutory.provident_fund(emp, basic, gross, rules)
    esi, _employer_esi = statutory.state_insurance(emp, gross, rules)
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
