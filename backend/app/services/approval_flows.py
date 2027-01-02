"""The approval workflows the Master draws on the organization chart.

Without one, a paper takes the standard order (services/approvals.hierarchy_chain): project manager, HO QS, HO Coordinator.
A workflow replaces who signs on the staff, and in what order, for one kind of paper or for all of them, and for everything
one person sends or for everybody's. What is not drawn stays as it was: the money limits, a paper past its budget, and
whether the Master signs last.

A step is a post - whoever holds it, so the workflow outlives the person - or one person by their id.
"""
import json

from fastapi import HTTPException

from app import models
from app.constants.approvals import CHAIN_KIND, GONE_STATUSES
from app.core.permissions import PERMISSION_KEYS, employee_can, permission_list, role_rank
from app.core.queries import by_id
from app.core.tenant_settings import put_setting, tenant_setting
from app.services import approvals, budget_approval

FLOWS_KEY = "approval_flows"
POSTS = {"manager": "Sender's own manager", "pm": "Site project manager", "ho_qs": "HO QS", "ho_coordinator": "HO Coordinator"}
STANDARD = ["pm", "ho_qs", "ho_coordinator"]
# A project's whole budget has an order of its own: what is drawn for it is who signs before the Master, and the Master and then
# the MD sign it last whatever is drawn. So a workflow for every paper does not touch it (services/budget_approval.py).
BUDGET = "project_budget"
BUDGET_STANDARD = ["ho_coordinator"]
KINDS = {"purchase_order": CHAIN_KIND["purchase_order"][0], "bill": "Supplier bill or site cost", "subcontract_order": "Contractor work order",
         "sub_bill": "Contractor RA bill", "work_order": CHAIN_KIND["work_order"][0], "ra_bill": "RA bill to the client",
         "boq_variation": "BOQ extra items & changes", "variation": "Variation", "contractor": "Sub contractor registration",
         "retention_release": "Contractor retention release", BUDGET: "Project budget"}
MOST_STEPS = 8


def saved(db, client_id):
    """[{kind ("" for every paper), sender (0 for everybody), steps}]"""
    try:
        rows = json.loads(tenant_setting(db, client_id, FLOWS_KEY, "") or "[]")
    except ValueError:
        return []
    return rows if isinstance(rows, list) else []


def flow_for(db, client_id, kind, sender):
    """The workflow this paper takes, or None for the standard order. One person's own comes before everybody's, and one
    kind of paper's before every paper's."""
    rows = {(f["kind"], f["sender"]): f for f in saved(db, client_id)}
    asks = ((kind, sender or 0), (kind, 0)) if kind == BUDGET else ((kind, sender or 0), ("", sender or 0), (kind, 0), ("", 0))
    return next((rows[k] for k in asks if k in rows), None)


def _is_pm(emp):
    return "project_manager" in ((emp.permission_role or "").lower(), (emp.role or "").lower())


def signers(db, client_id, flow, me, people, bosses, nearness):
    """Who signs, first to last. Somebody who is a step of the workflow sends to the steps after their own."""
    line = [b.id for b in bosses]

    def holder(step):
        if step == "manager":
            return bosses[0] if bosses else None
        if step == "pm":
            return min((e for e in people if _is_pm(e)), key=lambda e: (nearness(e)[0] != 0, e.id not in line, nearness(e)), default=None)
        if step == "ho_qs":
            return approvals.at_head_office(people, "ho_qs", bosses, nearness)
        if step == "ho_coordinator":
            return approvals.coordinator_of(db, client_id, people, bosses, nearness)
        return next((e for e in people if e.id == step), None)

    def is_mine(step):
        if me is None:
            return False
        if step == "pm":
            return _is_pm(me)
        if step == "ho_qs":
            return approvals.holds_post(me, "ho_qs") > 0
        if step == "ho_coordinator":
            return me.id == approvals.chosen_coordinator(db, client_id) or approvals.holds_post(me, "ho_coordinator") == 2
        return step == me.id
    after = max((i + 1 for i, s in enumerate(flow["steps"]) if is_mine(s)), default=0)
    steps = flow["steps"][after:]
    out = []
    for step in steps:
        emp = holder(step)
        if emp is None or emp in out or (me is not None and emp.id == me.id):
            continue
        # Everybody's workflow does not send a senior person's paper down to a post below them, unless they are a step of it.
        # A budget is the exception: HO QS prepares them all, so a project manager drawn on it is there to check HO QS's.
        if flow["kind"] != BUDGET and not after and not flow["sender"] and step in ("pm", "ho_qs") and me is not None and role_rank(me) > role_rank(emp):
            continue
        out.append(emp)
    return out


def _rights(kind):
    if kind == BUDGET:
        return [budget_approval.SEE_RIGHT]              # being drawn on the route is what lets them sign it
    return [approvals._right_for(k) for k in ([kind] if kind else KINDS) if k != BUDGET]


def _may_sign(emp):
    return (emp.status or "active") not in GONE_STATUSES and (emp.permission_role or "").lower() not in ("owner", "no_access") and not emp.is_master


def described(db, client_id):
    """Everything the drawing board needs."""
    staff = approvals.holders_of(db, client_id, "subcontracts.approve")
    qs, co = approvals.at_head_office(staff, "ho_qs"), approvals.coordinator_of(db, client_id, staff)
    who = {"ho_qs": qs.id if qs else None, "ho_coordinator": co.id if co else None}
    md = approvals.budget_approver(db, client_id)
    return {"flows": saved(db, client_id), "standard": STANDARD, "budget_standard": BUDGET_STANDARD, "md": md.id if md else None,
            "posts": [{"code": c, "label": label, "holder": who.get(c)} for c, label in POSTS.items()],
            "kinds": [{"kind": k, "label": label} for k, label in KINDS.items()]}


def save(db, client_id, kind, sender, steps, give_right=False):
    """Keep a workflow, or with no steps (None) go back to the standard order. Returns (names of those who may not approve
    these papers yet, names of those just given the right); with any of the first, nothing is saved."""
    if kind and kind not in KINDS:
        raise HTTPException(400, "Choose one of the papers that are signed in turn.")

    def person(emp_id):
        emp = by_id(db, models.DBEmployee, emp_id)
        if emp is None or emp.client_id != client_id or not _may_sign(emp):
            raise HTTPException(400, "Somebody in this workflow is not on the staff any more, or cannot sign in. Take them out and save again.")
        return emp
    if sender:
        person(sender)
    rest = [f for f in saved(db, client_id) if (f["kind"], f["sender"]) != (kind, sender)]
    given = []
    if steps is not None:
        if not steps or len(steps) > MOST_STEPS:
            raise HTTPException(400, "A workflow has from one to %d people before the Master." % MOST_STEPS)
        if len(set(steps)) != len(steps):
            raise HTTPException(400, "The same step is in the workflow twice.")
        if any(isinstance(s, str) and s not in POSTS for s in steps):
            raise HTTPException(400, "That is not a post a workflow can go to.")
        if sender in steps:
            raise HTTPException(400, "Nobody signs their own paper: take the sender out of the steps.")
        named = [person(s) for s in steps if isinstance(s, int)]
        md = approvals.budget_approver(db, client_id) if kind == BUDGET else None
        if md is not None and md in named:
            raise HTTPException(400, "%s signs a budget last, after the Master. Take them out of the steps before." % approvals.employee_name(md))
        rights = set(_rights(kind))
        lacking = [e for e in named if any(not employee_can(e, r) for r in rights)]
        if lacking and not give_right:
            return [approvals.employee_name(e) for e in lacking], []
        for emp in lacking:
            emp.denied_permissions = ",".join(sorted(permission_list(emp.denied_permissions) - rights))
            missing = {r for r in rights if r in PERMISSION_KEYS and not employee_can(emp, r)}
            emp.extra_permissions = ",".join(sorted(permission_list(emp.extra_permissions) | missing))
            given.append(emp)
        rest.append({"kind": kind, "sender": sender, "steps": list(steps)})
    put_setting(db, client_id, FLOWS_KEY, json.dumps(rest))
    return [], given


def in_words(db, steps):
    def name(s):
        return POSTS.get(s) or approvals.employee_name(by_id(db, models.DBEmployee, s))
    return ", then ".join(name(s) for s in steps)
