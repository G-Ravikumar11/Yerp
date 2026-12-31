"""A draft month gone through in one table: what each net is made of, corrected and saved together."""
import pytest

from app import db as database
from app import models
from conftest import make_employee

PERIOD = {"period_start": "2026-10-01", "period_end": "2026-10-31", "pay_date": "2026-10-31"}      # 22 working days
MONTH = "2026-10"


@pytest.fixture
def two(tenant):
    """Two drafts: 22,000 and 72,000 a month, both here every day."""
    people = [make_employee(tenant, first_name=n, salary=s, tax_rate=0.0) for n, s in (("Asha", 22000), ("Bala", 72000))]
    assert tenant.post("/api/payroll/run", json=PERIOD).status_code == 200
    return people


def review(tenant):
    res = tenant.get("/api/payroll/month/review", params={"month": MONTH})
    assert res.status_code == 200, res.text
    return res.json()


def row(tenant, emp):
    return next(r for r in review(tenant)["rows"] if r["employee_id"] == emp["id"])


def send(tenant, edits, save=False):
    return tenant.post("/api/payroll/month/review", json={"month": MONTH, "edits": edits, "save": save})


def adds_up(r):
    return round(sum(x["amount"] for x in r["earnings"]) - sum(x["amount"] for x in r["deductions"]) + r["reimbursement"], 2)


def test_every_draft_is_a_row_like_the_runs_preview(tenant, two):
    got = review(tenant)
    assert [r["name"].split()[0] for r in got["rows"]] == ["Asha", "Bala"] and got["warnings"] == []
    r = got["rows"][1]
    assert r["gross_pay"] == 72000 == sum(x["amount"] for x in r["earnings"]) and r["net_pay"] == adds_up(r) and (r["paid_days"], r["working_days"]) == (22, 22)
    fresh = tenant.post("/api/payroll/preview", json={**PERIOD, "skip_existing": False}).json()["rows"]
    same = next(x for x in fresh if x["employee_id"] == two[1]["id"])
    assert {k: r[k] for k in ("earnings", "deductions", "net_pay", "monthly_salary")} == {k: same[k] for k in ("earnings", "deductions", "net_pay", "monthly_salary")}


def test_what_the_law_takes_has_figures_of_its_own(tenant, two):
    fresh = tenant.post("/api/payroll/preview", json={**PERIOD, "skip_existing": False}).json()["rows"]
    for r in review(tenant)["rows"] + fresh:
        named = {d["name"]: d["amount"] for d in r["deductions"]}
        assert r["employee_pf"] > 0
        assert (r["employee_pf"], r["employee_esi"], r["professional_tax"]) == tuple(named.get(n, 0) for n in ("PF", "ESI", "Professional tax"))


def test_changes_are_worked_out_first_and_kept_only_when_saved(tenant, two):
    a, b = (row(tenant, e)["payslip_id"] for e in two)
    edits = {a: {"paid_days": 11}, b: {"bonus": 1000, "extras": [{"name": "Uniform", "kind": "deduction", "amount": 300}]}}
    looked = send(tenant, edits).json()
    assert [r["gross_pay"] for r in looked["rows"]] == [11000, 73000] and all(r["net_pay"] == adds_up(r) for r in looked["rows"])
    assert row(tenant, two[0])["gross_pay"] == 22000, "looking keeps nothing"
    saved = send(tenant, edits, save=True)
    assert saved.json()["saved"] == 2 and [r["net_pay"] for r in saved.json()["rows"]] == [r["net_pay"] for r in looked["rows"]]
    now = row(tenant, two[1])
    assert now["gross_pay"] == 73000 and now["extras"] == [{"name": "Uniform", "kind": "deduction", "amount": 300}]
    assert tenant.get("/api/payslips/%d" % a).json()["paid_days"] == 11
    with database.SessionLocal() as s:
        said = [x.details for x in s.query(models.DBAuditLog).filter_by(action="payslip_updated", entity_id=a).all()]
    assert len(said) == 1 and said[0].startswith("Reviewed: net")


def test_one_refused_change_saves_none_and_says_who(tenant, two):
    a, b = (row(tenant, e)["payslip_id"] for e in two)
    res = send(tenant, {a: {"paid_days": 10}, b: {"paid_days": 40}}, save=True)
    assert res.status_code == 400 and res.json()["detail"].startswith("Bala")
    assert row(tenant, two[0])["paid_days"] == 22
    assert send(tenant, {a: {"bonus": -5}}).status_code == 400 and send(tenant, {a: {"bonus": "lots"}}).status_code == 400
    assert send(tenant, {999999: {"bonus": 5}}).status_code == 409


def test_a_tax_hr_typed_stays_until_they_clear_it(tenant, two):
    pid = row(tenant, two[1])["payslip_id"]
    send(tenant, {pid: {"tax_amount": 4000}}, save=True)
    send(tenant, {pid: {"paid_days": 20}}, save=True)
    assert row(tenant, two[1])["tax_amount"] == 4000
    tenant.put("/api/payslips/%d" % pid, json={"extras": []})
    assert row(tenant, two[1])["tax_amount"] == 4000, "changed from the payslip too"
    send(tenant, {pid: {"tax_amount": None}}, save=True)
    assert row(tenant, two[1])["tax_amount"] == 0


def test_a_tax_typed_in_the_run_stays_as_well(tenant):
    emp = make_employee(tenant, salary=72000, tax_rate=0.0)
    tenant.post("/api/payroll/run", json={**PERIOD, "overrides": {str(emp["id"]): {"tax_amount": 2500}}})
    send(tenant, {row(tenant, emp)["payslip_id"]: {"paid_days": 20}}, save=True)
    assert row(tenant, emp)["tax_amount"] == 2500


def test_a_new_salary_structure_reaches_the_draft(tenant, two):
    r = row(tenant, two[1])
    tenant.put("/api/employees/%d/salary-structure" % two[1]["id"], json={"parts": [
        {"name": "Basic", "kind": "earning", "basis": "percent", "percent": 60, "counts_as": "basic"}, {"name": "Rest", "kind": "earning", "basis": "balance"}]})
    got = send(tenant, {r["payslip_id"]: {"refill": True, "paid_days": 11}}, save=True).json()["rows"][0]
    assert {x["name"]: x["amount"] for x in got["earnings"]} == {"Basic": 21600, "Rest": 14400}


def test_somebody_drafted_with_no_salary_is_given_one_without_starting_again(tenant):
    emp = make_employee(tenant, salary=0, tax_rate=0.0)
    with database.SessionLocal() as s:
        cid = s.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        for day in ("2026-10-01", "2026-10-05"):
            s.add(models.DBAttendance(client_id=cid, employee_id=emp["id"], date=day, clock_in="09:00:00", status="present"))
        s.commit()
    tenant.post("/api/payroll/run", json=PERIOD)
    r = row(tenant, emp)
    assert r["net_pay"] == 0 and r["has_lines"] is False and "no salary" in review(tenant)["warnings"][0]["reason"]
    tenant.put("/api/employees/%d/salary-structure" % emp["id"], json={"salary": 22000, "parts": [{"name": "Basic", "kind": "earning", "basis": "balance", "counts_as": "basic"}]})
    got = send(tenant, {r["payslip_id"]: {"refill": True}}, save=True).json()["rows"][0]
    assert (got["paid_days"], got["working_days"], got["gross_pay"]) == (2, 22, 2000), "their attendance is counted now"
    assert send(tenant, {r["payslip_id"]: {"paid_days": 22}}).json()["rows"][0]["gross_pay"] == 22000


def test_somebody_paid_by_the_hour_is_paid_for_the_hours_corrected(tenant):
    emp = make_employee(tenant, salary=0, hourly_rate=100, pay_frequency="hourly", tax_rate=0.0)
    tenant.post("/api/payroll/run", json={**PERIOD, "overrides": {str(emp["id"]): {"hours_worked": 10}}})
    pid = row(tenant, emp)["payslip_id"]
    assert send(tenant, {pid: {"hours_worked": 40}}, save=True).json()["rows"][0]["gross_pay"] == 4000


def test_an_advance_may_be_taken_back_up_to_what_is_held(tenant, two):
    with database.SessionLocal() as s:
        e = s.query(models.DBEmployee).filter_by(id=two[0]["id"]).one()
        s.add(models.DBMoneyEntry(client_id=e.client_id, number="OUT-1", direction="OUT", party_type="staff", party_name="%s %s" % (e.first_name, e.last_name),
                                  doc_type="on_account", amount=5000, paid_on="2026-10-02"))
        s.commit()
    r = row(tenant, two[0])
    assert r["advance_balance"] == 5000
    assert send(tenant, {r["payslip_id"]: {"advance_recovery": 6000}}).status_code == 400
    got = send(tenant, {r["payslip_id"]: {"advance_recovery": 3000}}, save=True).json()["rows"][0]
    assert got["advance_recovery"] == 3000 and got["advance_balance"] == 5000, "its own recovery does not eat into what it may take"
    assert row(tenant, two[0])["advance_balance"] == 5000


def test_only_a_draft_month_and_only_unpaid_payslips(tenant, two):
    pid = row(tenant, two[0])["payslip_id"]
    tenant.post("/api/payslips/%d/mark-paid" % pid)
    assert [r["employee_id"] for r in review(tenant)["rows"]] == [two[1]["id"]]
    assert send(tenant, {pid: {"bonus": 5}}).status_code == 409
    tenant.post("/api/payroll/month/approve", json={"month": MONTH})
    assert tenant.get("/api/payroll/month/review", params={"month": MONTH}).status_code == 409 and send(tenant, {}).status_code == 409


def test_another_company_sees_none_of_it(tenant, second_tenant, two):
    pid = row(tenant, two[0])["payslip_id"]
    assert review(second_tenant)["rows"] == [] and send(second_tenant, {pid: {"bonus": 5}}, save=True).status_code == 409
