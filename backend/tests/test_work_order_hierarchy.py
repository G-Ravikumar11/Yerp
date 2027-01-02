"""Every work order climbs the hierarchy: the project manager, then HO QS, then the HO
Coordinator, then the owner (what HO QS raises starts at the coordinator) - each
in turn, and each seeing it only when it is their turn."""
from conftest import make_employee
from test_departments_and_approvals import person, sign_in, inbox, decide, priced_order


def route(client, order_id):
    return client.get("/api/wo/orders/%d" % order_id).json()["order"]["approval_route"]


def test_what_ho_qs_raises_goes_to_the_coordinator_only_then_the_master(tenant, portal):
    pm = person(tenant, "project_manager")
    head = person(tenant, "head_projects")
    co = person(tenant, "ho_coordinator")
    qs = make_employee(tenant, permission_role="ho_qs", password="Crew1234", reports_to=pm["id"])   # even reporting to the PM
    tenant.put("/api/employees/%d" % qs["id"], json={"status": "active"})
    sign_in(portal, qs)
    order = priced_order(portal)
    assert portal.post("/api/wo/orders/%d/submit" % order["id"], json={}).status_code == 200
    steps = route(tenant, order["id"])
    assert len(steps) == 2 and co["last_name"] in steps[0]["name"] and steps[0]["status"] == "waiting" and steps[1]["owner"]
    for who in (pm, head):
        sign_in(portal, who)
        assert portal.post("/api/wo/orders/%d/approve" % order["id"], json={}).status_code in (403, 404)
        assert not [i for i in inbox(portal) if i["kind"] == "subcontract_order"]
    sign_in(portal, co)
    notes = portal.get("/api/employee/notifications").json()["notifications"]
    assert any(order["wo_number"] in n["message"] for n in notes)
    item = [i for i in inbox(portal) if i["kind"] == "subcontract_order"][0]
    assert "Step 1 of 2" in item["what"]
    res = portal.post("/api/wo/orders/%d/approve" % order["id"], json={"comments": "Rates fine"})
    assert res.json()["order"]["status"] == "PROVISIONAL" and "passed to" in res.json()["message"]
    item = [i for i in inbox(tenant) if i["kind"] == "subcontract_order"][0]
    assert item["mine"] is True
    assert decide(tenant, item, note="Authorised").json()["order"]["status"] == "APPROVED"
    assert [s["status"] for s in route(tenant, order["id"])] == ["approved", "approved"]


def test_a_bill_ho_qs_raises_goes_to_the_coordinator_and_no_project_manager(tenant, portal):
    person(tenant, "project_manager")
    person(tenant, "head_projects")
    co = person(tenant, "ho_coordinator")
    sign_in(portal, person(tenant, "ho_qs"))
    res = portal.post("/api/employee/bills", json={"vendor_name": "Hardware shop", "amount": 5000.0}).json()
    assert res["chain_length"] == 1 and co["last_name"] in res["next_approver"], res
    sign_in(portal, co)
    item = [i for i in inbox(portal) if i["kind"] == "step"][0]
    assert decide(portal, item).json()["status"] == "approved"


def test_papers_already_waiting_take_the_new_order_once(tenant, portal):
    from app import db as database, models
    from app.services import approvals
    from sqlalchemy import text
    pm = person(tenant, "project_manager")
    head = person(tenant, "head_projects")
    co = person(tenant, "ho_coordinator")
    qs = person(tenant, "ho_qs")
    hand = person(tenant, "staff")
    bill_of = lambda who, amount: (sign_in(portal, who), portal.post("/api/employee/bills", json={"vendor_name": "Shop", "amount": amount}))[1]
    sign_in(portal, qs)
    order = priced_order(portal)
    assert portal.post("/api/wo/orders/%d/submit" % order["id"], json={}).status_code == 200
    assert bill_of(qs, 5000.0).status_code == 200
    assert bill_of(hand, 700.0).status_code == 200
    C = models.DBApprovalChain
    with database.SessionLocal() as db:
        # As they were sent before: project manager then head of projects; the site's is signed by the project manager already.
        client_id = db.get(models.DBEmployee, qs["id"]).client_id
        papers = {}
        for r in db.query(C).filter(C.client_id == client_id).order_by(C.step).all():
            papers.setdefault((r.entity_type, r.entity_id, r.employee_id), []).append(r)
        for (kind, paper, sender), rows in papers.items():
            master = [r for r in rows if r.approver_id is None]
            for r in rows:
                if r not in master:
                    db.delete(r)
            for n, who in enumerate((pm, head), 1):
                db.add(C(client_id=client_id, entity_type=kind, entity_id=paper, employee_id=sender, approver_id=who["id"], step=n,
                         status="approved" if sender == hand["id"] and who is pm else "pending"))
            for r in master:
                r.step = 3
            if sender == hand["id"]:
                db.get(models.DBBill, paper).current_approval_step = 2
        db.execute(text("CREATE TABLE IF NOT EXISTS data_fixes (name VARCHAR PRIMARY KEY)"))
        db.execute(text("DELETE FROM data_fixes WHERE name = :n"), {"n": approvals.HEAD_OFFICE_ORDER % client_id})
        db.commit()
        assert approvals.redraw_waiting_routes(db, client_id) == 3, 'the order and both bills; the contractor is taken on already'
        assert approvals.redraw_waiting_routes(db, client_id) == 0
    steps = route(tenant, order["id"])
    assert co["last_name"] in steps[0]["name"] and [s["status"] for s in steps] == ["waiting", "pending", "skipped"] and steps[1]["owner"]
    for who in (pm, head):
        sign_in(portal, who)
        assert not inbox(portal)
    # The site's goes on to HO QS - the project manager is not asked again - and then the coordinator.
    sign_in(portal, qs)
    assert decide(portal, [i for i in inbox(portal) if i["kind"] == "step"][0]).json()["status"] == "pending"
    sign_in(portal, co)
    steps = [i for i in inbox(portal) if i["kind"] == "step"]
    assert len(steps) == 2 and all(decide(portal, i).json()["status"] == "approved" for i in steps)
    assert portal.post("/api/wo/orders/%d/approve" % order["id"], json={}).status_code == 200
    assert route(tenant, order["id"])[1]["status"] == "waiting"


def test_an_order_ho_qs_made_is_ho_qs_paper_even_when_the_master_sends_it(tenant, portal):
    person(tenant, "project_manager")
    co = person(tenant, "ho_coordinator")
    sign_in(portal, person(tenant, "ho_qs"))
    order = priced_order(portal)
    assert tenant.post("/api/wo/orders/%d/submit" % order["id"], json={}).status_code == 200
    steps = route(tenant, order["id"])
    assert len(steps) == 2 and co["last_name"] in steps[0]["name"] and steps[1]["owner"]


def test_sent_back_midway_it_returns_to_draft_and_the_route_closes(tenant, portal):
    co = person(tenant, "ho_coordinator")
    person(tenant, "head_projects")
    qs = person(tenant, "ho_qs")
    sign_in(portal, qs)
    order = priced_order(portal)          # raised by HO QS, as every order is
    portal.post("/api/wo/orders/%d/submit" % order["id"], json={})
    sign_in(portal, co)
    res = portal.post("/api/wo/orders/%d/reject" % order["id"], json={"comments": "Rate for shuttering too high"})
    assert res.status_code == 200 and res.json()["order"]["status"] == "DRAFT"
    assert [s["status"] for s in route(tenant, order["id"])] == ["rejected", "cancelled"]


def test_the_owner_may_sign_at_any_point_and_it_is_the_last_word(tenant, portal):
    person(tenant, "project_manager")
    person(tenant, "ho_coordinator")
    qs = person(tenant, "ho_qs")
    sign_in(portal, qs)
    order = priced_order(portal)          # raised by HO QS, as every order is
    portal.post("/api/wo/orders/%d/submit" % order["id"], json={})
    res = tenant.post("/api/wo/orders/%d/approve" % order["id"], json={})
    assert res.json()["order"]["status"] == "APPROVED"
    assert [s["status"] for s in route(tenant, order["id"])] == ["skipped", "approved"]


def test_somebody_who_has_left_is_passed_over(tenant, portal):
    co = person(tenant, "ho_coordinator")
    qs = person(tenant, "ho_qs")
    sign_in(portal, qs)
    order = priced_order(portal)          # raised by HO QS, as every order is
    portal.post("/api/wo/orders/%d/submit" % order["id"], json={})
    tenant.put("/api/employees/%d" % co["id"], json={"status": "terminated"})
    pending = tenant.get("/api/wo/orders/%d" % order["id"]).json()["order"]["pending_with"]
    assert "Master" in pending[0]


def test_the_owner_can_leave_the_last_signature_to_the_heads(tenant, portal):
    assert tenant.put("/api/approval-rules", json={"owner_signs_work_orders": False}).status_code == 200
    assert tenant.get("/api/approval-rules").json()["owner_signs_work_orders"] is False
    co = person(tenant, "ho_coordinator")
    qs = person(tenant, "ho_qs")
    sign_in(portal, qs)
    order = priced_order(portal)          # raised by HO QS, as every order is
    portal.post("/api/wo/orders/%d/submit" % order["id"], json={})
    assert len(route(tenant, order["id"])) == 1
    sign_in(portal, co)
    assert portal.post("/api/wo/orders/%d/approve" % order["id"], json={}).json()["order"]["status"] == "APPROVED"


def test_a_client_work_order_climbs_the_same_way(tenant, portal):
    from test_erp_contracts import order_with_budget
    pm = person(tenant, "project_manager")
    head = person(tenant, "head_projects")
    qs = person(tenant, "planning_billing")
    job, wo = order_with_budget(tenant)
    sign_in(portal, qs)
    res = portal.post("/api/erp/work-orders/%d/submit" % wo["id"])
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "pending" and res.json()["chain_length"] == 3
    assert res.json()["next_approver"].startswith(pm["first_name"])
    sign_in(portal, pm)
    item = [i for i in inbox(portal) if i["kind"] == "step"][0]
    assert decide(portal, item).json()["status"] == "pending"
    sign_in(portal, head)
    item = [i for i in inbox(portal) if i["kind"] == "step"][0]
    assert decide(portal, item).json()["status"] == "pending"
    item = [i for i in inbox(tenant) if i["kind"] == "step" and i["mine"]][0]
    assert decide(tenant, item).json()["status"] == "approved"


def test_placing_a_client_order_on_site_waits_for_its_approvals(tenant, portal):
    """Placing is not a way round the route: the order is sent for approval,
    says whose desk it is on, and is not measured until the last signature."""
    from test_erp_contracts import order_with_budget
    pm = person(tenant, "project_manager")
    qs = person(tenant, "planning_billing")
    job, wo = order_with_budget(tenant)
    sign_in(portal, qs)
    res = portal.post("/api/erp/work-orders/%d/place-order" % wo["id"])
    assert res.status_code == 200, res.text
    placed = res.json()["work_order"]
    assert placed["approval_status"] == "pending" and placed["status"] == "Awaiting Approval"
    assert placed["waiting_on"].startswith(pm["first_name"])
    assert "sent for approval" in res.json()["message"]
    listed = next(w for w in portal.get("/api/erp/work-orders").json()["work_orders"] if w["id"] == wo["id"])
    assert listed["waiting_on"].startswith(pm["first_name"])
    # Placing again while it waits is refused.
    assert portal.post("/api/erp/work-orders/%d/place-order" % wo["id"]).status_code == 409


# --- Who may see a draft -------------------------------------------------------------

def test_staff_see_only_the_orders_they_made_or_have_to_sign_or_were_shown(tenant, portal):
    pm = person(tenant, "project_manager")
    qs = person(tenant, "ho_qs")
    planner = person(tenant, "planning_billing")
    site = person(tenant, "staff")
    # The owner's own draft is the owner's - and head office's, which sees every order - but no site's.
    owners = priced_order(tenant)
    sign_in(portal, planner)
    assert portal.get("/api/wo/orders/%d" % owners["id"]).status_code == 404
    assert owners["id"] not in [o["id"] for o in portal.get("/api/wo/orders").json()["orders"]]
    assert portal.get("/api/wo/orders/%d/document.pdf" % owners["id"]).status_code == 404
    sign_in(portal, qs)
    assert portal.get("/api/wo/orders/%d" % owners["id"]).status_code == 200
    # HO QS's draft: not the project manager's, not the planner's, not the site's.
    mine = priced_order(portal)
    assert portal.get("/api/wo/orders/%d" % mine["id"]).status_code == 200
    assert mine["id"] in [o["id"] for o in portal.get("/api/wo/orders").json()["orders"]]
    for other in (pm, planner, site):
        sign_in(portal, other)
        assert portal.get("/api/wo/orders/%d" % mine["id"]).status_code == 404
        assert mine["id"] not in [o["id"] for o in portal.get("/api/wo/orders").json()["orders"]]
    assert tenant.get("/api/wo/orders/%d" % mine["id"]).status_code == 200      # the owner sees all
    # The maker can let someone in; nobody else but the owner can.
    sign_in(portal, qs)
    assert portal.put("/api/wo/orders/%d/access" % mine["id"], json={"employee_ids": [site["id"]]}).status_code == 200
    sign_in(portal, site)
    assert portal.get("/api/wo/orders/%d" % mine["id"]).status_code == 200
    assert portal.put("/api/wo/orders/%d/access" % mine["id"], json={"employee_ids": []}).status_code == 403
    # Sending the owner's order for approval shows it to whoever has to sign it, and to no one else.
    assert tenant.post("/api/wo/orders/%d/submit" % owners["id"], json={}).status_code == 200
    on_route = {r["name"] for r in tenant.get("/api/wo/orders/%d" % owners["id"]).json()["order"]["approval_route"]}
    for who in (planner, pm, site):
        sign_in(portal, who)
        name = "%s %s" % (who["first_name"], who["last_name"])
        seen = portal.get("/api/wo/orders/%d" % owners["id"]).status_code == 200
        assert seen == (name in on_route), name


def test_a_bill_climbs_every_rank_before_it_is_approved(tenant, portal):
    cm = person(tenant, "construction")
    pm = person(tenant, "project_manager")
    head = person(tenant, "head_projects")
    hand = person(tenant, "staff")
    sign_in(portal, hand)
    res = portal.post("/api/employee/bills", json={"vendor_name": "Hardware shop", "amount": 5000.0})
    assert res.json()["status"] == "pending" and res.json()["chain_length"] == 3
    for who in (cm, pm, head):
        sign_in(portal, who)
        item = [i for i in inbox(portal) if i["kind"] == "step"][0]
        out = decide(portal, item).json()
    assert out["status"] == "approved"


def test_the_manager_the_owner_set_is_asked_first_even_while_still_onboarding(tenant, portal):
    """People the owner adds with a login are 'onboarding' until somebody moves them on.
    The manager set for them is still their manager: the paper goes to that person, not to
    whoever happens to hold the right first."""
    earlier = person(tenant, "project_manager")                  # created first, holds the right
    chosen = make_employee(tenant, permission_role="project_manager", password="Crew1234")
    tenant.put("/api/employees/%d" % chosen["id"], json={"status": "onboarding"})
    hand = make_employee(tenant, permission_role="staff", password="Crew1234", reports_to=chosen["id"])
    tenant.put("/api/employees/%d" % hand["id"], json={"status": "onboarding"})
    person(tenant, "ho_qs")
    sign_in(portal, hand)
    res = portal.post("/api/employee/bills", json={"vendor_name": "Hardware shop", "amount": 5000.0}).json()
    assert chosen["last_name"] in res["next_approver"] and res["chain_length"] == 2


def test_a_revision_goes_up_the_same_line_and_the_owner_may_decide_it(tenant, portal):
    """Amending is raising again: the revision is a draft that goes for approval like any order,
    the owner can approve it as raised, and approving it moves the old order to 'amended'."""
    person(tenant, "project_manager")
    base = priced_order(tenant)
    assert tenant.post("/api/wo/orders/%d/self-approve" % base["id"], json={}).json()["order"]["status"] == "APPROVED"
    rev = tenant.post("/api/wo/orders/%d/amend" % base["id"], json={"comments": "More quantity"}).json()["order"]
    assert rev["status"] == "DRAFT"
    assert "SUBMIT" in rev["actions"]
    sent = tenant.post("/api/wo/orders/%d/submit" % rev["id"], json={})
    assert sent.status_code == 200 and sent.json()["order"]["status"] == "PROVISIONAL"
    item = [i for i in inbox(tenant) if i["kind"] == "subcontract_order" and i["id"] == rev["id"]][0]
    assert item["mine"] is False and item["waiting_on"]            # with the manager, shown to the owner
    assert decide(tenant, item, note="").json()["order"]["status"] == "APPROVED"
    assert tenant.get("/api/wo/orders/%d" % base["id"]).json()["order"]["status"] == "AMENDED"


def test_what_reached_the_master_without_the_coordinator_goes_back_to_them_first(tenant, portal):
    """An order and a bill sent on the old route, signed by the project manager and a head, then waiting on the Master."""
    from app import db as database, models
    from app.core import cache
    from app.services import approvals
    pm, head, co, qs = (person(tenant, r) for r in ("project_manager", "head_projects", "ho_coordinator", "ho_qs"))
    sign_in(portal, qs)
    order, seen = priced_order(portal), priced_order(portal)
    for o in (order, seen):
        assert portal.post("/api/wo/orders/%d/submit" % o["id"], json={}).status_code == 200
    C = models.DBApprovalChain
    with database.SessionLocal() as db:
        client_id = db.get(models.DBEmployee, qs["id"]).client_id
        for o, signed in ((order, (pm, head)), (seen, (pm, co))):
            rows = db.query(C).filter_by(entity_type="subcontract_order", entity_id=o["id"]).order_by(C.step).all()
            rows[0].approver_id, rows[0].status = signed[0]["id"], "approved"
            rows[1].step = 3
            db.add(C(client_id=client_id, entity_type="subcontract_order", entity_id=o["id"], employee_id=qs["id"], approver_id=signed[1]["id"], step=2, status="approved"))
            db.add(C(client_id=client_id, entity_type="subcontract_order", entity_id=o["id"], employee_id=qs["id"], approver_id=head["id"], step=4, status="skipped"))
        db.commit()
    card = {i["id"]: i for i in inbox(tenant)}[order["id"]]
    assert card["mine"] and "Step 3 of 3." in card["what"] and len(card["signed_by"]) == 2, "the step taken out is not counted"
    with database.SessionLocal() as db:
        assert approvals.redraw_waiting_routes(db, client_id, again=True) == 1, "the one the coordinator signed stays with the Master"
        at = {o["id"]: next(r.approver_id for r in db.query(C).filter_by(entity_type="subcontract_order", entity_id=o["id"], status="pending").order_by(C.step)) for o in (order, seen)}
    assert at == {order["id"]: co["id"], seen["id"]: None}
    cache._READ_CACHE.clear()                     # changed outside a request, as at start-up: the inbox keeps an answer for 30 seconds
    cards = {i["id"]: i for i in inbox(tenant)}
    assert co["last_name"] in cards[order["id"]]["waiting_on"] and not cards[order["id"]]["mine"] and cards[seen["id"]]["mine"]
    sign_in(portal, co)
    assert portal.post("/api/wo/orders/%d/approve" % order["id"], json={}).status_code == 200
    assert {i["id"]: i for i in inbox(tenant)}[order["id"]]["mine"]
