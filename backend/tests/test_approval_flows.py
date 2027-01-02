"""The workflows the Master draws on the organization chart are the routes papers really take."""
from app import db as database, models
from conftest import as_owner
from test_head_office import person, sign_in
from test_org_chart import chart, real_route, shown_route


def draw(c, steps, kind="", sender=0, **more):
    return c.put("/api/org-chart/flows", json={"kind": kind, "sender": sender, "steps": steps, **more})


def bill(portal, who):
    res = sign_in(portal, who).post("/api/employee/bills", json={"vendor_name": "Shop", "amount": 900.0})
    assert res.status_code == 200, res.text
    with database.SessionLocal() as db:
        return db.query(models.DBBill.id).order_by(models.DBBill.id.desc()).first()[0]


def office(tenant):
    return {k: person(tenant, k) for k in ("staff", "project_manager", "ho_qs", "ho_coordinator")}


def _ids(p, *roles):
    return [p[r]["id"] for r in roles]


def test_a_drawn_order_is_the_one_the_paper_takes_and_waiting_papers_move_to_it(tenant, portal):
    p = office(tenant)
    waiting = bill(portal, p["staff"])
    assert real_route("bill", waiting) == _ids(p, "project_manager", "ho_qs", "ho_coordinator")
    as_owner(tenant)
    res = draw(tenant, ["ho_qs", "pm"], "bill")
    assert res.status_code == 200 and res.json()["saved"] and res.json()["moved"] == 1, res.text
    assert shown_route(tenant, "bill", p["staff"]["id"]) == _ids(p, "ho_qs", "project_manager")
    # Another kind of paper is not touched.
    assert shown_route(tenant, "purchase_order", p["project_manager"]["id"])[:2] == _ids(p, "ho_qs", "ho_coordinator")
    with_pending = [i for i in sign_in(portal, p["ho_qs"]).get("/api/approvals/inbox").json()["items"] if i["kind"] == "step"]
    assert with_pending
    # A step of the workflow sends to the steps after their own.
    assert real_route("bill", bill(portal, p["ho_qs"])) == _ids(p, "project_manager")
    as_owner(tenant)
    assert draw(tenant, None, "bill").json()["saved"]
    assert shown_route(tenant, "bill", p["staff"]["id"]) == _ids(p, "project_manager", "ho_qs", "ho_coordinator")


def test_one_persons_own_workflow_comes_before_everybodys(tenant, portal):
    p = office(tenant)
    other = person(tenant, "staff")
    draw(tenant, ["ho_qs"])
    draw(tenant, [p["ho_coordinator"]["id"]], sender=p["staff"]["id"])
    assert shown_route(tenant, "bill", p["staff"]["id"]) == _ids(p, "ho_coordinator")
    assert shown_route(tenant, "bill", other["id"]) == _ids(p, "ho_qs")
    assert real_route("bill", bill(portal, p["staff"])) == _ids(p, "ho_coordinator")


def test_waiting_papers_stay_when_asked_to(tenant, portal):
    p = office(tenant)
    waiting = bill(portal, p["staff"])
    as_owner(tenant)
    assert draw(tenant, ["ho_coordinator"], move_waiting=False).json()["moved"] == 0
    assert real_route("bill", waiting) == _ids(p, "project_manager", "ho_qs", "ho_coordinator")


def test_somebody_who_may_not_approve_is_asked_about_first(tenant, portal):
    p = office(tenant)
    clerk = person(tenant, "staff")
    res = draw(tenant, [clerk["id"]]).json()
    assert not res["saved"] and len(res["needs"]) == 1
    assert tenant.get("/api/org-chart/flows").json()["flows"] == []
    assert draw(tenant, [clerk["id"]], give_right=True).json()["saved"]
    assert shown_route(tenant, "bill", p["staff"]["id"]) == [clerk["id"]]
    assert clerk["id"] in real_route("bill", bill(portal, p["staff"]))


def test_what_cannot_be_drawn_and_who_cannot_draw(tenant, portal):
    p = office(tenant)
    for steps, sender in (([], 0), (["pm", "pm"], 0), (["nobody"], 0), ([999999], 0), ([p["ho_qs"]["id"]], p["ho_qs"]["id"])):
        assert draw(tenant, steps, sender=sender).status_code == 400, steps
    assert draw(tenant, ["pm"], "project_budget").status_code == 400
    assert sign_in(portal, p["ho_coordinator"]).put("/api/org-chart/flows", json={"steps": ["pm"]}).status_code in (401, 403)


def test_head_office_is_marked_by_post_and_by_hand(tenant, portal):
    p = office(tenant)
    people = chart(tenant)[1]
    assert people[p["ho_qs"]["id"]]["head_office"] and not people[p["staff"]["id"]]["head_office"]
    for who, on in (("staff", True), ("ho_qs", False)):
        assert tenant.put("/api/org-chart/head-office", json={"employee_id": p[who]["id"], "on": on}).status_code == 200
    people = chart(tenant)[1]
    assert people[p["staff"]["id"]]["head_office"] and not people[p["ho_qs"]["id"]]["head_office"]
    assert sign_in(portal, p["staff"]).put("/api/org-chart/head-office", json={"employee_id": p["staff"]["id"], "on": False}).status_code in (401, 403)
