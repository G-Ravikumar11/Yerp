"""What is raised outside Accounts reaches the books: hire bills, plant expenses, fuel and formwork through a supplier bill, tender
deposits and mobilisation advances paid against the tender or the order, taxes paid over without counting as a cost twice."""
import main
from app import models
from conftest import make_employee
from into_accounts import bill_up, pay_bill, rows
from test_payroll_in_the_books import account, balance, ledgers
from test_plant import day, job, machine, provider
from test_rental_lifecycle import bill as hire_bill, hired_machine, rental


def pnl(tenant):
    return tenant.get("/api/reports/profit-loss").json()


def sheet(tenant):
    return tenant.get("/api/reports/balance-sheet").json()


def cost(tenant, job_id):
    return next(p for p in tenant.get("/api/costs/by-project").json()["projects"] if p["job_id"] == job_id)["incurred"]


def record(tenant, **body):
    return tenant.post("/api/money/entries", json={"mode": "Bank transfer", **body})


def fuel(tenant, m, amount=9000.0, supplier="HP Pump, Gajuwaka"):
    res = tenant.post("/api/plant/fuel", json={"asset_id": m["id"], "litres": amount / 90, "rate": 90, "supplier": supplier, "filled_at": day(-1) + " 08:00"})
    assert res.status_code == 200, res.text
    return res.json()["fuel"]


def lead(tenant, **over):
    res = tenant.post("/api/leads", json={"title": "Water tank, Vizag", "customer_name": "GVMC", "emd_amount": 200000, "emd_mode": "Online", **over})
    assert res.status_code == 200, res.text
    return res.json()["lead"]


def test_a_hire_bill_is_billed_paid_and_costs_the_project_once(tenant):
    acc, j = account(tenant), job(tenant)
    _, rid = hired_machine(tenant, j)
    inv = hire_bill(tenant, rid, "H-1", 90000)
    before = cost(tenant, j["id"])
    assert pnl(tenant)["total_expenses"] == 0 and before == 90000
    line = rows(tenant, "hire")[0]
    assert (line["waiting"], line["action"], line["late"]) == (90000, "bill", True)
    b = bill_up(tenant, line["key"], accept=False)
    assert not rows(tenant, "hire") and pnl(tenant)["total_expenses"] == 0, "a draft is no cost until accepted"
    # Accounts add the GST from the paper bill and accept it.
    assert tenant.put("/api/bills/%d" % b["id"], json={"amount": 90000, "tax_amount": 16200, "total": 106200, "status": "Awaiting Payment"}).status_code == 200
    assert pnl(tenant)["expenses_by_source"]["supplier_bills"] == 90000
    assert sheet(tenant)["liabilities"]["accounts_payable"] == 106200
    assert cost(tenant, j["id"]) == before, "the plant register carries the cost; the bill adds nothing to the project"
    e = pay_bill(tenant, b["id"], 53100, account_id=acc["id"], reference="UTR-9", paid_on=day(0)).json()["entry"]
    assert balance(tenant) == 500000 - 53100
    shown = next(i for i in rental(tenant, rid)["invoices"] if i["id"] == inv["id"])
    assert (shown["paid"], shown["payment_ref"]) == (45000, "UTR-9"), "half the bill paid is half the hire paid"
    assert pay_bill(tenant, b["id"], 53100, account_id=acc["id"]).status_code == 200
    assert rental(tenant, rid)["outstanding"] == 0
    assert tenant.post("/api/money/entries/%d/void" % e["id"], json={"reason": "Wrong account"}).status_code == 200
    assert rental(tenant, rid)["paid"] == 45000


def test_the_same_record_is_never_billed_twice_and_comes_back_when_its_bill_goes(tenant):
    m = machine(tenant)
    f = fuel(tenant, m)
    key = "fuel:%d" % f["id"]
    b = bill_up(tenant, key, accept=False)
    assert tenant.post("/api/money/not-in-books/bill", json={"keys": [key]}).status_code == 409
    assert tenant.delete("/api/plant/fuel/%d" % f["id"]).status_code == 409
    assert tenant.delete("/api/bills/%d" % b["id"]).status_code == 200
    assert [r["key"] for r in rows(tenant, "fuel")] == [key]


def test_one_bill_is_one_supplier_and_may_carry_many_records(tenant):
    m = machine(tenant)
    a, b, other = fuel(tenant, m), fuel(tenant, m, 4500), fuel(tenant, m, 1800, "Indian Oil, Kurmannapalem")
    key = lambda f: "fuel:%d" % f["id"]
    res = tenant.post("/api/money/not-in-books/bill", json={"keys": [key(a), key(other)]})
    assert res.status_code == 400 and "different suppliers" in res.json()["detail"]
    got = bill_up(tenant, key(a), key(b), invoice_no="HP/DEC/1")
    assert got["total"] == 13500
    none = fuel(tenant, m, 2700, "")
    assert tenant.post("/api/money/not-in-books/bill", json={"keys": [key(none)]}).status_code == 400, "nobody to pay"
    assert bill_up(tenant, key(none), vendor_name="Local pump")["total"] == 2700


def test_what_was_entered_by_hand_is_marked_and_can_be_put_back(tenant):
    f = fuel(tenant, machine(tenant))
    key = "fuel:%d" % f["id"]
    assert tenant.post("/api/money/not-in-books/mark", json={"keys": [key], "note": ""}).status_code == 400
    assert tenant.post("/api/money/not-in-books/mark", json={"keys": [key], "note": "On PMT-0012"}).status_code == 200
    d = tenant.get("/api/money/not-in-books").json()
    assert not d["rows"] and d["marked"][0]["note"] == "On PMT-0012"
    assert tenant.delete("/api/money/not-in-books/mark/%d" % d["marked"][0]["id"]).status_code == 200
    assert rows(tenant, "fuel")


def test_a_payment_shown_on_the_plant_screen_before_is_not_shown_twice(tenant):
    _, rid = hired_machine(tenant, job(tenant))
    inv = hire_bill(tenant, rid, "OLD-1", 90000)
    with main.SessionLocal() as db:
        db.get(models.DBPlantRentalInvoice, inv["id"]).paid = 30000
        db.commit()
    line = rows(tenant, "hire")[0]
    assert (line["waiting"], line["paid_before"]) == (90000, 30000)
    b = bill_up(tenant, line["key"])
    assert pay_bill(tenant, b["id"], 30000).status_code == 200
    assert rental(tenant, rid)["paid"] == 30000
    assert pay_bill(tenant, b["id"], 60000).status_code == 200
    assert rental(tenant, rid)["paid"] == 90000


def test_a_disputed_bill_is_not_brought_in(tenant):
    _, rid = hired_machine(tenant, job(tenant))
    inv = hire_bill(tenant, rid, "D-1", 99000)
    assert tenant.post("/api/plant/rental-invoices/%d/verify" % inv["id"], json={"decision": "dispute", "note": "Two days too many"}).status_code == 200
    line = rows(tenant, "hire")[0]
    assert line["blocked"] and tenant.post("/api/money/not-in-books/bill", json={"keys": [line["key"]]}).status_code == 409


def test_a_tender_deposit_goes_out_and_comes_back_through_the_bank(tenant):
    acc, l = account(tenant), lead(tenant)
    line = rows(tenant, "emd")[0]
    assert line["action"] == "pay" and line["waiting"] == 200000
    assert record(tenant, doc_type="emd", doc_id=l["id"], amount=250000, account_id=acc["id"]).status_code == 400
    assert record(tenant, doc_type="emd_return", doc_id=l["id"], amount=1, account_id=acc["id"]).status_code == 409
    assert record(tenant, doc_type="emd", doc_id=l["id"], amount=200000, account_id=acc["id"], paid_on=day(-2), reference="UTR-E1").status_code == 200
    assert balance(tenant) == 300000
    assert pnl(tenant)["total_expenses"] == 0 and sheet(tenant)["assets"]["advances_paid"] == 200000
    got = tenant.get("/api/leads/%d" % l["id"]).json()
    assert got["emd_paid_on"] == day(-2) and got["emd_reference"] == "UTR-E1"
    assert tenant.put("/api/leads/%d" % l["id"], json={"title": l["title"], "emd_amount": 100000, "emd_mode": "Online"}).status_code == 409
    assert tenant.put("/api/leads/%d" % l["id"], json={"title": "Water tank, Gajuwaka", "customer_name": "GVMC", "emd_amount": 200000, "emd_mode": "Online"}).status_code == 200
    assert tenant.get("/api/leads/%d" % l["id"]).json()["emd_paid_on"] == day(-2)
    assert not rows(tenant)
    assert tenant.post("/api/leads/%d/emd-returned" % l["id"], json={}).status_code == 200
    assert rows(tenant, "emd_return")[0]["action"] == "receive", "the tender says it is back; the bank does not yet"
    e = record(tenant, doc_type="emd_return", doc_id=l["id"], amount=200000, account_id=acc["id"]).json()["entry"]
    assert balance(tenant) == 500000 and sheet(tenant)["assets"]["advances_paid"] == 0 and not rows(tenant)
    assert ledgers(tenant).get("GVMC", 0) == 0
    assert tenant.post("/api/money/entries/%d/void" % e["id"], json={"reason": "Bounced"}).status_code == 200
    assert balance(tenant) == 300000 and not tenant.get("/api/leads/%d" % l["id"]).json()["emd_returned_on"]


def test_a_guarantee_moves_no_money_and_an_old_deposit_is_entered_late(tenant):
    bg = lead(tenant, emd_mode="BG")
    old = lead(tenant, title="Old tender", emd_paid_on="2026-05-02")
    assert record(tenant, doc_type="emd", doc_id=bg["id"], amount=200000).status_code == 409
    only = rows(tenant, "emd")
    assert [r["id"] for r in only] == [old["id"]] and only[0]["late"] and "2026-05-02" in only[0]["note"]


def test_a_tax_paid_over_is_no_expense(tenant):
    acc = account(tenant)
    body = {"doc_type": "statutory", "head": "TDS on contractors", "amount": 12000, "account_id": acc["id"]}
    assert record(tenant, **{**body, "head": "Income tax"}, reference="C1").status_code == 400
    assert record(tenant, **body).status_code == 400, "no challan number"
    res = record(tenant, **body, reference="CH-0042", note="For Dec 2026")
    assert res.status_code == 200, res.text
    assert balance(tenant) == 488000 and pnl(tenant)["total_expenses"] == 0
    books = ledgers(tenant)
    assert books["TDS Payable - Contractors"] == 12000 and books["SBI current"] == -12000
    assert not tenant.get("/api/ledger/parties").json()["parties"]
    assert tenant.get("/api/money/entries/%d/voucher.pdf" % res.json()["entry"]["id"]).status_code == 200
    assert "GST" in tenant.get("/api/money/heads").json()["statutory"]


def test_a_tax_goes_through_payment_approval_like_any_payment(tenant):
    res = tenant.post("/api/payment-requests", json={"doc_type": "statutory", "head": "GST", "amount": 50000, "note": "For Dec 2026"})
    assert res.status_code == 200, res.text
    r = res.json()["request"]
    assert tenant.post("/api/payment-requests/%d/decide" % r["id"], json={"decision": "approve"}).status_code == 200
    paid = tenant.post("/api/payment-requests/%d/pay" % r["id"], json={"reference": "CPIN-1", "mode": "Bank transfer"})
    assert paid.status_code == 200, paid.text
    assert pnl(tenant)["total_expenses"] == 0


def test_staff_without_the_right_do_not_bring_costs_in(tenant):
    f = fuel(tenant, machine(tenant))
    emp = make_employee(tenant, permission_role="staff", password="Crew1234")
    tenant.put("/api/employees/%d" % emp["id"], json={"status": "active"})
    assert tenant.post("/api/employee/auth/login", json={"email": emp["email"], "password": "Crew1234"}).status_code == 200
    assert tenant.get("/api/money/not-in-books").status_code in (401, 403)
    assert tenant.post("/api/money/not-in-books/bill", json={"keys": ["fuel:%d" % f["id"]]}).status_code in (401, 403)


def test_a_mobilisation_advance_is_paid_from_the_list_and_the_bills_take_it_back(tenant):
    from test_subcontractor_bills import live_order
    live_order(tenant, mobilization_advance_percent=10)
    with main.SessionLocal() as db:            # the helper pays the advance itself: take that payment away
        db.query(models.DBMoneyEntry).filter(models.DBMoneyEntry.doc_type == "sub_advance").delete()
        db.commit()
    line = rows(tenant, "sub_advance")[0]
    assert line["action"] == "pay" and line["waiting"] > 0 and line["party"]
    half = round(line["waiting"] / 2, 2)
    assert record(tenant, doc_type="sub_advance", doc_id=line["id"], amount=half).status_code == 200
    assert rows(tenant, "sub_advance")[0]["waiting"] == round(line["waiting"] - half, 2)
    assert record(tenant, doc_type="sub_advance", doc_id=line["id"], amount=rows(tenant, "sub_advance")[0]["waiting"]).status_code == 200
    assert not rows(tenant, "sub_advance")
    assert tenant.get("/api/advances").json()["mobilisation"][0]["advance"] == line["waiting"]


def test_the_attention_list_names_what_is_not_in_accounts(tenant):
    from app.services.accounts_watch import accounts_items
    f = fuel(tenant, machine(tenant))
    with main.SessionLocal() as db:
        client = db.get(models.DBClient, db.get(models.DBPlantFuel, f["id"]).client_id)
        item = next(i for i in accounts_items(db, client) if i["kind"] == "not_in_books")
    assert item["count"] == 1 and item["value"] == 9000 and item["view"] == "outside-view"
