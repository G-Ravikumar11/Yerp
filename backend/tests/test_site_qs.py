"""The site QS: a Deputy Manager Q.S. or a Jr. QS works on the sites HR puts them on.

They measure and bill against work orders head office opened, so seeing only the orders they had a hand in left them with
an empty Work Orders list and nothing to pick in the measurement book. Now they see every order on their own sites
("workorders.view_site") and nothing of any other site (they do not hold "sites.all"); entering a measurement is its own
right ("mb.record"), on the Access screen beside the rest.
"""
from conftest import make_employee
from test_subcontractor_bills import live_order

PASSWORD = "Crew1234"


def qs_on(tenant, portal, role, sites, **extra):
    e = make_employee(tenant, permission_role=role, password=PASSWORD, site_ids=sites,
                      emergency_contact="Asha", emergency_phone="9999999999", **extra)
    tenant.put("/api/employees/%d" % e["id"], json={"status": "active"})
    res = portal.post("/api/employee/auth/login", json={"email": e["email"], "password": PASSWORD})
    assert res.status_code == 200, res.text
    return e


def order_ids(portal):
    res = portal.get("/api/wo/orders")
    assert res.status_code == 200, res.text
    return {o["id"] for o in res.json()["orders"]}


def test_a_site_qs_sees_and_measures_every_order_on_their_site_and_nothing_of_another(tenant, portal):
    mine = live_order(tenant, pay_advance=False)
    other = live_order(tenant, pay_advance=False)
    assert mine["job_id"] != other["job_id"]
    for role in ("deputy_manager_qs", "jr_qs"):
        qs_on(tenant, portal, role, [mine["job_id"]])
        seen = order_ids(portal)
        assert mine["id"] in seen and other["id"] not in seen, role
        book = portal.get("/api/sub-mb/%d" % mine["id"])
        assert book.status_code == 200, book.text
        item = book.json()["lines"][0]["item_id"]
        res = portal.post("/api/sub-mb/%d/entries" % mine["id"], json={"item_id": item, "quantity": 5})
        assert res.status_code == 200, (role, res.text)
        # The other site's order, its book and the site itself are out of reach.
        assert portal.get("/api/sub-mb/%d" % other["id"]).status_code == 404
        assert portal.post("/api/sub-mb/%d/entries" % other["id"], json={"item_id": item, "quantity": 5}).status_code == 404
        assert portal.get("/api/jobs/%d/schedule" % other["job_id"]).status_code == 403


def test_a_site_qs_put_on_no_site_sees_every_order(tenant, portal):
    a = live_order(tenant, pay_advance=False)
    b = live_order(tenant, pay_advance=False)
    qs_on(tenant, portal, "deputy_manager_qs", [])
    assert {a["id"], b["id"]} <= order_ids(portal)


def test_the_rights_are_on_the_access_screen_and_can_be_taken_away(tenant, portal):
    keys = {p["key"] for p in tenant.get("/api/hr/levels").json()["permissions"]}
    assert {"mb.record", "workorders.view_site", "sites.all"} <= keys
    order = live_order(tenant, pay_advance=False)
    item = tenant.get("/api/sub-mb/%d" % order["id"]).json()["lines"][0]["item_id"]
    # A Jr. QS without the measurement right sees the order but enters nothing.
    from app.core.permissions import ROLE_PERMISSIONS
    qs_on(tenant, portal, "jr_qs", [order["job_id"]], permissions=sorted(ROLE_PERMISSIONS["jr_qs"] - {"mb.record"}))
    assert order["id"] in order_ids(portal)
    assert portal.post("/api/sub-mb/%d/entries" % order["id"], json={"item_id": item, "quantity": 5}).status_code == 403


def test_everybody_else_keeps_what_they_had():
    from app.core.permissions import ROLE_PERMISSIONS
    for code, held in ROLE_PERMISSIONS.items():
        if code in ("safety_engineer", "quality_engineer", "pm_engineer"):      # newer than the split: contractors' measurements are not theirs
            assert "mb.record" not in held, code
        elif "site.record" in held:
            assert "mb.record" in held, code
        if code not in ("deputy_manager_qs", "jr_qs") and held & {"bills.view_all", "reports.view", "billing.manage"}:
            assert "sites.all" in held, code
    assert "sites.all" not in ROLE_PERMISSIONS["deputy_manager_qs"] | ROLE_PERMISSIONS["jr_qs"]
    assert "workorders.view_site" in ROLE_PERMISSIONS["deputy_manager_qs"] & ROLE_PERMISSIONS["jr_qs"]
