"""The organization chart endpoints. They only read: every change made on the chart goes through the employee, access,
project and approval-rule routes, with their own checks."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import models
from app.core.auth import get_employee_user, is_master_session, owned_or_404, require_items_access
from app.core.cache import cached_read
from app.core.permissions import employee_can
from app.core.queries import by_id
from app.core.sheets import sheet_response
from app.core.site_scope import scope_key
from app.db import get_db, get_read_db
from app.services import org_chart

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
