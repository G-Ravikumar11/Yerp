"""A project's whole budget, prepared, sent and approved as one.

    being prepared -> sent -> HO Coordinator -> Master -> MD -> approved
                        ^           any of them sends it back, with a reason
                        +-----------------------+

* Whoever may edit budgets (HO QS) prepares it line by line; every save is kept as a draft and nobody is asked anything.
* The whole project's budget is sent at once. Lines not budgeted yet do not stop it: how many are left is said before it is
  sent and shown to everybody who signs. Nothing budgeted at all cannot be sent.
* It is signed strictly in turn. The Master does not sign over the HO Coordinator or in the MD's place, though the Master can
  send it back at any time. A post nobody holds is left out; with no MD the Master's is the last signature. The Master's
  own budget starts after the Master. Nobody signs a budget they sent.
* While it waits it cannot be changed by anybody, so what is signed is what was sent. To change it, it is sent back.
* The Master may draw somebody else before the Master's step (services/approval_flows.py): those steps are signed by being on
  the route. The Master and then the MD stay last.
* A change after approval opens it again: it is sent and signed afresh, and what was approved before stays on record.
* Work orders are held to the budget as it is saved, approved or not, exactly as before (services/budget_control.py). A budget
  in use from before this simply has not been sent yet, and stops nothing.
"""
from datetime import datetime

from fastapi import HTTPException

from app import models
from app.core.audit import log_audit
from app.core.currency import inr, money

KIND = "project_budget"
DRAFT, SENT, SENT_BACK, APPROVED = "DRAFT", "SUBMITTED", "SENT_BACK", "APPROVED"
CHECK_RIGHT, MD_RIGHT = "budgets.check", "budgets.approve"
# The post a step is for, kept in the step's `level`.
CHECK_STEP, MASTER_STEP, MD_STEP = "budget_check", "owner", "budget_md"
# A step the Master drew on the workflow: whoever is on it signs, as long as they can open the budget.
FLOW_STEP, SEE_RIGHT = "budget_flow", "budget.view"
POST = {CHECK_STEP: "HO Coordinator", MASTER_STEP: "Master", MD_STEP: "MD"}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _name(job):
    return ("%s %s" % (job.number or "", job.name or "")).strip() or "This project"


# --- who signs --------------------------------------------------------------------------------------------------------------

def _holder(db, client_id, right, job_id, skip=()):
    """Who on the staff holds a post for this project's budget. The Master's own staff record is the Master, not a post."""
    found = []
    for e in holders_of(db, client_id, right, exclude=skip):
        if e.is_master or raised_by_owner(db, client_id, e.id):
            continue
        sites = employee_site_ids(db, e)
        if sites is not None and job_id and job_id not in sites:
            continue
        found.append(e)
    if right == CHECK_RIGHT:
        # The one the Master chose (Settings > Approval rules), then the Coordinator, then others at the HO Coordinator level (the HO Planning Head), then whoever was given it.
        chosen = chosen_coordinator(db, client_id)
        found.sort(key=lambda e: (e.id != chosen, (e.role or "") != "coordinator", (e.permission_role or "").lower() != "ho_coordinator", e.id))
    return found[0] if found else None


def route_for(db, client_id, submitter_id, job_id=None, by_master=False):
    """Who signs a budget this person sends, first to last."""
    md = _holder(db, client_id, MD_RIGHT, job_id, {submitter_id})
    rungs = []
    if not by_master and not (submitter_id and raised_by_owner(db, client_id, submitter_id)):
        first = _holder(db, client_id, CHECK_RIGHT, job_id, {submitter_id, md.id if md else None})
        flow = approval_flows.flow_for(db, client_id, KIND, submitter_id)
        before = [first] if first is not None else []
        if flow is not None:
            before = _drawn(db, client_id, flow, submitter_id, job_id, {md.id} if md else set())
        rungs += [dict(chain_rung(e), level=CHECK_STEP if first is not None and e.id == first.id else FLOW_STEP) for e in before]
        rungs.append(chain_rung(None, db, client_id))
    if md is not None:
        rungs.append(dict(chain_rung(md), level=MD_STEP))
    return rungs


def _drawn(db, client_id, flow, submitter_id, job_id, skip):
    """Who signs before the Master by the workflow drawn: people who can open this project's budget."""
    def near(e):
        sites = employee_site_ids(db, e)
        return (0 if job is not None and job.manager_id == e.id else 1 if sites and job_id in sites else 2, e.id)
    job = by_id(db, models.DBJob, job_id) if job_id else None
    people = [e for e in holders_of(db, client_id, SEE_RIGHT, exclude=skip | {submitter_id})
              if not e.is_master and not raised_by_owner(db, client_id, e.id)]
    if job_id:
        people = [e for e in people if (lambda s: s is None or job_id in s)(employee_site_ids(db, e))]
    line = [r["employee_id"] for r in build_approval_chain(submitter_id, client_id, db)]
    bosses = [e for i in line for e in people if e.id == i]
    me = by_id(db, models.DBEmployee, submitter_id) if submitter_id else None
    return approval_flows.signers(db, client_id, flow, me, people, bosses, near)


def redraw_waiting(db, client_id, sender=0):
    """The budgets still before the Master take the workflow just drawn (`sender`: only what they sent). What is signed stays
    signed. Commits. Returns how many changed."""
    C, moved = models.DBApprovalChain, []
    for b in db.query(models.DBBoqBudget).filter(models.DBBoqBudget.client_id == client_id, models.DBBoqBudget.status == SENT).all():
        if sender and b.submitted_by != sender:
            continue
        rows = db.query(C).filter(C.client_id == client_id, C.entity_type == KIND, C.entity_id == b.id).order_by(C.step, C.id).all()
        pending = [r for r in rows if r.status == "pending"]
        if not pending or pending[0].approver_id is None or not any(r.approver_id is None for r in pending):
            continue                                        # already with the Master, or past the Master
        rungs = route_for(db, client_id, b.submitted_by, b.job_id)
        signed = {r.approver_id for r in rows if r.status == "approved"}
        passed = max((i + 1 for i, r in enumerate(rungs) if r["employee_id"] in signed), default=0)
        rungs = rungs[passed:]
        if [r["employee_id"] for r in rungs] == [r.approver_id for r in pending]:
            continue
        was, step = pending[0].approver_id, max([r.step or 0 for r in rows if r not in pending], default=0)
        for r in pending:
            db.delete(r)
        for i, rung in enumerate(rungs, step + 1):
            db.add(C(client_id=client_id, entity_type=KIND, entity_id=b.id, employee_id=b.submitted_by, approver_id=rung["employee_id"],
                     level=rung["level"], step=i, status="pending", created_at=_now()))
        db.flush()
        forget_chain(db, KIND, b.id)
        moved.append((b, rungs[0]["employee_id"] != was))
    db.commit()
    for b, new_desk in moved:
        if new_desk:
            job = by_id(db, models.DBJob, b.job_id)
            approval_steps.tell(db, KIND, b, "%s's budget, %s. The approval order was changed." % (_name(job), inr(b.sent_cost)))
    return len(moved)


def right_at(row):
    return {CHECK_STEP: CHECK_RIGHT, FLOW_STEP: SEE_RIGHT}.get(row.level, MD_RIGHT)


def successor(db, row, doc):
    """Whoever holds the post now, for a step sent to somebody who has left it."""
    if row.level not in (CHECK_STEP, MD_STEP):
        return None
    others = {r.approver_id for r in chain_rows(db, KIND, doc.id) if r.id != row.id}
    emp = _holder(db, doc.client_id, right_at(row), doc.job_id, others | {doc.submitted_by, row.approver_id})
    return emp.id if emp is not None else None


# --- preparing it -----------------------------------------------------------------------------------------------------------

def budget_of(db, client_id, job_id):
    return db.query(models.DBBoqBudget).filter(models.DBBoqBudget.client_id == client_id, models.DBBoqBudget.job_id == job_id).first()


def open_to_change(db, client_id, job):
    """409 while the budget waits for a signature. Holds the project until the save ends, so a line cannot slip in while the
    budget is being sent."""
    lock_project(db, job.id)
    b = budget_of(db, client_id, job.id)
    if b is not None and b.status == SENT:
        raise HTTPException(409, "This budget is with %s for approval, so it cannot be changed now. It opens again once it is "
                                 "approved or sent back." % approval_steps.waits_with(db, KIND, b)[0])
    return b


def changed(db, client_id, job, who, request=None):
    """The budget was changed: one that was approved is a draft again, until it is sent and signed afresh."""
    b = budget_of(db, client_id, job.id)
    if b is None or b.status != APPROVED:
        return
    b.status, b.changed_by_name, b.changed_at = DRAFT, who, _now()
    log_audit(db, client_id, "budget_reopened", "job", job.id, job.number or "",
              "Changed by %s after it was approved on %s: to be sent for approval again" % (who, b.approved_at), request)


def _figures(db, client_id, job):
    """(what the budget comes to, lines budgeted, lines in the BOQ)."""
    lines = {l.key for l in boq_lines_of_job(db, client_id, job.id)}
    done = {k for (k,) in db.query(models.DBBoqBudgetItem.boq_key).filter(
        models.DBBoqBudgetItem.client_id == client_id, models.DBBoqBudgetItem.job_id == job.id).distinct()}
    return boq_money_by_job(db, client_id, [job.id]).get(job.id, {}).get("budget", 0.0), len(lines & done), len(lines)


def _differs(cost, lines, was_cost, was_lines):
    """Whether the budget is not what it was, for a reason other than an edit: the BOQ was revised, or a store norm changed."""
    return lines != (was_lines or 0) or abs(cost - (was_cost or 0)) > 1


def covers(lines, of):
    left = of - lines
    return "%d of %d BOQ line%s budgeted%s" % (lines, of, "" if of == 1 else "s", ", %d not budgeted yet" % left if left > 0 else "")


# --- sending and deciding ---------------------------------------------------------------------------------------------------

def send(db, client, job, actor_id, who, by_master, note="", request=None):
    """Send the whole project's budget. Commits. Returns what to say."""
    b = open_to_change(db, client.id, job)
    cost, lines, of = _figures(db, client.id, job)
    if not of:
        raise HTTPException(409, "%s has no BOQ yet, so there is no budget to send." % _name(job))
    if not lines:
        raise HTTPException(409, "No line is budgeted yet. Budget at least one line before sending it.")
    if b is None:
        b = models.DBBoqBudget(client_id=client.id, job_id=job.id)
        db.add(b)
        db.flush()
    if b.status == APPROVED and not _differs(cost, lines, b.approved_cost, b.approved_lines):
        raise HTTPException(409, "This budget is already approved and nothing in it has changed since.")
    b.status, b.submitted_by, b.submitted_by_name, b.submitted_at = SENT, actor_id, who, _now()
    b.sent_note, b.sent_cost, b.sent_lines, b.sent_of_lines = (note or "").strip()[:1000], cost, lines, of
    rungs = route_for(db, client.id, actor_id, job.id, by_master)
    log_audit(db, client.id, "budget_sent", "job", job.id, job.number or "", "%s sent by %s: %s" % (inr(cost), who, covers(lines, of)), request)
    if approval_steps.start(db, KIND, b, actor_id, rungs) is None:
        # The Master's own, with no MD to sign after them.
        _approve(db, client, b, job, who, request)
        db.commit()
        return "Approved."
    db.commit()
    step = approval_steps.tell(db, KIND, b, "%s's budget, %s: %s. Sent by %s." % (_name(job), inr(cost), covers(lines, of), who))
    return "The budget is sent to %s for approval." % approval_steps.name_of(db, step)


def _approve(db, client, b, job, who, request):
    cost, lines, _ = _figures(db, client.id, job)
    b.status, b.approved_by_name, b.approved_at, b.approved_cost, b.approved_lines = APPROVED, who, _now(), cost, lines
    b.sent_back_by_name = b.sent_back_at = b.sent_back_reason = b.changed_by_name = b.changed_at = ""
    log_audit(db, client.id, "budget_approved", "job", job.id, job.number or "", "%s approved by %s: %s" % (inr(cost), who, covers(lines, b.sent_of_lines or lines)), request)


def decide(db, client, emp, budget_id, approve, note, request):
    """One signature, or sending it back. `emp` None is the Master."""
    b = db.query(models.DBBoqBudget).filter(models.DBBoqBudget.id == budget_id, models.DBBoqBudget.client_id == client.id).first()
    job = db.query(models.DBJob).filter(models.DBJob.id == b.job_id).first() if b is not None else None
    if job is None:
        raise HTTPException(404, "Budget not found")
    lock_project(db, job.id)
    db.refresh(b)
    if b.status != SENT:
        raise HTTPException(409, "This budget is not waiting for approval.")
    if not approve and not (note or "").strip():
        raise HTTPException(400, "Say why it is going back, so it can be put right.")
    who = employee_name(emp) if emp is not None else owner_label(db, client.id)
    last = approval_steps.decide(db, KIND, b, emp.id if emp is not None else None, who, approve, note)
    title = "Budget of %s" % _name(job)
    if not approve:
        b.status, b.sent_back_by_name, b.sent_back_at, b.sent_back_reason = SENT_BACK, who, _now(), note.strip()[:1000]
        log_audit(db, client.id, "budget_sent_back", "job", job.id, job.number or "", "Sent back by %s: %s" % (who, note.strip()[:500]), request)
        _answer(db, client, b, emp, title + " was sent back", "%s: %s. Correct it and send it again." % (who, note.strip()[:300].rstrip(".")))
        return {"ok": True, "status": "sent_back", "message": "Sent back to %s." % (b.submitted_by_name or "whoever sent it")}
    if last:
        _approve(db, client, b, job, who, request)
        _answer(db, client, b, emp, title + " is approved", "%s, approved by %s." % (inr(b.approved_cost), who))
        return {"ok": True, "status": "approved", "message": "The budget is approved."}
    log_audit(db, client.id, "budget_signed", "job", job.id, job.number or "", "Approved by %s, on to the next step" % who, request)
    db.commit()
    step = approval_steps.tell(db, KIND, b, "%s's budget, %s: %s." % (_name(job), inr(b.sent_cost), covers(b.sent_lines or 0, b.sent_of_lines or 0)), who)
    return {"ok": True, "status": "waiting", "message": "Approved. It is now with %s." % approval_steps.name_of(db, step)}


def _answer(db, client, b, emp, title, message):
    """Tell whoever sent it, and the Master when it was not the Master's own decision. Commits."""
    if b.submitted_by and (emp is None or b.submitted_by != emp.id):
        notify_employee(db, client.id, b.submitted_by, title[:200], message[:500], link="/next/projects/budgeting?job=%d" % b.job_id)
    db.commit()
    if emp is not None or not b.submitted_by:
        notify(db, client.id, "budget_decided", title, message, view="budgeting-view", ref_type=KIND, ref_id=b.id)


# --- showing it -------------------------------------------------------------------------------------------------------------

def state(db, client, job, emp=None, master=False, may_edit=False):
    """Where the budget stands, for the Budgeting screen: read only. `emp` is the member of staff asking, `master` that it is
    the Master; a colleague is neither, and signs nothing."""
    b = budget_of(db, client.id, job.id)
    cost, lines, of = _figures(db, client.id, job)
    if emp is not None and raised_by_owner(db, client.id, emp.id):
        master = True
    status = (b.status or DRAFT) if b is not None else DRAFT
    out = {"id": b.id if b is not None else None, "status": status, "locked": status == SENT, "lines": lines, "of_lines": of,
           "waiting_on": "", "mine": False, "can_send_back": False, "can_send": False, "route": [], "goes_to": [], "changed_outside": False,
           "sent_by": "", "sent_at": "", "sent_note": "", "sent_back_by": "", "sent_back_at": "", "sent_back_reason": "",
           "approved_by": "", "approved_at": "", "approved_cost": 0.0, "approved_lines": 0, "changed_by": "", "changed_at": ""}
    if b is not None:
        out.update(sent_by=b.submitted_by_name or "", sent_at=b.submitted_at or "", sent_note=b.sent_note or "",
                   sent_back_by=b.sent_back_by_name or "", sent_back_at=b.sent_back_at or "", sent_back_reason=b.sent_back_reason or "",
                   approved_by=b.approved_by_name or "", approved_at=b.approved_at or "", approved_cost=money(b.approved_cost),
                   approved_lines=b.approved_lines or 0, changed_by=b.changed_by_name or "", changed_at=b.changed_at or "")
    if status == SENT:
        name, with_id = approval_steps.waits_with(db, KIND, b)
        out["waiting_on"] = name
        out["mine"] = master if with_id is None else (emp is not None and with_id == emp.id)
        out["can_send_back"] = out["mine"] or master
        out["changed_outside"] = _differs(cost, lines, b.sent_cost, b.sent_lines)
    elif status == APPROVED:
        out["changed_outside"] = _differs(cost, lines, b.approved_cost, b.approved_lines)
    if status in (SENT, APPROVED, SENT_BACK):
        at = next((r.id for r in chain_rows(db, KIND, b.id) if r.status == "pending"), None) if status == SENT else None
        out["route"] = [{"post": POST.get(r.level, "Approver"), "name": out["waiting_on"] if r.id == at else approval_steps.name_of(db, r),
                         "status": "waiting" if r.id == at else r.status, "notes": r.notes or "", "decided_at": r.decided_at or ""}
                        for r in chain_rows(db, KIND, b.id)]
    if may_edit and status != SENT:
        out["can_send"] = lines > 0 and (status != APPROVED or out["changed_outside"])
        out["goes_to"] = [{"post": POST.get(r["level"], "Approver"), "name": r["name"]}
                          for r in route_for(db, client.id, emp.id if emp is not None else None, job.id, master)]
    return out


def in_words(s):
    """The state in one line, for the Excel sheet."""
    if s["status"] == SENT:
        return "Waiting for %s" % s["waiting_on"]
    if s["status"] == APPROVED:
        return "Approved by %s on %s" % (s["approved_by"], s["approved_at"][:10])
    if s["status"] == SENT_BACK:
        return "Sent back by %s on %s" % (s["sent_back_by"], s["sent_back_at"][:10])
    return "Draft - changed since it was approved on %s" % s["approved_at"][:10] if s["approved_at"] else "Draft - not sent for approval"


def inbox_rows(db, client, emp, row, turn):
    """The budgets waiting, for the Approvals screen (services/approvals.approval_inbox)."""
    waiting = db.query(models.DBBoqBudget).filter(models.DBBoqBudget.client_id == client.id, models.DBBoqBudget.status == SENT).order_by(models.DBBoqBudget.id).all()
    if not waiting:
        return []
    prime_chains(db, KIND, [b.id for b in waiting])
    prime(db, models.DBJob, [b.job_id for b in waiting])
    now = boq_money_by_job(db, client.id, [b.job_id for b in waiting])
    out = []
    for b in waiting:
        t = turn(db, KIND, b, emp)
        job = by_id(db, models.DBJob, b.job_id)
        if t is None or job is None:
            continue
        cost = now.get(b.job_id, {}).get("budget", 0.0)
        warnings = []
        if (b.sent_lines or 0) < (b.sent_of_lines or 0):
            left = b.sent_of_lines - (b.sent_lines or 0)
            warnings.append("%d BOQ line%s not budgeted yet." % (left, " is" if left == 1 else "s are"))
        if abs(cost - (b.sent_cost or 0)) > 1:
            warnings.append("It was %s when it was sent: the BOQ or a store norm has changed since." % inr(b.sent_cost))
        if b.sent_back_reason:
            warnings.append("Sent back before by %s: %s" % (b.sent_back_by_name, b.sent_back_reason[:200]))
        out.append(row(
            KIND, "Project budget", b.id, job.number or job.name or "", cost, party=job.name or "", raised_by=b.submitted_by_name or "",
            since=b.submitted_at or "", doc_id=job.id, view="budgeting-view", warnings=warnings,
            what="%s.%s%s" % (covers(b.sent_lines or 0, b.sent_of_lines or 0), t["step"], " " + b.sent_note[:200] if b.sent_note else ""),
            # The Master's staff sign-in sees them all, and signs only the Master's step, as the Master does.
            mine=t["mine"] if emp is None else (t["desk"] == emp.id or t["desk"] == 0),
            desk=t["desk"], waiting_on=t["with"], signed_by=t["signed"], in_turn=True))
    return out


# Names this module only needs once it is running, imported last (see approval_steps).
from app.core.notifications import notify, notify_employee
from app.core.queries import by_id, chain_rows, forget_chain, prime, prime_chains
from app.services import approval_flows, approval_steps
from app.services.approvals import build_approval_chain, chain_rung, chosen_coordinator, holders_of, owner_label, raised_by_owner
from app.services.boq import boq_lines_of_job
from app.services.budget_control import lock_project
from app.services.budgeting import boq_money_by_job
from app.services.hr import employee_name, employee_site_ids
