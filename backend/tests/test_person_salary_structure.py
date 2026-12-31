"""HR decides what one person's salary is made of, and what is added or taken off for one month, and sees all of it."""
import pytest

from app import db as database
from app import models
from conftest import make_employee

PERIOD = {"period_start": "2026-10-01", "period_end": "2026-10-31", "pay_date": "2026-10-31"}      # 22 working days
OWN = [{"name": "Basic", "kind": "earning", "basis": "percent", "percent": 50, "counts_as": "basic"},
       {"name": "HRA", "kind": "earning", "basis": "percent", "percent": 20},
       {"name": "Site allowance", "kind": "earning", "basis": "fixed", "amount": 5000},
       {"name": "Special", "kind": "earning", "basis": "balance"},
       {"name": "Canteen", "kind": "deduction", "basis": "fixed", "amount": 600}]


@pytest.fixture
def emp(tenant):
    return make_employee(tenant, salary=72000, tax_rate=0.0)


def url(emp):
    return "/api/employees/%d/salary-structure" % emp["id"]


def save(tenant, emp, parts=OWN, **more):
    return tenant.put(url(emp), json={"parts": parts, **more})


def row(tenant, emp, **typed):
    res = tenant.post("/api/payroll/preview", json={**PERIOD, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): typed}})
    assert res.status_code == 200, res.text
    return res.json()["rows"][0]


def named(items):
    return {x["name"]: x["amount"] for x in items}


def adds_up(r):
    return round(sum(x["amount"] for x in r["earnings"]) - sum(x["amount"] for x in r["deductions"]) + r["reimbursement"], 2)


def run(tenant, emp, **typed):
    res = tenant.post("/api/payroll/run", json={**PERIOD, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): typed}})
    assert res.status_code == 200, res.text
    return next(p["id"] for p in tenant.get("/api/payslips").json() if p["employee_id"] == emp["id"])


def test_until_hr_changes_it_a_person_has_the_companys_structure(tenant, emp):
    got = tenant.get(url(emp)).json()
    assert got["own"] is False and got["salary"] == 72000 and (got["pf_enabled"], got["esi_enabled"], got["pt_enabled"]) == (True, True, True)
    assert [p["name"] for p in got["parts"]] == ["Basic", "HRA", "Conveyance", "Medical allowance", "Spcl allowance"], "PF is the law's"


def test_the_persons_own_parts_make_their_pay_and_nobody_elses(tenant, emp):
    other = make_employee(tenant, salary=72000, tax_rate=0.0)
    assert save(tenant, emp).json()["own"] is True
    r = row(tenant, emp)
    assert named(r["earnings"]) == {"Basic": 36000, "HRA": 14400, "Site allowance": 5000, "Special": 16600}
    assert named(r["deductions"]) == {"Canteen": 600, "PF": 3000, "Professional tax": 200}
    assert r["gross_pay"] == 72000 and r["net_pay"] == 72000 - 3800 == adds_up(r)
    assert "Conveyance" in named(row(tenant, other)["earnings"])


def test_days_lost_reduce_the_earnings_and_not_the_deductions(tenant, emp):
    save(tenant, emp)
    r = row(tenant, emp, paid_days=11)
    assert named(r["earnings"])["Site allowance"] == 2500 and r["gross_pay"] == 36000 and named(r["deductions"])["Canteen"] == 600


def test_it_lasts_and_the_payslip_carries_it(tenant, emp):
    save(tenant, emp)
    slip = tenant.get("/api/payslips/%d" % run(tenant, emp)).json()
    assert {l["name"] for l in slip["lines"]} == {"Basic", "HRA", "Site allowance", "Special", "Canteen", "PF"} and slip["other_deductions"] == 600
    assert tenant.get(url(emp)).json()["parts"][2]["amount"] == 5000


def test_back_to_the_companys(tenant, emp):
    save(tenant, emp)
    assert tenant.delete(url(emp)).json()["own"] is False
    assert "Conveyance" in named(row(tenant, emp)["earnings"])


@pytest.mark.parametrize("parts,says", [
    ([], "at least one"),
    ([{**OWN[0], "percent": 101}], "from 0 to 100"),
    ([OWN[0], {"name": "Car", "kind": "earning", "basis": "fixed", "amount": 40000}], "more than the salary"),
    ([OWN[0], {**OWN[1], "name": " basic "}], "twice"),
    ([OWN[1], OWN[3]], "basic pay"),
    ([OWN[0], OWN[3], {**OWN[3], "name": "Other"}], "Only one"),
    ([OWN[0], {"name": "Loan", "kind": "deduction", "basis": "balance"}], "Only an earning"),
    ([OWN[0], {"name": "PF", "kind": "deduction", "basis": "fixed", "amount": 1}], "place of its own"),
    ([OWN[0], {"name": "", "kind": "earning"}], "name"),
    ([{**OWN[0], "percent": "lots"}], "number"),
])
def test_a_structure_that_makes_no_sense_is_refused(tenant, emp, parts, says):
    res = save(tenant, emp, parts)
    assert res.status_code == 400 and says in res.json()["detail"], res.text
    assert tenant.get(url(emp)).json()["own"] is False


def test_pf_esi_and_professional_tax_can_be_switched_off_for_somebody(tenant, emp):
    save(tenant, emp, pf_enabled=False, pt_enabled=False)
    assert named(row(tenant, emp)["deductions"]) == {"Canteen": 600}
    assert tenant.get("/api/employees/%d" % emp["id"]).json()["pf_enabled"] is False


def test_somebody_with_no_salary_can_be_given_one_here(tenant):
    emp = make_employee(tenant, salary=0, tax_rate=0.0)
    res = tenant.post("/api/payroll/preview", json={**PERIOD, "employee_ids": [emp["id"]]}).json()
    assert "no salary on their record" in res["warnings"][0]["reason"]
    assert save(tenant, emp).status_code == 400
    assert save(tenant, emp, salary=30000).json()["salary"] == 30000
    assert row(tenant, emp)["gross_pay"] == 30000
    save(tenant, emp, salary=90000)
    assert tenant.get(url(emp)).json()["salary"] == 30000, "a salary already there is changed on the record, as an increment"


def test_somebody_not_paid_by_the_month_is_refused(tenant):
    emp = make_employee(tenant, salary=0, hourly_rate=100, pay_frequency="hourly")
    assert save(tenant, emp).status_code == 400


def test_a_lower_salary_is_never_passed_by_fixed_amounts(tenant, emp):
    save(tenant, emp, [OWN[0], {"name": "Car", "kind": "earning", "basis": "fixed", "amount": 36000}])
    tenant.put("/api/employees/%d" % emp["id"], json={"salary": 60000, "salary_correction": True})
    assert row(tenant, emp)["gross_pay"] == 60000


EXTRAS = [{"name": "Diwali gift", "kind": "earning", "amount": 2000}, {"name": "Damaged phone", "kind": "deduction", "amount": 750.5}]


def test_add_ons_and_deductions_for_one_month(tenant, emp):
    was = row(tenant, emp, paid_days=11)
    r = row(tenant, emp, paid_days=11, extras=EXTRAS)
    assert r["gross_pay"] == was["gross_pay"] + 2000 and r["net_pay"] == round(was["net_pay"] + 2000 - 750.5 - 120, 2) == adds_up(r), "and PF on half of the add-on"
    sid = run(tenant, emp, extras=EXTRAS)
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert {l["name"]: l["basis"] for l in slip["lines"]}["Diwali gift"] == "once"
    assert tenant.get("/api/payroll/months").json()[0]["off_salary"] == 0, "an add-on is on top of the salary, not a mistake in it"
    assert tenant.get(url(emp)).json()["own"] is False, "for the month alone"


@pytest.mark.parametrize("bad", [[{"name": "X", "kind": "earning"}], [{"name": "", "kind": "earning", "amount": 5}], [{"name": "X", "kind": "gift", "amount": 5}],
                                 [{"name": "X", "kind": "earning", "amount": -5}], [{"name": "Bonus", "kind": "earning", "amount": 5}], "lots"])
def test_an_add_on_that_makes_no_sense_is_refused(tenant, emp, bad):
    res = tenant.post("/api/payroll/preview", json={**PERIOD, "overrides": {str(emp["id"]): {"extras": bad}}})
    assert res.status_code == 400


def test_a_blank_row_is_left_out(tenant, emp):
    assert row(tenant, emp, extras=[{"name": "", "kind": "earning", "amount": None}])["gross_pay"] == 72000


def test_add_ons_are_this_months_income_only_for_the_tax(tenant):
    emp = make_employee(tenant, salary=150000, tax_rate=0.0)
    typed = [{"name": "One time award", "kind": "earning", "amount": 50000}]
    assert row(tenant, emp, extras=typed)["tax_amount"] == row(tenant, emp, bonus=50000)["tax_amount"]


def test_somebody_paid_by_the_hour_gets_them_too(tenant):
    emp = make_employee(tenant, salary=0, hourly_rate=100, pay_frequency="hourly", tax_rate=0.0)
    r = row(tenant, emp, hours_worked=10, extras=EXTRAS)
    assert r["gross_pay"] == 3000 and r["net_pay"] == 2249.5 == adds_up(r)
    slip = tenant.get("/api/payslips/%d" % run(tenant, emp, hours_worked=10, extras=EXTRAS)).json()
    assert "Diwali gift" in slip["notes"]


def test_deductions_past_the_pay_are_pointed_out(tenant, emp):
    res = tenant.post("/api/payroll/preview", json={**PERIOD, "overrides": {str(emp["id"]): {
        "paid_days": 1, "extras": [{"name": "Loan", "kind": "deduction", "amount": 9000}]}}}).json()
    assert "more than the pay" in res["warnings"][0]["reason"]


def test_a_draft_already_made_can_be_given_both(tenant, emp):
    sid = run(tenant, emp, extras=EXTRAS[:1])
    put = lambda **b: tenant.put("/api/payslips/%d" % sid, json=b)
    assert put(extras=EXTRAS[1:]).json()["gross_pay"] == 72000
    save(tenant, emp)
    assert put(refill=True).status_code == 200
    names = {l["name"] for l in tenant.get("/api/payslips/%d" % sid).json()["lines"]}
    assert "Site allowance" in names and "Damaged phone" in names and "Conveyance" not in names and "Diwali gift" not in names
    put(paid_days=11)
    slip = tenant.get("/api/payslips/%d" % sid).json()
    assert {l["name"]: l["amount"] for l in slip["lines"]}["Damaged phone"] == 750.5 and slip["gross_pay"] == 36000
    put(reapply_structure=True)
    assert "Damaged phone" in {l["name"] for l in tenant.get("/api/payslips/%d" % sid).json()["lines"]}


def test_they_are_carried_over_when_a_month_is_made_again(tenant, emp):
    from app.services import pay_period
    import json
    sid = tenant.post("/api/payslips", json={"employee_id": emp["id"], "period_start": "2026-11-01", "period_end": "2026-11-30", "pay_date": "2026-11-30"}).json()["id"]
    tenant.put("/api/payslips/%d" % sid, json={"extras": EXTRAS})
    with database.SessionLocal() as s:
        cid = s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        pay_period.put_setting(s, cid, pay_period.KEY, json.dumps([{"from_month": "2026-11", "start_day": 26, "first_start": "2026-10-26"}]))
        s.commit()
    assert len(tenant.post("/api/payroll/month/redraft", json={"month": "2026-11"}).json()["created"]) == 1
    slip = tenant.get("/api/payslips/%d" % tenant.get("/api/payslips").json()[0]["id"]).json()
    assert {"Diwali gift", "Damaged phone"} <= {l["name"] for l in slip["lines"]}


def test_the_pdf_and_register_show_them(tenant, emp):
    import io
    import openpyxl
    from pypdf import PdfReader
    save(tenant, emp)
    sid = run(tenant, emp, extras=EXTRAS)
    pdf = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(tenant.get("/api/payslips/%d/pdf" % sid).content)).pages)
    sheet = openpyxl.load_workbook(io.BytesIO(tenant.get("/api/payslips/register.xlsx", params={"ids": str(sid)}).content)).active
    head = next(r for r in sheet.iter_rows(values_only=True) if r and r[0] == "Payslip No.")
    for name in ("Site allowance", "Canteen", "Diwali gift", "Damaged phone"):
        assert name in pdf and name in head, name


def test_another_company_and_ordinary_staff_cannot_touch_it(tenant, second_tenant, emp):
    assert second_tenant.get(url(emp)).status_code == 404 and second_tenant.put(url(emp), json={"parts": OWN}).status_code == 404


def test_deleting_somebody_takes_their_structure_with_them(tenant, emp):
    save(tenant, emp)
    assert tenant.delete("/api/employees/%d" % emp["id"]).status_code == 200
    with database.SessionLocal() as s:
        assert s.query(models.DBEmployeePayPart).filter_by(employee_id=emp["id"]).count() == 0
