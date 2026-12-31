"""Safety, Quality, Planning and P&M Engineer: offered as base roles, each signing off its own part of a site and no other."""
import uuid
from datetime import datetime, timedelta

import pytest

from app.core.permissions import PERMISSION_ROLES, ROLE_PERMISSIONS
from conftest import make_employee

NEW = {"safety_engineer": "Safety Engineer", "quality_engineer": "Quality Engineer",
       "planning_engineer": "Planning Engineer", "pm_engineer": "P&M Engineer"}
MONEY = {"bills.approve", "bills.pay", "subcontracts.approve", "payments.approve", "bills.view_all", "billing.manage", "boq.prices"}


@pytest.fixture
def signed(tenant, portal):
    def go(role, extra=""):
        email = "eng-%s@example.com" % uuid.uuid4().hex[:8]
        emp = make_employee(tenant, email=email, password="Given1234", permission_role=role, status="active")
        if extra:
            assert tenant.put("/api/employees/%d" % emp["id"], json={"extra_permissions": extra}).status_code == 200
        portal.post("/api/employee/auth/logout")
        assert portal.post("/api/employee/auth/login", json={"email": email, "password": "Given1234"}).status_code == 200
        return portal
    return go


@pytest.fixture
def job(tenant):
    return tenant.post("/api/jobs", json={"name": "Plot 9", "customer_name": "Hill Homes"}).json()["id"]


def incident(c, job):
    res = c.post("/api/safety/incidents", json={"job_id": job, "kind": "Near miss", "description": "Loose board on the scaffold"})
    assert res.status_code == 200, res.text
    return res.json()["incident"]["id"]


def close(c, iid):
    return c.post("/api/safety/incidents/%d/close" % iid, json={"root_cause": "Not tied", "corrective_action": "Tied"}).status_code


def checklist(c):
    return c.post("/api/qc/checklists", json={"name": "Slab pour", "items": [{"item": "Cover blocks"}]}).status_code


def test_they_are_offered_as_base_roles_and_as_posts(tenant):
    data = tenant.get("/api/hr/levels").json()
    offered = {r["code"]: r["label"] for r in data["permission_roles"] if not r.get("retired")}
    posts = {r["code"]: r["access"] for r in data["roles"]}
    for code, label in NEW.items():
        assert offered[code] == label and posts[code] == code


def test_no_two_roles_on_offer_carry_the_same_rights():
    held = [frozenset(r["permissions"]) for r in PERMISSION_ROLES if r["code"] in NEW]
    others = [frozenset(r["permissions"]) for r in PERMISSION_ROLES if r["code"] not in NEW]
    assert len(set(held)) == len(NEW) and not set(held) & set(others)


def test_none_of_them_approves_money_or_signs_off_the_whole_site():
    for code in NEW:
        assert not ROLE_PERMISSIONS[code] & (MONEY | {"site.signoff", "sites.all"}), code


def test_a_safety_engineer_signs_off_safety_and_nothing_else(signed, job):
    c = signed("safety_engineer")
    assert close(c, incident(c, job)) == 200
    end = (datetime.now() + timedelta(hours=4)).strftime("%Y-%m-%d %H:%M")
    assert c.post("/api/safety/permits", json={"job_id": job, "kind": "nonsense", "valid_to": end}).status_code == 400   # allowed in, then checked
    assert checklist(c) == 403


def test_a_quality_engineer_signs_off_quality_and_nothing_else(signed, job):
    c = signed("quality_engineer")
    assert checklist(c) == 200
    assert close(c, incident(c, job)) == 403


def test_the_others_sign_off_neither(signed, job):
    for role in ("planning_engineer", "pm_engineer"):
        c = signed(role)
        assert checklist(c) == 403
        assert close(c, incident(c, job)) == 403


def test_whoever_signs_off_site_work_still_signs_off_both(signed, job):
    c = signed("site_engineer")
    assert checklist(c) == 200
    assert close(c, incident(c, job)) == 200


def test_open_incidents_wait_for_the_safety_engineer(signed, job):
    c = signed("safety_engineer")
    incident(c, job)
    assert {w["kind"] for w in c.get("/api/employee/today").json()["waiting"]} == {"incidents"}
