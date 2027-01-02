"""The organization chart endpoints. A change to a person, an access, a project or an approval rule goes through that's own
route, with its checks; what is kept here is only the chart's: who is head office, and the workflows drawn on it."""
from typing import List, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, StrictInt, StrictStr
from sqlalchemy.orm import Session

from app import models
from app.core.audit import log_audit
from app.core.auth import (
    get_client_user,
    get_employee_user,
    is_master_session,
    owned_or_404,
    refuse_colleague,
    require_items_access,
    require_people_admin,
)
from app.core.cache import cached_read
from app.core.permissions import employee_can
from app.core.queries import by_id
from app.core.sheets import sheet_response
from app.core.site_scope import scope_key
from app.db import get_db, get_read_db
from app.services import approval_flows, budget_approval, org_chart
from app.services.approvals import redraw_waiting_routes
from app.services.hr import employee_name

router = APIRouter()


@router.get("/api/org-chart")
def get_org_chart(request: Request, db: Session = Depends(get_read_db)):
    """Everybody and who they report to, the sites, the posts nobody holds and what is not set up."""
    client = require_items_access(request, db, "people.manage")
    return org_chart.chart(db, client)


@router.get("/api/org-chart/approvals")
def get_org_chart_approvals(request: Request, job_id: Optional[int] = None, db: Session = Depends(get_read_db)):
    """Who signs each kind of paper, in order, for whoever sends it; ?job_id= for one site's."""
    client = require_items_access(request, db, "people.manage")
    job = by_id(db, models.DBJob, owned_or_404(db, models.DBJob, client.id, job_id, "Project"))
    return org_chart.approvals(db, client, job)


@router.get("/api/org-chart/changes")
def get_org_chart_changes(request: Request, db: Session = Depends(get_read_db)):
    """What was changed about the organization lately, and by whom."""
    client = require_items_access(request, db, "people.manage")
    return {"changes": org_chart.recent_changes(db, client)}


@router.get("/api/org-chart.xlsx")
def get_org_chart_sheet(request: Request, db: Session = Depends(get_read_db)):
    """Everybody in the chart's order, for a file."""
    client = require_items_access(request, db, "people.manage")
    return sheet_response(("Step", "ID", "Name", "Designation", "Level", "Department", "Reports to", "Access", "Sites", "Phone"),
                          org_chart.sheet_rows(org_chart.chart(db, client)), "organization_chart.xlsx",
                          preamble=[(client.company_name or "",), ("ORGANIZATION CHART",), ()])


def _sees_desks(request, db):
    """What waits on whom names amounts and parties, so it is for those who see the whole business: the Master, the MD
    and head office (who follow it up already), and whoever looks after the approval rules. Not everybody in HR."""
    if is_master_session(request):
        return True
    me = get_employee_user(request, db)
    return employee_can(me, "ho.view_all") or employee_can(me, "settings.approvals")


@router.get("/api/org-chart/waiting")
def get_org_chart_waiting(request: Request, employee_id: Optional[int] = None, db: Session = Depends(get_db)):
    """How many papers wait on each person, or with ?employee_id= the papers themselves (0 is the Master)."""
    client = require_items_access(request, db, "people.manage")
    if not _sees_desks(request, db):
        raise HTTPException(403, "What is waiting on each person is for the Master and head office.")
    if employee_id is None:
        counts = cached_read(("org-chart-waiting", client.id, scope_key(db)), lambda: org_chart.waiting_counts(db, client), ttl=30)
        return {"counts": counts[0], "oldest": counts[1]}
    emp = by_id(db, models.DBEmployee, owned_or_404(db, models.DBEmployee, client.id, employee_id, "Employee"))
    return {"items": org_chart.waiting_on(db, client, emp)}


class HeadOfficeIn(BaseModel):
    employee_id: int
    on: bool


@router.put("/api/org-chart/head-office")
def put_head_office(body: HeadOfficeIn, request: Request, db: Session = Depends(get_db)):
    """Put somebody in head office on the chart, or take them out."""
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    emp = by_id(db, models.DBEmployee, owned_or_404(db, models.DBEmployee, client.id, body.employee_id, "Employee"))
    org_chart.mark_head_office(db, client, emp, body.on)
    said = "%s head office" % ("Put in" if body.on else "Taken out of")
    log_audit(db, client.id, "head_office_changed", "employee", emp.id, employee_name(emp), said, request,
              user_name="Master" if is_master_session(request) else employee_name(get_employee_user(request, db)))
    db.commit()
    return {"message": "%s is %s head office." % (employee_name(emp), "in" if body.on else "no longer in")}


class FlowIn(BaseModel):
    kind: str = ""
    sender: int = 0
    steps: Optional[List[Union[StrictInt, StrictStr]]] = None
    move_waiting: bool = True
    give_right: bool = False


@router.get("/api/org-chart/flows")
def get_flows(request: Request, db: Session = Depends(get_read_db)):
    """The approval workflows drawn on the chart, and what one can be drawn from."""
    client = require_items_access(request, db, "people.manage")
    return approval_flows.described(db, client.id)


@router.put("/api/org-chart/flows")
def put_flow(body: FlowIn, request: Request, db: Session = Depends(get_db)):
    """The Master draws who signs, and in what order; with no steps it is the standard order again. Answers `needs`, and
    saves nothing, when somebody in it may not approve these papers yet and the Master has not said to give them the right."""
    client = get_client_user(request, db)
    refuse_colleague(request)
    needs, given = approval_flows.save(db, client.id, body.kind, body.sender, body.steps, body.give_right)
    if needs:
        return {"saved": False, "needs": needs, "message": "", "moved": 0}
    what = approval_flows.KINDS.get(body.kind, "Every paper")
    sender = by_id(db, models.DBEmployee, body.sender) if body.sender else None
    who = employee_name(sender) if sender else "everybody"
    log_audit(db, client.id, "approval_flow_changed", "employee" if sender else "approval_flow", body.sender or None, "%s from %s" % (what, who),
              approval_flows.in_words(db, body.steps) if body.steps else "Back to the standard order", request, user_name="Master")
    for emp in given:
        log_audit(db, client.id, "employee_permissions_changed", "employee", emp.id, employee_name(emp),
                  "May approve what the workflow sends them", request, user_name="Master")
    db.commit()
    moved = 0
    if body.move_waiting:
        moved = (budget_approval.redraw_waiting(db, client.id, body.sender) if body.kind == approval_flows.BUDGET
                 else redraw_waiting_routes(db, client.id, only=(body.kind, body.sender)))
    return {"saved": True, "needs": [], "moved": moved, "message": "%s%s" % (
        "Workflow saved." if body.steps else "Back to the standard order.",
        " %d waiting paper%s moved to it." % (moved, "" if moved == 1 else "s") if moved else "")}
