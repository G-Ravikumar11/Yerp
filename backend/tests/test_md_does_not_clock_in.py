"""The MD keeps no attendance: no clock on their pages, a clock-in for them is turned away, and the nightly check never
marks them absent."""
from datetime import date, timedelta

import pytest

import main
from app import models
from app.db import SessionLocal
from app.services.attendance_job import mark_absences
from app.services.employee_portal import attendance_settings_for
from conftest import make_employee, work_every_day


@pytest.fixture(autouse=True)
def _reset_limiter():
    main.rate_limiter._hits.clear()
    yield


def _make_md(emp_id, with_attendance=False, md=True):
    db = SessionLocal()
    try:
        e = db.query(models.DBEmployee).get(emp_id)
        if md:
            e.role, e.permission_role = "md", "md"
        if with_attendance:        # clocked in once, before they were made MD: their attendance would otherwise be kept
            db.add(models.DBAttendance(client_id=e.client_id, employee_id=e.id, date=(date.today() - timedelta(days=1)).isoformat(), clock_in="09:00:00",
                                       status="present"))
        db.commit()
        return e.client_id
    finally:
        db.close()


def test_the_md_cannot_clock_in(client, tenant):
    work_every_day(tenant)
    emp = make_employee(tenant, password="EmpPass123")
    _make_md(emp["id"])
    assert tenant.post("/api/attendance/clock-in", json={"employee_id": emp["id"]}).status_code == 400
    res = client.post("/api/employee/auth/login", json={"email": emp["email"], "password": "EmpPass123"})
    assert res.status_code == 200, res.text
    assert client.get("/api/employee/auth/me").json()["clocks_in"] is False
    assert client.post("/api/employee/attendance/clock-in", json={}).status_code == 403
    # Nor can they set up a phone to clock in from, or ask for a punch's code.
    for path in ("/api/employee/device/register", "/api/employee/device/passkey/options",
                 "/api/employee/device/passkey/verify", "/api/employee/attendance/challenge"):
        assert client.post(path, json={}).status_code == 403, path


def test_anybody_else_still_clocks_in(client, tenant):
    work_every_day(tenant)
    emp = make_employee(tenant, password="EmpPass123")
    client.post("/api/employee/auth/login", json={"email": emp["email"], "password": "EmpPass123"})
    assert client.get("/api/employee/auth/me").json()["clocks_in"] is True
    assert client.post("/api/employee/attendance/clock-in", json={}).status_code == 200


def test_the_md_is_never_marked_absent(tenant):
    work_every_day(tenant)
    md, other = make_employee(tenant), make_employee(tenant)
    client_id = _make_md(md["id"], with_attendance=True)
    _make_md(other["id"], with_attendance=True, md=False)
    db = SessionLocal()
    try:
        absent = {e.id for e in mark_absences(db, client_id, attendance_settings_for(db, client_id), date.today(), ())}
        assert other["id"] in absent, "anybody else with no clock-in is"
        assert md["id"] not in absent
        db.rollback()
    finally:
        db.close()
