"""Bringing what was raised outside Accounts into the books, and paying it there - for the tests that need it done."""


def rows(tenant, source=None):
    got = tenant.get("/api/money/not-in-books")
    assert got.status_code == 200, got.text
    return [r for r in got.json()["rows"] if source in (None, r["source"])]


def bill_up(tenant, *keys, accept=True, **body):
    res = tenant.post("/api/money/not-in-books/bill", json={"keys": list(keys), **body})
    assert res.status_code == 200, res.text
    b = res.json()["bill"]
    if accept:
        ok = tenant.put("/api/bills/%d" % b["id"], json={"status": "Awaiting Payment"})
        assert ok.status_code == 200, ok.text
    return b


def pay_bill(tenant, bill_id, amount, **over):
    return tenant.post("/api/money/entries", json={"doc_type": "supplier_bill", "doc_id": bill_id, "amount": amount, **over})
