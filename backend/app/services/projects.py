"""The rules and workings behind the projects endpoints."""
import re
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, func as sqlfunc
from sqlalchemy.orm import selectinload

from app import models
from app.services.credit_notes import preload_credits

from app.constants.client_billing import RA_CREDIT_DAYS
from app.constants.invoicing import EWAY_THRESHOLD
from app.constants.projects import JOB_FINISHED
from app.constants.quality import SERIOUS_KINDS
from app.core import checks
from app.core.config import logger
from app.core.currency import compute_invoice_totals, inr, money, qty3, unit_rate
from app.core.dates import _days_until, ageing_bucket
from app.core.permissions import employee_can
from app.core.queries import by_id, on_job
from app.services.assets import asset_service_state
from app.services.plant import plant_cost_breakdown
from app.models.store_inward import DBStoreGrn
from app.services.store_integration import current_stock, hub_transfers_out, project_store_material, store_material_by_project
from app.services.stores import stocked_share_of_bills


def job_or_404(db, client_id, job_id):
    job = db.query(models.DBJob).filter(
        models.DBJob.id == job_id, models.DBJob.client_id == client_id).first()
    if not job:
        from app.core.site_scope import out_of_reach
        if out_of_reach(db, client_id, job_id):
            raise HTTPException(status_code=403, detail="You are not assigned to that site. Ask HR to add you to it.")
        raise HTTPException(status_code=404, detail="Job not found")
    return job


# Rights that let a member of staff see every project. Anyone who only holds the
# site or billing rights sees the projects they are connected to.
PROJECT_WIDE_RIGHTS = ("reports.view", "bills.view_all", "workorders.manage")


def sees_every_project(emp) -> bool:
    """The account owner (no employee) and admin-level staff see every project."""
    return emp is None or any(employee_can(emp, right) for right in PROJECT_WIDE_RIGHTS)


def employee_job_ids(db, client_id, emp):
    """The projects a member of staff is connected to: put on them through HR,
    or named as the project's manager."""
    assigned = {r[0] for r in db.query(models.DBEmployeeSite.job_id).filter(
        models.DBEmployeeSite.employee_id == emp.id).all()}
    managed = {r[0] for r in db.query(models.DBJob.id).filter(
        models.DBJob.client_id == client_id, models.DBJob.manager_id == emp.id).all()}
    return assigned | managed


def filter_jobs_for_employee(query, db, client_id, emp):
    """Narrow a jobs query to what this person may see. Unchanged for the
    owner and for admin-level staff; everyone else gets only their own
    projects, and nothing at all if they have none."""
    if sees_every_project(emp):
        return query
    return query.filter(models.DBJob.id.in_(list(employee_job_ids(db, client_id, emp)) or [0]))


def job_or_404_for_employee(db, client_id, emp, job_id):
    """The job, or a 404 for staff with no connection to it. A 404 rather than
    a 403, so the existence of a project they cannot see is not given away."""
    job = job_or_404(db, client_id, job_id)
    if not sees_every_project(emp) and job.id not in employee_job_ids(db, client_id, emp):
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def resolve_job_id(db, client_id, job_id):
    """Check a job reference off a document before it is stored.

    Returning None for a blank keeps every document's job optional; raising for
    a wrong one stops a cost being filed against another company's site.
    """
    if job_id in (None, "", 0):
        return None
    try:
        job_id = int(job_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Unknown job")
    job_or_404(db, client_id, job_id)
    return job_id


def invoice_total(inv) -> float:
    """What an invoice is worth. Invoices keep paid/due rather than a total, so
    the value of one is what has been settled plus what is still owed."""
    return money((inv.paid or 0) + (inv.due or 0))


def invoice_before_gst(inv) -> float:
    """What an invoice earned: its worth less the GST in it, which is the government's and not income. In the invoice's own
    proportion, so an invoice whose worth is not the sum of its lines (one brought in with no lines) still reads right."""
    worth = invoice_total(inv)
    taxable, tax, total = compute_invoice_totals(inv.line_items, inv.tax_type)
    return money(worth * taxable / total) if tax and total > 0 else worth


def hourly_rates(db, client_id):
    """Each person's hourly rate, read once per request."""
    held = db.info.setdefault("hourly_rates", {})
    if client_id not in held:
        held[client_id] = {e.id: (e.hourly_rate or 0.0) for e in db.query(
            models.DBEmployee.id, models.DBEmployee.hourly_rate).filter(models.DBEmployee.client_id == client_id).all()}
    return held[client_id]


def labour_cost_for_job(db, client_id, job_id):
    """Hours booked to a job, costed at each person's hourly rate.

    Salaried people have no hourly rate, so their time shows as hours with no
    money against it rather than as a guess at what an hour of them costs.
    """
    rows = on_job(db, models.DBAttendance, client_id, job_id)
    if not rows:
        return 0.0, 0.0
    rates = hourly_rates(db, client_id)
    hours = sum(r.total_hours or 0.0 for r in rows)
    cost = sum((r.total_hours or 0.0) * rates.get(r.employee_id, 0.0) for r in rows)
    return money(cost), round(hours, 2)


def _store_material(db, client_id, job_id):
    """What the Store module has issued to a job, net of what came back. One query for the whole board when jobs are costed together."""
    pre = db.info.get("by_job")
    if pre is not None:
        if "store_material" not in pre:
            pre["store_material"] = store_material_by_project(db, client_id)
        return float(pre["store_material"].get(job_id, 0))
    return float(project_store_material(db, job_id))


def site_expenses_by_job(db, client_id, job_ids=None):
    """{job_id: amount} paid out on expense vouchers charged to each project - diesel, transport, site expenses - and
    not voided. Money with no bill behind it is still what the site cost."""
    from sqlalchemy import func as _f
    q = db.query(models.DBMoneyEntry.job_id, _f.coalesce(_f.sum(models.DBMoneyEntry.amount), 0.0)).filter(
        models.DBMoneyEntry.client_id == client_id, models.DBMoneyEntry.doc_type == "expense",
        models.DBMoneyEntry.direction == "OUT", models.DBMoneyEntry.voided.isnot(True),
        models.DBMoneyEntry.job_id.isnot(None))
    if job_ids is not None:
        if not job_ids:
            return {}
        q = q.filter(models.DBMoneyEntry.job_id.in_(list(job_ids)))
    out = {j: float(v or 0) for j, v in q.group_by(models.DBMoneyEntry.job_id).all()}
    # An approved journal that moves a cost onto (or off) a project's expense heads, and a debit note that takes back
    # part of a supplier's bill charged to the project, change what the site cost.
    from app.services.journals import debit_notes_by_job, journal_costs_by_job
    wanted = set(job_ids) if job_ids is not None else None
    for j, v in journal_costs_by_job(db, client_id, wanted).items():
        out[j] = out.get(j, 0.0) + v
    for j, v in debit_notes_by_job(db, client_id, wanted).items():
        out[j] = out.get(j, 0.0) - v
    from app.services.payouts import claims_by_job          # staff's own money spent for the site, once approved
    for j, v in claims_by_job(db, client_id, wanted).items():
        out[j] = out.get(j, 0.0) + v
    return out


def job_costing(db, client_id, job):
    """Quoted, spent - and what is left of the budget."""
    bills = on_job(db, models.DBBill, client_id, job.id)
    # A rejected cost is not a cost; it was refused.
    real_bills = [b for b in bills if (b.approval_status or "none") != "rejected"
                  and b.status != "Cancelled"]
    spent = money(sum(b.total or 0 for b in real_bills))
    unpaid = money(sum((b.total or 0) - (b.amount_paid or 0) for b in real_bills))

    labour, hours = labour_cost_for_job(db, client_id, job.id)

    # Work orders are the priced scope actually sold on this job, and their
    # BOM is what that scope is budgeted to cost. Both are forward-looking:
    # they say what the job is worth and what it should take, before any of it
    # has been invoiced or bought.
    work_orders = on_job(db, models.DBWorkOrder, client_id, job.id)
    live_orders = [o for o in work_orders if (o.approval_status or "none") != "rejected"]
    ordered = money(sum(o.total_value or 0 for o in live_orders))
    if not live_orders:
        budgeted = 0.0
    elif db.info.get("by_job") is not None:
        pre = db.info["by_job"]
        if "bom" not in pre:
            pre["bom"] = dict(db.query(models.DBBomLine.work_order_id,
                                       func.coalesce(func.sum(models.DBBomLine.amount), 0.0)).filter(
                models.DBBomLine.client_id == client_id).group_by(models.DBBomLine.work_order_id).all())
        budgeted = money(sum(float(pre["bom"].get(o.id) or 0) for o in live_orders))
    else:
        budgeted = money(sum(
            b.amount or 0 for b in db.query(models.DBBomLine).filter(
                models.DBBomLine.work_order_id.in_([o.id for o in live_orders])).all()))

    quoted = money(job.quoted_value or 0)
    if not quoted and ordered:
        quoted = ordered
    if not quoted:
        # Fall back to what was actually quoted for this job and accepted.
        accepted = [q for q in on_job(db, models.DBQuote, client_id, job.id)
                    if q.status in ("Accepted", "Invoiced")]
        quoted = money(sum(q.total or 0 for q in accepted))

    pre = db.info.get("by_job")
    if pre is not None:
        # A list costing many jobs: every job's expense vouchers in one query, kept for the rest of the list.
        if "expenses" not in pre:
            pre["expenses"] = site_expenses_by_job(db, client_id)
        expenses = money(pre["expenses"].get(job.id, 0.0))
    else:
        expenses = money(site_expenses_by_job(db, client_id, [job.id]).get(job.id, 0.0))
    # Cost so far is the profit account's: contractors' bills, material from the store, diaries and plant as well as the
    # supplier bills - with the hours clocked on top, as Cost by Project counts them - so every screen says the same.
    # A list costing many jobs reads the profit account's tables once for all of them, not once a project.
    if pre is not None and "pnl" not in pre:
        pre["pnl"] = preload_pnl(db, client_id)
    pnl = project_pnl(db, client_id, job, pre=pre["pnl"] if pre is not None else None)
    total_cost = money(pnl["cost"]["incurred"] + labour)
    # The budget built line by line on the BOQ, where there is one; the figure typed on the project otherwise.
    budget = money(pnl["value"]["budgeted_cost"] or job.budget or 0)

    return {
        "quoted": quoted,
        "budget": budget,
        "spent": spent,
        "unpaid_bills": unpaid,
        "labour_cost": labour,
        "labour_hours": hours,
        "site_expenses": expenses,
        "total_cost": total_cost,
        # Material issued from the stores to this job. Shown beside the bills, not added to them: the stock was bought on a bill already.
        "store_material": money(_store_material(db, client_id, job.id)),
        # Budget column: what has been used so far and what is left of it.
        "used": total_cost,
        "remaining": money(budget - total_cost) if budget else 0.0,
        "over_budget": bool(budget and total_cost > budget),
        # Sold scope and its budget, from the work orders on this job.
        "ordered": ordered,
        "budgeted": budgeted,
        "expected_margin": money(ordered - budgeted) if budgeted else 0.0,
        "counts": {
            "bills": len(real_bills),
            "work_orders": len(live_orders),
        },
    }


def job_to_dict(db, job, costing=False):
    row = {
        "id": job.id, "number": job.number, "name": job.name,
        "customer_name": job.customer_name or "", "contact_id": job.contact_id,
        "site_address": job.site_address or "",
        "state_code": job.state_code or "", "description": job.description or "",
        "status": job.status or "quoting",
        "locked": bool(job.is_locked), "lock_reason": job.lock_reason or "", "locked_by_name": job.locked_by_name or "",
        "locked_at": job.locked_at or "",
        "start_date": job.start_date or "", "target_end_date": job.target_end_date or "",
        "timing_from": job.timing_from or "", "timing_to": job.timing_to or "",
        "completed_at": job.completed_at or "",
        "quoted_value": job.quoted_value or 0.0, "budget": job.budget or 0.0,
            "retention_percent": job.retention_percent or 0.0,
            "retention_stated": bool(job.retention_stated),
        "currency": job.currency or "", "reference": job.reference or "",
        "manager_id": job.manager_id,
        "created_at": job.created_at or "",
        "website": {"show": bool(job.show_on_website), "sector": job.website_sector or "",
                    "location": job.website_location or "", "scope": job.website_scope or ""},
    }
    if job.manager_id:
        row["manager_name"] = employee_name(by_id(db, models.DBEmployee, job.manager_id))
    else:
        row["manager_name"] = ""
    if costing:
        row["costing"] = job_costing(db, job.client_id, job)
    return row


def project_money_moved(db, client_id, job):
    """What real money has been recorded against a project, in words, or nothing if none has.

    Deleting a project takes its receipts and payments with it, which takes them out of the bank book and every ledger
    while the money itself has really moved. So a project with any is not deleted: reverse or void the entries first,
    or keep the project and set it to cancelled."""
    said = []
    receipts = db.query(func.count(models.DBMoneyEntry.id), func.coalesce(func.sum(models.DBMoneyEntry.amount), 0.0)).filter(
        models.DBMoneyEntry.client_id == client_id, models.DBMoneyEntry.job_id == job.id,
        models.DBMoneyEntry.voided.isnot(True)).one()
    if receipts[0]:
        said.append("%d receipt%s or payment%s in the bank book (%s)" % (
            receipts[0], "" if receipts[0] == 1 else "s", "" if receipts[0] == 1 else "s", inr(receipts[1])))
    on_invoices = db.query(func.count(models.DBPayment.id), func.coalesce(func.sum(models.DBPayment.amount), 0.0)).join(
        models.DBInvoice, models.DBInvoice.id == models.DBPayment.invoice_id).filter(
        models.DBInvoice.client_id == client_id, models.DBInvoice.job_id == job.id).one()
    if on_invoices[0]:
        said.append("%d payment%s received on its invoices (%s)" % (on_invoices[0], "" if on_invoices[0] == 1 else "s", inr(on_invoices[1])))
    paid_bills = db.query(func.count(models.DBBill.id), func.coalesce(func.sum(models.DBBill.amount_paid), 0.0)).filter(
        models.DBBill.client_id == client_id, models.DBBill.job_id == job.id, models.DBBill.amount_paid > 0).one()
    if paid_bills[0]:
        said.append("%d supplier bill%s already paid (%s)" % (paid_bills[0], "" if paid_bills[0] == 1 else "s", inr(paid_bills[1])))
    return said


def clamp_percent(value) -> float:
    """A percentage that cannot be nonsense. Retention outside 0-100 is a typo,
    and a negative one would quietly increase what the job appears to collect."""
    try:
        return round(min(100.0, max(0.0, float(value or 0))), 2)
    except (TypeError, ValueError):
        return 0.0


def cost_jobs(db, client_id, jobs):
    """Every job on the list, costed, in a fixed number of queries.

    Same figures as job_costing produces one at a time; this reads each table
    once for the whole set and buckets the rows by job. Kept beside it rather
    than replacing it, because a single job opened on its own is still cheaper
    to cost directly.
    """
    if not jobs:
        return []
    ids = [j.id for j in jobs]

    def bucket(rows, key="job_id"):
        out = {}
        for row in rows:
            out.setdefault(getattr(row, key), []).append(row)
        return out

    bills = bucket(db.query(models.DBBill).filter(
        models.DBBill.client_id == client_id,
        models.DBBill.job_id.in_(ids)).all())
    work_orders = bucket(db.query(models.DBWorkOrder).filter(
        models.DBWorkOrder.client_id == client_id,
        models.DBWorkOrder.job_id.in_(ids)).all())
    attendance = bucket(db.query(models.DBAttendance).filter(
        models.DBAttendance.client_id == client_id,
        models.DBAttendance.job_id.in_(ids)).all())
    expenses_by_job = site_expenses_by_job(db, client_id, ids)

    wo_ids = [w.id for group in work_orders.values() for w in group]
    bom_by_wo = {}
    if wo_ids:
        for line in db.query(models.DBBomLine).filter(
                models.DBBomLine.work_order_id.in_(wo_ids)).all():
            bom_by_wo.setdefault(line.work_order_id, []).append(line)

    rates = {e.id: (e.hourly_rate or 0.0) for e in db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id).all()}
    managers = {e.id: employee_name(e) for e in db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id).all()}

    pre = preload_pnl(db, client_id)
    out = []
    for job in jobs:
        pnl = project_pnl(db, client_id, job, pre=pre)
        real_bills = [b for b in bills.get(job.id, [])
                      if (b.approval_status or "none") != "rejected" and b.status != "Cancelled"]
        spent = money(sum(b.total or 0 for b in real_bills))
        unpaid = money(sum((b.total or 0) - (b.amount_paid or 0) for b in real_bills))

        days = attendance.get(job.id, [])
        hours = round(sum(d.total_hours or 0.0 for d in days), 2)
        labour = money(sum((d.total_hours or 0.0) * rates.get(d.employee_id, 0.0) for d in days))

        live_wos = [w for w in work_orders.get(job.id, [])
                    if (w.approval_status or "none") != "rejected"]
        ordered = money(sum(w.total_value or 0 for w in live_wos))
        budgeted = money(sum(l.amount or 0 for w in live_wos
                             for l in bom_by_wo.get(w.id, [])))

        quoted = money(job.quoted_value or 0) or ordered
        expenses = money(expenses_by_job.get(job.id, 0.0))
        total_cost = money(pnl["cost"]["incurred"] + labour)
        budget = money(pnl["value"]["budgeted_cost"] or job.budget or 0)

        out.append({
            "id": job.id, "number": job.number, "name": job.name,
            "customer_name": job.customer_name or "", "contact_id": job.contact_id,
            "site_address": job.site_address or "", "description": job.description or "",
            "status": job.status or "quoting",
            "locked": bool(job.is_locked), "lock_reason": job.lock_reason or "",
            "start_date": job.start_date or "", "target_end_date": job.target_end_date or "",
        "timing_from": job.timing_from or "", "timing_to": job.timing_to or "",
            "completed_at": job.completed_at or "",
            "quoted_value": job.quoted_value or 0.0, "budget": job.budget or 0.0,
            "retention_percent": job.retention_percent or 0.0,
            "retention_stated": bool(job.retention_stated),
            "currency": job.currency or "", "reference": job.reference or "",
            "manager_id": job.manager_id,
            "manager_name": managers.get(job.manager_id, ""),
            "created_at": job.created_at or "",
            "costing": {
                "quoted": quoted, "budget": budget,
                "spent": spent, "unpaid_bills": unpaid,
                "labour_cost": labour, "labour_hours": hours,
                "site_expenses": expenses,
                "total_cost": total_cost,
                "used": total_cost,
                "remaining": money(budget - total_cost) if budget else 0.0,
                "over_budget": bool(budget and total_cost > budget),
                "ordered": ordered, "budgeted": budgeted,
                "expected_margin": money(ordered - budgeted) if budgeted else 0.0,
                "counts": {
                    "bills": len(real_bills),
                    "work_orders": len(live_wos),
                },
            },
        })
    return out


def customer_for_name(db, client_id, name):
    """The customer of that name, put on the customer list if it is not there.

    A project raised against a client typed by name left the customer list
    empty: nowhere to put the client's GSTIN and address, which every bill
    and e-invoice for that project needs. Matched without regard to case, so
    one business stays one customer."""
    name = (name or "").strip()
    known = db.query(models.DBContact).filter(
        models.DBContact.client_id == client_id,
        sqlfunc.lower(models.DBContact.name) == name.lower()).first()
    if known:
        return known
    contact = models.DBContact(client_id=client_id, code=next_customer_code(db, client_id),
                               name=name, is_active=True)
    db.add(contact)
    db.flush()
    return contact


# SEARCH - one box that actually finds things
def _hit(kind, label, sub="", number="", record_id=None):
    return {"type": kind, "label": label, "sub": sub,
            "number": number, "id": record_id}


def job_label_for(db, job_id):
    if not job_id:
        return ""
    job = by_id(db, models.DBJob, job_id)
    return f"{job.number} {job.name}" if job else ""


def measured_and_billed_for_all(db, client_id):
    """Measured and billed quantity per line, across every order at once.

    The dashboard used to ask this two queries at a time per order. For a
    hundred orders that was two hundred queries before it had drawn a single
    number; now it is two.
    """
    from sqlalchemy import func
    measured = {}
    for line_id, qty in db.query(models.DBMeasurement.line_id,
                                 func.sum(models.DBMeasurement.quantity)).filter(
            models.DBMeasurement.client_id == client_id).group_by(
                models.DBMeasurement.line_id).all():
        measured[line_id] = float(qty or 0.0)
    billed = {}
    live_ids = [b.id for b in db.query(models.DBRABill.id).filter(
        models.DBRABill.client_id == client_id,
        models.DBRABill.status != "CANCELLED").all()]
    if live_ids:
        for line_id, qty in db.query(models.DBRABillLine.line_id,
                                     func.sum(models.DBRABillLine.this_bill_qty)).filter(
                models.DBRABillLine.ra_bill_id.in_(live_ids)).group_by(
                    models.DBRABillLine.line_id).all():
            billed[line_id] = float(qty or 0.0)
    return measured, billed


def diary_or_404(db, client_id, diary_id):
    row = db.query(models.DBSiteDiary).filter(
        models.DBSiteDiary.id == diary_id,
        models.DBSiteDiary.client_id == client_id).first()
    if not row:
        raise HTTPException(404, "Diary not found")
    return row


def recost_diary(db, diary):
    """A manday is a head for the site's working day, not for a clock hour.

    Half a day is half a manday, and overtime shows up as more than one -
    which is what makes the labour histogram comparable across weeks where
    the site worked different hours.
    """
    labour = db.query(models.DBDiaryLabour).filter(
        models.DBDiaryLabour.site_diary_id == diary.id).all()
    plant = db.query(models.DBDiaryPlant).filter(
        models.DBDiaryPlant.site_diary_id == diary.id).all()
    day = diary.working_hours or 8.0

    mandays = 0.0
    for l in labour:
        heads = l.headcount or 0
        share = (l.hours or day) / day if day else 1.0
        mandays += heads * share
        l.amount = money(heads * share * (l.rate or 0))
    for p in plant:
        # Idle time is charged too. Plant that stood all day still costs
        # money, and hiding it is how a hire bill becomes a surprise.
        p.amount = money(((p.worked_hours or 0) + (p.idle_hours or 0)) * (p.rate or 0))

    diary.total_mandays = money(mandays)
    diary.labour_cost = money(sum(l.amount or 0 for l in labour))
    diary.plant_cost = money(sum(p.amount or 0 for p in plant))
    diary.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return diary


def diary_dict(db, d, detail=False):
    # by_id: a list primes the projects and work orders once (list_diaries), not twice a day.
    job = by_id(db, models.DBJob, d.job_id)
    wo = by_id(db, models.DBWorkOrder, d.work_order_id) if d.work_order_id else None
    row = {
        "id": d.id, "job_id": d.job_id,
        "project": ("%s %s" % (job.number or "", job.name or "")).strip() if job else "",
        "work_order_id": d.work_order_id, "work_order": wo.number if wo else "",
        "diary_date": d.diary_date or "", "weather": d.weather or "Clear",
        "rain_hours": money(d.rain_hours), "working_hours": money(d.working_hours),
        "work_done": d.work_done or "", "holdups": d.holdups or "",
        "instructions": d.instructions or "", "visitors": d.visitors or "",
        "safety_note": d.safety_note or "",
        "labour_cost": money(d.labour_cost), "plant_cost": money(d.plant_cost),
        "day_cost": money((d.labour_cost or 0) + (d.plant_cost or 0)),
        "total_mandays": money(d.total_mandays),
        "status": d.status or "DRAFT", "prepared_by_name": d.prepared_by_name or "",
        "submitted_at": d.submitted_at or "", "submitted_by_name": d.submitted_by_name or "",
        "amendments": [line for line in (d.amendments or "").splitlines() if line.strip()],
        "editable": (d.status or "DRAFT") == "DRAFT",
        # A day the site was rained off is worth seeing at a glance.
        "lost_to_weather": bool((d.rain_hours or 0) >= (d.working_hours or 8) / 2),
        "created_at": d.created_at or "",
        # The version of this day, for an edit kept on a phone out of signal to say which copy it started from (core/versions.py).
        "updated_at": d.updated_at or "",
    }
    if detail:
        lines = db.query(models.DBDiaryLabour).filter(
            models.DBDiaryLabour.site_diary_id == d.id).order_by(
                models.DBDiaryLabour.display_order, models.DBDiaryLabour.id).all()
        all_ids = set()
        for l in lines:
            all_ids.update(_parse_worker_ids(l.worker_ids))
        workers = {}
        if all_ids:
            for w in db.query(models.DBWorkerScreening).filter(
                    models.DBWorkerScreening.client_id == d.client_id,
                    models.DBWorkerScreening.id.in_(all_ids)).all():
                workers[w.id] = {"id": w.id, "name": w.name or "", "trade": w.trade or ""}
        row["labour"] = [{
            "id": l.id, "trade": l.trade or "", "nature_of_work": l.nature_of_work or "", "agency": l.agency or "Own",
            "headcount": money(l.headcount), "hours": money(l.hours),
            "rate": money(l.rate), "amount": money(l.amount),
            "worker_ids": _parse_worker_ids(l.worker_ids),
            "workers": [workers[i] for i in _parse_worker_ids(l.worker_ids) if i in workers],
        } for l in lines]
        row["plant"] = [{
            "id": p.id, "plant": p.plant or "",
            "worked_hours": money(p.worked_hours), "idle_hours": money(p.idle_hours),
            "rate": money(p.rate), "amount": money(p.amount),
            "remarks": p.remarks or "",
        } for p in db.query(models.DBDiaryPlant).filter(
            models.DBDiaryPlant.site_diary_id == d.id).order_by(
                models.DBDiaryPlant.display_order, models.DBDiaryPlant.id).all()]
    return row


def _parse_worker_ids(text):
    out = []
    for p in (text or "").split(","):
        p = p.strip()
        if p.isdigit():
            out.append(int(p))
    return out


def _replace_diary_lines(db, diary, labour, plant):
    if labour is not None:
        db.query(models.DBDiaryLabour).filter(
            models.DBDiaryLabour.site_diary_id == diary.id).delete()
        for i, l in enumerate((labour or [])[:60]):
            # A row added "from Workers & Safety" names its people; its headcount always matches how many are
            # named, so a line cannot claim more heads than it has named workers for.
            ids = [int(w) for w in (l.get("worker_ids") or []) if str(w).strip().isdigit()][:200]
            checks.between(l.get("headcount"), "number of workers", 0, 5000)
            checks.between(l.get("hours"), "hours worked", 0, 24, unit="hours")
            checks.between(l.get("rate"), "labour rate", 0, 10_000_000)
            heads = float(len(ids)) if ids else money(l.get("headcount") or 0)
            if not heads:
                continue
            db.add(models.DBDiaryLabour(
                site_diary_id=diary.id, trade=(l.get("trade") or "")[:80],
                nature_of_work=str(l.get("nature_of_work") or "").strip()[:200],
                agency=(l.get("agency") or "Own")[:120], headcount=heads,
                hours=money(l.get("hours") if l.get("hours") is not None
                            else (diary.working_hours or 8)),
                rate=money(l.get("rate") or 0), display_order=i,
                worker_ids=",".join(str(w) for w in ids)))
    if plant is not None:
        db.query(models.DBDiaryPlant).filter(
            models.DBDiaryPlant.site_diary_id == diary.id).delete()
        for i, p in enumerate((plant or [])[:60]):
            name = (p.get("plant") or "").strip()
            checks.between(p.get("worked_hours"), "hours the machine worked", 0, 24, unit="hours")
            checks.between(p.get("idle_hours"), "hours the machine stood idle", 0, 24, unit="hours")
            checks.between(p.get("rate"), "plant rate", 0, 10_000_000)
            if not name:
                continue
            db.add(models.DBDiaryPlant(
                site_diary_id=diary.id, plant=name[:160],
                worked_hours=money(p.get("worked_hours") or 0),
                idle_hours=money(p.get("idle_hours") or 0),
                rate=money(p.get("rate") or 0),
                remarks=(p.get("remarks") or "")[:300], display_order=i))
    db.flush()
    recost_diary(db, diary)


def _boq_money(db, client_id, job_ids=None):
    from app.services.budgeting import boq_money_by_job      # imported here: budgeting reaches back to this module
    return boq_money_by_job(db, client_id, job_ids)


def preload_pnl_for_job(db, client_id, job_id):
    from collections import defaultdict
    def one(rows):
        return {job_id: rows}
    wos = db.query(models.DBWorkOrder).filter(
        models.DBWorkOrder.client_id == client_id,
        models.DBWorkOrder.job_id == job_id).all()
    bom = defaultdict(float)
    ids = [w.id for w in wos]
    if ids:
        from sqlalchemy import func
        for wo_id, amt in db.query(models.DBBomLine.work_order_id,
                                   func.coalesce(func.sum(models.DBBomLine.amount), 0.0)).filter(
                models.DBBomLine.work_order_id.in_(ids)).group_by(
                    models.DBBomLine.work_order_id).all():
            bom[wo_id] = float(amt or 0)
    return {
        "wos": one(wos), "bom": bom,
        "invoices": one(db.query(models.DBInvoice).options(selectinload(models.DBInvoice.line_items)).filter(
            models.DBInvoice.client_id == client_id, models.DBInvoice.job_id == job_id).all()),
        "ra": one(db.query(models.DBRABill).filter(
            models.DBRABill.job_id == job_id,
            models.DBRABill.status.in_(("CERTIFIED", "PAID"))).all()),
        "bills": one(db.query(models.DBBill).filter(
            models.DBBill.client_id == client_id, models.DBBill.job_id == job_id).all()),
        "moves": one(db.query(models.DBStockMovement).filter(
            models.DBStockMovement.client_id == client_id,
            models.DBStockMovement.job_id == job_id,
            models.DBStockMovement.kind.in_(("ISSUE", "RETURN"))).all()),
        "hub_material": {job_id: project_store_material(db, job_id)},
        "diaries": one(db.query(models.DBSiteDiary).filter(
            models.DBSiteDiary.client_id == client_id, models.DBSiteDiary.job_id == job_id).all()),
        "pos": one(db.query(models.DBPurchaseOrder).filter(
            models.DBPurchaseOrder.client_id == client_id,
            models.DBPurchaseOrder.job_id == job_id).all()),
        "sub": one(db.query(models.DBSubBill).filter(
            models.DBSubBill.client_id == client_id, models.DBSubBill.job_id == job_id,
            models.DBSubBill.status.in_(("CERTIFIED", "PAID"))).all()),
        "released": one([r for r in _live_releases(db, client_id, "client") if r.job_id == job_id]),
        "plant_costs": plant_cost_breakdown(db, client_id),
        "recovered": material_recovered_by_job(db, client_id, job_id),
        "stocked": {**stocked_share_of_bills(db, client_id), **plant_share_of_bills(db, client_id)},
        "attendance": one(db.query(models.DBAttendance).filter(
            models.DBAttendance.client_id == client_id, models.DBAttendance.job_id == job_id).all()),
        "subs": one(db.query(models.DBSubcontractOrder).filter(
            models.DBSubcontractOrder.client_id == client_id, models.DBSubcontractOrder.job_id == job_id).all()),
        "settled": settled_amounts(db, client_id),
        "credits": preload_credits(db, client_id),
        "expenses": site_expenses_by_job(db, client_id, [job_id]),
        "boq": _boq_money(db, client_id, [job_id]),
    }


def preload_pnl(db, client_id):
    """Every table the P&L reads, loaded once and grouped by project.

    The portfolio used to ask nine questions per project, one project at a
    time; twenty projects was a hundred and eighty queries. Now it is nine,
    and the per-project figures come out of these dicts.
    """
    from collections import defaultdict
    def by_job(rows, key="job_id"):
        out = defaultdict(list)
        for r in rows:
            out[getattr(r, key)].append(r)
        return out
    wos = by_job(db.query(models.DBWorkOrder).filter(
        models.DBWorkOrder.client_id == client_id).all())
    wo_ids = [w.id for lst in wos.values() for w in lst]
    bom = defaultdict(float)
    if wo_ids:
        from sqlalchemy import func
        for wo_id, amt in db.query(models.DBBomLine.work_order_id,
                                   func.coalesce(func.sum(models.DBBomLine.amount), 0.0)).filter(
                models.DBBomLine.work_order_id.in_(wo_ids)).group_by(
                    models.DBBomLine.work_order_id).all():
            bom[wo_id] = float(amt or 0)
    return {
        "wos": wos, "bom": bom,
        "invoices": by_job(db.query(models.DBInvoice).options(selectinload(models.DBInvoice.line_items)).filter(
            models.DBInvoice.client_id == client_id).all()),
        "ra": by_job(db.query(models.DBRABill).filter(
            models.DBRABill.client_id == client_id,
            models.DBRABill.status.in_(("CERTIFIED", "PAID"))).all()),
        "bills": by_job(db.query(models.DBBill).filter(
            models.DBBill.client_id == client_id).all()),
        "moves": by_job(db.query(models.DBStockMovement).filter(
            models.DBStockMovement.client_id == client_id,
            models.DBStockMovement.kind.in_(("ISSUE", "RETURN"))).all()),
        "hub_material": store_material_by_project(db, client_id),
        "diaries": by_job(db.query(models.DBSiteDiary).filter(
            models.DBSiteDiary.client_id == client_id).all()),
        "pos": by_job(db.query(models.DBPurchaseOrder).filter(
            models.DBPurchaseOrder.client_id == client_id).all()),
        "sub": by_job(db.query(models.DBSubBill).filter(
            models.DBSubBill.client_id == client_id,
            models.DBSubBill.status.in_(("CERTIFIED", "PAID"))).all()),
        "released": by_job(_live_releases(db, client_id, "client")),
        "plant_costs": plant_cost_breakdown(db, client_id),
        "recovered": material_recovered_by_job(db, client_id),
        "stocked": {**stocked_share_of_bills(db, client_id), **plant_share_of_bills(db, client_id)},
        "attendance": by_job(db.query(models.DBAttendance).filter(
            models.DBAttendance.client_id == client_id).all()),
        "subs": by_job(db.query(models.DBSubcontractOrder).filter(
            models.DBSubcontractOrder.client_id == client_id).all()),
        "settled": settled_amounts(db, client_id),
        "credits": preload_credits(db, client_id),
        "expenses": site_expenses_by_job(db, client_id),
        "boq": _boq_money(db, client_id),
    }


def project_pnl(db, client_id, job, pre=None):
    if pre is None:
        # A single project: the same nine questions, asked for one job only.
        pre = preload_pnl_for_job(db, client_id, job.id)
    wos = pre["wos"].get(job.id, [])
    live = [w for w in wos if (w.approval_status or "none") != "rejected"]
    wo_ids = [w.id for w in live]
    # The BOQ is the client's order: where the project has one, it is what the project was sold for (its approved extra
    # items and changes are in it), and the Budgeting tab is what it was budgeted to cost. The old client work orders are
    # read only for a project that has no BOQ.
    boq = (pre.get("boq") or {}).get(job.id) or {}
    order_value = boq["value"] if boq.get("value") else money(sum(w.total_value or 0 for w in live))

    # --- earned ----------------------------------------------------------
    invoices = [i for i in pre["invoices"].get(job.id, [])
                if (i.status or "") not in ("Draft", "Cancelled", "Void")]
    invoiced = money(sum(invoice_total(i) for i in invoices))
    collected = money(sum(i.paid or 0 for i in invoices))

    bills = pre["ra"].get(job.id, [])
    # Work a credit note took back is neither certified nor held to the project's account.
    credits = pre.get("credits") or {}
    taken_ra = (credits.get("client_job") or {}).get(job.id, {})
    taken_sub = (credits.get("sub_job") or {}).get(job.id, {})
    certified = money(sum(b.this_bill or 0 for b in bills) - taken_ra.get("taxable", 0.0))
    retention = money(sum(b.retention_amount or 0 for b in bills) - taken_ra.get("retention", 0.0)
                      - sum(r.amount or 0 for r in (pre.get("released") or {}).get(job.id, [])))

    # --- what it cost ----------------------------------------------------
    supplier_bills = [b for b in pre["bills"].get(job.id, [])
                      if (b.approval_status or "none") != "rejected"
                      and (b.status or "") != "Cancelled"]
    # Material that went into the store is stock until it is issued, and the
    # issue is what charges it to the job. Counting the supplier's bill as
    # well charged it twice: 100 bags bought for a job and 60 issued showed
    # as 64,000 of cost for 24,000 of cement used. What a bill spent on
    # stocked items comes off here; its hire, transport and services stay.
    # So does a bill accounts drew from the plant registers: those carry its cost already (equipment, below).
    stocked = pre.get("stocked") or {}
    # Before GST, like the contractors' bills and the client's: the tax is input credit, not cost.
    from app.services.commitments import bill_cost as before_gst, still_committed
    bill_cost = money(sum(before_gst(b) * (1.0 - stocked.get(b.id, 0.0)) for b in supplier_bills))

    # Material actually drawn from the store for this job. In the old store
    # issues are negative and returns positive, so the negated sum is what the
    # site consumed and a cancelled issue costs nothing. The Store Hub's issues
    # come on top, net of returns: it began from the old store's closing stock,
    # so neither repeats the other.
    material = money(-sum(m.value or 0 for m in pre["moves"].get(job.id, []))
                     + float((pre.get("hub_material") or {}).get(job.id, 0)))

    diaries = pre["diaries"].get(job.id, [])
    labour = money(sum(d.labour_cost or 0 for d in diaries))
    plant = money(sum(d.plant_cost or 0 for d in diaries))
    mandays = money(sum(d.total_mandays or 0 for d in diaries))

    # What the orders have still to be billed for, before GST: the billed part of an order is in the bills already, the
    # rest of it is still promised.
    committed = still_committed(pre["pos"].get(job.id, []), supplier_bills, ("Approved", "Awaiting Approval"))

    # What the contractors have billed us for and we have agreed to pay. This was
    # missing entirely, which flattered every project by the whole of its
    # subcontract cost.
    subcontract = money(sum(b.this_bill or 0 for b in pre["sub"].get(job.id, [])) - taken_sub.get("taxable", 0.0))

    # Diesel, hire, repairs and running costs of the machines that worked this site - kept
    # in the plant registers, so the diary lists only plant that is not.
    plant_costs = (pre.get("plant_costs") or {}).get(job.id) or {}
    equipment = money(plant_costs.get("total", 0.0))

    # Material issued to a contractor and taken back out of their bill: its cost is
    # inside what they billed, so it comes off here or it is counted twice.
    recovered = money((pre.get("recovered") or {}).get(job.id, 0.0))

    # Paid on expense vouchers charged to the site: the diesel, the lorry, the site's sundries, with no bill behind them.
    site_expenses = money((pre.get("expenses") or {}).get(job.id, 0.0))

    incurred = money(bill_cost + material + labour + plant + subcontract + equipment + site_expenses - recovered)
    budgeted = boq["budget"] if boq.get("budget") else (money(sum(pre["bom"].get(i, 0.0) for i in wo_ids)) if wo_ids else 0.0)

    # Invoiced is what the client was asked for; earned is that without its GST, as the RA bills are read.
    revenue = money(max(sum(invoice_before_gst(i) for i in invoices), certified))
    margin = money(revenue - incurred)
    forecast = money(incurred + committed)
    # Money spent within the project's allocated budget is its cost, not a loss - even while it is ahead of what has been
    # billed. Only what was spent past the budget is lost. A project with no budget set has nothing to measure against,
    # so it is never called a loss; it is shown as having no budget.
    loss = money(max(0.0, incurred - budgeted)) if budgeted else 0.0
    losing = loss > 0

    return {
        "job": {"id": job.id, "number": job.number or "", "name": job.name or "",
                "customer_name": job.customer_name or "", "status": job.status or "",
                "site_address": job.site_address or ""},
        "value": {
            "order_value": order_value,
            "quoted_value": money(job.quoted_value),
            "budgeted_cost": budgeted,
        },
        "earned": {
            "invoiced": invoiced, "collected": collected,
            "outstanding": money(invoiced - collected),
            "certified": certified, "retention_held": retention,
            "revenue": revenue,
        },
        "cost": {
            "supplier_bills": bill_cost,
            "subcontractors": subcontract,
            "material_from_store": material,
            "labour": labour,
            "plant": plant,
            "equipment": equipment,
            "equipment_breakdown": {k: money(plant_costs.get(k, 0.0)) for k in ("fuel", "rental", "hire", "maintenance", "expenses")},
            "site_expenses": site_expenses,
            "material_recovered_from_contractors": recovered,
            "incurred": incurred,
            "committed_not_yet_billed": committed,
            "forecast": forecast,
        },
        "result": {
            "margin": margin,
            "margin_percent": round(margin / revenue * 100, 1) if revenue else 0.0,
            "cost_per_manday": money(incurred / mandays) if mandays else 0.0,
            "mandays": mandays,
            "losing": losing,
            # How much was spent past the allocated budget: the loss, and the only part of the cost that is.
            "loss": loss,
            "no_budget": not budgeted,
            # Cost on the project and nothing billed for it yet.
            "not_billed": incurred > 0 and revenue <= 0,
            # Costing more than it was budgeted to is the earliest warning
            # there is, and it arrives long before the revenue does.
            "over_budget": bool(budgeted) and incurred > budgeted,
            "budget_used_percent": (round(incurred / budgeted * 100, 1)
                                    if budgeted else 0.0),
        },
    }


# WHAT NEEDS LOOKING AT TODAY
#
# Every figure below already exists on some screen. The point of gathering
# them is that nobody opens eleven screens on a Monday morning, so the things
# that quietly cost money - work built and never billed, a bill sitting
# uncertified, a store that has gone negative, a site that has not filed a
# diary - were only ever found by accident.
#
# Ordered by what it costs to ignore, not by which module it came from.
def attention_items(db, client_id):
    items = []
    jobs = {j.id: j for j in db.query(models.DBJob).filter(
        models.DBJob.client_id == client_id).all()}

    # --- work built and not yet claimed ---------------------------------
    unbilled_total, unbilled_orders = 0.0, 0
    over_run_total, over_run_orders = 0.0, 0
    placed = {w.id for w in db.query(models.DBWorkOrder.id).filter(
        models.DBWorkOrder.client_id == client_id,
        models.DBWorkOrder.status != "Draft").all()}
    if placed:
        measured, billed = measured_and_billed_for_all(db, client_id)
        per_order = {}
        for l in db.query(models.DBWorkOrderLine).filter(
                models.DBWorkOrderLine.work_order_id.in_(list(placed))).all():
            rate = unit_rate(l.rate)
            done = money(measured.get(l.id, 0.0))
            acc = per_order.setdefault(l.work_order_id, [0.0, 0.0])
            acc[0] += money(done - money(billed.get(l.id, 0.0))) * rate
            if done > qty3(l.qty):
                acc[1] += money(done - money(l.qty)) * rate
        for unbilled, over in per_order.values():
            if unbilled > 0:
                unbilled_total += unbilled
                unbilled_orders += 1
            if over > 0:
                over_run_total += over
                over_run_orders += 1

    if unbilled_total > 0:
        items.append({
            "kind": "unbilled", "severity": "money", "value": money(unbilled_total),
            "count": unbilled_orders, "view": "measurement-view",
            "title": "Work measured but not billed",
            "detail": "%s across %d order%s. It is already paid for in wages "
                      "and material." % (inr(unbilled_total), unbilled_orders,
                                         "" if unbilled_orders == 1 else "s"),
        })
    if over_run_total > 0:
        items.append({
            "kind": "over_run", "severity": "money", "value": money(over_run_total),
            "count": over_run_orders, "view": "measurement-view",
            "title": "Built past the order",
            "detail": "%s of work nothing covers. Raise a variation and it "
                      "becomes billable." % inr(over_run_total),
        })

    # --- bills waiting on somebody --------------------------------------
    waiting = db.query(models.DBRABill).filter(
        models.DBRABill.client_id == client_id,
        models.DBRABill.status == "SUBMITTED").all()
    from app.services.approval_steps import with_master
    waiting = with_master(db, "ra_bill", waiting)          # what is with somebody else is not yet the Master's to see to
    if waiting:
        items.append({
            "kind": "certify", "severity": "action",
            "value": money(sum(b.this_bill or 0 for b in waiting)),
            "count": len(waiting), "view": "measurement-view",
            "title": "RA bills awaiting certification",
            "detail": "%d bill%s worth %s cannot be paid until somebody signs."
                      % (len(waiting), "" if len(waiting) == 1 else "s",
                         inr(sum(b.this_bill or 0 for b in waiting))),
        })

    pending_vo = db.query(models.DBVariationOrder).filter(
        models.DBVariationOrder.client_id == client_id,
        models.DBVariationOrder.status == "SUBMITTED").all()
    pending_vo = with_master(db, "variation", pending_vo)
    if pending_vo:
        items.append({
            "kind": "variations", "severity": "action",
            "value": money(sum(v.value or 0 for v in pending_vo)),
            "count": len(pending_vo), "view": "measurement-view",
            "title": "Variations awaiting approval",
            "detail": "%s of extra work still to be agreed."
                      % inr(sum(v.value or 0 for v in pending_vo)),
        })

    # --- the store -------------------------------------------------------
    balances = current_stock(db, client_id)
    # The one level per item (the Store Hub's). Once the old store is moved into the Hub these balances are the Hub's, in
    # the base unit the level is kept in; before that they are the old store's, in the unit each line was booked in.
    from app.services.store_cutover import cutover_of
    from app.services.store_levels import company_reorder_levels, level_in
    levels, moved = company_reorder_levels(db, client_id), cutover_of(db, client_id) is not None
    at = {code: (float(levels[code][0]) if moved else level_in(levels[code], a.get("uom"))) if code in levels else 0.0
          for code, a in balances.items()}
    negative = [a for a in balances.values() if a["on_hand"] < 0]
    low = [a for code, a in balances.items() if at[code] and 0 <= a["on_hand"] < at[code]]
    if negative:
        items.append({
            "kind": "negative_stock", "severity": "wrong",
            "value": 0.0, "count": len(negative), "view": "stock-view",
            "title": "The store has gone negative",
            "detail": "%d item%s issued that was never booked in. Either a "
                      "delivery is unrecorded or something has walked."
                      % (len(negative), "" if len(negative) == 1 else "s"),
        })
    if low:
        items.append({
            "kind": "low_stock", "severity": "notice",
            "value": 0.0, "count": len(low), "view": "stock-view",
            "title": "Running low in the store",
            "detail": "%d item%s below the level somebody set."
                      % (len(low), "" if len(low) == 1 else "s"),
        })

    # --- the paperwork the site owes -------------------------------------
    drafts = db.query(models.DBSiteDiary).filter(
        models.DBSiteDiary.client_id == client_id,
        models.DBSiteDiary.status == "DRAFT").all()
    if drafts:
        items.append({
            "kind": "diaries", "severity": "notice", "value": 0.0,
            "count": len(drafts), "view": "diary-view",
            "title": "Site diaries not signed off",
            "detail": "%d day%s still in draft. An unsigned day is worth "
                      "nothing in a claim." % (len(drafts),
                                               "" if len(drafts) == 1 else "s"),
        })

    grn_drafts = db.query(models.DBGoodsReceipt).filter(
        models.DBGoodsReceipt.client_id == client_id,
        models.DBGoodsReceipt.status == "DRAFT").count() + db.query(DBStoreGrn).filter(
        DBStoreGrn.client_id == client_id,
        DBStoreGrn.status.in_(("DRAFT", "SUBMITTED", "APPROVED"))).count()
    if grn_drafts:
        items.append({
            "kind": "receipts", "severity": "notice", "value": 0.0,
            "count": grn_drafts, "view": "stores-view",
            "title": "Deliveries not posted",
            "detail": "%d receipt%s open. Material is not in the store until "
                      "it is posted." % (grn_drafts,
                                         "" if grn_drafts == 1 else "s"),
        })

    # --- money -----------------------------------------------------------
    today = date.today()
    overdue_in = 0.0
    for inv in db.query(models.DBInvoice).filter(
            models.DBInvoice.client_id == client_id).all():
        if (inv.status or "") in ("Draft", "Paid", "Cancelled", "Void"):
            continue
        if money(inv.due) > 0 and ageing_bucket(inv.due_date, today)[0] != "Not due":
            overdue_in += money(inv.due)
    if overdue_in > 0:
        items.append({
            "kind": "receivables", "severity": "money", "value": money(overdue_in),
            "count": 0, "view": "money-view",
            "title": "Owed to us, past due",
            "detail": "%s the customer should already have paid." % inr(overdue_in),
        })

    held = money(sum(b.retention_amount or 0 for b in db.query(
        models.DBRABill).filter(
            models.DBRABill.client_id == client_id,
            models.DBRABill.status.in_(("CERTIFIED", "PAID"))).all()))
    finished = {j.id for j in jobs.values()
                if (j.status or "").lower() == JOB_FINISHED}
    if held > 0 and finished:
        on_finished = money(sum(b.retention_amount or 0 for b in db.query(
            models.DBRABill).filter(
                models.DBRABill.client_id == client_id,
                models.DBRABill.job_id.in_(list(finished)),
                models.DBRABill.status.in_(("CERTIFIED", "PAID"))).all()))
        gone = released_by_job(db, client_id)
        on_finished = money(on_finished - sum(v for k, v in gone.items() if k in finished))
        if on_finished > 0:
            items.append({
                "kind": "retention", "severity": "money", "value": on_finished,
                "count": len(finished), "view": "money-view",
                "title": "Retention on finished jobs",
                "detail": "%s earned and still held back on work that is done."
                          % inr(on_finished),
            })

    items.extend(attention_elsewhere(db, client_id, jobs, today))

    # Worth money first, then things that are simply wrong, then the rest.
    rank = {"money": 0, "wrong": 1, "action": 2, "notice": 3}
    items.sort(key=lambda i: (rank.get(i["severity"], 9), -i["value"]))
    return items


def setup_progress(db, client_id):
    """How far a new business has got through setting itself up.

    A brand new account used to open on "nothing needs chasing - everything
    measured has been billed", which is true in the way that an empty ledger
    balances. It read as reassurance when the person looking at it had no
    idea where to start. These are the steps in the order a site actually
    takes them, each one done or not, with where to go to do it.
    """
    # Every count in one round trip: nine queries one after another cost nine round trips, which on a database across
    # an ocean was several seconds on every dashboard load after a save.
    from sqlalchemy import or_, select

    def count(model, *where):
        return select(func.count()).select_from(model).where(model.client_id == client_id, *where).scalar_subquery()
    (jobs, items, wo_count, placed, measured, billed, received_old, received_new, diaries, tenders) = db.query(
        count(models.DBJob), count(models.DBItem), count(models.DBWorkOrder),
        count(models.DBWorkOrder, or_(models.DBWorkOrder.status.is_(None), models.DBWorkOrder.status != "Draft")),
        count(models.DBMeasurement), count(models.DBRABill),
        count(models.DBGoodsReceipt, models.DBGoodsReceipt.status == "POSTED"), count(DBStoreGrn, DBStoreGrn.status == "POSTED"),
        count(models.DBSiteDiary), count(models.DBEstimate)).one()
    received = (received_old or 0) + (received_new or 0)
    steps = [
        {"key": "tender", "done": tenders > 0, "view": "estimates-view",
         "title": "Price a tender",
         "hint": "Build each rate up from material, labour and plant, add the margin, and submit. Winning it makes the work order."},
        {"key": "project", "done": jobs > 0, "view": "jobs-view",
         "title": "Set up a project",
         "hint": "The site the work is on and the customer it is for. A won tender opens one for you."},
        {"key": "items", "done": items > 0, "view": "workorders-view",
         "title": "Name what you sell and what you buy",
         "hint": "Deliverables get a code when you first price one on a work order. Materials can be added from a spreadsheet under Store."},
        {"key": "order", "done": wo_count > 0, "view": "workorders-view",
         "title": "Build a work order",
         "hint": "What was sold, line by line, with a rate against each."},
        {"key": "placed", "done": placed > 0, "view": "workorders-view",
         "title": "Place it",
         "hint": "Placing commits the prices. Until then it cannot be measured or billed."},
        {"key": "measured", "done": measured > 0, "view": "measurement-view",
         "title": "Record what has been built",
         "hint": "The measurement book. Bills are drawn from it, not typed."},
        {"key": "billed", "done": billed > 0, "view": "measurement-view",
         "title": "Draw up the first RA bill",
         "hint": "It claims whatever has been measured and not yet claimed."},
        {"key": "received", "done": received > 0, "view": "stores-view",
         "title": "Book a delivery into the store",
         "hint": "Raise a purchase order, then post the receipt when the lorry comes. Stock starts here."},
        {"key": "diary", "done": diaries > 0, "view": "diary-view",
         "title": "Keep the site diary",
         "hint": "Who turned up, what got built, what stopped it. Labour cost comes from here."},
    ]
    done = len([s for s in steps if s["done"]])
    return {"steps": steps, "done": done, "of": len(steps),
            "complete": done == len(steps),
            "next": next((s for s in steps if not s["done"]), None)}


def attention_payload(db, client_id):
    items = attention_items(db, client_id)
    return {
        "items": items,
        "setup": setup_progress(db, client_id),
        "summary": {
            "items": len(items),
            "money_at_stake": money(sum(i["value"] for i in items
                                        if i["severity"] == "money")),
            "needs_a_decision": len([i for i in items
                                     if i["severity"] == "action"]),
            "looks_wrong": len([i for i in items if i["severity"] == "wrong"]),
        },
    }


# PROJECT SCHEDULE: PLANNED AGAINST ACTUAL
#
# Each activity has its planned dates and, where it is a work order line, its
# progress read from the measurement book - on any date, because every entry
# in the book is dated. Where it is not, progress is reported and dated too.
# So the S-curve for any week in the past is what was true that week, and a
# late activity pushes its successors out by exactly how late it is.
def _d(value):
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def planned_percent(a, on):
    """Linear across the planned span; a milestone is all or nothing."""
    s, f = _d(a.planned_start), _d(a.planned_finish)
    if not s or not f:
        return 0.0
    if on < s:
        return 0.0
    if on >= f:
        return 100.0
    if a.is_milestone:
        return 0.0
    span = (f - s).days or 1
    return round((on - s).days / span * 100.0, 1)


class ScheduleContext:
    """Everything the progress of a job's activities is read from, loaded once.

    Dates are the programme's: what the engine works out from each row's Start, Days, predecessors and the project's
    calendar, not what was typed. Headings add up the rows under them, so the figures for the whole project come from
    the leaves (`leaves`), each with its share of the whole (`weight`), the same as the programme's roll-up."""

    def __init__(self, db, client_id, job_id):
        self.db, self.client_id, self.job_id = db, client_id, job_id
        self._prog = None
        self.acts = db.query(models.DBScheduleActivity).filter(
            models.DBScheduleActivity.client_id == client_id,
            models.DBScheduleActivity.job_id == job_id).order_by(
                models.DBScheduleActivity.display_order, models.DBScheduleActivity.id).all()
        line_ids = [a.work_order_line_id for a in self.acts if a.work_order_line_id]
        self.ordered, self.measures = {}, {}
        if line_ids:
            for l in db.query(models.DBWorkOrderLine).filter(
                    models.DBWorkOrderLine.id.in_(line_ids)).all():
                self.ordered[l.id] = l.qty or 0
            for m in db.query(models.DBMeasurement).filter(
                    models.DBMeasurement.line_id.in_(line_ids)).all():
                self.measures.setdefault(m.line_id, []).append((m.measured_on or "", m.quantity or 0))
        # Tied to a BOQ line: what the contractors have measured on it, dated, against the BOQ's quantity.
        keys = {a.measured_boq_key for a in self.acts if a.measured_boq_key and not a.work_order_line_id}
        self.boq_qty, self.boq_measures = {}, {}
        if keys:
            from app.services.boq import boq_given_to_contractors, boq_lines_of_job
            self.boq_qty = {l.key: l.quantity or 0 for l in boq_lines_of_job(db, client_id, job_id) if l.key in keys}
            shares = {}
            for key, g in boq_given_to_contractors(db, client_id, keys).items():
                for it in g["items"]:
                    if it in g.get("other_items", ()):
                        continue                    # measured in another unit than the BOQ's: not progress on its quantity
                    shares.setdefault(it, []).append((key, g["share"].get(it, 1.0)))
            if shares:
                for m in db.query(models.DBSubMeasurement).filter(models.DBSubMeasurement.item_id.in_(list(shares))).all():
                    for key, share in shares[m.item_id]:
                        self.boq_measures.setdefault(key, []).append((m.measured_on or "", (m.quantity or 0) * share))
        self.reports, self.last = {}, {}
        ids = [a.id for a in self.acts]
        if ids:
            for p in db.query(models.DBScheduleProgress).filter(
                    models.DBScheduleProgress.activity_id.in_(ids)).order_by(
                        models.DBScheduleProgress.reported_on, models.DBScheduleProgress.id).all():
                self.reports.setdefault(p.activity_id, []).append((p.reported_on or "", p.percent or 0))
                self.last[p.activity_id] = (p.reported_on or "", p.by_name or "")      # the latest report is the last one read

    def actual(self, a, on):
        """Done, as a percentage, on a given date."""
        iso = on.isoformat()
        if a.work_order_line_id and self.ordered.get(a.work_order_line_id):
            done = sum(q for d, q in self.measures.get(a.work_order_line_id, []) if d <= iso)
            pct = min(100.0, max(0.0, done / self.ordered[a.work_order_line_id] * 100.0))
        elif a.measured_boq_key and self.boq_qty.get(a.measured_boq_key):
            done = sum(q for d, q in self.boq_measures.get(a.measured_boq_key, []) if d <= iso)
            pct = min(100.0, max(0.0, done / self.boq_qty[a.measured_boq_key] * 100.0))
        elif a.id not in self.reports and (a.quantity or 0) > 0 and (a.qty_done or 0) > 0:
            pct = min(100.0, a.qty_done / a.quantity * 100.0)      # a quantity done typed on the programme, undated
        else:
            pct = 0.0
            for d, p in self.reports.get(a.id, []):
                if d <= iso:
                    pct = p
        if a.actual_finish and a.actual_finish <= iso:
            pct = 100.0
        return round(pct, 1)

    # --- the programme, worked out once, the first time it is asked for ---------------------------------------------
    def _work_out(self):
        # imported here: the programme service imports this module
        from types import SimpleNamespace
        from app.services.programme import programme_baseline, programme_calendar, programme_links, programme_rows
        from app.services.programme_engine import leaf_weights, schedule
        job = SimpleNamespace(id=self.job_id)
        self._cal, self._cal_shown = programme_calendar(self.db, self.client_id, job)
        self._links = programme_links(self.db, self.client_id, self.job_id, self.acts)
        today = date.today()
        self._prog = schedule(programme_rows(self.acts, lambda a: self.actual(a, today)), self._links, self._cal)
        self._baseline_head, self._base = programme_baseline(self.db, self.client_id, job)
        self._weight = leaf_weights(self._prog)
        names = {a.id: a.name or "" for a in self.acts}
        parent = {a.id: a.parent_id for a in self.acts if a.parent_id in names}
        self._path = {}
        for a in self.acts:
            up, p = [], parent.get(a.id)
            while p is not None and len(up) < 20:
                up.append(names[p])
                p = parent.get(p)
            self._path[a.id] = " > ".join(reversed(up))

    @property
    def prog(self):
        if self._prog is None:
            self._work_out()
        return self._prog

    @property
    def cal(self):
        return self.prog and self._cal

    @property
    def cal_shown(self):
        return self.prog and self._cal_shown

    @property
    def links(self):
        return self.prog and self._links

    @property
    def baseline_head(self):
        return self.prog and self._baseline_head

    @property
    def base(self):
        return self.prog and self._base

    @property
    def weight(self):
        """Leaf id -> its share of the whole project (they add up to 1)."""
        return self.prog and self._weight

    @property
    def leaves(self):
        """The rows that are work: everything but the headings."""
        return [a for a in self.acts if not self.prog.rows[a.id].summary]

    def path(self, a):
        """The headings above a row: "A-16 > Internal Painting"."""
        return self.prog and self._path.get(a.id, "")

    def dates(self, a):
        """When the programme has a row starting and ending (dates, or None for a row not scheduled yet)."""
        p = self.prog.rows[a.id]
        return p.start, p.end

    def planned(self, a, on):
        """Where the plan has a row by the end of a day: across its baseline dates if one is saved, else its current
        ones, a working day at a time; a milestone is all or nothing."""
        p = self.prog.rows[a.id]
        s, e, d = self.base.get(a.id, (p.start, p.end, p.days))
        if s is None or on < s:
            return 0.0
        if on >= e:
            return 100.0
        if a.is_milestone:
            return 0.0
        return round(min(100.0, self.cal.span(s, on) / max(1, d or self.cal.span(s, e)) * 100.0), 1)

    def overall(self, on, measure):
        """The whole project on a day, by each leaf's share: measure is self.actual or self.planned."""
        w = self.weight
        return round(sum(w.get(a.id, 0.0) * measure(a, on) for a in self.leaves), 1) if w else 0.0


def book_measured(a):
    """Its progress comes from a measurement book - the client order's, or the contractors' on a BOQ line - so nobody sets it by hand."""
    return bool(a.work_order_line_id or a.measured_boq_key)


def progress_from(a):
    return "measurement book" if a.work_order_line_id else "contractors' measurements" if a.measured_boq_key else "reported"


def _effective_status(a, done, state, slip):
    """What to show. Complete is complete. Otherwise what was set by hand stands - it is what the person editing said
    - except that work measured in the book, which nobody can set by hand, and work that has begun since "Not Started"
    was said. With nothing said, it is worked out: late or slipping, then under way, then not started. Whether it is
    overdue or slipping is shown beside the status in any case."""
    if done >= 100 or (a.status == "Completed" and not book_measured(a)):
        return "Completed"
    said = a.status if not book_measured(a) else ""
    if said == "Not Started" and done > 0:
        said = "In Progress"
    if said in ("Not Started", "In Progress", "Delayed"):
        return said
    if state == "late" or slip > 0:
        return "Delayed"
    if done > 0 or a.actual_start:
        return "In Progress"
    return "Not Started"


def status_after_progress(a, pct):
    """Work reported moves the status with it: begun is under way, finished is complete."""
    if book_measured(a):
        return
    if pct >= 100:
        a.status = "Completed"
    elif pct > 0 and (a.status or "") in ("", "Not Started", "Completed"):
        a.status = "In Progress"
    elif pct <= 0 and (a.status or "") == "Completed":
        a.status = "Not Started"


def reconcile_activity(db, a):
    """Bring an activity's start, finish and status into line with its progress reports as they stand. The latest report decides:
    at 100 the activity is finished (on the day it was reported); anything lower opens it again, and the finish date goes -
    an activity with a finish date counts as 100% whatever was reported after, so a lower figure would otherwise change nothing.
    Measured activities (progress from the measurement book) are left to the book."""
    if book_measured(a):
        return
    db.flush()
    reports = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
        models.DBScheduleProgress.reported_on, models.DBScheduleProgress.id).all()
    if not reports:
        return
    last = reports[-1]
    pct = float(last.percent or 0)
    if pct >= 100:
        a.actual_finish = a.actual_finish or last.reported_on
    else:
        a.actual_finish = ""
    started = next((r.reported_on for r in reports if (r.percent or 0) > 0), "")
    if started and not a.actual_start:
        a.actual_start = started
    status_after_progress(a, pct)


def schedule_view(db, client_id, job):
    """The activities with their planned and actual progress, the forecast
    that follows from both, and the curve."""
    ctx = ScheduleContext(db, client_id, job.id)
    today = date.today()
    by_id = {a.id: a for a in ctx.acts}
    leaves = ctx.leaves
    rows, forecast_finish = [], {}
    before = {}                                   # leaf -> the leaves it waits on (links that hold, not onto headings)
    for ln in ctx.links:
        if ln not in ctx.prog.broken_links and ln.predecessor in by_id and not ctx.prog.rows[ln.predecessor].summary:
            before.setdefault(ln.successor, []).append(ln.predecessor)

    def forecast(a, seen=()):
        """When it will finish: late predecessors push it; progress so far
        tells how fast it is going once it has started."""
        if a.id in forecast_finish:
            return forecast_finish[a.id]
        s, f = ctx.dates(a)
        if not s or not f:
            forecast_finish[a.id] = None
            return None
        dur = (f - s).days
        start = s
        for pid in before.get(a.id, []):
            if pid == a.id or pid in seen:
                continue
            pf = forecast(by_id[pid], seen + (a.id,))
            if pf and pf >= start:
                start = pf + timedelta(days=1)
        done = ctx.actual(a, today)
        if done >= 100:
            fin = _d(a.actual_finish) or min(today, f)
        elif done > 0 and _d(a.actual_start):
            elapsed = max(1, (today - _d(a.actual_start)).days)
            fin = today + timedelta(days=round(elapsed * (100 - done) / done))
            fin = max(fin, start + timedelta(days=dur)) if start > today else fin
        else:
            begin = max(start, today) if start <= today and done == 0 else start
            fin = begin + timedelta(days=dur)
        forecast_finish[a.id] = fin
        return fin

    staff = {e.id: employee_name(e) for e in db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id, models.DBEmployee.status != "terminated").all()}
    team_ids = {r[0] for r in db.query(models.DBEmployeeSite.employee_id).filter(
        models.DBEmployeeSite.client_id == client_id, models.DBEmployeeSite.job_id == job.id).all()}
    if job.manager_id:
        team_ids.add(job.manager_id)
    team_ids |= {a.assigned_to_id for a in ctx.acts if a.assigned_to_id}      # whoever already has work here stays listed
    for a in sorted(leaves, key=lambda x: ctx.dates(x)[0] or date.max):      # earliest first: their forecasts feed the later ones
        forecast(a)
    names = {a.id: a.code or a.name or "" for a in ctx.acts}
    # Hindrances on the register against each activity (rejected ones explain nothing).
    held = {}
    for aid, n in db.query(models.DBHindrance.activity_id, models.DBHindrance.number).filter(
            models.DBHindrance.client_id == client_id, models.DBHindrance.job_id == job.id,
            models.DBHindrance.activity_id.isnot(None), models.DBHindrance.status != "Rejected").all():
        held.setdefault(aid, []).append(n or "")
    for a in leaves:
        plan = ctx.planned(a, today)
        done = ctx.actual(a, today)
        fin = forecast(a)
        ps, pf = ctx.dates(a)
        p = ctx.prog.rows[a.id]
        # Late is measured against the baseline - what was promised - not against the plan as it stands today, which the
        # engine moves along with every late predecessor (an activity pushed back a month would otherwise never be "late").
        # With no baseline saved, the plan is all there is to measure against.
        b = ctx.base.get(a.id)
        bs, bf = (b[0], b[1]) if b else (ps, pf)
        slip = (fin - bf).days if fin and bf else 0
        days_late = (today - bf).days if bf and today > bf and done < 100 else 0
        delay = max(0, slip, days_late)
        explained = bool(held.get(a.id) or a.delay_reason)
        state = ("done" if done >= 100 else
                 "late" if bf and today > bf else
                 "behind" if plan - done > 10 else
                 "not started" if done == 0 and plan == 0 else "on track")
        pred = by_id.get(a.depends_on_id) or (by_id.get(before[a.id][0]) if before.get(a.id) else None)
        rows.append({
            "id": a.id, "code": a.code or "", "name": a.name or "",
            "wbs": p.wbs, "path": ctx.path(a), "boq_ref": a.boq_ref or "", "uom": a.uom or "", "quantity": a.quantity or 0.0,
            "qty_done": round(done * (a.quantity or 0.0) / 100.0, 3),
            "planned_start": ps.isoformat() if ps else "", "planned_finish": pf.isoformat() if pf else "",
            "actual_start": a.actual_start or "", "actual_finish": a.actual_finish or "",
            "weight": money(a.weight), "share_percent": round(ctx.weight.get(a.id, 0.0) * 100, 1),
            "depends_on_id": a.depends_on_id, "depends_on": ", ".join(names[i] for i in before.get(a.id, [])) or (pred.code or pred.name if pred else ""),
            "work_order_line_id": a.work_order_line_id, "measured_boq_key": a.measured_boq_key or "", "is_milestone": bool(a.is_milestone),
            "progress_from": progress_from(a),
            "planned_percent": plan, "actual_percent": done,
            "forecast_finish": fin.isoformat() if fin else "", "slip_days": slip, "state": state,
            "status": _effective_status(a, done, state, slip), "stored_status": a.status or "", "notes": a.notes or "",
            "assigned_to_id": a.assigned_to_id, "assigned_to": staff.get(a.assigned_to_id, "") if a.assigned_to_id else "",
            "overdue": bool(days_late), "days_late": days_late,
            "delayed": bool(done < 100 and delay > 0) or state == "behind",
            "baseline_start": bs.isoformat() if bs else "", "baseline_finish": bf.isoformat() if bf else "",
            "measured_against": "baseline" if b else "plan",
            # Days behind what was promised: the forecast (or actual) finish past the baseline one, or how far past it today is.
            "delay_days": delay, "hindrances": held.get(a.id, []), "delay_reason": a.delay_reason or "", "delay_note": a.delay_note or "",
            # Late and nothing on record to say why: a hindrance against it, or a reason, is wanted.
            "needs_reason": delay > 0 and not explained,
            "predecessor_code": pred.code or pred.name if pred else ""})

    def overall(on):
        return ctx.overall(on, ctx.planned), ctx.overall(on, ctx.actual)

    starts = [ctx.dates(a)[0] for a in leaves if ctx.dates(a)[0]]
    finishes = [ctx.dates(a)[1] for a in leaves if ctx.dates(a)[1]]
    curve = []
    if starts and finishes:
        cur, end = min(starts), max(max(finishes), today)
        while cur <= end + timedelta(days=6):
            p, d_ = overall(cur)
            curve.append({"week": cur.isoformat(), "planned": p,
                          "actual": d_ if cur <= today else None})
            cur += timedelta(days=7)
    plan_now, done_now = overall(today)
    project_finish = max([f for f in forecast_finish.values() if f] or [None]) if forecast_finish else None
    planned_end = max(finishes) if finishes else None
    # The finish that was promised: the baseline's, once one is saved; the project's delay is measured from it.
    base_ends = [ctx.base[a.id][1] for a in leaves if a.id in ctx.base]
    promised_end = max(base_ends) if base_ends else planned_end
    return {
        "job": {"id": job.id, "number": job.number, "name": job.name, "customer_name": job.customer_name or "",
                "site_address": job.site_address or "", "status": job.status or ""},
        "activities": rows, "curve": curve,
        # The project's own people: those placed on it, its manager, anyone already given work on it. A project with
        # nobody placed yet offers the whole company rather than an empty list.
        "employees": sorted(({"id": i, "name": n} for i, n in staff.items() if i in team_ids or not team_ids), key=lambda e: e["name"].lower()),
        "team_scope": "project" if team_ids else "company",
        "summary": {
            "start": min(starts).isoformat() if starts else "", "end": planned_end.isoformat() if planned_end else "",
            "duration_days": ((planned_end - min(starts)).days + 1) if starts and planned_end else 0,
            "overdue": len([r for r in rows if r["overdue"]]), "milestones": len([r for r in rows if r["is_milestone"]]),
            "milestones_done": len([r for r in rows if r["is_milestone"] and r["state"] == "done"]),
            "activities": len(rows), "planned_percent": plan_now, "actual_percent": done_now,
            "variance": round(done_now - plan_now, 1),
            "late": len([r for r in rows if r["state"] == "late"]),
            "behind": len([r for r in rows if r["state"] == "behind"]),
            "done": len([r for r in rows if r["state"] == "done"]),
            "planned_finish": planned_end.isoformat() if planned_end else "",
            "baseline_finish": promised_end.isoformat() if promised_end else "",
            "measured_against": "baseline" if base_ends else "plan",
            "forecast_finish": project_finish.isoformat() if project_finish else "",
            "slip_days": (project_finish - promised_end).days if project_finish and promised_end else 0,
            "delayed": len([r for r in rows if r["delay_days"] > 0 and r["actual_percent"] < 100]),
            "unexplained": len([r for r in rows if r["needs_reason"]])}}


_MONTHS = {m.lower(): i for i, m in enumerate(
    ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def parse_sheet_date(text):
    """A date off a programme sheet, in whatever form somebody typed it: "14-Oct-26", "10/14/2026", or already ISO
    (an Excel date cell reads as ISO already, via cell_text)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        pass
    m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})$", text)
    if m:
        a, b, y = (int(x) for x in m.groups())
        y = y + 2000 if y < 100 else y
        for day, month in ((a, b), (b, a)):      # a sheet mixes 14-Oct-26 (day-month) and 10/14/2026 (month-day)
            if 1 <= month <= 12 and 1 <= day <= 31:
                try:
                    return date(y, month, day)
                except ValueError:
                    continue
        return None
    m = re.match(r"^(\d{1,2})[-\s]([A-Za-z]{3,})[-\s](\d{2,4})$", text)
    if m and _MONTHS.get(m.group(2)[:3].lower()):
        y = int(m.group(3))
        y = y + 2000 if y < 100 else y
        try:
            return date(y, _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
        except ValueError:
            return None
    return None


_BLOCK_SNO = re.compile(r"^[A-Za-z]$|^\d+\.00$")


def classify_schedule_rows(rows):
    """A programme sheet's rows, told apart by their own indentation: a block heading (bold, or a bare letter, or an
    SL.No ending .00) is a label and nothing is created from it; the row that follows it at that same, shallower
    indent is an Activity; anything indented one step deeper under it is a Task; deeper still is folded into the
    nearest Task's own text as a dated note, since Planning & Progress goes no further than Activity and Task.

    Returns (parsed, warnings): parsed is every row read as a line with no date on it, or unreadable, left out and
    counted in warnings rather than silently making a wrong Activity.
    """
    out, warnings = [], []
    activity_indent = task_indent = None
    cur_activity = cur_task = None
    for n, r in enumerate(rows):
        sno, text, s, f = r.get("sno", ""), r.get("text", ""), r.get("start"), r.get("finish")
        if not text:
            continue
        if r.get("bold") or _BLOCK_SNO.match(sno.strip().rstrip(".")):
            cur_activity = cur_task = activity_indent = task_indent = None
            continue
        if s is None or f is None:
            warnings.append("Row %d (%s): no readable start and end date, so it was left out." % (n + 1, text[:50]))
            continue
        if f < s:
            warnings.append("Row %d (%s): finishes before it starts, so it was left out." % (n + 1, text[:50]))
            continue
        indent = r.get("indent", 0)
        if activity_indent is None or indent <= activity_indent:
            out.append({"kind": "activity", "sno": sno, "text": text, "start": s.isoformat(), "finish": f.isoformat(), "tasks": []})
            cur_activity, activity_indent = len(out) - 1, indent
            cur_task = task_indent = None
        elif cur_task is None or indent <= task_indent:
            out.append({"kind": "task", "sno": sno, "text": text, "start": s.isoformat(), "finish": f.isoformat(), "under": cur_activity})
            cur_task, task_indent = len(out) - 1, indent
        else:
            out[cur_task]["text"] += "; %s (%s to %s)" % (text, s.isoformat(), f.isoformat())
    return out, warnings


def schedule_import_preview(db, client_id, job, raw, sheet_name=""):
    from app.core.sheets import read_xlsx_outline, sheet_note
    rows = read_xlsx_outline(raw, sheet_name)
    if not rows:
        raise HTTPException(400, "Nothing could be read from that sheet." + sheet_note())
    header_at, header, cols = None, [], {}
    for i, r in enumerate(rows[:30]):
        vals = [v.lower().replace(" ", "").replace(".", "") for v in r["values"]]
        sno_at = next((j for j, v in enumerate(vals) if v in ("slno", "sno")), None)
        text_at = next((j for j, v in enumerate(vals) if "item" in v or "activ" in v or "descri" in v), None)
        start_at = next((j for j, v in enumerate(vals) if v == "start" or "startdate" in v), None)
        end_at = next((j for j, v in enumerate(vals) if v in ("end", "finish") or "enddate" in v or "finishdate" in v), None)
        if text_at is not None and start_at is not None and end_at is not None:
            header_at, cols = i, {"sno": sno_at, "text": text_at, "start": start_at, "finish": end_at}
            break
    if header_at is None:
        raise HTTPException(400, "No Start and End date columns were found, next to a description column." + sheet_note())
    body = []
    text_col = cols["text"]
    for r in rows[header_at + 1:]:
        v = r["values"]
        get = lambda k: (v[cols[k]].strip() if cols.get(k) is not None and cols[k] < len(v) else "")
        indent = r["indents"][text_col] if text_col < len(r["indents"]) else 0.0
        bold = r["bolds"][text_col] if text_col < len(r["bolds"]) else False
        body.append({"sno": get("sno"), "text": get("text"), "start": parse_sheet_date(get("start")),
                     "finish": parse_sheet_date(get("finish")), "indent": indent, "bold": bold})
    parsed, warnings = classify_schedule_rows(body)
    if not parsed:
        raise HTTPException(400, "Nothing on that sheet read as an activity or a task with real dates." + sheet_note())
    return {"rows": parsed, "warnings": warnings,
            "message": "%d activit%s, %d task%s read. Check them, then import." % (
                len([p for p in parsed if p["kind"] == "activity"]), "y" if len([p for p in parsed if p["kind"] == "activity"]) == 1 else "ies",
                len([p for p in parsed if p["kind"] == "task"]), "" if len([p for p in parsed if p["kind"] == "task"]) == 1 else "s")}


def schedule_import_confirm(db, client_id, job, rows, actor_name=""):
    """What the preview found (as the person has checked and possibly fixed it) made real: an Activity per
    activity row, chained finish-to-start in the order given, and a Task under each of its own rows."""
    if not rows:
        raise HTTPException(400, "Nothing to import.")
    n = db.query(models.DBScheduleActivity).filter(models.DBScheduleActivity.job_id == job.id).count()
    made_activity, prev, tasks = {}, None, 0
    for i, r in enumerate(rows):
        text = (r.get("text") or "").strip()[:200]
        s, f = _d(r.get("start")), _d(r.get("finish"))
        if not text or not s or not f or f < s:
            continue
        if r.get("kind") == "activity":
            a = models.DBScheduleActivity(client_id=client_id, job_id=job.id, code="A%d" % ((n + len(made_activity) + 1) * 10),
                                          name=text, planned_start=s.isoformat(), planned_finish=f.isoformat(),
                                          depends_on_id=prev, display_order=n + len(made_activity))
            db.add(a)
            db.flush()
            made_activity[i] = a.id
            prev = a.id
        elif r.get("kind") == "task":
            under = made_activity.get(r.get("under"))
            if under is None:
                continue
            db.add(models.DBScheduleTask(client_id=client_id, job_id=job.id, activity_id=under, task_date=s.isoformat(),
                                         text=text, created_by_name=actor_name))
            tasks += 1
    if not made_activity:
        raise HTTPException(400, "Nothing valid to import.")
    return "%d activit%s with %d task%s imported." % (len(made_activity), "y" if len(made_activity) == 1 else "ies",
                                                       tasks, "" if tasks == 1 else "s")


def boq_order_lines(db, client_id, boq_id):
    """Item code -> the line of a client work order made from this BOQ. An activity tied to that line takes its progress
    from the measurement book."""
    out = {}
    for wo in db.query(models.DBWorkOrder).filter(models.DBWorkOrder.client_id == client_id, models.DBWorkOrder.boq_id == boq_id).all():
        for wl in db.query(models.DBWorkOrderLine).filter(models.DBWorkOrderLine.work_order_id == wo.id).all():
            if wl.fg_code:
                out.setdefault(wl.fg_code.upper(), wl.id)
    return out


def schedule_from_boq(db, client_id, job, start, finish, by="section", actor_name=""):
    """Draw the programme from the project's BOQ: the work the client's sheet lists, put on the plan.

    By section (the default): one activity per section of the BOQ, its priced lines as the activity's tasks, so the
    activity moves as each line is done - partly or wholly - here or in the site diary. By item: one activity per priced
    line, and where a client work order was made from the BOQ, tied to that order's line so its progress comes from the
    measurement book. Either way each is weighted by what it is worth and spread end to end across the span given; a
    first draft to be moved about. What was drawn before is not drawn again."""
    boq = db.query(models.DBBoq).filter(models.DBBoq.client_id == client_id, models.DBBoq.job_id == job.id).first()
    if boq is None:
        raise HTTPException(409, "This project has no BOQ yet. Make one under Projects, BOQ, then draw the programme from it.")
    s, f = _d(start), _d(finish)
    if not s or not f or f <= s:
        raise HTTPException(400, "Give the span the work runs across.")
    if by not in ("section", "item"):
        raise HTTPException(400, "Draw by section or by item.")
    rev = db.query(models.DBBoqRevision).filter(models.DBBoqRevision.boq_id == boq.id,
                                                models.DBBoqRevision.rev_no == boq.current_rev).first()
    lines = db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).order_by(
        models.DBBoqLine.display_order, models.DBBoqLine.id).all() if rev else []
    priced = lambda l: l.kind in ("item", "sub")
    first_line = lambda text: re.sub(r"\s+", " ", (text or "").split("\n")[0]).strip()[:200]

    # What goes on the plan: (key, name, weight, the lines under it).
    groups = []
    if by == "section":
        current = None
        from app.services.boq_outline import boq_outline, heading_trail
        outline, _, _ = boq_outline(lines)
        for l in lines:
            if l.kind == "section" and l.key not in outline:
                continue                                    # a line of work with nothing in it: what follows is not under it
            if l.kind == "section":
                current = [l.key, first_line(heading_trail(outline, l.key, " - ")) or "Section", 0.0, []]
                groups.append(current)
            elif priced(l):
                if current is None:
                    current = ["", "General works", 0.0, []]
                    groups.append(current)
                current[2] += 0.0 if l.rate_only else (l.amount or 0)
                current[3].append(l)
        groups = [g for g in groups if g[3]]
    else:
        groups = [[l.key, first_line(l.description), 0.0 if l.rate_only else (l.amount or 0), [l]] for l in lines if priced(l)]
    have = {a.boq_key for a in db.query(models.DBScheduleActivity.boq_key).filter(
        models.DBScheduleActivity.client_id == client_id, models.DBScheduleActivity.job_id == job.id).all() if a.boq_key}
    groups = [g for g in groups if not (g[0] and g[0] in have)]
    if not groups:
        raise HTTPException(409, "Everything in %s is already on the programme." % (boq.number or "the BOQ"))

    # A client order made from this BOQ measures the work: an item drawn on its own takes its progress from that book.
    wo_line = boq_order_lines(db, client_id, boq.id) if by == "item" else {}
    used_lines = {a.work_order_line_id for a in db.query(models.DBScheduleActivity.work_order_line_id).filter(
        models.DBScheduleActivity.job_id == job.id).all() if a.work_order_line_id}

    total = sum(g[2] for g in groups) or float(len(groups))
    span = (f - s).days
    cur, prev = s, None
    n = db.query(models.DBScheduleActivity).filter(models.DBScheduleActivity.job_id == job.id).count()
    tasks = 0
    for i, (key, name, weight, under) in enumerate(groups):
        share = max(1, round(span * ((weight if total and any(g[2] for g in groups) else 1.0) / total)))
        fin = min(f, cur + timedelta(days=share - 1)) if i < len(groups) - 1 else f
        line_id = None
        if by == "item":
            code = (under[0].item_code or "").upper()
            line_id = wo_line.get(code) if code and wo_line.get(code) not in used_lines else None
        a = models.DBScheduleActivity(
            client_id=client_id, job_id=job.id, code="A%d" % ((n + i + 1) * 10), name=name or "Work",
            planned_start=cur.isoformat(), planned_finish=fin.isoformat(), weight=money(weight),
            work_order_line_id=line_id, depends_on_id=prev, display_order=n + i, boq_key=key or "")
        db.add(a)
        db.flush()
        if by == "section":
            for l in under:
                db.add(models.DBScheduleTask(client_id=client_id, job_id=job.id, activity_id=a.id, task_date=cur.isoformat(),
                                             text=(("%s - " % l.item_code) if l.item_code else "") + first_line(l.description),
                                             created_by_name=actor_name))
                tasks += 1
        prev = a.id
        cur = min(f, fin + timedelta(days=1))
    db.flush()
    what = "%d activit%s" % (len(groups), "y" if len(groups) == 1 else "ies")
    if tasks:
        what += " with %d task%s" % (tasks, "" if tasks == 1 else "s")
    return "%s drawn from %s." % (what, boq.number or "the BOQ")


def activity_detail(db, client_id, a):
    """One activity in full, for its own page: where it stands, every task under it (all days), and the history of
    the progress reported on it."""
    job = job_or_404(db, client_id, a.job_id)
    row = next((r for r in schedule_view(db, client_id, job)["activities"] if r["id"] == a.id), None) or {}
    ctx = ScheduleContext(db, client_id, job.id)
    tasks = db.query(models.DBScheduleTask).filter(models.DBScheduleTask.client_id == client_id,
                                                   models.DBScheduleTask.activity_id == a.id).order_by(
        models.DBScheduleTask.task_date, models.DBScheduleTask.id).all()
    history = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
        models.DBScheduleProgress.reported_on.desc(), models.DBScheduleProgress.id.desc()).all()
    last = ctx.last.get(a.id, ("", ""))
    names = {a.id: ((a.code or "") + " " + (a.name or "")).strip()}
    from app.services.hindrances import hindrance_dict
    held = db.query(models.DBHindrance).filter(models.DBHindrance.client_id == client_id, models.DBHindrance.activity_id == a.id).order_by(
        models.DBHindrance.from_date.desc(), models.DBHindrance.id.desc()).all()
    return {"job": {"id": job.id, "number": job.number, "name": job.name},
            # What held it up, from the site's hindrance register: the record its delay is explained by.
            "hindrances": [hindrance_dict(h, names) for h in held],
            "activity": dict(row, editable=not book_measured(a), tasks_total=len(tasks), tasks_done=sum(1 for t in tasks if t.done),
                             tasks=[task_dict(t, names) for t in tasks], updated_on=last[0], updated_by=last[1]),
            "history": [{"on": h.reported_on or "", "percent": h.percent or 0, "qty_done": h.qty_done, "uom": a.uom or "",
                         "note": h.note or "", "by": h.by_name or ""} for h in history]}


def task_share(t):
    """How much of a task is done: all of it if it is done, else the part that has been reported."""
    return 100.0 if t.done else max(0.0, min(100.0, float(t.percent or 0.0)))


def task_dict(t, names=None):
    return {"id": t.id, "activity_id": t.activity_id, "activity": (names or {}).get(t.activity_id, ""), "date": t.task_date or "",
            "text": t.text or "", "done": bool(t.done), "percent": round(task_share(t), 1), "done_by_name": t.done_by_name or "", "done_at": t.done_at or "",
            "created_by_name": t.created_by_name or ""}


def sync_progress_from_tasks(db, client_id, activity_id, actor_name, on=None, diary_id=None):
    """An activity's progress follows its tasks: the share of them that are done. Each tick (or un-tick, add or removal)
    writes a dated report like any other, so the history is kept and the S-curve still reads true.

    An activity whose progress is measured in the book is left alone - the book is where that is changed - and so is
    one with no tasks at all, which keeps whatever was reported on it."""
    if not activity_id:
        return None
    a = db.query(models.DBScheduleActivity).filter(models.DBScheduleActivity.id == activity_id,
                                                   models.DBScheduleActivity.client_id == client_id).first()
    if a is None or book_measured(a):
        return None
    tasks = db.query(models.DBScheduleTask).filter(models.DBScheduleTask.activity_id == a.id).all()
    if not tasks:
        return None
    # Each task counts for its share: done is all of it, part done is the part, so the activity moves as the work does.
    pct = round(sum(task_share(t) for t in tasks) / len(tasks), 1)
    on = on or date.today().isoformat()
    last = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
        models.DBScheduleProgress.reported_on.desc(), models.DBScheduleProgress.id.desc()).first()
    if last is None or abs((last.percent or 0) - pct) > 0.001:
        db.add(models.DBScheduleProgress(client_id=client_id, activity_id=a.id, reported_on=on, percent=pct,
                                         note="From its tasks", by_name=actor_name, diary_id=diary_id))
    if pct > 0 and not a.actual_start:
        a.actual_start = on
    # Finished is what the tasks say: ticking the last one finishes it, un-ticking one opens it again.
    a.actual_finish = on if pct >= 100 else ""
    status_after_progress(a, pct)
    return pct


def apply_work_updates(db, client_id, job, updates, on, actor_name, diary_id=None):
    """Carry what a site diary says about the planned work into Planning & Progress: tasks ticked done (or put back), and
    an activity that has no tasks now so far along. Dated the diary's day, and recorded like any other progress report.

    Returns how many tasks and activities it moved. Anything that is not this site's, or whose progress is not the
    diary's to set (it comes from the measurement book, or from the activity's own tasks), is refused with the reason."""
    moved_tasks, moved_activities, touched = 0, 0, set()
    # Work cannot be reported for a day that has not come: progress counts from today at the latest.
    on = min(on, date.today().isoformat())
    for u in updates or []:
        if u.task_id:
            t = db.query(models.DBScheduleTask).filter(models.DBScheduleTask.id == u.task_id,
                                                       models.DBScheduleTask.client_id == client_id,
                                                       models.DBScheduleTask.job_id == job.id).first()
            if t is None:
                raise HTTPException(400, "A task in the work done is not on this site.")
            # What the diary says the task now is: all done, part done (a percentage), or not started.
            if u.percent is not None:
                if u.percent < 0 or u.percent > 100:
                    raise HTTPException(400, "How much of a task is done is a percentage between 0 and 100.")
                want_done, want_part = u.percent >= 100, (0.0 if u.percent >= 100 else float(u.percent))
            elif u.done is not None:
                want_done, want_part = bool(u.done), 0.0
            else:
                continue
            if want_done != bool(t.done) or abs(want_part - float(t.percent or 0.0)) > 0.001:
                if diary_id:
                    # Remember how the task stood before this diary touched it (the first time), so deleting the draft can put it back.
                    change = db.query(models.DBDiaryTaskChange).filter(models.DBDiaryTaskChange.diary_id == diary_id,
                                                                       models.DBDiaryTaskChange.task_id == t.id).first()
                    if change is None:
                        change = models.DBDiaryTaskChange(client_id=client_id, diary_id=diary_id, task_id=t.id, was_done=bool(t.done),
                                                          was_percent=float(t.percent or 0.0), was_done_by_name=t.done_by_name or "",
                                                          was_done_at=t.done_at or "")
                        db.add(change)
                    change.now_done, change.now_percent = want_done, want_part
                t.done, t.percent = want_done, want_part
                t.done_by_name = actor_name if (want_done or want_part) else ""
                t.done_at = ("%s %s" % (on, datetime.now().strftime("%H:%M"))) if want_done else ""
                moved_tasks += 1
                touched.add(t.activity_id)
        elif u.activity_id and u.percent is not None:
            a = db.query(models.DBScheduleActivity).filter(models.DBScheduleActivity.id == u.activity_id,
                                                           models.DBScheduleActivity.client_id == client_id,
                                                           models.DBScheduleActivity.job_id == job.id).first()
            if a is None:
                raise HTTPException(400, "An activity in the work done is not on this site.")
            pct = float(u.percent)
            if pct < 0 or pct > 100:
                raise HTTPException(400, "Progress is a percentage between 0 and 100.")
            if book_measured(a):
                raise HTTPException(409, "%s takes its progress from the measurement book. Measure the work instead." % (a.code or a.name))
            if db.query(models.DBScheduleTask.id).filter(models.DBScheduleTask.activity_id == a.id).first():
                raise HTTPException(409, "%s follows its tasks. Tick the tasks that were done instead." % (a.code or a.name))
            ctx = ScheduleContext(db, client_id, job.id)
            if abs(ctx.actual(a, _d(on) or date.today()) - pct) > 0.001:
                db.add(models.DBScheduleProgress(client_id=client_id, activity_id=a.id, reported_on=on, percent=pct,
                                                 note="From the site diary", by_name=actor_name, diary_id=diary_id))
                reconcile_activity(db, a)
                moved_activities += 1
    db.flush()
    for under in touched:
        sync_progress_from_tasks(db, client_id, under, actor_name, on, diary_id)
    return moved_tasks, moved_activities


def undo_diary_progress(db, client_id, diary):
    """Take back what a site diary did to Planning & Progress, for a draft that is being deleted: the progress reports it made are
    removed and the tasks it ticked go back as they were (unless somebody has changed them since - then they are left as they are).
    The activities involved are brought back into line with the reports that remain. Returns (reports removed, tasks put back)."""
    activity_ids, put_back = set(), 0
    for ch in db.query(models.DBDiaryTaskChange).filter(models.DBDiaryTaskChange.diary_id == diary.id,
                                                        models.DBDiaryTaskChange.client_id == client_id).all():
        t = db.query(models.DBScheduleTask).filter(models.DBScheduleTask.id == ch.task_id,
                                                   models.DBScheduleTask.client_id == client_id).first()
        if t is not None:
            activity_ids.add(t.activity_id)
            if bool(t.done) == bool(ch.now_done) and abs(float(t.percent or 0.0) - float(ch.now_percent or 0.0)) < 0.001:
                t.done, t.percent = bool(ch.was_done), float(ch.was_percent or 0.0)
                t.done_by_name, t.done_at = ch.was_done_by_name or "", ch.was_done_at or ""
                put_back += 1
        db.delete(ch)
    reports = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.diary_id == diary.id,
                                                         models.DBScheduleProgress.client_id == client_id).all()
    removed = len(reports)
    days = {}
    for r in reports:
        activity_ids.add(r.activity_id)
        days.setdefault(r.activity_id, set()).add(r.reported_on)
        db.delete(r)
    db.flush()
    for aid in activity_ids:
        if not aid:
            continue
        a = db.query(models.DBScheduleActivity).filter(models.DBScheduleActivity.id == aid,
                                                       models.DBScheduleActivity.client_id == client_id).first()
        if a is None or book_measured(a):
            continue
        if db.query(models.DBScheduleTask.id).filter(models.DBScheduleTask.activity_id == a.id).first():
            sync_progress_from_tasks(db, client_id, a.id, "", diary.diary_date)         # follows its tasks, which are back as they were
            continue
        left = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
            models.DBScheduleProgress.reported_on, models.DBScheduleProgress.id).all()
        if left:
            reconcile_activity(db, a)
        else:                                                                           # nothing reported any more: not started again
            if a.actual_finish in days.get(a.id, ()):
                a.actual_finish = ""
            if a.actual_start in days.get(a.id, ()):
                a.actual_start = ""
            status_after_progress(a, 0)
        # A start set by this diary's report goes if no earlier report stands behind it.
        if left and a.actual_start in days.get(a.id, ()) and not any((r.percent or 0) > 0 and r.reported_on <= a.actual_start for r in left):
            a.actual_start = next((r.reported_on for r in left if (r.percent or 0) > 0), "")
    db.flush()
    return removed, put_back


def planning_note(tasks, activities):
    """The words for what a saved diary moved in the plan, or nothing if it moved none."""
    bits = []
    if tasks:
        bits.append("%d task%s" % (tasks, "" if tasks == 1 else "s"))
    if activities:
        bits.append("%d activit%s" % (activities, "y" if activities == 1 else "ies"))
    return (" Planning & Progress updated: %s." % " and ".join(bits)) if bits else ""


def task_or_404(db, client_id, task_id):
    t = db.query(models.DBScheduleTask).filter(models.DBScheduleTask.id == task_id,
                                               models.DBScheduleTask.client_id == client_id).first()
    if not t:
        raise HTTPException(404, "Task not found")
    return t


def check_task(db, client_id, job, text, date_text, activity_id):
    """What a task needs: some words, a real date, and - if it is under an activity - one that is on this project."""
    words = (text or "").strip()
    if not words:
        raise HTTPException(400, "What is to be done?")
    if len(words) > 300:
        raise HTTPException(400, "Keep a task to 300 characters or fewer.")
    day = _d(date_text)
    if day is None:
        raise HTTPException(400, "Give the day as YYYY-MM-DD.")
    if activity_id and not db.query(models.DBScheduleActivity.id).filter(
            models.DBScheduleActivity.id == activity_id, models.DBScheduleActivity.job_id == job.id,
            models.DBScheduleActivity.client_id == client_id).first():
        raise HTTPException(400, "That activity is not on this project.")
    return words, day.isoformat()


def schedule_day(db, client_id, job, on=None, ahead_days=7):
    """What the site is meant to be doing on one day, read from the programme: the activities running that day with
    how much of each should be done by its end and how much is, those already past their finish and not done, and
    what starts in the next few days.

    The day's target is the share of an activity its plan puts on that day (an activity planned across ten days
    carries a tenth of itself on each); what it would take to be back on plan by the end of the day is the gap
    between where the plan has it and where the work actually is."""
    on = on or date.today()
    ctx = ScheduleContext(db, client_id, job.id)

    names = {a.id: ((a.code or "") + " " + (a.name or "")).strip() for a in ctx.acts}
    by_activity = {}
    for t in db.query(models.DBScheduleTask).filter(models.DBScheduleTask.client_id == client_id,
                                                     models.DBScheduleTask.job_id == job.id).order_by(
            models.DBScheduleTask.task_date, models.DBScheduleTask.id).all():
        by_activity.setdefault(t.activity_id, []).append(t)

    def promised(a):
        """When it was promised to finish: the baseline's finish, or the plan's with no baseline."""
        b = ctx.base.get(a.id)
        return b[1] if b else ctx.dates(a)[1]

    def row(a, bucket):
        s, f = ctx.dates(a)
        bf = promised(a)
        mine = by_activity.get(a.id, [])
        by_end = ctx.planned(a, on)
        before = ctx.planned(a, on - timedelta(days=1))
        done = ctx.actual(a, on)
        return {"id": a.id, "code": a.code or "", "name": a.name or "", "bucket": bucket,
                "wbs": ctx.prog.rows[a.id].wbs, "path": ctx.path(a), "boq_ref": a.boq_ref or "",
                "uom": a.uom or "", "quantity": a.quantity or 0.0, "qty_done": round(done * (a.quantity or 0.0) / 100.0, 3),
                "planned_start": s.isoformat() if s else "", "planned_finish": f.isoformat() if f else "",
                "is_milestone": bool(a.is_milestone), "progress_from": progress_from(a),
                "planned_percent": by_end, "actual_percent": done,
                "target_today": round(max(0.0, by_end - before), 1),
                # How far it moved on the day: done by its end less done by the end of the day before.
                "done_today": round(max(0.0, done - ctx.actual(a, on - timedelta(days=1))), 1),
                "to_catch_up": round(max(0.0, by_end - done), 1), "remaining": round(max(0.0, 100.0 - done), 1),
                "days_left": (f - on).days if f and bucket == "today" else None,
                "starts_in": (s - on).days if s and bucket == "soon" else None,
                "days_late": (on - bf).days if bf and bucket == "overdue" and on > bf else None,
                "baseline_finish": bf.isoformat() if bf else "",
                "updated_on": ctx.last.get(a.id, ("", ""))[0], "updated_by": ctx.last.get(a.id, ("", ""))[1],
                "editable": not book_measured(a),
                "tasks_total": len(mine), "tasks_done": sum(1 for t in mine if t.done),
                "tasks": [task_dict(t, names) for t in mine]}

    today_rows, overdue, soon, others = [], [], [], []
    for a in ctx.leaves:
        s, f = ctx.dates(a)
        done = ctx.actual(a, on)
        if not s or not f:
            others.append(row(a, "done" if done >= 100 else "later"))
        elif s <= on <= f and done < 100 and not (promised(a) and promised(a) < on):
            today_rows.append(row(a, "today"))
        elif (f < on or (promised(a) and promised(a) < on)) and done < 100:
            overdue.append(row(a, "overdue"))
        elif on < s <= on + timedelta(days=ahead_days):
            soon.append(row(a, "soon"))
        else:
            # Everything else on the site: finished work, and what starts further off. Listed so no activity goes missing.
            others.append(row(a, "done" if done >= 100 else "later"))
    soon.sort(key=lambda r: r["starts_in"])
    overdue.sort(key=lambda r: -(r["days_late"] or 0))
    today_rows.sort(key=lambda r: (-r["to_catch_up"], r["planned_finish"]))

    overall = ctx.overall(on, ctx.actual)
    planned = ctx.overall(on, ctx.planned)
    tasks = [task_dict(t, names) for t in db.query(models.DBScheduleTask).filter(
        models.DBScheduleTask.client_id == client_id, models.DBScheduleTask.job_id == job.id,
        models.DBScheduleTask.task_date == on.isoformat()).order_by(models.DBScheduleTask.id).all()]
    return {"job": {"id": job.id, "number": job.number, "name": job.name}, "date": on.isoformat(),
            "today": today_rows, "overdue": overdue, "soon": soon, "others": others, "tasks": tasks,
            "summary": {"working": len(today_rows), "overdue": len(overdue), "starting_soon": len(soon),
                        "done_percent": overall, "planned_percent": planned, "variance": round(overall - planned, 1)}}


ACTIVITY_STATUSES = ("Not Started", "In Progress", "Completed", "Delayed")


def _free_code(db, job_id, own_id, n):
    """A10, A20... - the first one on this project nobody has used."""
    have = {(c or "").strip().lower() for (c,) in db.query(models.DBScheduleActivity.code).filter(
        models.DBScheduleActivity.job_id == job_id, models.DBScheduleActivity.id != own_id).all()}
    k = n + 1
    while ("a%d" % (k * 10)) in have:
        k += 1
    return "A%d" % (k * 10)


def _apply_activity(db, client_id, job, a, body, actor_name=""):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "What is the activity?")
    s, f = _d(body.planned_start), _d(body.planned_finish)
    if not s or not f:
        raise HTTPException(400, "An activity needs its planned start and finish.")
    if f < s:
        raise HTTPException(400, "It cannot finish before it starts.")
    if body.depends_on_id:
        pred = db.query(models.DBScheduleActivity).filter(
            models.DBScheduleActivity.id == body.depends_on_id,
            models.DBScheduleActivity.job_id == job.id).first()
        if not pred:
            raise HTTPException(400, "It can only follow an activity on the same project.")
        # Refuse a loop: A after B after A would never start.
        seen, cur = {a.id}, pred
        while cur is not None:
            if cur.id in seen:
                raise HTTPException(400, "That would make the activities wait on each other for ever.")
            seen.add(cur.id)
            cur = db.query(models.DBScheduleActivity).filter(
                models.DBScheduleActivity.id == cur.depends_on_id).first() if cur.depends_on_id else None
    if body.work_order_line_id:
        line = db.query(models.DBWorkOrderLine).join(
            models.DBWorkOrder, models.DBWorkOrder.id == models.DBWorkOrderLine.work_order_id).filter(
            models.DBWorkOrderLine.id == body.work_order_line_id,
            models.DBWorkOrder.client_id == client_id, models.DBWorkOrder.job_id == job.id).first()
        if not line:
            raise HTTPException(400, "That work order line is not on this project.")
    boq_key = None if body.measured_boq_key is None else (body.measured_boq_key or "").strip()
    if boq_key:
        from app.services.boq import boq_lines_of_job
        if boq_key not in {l.key for l in boq_lines_of_job(db, client_id, job.id)}:
            raise HTTPException(400, "That BOQ line is not on this project's BOQ.")
    code = (body.code or "").strip()
    if code:
        clash = db.query(models.DBScheduleActivity).filter(
            models.DBScheduleActivity.job_id == job.id, models.DBScheduleActivity.id != a.id,
            func.lower(models.DBScheduleActivity.code) == code.lower()).first()
        if clash:
            raise HTTPException(409, "%s is already the code of \"%s\" on this project - codes are not repeated." % (clash.code, clash.name))
    status = (getattr(body, "status", "") or "").strip()
    if status and status not in ACTIVITY_STATUSES:
        raise HTTPException(400, "Status is one of: %s." % ", ".join(ACTIVITY_STATUSES))
    for what, raw in (("actual start", body.actual_start), ("actual finish", body.actual_finish)):
        if (raw or "").strip() and not _d(raw):
            raise HTTPException(400, "The %s as a date: 2026-09-30." % what)
    if _d(body.actual_start) and _d(body.actual_finish) and _d(body.actual_finish) < _d(body.actual_start):
        raise HTTPException(400, "It cannot finish before it starts.")
    if body.assigned_to_id:
        emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == body.assigned_to_id,
                                                 models.DBEmployee.client_id == client_id).first()
        if not emp:
            raise HTTPException(400, "That person is not an employee of this company.")
    a.assigned_to_id = body.assigned_to_id or None
    a.name, a.code = name, (body.code or "").strip()
    a.planned_start, a.planned_finish = s.isoformat(), f.isoformat()
    a.duration_days = None                         # both dates typed: they are its length
    a.weight = max(0.0, float(body.weight or 0))
    a.depends_on_id = body.depends_on_id or None
    a.work_order_line_id = body.work_order_line_id or None
    if boq_key is not None or a.work_order_line_id:
        a.measured_boq_key = "" if a.work_order_line_id else boq_key
    a.is_milestone = bool(body.is_milestone)
    a.actual_start = (body.actual_start or "").strip()
    a.actual_finish = (body.actual_finish or "").strip()
    a.notes = (getattr(body, "notes", "") or "").strip()[:2000]
    _set_status(db, client_id, a, status, actor_name)


def _set_status(db, client_id, a, status, actor_name):
    """A status picked by hand. Completed means it is done, so it reports 100% (dated, with whoever said so); an
    activity whose progress is measured in the book cannot be called complete until the book says so."""
    if status in ("Not Started", "In Progress", "Delayed") and not book_measured(a):
        last = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
            models.DBScheduleProgress.id.desc()).first()
        reported = (last.percent or 0) if last else 0
        if reported >= 100:
            raise HTTPException(409, "%s is reported 100%% complete. Report less progress first to open it again." % (a.code or a.name))
        if status == "Not Started" and reported > 0:
            raise HTTPException(409, "%s has %g%% reported, so it has started - choose In Progress, or report 0%% first." % (a.code or a.name, reported))
    a.status = status
    if status == "Completed":
        if book_measured(a):
            raise HTTPException(409, "%s takes its progress from the measurement book - it is complete when the book says so." % (a.code or a.name))
        on = date.today().isoformat()
        last = db.query(models.DBScheduleProgress).filter(models.DBScheduleProgress.activity_id == a.id).order_by(
            models.DBScheduleProgress.id.desc()).first()
        if not last or (last.percent or 0) < 100:
            db.add(models.DBScheduleProgress(client_id=client_id, activity_id=a.id, reported_on=on, percent=100.0,
                                             note="Marked completed", by_name=actor_name))
        if not a.actual_start:
            a.actual_start = a.planned_start
        if not a.actual_finish:
            a.actual_finish = on
    elif status in ("In Progress", "Delayed") and not a.actual_start and not book_measured(a):
        a.actual_start = date.today().isoformat()


def programme_summaries(db, client_id, jobs):
    """[(job, its programme summary)] for each job - the same as schedule_view(...)["summary"] one job at a time.

    Each job's programme is a dozen reads. On a database across a network they were done one job after another, so the
    attention list took seconds per project; read-only and independent, they now run side by side, each on its own
    short-lived session (up to four at once, well inside the connection pool). SQLite - the local file and the tests -
    keeps the plain loop."""
    if len(jobs) < 2 or db.get_bind().dialect.name == "sqlite":
        return [(j, schedule_view(db, client_id, j)["summary"]) for j in jobs]
    import contextvars
    from concurrent.futures import ThreadPoolExecutor
    from app.db.session import SessionLocal

    def one(job_id):
        s = SessionLocal()
        try:
            return schedule_view(s, client_id, s.get(models.DBJob, job_id))["summary"]
        finally:
            s.close()
    with ThreadPoolExecutor(max_workers=min(4, len(jobs))) as pool:
        # Each task carries a copy of this request's context (who is asking, which company), as the code it calls expects.
        futures = [pool.submit(contextvars.copy_context().run, one, j.id) for j in jobs]
        return [(j, f.result()) for j, f in zip(jobs, futures)]


def attention_elsewhere(db, client_id, jobs, today):
    items = []

    # --- certified RA bills not yet paid in full ------------------------
    settled = settled_amounts(db, client_id)
    owed, bills, oldest = 0.0, 0, 0
    for r in db.query(models.DBRABill).filter(
            models.DBRABill.client_id == client_id,
            models.DBRABill.status == "CERTIFIED").all():
        left = money((r.net_payable or 0) - settled.get(("ra_bill", r.id), 0.0))
        if left <= 0:
            continue
        # Client orders carry no payment term; thirty days from the signature
        # is what the standard conditions allow, and a list that flags a bill
        # certified this morning is a list nobody reads.
        bucket, days = ageing_bucket(r.certified_at, today)
        if days is not None and days <= RA_CREDIT_DAYS:
            continue
        owed = money(owed + left)
        bills += 1
        oldest = max(oldest, days or 0)
    if owed > 0:
        items.append({
            "kind": "ra_receivable", "severity": "money", "value": owed,
            "count": bills, "view": "ledger-view",
            "title": "Certified and not paid",
            "detail": "%s on %d RA bill%s certified more than %d days ago; the "
                      "oldest has waited %d days." % (inr(owed), bills,
                                                     "" if bills == 1 else "s",
                                                     RA_CREDIT_DAYS, oldest),
        })

    # --- earnest money left with the client ------------------------------
    stuck, stuck_n = 0.0, 0
    bids_due = []
    for l in db.query(models.DBLead).filter(models.DBLead.client_id == client_id).all():
        sync_lead_from_estimate(db, l)
        if (l.emd_amount or 0) > 0 and l.emd_paid_on and not l.emd_returned_on \
                and l.status in ("WON", "LOST", "DROPPED"):
            stuck = money(stuck + l.emd_amount)
            stuck_n += 1
        if l.status in ("NEW", "QUALIFIED", "ESTIMATING"):
            left = _days_until(l.bid_due_on)
            if left is not None and 0 <= left <= 7:
                bids_due.append((left, l))
    if stuck > 0:
        items.append({
            "kind": "emd", "severity": "money", "value": stuck, "count": stuck_n,
            "view": "leads-view",
            "title": "Earnest money not back",
            "detail": "%s of EMD on %d tender%s already decided. Ask for it; "
                      "nobody sends it unasked." % (inr(stuck), stuck_n,
                                                   "" if stuck_n == 1 else "s"),
        })
    if bids_due:
        bids_due.sort(key=lambda x: x[0])
        first_left, first = bids_due[0]
        items.append({
            "kind": "bids_due", "severity": "action", "value": 0.0,
            "count": len(bids_due), "view": "leads-view",
            "title": "Bids due this week",
            "detail": "%d tender%s to submit; %s is due %s." % (
                len(bids_due), "" if len(bids_due) == 1 else "s",
                first.title or first.number,
                "today" if first_left == 0 else "in %d day%s" % (first_left, "" if first_left == 1 else "s")),
        })

    # --- the programme ---------------------------------------------------
    late_acts, slipped, unexplained = 0, [], 0
    with_plan = {j for (j,) in db.query(models.DBScheduleActivity.job_id).filter(
        models.DBScheduleActivity.client_id == client_id).distinct().all()}
    live_jobs = [jobs[j] for j in with_plan if jobs.get(j) and (jobs[j].status or "") not in (JOB_FINISHED, "cancelled")]
    for job, s in programme_summaries(db, client_id, live_jobs):
        late_acts += s["late"]
        unexplained += s.get("unexplained", 0)
        if s["slip_days"] > 0:
            slipped.append((s["slip_days"], job))
    if late_acts or slipped:
        slipped.sort(key=lambda x: -x[0])
        worst = ("; %s finishes %d days after plan" % (slipped[0][1].name, slipped[0][0])
                 if slipped else "")
        items.append({
            "kind": "programme", "severity": "wrong" if slipped else "action", "value": 0.0,
            "count": late_acts, "view": "schedule-view",
            "title": "The programme is slipping",
            "detail": "%d activit%s past their baseline finish%s." % (
                late_acts, "y" if late_acts == 1 else "ies", worst),
        })
    # --- budget: headings costing more than the work done on them is worth ---
    try:
        from app.services.earned_value import overruns_for
        over = overruns_for(db, client_id, live_jobs)
    except Exception as exc:
        logger.error("Budget overrun check failed: %s", exc)
        over = []
    if over:
        over.sort(key=lambda x: -x[1]["over_by"])
        job0, h0 = over[0]
        items.append({
            "kind": "budget_overrun", "severity": "wrong", "value": money(sum(h["over_by"] for _, h in over)), "count": len(over),
            "view": "budgeting-view", "title": "Over budget for the work done",
            "detail": "%d BOQ heading%s cost more than their budget times the share done; the worst is %s on %s, %s over." % (
                len(over), "" if len(over) == 1 else "s", h0["description"][:60], job0.name or job0.number, inr(h0["over_by"])),
        })
    if unexplained:
        items.append({
            "kind": "delay_unexplained", "severity": "action", "value": 0.0, "count": unexplained, "view": "schedule-view",
            "title": "Delays with no reason",
            "detail": "%d late activit%s with no hindrance or reason recorded. Say why while it is fresh; a delay nobody explained "
                      "is the contractor's by default." % (unexplained, "y" if unexplained == 1 else "ies"),
        })

    # --- plant -----------------------------------------------------------
    due = [a for a in db.query(models.DBAsset).filter(
        models.DBAsset.client_id == client_id,
        models.DBAsset.status != "Disposed").all() if asset_service_state(a)["due"]]
    if due:
        items.append({
            "kind": "plant", "severity": "action", "value": 0.0, "count": len(due),
            "view": "equipment-view",
            "title": "Plant past its service or papers",
            "detail": "%s%s. A machine that breaks on site stops the contractor with it." % (
                ", ".join(a.name or a.code for a in due[:3]),
                " and %d more" % (len(due) - 3) if len(due) > 3 else ""),
        })

    # --- quality: cubes to crush, non-conformances past their date --------
    try:
        cubes = list_cubes_for(db, client_id)
        due = [d for c in cubes for d in c["due"] if d["overdue"] or d["today"]]
        below = [c for c in cubes if c["status"] == "below grade"]
        if due:
            items.append({"kind": "cubes_due", "severity": "action", "value": 0.0, "count": len(due),
                          "view": "quality-view", "title": "Cubes to crush",
                          "detail": "%d cube test%s due or overdue. A result nobody took is a pour "
                                    "nobody can vouch for." % (len(due), "" if len(due) == 1 else "s")})
        if below:
            items.append({"kind": "cubes_below", "severity": "wrong", "value": 0.0, "count": len(below),
                          "view": "quality-view", "title": "Concrete below grade",
                          "detail": ", ".join("%s %s" % (c["number"], c["location"]) for c in below[:3])})
        late = db.query(models.DBNcr).filter(models.DBNcr.client_id == client_id,
                                             models.DBNcr.status.notin_(("CLOSED", "REJECTED")),
                                             models.DBNcr.target_date != "",
                                             models.DBNcr.target_date < today.isoformat()).count()
        if late:
            items.append({"kind": "ncr_overdue", "severity": "action", "value": 0.0, "count": late,
                          "view": "quality-view", "title": "Non-conformances past their date",
                          "detail": "%d NCR%s still open after the date set to put it right."
                                    % (late, "" if late == 1 else "s")})
    except Exception as exc:
        logger.error("Quality items failed: %s", exc)

    # --- safety: permits run out and still open, injuries not closed -----
    stale = db.query(models.DBWorkPermit).filter(
        models.DBWorkPermit.client_id == client_id, models.DBWorkPermit.status == "ACTIVE",
        models.DBWorkPermit.valid_to != "",
        models.DBWorkPermit.valid_to < datetime.now().strftime("%Y-%m-%d %H:%M")).count()
    if stale:
        items.append({"kind": "permits_expired", "severity": "wrong", "value": 0.0, "count": stale,
                      "view": "safety-view", "title": "Permits run out, still open",
                      "detail": "%d permit%s to work past their time and not closed. Either the work "
                                "stopped and nobody closed it, or it is going on without a permit."
                                % (stale, "" if stale == 1 else "s")})
    serious = db.query(models.DBSafetyIncident).filter(
        models.DBSafetyIncident.client_id == client_id, models.DBSafetyIncident.status == "OPEN",
        models.DBSafetyIncident.kind.in_(SERIOUS_KINDS)).count()
    if serious:
        items.append({"kind": "incidents_open", "severity": "wrong", "value": 0.0, "count": serious,
                      "view": "safety-view", "title": "Serious incidents not closed",
                      "detail": "%d lost-time injur%s or dangerous occurrence%s without a root cause "
                                "and a fix on record." % (serious, "y" if serious == 1 else "ies",
                                                          "" if serious == 1 else "s")})

    # --- goods on the road without an e-way bill --------------------------
    covered = {r for (r,) in db.query(models.DBEwayBill.source_ref).filter(
        models.DBEwayBill.client_id == client_id,
        models.DBEwayBill.status != "CANCELLED").all() if r}
    moved = {}
    for m in db.query(models.DBStockMovement).filter(
            models.DBStockMovement.client_id == client_id,
            models.DBStockMovement.kind == "TRANSFER_OUT").all():
        moved[m.source_ref] = money(moved.get(m.source_ref, 0.0) - (m.value or 0))
    moved.update(hub_transfers_out(db, client_id))
    bare = [ref for ref, v in moved.items() if v > EWAY_THRESHOLD and ref not in covered]
    if bare:
        items.append({
            "kind": "eway", "severity": "wrong", "value": 0.0, "count": len(bare),
            "view": "eway-view",
            "title": "Moved without an e-way bill",
            "detail": "%s: over fifty thousand rupees of goods on the road with no "
                      "e-way bill recorded. A lorry stopped without one is fined." % ", ".join(sorted(bare)[:4]),
        })

    # --- enquiries that will not make a comparison ------------------------
    thin = []
    for r in db.query(models.DBRfq).filter(models.DBRfq.client_id == client_id,
                                           models.DBRfq.status == "OPEN").all():
        quotes = db.query(models.DBRfqQuote).filter(models.DBRfqQuote.rfq_id == r.id).count()
        left = _days_until(r.needed_by)
        if quotes < 3 and (left is None or left <= 7):
            thin.append(r)
    if thin:
        items.append({
            "kind": "rfq", "severity": "notice", "value": 0.0, "count": len(thin),
            "view": "rfq-view",
            "title": "Enquiries short of three quotes",
            "detail": "%d enquir%s with fewer than three prices in. One price "
                      "is not a comparison." % (len(thin), "y" if len(thin) == 1 else "ies"),
        })
    items.extend(release_attention(db, client_id, today))
    from app.services.subcontract_rules import subcontract_attention
    items.extend(subcontract_attention(db, client_id, today))
    items.extend(fixed_asset_attention(db, client_id))
    return items


def drawing_dict(db, d, detail=False):
    revs = db.query(models.DBDrawingRevision).filter(
        models.DBDrawingRevision.drawing_id == d.id).order_by(models.DBDrawingRevision.id.desc()).all()
    cur = revs[0] if revs else None
    out = {"id": d.id, "job_id": d.job_id, "number": d.number or "", "title": d.title or "",
           "discipline": d.discipline or "", "current_revision": d.current_revision or "",
           "status": d.status or "", "revisions": len(revs),
           "current_file_id": cur.file_id if cur else None,
           "received_on": cur.received_on if cur else "",
           "good_for_construction": (d.status or "") == "Good for construction"}
    if detail:
        names = {f.id: f.name for f in db.query(models.DBFile.id, models.DBFile.name).filter(
            models.DBFile.id.in_([r.file_id for r in revs if r.file_id] or [0])).all()}
        out["history"] = [{"id": r.id, "revision": r.revision, "status": r.status,
                           "received_on": r.received_on or "", "received_from": r.received_from or "",
                           "remarks": r.remarks or "", "file_id": r.file_id,
                           "file_name": names.get(r.file_id, ""),
                           "recorded_by_name": r.recorded_by_name or "",
                           "current": cur is not None and r.id == cur.id} for r in revs]
    return out


def parse_position(text):
    """A position from how people have one: "17.4239, 78.3413", or a Google
    Maps link with @17.4239,78.3413 or ?q=17.4239,78.3413 in it."""
    m = re.search(r"(-?\d{1,2}\.\d{3,})\s*,\s*(-?\d{1,3}\.\d{3,})", text or "")
    if not m:
        return None
    lat, lng = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def list_cubes_for(db, client_id):
    return [cube_dict(db, s) for s in db.query(models.DBCubeSet).filter(
        models.DBCubeSet.client_id == client_id).all()]


def fixed_asset_attention(db, client_id):
    have = {b.asset_id for b in db.query(models.DBAssetBook).filter(
        models.DBAssetBook.client_id == client_id).all()}
    bare = [a for a in db.query(models.DBAsset).filter(
        models.DBAsset.client_id == client_id, models.DBAsset.status != "Disposed").all()
        if (a.ownership or "Owned") == "Owned" and a.id not in have and (a.purchase_value or 0) > 0]
    if not bare:
        return []
    return [{"kind": "assets_unbooked", "severity": "notice", "value": 0.0, "count": len(bare),
             "view": "fixedassets-view", "title": "Owned assets with no depreciation",
             "detail": "%d owned asset%s carried at cost for ever. Set up the book so the "
                       "register shows what %s worth." % (len(bare), "" if len(bare) == 1 else "s",
                                                          "it is" if len(bare) == 1 else "they are")}]


# Names this module only needs once it is running. They come from modules that in turn need this one,
# so they are imported last, after everything above has been defined.
from app.services.crm import next_customer_code, settled_amounts, sync_lead_from_estimate
from app.services.hr import employee_name
from app.services.money import material_recovered_by_job
from app.services.quality import cube_dict
from app.services.subcontract_billing import _live_releases, release_attention, released_by_job
from app.services.into_books import plant_share_of_bills  # noqa: E402
