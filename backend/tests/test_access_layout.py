"""Every right has its place on the Access screen, and every action that was the Master's alone has a right of its own."""
from app.core.permissions import ACCESS_AREAS, ACCESS_PLACE, PORTAL_PERMISSIONS, ROLE_PERMISSIONS


def test_every_right_has_an_area_and_a_heading():
    for p in PORTAL_PERMISSIONS:
        assert p["key"] in ACCESS_PLACE, p["key"]
        assert p["area"] in ACCESS_AREAS and p["section"], p["key"]


def test_the_masters_actions_are_rights_the_master_holds_and_gives():
    new = {"jobs.lock", "budget.upload", "records.delete", "holds.release", "retention.release_early", "store.free_issue.approve",
           "journals.approve", "books.lock", "money.void_cleared", "payroll.reopen", "biometric.manage", "devices.approve",
           "settings.company", "settings.approvals", "settings.alerts", "settings.email", "settings.holidays",
           "settings.storage", "settings.errors", "ai.use", "workorders.share"}
    keys = {p["key"] for p in PORTAL_PERMISSIONS}
    assert new <= keys
    assert new <= ROLE_PERMISSIONS["owner"]
    for code, held in ROLE_PERMISSIONS.items():
        if code != "owner":
            assert not (new & held), code            # nobody has them until the Master gives them


# --- The Master's actions, given to a member of staff -------------------------------------------------------------------

import uuid

from conftest import make_employee


def _staff(tenant, portal, extra=""):
    """A plain member of staff, signed in on their own browser, with the rights given on top of their level."""
    email = "given-%s@example.com" % uuid.uuid4().hex[:8]
    emp = make_employee(tenant, email=email, password="Given1234", permission_role="staff", status="active")
    if extra:
        assert tenant.put("/api/employees/%d" % emp["id"], json={"extra_permissions": extra}).status_code == 200
    assert portal.post("/api/employee/auth/login", json={"email": email, "password": "Given1234"}).status_code == 200
    return portal


def test_job_lock_is_the_masters_until_given(tenant, portal):
    job = tenant.post("/api/jobs", json={"name": "Plot 4", "customer_name": "Hill Homes"}).json()
    plain = _staff(tenant, portal)
    assert plain.post("/api/jobs/%d/lock" % job["id"], json={"reason": "Audit"}).status_code == 403
    plain.post("/api/employee/auth/logout")
    given = _staff(tenant, portal, "jobs.lock")
    res = given.post("/api/jobs/%d/lock" % job["id"], json={"reason": "Audit"})
    assert res.status_code == 200, res.text
    assert given.post("/api/jobs/%d/unlock" % job["id"]).status_code == 200


def test_deleting_a_project_is_the_masters_until_given(tenant, portal):
    job = tenant.post("/api/jobs", json={"name": "Plot 5", "customer_name": "Hill Homes"}).json()
    plain = _staff(tenant, portal)
    assert plain.delete("/api/jobs/%d" % job["id"]).status_code == 403
    plain.post("/api/employee/auth/logout")
    given = _staff(tenant, portal, "records.delete")
    res = given.delete("/api/jobs/%d" % job["id"])
    assert res.status_code == 200, res.text


def test_the_settings_open_to_whom_the_master_gives_them(tenant, portal):
    plain = _staff(tenant, portal)
    assert plain.get("/api/settings").status_code == 403
    assert plain.get("/api/storage").status_code == 403
    plain.post("/api/employee/auth/logout")
    given = _staff(tenant, portal, "settings.company,settings.storage")
    assert given.get("/api/settings").status_code == 200
    assert given.get("/api/storage").status_code == 200
    assert given.get("/api/approval-rules").status_code == 403            # not given
    # Everybody reads the holiday calendar; marking a day is given.
    assert given.get("/api/calendar/holidays").status_code == 200
    assert given.post("/api/calendar/holidays", json={"date": "2026-12-31", "name": "Year end"}).status_code == 403


def test_invoices_and_quotes_follow_the_invoices_right(tenant, portal):
    plain = _staff(tenant, portal)
    assert plain.get("/api/invoices").status_code == 403
    plain.post("/api/employee/auth/logout")
    given = _staff(tenant, portal, "invoices.manage")
    assert given.get("/api/invoices").status_code == 200
    assert given.get("/api/quotes").status_code == 200


def test_hr_sees_which_rights_only_the_master_gives(tenant, portal):
    _staff(tenant, portal) and portal.post("/api/employee/auth/logout")
    email = "hr-%s@example.com" % uuid.uuid4().hex[:8]
    make_employee(tenant, email=email, password="Given1234", permission_role="hr", status="active")
    assert portal.post("/api/employee/auth/login", json={"email": email, "password": "Given1234"}).status_code == 200
    cat = portal.get("/api/hr/levels").json()
    flags = {p["key"]: p["master_only"] for p in cat["permissions"]}
    assert flags["jobs.lock"] is True and flags["people.manage"] is False
    assert cat["areas"][0] == "Everyone"
    master = {p["key"]: p["master_only"] for p in tenant.get("/api/hr/levels").json()["permissions"]}
    assert not any(master.values())
