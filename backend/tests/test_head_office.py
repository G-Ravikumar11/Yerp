"""Head office: HO QS and HO Coordinator.

Head office is two people who look after every site at once. They sign in at the same page as
everybody else and land on the HO portal. HO QS is the only one in the business - with the Master -
who opens a vendor code, a work order (the client's or a sub contractor's) or a BOQ. The coordinator
sees all of it, follows up what is waiting and keeps drafts up to date, but opens none of them. Three
sites each registering contractors and raising orders is how one contractor ends up with two vendor codes.
"""
import uuid

from conftest import as_owner, make_employee


PASSWORD = "Head0ffice1"


def person(tenant, role, **over):
    emp = make_employee(tenant, permission_role=role, password=PASSWORD, **over)
    tenant.put("/api/employees/%d" % emp["id"], json={"status": "active"})
    return emp


def sign_in(client, emp):
    res = client.post("/api/employee/auth/login", json={"email": emp["email"], "password": PASSWORD})
    assert res.status_code == 200, res.text
    return client


def project(tenant, name="Kokapet Towers"):
    res = tenant.post("/api/jobs", json={"name": "%s %s" % (name, uuid.uuid4().hex[:4]), "customer_name": "L&T"})
    assert res.status_code == 200, res.text
    return res.json()


def vendor_body(**over):
    body = {"company_name": "Sri Balaji Civil Works %s" % uuid.uuid4().hex[:6],
            "pan": "AAAPB1234C", "gst_number": "36AAAPB1234C1ZP"}
    body.update(over)
    return body


def order_body(job, con, **over):
    body = {"contractor_id": con["id"], "job_id": job["id"], "department": "Civil",
            "work_type": "Civil", "subject": "Raft and columns, block A",
            "commencement_date": "2026-05-01", "completion_date": "2026-11-30",
            "gst_rate": 18, "tds_rate": 1}
    body.update(over)
    return body


def finished_good(tenant):
    made = tenant.post("/api/erp/items/bulk", json={"items": [
        {"kind": "FG", "item_name": "RCC M25 RAFT %s" % uuid.uuid4().hex[:4], "units_of_measure": "cum"}]})
    assert made.status_code == 200, made.text
    return made.json()["codes"][0]


def client_order_body(job, code):
    return {"job_id": job["id"], "reference": "LT/PO/7", "lines": [{"code": code, "qty": 250, "rate": 6800}]}


# --- The two people ------------------------------------------------------------

def test_both_are_access_levels_hr_can_give(tenant):
    roles = {r["code"]: r for r in tenant.get("/api/hr/levels").json()["permission_roles"]}
    assert roles["ho_qs"]["label"] == "HO QS"
    assert roles["ho_coordinator"]["label"] == "HO Coordinator"
    assert {"vendors.create", "workorders.create", "boq.create"} <= set(roles["ho_qs"]["permissions"])
    assert not {"vendors.create", "workorders.create", "boq.create"} & set(roles["ho_coordinator"]["permissions"])


def test_they_sign_in_at_the_same_door_and_are_told_they_are_head_office(tenant, portal):
    qs, co, site = person(tenant, "ho_qs"), person(tenant, "ho_coordinator"), person(tenant, "planning_billing")
    for emp, ho in ((qs, True), (co, True), (site, False)):
        me = sign_in(portal, emp).get("/api/employee/auth/me").json()
        assert me["head_office"] is ho, emp["permission_role"]
    assert sign_in(portal, qs).get("/api/employee/auth/me").json()["permission_role_label"] == "HO QS"


# --- Only HO QS opens them ---------------------------------------------------------

def test_ho_qs_opens_a_vendor_code_a_work_order_both_ways_and_a_boq(tenant, portal):
    job, code = project(tenant), finished_good(tenant)
    qs = sign_in(portal, person(tenant, "ho_qs"))

    con = qs.post("/api/wo/contractors", json=vendor_body())
    assert con.status_code == 200, con.text
    assert con.json()["vendor_code"].startswith("IV")

    wo = qs.post("/api/wo/orders", json=order_body(job, con.json()))
    assert wo.status_code == 200, wo.text
    assert wo.json()["order"]["status"] == "DRAFT"

    client_wo = qs.post("/api/erp/work-orders/build", json=client_order_body(job, code))
    assert client_wo.status_code == 200, client_wo.text

    boq = qs.post("/api/boqs", json={"job_id": job["id"]})
    assert boq.status_code == 200, boq.text


def test_the_coordinator_opens_none_of_them_and_is_told_who_does(tenant, portal):
    job, code = project(tenant), finished_good(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    co = sign_in(portal, person(tenant, "ho_coordinator"))

    refusals = [
        (co.post("/api/wo/contractors", json=vendor_body()), "Vendor codes"),
        (co.post("/api/wo/orders", json=order_body(job, con)), "Work orders"),
        (co.post("/api/erp/work-orders/build", json=client_order_body(job, code)), "Work orders"),
        (co.post("/api/boqs", json={"job_id": job["id"]}), "BOQs"),
    ]
    for res, what in refusals:
        assert res.status_code == 403, res.text
        assert res.json()["detail"].startswith(what + " are opened by HO QS"), res.text


def test_nobody_on_a_site_opens_them_either(tenant, portal):
    """Whole-company, not just head office: the planner and the project manager used to."""
    job = project(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    for role in ("planning_billing", "project_manager", "head_projects", "construction"):
        who = sign_in(portal, person(tenant, role))
        assert who.post("/api/wo/contractors", json=vendor_body()).status_code == 403, role
        assert who.post("/api/wo/orders", json=order_body(job, con)).status_code == 403, role
        assert who.post("/api/boqs", json={"job_id": job["id"]}).status_code == 403, role


def test_the_master_still_opens_all_three(tenant):
    job, code = project(tenant), finished_good(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body())
    assert con.status_code == 200
    assert tenant.post("/api/wo/orders", json=order_body(job, con.json())).status_code == 200
    assert tenant.post("/api/erp/work-orders/build", json=client_order_body(job, code)).status_code == 200
    assert tenant.post("/api/boqs", json={"job_id": job["id"]}).status_code == 200


def test_ticking_the_box_by_hand_for_somebody_else_does_not_give_it(tenant, portal):
    """The way to give somebody these is to make them HO QS - never one box at a time."""
    emp = person(tenant, "planning_billing")
    res = tenant.put("/api/employees/%d/permissions" % emp["id"], json={
        "permission_role": "planning_billing",
        "permissions": ["self.service", "billing.manage", "workorders.manage", "vendors.create", "boq.create"]})
    assert res.status_code == 200, res.text
    assert "vendors.create" not in res.json()["permissions"]
    who = sign_in(portal, emp)
    assert "boq.create" not in who.get("/api/employee/auth/me").json()["permissions"]
    assert who.post("/api/wo/contractors", json=vendor_body()).status_code == 403


def test_a_copy_and_an_amendment_are_new_orders_so_ho_qs_makes_them(tenant, portal):
    job = project(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    order = tenant.post("/api/wo/orders", json=order_body(job, con)).json()["order"]
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    assert co.post("/api/wo/orders/%d/copy" % order["id"]).status_code == 403
    qs = sign_in(portal, person(tenant, "ho_qs"))
    assert qs.post("/api/wo/orders/%d/copy" % order["id"]).status_code == 200


def test_only_ho_qs_changes_a_vendor_code_but_the_coordinator_keeps_the_form_up_to_date(tenant, portal):
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    body = vendor_body(company_name=con["company_name"], phone_number="9849012345")
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    assert co.put("/api/wo/contractors/%d" % con["id"], json=body).status_code == 200
    moved = co.put("/api/wo/contractors/%d" % con["id"], json=dict(body, vendor_code="IV9999"))
    assert moved.status_code == 403
    assert "HO QS" in moved.json()["detail"]
    qs = sign_in(portal, person(tenant, "ho_qs"))
    assert qs.put("/api/wo/contractors/%d" % con["id"], json=dict(body, vendor_code="IV9999")).status_code == 200


# --- Head office sees every site ------------------------------------------------------

def test_head_office_sees_every_order_and_a_site_sees_only_its_own(tenant, portal):
    job = project(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    order = tenant.post("/api/wo/orders", json=order_body(job, con)).json()["order"]

    co = sign_in(portal, person(tenant, "ho_coordinator"))
    assert order["id"] in [o["id"] for o in co.get("/api/wo/orders").json()["orders"]]
    assert co.get("/api/wo/orders/%d" % order["id"]).status_code == 200
    # Keeping a draft up to date is the coordinator's job.
    edited = co.put("/api/wo/orders/%d" % order["id"], json={"subject": "Raft, columns and slab, block A",
                                                              "department": "Civil"})
    assert edited.status_code == 200, edited.text

    site = sign_in(portal, person(tenant, "planning_billing"))
    assert order["id"] not in [o["id"] for o in site.get("/api/wo/orders").json()["orders"]]


def test_the_coordinator_cannot_decide_who_else_sees_an_order_ho_qs_made(tenant, portal):
    job = project(tenant)
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    qs_emp = person(tenant, "ho_qs")
    order = sign_in(portal, qs_emp).post("/api/wo/orders", json=order_body(job, con)).json()["order"]
    assert portal.get("/api/wo/orders/%d/access" % order["id"]).status_code == 200
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    assert co.get("/api/wo/orders/%d/access" % order["id"]).status_code == 403


# --- The HO portal --------------------------------------------------------------------

def test_the_portal_counts_what_head_office_looks_after(tenant, portal):
    job, other = project(tenant), project(tenant, "Narsingi Villas")
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    tenant.post("/api/wo/orders", json=order_body(job, con))
    tenant.post("/api/boqs", json={"job_id": job["id"]})

    co = sign_in(portal, person(tenant, "ho_coordinator"))
    view = co.get("/api/ho/overview")
    assert view.status_code == 200, view.text
    data = view.json()
    assert data["person"]["role"] == "ho_coordinator"
    assert data["person"]["may_create"] == {"vendors": False, "work_orders": False, "boq": False}
    assert data["vendors"]["registered"] >= 1
    assert data["subcontract_orders"]["draft"] >= 1
    assert data["boqs"]["count"] >= 1
    assert other["id"] in [j["id"] for j in data["projects_without_boq"]]
    assert job["id"] not in [j["id"] for j in data["projects_without_boq"]]
    assert any(d["kind"] == "subcontract_order" for d in data["drafts"])

    qs = sign_in(portal, person(tenant, "ho_qs")).get("/api/ho/overview").json()
    assert qs["person"]["may_create"] == {"vendors": True, "work_orders": True, "boq": True}

    as_owner(tenant)
    assert tenant.get("/api/ho/overview").json()["person"]["role"] == "owner"


def test_the_portal_is_head_offices_not_a_sites(tenant, portal):
    site = sign_in(portal, person(tenant, "project_manager"))
    assert site.get("/api/ho/overview").status_code == 403


def test_the_follow_up_list_says_on_whom_each_thing_waits(tenant, portal):
    """A registration made by HO QS waits for somebody who approves - the coordinator chases it."""
    qs = sign_in(portal, person(tenant, "ho_qs"))
    made = qs.post("/api/wo/contractors", json=vendor_body()).json()
    assert made["registration_status"] == "PENDING"
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    waiting = co.get("/api/ho/overview").json()["waiting"]
    assert any(w["kind"] == "contractor" and w["id"] == made["id"] for w in waiting)
    assert all(w["kind"] != "leave" for w in waiting)


# --- A won tender ----------------------------------------------------------------------

def _won_tender(who):
    est = who.post("/api/estimates", json={"title": "295 KLD STP %s" % uuid.uuid4().hex[:4],
                                           "customer_name": "L&T", "overhead_percent": 0, "profit_percent": 0})
    assert est.status_code == 200, est.text
    est = est.json()["estimate"]
    who.post("/api/estimates/%d/items" % est["id"], json={"item_no": "1.1", "description": "M25 RCC raft",
                                                         "uom": "cum", "quantity": 250, "cost_rate": 6800})
    assert who.post("/api/estimates/%d/submit" % est["id"]).status_code == 200
    out = who.post("/api/estimates/%d/win" % est["id"])
    assert out.status_code == 200, out.text
    return out.json()


def test_a_tender_won_by_the_planner_leaves_the_work_order_to_ho_qs(tenant, portal):
    planner = sign_in(portal, person(tenant, "planning_billing"))
    out = _won_tender(planner)
    assert out["estimate"]["status"] == "WON"
    assert "work_order" not in out and not out["estimate"]["work_order_id"]
    assert "HO QS" in out["message"]
    est_id = out["estimate"]["id"]
    assert planner.post("/api/estimates/%d/work-order" % est_id).status_code == 403

    qs = sign_in(portal, person(tenant, "ho_qs"))
    made = qs.post("/api/estimates/%d/work-order" % est_id)
    assert made.status_code == 200, made.text
    assert made.json()["work_order"]["total_value"] == 250 * 6800
    assert made.json()["estimate"]["work_order_id"] == made.json()["work_order"]["id"]
    assert qs.post("/api/estimates/%d/work-order" % est_id).status_code == 409


def test_a_tender_won_by_the_master_still_draws_up_its_order(tenant):
    out = _won_tender(tenant)
    assert out["work_order"]["status"] == "Draft"


# --- Where HO QS sits on the approval ladder ----------------------------------------------

def _route(tenant, raiser):
    """The people a paper from `raiser` passes, lowest first, as the approval chain builds it."""
    import main
    from app.services.approvals import hierarchy_chain
    db = main.database.SessionLocal()
    try:
        emp = db.query(main.models.DBEmployee).filter(main.models.DBEmployee.id == raiser["id"]).first()
        rungs = hierarchy_chain(db, emp.client_id, emp.id, "subcontracts.approve")
        return [r["name"] for r in rungs]
    finally:
        db.close()


def _names(*people):
    return ["%s %s" % (e["first_name"], e["last_name"]) for e in people]


def test_what_a_site_raises_goes_project_manager_ho_qs_coordinator_master(tenant):
    site = person(tenant, "construction")
    pm, qs = person(tenant, "project_manager"), person(tenant, "ho_qs")
    head = person(tenant, "head_projects")
    co = person(tenant, "ho_coordinator")
    names = _route(tenant, site)
    assert names[:-1] == _names(pm, qs, co) and "Master" in names[-1]
    # A project manager's goes to HO QS, whoever they report to.
    for boss in (head, co):
        assert tenant.put("/api/employees/%d" % pm["id"], json={"reports_to": boss["id"]}).status_code == 200
        assert _route(tenant, pm)[:-1] == _names(qs, co)
        assert _route(tenant, site)[:-1] == _names(pm, qs, co)


def test_with_no_coordinator_the_head_of_projects_signs_after_ho_qs(tenant):
    site = person(tenant, "construction")
    pm, qs, head = person(tenant, "project_manager"), person(tenant, "ho_qs"), person(tenant, "head_projects")
    assert _route(tenant, site)[:-1] == _names(pm, qs, head)
    assert _route(tenant, qs)[:-1] == _names(head)


def test_with_no_ho_qs_the_coordinator_is_not_put_on_the_route(tenant):
    site = person(tenant, "construction")
    co = person(tenant, "ho_coordinator")
    assert _names(co)[0] not in _route(tenant, site)


def test_what_ho_qs_raises_goes_to_the_coordinator_only(tenant):
    pm = person(tenant, "project_manager")
    qs = make_employee(tenant, permission_role="ho_qs", reports_to=pm["id"])
    person(tenant, "head_projects")
    assert all("Master" in n for n in _route(tenant, qs)[1:])
    co = person(tenant, "ho_coordinator")
    names = _route(tenant, qs)
    assert names[:-1] == _names(co) and "Master" in names[-1]


def test_the_coordinator_signs_and_not_the_planning_head_with_the_same_access(tenant):
    """Both hold the HO Coordinator's access, and project managers report to the Planning Head."""
    def person(tenant, access, **over):
        return make_employee(tenant, permission_role=access, **over)
    planning = person(tenant, "ho_coordinator", role="ho_planning_head")
    co = person(tenant, "ho_coordinator", role="coordinator")
    pm = person(tenant, "project_manager", reports_to=planning["id"])
    qs = person(tenant, "ho_qs", role="ho_qs", reports_to=planning["id"])
    site = person(tenant, "construction", reports_to=pm["id"])
    assert _route(tenant, site)[:-1] == _names(pm, qs, co)
    assert _route(tenant, pm)[:-1] == _names(qs, co)
    assert _route(tenant, qs)[:-1] == _names(co)


# --- The coordinator follows up; it creates projects and starts nothing else ----------------

def test_the_coordinator_starts_no_tender_bill_or_variation_but_ho_qs_can(tenant, portal):
    job = project(tenant)
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    for url, body in (("/api/estimates", {"title": "Tender", "job_id": job["id"]}),
                      ("/api/ra-bills", {"work_order_id": 1}),
                      ("/api/variations", {"work_order_id": 1, "title": "v"}),
                      ("/api/sub-bills", {"order_id": 1})):
        res = co.post(url, json=body)
        assert res.status_code == 403, (url, res.text)
        assert "coordinator" in res.json()["detail"]
    qs = sign_in(portal, person(tenant, "ho_qs"))
    assert qs.post("/api/estimates", json={"title": "Tender", "job_id": job["id"]}).status_code == 200
    assert qs.post("/api/jobs", json={"name": "QS job", "customer_name": "x"}).status_code == 200


def test_the_coordinator_creates_a_project_and_sees_it(tenant, portal):
    co = sign_in(portal, person(tenant, "ho_coordinator"))
    made = co.post("/api/jobs", json={"name": "Coordinator job", "customer_name": "x"})
    assert made.status_code == 200, made.text
    assert "Coordinator job" in [j["name"] for j in co.get("/api/jobs").json()["jobs"]]


def test_register_subcontractors_can_be_given_to_anybody_and_opens_the_vendor_code_too(tenant, portal):
    """"Register subcontractors" is a box of its own, given to any designation: the person registers a contractor and
    gives its vendor code (blank: the next in the series), and the form waits for approval. A code already taken is
    refused as for HO QS."""
    emp = person(tenant, "site_engineer")
    res = tenant.put("/api/employees/%d/permissions" % emp["id"], json={
        "permission_role": "site_engineer",
        "permissions": ["self.service", "subcontractors.view", "contractors.register"]})
    assert res.status_code == 200, res.text
    assert "contractors.register" in res.json()["permissions"]
    who = sign_in(portal, emp)
    made = who.post("/api/wo/contractors", json=vendor_body(vendor_code="MYOWN-1"))
    assert made.status_code == 200, made.text
    assert made.json()["vendor_code"] == "MYOWN-1" and made.json()["registration_status"] == "PENDING"
    assert who.post("/api/wo/contractors", json=vendor_body(vendor_code="MYOWN-1")).status_code == 409
    assert who.post("/api/wo/contractors", json=vendor_body()).json()["vendor_code"]     # blank: next in the series

    other = sign_in(portal.__class__(portal.app), person(tenant, "site_engineer"))
    refused = other.post("/api/wo/contractors", json=vendor_body())
    assert refused.status_code == 403 and refused.json()["detail"].startswith("Vendor codes are opened by HO QS")


def test_the_master_changes_a_vendor_code(tenant):
    con = tenant.post("/api/wo/contractors", json=vendor_body()).json()
    body = vendor_body(company_name=con["company_name"], vendor_code="MASTER-7")
    res = tenant.put("/api/wo/contractors/%d" % con["id"], json=body)
    assert res.status_code == 200, res.text
    listed = [c for c in tenant.get("/api/wo/contractors").json()["contractors"] if c["id"] == con["id"]]
    assert listed and listed[0]["vendor_code"] == "MASTER-7"


def test_the_master_chooses_the_ho_coordinator_and_waiting_papers_move_to_them(tenant, portal):
    other = person(tenant, "ho_coordinator")
    person(tenant, "project_manager")
    qs = person(tenant, "ho_qs")
    chosen = person(tenant, "staff", first_name="Chosen")
    sign_in(portal, qs)
    bill = portal.post("/api/employee/bills", json={"vendor_name": "Shop", "amount": 900.0}).json()
    assert other["last_name"] in bill["next_approver"]
    assert portal.put("/api/approval-rules/ho-coordinator", json={"employee_id": qs["id"]}).status_code in (401, 403)

    as_owner(tenant)
    assert tenant.put("/api/approval-rules/ho-coordinator", json={"employee_id": qs["id"]}).status_code == 400
    assert tenant.put("/api/approval-rules/ho-coordinator", json={"employee_id": 999999}).status_code == 400
    res = tenant.put("/api/approval-rules/ho-coordinator", json={"employee_id": chosen["id"]})
    assert res.status_code == 200 and res.json()["moved"] >= 1, res.text
    rules = tenant.get("/api/approval-rules").json()
    assert rules["ho_coordinator_id"] == chosen["id"] and chosen["id"] in [p["id"] for p in rules["ho_coordinator_choices"]]
    now = tenant.get("/api/employees/%d" % chosen["id"]).json()
    assert now["permission_role"] == "ho_coordinator" and now["role"] == "coordinator"
    assert _route(tenant, qs)[0] == _names(chosen)[0]
    kinds = lambda who: [i["kind"] for i in sign_in(portal, who).get("/api/approvals/inbox").json()["items"]]
    assert "step" in kinds(chosen) and "step" not in kinds(other)
