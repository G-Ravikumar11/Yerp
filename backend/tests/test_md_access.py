"""The MD's access: everything to read, and the budgets to sign last, after the Master."""
from conftest import make_employee
from test_contracts_flow import build_order, staff_session

from app.core.permissions import PERMISSION_ROLES, ROLE_PERMISSIONS, EMPLOYEE_ROLES


def test_the_md_reads_everything_and_signs_only_budgets():
    held = ROLE_PERMISSIONS["md"]
    assert {"budgets.approve", "budget.edit", "budget.view"} <= held
    for portal in ("projects.view", "clients.view", "subcontractors.view", "store.view", "money.view"):
        assert portal in held
    for write in ("workorders.manage", "billing.manage", "purchase.manage", "bills.approve", "bills.pay", "retention.certify", "contractors.portal",
                  "subcontracts.approve", "workorders.approve", "site.record", "people.manage", "store.inward.create"):
        assert write not in held, write
    assert next(r for r in EMPLOYEE_ROLES if r["code"] == "md")["access"] == "md"
    assert next(r for r in PERMISSION_ROLES if r["code"] == "md")["label"] == "MD"


def test_an_ordinary_work_order_still_goes_to_the_master(tenant, portal):
    md = staff_session(tenant, portal, "md")
    wo = build_order(tenant, place=False)
    assert md.post("/api/erp/inquiry/%d/md-approval" % wo["id"], json={"approve": True}).status_code == 403
    assert tenant.post("/api/erp/inquiry/%d/md-approval" % wo["id"], json={"approve": True}).status_code == 200
    assert not [i for i in md.get("/api/approvals/inbox").json()["items"] if i.get("doc_id") == wo["id"]]


def _raise_after_approval(tenant):
    wo = build_order(tenant, place=False)
    assert tenant.post("/api/erp/inquiry/%d/md-approval" % wo["id"], json={"approve": True}).status_code == 200
    bom = tenant.get("/api/erp/inquiry").json()["rows"]
    assert next(r for r in bom if r["id"] == wo["id"])["approval_status"] == "approved"
    items = tenant.get("/api/erp/items?kind=RM").json()
    rm = (items.get("items") or items.get("rows") or items)[0]["item_code"]
    fg_code = tenant.get("/api/erp/items?kind=FG").json()
    fg_code = (fg_code.get("items") or fg_code.get("rows") or fg_code)[0]["item_code"]
    res = tenant.post("/api/erp/bom/build", json={"work_order_id": wo["id"], "lines": [
        {"fg_code": fg_code, "rm_code": rm, "qty": 200, "rate": 40}]})
    assert res.status_code == 200, res.text
    assert "more than was approved" in res.json()["message"]
    assert res.json()["work_order"]["approval_status"] == "pending"
    return wo


def _step(client, wo):
    return [i for i in client.get("/api/approvals/inbox").json()["items"] if i["kind"] == "step" and i.get("doc_id") == wo["id"]]


def test_a_budget_allocated_again_goes_to_the_master_and_then_the_md(tenant, portal):
    md = staff_session(tenant, portal, "md")
    wo = _raise_after_approval(tenant)
    # The Master's turn first: the MD does not see it yet.
    assert not _step(md, wo)
    [mine] = _step(tenant, wo)
    assert mine["mine"] is True
    res = tenant.post("/api/approvals/decide", json={"kind": "step", "id": mine["id"], "decision": "approve", "note": "Fine"})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "pending"
    # Now it is the MD's, last; the Master cannot sign it in their place.
    [theirs] = _step(md, wo)
    [shown] = _step(tenant, wo)
    assert shown["mine"] is False
    assert tenant.post("/api/approvals/decide", json={"kind": "step", "id": theirs["id"], "decision": "approve",
                                                      "note": "Me instead"}).status_code == 409
    res = md.post("/api/approvals/decide", json={"kind": "step", "id": theirs["id"], "decision": "approve", "note": "Agreed"})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"
    detail = tenant.get("/api/erp/work-orders/%d" % wo["id"]).json()
    assert detail["approval_status"] == "approved"


def test_without_an_md_a_budget_allocated_again_is_the_masters_alone(tenant):
    wo = _raise_after_approval(tenant)
    [mine] = _step(tenant, wo)
    res = tenant.post("/api/approvals/decide", json={"kind": "step", "id": mine["id"], "decision": "approve", "note": "Fine"})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "approved"


def test_the_route_puts_the_master_before_the_md():
    from app.services import approvals

    class Emp:
        def __init__(self, i):
            self.id, self.level, self.role, self.first_name, self.last_name = i, "", "employee", "E", str(i)

    md = Emp(9)
    real, label = approvals.budget_approver, approvals.owner_label
    approvals.budget_approver = lambda db, client_id, exclude=(): md
    approvals.owner_label = lambda db, client_id: "Master"
    try:
        owner = {"employee_id": None, "level": "owner", "role": "owner", "name": "Master"}
        pm = {"employee_id": 3, "level": "L6", "role": "employee", "name": "PM"}
        assert [s["employee_id"] for s in approvals.to_budget_approver([pm, owner], None, 1)] == [3, None, 9]
        # A route with no Master step gets one, before the MD.
        assert [s["employee_id"] for s in approvals.to_budget_approver([pm], None, 1)][1:] == [None, 9]
        # The MD already on the route is moved to the end.
        assert [s["employee_id"] for s in approvals.to_budget_approver([{**pm, "employee_id": 9}, pm, owner], None, 1)] == [3, None, 9]
    finally:
        approvals.budget_approver, approvals.owner_label = real, label


def test_the_md_cannot_change_things(tenant, portal):
    md = staff_session(tenant, portal, "md")
    assert md.post("/api/customers", json={"name": "Nope Ltd"}).status_code == 403
    assert md.get("/api/customers").status_code == 200


def test_without_an_md_the_master_still_signs(tenant):
    make_employee(tenant, permission_role="staff")
    wo = build_order(tenant, place=False)
    assert tenant.post("/api/erp/inquiry/%d/md-approval" % wo["id"], json={"approve": True}).status_code == 200


def test_a_budget_brought_down_needs_nobody(tenant, portal):
    staff_session(tenant, portal, "md")
    wo = build_order(tenant, place=False)
    assert tenant.post("/api/erp/inquiry/%d/md-approval" % wo["id"], json={"approve": True}).status_code == 200
    rm = tenant.get("/api/erp/items?kind=RM").json()
    rm = (rm.get("items") or rm.get("rows") or rm)[0]["item_code"]
    fg = tenant.get("/api/erp/items?kind=FG").json()
    fg = (fg.get("items") or fg.get("rows") or fg)[0]["item_code"]
    res = tenant.post("/api/erp/bom/build", json={"work_order_id": wo["id"], "lines": [
        {"fg_code": fg, "rm_code": rm, "qty": 50, "rate": 40}]})
    assert res.status_code == 200, res.text
    assert res.json()["work_order"]["approval_status"] == "approved"


def test_the_md_sets_a_project_budget_and_it_stands_confirmed(tenant, portal):
    md = staff_session(tenant, portal, "md")
    job = tenant.post("/api/jobs", json={"name": "Plot 9", "customer_name": "Fairview Homes"}).json()
    res = md.post("/api/wo/projects/%d/budgets" % job["id"], json={"name": "Civil", "allocated_amount": 500000})
    assert res.status_code == 200, res.text
    assert res.json()["confirmed"] is True
    raised = md.put("/api/wo/projects/budgets/%d" % res.json()["id"], json={"name": "Civil", "allocated_amount": 750000})
    assert raised.status_code == 200, raised.text
    assert md.get("/api/jobs/%d/budget" % job["id"]).status_code == 200


def test_the_md_does_not_decide_bills(tenant, portal):
    md = staff_session(tenant, portal, "md")
    assert md.post("/api/ra-bills/1/certify", json={"comments": "ok"}).status_code == 403


def test_the_md_reads_the_people_portal_and_changes_nothing_in_it(tenant, portal):
    md = staff_session(tenant, portal, "md")
    someone = make_employee(tenant, permission_role="staff")
    for path in ("/api/employees", "/api/employees/%d" % someone["id"], "/api/departments", "/api/attendance",
                 "/api/payslips", "/api/salary-structure", "/api/recruitment/jobs"):
        assert md.get(path).status_code == 200, path
    assert md.post("/api/departments", json={"name": "Nope"}).status_code == 403
    assert md.put("/api/employees/%d" % someone["id"], json={"first_name": "Changed"}).status_code == 403
    assert md.post("/api/payroll/run", json={"period_start": "2026-11-01", "period_end": "2026-11-30", "pay_date": "2026-12-01"}).status_code == 403
    assert md.post("/api/recruitment/jobs", json={"title": "Nope"}).status_code == 403
