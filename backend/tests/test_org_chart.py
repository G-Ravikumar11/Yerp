"""The organization chart says what the system does: its tree is the Employees records, its routes are the ones a paper
really takes when it is sent, and what it says waits on somebody is what they find in their own Approvals."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

import main
from app import db as database, models
from app.constants.approvals import RAISE_RIGHT
from app.services import approval_steps
from conftest import make_employee
from test_approval_steps import As, _doc, decide, people as team_of, register
from test_departments_and_approvals import PASSWORD, person
from test_people_query_counts import statements
from test_subcontract_orders import priced
from test_subcontractor_bills import live_order, measure, raise_bill


def chart(c):
    res = c.get("/api/org-chart")
    assert res.status_code == 200, res.text
    body = res.json()
    return body, {p["id"]: p for p in body["people"]}


def gap(body, key):
    return next((g for g in body["gaps"] if g["key"] == key), None)


def kind_of(c, kind, job_id=None):
    res = c.get("/api/org-chart/approvals", params={"job_id": job_id} if job_id else {})
    assert res.status_code == 200, res.text
    return next(k for k in res.json()["kinds"] if k["kind"] == kind)


def shown_route(c, kind, sender, job_id=None):
    """Who the chart says signs what this person sends: ids in order, None for the Master."""
    route = next(r for r in kind_of(c, kind, job_id)["routes"] if sender in r["raised_by"])
    return [None if s["master"] else s["people"][0] for s in route["steps"]]


def real_route(kind, id_):
    with database.SessionLocal() as db:
        return [r.approver_id for r in db.query(models.DBApprovalChain).filter_by(entity_type=kind, entity_id=id_).order_by(models.DBApprovalChain.step, models.DBApprovalChain.id).all()]


def write(emp_id, **fields):
    with database.SessionLocal() as db:
        for k, v in fields.items():
            setattr(db.get(models.DBEmployee, emp_id), k, v)
        db.commit()


@pytest.fixture
def team(tenant):
    return team_of(tenant, qs="pm", plan="pm", pm="head", buyer="pm")


# --- the tree -----------------------------------------------------------------------------------------------------------------

def test_a_change_of_manager_moves_them_on_the_chart_and_a_loop_is_refused(tenant):
    a, b, c = (make_employee(tenant) for _ in range(3))
    assert tenant.put("/api/employees/%d" % b["id"], json={"reports_to": a["id"]}).status_code == 200
    assert tenant.put("/api/employees/%d" % c["id"], json={"reports_to": b["id"]}).status_code == 200
    _, people = chart(tenant)
    assert people[c["id"]]["parent"] == b["id"] and people[b["id"]]["parent"] == a["id"]
    res = tenant.put("/api/employees/%d" % a["id"], json={"reports_to": c["id"]})
    assert res.status_code == 400
    assert chart(tenant)[1][a["id"]]["parent"] is None


def test_a_loop_already_in_the_records_is_cut_and_pointed_out(tenant):
    a, b = make_employee(tenant), make_employee(tenant)
    write(a["id"], reports_to=b["id"])
    write(b["id"], reports_to=a["id"])
    body, people = chart(tenant)
    assert set(people) == {a["id"], b["id"]}, "both are drawn, once"
    assert sorted(str(people[i]["parent"]) for i in people) == sorted([str(None), str(min(a["id"], b["id"]))])
    assert gap(body, "loop")["people"] == [min(a["id"], b["id"])]


def test_somebody_whose_manager_left_goes_to_the_top_and_is_flagged(tenant):
    boss, hand = make_employee(tenant), make_employee(tenant)
    write(hand["id"], reports_to=boss["id"])
    write(boss["id"], status="terminated")
    body, people = chart(tenant)
    assert boss["id"] not in people and people[hand["id"]]["parent"] is None
    assert gap(body, "manager_left")["people"] == [hand["id"]] and gap(body, "no_manager") is None


def test_an_empty_post_shows_with_the_people_who_would_answer_to_it(tenant):
    hand = make_employee(tenant, role="site_engineer")
    write(hand["id"], reports_to=None)
    body, people = chart(tenant)
    boss = people[hand["id"]]["vacant_boss"]
    post = next(v for v in body["vacant"] if v["code"] == boss)
    assert post["people"] == [hand["id"]] and post["label"]
    assert boss in [d["code"] for d in body["designations"]], "and it can be filled from here"
    filled = make_employee(tenant, role=boss)
    body, people = chart(tenant)
    assert boss not in [v["code"] for v in body["vacant"]]
    assert people[hand["id"]]["suggested"] == filled["id"] and people[hand["id"]]["vacant_boss"] == ""


def test_the_masters_own_staff_record_is_the_top_not_a_person(tenant):
    own, hand = make_employee(tenant), make_employee(tenant)
    write(own["id"], is_master=True)
    write(hand["id"], reports_to=own["id"])
    body, people = chart(tenant)
    assert body["master"]["own_ids"] == [own["id"]] and own["id"] not in people
    assert people[hand["id"]]["parent"] is None
    assert gap(body, "manager_left") is None and gap(body, "no_manager") is None, "reporting to the Master is a manager"


def test_no_site_means_every_site(tenant):
    site = tenant.post("/api/jobs", json={"name": "Tower"}).json()["id"]
    free, put = make_employee(tenant), make_employee(tenant)
    assert tenant.put("/api/employees/%d" % put["id"], json={"site_ids": [site]}).status_code == 200
    body, people = chart(tenant)
    assert people[free["id"]]["works_on"] is None and people[free["id"]]["site_ids"] == []
    assert people[put["id"]]["works_on"] == [site] and gap(body, "site_empty") is None
    assert gap(body, "site_manager")["sites"] == [site]


# --- the project's manager ----------------------------------------------------------------------------------------------------

def test_the_projects_manager_is_set_from_the_chart_and_survives_saving_the_project(tenant):
    job = tenant.post("/api/jobs", json={"name": "Tower"}).json()
    boss, gone = make_employee(tenant), make_employee(tenant)
    write(gone["id"], status="terminated")
    url = "/api/jobs/%d/manager" % job["id"]
    assert tenant.put(url, json={"manager_id": gone["id"]}).status_code == 400
    assert tenant.put(url, json={"manager_id": 999999}).status_code == 404
    res = tenant.put(url, json={"manager_id": boss["id"]})
    assert res.status_code == 200 and res.json()["manager_id"] == boss["id"], res.text
    assert tenant.put("/api/jobs/%d" % job["id"], json={"name": "Tower B"}).status_code == 200
    site = next(s for s in chart(tenant)[0]["sites"] if s["id"] == job["id"])
    assert site["name"] == "Tower B" and site["manager_id"] == boss["id"]
    with database.SessionLocal() as db:
        assert db.query(models.DBAuditLog).filter_by(action="job_manager_changed", entity_id=job["id"]).count() == 1
    assert tenant.put(url, json={"manager_id": None}).json()["manager_id"] is None


def test_the_projects_manager_is_not_changed_without_the_right_nor_in_another_company(tenant, second_tenant):
    job = tenant.post("/api/jobs", json={"name": "Tower"}).json()
    plain, theirs = person(tenant, "staff"), make_employee(second_tenant)
    with As(plain) as c:
        assert c.put("/api/jobs/%d/manager" % job["id"], json={"manager_id": plain["id"]}).status_code == 403
    assert second_tenant.put("/api/jobs/%d/manager" % job["id"], json={"manager_id": theirs["id"]}).status_code == 404
    assert tenant.put("/api/jobs/%d/manager" % job["id"], json={"manager_id": theirs["id"]}).status_code == 404


# --- the routes shown are the routes taken ------------------------------------------------------------------------------------

def _contractor(tenant, team):
    with As(team["qs"]) as c:
        return "qs", register(c)["id"], None


def _purchase(tenant, team):
    with As(team["buyer"]) as c:
        res = c.post("/api/purchase-orders", json={"supplier_name": "Steel Co", "line_items": [{"description": "Steel", "qty": 1, "price": 500}]})
        assert res.status_code == 200, res.text
        return "buyer", res.json()["order"]["id"], None


def _site_cost(tenant, team):
    with As(team["buyer"]) as c:
        res = c.post("/api/employee/bills", json={"vendor_name": "Steel Co", "amount": 500})
        assert res.status_code == 200, res.text
    with database.SessionLocal() as db:
        return "buyer", db.query(models.DBBill.id).order_by(models.DBBill.id.desc()).first()[0], None


def _work_order(tenant, team):
    order = priced(tenant)
    with As(team["qs"]) as c:
        res = c.post("/api/wo/orders/%d/submit" % order["id"], json={})
        assert res.status_code == 200, res.text
    return "qs", order["id"], order["job_id"]


def _sub_bill(tenant, team):
    order = live_order(tenant, pay_advance=False)
    measure(tenant, order["id"], tenant.get("/api/sub-mb/%d" % order["id"]).json()["lines"][0]["item_id"], 1)
    bill = raise_bill(tenant, order["id"]).json()["bill"]
    with database.SessionLocal() as db:
        db.get(models.DBSubcontractOrder, order["id"]).submitted_by = team["plan"]["id"]      # theirs to bill
        db.commit()
    with As(team["plan"]) as c:
        res = c.post("/api/sub-bills/%d/submit" % bill["id"], json={})
        assert res.status_code == 200, res.text
    return "plan", bill["id"], order["job_id"]


def _stepped(model, **over):
    def send(tenant, team):
        id_ = _doc(team, model, **over, **({"submitted_by": team["plan"]["id"]} if model is models.DBRABill else {"raised_by": team["plan"]["id"]}))
        with database.SessionLocal() as db:
            kind, doc = next(k for k, v in approval_steps.KINDS.items() if v.model is model), db.get(model, id_)
            approval_steps.ensure(db, kind, doc)
            db.commit()
            return "plan", id_, doc.job_id
    return send


def _budget(tenant, team):
    from test_boq import make_boq, saved
    person(tenant, "ho_coordinator"), person(tenant, "md")
    jid, boq = make_boq(tenant)
    saved(tenant, boq)
    key = tenant.get("/api/jobs/%d/budget" % jid).json()["rows"][0]["key"]
    with As(team["qs"]) as c:
        assert c.put("/api/jobs/%d/budget/lines/%s" % (jid, key), json={"items": [{"kind": "LABOUR", "description": "Gang", "coefficient": 1, "rate": 9}]}).status_code == 200
        res = c.post("/api/jobs/%d/budget/send" % jid, json={})
        assert res.status_code == 200, res.text
    return "qs", res.json()["approval"]["id"], jid


SENT = {"contractor": _contractor, "purchase_order": _purchase, "bill": _site_cost, "subcontract_order": _work_order, "sub_bill": _sub_bill,
        "ra_bill": _stepped(models.DBRABill, status="SUBMITTED", this_bill=1000),
        "variation": _stepped(models.DBVariationOrder, status="SUBMITTED", value=500),
        "retention_release": _stepped(models.DBRetentionRelease, side="contractor", status="SUBMITTED", amount=500, net_amount=500, stage="DLP"),
        "project_budget": _budget}


@pytest.mark.parametrize("kind", SENT)
def test_the_route_shown_is_the_route_a_paper_takes(tenant, team, kind):
    who, id_, job_id = SENT[kind](tenant, team)
    took = real_route(kind, id_)
    assert took and shown_route(tenant, kind, team[who]["id"], job_id) == took


def test_changing_a_manager_changes_the_route_shown_and_ho_qs_keeps_its_own(tenant, team):
    other = person(tenant, "project_manager")
    before = shown_route(tenant, "ra_bill", team["plan"]["id"])
    assert before[0] == team["pm"]["id"]
    assert tenant.put("/api/employees/%d" % team["plan"]["id"], json={"reports_to": other["id"]}).status_code == 200
    after = shown_route(tenant, "ra_bill", team["plan"]["id"])
    assert after[0] == other["id"] and after[1:] == before[1:]
    shown = shown_route(tenant, "contractor", team["qs"]["id"])
    assert team["pm"]["id"] not in shown, "HO QS reports to the project manager, who still signs nothing of theirs"
    assert real_route("contractor", _contractor(tenant, team)[1]) == shown


def test_a_site_has_its_own_approver(tenant, team):
    here, there = (tenant.post("/api/jobs", json={"name": n}).json()["id"] for n in ("Tower", "Bridge"))
    other = person(tenant, "project_manager")
    for who in (team["plan"], team["pm"], other):
        write(who["id"], reports_to=None)
    for job, boss in ((here, team["pm"]), (there, other)):
        assert tenant.put("/api/jobs/%d/manager" % job, json={"manager_id": boss["id"]}).status_code == 200
    first = lambda job: shown_route(tenant, "ra_bill", team["plan"]["id"], job)[0]
    assert first(here) == team["pm"]["id"] and first(there) == other["id"]
    assert tenant.get("/api/org-chart/approvals?job_id=999999").status_code == 404


def test_the_rules_in_settings_are_the_rules_on_the_chart(tenant, team):
    assert shown_route(tenant, "subcontract_order", team["qs"]["id"])[-1] is None
    assert tenant.put("/api/approval-rules", json={"owner_signs_work_orders": False, "auto_below": 7000}).status_code == 200
    assert shown_route(tenant, "subcontract_order", team["qs"]["id"])[-1] is not None
    assert any("7,000" in n for n in kind_of(tenant, "purchase_order")["notes"])


def test_who_may_approve_follows_the_right(tenant, team):
    right = kind_of(tenant, "subcontract_order")["right"]
    assert team["acc"]["id"] not in kind_of(tenant, "subcontract_order")["holders"]
    held = tenant.get("/api/employees/%d" % team["acc"]["id"]).json()["permissions"]
    res = tenant.put("/api/employees/%d/permissions" % team["acc"]["id"], json={"permission_role": "accounts", "permissions": held + [right]})
    assert res.status_code == 200, res.text
    assert team["acc"]["id"] in kind_of(tenant, "subcontract_order")["holders"]


# Where each kind is sent from, on a paper that does not exist: refused for the right first, not found after.
SENDS = {"bill": "/api/employee/bills/999999/submit", "purchase_order": "/api/employee/purchase-orders/999999/submit",
         "work_order": "/api/erp/work-orders/999999/submit", "subcontract_order": "/api/wo/orders/999999/submit",
         "ra_bill": "/api/ra-bills/999999/submit", "sub_bill": "/api/sub-bills/999999/submit",
         "boq_variation": "/api/boq-variations/999999/submit", "variation": "/api/variations/999999/submit",
         "contractor": "/api/wo/contractors", "retention_release": "/api/retention/releases",
         "project_budget": "/api/jobs/999999/budget/send"}


@pytest.mark.parametrize("kind", RAISE_RIGHT)
def test_those_shown_sending_a_paper_are_those_the_system_lets_send_it(tenant, kind):
    emp = person(tenant, "staff")
    url = {"purchase.manage": "/api/rfqs/999999/award"}              # a buyer's order also comes from awarding an enquiry
    kept = {"vendors.create": "ho_qs"}                              # not a right anybody can be given: it comes with the access
    body = {"side": "contractor", "company_name": "", "supplier_name": "", "order_id": 0, "amount": 0, "picks": [], "awards": []}

    def give(rights):
        role = next((kept[r] for r in rights if r in kept), "staff")
        assert tenant.put("/api/employees/%d/permissions" % emp["id"], json={"permission_role": role, "permissions": rights}).status_code == 200
        with As(emp) as c:
            return {c.post(u, json=body).status_code for u in {SENDS[kind], *([url[r] for r in rights if r in url])}}
    assert give(["self.service"]) == {403}
    for right in RAISE_RIGHT[kind]:
        got = give(["self.service", right])
        assert got - {403} and (right in url or 403 not in got), (right, got)


# --- what waits on each person -----------------------------------------------------------------------------------------------

def test_the_counts_are_what_each_finds_in_their_own_approvals(tenant, team):
    write(team["buyer"]["id"], reports_to=team["pm"]["id"])
    for kind in ("contractor", "purchase_order", "variation", "retention_release"):
        SENT[kind](tenant, team)
    with As(team["buyer"]) as c:
        assert c.post("/api/employee/leave", json={"leave_type": "annual", "start_date": "2027-01-05", "end_date": "2027-01-06", "reason": "Family"}).status_code == 200
    waiting = tenant.get("/api/org-chart/waiting").json()
    counts = waiting["counts"]
    assert set(waiting["oldest"]) == set(counts) and waiting["oldest"][str(team["pm"]["id"])] <= date.today().isoformat()
    assert counts.get(str(team["pm"]["id"]), 0) >= 4
    for key, emp in team.items():
        with As(emp) as c:
            theirs = [i for i in c.get("/api/approvals/inbox").json()["items"] if i["mine"]]
        assert counts.get(str(emp["id"]), 0) == len(theirs), key
        items = tenant.get("/api/org-chart/waiting?employee_id=%d" % emp["id"]).json()["items"]
        assert sorted(i["key"] for i in items) == sorted(i["key"] for i in theirs), key
    mine = [i for i in tenant.get("/api/approvals/inbox").json()["items"] if i["mine"]]
    assert counts.get("0", 0) == len(mine)
    assert len(tenant.get("/api/org-chart/waiting?employee_id=0").json()["items"]) == len(mine)


# --- who may look -------------------------------------------------------------------------------------------------------------

def test_who_may_open_the_chart(tenant, second_tenant):
    hr, md, plain = person(tenant, "hr"), person(tenant, "md"), person(tenant, "staff")
    paths = ["/api/org-chart", "/api/org-chart/approvals", "/api/org-chart/waiting"]
    files = ["/api/org-chart.xlsx", "/api/org-chart/changes"]
    with As(hr) as c:
        assert [c.get(p).status_code for p in paths] == [200, 200, 403], "amounts and parties are not HR's"
    with As(md) as c:
        assert [c.get(p).status_code for p in paths] == [200, 200, 200]
        assert c.put("/api/employees/%d" % plain["id"], json={"reports_to": hr["id"]}).status_code == 403, "the MD looks, and changes nothing"
    with As(plain) as c:
        assert [c.get(p).status_code for p in paths] == [403, 403, 403]
        assert [c.get(p).status_code for p in files] == [403, 403]
    theirs = make_employee(second_tenant)
    assert theirs["id"] not in chart(tenant)[1]
    assert tenant.get("/api/org-chart/waiting?employee_id=%d" % theirs["id"]).status_code == 404
    with TestClient(main.app) as c:
        assert [c.get(p).status_code for p in paths] == [401, 401, 401]


# --- today, the record of changes, and the file ---------------------------------------------------------------------------------

def test_it_says_who_is_in_and_who_is_on_leave(tenant):
    came, away, unknown = (make_employee(tenant) for _ in range(3))
    day = date.today().isoformat()
    with database.SessionLocal() as db:
        cid = db.get(models.DBEmployee, came["id"]).client_id
        db.add(models.DBAttendance(client_id=cid, employee_id=came["id"], date=day, clock_in="08:00:00", status="present"))
        db.add(models.DBLeaveRequest(client_id=cid, employee_id=away["id"], start_date=day, end_date=day, days=1, status="approved"))
        db.add(models.DBLeaveRequest(client_id=cid, employee_id=unknown["id"], start_date=day, end_date=day, days=1, status="pending"))
        db.commit()
    _, people = chart(tenant)
    assert [people[e["id"]]["today"] for e in (came, away, unknown)] == ["in", "leave", ""]


def test_a_move_is_kept_with_the_names_before_and_after(tenant, second_tenant):
    a, b, c = (make_employee(tenant) for _ in range(3))
    for boss in (a, b):
        assert tenant.put("/api/employees/%d" % c["id"], json={"reports_to": boss["id"]}).status_code == 200
    assert tenant.put("/api/employees/%d" % c["id"], json={"role": "site_engineer", "reports_to": b["id"]}).status_code == 200
    assert tenant.put("/api/employees/%d" % c["id"], json={"phone": "9000000001"}).status_code == 200
    rows = [r for r in tenant.get("/api/org-chart/changes").json()["changes"] if r["person"] == c["id"] and not r["what"]]
    name = lambda e: "%s %s" % (e["first_name"], e["last_name"])
    assert [r["detail"] for r in rows] == ["Designation Site Engineer, was none", "Reports to %s, was %s" % (name(b), name(a)),
                                           "Reports to %s, was nobody" % name(a)]
    dept = tenant.post("/api/departments", json={"name": "Site works", "description": "", "color": "#fff", "icon": "x"}).json()["id"]
    assert tenant.put("/api/employees/%d" % c["id"], json={"department_id": dept}).status_code == 200
    moved = [r["detail"] for r in tenant.get("/api/org-chart/changes").json()["changes"] if r["what"] == "Department"]
    assert moved == ["Site works"]
    assert rows[0]["by"] == "Master" and second_tenant.get("/api/org-chart/changes").json()["changes"] == []


def test_the_file_lists_everybody_under_their_manager(tenant):
    from io import BytesIO
    from openpyxl import load_workbook
    boss = make_employee(tenant)
    hand, other = make_employee(tenant, reports_to=boss["id"]), make_employee(tenant)
    res = tenant.get("/api/org-chart.xlsx")
    assert res.status_code == 200
    rows = [[str(v or "").strip() for v in r] for r in load_workbook(BytesIO(res.content)).active.iter_rows(values_only=True)]
    name = lambda e: "%s %s" % (e["first_name"], e["last_name"])
    at = {n: next(i for i, r in enumerate(rows) if n in r[:4]) for n in map(name, (boss, hand, other))}
    assert at[name(hand)] == at[name(boss)] + 1 and name(boss) in rows[at[name(hand)]]


@pytest.mark.parametrize("path", ["/api/org-chart", "/api/org-chart/approvals"])
def test_it_asks_the_database_no_more_for_a_bigger_company(tenant, path):
    def hire(n):
        for i in range(n):
            make_employee(tenant, permission_role=("project_manager", "ho_qs", "staff")[i % 3], password=PASSWORD, role="site_engineer")
        tenant.post("/api/jobs", json={"name": "Site"})
    hire(3)
    few = len(statements(tenant, "get", path)[0])
    hire(9)
    many, _ = statements(tenant, "get", path)
    assert len(many) <= few + 2, "%d then %d:\n%s" % (few, len(many), "\n".join(s[:140] for s in many))
