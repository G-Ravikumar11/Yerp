"""Whatever the salary is split into, a payslip's earnings come to the salary on the employee's record for the days paid."""
from types import SimpleNamespace

import pytest

from app import db as database
from app import models
from app.services import income_tax, statutory
from app.services.salary_structure import SEEDED_KEY, give_balance_all
from conftest import make_employee

PERIOD = {"period_start": "2026-10-01", "period_end": "2026-10-31", "pay_date": "2026-10-31"}      # 22 working days


def preview(tenant, emp, **typed):
    res = tenant.post("/api/payroll/preview", json={**PERIOD, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): typed}})
    assert res.status_code == 200, res.text
    return res.json()["rows"][0]


def parts(tenant):
    return {c["name"]: c for c in tenant.get("/api/salary-structure").json()["components"]}


def client_id(emp):
    with database.SessionLocal() as s:
        return s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id


def as_it_was_before(emp):
    """The company's list as companies had it: Spcl allowance left to be typed, and the mark of that time."""
    with database.SessionLocal() as s:
        cid = client_id(emp)
        s.query(models.DBPayComponent).filter_by(client_id=cid, name="Spcl allowance").update({"basis": "manual"})
        s.query(models.DBSettings).filter_by(client_id=cid, key=SEEDED_KEY).update({"value": "1"})
        s.commit()


def test_72000_for_18_of_22_days(tenant):
    row = preview(tenant, make_employee(tenant, salary=72000), paid_days=18)
    assert row["gross_pay"] == 58909.09 and row["basic_salary"] == 23563.64 and row["monthly_salary"] == 72000


@pytest.mark.parametrize("salary", [9999, 21000, 33689.55, 72000, 170000])
@pytest.mark.parametrize("days", [22, 18, 9.5, 1])
def test_every_salary_and_every_number_of_days(tenant, salary, days):
    row = preview(tenant, make_employee(tenant, salary=salary), paid_days=days)
    assert row["gross_pay"] == pytest.approx(salary * days / 22, abs=0.011)


def test_a_list_with_nothing_for_the_rest_gets_a_line_for_it(tenant):
    emp = make_employee(tenant, salary=50000)
    assert tenant.delete("/api/salary-structure/%d" % parts(tenant)["Spcl allowance"]["id"]).status_code == 200
    sid = tenant.post("/api/payslips", json={"employee_id": emp["id"], **PERIOD}).json()["id"]
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert slip["gross_pay"] == 50000 and {l["name"]: l["amount"] for l in slip["lines"]}["Special allowance"] == 15000


def test_the_form_shows_what_the_payslip_will_pay(tenant):
    emp = make_employee(tenant, salary=72000)
    got = tenant.get("/api/employees/%d/pay-details" % emp["id"], params={k: PERIOD[k] for k in ("period_start", "period_end")}).json()
    sid = tenant.post("/api/payslips", json={"employee_id": emp["id"], **PERIOD}).json()["id"]
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert got["gross_pay"] == slip["gross_pay"] == 72000 and got["net_pay"] == slip["net_pay"]


def test_the_parts_cannot_pass_the_salary_or_both_take_the_rest(tenant):
    make_employee(tenant)
    p = parts(tenant)
    put = lambda name, **b: tenant.put("/api/salary-structure/%d" % p[name]["id"], json=b).status_code
    assert put("Basic", percent=71) == 400 and put("Basic", percent=70) == 200
    assert put("HRA", basis="balance") == 400 and put("PF", basis="balance") == 400
    assert put("Spcl allowance", basis="manual") == 200 and put("HRA", basis="balance") == 200


def test_companies_from_before_are_put_right_once(tenant):
    emp = make_employee(tenant)
    parts(tenant)
    as_it_was_before(emp)
    give_balance_all()
    assert parts(tenant)["Spcl allowance"]["basis"] == "balance" and parts(tenant)["HRA"]["basis"] == "manual"
    tenant.put("/api/salary-structure/%d" % parts(tenant)["Spcl allowance"]["id"], json={"basis": "manual"})
    give_balance_all()
    assert parts(tenant)["Spcl allowance"]["basis"] == "manual", "HR's own choice afterwards is left alone"


@pytest.fixture
def short(tenant):
    """A payslip as they were made before: 72,000 for 18 of 22 days, its special allowance blank, so 70% of the pay."""
    emp = make_employee(tenant, salary=72000)
    tenant.post("/api/payroll/run", json={**PERIOD, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): {"paid_days": 18, "bonus": 1000}}})
    slip = tenant.get("/api/payslips").json()[0]
    with database.SessionLocal() as s:
        s.query(models.DBPayslipLine).filter_by(payslip_id=slip["id"], name="Spcl allowance").update({"basis": "manual", "amount": 0})
        s.query(models.DBPayslip).filter_by(id=slip["id"]).update({"gross_pay": 42236.37, "net_pay": 40236.37})
        s.commit()
    return emp, slip["id"]


def off(tenant):
    return tenant.get("/api/payroll/months").json()[0]["off_salary"]


def test_drafts_already_made_are_found_and_put_right(tenant, short):
    _emp, sid = short
    assert off(tenant) == 1
    res = tenant.post("/api/payroll/month/rework", json={"month": "2026-10"})
    assert res.status_code == 200, res.text
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert slip["gross_pay"] == 59909.09 and slip["bonus"] == 1000 and slip["paid_days"] == 18
    assert off(tenant) == 0 and tenant.post("/api/payroll/month/rework", json={"month": "2026-10"}).status_code == 400


def test_an_amount_typed_for_hra_is_kept_and_comes_out_of_the_rest(tenant, short):
    _emp, sid = short
    with database.SessionLocal() as s:
        s.query(models.DBPayslipLine).filter_by(payslip_id=sid, name="HRA").update({"amount": 10000})
        s.commit()
    tenant.post("/api/payroll/month/rework", json={"month": "2026-10"})
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert {l["name"]: l["amount"] for l in slip["lines"]}["HRA"] == 10000 and slip["gross_pay"] == 59909.09


def test_correcting_the_days_pays_the_whole_salary_too(tenant, short):
    _emp, sid = short
    assert tenant.put("/api/payslips/%d" % sid, json={"paid_days": 22}).json()["gross_pay"] == 73000


def test_an_approved_month_is_left_alone(tenant, short):
    tenant.post("/api/payroll/month/approve", json={"month": "2026-10"})
    assert off(tenant) == 0 and tenant.post("/api/payroll/month/rework", json={"month": "2026-10"}).status_code == 409


def test_a_salary_corrected_after_the_draft_is_noticed(tenant):
    emp = make_employee(tenant, salary=60000)
    tenant.post("/api/payslips", json={"employee_id": emp["id"], **PERIOD})
    assert off(tenant) == 0
    tenant.put("/api/employees/%d" % emp["id"], json={"salary": 66000})
    assert off(tenant) == 0, "a raise given today is not October's salary"
    tenant.put("/api/employees/%d" % emp["id"], json={"salary": 60000, "salary_correction": True})
    with database.SessionLocal() as s:
        s.query(models.DBSalaryRevision).filter_by(employee_id=emp["id"]).delete()
        s.commit()
    tenant.put("/api/employees/%d" % emp["id"], json={"salary": 72000, "salary_correction": True})
    assert off(tenant) == 1


def test_esi_goes_by_the_salary_not_by_what_a_short_month_came_to(tenant):
    away = preview(tenant, make_employee(tenant, salary=60000, pt_enabled=False, tax_rate=0.0), paid_days=5)
    assert away["gross_pay"] < 21000 and away["total_deductions"] == pytest.approx(away["gross_pay"] / 2 * 0.12, abs=0.01), "PF only"
    low = SimpleNamespace(salary=20000, pay_frequency="monthly", esi_enabled=True)
    assert statutory.state_insurance(low, 22000) == (165.0, 715.0), "overtime does not put anybody out of ESI"


def test_tax_looks_ahead_at_the_full_salary_after_a_short_month():
    full = income_tax.tds_for_month(0, 0, 150000, 0, "2025-04-30", 150000)
    short = income_tax.tds_for_month(0, 0, 50000, 0, "2025-04-30", 150000)
    assert short == round(income_tax.annual_tax(50000 + 150000 * 11, 2025)["total_tax"] / 12, 2) and 0 < short < full
