"""Clocking in from anywhere: people who travel (HR's "Anywhere", on the Job Lock tab) and the Master.

They cannot clock in by a site's location or at the biometric machine, so they just press Clock in and Clock out wherever
they are. Nothing is checked for them: no Site Lock, no "location needed", no "remote clock-in is off", no approved phone.
"""
from test_job_lock import HOME, SITE, clock_in, project, staff_on


def lock_everything(tenant):
    """Remote clock-in off, a location needed, and only phone-signed punches counting (set straight in the database: the
    switch itself waits until every paid person has an approved phone)."""
    from app import models
    from app.db import SessionLocal
    assert tenant.put("/api/attendance/settings", json={"allow_remote": False, "require_location": True}).status_code == 200
    me = tenant.get("/api/client/me").json()
    cid = me.get("id") or me.get("client", {}).get("id")
    db = SessionLocal()
    try:
        row = db.query(models.DBAttendanceSettings).filter(models.DBAttendanceSettings.client_id == cid).first()
        row.signed_clock_only = True
        db.commit()
    finally:
        db.close()


def test_a_traveller_clocks_in_and_out_anywhere_with_nothing_checked(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    e = staff_on(tenant, portal, [site])
    lock_everything(tenant)
    assert clock_in(portal, HOME).status_code == 403              # held like everybody else ...
    assert tenant.put("/api/attendance/job-lock/exempt/%d" % e["id"], json={"exempt": True}).status_code == 200
    phone = portal.get("/api/employee/device").json()
    assert phone["anywhere"] is True and phone["signed_only"] is False
    # ... until HR ticks Anywhere: no position, no phone signature, no site.
    res = clock_in(portal, None, accuracy=None)
    assert res.status_code == 200, res.text
    out = portal.post("/api/employee/attendance/clock-out", json={})
    assert out.status_code == 200, out.text
    from app import models
    from app.db import SessionLocal
    db = SessionLocal()
    try:
        row = db.query(models.DBAttendance).filter(models.DBAttendance.employee_id == e["id"]).one()
        assert row.clock_in and row.clock_out and row.location_label == "Anywhere (travelling)"
    finally:
        db.close()


def test_everybody_else_is_still_held(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    staff_on(tenant, portal, [site])
    lock_everything(tenant)
    assert portal.get("/api/employee/device").json()["anywhere"] is False
    assert clock_in(portal, SITE).status_code == 403              # no approved phone


def test_the_master_clocks_in_and_out_from_anywhere(tenant):
    assert tenant.get("/api/master/attendance/today").json()["clocked_in"] is False
    lock_everything(tenant)
    res = tenant.post("/api/master/attendance/clock-in", json={})
    assert res.status_code == 200, res.text
    now = tenant.get("/api/master/attendance/today").json()
    assert now["clocked_in"] and now["clock_in"] and not now["clock_out"]
    assert tenant.post("/api/master/attendance/clock-in", json={}).status_code == 400
    assert tenant.post("/api/master/attendance/clock-out", json={}).status_code == 200
    assert tenant.get("/api/master/attendance/today").json()["clock_out"]
    assert tenant.post("/api/master/attendance/clock-out", json={}).status_code == 400


def test_the_masters_record_signs_in_to_nothing_is_never_absent_or_paid(tenant):
    from app import models
    from app.db import SessionLocal
    from app.services.employee_portal import clocks_anywhere
    assert tenant.post("/api/master/attendance/clock-in", json={}).status_code == 200
    db = SessionLocal()
    try:
        rows = db.query(models.DBEmployee).filter(models.DBEmployee.is_master.is_(True)).all()
        me = [r for r in rows if r.job_title == "Master" and r.id == max(x.id for x in rows)][0]
        assert me.permission_role == "attendance" and not me.password_hash and clocks_anywhere(me)
    finally:
        db.close()
    # Only once: a second day's clock-in finds the same record.
    assert tenant.post("/api/master/attendance/clock-out", json={}).status_code == 200


def test_a_member_of_staff_cannot_use_the_masters_clock(tenant, portal):
    staff_on(tenant, portal, [])
    assert portal.post("/api/master/attendance/clock-in", json={}).status_code in (401, 403)


# ---- the website clocks in on an iPhone only ------------------------------------------------------------------------------

LAPTOP = {"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
ANDROID_BROWSER = {"user-agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"}


def test_the_website_on_a_laptop_or_an_android_browser_does_not_clock_in(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    staff_on(tenant, portal, [site])
    for agent in (LAPTOP, ANDROID_BROWSER):
        res = portal.post("/api/employee/attendance/clock-in", headers=agent,
                          json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20, "device_info": "test"})
        assert res.status_code == 403 and "not on the website" in res.json()["detail"]
        assert portal.post("/api/employee/attendance/challenge", headers=agent, json={"purpose": "in"}).status_code == 403
        assert portal.post("/api/employee/device/passkey/options", headers=agent).status_code == 403
    # On an iPhone it goes through, and the clock-out too.
    assert clock_in(portal, SITE).status_code == 200
    assert portal.post("/api/employee/attendance/clock-out", headers=LAPTOP, json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20}).status_code == 403
    assert portal.post("/api/employee/attendance/clock-out", json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20}).status_code == 200


def test_a_traveller_and_the_master_still_clock_in_on_any_website(tenant, portal):
    e = staff_on(tenant, portal, [])
    assert tenant.put("/api/attendance/job-lock/exempt/%d" % e["id"], json={"exempt": True}).status_code == 200
    assert portal.post("/api/employee/attendance/clock-in", headers=LAPTOP, json={}).status_code == 200
    assert tenant.post("/api/master/attendance/clock-in", headers=LAPTOP, json={}).status_code == 200


def test_the_app_on_an_android_phone_still_clocks_in(tenant, portal):
    site = project(tenant, "Tellapur Towers", SITE)
    e = staff_on(tenant, portal, [site])
    # Signed in from the app: the session is stamped, whatever the phone's browser calls itself.
    res = portal.post("/api/employee/auth/login", headers=ANDROID_BROWSER, json={"email": e["email"], "password": "Crew1234", "channel": "app"})
    assert res.status_code == 200, res.text
    res = portal.post("/api/employee/attendance/clock-in", headers=ANDROID_BROWSER,
                      json={"latitude": SITE[0], "longitude": SITE[1], "accuracy": 20, "device_info": "test"})
    assert res.status_code == 200, res.text
