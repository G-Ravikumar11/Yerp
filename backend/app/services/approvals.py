"""The rules and workings behind the approvals endpoints."""
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import or_, text

from app import models

from app.constants.approvals import (
    APPROVAL_MODELS,
    APPROVE_RIGHT,
    ANYBODY_DECIDES,
    AUTO_BELOW_KEY,
    BILL_APPROVED_FOR_PAYMENT,
    BILL_AWAITING_APPROVAL,
    BILL_REJECTED,
    CHAIN_KIND,
    FINANCE_ABOVE_KEY,
    GONE_STATUSES,
    HO_COORDINATOR_KEY,
    PO_APPROVED,
    PO_AWAITING_APPROVAL,
    PO_REJECTED,
    SUB_BILL_OWNER_SIGNS_KEY,
    WO_APPROVED,
    WO_AWAITING_APPROVAL,
    WO_OWNER_SIGNS_KEY,
    WO_REJECTED,
)
from app.core.audit import log_audit
from app.core.currency import formatted_money, inr, money, qty3
from app.core.permissions import HO_QS_RANK, employee_can, role_rank
from app.core.auth import refuse_colleague
from app.core.queries import by_id, chain_rows, prime, prime_chains, primed_staff
from app.core.tenant_settings import tenant_setting


def _on_staff(db, client_id, employee_id):
    """This person, if they are still with the company."""
    held = primed_staff(db, client_id)
    if held is not None:
        emp = held["by_id"].get(employee_id)
        return emp if emp is not None and emp.status not in GONE_STATUSES else None
    return db.query(models.DBEmployee).filter(
        models.DBEmployee.id == employee_id,
        models.DBEmployee.client_id == client_id,
        or_(models.DBEmployee.status.is_(None), models.DBEmployee.status.notin_(GONE_STATUSES))
    ).first()


def _employee(db, client_id, employee_id):
    if not employee_id:
        return None
    held = primed_staff(db, client_id)
    if held is not None:
        return held["by_id"].get(employee_id)
    return db.query(models.DBEmployee).filter(models.DBEmployee.id == employee_id).first()


def build_approval_chain(employee_id, client_id, db):
    """Walk the reports_to chain from the given employee upward. Returns a list
    of {employee_id, level, role} sorted by step number (1 = first approver).
    Skips duplicate levels and stops after 8 steps max. A person still onboarding counts: an
    employee the owner has added with a login is somebody to report to, active or not; only
    those who have left are passed over."""
    chain = []
    visited = set()
    current_id = employee_id
    for _ in range(8):
        if not current_id or current_id in visited:
            break
        visited.add(current_id)
        emp = _on_staff(db, client_id, current_id)
        if not emp:
            break
        # The manager is the person this employee reports to
        if not emp.reports_to:
            break  # reached top of chain
        manager = _on_staff(db, client_id, emp.reports_to)
        if not manager:
            break
        chain.append({
            "employee_id": manager.id,
            "level": manager.level or "",
            "role": manager.role or "employee",
            "name": f"{manager.first_name} {manager.last_name}".strip(),
        })
        # Continue from the manager, not from the manager's own manager. The
        # latter skipped a generation on every pass, so a three-deep reporting
        # line produced one approver instead of two and the director above them
        # was never asked.
        current_id = manager.id
    return chain


def get_approval_chain_history(entity_type, entity_id, db):
    """Return the full approval chain history for a document, with employee details."""
    steps = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == entity_type,
        models.DBApprovalChain.entity_id == entity_id,
    ).order_by(models.DBApprovalChain.step).all()
    result = []
    for s in steps:
        approver = db.query(models.DBEmployee).filter(
            models.DBEmployee.id == s.approver_id).first()
        submitter = db.query(models.DBEmployee).filter(
            models.DBEmployee.id == s.employee_id).first()
        result.append({
            "id": s.id,
            "step": s.step,
            "status": s.status,
            "notes": s.notes or "",
            "decided_at": s.decided_at or "",
            "approver_name": f"{approver.first_name} {approver.last_name}".strip() if approver
                             else ("Master" if s.approver_id is None else "Unknown"),
            "approver_level": s.level,
            "approver_role": approver.role if approver else "",
            "submitter_name": f"{submitter.first_name} {submitter.last_name}".strip() if submitter else "",
        })
    return result


def approval_doc(db, entity_type, entity_id, client_id=None):
    model = APPROVAL_MODELS.get(entity_type)
    if not model:
        return None
    query = db.query(model).filter(model.id == entity_id)
    if client_id is not None:
        query = query.filter(model.client_id == client_id)
    return query.first()


def approval_thresholds(db, client_id):
    """The two numbers that make a chain practical.

    Below the first, a cost is not worth anybody's signature. Above the second,
    one manager's word is not enough and finance has to see it too. Zero on
    either means the rule is off, which is how every existing tenant behaves
    until somebody sets one.
    """
    def amount(key):
        try:
            return max(0.0, float(tenant_setting(db, client_id, key, "") or 0))
        except (TypeError, ValueError):
            return 0.0
    return amount(AUTO_BELOW_KEY), amount(FINANCE_ABOVE_KEY)


def set_approval_display_status(doc, entity_type, outcome):
    """Mirror where a document has got to onto its own status.

    Finance should not have to read an approval chain to know whether a bill
    may be paid; the status on the document says so.
    """
    labels = {
        "bill": {"pending": BILL_AWAITING_APPROVAL,
                 "approved": BILL_APPROVED_FOR_PAYMENT,
                 "rejected": BILL_REJECTED},
        "purchase_order": {"pending": PO_AWAITING_APPROVAL,
                           "approved": PO_APPROVED,
                           "rejected": PO_REJECTED},
        "work_order": {"pending": WO_AWAITING_APPROVAL,
                       "approved": WO_APPROVED,
                       "rejected": WO_REJECTED},
    }
    # Invoices keep their own Draft/Sent/Paid lifecycle; approval is recorded
    # alongside it rather than overwriting it.
    if entity_type in labels:
        doc.status = labels[entity_type][outcome]
    if hasattr(doc, "rejection_reason") and outcome != "rejected":
        doc.rejection_reason = ""


def bill_exceeds_its_order(db, doc, entity_type):
    """A bill that came in higher than the order it settles.

    This is exactly the case a spending limit must not wave through: the point
    of agreeing a price beforehand is that somebody looks when it is not met.
    """
    if entity_type != "bill":
        return False
    order_id = getattr(doc, "purchase_order_id", None)
    if not order_id:
        return False
    order = db.query(models.DBPurchaseOrder).filter(
        models.DBPurchaseOrder.id == order_id).first()
    if not order:
        return False
    # Every live bill on the order, not this one alone: three bills each under the order's value added up to well
    # over it, and none of them was ever looked at. Drafts are not yet claims; cancelled and rejected ones never were.
    others = db.query(models.DBBill.total).filter(
        models.DBBill.purchase_order_id == order_id,
        models.DBBill.id != (doc.id or 0),
        or_(models.DBBill.status.is_(None),
            ~models.DBBill.status.in_(("Cancelled", "Rejected", "Draft")))).all()
    billed = money(sum((t or 0) for (t,) in others)) + money(doc.total or 0)
    return billed > money(order.total or 0) + 0.005


def _po_warnings(doc):
    from app.services.po_controls import warnings_of
    return warnings_of(doc)


def bill_held_for_goods(db, doc, entity_type):
    """The three-way match's note when a bill claims more than has been received on its order, else None."""
    if entity_type != "bill":
        return None
    from app.services.procurement import bill_ahead_of_goods
    found = bill_ahead_of_goods(db, doc)
    return found[1] if found else None


def _to_finance(db, client_id, doc, entity_type, submitted_by, request, actor, why, over_order=False):
    """Send a bill billed ahead of the goods to the finance approver - whoever may release payment - however small it
    is and whoever raised it: the reporting line first where there is one, then finance. With nobody holding that
    right, the Master signs it."""
    chain = []
    if not raised_by_owner(db, client_id, submitted_by):
        chain = hierarchy_chain(db, client_id, submitted_by, APPROVE_RIGHT.get(entity_type, "bills.approve"),
                                getattr(doc, "job_id", None), owner_signs=False, kind=entity_type) or []
    purse = finance_approver_for(db, client_id, {step["employee_id"] for step in chain} | {submitted_by})
    if purse:
        chain.append(chain_rung(purse))
    elif not any(step["employee_id"] is None for step in chain):
        chain.append(chain_rung(None, db, client_id))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for i, step in enumerate(chain):
        db.add(models.DBApprovalChain(client_id=client_id, entity_type=entity_type, entity_id=doc.id, employee_id=submitted_by,
                                      approver_id=step["employee_id"], level=step["level"], step=i + 1, status="pending", created_at=now))
    doc.approval_status = "pending"
    doc.current_approval_step = 1
    set_approval_display_status(doc, entity_type, "pending")
    first = chain[0]["employee_id"]
    if first is None:
        tell_owner_approval(db, client_id, doc, entity_type)
    else:
        notify_employee(db, client_id, first, "Approval needed",
                        f"{getattr(doc, 'number', 'A bill')} is waiting for your approval. {why}", link="/next/approvals")
    log_audit(db, client_id, f"{entity_type}_submitted_for_approval", entity_type, doc.id, getattr(doc, "number", str(doc.id)),
              f"Held for finance: {why} Chain length: {len(chain)}", request, user_name=actor)
    db.commit()
    message = f"Sent to {chain[0]['name']} for approval: {why}"
    if over_order:
        message += " It is also more than the order it settles, so it needs a look."
    return {"ok": True, "status": "pending", "chain_length": len(chain), "next_approver": chain[0]["name"],
            "over_order": over_order, "held_for_goods": True, "message": message}


def finance_approver_for(db, client_id, exclude_ids):
    """Somebody whose access lets them release payment, for the extra rung on
    a large cost. Returns None when nobody holds that access, in which case the
    chain is simply the reporting line."""
    held = primed_staff(db, client_id)
    for emp in ([e for e in held["rows"] if e.status == "active"] if held is not None else db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client_id,
        models.DBEmployee.status == "active",
    ).order_by(models.DBEmployee.id).all()):
        if emp.id in exclude_ids:
            continue
        if employee_can(emp, "bills.pay"):
            return emp
    return None


def finish_approval(db, client_id, doc, entity_type, submitted_by, request, actor, reason):
    """Approve without a chain, recording why nobody was asked."""
    doc.approval_status = "approved"
    doc.submitted_by = submitted_by
    doc.current_approval_step = 0
    set_approval_display_status(doc, entity_type, "approved")
    log_audit(db, client_id, f"{entity_type}_auto_approved", entity_type, doc.id,
              getattr(doc, "number", str(doc.id)), reason, request, user_name=actor)
    db.commit()
    _approved(db, client_id, doc, entity_type, request)
    return {"ok": True, "status": "approved", "chain": [], "message": reason}


def _approved(db, client_id, doc, entity_type, request):
    """What follows a document's final approval: an order from an award goes to its supplier."""
    if entity_type == "purchase_order":
        from app.services.po_sending import send_when_approved
        send_when_approved(db, client_id, doc, request)


def colleague_asks_master(db, client_id, doc, entity_type, request, actor=""):
    """Paper raised by a colleague signed in as the company: it waits for the Master, and the Master is told."""
    out = owner_confirms_own(db, client_id, doc, entity_type, request, actor)
    tell_owner_approval(db, client_id, doc, entity_type)
    return dict(out, message="Sent to %s for approval." % owner_label(db, client_id))


def owner_confirms_own(db, client_id, doc, entity_type, request, actor=""):
    """The owner's own client work order is not waved through: it waits in
    the owner's Approvals as one step, and is placed when the owner signs it -
    a deliberate second look at prices about to be committed to a client."""
    if doc.approval_status == "pending":
        raise HTTPException(status_code=409, detail="Already pending approval")
    if doc.approval_status == "approved":
        raise HTTPException(status_code=409, detail="Already approved")
    db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == entity_type,
        models.DBApprovalChain.entity_id == doc.id).delete()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.add(models.DBApprovalChain(client_id=client_id, entity_type=entity_type, entity_id=doc.id,
                                  employee_id=doc.submitted_by, approver_id=None, level="owner",
                                  step=1, status="pending", created_at=now))
    doc.approval_status = "pending"
    doc.current_approval_step = 1
    set_approval_display_status(doc, entity_type, "pending")
    log_audit(db, client_id, f"{entity_type}_submitted_for_approval", entity_type, doc.id,
              getattr(doc, "number", str(doc.id)), "Raised by the Master - waits for the Master's own sign-off",
              request, user_name=actor)
    db.commit()
    # No bell for it: the owner has just sent it, and it is in their Approvals.
    return {"ok": True, "status": "pending", "chain_length": 1, "next_approver": owner_label(db, client_id),
            "message": "Waiting for your own approval - approve it on the order or in Approvals to place it."}


def approval_route(db, client_id, entity_type, submitted_by, job_id=None, total=0, over_budget=False):
    """Who signs a bill, a purchase order or a client work order this person raises, first to last - None when it is the
    Master's own. Worked out here for a document being sent and for the organization chart alike, so what the chart says is
    what happens."""
    if entity_type == "work_order":
        # A work order climbs the whole hierarchy, as a subcontract order does:
        # the manager set for the raiser, each rank above, then the owner.
        chain = hierarchy_chain(db, client_id, submitted_by, APPROVE_RIGHT["work_order"],
                                job_id, owner_signs=wo_owner_signs(db, client_id), kind=entity_type)
        if not chain:
            return None
    else:
        # Bills and purchase orders climb the hierarchy too: the manager set
        # for the raiser, then one approver at each rank above that may
        # approve them. The owner is asked only when nobody on the staff is
        # above - not as a shortcut past the people who are.
        if raised_by_owner(db, client_id, submitted_by):
            return None
        chain = hierarchy_chain(db, client_id, submitted_by, APPROVE_RIGHT.get(entity_type, "bills.approve"),
                                job_id, owner_signs=False, kind=entity_type)
    if not chain:
        # Nobody set as this person's manager - which is most people, since
        # nobody fills that field in. Rather than wave the paper through, it
        # goes up the departments: the nearest rank above them that may
        # approve this kind of document, and from the top of the staff to the
        # owner. Only the owner raising their own paper needs nobody.
        up = ladder_approver(db, client_id, submitted_by, entity_type, job_id)
        chain = [chain_rung(up)] if up else []

    # A large cost gets an extra rung, if there is anybody who can hold it.
    _, finance_above = approval_thresholds(db, client_id)
    if finance_above and total >= finance_above:
        already = {step["employee_id"] for step in chain} | {submitted_by}
        purse = finance_approver_for(db, client_id, already)
        if purse:
            # Before the owner's final signature, where the owner signs last.
            if chain and chain[-1]["employee_id"] is None:
                chain.insert(len(chain) - 1, chain_rung(purse))
            else:
                chain.append(chain_rung(purse))

    if not chain:
        # Nobody on the staff above them: the owner signs.
        chain = [chain_rung(None, db, client_id)]
    if over_budget:
        # Past the project's budget: the Master signs it, then the MD last (the Master alone when there is no MD).
        chain = to_budget_approver(chain, db, client_id, exclude={submitted_by})
    return chain


def start_approval(db, client_id, doc, entity_type, submitted_by, request, actor=""):
    """Put a document into the workflow and return what happened.

    Shared by the owner's console and the employee portal so the two can never
    disagree about what submitting means.
    """
    if doc.approval_status == "pending":
        raise HTTPException(status_code=409, detail="Already pending approval")
    if doc.approval_status == "approved":
        raise HTTPException(status_code=409, detail="Already approved")

    doc.submitted_by = submitted_by
    # A resubmission must not be judged against the previous round's decisions.
    db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == entity_type,
        models.DBApprovalChain.entity_id == doc.id,
    ).delete()

    total = money(getattr(doc, "total", 0) or 0)
    auto_below, _ = approval_thresholds(db, client_id)
    over_order = bill_exceeds_its_order(db, doc, entity_type)
    # A bill for goods not received (or for more than arrived) is never approved on the nod: finance looks at it.
    ahead = bill_held_for_goods(db, doc, entity_type)

    if ahead:
        return _to_finance(db, client_id, doc, entity_type, submitted_by, request, actor, ahead, over_order)
    # An order past the project's budget is never approved on the nod: the higher approver - the Master - signs it.
    over_budget = entity_type == "purchase_order" and bool(getattr(doc, "over_budget", False))

    if auto_below and total and total < auto_below and not over_order and not over_budget:
        return finish_approval(
            db, client_id, doc, entity_type, submitted_by, request, actor,
            f"Approved automatically: under the {formatted_money(db, client_id, auto_below)} "
            "sign-off limit.")

    chain = approval_route(db, client_id, entity_type, submitted_by, getattr(doc, "job_id", None), total, over_budget)
    if chain is None:
        if entity_type == "work_order":
            return owner_confirms_own(db, client_id, doc, entity_type, request, actor)
        return finish_approval(db, client_id, doc, entity_type, submitted_by, request, actor,
                               "Approved: raised by the Master.")

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for i, step in enumerate(chain):
        db.add(models.DBApprovalChain(
            client_id=client_id, entity_type=entity_type, entity_id=doc.id,
            employee_id=submitted_by, approver_id=step["employee_id"],
            level=step["level"], step=i + 1, status="pending", created_at=now,
        ))

    doc.approval_status = "pending"
    doc.current_approval_step = 1
    set_approval_display_status(doc, entity_type, "pending")

    notify_employee(db, client_id, chain[0]["employee_id"],
                    "Approval needed",
                    f"{getattr(doc, 'number', 'A document')} is waiting for your approval.",
                    link="/next/approvals")

    log_audit(db, client_id, f"{entity_type}_submitted_for_approval", entity_type, doc.id,
              getattr(doc, "number", str(doc.id)),
              f"Submitted by employee #{submitted_by}, chain length: {len(chain)}"
              + (" (over its purchase order)" if over_order else ""),
              request, user_name=actor)
    db.commit()
    if chain[0]["employee_id"] is None:
        tell_owner_approval(db, client_id, doc, entity_type)
    message = f"Sent to {chain[0]['name']} for approval."
    if over_order:
        message += " This is more than the order it settles, so it needs a look."
    return {"ok": True, "status": "pending", "chain_length": len(chain),
            "next_approver": chain[0]["name"], "over_order": over_order,
            "message": message}


def pass_over_leavers(db, client_id, only=None):
    """Move on any bill, order or client work order waiting with somebody who has left or lost the right to approve it: their
    step is passed over, and what nobody is left to sign goes to the Master. Returns how many moved; does not commit."""
    q = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.client_id == client_id, models.DBApprovalChain.status == "pending",
        models.DBApprovalChain.entity_type.in_(tuple(APPROVAL_MODELS)), models.DBApprovalChain.approver_id.isnot(None))
    if only is not None:
        q = q.filter(models.DBApprovalChain.entity_type == only[0], models.DBApprovalChain.entity_id == only[1])
    rows = q.order_by(models.DBApprovalChain.entity_id, models.DBApprovalChain.step).all()
    prime(db, models.DBEmployee, [r.approver_id for r in rows])
    moved = 0
    for row in rows:
        emp = by_id(db, models.DBEmployee, row.approver_id)
        if emp is not None and (emp.status or "active") not in GONE_STATUSES and (
                employee_can(emp, APPROVE_RIGHT.get(row.entity_type, "bills.approve")) or employee_can(emp, "bills.pay")
                or employee_can(emp, BUDGET_RIGHT)):   # the MD, signing where a budget is exceeded
            continue
        doc = approval_doc(db, row.entity_type, row.entity_id, client_id)
        if doc is None or doc.approval_status != "pending":
            continue
        row.status, row.notes = "skipped", "No longer able to approve it"
        row.decided_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        moved += 1
        db.flush()
        if (doc.current_approval_step or 0) != row.step:
            # Not their turn yet: if theirs was the last signature, the Master's takes its place.
            later = [s for s in chain_rows(db, row.entity_type, row.entity_id) if s.status == "pending"]
            if not any(s.step > row.step for s in later):
                _master_rung(db, client_id, row)
            continue
        nxt = db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == row.entity_type, models.DBApprovalChain.entity_id == row.entity_id,
            models.DBApprovalChain.step > row.step, models.DBApprovalChain.status == "pending").order_by(models.DBApprovalChain.step).first()
        if nxt is None:
            nxt = _master_rung(db, client_id, row)
        doc.current_approval_step = nxt.step
        if nxt.approver_id:
            notify_employee(db, client_id, nxt.approver_id, "Approval needed",
                            "%s is waiting for your approval." % (getattr(doc, "number", "") or "A document"), link="/next/approvals")
    return moved


def _master_rung(db, client_id, after):
    """The Master's step, added at the end of a document's route."""
    last = max(s.step for s in db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == after.entity_type, models.DBApprovalChain.entity_id == after.entity_id).all())
    row = models.DBApprovalChain(client_id=client_id, entity_type=after.entity_type, entity_id=after.entity_id, employee_id=after.employee_id,
                                 approver_id=None, level="owner", step=last + 1, status="pending",
                                 created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    db.add(row)
    db.flush()
    return row


def decide_approval_step(db, step, action, notes, request, client_id, actor=""):
    """Record one approver's decision and move the document on.

    Rejection stops the chain and hands the document back to whoever raised it,
    with the reason attached, so it can be corrected and sent again.
    """
    refuse_colleague(request)
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action must be 'approve' or 'reject'")
    pass_over_leavers(db, client_id, (step.entity_type, step.entity_id))
    notes = (notes or "").strip()
    if not notes:
        raise HTTPException(status_code=400, detail="Please say why, so the person who raised it knows.")
    if step.status != "pending":
        raise HTTPException(status_code=409, detail=f"This step was already {step.status}")

    doc = approval_doc(db, step.entity_type, step.entity_id, client_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    # Approvals are a ladder, not a set. Without this an approver further up
    # could sign off before the people below them had seen it.
    if doc.current_approval_step and step.step != doc.current_approval_step:
        raise HTTPException(
            status_code=409,
            detail=f"This is waiting at step {doc.current_approval_step}, not step {step.step}.",
        )

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    step.status = "approved" if action == "approve" else "rejected"
    step.notes = notes
    step.decided_at = now
    number = getattr(doc, "number", str(doc.id))

    if action == "reject":
        doc.approval_status = "rejected"
        doc.current_approval_step = 0
        set_approval_display_status(doc, step.entity_type, "rejected")
        if hasattr(doc, "rejection_reason"):
            doc.rejection_reason = notes
        # Everyone below this rung is now moot; leaving them pending would put
        # a dead item in their queue forever.
        db.query(models.DBApprovalChain).filter(
            models.DBApprovalChain.entity_type == step.entity_type,
            models.DBApprovalChain.entity_id == step.entity_id,
            models.DBApprovalChain.step > step.step,
            models.DBApprovalChain.status == "pending",
        ).update({"status": "cancelled"}, synchronize_session=False)
        notify_employee(db, client_id, doc.submitted_by, "Sent back to you",
                        f"{number} was not approved: {notes}")
        log_audit(db, client_id, f"{step.entity_type}_rejected", step.entity_type, doc.id,
                  number, f"Rejected at step {step.step}: {notes}", request, user_name=actor)
        db.commit()
        return {"ok": True, "status": "rejected", "reason": notes}

    next_step = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == step.entity_type,
        models.DBApprovalChain.entity_id == step.entity_id,
        models.DBApprovalChain.step > step.step,
        models.DBApprovalChain.status == "pending",
    ).order_by(models.DBApprovalChain.step).first()

    if next_step:
        doc.current_approval_step = next_step.step
        notify_employee(db, client_id, next_step.approver_id, "Approval needed",
                        f"{number} is waiting for your approval.", link="/next/approvals")
        log_audit(db, client_id, f"{step.entity_type}_approved_step", step.entity_type,
                  doc.id, number,
                  f"Approved step {step.step}, escalated to step {next_step.step}",
                  request, user_name=actor)
        db.commit()
        if next_step.approver_id is None:
            tell_owner_approval(db, client_id, doc, step.entity_type)
        return {"ok": True, "status": "pending", "next_step": next_step.step}

    doc.approval_status = "approved"
    doc.current_approval_step = 0
    # Approval clears a bill for payment; it does not move the money. Someone in
    # finance still has to pay it, which is the point of the separation.
    set_approval_display_status(doc, step.entity_type, "approved")
    notify_employee(db, client_id, doc.submitted_by, "Approved",
                    f"{number} has been approved"
                    + (" and can be sent to the supplier."
                       if step.entity_type == "purchase_order"
                       else " and is with finance for payment."))
    log_audit(db, client_id, f"{step.entity_type}_fully_approved", step.entity_type,
              doc.id, number, f"Fully approved after step {step.step}", request,
              user_name=actor)
    db.commit()
    _approved(db, client_id, doc, step.entity_type, request)
    return {"ok": True, "status": "approved", "next_step": 0}


def sub_bill_owner_signs(db, client_id):
    return (tenant_setting(db, client_id, SUB_BILL_OWNER_SIGNS_KEY, "1") or "1") != "0"


# The HO Coordinator signs right after HO QS (hierarchy_chain), or where the Master has put them in somebody's reporting
# line - never picked by rank alone.
def by_reporting_line_only(emp):
    return (getattr(emp, "permission_role", "") or "").lower() == "ho_coordinator"


def holders_of(db, client_id, permission, exclude=()):
    """Every active member of staff whose access includes this right - by
    their department or by what HR ticked for them on top of it, less what
    was withheld. Asked of the person rather than of the preset: a right
    granted to one project manager is as real as one that came with a title."""
    skip = {e for e in (exclude or ()) if e}
    # Anybody who can sign in counts - staff added and never moved off
    # "onboarding" were left off every route, so approvals skipped them.
    held = primed_staff(db, client_id)
    if held is not None:
        if permission not in held["holders"]:
            held["holders"][permission] = [e for e in held["rows"] if (e.status or "active") not in GONE_STATUSES and employee_can(e, permission)]
        return [e for e in held["holders"][permission] if e.id not in skip]
    return [e for e in db.query(models.DBEmployee).filter(
                models.DBEmployee.client_id == client_id).order_by(models.DBEmployee.id).all()
            if (e.status or "active") not in GONE_STATUSES and e.id not in skip and employee_can(e, permission)]


def raised_by_owner(db, client_id, employee_id):
    """The owner's own staff record - theirs is the last word anyway."""
    emp = _employee(db, client_id, employee_id)
    client = by_id(db, models.DBClient, client_id) if primed_staff(db, client_id) is not None \
        else db.query(models.DBClient).filter(models.DBClient.id == client_id).first()
    if not emp or not client:
        return False
    return ((emp.permission_role or "") == "owner"
            or (emp.email or "").strip().lower() == (client.email or "").strip().lower())


def ladder_approver(db, client_id, submitted_by, entity_type, job_id=None):
    """Who signs when nobody is set as the raiser's manager.

    The holders of the right to approve this kind of paper who rank above the
    person who raised it: somebody on the same site first (anyone not tied to
    particular sites counts as on every site), then the nearest rank, then
    whoever was set up first. None means nobody on the staff is above them,
    and the owner signs.
    """
    right = APPROVE_RIGHT.get(entity_type, "bills.approve")
    me = _employee(db, client_id, submitted_by)
    mine = role_rank(me) if me else 0
    my_sites = (employee_site_ids(db, me) if me else None) or set()
    if job_id:
        my_sites = set(my_sites) | {job_id}
    best = None
    for emp in holders_of(db, client_id, right, exclude={submitted_by}):
        rank = role_rank(emp)
        if rank <= mine or by_reporting_line_only(emp):
            continue
        theirs = employee_site_ids(db, emp)
        same_site = theirs is None or not my_sites or bool(theirs & my_sites)
        key = (0 if same_site else 1, rank, emp.id)
        if best is None or key < best[0]:
            best = (key, emp)
    return best[1] if best else None


def owner_label(db, client_id):
    client = by_id(db, models.DBClient, client_id)
    name = ((client.contact_name or "").strip() or (client.email or "").strip()) if client else ""
    return "%s (Master)" % name if name else "the Master"


def chain_rung(emp, db=None, client_id=None):
    """One step on the chain. No employee means the owner."""
    if emp is None:
        return {"employee_id": None, "level": "owner", "role": "owner",
                "name": owner_label(db, client_id)}
    return {"employee_id": emp.id, "level": emp.level or "",
            "role": emp.role or "employee", "name": employee_name(emp)}


BUDGET_RIGHT = "budgets.approve"


def budget_approver(db, client_id, exclude=()):
    """The MD: whoever on the staff signs budgets last, after the Master. None when nobody holds the right, and then
    the Master's signature is the last word, as before. The Master's own staff record (if any) is not counted - that is
    the Master."""
    for emp in holders_of(db, client_id, BUDGET_RIGHT, exclude=exclude):
        if (emp.permission_role or "").lower() != "owner":
            return emp
    return None


def budget_rungs(db, client_id, exclude=()):
    """The last steps for a budget: the Master, then the MD - or the Master alone when there is no MD."""
    md = budget_approver(db, client_id, exclude)
    return [chain_rung(None, db, client_id)] + ([chain_rung(md)] if md is not None else [])


def to_budget_approver(chain, db, client_id, exclude=()):
    """A chain whose last word on the budget is the MD's, after the Master's: the Master signs (added if the route had no
    Master step) and the MD signs last, so it reaches the MD only once the Master has approved it. Without an MD the
    Master's is the last signature."""
    md = budget_approver(db, client_id, exclude)
    out = [s for s in chain if md is None or s["employee_id"] != md.id]
    if not any(s["employee_id"] is None for s in out):
        out.append(chain_rung(None, db, client_id))
    elif out[-1]["employee_id"] is not None:
        # The Master's step last, so nobody signs after the Master but the MD.
        owner = next(s for s in out if s["employee_id"] is None)
        out = [s for s in out if s is not owner] + [owner]
    return out + ([chain_rung(md)] if md is not None else [])


def tell_owner_approval(db, client_id, doc, entity_type):
    kind = {"bill": "Bill", "purchase_order": "Purchase order", "work_order": "Work order",
            "invoice": "Invoice"}.get(entity_type, "A document")
    notify(db, client_id, "approval_needed",
           "%s %s is waiting for your approval" % (kind, getattr(doc, "number", "") or ""),
           "It is your turn to sign it.",
           view="approvals-view", ref_type=entity_type, ref_id=doc.id, severity="action")


def owner_signs_own(db, client_id, doc, entity_type, request, actor):
    """The owner raising paper with no staff record: approved as raised."""
    if doc.approval_status == "pending":
        raise HTTPException(status_code=409, detail="Already pending approval")
    if doc.approval_status == "approved":
        raise HTTPException(status_code=409, detail="Already approved")
    return finish_approval(db, client_id, doc, entity_type, None, request, actor,
                           "Approved: raised by the Master.")


def _party_of(doc):
    for attr in ("vendor_name", "supplier_name", "customer_name", "to_contact", "contact"):
        v = getattr(doc, attr, None)
        if v:
            return v
    return ""


def _person(db, emp_id):
    if not emp_id:
        return ""
    e = by_id(db, models.DBEmployee, emp_id)
    return employee_name(e) if e else ""


def _job_of(db, job_id):
    return by_id(db, models.DBJob, job_id)


def _row(kind, label, id, number, amount, **more):
    row = {"key": "%s:%s" % (kind, id), "kind": kind, "kind_label": label, "id": id,
           "number": number or "", "amount": money(amount or 0), "party": "", "project": "",
           "raised_by": "", "since": "", "what": "", "view": "", "pdf": "",
           "approve_label": "Approve", "reject_label": "Send back",
           "note_to_approve": False, "mine": True, "waiting_on": "", "warnings": [],
           # Whose desk it is on: an employee id, 0 for the Master, None when any holder of the right may decide it - and
           # then `not_for` is who may not, it being their own.
           "desk": None, "not_for": None, "signed_by": [],
           # Signed strictly in turn: the Master may send it back while it is with somebody else, not sign over them.
           "in_turn": False}
    row.update(more)
    return row


def _place(rows, step):
    """(which step this is, of how many), of those somebody signs: a step passed over or taken out is not counted."""
    live = [r for r in rows if r.status not in ("skipped", "cancelled")]
    return next((n for n, r in enumerate(live, 1) if r is step or r.id == step.id), 1), len(live)


def _step_words(rows, step):
    n, of = _place(rows, step) if step is not None else (1, 1)
    return "Step %d of %d." % (n, of) if of > 1 else ""


def _signed(db, rows):
    """Who has signed it so far, first to last, for whoever decides next."""
    return [owner_label(db, r.client_id) if r.approver_id is None else _person(db, r.approver_id) for r in rows if r.status == "approved"]


def _turn(db, kind, doc, emp):
    """Where a document stands on its route, for this person's inbox - None when it is not theirs to see yet. The Master sees
    everything, marked with whose turn it is."""
    from app.services import approval_steps as steps
    steps.ensure(db, kind, doc)
    step = steps.current(db, kind, doc)
    if emp is not None and (step is None or (step.approver_id != emp.id and not raised_by_owner(db, doc.client_id, emp.id))):
        return None
    rows = chain_rows(db, kind, doc.id)
    place = _place(rows, step) if step is not None else (1, 1)
    return {"signed": _signed(db, rows), "mine": emp is not None or step is None or step.approver_id is None,
            "desk": (step.approver_id or 0) if step is not None else 0,
            "with": steps.name_of(db, step) if step is not None else owner_label(db, doc.client_id),
            "step": " Step %d of %d." % place if place[1] > 1 else "",
            "last": place[0] == place[1]}


def approval_inbox(db, client, emp):
    """Everything waiting on this person to decide - or, for the owner,
    everything waiting on anybody, marked with whose it is."""
    items = []
    can = (lambda p: True) if emp is None else (lambda p: employee_can(emp, p))

    # 1. The reporting-line chain.
    q = db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.client_id == client.id,
        models.DBApprovalChain.status == "pending")
    if emp is not None:
        q = q.filter(models.DBApprovalChain.approver_id == emp.id)
    for s in q.order_by(models.DBApprovalChain.id).all():
        doc = approval_doc(db, s.entity_type, s.entity_id, client.id)
        if not doc or doc.approval_status != "pending" or (doc.current_approval_step or 0) != s.step:
            continue
        label, view = CHAIN_KIND.get(s.entity_type, (s.entity_type, ""))
        steps = chain_rows(db, s.entity_type, s.entity_id)
        items.append(_row(
            "step", label, s.id, getattr(doc, "number", "") or str(doc.id),
            getattr(doc, "total", None) or getattr(doc, "due", 0) or 0,
            party=_party_of(doc), project=job_label_for(db, getattr(doc, "job_id", None)),
            raised_by=_person(db, s.employee_id), since=s.created_at or "",
            what=((getattr(doc, "notes", "") or "")[:200]
                  + " - " + _step_words(steps, s)).strip(" -"),
            view=view, signed_by=_signed(db, steps), doc_type=s.entity_type, doc_id=doc.id,
            pdf=("/api/purchase-orders/%d/document.pdf" % doc.id) if s.entity_type == "purchase_order" else "",
            note_to_approve=True,
            mine=emp is not None or s.approver_id is None,
            desk=s.approver_id or 0,
            waiting_on=owner_label(db, client.id) if s.approver_id is None else _person(db, s.approver_id),
            warnings=(["More than the order it settles"] if bill_exceeds_its_order(db, doc, s.entity_type) else [])
                     + (["Billed ahead of the goods received"] if bill_held_for_goods(db, doc, s.entity_type) else [])
                     + (_po_warnings(doc) if s.entity_type == "purchase_order" else [])))

    # 2. Subcontract work orders waiting for approval (the MD's too, when one is past its budget).
    if can("subcontracts.approve") or can(BUDGET_RIGHT):
        waiting = db.query(models.DBSubcontractOrder).filter(
            models.DBSubcontractOrder.client_id == client.id,
            models.DBSubcontractOrder.status == "PROVISIONAL").order_by(models.DBSubcontractOrder.id).all()
        prime_chains(db, "subcontract_order", [o.id for o in waiting])
        prime(db, models.DBContractor, [o.contractor_id for o in waiting])
        prime(db, models.DBJob, [o.job_id for o in waiting])
        for o in waiting:
            ensure_wo_chain(db, client, o)
            step = wo_current_step(db, o)
            if emp is not None and (step is None or step.approver_id != emp.id):
                continue
            route = wo_chain_rows(db, o.id)
            con = by_id(db, models.DBContractor, o.contractor_id)
            job = _job_of(db, o.job_id)
            sent = db.query(models.DBSubcontractApproval).filter(
                models.DBSubcontractApproval.order_id == o.id,
                models.DBSubcontractApproval.action == "SUBMIT").order_by(
                models.DBSubcontractApproval.id.desc()).first()
            try:
                over = wo_budget_breaches(db, client, o)
            except Exception:
                over = []
            notes = ["Over the project allocation: " + "; ".join(over)] if over else []
            from app.services.subcontract_rules import boq_breaches, compliance_problems, tds_shortfall
            from app.services.subcontract_orders import wo_unconfirmed_budgets
            boq = boq_breaches(db, o)
            if boq:
                notes.append("Past the project BOQ: " + "; ".join(boq))
            short = tds_shortfall(db, o)
            if short:
                notes.append(short + " Only the Master can approve it so, with a reason.")
            papers = compliance_problems(db, client.id, o.contractor_id)
            if papers:
                notes.append("The contractor's papers: " + " ".join(papers) + " Only the Master can approve past this.")
            notes += wo_unconfirmed_budgets(db, o)
            over = over + boq
            notes += wo_revision_blockers(db, o)
            if o.supersedes_id:
                prev = db.query(models.DBSubcontractOrder).filter(
                    models.DBSubcontractOrder.id == o.supersedes_id).first()
                n_bills = db.query(models.DBSubBill).filter(
                    models.DBSubBill.order_id == o.supersedes_id,
                    models.DBSubBill.status != "CANCELLED").count()
                n_mb = db.query(models.DBSubMeasurement).filter(
                    models.DBSubMeasurement.order_id == o.supersedes_id).count()
                if prev and (n_bills or n_mb):
                    notes.append("Amends %s - its %d measurement%s and %d RA bill%s move to this order on approval"
                                 % (prev.wo_number, n_mb, "" if n_mb == 1 else "s",
                                    n_bills, "" if n_bills == 1 else "s"))
            if (o.over_budget_reason or "").strip():
                notes.append("Priced above the budget - the Master signs it too. Reason given: " + o.over_budget_reason.strip())
            items.append(_row(
                "subcontract_order", "Subcontract work order", o.id, o.wo_number, o.net_order_value or o.gross_amount,
                party=(("%s (%s)" % (con.company_name, con.vendor_code) if con.vendor_code else con.company_name) if con else ""),
                project=(("%s %s" % (job.number or "", job.name or "")).strip() if job else ""),
                raised_by=_person(db, o.submitted_by) or (sent.actor_name if sent else ""),
                since=(sent.created_at if sent else o.updated_at) or "",
                what=((o.subject or "")[:200] + " - " + _step_words(route, step)).strip(" -"),
                view="subcontracts-view", signed_by=_signed(db, route),
                pdf="/api/wo/orders/%d/document.pdf" % o.id,
                mine=emp is not None or step is None or step.approver_id is None, desk=(step.approver_id or 0) if step is not None else 0,
                waiting_on=wo_step_name(db, step),
                warnings=notes,
                overrun=bool(over), budget=wo_budget_summary(db, o)))

    # 3. RA bills to the client, waiting to be certified.
    if can("subcontracts.approve"):
        for b in db.query(models.DBRABill).filter(
                models.DBRABill.client_id == client.id,
                models.DBRABill.status == "SUBMITTED").order_by(models.DBRABill.id).all():
            turn = _turn(db, "ra_bill", b, emp)
            if turn is None:
                continue
            job = _job_of(db, b.job_id)
            past = [l.fg_code or "a line" for l in db.query(models.DBRABillLine).filter(
                models.DBRABillLine.ra_bill_id == b.id).all()
                    if qty3(l.measured_to_date) > qty3(l.ordered_qty) + 0.0001]
            items.append(_row(
                "ra_bill", "RA bill", b.id, b.number, b.this_bill,
                warnings=(["Claims past the ordered quantity on %s - no variation agreed for it yet"
                           % ", ".join(past[:5])] if past else []),
                party=(job.customer_name if job else "") or "",
                project=(("%s %s" % (job.number or "", job.name or "")).strip() if job else ""),
                raised_by=_person(db, b.submitted_by),
                since=getattr(b, "submitted_at", "") or getattr(b, "updated_at", "") or "",
                what="Work claimed this bill." + turn["step"], view="measurement-view", mine=turn["mine"], desk=turn["desk"], signed_by=turn["signed"], waiting_on=turn["with"],
                pdf="/api/ra-bills/%d/document.pdf" % b.id, approve_label="Certify" if turn["last"] else "Sign and pass on"))

    # 4. Subcontractor bills, climbing their route to be certified.
    if can("subcontracts.approve"):
        sent = db.query(models.DBSubBill).filter(
            models.DBSubBill.client_id == client.id,
            models.DBSubBill.status == "SUBMITTED").order_by(models.DBSubBill.id).all()
        prime_chains(db, "sub_bill", [b.id for b in sent])
        prime(db, models.DBContractor, [b.contractor_id for b in sent])
        prime(db, models.DBJob, [b.job_id for b in sent])
        prime(db, models.DBEmployee, [r.approver_id for b in sent for r in sub_bill_chain_rows(db, b.id)]
              + [b.submitted_by for b in sent])
        for b in sent:
            ensure_sub_bill_chain(db, b)
            step = sub_bill_current_step(db, b)
            if emp is not None and (step is None or step.approver_id != emp.id):
                continue
            route = sub_bill_chain_rows(db, b.id)
            con = by_id(db, models.DBContractor, b.contractor_id)
            job = _job_of(db, b.job_id)
            items.append(_row(
                "sub_bill", "Subcontractor bill", b.id, b.number, b.this_bill,
                party=(("%s (%s)" % (con.company_name, con.vendor_code) if con.vendor_code else con.company_name) if con else ""),
                project=(("%s %s" % (job.number or "", job.name or "")).strip() if job else ""),
                raised_by=getattr(b, "submitted_by_name", "") or "",
                since=getattr(b, "submitted_at", "") or getattr(b, "updated_at", "") or "",
                what=(("Net payable %s after deductions." % inr(b.net_payable or 0)) +
                     " " + _step_words(route, step)).strip(),
                view="subbills-view", signed_by=_signed(db, route), pdf="/api/sub-bills/%d/document.pdf" % b.id,
                scan=("/api/sub-bills/%d/hardcopy" % b.id) if b.scan_file_id else "",
                warnings=(["The hard copy says %s of work; this bill claims %s" % (inr(b.scan_amount), inr(b.this_bill))]
                          if b.scan_amount is not None and abs((b.this_bill or 0) - b.scan_amount) > 0.5 else []),
                mine=emp is not None or step is None or step.approver_id is None, desk=(step.approver_id or 0) if step is not None else 0,
                waiting_on=sub_bill_step_name(db, step),
                approve_label="Certify" if step is None or len(set(_place(route, step))) == 1 else "Sign and pass on"))

    # 4b. Sub contractors registered on site, waiting to be taken on.
    if can("subcontracts.approve"):
        for c in db.query(models.DBContractor).filter(
                models.DBContractor.client_id == client.id,
                models.DBContractor.registration_status == "PENDING").order_by(models.DBContractor.id).all():
            turn = _turn(db, "contractor", c, emp)
            if turn is None:
                continue
            items.append(_row(
                "contractor", "Sub contractor registration", c.id, c.vendor_code or c.company_name, 0,
                party=c.company_name or "", project=c.registered_project or "",
                raised_by=c.registered_by_name or "", since=c.created_at or "",
                what=", ".join(x for x in (c.nature_of_work or "", ("PAN " + c.pan) if c.pan else "PAN not given",
                                           ("GST " + c.gst_number) if c.gst_number else "") if x) + "." + turn["step"],
                view="vendors-view", mine=turn["mine"], desk=turn["desk"], signed_by=turn["signed"], waiting_on=turn["with"],
                approve_label="Approve" if turn["last"] else "Sign and pass on", pdf="/api/wo/contractors/%d/registration.pdf" % c.id,
                warnings=[w for w in (("No bank account on the form" if not c.bank_account else ""),
                                      ("The bank or tax details were changed and need approving" if c.details_changed_by else "")) if w]))

    # 4b. Variations to the BOQ, climbing their route.
    if can("subcontracts.approve"):
        sent = db.query(models.DBBoqVariation).filter(
            models.DBBoqVariation.client_id == client.id, models.DBBoqVariation.status == "SUBMITTED").order_by(models.DBBoqVariation.id).all()
        prime_chains(db, "boq_variation", [v.id for v in sent])
        for v in sent:
            step = bv_current_step(db, v)
            if emp is not None and (step is None or step.approver_id != emp.id):
                continue
            job = _job_of(db, v.job_id)
            items.append(_row(
                "boq_variation", "BOQ extra items & changes", v.id, v.number, v.value,
                party=(job.customer_name if job else "") or "",
                project=(("%s %s" % (job.number or "", job.name or "")).strip() if job else ""),
                raised_by=v.raised_by_name or "", since=v.updated_at or "", what=(v.reason or "")[:200], view="boq-view",
                doc_type="boq_variation", doc_id=v.boq_id,
                mine=emp is not None or step is None or step.approver_id is None, desk=(step.approver_id or 0) if step is not None else 0,
                waiting_on=sub_bill_step_name(db, step)))

    # 5. Variations waiting to be agreed.
    if can("subcontracts.approve"):
        for v in db.query(models.DBVariationOrder).filter(
                models.DBVariationOrder.client_id == client.id,
                models.DBVariationOrder.status == "SUBMITTED").order_by(models.DBVariationOrder.id).all():
            turn = _turn(db, "variation", v, emp)
            if turn is None:
                continue
            job = _job_of(db, v.job_id)
            items.append(_row(
                "variation", "Variation", v.id, v.number, v.value,
                party=(job.customer_name if job else "") or "",
                project=(("%s %s" % (job.number or "", job.name or "")).strip() if job else ""),
                raised_by=v.raised_by_name or "", since=getattr(v, "updated_at", "") or "",
                what=(getattr(v, "description", "") or getattr(v, "reason", "") or "")[:200] + turn["step"],
                view="measurement-view", mine=turn["mine"], desk=turn["desk"], signed_by=turn["signed"], waiting_on=turn["with"],
                approve_label="Approve" if turn["last"] else "Sign and pass on"))

    # 5b. Contractors' retention raised by staff, waiting for a second signature before it is owed.
    if can("retention.certify"):
        from app.services.subcontract_billing import release_dict
        for r in db.query(models.DBRetentionRelease).filter(
                models.DBRetentionRelease.client_id == client.id, models.DBRetentionRelease.side == "contractor",
                models.DBRetentionRelease.status == "SUBMITTED").order_by(models.DBRetentionRelease.id).all():
            turn = _turn(db, "retention_release", r, emp)
            if turn is None:
                continue
            d = release_dict(db, r)
            items.append(_row(
                "retention_release", "Retention release", r.id, r.number, r.net_amount,
                party=d["party"], project=d["project"], raised_by=r.created_by_name or "",
                since=r.created_at or "", what="%s on %s." % (r.stage or "Release", d["order_number"]) + turn["step"],
                view="money-view", mine=turn["mine"], desk=turn["desk"], signed_by=turn["signed"], waiting_on=turn["with"],
                approve_label="Certify" if turn["last"] else "Sign and pass on", reject_label="Cancel", note_to_approve=False,
                warnings=[r.override_note] if r.override_note else []))

    # 5c. Payments waiting to be checked (the accounts head) or released (the MD, over the limit).
    from app.services.payment_requests import can_check, can_release
    stages = [s for s, ok in (("PENDING", can_check(emp)), ("AWAITING_MD", can_release(emp))) if ok]
    if stages:
        for pr in db.query(models.DBPaymentRequest).filter(
                models.DBPaymentRequest.client_id == client.id,
                models.DBPaymentRequest.status.in_(stages)).order_by(models.DBPaymentRequest.id).all():
            if emp is not None and pr.requested_by == emp.id:
                continue
            against = pr.doc_number or pr.head or ("advance on account" if pr.doc_type == "on_account" else "")
            items.append(_row(
                "payment_request", "Payment" + (" (MD)" if pr.status == "AWAITING_MD" else ""), pr.id, pr.number,
                pr.amount, party=pr.party_name or "", project=job_label_for(db, pr.job_id),
                raised_by=pr.requested_by_name or "", since=pr.requested_at or "",
                what=("For %s" % against if against else "") + ((". " + pr.note) if pr.note else "")
                     + ((". Checked by %s" % pr.checked_by_name) if pr.checked_by_name else ""),
                view="payments-view", not_for=pr.requested_by, stage=pr.status, approve_label="Release" if pr.status == "AWAITING_MD" else "Approve",
                note_to_approve=False))

    # 5d. Money spent out of a site's cash box, waiting on accounts to check it.
    from app.services.site_cash import can_manage as manages_cash
    if manages_cash(emp):
        for x in db.query(models.DBSiteCashExpense).filter(
                models.DBSiteCashExpense.client_id == client.id,
                models.DBSiteCashExpense.status == "SUBMITTED").order_by(models.DBSiteCashExpense.id).all():
            if emp is not None and x.submitted_by == emp.id:
                continue
            items.append(_row(
                "site_cash", "Site cash", x.id, x.number, x.amount, party=x.paid_to or "",
                project=job_label_for(db, x.job_id), raised_by=x.submitted_by_name or "", since=x.submitted_at or "",
                what="%s, spent %s%s" % (x.head, x.spent_on, (". " + x.note) if x.note else ""),
                view="sitecash-view", not_for=x.submitted_by, approve_label="Accept", note_to_approve=False))

    # 5d2. Store issues taking steel past the BBS allowance: the Master's or the BBS engineer's to decide.
    if emp is None or can(ANYBODY_DECIDES["steel_issue"]):
        from app.models.store_core import DocStatus as _DS
        from app.models.store_outward import DBStoreIssue
        from app.services.store_outward import steel_over
        for iss in db.query(DBStoreIssue).filter(DBStoreIssue.client_id == client.id, DBStoreIssue.status == _DS.SUBMITTED.value).order_by(DBStoreIssue.id).all():
            over = steel_over(db, client.id, iss)
            if not over:
                continue
            items.append(_row(
                "steel_issue", "Steel over BBS", iss.id, iss.number, 0, party=iss.holder_name or "", project=job_label_for(db, iss.project_id),
                raised_by=iss.created_by_name or "", since=iss.created_at.isoformat(timespec="seconds") if iss.created_at else "",
                what="; ".join(over)[:300], view="store-issue-view", approve_label="Approve the steel", reject_label="Refuse",
                note_to_approve=True))

    # 5d3. Store issues of free material to a contractor past what its norms allow for the work ordered: the Master's to decide,
    # or whoever the Master gave "Approve free-issue material past its allowance".
    if emp is None or can(ANYBODY_DECIDES["free_issue"]):
        from app.models.store_core import DocStatus as _DS2
        from app.models.store_outward import FREE_PENDING, DBStoreFreeIssueRequest, DBStoreIssue as _Iss
        from app.services.free_issue_allowance import request_dict
        waiting = {}
        for fr in db.query(DBStoreFreeIssueRequest).filter(DBStoreFreeIssueRequest.client_id == client.id, DBStoreFreeIssueRequest.status == FREE_PENDING).order_by(DBStoreFreeIssueRequest.id).all():
            waiting.setdefault(fr.issue_id, []).append(request_dict(db, fr))
        for iss in db.query(_Iss).filter(_Iss.id.in_(list(waiting) or [0]), _Iss.status.in_((_DS2.SUBMITTED.value, _DS2.APPROVED.value))).order_by(_Iss.id).all():
            asked = waiting[iss.id]
            items.append(_row(
                "free_issue", "Free issue over allowance", iss.id, iss.number, 0, party=asked[0]["subcontractor"] or iss.holder_name or "", project=job_label_for(db, iss.project_id),
                raised_by=asked[0]["requested_by"], since=asked[0]["requested_at"],
                what="; ".join("%s: %s %s asked, %s permitted, %s over%s" % (a["item_name"], a["requested_qty"], "", a["permitted_qty"], a["excess_qty"], (" - " + a["reason"]) if a["reason"] else "") for a in asked)[:300],
                view="store-issue-view", approve_label="Approve the extra", reject_label="Refuse", note_to_approve=True))

    # 5e. Staff expense claims, waiting on accounts.
    if manages_cash(emp):
        from app.services.payouts import DBExpenseClaim
        for c in db.query(DBExpenseClaim).filter(DBExpenseClaim.client_id == client.id, DBExpenseClaim.status == "SUBMITTED").order_by(DBExpenseClaim.id).all():
            if emp is not None and c.employee_id == emp.id:
                continue
            items.append(_row(
                "expense_claim", "Expense claim", c.id, c.number, c.amount, party=c.employee_name, project=job_label_for(db, c.job_id),
                raised_by=c.employee_name, since=c.submitted_at or "", what="%s, spent %s: %s" % (c.head, c.spent_on, (c.description or "")[:150]),
                view="claims-view", not_for=c.employee_id, note_to_approve=False))

    # 6. Leave.
    if can(ANYBODY_DECIDES["leave"]):
        q = db.query(models.DBLeaveRequest).filter(
            models.DBLeaveRequest.client_id == client.id,
            models.DBLeaveRequest.status == "pending")
        if emp is not None:
            q = q.filter(models.DBLeaveRequest.employee_id != emp.id)
            if not employee_can(emp, "people.manage"):
                team = [e.id for e in db.query(models.DBEmployee.id).filter(
                    models.DBEmployee.client_id == client.id,
                    models.DBEmployee.reports_to == emp.id).all()]
                q = q.filter(models.DBLeaveRequest.employee_id.in_(team or [0]))
        for lv in q.order_by(models.DBLeaveRequest.id).all():
            who = _person(db, lv.employee_id)
            items.append(_row(
                "leave", "Leave", lv.id, "Leave", 0, party=who, raised_by=who,
                since=lv.created_at or "",
                what="%s leave, %s to %s (%g day%s)%s" % (
                    (lv.leave_type or "").title(), lv.start_date, lv.end_date, lv.days or 0,
                    "" if (lv.days or 0) == 1 else "s", (": " + lv.reason) if lv.reason else ""),
                view="leave-view", not_for=lv.employee_id))

    # Journal vouchers: the Master's to approve, or whoever holds journals.approve.
    if emp is None or can(ANYBODY_DECIDES["journal"]):
        from app.services.journals import DBJournal, lines_of
        pending = db.query(DBJournal).filter(DBJournal.client_id == client.id, DBJournal.status == "PENDING").order_by(DBJournal.id).all()
        lines = lines_of(db, [j.id for j in pending])
        for j in pending:
            ls = lines.get(j.id, [])
            parties = sorted({l.party_name for l in ls if l.kind == "party" and l.party_name})
            items.append(_row(
                "journal", "Journal voucher", j.id, j.number, sum(l.debit or 0 for l in ls),
                party=", ".join(parties)[:120], project=job_label_for(db, next((l.job_id for l in ls if l.job_id), None)),
                raised_by=j.raised_by_name or "", since=j.raised_at or "", what=(j.narration or "")[:200],
                view="journal", pdf="/api/journals/%d/voucher.pdf" % j.id, waiting_on="the Master"))

    # A project's whole budget, on its way through the HO Coordinator, the Master and the MD. Read from the turn itself:
    # whoever's step it is holds the right.
    from app.services.budget_approval import inbox_rows
    items += inbox_rows(db, client, emp, _row, _turn)

    # 7. Phones waiting to be approved for clock-in: the Master's, or whoever holds devices.approve.
    if emp is None or can(ANYBODY_DECIDES["device"]):
        from app.services import device_clock
        items += device_clock.inbox_rows(db, client.id, _row)

    items.sort(key=lambda r: (not r["mine"], r["since"] or ""))
    return items


def wo_owner_signs(db, client_id):
    return (tenant_setting(db, client_id, WO_OWNER_SIGNS_KEY, "1") or "1") != "0"


def _access(emp):
    return (getattr(emp, "permission_role", "") or "").lower()


def holds_post(emp, post):
    """2 when they are named to this head office post by designation (Reporting role), 1 when they only have its access, 0
    when neither. Two people can have the HO Coordinator's access - the Coordinator and the HO Planning Head - and the
    papers are the Coordinator's."""
    if _access(emp) == "owner":
        return 0
    if (emp.role or "").lower() == {"ho_coordinator": "coordinator"}.get(post, post):
        return 2
    return 1 if _access(emp) == post else 0


def chosen_coordinator(db, client_id):
    """The id of the HO Coordinator the Master chose, or None."""
    value = tenant_setting(db, client_id, HO_COORDINATOR_KEY, "") or ""
    return int(value) if str(value).isdigit() else None


def coordinator_of(db, client_id, people, bosses=(), nearness=lambda e: e.id):
    """Who signs after HO QS: the one the Master chose while they can sign, else whoever holds the post."""
    chosen = chosen_coordinator(db, client_id)
    return next((e for e in people if e.id == chosen), None) or at_head_office(people, "ho_coordinator", bosses, nearness)


def at_head_office(people, post, bosses=(), nearness=lambda e: e.id):
    """Whoever holds this post: by designation first, then the sender's own manager, then the nearest to the site."""
    line = [e.id for e in bosses]
    return min((e for e in people if holds_post(e, post)),
               key=lambda e: (-holds_post(e, post), e.id not in line, nearness(e)), default=None)


def hierarchy_chain(db, client_id, submitter_id, right, job_id=None, owner_signs=True, kind=""):
    """The approvers a paper passes through, first to last. A workflow the Master drew for this `kind` of paper or this
    sender (services/approval_flows.py) says who they are; without one:

    With an HO QS on the staff, everything raised below them goes up to the project manager, from there to HO QS, and from
    HO QS to the HO Coordinator only - and then the Master, where the Master signs. What HO QS raises never goes down to a
    project manager: it goes straight to the HO Coordinator. With no coordinator, the ranks above HO QS sign instead.
    Anybody else's paper (raised above HO QS, or in a company with none) goes to their own manager, then one person at
    each rank above."""
    me = _employee(db, client_id, submitter_id)
    bosses, seen = [], {submitter_id} if submitter_id else set()
    if me:
        for rung in build_approval_chain(me.id, client_id, db):
            boss = _employee(db, client_id, rung["employee_id"])
            if boss and boss.id not in seen and employee_can(boss, right):
                bosses.append(boss)
                seen.add(boss.id)
    sites = (employee_site_ids(db, me) if me else None) or set()
    if job_id:
        sites = set(sites) | {job_id}
    job = by_id(db, models.DBJob, job_id) if job_id else None
    others = holders_of(db, client_id, right, exclude=seen)

    def nearness(emp):
        theirs = employee_site_ids(db, emp)
        same = theirs is None or not sites or bool(theirs & sites)
        # The project's own manager first, then somebody put on this site by name, then somebody on every site.
        return (0 if job is not None and job.manager_id == emp.id else 1 if theirs and job_id in theirs else 2 if same else 3, emp.id)

    chosen = chosen_coordinator(db, client_id)

    def of_head_office(emp):
        return holds_post(emp, "ho_qs") or holds_post(emp, "ho_coordinator") or emp.id == chosen

    def one_at_each_rank(above, below=None):
        ranks = {}
        for emp in others:
            rank = role_rank(emp)
            if rank > above and (below is None or rank < below) and not by_reporting_line_only(emp) and not (below and of_head_office(emp)):
                ranks.setdefault(rank, []).append(emp)
        return [min(ranks[r], key=nearness) for r in sorted(ranks)]

    mine = role_rank(me) if me else 0
    from_ho_qs = me is not None and holds_post(me, "ho_qs") > 0
    from_coordinator = me is not None and (me.id == chosen or holds_post(me, "ho_coordinator") > 0)
    ho_qs = None if from_ho_qs or from_coordinator or mine >= HO_QS_RANK else at_head_office(bosses + others, "ho_qs", bosses, nearness)
    flow = approval_flows.flow_for(db, client_id, kind, submitter_id)
    if flow is not None:
        chain = approval_flows.signers(db, client_id, flow, me, bosses + others, bosses, nearness)
    elif from_ho_qs or ho_qs is not None:
        chain = []
        if ho_qs is not None:
            chain = [e for e in bosses if role_rank(e) < HO_QS_RANK and not of_head_office(e)]
            chain += one_at_each_rank(max([mine] + [role_rank(e) for e in chain]), HO_QS_RANK) + [ho_qs]
        coordinator = coordinator_of(db, client_id, [e for e in bosses + others if e is not ho_qs], bosses, nearness)
        if coordinator is not None:
            chain.append(coordinator)
        else:
            over = [e for e in bosses if role_rank(e) > HO_QS_RANK]
            chain += over + one_at_each_rank(max([HO_QS_RANK] + [role_rank(e) for e in over]))
    else:
        # A coordinator signs here only because somebody reports to them: their rank does not lift the floor.
        chain = bosses + one_at_each_rank(max([mine] + [role_rank(e) for e in bosses if not by_reporting_line_only(e)]))
    rungs = [chain_rung(e) for e in chain]
    if owner_signs and not (submitter_id and raised_by_owner(db, client_id, submitter_id)):
        rungs.append(chain_rung(None, db, client_id))
    return rungs


# "2": done again, for the papers that had reached the Master without the HO Coordinator.
HEAD_OFFICE_ORDER = "head_office_order_2:%d"


def _right_for(kind):
    return "retention.certify" if kind == "retention_release" else APPROVE_RIGHT.get(kind, "subcontracts.approve")


def redraw_waiting_routes(db, client_id, again=False, only=None):
    """Once for a company that has both an HO QS and an HO Coordinator: every paper still waiting for approval takes the
    order project manager, HO QS, HO Coordinator (what HO QS sent: the coordinator only). Signatures already given stay and
    are not asked for again; the Master's, the MD's and finance's steps stay last, as they were. One waiting on the Master that
    somebody in the order has not signed goes back to them first. Until the company has both
    people it is left alone, and looked at again at the next start. `again`: the Master has chosen another coordinator, so it
    is done afresh. `only`: (kind, sender) of a workflow just drawn, "" and 0 for all of them - just its papers, whoever the
    company has. Returns how many papers changed."""
    mark = {"n": HEAD_OFFICE_ORDER % client_id}
    done = db.execute(text("SELECT 1 FROM data_fixes WHERE name = :n"), mark).fetchone()
    if done and not again and only is None:
        return 0
    staff = holders_of(db, client_id, "subcontracts.approve")
    if only is None and not (at_head_office(staff, "ho_qs") and coordinator_of(db, client_id, staff)):
        return 0
    C = models.DBApprovalChain
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    waiting = db.query(C.entity_type, C.entity_id).filter(
        C.client_id == client_id, C.status == "pending", C.entity_type != "project_budget").distinct().all()
    changed, told = 0, {}
    for kind, paper_id in waiting:
        rows = db.query(C).filter(C.client_id == client_id, C.entity_type == kind, C.entity_id == paper_id).order_by(C.step, C.id).all()
        doc, barred = _waiting_doc(db, client_id, kind, paper_id)
        if doc is None:
            continue
        sender = next((r.employee_id for r in rows if r.employee_id), None)
        if kind == "subcontract_order":
            sender = wo_sender(db, doc, sender)
        elif sender is None:
            continue
        if only is not None and ((only[0] and only[0] != kind) or (only[1] and only[1] != sender)):
            continue
        right = _right_for(kind)
        target = [step["employee_id"] for step in hierarchy_chain(db, client_id, sender, right, getattr(doc, "job_id", None), owner_signs=False, kind=kind)
                  if step["employee_id"] not in barred]
        signed = [r.approver_id for r in rows if r.status == "approved" and r.approver_id]
        passed = max((target.index(a) + 1 for a in signed if a in target), default=0)
        target = [a for a in target[passed:] if a not in signed]
        pending = [r for r in rows if r.status == "pending"]

        def kept_last(row):
            emp = by_id(db, models.DBEmployee, row.approver_id) if row.approver_id else None
            return row.approver_id is None or (row.approver_id not in target and emp is not None and (
                employee_can(emp, "bills.pay") or employee_can(emp, BUDGET_RIGHT)))
        if kept_last(pending[0]) and (pending[0].approver_id is not None or not target or raised_by_owner(db, client_id, sender)):
            continue                                        # with the MD or finance, or the Master's own, or signed by all before the Master
        last = [r for r in pending if kept_last(r)]
        climbing = [r for r in pending if r not in last]
        if [r.approver_id for r in climbing] == target or not (target or last):
            continue
        first_was = pending[0].approver_id
        for row in climbing[len(target):]:
            row.status, row.notes, row.decided_at = "skipped", "The approval order was changed", now
        # The steps are numbered afresh after the last one decided, so they still run in order.
        step = max([r.step or 0 for r in rows if r not in pending], default=0)
        first_step = step + 1
        for n, who in enumerate(target):
            emp = by_id(db, models.DBEmployee, who)
            if n < len(climbing):
                row = climbing[n]
            else:
                row = C(client_id=client_id, entity_type=kind, entity_id=paper_id, employee_id=rows[0].employee_id, status="pending", created_at=now)
                db.add(row)
            step += 1
            row.approver_id, row.level, row.step = who, (emp.level or "") if emp else "", step
        for row in last + climbing[len(target):]:
            step += 1
            row.step = step
        if kind in APPROVAL_MODELS:
            doc.current_approval_step = first_step
        first = target[0] if target else last[0].approver_id
        if first and first != first_was:
            told[first] = told.get(first, 0) + 1
        changed += 1
    db.flush()
    if not done and only is None:
        db.execute(text("INSERT INTO data_fixes (name) VALUES (:n)"), mark)
    db.commit()
    for emp_id, n in told.items():
        notify_employee(db, client_id, emp_id, "Approval needed",
                        "%d paper%s now wait%s for your approval." % (n, "" if n == 1 else "s", "s" if n == 1 else ""), link="/next/approvals")
    db.commit()
    return changed


def _waiting_doc(db, client_id, kind, paper_id):
    """(the paper, who may not sign it) - None unless it is still waiting for approval."""
    from app.services import approval_steps
    if kind in APPROVAL_MODELS:
        doc = approval_doc(db, kind, paper_id, client_id)
        return (doc, {doc.submitted_by}) if doc is not None and doc.approval_status == "pending" else (None, set())
    if kind in approval_steps.KINDS:
        doc = by_id(db, approval_steps.KINDS[kind].model, paper_id)
        return (doc, approval_steps.KINDS[kind].barred(doc)) if doc is not None and approval_steps.is_waiting(kind, doc) else (None, set())
    model, status = {"subcontract_order": (models.DBSubcontractOrder, "PROVISIONAL"), "sub_bill": (models.DBSubBill, "SUBMITTED"),
                     "boq_variation": (models.DBBoqVariation, "SUBMITTED")}.get(kind, (None, ""))
    doc = by_id(db, model, paper_id) if model else None
    return (doc, set()) if doc is not None and (doc.status or "") == status else (None, set())


def redraw_waiting_routes_all():
    from app.db import SessionLocal
    with SessionLocal() as db:
        db.execute(text("CREATE TABLE IF NOT EXISTS data_fixes (name VARCHAR PRIMARY KEY)"))
        db.commit()
        for (client_id,) in db.query(models.DBClient.id).all():
            redraw_waiting_routes(db, client_id)


# Names this module only needs once it is running. They come from modules that in turn need this one,
# so they are imported last, after everything above has been defined.
from app.core.notifications import notify, notify_employee
from app.services import approval_flows
from app.services.boq import bv_current_step
from app.services.hr import employee_name, employee_site_ids
from app.services.projects import job_label_for
from app.services.subcontract_billing import (
    ensure_sub_bill_chain,
    sub_bill_chain_rows,
    sub_bill_current_step,
    sub_bill_step_name,
)
from app.services.subcontract_orders import (
    ensure_wo_chain,
    wo_budget_breaches,
    wo_budget_summary,
    wo_chain_rows,
    wo_current_step,
    wo_revision_blockers,
    wo_sender,
    wo_step_name,
)
