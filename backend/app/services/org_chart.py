"""The organization chart: who reports to whom, who approves what, and what is waiting on each person.

Nothing here is a record of its own. The tree is each person's Reports to, department, designation and sites, and the
routes are worked out by the very functions that send a document for approval (approval_route, wo_route_plan and the
rest), asked "if this person sent one now, who would sign?". So a change on the Employees, Access or Approval rules
screens shows here at once, and this chart cannot say something the approvals do not do.
"""
import json
from datetime import date

from app import models
from app.constants.approvals import ANYBODY_DECIDES, CHAIN_KIND, GONE_STATUSES, RAISE_RIGHT
from app.constants.projects import JOB_CLOSED_STATUSES
from app.core.currency import inr
from app.core.permissions import (
    DEFAULT_PERMISSION_ROLE,
    EMPLOYEE_LEVELS,
    EMPLOYEE_ROLES,
    PERMISSION_ROLES,
    PORTAL_PERMISSIONS,
    employee_can,
    is_no_access,
    role_rank,
)
from app.core.queries import prime_staff
from app.core.tenant_settings import put_setting, tenant_setting
from app.services import approval_steps, budget_approval, payment_requests, site_cash
from app.services.approvals import (
    APPROVE_RIGHT,
    approval_inbox,
    approval_route,
    approval_thresholds,
    budget_rungs,
    finance_approver_for,
    holders_of,
    raised_by_owner,
)
from app.services.boq import bv_route_plan
from app.services.employee_portal import leave_approvers
from app.services.hr import automatic_reports_to, employee_name, employee_site_ids
from app.services.subcontract_billing import sub_bill_route_plan
from app.services.subcontract_orders import wo_route_plan

ROLE = {r["code"]: r for r in EMPLOYEE_ROLES}
ACCESS = {r["code"]: r for r in PERMISSION_ROLES}
LEVEL_LABEL = {lvl["code"]: lvl["label"] for lvl in EMPLOYEE_LEVELS}
RIGHT_LABEL = {p["key"]: p["label"] for p in PORTAL_PERMISSIONS}


def _here(emp):
    return (emp.status or "active") not in GONE_STATUSES


def _staff(db, client):
    """Everybody still with the company but the Master's own records, and those records' ids: the Master is the top of the
    chart, not a person on it twice."""
    held = prime_staff(db, client.id)
    own = {e.id for e in held["rows"] if e.is_master or raised_by_owner(db, client.id, e.id)}
    return held, [e for e in held["rows"] if _here(e) and e.id not in own], own


def _parents(staff, own):
    """{person: who they hang from, None for the Master}, and those whose line is broken. A loop already in the data is
    cut at its first person, so everybody appears once and nothing goes round for ever."""
    here = {e.id for e in staff}
    line = {e.id: (e.reports_to if e.reports_to in here else None) for e in staff}
    looped = set()
    for start in sorted(line):
        seen, at = set(), start
        while at is not None and at not in seen:
            seen.add(at)
            at = line[at]
        if at is not None and at == start:
            line[start] = None
            looped.add(start)
    left = {e.id for e in staff if e.reports_to and e.reports_to not in here and e.reports_to not in own}
    return line, looped, left


def _below(line, boss, person):
    """Whether `person` is `boss` or under them."""
    while person is not None:
        if person == boss:
            return True
        person = line[person]
    return False


def chart(db, client):
    """Everybody and their place, the sites, the posts nobody holds, and what is not set up."""
    held, staff, own = _staff(db, client)
    line, looped, left = _parents(staff, own)
    dept_rows = db.query(models.DBDepartment.id, models.DBDepartment.name, models.DBDepartment.color).filter(
        models.DBDepartment.client_id == client.id).order_by(models.DBDepartment.name).all()
    departments = {d.id: d.name for d in dept_rows}
    today = _today(db, client)
    jobs = db.query(models.DBJob.id, models.DBJob.number, models.DBJob.name, models.DBJob.status, models.DBJob.manager_id).filter(
        models.DBJob.client_id == client.id).order_by(models.DBJob.number, models.DBJob.id).all()
    filled = {e.role for e in staff if e.role}
    people, marks = [], _head_office_marks(db, client.id)
    for e in staff:
        role, access = ROLE.get(e.role or ""), ACCESS.get((e.permission_role or DEFAULT_PERMISSION_ROLE).lower())
        boss_role = role["reports_to"] if role else None
        flags, suggested = [], None
        if e.id in looped:
            flags.append("loop")
        elif e.id in left:
            flags.append("manager_left")
        elif not e.reports_to and not (role and boss_role is None):       # the MD reports to the Master: nothing missing
            flags.append("no_manager")
        if flags:
            suggested = automatic_reports_to(db, client.id, e.role, e.department_id, e.id)
            if suggested not in line or _below(line, e.id, suggested):
                suggested = None
        if not role and not (e.job_title or "").strip():
            flags.append("no_designation")
        if not e.department_id:
            flags.append("no_department")
        works_on = employee_site_ids(db, e)
        people.append({
            "id": e.id, "code": e.employee_id or "", "name": employee_name(e),
            "title": (e.job_title or "").strip() or (role["label"] if role else ""),
            "role": e.role or "", "role_label": role["label"] if role else "",
            "level": e.level or "", "level_label": LEVEL_LABEL.get(e.level or "", ""),
            "department_id": e.department_id, "department": departments.get(e.department_id, ""),
            "access": (e.permission_role or DEFAULT_PERMISSION_ROLE).lower(), "access_label": access["label"] if access else "",
            "rank": role_rank(e), "status": e.status or "", "can_sign_in": bool(e.password_hash),
            "phone": e.phone or "", "email": e.org_email or e.email or "", "today": today.get(e.id, ""),
            "reports_to": e.reports_to, "parent": line[e.id],
            # Where HR put them, and what they can open: somebody put on no site, or given every site, works on all of them.
            "site_ids": sorted(held["sites"].get(e.id, ())), "works_on": None if works_on is None else sorted(works_on),
            "head_office": marks.get(e.id, _head_office_by_post(e)),
            "flags": flags, "suggested": suggested,
            # The post they would normally answer to, when it is empty.
            "vacant_boss": boss_role if "no_manager" in flags and boss_role and boss_role not in filled else "",
        })
    names = {p["id"]: p["name"] for p in people}
    sites = [{"id": j.id, "number": j.number or "", "name": j.name or "", "status": j.status or "",
              "live": (j.status or "") not in JOB_CLOSED_STATUSES,
              "manager_id": j.manager_id if j.manager_id in names else None,
              "manager_left": bool(j.manager_id and j.manager_id not in names and j.manager_id not in own)} for j in jobs]
    vacant = []
    for code, role in ROLE.items():
        wanted = [e.id for e in staff if e.role in ROLE and ROLE[e.role]["reports_to"] == code]
        if wanted and code not in filled:
            above = ROLE.get(role["reports_to"] or "")
            vacant.append({"code": code, "label": role["label"], "level": role["level"], "department": role["department"],
                           "above": above["label"] if above else "Master", "people": wanted})
    return {"master": {"name": (client.contact_name or "").strip() or client.email or "Master", "company": client.company_name or "",
                       "own_ids": sorted(own)},
            "people": people, "sites": sites,
            "departments": [{"id": d.id, "name": d.name, "color": d.color or ""} for d in dept_rows], "vacant": vacant, "gaps": _gaps(db, client, people, sites),
            # Every post there is, head office's too: the People forms leave those out, and here a vacant one can be filled.
            "designations": [{"code": r["code"], "label": r["label"], "level": r["level"]}
                             for r in sorted(EMPLOYEE_ROLES, key=lambda r: int(r["level"][1:]))],
            "total_employees": len(people)}


def _today(db, client):
    """{person: "in", "done" or "leave"} today. Nothing is said of somebody who has simply not clocked in: they may not clock."""
    day = date.today().isoformat()
    out = {e: "leave" for (e,) in db.query(models.DBLeaveRequest.employee_id).filter(
        models.DBLeaveRequest.client_id == client.id, models.DBLeaveRequest.status == "approved",
        models.DBLeaveRequest.start_date <= day, models.DBLeaveRequest.end_date >= day).all()}
    for e, came, went in db.query(models.DBAttendance.employee_id, models.DBAttendance.clock_in, models.DBAttendance.clock_out).filter(
            models.DBAttendance.client_id == client.id, models.DBAttendance.date == day).all():
        if came:
            out[e] = "done" if went else "in"
    return out


# What the chart calls a change: the audit log's actions about somebody's place, access or site.
CHANGES = {"employee_place_changed": "", "employee_permissions_changed": "Access", "employee_department_changed": "Department",
           "employee_created": "Added", "employee_status_changed": "Status", "job_manager_changed": "",
           "department_created": "Department added", "approval_rules_changed": "Approval rules",
           "approval_flow_changed": "Workflow", "head_office_changed": "", "ho_coordinator_chosen": "HO Coordinator"}

HEAD_OFFICE_KEY = "head_office_people"


def _head_office_marks(db, client_id):
    """{person: True or False} for those somebody put in head office, or took out of it, by hand."""
    try:
        return {int(k): bool(v) for k, v in json.loads(tenant_setting(db, client_id, HEAD_OFFICE_KEY, "") or "{}").items()}
    except (ValueError, AttributeError):
        return {}


def _head_office_by_post(emp):
    role = ROLE.get(emp.role or "")
    return bool(role and role["department"] in ("Head office", "Management", "HR")) or (emp.permission_role or "").lower() in ("ho_qs", "ho_coordinator", "md", "hr")


def mark_head_office(db, client, emp, on):
    """Put somebody in head office on the chart, or take them out. It changes neither their access nor what they sign."""
    marks = _head_office_marks(db, client.id)
    marks.pop(emp.id, None)
    if on != _head_office_by_post(emp):
        marks[emp.id] = on
    put_setting(db, client.id, HEAD_OFFICE_KEY, json.dumps(marks))


def recent_changes(db, client, limit=40):
    """Who changed what about the organization lately, the newest first."""
    rows = db.query(models.DBAuditLog).filter(
        models.DBAuditLog.client_id == client.id, models.DBAuditLog.action.in_(tuple(CHANGES))).order_by(
        models.DBAuditLog.id.desc()).limit(limit).all()
    departments = {str(i): n for i, n in db.query(models.DBDepartment.id, models.DBDepartment.name).filter(
        models.DBDepartment.client_id == client.id).all()}

    def said(r):                     # the log keeps a department by its number
        if r.action != "employee_department_changed" or not (r.details or "").startswith("Department set to "):
            return r.details or ""
        to = r.details[len("Department set to "):]
        return departments.get(to, "none" if to == "none" else "one since removed")
    return [{"id": r.id, "at": r.created_at or "", "by": r.user_name or "", "who": r.entity_name or "", "what": CHANGES[r.action],
             "detail": said(r), "person": r.entity_id if r.entity_type == "employee" else None} for r in rows]


def sheet_rows(data):
    """The chart as rows, in the order it is drawn: each person under their manager, with how far down they stand."""
    names = {p["id"]: p["name"] for p in data["people"]}
    sites = {s["id"]: ("%s %s" % (s["number"], s["name"])).strip() for s in data["sites"]}
    under, rows = {}, []
    for p in sorted(data["people"], key=lambda p: (-p["rank"], p["name"])):
        under.setdefault(p["parent"], []).append(p)
    stack = [(p, 1) for p in reversed(under.get(None, []))]
    while stack:
        p, depth = stack.pop()
        rows.append((depth, p["code"], "    " * (depth - 1) + p["name"], p["title"], p["level"], p["department"], names.get(p["parent"], "Master"),
                     p["access_label"], "Every site" if p["works_on"] is None else ", ".join(sites.get(s, "") for s in p["works_on"]), p["phone"]))
        stack.extend((c, depth + 1) for c in reversed(under.get(p["id"], [])))
    return rows


def _gaps(db, client, people, sites):
    """What is not set, each with what it means for the work. Vacant posts are listed beside these."""
    def flagged(flag):
        return [p["id"] for p in people if flag in p["flags"]]
    live = [s for s in sites if s["live"]]
    placed = {j for p in people for j in p["site_ids"]}
    unmanned = [s["id"] for s in live if not s["manager_id"]]
    out = [
        ("loop", "Reporting in a circle", "Each ends up reporting to themselves. Choose a manager for one of them.", flagged("loop"), []),
        ("manager_left", "Manager has left", "Their manager is no longer with the company, so their approvals skip that step.", flagged("manager_left"), []),
        ("no_manager", "No manager set", "What they send for approval goes by access level, and to the Master when nobody is above them.", flagged("no_manager"), []),
        ("no_designation", "No designation", "The chart cannot say what they do.", flagged("no_designation"), []),
        ("no_department", "No department", "They are in no department.", flagged("no_department"), []),
        ("site_manager", "Sites with no project manager", "Approvals for the site go to whoever holds the right at each level.", [], unmanned),
        ("site_empty", "Sites with nobody posted", "Nobody has been put on the site by name.", [], [s["id"] for s in live if s["id"] not in placed]),
    ]
    rows = [{"key": k, "title": t, "detail": d, "people": p, "sites": s} for k, t, d, p, s in out if p or s]
    for right in ("bills.approve", "subcontracts.approve", "retention.certify", "leave.approve"):
        if not holders_of(db, client.id, right):
            rows.append({"key": "right:" + right, "title": "Nobody on the staff may: %s" % RIGHT_LABEL[right],
                         "detail": "Everything of this kind comes straight to the Master.", "people": [], "sites": []})
    return rows


# --- who approves what --------------------------------------------------------------------------------------------------

def _climbing(db, client_id):
    """The papers signed in turn: (kind, what it is called, the right that signs it, who signs one this person sends)."""
    def chained(kind):
        return lambda e, job: approval_route(db, client_id, kind, e, job)

    def stepped(kind):
        return lambda e, job: approval_steps.route_plan(db, kind, client_id, e, job, {e})
    return [
        ("purchase_order", CHAIN_KIND["purchase_order"][0], APPROVE_RIGHT["purchase_order"], chained("purchase_order")),
        ("bill", "Supplier bill or site cost", APPROVE_RIGHT["bill"], chained("bill")),
        ("subcontract_order", "Contractor work order", "subcontracts.approve", lambda e, job: wo_route_plan(db, client_id, e, job)),
        ("sub_bill", "Contractor RA bill", "subcontracts.approve", lambda e, job: sub_bill_route_plan(db, client_id, e, job)),
        ("work_order", CHAIN_KIND["work_order"][0], APPROVE_RIGHT["work_order"], chained("work_order")),
        ("ra_bill", "RA bill to the client", approval_steps.KINDS["ra_bill"].right, stepped("ra_bill")),
        ("boq_variation", "BOQ extra items & changes", "subcontracts.approve", lambda e, job: bv_route_plan(db, client_id, e, job)),
        ("variation", approval_steps.KINDS["variation"].label, approval_steps.KINDS["variation"].right, stepped("variation")),
        # A registration belongs to no project, so its route is the same whichever site is chosen.
        ("contractor", approval_steps.KINDS["contractor"].label, approval_steps.KINDS["contractor"].right,
         lambda e, job: approval_steps.route_plan(db, "contractor", client_id, e, None, {e})),
        ("retention_release", "Contractor retention release", approval_steps.KINDS["retention_release"].right, stepped("retention_release")),
        ("project_budget", "Project's whole budget", "budgets.approve", lambda e, job: budget_approval.route_for(db, client_id, e, job)),
    ]


def _step(people=(), master=False, note=""):
    return {"people": list(people), "master": master, "note": note}


def _grouped(routes):
    """[(who sends it, steps)] with everybody whose paper goes the same way on one line, the longest line first."""
    lines = {}
    for person, steps in routes:
        key = tuple((tuple(s["people"]), s["master"], s["note"]) for s in steps)
        lines.setdefault(key, ([], steps))[0].append(person)
    return [{"raised_by": who, "steps": steps} for who, steps in sorted(lines.values(), key=lambda x: -len(x[0]))]


def _signs(rungs, own):
    """A route as steps. The Master's own staff record on a line is the Master."""
    steps = []
    for rung in rungs:
        at_master = rung["employee_id"] is None or rung["employee_id"] in own
        steps.append(_step([] if at_master else [rung["employee_id"]], at_master))
    return steps


def approvals(db, client, job=None):
    """For each kind of paper: who may send it and, for each of them, who signs it and in what order - on one site, or
    wherever each person works when no site is chosen."""
    _, staff, own = _staff(db, client)
    job_id = job.id if job is not None else None

    def on_site(e):
        sites = employee_site_ids(db, e)
        return job_id is None or sites is None or job_id in sites
    here = [e for e in staff if not is_no_access(e) and on_site(e)]

    def holders(right):
        return [e.id for e in holders_of(db, client.id, right) if e.id not in own]
    auto_below, finance_above = approval_thresholds(db, client.id)
    purse = finance_approver_for(db, client.id, own) if finance_above else None
    kinds = []
    for kind, label, right, route in _climbing(db, client.id):
        senders = [e for e in here if any(employee_can(e, r) for r in RAISE_RIGHT[kind])]
        notes = []
        if kind in APPROVE_RIGHT:                                  # the paper the two money limits apply to
            if auto_below:
                notes.append("Under %s nobody needs to sign." % inr(auto_below))
            if finance_above:
                notes.append("From %s, %s signs too." % (inr(finance_above), employee_name(purse) if purse else "whoever may pay bills (nobody yet)"))
        if kind in ("purchase_order", "subcontract_order"):
            notes.append("Past the project's budget, it goes on to the last steps under Past the project budget.")
        kinds.append({"kind": kind, "label": label, "climbs": True, "right": right, "right_label": RIGHT_LABEL[right],
                      "holders": holders(right), "notes": notes,
                      # None is the Master's own paper, which only the Master signs.
                      "routes": _grouped((e.id, _signs(route(e.id, job_id) or [{"employee_id": None}], own)) for e in senders)})
    kinds.append({"kind": "budget", "label": "Past the project budget", "climbs": True, "right": "budgets.approve",
                  "right_label": RIGHT_LABEL["budgets.approve"], "holders": holders("budgets.approve"),
                  "notes": ["A purchase or work order past the project's budget, and a budget raised after it was approved."],
                  "routes": [{"raised_by": [], "steps": _signs(budget_rungs(db, client.id), own)}]})
    return {"job_id": job_id, "kinds": kinds + _decided_by_one(db, client, staff, here, own, holders)}


def _decided_by_one(db, client, staff, here, own, holders):
    """What is not signed in turn: any one of the people named decides it, or the Master."""
    def row(kind, label, right, people, notes=(), routes=None):
        return {"kind": kind, "label": label, "climbs": False, "right": right, "right_label": RIGHT_LABEL[right], "holders": holders(right),
                "notes": list(notes), "routes": routes if routes is not None else [{"raised_by": [], "steps": [_step(people, True)]}]}
    leave = _grouped((e.id, [_step([i for i in leave_approvers(db, client.id, e.id) if i not in own], True)]) for e in here)
    rules = payment_requests.approval_rules(db, client.id)
    check, release = ([e.id for e in staff if may(e)] for may in (payment_requests.can_check, payment_requests.can_release))
    pay_steps = [_step(check, True)]
    if rules["md_above"]:
        pay_steps.append(_step(release, True, "Over %s" % inr(rules["md_above"])))
    accounts = [e.id for e in staff if site_cash.can_manage(e)]
    return [
        row("payment_request", "Payment", "payments.approve", check,
            ["Accounts ask, and nobody checks their own request."
             + (" Up to %s needs nobody." % inr(rules["free_below"]) if rules["free_below"] else "")] if rules["on"]
            else ["Switched off in Settings: payments are made without being checked first."],
            [{"raised_by": [], "steps": pay_steps}] if rules["on"] else []),
        row("payroll", "Payroll month", "payroll.manage", holders("payroll.manage")),
        row("leave", "Leave", ANYBODY_DECIDES["leave"], [], ["Somebody above them in the reporting line, or HR."], leave),
        row("expense_claim", "Staff expense claim", "bills.pay", accounts, ["Nobody accepts their own."]),
        row("site_cash", "Site cash spent", "bills.pay", accounts, ["Nobody accepts their own."]),
        row("journal", "Journal voucher", ANYBODY_DECIDES["journal"], holders(ANYBODY_DECIDES["journal"])),
        row("steel_issue", "Steel past the BBS allowance", ANYBODY_DECIDES["steel_issue"], holders(ANYBODY_DECIDES["steel_issue"])),
        row("free_issue", "Free-issue material past its allowance", ANYBODY_DECIDES["free_issue"], holders(ANYBODY_DECIDES["free_issue"])),
        row("device", "Phone for clock-in", ANYBODY_DECIDES["device"], holders(ANYBODY_DECIDES["device"])),
    ]


# --- what is waiting ----------------------------------------------------------------------------------------------------

def waiting_counts(db, client):
    """({person: how many papers wait on them now}, {person: since when the oldest has}), 0 being the Master: what each would
    find in their own Approvals, worked out from one read of everything waiting."""
    held, _, own = _staff(db, client)
    counts, oldest = {}, {}
    deciders = {}
    able = [e for e in held["rows"] if _here(e)]

    def anybody(item):
        kind = item["kind"]
        if kind == "leave":                       # theirs directly, or HR: further up they may decide it, but are not asked
            asks = held["by_id"].get(item["not_for"])
            return [i for i in leave_approvers(db, client.id, item["not_for"])
                    if (asks and asks.reports_to == i) or employee_can(held["by_id"][i], "people.manage")]
        key = (kind, item.get("stage"))
        if key not in deciders:
            if kind == "payment_request":
                may = payment_requests.can_release if item["stage"] == "AWAITING_MD" else payment_requests.can_check
            elif kind in ("site_cash", "expense_claim"):
                may = site_cash.can_manage
            else:
                right = ANYBODY_DECIDES[kind]
                may = lambda e: employee_can(e, right)  # noqa: E731 - used before `right` moves on
            deciders[key] = [e.id for e in able if may(e)]
        return deciders[key]
    for item in approval_inbox(db, client, None):
        on = [item["desk"]] if item["desk"] is not None else [0] + [i for i in anybody(item) if i != item["not_for"]]
        for person in {0 if i in own else i for i in on}:
            counts[person] = counts.get(person, 0) + 1
            since = (item["since"] or "")[:10]
            if since and since < oldest.get(person, "9"):
                oldest[person] = since
    return counts, oldest


def waiting_on(db, client, emp):
    """The papers waiting on one person (None: the Master), exactly as their own Approvals lists them."""
    keep = ("key", "kind", "kind_label", "number", "party", "project", "amount", "raised_by", "since")
    return [{k: i[k] for k in keep} for i in approval_inbox(db, client, emp) if i["mine"]]
