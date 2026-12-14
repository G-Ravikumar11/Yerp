"""The BOQ's prices - the client's rates, the amounts and the BOQ's value - are seen by the Master, the MD and the HO
Coordinator, and by anybody else only when the Master switches "See BOQ prices" on for them. Without it the BOQ reads
with its lines and quantities, every price empty, and a save by them leaves the rates as they were."""
from test_boq import make_boq, saved
from test_subcontract_orders import sign_in, staff


def _items(data):
    return [l for l in data["lines"] if l["kind"] in ("item", "sub")]


def test_the_master_md_and_ho_coordinator_see_the_prices(tenant, portal):
    _, boq = make_boq(tenant)
    saved(tenant, boq)
    mine = tenant.get("/api/boqs/%d" % boq["id"]).json()
    assert mine["total"] > 0 and all(l["rate"] is not None for l in _items(mine)) and mine["prices_hidden"] is False
    for role in ("md", "ho_coordinator"):
        sign_in(portal, staff(tenant, role))
        theirs = portal.get("/api/boqs/%d" % boq["id"]).json()
        assert theirs["total"] == mine["total"] and not theirs["prices_hidden"], role


def test_anybody_else_reads_the_boq_without_a_price(tenant, portal):
    jid, boq = make_boq(tenant)
    saved(tenant, boq)
    for role in ("project_manager", "ho_qs", "head_projects"):
        sign_in(portal, staff(tenant, role))
        got = portal.get("/api/boqs/%d" % boq["id"]).json()
        assert got["prices_hidden"] is True and got["total"] is None, role
        assert _items(got) and all(l["rate"] is None and l["amount"] is None for l in _items(got))
        assert all(l["quantity"] is not None and l["description"] for l in _items(got))
        assert portal.get("/api/boqs").json()["boqs"][0]["total"] is None
        summary = portal.get("/api/boqs/%d/summary" % boq["id"]).json()
        assert summary["total"] is None and summary["total_with_gst"] is None
        avail = portal.get("/api/boqs/%d/available" % boq["id"]).json()
        assert avail["rates_hidden"] and all(l.get("rate") is None for l in avail["lines"] if l["kind"] != "section")
    # the budget: the cost is theirs, the client's rate and the profit are not
    sign_in(portal, staff(tenant, "project_manager"))
    budget = portal.get("/api/jobs/%d/budget" % jid).json()
    assert budget["prices_hidden"] and budget["total"]["boq_value"] is None and budget["total"]["cost"] is not None
    assert all(r["rate"] is None and r["revenue"] is None and r["profit"] is None for r in budget["rows"])


def test_the_master_can_give_it_to_somebody(tenant, portal):
    _, boq = make_boq(tenant)
    saved(tenant, boq)
    pm = staff(tenant, "project_manager")
    assert tenant.put("/api/employees/%d" % pm["id"], json={"extra_permissions": "boq.prices"}).status_code == 200
    sign_in(portal, pm)
    got = portal.get("/api/boqs/%d" % boq["id"]).json()
    assert got["total"] > 0 and not got["prices_hidden"]


def test_a_save_by_somebody_without_the_prices_keeps_every_rate(tenant, portal):
    _, boq = make_boq(tenant)
    before = {l["key"]: l["rate"] for l in _items(saved(tenant, boq))}
    sign_in(portal, staff(tenant, "ho_qs"))                      # builds the BOQ, not shown its prices
    seen = portal.get("/api/boqs/%d" % boq["id"]).json()
    lines = [{**l, "rate": 0, "description": l["description"] + (" (checked)" if l["kind"] == "item" else "")} for l in seen["lines"]]
    res = portal.put("/api/boqs/%d/lines" % boq["id"], json={"lines": lines})
    assert res.status_code == 200, res.text
    after = {l["key"]: l["rate"] for l in _items(tenant.get("/api/boqs/%d" % boq["id"]).json())}
    assert after == before


def test_hr_cannot_give_it(tenant, portal):
    sign_in(portal, staff(tenant, "hr"))
    flags = {p["key"]: p["master_only"] for p in portal.get("/api/hr/levels").json()["permissions"]}
    assert flags["boq.prices"] is True
