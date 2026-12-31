"""The PF, ESI and professional tax rules are the company's to change, from a pay month on."""
import copy
from datetime import date
from types import SimpleNamespace
import uuid

import pytest
from fastapi.testclient import TestClient

import main
from app import db as database
from app import models
from app.documents import ecr
from app.services import statutory as s, statutory_rules
from app.services.payroll import december_on_the_new_rules_all
from conftest import make_employee

SEP = {"period_start": "2026-09-01", "period_end": "2026-09-30", "pay_date": "2026-09-30"}
DEC = {"period_start": "2026-12-01", "period_end": "2026-12-31", "pay_date": "2026-12-31"}
NEW = s.FROM_OCTOBER_2026


def person(**kw):
    return SimpleNamespace(**{**dict(pf_enabled=True, esi_enabled=True, pt_enabled=True, pt_state="TS", pay_frequency="monthly", salary=72000), **kw})


def rules(**pf):
    out = copy.deepcopy(NEW)
    out["pf"].update(pf)
    return out


@pytest.mark.parametrize("basic,gross,pf,epf,eps", [
    (27692.31, 69230.77, 3000, 917.5, 2082.5),        # over the 25,000: twelve per cent of 25,000
    (12000, 30000, 1800, 550.5, 1249.5),              # basic is 40%: PF is on half the gross, 15,000
    (18000, 30000, 2160, 660.6, 1499.4),              # basic past half: the basic itself
    (6800, 17000, 1020, 311.95, 708.05),
])
def test_pf_from_october_2026(basic, gross, pf, epf, eps):
    assert s.provident_fund(person(), basic, gross, NEW) == (pf, epf, eps)


def test_pf_before_it():
    assert s.provident_fund(person(), 27692.31, 69230.77, s.BEFORE) == (1800, 550.5, 1249.5)
    assert s.provident_fund(person(), 12000, 30000, s.BEFORE)[0] == 1440


def test_pay_above_the_maximum_as_the_company_chooses():
    assert s.provident_fund(person(), 40000, 80000, rules(above="employee")) == (4800, 917.5, 2082.5)
    assert s.provident_fund(person(), 40000, 80000, rules(above="both")) == (4800, 2717.5, 2082.5)
    assert s.provident_fund(person(), 40000, 80000, rules(max_wage=0))[0] == 4800, "0 is no maximum"


def test_whole_rupees_as_the_offices_round():
    assert s.provident_fund(person(), 12345, 20000, rules(whole=True)) == (1481, 453, 1028)
    r = copy.deepcopy(NEW)
    r["esi"]["whole"] = True
    assert s.state_insurance(person(salary=17000), 10461.54, r) == (79, 341), "ESI goes up to the next rupee"


def slip(tenant, emp, period):
    res = tenant.post("/api/payslips", json={"employee_id": emp["id"], **period})
    assert res.status_code == 200, res.text
    return tenant.get("/api/payslips/%d" % res.json()["id"]).json()


def test_each_month_is_paid_on_the_rules_of_its_time(tenant):
    emp = make_employee(tenant, salary=72000, tax_rate=0.0)
    assert slip(tenant, emp, SEP)["retirement"] == 1800 and slip(tenant, emp, DEC)["retirement"] == 3000


def put(tenant, month, **new):
    return tenant.put("/api/payroll/rules", json={"from_month": month, "rules": new})


def far(tenant):
    """The latest month a change may start with, so these do not depend on the day they are run."""
    return tenant.get("/api/payroll/rules").json()["can_start_from"][-1]


def test_hr_writes_new_rules_from_a_month_and_takes_them_away(tenant):
    make_employee(tenant)
    got = tenant.get("/api/payroll/rules").json()
    assert got["versions"][-1]["own"] is False and {x["code"] for x in got["states"]} == {"TS", "AP"}
    month = far(tenant)
    res = put(tenant, month, pf={"max_wage": 30000}, esi={"salary_limit": 30000}, pt={"TS": [[20000, 0], [None, 208]]})
    assert res.status_code == 200, res.text
    last = res.json()["versions"][-1]
    assert (last["from_month"], last["own"], last["can_remove"]) == (month, True, True)
    assert last["rules"]["pf"]["max_wage"] == 30000 and last["rules"]["pf"]["employee"] == 12, "the rest stays as it was"
    assert last["rules"]["pt"] == {"TS": [[20000, 0], [None, 208]], "AP": NEW["pt"]["AP"]}
    assert tenant.delete("/api/payroll/rules/" + month).json()["versions"][-1]["own"] is False
    assert tenant.delete("/api/payroll/rules/" + month).status_code == 404


@pytest.mark.parametrize("new,says", [
    ({"pf": {"employee": 120}}, "0 to 100"), ({"pf": {"max_wage": "lots"}}, "number"), ({"pf": {"max_wage": -1}}, "from 0"),
    ({"pf": {"above": "some"}}, "above"), ({"pf": {"eps": 13}}, "pension"), ({"pt": {"TS": []}}, "slabs"),
    ({"pt": {"TS": [[20000, 0], [15000, 150], [None, 200]]}}, "higher"),
])
def test_rules_that_make_no_sense_are_refused(tenant, new, says):
    make_employee(tenant)
    res = put(tenant, far(tenant), **new)
    assert res.status_code == 400 and says in res.json()["detail"], res.text


def test_an_approved_month_keeps_its_rules(tenant):
    emp = make_employee(tenant, salary=72000)
    slip(tenant, emp, DEC)
    assert tenant.post("/api/payroll/month/approve", json={"month": "2026-12"}).status_code == 200
    assert put(tenant, "2026-12", pf={"employee": 10}).status_code == 400 and put(tenant, "December").status_code == 400
    with database.SessionLocal() as db:
        cid = db.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id
        assert statutory_rules.overview(db, cid, date(2026, 12, 30))["can_start_from"][0] == "2027-01"


@pytest.fixture
def old_draft(tenant):
    """December's draft as it was made before: PF on 15,000."""
    emp = make_employee(tenant, salary=72000, tax_rate=0.0)
    pid = slip(tenant, emp, DEC)["id"]
    with database.SessionLocal() as db:
        db.query(models.DBPayslip).filter_by(id=pid).update({"retirement": 1800, "employer_epf": 550.5, "employer_eps": 1249.5, "pf_wage": 0, "net_pay": 70000})
        db.query(models.DBPayslipLine).filter_by(payslip_id=pid, name="PF").update({"amount": 1800})
        db.commit()
    return pid


def december(tenant):
    return next(m for m in tenant.get("/api/payroll/months").json() if m["month"] == "2026-12")


def test_drafts_on_the_old_rules_are_named_and_put_right(tenant, old_draft):
    assert december(tenant)["off_rules"] == 1 and tenant.get("/api/payroll/month/review", params={"month": "2026-12"}).json()["off_rules"] == 1
    res = tenant.post("/api/payroll/month/review", json={"month": "2026-12", "edits": {old_draft: {"recount": True}}, "save": True})
    assert res.status_code == 200, res.text
    r = res.json()["rows"][0]
    assert (r["net_pay"], r["employer_pf"], r["pf_wage"]) == (72000 - 3000 - 200, 3000, 25000) and december(tenant)["off_rules"] == 0


def test_a_changed_switch_is_noticed_as_well(tenant):
    emp = make_employee(tenant, salary=72000)
    slip(tenant, emp, DEC)
    assert december(tenant)["off_rules"] == 0
    tenant.put("/api/employees/%d" % emp["id"], json={"pf_enabled": False})
    assert december(tenant)["off_rules"] == 1


def test_the_new_payslip_form_shows_the_same_pf(tenant):
    emp = make_employee(tenant, salary=30000, tax_rate=0.0)
    got = tenant.get("/api/employees/%d/pay-details" % emp["id"], params={k: DEC[k] for k in ("period_start", "period_end")}).json()
    assert got["provident_fund"] == slip(tenant, emp, DEC)["retirement"] == 1800


def test_the_pf_file_declares_the_wage_the_payslip_was_made_on():
    member = SimpleNamespace(first_name="Ravi", last_name="Kumar", uan_no="100200300400")
    ps = lambda **kw: SimpleNamespace(**{**dict(basic_salary=40000, gross_pay=80000, lop_days=0), **kw})
    made = lambda r: dict(zip(("retirement", "employer_epf", "employer_eps"), s.provident_fund(person(), 40000, 80000, r)), pf_wage=s.pf_wage(40000, 80000, r))
    line = lambda p, r: ecr.lines([(p, member)], r)[0][0][2:9]
    assert line(ps(**made(NEW)), NEW) == [80000, 25000, 25000, 25000, 3000, 2083, 917]
    more = rules(above="employee")
    assert line(ps(**made(more)), more) == [80000, 40000, 25000, 25000, 4800, 2083, 917], "the pension and EDLI stay at the maximum"
    old = ps(retirement=1800, employer_epf=550.5, employer_eps=1249.5, pf_wage=0)
    assert line(old, NEW) == [80000, 15000, 15000, 15000, 1800, 1250, 550], "one from before the change is declared as it was made"


def test_only_payroll_changes_them(tenant, second_tenant):
    make_employee(tenant)
    put(tenant, far(tenant), pf={"employee": 10})
    assert all(not v["own"] for v in second_tenant.get("/api/payroll/rules").json()["versions"])


def once_more(cid):
    """As a company that has not had the one-time step yet."""
    with database.SessionLocal() as db:
        db.query(models.DBSettings).filter_by(client_id=cid, key="december_2026_on_new_rules").delete()
        db.commit()
    december_on_the_new_rules_all()


def company(pid):
    with database.SessionLocal() as db:
        return db.query(models.DBPayslip).filter_by(id=pid).one().client_id


def test_decembers_drafts_are_brought_onto_the_rules_once(tenant, old_draft):
    with database.SessionLocal() as db:       # HR had typed a tax, and moved 5,000 from one line to another
        db.query(models.DBPayslip).filter_by(id=old_draft).update({"tax_amount": 1500, "tax_typed": True, "paid_days": 20, "days_typed": True})
        for name, amount in (("HRA", 5000), ("Spcl allowance", 16600)):
            db.query(models.DBPayslipLine).filter_by(payslip_id=old_draft, name=name).update({"amount": amount})
        db.commit()
    once_more(company(old_draft))
    got = tenant.get("/api/payslips/%d" % old_draft).json()
    lines = {l["name"]: l["amount"] for l in got["lines"]}
    assert (got["retirement"], got["employer_eps"], got["tax_amount"], got["net_pay"]) == (3000, 2082.5, 1500, 72000 - 3000 - 200 - 1500)
    assert (lines["HRA"], lines["Spcl allowance"], lines["PF"], got["paid_days"], got["gross_pay"]) == (5000, 16600, 3000, 20, 72000), "nothing else moves"
    assert december(tenant)["off_rules"] == 0
    with database.SessionLocal() as db:
        assert db.query(models.DBAuditLog).filter(models.DBAuditLog.entity_id == old_draft, models.DBAuditLog.details.like("On the PF rules%")).count() == 1
        db.query(models.DBPayslip).filter_by(id=old_draft).update({"retirement": 1})
        db.commit()
    december_on_the_new_rules_all()
    assert tenant.get("/api/payslips/%d" % old_draft).json()["retirement"] == 1, "only once"


@pytest.mark.parametrize("how", ["approved", "paid", "emailed", "november"])
def test_nothing_settled_and_no_other_month_is_touched(tenant, old_draft, how):
    if how == "approved":
        tenant.post("/api/payroll/month/approve", json={"month": "2026-12"})
    with database.SessionLocal() as db:
        change = {"paid": {"status": "Paid"}, "emailed": {"sent": "2026-12-30"}, "november": {"period_start": "2026-11-01", "period_end": "2026-11-30"}}.get(how)
        if change:
            db.query(models.DBPayslip).filter_by(id=old_draft).update(change)
            db.commit()
    once_more(company(old_draft))
    assert tenant.get("/api/payslips/%d" % old_draft).json()["retirement"] == 1800


def test_hr_may_change_the_rules_december_included_and_ordinary_staff_may_not(tenant):
    def login(role):
        email = "r-%s@example.com" % uuid.uuid4().hex[:6]
        make_employee(tenant, email=email, password="Crew1234", permission_role=role, status="active")
        c = TestClient(main.app)
        c.__enter__()
        assert c.post("/api/employee/auth/login", json={"email": email, "password": "Crew1234"}).status_code == 200
        return c
    hr, staff = login("hr"), login("staff")
    try:
        month = far(hr)
        assert put(hr, month, pf={"max_wage": 15000, "min_percent": 0}).status_code == 200
        assert tenant.get("/api/payroll/rules").json()["versions"][-1]["rules"]["pf"]["max_wage"] == 15000
        assert hr.delete("/api/payroll/rules/" + month).status_code == 200
        assert staff.get("/api/payroll/rules").status_code == 403 and put(staff, month, pf={"employee": 1}).status_code == 403
    finally:
        hr.__exit__(None, None, None)
        staff.__exit__(None, None, None)
    with database.SessionLocal() as db:
        cid = db.query(models.DBEmployee).first().client_id
        assert "2026-12" in statutory_rules.overview(db, cid, date(2026, 12, 31))["can_start_from"]


def test_hr_can_put_december_on_other_rules_and_the_drafts_follow(tenant, old_draft):
    with database.SessionLocal() as db:
        cid = company(old_draft)
        statutory_rules.save(db, cid, "2026-12", {"pf": {"max_wage": 20000, "min_percent": 0}}, today=date(2026, 12, 31))
        db.commit()
    res = tenant.post("/api/payroll/month/review", json={"month": "2026-12", "edits": {old_draft: {"recount": True}}, "save": True}).json()
    assert res["rows"][0]["employer_pf"] == 2400 and res["rows"][0]["net_pay"] == 72000 - 2400 - 200
