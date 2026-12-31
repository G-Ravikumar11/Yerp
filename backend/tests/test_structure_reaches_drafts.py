"""A salary structure changed after a month was drafted: its drafts are named, and worked out again on the new one."""
from conftest import make_employee
from test_person_salary_structure import OWN, save

DEC = {"period_start": "2026-12-01", "period_end": "2026-12-31", "pay_date": "2026-12-31"}


def drafted(tenant, **typed):
    emp = make_employee(tenant, salary=72000, tax_rate=0.0)
    res = tenant.post("/api/payroll/run", json={**DEC, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): typed}})
    assert res.status_code == 200, res.text
    return emp


def off(tenant):
    month = next(m for m in tenant.get("/api/payroll/months").json() if m["month"] == "2026-12")
    review = tenant.get("/api/payroll/month/review", params={"month": "2026-12"}).json()
    assert month["off_structure"] == review["off_structure"]
    return review["off_structure"]


def again(tenant):
    ids = [r["payslip_id"] for r in tenant.get("/api/payroll/month/review", params={"month": "2026-12"}).json()["rows"]]
    res = tenant.post("/api/payroll/month/review", json={"month": "2026-12", "edits": {i: {"recount": True} for i in ids}, "save": True})
    assert res.status_code == 200, res.text
    return res.json()["rows"]


def parts(row):
    return {x["name"]: x["amount"] for x in row["earnings"]}


def change(tenant, name, **values):
    c = next(c for c in tenant.get("/api/salary-structure").json()["components"] if c["name"] == name)
    res = tenant.put("/api/salary-structure/%d" % c["id"], json=values)
    assert res.status_code == 200, res.text


def test_the_companys_structure_reaches_the_drafts(tenant):
    drafted(tenant, paid_days=11, bonus=1000, extras=[{"name": "Uniform", "kind": "deduction", "amount": 300}])
    assert off(tenant) == 0
    before = again(tenant)[0]
    change(tenant, "Conveyance", percent=15)            # the net stays: Spcl allowance gives way
    assert off(tenant) == 1
    row = again(tenant)[0]
    assert off(tenant) == 0
    assert parts(row)["Conveyance"] == round(parts(before)["Conveyance"] * 1.5, 2)
    assert (row["net_pay"], row["paid_days"], row["bonus"], row["extras"]) == (before["net_pay"], 11, 1000, before["extras"])


def test_a_persons_own_structure_reaches_their_draft_alone(tenant):
    emp, _other = drafted(tenant), drafted(tenant)
    save(tenant, emp)
    assert off(tenant) == 1
    again(tenant)
    assert off(tenant) == 0
    save(tenant, emp, [{**p, "amount": 6000} if p["name"] == "Site allowance" else p for p in OWN])
    assert off(tenant) == 1, "a fixed amount changed"


def test_an_approved_month_is_left_alone(tenant):
    drafted(tenant)
    assert tenant.post("/api/payroll/month/approve", json={"month": "2026-12"}).status_code == 200
    change(tenant, "Conveyance", percent=15)
    assert next(m for m in tenant.get("/api/payroll/months").json() if m["month"] == "2026-12")["off_structure"] == 0
