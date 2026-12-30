"""The weekly off and each public holiday are the Master's choice, and drafts already made are counted again on them."""
import uuid

import pytest
from fastapi.testclient import TestClient

import main
from app import db as database
from app import models
from app.services.payroll import mark_corrected_days_all
from conftest import make_employee

PERIOD = {"period_start": "2026-11-26", "period_end": "2026-12-25", "pay_date": "2026-12-25"}     # 22 days Monday to Friday, 26 with Saturdays
MONTH = "2026-12"


def week(who, days):
    return who.put("/api/attendance/settings", json={"working_days": days})


def came(emp, *days):
    with database.SessionLocal() as s:
        cid = s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        for d in days:
            s.add(models.DBAttendance(client_id=cid, employee_id=emp["id"], date=d, clock_in="09:00:00", clock_out="18:00:00", total_hours=9, status="completed"))
        s.commit()


ALL_BUT_SUNDAYS = ["2026-11-%02d" % d for d in (26, 27, 28, 30)] + ["2026-12-%02d" % d for d in range(1, 26) if d not in (6, 13, 20)]


def review(tenant):
    return tenant.get("/api/payroll/month/review", params={"month": MONTH}).json()


def row(tenant, emp):
    return next(r for r in review(tenant)["rows"] if r["employee_id"] == emp["id"])


def send(tenant, edits, save=False):
    res = tenant.post("/api/payroll/month/review", json={"month": MONTH, "edits": edits, "save": save})
    assert res.status_code == 200, res.text
    return res.json()


def month(tenant):
    return next(m for m in tenant.get("/api/payroll/months").json() if m["month"] == MONTH)


@pytest.fixture
def drafted(tenant):
    """Two on 26,000 a month, drafted while Saturday was still a day off: one here every day but Sundays, one who missed three."""
    a, b = (make_employee(tenant, first_name=n, salary=26000, tax_rate=0.0) for n in ("Asha", "Bala"))
    came(a, *ALL_BUT_SUNDAYS)
    came(b, *[d for d in ALL_BUT_SUNDAYS if d not in ("2026-11-28", "2026-12-01", "2026-12-02")])        # a Saturday, a Tuesday, a Wednesday
    assert tenant.post("/api/payroll/run", json=PERIOD).status_code == 200
    return a, b


def test_a_payslip_is_made_on_the_masters_week(tenant):
    emp = make_employee(tenant, salary=26000)
    assert week(tenant, "1,2,3,4,5,6").status_code == 200
    r = tenant.post("/api/payroll/preview", json={**PERIOD, "employee_ids": [emp["id"]]}).json()["rows"][0]
    assert r["working_days"] == 26


def test_a_public_holiday_is_a_working_day_until_the_master_marks_it_off(tenant):
    emp = make_employee(tenant, salary=26000)
    week(tenant, "1,2,3,4,5,6")
    listed = [h for h in tenant.get("/api/calendar/holidays", params={"year": 2026}).json() if h["date"] == "2026-12-25"]
    assert listed and not listed[0]["custom"]
    days = lambda: tenant.post("/api/payroll/preview", json={**PERIOD, "employee_ids": [emp["id"]]}).json()["rows"][0]["working_days"]
    assert days() == 26
    made = tenant.post("/api/calendar/holidays", json={"date": "2026-12-25", "name": "Christmas"}).json()["holidays"][0]
    assert days() == 25
    tenant.delete("/api/calendar/holidays/%d" % made["id"])
    assert days() == 26


def test_only_the_master_or_whom_they_allow_changes_the_weekly_off(tenant):
    def login(rights=""):
        email = "p-%s@example.com" % uuid.uuid4().hex[:6]
        emp = make_employee(tenant, email=email, password="Crew1234", permission_role="hr", status="active")
        if rights:
            assert tenant.put("/api/employees/%d" % emp["id"], json={"extra_permissions": rights}).status_code == 200
        c = TestClient(main.app)
        c.__enter__()
        assert c.post("/api/employee/auth/login", json={"email": email, "password": "Crew1234"}).status_code == 200
        return c
    hr, allowed = login(), login("settings.holidays")
    try:
        week(tenant, "1,2,3,4,5,6")
        assert week(hr, "1,2,3,4,5").status_code == 403
        assert hr.put("/api/attendance/settings", json={"working_days": "1,2,3,4,5,6", "grace_minutes": 20}).status_code == 200, "the rest is still HR's"
        assert tenant.get("/api/attendance/settings").json()["grace_minutes"] == 20
        assert week(allowed, "1,2,3,4,5").status_code == 200
    finally:
        hr.__exit__(None, None, None)
        allowed.__exit__(None, None, None)


def test_drafts_are_named_and_counted_again(tenant, drafted):
    a, b = drafted
    assert (month(tenant)["off_days"], review(tenant)["off_days"]) == (0, 0) and row(tenant, b)["paid_days"] == 20
    week(tenant, "1,2,3,4,5,6")
    assert (month(tenant)["off_days"], review(tenant)["off_days"]) == (2, 2)
    edits = {row(tenant, e)["payslip_id"]: {"recount": True} for e in drafted}
    looked = send(tenant, edits)
    assert [(r["paid_days"], r["working_days"], r["gross_pay"]) for r in looked["rows"]] == [(26, 26, 26000), (23, 26, 23000)] and looked["warnings"] == []
    assert row(tenant, a)["working_days"] == 22, "looking keeps nothing"
    send(tenant, edits, save=True)
    assert (row(tenant, b)["paid_days"], row(tenant, b)["lop_days"], month(tenant)["off_days"]) == (23, 3, 0)


def test_a_correction_hr_made_stands_and_is_pointed_out(tenant, drafted):
    _a, b = drafted
    pid = row(tenant, b)["payslip_id"]
    send(tenant, {pid: {"paid_days": 21, "bonus": 500}}, save=True)
    assert row(tenant, b)["days_typed"] is True
    week(tenant, "1,2,3,4,5,6")
    got = send(tenant, {pid: {"recount": True}}, save=True)
    assert (got["rows"][0]["paid_days"], got["rows"][0]["working_days"], got["rows"][0]["bonus"]) == (25, 26, 500), "one day lost, as HR left it"
    assert "corrected by hand" in got["warnings"][0]["reason"]
    back = send(tenant, {pid: {"paid_days": None}}, save=True)["rows"][0]
    assert back["paid_days"] == 23 and back["days_typed"] is False, "an emptied box goes back to the attendance"


def test_days_corrected_in_the_run_stand_too(tenant):
    emp = make_employee(tenant, salary=26000)
    came(emp, "2026-12-01")
    tenant.post("/api/payroll/run", json={**PERIOD, "overrides": {str(emp["id"]): {"paid_days": 22}}})
    week(tenant, "1,2,3,4,5,6")
    assert send(tenant, {row(tenant, emp)["payslip_id"]: {"recount": True}})["rows"][0]["paid_days"] == 26


def test_corrections_from_before_are_known_from_the_audit_log_once(tenant, drafted):
    _a, b = drafted
    pid = row(tenant, b)["payslip_id"]
    send(tenant, {pid: {"paid_days": 21}}, save=True)

    def flag(value=None):
        with database.SessionLocal() as s:
            ps = s.query(models.DBPayslip).filter_by(id=pid).one()
            if value is not None:
                ps.days_typed = value
                s.query(models.DBSettings).filter_by(client_id=ps.client_id, key="corrected_days_marked").delete()
                s.commit()
            return ps.days_typed
    flag(False)
    mark_corrected_days_all()
    assert flag() is True
    send(tenant, {pid: {"paid_days": None}}, save=True)
    mark_corrected_days_all()
    assert flag() is False, "only once: what HR did since is left alone"


def test_an_approved_month_is_not_counted_again(tenant, drafted):
    tenant.post("/api/payroll/month/approve", json={"month": MONTH})
    week(tenant, "1,2,3,4,5,6")
    assert month(tenant)["off_days"] == 0
