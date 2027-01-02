"""The hr endpoints."""
import json
import os
from collections import namedtuple
from datetime import datetime, timedelta
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import and_, case, delete as sa_delete, func, func as sqlfunc, or_, select, update
from sqlalchemy.orm import Session, aliased, joinedload, undefer

from app import models
from app.core import passwords
from app.core.queries import execute_together
from app.db import get_db, get_read_db

from app.constants.hr import ONBOARDING_STAGES, ORG_DOMAIN_KEY
from app.core.audit import log_audit, log_audit_many
from app.core.auth import get_employee_user, is_hr_or_master, is_master_session, owned_or_404, require_hr_or_master, require_items_access, require_people_admin
from app.core.currency import money
from app.core.dates import _parse_date
from app.core.references import release_references
from app.core.permissions import (
    ACCESS_AREAS,
    DEFAULT_PERMISSION_ROLE,
    EMPLOYEE_LEVELS,
    ASSIGNABLE_ROLES,
    EMPLOYEE_ROLES,
    PERMISSION_KEYS,
    PERMISSION_ROLES,
    PORTAL_PERMISSIONS,
    PORTALS,
    ROLE_LEVEL,
    ROLE_PERMISSIONS,
    permission_list,
    permissions_for,
)
from app.core.security import rate_limiter, validate_password_strength
from app.services.bank_names import bank_of, refuse_own_name
from app.services.login_email import deliver_login_email, resend_login_email, send_credentials_email, welcome_email
from app.schemas.hr import DepartmentCreate, DepartmentMembersIn, DocumentRequirementIn, EmployeeCreate, RequirementTemplateIn
from app.services.store_staff import release_on_leaving
from app.services.employee_portal import attendance_settings_for, is_late, late_rule_for_reports, leave_balance_for
from app.services.salary_revisions import give_increment, record_salary_change, revision_payload, revisions
from app.services.salary_structure import structure_lines
from app.services.hr import (
    automatic_reports_to,
    assert_department_name_free,
    assert_employee_code_free,
    assign_document_requests,
    department_or_404,
    department_to_dict,
    department_site_map,
    departments_on_site,
    departments_to_dicts,
    maybe_complete_onboarding,
    hand_out_department_goals,
    move_to_department,
    pending_department_goals,
    onboarding_snapshot,
    onboarding_snapshots,
    org_domain_for,
    request_to_dict,
    requirement_to_dict,
    with_request_links,
    resolve_basic_pay,
    seed_default_requirements,
    serialise,
    set_department_sites,
    link_department_to_employee_sites,
    set_employee_sites,
    sites_payload,
    start_onboarding,
    suggest_org_email,
    sync_requirement_to_requests,
    validated_staff_password,
    ytd_totals,
)
from app.validators.common import validate_candidate_document
from app.validators.hr import (
    clean_aadhaar,
    clean_department_name,
    clean_emergency,
    clean_employee_email,
    clean_esi,
    clean_statutory,
    statutory_fields,
    statutory_inputs,
    clean_gender,
    clean_org_email,
    clean_org_domain,
    clean_pan,
    clean_person_name,
    clean_uan,
    validate_employee_money,
    validate_level,
    validate_manager,
    validate_permission_role,
    validate_requirement,
    validate_role,
)


ACCESS_FIELDS = {"permission_role", "extra_permissions", "denied_permissions"}

router = APIRouter()


def _department_names(db, client_id):
    """{department id: name} for the tenant in one read, rather than one per person through `emp.department`."""
    return {d.id: d.name for d in db.query(models.DBDepartment.id, models.DBDepartment.name).filter(
        models.DBDepartment.client_id == client_id).all()}


@router.get("/api/onboarding/pipeline")
def onboarding_pipeline(request: Request, db: Session = Depends(get_read_db)):
    """Everyone still onboarding, grouped by what they are waiting on."""
    client = require_items_access(request, db, "people.manage")
    employees = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status == "onboarding",
    ).all()

    # Only what the card shows: a submission also holds the CV and every answer.
    hired_from = {
        s.hired_employee_id: s for s in db.query(
            models.DBFormSubmission.id, models.DBFormSubmission.hired_employee_id,
            models.DBFormSubmission.candidate_name, models.DBFormSubmission.hired_at,
        ).filter(
            models.DBFormSubmission.client_id == client.id,
            models.DBFormSubmission.hired_employee_id.isnot(None),
        ).all()
    }

    # Everybody's checklist and documents in two reads, not two per person.
    snaps = onboarding_snapshots(db, employees)
    dept_names = _department_names(db, client.id)
    buckets = {key: [] for key, _, _ in ONBOARDING_STAGES}
    for emp in employees:
        snap = snaps[emp.id]
        sub = hired_from.get(emp.id)
        card = {
            "employee_id": emp.id,
            "name": f"{emp.first_name} {emp.last_name}".strip(),
            "employee_number": emp.employee_id or "",
            "job_title": emp.job_title or "",
            "department": dept_names.get(emp.department_id, ""),
            "start_date": emp.start_date or "",
            "email": emp.email or "",
        }
        card.update(snap)
        # Where they came from, so the hire and the onboarding are one story.
        card["hired_from"] = ({
            "submission_id": sub.id,
            "candidate_name": sub.candidate_name or "",
            "hired_at": sub.hired_at or "",
        } if sub else None)
        buckets[snap["stage"]].append(card)

    for rows in buckets.values():
        # Anything blocked first, then whoever has been waiting longest.
        rows.sort(key=lambda c: (not c["is_blocked"], -(c["days_since_start"] or 0)))

    return {
        "stages": [
            {"key": key, "label": label, "hint": hint,
             "count": len(buckets[key]), "cards": buckets[key]}
            for key, label, hint in ONBOARDING_STAGES
        ],
        "total": len(employees),
        "blocked": sum(1 for rows in buckets.values() for c in rows if c["is_blocked"]),
    }


@router.post("/api/employees/{emp_id}/complete-onboarding")
def complete_onboarding(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Mark a starter as a working employee.

    Refuses while something is still outstanding, and says what, rather than
    quietly activating someone whose paperwork is not in.
    """
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if emp.status != "onboarding":
        raise HTTPException(status_code=400, detail="This employee is not onboarding")

    snap = onboarding_snapshot(db, emp)
    blockers = []
    if snap["awaiting_employee"]:
        blockers.append("waiting on " + ", ".join(snap["awaiting_employee"]))
    if snap["awaiting_hr"]:
        blockers.append("still to review " + ", ".join(snap["awaiting_hr"]))
    if not snap["checklist_done"]:
        blockers.append(
            f"{snap['items_total'] - snap['items_done']} checklist item(s) left")
    if blockers:
        raise HTTPException(status_code=400, detail="Not finished: " + "; ".join(blockers))

    emp.onboarding_complete = True
    emp.status = "active"
    log_audit(db, client.id, "onboarding_completed", "employee", emp.id,
              f"{emp.first_name} {emp.last_name}".strip(), "", request)
    db.commit()
    return {"message": "Onboarding complete", "status": emp.status}


@router.post("/api/employees/{emp_id}/nudge")
def nudge_onboarding(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Remind a starter what is still outstanding, in their own portal."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    snap = onboarding_snapshot(db, emp)
    if not snap["awaiting_employee"]:
        raise HTTPException(status_code=400, detail="Nothing is waiting on this person")
    db.add(models.DBNotification(
        client_id=client.id, employee_id=emp.id, type="warning",
        title="Documents still needed",
        message="Please provide: " + ", ".join(snap["awaiting_employee"]),
    ))
    db.commit()
    return {"message": "Reminder sent", "items": snap["awaiting_employee"]}


@router.get("/api/hr/levels")
def get_hr_levels(request: Request, db: Session = Depends(get_read_db)):
    """Catalogue the UI uses to populate level and role pickers."""
    require_items_access(request, db, "people.manage")
    master = is_master_session(request)
    return {
        "levels": EMPLOYEE_LEVELS,
        "roles": ASSIGNABLE_ROLES,
        "permission_roles": _roles_for(request),
        # HR sees every right, and which of them only the Master gives (master_only), so it is not offered a switch it cannot use.
        "permissions": [dict(p, master_only=(not master and p["key"] in MASTER_ONLY_RIGHTS)) for p in PORTAL_PERMISSIONS],
        "portals": PORTALS,
        "areas": ACCESS_AREAS,
    }


@router.get("/api/departments")
def get_departments(request: Request, site_id: Optional[int] = None, db: Session = Depends(get_read_db)):
    """Every department, or with ?site_id= only those added to that site."""
    client = require_items_access(request, db, "people.manage")
    depts = db.query(models.DBDepartment).filter(
        models.DBDepartment.client_id == client.id).order_by(models.DBDepartment.name).all()
    if site_id is not None:
        depts = departments_on_site(db, client.id, depts, site_id)
    return departments_to_dicts(db, client.id, depts)


@router.get("/api/departments/{dept_id}")
def get_department(dept_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    return department_to_dict(db, department_or_404(db, client.id, dept_id))


# Departments are set up and staffed by the Master alone; everybody signed in
# may read them, since pickers, the org chart and work orders all show them.

@router.post("/api/departments")
def create_department(request: Request, body: DepartmentCreate, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    name = clean_department_name(body.name)
    assert_department_name_free(db, client.id, name)
    dept = models.DBDepartment(name=name, description=body.description, color=body.color, icon=body.icon, client_id=client.id)
    db.add(dept)
    db.flush()
    set_department_sites(db, client.id, dept, body.site_ids)
    db.flush()
    saved_sites = sorted(department_site_map(db, client.id, [dept.id]).get(dept.id, []))
    log_audit(db, client.id, "department_created", "department", dept.id, dept.name, "", request)
    # Read back before the commit: afterwards every attribute is expired and
    # reading one is another trip to the database.
    out = {"id": dept.id, "name": dept.name, "description": dept.description,
           "color": dept.color or "#00f0ff", "icon": dept.icon or "building",
           "employee_count": 0, "created_at": dept.created_at, "employees": [],
           "site_ids": saved_sites}
    db.commit()
    return out


@router.put("/api/departments/{dept_id}")
def update_department(dept_id: int, request: Request, body: DepartmentCreate, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    dept = department_or_404(db, client.id, dept_id)
    name = clean_department_name(body.name)
    # Create checked for duplicates but update did not, so a rename could
    # produce two departments with the same name. Kept as it is, it is still its own.
    if name.lower() != (dept.name or "").lower():
        assert_department_name_free(db, client.id, name, exclude_id=dept.id)
    dept.name = name
    dept.description = body.description
    dept.color = body.color
    dept.icon = body.icon
    set_department_sites(db, client.id, dept, body.site_ids)
    log_audit(db, client.id, "department_updated", "department", dept.id, dept.name, "", request)
    db.flush()  # what the commit would send anyway, so the answer sees it
    out = department_to_dict(db, dept)
    db.commit()
    return out


@router.delete("/api/departments/{dept_id}")
def delete_department(dept_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    dept = department_or_404(db, client.id, dept_id)
    log_audit(db, client.id, "department_deleted", "department", dept.id, dept.name, "", request)
    # In one trip: its people leave it, goals that hang off it (which would block the delete on Postgres) go or
    # let go, then the department itself - rather than a trip each and a read of its members first.
    E, G, S, EG, D = (m.__table__ for m in (models.DBEmployee, models.DBDepartmentGoal, models.DBDepartmentSite,
                                            models.DBEmployeeGoal, models.DBDepartment))
    execute_together(db, [
        update(E).where(E.c.department_id == dept_id).values(department_id=None),
        sa_delete(G).where(G.c.department_id == dept_id),
        sa_delete(S).where(S.c.department_id == dept_id),
        update(EG).where(EG.c.department_id == dept_id).values(department_id=None),
        sa_delete(D).where(D.c.id == dept_id),
    ])
    db.commit()
    return {"message": "Department deleted"}


@router.post("/api/departments/{dept_id}/employees")
def add_to_department(dept_id: int, request: Request, body: DepartmentMembersIn, db: Session = Depends(get_db)):
    """Put people in this department. Anyone already in another one moves
    across, which is how somebody changes department.

    A fixed handful of queries however many people are moved: on a remote
    database each one is a third of a second.
    """
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    ids = list(dict.fromkeys(body.employee_ids))
    if not ids:
        raise HTTPException(status_code=400, detail="Choose at least one employee")
    depts = {d.id: d for d in db.query(models.DBDepartment).filter(
        models.DBDepartment.client_id == client.id).all()}
    dept = depts.get(dept_id)
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    people = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id, models.DBEmployee.id.in_(ids)).all()
    if len(people) != len(ids):
        raise HTTPException(status_code=404, detail="Employee not found")
    moving = [e for e in people if e.department_id != dept.id]
    if moving:
        # As one at a time did: the first to join is handed the goals nobody has yet.
        hand_out_department_goals(db, client.id, moving[0].id, dept.id,
                                  pending_department_goals(db, client.id, dept.id))
        log_audit_many(db, client.id, "employee_department_changed", "employee", [
            (emp.id, f"{emp.first_name} {emp.last_name}",
             "Moved from %s to %s" % (depts[emp.department_id].name if emp.department_id in depts
                                      else "no department", dept.name))
            for emp in moving], request)
        # One statement for everybody rather than one per person.
        db.query(models.DBEmployee).filter(
            models.DBEmployee.client_id == client.id,
            models.DBEmployee.id.in_([e.id for e in moving]),
        ).update({"department_id": dept.id}, synchronize_session="evaluate")
    db.flush()  # what the commit would send anyway, so the answer sees it
    out = department_to_dict(db, dept)
    db.commit()
    return out


@router.delete("/api/departments/{dept_id}/employees/{emp_id}")
def remove_from_department(dept_id: int, emp_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    dept = department_or_404(db, client.id, dept_id)
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id,
        models.DBEmployee.department_id == dept.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="That employee is not in this department")
    move_to_department(db, client.id, emp, None)
    log_audit(db, client.id, "employee_department_changed", "employee", emp.id,
              f"{emp.first_name} {emp.last_name}", "Removed from %s" % dept.name, request)
    db.flush()  # what the commit would send anyway, so the answer sees it
    out = department_to_dict(db, dept)
    db.commit()
    return out


@router.get("/api/employees")
def get_employees(request: Request, q: str = "", status: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    # Each person's department, manager and site count come in the same read as the person: on the hosted
    # database every separate query is a trip across the ocean.
    mgr = aliased(models.DBEmployee)
    site_count = select(sqlfunc.count(models.DBEmployeeSite.id)).where(
        models.DBEmployeeSite.employee_id == models.DBEmployee.id).correlate(models.DBEmployee).scalar_subquery()
    query = db.query(models.DBEmployee, models.DBDepartment.name, mgr.first_name, mgr.last_name, site_count).outerjoin(
        models.DBDepartment, and_(models.DBDepartment.id == models.DBEmployee.department_id,
                                  models.DBDepartment.client_id == client.id)).outerjoin(
        mgr, and_(mgr.id == models.DBEmployee.reports_to, mgr.client_id == client.id)).filter(
        models.DBEmployee.client_id == client.id)
    if status:
        query = query.filter(models.DBEmployee.status == status)
    if q:
        query = query.filter(or_(
            models.DBEmployee.first_name.ilike(f"%{q}%"),
            models.DBEmployee.last_name.ilike(f"%{q}%"),
            models.DBEmployee.email.ilike(f"%{q}%"),
            models.DBEmployee.job_title.ilike(f"%{q}%"),
        ))
    rows = query.order_by(models.DBEmployee.created_at.desc()).all()
    # Each person's sites, read once for everybody: none means every site.
    site_map = {}
    for emp_id, job_id in db.query(models.DBEmployeeSite.employee_id, models.DBEmployeeSite.job_id).filter(
            models.DBEmployeeSite.client_id == client.id).all():
        site_map.setdefault(emp_id, []).append(job_id)
    result = []
    for e, dept_name, mgr_first, mgr_last, sites in rows:
        dept_name = (dept_name or "") if e.department_id else ""
        manager_name = f"{mgr_first} {mgr_last}" if e.reports_to and mgr_first is not None else ""
        result.append({
            "site_count": sites or 0,
            "site_ids": sorted(site_map.get(e.id, [])),
            "id": e.id, "employee_id": e.employee_id,
            "first_name": e.first_name, "last_name": e.last_name,
            "full_name": f"{e.first_name} {e.last_name}",
            "email": e.email, "org_email": e.org_email or "", "phone": e.phone,
            "department_id": e.department_id, "department_name": dept_name,
            "reports_to": e.reports_to, "manager_name": manager_name,
            "job_title": e.job_title, "role": e.role, "level": e.level or "",
            "permission_role": e.permission_role or DEFAULT_PERMISSION_ROLE,
            "employment_type": e.employment_type,
            "pay_frequency": e.pay_frequency,
            "salary": e.salary, "hourly_rate": e.hourly_rate,
            "tax_rate": e.tax_rate, "deductions": e.deductions,
            "allowances": e.allowances, "bonus": e.bonus,
            "bank_name": e.bank_name, "bank_account": e.bank_account, "tax_id": e.tax_id, **statutory_fields(e),
            "emergency_contact": e.emergency_contact, "emergency_phone": e.emergency_phone,
            "start_date": e.start_date, "end_date": e.end_date,
            "status": e.status, "onboarding_complete": e.onboarding_complete,
            "offboarding_complete": e.offboarding_complete,
            "created_at": e.created_at,
        })
    return result


# Rights no access level carries but the Master's: HR may run the People portal, but cannot hand these out.
# The Master, MD and HOD access levels are given by the Master alone: HR neither sees them nor can give them.
MASTER_ONLY_ROLES = frozenset({"owner", "md", "hod"})
MASTER_ONLY_RIGHTS = PERMISSION_KEYS - set().union(*(r for code, r in ROLE_PERMISSIONS.items() if code not in MASTER_ONLY_ROLES))
# Who sees the client's prices is the Master's to say, though the HO Coordinator level carries it.
# So is who signs a project's budget, though the HO Coordinator level carries the first signature.
MASTER_ONLY_RIGHTS = MASTER_ONLY_RIGHTS | {"boq.prices", "budgets.check"}


def _roles_for(request):
    """The access levels this session may see in the picker."""
    if is_master_session(request):
        return PERMISSION_ROLES
    return [r for r in PERMISSION_ROLES if r["code"] not in MASTER_ONLY_ROLES]


def _guard_the_master(request, emp=None, role=None, rights=None):
    """HR has the whole People portal, yet the Master's own record, the Master's access level and the rights only
    the Master holds stay out of its reach, so nobody can promote themselves past it."""
    if is_master_session(request):
        return
    held = (getattr(emp, "permission_role", "") or "").lower()
    if held == "owner" or (role or "").lower() == "owner":
        raise HTTPException(status_code=403, detail="Only the Master can change the Master's own record or give the Master's access")
    if ((role or "").lower() in MASTER_ONLY_ROLES and (role or "").lower() != held) or \
            (held in MASTER_ONLY_ROLES and role is not None and role.lower() != held):
        raise HTTPException(status_code=403, detail="Only the Master can give or change MD and HOD access")
    if MASTER_ONLY_RIGHTS & set(rights or []):
        raise HTTPException(status_code=403, detail="Some of those rights are the Master's alone to give")



def _split_rights(role, permissions):
    """The ticked rights measured against the access level, as (extra, denied).

    A right the level already carries is not written as a grant, and one it never
    had is not written as a denial; otherwise the two lists fill up with entries
    that mean nothing and hide the one that does."""
    wanted = {p for p in (permissions or []) if p in PERMISSION_KEYS}
    from_role = set(ROLE_PERMISSIONS.get(role, set()))
    return ",".join(sorted(wanted - from_role)), ",".join(sorted(from_role - wanted))


def _access_detail(old_role, new_role, before, after):
    detail = "Access changed from %s to %s" % (old_role, new_role)
    gained, lost = sorted(set(after) - set(before)), sorted(set(before) - set(after))
    if gained:
        detail += "; gained " + ", ".join(gained)
    if lost:
        detail += "; lost " + ", ".join(lost)
    return detail


@router.post("/api/employees")
def create_employee(request: Request, body: EmployeeCreate, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """A new member of staff, with their checklist, document requests, sites and access, in one
    transaction. Every step is a trip to a database across an ocean, so nothing is looked up twice,
    nothing is looked for that cannot be there yet, and the answer is built before the one commit."""
    client = require_items_access(request, db, "people.manage")
    client_id = client.id
    serialise(db, "employee-create:%d" % client_id)
    first_name = clean_person_name(body.first_name, "First name")
    last_name = clean_person_name(body.last_name, "Last name")
    email = clean_employee_email(db, client_id, body.email, required=bool(body.password))
    org_email = clean_org_email(db, client_id, body.org_email)
    refuse_own_name(body.bank_name, first_name, last_name)
    validate_employee_money(body.model_dump())
    emergency_contact, emergency_phone = clean_emergency(body.emergency_contact, body.emergency_phone)
    gender = clean_gender(body.gender)
    from app.services.celebrations import clean_birth_date
    date_of_birth = clean_birth_date(body.date_of_birth)
    from app.constants.hr import gender_required
    if gender_required() and not gender:
        raise HTTPException(status_code=400, detail="Gender is required. Choose one ('Prefer not to say' is an answer).")
    if is_hr_or_master(request, db):
        aadhaar_no, pan_no, uan_no, esi_no = clean_aadhaar(body.aadhaar_no), clean_pan(body.pan_no), clean_uan(body.uan_no), clean_esi(body.esi_no)
    else:
        aadhaar_no = pan_no = uan_no = esi_no = ""      # these numbers are HR's and the Master's to enter
    employee_code = assert_employee_code_free(db, client_id, body.employee_id)

    level = validate_level(body.level)
    role = validate_role(request, db, body.role)
    level = level or ROLE_LEVEL.get(role, "")
    permission_role = validate_permission_role(body.permission_role)
    _guard_the_master(request, role=permission_role, rights=body.permissions)
    if permission_role != DEFAULT_PERMISSION_ROLE or body.permissions is not None:
        require_people_admin(request, db)  # access is the Master's (or HR's) to give
    if body.reports_to:
        require_people_admin(request, db)  # the reporting line is the Master's (or HR's) to set
    reports_to = validate_manager(db, client_id, None, body.reports_to, level)
    if not reports_to:
        reports_to = automatic_reports_to(db, client_id, role, body.department_id)
    dept_id = body.department_id or None
    if dept_id:
        require_people_admin(request, db)
        department_or_404(db, client_id, dept_id)
    extra, denied = _split_rights(permission_role, body.permissions) if body.permissions is not None else ("", "")

    max_num = db.query(sqlfunc.coalesce(sqlfunc.max(models.DBEmployee.id), 0)).filter(models.DBEmployee.client_id == client_id).scalar()
    emp_number = employee_code or f"EMP-{max_num + 1:04d}"

    emp = models.DBEmployee(
        client_id=client_id, employee_id=emp_number,
        first_name=first_name, last_name=last_name,
        email=email, org_email=org_email, phone=body.phone, address=body.address,
        # In the department from the start: some document requirements apply to one department only.
        department_id=dept_id, reports_to=reports_to,
        job_title=body.job_title, role=role, level=level,
        permission_role=permission_role, extra_permissions=extra, denied_permissions=denied,
        employment_type=body.employment_type, pay_frequency=body.pay_frequency,
        salary=body.salary, hourly_rate=body.hourly_rate,
        tax_rate=body.tax_rate, deductions=body.deductions,
        allowances=body.allowances, bonus=body.bonus,
        bank_name=body.bank_name, bank_account=body.bank_account,
        tax_id=body.tax_id, **statutory_inputs(body),
        emergency_contact=emergency_contact, emergency_phone=emergency_phone, gender=gender, date_of_birth=date_of_birth,
        aadhaar_no=aadhaar_no, pan_no=pan_no, uan_no=uan_no, esi_no=esi_no,
        start_date=body.start_date, status="onboarding",
        password_hash=passwords.hash_password(validated_staff_password(body.password)) if body.password else "",
    )
    db.add(emp)
    db.flush()
    if dept_id:
        hand_out_department_goals(db, client_id, emp.id, dept_id, pending_department_goals(db, client_id, dept_id))
    start_onboarding(db, client_id, emp, new=True)
    sites = set_employee_sites(db, client_id, emp, body.site_ids, new=True)
    link_department_to_employee_sites(db, client_id, emp, sites)
    name = f"{first_name} {last_name}"
    log_audit(db, client_id, "employee_created", "employee", emp.id, name, f"Dept: {dept_id or 'None'}", request)
    if body.permissions is not None:
        log_audit(db, client_id, "employee_permissions_changed", "employee", emp.id, name,
                  _access_detail(permission_role, permission_role,
                                 sorted(ROLE_PERMISSIONS.get(permission_role, set())), sorted(permissions_for(emp))), request)
    # Read back before the commit: afterwards every attribute is expired and
    # reading one is another trip to the database.
    out = {
        **sites_payload(sites),
        "id": emp.id, "employee_id": emp_number,
        "first_name": first_name, "last_name": last_name,
        "email": email, "org_email": org_email or "", "status": "onboarding", "level": level or "", "role": role,
        "credentials_email_status": "sending" if org_email else "",
        "permission_role": permission_role or DEFAULT_PERMISSION_ROLE,
        "department_id": dept_id, "reports_to": reports_to,
        "message": "Employee created. Onboarding checklist generated.",
    }
    # With an organisation address, they are emailed their login and a link to set their own password.
    mail = None
    if org_email:
        emp.credentials_email_status = "sending"
        mail = welcome_email(request, db, client.company_name or "Our office", emp)
    db.commit()
    if mail:
        background_tasks.add_task(deliver_login_email, client.id, emp.id, client.company_name or "Our office", org_email, mail)
    return out


_Site = namedtuple("_Site", "id number name")
# One read of a person for their page: `dept_id` and `line` are their department and manager as read, kept because
# a save changes `emp` itself and then has to know whether the names it read still hold.
_Read = namedtuple("_Read", "emp dept_name manager_name sites dept_id line")


def _employee_with_names(db, client_id, emp_id):
    """The person, their department's and manager's names and their sites in one read - each separately is a trip
    across the ocean. A row comes back per site they are on (one with none when they are on every site)."""
    mgr = aliased(models.DBEmployee)
    rows = db.query(models.DBEmployee, models.DBDepartment.name, mgr.first_name, mgr.last_name,
                    models.DBJob.id, models.DBJob.number, models.DBJob.name).outerjoin(
        models.DBDepartment, models.DBDepartment.id == models.DBEmployee.department_id).outerjoin(
        mgr, mgr.id == models.DBEmployee.reports_to).outerjoin(
        models.DBEmployeeSite, models.DBEmployeeSite.employee_id == models.DBEmployee.id).outerjoin(
        models.DBJob, models.DBJob.id == models.DBEmployeeSite.job_id).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client_id).all()
    if not rows:
        raise HTTPException(status_code=404, detail="Employee not found")
    emp, dept_name, mgr_first, mgr_last = rows[0][:4]
    return _Read(emp, dept_name or "", f"{mgr_first} {mgr_last}" if emp.reports_to and mgr_first is not None else "",
                 sorted({_Site(*r[4:]) for r in rows if r[4] is not None}), emp.department_id, emp.reports_to)


ID_FIELDS = ("aadhaar_no", "pan_no", "uan_no", "esi_no")


def _hide_ids(request, db, profile):
    """The Aadhaar, PAN, UAN and ESI numbers are for HR and the Master. Anybody else who may open the person sees blanks."""
    if not is_hr_or_master(request, db):
        profile = {**profile, "pan_no": "", "uan_no": "", "esi_no": "", "aadhaar_masked": ""}
    return profile


def _profile(emp, dept_name, manager_name, sites):
    """What the employee's page shows: who they are, their place, their pay terms and their access.
    `sites` is the site part (sites_payload)."""
    return {
        **sites,
        "id": emp.id, "employee_id": emp.employee_id,
        "first_name": emp.first_name, "last_name": emp.last_name,
        "full_name": f"{emp.first_name} {emp.last_name}",
        "email": emp.email, "org_email": emp.org_email or "", "phone": emp.phone, "address": emp.address,
        # Whether they can sign in yet; the password itself (or its hash) is never sent.
        "has_password": bool(emp.password_hash),
        "credentials_email_status": emp.credentials_email_status or "", "credentials_email_at": emp.credentials_email_at or "",
        "department_id": emp.department_id, "department_name": dept_name,
        "reports_to": emp.reports_to, "manager_name": manager_name,
        "job_title": emp.job_title, "role": emp.role, "level": emp.level or "",
        "permission_role": emp.permission_role or DEFAULT_PERMISSION_ROLE,
        "permissions": sorted(permissions_for(emp)),
        # What the role gives, so a screen can show which boxes were ticked by
        # the role and which by hand, rather than one undifferentiated list.
        "role_permissions": sorted(ROLE_PERMISSIONS.get(
            (emp.permission_role or DEFAULT_PERMISSION_ROLE).lower(), set())),
        "extra_permissions": sorted(permission_list(emp.extra_permissions)),
        "denied_permissions": sorted(permission_list(emp.denied_permissions)),
        "employment_type": emp.employment_type, "pay_frequency": emp.pay_frequency,
        "salary": emp.salary, "hourly_rate": emp.hourly_rate,
        "tax_rate": emp.tax_rate, "deductions": emp.deductions,
        "allowances": emp.allowances, "bonus": emp.bonus,
        "bank_name": emp.bank_name, "bank_account": emp.bank_account, "tax_id": emp.tax_id, **statutory_fields(emp),
        "emergency_contact": emp.emergency_contact, "emergency_phone": emp.emergency_phone,
        "gender": emp.gender or "", "date_of_birth": emp.date_of_birth or "", "pan_no": emp.pan_no or "", "uan_no": emp.uan_no or "", "esi_no": emp.esi_no or "",
        "aadhaar_masked": ("XXXX XXXX " + emp.aadhaar_no[-4:]) if emp.aadhaar_no else "",
        "start_date": emp.start_date, "end_date": emp.end_date,
        "status": emp.status, "onboarding_complete": emp.onboarding_complete,
        "offboarding_complete": emp.offboarding_complete,
        "created_at": emp.created_at,
    }


def _profile_after(db, client_id, before, sites=None):
    """The profile as this transaction has left it, built before the commit expires everything.

    `before` is what _employee_with_names read at the start of the request. While the department and the manager
    are the same, the names it read still hold and nothing is read again; `sites` is the new site list when the
    caller has just set it."""
    emp, now = before.emp, before
    if (emp.department_id, emp.reports_to) != (before.dept_id, before.line):
        db.flush()
        now = _employee_with_names(db, client_id, emp.id)
    return _profile(emp, now.dept_name, now.manager_name, sites_payload(now.sites if sites is None else sites))


@router.get("/api/employees/{emp_id}")
def get_employee(emp_id: int, request: Request, view: str = "", db: Session = Depends(get_read_db)):
    """One employee. `?view=profile` is what their page shows - three reads; without it, everything about
    them (payslips, leave, attendance, goals, documents, reports) for the screens that want the lot."""
    client = require_items_access(request, db, "people.manage")
    read = _employee_with_names(db, client.id, emp_id)
    emp, profile = read.emp, _hide_ids(request, db, _profile(read.emp, read.dept_name, read.manager_name, sites_payload(read.sites)))
    if view == "profile":
        return profile
    payslips = db.query(models.DBPayslip).filter(models.DBPayslip.employee_id == emp.id).order_by(models.DBPayslip.created_at.desc()).limit(12).all()
    onboarding = db.query(models.DBOnboardingItem).filter(models.DBOnboardingItem.employee_id == emp.id).all()

    # The profile is the one place HR looks up a person, so it answers every
    # question about them rather than sending the user hunting across tabs.
    # All of them in one read: the latest ten are shown, and this year's give the balance.
    all_leave = db.query(models.DBLeaveRequest).filter(
        models.DBLeaveRequest.employee_id == emp.id
    ).order_by(models.DBLeaveRequest.id.desc()).all()
    leave_rows = all_leave[:10]

    today = datetime.now().date()
    on_leave_today = False
    for l in leave_rows:
        if l.status != "approved":
            continue
        start, end = _parse_date(l.start_date), _parse_date(l.end_date)
        if start and end and start <= today <= end:
            on_leave_today = True
            break

    since = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    attendance = db.query(models.DBAttendance).filter(
        models.DBAttendance.employee_id == emp.id,
        models.DBAttendance.date >= since,
    ).order_by(models.DBAttendance.date.desc()).all()
    today_str = datetime.now().strftime("%Y-%m-%d")
    today_row = next((a for a in attendance if a.date == today_str), None)
    rule_settings = attendance_settings_for(db, client.id)

    goals = db.query(models.DBEmployeeGoal).filter(
        models.DBEmployeeGoal.employee_id == emp.id
    ).order_by(models.DBEmployeeGoal.id.desc()).limit(10).all()
    # The files HR keeps on somebody (their Aadhaar, PAN and ESI cards) are for HR and the Master.
    documents = db.query(models.DBDocument).filter(
        models.DBDocument.employee_id == emp.id
    ).order_by(models.DBDocument.id.desc()).all() if is_hr_or_master(request, db) else []
    doc_requests = with_request_links(db.query(models.DBDocumentRequest)).filter(
        models.DBDocumentRequest.employee_id == emp.id
    ).order_by(models.DBDocumentRequest.id.asc()).all()

    # Where this person came from, if they were hired through recruitment - not the CV and answers with it.
    origin = db.query(models.DBFormSubmission.id, models.DBFormSubmission.form_id, models.DBFormSubmission.created_at).filter(
        models.DBFormSubmission.hired_employee_id == emp.id
    ).first()

    direct_reports = db.query(models.DBEmployee).filter(
        models.DBEmployee.reports_to == emp.id,
        models.DBEmployee.client_id == client.id,
    ).all()

    return {
        **profile,
        "payslips": [{"id": p.id, "number": p.number, "period_start": p.period_start, "period_end": p.period_end,
                       "pay_date": p.pay_date, "gross_pay": p.gross_pay, "net_pay": p.net_pay,
                       "status": p.status, "sent": p.sent} for p in payslips],
        "onboarding_items": [{"id": o.id, "title": o.title, "description": o.description,
                               "category": o.category, "is_completed": o.is_completed,
                               "completed_at": o.completed_at, "assigned_to": o.assigned_to,
                               "due_date": o.due_date} for o in onboarding],
        "leave_balance": leave_balance_for(db, emp, leaves=all_leave),
        "on_leave_today": on_leave_today,
        "leave_requests": [{
            "id": l.id, "leave_type": l.leave_type, "start_date": l.start_date,
            "end_date": l.end_date, "days": l.days, "status": l.status,
            "reason": l.reason, "created_at": l.created_at,
        } for l in leave_rows],
        "attendance_summary": {
            "days_present": sum(1 for a in attendance if a.clock_in),
            # From the clock-in against the company's start time and grace: the status is "completed" once they clock out.
            "days_late": sum(1 for a in attendance if a.status != "absent" and is_late(a, late_rule_for_reports(rule_settings))),
            "hours_30d": round(sum(a.total_hours or 0 for a in attendance), 2),
            "overtime_30d": round(sum(a.overtime_hours or 0 for a in attendance), 2),
            "clocked_in_today": bool(today_row and today_row.clock_in and not today_row.clock_out),
            "today_clock_in": today_row.clock_in if today_row else "",
            "today_clock_out": today_row.clock_out if today_row else "",
        },
        "goals": [{
            "id": g.id, "title": g.title, "status": g.status,
            "current_value": g.current_value, "target_value": g.target_value,
            "unit": g.unit, "due_date": g.due_date, "priority": g.priority,
        } for g in goals],
        "documents": [{
            "id": d.id, "title": d.title, "doc_type": d.doc_type,
            "file_name": d.file_name, "uploaded_by": d.uploaded_by,
            "created_at": d.created_at,
        } for d in documents],
        "document_requests": [request_to_dict(r) for r in doc_requests],
        "documents_outstanding": sum(
            1 for r in doc_requests if r.status in ("pending", "rejected")
        ),
        "direct_reports": [{
            "id": r.id, "full_name": f"{r.first_name} {r.last_name}",
            "job_title": r.job_title, "level": r.level or "", "status": r.status,
        } for r in direct_reports],
        "hired_from": {
            "submission_id": origin.id, "form_id": origin.form_id,
            "applied_on": origin.created_at,
        } if origin else None,
    }


def _staff_name(request, db):
    me = get_employee_user(request, db)
    return ("%s %s" % (me.first_name or "", me.last_name or "")).strip() if me else ""


def _place_change(db, emp, body):
    """What a save does to somebody's place in the organization, in words, for the audit log: a manager by name, not by number."""
    said = []
    if "reports_to" in body and body["reports_to"] != emp.reports_to:
        ids = [i for i in (emp.reports_to, body["reports_to"]) if i]
        names = {e.id: ("%s %s" % (e.first_name or "", e.last_name or "")).strip() for e in db.query(models.DBEmployee).filter(
            models.DBEmployee.id.in_(ids)).all()} if ids else {}
        said.append("Reports to %s, was %s" % (names.get(body["reports_to"], "nobody"), names.get(emp.reports_to, "nobody")))
    if "role" in body and body["role"] != (emp.role or ""):
        label = {r["code"]: r["label"] for r in EMPLOYEE_ROLES}
        said.append("Designation %s, was %s" % (label.get(body["role"], "none"), label.get(emp.role or "", "none")))
    return "; ".join(said)


@router.put("/api/employees/{emp_id}")
def update_employee(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Change somebody's details. The page sends every field back on each save, so what has not changed is not
    checked again (each check is a trip across the ocean), and the answer is the saved profile, so the page
    shows it without asking a second time."""
    client = require_items_access(request, db, "people.manage")
    # The person with their names and sites, in the one read the answer is built from.
    before = _employee_with_names(db, client.id, emp_id)
    emp = before.emp
    body = body or {}
    _guard_the_master(request, emp, role=body.get("permission_role"),
                      rights=(body.get("extra_permissions") or "").split(","))
    # Everything a blind setattr would have accepted unchecked.
    if "first_name" in body:
        body["first_name"] = clean_person_name(body["first_name"], "First name")
    if "last_name" in body:
        body["last_name"] = clean_person_name(body["last_name"], "Last name")
    if "email" in body:
        given = (body["email"] or "").strip().lower()
        if given and given == (emp.email or "").lower():
            body["email"] = given          # their own address, already checked when it was set
        else:
            body["email"] = clean_employee_email(db, client.id, body["email"], exclude_id=emp.id,
                                                 required=bool(emp.password_hash or body.get("password")))
    if "org_email" in body:
        given = (body["org_email"] or "").strip().lower()
        if given and given == (emp.org_email or "").lower():
            body["org_email"] = given
        else:
            body["org_email"] = clean_org_email(db, client.id, body["org_email"], exclude_id=emp.id)
    if (body.get("bank_name") or "") != (emp.bank_name or ""):
        refuse_own_name(body.get("bank_name"), body.get("first_name", emp.first_name), body.get("last_name", emp.last_name))
    validate_employee_money(body)
    body.update(clean_statutory(body))
    if not is_hr_or_master(request, db):
        for key in ID_FIELDS:
            body.pop(key, None)                        # these numbers are HR's and the Master's to enter
    if "gender" in body:
        body["gender"] = clean_gender(body["gender"])
    if "date_of_birth" in body:
        from app.services.celebrations import clean_birth_date
        body["date_of_birth"] = clean_birth_date(body["date_of_birth"])
    if "aadhaar_no" in body:
        body["aadhaar_no"] = clean_aadhaar(body["aadhaar_no"])
    if "pan_no" in body:
        body["pan_no"] = clean_pan(body["pan_no"])
    if "uan_no" in body:
        body["uan_no"] = clean_uan(body["uan_no"])
    if "esi_no" in body:
        body["esi_no"] = clean_esi(body["esi_no"])
    # Somebody still being onboarded must keep an emergency contact. Everybody else is left as they are, so an old
    # record without one can still be saved for any other change.
    if emp.status == "onboarding" and ("emergency_contact" in body or "emergency_phone" in body):
        body["emergency_contact"], body["emergency_phone"] = clean_emergency(
            body.get("emergency_contact", emp.emergency_contact), body.get("emergency_phone", emp.emergency_phone))
    # Hierarchy fields go through the same checks as on create; a blind
    # setattr let callers set an unknown level or build a reporting loop.
    if "level" in body:
        body["level"] = validate_level(body["level"])
    if "role" in body:
        body["role"] = validate_role(request, db, body["role"], emp.role)
        if not body.get("level") and not emp.level:
            body["level"] = ROLE_LEVEL.get(body["role"], "")
    # Access is the Master's alone. A blind setattr below would otherwise let
    # any team member widen their own or anybody's rights through this route.
    if ACCESS_FIELDS & body.keys():
        require_people_admin(request, db)
    # So is the department: only the Master moves people between them. The
    # profile form sends the current one back unchanged, which is fine.
    new_dept = body.pop("department_id", emp.department_id) or None
    dept_before = emp.department_id
    if new_dept != emp.department_id:
        require_people_admin(request, db)
    if "permission_role" in body:
        body["permission_role"] = validate_permission_role(body["permission_role"])
    if "reports_to" in body:
        line, level_now = body["reports_to"] or None, body.get("level") or emp.level or ""
        if line != emp.reports_to:
            require_people_admin(request, db)  # the reporting line is the Master's (or HR's) to change
        if line == emp.reports_to and level_now == (emp.level or ""):
            body["reports_to"] = line      # the same manager at the same level: nothing new to check
        else:
            body["reports_to"] = validate_manager(db, client.id, emp.id, body["reports_to"], level_now)
    # A new role moves the line to the role above it, unless the Master has just set the line by hand.
    if "role" in body and body["role"] != (emp.role or "") and body.get("reports_to", emp.reports_to) == emp.reports_to:
        auto = automatic_reports_to(db, client.id, body["role"], body.get("department_id", emp.department_id), emp.id)
        if auto:
            try:
                body["reports_to"] = validate_manager(db, client.id, emp.id, auto, body.get("level") or emp.level or "")
            except HTTPException:
                pass  # a loop or a lower level: keep the line as it was rather than refuse the save
    place = _place_change(db, emp, body)
    site_ids = body.pop("site_ids", None)
    correction = bool(body.pop("salary_correction", False))
    if body.get("salary") is not None and money(body["salary"] or 0) != money(emp.salary or 0):
        # Pay is HR's and the Master's: anybody else's save sends the salary back unchanged, which is fine.
        if not is_hr_or_master(request, db):
            raise HTTPException(403, "Only HR or the Master change a salary.")
        if correction:
            # Putting right a figure typed wrongly is not an increment: kept in the audit log, not the history.
            log_audit(db, client.id, "salary_corrected", "employee", emp.id, f"{emp.first_name} {emp.last_name}",
                      "Salary corrected from %s to %s" % (money(emp.salary or 0), money(body["salary"] or 0)), request)
        else:
            by = "Master" if is_master_session(request) else _staff_name(request, db) or "HR"
            record_salary_change(db, client.id, emp, float(body["salary"] or 0), by)
    for key, val in body.items():
        if hasattr(emp, key) and key not in ("id", "client_id", "created_at", "password_hash", "employee_id"):
            setattr(emp, key, val)
    sites = set_employee_sites(db, client.id, emp, site_ids)
    if "status" in body:
        release_on_leaving(db, emp)
    if move_to_department(db, client.id, emp, new_dept) != new_dept:
        log_audit(db, client.id, "employee_department_changed", "employee", emp.id,
                  f"{emp.first_name} {emp.last_name}", "Department set to %s" % (new_dept or "none"), request)
    if site_ids is not None or new_dept != dept_before:
        # Only when the department or the sites changed: a phone number saved alone has nothing to link.
        link_department_to_employee_sites(db, client.id, emp, sites)
    if place:
        log_audit(db, client.id, "employee_place_changed", "employee", emp.id, f"{emp.first_name} {emp.last_name}", place, request,
                  user_name="Master" if is_master_session(request) else _staff_name(request, db) or "")
    log_audit(db, client.id, "employee_updated", "employee", emp.id, f"{emp.first_name} {emp.last_name}", f"Fields: {', '.join(body.keys()) if body else 'none'}", request)
    out = {**_hide_ids(request, db, _profile_after(db, client.id, before, sites)), "message": "Employee updated"}
    db.commit()
    return out


@router.delete("/api/employees/{emp_id}")
def delete_employee(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Remove somebody for good. The Master's call alone: it takes their payslips,
    attendance, leave and documents with them, which nobody else may decide."""
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp)
    from app.services import payroll_month
    frozen = payroll_month.locked_months_of(db, client.id, emp.id)
    if frozen:
        raise HTTPException(status_code=409, detail="%s has payslips in locked payroll (%s), which deleting them would remove. "
                                                    "Reopen the month first, or mark the employee as left instead." % (emp.first_name, ", ".join(frozen)))
    emp_name = f"{emp.first_name} {emp.last_name}"
    # Everything that points at the person is dealt with first, otherwise the delete fails on a foreign key violation
    # (on Postgres - SQLite would let it through). Their own records (payslips, attendance, leave, documents, sites)
    # go with them; records that only name them (the bills they submitted, the jobs they managed, anyone reporting to
    # them) stay, with nobody against them.
    # The row itself goes in the same trip as everything pointing at it. Through the session it was read back
    # first - its payslips, checklist and attendance, all just cleared - one more trip each.
    log_audit(db, client.id, "employee_deleted", "employee", emp.id, emp_name, "", request)
    # A clock-in selfie names the day's attendance, not the person, so it goes before the attendance does.
    selfies, days = models.DBClockSelfie.__table__, models.DBAttendance.__table__
    release_references(db, "employees", emp_id, first=[
        sa_delete(selfies).where(selfies.c.attendance_id.in_(select(days.c.id).where(days.c.employee_id == emp_id)))], then=[
        sa_delete(models.DBEmployee.__table__).where(models.DBEmployee.__table__.c.id == emp_id)])
    db.commit()
    return {"message": "Employee deleted"}


@router.get("/api/hr/org-domain")
def get_org_domain(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    domain = org_domain_for(db, client.id)
    off_domain = 0
    if domain:
        off_domain = sum(
            1 for e in db.query(models.DBEmployee).filter(
                models.DBEmployee.client_id == client.id).all()
            if not (e.email or "").lower().endswith("@" + domain)
        )
    return {
        "domain": domain,
        # Existing people are left alone when a domain is first set; this is
        # how many of them still sign in with an address off it.
        "employees_off_domain": off_domain,
    }


@router.put("/api/hr/org-domain")
def set_org_domain(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Set the domain staff accounts are issued on.

    Existing employees are deliberately not rewritten: changing somebody's
    address changes what they sign in with, and doing that to a whole workforce
    behind a settings save would lock everyone out at once.
    """
    client = require_items_access(request, db, "people.manage")
    domain = clean_org_domain((body or {}).get("domain", ""))
    setting = db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client.id,
        models.DBSettings.key == ORG_DOMAIN_KEY,
    ).first()
    if setting:
        setting.value = domain
    else:
        db.add(models.DBSettings(
            client_id=client.id, key=ORG_DOMAIN_KEY, value=domain,
            description="Domain that staff portal accounts are issued on",
        ))
    log_audit(db, client.id, "org_domain_set", "settings", None, ORG_DOMAIN_KEY,
              f"Set to {domain or '(none)'}", request)
    db.commit()
    return {"domain": domain, "message": "Organisation domain saved"}


@router.get("/api/hr/suggest-email")
def suggest_employee_email(request: Request, first_name: str = "", last_name: str = "",
                           db: Session = Depends(get_read_db)):
    """The address a new starter would be given, so HR does not type it."""
    client = require_items_access(request, db, "people.manage")
    domain = org_domain_for(db, client.id)
    return {
        "domain": domain,
        "email": suggest_org_email(db, client.id, first_name, last_name),
    }


@router.get("/api/master/access")
def master_access_overview(request: Request, db: Session = Depends(get_read_db)):
    """Every permission in the system, every access level, and what each employee holds.

    For the Master's access screen: one read gives the whole picture, and
    PUT /api/employees/{id}/permissions changes it.
    """
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    people = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id,
    ).order_by(models.DBEmployee.first_name, models.DBEmployee.last_name).all()
    return {
        "permissions": PORTAL_PERMISSIONS,
        "permission_roles": _roles_for(request),
        "employees": [{
            "id": e.id, "employee_id": e.employee_id,
            "full_name": f"{e.first_name} {e.last_name}".strip(),
            "job_title": e.job_title, "status": e.status,
            "permission_role": (e.permission_role or DEFAULT_PERMISSION_ROLE),
            "permissions": sorted(permissions_for(e)),
            "extra_permissions": sorted(permission_list(e.extra_permissions)),
            "denied_permissions": sorted(permission_list(e.denied_permissions)),
        } for e in people],
    }


@router.put("/api/employees/{emp_id}/permissions")
def set_employee_permissions(emp_id: int, request: Request, body: dict = None,
                             db: Session = Depends(get_db)):
    """The Master decides what a member of staff may do in the portal, whenever they like.

    Recorded in the audit log because it is a change of access, not a change of
    detail: who widened somebody's rights, and when, is the first question
    asked after a cost is approved by the wrong person.
    """
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    read = _employee_with_names(db, client.id, emp_id)   # the answer is built from this one read
    emp = read.emp
    body = body or {}
    new_role = validate_permission_role(body.get("permission_role"))
    _guard_the_master(request, emp, role=new_role, rights=body.get("permissions"))
    old_role = emp.permission_role or DEFAULT_PERMISSION_ROLE
    before = sorted(permissions_for(emp))
    emp.permission_role = new_role

    # Anything named here is measured against the role rather than stored on
    # top of it, so the record says what was actually decided.
    if "permissions" in body:
        emp.extra_permissions, emp.denied_permissions = _split_rights(new_role, body.get("permissions"))

    # Sites are part of access too, so they save together with the rights;
    # an empty list means every site, and leaving the key out changes nothing.
    sites = None
    if "site_ids" in body:
        if not isinstance(body["site_ids"], list):
            raise HTTPException(status_code=400, detail="site_ids must be a list")
        sites = set_employee_sites(db, client.id, emp, body["site_ids"])
        link_department_to_employee_sites(db, client.id, emp, sites)

    after = sorted(permissions_for(emp))
    log_audit(db, client.id, "employee_permissions_changed", "employee", emp.id,
              f"{emp.first_name} {emp.last_name}", _access_detail(old_role, new_role, before, after), request,
              user_name="Master" if is_master_session(request) else _staff_name(request, db) or "")
    # The whole profile as saved, so the page shows it without asking again.
    out = {**_hide_ids(request, db, _profile_after(db, client.id, read, sites)), "message": "Access updated"}
    db.commit()
    return out


def _set_status(emp_id: int, request: Request, db: Session, status: str, message: str, **fields):
    """Master-only: move an employee to another stage of their time with the company."""
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp)
    before = emp.status
    emp.status = status
    for k, v in fields.items():
        setattr(emp, k, v)
    release_on_leaving(db, emp)                       # someone who has left works in no store
    log_audit(db, client.id, "employee_status_changed", "employee", emp.id, "%s: %s -> %s" % (emp.full_name if hasattr(emp, "full_name") else emp.id, before, status), "", request)
    out = {"message": message, "status": emp.status, "end_date": emp.end_date or ""}   # before the commit expires it
    db.commit()
    return out


@router.post("/api/employees/{emp_id}/onboard")
def start_onboarding_status(emp_id: int, request: Request, db: Session = Depends(get_db)):
    return _set_status(emp_id, request, db, "onboarding", "Employee is onboarding", offboarding_complete=False, end_date="")


@router.post("/api/employees/{emp_id}/offboard")
def start_offboarding(emp_id: int, request: Request, db: Session = Depends(get_db)):
    return _set_status(emp_id, request, db, "offboarding", "Offboarding started")


@router.post("/api/employees/{emp_id}/terminate")
def terminate_employee(emp_id: int, request: Request, db: Session = Depends(get_db)):
    return _set_status(emp_id, request, db, "terminated", "Employee terminated", end_date=datetime.now().strftime("%Y-%m-%d"))


@router.post("/api/employees/{emp_id}/complete-offboard")
def complete_offboarding(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    end_date = body.get("end_date", "") if body else ""
    emp.status = "terminated"
    emp.end_date = end_date
    emp.offboarding_complete = True
    release_on_leaving(db, emp)
    db.commit()
    return {"message": "Employee offboarded"}


@router.get("/api/onboarding/hub")
def get_onboarding_hub(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    employees = db.query(models.DBEmployee).filter(
        models.DBEmployee.client_id == client.id,
        models.DBEmployee.status.in_(["onboarding", "active"])
    ).all()
    # Everybody's checklist in one read and the department names in another: this was two
    # queries per person, a couple of hundred trips across the ocean for a hundred staff.
    items_by_emp = {e.id: [] for e in employees}
    if employees:
        for i in db.query(models.DBOnboardingItem.employee_id, models.DBOnboardingItem.is_completed,
                          models.DBOnboardingItem.due_date).join(
                models.DBEmployee, models.DBEmployee.id == models.DBOnboardingItem.employee_id).filter(
                models.DBEmployee.client_id == client.id,
                models.DBEmployee.status.in_(["onboarding", "active"])).all():
            items_by_emp[i.employee_id].append(i)
    dept_names = _department_names(db, client.id)
    today = datetime.now().strftime("%Y-%m-%d")
    result = []
    for emp in employees:
        items = items_by_emp[emp.id]
        completed = sum(1 for i in items if i.is_completed)
        overdue = sum(1 for i in items if not i.is_completed and i.due_date and i.due_date < today)
        result.append({
            "id": emp.id, "name": (emp.first_name + " " + emp.last_name).strip(),
            "job_title": emp.job_title or "", "department": dept_names.get(emp.department_id, ""),
            "status": emp.status or "", "start_date": emp.start_date or "",
            "total": len(items), "completed": completed,
            "progress": round((completed / len(items)) * 100) if items else 0,
            "overdue": overdue,
        })
    result.sort(key=lambda x: (-x["overdue"], x["progress"]))
    return result


@router.get("/api/employees/{emp_id}/onboarding")
def get_onboarding(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    items = db.query(models.DBOnboardingItem).filter(models.DBOnboardingItem.employee_id == emp_id).order_by(models.DBOnboardingItem.sort_order).all()
    completed = sum(1 for i in items if i.is_completed)
    return {
        "total": len(items), "completed": completed,
        "progress": round((completed / len(items)) * 100) if items else 0,
        "items": [{"id": i.id, "title": i.title, "description": i.description,
                    "category": i.category, "is_completed": i.is_completed,
                    "completed_at": i.completed_at, "assigned_to": i.assigned_to,
                    "due_date": i.due_date, "sort_order": i.sort_order} for i in items],
    }


@router.put("/api/onboarding/{item_id}")
def update_onboarding_item(item_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    item = db.query(models.DBOnboardingItem).filter(models.DBOnboardingItem.id == item_id, models.DBOnboardingItem.client_id == client.id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    if body:
        if "is_completed" in body:
            item.is_completed = body["is_completed"]
            if body["is_completed"]:
                item.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            else:
                item.completed_at = ""
        if "title" in body:
            item.title = body["title"]
        if "description" in body:
            item.description = body["description"]
        if "category" in body:
            item.category = body["category"]
        if "assigned_to" in body:
            item.assigned_to = body["assigned_to"]
        if "due_date" in body:
            item.due_date = body["due_date"]
    db.commit()
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == item.employee_id).first()
    if maybe_complete_onboarding(db, emp):
        db.commit()
    return {"message": "Item updated"}


@router.delete("/api/onboarding/{item_id}")
def delete_onboarding_item(item_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    item = db.query(models.DBOnboardingItem).filter(models.DBOnboardingItem.id == item_id, models.DBOnboardingItem.client_id == client.id).first()
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    db.delete(item)
    db.commit()
    return {"message": "Item deleted"}


@router.post("/api/employees/{emp_id}/onboarding")
def add_onboarding_item(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    max_order = db.query(func.max(models.DBOnboardingItem.sort_order)).filter(models.DBOnboardingItem.employee_id == emp_id).scalar() or 0
    item = models.DBOnboardingItem(
        client_id=client.id, employee_id=emp_id,
        title=body.get("title", ""), description=body.get("description", ""),
        category=body.get("category", "general"), assigned_to=body.get("assigned_to", ""),
        due_date=body.get("due_date", ""), sort_order=max_order + 1,
    )
    db.add(item)
    db.commit()
    return {"id": item.id, "title": item.title, "message": "Item added"}


@router.post("/api/employees/{emp_id}/onboarding/bulk")
def bulk_add_onboarding(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    items = body.get("items", []) if body else []
    max_order = db.query(func.max(models.DBOnboardingItem.sort_order)).filter(models.DBOnboardingItem.employee_id == emp_id).scalar() or 0
    added = []
    for i, item_data in enumerate(items):
        oitem = models.DBOnboardingItem(
            client_id=client.id, employee_id=emp_id,
            title=item_data.get("title", ""), description=item_data.get("description", ""),
            category=item_data.get("category", "general"), assigned_to=item_data.get("assigned_to", ""),
            due_date=item_data.get("due_date", ""), sort_order=max_order + i + 1,
        )
        db.add(oitem)
        added.append(item_data.get("title", ""))
    db.commit()
    return {"added": len(added), "message": f"Added {len(added)} items"}


@router.post("/api/onboarding/apply-template")
def apply_onboarding_template(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    emp_ids = body.get("employee_ids", []) if body else []
    template_items = body.get("items", []) if body else []
    count = 0
    for emp_id in emp_ids:
        emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
        if not emp:
            continue
        max_order = db.query(func.max(models.DBOnboardingItem.sort_order)).filter(models.DBOnboardingItem.employee_id == emp_id).scalar() or 0
        for i, item_data in enumerate(template_items):
            db.add(models.DBOnboardingItem(
                client_id=client.id, employee_id=emp_id,
                title=item_data.get("title", ""), description=item_data.get("description", ""),
                category=item_data.get("category", "general"), assigned_to=item_data.get("assigned_to", ""),
                due_date=item_data.get("due_date", ""), sort_order=max_order + i + 1,
            ))
            count += 1
    db.commit()
    return {"added": count, "message": f"Added {count} items to {len(emp_ids)} employees"}


@router.get("/api/onboarding/templates")
def get_onboarding_templates(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    templates = db.query(models.DBOnboardingTemplate).filter(models.DBOnboardingTemplate.client_id == client.id).all()
    return [{"id": t.id, "name": t.name, "items": json.loads(t.items_json) if t.items_json else [], "created_at": t.created_at} for t in templates]


@router.post("/api/onboarding/templates")
def create_onboarding_template(request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    if not body or not body.get("name"):
        raise HTTPException(status_code=400, detail="Name required")
    template = models.DBOnboardingTemplate(
        client_id=client.id, name=body["name"],
        items_json=json.dumps(body.get("items", [])),
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return {"id": template.id, "name": template.name, "message": "Template created"}


@router.delete("/api/onboarding/templates/{template_id}")
def delete_onboarding_template(template_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    template = db.query(models.DBOnboardingTemplate).filter(models.DBOnboardingTemplate.id == template_id, models.DBOnboardingTemplate.client_id == client.id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Template not found")
    db.delete(template)
    db.commit()
    return {"message": "Template deleted"}


@router.get("/api/employees/{emp_id}/pay-details")
def get_employee_pay_details(emp_id: int, request: Request, period_start: str = "", period_end: str = "", db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if period_end:
        from app.services.salary_revisions import employee_on
        emp = employee_on(db, emp, period_end)          # the salary of the period, as the payslip will be made on

    hours_worked = 0.0
    if period_start and period_end:
        records = db.query(models.DBAttendance).filter(
            models.DBAttendance.employee_id == emp_id,
            models.DBAttendance.client_id == client.id,
            models.DBAttendance.date >= period_start,
            models.DBAttendance.date <= period_end,
        ).all()
        for r in records:
            hours_worked += r.total_hours or 0
        hours_worked = round(hours_worked, 2)

    overtime_hours = 0.0
    if period_start and period_end:
        ot_logs = db.query(models.DBOvertimeLog).filter(
            models.DBOvertimeLog.employee_id == emp_id,
            models.DBOvertimeLog.client_id == client.id,
            models.DBOvertimeLog.date >= period_start,
            models.DBOvertimeLog.date <= period_end,
            models.DBOvertimeLog.status == "announced",
        ).all()
        for log in ot_logs:
            overtime_hours += log.hours or 0
        overtime_hours = round(overtime_hours, 2)

    ot_rate = emp.hourly_rate or 0.0
    if ot_rate == 0 and (emp.salary or 0) > 0:
        from app.services.payroll import default_overtime_rate
        ot_rate = default_overtime_rate(emp)

    # Hourly staff have salary == 0; paying them their (zero) salary produced a
    # blank payslip. Derive basic from the hours actually worked instead.
    basic = resolve_basic_pay(emp, None, hours_worked)
    ot_pay = money(overtime_hours * ot_rate) if overtime_hours > 0 else 0
    bonus = emp.bonus or 0.0
    allowances = emp.allowances or 0.0
    gross = money(basic + ot_pay + bonus + allowances)
    tax_rate = emp.tax_rate or 0.0
    tax_amount = money(gross * (tax_rate / 100)) if tax_rate > 0 else 0
    deductions = emp.deductions or 0.0
    from app.services import statutory
    from app.services import lop
    from app.services.payroll import proration_applies
    days = lop.pay_days(db, client.id, emp, period_start, period_end) if period_start and period_end and proration_applies(emp) else None
    from app.services import statutory_rules
    rules = statutory_rules.for_period(db, client.id, period_end or datetime.now().strftime("%Y-%m-%d"))
    structure = structure_lines(db, client.id, emp, preview=True, factor=days["factor"] if days else 1.0, rules=rules) if is_hr_or_master(request, db) else None
    if days and not structure:
        basic = lop.prorated(emp.salary, days["factor"])           # paid for the days it covers
        gross = money(basic + ot_pay + bonus + allowances)
        tax_amount = money(gross * (tax_rate / 100)) if tax_rate > 0 else 0
    pay_basic = basic
    if structure:
        # Made from the salary structure: its own earnings are the gross, and its PF and ESI lines are the deductions.
        pay_basic = sum(l["amount"] for l in structure if l["kind"] == "earning" and l["counts_as"] == "basic")
        gross = money(sum(l["amount"] for l in structure if l["kind"] == "earning") + ot_pay + bonus)
        tax_amount = money(gross * (tax_rate / 100)) if tax_rate > 0 else 0
    from app.services.income_tax import tds_function
    tds = tds_function(db, client.id, emp, period_end) if period_end else None
    if tds is not None:
        tax_amount = tds(gross, bonus + ot_pay)        # new-regime TDS, the way the payslip will work it out
    pf_amount, _epf, _eps = statutory.provident_fund(emp, pay_basic, gross, rules)
    esi_amount, _employer_esi = statutory.state_insurance(emp, gross, rules)
    pt_amount = statutory.professional_tax(emp, gross, rules)
    total_deductions = money(tax_amount + deductions + pf_amount + esi_amount + pt_amount)
    net_pay = money(gross - total_deductions)
    from app.services import staff_advances
    advance_balance = money(staff_advances.balance_for(db, client.id, emp)
                            - staff_advances.pending_recoveries(db, client.id).get(staff_advances.norm_name(staff_advances.employee_name(emp)), 0.0))

    return {
        "employee_id": emp.id,
        # The salary advance they hold, less what unreleased payslips already take back: what a new payslip may recover.
        "advance_balance": max(0.0, advance_balance),
        "full_name": f"{emp.first_name} {emp.last_name}",
        "employee_id_code": emp.employee_id,
        "job_title": emp.job_title,
        "pay_frequency": emp.pay_frequency,
        "bank_name": bank_of(emp),
        "bank_account": emp.bank_account,
        "tax_id": emp.tax_id,
        "salary": basic,
        "is_hourly": (emp.salary or 0) <= 0 and (emp.hourly_rate or 0) > 0,
        "hourly_rate": emp.hourly_rate or 0.0,
        "tax_rate": tax_rate,
        "deductions": deductions,
        "allowances": allowances,
        "bonus": bonus,
        # What the company's salary structure would make of this person's pay, when it applies to them.
        "structure": structure,
        # Paid days of the period: working days, the days on the books, loss of pay and what it is made of.
        "days": days,
        "hours_worked": hours_worked,
        "overtime_hours": overtime_hours,
        "overtime_rate": ot_rate,
        "overtime_pay": ot_pay,
        "gross_pay": round(gross, 2),
        "tax_amount": tax_amount,
        "provident_fund": pf_amount, "state_insurance": esi_amount, "professional_tax": pt_amount,
        "total_deductions": round(total_deductions, 2),
        "net_pay": net_pay,
    }


@router.get("/api/employees/{emp_id}/ytd")
def employee_ytd(emp_id: int, request: Request, year: str = "", db: Session = Depends(get_read_db)):
    """Year-to-date totals - required on most statutory payslip formats."""
    client = require_items_access(request, db, "people.manage")
    totals = ytd_totals(db, client.id, emp_id, year)
    # Payslips of this company's own employee prove the employee is there; only with none to add up is it looked for.
    if not totals["payslip_count"] and not db.query(models.DBEmployee.id).filter(
            models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first():
        raise HTTPException(status_code=404, detail="Employee not found")
    return totals


@router.get("/api/hr/stats")
def get_hr_stats(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    E, P = models.DBEmployee, models.DBPayslip

    def count(*where):
        return select(sqlfunc.count(E.id)).where(E.client_id == client.id, *where).scalar_subquery()

    def paid(cond):
        return select(sqlfunc.coalesce(sqlfunc.sum(case((cond, P.net_pay), else_=0)), 0)).where(
            P.client_id == client.id).scalar_subquery()
    # Every figure in one read: they were eight separate trips across the ocean.
    (total, active, onboarding, offboarding, terminated, depts, total_payroll, pending_payroll) = db.query(
        count(), count(E.status == "active"), count(E.status == "onboarding"), count(E.status == "offboarding"),
        count(E.status == "terminated"),
        select(sqlfunc.count(models.DBDepartment.id)).where(models.DBDepartment.client_id == client.id).scalar_subquery(),
        paid(P.status == "Paid"), paid(P.status != "Paid"),
    ).one()
    return {
        "total_employees": total, "active": active, "onboarding": onboarding,
        "offboarding": offboarding, "terminated": terminated,
        "departments": depts,
        "total_payroll": round(float(total_payroll), 2),
        "pending_payroll": round(float(pending_payroll), 2),
    }


@router.put("/api/employees/{emp_id}/set-password")
def set_employee_password(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)    
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp)
    if not body or not body.get("password"):
        raise HTTPException(status_code=400, detail="Password required")
    if not emp.email:
        raise HTTPException(status_code=400, detail="Give them an email address first - they sign in with it")
    validate_password_strength(body["password"])
    emp.password_hash = passwords.hash_password(body["password"])
    log_audit(db, client.id, "employee_password_set", "employee", emp.id, emp.email, "", request)
    db.commit()
    from app.core import login_guard
    login_guard.clear_account(emp.email)              # the Master has just given them a new password
    return {"message": "Password set. They can sign in with their email and this password."}


@router.post("/api/employees/{emp_id}/login-email")
def send_employee_login_email(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Send the login email again: no new account, and their password stands until they use the link."""
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp)
    if not emp.org_email:
        raise HTTPException(status_code=400, detail="Give them an organization email first - the login email goes only there")
    if emp.status == "terminated":
        raise HTTPException(status_code=400, detail="This person has left - they cannot sign in")
    if rate_limiter.is_rate_limited("login-email:%d" % emp.id, max_requests=5, window=600):
        raise HTTPException(status_code=429, detail="Too many login emails for this person. Try again in a few minutes.")
    to = emp.org_email
    log_audit(db, client.id, "employee_login_email_sent", "employee", emp.id, to, "", request)
    ok = resend_login_email(request, db, client.company_name or "Our office", emp)
    return {"ok": ok, "credentials_email_status": emp.credentials_email_status, "credentials_email_at": emp.credentials_email_at,
            "message": ("Login email sent to %s." % to) if ok else "The login email could not be sent. Check the Gmail connection and try again."}


@router.post("/api/employees/{emp_id}/credentials-email")
def email_employee_credentials(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Send a new starter their Employee ID, sign-in email and password, from the HR department. The password is the
    one HR has just set and still has on screen; it must match the saved one, so nothing else can be mailed as it."""
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp)
    to = emp.email or emp.org_email
    if not to:
        raise HTTPException(status_code=400, detail="This employee has no email address to send to")
    password = str((body or {}).get("password") or "")
    if not password or not emp.password_hash or not passwords.verify_password(password, emp.password_hash):
        raise HTTPException(status_code=400, detail="That is not this employee's current password")
    if rate_limiter.is_rate_limited("credentials-email:%d" % emp.id, max_requests=5, window=600):
        raise HTTPException(status_code=429, detail="Too many emails for this person. Try again in a few minutes.")
    log_audit(db, client.id, "employee_credentials_emailed", "employee", emp.id, to, "", request)
    ok = send_credentials_email(request, db, client.company_name or "Our office", emp, password)
    return {"ok": ok, "message": ("Login details sent to %s." % to) if ok
            else "The email could not be sent. Check the Gmail connection in Settings and try again."}


@router.get("/api/onboarding/requirements")
def list_document_requirements(request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    rows = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.client_id == client.id
    ).order_by(models.DBDocumentRequirement.sort_order.asc(),
               models.DBDocumentRequirement.id.asc()).all()
    if not rows:
        rows = seed_default_requirements(db, client.id)
        db.commit()
    return [requirement_to_dict(r) for r in rows]


@router.post("/api/onboarding/requirements")
def create_document_requirement(request: Request, body: DocumentRequirementIn, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    name, applies, due_days, level, reminder = validate_requirement(body, db, client.id)
    clash = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.client_id == client.id,
        sqlfunc.lower(models.DBDocumentRequirement.name) == name.lower(),
    ).first()
    if clash:
        raise HTTPException(status_code=400, detail=f"'{name}' is already on the list")
    row = models.DBDocumentRequirement(
        client_id=client.id, name=name, description=body.description or "",
        doc_type=body.doc_type or "other", is_mandatory=bool(body.is_mandatory),
        due_days=due_days, applies_to=applies,
        requires_expiry=bool(body.requires_expiry), expiry_reminder_days=reminder,
        department_id=owned_or_404(db, models.DBDepartment, client.id, body.department_id, "Department")
        if applies == "department" else None,
        level=level if applies == "level" else "",
        is_active=bool(body.is_active), sort_order=int(body.sort_order or 0),
    )
    db.add(row)
    log_audit(db, client.id, "doc_requirement_created", "requirement", None, name, "", request)
    db.commit()
    db.refresh(row)
    return requirement_to_dict(row)


@router.put("/api/onboarding/requirements/{req_id}")
def update_document_requirement(req_id: int, request: Request, body: DocumentRequirementIn, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    row = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.id == req_id,
        models.DBDocumentRequirement.client_id == client.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Requirement not found")
    name, applies, due_days, level, reminder = validate_requirement(body, db, client.id)
    clash = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.client_id == client.id,
        models.DBDocumentRequirement.id != req_id,
        sqlfunc.lower(models.DBDocumentRequirement.name) == name.lower(),
    ).first()
    if clash:
        raise HTTPException(status_code=400, detail=f"'{name}' is already on the list")
    row.name = name
    row.description = body.description or ""
    row.doc_type = body.doc_type or "other"
    row.is_mandatory = bool(body.is_mandatory)
    row.due_days = due_days
    row.requires_expiry = bool(body.requires_expiry)
    row.expiry_reminder_days = reminder
    row.applies_to = applies
    row.department_id = owned_or_404(db, models.DBDepartment, client.id, body.department_id, "Department") \
        if applies == "department" else None
    row.level = level if applies == "level" else ""
    row.is_active = bool(body.is_active)
    row.sort_order = int(body.sort_order or 0)
    db.flush()
    # Otherwise the change only applies to people hired after it.
    sync_requirement_to_requests(db, client.id, row)
    # Widening the rule should also reach anyone it now covers for the first time.
    if row.is_active:
        for emp in db.query(models.DBEmployee).filter(
            models.DBEmployee.client_id == client.id,
            models.DBEmployee.status != "offboarded",
        ).all():
            assign_document_requests(db, client.id, emp, requirements=[row])
    db.commit()
    return requirement_to_dict(row)


@router.delete("/api/onboarding/requirements/{req_id}")
def delete_document_requirement(req_id: int, request: Request, db: Session = Depends(get_db)):
    """Outstanding requests go with it; anything already submitted is kept so
    the record of what someone provided is not destroyed."""
    client = require_items_access(request, db, "people.manage")
    row = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.id == req_id,
        models.DBDocumentRequirement.client_id == client.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Requirement not found")
    db.query(models.DBDocumentRequest).filter(
        models.DBDocumentRequest.requirement_id == req_id,
        models.DBDocumentRequest.status == "pending",
    ).delete(synchronize_session=False)
    db.query(models.DBDocumentRequest).filter(
        models.DBDocumentRequest.requirement_id == req_id
    ).update({"requirement_id": None}, synchronize_session=False)
    log_audit(db, client.id, "doc_requirement_deleted", "requirement", row.id, row.name, "", request)
    db.delete(row)
    db.commit()
    return {"message": "Requirement removed"}


@router.post("/api/employees/{emp_id}/document-requests/sync")
def sync_employee_document_requests(emp_id: int, request: Request, db: Session = Depends(get_db)):
    """Apply the current requirements to one employee - used after their
    department or level changes, or for staff who predate a new rule."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    created = assign_document_requests(db, client.id, emp)
    db.commit()
    return {"message": f"{len(created)} document request(s) added", "added": len(created)}


@router.get("/api/employees/{emp_id}/document-requests")
def list_employee_document_requests(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    rows = with_request_links(db.query(models.DBDocumentRequest)).filter(
        models.DBDocumentRequest.employee_id == emp_id
    ).order_by(models.DBDocumentRequest.id.asc()).all()
    return [request_to_dict(r) for r in rows]


@router.get("/api/onboarding/document-queue")
def document_review_queue(request: Request, status: str = "submitted", db: Session = Depends(get_read_db)):
    """What employees have sent in, waiting on HR. This is the auto-fetch the
    employee portal feeds."""
    client = require_items_access(request, db, "people.manage")
    query = with_request_links(db.query(models.DBDocumentRequest)).filter(
        models.DBDocumentRequest.client_id == client.id
    )
    if status and status != "all":
        query = query.filter(models.DBDocumentRequest.status == status)
    rows = query.order_by(models.DBDocumentRequest.submitted_at.desc(),
                          models.DBDocumentRequest.id.desc()).all()

    emp_names = {
        e.id: f"{e.first_name} {e.last_name}"
        for e in db.query(models.DBEmployee.id, models.DBEmployee.first_name, models.DBEmployee.last_name).filter(
            models.DBEmployee.client_id == client.id).all()
    }
    out = []
    for r in rows:
        data = request_to_dict(r)
        data["employee_name"] = emp_names.get(r.employee_id, "")
        out.append(data)
    return out


@router.get("/api/onboarding/document-requests/{req_id}/file")
def download_document_request_file(req_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    # The file is deferred on the model; this is the one place it is wanted, so it comes in the same read.
    row = db.query(models.DBDocumentRequest).options(
        joinedload(models.DBDocumentRequest.document).undefer(models.DBDocument.file_data)).filter(
        models.DBDocumentRequest.id == req_id,
        models.DBDocumentRequest.client_id == client.id,
    ).first()
    if not row or not row.document:
        raise HTTPException(status_code=404, detail="No file submitted for this document")
    return {
        "file_name": row.document.file_name, "file_type": row.document.file_type,
        "file_data": row.document.file_data, "name": row.name,
    }


@router.post("/api/onboarding/document-requests/{req_id}/review")
def review_document_request(req_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    body = body or {}
    row = db.query(models.DBDocumentRequest).filter(
        models.DBDocumentRequest.id == req_id,
        models.DBDocumentRequest.client_id == client.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Document request not found")
    if row.status not in ("submitted", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="Nothing has been submitted for this document yet")

    decision = (body.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Decision must be approve or reject")
    note = (body.get("note") or "").strip()
    if decision == "reject" and not note:
        raise HTTPException(
            status_code=400,
            detail="Give a reason so the employee knows what to resubmit",
        )

    row.status = "approved" if decision == "approve" else "rejected"
    row.reviewed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row.reviewed_by = body.get("reviewed_by") or "HR"
    row.review_note = note

    db.add(models.DBNotification(
        client_id=client.id, employee_id=row.employee_id,
        title=f"Document {row.status}: {row.name}",
        message=note or (f"Your {row.name} has been approved." if decision == "approve"
                         else f"Your {row.name} needs resubmitting."),
        type="success" if decision == "approve" else "warning",
    ))
    log_audit(db, client.id, f"document_{row.status}", "document_request", row.id,
              row.name, f"Employee {row.employee_id}", request)
    # Approving the last outstanding document can be what finishes onboarding,
    # so completion is checked here as well as on the checklist.
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == row.employee_id).first()
    maybe_complete_onboarding(db, emp)
    db.commit()
    return request_to_dict(row)


@router.post("/api/onboarding/requirements/{req_id}/template")
def upload_requirement_template(req_id: int, body: RequirementTemplateIn, request: Request,
                                db: Session = Depends(get_db)):
    """Attach a blank form for the employee to download, fill in and return."""
    client = require_items_access(request, db, "people.manage")
    row = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.id == req_id,
        models.DBDocumentRequirement.client_id == client.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Requirement not found")
    validate_candidate_document(body)
    row.template_file_name = body.file_name
    row.template_file_type = body.file_type or ""
    row.template_file_data = body.file_data
    db.commit()
    return {"message": f"Template attached to {row.name}", "template_file_name": row.template_file_name}


@router.delete("/api/onboarding/requirements/{req_id}/template")
def delete_requirement_template(req_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    row = db.query(models.DBDocumentRequirement).filter(
        models.DBDocumentRequirement.id == req_id,
        models.DBDocumentRequirement.client_id == client.id,
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="Requirement not found")
    row.template_file_name = ""
    row.template_file_type = ""
    row.template_file_data = ""
    db.commit()
    return {"message": "Template removed"}


@router.get("/api/onboarding/requirements/{req_id}/template")
def download_requirement_template(req_id: int, request: Request, db: Session = Depends(get_read_db)):
    """Readable by HR and by any employee who has been asked for it."""
    client_id = None
    if request.session.get("client_id"):
        client_id = request.session["client_id"]
    elif request.session.get("employee_id"):
        client_id = request.session.get("employee_client_id")
    if not client_id:
        raise HTTPException(status_code=401, detail="Not authenticated")

    row = db.query(models.DBDocumentRequirement).options(undefer(models.DBDocumentRequirement.template_file_data)).filter(
        models.DBDocumentRequirement.id == req_id,
        models.DBDocumentRequirement.client_id == client_id,
    ).first()
    if not row or not row.template_file_data:
        raise HTTPException(status_code=404, detail="No template attached to this document")
    return {
        "file_name": row.template_file_name,
        "file_type": row.template_file_type,
        "file_data": row.template_file_data,
    }


@router.get("/api/onboarding/expiring-documents")
def expiring_documents(request: Request, days: int = 60, db: Session = Depends(get_read_db)):
    """Approved documents that have expired or are about to.

    Right-to-work and DBS checks lapse quietly; this is what stops a company
    finding out during an audit.
    """
    client = require_items_access(request, db, "people.manage")
    days = max(1, min(days, 365))
    horizon = (datetime.now().date() + timedelta(days=days))
    # Unused: worked out and never read.
    # today = datetime.now().date()

    rows = with_request_links(db.query(models.DBDocumentRequest)).filter(
        models.DBDocumentRequest.client_id == client.id,
        models.DBDocumentRequest.status == "approved",
        models.DBDocumentRequest.expires_on != "",
    ).all()

    emp_names = {
        e.id: f"{e.first_name} {e.last_name}"
        for e in db.query(models.DBEmployee.id, models.DBEmployee.first_name, models.DBEmployee.last_name).filter(
            models.DBEmployee.client_id == client.id).all()
    }
    out = []
    for r in rows:
        expires = _parse_date(r.expires_on)
        if not expires or expires > horizon:
            continue
        data = request_to_dict(r)
        data["employee_name"] = emp_names.get(r.employee_id, "")
        out.append(data)
    out.sort(key=lambda d: d["expires_on"])
    return {
        "expired": [d for d in out if d["is_expired"]],
        "expiring": [d for d in out if not d["is_expired"]],
        "window_days": days,
    }


# HR-side: Create goal for employee
@router.post("/api/employees/{emp_id}/goals")
def create_employee_goal(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_items_access(request, db, "people.manage")
    if not body: body = {}
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    goal = models.DBEmployeeGoal(
        client_id=client.id, employee_id=emp_id,
        title=body.get("title", ""), description=body.get("description", ""),
        target_value=body.get("target_value", 100), current_value=body.get("current_value", 0),
        unit=body.get("unit", "%"), category=body.get("category", "performance"),
        priority=body.get("priority", "medium"), start_date=body.get("start_date", ""),
        due_date=body.get("due_date", ""), created_by="HR",
    )
    db.add(goal)
    note = models.DBNotification(
        client_id=client.id, employee_id=emp_id,
        title="New Goal Assigned", message=f"HR has assigned you a new goal: {goal.title}",
        type="info",
    )
    db.add(note)
    db.commit()
    return {"message": "Goal created", "id": goal.id}


@router.get("/api/employees/{emp_id}/leave-balance")
def get_employee_leave_balance(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    """Entitlement vs. usage, for the HR-side employee record."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return leave_balance_for(db, emp)


@router.put("/api/employees/{emp_id}/leave-entitlement")
def set_employee_leave_entitlement(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Entitlements were hard-coded at 25/10 for everyone; make them per-person."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(
        models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id
    ).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    body = body or {}
    for field, attr in (("annual_days", "annual_leave_entitlement"), ("sick_days", "sick_leave_entitlement")):
        if body.get(field) is not None:
            try:
                value = float(body[field])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{field} must be a number")
            if value < 0 or value > 365:
                raise HTTPException(status_code=400, detail=f"{field} must be between 0 and 365")
            setattr(emp, attr, value)
    log_audit(db, client.id, "leave_entitlement_updated", "employee", emp.id,
              f"{emp.first_name} {emp.last_name}", "", request)
    db.commit()
    return leave_balance_for(db, emp)


@router.get("/api/employees/{emp_id}/goals")
def get_goals_for_employee(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    goals = db.query(models.DBEmployeeGoal).filter(models.DBEmployeeGoal.employee_id == emp_id, models.DBEmployeeGoal.client_id == client.id).order_by(models.DBEmployeeGoal.created_at.desc()).all()
    return [{"id": g.id, "title": g.title, "description": g.description, "target_value": g.target_value, "current_value": g.current_value, "unit": g.unit, "category": g.category, "priority": g.priority, "start_date": g.start_date, "due_date": g.due_date, "status": g.status, "created_by": g.created_by, "department_id": g.department_id} for g in goals]


@router.get("/api/employees/{emp_id}/salary-history")
def salary_history(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return {"salary": emp.salary or 0, "revisions": [revision_payload(r) for r in reversed(revisions(db, client.id, emp.id))]}


@router.post("/api/employees/{emp_id}/increment")
def give_salary_increment(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    client = require_hr_or_master(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    _guard_the_master(request, emp=emp)
    body = body or {}
    rev = give_increment(db, client.id, emp, body.get("mode"), body.get("value"), body.get("effective_date"), body.get("reason"),
                         "Master" if is_master_session(request) else "HR", body.get("valid_until"))
    log_audit(db, client.id, "salary_increment", "employee", emp.id, f"{emp.first_name} {emp.last_name}",
              f"{rev.old_salary:.2f} to {rev.new_salary:.2f} from {rev.effective_date}", request)
    db.commit()
    return {"message": "Salary raised to %.2f" % rev.new_salary, "salary": emp.salary, "revision": revision_payload(rev)}


@router.get("/api/employees/{emp_id}/documents")
def get_documents_for_employee(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, "people.manage")
    docs = db.query(models.DBDocument).filter(models.DBDocument.employee_id == emp_id, models.DBDocument.client_id == client.id).order_by(models.DBDocument.created_at.desc()).all()
    return [{"id": d.id, "title": d.title, "doc_type": d.doc_type, "file_name": d.file_name, "file_size": d.file_size or 0, "uploaded_by": d.uploaded_by, "created_at": d.created_at} for d in docs]


@router.get("/api/employees/{emp_id}/documents/{doc_id}/download")
def download_employee_document(emp_id: int, doc_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, "people.manage")
    doc = db.query(models.DBDocument).options(undefer(models.DBDocument.file_data)).filter(
        models.DBDocument.id == doc_id, models.DBDocument.employee_id == emp_id, models.DBDocument.client_id == client.id).first()
    if not doc or not doc.file_data:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"file_name": doc.file_name, "file_type": doc.file_type, "file_data": doc.file_data}


@router.delete("/api/employees/{emp_id}/documents/{doc_id}")
def delete_employee_document(emp_id: int, doc_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_hr_or_master(request, db, "people.manage")
    doc = db.query(models.DBDocument).filter(
        models.DBDocument.id == doc_id, models.DBDocument.employee_id == emp_id, models.DBDocument.client_id == client.id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    log_audit(db, client.id, "employee_document_removed", "employee", emp_id, doc.title or "", doc.file_name or "", request)
    db.delete(doc)
    db.commit()
    return {"message": "Document removed"}


@router.get("/api/employees/{emp_id}/leave")
def get_leave_for_employee(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "people.manage")
    leaves = db.query(models.DBLeaveRequest).filter(models.DBLeaveRequest.employee_id == emp_id, models.DBLeaveRequest.client_id == client.id).order_by(models.DBLeaveRequest.created_at.desc()).all()
    return [{"id": l.id, "leave_type": l.leave_type, "start_date": l.start_date, "end_date": l.end_date, "days": l.days, "reason": l.reason, "status": l.status, "approved_by": l.approved_by, "created_at": l.created_at} for l in leaves]


@router.post("/api/employees/{emp_id}/documents")
def upload_document(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """A document HR keeps on somebody's file (their Aadhaar, PAN or ESI card, say). The file comes as base64 and
    is held to the same size and type limits as every other upload from outside."""
    client = require_hr_or_master(request, db, "people.manage")
    if not body: body = {}
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    from types import SimpleNamespace
    size = validate_candidate_document(SimpleNamespace(
        file_name=body.get("file_name", ""), file_type=body.get("file_type", ""), file_data=body.get("file_data", "")))
    title = (body.get("title") or "").strip() or os.path.splitext(body.get("file_name", ""))[0]
    doc = models.DBDocument(
        client_id=client.id, employee_id=emp_id,
        title=title[:120], doc_type=(body.get("doc_type") or "other")[:40],
        file_name=body.get("file_name", ""), file_type=body.get("file_type", ""), file_size=size,
        file_data=body.get("file_data", ""), uploaded_by="HR",
    )
    db.add(doc)
    log_audit(db, client.id, "employee_document_added", "employee", emp_id, "%s %s" % (emp.first_name, emp.last_name), title, request)
    note = models.DBNotification(
        client_id=client.id, employee_id=emp_id,
        title="New Document Uploaded", message=f"HR has uploaded a document: {doc.title}",
        type="info",
    )
    db.add(note)
    db.commit()
    return {"message": "Document uploaded", "id": doc.id}


# --- Leave accrual: the company's switch, a person's ledger, and HR's corrections ------------------------------------

@router.get("/api/leave/accrual")
def get_leave_accrual(request: Request, db: Session = Depends(get_read_db)):
    from app.services import leave_accrual
    client = require_items_access(request, db, "people.manage")
    return {"enabled": leave_accrual.enabled(db, client.id), "carry_max": leave_accrual.carry_limits(db, client.id)}


@router.put("/api/leave/accrual")
def put_leave_accrual(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Turns monthly accrual on or off and sets how much carries into the next year. Turning it on credits the months
    of this year already begun, for everybody."""
    from app.services import leave_accrual
    client = require_items_access(request, db, "people.manage")
    require_people_admin(request, db)
    body = body or {}
    limits = {}
    for kind in ("annual", "sick"):
        value = (body.get("carry_max") or {}).get(kind)
        if value is not None:
            try:
                value = float(value)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="The %s leave carried over must be a number of days." % kind)
            if not 0 <= value <= 365:
                raise HTTPException(status_code=400, detail="The %s leave carried over must be 0 to 365 days." % kind)
            limits[kind] = value
    on = bool(body.get("enabled", leave_accrual.enabled(db, client.id)))
    added = leave_accrual.set_accrual(db, client.id, on, limits.get("annual"), limits.get("sick"))
    log_audit(db, client.id, "leave_accrual_changed", "settings", None, "leave_accrual",
              "Monthly accrual %s; carry over %s" % ("on" if on else "off", limits or "unchanged"), request)
    db.commit()
    return {"enabled": on, "carry_max": leave_accrual.carry_limits(db, client.id), "credited": added,
            "message": "Leave accrues monthly" if on else "Everybody has their whole year's leave from January"}


@router.get("/api/employees/{emp_id}/leave-ledger")
def get_leave_ledger(emp_id: int, request: Request, year: int = 0, db: Session = Depends(get_read_db)):
    """A person's leave credits and debits for a year, with leave taken beside them and the running balance."""
    from app.services import leave_accrual
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    year = year or datetime.now().year
    L = models.DBLeaveLedger
    rows = db.query(L).filter(L.employee_id == emp.id, L.entry_date >= "%04d-01-01" % year,
                              L.entry_date <= "%04d-12-31" % year).order_by(L.entry_date, L.id).all()
    return {"year": year, "enabled": leave_accrual.enabled(db, client.id), "balance": leave_balance_for(db, emp, for_year=year),
            "entries": [{"id": r.id, "leave_type": r.leave_type, "kind": r.kind, "date": r.entry_date, "days": round(r.days or 0, 2),
                         "note": r.note, "by": r.created_by} for r in rows]}


@router.post("/api/employees/{emp_id}/leave-ledger")
def adjust_leave_ledger(emp_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """HR's correction to somebody's leave, either way, with the reason kept."""
    client = require_items_access(request, db, "people.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    body = body or {}
    kind = body.get("leave_type")
    if kind not in ("annual", "sick"):
        raise HTTPException(status_code=400, detail="Say which leave: annual or sick.")
    try:
        days = float(body.get("days"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Give the days to add (or take away, as a negative number).")
    if days == 0 or abs(days) > 365:
        raise HTTPException(status_code=400, detail="The days must be something other than 0, and at most 365 either way.")
    note = (body.get("note") or "").strip()
    if len(note) < 3:
        raise HTTPException(status_code=400, detail="Say why: the reason is kept with the entry.")
    by = "Master" if is_master_session(request) else _staff_name(request, db) or "HR"
    now = datetime.now()
    db.add(models.DBLeaveLedger(client_id=client.id, employee_id=emp.id, leave_type=kind, kind="adjustment",
                                period=now.strftime("%Y%m%d%H%M%S%f"), entry_date=now.strftime("%Y-%m-%d"),
                                days=days, note=note[:200], created_by=by))
    log_audit(db, client.id, "leave_adjusted", "employee", emp.id, f"{emp.first_name} {emp.last_name}",
              "%+g %s day(s): %s" % (days, kind, note[:200]), request)
    db.commit()
    return {"message": "Leave adjusted", "balance": leave_balance_for(db, emp)}


# --- Full and final settlement, arrears, Form 16 ---------------------------------------------------------------------

def _payroll_person(request, db, emp_id):
    client = require_hr_or_master(request, db, "payroll.manage")
    emp = db.query(models.DBEmployee).filter(models.DBEmployee.id == emp_id, models.DBEmployee.client_id == client.id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return client, emp


@router.get("/api/employees/{emp_id}/full-and-final")
def get_full_and_final(emp_id: int, request: Request, last_day: str = "", db: Session = Depends(get_read_db)):
    """What is owed to somebody leaving: the final month, leave encashment, gratuity, arrears and unpaid expense claims,
    less the salary advance they still hold. A calculation; nothing is saved or paid by asking."""
    from app.services import settlement
    client, emp = _payroll_person(request, db, emp_id)
    try:
        return settlement.settle(db, emp, last_day or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc) + " (or set their end date).")


@router.get("/api/employees/{emp_id}/arrears")
def get_salary_arrears(emp_id: int, request: Request, db: Session = Depends(get_read_db)):
    """Payslips already issued that a backdated increment leaves short, and by how much."""
    from app.services import settlement
    client, emp = _payroll_person(request, db, emp_id)
    return settlement.arrears(db, emp)


@router.get("/api/employees/{emp_id}/full-and-final.pdf")
def full_and_final_pdf(emp_id: int, request: Request, last_day: str = "", db: Session = Depends(get_read_db)):
    from fastapi.responses import Response
    from app.documents.wo_pdf import inr          # no rupee sign: the PDF font has none
    from app.documents import form_pdf
    from app.services import settlement
    client, emp = _payroll_person(request, db, emp_id)
    if not form_pdf.PDF_AVAILABLE:
        raise HTTPException(503, "The PDF library is not installed on this server.")
    try:
        s = settlement.settle(db, emp, last_day or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc) + " (or set their end date).")
    name = ("%s %s" % (emp.first_name or "", emp.last_name or "")).strip()
    spec = {"title": "Full and final settlement - %s" % name, "footer": client.company_name or "", "blocks": [
        {"type": "banner", "lines": [(client.company_name or "", "banner"), ("FULL AND FINAL SETTLEMENT", "centrebold")]},
        {"type": "pairs", "cols": 2, "rows": [("Employee", name), ("Employee number", emp.employee_id or ""),
                                              ("Joined", s["start_date"]), ("Last working day", s["last_day"]),
                                              ("Service", "%d year(s) completed" % s["service"]["completed_years"]),
                                              ("Last drawn basic", inr(s["last_basic"]))]},
        {"type": "table", "columns": [("Item", 55, "L"), ("Working", 90, "L"), ("Amount (Rs.)", 35, "R")],
         "rows": [[p["item"], p["note"], ("-" + inr(-p["amount"])) if p["amount"] < 0 else inr(p["amount"])] for p in s["parts"]]
                 + [["Total payable" if s["total"] >= 0 else "Recoverable from the employee", "", inr(abs(s["total"]))]],
         "bold_rows": [len(s["parts"])]},
        {"type": "text", "style": "small", "text": "PF, ESI and tax on these amounts are deducted when they are paid."},
        {"type": "signatures", "boxes": [("Prepared by", ""), ("Authorised signatory", ""), ("Received by the employee", name)]},
    ]}
    safe = "".join(ch if ch.isalnum() else "_" for ch in name) or "employee"
    return Response(content=form_pdf.build_form_pdf(spec), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="Full_and_final_%s.pdf"' % safe})


@router.get("/api/employees/{emp_id}/form16")
def employee_form16(emp_id: int, request: Request, fy: str = "", format: str = "pdf", db: Session = Depends(get_read_db)):
    """Form 16 for a financial year (2025-26), Part A and Part B, from the year's payslips."""
    from fastapi.responses import Response
    from app.documents import form_pdf
    from app.services import form16, income_tax
    client, emp = _payroll_person(request, db, emp_id)
    try:
        start_year = form16.parse_fy(fy) if fy else income_tax.fy_start_year(datetime.now().date()) - 1
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    d = form16.data(db, client, emp, start_year)
    if format == "json":
        return d
    if not d["payslips"]:
        raise HTTPException(status_code=404, detail="There are no payslips for %s in %s." % (emp.first_name, d["fy"]))
    if not form_pdf.PDF_AVAILABLE:
        raise HTTPException(503, "The PDF library is not installed on this server.")
    return Response(content=form16.pdf_bytes(d), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="Form16_%s_%s.pdf"' % (emp.employee_id or emp.id, d["fy"])})
