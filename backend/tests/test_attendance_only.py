"""People kept for attendance only sign in on the phone app, and there they only clock in and out and register their
phone. The website still refuses them, and so does everything else in the app."""
from datetime import datetime

from app import db as database, models
from conftest import make_employee


def attendance_only(tenant, password="Clock12345"):
    emp = make_employee(tenant, password=password)
    with database.SessionLocal() as s:
        s.get(models.DBEmployee, emp["id"]).permission_role = "attendance"
        s.commit()
    return emp


def sign_in(portal, emp, channel):
    return portal.post("/api/employee/auth/login", json={"email": emp["email"], "password": "Clock12345", "channel": channel})


def test_the_website_still_turns_them_away(portal, tenant):
    emp = attendance_only(tenant)
    res = sign_in(portal, emp, "web")
    assert res.status_code == 403 and "phone app" in res.json()["detail"]
    assert portal.get("/api/employee/auth/me").status_code == 401


def test_on_the_phone_they_clock_in_and_out_and_register_a_phone_only(portal, tenant):
    emp = attendance_only(tenant)
    assert sign_in(portal, emp, "app").status_code == 200
    me = portal.get("/api/employee/auth/me").json()
    assert me["attendance_only"] is True and me["permissions"] == []
    assert portal.get("/api/employee/device").status_code == 200
    assert portal.get("/api/employee/attendance/today").status_code == 200
    res = portal.post("/api/employee/attendance/clock-in", json={})
    assert res.status_code == 200, res.text
    with database.SessionLocal() as s:
        att = s.query(models.DBAttendance).filter(models.DBAttendance.employee_id == emp["id"],
                                                  models.DBAttendance.date == datetime.now().strftime("%Y-%m-%d")).first()
        assert att is not None and att.clock_in
    assert portal.post("/api/employee/attendance/clock-out", json={}).status_code == 200
    # Nothing else: not their leave, payslips, documents or the company's records.
    for path in ("/api/employee/leave", "/api/employee/dashboard", "/api/employee/profile", "/api/employee/notifications"):
        res = portal.get(path)
        assert res.status_code == 403 and "clock in and out" in res.json()["detail"], path
    assert portal.post("/api/employee/leave", json={"leave_type": "annual", "start_date": "2026-03-02", "end_date": "2026-03-03"}).status_code == 403
    assert portal.post("/api/employee/auth/logout").status_code == 200
