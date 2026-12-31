"""The bank printed on a payslip is a bank, not the person whose account it is."""
import pytest

from app import db as database
from app import models
from conftest import make_employee


def printed(tenant, bank, ifsc):
    emp = make_employee(tenant, first_name="DARA", last_name="BHAGATH", salary=24681)
    with database.SessionLocal() as db:             # as records from before the check are
        db.query(models.DBEmployee).filter_by(id=emp["id"]).update({"bank_name": bank, "bank_ifsc": ifsc})
        db.commit()
    res = tenant.post("/api/payroll/run", json={"period_start": "2026-12-01", "period_end": "2026-12-31", "pay_date": "2026-12-31", "employee_ids": [emp["id"]]})
    assert res.status_code == 200, res.text
    pid = next(p["id"] for p in tenant.get("/api/payslips").json() if p["employee_id"] == emp["id"])
    return tenant.get("/api/payslips/%d" % pid).json()["employee"]["bank_name"]


@pytest.mark.parametrize("bank,ifsc,shown", [
    ("DARA BHAGATH", "SBIN0001234", "State Bank of India"), ("Bhagath  Dara", "ZZZZ0001234", ""), ("DARA BHAGATH", "", ""),
    ("Kotak", "HDFC0001234", "Kotak"), ("", "HDFC0001234", ""),
])
def test_the_payslip_names_the_bank(tenant, bank, ifsc, shown):
    assert printed(tenant, bank, ifsc) == shown


def test_a_persons_own_name_is_refused_as_their_bank(tenant):
    body = {"first_name": "Dara", "last_name": "Bhagath", "email": "dara-bank@example.com", "salary": 1000, "bank_name": "DARA BHAGATH"}
    res = tenant.post("/api/employees", json=body)
    assert res.status_code == 400 and "own name" in res.json()["detail"]
    emp = make_employee(tenant, first_name="Dara", last_name="Bhagath")
    url = "/api/employees/%d" % emp["id"]
    assert tenant.put(url, json={"bank_name": "dara bhagath"}).status_code == 400
    assert tenant.put(url, json={"bank_name": "HDFC Bank"}).status_code == 200
    with database.SessionLocal() as db:
        db.query(models.DBEmployee).filter_by(id=emp["id"]).update({"bank_name": "Dara Bhagath"})
        db.commit()
    assert tenant.put(url, json={"bank_name": "Dara Bhagath", "phone": "9876543210"}).status_code == 200, "an old record still saves for another change"
