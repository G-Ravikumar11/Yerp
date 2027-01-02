"""A project's whole budget goes up as one: HO QS saves it as they go and sends it, then the HO Coordinator, the Master and the
MD sign it in that order, and only in that order; any of them sends it back with a reason; it cannot be changed while it
waits; a change after approval opens it again; and no work order waits for it."""
import pytest

from app import db as database, models
from conftest import budget_all
from test_approval_steps import As, alerts, bells, colleague, decide  # noqa: F401
from test_boq import contractor_order, make_boq, saved
from test_budgeting import put_line
from test_subcontract_orders import staff

LABOUR = [{"kind": "LABOUR", "description": "Gang", "uom": "cum", "coefficient": 1, "rate": 200}]


@pytest.fixture
def team(tenant):
    return {"qs": staff(tenant, "ho_qs"), "co": staff(tenant, "ho_coordinator"), "md": staff(tenant, "md"), "pm": staff(tenant, "project_manager")}


@pytest.fixture
def site(tenant):
    """A project with a BOQ: its id and the keys of its lines."""
    jid, boq = make_boq(tenant)
    saved(tenant, boq)
    return jid, [r["key"] for r in tenant.get("/api/jobs/%d/budget" % jid).json()["rows"]]


def state(c, jid):
    res = c.get("/api/jobs/%d/budget" % jid)
    assert res.status_code == 200, res.text
    return res.json()["approval"]


def send(c, jid, note=""):
    return c.post("/api/jobs/%d/budget/send" % jid, json={"note": note})


def sent(team, site, lines=1):
    """HO QS budgets this many lines and sends it. The budget's id."""
    jid, keys = site
    with As(team["qs"]) as c:
        for k in keys[:lines]:
            assert put_line(c, jid, k, LABOUR).status_code == 200
        res = send(c, jid, "Rates as of December")
        assert res.status_code == 200, res.text
        return res.json()["approval"]["id"]


def in_box(c):
    return [i for i in c.get("/api/approvals/inbox").json()["items"] if i["kind"] == "project_budget"]


def signs(emp, id_, decision="approve", note="Checked"):
    with As(emp) as c:
        return decide(c, "project_budget", id_, decision, note)


def approved(tenant, team, site, lines=1):
    id_ = sent(team, site, lines)
    assert signs(team["co"], id_).status_code == 200
    assert decide(tenant, "project_budget", id_).status_code == 200
    assert signs(team["md"], id_).status_code == 200
    return id_


def test_saving_is_a_draft_and_asks_nobody(tenant, team, site):
    jid, keys = site
    with As(team["qs"]) as c:
        assert put_line(c, jid, keys[0], LABOUR).status_code == 200
        assert c.put("/api/jobs/%d/budget" % jid, json={"overhead_percent": 5, "contingency_percent": 2, "note": "Draft"}).status_code == 200
        view = c.get("/api/jobs/%d/budget" % jid).json()
    s = view["approval"]
    assert s["status"] == "DRAFT" and not s["locked"] and s["can_send"] and view["saved_by"] and view["saved_at"]
    assert [p["post"] for p in s["goes_to"]] == ["HO Coordinator", "Master", "MD"]
    assert not in_box(tenant)
    for who in ("co", "md"):
        with As(team[who]) as c:
            assert not in_box(c)


def test_it_is_signed_by_the_coordinator_then_the_master_then_the_md(tenant, team, site):
    jid, keys = site
    id_ = sent(team, site)
    with As(team["co"]) as c:
        [row] = in_box(c)
        assert row["mine"] and row["doc_id"] == jid and row["amount"] > 0 and "1 of %d BOQ lines budgeted" % len(keys) in row["what"]
        assert any("not budgeted yet" in w for w in row["warnings"])
        assert state(c, jid)["mine"]
    with As(team["md"]) as c:
        assert not in_box(c)                                               # not their turn yet
    [row] = in_box(tenant)
    assert not row["mine"] and row["in_turn"] and row["waiting_on"].startswith("Test")
    assert any("Project budget waiting for you" in t for t in bells(team["co"])) and not bells(team["md"])

    assert signs(team["co"], id_).status_code == 200
    s = state(tenant, jid)
    assert s["mine"] and "Master" in s["waiting_on"] and [r["status"] for r in s["route"]] == ["approved", "waiting", "pending"]
    assert alerts(tenant, "budget_submitted")
    assert decide(tenant, "project_budget", id_).status_code == 200
    [row] = in_box(tenant)
    assert not row["mine"]
    with As(team["md"]) as c:
        assert in_box(c)[0]["mine"]
    done = signs(team["md"], id_)
    assert done.status_code == 200 and done.json()["status"] == "approved"
    s = state(tenant, jid)
    assert s["status"] == "APPROVED" and s["approved_by"] and s["approved_at"] and s["approved_lines"] == 1 and not s["can_send"]
    assert [(r["post"], r["status"]) for r in s["route"]] == [("HO Coordinator", "approved"), ("Master", "approved"), ("MD", "approved")]
    assert all(r["decided_at"] for r in s["route"])
    assert any("is approved" in t for t in bells(team["qs"]))
    assert not in_box(tenant)


def test_nobody_signs_out_of_turn(tenant, team, site, colleague):
    id_ = sent(team, site)
    early = decide(tenant, "project_budget", id_)
    assert early.status_code == 409 and "comes to you after that" in early.json()["detail"]
    assert signs(team["md"], id_).status_code == 403
    assert signs(team["qs"], id_).status_code == 403                       # their own
    assert signs(team["pm"], id_).status_code == 403
    assert signs(team["pm"], id_, "reject").status_code == 403
    assert decide(colleague, "project_budget", id_).status_code == 403     # signed in as the company, not the Master
    assert signs(team["co"], id_).status_code == 200
    assert signs(team["co"], id_).status_code == 403                       # once only
    assert signs(team["md"], id_).status_code == 403
    assert decide(tenant, "project_budget", id_).status_code == 200
    assert decide(tenant, "project_budget", id_).status_code == 409        # the MD's step is the MD's
    assert state(tenant, site[0])["status"] == "SUBMITTED"
    assert signs(team["md"], id_).status_code == 200
    assert signs(team["md"], id_).status_code == 409                       # nothing waits any more


def test_the_masters_own_staff_sign_in_waits_its_turn_too(tenant, team, site):
    id_, me = sent(team, site), staff(tenant, "owner")
    with As(me) as c:
        assert not in_box(c)[0]["mine"] and not state(c, site[0])["mine"]
        assert decide(c, "project_budget", id_).status_code == 409
    assert signs(team["co"], id_).status_code == 200
    with As(me) as c:
        assert in_box(c)[0]["mine"] and state(c, site[0])["mine"]
        assert decide(c, "project_budget", id_).status_code == 200


def test_sent_back_with_a_reason_corrected_and_sent_again_from_the_start(tenant, team, site):
    jid, keys = site
    id_ = sent(team, site)
    assert signs(team["co"], id_).status_code == 200
    assert decide(tenant, "project_budget", id_, "reject", "").status_code == 400
    assert decide(tenant, "project_budget", id_, "reject", "Labour is too low").status_code == 200
    with As(team["qs"]) as c:
        s = state(c, jid)
        assert s["status"] == "SENT_BACK" and s["sent_back_reason"] == "Labour is too low" and "Master" in s["sent_back_by"] and s["can_send"]
        assert put_line(c, jid, keys[0], [{**LABOUR[0], "rate": 250}]).status_code == 200
        assert state(c, jid)["status"] == "SENT_BACK"                      # until it is sent again
        assert send(c, jid).status_code == 200
    assert any("sent back" in t for t in bells(team["qs"]))
    with As(team["co"]) as c:                                              # from the first step again
        [row] = in_box(c)
        assert any("Labour is too low" in w for w in row["warnings"])
        assert decide(c, "project_budget", id_, "reject", "Add the plant").status_code == 200
    s = state(tenant, jid)
    assert s["status"] == "SENT_BACK" and s["route"][0]["status"] == "rejected" and s["route"][0]["notes"] == "Add the plant"


def test_the_master_can_call_it_back_from_somebody_elses_step(tenant, team, site):
    id_ = sent(team, site)
    assert state(tenant, site[0])["can_send_back"]
    assert decide(tenant, "project_budget", id_, "reject", "Wait for the new BOQ").status_code == 200
    s = state(tenant, site[0])
    # The coordinator did not send it back, and is not shown as having done so.
    assert s["status"] == "SENT_BACK" and "Master" in s["sent_back_by"] and s["route"][0]["status"] == "cancelled"


def test_nothing_in_it_changes_while_it_waits(tenant, team, site):
    from test_budget_upload import as_file, download
    jid, keys = site
    sent(team, site)
    book = download(tenant, jid)[0]
    before = tenant.get("/api/jobs/%d/budget" % jid).json()["rows"]
    with As(team["qs"]) as c:
        for res in (put_line(c, jid, keys[1], LABOUR), put_line(c, jid, keys[0], []), send(c, jid),
                    c.put("/api/jobs/%d/budget" % jid, json={"overhead_percent": 9})):
            assert res.status_code == 409 and "with Test" in res.json()["detail"], res.text
    assert put_line(tenant, jid, keys[1], LABOUR).status_code == 409       # the Master neither
    assert tenant.post("/api/jobs/%d/budget/upload" % jid, files=as_file(book)).status_code == 409
    assert tenant.get("/api/jobs/%d/budget" % jid).json()["rows"] == before


def test_a_change_after_approval_opens_it_again(tenant, team, site):
    jid, keys = site
    approved(tenant, team, site)
    with As(team["qs"]) as c:
        assert send(c, jid).status_code == 409                             # approved, and nothing changed
        assert put_line(c, jid, keys[0], LABOUR).status_code == 200        # saved again as it was: still approved
        assert state(c, jid)["status"] == "APPROVED"
        assert put_line(c, jid, keys[1], LABOUR).status_code == 200
        s = state(c, jid)
        assert s["status"] == "DRAFT" and s["approved_at"] and s["approved_lines"] == 1 and s["changed_by"] and s["can_send"]
        assert send(c, jid).status_code == 200
    assert state(tenant, jid)["waiting_on"].startswith("Test")


def test_who_may_send_and_when(tenant, team, site, second_tenant):
    jid, keys = site
    empty = send(tenant, jid)
    assert empty.status_code == 409 and "No line is budgeted" in empty.json()["detail"]
    with As(team["pm"]) as c:                                              # sees budgets, does not set them
        assert send(c, jid).status_code == 403 and not state(c, jid)["can_send"]
    assert send(second_tenant, jid).status_code == 404
    bare = tenant.post("/api/jobs", json={"name": "No BOQ"}).json()["id"]
    assert send(tenant, bare).status_code == 409
    id_ = sent(team, site)
    assert decide(second_tenant, "project_budget", id_).status_code == 404


def test_the_masters_own_goes_to_the_md_and_an_mds_own_ends_with_the_master(tenant, team, site):
    jid, keys = site
    assert put_line(tenant, jid, keys[0], LABOUR).status_code == 200
    assert send(tenant, jid).status_code == 200
    s = state(tenant, jid)
    assert [r["post"] for r in s["route"]] == ["MD"] and not s["mine"]
    assert decide(tenant, "project_budget", s["id"], "reject", "Not yet").status_code == 200
    with As(team["md"]) as c:
        assert send(c, jid).status_code == 200
        assert [r["post"] for r in state(c, jid)["route"]] == ["HO Coordinator", "Master"]
    assert signs(team["co"], s["id"]).status_code == 200
    assert decide(tenant, "project_budget", s["id"]).json()["status"] == "approved"


def test_a_colleague_sends_it_up_the_whole_route(tenant, team, site, colleague):
    jid, keys = site
    assert put_line(tenant, jid, keys[0], LABOUR).status_code == 200
    assert send(colleague, jid).status_code == 200
    assert [r["post"] for r in state(tenant, jid)["route"]] == ["HO Coordinator", "Master", "MD"]


def test_a_post_nobody_holds_is_left_out(tenant, site):
    jid, keys = site
    qs = staff(tenant, "ho_qs")
    id_ = sent({"qs": qs}, site)
    s = state(tenant, jid)
    assert [r["post"] for r in s["route"]] == ["Master"] and s["mine"]
    assert decide(tenant, "project_budget", id_).json()["status"] == "approved"
    # The Master alone, with nobody to sign after them.
    assert put_line(tenant, jid, keys[1], LABOUR).status_code == 200
    assert send(tenant, jid).status_code == 200 and state(tenant, jid)["status"] == "APPROVED"


def leave(emp):
    with database.SessionLocal() as db:
        db.get(models.DBEmployee, emp["id"]).status = "resigned"
        db.commit()


def test_whoever_takes_the_post_signs_for_one_who_left(tenant, team, site):
    jid = site[0]
    id_ = sent(team, site)
    leave(team["co"])
    new = staff(tenant, "ho_coordinator")
    with As(new) as c:
        assert in_box(c)[0]["mine"] and state(c, jid)["mine"]
        assert decide(c, "project_budget", id_).status_code == 200
    leave(team["md"])
    # No MD left: the Master's is the last word.
    res = decide(tenant, "project_budget", id_)
    assert res.status_code == 200 and res.json()["status"] == "approved"


def test_the_md_leaving_after_the_master_signed_leaves_it_with_the_master(tenant, team, site):
    id_ = sent(team, site)
    assert signs(team["co"], id_).status_code == 200
    assert decide(tenant, "project_budget", id_).status_code == 200
    leave(team["md"])
    assert state(tenant, site[0])["mine"] and in_box(tenant)[0]["mine"]
    assert decide(tenant, "project_budget", id_).json()["status"] == "approved"


def test_a_work_order_does_not_wait_for_the_approval(tenant, team):
    """A budget in use on a live project, never sent for approval, works as it did; so does one that is waiting."""
    jid, boq = make_boq(tenant)
    lines = {l["group_code"]: l for l in saved(tenant, boq)["lines"] if l["kind"] == "item"}
    budget_all(tenant, jid)
    assert state(tenant, jid)["status"] == "DRAFT"
    first, _, _ = contractor_order(tenant, lines, [(lines["EXC"], 100, 150)])
    assert tenant.post("/api/wo/orders/%d/submit" % first["id"], json={}).status_code == 200
    with As(team["qs"]) as c:
        assert send(c, jid).status_code == 200
    second, _, _ = contractor_order(tenant, lines, [(lines["EXC"], 100, 150)])
    assert tenant.post("/api/wo/orders/%d/submit" % second["id"], json={}).status_code == 200


def test_the_sheet_says_where_it_stands_and_the_sent_list_shows_it(tenant, team, site):
    import io
    import openpyxl
    jid = site[0]
    words = lambda: openpyxl.load_workbook(io.BytesIO(tenant.get("/api/jobs/%d/budget.xlsx" % jid).content)).active
    text = lambda: " ".join(str(c) for r in words().iter_rows(max_row=6, values_only=True) for c in r if c)
    assert "Draft - not sent for approval" in text()
    sent(team, site)
    assert "Waiting for" in text()
    with As(team["qs"]) as c:
        assert [r["status"] for r in c.get("/api/approvals/sent").json()["items"] if r["kind_label"] == "Project budget"] == ["pending"]


def test_deleting_the_project_takes_its_route_with_it(tenant, team, site):
    id_ = sent(team, site)
    assert tenant.delete("/api/jobs/%d" % site[0]).status_code == 200
    with database.SessionLocal() as db:
        assert not db.query(models.DBApprovalChain).filter_by(entity_type="project_budget", entity_id=id_).count()


# --- the workflow the Master draws for it -----------------------------------------------------------------------------------

def draw(c, steps, **more):
    return c.put("/api/org-chart/flows", json={"kind": "project_budget", "steps": steps, **more})


def signers_of(c, jid):
    return [r["name"] for r in state(c, jid)["route"]]


def test_the_steps_before_the_master_are_as_drawn_and_the_master_and_the_md_stay_last(tenant, team, site):
    jid, _ = site
    # What is drawn for every paper is not for the budget.
    assert tenant.put("/api/org-chart/flows", json={"steps": ["ho_qs"]}).json()["saved"]
    assert draw(tenant, ["pm", "ho_coordinator"]).json()["saved"]
    id_ = sent(team, site)
    assert len(signers_of(tenant, jid)) == 4
    assert signs(team["co"], id_).status_code == 403, "the project manager is first now"
    assert decide(tenant, "project_budget", id_).status_code == 409
    with As(team["pm"]) as c:
        assert [i["id"] for i in in_box(c)] == [id_]
    for who in ("pm", "co"):
        assert signs(team[who], id_).status_code == 200
    assert signs(team["md"], id_).status_code == 403
    assert decide(tenant, "project_budget", id_).status_code == 200
    assert signs(team["md"], id_).status_code == 200
    assert state(tenant, jid)["status"] == "APPROVED"


def test_a_waiting_budget_moves_to_the_workflow_and_keeps_its_signatures(tenant, team, site):
    jid, _ = site
    id_ = sent(team, site)
    assert draw(tenant, ["pm", "ho_coordinator"]).json()["moved"] == 1
    with As(team["pm"]) as c:
        assert in_box(c)[0]["mine"]
    assert signs(team["pm"], id_).status_code == 200
    assert draw(tenant, ["pm"]).json()["moved"] == 1, "the coordinator is taken out; the project manager has signed"
    assert decide(tenant, "project_budget", id_).status_code == 200
    # Past the Master it is left as it is.
    assert draw(tenant, ["ho_coordinator"]).json()["moved"] == 0
    assert signs(team["md"], id_).status_code == 200


def test_the_md_is_not_put_before_the_master_and_a_stranger_to_budgets_is_asked_about(tenant, team, site):
    assert draw(tenant, [team["md"]["id"]]).status_code == 400
    clerk = staff(tenant, "staff")
    assert draw(tenant, [clerk["id"]]).json()["needs"]
    assert draw(tenant, [clerk["id"]], give_right=True).json()["saved"]
    id_ = sent(team, site)
    assert signs(clerk, id_).status_code == 200
