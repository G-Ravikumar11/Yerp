"""The salaries in the accounts: paying the month is a payment in the bank book, the profit and loss carries what the staff
cost, an advance taken back or a claim repaid with the salary moves no bank, and Tally is handed the same."""
from conftest import make_employee

from app import models
from app.db import SessionLocal
from test_claim_paid_with_salary import claim
from test_commitments import bill
from test_goods_receipt import order, project
from test_salary_advance_recovery import MONTH, PERIOD, advance

ALL = "date_from=2020-01-01&date_to=2030-12-31"


def account(tenant, opening=500000):
    res = tenant.post("/api/bank-accounts", json={"name": "SBI current", "kind": "Bank", "opening_balance": opening, "opening_date": "2026-04-01"})
    assert res.status_code == 200, res.text
    return next(a for a in tenant.get("/api/bank-accounts").json()["accounts"] if a["name"] == "SBI current")


def balance(tenant):
    return next(a["balance"] for a in tenant.get("/api/bank-accounts").json()["accounts"] if a["name"] == "SBI current")


def month(tenant, action, **body):
    return tenant.post("/api/payroll/month/" + action, json={"month": MONTH, **body})


def run(tenant, emp, **over):
    res = tenant.post("/api/payroll/run", json={**PERIOD, "employee_ids": [emp["id"]], "overrides": {str(emp["id"]): over} if over else {}})
    assert res.status_code == 200, res.text
    return tenant.get("/api/payslips").json()[0]


def ledgers(tenant):
    t = tenant.get("/api/reports/trial-balance?" + ALL)
    assert t.status_code == 200, t.text
    assert t.json()["balanced"] and not t.json()["warnings"], t.json()["warnings"]
    return {r["ledger"]: round(r["closing_dr"] - r["closing_cr"], 2) for r in t.json()["ledgers"]}


def test_paying_the_month_takes_the_salaries_out_of_the_bank(tenant):
    acc = account(tenant)
    net = run(tenant, make_employee(tenant, salary=30000.0, tax_rate=0.0))["net_pay"]
    assert month(tenant, "approve").status_code == 200
    assert tenant.get("/api/reports/balance-sheet").json()["liabilities"]["salaries_payable"] == net
    res = month(tenant, "pay", account_id=acc["id"], paid_on="2026-10-01", reference="N-77")
    assert res.status_code == 200, res.text
    assert balance(tenant) == 500000 - net
    e = next(x for x in tenant.get("/api/money/entries").json()["entries"] if x["doc_type"] == "payroll_month")
    assert (e["amount"], e["paid_on"], e["reference"], e["number"]) == (net, "2026-10-01", "N-77", res.json()["entry_number"])
    assert tenant.get("/api/money/entries/%d/voucher.pdf" % e["id"]).status_code == 200
    assert tenant.get("/api/reports/balance-sheet").json()["liabilities"]["salaries_payable"] == 0
    assert not [p for p in tenant.get("/api/ledger/parties").json()["parties"] if "Salaries" in p["party"]], "nobody's account"
    books = ledgers(tenant)
    assert books["SBI current"] == -net and books.get("Salaries Payable", 0) == 0 and "Bank (account not recorded)" not in books


def test_the_payment_is_voided_and_the_month_paid_again(tenant):
    acc = account(tenant)
    run(tenant, make_employee(tenant, salary=30000.0, tax_rate=0.0))
    month(tenant, "approve")
    month(tenant, "pay", account_id=acc["id"])
    entry = next(x for x in tenant.get("/api/money/entries").json()["entries"] if x["doc_type"] == "payroll_month")
    month(tenant, "lock")
    void = lambda: tenant.post("/api/money/entries/%d/void" % entry["id"], json={"reason": "Wrong account"})
    assert void().status_code == 409, "a locked month's payment stays"
    assert month(tenant, "reopen", reopen_reason="Paid from the wrong account").status_code == 200
    assert void().status_code == 200
    assert balance(tenant) == 500000
    assert tenant.get("/api/payroll/month", params={"month": MONTH}).json()["status"] == "Approved"
    assert month(tenant, "pay", account_id=acc["id"]).status_code == 200
    assert balance(tenant) == 500000 - entry["amount"]


def test_a_wrong_account_or_a_closed_day_pays_nothing(tenant):
    run(tenant, make_employee(tenant, salary=30000.0, tax_rate=0.0))
    month(tenant, "approve")
    assert month(tenant, "pay", account_id=999999).status_code == 404
    assert tenant.put("/api/money/lock", json={"locked_upto": "2026-10-31"}).status_code == 200
    assert month(tenant, "pay", paid_on="2026-10-01").status_code == 409
    assert tenant.get("/api/payroll/month", params={"month": MONTH}).json()["status"] == "Approved"
    assert not tenant.get("/api/money/entries").json()["entries"]


def test_the_profit_and_loss_carries_the_salaries_of_approved_months(tenant):
    run(tenant, make_employee(tenant, salary=30000.0, tax_rate=0.0))
    pl = lambda q="": tenant.get("/api/reports/profit-loss" + q).json()["expenses_by_source"]["salaries"]
    assert pl() == 0, "a month still being worked on is no cost yet"
    month(tenant, "approve")
    books = ledgers(tenant)
    assert pl() == books["Salaries & Wages"] + books.get("Employer PF & ESI", 0) > 0
    assert pl("?date_from=2026-10-01") == 0 and pl("?date_from=2026-09-30&date_to=2026-09-30") == pl()


def test_an_advance_taken_back_and_a_claim_repaid_with_the_salary_move_no_bank(tenant):
    acc = account(tenant)
    emp = make_employee(tenant, salary=30000.0, tax_rate=0.0)
    name = "%s %s" % (emp["first_name"], emp["last_name"])
    paid = advance(tenant, name, 10000)
    c = claim(tenant, emp, 850)
    assert tenant.post("/api/expense-claims/%d/pay-with-salary" % c["id"], json={}).status_code == 200
    net = run(tenant, emp, advance_recovery=4000)["net_pay"]
    month(tenant, "approve")
    assert month(tenant, "pay", account_id=acc["id"]).status_code == 200
    # Out: the advance (no account named) and the net salary. The 4,000 back and the 850 are inside the net already.
    cash = tenant.get("/api/reports/balance-sheet").json()["assets"]
    assert cash["bank_accounts"] == 500000 - net and cash["not_in_any_account"] == -paid["amount"]
    assert tenant.get("/api/money/book").json()["closing"] == 500000 - net - 10000
    books = ledgers(tenant)
    assert books["Bank (account not recorded)"] == -10000 and books["SBI current"] == -net
    assert books[name] == 6000, "what is left of the advance, and nothing owed on the claim"
    assert books.get("Other Salary Deductions", 0) == 0


def test_a_void_payslip_is_not_in_the_books(tenant):
    sid = run(tenant, make_employee(tenant, salary=30000.0, tax_rate=0.0))["id"]
    run(tenant, make_employee(tenant, salary=20000.0, tax_rate=0.0))
    month(tenant, "approve")
    before = ledgers(tenant)["Salaries & Wages"]
    db = SessionLocal()
    try:
        ps = db.get(models.DBPayslip, sid)
        ps.status, gross = "Void", ps.gross_pay
        db.commit()
    finally:
        db.close()
    assert ledgers(tenant)["Salaries & Wages"] == before - gross


def test_gst_is_neither_income_nor_cost(tenant):
    job = project(tenant)
    res = tenant.post("/api/invoices", json={"contact": "Client", "email": "c@example.com", "status": "Awaiting Payment", "issue_date": "2026-09-10", "due_date": "2026-10-10", "job_id": job["id"],
                                             "tax_type": "exclusive", "line_items": [{"description": "Work", "qty": 1, "price": 100000, "tax_rate": "18%"}]})
    assert res.status_code == 200, res.text
    po = order(tenant, job=job, lines=[{"description": "Steel", "uom": "MT", "qty": 10, "price": 6000, "tax_rate": "18%"}])
    bill(tenant, job, po, 20000)
    assert tenant.get("/api/reports/profit-loss").json()["revenue_by_source"]["invoices"] == 100000
    p = tenant.get("/api/jobs/%d/pnl" % job["id"]).json()
    assert p["earned"]["invoiced"] == p["earned"]["outstanding"] == 118000, "what the client owes is with GST"
    assert p["earned"]["revenue"] == 100000 and p["cost"]["supplier_bills"] == 20000
    assert p["cost"]["committed_not_yet_billed"] == 40000, "the part of the order not billed yet"
