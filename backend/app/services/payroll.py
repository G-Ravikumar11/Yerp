"""The rules and workings behind the payroll endpoints."""
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func

from app import models

from app.constants.common import ORDINARY_HOURS_PER_MONTH, OVERTIME_MULTIPLIER, PAYROLL_EXCLUDED_STATUSES
from app.core.currency import money
from app.core.serials import next_sequence_number
from app.core.dates import _parse_date
from app.core.scheduler import each_active_client, scheduled_job
from app.services.employee_portal import attendance_settings_for, leave_balance_for, working_days_between
from app.services.hr import resolve_basic_pay
from app.services.salary_revisions import employee_on, salaries_on
from app.services import claim_reimbursement, lop, staff_advances, statutory, statutory_rules
from app.services.income_tax import tds_function
from app.services.salary_structure import (ONCE, apply_statutory, attach_lines, clean_extras, extras_on, line_totals, made_of, parts_of,
                                           refilled, structure_lines)
from app.services.holidays import custom_holidays
from app.services.wallet_ai import require_credit


# What HR may type over a worked-out figure in the payroll preview. Everything else follows from these and the salary structure.
PAYROLL_RUN_OVERRIDES = ("bonus", "overtime_hours", "hours_worked", "tax_amount", "advance_recovery", "paid_days")


def default_overtime_rate(emp):
    """The overtime rate for somebody with none of their own: the hourly rate they have, or twice the ordinary rate their salary makes."""
    if emp.hourly_rate:
        return emp.hourly_rate
    return round((emp.salary or 0) / ORDINARY_HOURS_PER_MONTH * OVERTIME_MULTIPLIER, 2) if emp.salary else 0


def compute_payslip_figures(emp, data, lines=None, tax_fn=None, rules=None):
    """Single source of truth for payslip arithmetic, used by create, update and
    the bulk payroll run so the three can never drift apart.

    `data` is a dict of the editable inputs. `tax_fn(gross, one_off)`, when given, works out the month's TDS on the new
    regime (services.income_tax.tds_function); a tax amount typed in `data` still wins over it. When the payslip has `lines` from the salary structure, they decide the
    basic pay, the allowances, the PF, the insurance and the other deductions; hours, overtime, bonus and tax still
    come from `data`. `rules` are the PF, ESI and professional tax rules of the pay month (statutory_rules.for_period).
    """
    hours = float(data.get("hours_worked") or 0)
    ot_hours = float(data.get("overtime_hours") or 0)
    ot_rate = float(data.get("overtime_rate") or 0)
    if ot_hours > 0 and ot_rate <= 0:
        ot_rate = default_overtime_rate(emp)

    ot_pay = money(ot_hours * ot_rate) if ot_hours > 0 else 0.0
    bonus = money(data.get("bonus") or 0)
    once = 0.0                                      # add-ons for this month alone
    if lines is not None:
        once = sum(x["amount"] for x in extras_on(lines) if x["kind"] == "earning")
        # Earnings first; PF and ESI follow from the basic and the gross they made, overtime and bonus included.
        apply_statutory(lines, emp, extra_gross=ot_pay + bonus, create=False, rules=rules)
        totals = line_totals(lines)
        basic, allowances = totals["basic_salary"], totals["allowances"]
        insurance, retirement, other = totals["insurance"], totals["retirement"], totals["other_deductions"]
    else:
        basic = resolve_basic_pay(emp, data.get("basic_salary"), hours)
        allowances = money(data.get("allowances") or 0)
        insurance = money(data.get("insurance") or 0)
        retirement = money(data.get("retirement") or 0)
        other = money(data.get("other_deductions") or 0)
    gross = money(basic + ot_pay + bonus + allowances)

    tax = data.get("tax_amount")
    typed_tax = not (tax is None or float(tax) <= 0)
    if not typed_tax:
        if tax_fn is not None:
            # New-regime TDS on the year's projected salary; bonus, overtime and add-ons are this month's only, not projected.
            tax = tax_fn(gross, bonus + ot_pay + once)
        else:
            tax = money(gross * ((emp.tax_rate or 0) / 100)) if (emp.tax_rate or 0) > 0 else 0.0
    else:
        tax = money(tax)

    if lines is None and statutory.applies_to(emp):
        # No salary structure to carry them: PF and ESI are still the law's, unless somebody typed an amount.
        if retirement <= 0:
            retirement = statutory.provident_fund(emp, basic, gross, rules)[0]
        if insurance <= 0:
            insurance = statutory.state_insurance(emp, gross, rules)[0]
    pt = statutory.professional_tax(emp, gross, rules)
    employer = statutory.employer_contributions(emp, basic, gross, rules)
    pf_on = statutory.pf_wage(basic, gross, rules) if retirement > 0 else 0.0

    standing = money(emp.deductions or 0)
    # A salary advance taken back this month: HR's figure, checked against the advance held before it gets here.
    advance = money(data.get("advance_recovery") or 0)
    if not typed_tax:
        # Worked-out TDS takes no more than the month's pay leaves after the other deductions. Tax short-deducted
        # earlier in the year, charged to a month with little or no pay (all loss of pay), made the net negative.
        tax = money(min(tax, max(gross - (insurance + retirement + other + pt + standing + advance), 0.0)))
    total_deductions = money(tax + insurance + retirement + other + pt + standing + advance)
    # Expense claims paid with the salary: repaid money, not pay. Outside the gross, so no tax, PF or ESI is worked on it.
    reimbursement = money(data.get("reimbursement") or 0)
    net = money(gross - total_deductions + reimbursement)

    return {
        "hours_worked": hours, "overtime_hours": ot_hours, "overtime_rate": money(ot_rate),
        "basic_salary": basic, "overtime_pay": ot_pay, "bonus": bonus, "allowances": allowances,
        "gross_pay": gross, "tax_amount": tax, "tax_typed": typed_tax, "insurance": insurance, "retirement": retirement,
        # Deliberately not returned here: this dict is splatted straight into
        # DBPayslip, which has no such column. It is derived on read instead,
        # which also makes payslips issued before this fix reconcile.
        "other_deductions": other, "professional_tax": pt, "pf_wage": pf_on, **employer, "advance_recovery": advance, "reimbursement": reimbursement,
        "total_deductions": total_deductions, "net_pay": net,
    }


def proration_applies(emp):
    """Paid days are worked out for a monthly salary; hourly and weekly pay is for the hours and weeks worked."""
    return (emp.pay_frequency or "monthly") == "monthly" and (emp.salary or 0) > 0


def pay_basis(db, client_id, emp, period_start, period_end, data, use_structure=True, paid_days=None, extras=(), parts=None, **days_kw):
    """(days, lines) for a payslip being made: the paid days of the period and the structure lines worked out for them.

    `days` is lop.pay_days, or None when paid days do not apply to this person. When there is no structure, a basic pay
    that was not typed is the salary over the paid days, put into `data` for compute_payslip_figures. `paid_days` is HR's
    own figure in place of the one attendance and leave make; the days then carry `worked_paid_days`, what that was."""
    days = lop.pay_days(db, client_id, emp, period_start, period_end, **days_kw) if proration_applies(emp) else None
    if paid_days is not None:
        name = f"{emp.first_name} {emp.last_name}"
        if not days:
            raise HTTPException(status_code=400, detail="%s is not on a monthly salary, so is paid by hours, not days." % name)
        try:
            days = {**lop.corrected(days, paid_days), "worked_paid_days": days["paid_days"]}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="%s: %s" % (name, exc))
    factor = days["factor"] if days else 1.0
    lines = structure_lines(db, client_id, emp, factor=factor, extras=extras, parts=parts,
                            rules=statutory_rules.for_period(db, client_id, period_end)) if use_structure else None
    if lines is None and days and factor < 1 and not (data.get("basic_salary") or 0) > 0:
        data["basic_salary"] = lop.prorated(emp.salary, factor)
    return days, lines


def record_days(ps, days):
    """Put a payslip's day counts on it."""
    if days:
        ps.working_days, ps.lop_days, ps.paid_days = days["working_days"], days["lop_days"], days["paid_days"]


def recount_days(db, ps, emp, keep_typed=True):
    """Counts a payslip's days again on the days off, attendance and leave as they are now. Where HR had corrected the paid
    days, the loss of pay they left stands, out of the new working days; without `keep_typed` the attendance is taken instead."""
    days = lop.pay_days(db, ps.client_id, emp, ps.period_start, ps.period_end)
    if ps.days_typed and keep_typed:
        lost = min(ps.lop_days or 0.0, days["active_days"])
        paid = max(days["active_days"] - lost, min(ps.paid_days or 0.0, days["working_days"]))
        days = {**days, "paid_days": round(paid, 2), "lop_days": round(max(days["active_days"] - paid, 0.0), 2)}
    else:
        ps.days_typed = False
    record_days(ps, days)


def off_days(db, client_id, slips):
    """The payslips still open whose working days are not the period's as the weekly offs and holidays stand now."""
    drafts = [p for p in slips if p.status not in ("Paid", "Void") and (p.working_days or 0) > 0 and _parse_date(p.period_start) and _parse_date(p.period_end)]
    if not drafts:
        return []
    settings = attendance_settings_for(db, client_id)
    holidays = custom_holidays(db, client_id, min(p.period_start for p in drafts), max(p.period_end for p in drafts))
    now = {span: working_days_between(span[0], span[1], settings, holidays=holidays) for span in {(p.period_start, p.period_end) for p in drafts}}
    return [p for p in drafts if abs(p.working_days - now[(p.period_start, p.period_end)]) > 0.001]


def mark_corrected_days_all():
    """Once, for payslips HR corrected before the correction was kept on the payslip itself: the audit log says which."""
    from app.db import SessionLocal
    key, A, S, P = "corrected_days_marked", models.DBAuditLog, models.DBSettings, models.DBPayslip
    with SessionLocal() as db:
        done = {c for (c,) in db.query(S.client_id).filter(S.key == key).all()}
        for client_id in {c for (c,) in db.query(P.client_id).distinct().all()} - done - {None}:
            ids = [i for (i,) in db.query(A.entity_id).filter(A.client_id == client_id, A.action == "payroll_days_corrected", A.entity_id.isnot(None)).distinct().all()]
            if ids:
                db.query(P).filter(P.client_id == client_id, P.id.in_(ids)).update({"days_typed": True}, synchronize_session=False)
            db.add(S(client_id=client_id, key=key, value="1"))
        db.commit()


def find_overlapping_payslip(db, client_id, employee_id, period_start, period_end, exclude_id=None, replacing=()):
    """Guard against paying the same person twice for the same period."""
    start = _parse_date(period_start)
    end = _parse_date(period_end)
    if not start or not end:
        return None
    query = db.query(models.DBPayslip).filter(
        models.DBPayslip.client_id == client_id,
        models.DBPayslip.employee_id == employee_id,
        models.DBPayslip.status != "Void",
    )
    if exclude_id:
        query = query.filter(models.DBPayslip.id != exclude_id)
    for existing in query.all():
        if existing.id in replacing:
            continue
        e_start = _parse_date(existing.period_start)
        e_end = _parse_date(existing.period_end)
        if e_start and e_end and start <= e_end and e_start <= end:
            return existing
    return None


def pay_period_days(db, client_id, emp, payslip):
    """The day counts printed on a payslip: calendar days in the period, the working days among
    them under the tenant's own working week, and the annual leave left."""
    start = _parse_date(payslip.period_start)
    end = _parse_date(payslip.period_end)
    total = (end - start).days + 1 if start and end and end >= start else 0
    work = working_days_between(start, end, attendance_settings_for(db, client_id), holidays=custom_holidays(db, client_id, start, end)) if total else 0.0
    balance = leave_balance_for(db, emp)["annual_remaining"] if emp else 0.0
    return {"total": total, "work": work, "balance_leaves": balance}


def generate_payroll(db, client_id, period_start, period_end, pay_date, employee_ids=None,
                     include_attendance_hours=True, skip_existing=True, overrides=None, dry_run=False,
                     replacing=(), charge=True):
    """Draft a payslip for everyone on the books for one pay period.

    The one place payroll is run, so the Run payroll button and the monthly
    automatic run can never disagree. Adds the payslips and charges the wallet
    but does not commit: the caller records its own audit entry and commits.

    `overrides` maps an employee id to figures HR typed after previewing (PAYROLL_RUN_OVERRIDES); they replace the
    worked-out ones, and under `extras` add-ons and deductions for this payslip alone. `dry_run` works every figure out and returns it with `rows`, adding nothing and charging nothing.
    `replacing` is payslips about to be replaced, which do not count as already covering the period.
    """
    from app.services import payroll_month
    payroll_month.assert_open(db, client_id, payroll_month.month_of(period_end))      # a period belongs to the month it ends in
    # Anyone still on the books gets paid. New starters sit in "onboarding" and
    # leavers in "offboarding" - both are still owed a payslip; only terminated
    # staff are excluded.
    query = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id,
        models.DBEmployee.status.notin_(PAYROLL_EXCLUDED_STATUSES),
        models.DBEmployee.is_master.isnot(True),          # the Master's own attendance record is not paid
    )
    if employee_ids:
        query = query.filter(models.DBEmployee.id.in_(employee_ids))
    employees = query.all()
    if not employees:
        raise HTTPException(status_code=400, detail="No payable employees match this payroll run")

    created, skipped, warnings, total_net, total_gross, rows, corrected = [], [], [], 0.0, 0.0, [], []
    overrides = {int(k): v for k, v in (overrides or {}).items()}
    next_number = next_sequence_number(db, models.DBPayslip, client_id, "PS-")
    seq = int(next_number.split("-")[1])

    known = salaries_on(db, client_id, [e.id for e in employees], period_end)   # one read for the whole run
    held = staff_advances.balances(db, client_id)                               # advances out with staff, by name
    spoken_for = staff_advances.pending_recoveries(db, client_id)              # already being taken back, unreleased
    settings = attendance_settings_for(db, client_id)
    start_day, end_day = _parse_date(period_start), _parse_date(period_end)
    holidays = custom_holidays(db, client_id, date(start_day.year, 1, 1), date(end_day.year, 12, 31)) if start_day and end_day else {}
    shapes = parts_of(db, client_id, [e.id for e in employees])                  # what each salary is made of
    for emp in employees:
        clash = find_overlapping_payslip(db, client_id, emp.id, period_start, period_end, replacing=replacing)
        # A dry run asked not to skip works a month out again even where it was already run, to check it against what
        # was paid: the payslip already there is named on the row rather than refusing the whole preview.
        if clash and not (dry_run and not skip_existing):
            if skip_existing:
                skipped.append({
                    "employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}",
                    "reason": f"already covered by {clash.number}", "covered_to": clash.period_end or "",
                })
                continue
            raise HTTPException(
                status_code=409,
                detail=f"{emp.first_name} {emp.last_name} already has payslip {clash.number} for this period",
            )

        hours = 0.0
        if include_attendance_hours:
            records = db.query(models.DBAttendance).filter(
                models.DBAttendance.employee_id == emp.id,
                models.DBAttendance.client_id == client_id,
                models.DBAttendance.date >= period_start,
                models.DBAttendance.date <= period_end,
            ).all()
            hours = round(sum(r.total_hours or 0 for r in records), 2)

        ot_hours = round(sum(
            log.hours or 0 for log in db.query(models.DBOvertimeLog).filter(
                models.DBOvertimeLog.employee_id == emp.id,
                models.DBOvertimeLog.client_id == client_id,
                models.DBOvertimeLog.date >= period_start,
                models.DBOvertimeLog.date <= period_end,
                models.DBOvertimeLog.status == "announced",
            ).all()
        ), 2)

        emp = employee_on(db, emp, period_end, known)
        data = {"hours_worked": hours, "overtime_hours": ot_hours, "bonus": emp.bonus or 0, "allowances": emp.allowances or 0}
        for key, val in (overrides.get(emp.id) or {}).items():
            if key in PAYROLL_RUN_OVERRIDES and val is not None and val != "":
                try:
                    val = float(val)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="%s for %s %s must be a number." % (key, emp.first_name, emp.last_name))
                if not 0 <= val < 1e9:
                    raise HTTPException(status_code=400, detail="%s for %s %s cannot be negative." % (key, emp.first_name, emp.last_name))
                data[key] = val
        try:
            extras = clean_extras((overrides.get(emp.id) or {}).get("extras"))
        except HTTPException as exc:
            raise HTTPException(status_code=400, detail="%s %s: %s" % (emp.first_name, emp.last_name, exc.detail))
        advance_held = staff_advances.balance_for(db, client_id, emp, held)
        data["advance_recovery"] = staff_advances.check_recovery(db, client_id, emp, data.get("advance_recovery"), held, spoken_for)
        claims = claim_reimbursement.queued(db, client_id, emp.id)
        data["reimbursement"] = claim_reimbursement.total(db, claims)
        days, lines = pay_basis(db, client_id, emp, period_start, period_end, data, paid_days=data.pop("paid_days", None),
                                extras=extras, parts=shapes[emp.id], settings=settings, holidays=holidays)
        if days and days["working_days"] > 0 and days["active_days"] <= 0:
            skipped.append({"employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}",
                            "reason": "not employed on any working day of this period"})
            continue
        if days and days.get("worked_paid_days", days["paid_days"]) != days["paid_days"]:
            corrected.append("%s %s %g to %g" % (emp.first_name, emp.last_name, days["worked_paid_days"], days["paid_days"]))
        if days and lines is None:
            data["allowances"] = lop.prorated(data["allowances"], days["factor"])
        notes = ""
        if lines is None and extras:
            # Somebody paid by the hour has no lines to carry them: they go into the payslip's own totals, named in its notes.
            data["allowances"] = money((data["allowances"] or 0) + sum(x["amount"] for x in extras if x["kind"] == "earning"))
            data["other_deductions"] = sum(x["amount"] for x in extras if x["kind"] == "deduction")
            notes = "; ".join("%s %s %.2f" % (x["name"], "added" if x["kind"] == "earning" else "deducted", x["amount"]) for x in extras)
        figures = compute_payslip_figures(emp, data, lines, tds_function(db, client_id, emp, period_end),
                                          statutory_rules.for_period(db, client_id, period_end))
        if dry_run:
            rows.append({
                "employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}",
                "monthly_salary": emp.salary if proration_applies(emp) else None,
                "hours_worked": figures["hours_worked"], "overtime_hours": figures["overtime_hours"], "bonus": figures["bonus"],
                "tax_amount": figures["tax_amount"], "basic_salary": figures["basic_salary"], "allowances": figures["allowances"],
                "gross_pay": figures["gross_pay"], "total_deductions": figures["total_deductions"], "net_pay": figures["net_pay"],
                "working_days": days["working_days"] if days else None, "paid_days": days["paid_days"] if days else None,
                "lop_days": days["lop_days"] if days else None,
                # The advance they hold (less what other unreleased payslips take back), and what this one takes.
                "advance_balance": money(advance_held - spoken_for.get(staff_advances.norm_name(staff_advances.employee_name(emp)), 0.0)),
                "advance_recovery": figures["advance_recovery"], "reimbursement": figures["reimbursement"],
                "existing_payslip": clash.number if clash else None,
                **breakdown(emp, figures, lines),
            })
            total_net += figures["net_pay"]
            total_gross += figures["gross_pay"]
            why = pay_warning(emp, figures)
            if why:
                warnings.append({"employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}", "reason": why})
            continue
        ps = models.DBPayslip(
            client_id=client_id, employee_id=emp.id, number=f"PS-{seq:04d}",
            period_start=period_start, period_end=period_end, pay_date=pay_date,
            status="Draft", pay_frequency=emp.pay_frequency or "", notes=notes, **figures,
        )
        record_days(ps, days)
        ps.days_typed = bool(days) and days.get("worked_paid_days", days["paid_days"]) != days["paid_days"]
        if lines is not None:
            attach_lines(ps, emp, lines)
        seq += 1
        db.add(ps)
        claim_reimbursement.attach(db, ps, claims)
        total_net += figures["net_pay"]
        total_gross += figures["gross_pay"]
        created.append({
            "employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}",
            "number": ps.number, "gross_pay": figures["gross_pay"], "net_pay": figures["net_pay"],
        })
        # A zero-value payslip is almost always missing data (an hourly worker
        # with no attendance logged) rather than a genuine nil payment. Surface
        # it instead of quietly paying someone nothing.
        why = pay_warning(emp, figures)
        if why:
            warnings.append({"employee_id": emp.id, "name": f"{emp.first_name} {emp.last_name}", "number": ps.number, "reason": why})

    if created and charge and not dry_run:
        # Priced per payslip; charged once for the batch so a part-run cannot
        # be billed twice.
        require_credit(db, client_id, "payroll_run", len(created),
                       f"{period_start}..{period_end}")
    return {"created": created, "skipped": skipped, "warnings": warnings, "rows": rows, "corrected": corrected,
            "total_gross": money(total_gross), "total_net": money(total_net)}


def pay_warning(emp, figures):
    """What is wrong with a payslip that pays nothing, or less than nothing; empty when it is fine."""
    if figures["gross_pay"] <= 0:
        if (emp.salary or 0) <= 0 and (emp.hourly_rate or 0) <= 0:
            return "no salary on their record, so the payslip is zero"
        return "no paid days in this period, so the payslip is zero" if proration_applies(emp) else "no hours in this period, so the payslip is zero"
    return "the deductions come to more than the pay" if figures["net_pay"] < 0 else ""


def breakdown(emp, figures, lines, standing=None):
    """Everything that makes up a payslip's net, by name: {"earnings": [...], "deductions": [...]}, and what the law
    takes from the person (PF, ESI, professional tax) as figures of their own, for the columns of the pay table. The
    earnings less the deductions, and any expense claims paid with the salary, are the net. `standing` is the standing
    deduction a payslip was made with, when it is not today's."""
    earnings, deductions = [], []

    def add(into, name, amount, basis="", percent=0.0):
        if basis or amount:
            into.append({"name": name, "amount": money(amount), "basis": basis, "percent": percent})

    if lines is not None:
        for l in lines:
            by_law = l["counts_as"] in ("pf", "esi")
            add(earnings if l["kind"] == "earning" else deductions, l["name"], l["amount"], "law" if by_law else l["basis"], l["percent"])
    else:
        add(earnings, "Basic pay", figures["basic_salary"])
        add(earnings, "Allowances", figures["allowances"])
        add(deductions, "PF", figures["retirement"], "law" if figures["retirement"] else "")
        add(deductions, "ESI", figures["insurance"], "law" if figures["insurance"] else "")
        add(deductions, "Other deductions", figures["other_deductions"])
    add(earnings, "Overtime", figures["overtime_pay"])
    add(earnings, "Bonus", figures["bonus"])
    add(deductions, "Professional tax", figures["professional_tax"], "law" if figures["professional_tax"] else "")
    add(deductions, "Income tax (TDS)", figures["tax_amount"], "law" if figures["tax_amount"] else "")
    add(deductions, "Standing deduction", (emp.deductions or 0) if standing is None else standing)
    add(deductions, "Salary advance taken back", figures["advance_recovery"])
    return {"earnings": earnings, "deductions": deductions, "employee_pf": money(figures["retirement"]),
            "employee_esi": money(figures["insurance"]), "professional_tax": money(figures["professional_tax"])}


# AUTOMATIC MONTHLY PAYROLL
AUTO_PAYROLL_KEY = "auto_payroll"


def auto_payroll_enabled(db, client_id):
    """On unless the company has switched it off."""
    row = db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client_id, models.DBSettings.key == AUTO_PAYROLL_KEY).first()
    return not (row and str(row.value).strip() in ("0", "false", "off"))


def set_auto_payroll(db, client_id, enabled):
    row = db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client_id, models.DBSettings.key == AUTO_PAYROLL_KEY).first()
    value = "1" if enabled else "0"
    if row:
        row.value = value
    else:
        db.add(models.DBSettings(client_id=client_id, key=AUTO_PAYROLL_KEY, value=value))


def off_salary(db, client_id, slips):
    """The draft payslips among `slips` whose earnings do not come to the salary on the employee's record for the days paid:
    made before the salary was corrected, or with a component left blank. Payslips made without lines are not judged."""
    drafts = [p for p in slips if p.status == "Draft" and not p.sent and (p.pay_frequency or "monthly") == "monthly"]
    if not drafts:
        return []
    L = models.DBPayslipLine
    earned = dict(db.query(L.payslip_id, func.sum(L.amount)).filter(
        L.payslip_id.in_([p.id for p in drafts]), L.kind == "earning", L.basis != ONCE).group_by(L.payslip_id).all())
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.id.in_({p.employee_id for p in drafts})).all()}
    known = {end: salaries_on(db, client_id, list(people), end) for end in {p.period_end for p in drafts}}
    out = []
    for p in drafts:
        emp = people.get(p.employee_id)
        if emp is None or p.id not in earned or not proration_applies(emp):
            continue
        salary = known[p.period_end].get(emp.id, emp.salary) or 0
        if abs((earned[p.id] or 0) - salary * paid_share(p)) > 1:
            out.append(p)
    return out


def off_rules(db, client_id, slips):
    """The payslips still open whose PF, ESI or professional tax is not what the month's rules make of their own pay: made
    before the rules, or the person's switches, changed. Only ones with pay lines, where the law's amounts cannot be typed."""
    drafts = [p for p in slips if p.status not in ("Paid", "Void")]
    if not drafts:
        return []
    L = models.DBPayslipLine
    lined = {i for (i,) in db.query(L.payslip_id).filter(L.payslip_id.in_([p.id for p in drafts])).distinct().all()}
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.id.in_({p.employee_id for p in drafts})).all()}
    known = {end: salaries_on(db, client_id, list(people), end) for end in {p.period_end for p in drafts}}
    out = []
    for p in drafts:
        emp = people.get(p.employee_id)
        if emp is None or p.id not in lined:
            continue
        emp, rules = employee_on(db, emp, p.period_end, known[p.period_end]), rules_of(db, p)
        pf, epf, eps = statutory.provident_fund(emp, p.basic_salary, p.gross_pay, rules)
        esi, employer_esi = statutory.state_insurance(emp, p.gross_pay, rules)
        law = (pf, epf, eps, esi, employer_esi, statutory.professional_tax(emp, p.gross_pay, rules))
        has = (p.retirement, p.employer_epf, p.employer_eps, p.insurance, p.employer_esi, p.professional_tax)
        if any(abs(a - (b or 0)) > 0.011 for a, b in zip(law, has)):
            out.append(p)
    return out


def off_structure(db, client_id, slips):
    """The payslips still open whose pay is not made of the parts the salary structure, the person's own or the company's, has
    now. Only ones with pay lines and counted days: the others are not worked out from it."""
    drafts = [p for p in slips if p.status not in ("Paid", "Void") and (p.working_days or 0) > 0]
    if not drafts:
        return []
    L, lines = models.DBPayslipLine, {}
    for l in db.query(L).filter(L.payslip_id.in_([p.id for p in drafts])).order_by(L.sort_order, L.id).all():
        lines.setdefault(l.payslip_id, []).append(l)
    drafts = [p for p in drafts if p.id in lines]
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.id.in_({p.employee_id for p in drafts})).all()}
    known = {end: salaries_on(db, client_id, list(people), end) for end in {p.period_end for p in drafts}}
    parts, out = parts_of(db, client_id, list(people), preview=True), []
    for p in drafts:
        emp = people.get(p.employee_id)
        if emp is None:
            continue
        fresh = refilled(db, client_id, employee_on(db, emp, p.period_end, known[p.period_end]), lines[p.id], paid_share(p),
                         rules_of(db, p), parts[emp.id])
        if fresh is not None and made_of(fresh) != made_of(lines[p.id]):
            out.append(p)
    return out


def rules_of(db, ps):
    """The PF, ESI and professional tax rules of a payslip's month."""
    return statutory_rules.for_period(db, ps.client_id, ps.period_end, ps.period_start, ps.pay_date)


def paid_share(ps):
    """The share of the month a payslip pays for; all of it for one made before paid days were kept."""
    return (ps.paid_days or 0) / ps.working_days if (ps.working_days or 0) > 0 else 1.0


def refill(db, ps, emp):
    """Works a payslip's lines out again for its paid days, on the salary of its period. False when the structure no longer
    applies to the person."""
    if not ps.lines and (ps.working_days or 0) <= 0 and proration_applies(emp) and _parse_date(ps.period_start) and _parse_date(ps.period_end):
        # Made before they had a monthly salary, so its days were never counted.
        record_days(ps, lop.pay_days(db, ps.client_id, emp, ps.period_start, ps.period_end))
    fresh = refilled(db, ps.client_id, emp, list(ps.lines), paid_share(ps), rules_of(db, ps))
    if fresh is None:
        return False
    attach_lines(ps, emp, fresh)
    return True


def december_on_the_new_rules_all():
    """Once, at the owner's word: December 2026 was drafted while PF still counted 15,000, so its drafts are brought onto the
    month's rules. Only what the law sets moves - PF, ESI, professional tax and the net; the days, the pay lines and whatever
    HR typed stay. A month approved, and a payslip paid or already emailed, is left alone."""
    from app.core.audit import log_audit
    from app.db import SessionLocal
    from app.services import payroll_month
    key, month, S, P = "december_2026_on_new_rules", "2026-12", models.DBSettings, models.DBPayslip
    with SessionLocal() as db:
        done = {c for (c,) in db.query(S.client_id).filter(S.key == key).all()}
        for client_id in {c for (c,) in db.query(P.client_id).filter(P.period_end.like(month + "%")).distinct().all()} - done - {None}:
            if payroll_month.status_of(db, client_id, month) == payroll_month.DRAFT:
                for ps in off_rules(db, client_id, [p for p in payroll_month.payslips_of(db, client_id, month) if not p.sent]):
                    emp, was = employee_on(db, db.get(models.DBEmployee, ps.employee_id), ps.period_end), ps.net_pay or 0
                    work_out(db, ps, emp)
                    log_audit(db, client_id, "payslip_updated", "payslip", ps.id, ps.number,
                              "On the PF rules from October 2026: net %.2f to %.2f" % (was, ps.net_pay or 0), user_type="system", user_name="PF rule change")
            db.add(S(client_id=client_id, key=key, value="1"))
        db.commit()


def work_out(db, ps, emp):
    """A payslip's totals worked out again from its own lines and what was typed on it, by the rules of its month."""
    inputs = {k: getattr(ps, k) for k in ("hours_worked", "overtime_hours", "overtime_rate", "bonus", "advance_recovery", "reimbursement")}
    inputs["tax_amount"] = ps.tax_amount if ps.tax_typed else None
    tds = tds_function(db, ps.client_id, emp, ps.period_end, exclude_id=ps.id)
    for key, val in compute_payslip_figures(emp, inputs, list(ps.lines), tds, rules_of(db, ps)).items():
        setattr(ps, key, val)


def rework_month(db, client_id, month):
    """Works a Draft month's payslips out again where they do not come to the salary. The days, hours, overtime, bonus and
    advance on each stay, and so do amounts typed for a component HR types and a tax HR typed. Does not commit."""
    from app.services import payroll_month
    if payroll_month.status_of(db, client_id, month) != payroll_month.DRAFT:
        raise HTTPException(status_code=409, detail="Only a draft month's payslips can be worked out again.")
    slips = off_salary(db, client_id, payroll_month.payslips_of(db, client_id, month))
    if not slips:
        raise HTTPException(status_code=400, detail="Every draft payslip in this month already comes to the salary.")
    done, kept = [], []
    for ps in slips:
        emp = employee_on(db, db.get(models.DBEmployee, ps.employee_id), ps.period_end)
        name, was = f"{emp.first_name} {emp.last_name}", ps.net_pay or 0
        if not refill(db, ps, emp):
            kept.append({"number": ps.number, "name": name, "reason": "the salary structure does not apply"})
            continue
        work_out(db, ps, emp)
        done.append({"number": ps.number, "name": name, "net_before": money(was), "net_pay": ps.net_pay})
    db.flush()
    return {"changed": done, "kept": kept}


def review_rows(db, client_id, slips):
    """Payslips already made, as the rows of a payroll run's preview: (rows, warnings), by name. The figures are the
    payslips' own; nothing is worked out again."""
    db.flush()                                       # the advances are read back from the database
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.id.in_({p.employee_id for p in slips})).all()} if slips else {}
    known = {end: salaries_on(db, client_id, list(people), end) for end in {p.period_end for p in slips}}
    held, pending = staff_advances.balances(db, client_id), staff_advances.pending_recoveries(db, client_id)
    rows, warnings = [], []
    for p in slips:
        emp = people.get(p.employee_id)
        if emp is None:
            continue
        emp = employee_on(db, emp, p.period_end, known[p.period_end])
        name = f"{emp.first_name} {emp.last_name}"
        figures = {k: getattr(p, k) or 0.0 for k in (
            "hours_worked", "overtime_hours", "overtime_pay", "bonus", "tax_amount", "basic_salary", "allowances", "gross_pay", "insurance", "retirement",
            "other_deductions", "professional_tax", "advance_recovery", "reimbursement", "total_deductions", "net_pay")}
        lines = [{k: getattr(l, k) for k in ("name", "kind", "basis", "percent", "counts_as", "amount")} for l in p.lines] or None
        standing = money(figures["total_deductions"] - sum(figures[k] for k in (
            "tax_amount", "insurance", "retirement", "other_deductions", "professional_tax", "advance_recovery")))
        counted = (p.working_days or 0) > 0
        mine = 0.0 if p.advance_entry_id else figures["advance_recovery"]          # its own recovery is not somebody else's claim on it
        spoken_for = pending.get(staff_advances.norm_name(staff_advances.employee_name(emp)), 0.0) - mine
        rows.append({
            "payslip_id": p.id, "number": p.number, "sent": bool(p.sent), "employee_id": emp.id, "name": name,
            "monthly_salary": emp.salary if proration_applies(emp) else None,
            **{k: figures[k] for k in ("hours_worked", "overtime_hours", "bonus", "tax_amount", "basic_salary", "allowances", "gross_pay",
                                       "total_deductions", "net_pay", "advance_recovery", "reimbursement")},
            "working_days": p.working_days if counted else None, "paid_days": (p.paid_days or 0.0) if counted else None,
            "lop_days": (p.lop_days or 0.0) if counted else None,
            "advance_balance": money(max(staff_advances.balance_for(db, client_id, emp, held) - spoken_for, 0.0)),
            "employer_pf": p.employer_pf or 0.0, "employer_esi": p.employer_esi or 0.0, "pf_wage": p.pf_wage or 0.0, "days_typed": bool(p.days_typed), "has_lines": lines is not None, "extras": extras_on(p.lines), **breakdown(emp, figures, lines, standing),
        })
        why = pay_warning(emp, figures)
        if why:
            warnings.append({"payslip_id": p.id, "employee_id": emp.id, "name": name, "reason": why})
    order = lambda r: r["name"].lower()
    return sorted(rows, key=order), sorted(warnings, key=order)


def redraft_month(db, client_id, month):
    """Makes a Draft month's payslips again for its pay period, where they were made for other dates.

    For when the start day is changed after the month was drafted. The bonus, a tax HR typed, the advance taken back, the month's
    own add-ons and deductions and the notes are carried over; everything else is worked out again. Somebody who cannot be made again (an earlier payslip covers part
    of the new dates, say) keeps the payslip they have and is named. Does not commit."""
    from app.services import pay_period, payroll_month
    if payroll_month.status_of(db, client_id, month) != payroll_month.DRAFT:
        raise HTTPException(status_code=409, detail="Only a draft month's payslips can be made again.")
    old = pay_period.off_dates(pay_period.changes(db, client_id), month, payroll_month.payslips_of(db, client_id, month))
    if not old:
        raise HTTPException(status_code=400, detail="Every draft payslip in this month already covers its pay period.")
    start, end = pay_period.bounds(db, client_id, month)
    ids, mine = [p.id for p in old], sorted({p.employee_id for p in old})
    try:
        look = generate_payroll(db, client_id, start, end, end, employee_ids=mine, dry_run=True, replacing=ids)
        able, why = {r["employee_id"] for r in look["rows"]}, {r["employee_id"]: r["reason"] for r in look["skipped"]}
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        able, why = set(), {}
    kept = []
    for p in old:
        if p.employee_id not in able:
            emp = db.get(models.DBEmployee, p.employee_id)
            kept.append({"number": p.number, "name": f"{emp.first_name} {emp.last_name}" if emp else p.number,
                         "reason": why.get(p.employee_id, "no longer on the payroll")})
    typed, notes = {}, {}
    for p in [p for p in old if p.employee_id in able]:
        was = typed.setdefault(p.employee_id, {"bonus": 0.0, "advance_recovery": 0.0, "extras": []})
        was["extras"] += extras_on(p.lines)
        if p.tax_typed:
            was["tax_amount"] = was.get("tax_amount", 0.0) + (p.tax_amount or 0)
        was["bonus"] += p.bonus or 0
        was["advance_recovery"] += p.advance_recovery or 0
        notes[p.employee_id] = p.notes or notes.get(p.employee_id, "")
        staff_advances.undo_recovery(db, client_id, p, "Payslip %s made again for new dates" % p.number)
        claim_reimbursement.undo(db, client_id, p, "Payslip %s made again for new dates" % p.number, keep_link=False)
        db.delete(p)
    db.flush()
    if not able:
        return {"created": [], "kept": kept, "total_net": 0.0, "period_start": start, "period_end": end}
    made = generate_payroll(db, client_id, start, end, end, employee_ids=sorted(able), overrides=typed, charge=False)
    db.flush()
    for p in payroll_month.payslips_of(db, client_id, month):
        if notes.get(p.employee_id) and not p.notes:
            p.notes = notes[p.employee_id]
    return {"created": made["created"], "kept": kept, "total_net": made["total_net"], "period_start": start, "period_end": end}


def last_month_bounds(now):
    """(first day, last day) of the month before `now`, as YYYY-MM-DD strings."""
    last = now.date().replace(day=1) - timedelta(days=1)
    return last.replace(day=1).strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")


def payroll_month_key(now=None):
    """The month being paid. It changes on the 1st, which is what makes the job due once a month."""
    return last_month_bounds(now or datetime.now())[0][:7]


def _draft_month(db, client, month, start, end):
    """Drafts one company's payslips for a month that has ended, checks them, and tells HR. Returns a line for the job's
    record, or None when nobody was drafted. Commits."""
    from app.core.audit import log_audit
    from app.core.config import logger
    from app.core.notifications import notify
    from app.services import payroll_checks

    label = datetime.strptime(month, "%Y-%m").strftime("%B %Y")
    try:
        result = generate_payroll(db, client.id, start, end, end)
        # Somebody whose payslip for an earlier month runs into this one is not drafted, and nobody would notice.
        blocked = [r["name"] for r in result["skipped"] if r.get("covered_to") and r["covered_to"][:7] < month]
        if result["created"]:
            log_audit(db, client.id, "payroll_auto_run", "payslip", None, f"{start}..{end}",
                      f"{len(result['created'])} payslips, net {result['total_net']:.2f}",
                      user_type="system", user_name="Automatic payroll")
            db.commit()                         # the payslips first: notify() commits and rolls back on its own
        else:
            db.rollback()
        if blocked:
            notify(db, client.id, "payroll_failed", f"{label} payroll: {len(blocked)} not drafted",
                   (", ".join(blocked[:8]) + (" and %d more" % (len(blocked) - 8) if len(blocked) > 8 else ""))
                   + f" already have an earlier payslip covering part of {start} to {end}. Correct its dates in Payroll, then run payroll.",
                   view="payroll-view", severity="action")
            db.commit()
        if not result["created"]:
            return None
        try:
            checks = payroll_checks.month_checks(db, client.id, month)
        except Exception:
            # The checks are advice. The payslips are made and saved: a fault in a check must not fail the run
            # or keep HR from being told the month is ready.
            logger.exception("Month-end payroll checks failed for client %s", client.id)
            db.rollback()
            checks = {}
        files = checks.get("_files", {})
        notify(db, client.id, "payroll_ready", f"{label} payroll is ready",
               f"{len(result['created'])} draft payslip(s), net {result['total_net']:.2f}. "
               f"PF for {files.get('ecr_members', 0)} member(s), {files.get('pf_total', 0)} in all; ESI for "
               f"{files.get('esic_members', 0)}. Review them in Payroll before approving.",
               view="payroll-view", severity="action")
        try:
            raised = payroll_checks.announce(db, client.id, month, checks)
        except Exception:
            logger.exception("Could not announce the payroll checks for client %s", client.id)
            db.rollback()
            raised = 0
        db.commit()
        return f"{client.id}:{len(result['created'])}" + (f" ({raised} to check)" if raised else "")
    except HTTPException as exc:
        # Nothing to pay, or the wallet cannot cover it: leave it for a person.
        db.rollback()
        if exc.status_code != 400:
            notify(db, client.id, "payroll_failed", f"{label} payroll could not run automatically",
                   str(exc.detail)[:200] + " Run payroll from the Payroll page.", view="payroll-view", severity="action")
            db.commit()
        return None
    except Exception:
        db.rollback()
        raise


@scheduled_job("monthly_payroll", payroll_month_key)
def job_monthly_payroll(db, now):
    """Once a month ends, draft everyone's payslips for it.

    Each company that has not switched it off gets payslips dated the last day of
    the month just gone. They are drafts: nothing is marked paid or emailed, so
    the Master still reviews before paying. People who already have a payslip
    covering the month (run by hand) are skipped, and a company that cannot be
    charged for the run is told so rather than half-processed. A company whose pay
    month ends on another day is left to job_cycle_payroll.

    Each payslip is made the way a hand run makes it (generate_payroll): paid days and loss of pay from attendance and
    leave, then PF, ESI and professional tax by each person's own switches. The month is then checked - no hours, no
    PAN, bank, UAN or ESI number, nothing to pay, a big swing from last month, heavy loss of pay - and the ECR and
    ESIC files are built to see who could not go in them; each kind of problem is one notice on the bell.
    """
    from app.services import pay_period
    month = payroll_month_key(now)
    done = []
    for client in each_active_client(db):
        if not auto_payroll_enabled(db, client.id):
            continue
        rows = pay_period.changes(db, client.id)
        rule = pay_period.rule_for(rows, month)
        if rule and rule["start_day"] > 1:
            continue
        start, end = pay_period.bounds_in(rows, month)
        line = _draft_month(db, client, month, start.isoformat(), end.isoformat())
        if line:
            done.append(line)
    return "payslips drafted for " + (", ".join(done) if done else "no company")


@scheduled_job("cycle_payroll")
def job_cycle_payroll(db, now):
    """The same for a company whose pay month is not the calendar month (services.pay_period): looked at every day, and
    run once for each month, the day after it ends."""
    from app.services import pay_period
    done = []
    for client in each_active_client(db):
        rows = pay_period.changes(db, client.id)
        if not rows or not auto_payroll_enabled(db, client.id):
            continue
        month = pay_period.last_finished(rows, now.date())
        rule = pay_period.rule_for(rows, month)
        if not rule or rule["start_day"] <= 1 or pay_period.read_setting(db, client.id, pay_period.DONE_KEY) >= month:
            continue
        start, end = pay_period.bounds_in(rows, month)
        line = _draft_month(db, client, month, start.isoformat(), end.isoformat())
        pay_period.put_setting(db, client.id, pay_period.DONE_KEY, month)
        db.commit()
        if line:
            done.append(line)
    return "payslips drafted for " + (", ".join(done) if done else "no company")
