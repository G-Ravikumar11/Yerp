"""One item list per store (owner, 1 Dec 2026): material is added to it, received and issued from it, and nothing on it is
tied to the BOQ. The Item Master and the Item sheet are gone."""
import io
from datetime import date

import main
import openpyxl
import pytest
from fastapi.testclient import TestClient

from app import db as database, models
from app.models.store_core import DBStore
from app.models.store_items import DBStoreListItem
from conftest import make_employee
from store.fixtures import db, store_world  # noqa: F401


class As:
    """A new member of staff with a role, put in some of the stores, signed in on their own browser."""
    def __init__(self, tenant, role, *stores):
        self.emp = make_employee(tenant, password="Crew1234", permission_role=role, status="active")
        for store in stores:
            ok(tenant.post("/api/store/masters/stores/%d/assignments" % store, json={"employee_id": self.emp["id"], "role": "STOREKEEPER"}))

    def __enter__(self):
        self.c = TestClient(main.app)
        self.c.__enter__()
        ok(self.c.post("/api/employee/auth/login", json={"email": self.emp["email"], "password": "Crew1234"}))
        return self.c

    def __exit__(self, *a):
        self.c.__exit__(*a)


TODAY = date.today().isoformat()


def ok(res, code=200):
    assert res.status_code == code, res.text
    return res.json()


def no(res, code, words=""):
    assert res.status_code == code, (res.status_code, res.text)
    assert words in res.json()["detail"], res.json()["detail"]


@pytest.fixture
def shop(tenant):
    """The company's store and a second one, with a project: {id, two, job}."""
    job = ok(tenant.post("/api/jobs", json={"name": "Store list project", "customer_name": "C"}))
    jid = job.get("id") or job["job"]["id"]
    made = [ok(tenant.post("/api/store/masters/stores", json={"code": "L%s%d" % (jid, n), "name": "List store %d" % n, "type": "SITE", "project_id": jid})) for n in (1, 2)]
    return {"id": made[0]["id"], "two": made[1]["id"], "job": jid}


def add(c, store, name="Cement OPC 53", unit="Bags", **over):
    return c.post("/api/store/items/%d" % store, json=dict({"name": name, "unit": unit}, **over))


def listed(c, store):
    return {r["name"]: r for r in ok(c.get("/api/store/items/%d" % store))["items"]}


def sheet(*rows, heads=("Item code", "Material", "Unit", "Category", "Make", "HSN", "Minimum", "Stock now", "Rate")):
    wb = openpyxl.Workbook()
    wb.active.append(list(heads))
    for r in rows:
        wb.active.append(list(r))
    buf = io.BytesIO()
    wb.save(buf)
    return {"file": ("items.xlsx", buf.getvalue())}


def up(c, store, *rows, **kw):
    return c.post("/api/store/items/%d/upload" % store, files=sheet(*rows, **kw))


def post(c, kind, doc, part="inward"):
    for step in ("submit", "approve", "post"):
        r = c.post("/api/store/%s/%s/%d/%s" % (part, kind, doc["id"], step), json={})
        if r.status_code == 200 and r.json().get("status") == "POSTED":
            return r.json()
    raise AssertionError(r.text)


# --- the list ------------------------------------------------------------------------------------------------------------------

def test_a_material_added_is_on_that_stores_list_with_a_code_and_on_no_other(tenant, shop):
    out = ok(add(tenant, shop["id"], category="Cement", make="UltraTech", minimum="50", rate="380"))
    row = listed(tenant, shop["id"])["Cement OPC 53"]
    assert row["code"] and row["unit"] == "Bags" and row["category"] == "Cement" and row["make"] == "UltraTech"
    assert float(row["minimum"]) == 50 and float(row["stock"]) == 0 and row["low"] and out["opening"] is None
    assert listed(tenant, shop["two"]) == {}


def test_the_same_material_in_another_store_is_the_same_item_with_its_own_minimum(tenant, shop):
    a = ok(add(tenant, shop["id"], minimum="50"))["item"]
    b = ok(add(tenant, shop["two"], name="  cement  opc 53 ", minimum="20"))
    assert b["item"]["item_id"] == a["item_id"] and "already in the company" in b["message"]
    assert float(listed(tenant, shop["id"])["Cement OPC 53"]["minimum"]) == 50
    assert float(listed(tenant, shop["two"])["Cement OPC 53"]["minimum"]) == 20
    no(add(tenant, shop["two"]), 409, "already on this store's list")


@pytest.mark.parametrize("over, words", [
    ({"name": " "}, "name"), ({"unit": ""}, "unit"), ({"unit": "furlong-ish"}, "unit"), ({"minimum": "-1"}, "Minimum"), ({"minimum": "lots"}, "Minimum"),
    ({"rate": "nan"}, "Rate"), ({"stock": "5"}, "rate of what is in stock"), ({"stock": "Infinity", "rate": "1"}, "Stock now")])
def test_what_is_wrong_is_refused_and_nothing_is_saved(tenant, shop, over, words):
    no(add(tenant, shop["id"], **over), 400, words)
    assert listed(tenant, shop["id"]) == {}


def test_a_new_category_is_made_and_one_spelt_differently_is_not_made_twice(tenant, shop):
    ok(add(tenant, shop["id"], "River sand", "Cum", category="Loose Material X"))
    ok(add(tenant, shop["id"], "M sand", "Cum", category="loose material x"))
    got = ok(tenant.get("/api/store/items/%d" % shop["id"]))
    assert {r["category"] for r in got["items"]} == {"Loose Material X"} and [c for c in got["categories"] if c.lower() == "loose material x"] == ["Loose Material X"]


def test_steel_in_numbers_needs_the_weight_of_a_piece(tenant, shop):
    no(add(tenant, shop["id"], "TMT bar 12 mm", "Nos"), 400, "weigh")
    assert listed(tenant, shop["id"]) == {}
    ok(add(tenant, shop["id"], "TMT bar 12 mm", "Nos", weight="10.67"))
    assert listed(tenant, shop["id"])["TMT bar 12 mm"]["weight_per_piece_kg"] == 10.67


def test_a_change_keeps_the_code_and_what_the_form_does_not_show(tenant, shop):
    row = ok(add(tenant, shop["id"]))["item"]
    with database.SessionLocal() as s:
        it = s.get(models.DBItem, row["item_id"])
        it.specification, it.remarks, it.item_tax_type, it.preferred_supplier = "IS 269", "keep dry", "28%", "Shree"
        s.commit()
    ok(tenant.put("/api/store/items/%d/%d" % (shop["id"], row["item_id"]), json={"name": "Cement OPC 53 grade", "unit": "Bags", "minimum": "5", "rate": "400"}))
    got = listed(tenant, shop["id"])["Cement OPC 53 grade"]
    assert got["code"] == row["code"] and got["rate"] == 400 and float(got["minimum"]) == 5
    with database.SessionLocal() as s:
        it = s.get(models.DBItem, row["item_id"])
        assert (it.specification, it.remarks, it.item_tax_type, it.preferred_supplier) == ("IS 269", "keep dry", "28%", "Shree")


def test_a_material_is_changed_only_from_a_store_that_has_it_on_its_list(tenant, shop):
    row = ok(add(tenant, shop["id"]))["item"]
    no(tenant.put("/api/store/items/%d/%d" % (shop["two"], row["item_id"]), json={"name": "X", "unit": "Bags"}), 404, "not on this store's list")
    no(tenant.delete("/api/store/items/%d/%d" % (shop["two"], row["item_id"])), 404)
    assert "Cement OPC 53" in listed(tenant, shop["id"])


def test_a_material_that_never_moved_can_be_taken_off_and_one_that_did_cannot(tenant, shop):
    row = ok(add(tenant, shop["id"]))["item"]
    ok(tenant.delete("/api/store/items/%d/%d" % (shop["id"], row["item_id"])))
    assert listed(tenant, shop["id"]) == {}
    out = ok(add(tenant, shop["id"], stock="10", rate="380"))
    post(tenant, "opening", out["opening"])
    no(tenant.delete("/api/store/items/%d/%d" % (shop["id"], row["item_id"])), 409, "stays on its list")
    no(tenant.put("/api/store/items/%d/%d" % (shop["id"], row["item_id"]), json={"name": "Cement OPC 53", "unit": "MT"}), 409, "unit cannot change")
    assert listed(tenant, shop["id"])["Cement OPC 53"]["unit"] == "Bags"


# --- what it opened with, received, issued and has ------------------------------------------------------------------------------------

def test_stock_put_in_with_an_item_waits_as_a_draft_until_it_is_posted(tenant, shop):
    out = ok(add(tenant, shop["id"], stock="100", rate="380"))
    assert float(listed(tenant, shop["id"])["Cement OPC 53"]["stock"]) == 0, "nothing is counted until it is checked and posted"
    waiting = lambda: [(w["number"], w["lines"]) for w in ok(tenant.get("/api/store/items/%d" % shop["id"]))["waiting"]]  # noqa: E731
    assert waiting() == [(out["opening"]["number"], 1)]
    post(tenant, "opening", out["opening"])
    assert waiting() == []
    row = listed(tenant, shop["id"])["Cement OPC 53"]
    assert [float(row[k]) for k in ("opening", "received", "issued", "stock", "value")] == [100, 0, 0, 100, 38000]


def flow(c, shop, item, received=40, issued=30):
    grn = ok(c.post("/api/store/inward/grn", json={"store_id": shop["id"], "grn_date": TODAY, "supplier_name": "Shree", "challan_no": "C1", "challan_date": TODAY,
                                                   "lines": [{"item_id": item, "qty": str(received), "uom": "Bags", "rate": "400"}]}))
    post(c, "grn", grn)
    issue = ok(c.post("/api/store/outward/issue/direct", json={
        "store_id": shop["id"], "issue_date": TODAY, "issue_type": "SITE", "project_id": shop["job"], "received_by_type": "PERSON", "received_by_name": "Ramu",
        "purpose": "Column casting", "lines": [{"item_id": item, "qty": str(issued), "uom": "Bags"}]}))
    assert issue["status"] == "POSTED", issue
    return grn, issue


def test_receipts_and_issues_add_up_to_what_is_in_stock_with_no_boq_item_or_cost_head(tenant, shop):
    out = ok(add(tenant, shop["id"], stock="100", rate="380", minimum="120"))
    post(tenant, "opening", out["opening"])
    item = out["item"]["item_id"]
    grn, issue = flow(tenant, shop, item)
    row = listed(tenant, shop["id"])["Cement OPC 53"]
    assert [float(row[k]) for k in ("opening", "received", "issued", "stock")] == [100, 40, 30, 110]
    assert row["low"], "at or under its minimum"
    line = ok(tenant.get("/api/store/outward/issue/%d" % issue["id"]))["lines"][0]
    assert line["boq_item_id"] is None and not line["cost_head"]
    # cancelled, they come off what was received and issued rather than adding to the other
    ok(tenant.post("/api/store/outward/issue/%d/cancel" % issue["id"], json={"reason": "wrong store"}))
    ok(tenant.post("/api/store/inward/grn/%d/cancel" % grn["id"], json={"reason": "wrong store"}))
    row = listed(tenant, shop["id"])["Cement OPC 53"]
    assert [float(row[k]) for k in ("opening", "received", "issued", "stock")] == [100, 0, 0, 100]


def test_an_issue_with_no_boq_item_is_still_the_projects_cost(tenant, shop):
    out = ok(add(tenant, shop["id"], stock="100", rate="380"))
    post(tenant, "opening", out["opening"])
    flow(tenant, shop, out["item"]["item_id"], received=1, issued=10)
    from app.services.store_integration import material_cost_rows
    with database.SessionLocal() as s:
        cid = s.get(DBStore, shop["id"]).client_id
        rows = material_cost_rows(s, cid, project_id=shop["job"])
    assert sum(float(r[6]) for r in rows) == pytest.approx(10 * (38000 + 400) / 101, abs=0.01)
    assert {(r[1], r[3]) for r in rows} == {(None, None)}


def test_what_comes_back_from_the_site_makes_the_issue_smaller_and_is_not_a_receipt(store_world, db):  # noqa: F811
    from app.services.stock_ledger import post_movement
    from app.services.store_items import movements
    w, kw = store_world, dict(item_id=store_world.item["bricks"], txn_date=date.today(), project_id=None, ref_doc_type="X", ref_doc_id=1, ref_line_id=None, user_id=None)
    before = movements(db, w.central_id)[w.item["bricks"]]
    for mt, qty, rate in (("ISSUE_OUT", 100, None), ("ISSUE_RETURN_IN", 30, 8), ("SUBCON_ISSUE_OUT", 10, None), ("SUBCON_RETURN_IN", 4, 8), ("GRN_IN", 7, 8), ("WASTAGE_OUT", 2, None)):
        post_movement(db, movement_type=mt, store_id=w.central_id, qty=qty, rate=rate, **kw)
    after = movements(db, w.central_id)[w.item["bricks"]]
    assert [float(a - b) for a, b in zip(after, before)] == [0, 7, 100 - 30 + 10 - 4 + 2]
    db.rollback()


def test_the_figures_agree_with_the_ledger_for_every_kind_of_movement(store_world, db):  # noqa: F811
    from app.services.store_items import rows
    for store_id in (store_world.central_id, store_world.site_id):
        for r in rows(db, db.get(DBStore, store_id)):
            assert float(r["opening"]) + float(r["received"]) - float(r["issued"]) == pytest.approx(float(r["stock"])), r["name"]
    assert len(rows(db, db.get(DBStore, store_world.central_id))) == 10, "what a store holds is on its list without being put there"


# --- received and asked for by the list -----------------------------------------------------------------------------------------------

def other(tenant):
    return ok(tenant.post("/api/items", json={"item_name": "Binding wire 18g", "kind": "RM", "units_of_measure": "Kgs", "item_type": "Purchased"}))["item"]


def direct_receipt(c, shop, item, unit):
    return c.post("/api/store/inward/grn", json={"store_id": shop["id"], "grn_date": TODAY, "supplier_name": "S", "challan_no": "9", "challan_date": TODAY,
                                                 "lines": [{"item_id": item, "qty": "5", "uom": unit, "rate": "80"}]})


def ask(c, shop, item, unit):
    return c.post("/api/store/outward/indent", json={"store_id": shop["id"], "project_id": shop["job"], "activity": "Slab steel", "indent_date": TODAY, "required_by": TODAY,
                                                     "lines": [{"item_id": item, "qty": "5", "uom": unit}]})


def test_once_a_store_has_a_list_receipts_with_no_order_and_requests_take_only_what_is_on_it(tenant, shop):
    wire = other(tenant)["id"]
    ok(add(tenant, shop["id"]))
    no(direct_receipt(tenant, shop, wire, "Kgs"), 400, "not on the item list")
    no(ask(tenant, shop, wire, "Kgs"), 400, "not on the item list")
    ok(add(tenant, shop["id"], "Binding wire 18g", "Kgs"))
    ok(direct_receipt(tenant, shop, wire, "Kgs"))
    ok(ask(tenant, shop, wire, "Kgs"))


def test_a_store_with_no_list_yet_is_not_held_to_one(tenant, shop):
    wire = other(tenant)["id"]
    ok(direct_receipt(tenant, shop, wire, "Kgs"))
    ok(ask(tenant, shop, wire, "Kgs"))


def test_an_orders_material_is_received_though_it_was_not_on_the_list_and_is_on_it_then(store_world, db):  # noqa: F811
    from app.services.store_items import check_listed, has_list, listed_ids
    w = store_world
    store = db.get(DBStore, w.site_id)
    item = models.DBItem(client_id=w.client_id, kind="RM", item_code="LISTED-%d" % w.site_id, item_name="On the list", units_of_measure="Kgs")
    db.add(item)
    db.flush()
    db.add(DBStoreListItem(client_id=w.client_id, store_id=store.id, item_id=item.id))
    db.flush()
    assert has_list(db, store.id)
    check_listed(db, store, [item])
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        check_listed(db, store, [db.get(models.DBItem, w.item["bricks"])])
    from app.services.stock_ledger import post_movement
    post_movement(db, movement_type="GRN_IN", store_id=store.id, item_id=w.item["bricks"], qty=5, rate=8, txn_date=date.today(), project_id=None,
                  ref_doc_type="GRN", ref_doc_id=1, ref_line_id=None, user_id=None)
    assert w.item["bricks"] in listed_ids(db, store.id)
    check_listed(db, store, [db.get(models.DBItem, w.item["bricks"])])
    db.rollback()


def test_the_picker_offers_only_the_stores_own_list_with_what_is_in_stock(tenant, shop):
    other(tenant)
    out = ok(add(tenant, shop["id"], stock="100", rate="380"))
    post(tenant, "opening", out["opening"])
    got = ok(tenant.get("/api/store/lookup/items?store_id=%d" % shop["id"]))
    assert [(i["name"], float(i["stock"])) for i in got["items"]] == [("Cement OPC 53", 100)] and got["can_add"]
    assert len(ok(tenant.get("/api/store/lookup/items?store_id=%d" % shop["two"]))["items"]) >= 2, "a store with no list is offered everything"


# --- Excel ---------------------------------------------------------------------------------------------------------------------------

def test_a_sheet_is_brought_in_all_at_once_with_its_stock_as_one_draft(tenant, shop):
    out = ok(up(tenant, shop["id"], ("", "Cement OPC 53", "Bags", "Cement", "UltraTech", "2523", 50, 100, 380), ("SND-9-%d" % shop["id"], "River sand", "Cum", "", "", "", "", "", ""),
                ("", "Cement OPC 53", "Bags", "Cement", "ACC", "", "", 20, 370)))
    assert (out["added"], out["created"], out["already"]) == (3, 3, 0) and out["opening"]["lines"] == 2
    assert float(listed(tenant, shop["id"])["River sand"]["stock"]) == 0
    post(tenant, "opening", out["opening"])
    with_make = {(r["name"], r["make"]): r for r in ok(tenant.get("/api/store/items/%d" % shop["id"]))["items"]}
    assert float(with_make[("Cement OPC 53", "UltraTech")]["stock"]) == 100 and float(with_make[("Cement OPC 53", "ACC")]["stock"]) == 20
    assert with_make[("River sand", "")]["code"] == "SND-9-%d" % shop["id"]
    # the same sheet again adds nothing, and does not put the stock in twice
    again = up(tenant, shop["id"], ("", "Cement OPC 53", "Bags", "Cement", "UltraTech", "2523", 50, 100, 380))
    no(again, 400, "already has stock")
    out = ok(up(tenant, shop["id"], ("", "Cement OPC 53", "Bags", "", "UltraTech", "", 60, "", "")))
    assert (out["added"], out["already"], out["opening"]) == (0, 1, None)
    assert float({r["make"]: r for r in ok(tenant.get("/api/store/items/%d" % shop["id"]))["items"]}["UltraTech"]["minimum"]) == 60


@pytest.mark.parametrize("row, words", [
    (("", "", "Bags"), "Row 3: the material's name is blank"), (("", "Sand", ""), "Row 3: the unit is blank"), (("", "Sand", "zzz"), "Row 3: the unit 'zzz'"),
    (("", "Sand", "Cum", "", "", "", "x"), "Row 3: Minimum 'x'"), (("", "Sand", "Cum", "", "", "", "", 5, ""), "Row 3: give the rate"),
    (("", "good one", "bags", "", "", "", "", 4, 10), "Row 3: the same material as row 2"), (("A B", "Sand", "Cum"), "Row 3: Item code")])
def test_one_wrong_row_saves_nothing_and_says_which(tenant, shop, row, words):
    no(up(tenant, shop["id"], ("", "Good one", "Bags"), row), 400, words)
    assert listed(tenant, shop["id"]) == {}
    with database.SessionLocal() as s:
        cid = s.get(DBStore, shop["id"]).client_id
        assert not s.query(models.DBItem).filter_by(client_id=cid, item_name="Good one").count()


def test_a_repeated_row_is_taken_once_and_unweighed_steel_is_listed(tenant, shop):
    out = ok(up(tenant, shop["id"], ("", "Sand", "Cum"), ("", "SAND ", "cum"), ("", "TMT bar 10 mm", "Nos"), ("", "TMT bar 12 mm", "Nos", "", "", "", "", "", "")))
    assert (out["created"], out["repeated"], out["weigh"]) == (3, 1, ["TMT bar 10 mm", "TMT bar 12 mm"]) and "1 repeated row taken once" in out["message"]
    assert len(listed(tenant, shop["id"])) == 3


def test_the_prepared_materials_sheet_can_be_uploaded_as_it_is(tenant, shop):
    """The owner's cleaned list has its own headings: Item code, Item name, What is it?, Category, Unit, HSN / SAC, Item type, Remarks."""
    out = ok(up(tenant, shop["id"], ("CE8-%d" % shop["id"], "Loose Cement", "Material", "Cement", "Mt", None, "Purchased", None),
                heads=("Item code", "Item name", "What is it?", "Category", "Unit", "HSN / SAC", "Item type", "Remarks")))
    assert out["created"] == 1 and listed(tenant, shop["id"])["Loose Cement"]["unit"] == "MT"


def test_two_thousand_materials_come_in_without_a_query_for_each(tenant, shop, monkeypatch):
    from sqlalchemy import event
    rows = [("", "Material %04d" % n, "Nos", "Cat %d" % (n % 30)) for n in range(2000)]
    seen = []
    event.listen(database.engine, "before_cursor_execute", lambda *a: seen.append(a[2][:40]))
    out = ok(up(tenant, shop["id"], *rows))
    reads = [q for q in seen if q.lstrip().upper().startswith("SELECT")]
    assert out["created"] == 2000 and len(reads) < 150, len(reads)
    del seen[:]
    assert len(listed(tenant, shop["id"])) == 2000
    assert len([q for q in seen if q.lstrip().upper().startswith("SELECT")]) < 40


def test_a_file_that_is_not_a_list_is_refused(tenant, shop):
    no(tenant.post("/api/store/items/%d/upload" % shop["id"], files={"file": ("x.xlsx", b"not a workbook")}), 400, "could not be read")
    no(up(tenant, shop["id"], ("a", "b"), heads=("Colour", "Size")), 400, "headings Material and Unit")
    no(up(tenant, shop["id"]), 400, "no material")


def test_the_template_is_what_the_upload_reads_and_the_list_downloads(tenant, shop):
    t = openpyxl.load_workbook(io.BytesIO(tenant.get("/api/store/items/%d/template.xlsx" % shop["id"]).content))
    assert [c.value for c in t.worksheets[0][1]][:3] == ["Item code", "Material", "Unit"]
    ok(add(tenant, shop["id"]))
    got = openpyxl.load_workbook(io.BytesIO(tenant.get("/api/store/items/%d/list.xlsx" % shop["id"]).content)).active
    assert got.max_row == 2 and got["B2"].value == "Cement OPC 53"


# --- who may -------------------------------------------------------------------------------------------------------------------------

def test_the_storekeeper_keeps_the_list_of_their_own_store_and_others_only_look(tenant, shop):
    with As(tenant, "store_incharge", shop["id"]) as c:
        ok(add(c, shop["id"]))
        no(add(c, shop["two"]), 403)
        assert c.get("/api/store/items/%d" % shop["two"]).status_code == 403
        no(up(c, shop["two"], ("", "Sand", "Cum")), 403)


def test_somebody_who_only_asks_for_material_sees_the_list_and_cannot_change_it(tenant, shop):
    row = ok(add(tenant, shop["id"]))["item"]
    with As(tenant, "site_engineer", shop["id"]) as c:
        got = ok(c.get("/api/store/items/%d" % shop["id"]))
        assert [r["name"] for r in got["items"]] == ["Cement OPC 53"] and not got["can_keep"] and not got["can_open"]
        assert not ok(c.get("/api/store/lookup/items?store_id=%d" % shop["id"]))["can_add"]
        no(add(c, shop["id"], "Sand", "Cum"), 403)
        no(up(c, shop["id"], ("", "Sand", "Cum")), 403)
        no(c.put("/api/store/items/%d/%d" % (shop["id"], row["item_id"]), json={"name": "X", "unit": "Bags"}), 403)
        no(c.delete("/api/store/items/%d/%d" % (shop["id"], row["item_id"])), 403)
        ok(ask(c, shop, row["item_id"], "Bags"))


def test_another_companys_store_is_not_there(tenant, second_tenant, shop):
    row = ok(add(tenant, shop["id"]))["item"]
    for res in (second_tenant.get("/api/store/items/%d" % shop["id"]), add(second_tenant, shop["id"]), up(second_tenant, shop["id"], ("", "Sand", "Cum")),
                second_tenant.delete("/api/store/items/%d/%d" % (shop["id"], row["item_id"])),
                second_tenant.get("/api/store/items/%d/list.xlsx" % shop["id"]), second_tenant.get("/api/store/lookup/items?store_id=%d" % shop["id"])):
        assert res.status_code == 404, res.text


# --- what is gone ---------------------------------------------------------------------------------------------------------------------

def test_the_item_sheet_and_the_work_items_norms_are_gone(tenant, shop):
    for path in ("/api/store/item-sheet", "/api/store/item-sheet/%d" % shop["job"], "/api/items/norms.xlsx", "/api/store/reports/norms/from-work/preview?project_id=%d" % shop["job"]):
        assert tenant.get(path).status_code in (404, 405, 422), path
