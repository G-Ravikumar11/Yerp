"""Budget first, and the budget is locked in money: on a project with a BOQ, a sub contractor work order is sent only once every
line is costed on the Budgeting tab, and what all the work orders on a BOQ line come to may never pass its contractor budget
(budget per unit x BOQ quantity). The contractor may be given the work in any unit - the BOQ in cum, the order in sqm or a
lump sum - because only the money is weighed. Nobody sends or approves past it, the Master included (6 Dec 2026)."""
from conftest import budget_all
from test_boq import job_of_key, make_boq, saved
from test_budgeting import put_line
from test_subcontract_orders import draft

# EXC is 500 cum in the sample BOQ. With labour at 160 a cum, contractors may be given 80,000 on it in all.


def setup(tenant):
    jid, boq = make_boq(tenant)
    lines = {l["group_code"]: l for l in saved(tenant, boq)["lines"] if l["kind"] == "item"}
    budget_all(tenant, jid, skip={lines["EXC"]["key"]})       # the rest of the project; each test sets EXC's own budget
    return jid, lines


def labour(tenant, jid, key, rate):
    res = put_line(tenant, jid, key, [{"kind": "LABOUR", "description": "Excavation gang", "uom": "cum", "coefficient": 1, "rate": rate}])
    assert res.status_code == 200, res.text


def order(tenant, line, qty, rate, uom=None):
    """A draft order with one line pulled from the BOQ, in the BOQ's unit or the one given."""
    o = draft(tenant, job_id=job_of_key(line["key"]))
    pulled = tenant.post("/api/wo/orders/%d/boq-lines" % o["id"], json={"lines": [{"key": line["key"], "quantity": qty, "rate": rate}]}).json()["lines"]
    if uom:
        pulled = [dict(l, uom=uom) if l.get("boq_key") == line["key"] else l for l in pulled]
    res = tenant.put("/api/wo/orders/%d/boq" % o["id"], json={"lines": pulled})
    assert res.status_code == 200, res.text
    return o


def submit(tenant, o, comments=""):
    return tenant.post("/api/wo/orders/%d/submit" % o["id"], json={"comments": comments})


def check(tenant, o):
    return tenant.get("/api/wo/orders/%d/budget-check" % o["id"]).json()


def test_an_order_whose_line_is_not_budgeted_is_not_sent_and_says_which_line(tenant):
    _, lines = setup(tenant)
    res = submit(tenant, order(tenant, lines["EXC"], 100, 150))
    assert res.status_code == 400 and "Budget it first" in res.json()["detail"] and "EXC" in res.json()["detail"]


def test_a_rate_above_the_budget_rate_goes_while_the_lines_total_is_within_its_budget(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    o = order(tenant, lines["EXC"], 100, 200)                  # 20,000 of the 80,000
    assert submit(tenant, o).status_code == 200
    got = tenant.get("/api/wo/orders/%d" % o["id"]).json()
    assert ((got.get("order") or got).get("over_budget_reason") or "") == ""


def test_past_the_lines_total_budget_it_is_not_sent_and_a_reason_does_not_help(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    o = order(tenant, lines["EXC"], 500, 170)                  # 85,000 against 80,000
    words = submit(tenant, o).json()["detail"]
    assert check(tenant, o)["can_send"] is False
    assert "Past the budget" in words and "80,000" in words and "85,000" in words and "5,000.00 over" in words
    assert submit(tenant, o, "Hard rock found at 2 m").status_code == 409


def test_in_any_unit_only_the_money_is_weighed(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    # 500 cum given as 2,000 sqm of area at 39 = 78,000: another unit, more "quantity" than the BOQ's 500, within the money.
    o = order(tenant, lines["EXC"], 2000, 39, uom="sqm")
    c = check(tenant, o)
    line = c["lines"][0]
    assert c["over_quantity"] == [] and c["over_value"] == [] and line["qty_known"] is False and line["this_order_qty"] is None
    assert (line["budget_value"], line["this_order_value"], line["available_value"]) == (80000, 78000, 80000)
    assert submit(tenant, o).status_code == 200
    res = tenant.post("/api/wo/orders/%d/approve" % o["id"], json={})
    assert res.status_code == 200, res.text                    # no "past the BOQ quantity" for sqm against cum
    # Another 2,100 at 1 = 2,100 more in metres: 80,100 in all, past the 80,000.
    second = order(tenant, lines["EXC"], 2100, 1, uom="Meters")
    over = check(tenant, second)["over_value"]
    assert len(over) == 1 and over[0]["available_value"] == 2000 and over[0]["short_value"] == 100 and over[0]["given_value"] == 78000
    assert submit(tenant, second).status_code == 409


def test_a_budget_lowered_after_sending_stops_everyone_approving_it_the_master_too(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 200)              # 1,00,000
    o = order(tenant, lines["EXC"], 500, 150)                  # 75,000
    assert submit(tenant, o).status_code == 200
    labour(tenant, jid, lines["EXC"]["key"], 100)              # now 50,000
    res = tenant.post("/api/wo/orders/%d/approve" % o["id"], json={"comments": "Rates went up this season", "override": True})
    assert res.status_code == 409 and "Past the budget" in res.json()["detail"] and "25,000.00 over" in res.json()["detail"]
    labour(tenant, jid, lines["EXC"]["key"], 150)              # raised again on the Budgeting tab: 75,000
    assert tenant.post("/api/wo/orders/%d/approve" % o["id"], json={}).status_code == 200


def test_a_revision_is_weighed_instead_of_the_order_it_revises_not_on_top_of_it(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    o = order(tenant, lines["EXC"], 400, 160)                  # 64,000
    assert submit(tenant, o).status_code == 200
    assert tenant.post("/api/wo/orders/%d/approve" % o["id"], json={}).status_code == 200
    rev = tenant.post("/api/wo/orders/%d/amend" % o["id"], json={"comments": "More area"})
    assert rev.status_code == 200, rev.text
    rid = rev.json()["order"]["id"]
    c = check(tenant, {"id": rid})
    assert c["over_value"] == [] and c["lines"][0]["given_value"] == 0, c   # 64,000 is the revision's own, not counted twice


def test_a_line_for_a_whole_heading_shares_its_money_by_the_budgets_not_the_quantities():
    """A heading given at one rate: 100 cum of a line budgeted at 10 and 100 cum of one at 100. Its money goes 1 : 10, so a
    heading within its 11,000 is never refused on the cheap line alone."""
    import json
    from types import SimpleNamespace
    from app.services.budget_control import value_shares
    item = SimpleNamespace(boq_key="", boq_parts=json.dumps([{"key": "a", "qty": 100}, {"key": "b", "qty": 100}]))
    assert [(k, round(v, 4)) for k, v in value_shares(item, {"a": 10, "b": 100})] == [("a", 0.0909), ("b", 0.9091)]
    assert value_shares(item, {"a": 10}) == [("a", 0.5), ("b", 0.5)]          # one of them not budgeted: by quantity


def test_the_boq_tracker_adds_no_quantity_given_in_another_unit_and_flags_nothing_for_it(tenant):
    jid, boq = make_boq(tenant)
    lines = {l["group_code"]: l for l in saved(tenant, boq)["lines"] if l["kind"] == "item"}
    budget_all(tenant, jid)
    o = order(tenant, lines["EXC"], 2000, 39, uom="sqm")       # 2,000 sqm against the BOQ's 500 cum
    assert submit(tenant, o).status_code == 200
    assert tenant.post("/api/wo/orders/%d/approve" % o["id"], json={}).status_code == 200
    row = next(r for r in tenant.get("/api/boqs/%d/tracker" % boq["id"]).json()["rows"] if r.get("key") == lines["EXC"]["key"])
    assert (row["given"], row["contractor_cost"], row["other_unit"], row["flags"]) == (0, 78000, True, [])
    # and a further order in cum is not warned as past the BOQ for the sqm already given
    pulled = tenant.post("/api/wo/orders/%d/boq-lines" % draft(tenant, job_id=jid)["id"],
                         json={"lines": [{"key": lines["EXC"]["key"], "quantity": 100, "rate": 1}]}).json()
    assert pulled["warnings"] == []


def test_the_boq_picker_shows_the_budget_given_and_left_in_rupees_in_any_unit(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    first = order(tenant, lines["EXC"], 2000, 30, uom="sqm")   # 60,000 in another unit, still a draft
    boq_id = tenant.get("/api/boqs").json()["boqs"][0]["id"]

    def exc(order_id=None):
        url = "/api/boqs/%d/available" % boq_id + ("?order_id=%d" % order_id if order_id else "")
        return next(l for l in tenant.get(url).json()["lines"] if l.get("key") == lines["EXC"]["key"])

    # Built from another order, the draft counts: its money, though not its quantity (sqm against cum).
    row = exc()
    assert (row["budget_value"], row["given_value"], row["qty_known"], row["given"]) == (80000, 60000, False, 0)
    # Built from the draft itself, its own lines are on the screen, so the server leaves them out.
    row = exc(first["id"])
    assert (row["given_value"], row["qty_known"]) == (0, True)
    # A line in the BOQ's unit counts its quantity too.
    order(tenant, lines["EXC"], 50, 160)
    row = exc(first["id"])
    assert (row["given_value"], row["given"], row["left"]) == (8000, 50, 450)


def test_a_line_pulled_from_the_boq_comes_in_the_unit_chosen_with_no_quantity_warning(tenant):
    jid, lines = setup(tenant)
    labour(tenant, jid, lines["EXC"]["key"], 160)
    o = draft(tenant, job_id=job_of_key(lines["EXC"]["key"]))
    out = tenant.post("/api/wo/orders/%d/boq-lines" % o["id"], json={"lines": [
        {"key": lines["EXC"]["key"], "quantity": 2000, "rate": 39, "uom": "sqm"}]}).json()
    assert out["lines"][0]["uom"] == "sqm" and out["warnings"] == []      # 2,000 sqm against 500 cum: money only
    plain = tenant.post("/api/wo/orders/%d/boq-lines" % o["id"], json={"lines": [{"key": lines["EXC"]["key"], "quantity": 10}]}).json()
    assert plain["lines"][0]["uom"] == lines["EXC"]["uom"]                # none said: the BOQ's
