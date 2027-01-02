"""The approvals endpoints."""
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.db import get_db, get_read_db

from app.constants.approvals import (
    APPROVAL_MODELS,
    AUTO_BELOW_KEY,
    CHAIN_KIND,
    FINANCE_ABOVE_KEY,
    GONE_STATUSES,
    HO_COORDINATOR_KEY,
    SUB_BILL_OWNER_SIGNS_KEY,
    WO_OWNER_SIGNS_KEY,
)
from app.core.audit import log_audit
from app.core.queries import by_id, prime
from app.core.cache import cached_read
from app.core.auth import get_client_user, session_person
from app.core.auth import is_colleague, refuse_colleague
from app.core.auth import require_items_access
from app.core.currency import DEFAULT_CURRENCY, money
from app.core.permissions import PERMISSION_ROLES, ROLE_LEVEL, employee_can, permission_list, role_rank
from app.core.tenant_settings import put_setting, tenant_setting
from app.services.subcontract_rules import COMPLIANCE_BLOCKS_KEY
from app.routers.boq import act_on_boq_variation
from app.routers.client_billing import act_on_variation
from app.routers.subcontract_billing import act_on_sub_bill, cancel_release, certify_release
from app.routers.subcontract_orders import decide_contractor_registration, wo_approve, wo_reject
from app.schemas.approvals import ApprovalDecisionIn
from app.schemas.client_billing import RAActionIn
from app.schemas.subcontract_orders import WoActionIn
from app.services.approvals import (
    _party_of,
    _person,
    approval_doc,
    approval_inbox,
    approval_thresholds,
    build_approval_chain,
    coordinator_of,
    redraw_waiting_routes,
    decide_approval_step,
    finance_approver_for,
    get_approval_chain_history,
    holders_of,
    owner_label,
    owner_signs_own,
    start_approval,
    sub_bill_owner_signs,
    wo_owner_signs,
)
from app.services.client_billing import _ra_action
from app.services.employee_portal import decide_leave
from app.services.hr import employee_name
from app.services.subcontract_orders import wo_waiting_names


router = APIRouter()

# What a colleague signed in as the company may decide: money matters checked by whoever keeps the accounts, under their
# own rules. Everything else in the inbox is a signature on a route, and theirs would go down as the Master's.
COLLEAGUE_DECIDES = ("payment_request", "site_cash", "expense_claim")


@router.post("/api/approvals/submit")
def submit_for_approval(body: dict, request: Request, db: Session = Depends(get_db)):
    """Submit an invoice or bill for hierarchical approval."""
    client = get_client_user(request, db)
    entity_type = body.get("entity_type", "")
    entity_id = body.get("entity_id")
    submitted_by = body.get("submitted_by")  # employee_id of who submitted

    if entity_type not in ("invoice", "bill"):
        raise HTTPException(status_code=400, detail="entity_type must be 'invoice' or 'bill'")
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")

    doc = approval_doc(db, entity_type, entity_id, client.id)
    if not doc:
        raise HTTPException(status_code=404,
                            detail="Invoice not found" if entity_type == "invoice" else "Bill not found")

    # If no employee specified, try to find one matching the client email
    if not submitted_by:
        emp = db.query(models.DBEmployee).filter(
            models.DBEmployee.client_id == client.id,
            models.DBEmployee.email == client.email
        ).first()
        if emp:
            submitted_by = emp.id

    if is_colleague(request):
        from app.services.approvals import colleague_asks_master
        return colleague_asks_master(db, client.id, doc, entity_type, request, client.contact_name or client.email)
    if not submitted_by:
        return owner_signs_own(db, client.id, doc, entity_type, request,
                               client.contact_name or client.email)

    return start_approval(db, client.id, doc, entity_type, submitted_by, request,
                          actor=client.contact_name or client.email)


@router.get("/api/approvals/pending")
def get_pending_approvals(request: Request, db: Session = Depends(get_read_db)):
    """Get all documents pending approval by the current user's employees."""
    client = get_client_user(request, db)

    # Find all employees belonging to this client
    # Unused: worked out and never read.
    # employee_ids = [e.id for e in db.query(models.DBEmployee).filter(
    #     models.DBEmployee.client_id == client.id,
    #     models.DBEmployee.status == "active"
    # ).all()]

    # Every pending step: those addressed to staff, and those addressed to
    # the owner, which carry no employee at all.
    steps = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.client_id == client.id,
        models.DBApprovalChain.status == "pending",
    ).all()

    prime(db, models.DBEmployee, [x for s in steps for x in (s.approver_id, s.employee_id)])
    result = []
    for s in steps:
        # Every kind of document on the chain, not only invoices and bills -
        # this read orders and work orders as bills, and so lost them.
        doc = approval_doc(db, s.entity_type, s.entity_id, client.id)
        if not doc or doc.approval_status != "pending" or \
                (doc.current_approval_step or 0) != s.step:
            continue

        approver = by_id(db, models.DBEmployee, s.approver_id)
        submitter = by_id(db, models.DBEmployee, s.employee_id)

        # Get total chain length
        total_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == s.entity_type,
            models.DBApprovalChain.entity_id == s.entity_id,
        ).count()

        approved_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == s.entity_type,
            models.DBApprovalChain.entity_id == s.entity_id,
            models.DBApprovalChain.status == "approved",
        ).count()

        doc_number = getattr(doc, 'number', str(doc.id))
        doc_total = getattr(doc, 'total', 0) or getattr(doc, 'amount', 0) or 0

        result.append({
            "step_id": s.id,
            "entity_type": s.entity_type,
            "entity_id": s.entity_id,
            "entity_number": doc_number,
            "entity_total": doc_total,
            "entity_status": doc.status,
            "step": s.step,
            "total_steps": total_steps,
            "approved_steps": approved_steps,
            "approver_name": f"{approver.first_name} {approver.last_name}".strip() if approver
                             else ("Master" if s.approver_id is None else "Unknown"),
            "approver_level": s.level,
            "submitter_name": f"{submitter.first_name} {submitter.last_name}".strip() if submitter else "Unknown",
            "created_at": s.created_at,
        })

    return {"pending": result}


@router.get("/api/approvals/my-submissions")
def get_my_submissions(request: Request, db: Session = Depends(get_read_db)):
    """Get all documents the current user's employees have submitted for approval."""
    client = get_client_user(request, db)

    employee_ids = [e.id for e in db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status == "active"
    ).all()]

    if not employee_ids:
        return {"submissions": []}

    # Find documents submitted by these employees
    invoices = db.query(models.DBInvoice).filter(
        models.DBInvoice.client_id == client.id,
        models.DBInvoice.submitted_by.in_(employee_ids),
        models.DBInvoice.approval_status.in_(["pending", "approved", "rejected"]),
    ).order_by(models.DBInvoice.id.desc()).limit(100).all()

    bills = db.query(models.DBBill).filter(
        models.DBBill.client_id == client.id,
        models.DBBill.submitted_by.in_(employee_ids),
        models.DBBill.approval_status.in_(["pending", "approved", "rejected"]),
    ).order_by(models.DBBill.id.desc()).limit(100).all()

    result = []
    for doc in invoices:
        submitter = db.query(models.DBEmployee).filter(models.DBEmployee.id == doc.submitted_by).first()
        total_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == "invoice",
            models.DBApprovalChain.entity_id == doc.id,
        ).count()
        approved_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == "invoice",
            models.DBApprovalChain.entity_id == doc.id,
            models.DBApprovalChain.status == "approved",
        ).count()
        result.append({
            "entity_type": "invoice",
            "entity_id": doc.id,
            "entity_number": doc.number,
            "entity_total": doc.due or 0,
            "approval_status": doc.approval_status or "none",
            "status": doc.status,
            "current_step": doc.current_approval_step or 0,
            "total_steps": total_steps,
            "approved_steps": approved_steps,
            "submitter_name": f"{submitter.first_name} {submitter.last_name}".strip() if submitter else "Unknown",
        })

    for doc in bills:
        submitter = db.query(models.DBEmployee).filter(models.DBEmployee.id == doc.submitted_by).first()
        total_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == "bill",
            models.DBApprovalChain.entity_id == doc.id,
        ).count()
        approved_steps = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == "bill",
            models.DBApprovalChain.entity_id == doc.id,
            models.DBApprovalChain.status == "approved",
        ).count()
        result.append({
            "entity_type": "bill",
            "entity_id": doc.id,
            "entity_number": doc.number,
            "entity_total": doc.total or 0,
            "approval_status": doc.approval_status or "none",
            "status": doc.status,
            "current_step": doc.current_approval_step or 0,
            "total_steps": total_steps,
            "approved_steps": approved_steps,
            "submitter_name": f"{submitter.first_name} {submitter.last_name}".strip() if submitter else "Unknown",
        })

    return {"submissions": result}


@router.get("/api/approvals/history/{entity_type}/{entity_id}")
def get_approval_history(entity_type: str, entity_id: int, request: Request, db: Session = Depends(get_read_db)):
    """Get the full approval chain history for a document."""
    client = get_client_user(request, db)
    # Only a document of this company: ids run in sequence across every company, so counting through them
    # must not read another company's approvers and notes.
    if not approval_doc(db, entity_type, entity_id, client.id):
        raise HTTPException(status_code=404, detail="Document not found")
    chain = get_approval_chain_history(entity_type, entity_id, db)
    return {"history": chain}


@router.post("/api/approvals/{step_id}/action")
def approval_action(step_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    """Approve or reject a pending step, as the business owner.

    The owner can act on any step in their own tenancy; staff go through
    /api/employee/approvals/{step_id}/action, which only lets somebody decide
    the steps addressed to them.
    """
    client = get_client_user(request, db)
    step = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.id == step_id,
        models.DBApprovalChain.client_id == client.id,
    ).first()
    if not step:
        raise HTTPException(status_code=404, detail="Approval step not found")
    return decide_approval_step(db, step, body.get("action", ""), body.get("notes", ""),
                                request, client.id,
                                actor=client.contact_name or client.email)


@router.get("/api/approval-rules")
def get_approval_rules(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, 'settings.approvals')
    auto_below, finance_above = approval_thresholds(db, client.id)
    purse = finance_approver_for(db, client.id, set())
    return {
        "auto_below": auto_below,
        "finance_above": finance_above,
        "owner_signs_work_orders": wo_owner_signs(db, client.id),
        "owner_signs_sub_bills": sub_bill_owner_signs(db, client.id),
        # Refuse to approve, certify or pay a contractor whose labour licence, PF, ESI or insurance is missing or
        # lapsed (the Master can still go ahead, with a reason).
        "compliance_blocks_payment": (tenant_setting(db, client.id, COMPLIANCE_BLOCKS_KEY, "1") or "1") != "0",
        "currency": client.currency or DEFAULT_CURRENCY,
        # Naming who would be added makes the rule checkable rather than
        # something that quietly does nothing because nobody holds the access.
        "finance_approver": employee_name(purse),
        "has_finance_approver": bool(purse),
        **_coordinator_choice(request, db, client.id),
    }


def _may_choose(emp):
    return (emp.status or "active") not in GONE_STATUSES and (emp.permission_role or "").lower() != "owner" and not emp.is_master


def _coordinator_choice(request, db, client_id):
    """Who signs after HO QS now, and - for the Master, who chooses - everybody who could."""
    now = coordinator_of(db, client_id, holders_of(db, client_id, "subcontracts.approve"))
    master = bool(request.session.get("client_id")) and not is_colleague(request)
    people = db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client_id).order_by(
        models.DBEmployee.first_name, models.DBEmployee.last_name).all() if master else []
    return {"ho_coordinator_id": now.id if now else None, "ho_coordinator": employee_name(now) if now else "",
            "ho_coordinator_choices": [{"id": e.id, "name": employee_name(e), "job_title": e.job_title or ""} for e in people if _may_choose(e)]}


@router.put("/api/approval-rules/ho-coordinator")
def choose_ho_coordinator(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """The Master names the HO Coordinator: they sign after HO QS from now on, get the access and the designation that go
    with it, and what is already waiting with staff moves to the new order."""
    client = get_client_user(request, db)
    refuse_colleague(request)
    emp = by_id(db, models.DBEmployee, (body or {}).get("employee_id"))
    if emp is None or emp.client_id != client.id or not _may_choose(emp):
        raise HTTPException(400, "Choose somebody who is on the staff.")
    if (emp.permission_role or "").lower() == "ho_qs":
        raise HTTPException(400, "%s is HO QS. The coordinator signs after HO QS, so it has to be somebody else." % employee_name(emp))
    was = "%s, %s" % (emp.permission_role or "staff", emp.role or "no designation")
    emp.permission_role, emp.role = "ho_coordinator", "coordinator"
    emp.level = ROLE_LEVEL["coordinator"]
    signs = {"bills.approve", "subcontracts.approve", "retention.certify", "budgets.check"}
    emp.denied_permissions = ",".join(sorted(permission_list(emp.denied_permissions) - signs))
    put_setting(db, client.id, HO_COORDINATOR_KEY, str(emp.id))
    log_audit(db, client.id, "ho_coordinator_chosen", "employee", emp.id, employee_name(emp),
              "Signs after HO QS. Was: %s. Now: ho_coordinator, coordinator." % was, request, user_name="Master")
    db.commit()
    moved = redraw_waiting_routes(db, client.id, again=True)
    return {"ok": True, "moved": moved, "message": "%s is the HO Coordinator and signs after HO QS.%s" % (
        employee_name(emp), " %d waiting paper%s moved to the new order." % (moved, "" if moved == 1 else "s") if moved else "")}


@router.put("/api/approval-rules")
def set_approval_rules(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Two numbers: what is too small to bother anybody with, and what is too
    large for one manager alone."""
    client = require_items_access(request, db, 'settings.approvals')
    body = body or {}

    def clean(key, label):
        raw = body.get(key, None)
        if raw in (None, ""):
            return 0.0
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"{label} must be a number")
        if value < 0:
            raise HTTPException(status_code=400, detail=f"{label} cannot be negative")
        if value > 100_000_000:
            raise HTTPException(status_code=400, detail=f"{label} is unrealistically large")
        return money(value)

    auto_below = clean("auto_below", "The sign-off limit")
    finance_above = clean("finance_above", "The finance limit")
    if auto_below and finance_above and finance_above <= auto_below:
        raise HTTPException(
            status_code=400,
            detail="The finance limit has to be above the sign-off limit, or every "
                   "cost would be caught by both rules at once.")

    if "owner_signs_work_orders" in body:
        put_setting(db, client.id, WO_OWNER_SIGNS_KEY, "1" if body.get("owner_signs_work_orders") else "0")
    if "owner_signs_sub_bills" in body:
        put_setting(db, client.id, SUB_BILL_OWNER_SIGNS_KEY, "1" if body.get("owner_signs_sub_bills") else "0")
    if "compliance_blocks_payment" in body:
        put_setting(db, client.id, COMPLIANCE_BLOCKS_KEY, "1" if body.get("compliance_blocks_payment") else "0")
    for key, value in ((AUTO_BELOW_KEY, auto_below), (FINANCE_ABOVE_KEY, finance_above)):
        setting = db.query(models.DBSettings).filter(
            models.DBSettings.client_id == client.id,
            models.DBSettings.key == key,
        ).first()
        if setting:
            setting.value = str(value)
        else:
            db.add(models.DBSettings(client_id=client.id, key=key, value=str(value),
                                     description="Approval threshold"))
    log_audit(db, client.id, "approval_rules_changed", "settings", None, "approval rules",
              f"Auto-approve below {auto_below}, finance above {finance_above}", request)
    db.commit()
    return {"auto_below": auto_below, "finance_above": finance_above,
            "message": "Approval rules saved"}


@router.get("/api/approvals/inbox")
def approvals_inbox(request: Request, db: Session = Depends(get_db)):
    client, emp = session_person(request, db)

    colleague = emp is None and is_colleague(request)

    def build():
        from app.services.approvals import owner_label, pass_over_leavers
        # Whatever waits with somebody who has left moves on the first time anybody looks, and is kept so.
        if pass_over_leavers(db, client.id):
            db.commit()
        items = approval_inbox(db, client, emp)
        if colleague:
            # They see what is in flight. What they may decide is what is decided by whoever keeps the accounts.
            for i in items:
                if i["kind"] not in COLLEAGUE_DECIDES:
                    i["mine"], i["waiting_on"] = False, i["waiting_on"] or owner_label(db, client.id)
        return {"items": items, "mine": len([i for i in items if i["mine"]]), "count": len(items),
                "owner": emp is None and not colleague}
    # Asked again every minute by every open screen for the badge, and it costs
    # a query for each kind of document waiting. Kept until anything is saved,
    # and per person: what is waiting on somebody is not what waits on another.
    return cached_read(("approvals-inbox", client.id, emp.id if emp else ("colleague" if colleague else None)), build, ttl=30)


@router.post("/api/approvals/decide")
def approvals_decide(body: ApprovalDecisionIn, request: Request, db: Session = Depends(get_db)):
    """One door for every decision in the inbox. Each kind goes through its
    own route's rules, so deciding here and deciding on the document's own
    screen can never disagree."""
    client, emp = session_person(request, db)
    decision = (body.decision or "").strip().lower()
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "Approve or send back?")
    note = (body.note or "").strip()
    if decision == "reject" and not note:
        raise HTTPException(400, "Say why it is going back, so it can be put right.")
    kind = body.kind
    if kind not in COLLEAGUE_DECIDES:
        refuse_colleague(request)

    if kind == "step":
        step = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.id == body.id,
            models.DBApprovalChain.client_id == client.id).first()
        if not step:
            raise HTTPException(404, "Approval step not found")
        if emp is not None and step.approver_id != emp.id:
            raise HTTPException(403, "This approval is addressed to somebody else")
        if emp is None and decision == "approve" and step.approver_id is not None:
            from app.services.approvals import budget_approver
            md = budget_approver(db, client.id)
            if md is not None and step.approver_id == md.id:
                # Past a budget the MD signs after the Master: the Master's own step was earlier, this one is the MD's.
                raise HTTPException(409, "This is with the MD (%s) to approve last, after you." % employee_name(md))
        actor = employee_name(emp) if emp else (client.contact_name or client.email)
        return decide_approval_step(db, step, decision, note, request, client.id, actor=actor)
    if kind == "subcontract_order":
        args = WoActionIn(comments=note, override=bool(body.override))
        return (wo_approve if decision == "approve" else wo_reject)(body.id, args, request, db)
    if kind == "ra_bill":
        return _ra_action(body.id, "CERTIFY" if decision == "approve" else "REJECT",
                          RAActionIn(comments=note), request, db, "subcontracts.approve")
    if kind == "sub_bill":
        return act_on_sub_bill(body.id, "certify" if decision == "approve" else "reject",
                               request, {"comments": note}, db)
    if kind == "retention_release":
        if decision == "approve":
            return certify_release(body.id, request, {"comments": note}, db)
        from app.services import approval_steps
        from app.services.subcontract_billing import release_or_404
        held = release_or_404(db, client.id, body.id)
        if held.status == "SUBMITTED":
            approval_steps.decide(db, "retention_release", held, emp.id if emp else None, employee_name(emp) if emp else "", False, note)
        return cancel_release(body.id, request, {"reason": note}, db)
    if kind == "contractor":
        return decide_contractor_registration(body.id, "approve" if decision == "approve" else "reject",
                                              request, {"comments": note}, db)
    if kind == "boq_variation":
        return act_on_boq_variation(body.id, "approve" if decision == "approve" else "reject", request, {"comments": note}, db)
    if kind == "variation":
        return act_on_variation(body.id, decision, request, {"comments": note}, db)
    if kind == "site_cash":
        from app.routers.money import _decide_site_expense
        return _decide_site_expense(db, client, emp, body.id, decision, note, request)
    if kind == "payment_request":
        from app.routers.money import _colleague, _decide_payment
        return _decide_payment(db, client, emp, body.id, decision, note, request, member=_colleague(request, db))
    if kind == "steel_issue":
        from app.routers.store_outward import ActionIn, act as store_act
        if decision == "approve":
            store_act("issue", body.id, "approve", request, ActionIn(reason=note), db)
            return {"ok": True, "message": "Approved. The store can post the issue now."}
        store_act("issue", body.id, "cancel", request, ActionIn(reason=("Steel refused: " + note)[:300]), db)
        return {"ok": True, "message": "Refused; the issue is cancelled and the store has the reason."}
    if kind == "free_issue":
        # Free-issue material past what its norms allow for the contractor's work order: the Master's alone to decide.
        from app.routers.store_outward import ActionIn, act as store_act, free_issue_reject
        if decision == "approve":
            store_act("issue", body.id, "approve", request, ActionIn(reason=note), db)
            return {"ok": True, "message": "Approved. The store can post the issue now."}
        free_issue_reject(body.id, request, ActionIn(reason=note), db)
        return {"ok": True, "message": "Refused; the issue is cancelled and the store has the reason."}
    if kind == "expense_claim":
        from app.routers.payouts import decide_claim
        return decide_claim(body.id, decision == "approve", note, request, db)
    if kind == "journal":
        from app.routers.journals import decide_journal
        return decide_journal(body.id, decision == "approve", note, request, db)
    if kind == "project_budget":
        from app.services import budget_approval
        return budget_approval.decide(db, client, emp, body.id, decision == "approve", note, request)
    if kind == "device":
        # A phone waiting to be approved for clock-in: the Master's, or whoever holds devices.approve (a colleague was refused above).
        from app.routers.phone_clock import _master as phones, decide as decide_phone
        return decide_phone(db, phones(request, db), request, body.id, decision, note)
    if kind == "leave":
        leave = db.query(models.DBLeaveRequest).filter(
            models.DBLeaveRequest.id == body.id,
            models.DBLeaveRequest.client_id == client.id).first()
        if not leave:
            raise HTTPException(404, "Leave request not found")
        if emp is not None:
            if not employee_can(emp, "leave.approve"):
                raise HTTPException(403, "Your access does not include approving leave.")
            if leave.employee_id == emp.id:
                raise HTTPException(403, "Your own leave is approved by somebody else.")
            if not employee_can(emp, "people.manage"):
                above = build_approval_chain(leave.employee_id, client.id, db)
                if emp.id not in {step["employee_id"] for step in above}:
                    raise HTTPException(403, "Only somebody above them in the reporting line, or HR, decides this leave.")
        who = employee_name(emp) if emp else (client.contact_name or "Master")
        return decide_leave(db, client.id, leave, decision, who, request)
    raise HTTPException(400, "Unknown kind of approval")


@router.get("/api/approvals/sent")
def approvals_sent(request: Request, db: Session = Depends(get_db)):
    """What this person has sent for approval and where each one is - or,
    for the owner, everything the staff have in flight."""
    client, emp = session_person(request, db)
    rows = []
    for entity_type, model in APPROVAL_MODELS.items():
        q = db.query(model).filter(model.client_id == client.id,
                                   model.approval_status.in_(["pending", "approved", "rejected"]))
        if emp is not None:
            q = q.filter(model.submitted_by == emp.id)
        else:
            q = q.filter(model.submitted_by.isnot(None))
        for doc in q.order_by(model.id.desc()).limit(60).all():
            label, view = CHAIN_KIND.get(entity_type, (entity_type, ""))
            waiting = ""
            if doc.approval_status == "pending":
                step = db.query(models.DBApprovalChain).filter(
                    models.DBApprovalChain.entity_type == entity_type,
                    models.DBApprovalChain.entity_id == doc.id,
                    models.DBApprovalChain.step == (doc.current_approval_step or 0)).first()
                if step:
                    waiting = owner_label(db, client.id) if step.approver_id is None \
                        else _person(db, step.approver_id)
            rows.append({"kind_label": label, "number": getattr(doc, "number", "") or str(doc.id),
                         "party": _party_of(doc), "amount": money(getattr(doc, "total", None) or getattr(doc, "due", 0) or 0),
                         "status": doc.approval_status, "waiting_on": waiting,
                         "raised_by": _person(db, doc.submitted_by),
                         "reason": getattr(doc, "rejection_reason", "") or "",
                         "view": view, "when": getattr(doc, "updated_at", "") or getattr(doc, "created_at", "") or ""})
    q = db.query(models.DBSubcontractOrder).filter(
        models.DBSubcontractOrder.client_id == client.id,
        models.DBSubcontractOrder.submitted_by.isnot(None),
        models.DBSubcontractOrder.status.in_(["PROVISIONAL", "APPROVED", "EXECUTED", "DRAFT"]))
    if emp is not None:
        q = q.filter(models.DBSubcontractOrder.submitted_by == emp.id)
    for o in q.order_by(models.DBSubcontractOrder.id.desc()).limit(60).all():
        if o.status == "DRAFT" and not (o.rejection_reason or ""):
            continue
        con = db.query(models.DBContractor).filter(models.DBContractor.id == o.contractor_id).first() \
            if o.contractor_id else None
        status = {"PROVISIONAL": "pending", "DRAFT": "rejected"}.get(o.status, "approved")
        rows.append({"kind_label": "Subcontract work order", "number": o.wo_number or "", "party": con.company_name if con else "",
                     "amount": money(o.net_order_value or o.gross_amount or 0), "status": status,
                     "waiting_on": ", ".join(wo_waiting_names(db, client, o)) if status == "pending" else "",
                     "raised_by": _person(db, o.submitted_by), "reason": o.rejection_reason or "",
                     "view": "subcontracts-view", "when": o.updated_at or o.created_at or ""})
    from app.services import approval_steps
    for kind, k in approval_steps.KINDS.items():
        for d in db.query(k.model).filter(k.model.client_id == client.id, getattr(k.model, k.status) == k.waiting).order_by(k.model.id.desc()).limit(60).all():
            sender = k.submitter(d)
            if sender is None or (emp is not None and sender != emp.id):
                continue
            rows.append({"kind_label": k.label, "number": k.number(d), "party": "", "amount": money(getattr(d, "value", None) or getattr(d, "this_bill", None) or getattr(d, "amount", None) or 0),
                         "status": "pending", "waiting_on": approval_steps.waits_with(db, kind, d)[0], "raised_by": _person(db, sender), "reason": "",
                         "view": k.view, "when": getattr(d, "updated_at", "") or getattr(d, "created_at", "") or ""})
    rows.sort(key=lambda r: (r["status"] != "pending", "" if not r["when"] else r["when"]), reverse=False)
    pending = [r for r in rows if r["status"] == "pending"]
    done = sorted([r for r in rows if r["status"] != "pending"], key=lambda r: r["when"] or "", reverse=True)
    return {"items": pending + done[:60]}


@router.get("/api/approvals/who-approves")
def approvals_who(request: Request, db: Session = Depends(get_read_db)):
    """The routing, spelled out: who each kind of paper goes to when its
    raiser has no manager set. For the owner to check the set-up against."""
    client = require_items_access(request, db, 'settings.approvals')
    out = []
    for right, label in (("subcontracts.approve", "Client and subcontract work orders, RA bills, subcontractor bills and variations"),
                         ("bills.approve", "Bills and purchase orders"),
                         ("bills.pay", "Paying approved bills"),
                         ("leave.approve", "Leave")):
        out.append({"right": right, "what": label,
                    "people": [{"name": employee_name(e),
                                "department": next((r["label"] for r in PERMISSION_ROLES
                                                    if r["code"] == (e.permission_role or "staff")), ""),
                                "rank": role_rank(e)}
                               for e in holders_of(db, client.id, right)]})
    return {"routes": out, "owner": owner_label(db, client.id)}
