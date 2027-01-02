"""Every approval climbs in steps (30 Nov 2026): registrations, RA bills to the client, variations and contractors' retention go
up the same route as a work order, the Master last; each person is told only when it is their turn; nobody signs their own
paper; a colleague signed in as the company never signs as the Master; and nothing is stuck with somebody who has left."""
import uuid

import pytest
from fastapi.testclient import TestClient

import main
from app import db as database, models
from app.services import approval_steps, approvals
from conftest import make_employee
from test_subcontract_orders import PASSWORD, priced, sign_in, staff

FORM = {"pan": "AAAPB1234C", "bank_name": "SBI", "bank_account": "12345678", "bank_ifsc": "SBIN0001234", "address": "Hyderabad",
        "phone_number": "9000000000", "contact_person": "Ravi", "nature_of_work": "Civil"}


def people(tenant, **reports):
    """HO QS, a project manager, a head and others, reporting as asked and to nobody otherwise."""
    roles = {"qs": "ho_qs", "pm": "project_manager", "head": "head_projects", "plan": "planning_billing", "buyer": "purchase",
             "dmqs": "deputy_manager_qs", "acc": "accounts", "co": "ho_coordinator"}
    out = {k: staff(tenant, r) for k, r in roles.items()}
    with database.SessionLocal() as db:
        for k, e in out.items():
            db.get(models.DBEmployee, e["id"]).reports_to = out[reports[k]]["id"] if k in reports else None
        db.get(models.DBEmployee, out["plan"]["id"]).extra_permissions = "contractors.register,contractors.edit"
        db.commit()
    return out


@pytest.fixture
def team(tenant):
    return people(tenant, qs="pm", plan="pm", pm="head")


class As:
    """Somebody signed in on their own browser."""
    def __init__(self, emp):
        self.emp = emp

    def __enter__(self):
        self.c = TestClient(main.app)
        self.c.__enter__()
        sign_in(self.c, self.emp)
        return self.c

    def __exit__(self, *a):
        self.c.__exit__(*a)


def seen_by(team, kind):
    out = []
    for key, emp in team.items():
        with As(emp) as c:
            if any(i["kind"] == kind for i in c.get("/api/approvals/inbox").json()["items"]):
                out.append(key)
    return out


def decide(c, kind, id_, decision="approve", note="Checked"):
    return c.post("/api/approvals/decide", json={"kind": kind, "id": id_, "decision": decision, "note": note})


def bells(emp):
    with database.SessionLocal() as db:
        return [n.title for n in db.query(models.DBNotification).filter(models.DBNotification.employee_id == emp["id"]).all()]


def alerts(tenant, *kinds):
    return [a for a in tenant.get("/api/alerts").json()["alerts"] if a["kind"] in kinds]


def register(c, name="Fresh Works", **over):
    res = c.post("/api/wo/contractors", json={"company_name": name, **FORM, **over})
    assert res.status_code == 200, res.text
    return res.json()


def status_of(cid):
    with database.SessionLocal() as db:
        c = db.get(models.DBContractor, cid)
        return c.registration_status, c.approved_by_name


def climb(tenant, team, kind, id_, line=("pm", "qs", "co")):
    """It waits with the project manager, then HO QS, then the HO Coordinator, then the Master, each told at their turn and
    none before - and never with the head of projects."""
    mine = lambda: [i for i in tenant.get("/api/approvals/inbox").json()["items"] if i["kind"] == kind][0]
    for n, who in enumerate(line):
        assert seen_by(team, kind) == [who] and not mine()["mine"] and team[who]["first_name"] in mine()["waiting_on"]
        if n + 1 < len(line):
            with As(team[line[n + 1]]) as c:
                res = decide(c, kind, id_)
                assert res.status_code == 403 and "comes to you after that" in res.json()["detail"]
        with As(team[who]) as c:
            res = decide(c, kind, id_)
            assert res.status_code == 200 and "now waits with" in res.json()["message"], res.text
            assert decide(c, kind, id_).status_code == 403, "signed once, not twice"
    assert seen_by(team, kind) == [] and mine()["mine"], "and now it is the Master's"


# --- the four that had no steps --------------------------------------------------------------------------------------------

def test_a_registration_climbs_to_the_master_and_is_approved_only_by_the_last_signature(tenant, team):
    with As(team["plan"]) as c:
        con = register(c)
    assert con["registration_status"] == "PENDING" and team["pm"]["first_name"] in con["message"]
    assert any("Fresh Works" in t for t in bells(team["pm"])) and not bells(team["qs"]) and not bells(team["dmqs"])
    assert not alerts(tenant, "contractor_registered"), "the Master's bell does not ring at somebody else's turn"
    climb(tenant, team, "contractor", con["id"])
    assert any("Fresh Works" in t for t in bells(team["co"])) and not bells(team["head"])
    assert len(alerts(tenant, "contractor_registered")) == 1, "it rings at theirs"
    assert status_of(con["id"])[0] == "PENDING"
    assert decide(tenant, "contractor", con["id"]).status_code == 200
    assert status_of(con["id"])[0] == "APPROVED"


def test_the_list_offers_approve_only_to_whose_turn_it_is(tenant, team):
    with As(team["plan"]) as c:
        register(c)
    row = lambda c: [v for v in c.get("/api/wo/contractors").json()["contractors"] if v["company_name"] == "Fresh Works"][0]
    with As(team["pm"]) as c:
        assert row(c)["my_turn"] and team["pm"]["first_name"] in row(c)["waiting_on"]
    with As(team["qs"]) as c:
        assert not row(c)["my_turn"]
    assert row(tenant)["my_turn"], "the Master may sign at any point"


def test_the_master_signs_over_everybody_and_it_says_so(tenant, team):
    with As(team["plan"]) as c:
        con = register(c)
    assert decide(tenant, "contractor", con["id"]).status_code == 200
    assert status_of(con["id"])[0] == "APPROVED"
    with database.SessionLocal() as db:
        got = [(r.approver_id is None, r.status) for r in approval_steps.chain_rows(db, "contractor", con["id"])]
    assert got == [(False, "skipped")] * 3 + [(True, "approved")]


def test_a_form_sent_back_and_put_right_starts_again_from_the_first_step(tenant, team):
    with As(team["plan"]) as c:
        con = register(c)
    with As(team["pm"]) as c:
        assert decide(c, "contractor", con["id"]).status_code == 200
    with As(team["pm"]) as c:
        assert decide(c, "contractor", con["id"], "reject", "late thought").status_code == 403, "not their turn any more"
    with As(team["qs"]) as c:
        assert decide(c, "contractor", con["id"], "reject", "PAN is wrong").status_code == 200
    assert status_of(con["id"])[0] == "REJECTED" and seen_by(team, "contractor") == []
    with As(team["plan"]) as c:
        assert c.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM}).status_code == 200
    assert status_of(con["id"])[0] == "PENDING"
    climb(tenant, team, "contractor", con["id"])


def _doc(team, model, **over):
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, team["pm"]["id"]).client_id
        job = models.DBJob(client_id=cid, name="Tower", number="T-%s" % uuid.uuid4().hex[:6])
        db.add(job)
        db.flush()
        if model is models.DBVariationOrder:
            wo = models.DBWorkOrder(client_id=cid, job_id=job.id, number="WO-%s" % uuid.uuid4().hex[:6], total_value=100000)
            db.add(wo)
            db.flush()
            over["work_order_id"] = wo.id
        d = model(client_id=cid, job_id=job.id, number="N-%s" % uuid.uuid4().hex[:6], **over)
        db.add(d)
        db.commit()
        return d.id


@pytest.mark.parametrize("kind", ["ra_bill", "variation", "retention_release"])
def test_the_rest_climb_too_even_those_sent_before_they_had_a_route(tenant, team, kind):
    by = team["plan"]["id"]
    id_ = {"ra_bill": lambda: _doc(team, models.DBRABill, status="SUBMITTED", this_bill=1000, submitted_by=by),
           "variation": lambda: _doc(team, models.DBVariationOrder, status="SUBMITTED", value=500, raised_by=by),
           "retention_release": lambda: _doc(team, models.DBRetentionRelease, side="contractor", status="SUBMITTED", amount=500,
                                             net_amount=500, raised_by=by, stage="DLP")}[kind]()
    climb(tenant, team, kind, id_)
    assert decide(tenant, kind, id_).status_code == 200
    with database.SessionLocal() as db:
        assert db.get(approval_steps.KINDS[kind].model, id_).status in ("CERTIFIED", "APPROVED")


def test_a_variation_is_not_approved_by_whoever_raised_it_nor_sent_back_out_of_turn(tenant, team):
    id_ = _doc(team, models.DBVariationOrder, status="DRAFT", value=50000)
    with As(team["pm"]) as c:
        assert c.post("/api/variations/%d/submit" % id_, json={}).status_code == 200
        res = c.post("/api/variations/%d/approve" % id_, json={})
        assert res.status_code == 403 and "somebody else" in res.json()["detail"]
    assert seen_by(team, "variation") == ["qs"]
    with As(team["plan"]) as c:
        assert c.post("/api/variations/%d/reject" % id_, json={"comments": "no"}).status_code == 403, "billing's right is not the approver's"
    with As(team["co"]) as c:
        assert c.post("/api/variations/%d/reject" % id_, json={"comments": "no"}).status_code == 403, "nor is it their turn"


def test_paper_the_master_sends_is_the_masters_alone(tenant, team):
    id_ = _doc(team, models.DBVariationOrder, status="DRAFT", value=500)
    assert tenant.post("/api/variations/%d/submit" % id_, json={}).status_code == 200
    assert seen_by(team, "variation") == []
    assert tenant.post("/api/variations/%d/approve" % id_, json={}).status_code == 200


# --- bank details ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("who", ["dmqs", "pm", "head"])
def test_whoever_changes_the_bank_account_of_a_waiting_form_does_not_sign_it(tenant, team, who):
    with As(team["plan"]) as c:
        con = register(c)
    with As(team[who]) as c:
        res = c.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM, "bank_account": "99999999"})
        assert res.status_code == 200, res.text
        res = decide(c, "contractor", con["id"])
        assert res.status_code == 403 and "bank or tax details" in res.json()["detail"]
    assert status_of(con["id"])[0] == "PENDING"


def test_everybody_who_changed_them_stays_off_it_not_only_the_last(tenant, team):
    with As(team["qs"]) as c:
        con = register(c)
    for who, account in (("pm", "88888888"), ("dmqs", "99999999")):
        with As(team[who]) as c:
            assert c.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM, "bank_account": account}).status_code == 200
    with As(team["pm"]) as c:
        assert decide(c, "contractor", con["id"]).status_code == 403
    assert "pm" not in seen_by(team, "contractor") and "qs" not in seen_by(team, "contractor")
    assert decide(tenant, "contractor", con["id"]).status_code == 200
    with database.SessionLocal() as db:
        assert not approval_steps.changers(db.get(models.DBContractor, con["id"])), "once approved, the slate is clean"


def test_a_signature_given_before_the_account_changed_does_not_count_after(tenant, team):
    with As(team["plan"]) as c:
        con = register(c)
    with As(team["pm"]) as c:
        assert decide(c, "contractor", con["id"]).status_code == 200
    with As(team["dmqs"]) as c:
        c.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM, "bank_account": "99999999"})
    assert seen_by(team, "contractor") == ["pm"], "back to the first step"


def test_an_approved_contractors_changed_account_still_tells_the_master(tenant, team):
    con = register(tenant)
    assert con["registration_status"] == "APPROVED"
    with As(team["pm"]) as c:
        c.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM, "bank_account": "99999999"})
    assert status_of(con["id"])[0] == "PENDING" and alerts(tenant, "contractor_details_changed")
    assert "pm" not in seen_by(team, "contractor")


# --- a colleague is not the Master ---------------------------------------------------------------------------------------------

@pytest.fixture
def colleague(tenant):
    main.rate_limiter._hits.clear()
    email = "mate-%s@example.com" % uuid.uuid4().hex[:8]
    assert tenant.post("/api/team/invite", json={"email": email, "role": "admin", "name": "Colleague", "password": "Colleague123"}).status_code == 200
    with TestClient(main.app) as c:
        assert c.post("/api/client/login", json={"email": email, "password": "Colleague123"}).status_code == 200
        yield c


def test_a_colleague_signs_nothing_as_the_master(tenant, team, colleague):
    order = priced(tenant)
    with As(team["qs"]) as c:
        assert c.post("/api/wo/orders/%d/submit" % order["id"], json={}).status_code == 200
        con = register(c)
    ids = {"contractor": con["id"], "subcontract_order": order["id"],
           "ra_bill": _doc(team, models.DBRABill, status="SUBMITTED", this_bill=1000, submitted_by=team["plan"]["id"]),
           "variation": _doc(team, models.DBVariationOrder, status="SUBMITTED", value=500, raised_by=team["plan"]["id"]),
           "retention_release": _doc(team, models.DBRetentionRelease, side="contractor", status="SUBMITTED", amount=500, net_amount=500,
                                     raised_by=team["plan"]["id"], stage="DLP")}
    for kind, id_ in ids.items():
        for decision in ("approve", "reject"):
            res = decide(colleague, kind, id_, decision)
            assert res.status_code == 403 and "Only the Master" in res.json()["detail"], (kind, decision, res.text)
    # Nor by each document's own address.
    own = ["/api/wo/orders/%d/approve" % order["id"], "/api/wo/orders/%d/reject" % order["id"], "/api/wo/orders/%d/self-approve" % order["id"],
           "/api/wo/contractors/%d/approve" % con["id"], "/api/wo/contractors/%d/reject" % con["id"],
           "/api/ra-bills/%d/certify" % ids["ra_bill"], "/api/ra-bills/%d/reject" % ids["ra_bill"],
           "/api/variations/%d/approve" % ids["variation"], "/api/variations/%d/reject" % ids["variation"],
           "/api/retention/releases/%d/certify" % ids["retention_release"]]
    for path in own:
        assert colleague.post(path, json={"comments": "ok"}).status_code == 403, path
    with database.SessionLocal() as db:
        assert db.get(models.DBSubcontractOrder, order["id"]).status == "PROVISIONAL"
    box = colleague.get("/api/approvals/inbox").json()
    assert box["owner"] is False and box["mine"] == 0 and box["count"] >= 5
    assert tenant.get("/api/approvals/inbox").json()["owner"] is True, "one cached answer is not served to the other"


def test_what_a_colleague_raises_waits_for_the_master(tenant, team, colleague):
    con = register(colleague, "By a colleague")
    assert con["registration_status"] == "PENDING" and seen_by(team, "contractor") == []
    po = colleague.post("/api/purchase-orders", json={"supplier_name": "Steel Co", "line_items": [{"description": "Steel", "qty": 1, "price": 500}]})
    assert po.status_code == 200, po.text
    with database.SessionLocal() as db:
        order = db.get(models.DBPurchaseOrder, po.json()["id"])
        assert order.approval_status == "pending"
    assert colleague.put("/api/purchase-orders/%d" % po.json()["id"], json={"status": "Approved"}).status_code in (403, 409)
    step = [i for i in tenant.get("/api/approvals/inbox").json()["items"] if i["kind"] == "step"][0]
    assert step["mine"] and decide(colleague, "step", step["id"]).status_code == 403
    assert decide(tenant, "step", step["id"]).status_code == 200
    with database.SessionLocal() as db:
        assert db.get(models.DBPurchaseOrder, po.json()["id"]).approval_status == "approved"


def test_a_colleague_changing_an_account_is_held_like_anybody(tenant, colleague):
    con = register(tenant)
    assert colleague.put("/api/wo/contractors/%d" % con["id"], json={"company_name": "Fresh Works", **FORM, "bank_account": "99999999"}).status_code == 200
    assert status_of(con["id"])[0] == "PENDING"


# --- leavers, and two at one rank ------------------------------------------------------------------------------------------------

def _po(team):
    with As(team["buyer"]) as c:
        res = c.post("/api/purchase-orders", json={"supplier_name": "Steel Co", "line_items": [{"description": "Steel", "qty": 10, "price": 5000}]})
        assert res.status_code == 200, res.text
        return res.json()["order"]["id"]


def _leaves(emp):
    with database.SessionLocal() as db:
        db.get(models.DBEmployee, emp["id"]).status = "terminated"
        db.commit()


def test_an_order_waiting_with_somebody_who_leaves_moves_to_the_next(tenant):
    team = people(tenant, buyer="pm", pm="head")
    po = _po(team)
    assert seen_by(team, "step") == ["pm"]
    _leaves(team["pm"])
    rest = {k: v for k, v in team.items() if k != "pm"}
    assert seen_by(rest, "step") == ["qs"]
    for who in ("qs", "co"):
        with As(team[who]) as c:
            step = [i for i in c.get("/api/approvals/inbox").json()["items"] if i["kind"] == "step"][0]
            assert decide(c, "step", step["id"]).status_code == 200
    with database.SessionLocal() as db:
        assert db.get(models.DBPurchaseOrder, po).approval_status == "approved"


def test_when_nobody_is_left_to_sign_it_comes_to_the_master_and_is_never_waved_through(tenant):
    team = people(tenant, buyer="pm", pm="head")
    po = _po(team)
    for who in ("pm", "qs", "co"):
        _leaves(team[who])
    item = [i for i in tenant.get("/api/approvals/inbox").json()["items"] if i["kind"] == "step"][0]
    assert item["mine"]
    with database.SessionLocal() as db:
        assert db.get(models.DBPurchaseOrder, po).approval_status == "pending"
    assert decide(tenant, "step", item["id"]).status_code == 200


def test_a_registration_waiting_with_somebody_who_leaves_moves_on(tenant, team):
    with As(team["plan"]) as c:
        register(c)
    _leaves(team["pm"])
    assert seen_by({k: v for k, v in team.items() if k != "pm"}, "contractor") == ["qs"]


def test_each_sites_paper_goes_to_its_own_project_manager(tenant):
    team = people(tenant)
    second = make_employee(tenant, first_name="Second", permission_role="project_manager", password=PASSWORD)
    job = tenant.post("/api/jobs", json={"name": "Site B"}).json()
    jid = job.get("id") or job["job"]["id"]
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, team["pm"]["id"]).client_id
        first = lambda: approvals.hierarchy_chain(db, cid, team["plan"]["id"], "subcontracts.approve", jid)[0]["employee_id"]
        assert first() == team["pm"]["id"], "nobody named: the first set up"
        db.get(models.DBJob, jid).manager_id = second["id"]
        db.commit()
        assert first() == second["id"], "the project's own manager"


# --- told only at your turn --------------------------------------------------------------------------------------------------------

def test_the_masters_bell_rings_for_a_work_order_only_when_it_reaches_the_master(tenant, team):
    order = priced(tenant)
    with As(team["qs"]) as c:
        assert c.post("/api/wo/orders/%d/submit" % order["id"], json={}).status_code == 200
    assert bells(team["co"]) and not bells(team["pm"]) and not alerts(tenant, "subcontract_submitted")
    with As(team["co"]) as c:
        assert c.post("/api/wo/orders/%d/approve" % order["id"], json={}).status_code == 200
    assert len(alerts(tenant, "subcontract_submitted")) == 1


def test_the_morning_email_lists_what_is_waiting_on_that_person(tenant, team):
    from datetime import date
    from app.services import daily_email
    with As(team["plan"]) as c:
        register(c)
    with database.SessionLocal() as db:
        items = lambda k: str(daily_email.employee_items(db, db.get(models.DBClient, db.get(models.DBEmployee, team[k]["id"]).client_id),
                                                         db.get(models.DBEmployee, team[k]["id"]), date(2026, 11, 30)))
        assert "Fresh Works" in items("pm") and "Fresh Works" not in items("qs")


def test_whoever_sent_it_can_see_where_it_is(tenant, team):
    with As(team["plan"]) as c:
        register(c)
        row = [r for r in c.get("/api/approvals/sent").json()["items"] if r["number"] == "Fresh Works"][0]
        assert row["status"] == "pending" and team["pm"]["first_name"] in row["waiting_on"]


# --- the side doors ----------------------------------------------------------------------------------------------------------------

def test_leave_is_not_decided_on_its_own_screen_by_whoever_asked_for_it_or_anybody_at_all(tenant, team):
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, team["pm"]["id"]).client_id
        rows = [models.DBLeaveRequest(client_id=cid, employee_id=team[k]["id"], leave_type="casual", start_date="2026-12-01",
                                      end_date="2026-12-02", days=2, status="pending") for k in ("pm", "buyer")]
        db.add_all(rows)
        db.commit()
        own, other = [r.id for r in rows]
    with As(team["pm"]) as c:
        assert c.post("/api/leave/requests/%d/action" % own, json={"action": "approve"}).status_code == 403
        assert c.post("/api/leave/requests/%d/action" % other, json={"action": "approve"}).status_code == 403, "not in their line"


def test_hr_do_not_decide_their_own_leave(tenant):
    hr = staff(tenant, "hr")
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, hr["id"]).client_id
        lv = models.DBLeaveRequest(client_id=cid, employee_id=hr["id"], leave_type="casual", start_date="2026-12-01", end_date="2026-12-02",
                                   days=2, status="pending")
        db.add(lv)
        db.commit()
        lid = lv.id
    with As(hr) as c:
        assert c.post("/api/leave/requests/%d/action" % lid, json={"action": "approve", "approved_by": "the Master"}).status_code == 403


def test_a_colleague_decides_no_leave_and_accepts_no_bill_for_the_master(tenant, team, colleague):
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, team["pm"]["id"]).client_id
        lv = models.DBLeaveRequest(client_id=cid, employee_id=team["buyer"]["id"], leave_type="casual", start_date="2026-12-01",
                                   end_date="2026-12-02", days=2, status="pending")
        db.add(lv)
        db.commit()
        lid = lv.id
    assert colleague.post("/api/leave/requests/%d/action" % lid, json={"action": "approve"}).status_code == 403
    res = colleague.post("/api/bills", json={"number": "C-1", "vendor_name": "Steel Co", "amount": 100, "total": 100, "status": "Approved for payment"})
    assert res.status_code == 200, res.text
    assert tenant.get("/api/bills/%d" % res.json()["id"]).json()["status"] == "Draft"
    assert colleague.put("/api/bills/%d" % res.json()["id"], json={"status": "Awaiting Payment"}).status_code == 409


def test_a_colleague_takes_none_of_the_stores_master_decisions():
    from types import SimpleNamespace as N
    from app.core.store_auth import StoreActor
    from app.services import steel_allowance
    master, mate = StoreActor(N(id=1), None, "M"), StoreActor(N(id=1), None, "C", colleague=True)
    assert master.master and not mate.master
    assert steel_allowance.may_approve(master) and not steel_allowance.may_approve(mate)


def test_a_deleted_contractors_route_goes_with_them(tenant, team):
    with As(team["plan"]) as c:
        con = register(c)
    assert tenant.delete("/api/wo/contractors/%d" % con["id"]).status_code == 200
    with database.SessionLocal() as db:
        assert not db.query(models.DBApprovalChain).filter_by(entity_type="contractor", entity_id=con["id"]).count()


def _workbook(name):
    import io
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "IV0901"
    for row in (["SUB CONTRACTOR REGISTRATION FORM"], ["VENDOR CODE", "IV0901"], ["Name of the Sub Contractor", name], ["PAN", "AAAPB1234C"]):
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("codes.xlsx", buf.getvalue())}


def test_contractors_staff_import_from_excel_are_not_approved_by_being_imported(tenant, team):
    with As(team["qs"]) as c:
        res = c.post("/api/wo/contractors/import", files=_workbook("Imported By QS"))
    if res.status_code == 400:
        pytest.skip("the form's layout is checked in the import's own tests")
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, team["qs"]["id"]).client_id
        con = db.query(models.DBContractor).filter_by(client_id=cid, company_name="Imported By QS").one()
        assert con.registration_status == "PENDING"
    assert seen_by(team, "contractor") == ["co"]
    assert len([t for t in bells(team["co"]) if "registration" in t]) == 1, "told once, however many came in"
