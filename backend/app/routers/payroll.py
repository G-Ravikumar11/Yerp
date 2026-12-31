"""The payroll endpoints."""
import base64
import csv
import io
import os
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from app import models
from app.db import get_db, get_read_db

from app.constants.common import PAYSLIP_META_FIELDS, PAYSLIP_PAY_INPUTS
from app.core.audit import log_audit
from app.core.public_url import public_url
from app.core.queries import by_id, prime
from app.core.auth import get_employee_user, is_master_session, require_items_access, require_owner, require_payroll_editor, require_people_admin
from app.core.auth import holds_master_or, master_or  # noqa: F401
from app.core.currency import esc, inr, money, money_text
from app.core.dates import _parse_date
from app.core.notifications import default_from_email, send_email_background
from app.core.serials import next_sequence_number
from app.core.sheets import sheet_response
from app.documents import ecr, esic
from app.documents import payslip as payslip_sheet
from app.documents.letterhead import letterhead
from app.services.document_authors import NOT_RECORDED, author_name
from app.services import claim_reimbursement, lop, pay_period, payroll_exports, payroll_month, staff_advances, statutory_rules
from app.services.payouts import FORMATS
from app.services.hr import ytd_totals
from app.services.income_tax import tds_function
from app.services.salary_revisions import employee_on, salary_on
from app.schemas.invoicing import SendInvoiceEmail
from app.schemas.payroll import PayrollRunRequest, PayslipCreate
from app.services.email import TRACKING_PIXEL
from app.services.bank_names import bank_of
from app.services.salary_structure import (BASES, COUNTS_AS, KINDS, attach_lines, components, default_counts_as, ensure_structure, percent_total,
                                           clean_extras, clean_parts, extras_on, once_line, person_structure, save_own, ONCE,
                                           structure_lines)
from app.services.payroll import off_days, off_rules, off_structure, paid_share, rules_of, pay_basis, proration_applies, record_days, recount_days, review_rows, compute_payslip_figures, find_overlapping_payslip, auto_payroll_enabled, off_salary, refill, rework_month, generate_payroll, pay_period_days, redraft_month, set_auto_payroll, PAYROLL_RUN_OVERRIDES
from app.services.wallet_ai import require_credit
from app.validators.common import validate_email_address


router = APIRouter()

REGISTER_LIMIT = 500          # payslips in one register download


@router.get("/api/payslips")
def get_payslips(request: Request, status: str = "", db: Session = Depends(get_read_db)):
    client = require_payroll_editor(request, db)
    query = db.query(models.DBPayslip).filter(models.DBPayslip.client_id == client.id)
    if status:
        query = query.filter(models.DBPayslip.status == status)
    payslips = query.order_by(models.DBPayslip.created_at.desc()).all()
    prime(db, models.DBEmployee, [p.employee_id for p in payslips])
    month_states = {r.month: r.status for r in db.query(models.DBPayrollMonth).filter(models.DBPayrollMonth.client_id == client.id).all()}
    result = []
    for p in payslips:
        emp = by_id(db, models.DBEmployee, p.employee_id)
        month = payroll_month.month_of(p.period_end, p.period_start, p.pay_date)
        month_status = month_states.get(month, payroll_month.DRAFT)
        result.append({
            "month": month, "month_status": month_status, "can_send": payroll_month.may_be_sent(p, month_status),
            "id": p.id, "number": p.number,
            "employee_id": p.employee_id,
            "employee_name": f"{emp.first_name} {emp.last_name}" if emp else "",
            "employee_email": emp.email if emp else "",
            "period_start": p.period_start, "period_end": p.period_end,
            "pay_date": p.pay_date, "gross_pay": p.gross_pay,
            "tax_amount": p.tax_amount, "total_deductions": p.total_deductions,
            # The statutory breakdown, for the payroll list: what is taken from the person, and what the company adds.
            "employee_pf": p.retirement or 0.0, "employer_pf": p.employer_pf or 0.0,
            "employer_epf": p.employer_epf or 0.0, "employer_eps": p.employer_eps or 0.0,
            "employee_esi": p.insurance or 0.0, "employer_esi": p.employer_esi or 0.0,
            "professional_tax": p.professional_tax or 0.0,
            "working_days": p.working_days or 0.0, "lop_days": p.lop_days or 0.0, "paid_days": p.paid_days or 0.0,
            "advance_recovery": p.advance_recovery or 0.0, "reimbursement": p.reimbursement or 0.0,
            "net_pay": p.net_pay, "status": p.status, "sent": p.sent,
            "created_at": p.created_at,
        })
    return result


@router.post("/api/payslips")
def create_payslip(request: Request, body: PayslipCreate, allow_overlap: bool = False, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == body.employee_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if body.period_start and body.period_end:
        p_start, p_end = _parse_date(body.period_start), _parse_date(body.period_end)
        if p_start and p_end and p_end < p_start:
            raise HTTPException(status_code=400, detail="Period end cannot be before period start")
    if not allow_overlap:
        clash = find_overlapping_payslip(db, client.id, emp.id, body.period_start, body.period_end)
        if clash:
            raise HTTPException(
                status_code=409,
                detail=f"Payslip {clash.number} already covers {clash.period_start} to {clash.period_end} for this employee",
            )

    payroll_month.assert_open(db, client.id, payroll_month.month_of(body.period_end, body.period_start, body.pay_date))
    ps_number = next_sequence_number(db, models.DBPayslip, client.id, "PS-")
    emp = employee_on(db, emp, body.period_end)         # the salary of the period, if an increment came after it
    data = body.model_dump()
    data["advance_recovery"] = staff_advances.check_recovery(db, client.id, emp, body.advance_recovery)
    claims = claim_reimbursement.queued(db, client.id, emp.id)
    data["reimbursement"] = claim_reimbursement.total(db, claims)
    days, lines = pay_basis(db, client.id, emp, body.period_start, body.period_end, data, use_structure=body.use_structure is not False)
    figures = compute_payslip_figures(emp, data, lines, tds_function(db, client.id, emp, body.period_end),
                                      statutory_rules.for_period(db, client.id, body.period_end, body.period_start, body.pay_date))

    ps = models.DBPayslip(
        client_id=client.id, employee_id=body.employee_id, number=ps_number,
        period_start=body.period_start, period_end=body.period_end, pay_date=body.pay_date,
        status="Draft", notes=body.notes, pay_frequency=emp.pay_frequency or "",
        **figures,
    )
    record_days(ps, days)
    if lines is not None:
        attach_lines(ps, emp, lines)
    db.add(ps)
    claim_reimbursement.attach(db, ps, claims)
    log_audit(db, client.id, "payslip_created", "payslip", None, ps_number,
              f"{emp.first_name} {emp.last_name}: net {figures['net_pay']:.2f}", request)
    db.commit()
    db.refresh(ps)
    return {"id": ps.id, "number": ps.number, "gross_pay": ps.gross_pay, "net_pay": ps.net_pay, "message": "Payslip created"}


@router.post("/api/payroll/preview")
def preview_payroll(request: Request, body: PayrollRunRequest, db: Session = Depends(get_db)):
    """What a payroll run would pay each person, worked out and thrown away: nothing is saved or charged.

    The Master or HR only (payroll.manage). HR changes figures in the answer and sends them back to /api/payroll/run as `overrides`."""
    client = require_payroll_editor(request, db)
    if not body.period_start or not body.period_end or not body.pay_date:
        raise HTTPException(status_code=400, detail="Period start, period end and pay date are all required")
    p_start, p_end = _parse_date(body.period_start), _parse_date(body.period_end)
    if not p_start or not p_end:
        raise HTTPException(status_code=400, detail="Dates must be in YYYY-MM-DD format")
    if p_end < p_start:
        raise HTTPException(status_code=400, detail="Period end cannot be before period start")
    payroll_month.assert_open(db, client.id, payroll_month.month_of(body.period_end))
    try:
        result = generate_payroll(db, client.id, body.period_start, body.period_end, body.pay_date,
                                  employee_ids=body.employee_ids, include_attendance_hours=body.include_attendance_hours,
                                  skip_existing=body.skip_existing, overrides=body.overrides, dry_run=True)
    finally:
        db.rollback()
    return {"rows": result["rows"], "skipped": result["skipped"], "warnings": result["warnings"],
            "total_gross": result["total_gross"], "total_net": result["total_net"], "editable": list(PAYROLL_RUN_OVERRIDES)}


@router.post("/api/payroll/run")
def run_payroll(request: Request, body: PayrollRunRequest, db: Session = Depends(get_db)):
    """Generate payslips for a whole pay period in one transaction.

    Replaces the browser looping one request per employee, which had no
    atomicity and silently swallowed per-employee failures.
    """
    client = require_payroll_editor(request, db)
    if not body.period_start or not body.period_end or not body.pay_date:
        raise HTTPException(status_code=400, detail="Period start, period end and pay date are all required")
    p_start, p_end = _parse_date(body.period_start), _parse_date(body.period_end)
    if not p_start or not p_end:
        raise HTTPException(status_code=400, detail="Dates must be in YYYY-MM-DD format")
    if p_end < p_start:
        raise HTTPException(status_code=400, detail="Period end cannot be before period start")

    payroll_month.assert_open(db, client.id, payroll_month.month_of(body.period_end))
    result = generate_payroll(db, client.id, body.period_start, body.period_end, body.pay_date,
                              employee_ids=body.employee_ids, include_attendance_hours=body.include_attendance_hours,
                              skip_existing=body.skip_existing, overrides=body.overrides)
    created, skipped, warnings = result["created"], result["skipped"], result["warnings"]
    total_net, total_gross = result["total_net"], result["total_gross"]
    log_audit(db, client.id, "payroll_run", "payslip", None, f"{body.period_start}..{body.period_end}",
              f"{len(created)} payslips, net {total_net:.2f}", request)
    if result["corrected"]:
        log_audit(db, client.id, "payroll_days_corrected", "payslip", None, f"{body.period_start}..{body.period_end}",
                  "Paid days corrected: " + "; ".join(result["corrected"]), request)
    db.commit()
    return {
        "message": f"Generated {len(created)} payslip(s)",
        "created": created, "skipped": skipped, "warnings": warnings,
        "total_gross": money(total_gross), "total_net": money(total_net),
        "period_start": body.period_start, "period_end": body.period_end, "pay_date": body.pay_date,
    }


def _actor(request, db):
    """Who is acting, for the record: the Master, or the staff member holding payroll rights."""
    if is_master_session(request):
        return "Master"
    me = get_employee_user(request, db)
    return ("%s %s" % (me.first_name or "", me.last_name or "")).strip() if me else "HR"


def _month_from(body):
    return payroll_month.clean_month((body or {}).get("month"))


@router.get("/api/payroll/months")
def list_payroll_months(request: Request, db: Session = Depends(get_read_db)):
    """Every month that has payslips or a recorded status, newest first, with where it stands."""
    client = require_payroll_editor(request, db)
    rows = {r.month: r for r in db.query(models.DBPayrollMonth).filter(models.DBPayrollMonth.client_id == client.id).all()}
    slips = db.query(models.DBPayslip).filter(models.DBPayslip.client_id == client.id, models.DBPayslip.status != "Void").all()
    by_month = {}
    for p in slips:
        by_month.setdefault(payroll_month.month_of(p.period_end, p.period_start, p.pay_date), []).append(p)
    out, changes = [], pay_period.changes(db, client.id)
    for month in sorted((set(rows) | set(by_month)) - {""}, reverse=True):
        row = rows.get(month) or models.DBPayrollMonth(month=month, status=payroll_month.DRAFT)
        off = pay_period.off_dates(changes, month, by_month.get(month, [])) if row.status == payroll_month.DRAFT else []
        out.append({**payroll_month.as_dict(row, by_month.get(month, [])), **pay_period.as_dict(changes, month), "off_dates": len(off),
                    "off_salary": len(off_salary(db, client.id, by_month.get(month, []))) if row.status == payroll_month.DRAFT else 0,
                    "off_days": len(off_days(db, client.id, by_month.get(month, []))) if row.status == payroll_month.DRAFT else 0,
                    "off_rules": len(off_rules(db, client.id, by_month.get(month, []))) if row.status == payroll_month.DRAFT else 0,
                    "off_structure": len(off_structure(db, client.id, by_month.get(month, []))) if row.status == payroll_month.DRAFT else 0})
    return out


@router.get("/api/payroll/month")
def get_payroll_month(request: Request, month: str = "", db: Session = Depends(get_read_db)):
    client = require_payroll_editor(request, db)
    month = payroll_month.clean_month(month)
    row = payroll_month.get_month(db, client.id, month) or models.DBPayrollMonth(month=month, status=payroll_month.DRAFT)
    return payroll_month.as_dict(row, payroll_month.payslips_of(db, client.id, month))


@router.post("/api/payroll/month/approve")
def approve_payroll_month(request: Request, background_tasks: BackgroundTasks, body: dict = None, db: Session = Depends(get_db)):
    """Draft -> Approved. With "email payslips when the month is approved" on, everybody's payslip goes out at once."""
    client = require_payroll_editor(request, db)
    month = _month_from(body)
    row, slips = payroll_month.approve(db, client.id, month, _actor(request, db))
    log_audit(db, client.id, "payroll_month_approved", "payroll_month", row.id, month,
              "%d payslip(s), net %.2f" % (len(slips), sum(p.net_pay or 0 for p in slips)), request)
    emailed = _email_on_approval(request, db, client, month, slips, background_tasks)
    db.commit()
    return {"message": "Payroll for %s approved" % month + (emailed["message"] and "; " + emailed["message"]),
            "emails": emailed, **payroll_month.as_dict(row, slips)}


def _email_on_approval(request, db, client, month, slips, background_tasks):
    """Queues the month's payslip emails when the company has switched that on. Approving is never held up by it:
    anybody with no usable address, or a wallet that cannot cover the sending, is reported instead."""
    from app.services.employee_portal import attendance_settings_for
    from app.services.wallet_ai import require_credit
    settings = attendance_settings_for(db, client.id)
    out = {"enabled": bool(settings and settings.auto_email_on_approval), "queued": 0, "skipped": [], "message": ""}
    if not out["enabled"]:
        return out
    people = {e.id: e for e in db.query(models.DBEmployee).filter(
        models.DBEmployee.id.in_({p.employee_id for p in slips})).all()}
    ready = []
    for ps in slips:
        emp = people.get(ps.employee_id)
        if not emp or not emp.email or not validate_email_address(emp.email):
            out["skipped"].append(payroll_exports.full_name(emp) if emp else ps.number)
        elif ps.sent:
            continue                                    # already has it
        else:
            ready.append((ps, emp))
    if ready and not payslip_sheet.form_pdf.PDF_AVAILABLE:
        out["message"] = "payslips not emailed: this server cannot make the PDF to attach"
        return out
    if ready:
        try:
            require_credit(db, client.id, "payslip_send", len(ready), "month %s" % month)
        except HTTPException:
            out["message"] = "payslips not emailed: the wallet cannot cover %d email(s)" % len(ready)
            return out
        for ps, emp in ready:
            queue_payslip_email(request, db, client, ps, emp, background_tasks)
        out["queued"] = len(ready)
    out["message"] = "%d payslip(s) emailed" % out["queued"] + (
        ", %d without an email address" % len(out["skipped"]) if out["skipped"] else "")
    return out


@router.post("/api/payroll/month/pay")
def pay_payroll_month(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Approved -> Paid. Every payslip of the month is marked paid with it, and the salaries leave the bank book:
    `account_id`, `paid_on` and `reference` say which account, when, and the bank's reference."""
    client = require_payroll_editor(request, db)
    month, body = _month_from(body), body or {}
    row, slips = payroll_month.pay(db, client.id, month, _actor(request, db))
    try:
        account_id = int(body.get("account_id") or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Choose the account the salaries were paid from.")
    entry = payroll_month.book_payment(db, client.id, row, slips, _actor(request, db), account_id,
                                       str(body.get("paid_on") or ""), str(body.get("reference") or ""))
    if entry is not None:
        log_audit(db, client.id, "money_out", payroll_month.DOC, row.id, entry.number, "%s %s" % (entry.party_name, inr(entry.amount)), request)
    log_audit(db, client.id, "payroll_month_paid", "payroll_month", row.id, month,
              "%d payslip(s), net %.2f" % (len(slips), sum(p.net_pay or 0 for p in slips)), request)
    made = _recover_advances(request, db, client, slips)
    settled = claim_reimbursement.settle_on_release(db, client.id, slips, _actor(request, db))
    db.commit()
    taken = ("; %d salary advance(s) taken back, %s" % (len(made), inr(sum(e.amount or 0 for e in made)))) if made else ""
    booked = ("; %s entered in the bank book as %s" % (inr(entry.amount), entry.number)) if entry is not None else ""
    return {"message": "Payroll for %s marked paid%s%s" % (month, booked, taken), "entry_number": entry.number if entry is not None else "", "advances_recovered": len(made), "claims_settled": len(settled),
            **payroll_month.as_dict(row, slips)}


@router.post("/api/payroll/month/lock")
def lock_payroll_month(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Paid -> Locked. Nothing in the month can then be made, changed or deleted."""
    client = require_payroll_editor(request, db)
    month = _month_from(body)
    row = payroll_month.lock(db, client.id, month, _actor(request, db))
    log_audit(db, client.id, "payroll_month_locked", "payroll_month", row.id, month, "", request)
    db.commit()
    return {"message": "Payroll for %s locked" % month, **payroll_month.as_dict(row, payroll_month.payslips_of(db, client.id, month))}


@router.post("/api/payroll/month/reopen")
def reopen_payroll_month(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Locked -> Paid, so it can be corrected. The Master only, and a reason is required; both are kept in the audit log."""
    client = require_payroll_editor(request, db)
    master_or(request, db, 'payroll.reopen')
    month = _month_from(body)
    row = payroll_month.reopen(db, client.id, month, _actor(request, db), (body or {}).get("reopen_reason"))
    log_audit(db, client.id, "payroll_month_reopened", "payroll_month", row.id, month,
              "Reopened by %s. Reason: %s" % (row.reopened_by, row.reopen_reason), request, user_name=row.reopened_by)
    db.commit()
    return {"message": "Payroll for %s reopened" % month, **payroll_month.as_dict(row, payroll_month.payslips_of(db, client.id, month))}


def _export_month(request, db, month):
    client = require_payroll_editor(request, db)
    month = payroll_month.clean_month(month)
    return client, month, payroll_exports.month_payslips(db, client.id, month)


def _refuse_left_out(left_out, what, allow_incomplete):
    """Somebody who cannot go in the file is named, not dropped quietly, unless the caller has said to leave them out."""
    if left_out and not allow_incomplete:
        names = "; ".join("%s (%s)" % (name, why) for name, why in left_out[:10])
        more = " and %d more" % (len(left_out) - 10) if len(left_out) > 10 else ""
        one = {"people": "person", "PF members": "PF member", "insured people": "insured person"}.get(what, what)
        count = "1 %s" % one if len(left_out) == 1 else "%d %s" % (len(left_out), what)
        raise HTTPException(status_code=400, detail="%s cannot go in the file: %s%s. Put the details right on their "
                                                    "records, or download without them." % (count, names, more))


def _file_headers(response, left_out):
    response.headers["X-Rows-Left-Out"] = str(len(left_out))
    return response


@router.get("/api/payroll/exports/neft")
def export_neft(request: Request, month: str = "", format: str = "xlsx", bank: str = "csv", account_id: int = 0,
                pay_on: str = "", allow_incomplete: bool = False, db: Session = Depends(get_read_db)):
    """The bank's bulk salary transfer file for a month, in one of the layouts the payment files use (hdfc, icici, sbi,
    axis, or csv for any bank's plain sheet). `account_id` is the bank account the salary goes out of: the ICICI and
    Axis layouts name it, and with it a payment to somebody at the same bank goes as a transfer within the bank.
    `format` (xlsx or csv) applies to the plain sheet; the banks' own layouts are always their CSV text."""
    client, month, pairs = _export_month(request, db, month)
    bank = (bank or "csv").lower()
    if bank not in FORMATS:
        raise HTTPException(status_code=400, detail="Choose the bank's layout: %s." % ", ".join(FORMATS))
    account = None
    if account_id:
        account = db.query(models.DBBankAccount).filter(models.DBBankAccount.id == account_id,
                                                        models.DBBankAccount.client_id == client.id).first()
        if account is None or account.kind == "Cash":
            raise HTTPException(status_code=400, detail="Choose the bank account the salary goes out of.")
    if bank in ("icici", "axis") and account is None:
        raise HTTPException(status_code=400, detail="The %s layout names the account the salary goes out of: choose it." % bank.upper())
    if account is not None and bank != "csv" and not (account.account_no or "").strip():
        raise HTTPException(status_code=400, detail="%s has no account number on file; the bank's file needs it." % account.name)
    on = (pay_on or "").strip()[:10]
    if on and not _parse_date(on):
        raise HTTPException(status_code=400, detail="Dates must be in YYYY-MM-DD format")
    header, rows, left_out = payroll_exports.salary_bank_file(db, client.id, pairs, month, bank, account, on or datetime.now().strftime("%Y-%m-%d"))
    _refuse_left_out(left_out, "people", allow_incomplete)
    if not rows:
        raise HTTPException(status_code=400, detail="Nobody in %s can be paid by bank transfer yet." % month)
    if bank == "csv":
        fmt = "csv" if format == "csv" else "xlsx"
        return _file_headers(sheet_response(header, rows, "Salary_NEFT_%s.%s" % (month, fmt), fmt, branded=False), left_out)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    if header:
        writer.writerow(header)
    writer.writerows(rows)
    return _file_headers(Response(content=buf.getvalue().encode("utf-8"), media_type="text/csv",
                                  headers={"Content-Disposition": 'attachment; filename="Salary_%s_%s.csv"' % (bank.upper(), month)}), left_out)


@router.get("/api/payroll/exports/ecr")
def export_ecr(request: Request, month: str = "", sep: str = "epfo", allow_incomplete: bool = False,
               db: Session = Depends(get_read_db)):
    """The EPFO ECR 2.0 text file for a month's PF, ready for the employer portal."""
    client, month, pairs = _export_month(request, db, month)
    lines, left_out = ecr.lines(pairs, statutory_rules.for_month(db, client.id, month))
    _refuse_left_out(left_out, "PF members", allow_incomplete)
    if not lines:
        raise HTTPException(status_code=400, detail="Nobody had PF deducted in %s." % month)
    return _file_headers(Response(content=ecr.text(lines, sep).encode("utf-8"), media_type="text/plain",
                                  headers={"Content-Disposition": 'attachment; filename="ECR_%s.txt"' % month}), left_out)


@router.get("/api/payroll/exports/esic")
def export_esic(request: Request, month: str = "", format: str = "xlsx", allow_incomplete: bool = False,
                db: Session = Depends(get_read_db)):
    """The month's ESIC return: each insured person's days, wages and both contributions."""
    client, month, pairs = _export_month(request, db, month)

    def days_of(ps, emp):
        # ESIC takes whole days. A payslip made before paid days were kept counts its period's working days.
        if (ps.working_days or 0) > 0:
            return int((ps.paid_days or 0) + 0.5)
        return int(pay_period_days(db, client.id, emp, ps)["work"] + 0.5)

    rows, left_out = esic.rows(pairs, days_of)
    _refuse_left_out(left_out, "insured people", allow_incomplete)
    if not rows:
        raise HTTPException(status_code=400, detail="Nobody had ESI deducted in %s." % month)
    fmt = "csv" if format == "csv" else "xlsx"
    return _file_headers(sheet_response(esic.HEADERS, rows, "ESIC_%s.%s" % (month, fmt), fmt, branded=False), left_out)


@router.get("/api/payroll/auto")
def get_auto_payroll(request: Request, db: Session = Depends(get_read_db)):
    """Whether payslips are drafted by themselves when a month ends."""
    client = require_payroll_editor(request, db)
    return {"enabled": auto_payroll_enabled(db, client.id)}


@router.put("/api/payroll/auto")
def put_auto_payroll(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Master (or HR) turns the automatic monthly payroll on or off."""
    client = require_payroll_editor(request, db)
    require_people_admin(request, db)
    enabled = bool((body or {}).get("enabled"))
    set_auto_payroll(db, client.id, enabled)
    log_audit(db, client.id, "payroll_auto_changed", "settings", None, "auto_payroll",
              "Automatic payroll turned " + ("on" if enabled else "off"), request)
    db.commit()
    return {"enabled": enabled, "message": "Automatic payroll is " + ("on" if enabled else "off")}


@router.get("/api/payroll/period")
def get_pay_period(request: Request, db: Session = Depends(get_read_db)):
    """The day the pay month starts on, the dates of the months around today, and from which month it may change."""
    client = require_payroll_editor(request, db)
    return pay_period.overview(db, client.id)


@router.get("/api/payroll/period/preview")
def preview_pay_period(request: Request, start_day: int = 1, from_month: str = "", first_start: str = "", db: Session = Depends(get_read_db)):
    """The dates a change of start day would give, before it is saved."""
    client = require_payroll_editor(request, db)
    done = pay_period.plan(db, client.id, start_day, from_month, first_start)
    return {k: v for k, v in done.items() if k != "changes"}


@router.put("/api/payroll/period")
def put_pay_period(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Master (or HR) sets the day the pay month starts on, from a month not yet approved. Payslips already made keep
    their dates; a draft month's can then be made again (/api/payroll/month/redraft)."""
    client = require_payroll_editor(request, db)
    require_people_admin(request, db)
    body = body or {}
    done = pay_period.save(db, client.id, body.get("start_day"), body.get("from_month"), str(body.get("first_start") or ""))
    first = done["first"]
    log_audit(db, client.id, "payroll_period_changed", "settings", None, "pay_period",
              "Pay month starts on day %d from %s (%s to %s)" % (done["changes"][-1]["start_day"], first["month"],
                                                                 first["period_start"], first["period_end"]), request)
    db.commit()
    return {"message": "Pay period saved", **pay_period.overview(db, client.id)}


@router.post("/api/payroll/month/redraft")
def redraft_payroll_month(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Makes a draft month's payslips again for its pay period, after the start day changed."""
    client = require_payroll_editor(request, db)
    month = _month_from(body)
    done = redraft_month(db, client.id, month)
    if done["created"]:
        log_audit(db, client.id, "payroll_month_redrafted", "payroll_month", None, month,
                  "%d payslip(s) made again for %s to %s" % (len(done["created"]), done["period_start"], done["period_end"]), request)
    db.commit()
    return {"message": "%d payslip(s) made again" % len(done["created"]), **done}


def _drafts(db, client, month):
    """A Draft month's payslips still open to change (one paid on its own is not)."""
    if payroll_month.status_of(db, client.id, month) != payroll_month.DRAFT:
        raise HTTPException(status_code=409, detail="Payroll for %s is no longer a draft, so it is not open for review." % month)
    return [p for p in payroll_month.payslips_of(db, client.id, month) if p.status != "Paid"]


@router.get("/api/payroll/month/review")
def get_month_review(request: Request, month: str = "", db: Session = Depends(get_read_db)):
    """A draft month's payslips in one table, with everything each net is made of, for HR to go through before approving."""
    client = require_payroll_editor(request, db)
    month = payroll_month.clean_month(month)
    slips = _drafts(db, client, month)
    rows, warnings = review_rows(db, client.id, slips)
    return {"month": month, "rows": rows, "warnings": warnings, "off_days": len(off_days(db, client.id, slips)),
            "off_rules": len(off_rules(db, client.id, slips)), "off_structure": len(off_structure(db, client.id, slips))}


def _review_edit(raw):
    """One payslip's changes from the review, checked: the figures HR may type (PAYROLL_RUN_OVERRIDES), the month's add-ons
    and deductions, `refill` for a changed salary structure, and `recount` to count the days again. An emptied tax goes back to
    being worked out, and emptied paid days to the attendance's own count."""
    raw, out = raw if isinstance(raw, dict) else {}, {}
    for key in PAYROLL_RUN_OVERRIDES:
        if key not in raw or (raw[key] in (None, "") and key != "tax_amount"):
            continue
        try:
            out[key] = float(raw[key] or 0)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="%s must be a number." % key.replace("_", " ").capitalize())
        if not 0 <= out[key] < 1e9:
            raise HTTPException(status_code=400, detail="%s cannot be negative." % key.replace("_", " ").capitalize())
    if "extras" in raw:
        out["extras"] = clean_extras(raw["extras"])
    if raw.get("refill"):
        out["refill"] = True
    if "paid_days" in raw and raw["paid_days"] in (None, ""):
        out["recount"] = "attendance"               # an emptied box goes back to what the attendance says
    elif raw.get("recount"):
        out["recount"] = True
    return out


@router.post("/api/payroll/month/review")
def post_month_review(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Works out, and with `save` keeps, HR's changes to a draft month: {month, edits: {payslip id: {...}}, save}. Answers with
    the changed payslips' rows. All of them are saved or, when one is refused, none."""
    client = require_payroll_editor(request, db)
    body = body or {}
    month, save = _month_from(body), body.get("save") is True
    slips = {str(p.id): p for p in _drafts(db, client, month)}
    edits = body.get("edits") if isinstance(body.get("edits"), dict) else {}
    changed = []
    try:
        for sid, raw in edits.items():
            ps = slips.get(str(sid))
            if ps is None:
                raise HTTPException(status_code=409, detail="One of these payslips was deleted or paid meanwhile. Open the review again.")
            emp = db.get(models.DBEmployee, ps.employee_id)
            who, was = "%s %s" % (emp.first_name, emp.last_name), ps.net_pay or 0
            try:
                _apply_edit(request, db, client, ps, emp, _review_edit(raw))
            except HTTPException as exc:
                raise HTTPException(status_code=exc.status_code, detail="%s: %s" % (who, exc.detail))
            log_audit(db, client.id, "payslip_updated", "payslip", ps.id, ps.number, "Reviewed: net %.2f to %.2f" % (was, ps.net_pay or 0), request)
            changed.append(ps)
        rows, warnings = review_rows(db, client.id, changed)
        recounted = {int(i) for i, raw in edits.items() if isinstance(raw, dict) and raw.get("recount")}
        warned = {w["payslip_id"] for w in warnings}
        warnings += [{"payslip_id": r["payslip_id"], "employee_id": r["employee_id"], "name": r["name"], "reason": "paid days were corrected by hand before, so check them against the new working days"}
                     for r in rows if r["days_typed"] and r["payslip_id"] in recounted and r["payslip_id"] not in warned]
        if save:
            db.commit()
    finally:
        if not save:
            db.rollback()
    return {"month": month, "rows": rows, "warnings": warnings, "saved": len(changed) if save else 0,
            "message": "%d payslip%s saved" % (len(changed), "" if len(changed) == 1 else "s") if save else ""}


@router.post("/api/payroll/month/rework")
def rework_payroll_month(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Works out again a draft month's payslips that do not come to the salary on the employee's record."""
    client = require_payroll_editor(request, db)
    month = _month_from(body)
    done = rework_month(db, client.id, month)
    for r in done["changed"]:
        log_audit(db, client.id, "payslip_updated", "payslip", None, r["number"],
                  "Worked out again on the full salary: net %.2f to %.2f" % (r["net_before"], r["net_pay"]), request)
    db.commit()
    return {"message": "%d payslip(s) worked out again" % len(done["changed"]), **done}


def _component_out(c):
    return {"id": c.id, "name": c.name, "kind": c.kind, "basis": c.basis, "percent": c.percent or 0.0,
            "counts_as": c.counts_as or default_counts_as(c.kind), "is_active": bool(c.is_active), "sort_order": c.sort_order}


def _component_values(body, current=None):
    """The fields of one component, checked. `current` is what it already is, for an edit that names only some of them."""
    cur = current or {}
    name = (body.get("name", cur.get("name")) or "").strip()
    kind = body.get("kind", cur.get("kind", "earning"))
    basis = body.get("basis", cur.get("basis", "percent"))
    if not name or len(name) > 60:
        raise HTTPException(status_code=400, detail="Give the component a name of up to 60 characters.")
    if kind not in KINDS:
        raise HTTPException(status_code=400, detail="A component is an earning or a deduction.")
    if basis not in BASES:
        raise HTTPException(status_code=400, detail="A component is a percentage of the monthly salary, the rest of it, or typed by hand on each payslip.")
    if basis == "balance" and kind != "earning":
        raise HTTPException(status_code=400, detail="Only an earning can be the rest of the salary.")
    try:
        percent = float(body.get("percent", cur.get("percent", 0)) or 0)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="The percentage must be a number.")
    if basis == "percent" and not 0 <= percent <= 100:
        raise HTTPException(status_code=400, detail="The percentage must be between 0 and 100.")
    counts_as = body.get("counts_as", cur.get("counts_as")) or default_counts_as(kind)
    if counts_as not in COUNTS_AS[kind]:
        counts_as = default_counts_as(kind)
    return {"name": name, "kind": kind, "basis": basis, "percent": percent if basis == "percent" else 0.0,
            "counts_as": counts_as, "is_active": bool(body.get("is_active", cur.get("is_active", True)))}


def _check_adds_up(db, client_id, values, component_id=None):
    """The earnings share out one salary: no more than 100% of it, and one component at most takes the rest."""
    if values["kind"] != "earning" or not values["is_active"]:
        return
    rows = [c for c in components(db, client_id, active_only=True) if c.kind == "earning"]
    others = [c for c in rows if c.id != component_id]
    if values["basis"] == "balance":
        taken = next((c.name for c in others if c.basis == "balance"), None)
        if taken:
            raise HTTPException(status_code=400, detail="%s already takes the rest of the salary. Change that one first." % taken)
    if values["basis"] == "percent":
        total = percent_total(others) + values["percent"]
        if total > 100 and total > percent_total(rows):
            raise HTTPException(status_code=400, detail="The earnings would come to %g%% of the salary. Lower another one first: together they cannot pass 100%%." % total)


@router.get("/api/payroll/rules")
def get_statutory_rules(request: Request, db: Session = Depends(get_read_db)):
    """The PF, ESI and professional tax rules payslips are made on: those of the month being worked on, and every version."""
    client = require_items_access(request, db, ("payroll.manage", "people.manage", "people.view"))
    return statutory_rules.overview(db, client.id)


@router.put("/api/payroll/rules")
def put_statutory_rules(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """New rules from a pay month on: {from_month, rules}. Months already approved keep the ones they were paid on."""
    client = require_payroll_editor(request, db)
    month, rules = statutory_rules.save(db, client.id, (body or {}).get("from_month"), (body or {}).get("rules"))
    log_audit(db, client.id, "statutory_rules_changed", "settings", None, month, statutory_rules.in_words(rules), request)
    db.commit()
    return {"message": "Rules saved from %s" % payroll_exports.month_label(month), **statutory_rules.overview(db, client.id)}


@router.delete("/api/payroll/rules/{from_month}")
def delete_statutory_rules(from_month: str, request: Request, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    month = statutory_rules.remove(db, client.id, from_month)
    log_audit(db, client.id, "statutory_rules_changed", "settings", None, month, "The company's own rules from this month taken away", request)
    db.commit()
    return {"message": "Rules from %s taken away" % payroll_exports.month_label(month), **statutory_rules.overview(db, client.id)}


@router.get("/api/salary-structure")
def get_salary_structure(request: Request, db: Session = Depends(get_db)):
    """What a month's pay is made of. Given its starting list the first time it is asked for."""
    client = require_payroll_editor(request, db)
    ensure_structure(db, client.id)
    db.commit()
    return {"base": "the employee's monthly salary", "components": [_component_out(c) for c in components(db, client.id)]}


@router.post("/api/salary-structure")
def add_salary_component(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    ensure_structure(db, client.id)
    values = _component_values(body or {})
    _check_adds_up(db, client.id, values)
    last = max([c.sort_order or 0 for c in components(db, client.id)] or [0])
    row = models.DBPayComponent(client_id=client.id, sort_order=last + 1, **values)
    db.add(row)
    log_audit(db, client.id, "salary_component_added", "salary_structure", None, row.name, "", request)
    db.commit()
    return {"message": "%s added" % row.name, "component": _component_out(row)}


@router.post("/api/salary-structure/reorder")
def reorder_salary_structure(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    rows = {c.id: c for c in components(db, client.id)}
    ids = [i for i in (body or {}).get("ids", []) if i in rows]
    if len(ids) != len(rows):
        raise HTTPException(status_code=400, detail="Send every component once, in the order wanted.")
    for order, i in enumerate(ids, start=1):
        rows[i].sort_order = order
    db.commit()
    return {"message": "Order saved"}


@router.put("/api/salary-structure/{component_id}")
def update_salary_component(component_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    row = db.query(models.DBPayComponent).filter(models.DBPayComponent.id == component_id,
                                                 models.DBPayComponent.client_id == client.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Component not found")
    values = _component_values(body or {}, _component_out(row))
    _check_adds_up(db, client.id, values, row.id)
    for key, val in values.items():
        setattr(row, key, val)
    log_audit(db, client.id, "salary_component_changed", "salary_structure", row.id, row.name,
              "%s %s%%" % (row.basis, row.percent), request)
    db.commit()
    return {"message": "%s saved" % row.name, "component": _component_out(row)}


@router.delete("/api/salary-structure/{component_id}")
def delete_salary_component(component_id: int, request: Request, db: Session = Depends(get_db)):
    """Payslips already made keep their own lines, so removing a component changes only the ones made from now on."""
    client = require_payroll_editor(request, db)
    row = db.query(models.DBPayComponent).filter(models.DBPayComponent.id == component_id,
                                                 models.DBPayComponent.client_id == client.id).first()
    if not row:
        raise HTTPException(status_code=404, detail="Component not found")
    log_audit(db, client.id, "salary_component_removed", "salary_structure", row.id, row.name, "", request)
    db.delete(row)
    db.commit()
    return {"message": "%s removed" % row.name}


def _person(db, client, emp_id):
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return emp


@router.get("/api/employees/{emp_id}/salary-structure")
def get_person_structure(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    """What this person's salary is made of: their own parts, or the company's until HR gives them their own."""
    client = require_payroll_editor(request, db)
    return person_structure(db, client.id, _person(db, client, emp_id))


@router.put("/api/employees/{emp_id}/salary-structure")
def put_person_structure(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """HR decides what one person's salary is made of, from now on: {parts, pf_enabled, esi_enabled, pt_enabled}. `salary`
    gives a first monthly salary to somebody who has none; an existing one changes on their record, as an increment."""
    client = require_payroll_editor(request, db)
    emp, body = _person(db, client, emp_id), body or {}
    who = "%s %s" % (emp.first_name, emp.last_name)
    if (emp.pay_frequency or "monthly") != "monthly":
        raise HTTPException(status_code=400, detail="%s is not paid by the month. Change how they are paid on their record first." % who)
    if (emp.salary or 0) <= 0:
        try:
            first = money(float(body.get("salary") or 0))
        except (TypeError, ValueError):
            first = 0.0
        if not 0 < first <= 10000000:
            raise HTTPException(status_code=400, detail="Give %s a monthly salary first." % who)
        emp.salary = first
        log_audit(db, client.id, "salary_set", "employee", emp.id, who, "Monthly salary set to %s" % money(first), request)
    parts = clean_parts(body.get("parts"), emp.salary)
    save_own(db, client.id, emp.id, parts)
    for flag in ("pf_enabled", "esi_enabled", "pt_enabled"):
        if isinstance(body.get(flag), bool):
            setattr(emp, flag, body[flag])
    off = [n for n, f in (("PF", "pf_enabled"), ("ESI", "esi_enabled"), ("Prof Tax", "pt_enabled")) if getattr(emp, f, None) is False]
    log_audit(db, client.id, "salary_structure_person", "employee", emp.id, who, "; ".join(
        "%s %s" % (p["name"], {"percent": "%g%%" % p["percent"], "fixed": "%.2f a month" % p["amount"]}.get(p["basis"], "the rest"))
        for p in parts) + (". Not deducted: " + ", ".join(off) if off else ""), request)
    db.commit()
    return {"message": "Salary structure of %s saved" % who, **person_structure(db, client.id, emp)}


@router.delete("/api/employees/{emp_id}/salary-structure")
def reset_person_structure(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Puts somebody back on the company's own structure."""
    client = require_payroll_editor(request, db)
    emp = _person(db, client, emp_id)
    save_own(db, client.id, emp.id, [])
    log_audit(db, client.id, "salary_structure_person", "employee", emp.id, "%s %s" % (emp.first_name, emp.last_name), "Back to the company's structure", request)
    db.commit()
    return {"message": "Back to the company's structure", **person_structure(db, client.id, emp)}


@router.get("/api/payslips/register.xlsx")
def download_payroll_register(request: Request, ids: str = "", month: str = "", from_month: str = "", to_month: str = "",
                              from_date: str = "", to_date: str = "", db: Session = Depends(get_read_db)):
    """Many payslips in one Excel sheet, a row each, with every column. `ids` is the payslips to include, comma
    separated. `month` (YYYY-MM) is one month's, `from_month` and `to_month` a stretch of months, void payslips left out;
    none given means every payslip. Declared ahead of the payslip routes so it is not read as an id."""
    client = require_payroll_editor(request, db)
    query = db.query(models.DBPayslip).filter(models.DBPayslip.client_id == client.id)
    if month.strip():
        from_month = to_month = month
    if from_month.strip() or to_month.strip():
        first = payroll_month.clean_month(from_month or to_month)
        last = payroll_month.clean_month(to_month or from_month)
        if last < first:
            first, last = last, first
        query = query.filter(models.DBPayslip.status != "Void", models.DBPayslip.period_end >= first + "-01",
                             models.DBPayslip.period_end <= last + "-31")
    if from_date.strip() or to_date.strip():
        # By the day each payslip is paid (its period's end when none is set), the same date the Payroll list filters on.
        lo, hi = from_date.strip(), to_date.strip()
        if (lo and not _parse_date(lo)) or (hi and not _parse_date(hi)):
            raise HTTPException(status_code=400, detail="Dates must be in YYYY-MM-DD format")
        if lo and hi and hi < lo:
            lo, hi = hi, lo
        paid_on = func.coalesce(func.nullif(models.DBPayslip.pay_date, ""), models.DBPayslip.period_end)
        query = query.filter(models.DBPayslip.status != "Void")
        if lo:
            query = query.filter(paid_on >= lo)
        if hi:
            query = query.filter(paid_on <= hi)
    if ids.strip():
        try:
            wanted = [int(x) for x in ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="ids must be payslip ids separated by commas")
        query = query.filter(models.DBPayslip.id.in_(wanted))
    slips = query.options(selectinload(models.DBPayslip.lines)).order_by(
        models.DBPayslip.period_end, models.DBPayslip.number).limit(REGISTER_LIMIT + 1).all()
    if not slips:
        raise HTTPException(status_code=404, detail="No payslips to put in the register")
    if len(slips) > REGISTER_LIMIT:
        raise HTTPException(status_code=400, detail="At most %d payslips at a time: narrow it by month first." % REGISTER_LIMIT)
    rows = db.query(models.DBEmployee, models.DBDepartment.name).outerjoin(
        models.DBDepartment, models.DBDepartment.id == models.DBEmployee.department_id).filter(
        models.DBEmployee.id.in_({p.employee_id for p in slips})).all()
    by_emp = {emp.id: (emp, name or "") for emp, name in rows}
    # By month, then by name, so each month is one block of people in the same order every time.
    slips.sort(key=lambda p: (payroll_month.month_of(p.period_end, p.period_start, p.pay_date),
                              ("%s %s" % (by_emp[p.employee_id][0].first_name, by_emp[p.employee_id][0].last_name)).lower()
                              if p.employee_id in by_emp else "", p.number or ""))
    payloads = [payslip_payload(db, client, p, light=True, row=by_emp.get(p.employee_id)) for p in slips]
    months = sorted({(p.period_end or p.period_start or "")[:7] for p in slips} - {""})
    span = months[0] if len(months) == 1 else ("%s to %s" % (months[0], months[-1]) if months else "")
    content = payslip_sheet.register_workbook(payloads, letterhead(db, client)["name"], span)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="Payroll_register_%s.xlsx"' % (span or "all")})


def _payslip_or_404(db, client, ps_id):
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    return ps


@router.get("/api/payslips/{ps_id}")
def get_payslip(ps_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_payroll_editor(request, db)
    return payslip_payload(db, client, _payslip_or_404(db, client, ps_id))


def _download(content, media_type, number, ext):
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (number or "payslip"))
    return Response(content=content, media_type=media_type,
                    headers={"Content-Disposition": 'attachment; filename="Payslip_%s.%s"' % (safe, ext)})


@router.get("/api/payslips/{ps_id}/pdf")
def download_payslip_pdf(ps_id: int, request: Request, db: Session = Depends(get_read_db)):
    """The payslip as a PDF, with every column of the sheet."""
    client = require_payroll_editor(request, db)
    if not payslip_sheet.form_pdf.PDF_AVAILABLE:
        raise HTTPException(503, "The PDF library is not installed on this server; the Excel file is still available.")
    ps = _payslip_or_404(db, client, ps_id)
    p = dict(payslip_payload(db, client, ps), raised_by=payslip_raised_line(db, ps))
    return _download(payslip_sheet.pdf_bytes(p), "application/pdf", p["number"], "pdf")


@router.get("/api/payslips/{ps_id}/xlsx")
def download_payslip_xlsx(ps_id: int, request: Request, db: Session = Depends(get_read_db)):
    """The payslip as an Excel workbook, with every column of the sheet."""
    client = require_payroll_editor(request, db)
    ps = _payslip_or_404(db, client, ps_id)
    p = dict(payslip_payload(db, client, ps), raised_by=payslip_raised_line(db, ps))
    return _download(payslip_sheet.workbook(p), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", p["number"], "xlsx")


def payslip_raised_line(db, ps):
    """Who made the payslip; '' where nobody is on record, and the slip then says the company's payroll."""
    name = author_name(db, ps)
    return "" if name == NOT_RECORDED else "Raised by: %s" % name


def payslip_payload(db, client, ps, light=False, row=None):
    """A payslip with its employee and the day counts. `light` leaves out the company's head and the year to date,
    which a register of many payslips does not need; `row` is the employee and department name when already read."""
    # The employee with their department's name in one read, the totals straight from the payslips: this page made
    # fourteen round trips to the database, several of them the same lookup twice.
    if row is None and not light:
        row = db.query(models.DBEmployee, models.DBDepartment.name).outerjoin(
            models.DBDepartment, models.DBDepartment.id == models.DBEmployee.department_id).filter(
            models.DBEmployee.id == ps.employee_id).first()
    emp, dept_name = (row[0], row[1] or "") if row else (None, "")
    settings_rows = [] if light else db.query(models.DBSettings.key, models.DBSettings.value).filter(models.DBSettings.client_id == client.id).all()
    settings_map = {k: v for k, v in settings_rows}
    if settings_rows:
        # The company's settings are all here: the leave-accrual switch (read for the balance printed on the slip) is one.
        from app.services import leave_accrual
        leave_accrual.remember(db, client.id, settings_map.get(leave_accrual.ENABLED_KEY))
    ytd = ytd_totals(db, client.id, ps.employee_id, (ps.period_end or ps.pay_date or "")[:4]) if emp and not light else {}
    return {
        "id": ps.id, "number": ps.number,
        "employee_id": ps.employee_id,
        # Which month it belongs to. Where that month stands is on the list (one read for all of them), not here:
        # opening a payslip is held to a handful of reads.
        "month": payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date),
        "ytd": ytd,
        "employee": {
            "full_name": f"{emp.first_name} {emp.last_name}" if emp else "",
            "employee_id": emp.employee_id if emp else "",
            "email": emp.email if emp else "",
            "job_title": emp.job_title if emp else "",
            "level": emp.level if emp else "",
            "department_name": dept_name, "bank_name": bank_of(emp) if emp else "",
            "bank_account": emp.bank_account if emp else "", "tax_id": emp.tax_id if emp else "",
            "pay_frequency": emp.pay_frequency if emp else "",
            "start_date": emp.start_date if emp else "", "work_location": emp.work_location if emp else "",
            "uan_no": emp.uan_no or "", "esi_no": emp.esi_no or "",
            "aadhaar_masked": ("XXXX XXXX " + emp.aadhaar_no[-4:]) if emp.aadhaar_no else "",
        } if emp else {},
        "days": pay_period_days(db, client.id, emp, ps),
        "period_start": ps.period_start, "period_end": ps.period_end, "pay_date": ps.pay_date,
        "hours_worked": ps.hours_worked, "overtime_hours": ps.overtime_hours, "overtime_rate": ps.overtime_rate,
        "basic_salary": ps.basic_salary, "overtime_pay": ps.overtime_pay,
        "bonus": ps.bonus, "allowances": ps.allowances, "gross_pay": ps.gross_pay,
        "tax_amount": ps.tax_amount, "insurance": ps.insurance, "retirement": ps.retirement,
        "other_deductions": ps.other_deductions, "total_deductions": ps.total_deductions,
        "professional_tax": ps.professional_tax or 0.0,
        "employer_pf": ps.employer_pf or 0.0, "employer_epf": ps.employer_epf or 0.0,
        "employer_eps": ps.employer_eps or 0.0, "employer_esi": ps.employer_esi or 0.0,
        "working_days": ps.working_days or 0.0, "lop_days": ps.lop_days or 0.0, "paid_days": ps.paid_days or 0.0,
        # A standing deduction on the employee record is inside the total but
        # was never one of the shown lines, so a payslip did not add up.
        # Derived rather than stored, so payslips already issued reconcile too.
        "standing_deduction": money(
            (ps.total_deductions or 0) - (ps.tax_amount or 0) - (ps.insurance or 0)
            - (ps.retirement or 0) - (ps.other_deductions or 0) - (ps.professional_tax or 0) - (ps.advance_recovery or 0)),
        # Expense claims paid with this salary: in the net pay, outside the gross and so untaxed.
        "reimbursement": ps.reimbursement or 0.0,
        "reimbursed_claims": [] if light else [
            {"id": c.id, "number": c.number, "head": c.head, "amount": c.salary_amount or 0.0, "settled": c.status == "SETTLED"}
            for c in claim_reimbursement.on_payslip(db, ps)],
        # The salary advance taken back on this payslip, and the adjustment receipt written for it when it was released.
        "advance_recovery": ps.advance_recovery or 0.0,
        "advance_entry_id": ps.advance_entry_id,
        "net_pay": ps.net_pay, "status": ps.status, "sent": ps.sent, "notes": ps.notes,
        # The pay as the company's salary structure made it, line by line; empty for a payslip made without one.
        "monthly_salary": (emp.salary or 0) if (not emp or light) else (salary_on(db, emp, ps.period_end) or 0),
        "lines": [{"id": l.id, "name": l.name, "kind": l.kind, "basis": l.basis, "percent": l.percent,
                   "counts_as": l.counts_as, "amount": l.amount} for l in ps.lines],
        "company": {
            "name": settings_map.get("company_name", "") or (client.company_name or ""),
            "address": settings_map.get("company_address", "") or (client.address or ""),
            "email": settings_map.get("email", "") or (client.email or ""),
            "phone": settings_map.get("phone_number", "") or (client.phone_number or ""),
            "abn": settings_map.get("company_abn", "") or (client.abn or ""),
            "logo_url": client.logo_url or "",
        },
    }


def _correct_days(request, db, client, ps, emp, paid_days):
    """Puts HR's own paid days on a payslip and works its salary out again for them. The structure's earnings follow;
    amounts typed by hand for a component HR types stay. Without a structure the basic pay and allowances to use are returned."""
    then = employee_on(db, emp, ps.period_end)
    if (ps.working_days or 0) <= 0 or not proration_applies(then):
        raise HTTPException(status_code=400, detail="%s is not paid by the day, so there are no paid days to correct." % ps.number)
    was = ps.paid_days or 0.0
    try:
        days = lop.corrected({"working_days": ps.working_days, "active_days": was + (ps.lop_days or 0.0)}, paid_days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    record_days(ps, days)
    if days["paid_days"] != was:
        ps.days_typed = True
        log_audit(db, client.id, "payroll_days_corrected", "payslip", ps.id, ps.number,
                  "Paid days corrected: %s %s %g to %g" % (emp.first_name, emp.last_name, was, days["paid_days"]), request)
    return _pay_for_days(db, ps, then)


def _pay_for_days(db, ps, then):
    """Works the salary out again for the days now on a payslip: its lines, or without any the basic pay and allowances to use."""
    if not ps.lines:
        return {"basic_salary": lop.prorated(then.salary, paid_share(ps)), "allowances": lop.prorated(then.allowances or 0, paid_share(ps))}
    if not refill(db, ps, then):
        raise HTTPException(status_code=400, detail="The salary structure no longer applies to this employee. Delete the payslip and make it again.")
    return {}


@router.put("/api/payslips/{ps_id}")
def update_payslip(ps_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Edit a payslip and re-derive gross/net.

    Previously the totals were frozen while the components were editable, so an
    edited payslip reported a net figure that no longer matched its own lines.
    """
    client = require_payroll_editor(request, db)
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    if ps.status == "Paid":
        raise HTTPException(status_code=409, detail="A paid payslip cannot be edited")
    body = body or {}
    # Both the month it is in and, if the edit moves its dates, the month it would move to.
    payroll_month.assert_open(db, client.id, payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date),
                              payroll_month.month_of(body.get("period_end") or "", body.get("period_start") or ""))
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == ps.employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    for key in PAYSLIP_META_FIELDS:
        if key in body and body[key] is not None:
            setattr(ps, key, body[key])
    _apply_edit(request, db, client, ps, emp, body)
    log_audit(db, client.id, "payslip_updated", "payslip", ps.id, ps.number, f"Net: {ps.net_pay:.2f}", request)
    db.commit()
    return {
        "message": "Payslip updated",
        "gross_pay": ps.gross_pay, "total_deductions": ps.total_deductions, "net_pay": ps.net_pay,
    }


def _apply_edit(request, db, client, ps, emp, body):
    """Changes a payslip's pay as `body` asks and works its totals out again. Does not commit."""
    if body.get("reapply_structure"):
        factor = ps.paid_days / ps.working_days if (ps.working_days or 0) > 0 else 1.0     # the paid days it was made with
        fresh = structure_lines(db, client.id, employee_on(db, emp, ps.period_end), factor=factor,
                                extras=extras_on(ps.lines), rules=rules_of(db, ps))
        if fresh is None:
            raise HTTPException(status_code=400, detail="The salary structure does not apply to this employee: it needs a monthly salary.")
        attach_lines(ps, emp, fresh)
    prorated_pay = {}
    if body.get("recount"):
        # The days counted again on the days off, attendance and leave as they stand now ("attendance": HR's own correction too).
        then = employee_on(db, emp, ps.period_end)
        if (ps.working_days or 0) > 0 and proration_applies(then):
            recount_days(db, ps, then, keep_typed=body["recount"] != "attendance")
            prorated_pay = _pay_for_days(db, ps, then)
    if body.get("refill") and not refill(db, ps, employee_on(db, emp, ps.period_end)):
        raise HTTPException(status_code=400, detail="The salary structure does not apply to this employee: it needs a monthly salary.")
    if "extras" in body:
        # The add-ons and deductions of this month alone, all of them: what is sent replaces what was there.
        if not ps.lines:
            raise HTTPException(status_code=400, detail="This payslip was made without a salary structure, so it has no lines to add to.")
        wanted = [once_line(x) for x in clean_extras(body["extras"])]
        last = max((l.sort_order or 0) for l in ps.lines)
        ps.lines = [l for l in ps.lines if l.basis != ONCE] + [
            models.DBPayslipLine(client_id=ps.client_id, employee_id=emp.id, **{**x, "sort_order": last + i}) for i, x in enumerate(wanted, start=1)]
    if body.get("paid_days") is not None:
        prorated_pay = _correct_days(request, db, client, ps, emp, body["paid_days"])
    lines = list(ps.lines) or None
    if lines and body.get("paid_days") is None and body.get("lines") and not body.get("reapply_structure"):
        by_id = {line.id: line for line in lines}
        for item in body["lines"]:
            try:
                line, amount = by_id[int(item.get("id"))], float(item.get("amount"))
            except (KeyError, TypeError, ValueError):
                raise HTTPException(status_code=400, detail="Each line needs the id of one of this payslip's lines and an amount.")
            if amount < 0:
                raise HTTPException(status_code=400, detail="%s cannot be a negative amount." % line.name)
            line.amount = money(amount)

    inputs = {key: getattr(ps, key) for key in PAYSLIP_PAY_INPUTS}
    inputs["reimbursement"] = ps.reimbursement or 0.0       # the claims on it; not typed
    inputs.update(prorated_pay)
    for key in PAYSLIP_PAY_INPUTS:
        if key in body and body[key] is not None:
            inputs[key] = body[key]
    if body.get("advance_recovery") is not None:
        # Against the advance they hold; a recovery already released (its receipt written) stays as it was.
        if ps.advance_entry_id and money(body["advance_recovery"]) != money(ps.advance_recovery or 0):
            raise HTTPException(status_code=409, detail="The advance on %s has already been taken back (receipt written on release): "
                                                        "reopen the payslip first to change it." % ps.number)
        inputs["advance_recovery"] = staff_advances.check_recovery(db, client.id, emp, body["advance_recovery"], exclude_id=ps.id)
    if not lines:
        # PF and ESI worked out on the old gross would be stale now: they follow the new one unless typed again. With lines,
        # the lines own them, and the basic pay, allowances and other deductions.
        for key in ("retirement", "insurance"):
            if body.get(key) is None:
                inputs[key] = 0
        if body.get("hours_worked") is not None and body.get("basic_salary") is None and (emp.salary or 0) <= 0:
            inputs["basic_salary"] = 0              # paid by the hour: the basic pay is the new hours'
    # The tax follows the new gross, unless HR typed one, now or before; an empty one puts it back to being worked out.
    inputs["tax_amount"] = body["tax_amount"] if "tax_amount" in body else ps.tax_amount if ps.tax_typed else None

    tds = tds_function(db, client.id, employee_on(db, emp, ps.period_end), ps.period_end, exclude_id=ps.id)
    for key, val in compute_payslip_figures(emp, inputs, lines, tds, rules_of(db, ps)).items():
        setattr(ps, key, val)


@router.post("/api/payslips/{ps_id}/mark-paid")
def mark_payslip_paid(ps_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    payroll_month.assert_open(db, client.id, payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date))
    ps.status = "Paid"
    ps.pay_date = ps.pay_date or datetime.now().strftime("%Y-%m-%d")
    log_audit(db, client.id, "payslip_marked_paid", "payslip", ps.id, ps.number, f"Net: {ps.net_pay}", request)
    made = _recover_advances(request, db, client, [ps])
    claims = claim_reimbursement.settle_on_release(db, client.id, [ps], _actor(request, db))
    db.commit()
    return {"message": "Payslip marked as paid" + (("; advance of %s taken back (%s)" % (inr(made[0].amount), made[0].number)) if made else "")
            + ("; %d expense claim(s) settled" % len(claims) if claims else "")}


def _recover_advances(request, db, client, slips):
    """Released payslips with a salary advance on them: the adjustment receipt each one owes the ledger, written once."""
    made = staff_advances.recover_on_release(db, client.id, slips, _actor(request, db))
    for e in made:
        log_audit(db, client.id, "money_in", "on_account", 0, e.number,
                  "%s %s %s (salary advance recovered)" % (e.party_name, inr(e.amount), e.doc_number), request)
    return made


@router.post("/api/payslips/{ps_id}/unmark-paid")
def unmark_payslip_paid(ps_id: int, request: Request, db: Session = Depends(get_db)):
    """Undo a mark-as-paid entered by mistake."""
    client = require_payroll_editor(request, db)
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    payroll_month.assert_open(db, client.id, payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date))
    ps.status = "Sent" if ps.sent else "Draft"
    undone = staff_advances.undo_recovery(db, client.id, ps, "Payslip %s reopened" % ps.number)
    claim_reimbursement.undo(db, client.id, ps, "Payslip %s reopened" % ps.number, keep_link=True)
    log_audit(db, client.id, "payslip_unmarked_paid", "payslip", ps.id, ps.number,
              ("advance receipt %s voided" % undone.number) if undone else "", request)
    db.commit()
    return {"message": "Payslip reopened", "status": ps.status}


@router.delete("/api/payslips/{ps_id}")
def delete_payslip(ps_id: int, request: Request, force: bool = False, db: Session = Depends(get_db)):
    client = require_payroll_editor(request, db)
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    payroll_month.assert_open(db, client.id, payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date))
    if ps.status == "Paid" and not force:
        raise HTTPException(
            status_code=409,
            detail="This payslip is marked as paid. Reopen it first, or pass force=true to delete anyway.",
        )
    staff_advances.undo_recovery(db, client.id, ps, "Payslip %s deleted" % ps.number)
    claim_reimbursement.undo(db, client.id, ps, "Payslip %s deleted" % ps.number, keep_link=False)
    log_audit(db, client.id, "payslip_deleted", "payslip", ps.id, ps.number, f"Net: {ps.net_pay}", request)
    db.delete(ps)
    db.commit()
    return {"message": "Payslip deleted"}


def queue_payslip_email(request, db, client, ps, emp, background_tasks):
    """Builds one payslip email, with its PDF made here, and queues it. Marks the payslip sent, and records it. Does not
    charge or commit: the caller does both, once, for however many it sends."""
    settings_rows = db.query(models.DBSettings).filter(models.DBSettings.client_id == client.id).all()
    settings_map = {s.key: s.value for s in settings_rows}
    company_name = settings_map.get("company_name", "") or client.company_name or "Billing"
    company_email = settings_map.get("email", "") or client.email or ""
    company_phone = settings_map.get("phone_number", "") or client.phone_number or ""
    company_address = settings_map.get("company_address", "") or client.address or ""

    # Amounts in the company's own currency: rupees, grouped the Indian way, unless the company keeps another.
    def amt(value):
        return money_text(client.currency, value)

    from_email = default_from_email()
    sender_name = os.getenv("FROM_NAME", "Y ERP")
    from_header = f"{sender_name} <{from_email}>"
    subject = f"Payslip {ps.number} from {company_name}"

    logo_data = client.logo_url or ""
    logo_html = f'<div style="margin-bottom:24px;"><img src="{esc(logo_data)}" style="max-height:48px;max-width:200px;"></div>' if logo_data else ""

    body_text = f"""Hello {esc(emp.first_name)},

Please find your payslip {ps.number} for the period {ps.period_start} to {ps.period_end}.

Pay Date: {ps.pay_date}
Gross Pay: {amt(ps.gross_pay)}
Tax: {amt(ps.tax_amount)}
Total Deductions: {amt(ps.total_deductions)}
Net Pay: {amt(ps.net_pay)}

Best regards,
{company_name}
{company_address}
{company_email}
{company_phone}"""

    html_body = f"""<!DOCTYPE html>
<html><body style="font-family:Arial,Helvetica,sans-serif;color:#1e293b;margin:0;padding:0;background-color:#f1f5f9;">
<div style="max-width:600px;margin:0 auto;padding:40px 20px;">
<div style="background:#fff;border-radius:12px;overflow:hidden;">
<div style="background-color:#0f172a;padding:40px;text-align:center;">
{logo_html}
<h1 style="font-size:32px;font-weight:800;color:#fff;margin:0 0 8px 0;">PAYSLIP</h1>
<p style="font-size:16px;color:#94a3b8;margin:0;">{esc(ps.number)}</p>
<div style="margin-top:16px;display:inline-block;background-color:#0ea5e9;padding:8px 20px;border-radius:20px;">
<span style="font-size:14px;color:#fff;font-weight:600;">Net Pay: {amt(ps.net_pay)}</span>
</div>
</div>
<div style="background-color:#f8fafc;padding:16px 40px;border-bottom:1px solid #e2e8f0;">
<div style="font-size:13px;color:#475569;"><strong style="color:#1e293b;">{esc(company_name)}</strong>{f' &bull; {esc(company_address)}' if company_address else ''}{f' &bull; {esc(company_email)}' if company_email else ''}</div>
</div>
<div style="padding:40px;">
<p style="font-size:16px;color:#1e293b;margin:0 0 6px 0;">Hello <strong>{esc(emp.first_name)}</strong>,</p>
<p style="font-size:14px;color:#64748b;margin:0 0 24px 0;">Here's your payslip from <strong>{esc(company_name)}</strong> for the period {esc(ps.period_start)} to {esc(ps.period_end)}.</p>
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-bottom:24px;">
<tr>
<td style="background-color:#f1f5f9;border-radius:10px;padding:16px;text-align:center;width:33%;">
<div style="font-size:11px;font-weight:700;text-transform:uppercase;color:#64748b;margin-bottom:4px;">Period Start</div>
<div style="font-size:14px;font-weight:600;">{ps.period_start}</div>
</td>
<td style="width:10px;"></td>
<td style="background-color:#f1f5f9;border-radius:10px;padding:16px;text-align:center;width:33%;">
<div style="font-size:11px;font-weight:700;text-transform:uppercase;color:#64748b;margin-bottom:4px;">Period End</div>
<div style="font-size:14px;font-weight:600;">{ps.period_end}</div>
</td>
<td style="width:10px;"></td>
<td style="background-color:#f1f5f9;border-radius:10px;padding:16px;text-align:center;width:33%;">
<div style="font-size:11px;font-weight:700;text-transform:uppercase;color:#64748b;margin-bottom:4px;">Pay Date</div>
<div style="font-size:14px;font-weight:600;">{ps.pay_date}</div>
</td>
</tr>
</table>
<table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;margin-bottom:24px;">
<tr style="background-color:#f8fafc;"><th style="padding:10px 16px;text-align:left;font-size:11px;font-weight:700;text-transform:uppercase;color:#64748b;border-bottom:2px solid #e2e8f0;">Description</th><th style="padding:10px 16px;text-align:right;font-size:11px;font-weight:700;text-transform:uppercase;color:#64748b;border-bottom:2px solid #e2e8f0;">Amount</th></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;font-size:14px;">Basic Salary</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;font-weight:600;font-size:14px;">{amt(ps.basic_salary)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;font-size:14px;">Overtime Pay</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;font-weight:600;font-size:14px;">{amt(ps.overtime_pay)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;font-size:14px;">Bonus</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;font-weight:600;font-size:14px;">{amt(ps.bonus)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;font-size:14px;">Allowances</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;font-weight:600;font-size:14px;">{amt(ps.allowances)}</td></tr>
<tr style="font-weight:700;background-color:#f0fdf4;"><td style="padding:12px 16px;font-size:14px;">Gross Pay</td><td style="padding:12px 16px;text-align:right;color:#16a34a;font-size:14px;">{amt(ps.gross_pay)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">Tax</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">-{amt(ps.tax_amount)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">ESI</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">-{amt(ps.insurance)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">Provident Fund (PF)</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">-{amt(ps.retirement)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">Professional Tax</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">-{amt(ps.professional_tax)}</td></tr>
<tr><td style="padding:10px 16px;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">Other Deductions</td><td style="padding:10px 16px;text-align:right;border-bottom:1px solid #f1f5f9;color:#dc2626;font-size:14px;">-{amt(ps.other_deductions)}</td></tr>
<tr style="font-weight:700;background-color:#fef2f2;"><td style="padding:12px 16px;font-size:14px;">Total Deductions</td><td style="padding:12px 16px;text-align:right;color:#dc2626;font-size:14px;">-{amt(ps.total_deductions)}</td></tr>
</table>
<div style="background-color:#0f172a;border-radius:12px;padding:24px;text-align:right;">
<div style="font-size:13px;color:#94a3b8;margin-bottom:4px;">NET PAY</div>
<div style="font-size:32px;font-weight:800;color:#10b981;">{amt(ps.net_pay)}</div>
</div>
</div>
<div style="padding:24px 40px;background-color:#f8fafc;border-top:1px solid #e2e8f0;text-align:center;">
<p style="font-size:13px;color:#94a3b8;margin:0;">Thank you for your hard work!</p>
<p style="font-size:12px;color:#64748b;margin:4px 0 0 0;">{esc(company_name)}</p>
</div>
</div>
</div><img src="{public_url('/api/payslip/track/open/' + str(ps.tracking_id))}" width="1" height="1" style="display:none;" alt="">
</body></html>
"""

    # The attachment is made here from the payslip as it stands, never taken from the browser: what an employee is
    # sent is what the company's records say, and nobody can attach a document of their own making.
    if not payslip_sheet.form_pdf.PDF_AVAILABLE:
        raise HTTPException(503, "The PDF library is not installed on this server, so the payslip cannot be attached.")
    pdf_b64 = base64.b64encode(payslip_sheet.pdf_bytes(dict(payslip_payload(db, client, ps), raised_by=payslip_raised_line(db, ps)))).decode("ascii")
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (ps.number or "payslip"))
    pdf_filename = "Payslip_%s.pdf" % safe

    background_tasks.add_task(send_email_background, emp.email, subject, body_text, from_header, html_body, pdf_b64, pdf_filename, logo_data, client_id=client.id)
    ps.status = "Sent" if ps.status == "Draft" else ps.status
    ps.sent = datetime.now().strftime("%Y-%m-%d")
    log_audit(db, client.id, "payslip_emailed", "payslip", ps.id, ps.number, "To %s" % emp.email, request)


@router.post("/api/payslips/{ps_id}/send")
def send_payslip_email(ps_id: int, request: Request, background_tasks: BackgroundTasks, payload: Optional[SendInvoiceEmail] = None, db: Session = Depends(get_db)):
    """One person's own payslip, to the address on their record: the same email as when a month's go out together, and
    under the same rule about which may go. Sending again is allowed."""
    client = require_payroll_editor(request, db)
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.id == ps_id, models.DBPayslip.client_id == client.id).first()
    if not ps:
        raise HTTPException(status_code=404, detail="Payslip not found")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == ps.employee_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if ps.status == "Void":
        raise HTTPException(status_code=409, detail="Payslip %s is void, so it cannot be sent." % ps.number)
    month = payroll_month.month_of(ps.period_end, ps.period_start, ps.pay_date)
    if not payroll_month.may_be_sent(ps, payroll_month.status_of(db, client.id, month)):
        raise HTTPException(status_code=409, detail="Payroll for %s is not approved yet. Approve the month, then send the payslip." % (month or "this month"))
    name = payroll_exports.full_name(emp)
    if not (emp.email or "").strip():
        raise HTTPException(status_code=400, detail="%s has no email address, so nothing was sent. Add one to their employee record first." % name)
    if not validate_email_address(emp.email):
        raise HTTPException(status_code=400, detail="The email address on record for %s is not a valid one, so nothing was sent. Correct it on their employee record first." % name)
    again = bool(ps.sent)

    require_credit(db, client.id, "payslip_send", 1, ps.number)

    queue_payslip_email(request, db, client, ps, emp, background_tasks)
    db.commit()
    return {"message": "Payslip %s sent %sto %s" % (ps.number, "again " if again else "", emp.email), "status": ps.status, "sent": ps.sent}


@router.get("/api/payslip/track/open/{tracking_id}")
def track_payslip_open(tracking_id: str, db: Session = Depends(get_db)):
    ps = db.query(models.DBPayslip).filter(models.DBPayslip.tracking_id == tracking_id).first()
    if ps:
        ps.open_count = (ps.open_count or 0) + 1
        ps.last_opened = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.commit()
    response = Response(content=TRACKING_PIXEL, media_type="image/gif")
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return response
