"""HO QS budget control: how much of each live project's BOQ is budgeted, and what is left to give sub contractors.

A BOQ line's budget is the Budgeting tab's cost of one unit (services/budgeting.unit_costs). What a sub contractor is paid
for is its labour and its plant & other, so a line is

    Budgeted            labour + plant & other per unit is set (a work order can be held against it)
    Partially budgeted  it has budget items, but none of them is labour or plant & other (material only, say)
    Not budgeted        it has no budget items at all

Only lines with a quantity are applicable: a rate-only line is nothing until it has one (the same rule the Budgeting
tab follows). For each applicable line:

    approved            the BOQ's quantity and value (quantity x the client's rate, the line's amount)
    budgeted            the whole line once it is Budgeted (a per-unit budget covers every unit), else nothing
    remaining           approved - budgeted: what HO QS has still to budget
    contractor budget   labour + plant & other per unit x the BOQ quantity
    committed           what work orders already give against it - sent, approved, running, or closed at what was
                        billed; drafts, cancelled, rejected and amended orders are not counted, and an order being
                        amended counts once, through its revision
    available           BOQ quantity - committed quantity, and contractor budget - committed value

The lock is money: what all the work orders on a BOQ line come to may not pass its contractor budget, in any unit. A
contractor can be given the work in another unit than the BOQ's (the BOQ in km, the order in metres, a lump sum); such a
line counts in money only, and the line's quantity is then not known (`qty_known` false), so no quantity check is made on
it. A line for a whole heading shares its money among the heading's lines by their budgets, so one heading given at one
rate is never refused on one cheap line while the heading as a whole is within budget.

Nothing here is stored: it is worked out from the BOQ, the budget and the orders each time, so a budget item removed, an
order cancelled or a revision approved is followed on the next read. The work-order checks (subcontract_orders.wo_apply)
read the same rows, so the screens and the server never disagree.
"""
from app import models
from app.core.currency import inr, money

NOT_LIVE_JOBS = ("complete", "cancelled")           # as the Setup Check reads a live project
NOT_COMMITTED = ("DRAFT", "CANCELLED", "AMENDED", "REJECTED")
EPS = 0.0005

BUDGETED, PARTIAL, NONE = "Budgeted", "Partially budgeted", "Not budgeted"


def is_live(job):
    return job is not None and (job.status or "") not in NOT_LIVE_JOBS


def _q(v):
    return round(float(v or 0), 3)


def line_status(unit):
    if not unit:
        return NONE
    return BUDGETED if (unit["LABOUR"] + unit["OTHER"]) > 0 else PARTIAL


def value_shares(item, per_unit):
    """[(BOQ key, share of the line's money)]: all of one BOQ line, or a heading's lines shared out by what each is budgeted
    to cost (quantity x budget per unit); by quantity when any of them has no budget."""
    from app.services.boq import boq_shares_of
    shares = boq_shares_of(item)
    if len(shares) < 2:
        return shares
    weights = [share * (per_unit or {}).get(key, 0.0) for key, share in shares]
    whole = sum(weights)
    if whole <= 0 or any(w <= 0 for w in weights):
        return shares
    return [(key, w / whole) for (key, _), w in zip(shares, weights)]


def committed_by_line(db, client_id, job_id, exclude_order_id=None, per_unit=None, units=None, drafts=False):
    """{BOQ key: {"qty", "value", "mixed"}} given to sub contractors on the project's committed orders, the order being
    checked left out (it is weighed against what the others have left) - and the order it revises, which it stands for.
    `mixed`: some of it was given in another unit than the BOQ's, so its quantity is not known. With `drafts`, orders
    still being written count too (the BOQ picker shows what is allotted, so the same work is not drafted twice)."""
    from app.services.boq import boq_shares_of, same_unit
    O, I = models.DBSubcontractOrder, models.DBSubcontractItem
    skip = tuple(s for s in NOT_COMMITTED if s != "DRAFT") if drafts else NOT_COMMITTED
    orders = {o.id: o for o in db.query(O).filter(O.client_id == client_id, O.job_id == job_id, O.status.notin_(skip)).all()}
    if exclude_order_id:
        checked = db.query(O.supersedes_id).filter(O.id == exclude_order_id).scalar()
        orders.pop(exclude_order_id, None)
        if checked:
            orders.pop(checked, None)
    # An order being amended stays live until its revision is approved; the revision stands for it meanwhile.
    amended = {o.supersedes_id for o in orders.values() if o.supersedes_id}
    billed = {}
    out = {}
    for it in db.query(I).filter(I.order_id.in_(list(orders) or [0]), I.is_header.isnot(True)).all():
        order = orders[it.order_id]
        if order.id in amended:
            continue
        if order.status == "CLOSED":
            # A closed order gave the contractor only what it billed; the rest is free again.
            if order.id not in billed:
                from app.services.subcontract_rules import billed_qty_by_item
                billed[order.id] = billed_qty_by_item(db, order.id)
            qty = billed[order.id].get(it.id, 0.0)
            value = money(qty * (it.unit_rate or 0))
        else:
            qty, value = it.quantity or 0, it.total_amount or money((it.quantity or 0) * (it.unit_rate or 0))
        _add(out, it, qty, value, per_unit, units, same_unit, boq_shares_of)
    return out


def _add(out, it, qty, value, per_unit, units, same_unit, boq_shares_of):
    for key, share in boq_shares_of(it):
        g = out.setdefault(key, {"qty": 0.0, "value": 0.0, "mixed": False})
        if units is None or same_unit(it.uom, units.get(key)):
            g["qty"] += qty * share
        else:
            g["mixed"] = True
    for key, share in value_shares(it, per_unit):
        out.setdefault(key, {"qty": 0.0, "value": 0.0, "mixed": False})["value"] += value * share


def budget_lines(db, client_id, job_id, exclude_order_id=None):
    """Every applicable BOQ line of the project with its budget, what is committed and what is available."""
    from app.services.boq import boq_lines_of_job
    from app.services.budgeting import unit_costs
    lines = [l for l in boq_lines_of_job(db, client_id, job_id) if (l.quantity or 0) > 0]
    costs = unit_costs(db, client_id, job_id)
    per_unit_of = {k: (c["LABOUR"] + c["OTHER"]) for k, c in costs.items() if c}
    units = {l.key: l.uom for l in lines}
    committed = committed_by_line(db, client_id, job_id, exclude_order_id, per_unit_of, units)
    rows = []
    for l in lines:
        unit = costs.get(l.key)
        status = line_status(unit)
        qty = _q(l.quantity)
        value = money(l.amount if l.amount else (l.quantity or 0) * (l.rate or 0))
        per_unit = money((unit["LABOUR"] + unit["OTHER"]) if unit else 0.0)
        done = status == BUDGETED
        c = committed.get(l.key, {"qty": 0.0, "value": 0.0, "mixed": False})
        contractor_budget = money(per_unit * (l.quantity or 0))
        rows.append({
            "key": l.key, "item_no": l.item_no or "", "item_code": l.item_code or "", "description": (l.description or "").strip(), "unit": l.uom or "",
            "status": status, "approved_qty": qty, "approved_value": value,
            "budgeted_qty": qty if done else 0.0, "budgeted_value": value if done else 0.0,
            "remaining_qty": 0.0 if done else qty, "remaining_value": 0.0 if done else value,
            "budget_per_unit": per_unit, "contractor_budget": contractor_budget,
            "committed_qty": _q(c["qty"]), "committed_value": money(c["value"]),
            "available_qty": _q(qty - c["qty"]), "available_value": money(contractor_budget - c["value"]),
            "qty_known": not c["mixed"],
        })
    return rows


def summary(rows):
    approved = money(sum(r["approved_value"] for r in rows))
    budgeted = money(sum(r["budgeted_value"] for r in rows))
    full = len([r for r in rows if r["status"] == BUDGETED])
    part = len([r for r in rows if r["status"] == PARTIAL])
    none = len([r for r in rows if r["status"] == NONE])
    total = len(rows)
    return {"lines": total, "budgeted": full, "partial": part, "unbudgeted": none,
            "approved_value": approved, "budgeted_value": budgeted, "remaining_value": money(approved - budgeted),
            # Quantities are in each line's own unit, so they are added up per line only, never across lines.
            "completion_percent": round(full / total * 100, 1) if total else 100.0,
            "value_percent": round(budgeted / approved * 100, 1) if approved else (100.0 if not total else 0.0),
            "status": "No BOQ lines" if not total else ("Complete" if full == total else ("Not started" if full == 0 and part == 0 else "Incomplete"))}


def project_budget(db, client_id, job):
    rows = budget_lines(db, client_id, job.id)
    return {"job_id": job.id, "code": job.number or "", "name": job.name or "", "live": is_live(job), "summary": summary(rows), "lines": rows}


def live_projects(db, client_id):
    """Every live project with a BOQ, with its budget summary - for HO QS's dashboard and the Setup Check."""
    from app.services.boq import boq_of_job
    out = []
    for job in db.query(models.DBJob).filter(models.DBJob.client_id == client_id).order_by(models.DBJob.number, models.DBJob.id).all():
        if not is_live(job) or boq_of_job(db, client_id, job.id) is None:
            continue
        rows = budget_lines(db, client_id, job.id)
        out.append({"job_id": job.id, "code": job.number or "", "name": job.name or "", "summary": summary(rows)})
    return out


# ---- the work order checks -------------------------------------------------------------------------

def order_needs(db, order, per_unit=None, units=None):
    """{BOQ key: {"qty", "value", "mixed"}} this order gives, a line for a heading shared out over its lines (its money by
    their budgets). `mixed`: given in another unit than the BOQ's, so only its money is weighed."""
    from app.services.boq import boq_shares_of, same_unit
    out = {}
    for it in db.query(models.DBSubcontractItem).filter(models.DBSubcontractItem.order_id == order.id, models.DBSubcontractItem.is_header.isnot(True)).all():
        if not (it.item_description or "").strip():
            continue
        value = it.total_amount or money((it.quantity or 0) * (it.unit_rate or 0))
        _add(out, it, it.quantity or 0, value, per_unit, units, same_unit, boq_shares_of)
    return out


def _label(r):
    return ("%s %s" % (r["item_no"], r["description"][:50])).strip()


def order_check(db, order):
    """What stands between an order and being sent or approved, as data: this order's BOQ lines still to budget, the lines
    this order takes past the BOQ quantity left, and those past the contractor budget left. An order on a project with
    no BOQ, or on a project that is not live, is left to the existing checks."""
    job = db.query(models.DBJob).filter(models.DBJob.id == order.job_id).first() if order.job_id else None
    from app.services.boq import boq_of_job
    if job is None or not is_live(job) or boq_of_job(db, order.client_id, job.id) is None:
        return {"applies": False, "project": None, "missing": [], "over_quantity": [], "over_value": [], "lines": []}
    rows = budget_lines(db, order.client_id, job.id, exclude_order_id=order.id)
    by_key = {r["key"]: r for r in rows}
    need = order_needs(db, order, {r["key"]: r["budget_per_unit"] for r in rows}, {r["key"]: r["unit"] for r in rows})
    # Only the BOQ lines this order gives out need a budget: a line budgeted goes out without waiting for the rest of the
    # project (owner, 6 Dec 2026).
    missing = [{"key": r["key"], "item": _label(r), "status": r["status"], "unit": r["unit"], "quantity": r["approved_qty"], "value": r["approved_value"]}
               for r in rows if r["key"] in need and r["status"] != BUDGETED]
    over_qty, over_value, lines = [], [], []
    for key, n in need.items():
        r = by_key.get(key)
        if r is None:
            continue                                   # a rate-only or loose line: the existing checks decide
        known = r["qty_known"] and not n["mixed"]
        line = {"key": key, "item": _label(r), "unit": r["unit"], "this_order_qty": _q(n["qty"]) if known else None,
                "this_order_value": money(n["value"]), "available_qty": r["available_qty"] if known else None,
                "available_value": r["available_value"], "budget_per_unit": r["budget_per_unit"],
                "budget_value": r["contractor_budget"], "given_value": r["committed_value"], "qty_known": known}
        lines.append(line)
        if known and n["qty"] > r["available_qty"] + EPS:
            over_qty.append(dict(line, short_qty=_q(n["qty"] - r["available_qty"])))
        # The lock: in money, so in any unit. Within half a rupee is within (a heading's money is shared out to the paisa).
        if r["status"] == BUDGETED and n["value"] > r["available_value"] + 0.5:
            over_value.append(dict(line, short_value=money(n["value"] - r["available_value"])))
    return {"applies": True, "project": {"job_id": job.id, "code": job.number or "", "name": job.name or ""},
            "missing": missing, "over_quantity": over_qty, "over_value": over_value, "lines": lines}


def lock_project(db, job_id):
    """Take the project's row until this save ends, so two orders on one project are weighed one after the other and
    cannot together give out more than is left. (On SQLite writes are one at a time already.)"""
    if job_id and db.bind is not None and db.bind.dialect.name == "postgresql":
        db.query(models.DBJob).filter(models.DBJob.id == job_id).with_for_update().first()


def refuse_unless_within(db, order):
    """409 unless every BOQ line this order gives out is budgeted, and unless each stays within its contractor budget: what all
    the work orders on it come to, this one included, may not pass it - in money, so whatever unit the contractor is given
    it in. Nobody sends or approves past it, the Master included: the way past is to raise the budget on the Budgeting
    tab. A line past the BOQ quantity (unit for unit) keeps its rule: the Master overrides it at approval with a reason."""
    from fastapi import HTTPException
    lock_project(db, order.job_id)
    c = order_check(db, order)
    if not c["applies"]:
        return c
    p = c["project"]
    where = ("%s %s" % (p["code"], p["name"])).strip()
    if c["missing"]:
        first = c["missing"][:3]
        raise HTTPException(409, "%s: %d BOQ line%s of this order %s no budget for contractors yet. Budget %s on the Budgeting tab "
                                 "first (%s)." % (
                                     where, len(c["missing"]), "" if len(c["missing"]) == 1 else "s",
                                     "has" if len(c["missing"]) == 1 else "have", "it" if len(c["missing"]) == 1 else "them",
                                     "; ".join("%s - %s" % (m["item"], m["status"].lower()) for m in first)))
    over = c["over_value"]
    if over:
        raise HTTPException(409, "Past the budget - %d line%s of this order would take the work orders past what is budgeted for "
                                 "contractors: %s. Lower the rate or the quantity, or raise the budget on the Budgeting tab first." % (
                                     len(over), "" if len(over) == 1 else "s", "; ".join(
                                         "%s: budget %s, %s on other work orders, %s on this one - %s over" % (
                                             x["item"], inr(x["budget_value"]), inr(x["given_value"]), inr(x["this_order_value"]),
                                             inr(x["short_value"])) for x in over[:5])))
    return c
