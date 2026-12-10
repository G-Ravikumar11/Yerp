"""Under Site Lock a shift is clocked out where it was clocked in: at the same site, or the office."""
from test_job_lock import HOME, OTHER, SITE, clock_in, project, staff_on


def clock_out(browser, at=None, accuracy=20):
    body = {"device_info": "test"}
    if at:
        body.update(latitude=at[0], longitude=at[1])
    if accuracy is not None:
        body["accuracy"] = accuracy
    return browser.post("/api/employee/attendance/clock-out", json=body)


def test_clocking_out_away_from_the_site_is_refused_and_hr_sees_it(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    staff_on(tenant, portal, [site])
    assert clock_in(portal, SITE).status_code == 200
    res = clock_out(portal, HOME)
    assert res.status_code == 403 and "clock out there" in res.json()["detail"]
    assert any(r["reason"].startswith("Clock-out:") for r in tenant.get("/api/attendance/job-lock").json()["refused"])
    assert clock_out(portal, None, accuracy=None).status_code == 403         # no position, no clock-out
    assert clock_out(portal, SITE, accuracy=900).status_code == 403          # too unsure to trust
    assert portal.get("/api/employee/attendance/today").json()["clocked_in"] is True
    assert clock_out(portal, SITE).status_code == 200


def test_another_of_their_own_sites_is_not_where_they_clocked_in(tenant, portal):
    a = project(tenant, "Tellapur Towers", SITE)
    b = project(tenant, "Kokapet Heights", OTHER)
    staff_on(tenant, portal, [a, b])
    assert clock_in(portal, SITE).status_code == 200
    assert clock_out(portal, OTHER).status_code == 403


def test_signing_out_does_not_end_a_shift_held_to_its_place(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    staff_on(tenant, portal, [site])
    assert clock_in(portal, SITE).status_code == 200
    portal.post("/api/employee/auth/logout")
    rows = tenant.get("/api/attendance/job-lock").json()                     # still on: nothing closed it
    assert rows is not None
    from app import models
    from app.db import SessionLocal
    db = SessionLocal()
    try:
        att = db.query(models.DBAttendance).order_by(models.DBAttendance.id.desc()).first()
        assert att.clock_in and not att.clock_out
    finally:
        db.close()


def test_a_traveller_clocks_out_anywhere(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    e = staff_on(tenant, portal, [site])
    assert clock_in(portal, SITE).status_code == 200
    assert tenant.put("/api/attendance/job-lock/exempt/%d" % e["id"], json={"exempt": True}).status_code == 200
    assert clock_out(portal, HOME).status_code == 200


def test_with_site_lock_off_anywhere_will_do(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    staff_on(tenant, portal, [site])
    assert clock_in(portal, SITE).status_code == 200
    assert tenant.put("/api/attendance/settings", json={"job_lock": False}).status_code == 200
    assert clock_out(portal, HOME).status_code == 200
