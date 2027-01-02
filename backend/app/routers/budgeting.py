"""Project budgeting: our own cost for every BOQ line, against what the client's BOQ pays, and the profit between them."""
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import log_audit
from app.core.auth import is_colleague, require_items_access, require_owner, session_can, session_person, wo_actor
from app.core.auth import holds_master_or, master_or  # noqa: F401
from app.core.currency import inr
from app.core.notifications import notify
from app.core.person import CURRENT_PERSON
from app.core.sheets import sheet_response
from app.db import get_db, get_read_db
from app.services import budget_approval
from app.services.boq import boq_lines_of_job
from app.services.budgeting import (KIND_LABEL, MAX_ITEMS_PER_LINE, budget_view, replace_items, resolve_wastage, save_settings, suggest_items)
from app.services.earned_value import earned_value
from app.services.projects import job_or_404

router = APIRouter()


# The budget is the cost; the BOQ's rate is the client's price, and beside the cost it is the profit. Whoever budgets
# without boq.prices sees the cost of every line and none of the BOQ's money: rate, value, profit and margin come back
# empty (see routers/boq.py, where the BOQ itself follows the same right).
_SELLING = frozenset({"rate", "revenue", "profit", "margin", "boq_value", "budgeted_value", "unbudgeted_value",
                      "projected_profit", "losing"})


# Who opens the budget: those who see or set budgets, and those who sign them.
SEES = ("budget.view", "budget.edit", "budgets.check", "budgets.approve")


def _state(request, db, client, job):
    """Where the budget stands on its way to approval, for whoever is asking."""
    _, emp = session_person(request, db)
    return budget_approval.state(db, client, job, emp, master=emp is None and not is_colleague(request),
                                 may_edit=session_can(request, db, "budget.edit"))


def _view(request, db, client, job):
    """The whole budget as the screen gets it."""
    return {**_priced(request, db, budget_view(db, client.id, job)), "approval": _state(request, db, client, job)}


def _priced(request, db, view):
    if session_can(request, db, "boq.prices"):
        return {**view, "prices_hidden": False}

    def strip(x):
        if isinstance(x, dict):
            return {k: (None if k in _SELLING else strip(v)) for k, v in x.items()}
        if isinstance(x, list):
            return [strip(v) for v in x]
        return x
    # The materials under a line carry their own `rate` - the budget's, a cost - and are left as they are.
    out = {**strip({k: v for k, v in view.items() if k != "rows"}),
           "rows": [{**{k: (None if k in _SELLING else v) for k, v in r.items()}} for r in view.get("rows", [])],
           "prices_hidden": True}
    return out


class BudgetItemIn(BaseModel):
    kind: str = "MATERIAL"
    description: str = ""
    uom: str = ""
    coefficient: float = 0.0
    rate: float = 0.0
    item_code: str = ""
    wastage_percent: float = 0.0          # the budget's own; the store's norm, where one is set, is used instead of it


class BudgetLineIn(BaseModel):
    items: List[BudgetItemIn] = []


class WastageAskIn(BaseModel):
    kind: str = "MATERIAL"
    item_code: str = ""
    wastage_percent: float = 0.0


class WastageAsksIn(BaseModel):
    items: List[WastageAskIn] = []


class BudgetSendIn(BaseModel):
    note: Optional[str] = ""


class BudgetSettingsIn(BaseModel):
    overhead_percent: float = 0.0
    contingency_percent: float = 0.0
    note: Optional[str] = ""


@router.get("/api/jobs/{job_id}/budget-control")
def job_budget_control(job_id: int, request: Request, db: Session = Depends(get_read_db)):
    """The project's BOQ lines with how much of each is budgeted, given to contractors and left (services/budget_control.py)."""
    from app.services.budget_control import project_budget
    client = require_items_access(request, db, SEES)
    return project_budget(db, client.id, job_or_404(db, client.id, job_id))


@router.get("/api/jobs/{job_id}/budget")
def job_budget(job_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, SEES)
    return _view(request, db, client, job_or_404(db, client.id, job_id))


@router.put("/api/jobs/{job_id}/budget")
def job_budget_settings(job_id: int, body: BudgetSettingsIn, request: Request, db: Session = Depends(get_db)):
    client, _, who = wo_actor(request, db, "budget.edit")
    job = job_or_404(db, client.id, job_id)
    budget_approval.open_to_change(db, client.id, job)
    if save_settings(db, client.id, job.id, body.overhead_percent, body.contingency_percent, body.note, who):
        budget_approval.changed(db, client.id, job, who, request)
    log_audit(db, client.id, "budget_settings", "job", job.id, job.number or "",
              "overheads %s%%, contingency %s%%" % (body.overhead_percent, body.contingency_percent), request)
    db.commit()
    return _view(request, db, client, job)


@router.post("/api/jobs/{job_id}/budget/send")
def job_budget_send(job_id: int, body: BudgetSendIn, request: Request, db: Session = Depends(get_db)):
    """Send the project's whole budget for approval: the HO Coordinator, then the Master, then the MD."""
    client, actor_id, who = wo_actor(request, db, "budget.edit")
    if actor_id is None:
        person = CURRENT_PERSON.get()                        # the Master, or a colleague, by name
        who = person.name if person is not None else who
    job = job_or_404(db, client.id, job_id)
    message = budget_approval.send(db, client, job, actor_id, who, actor_id is None and not is_colleague(request), body.note, request)
    return {"message": message, "approval": _state(request, db, client, job)}


@router.put("/api/jobs/{job_id}/budget/lines/{key}")
def job_budget_line(job_id: int, key: str, body: BudgetLineIn, request: Request, db: Session = Depends(get_db)):
    """Replace what one BOQ line costs us, as the editor holds it. An empty list takes the line out of the budget."""
    client, actor_id, who = wo_actor(request, db, "budget.edit")
    job = job_or_404(db, client.id, job_id)
    line = next((l for l in boq_lines_of_job(db, client.id, job.id) if l.key == key), None)
    if line is None:
        raise HTTPException(404, "That line is not in this project's BOQ.")
    budget_approval.open_to_change(db, client.id, job)
    from app.services.budgeting import unit_costs
    was = unit_costs(db, client.id, job.id).get(key) or {"MATERIAL": 0.0, "LABOUR": 0.0, "OTHER": 0.0}
    if replace_items(db, client.id, job.id, key, [i.dict() for i in body.items], who):
        budget_approval.changed(db, client.id, job, who, request)
    db.flush()
    now = unit_costs(db, client.id, job.id).get(key) or {"MATERIAL": 0.0, "LABOUR": 0.0, "OTHER": 0.0}
    # Logged with the figures, not just a count: what one unit cost before and after, part by part.
    change = "; ".join("%s %s -> %s" % (k.lower(), inr(was[k]), inr(now[k])) for k in ("MATERIAL", "LABOUR", "OTHER")
                       if abs(was[k] - now[k]) > 0.004)
    label = ("%s %s" % (line.item_no or "", (line.description or "").split(chr(10))[0][:60])).strip()
    log_audit(db, client.id, "budget_line", "job", job.id, job.number or "",
              ("%s: %s by %s" % (label, change or "%d items, cost unchanged" % len(body.items), who))[:900], request)
    # The part a contractor is paid for, raised by staff: the Master is told, since a work order is checked against it.
    paid_before, paid_after = was["LABOUR"] + was["OTHER"], now["LABOUR"] + now["OTHER"]
    if actor_id is not None and paid_before > 0 and paid_after > paid_before + 0.004:
        # The Master is told, and the MD too, whose budget it is.
        from app.core.notifications import notify_employee
        from app.services.approvals import budget_approver
        md = budget_approver(db, client.id)
        title = "Budget raised on %s: %s" % (job.number or job.name or "a project", label)
        what = "%s raised labour + plant & other per unit from %s to %s." % (who, inr(paid_before), inr(paid_after))
        notify(db, client.id, "budget_raised", title, what, view="budgeting", ref_type="job", ref_id=job.id)
        if md is not None and md.id != actor_id:
            notify_employee(db, client.id, md.id, title, what, link="/next/projects/budgeting?job=%d" % job.id)
    db.commit()
    return _view(request, db, client, job)


@router.post("/api/jobs/{job_id}/budget/lines/{key}/wastage")
def job_budget_line_wastage(job_id: int, key: str, body: WastageAsksIn, request: Request, db: Session = Depends(get_read_db)):
    """Which wastage % each material of a line would be costed at as the editor holds it - the store's norm where one is set
    for the material on this BOQ line, else the figure typed - with the mismatch warning. Saves nothing."""
    client = require_items_access(request, db, ("budget.edit",))
    job = job_or_404(db, client.id, job_id)
    if len(body.items) > MAX_ITEMS_PER_LINE:
        raise HTTPException(400, "A line has at most %d items." % MAX_ITEMS_PER_LINE)
    if not any(l.key == key for l in boq_lines_of_job(db, client.id, job.id)):
        raise HTTPException(404, "That line is not in this project's BOQ.")
    return {"items": resolve_wastage(db, client.id, job.id, key, [i.dict() for i in body.items])}


@router.get("/api/budget/materials")
def budget_materials(request: Request, q: str = "", db: Session = Depends(get_read_db)):
    """Materials from the item master with the rate we last paid, to start a line's cost from."""
    client = require_items_access(request, db, "reports.view")
    return suggest_items(db, client.id, q)


@router.get("/api/jobs/{job_id}/budget/earned-value")
def job_earned_value(job_id: int, request: Request, db: Session = Depends(get_read_db)):
    """Budget against actual by BOQ line and heading: planned value, earned value, actual cost, CPI and SPI."""
    client = require_items_access(request, db, SEES)
    return earned_value(db, client.id, job_or_404(db, client.id, job_id))


@router.get("/api/jobs/{job_id}/budget/earned-value.xlsx")
def job_earned_value_export(job_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, SEES)
    job = job_or_404(db, client.id, job_id)
    ev = earned_value(db, client.id, job)
    t = ev["total"]
    blank = lambda v: "" if v is None else v
    preamble = [("BUDGET AGAINST ACTUAL - EARNED VALUE", client.company_name or ""),
                ("Project", "%s %s" % (job.number or "", job.name or ""), "As of", ev["as_of"]),
                ("Budget", t["budget"], "Planned value", t["pv"], "Earned value", t["ev"], "Actual cost", t["ac"]),
                ("CPI", blank(t["cpi"]), "SPI", blank(t["spi"]), "Cost at completion", blank(t["eac"])), ()]
    heads = {h["key"]: h for h in ev["headings"]}
    rows = []
    for h in ev["headings"]:
        rows.append(("  " * h["level"] + (h["item_no"] + " " if h["item_no"] else "") + h["description"], "", h["budget"], h["planned_percent"],
                     h["done_percent"], h["pv"], h["ev"], h["ac"], h["variance"], blank(h["cpi"]), blank(h["spi"]), "OVER" if h["overrun"] else ""))
    rows.append(())
    for l in ev["lines"]:
        rows.append(((l["item_no"] + " " if l["item_no"] else "") + (l["description"] or "")[:120],
                     " > ".join(heads[k]["description"][:30] for k in l["path"] if k in heads), l["budget"], l["planned_percent"], l["done_percent"],
                     l["pv"], l["ev"], l["ac"], l["variance"], blank(l["cpi"]), blank(l["spi"]), "OVER" if l["overrun"] else ""))
    na = ev["not_against_a_line"]
    closing = [(), ("Cost not against a BOQ line", "", "", "", "", "", "", na["total"]),
               *[("  " + k["label"], "", "", "", "", "", "", k["amount"]) for k in na["kinds"]],
               ("Total", "", t["budget"], t["planned_percent"], t["done_percent"], t["pv"], t["ev"], t["ac"], t["variance"], blank(t["cpi"]), blank(t["spi"]))]
    return sheet_response(("Heading / line", "Under", "Budget", "Planned %", "Done %", "Planned value", "Earned value", "Actual cost",
                           "EV - AC", "CPI", "SPI", ""), rows, "earned_value_%s.xlsx" % (job.number or "project"), preamble=preamble, closing=closing)


@router.get("/api/jobs/{job_id}/budget.xlsx")
def job_budget_export(job_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, SEES)
    job = job_or_404(db, client.id, job_id)
    b = _priced(request, db, budget_view(db, client.id, job))
    blank = lambda v: "" if v is None else v                  # a price this person is not shown is a blank cell
    b["rows"] = [{k: blank(v) if k in _SELLING else v for k, v in r.items()} for r in b["rows"]]
    b["total"] = {k: blank(v) if k in _SELLING else v for k, v in b["total"].items()}
    t = b["total"]
    preamble = [
        ("PROJECT BUDGET AGAINST BOQ", client.company_name or ""),
        ("Project", "%s %s" % (job.number or "", job.name or ""), "Approval", budget_approval.in_words(_state(request, db, client, job))),
        ("Overheads %", b["overhead_percent"], "Contingency %", b["contingency_percent"]),
        ("BOQ value", t["boq_value"], "Budget cost", t["cost"], "Profit", t["profit"], "Margin %", t["margin"] if t["margin"] is not None else ""),
        (),
    ]
    rows = [(r["item_no"], r["description"], r["uom"], r["quantity"], r["rate"], r["revenue"],
             r["unit_material"], r["unit_labour"], r["unit_other"], r["material"], r["labour"], r["other"],
             r["overheads"] + r["contingency"], r["cost"], "" if r["profit"] is None else r["profit"],
             "" if r["margin"] is None else r["margin"], "Yes" if r["budgeted"] else "No") for r in b["rows"]]
    closing = [("Total", "", "", "", "", t["boq_value"], "", "", "", t["material"], t["labour"], t["other"],
                t["overheads"] + t["contingency"], t["cost"], t["profit"], t["margin"] if t["margin"] is not None else "", "")]
    # The materials behind the figures above, each with the wastage % it was costed at and where that came from, so the
    # sheet shows the same quantities as the screen and the store's reports. Only materials a wastage figure applies to: a
    # budget with none, and no norms, is the sheet it always was - one row per BOQ line.
    materials = [(r, i) for r in b["rows"] for i in r["items"]
                 if i["kind"] == "MATERIAL" and (i["store_norm_wastage_percent"] is not None or i["budgeting_wastage_percent"])]
    if materials:
        closing += [(), ("MATERIAL WASTAGE USED IN THIS BUDGET", "", "The Store Material Norm % is used where a norm is set for the material on the BOQ item; otherwise the budget's own %."),
                    ("Item", "Material", "Unit", "Qty per unit", "Budgeting wastage %", "Store Norm wastage %", "Effective wastage %", "Used from",
                     "Base quantity", "Wastage quantity", "Final quantity", "Mismatch")]
        closing += [(r["item_no"], i["description"], i["uom"], i["coefficient"], i["budgeting_wastage_percent"],
                     "Not configured" if i["store_norm_wastage_percent"] is None else i["store_norm_wastage_percent"], i["effective_wastage_percent"],
                     "Store Norm" if i["wastage_source"] == "STORE_NORM" else "Budgeting", i["base_quantity"], i["wastage_quantity"], i["final_quantity"],
                     i["mismatch_message"] or "") for r, i in materials]
    return sheet_response(
        ("Item", "Description", "Unit", "Quantity", "BOQ rate", "BOQ amount", "%s per unit" % KIND_LABEL["MATERIAL"],
         "%s per unit" % KIND_LABEL["LABOUR"], "%s per unit" % KIND_LABEL["OTHER"], "Material", "Labour", "Plant & other",
         "Overheads and contingency", "Budget cost", "Profit", "Margin %", "Budgeted"),
        rows, "budget_%s.xlsx" % (job.number or "project"), preamble=preamble, closing=closing)


async def _budget_upload(request, db, file, permission="budget.edit"):
    """The Master, the project and the sheet. Only the Master uploads a budget: it fills many lines at once."""
    client, _, who = wo_actor(request, db, permission)
    master_or(request, db, 'budget.upload')
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(400, "That file is over 10 MB.")
    return client, who, content


@router.post("/api/jobs/{job_id}/budget/upload/preview")
async def job_budget_upload_preview(job_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """What uploading the filled budget sheet would do, line by line. Saves nothing (services/budget_import.py)."""
    from app.services import budget_import
    client, _, content = await _budget_upload(request, db, file)
    return budget_import.plan(db, client.id, job_or_404(db, client.id, job_id), content)


@router.post("/api/jobs/{job_id}/budget/upload")
async def job_budget_upload(job_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """Fill the lines not yet budgeted from the sheet; lines already budgeted are left as they are."""
    from app.services import budget_import
    client, who, content = await _budget_upload(request, db, file)
    job = job_or_404(db, client.id, job_id)
    out = budget_import.commit(db, client.id, job, content, who)
    c = out["counts"]
    log_audit(db, client.id, "budget_uploaded", "job", job.id, job.number or "",
              "%d lines added from Excel by %s; %d already budgeted left as they were, %d left empty, %d skipped with a problem"
              % (out["added"], who, c["kept"], c["empty"], c["error"]), request)
    db.commit()
    return {**out, "budget": _view(request, db, client, job)}
