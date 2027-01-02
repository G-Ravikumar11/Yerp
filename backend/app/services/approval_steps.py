"""The steps of the paper that used to be anybody's to decide.

A sub contractor's registration, an RA bill to the client, a variation and a contractor's retention were each decided by
whoever held the right and pressed first, and showed as waiting on the Master the moment they were sent. They climb the same
route a work order does now: the manager set for whoever sent it, then one person at each rank above, then the Master, last
and always. Each signs in turn and is told only when it is their turn.

* Nobody signs their own paper, and nobody signs a registration whose bank or tax details they changed.
* An approver who has left, or no longer holds the right, is passed over rather than left to block it.
* The Master may sign at any point, and that is the last word. A colleague signed in as the company is not the Master.
* Paper sent before it had a route gets one the first time anybody looks for it.

A project's budget is signed strictly in turn (`in_turn`): its steps are fixed posts, each with its own right, the Master
signs only when it reaches them, and whoever now holds the post signs for one who has left (services/budget_approval.py).

The route is kept in approval_chains, like every other.
"""
from datetime import datetime

from fastapi import HTTPException

from app import models
from app.constants.approvals import GONE_STATUSES
from app.core.permissions import employee_can
from app.core.queries import by_id, chain_rows, forget_chain, prime_chains


class Kind:
    def __init__(self, model, label, waiting, right, verb, status="status", submitter=None, number="number", barred=None, alert="", view="",
                 in_turn=False, right_at=None, successor=None):
        self.model, self.label, self.waiting, self.right, self.verb, self.status = model, label, waiting, right, verb, status
        self.submitter = submitter or (lambda d: d.submitted_by)
        self.number = lambda d: getattr(d, number, "") or ""
        self.barred = barred or (lambda d: set())
        self.alert, self.view = alert, view
        self.in_turn = in_turn
        self.right_at = right_at or (lambda row: right)     # the right a step is signed with
        self.successor = successor or (lambda db, row, doc: None)


def changers(con):
    """Who has changed the contractor's bank or tax details since they were last approved."""
    ids = {int(x) for x in (con.details_changers or "").split(",") if x.strip().isdigit()}
    return ids | ({con.details_changed_by} if con.details_changed_by else set())


def _contractor_barred(con):
    return changers(con) | ({con.registered_by} if con.registered_by else set())


KINDS = {
    "contractor": Kind(models.DBContractor, "Sub contractor registration", "PENDING", "subcontracts.approve", "approve",
                       status="registration_status", submitter=lambda c: c.details_changed_by or c.registered_by,
                       number="company_name", barred=_contractor_barred, alert="contractor_registered", view="approvals-view"),
    "ra_bill": Kind(models.DBRABill, "RA bill", "SUBMITTED", "subcontracts.approve", "certify",
                    alert="ra_bill_submitted", view="measurement-view"),
    "variation": Kind(models.DBVariationOrder, "Variation", "SUBMITTED", "subcontracts.approve", "approve",
                      submitter=lambda v: v.raised_by, alert="variation_submitted", view="measurement-view"),
    "retention_release": Kind(models.DBRetentionRelease, "Retention release", "SUBMITTED", "retention.certify", "certify",
                              submitter=lambda r: r.raised_by, alert="retention_submitted", view="money-view"),
    "project_budget": Kind(models.DBBoqBudget, "Project budget", "SUBMITTED", "budgets.approve", "approve",
                           alert="budget_submitted", view="approvals-view", in_turn=True,
                           right_at=lambda row: budget_approval.right_at(row),
                           successor=lambda db, row, doc: budget_approval.successor(db, row, doc)),
}


def is_waiting(kind, doc):
    return (getattr(doc, KINDS[kind].status) or "") == KINDS[kind].waiting


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def forget(db, kind, doc_id):
    """The document's route goes with it, or an id used again would find somebody else's."""
    forget_chain(db, kind, doc_id)
    db.query(models.DBApprovalChain).filter(models.DBApprovalChain.entity_type == kind,
                                            models.DBApprovalChain.entity_id == doc_id).delete(synchronize_session=False)


def route_plan(db, kind, client_id, submitter_id, job_id=None, barred=()):
    """Who signs one of these this person sends, first to last. The organization chart reads it too."""
    rungs = []
    if submitter_id and not raised_by_owner(db, client_id, submitter_id):
        rungs = [r for r in hierarchy_chain(db, client_id, submitter_id, KINDS[kind].right, job_id, owner_signs=False, kind=kind)
                 if r["employee_id"] not in barred]
    return rungs + [chain_rung(None, db, client_id)]


def start(db, kind, doc, submitter_id, rungs=None):
    """The route fixed as it is sent: the hierarchy above whoever sent it, and the Master last - or the steps given."""
    k = KINDS[kind]
    forget(db, kind, doc.id)
    if rungs is None:
        rungs = route_plan(db, kind, doc.client_id, submitter_id, getattr(doc, "job_id", None), {b for b in k.barred(doc) if b})
    for i, rung in enumerate(rungs, 1):
        db.add(models.DBApprovalChain(client_id=doc.client_id, entity_type=kind, entity_id=doc.id, employee_id=submitter_id,
                                      approver_id=rung["employee_id"], level=rung["level"], step=i, status="pending", created_at=_now()))
    db.flush()
    forget_chain(db, kind, doc.id)
    return current(db, kind, doc)


def ensure(db, kind, doc):
    if KINDS[kind].in_turn:
        return                                              # always sent with its route; nobody left on it is the Master's
    if is_waiting(kind, doc) and not any(r.status == "pending" for r in chain_rows(db, kind, doc.id)):
        start(db, kind, doc, KINDS[kind].submitter(doc))


def _able(db, kind, row, doc):
    emp = by_id(db, models.DBEmployee, row.approver_id)
    return (emp is not None and (emp.status or "active") not in GONE_STATUSES and employee_can(emp, KINDS[kind].right_at(row))
            and row.approver_id not in KINDS[kind].barred(doc))


def _signer(db, kind, row, doc):
    """Who signs this step now: the person it was sent to, or whoever has taken their post. None when nobody can."""
    return row.approver_id if _able(db, kind, row, doc) else KINDS[kind].successor(db, row, doc)


def current(db, kind, doc):
    """The step it waits at, passing over whoever can no longer sign it."""
    for row in chain_rows(db, kind, doc.id):
        if row.status != "pending":
            continue
        if row.approver_id is None:
            return row
        signer = _signer(db, kind, row, doc)
        if signer is not None:
            row.approver_id = signer
            return row
        row.status, row.notes, row.decided_at = "skipped", "No longer able to sign it", _now()
    return None


def waits_with(db, kind, doc):
    """(who it waits with, by name; their employee id, None for the Master) - read only, without giving it a route."""
    if not is_waiting(kind, doc):
        return "", None
    for row in chain_rows(db, kind, doc.id):
        if row.status != "pending":
            continue
        if row.approver_id is None:
            return owner_label(db, row.client_id), None
        signer = _signer(db, kind, row, doc)
        if signer is not None:
            return _person(db, signer), signer
    return owner_label(db, doc.client_id), None


def with_master(db, kind, docs):
    """Of these, the ones that are the Master's to decide now."""
    prime_chains(db, kind, [d.id for d in docs])
    return [d for d in docs if waits_with(db, kind, d)[1] is None]


def name_of(db, row):
    return owner_label(db, row.client_id) if row.approver_id is None else _person(db, row.approver_id)


def decide(db, kind, doc, actor_id, actor_name, approve, comments=""):
    """One decision on a document climbing its route; `actor_id` None is the Master. True when it was the last signature."""
    k = KINDS[kind]
    ensure(db, kind, doc)
    step = current(db, kind, doc)
    number, waiting = k.number(doc) or k.label, (name_of(db, step) if step is not None else "the Master")
    rows = chain_rows(db, kind, doc.id)
    if actor_id is not None and raised_by_owner(db, doc.client_id, actor_id):
        actor_id = None                                 # the Master, signed in on their own staff record
    if actor_id is not None:
        if approve and (actor_id in k.barred(doc) or actor_id == k.submitter(doc) or any(r.employee_id == actor_id for r in rows)):
            raise HTTPException(403, "You sent %s, so somebody else has to %s it. It is waiting with %s." % (number, k.verb, waiting))
        if step is None or step.approver_id != actor_id:
            later = any(r.approver_id == actor_id and r.status == "pending" for r in rows)
            raise HTTPException(403, "%s is waiting with %s.%s" % (
                number, waiting, " It comes to you after that." if later else " It is not on your list to %s." % k.verb))
    note = (comments or "").strip()
    if k.in_turn and actor_id is None and step is not None and step.approver_id is not None:
        if approve:
            yours = any(r.approver_id is None and r.status == "pending" for r in rows)
            raise HTTPException(409, "%s is waiting with %s. %s" % (number, waiting, "It comes to you after that." if yours
                                                                    else "Yours is not the signature it needs now."))
        step = None                                         # called back by the Master before that person's turn was taken
    if not approve:
        for row in rows:
            if row.status == "pending":
                row.status, row.notes, row.decided_at = ("rejected", note, _now()) if step is not None and row.id == step.id else ("cancelled", row.notes, row.decided_at)
        db.flush()
        return False
    if actor_id is None and not (k.in_turn and step is not None):
        for row in rows:
            if row.status == "pending":
                row.status, row.notes, row.decided_at = (
                    ("approved", note, _now()) if row.approver_id is None else ("skipped", "Signed over by the Master", _now()))
        db.flush()
        return True
    step.status, step.notes, step.decided_at = "approved", note, _now()
    db.flush()
    return current(db, kind, doc) is None


def tell(db, kind, doc, what, signed_by=""):
    """Put it in front of whoever's turn it is, and nobody else. Commits: called once what was decided is saved."""
    step = current(db, kind, doc)
    if step is None:
        return None
    k = KINDS[kind]
    title = "%s waiting for you: %s" % (k.label, k.number(doc))
    body = what + (" Signed by %s and now with you." % signed_by if signed_by else "")
    if step.approver_id:
        notify_employee(db, doc.client_id, step.approver_id, title[:200], body[:500], link="/next/approvals")
        db.commit()
    else:
        notify(db, doc.client_id, k.alert, title, body, view=k.view, ref_type=kind, ref_id=doc.id, severity="action")
    return step


def route(db, kind, doc):
    """The route as a screen shows it: who, in what order, and where it is."""
    rows = chain_rows(db, kind, doc.id)
    at = next((r.id for r in rows if r.status == "pending"), None) if is_waiting(kind, doc) else None
    return [{"step": r.step, "name": name_of(db, r), "owner": r.approver_id is None, "status": "waiting" if r.id == at else r.status,
             "notes": r.notes or "", "decided_at": r.decided_at or ""} for r in rows]


# Names this module only needs once it is running. They come from modules that in turn need this one,
# so they are imported last, after everything above has been defined.
from app.core.notifications import notify, notify_employee
from app.services import budget_approval
from app.services.approvals import _person, chain_rung, hierarchy_chain, owner_label, raised_by_owner
