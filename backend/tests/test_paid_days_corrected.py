"""HR may correct the paid days attendance made: somebody forgot to clock in, or the machine was down."""
import pytest

from app import db as database
from app import models
from conftest import make_employee

PERIOD = {"period_start": "2026-10-01", "period_end": "2026-10-31", "pay_date": "2026-10-31"}      # 22 working days


@pytest.fixture
def missed(tenant):
    """On 22,000 a month, with a clock-in on 2 of October's 22 working days."""
    emp = make_employee(tenant, salary=22000)
    with database.SessionLocal() as s:
        cid = s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        for day in ("2026-10-01", "2026-10-05"):
            s.add(models.DBAttendance(client_id=cid, employee_id=emp["id"], date=day, clock_in="09:00:00", status="present"))
        s.commit()
    return emp


def preview(tenant, emp, **typed):
    return tenant.post("/api/payroll/preview", json={**PERIOD, "overrides": {str(emp["id"]): typed} if typed else None})


def corrections(emp):
    with database.SessionLocal() as s:
        cid = s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        return [a.details for a in s.query(models.DBAuditLog).filter_by(client_id=cid, action="payroll_days_corrected").all()]


def test_the_preview_pays_the_days_typed(tenant, missed):
    was = preview(tenant, missed).json()["rows"][0]
    now = preview(tenant, missed, paid_days=22).json()["rows"][0]
    assert (was["paid_days"], was["lop_days"]) == (2, 20) and (now["paid_days"], now["lop_days"]) == (22, 0)
    assert was["gross_pay"] > 0 and now["gross_pay"] == pytest.approx(11 * was["gross_pay"], abs=0.1)
    assert preview(tenant, missed, paid_days=0).json()["rows"][0]["gross_pay"] == 0, "nought is a figure, not a blank"


@pytest.mark.parametrize("bad", [23, -1])
def test_more_days_than_the_period_has_are_refused(tenant, missed, bad):
    assert preview(tenant, missed, paid_days=bad).status_code == 400


def test_the_payslip_keeps_the_days_and_the_audit_log_the_change(tenant, missed):
    res = tenant.post("/api/payroll/run", json={**PERIOD, "overrides": {str(missed["id"]): {"paid_days": 21.5}}})
    assert res.status_code == 200, res.text
    slip = tenant.get("/api/payslips").json()[0]
    assert (slip["paid_days"], slip["lop_days"]) == (21.5, 0.5)
    assert len(corrections(missed)) == 1 and corrections(missed)[0].endswith("2 to 21.5")


def test_somebody_paid_by_the_hour_has_no_paid_days(tenant):
    emp = make_employee(tenant, salary=0, hourly_rate=100, pay_frequency="hourly")
    assert preview(tenant, emp, paid_days=10).status_code == 400
    assert preview(tenant, emp, hours_worked=10).json()["rows"][0]["gross_pay"] == 1000


def test_a_payslip_already_made_can_be_corrected(tenant, missed):
    full = preview(tenant, missed, paid_days=22).json()["rows"][0]["gross_pay"]
    tenant.post("/api/payroll/run", json=PERIOD)
    sid = tenant.get("/api/payslips").json()[0]["id"]
    res = tenant.put("/api/payslips/%d" % sid, json={"paid_days": 22})
    assert res.status_code == 200, res.text
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert slip["gross_pay"] == full and slip["paid_days"] == 22 and slip["lop_days"] == 0
    assert corrections(missed)[0].endswith("2 to 22")
    assert tenant.put("/api/payslips/%d" % sid, json={"paid_days": 40}).status_code == 400


def test_a_corrected_payslip_equals_one_made_with_those_days(tenant, missed):
    tenant.post("/api/payroll/run", json=PERIOD)
    sid = tenant.get("/api/payslips").json()[0]["id"]
    tenant.put("/api/payslips/%d" % sid, json={"paid_days": 17})
    fixed = tenant.get("/api/payslips/%d" % sid).json()
    tenant.delete("/api/payslips/%d" % sid)
    tenant.post("/api/payroll/run", json={**PERIOD, "overrides": {str(missed["id"]): {"paid_days": 17}}})
    made = tenant.get("/api/payslips/%d" % tenant.get("/api/payslips").json()[0]["id"]).json()
    for key in ("gross_pay", "total_deductions", "net_pay", "basic_salary", "paid_days", "lop_days"):
        assert fixed[key] == made[key], key


def test_a_payslip_without_a_structure_is_corrected_too(tenant, missed):
    res = tenant.post("/api/payslips", json={"employee_id": missed["id"], **PERIOD, "use_structure": False})
    sid = res.json()["id"]
    assert tenant.put("/api/payslips/%d" % sid, json={"paid_days": 11}).json()["gross_pay"] == pytest.approx(11000, abs=0.05)


def test_a_paid_payslip_is_not_corrected(tenant, missed):
    tenant.post("/api/payroll/run", json=PERIOD)
    sid = tenant.get("/api/payslips").json()[0]["id"]
    tenant.post("/api/payslips/%d/mark-paid" % sid)
    assert tenant.put("/api/payslips/%d" % sid, json={"paid_days": 22}).status_code == 409
