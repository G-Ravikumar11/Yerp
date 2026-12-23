"""Every store starts with the company's material list, and the Master can delete a store or a material (owner, 23 Dec 2026)."""
from collections import Counter

import pytest

from app import db as database, models
from app.core.units import canonical_unit
from app.models.store_core import DBStore, DBStoreBin, DBStoreStockBalance, DBStoreStockLedger
from app.models.store_control import DBStoreTransfer
from app.models.store_inward import DBStoreGrn
from app.models.store_items import DBStoreDefaultItem, DBStoreListItem
from app.models.store_outward import DBStoreIndent, DBStoreIssue
from app.services import store_defaults
from app.services.item_master import clean_code
from store.test_store_items import As, add, listed, no, ok, post, shop  # noqa: F401

FEW = [{"code": "ZCE%02d" % n, "name": name, "unit": unit, "category": cat} for n, (name, unit, cat) in enumerate(
    [("Loose Cement", "Mt", "Cement"), ("River Sand", "cum", "Sand"), ("Geyser", "Nos", "Sanitary"), ("geyser ", "Nos", "Electrical")])]


@pytest.fixture
def defaults(monkeypatch):
    monkeypatch.setenv("DEFAULT_MATERIALS", "1")
    monkeypatch.setattr(store_defaults, "materials", lambda: FEW)


def new_store(c, code):
    return ok(c.post("/api/store/masters/stores", json={"code": code, "name": "Store " + code, "type": "CENTRAL"}))["id"]


def test_the_list_itself_is_one_the_app_can_hold():
    rows = store_defaults.materials()
    assert len(rows) == 2037 and max(Counter(r["code"] for r in rows).values()) == 1
    for r in rows:
        assert r["name"] and r["category"] and clean_code(r["code"]) == r["code"] and canonical_unit(r["unit"], ""), r


def test_the_whole_list_goes_onto_a_new_store(tenant, monkeypatch):
    monkeypatch.setenv("DEFAULT_MATERIALS", "1")
    got = ok(tenant.get("/api/store/items/%d" % new_store(tenant, "WHOLE")))
    assert len(got["items"]) == 1985 and not any(r["moved"] for r in got["items"])          # 52 of the 2,037 are repeats
    assert next(r for r in got["items"] if r["name"] == "Loose Cement")["category"] == "Cement"


def test_a_new_store_starts_with_it_and_one_item_serves_every_store(tenant, defaults):
    one, two = new_store(tenant, "DM1"), new_store(tenant, "DM2")
    a, b = listed(tenant, one), listed(tenant, two)
    assert set(a) == {"Loose Cement", "River Sand", "Geyser"} and a["Geyser"]["code"] == "ZCE02"
    assert {n: r["item_id"] for n, r in a.items()} == {n: r["item_id"] for n, r in b.items()}


def test_start_up_puts_it_on_the_stores_there_are_once(tenant, shop, defaults):
    mine = ok(add(tenant, shop["id"], "River sand", "cum"))["item"]
    store_defaults.put_on_all()
    assert listed(tenant, shop["two"])["River sand"]["item_id"] == mine["item_id"], "the one the company has is used"
    ok(tenant.delete("/api/store/items/%d/%d" % (shop["two"], mine["item_id"])))
    store_defaults.put_on_all()
    assert "River sand" not in listed(tenant, shop["two"]), "what was taken off stays off"


def test_a_material_the_master_deletes_never_comes_back(tenant, defaults):
    one = new_store(tenant, "DD1")
    gone = listed(tenant, one)["Geyser"]["item_id"]
    out = ok(tenant.post("/api/master/item/bulk-delete", json={"ids": [gone]}))
    assert out["deleted"] == 1, out
    store_defaults.put_on_all()
    assert "Geyser" not in listed(tenant, one) and "Geyser" not in listed(tenant, new_store(tenant, "DD2"))


def test_deleting_an_item_with_stock_says_so_first_and_clears_it_from_the_books(tenant, shop):
    made = ok(add(tenant, shop["id"], "Wrong thing", "Nos", stock="5", rate="10"))
    post(tenant, "opening", made["opening"])
    item = made["item"]["item_id"]
    seen = ok(tenant.get("/api/master/item/%d/delete-preview" % item))
    assert seen["counts"]["stock entries"] == 1 and seen["can_delete"]
    ok(tenant.delete("/api/master/item/%d" % item))
    with database.SessionLocal() as db:
        assert not db.query(DBStoreStockLedger).filter(DBStoreStockLedger.item_id == item).count()
        assert not db.query(DBStoreStockBalance).filter(DBStoreStockBalance.item_id == item).count()


def test_the_master_deletes_a_store_with_what_is_in_it(tenant, shop):
    sid = shop["id"]
    made = ok(add(tenant, sid, "Cement for the wrong store", "Bags", stock="5", rate="10"))
    post(tenant, "opening", made["opening"])
    ok(tenant.post("/api/store/masters/stores/%d/bins" % sid, json={"code": "A-01"}))
    seen = ok(tenant.get("/api/master/store/%d/delete-preview" % sid))
    assert seen["can_delete"] and seen["counts"]["stock entries"] == 1 and seen["counts"]["bins"] == 1
    assert ok(tenant.get("/api/store/masters/stores/%d" % sid)), "looking takes nothing"
    ok(tenant.delete("/api/master/store/%d" % sid))
    with database.SessionLocal() as db:
        for model in (DBStoreBin, DBStoreListItem, DBStoreStockLedger, DBStoreStockBalance):
            assert not db.query(model).filter(model.store_id == sid).count(), model
        assert db.get(models.DBItem, made["item"]["item_id"]), "the material is the company's, and stays"
        assert db.get(DBStore, shop["two"])
    no(tenant.get("/api/store/masters/stores/%d" % sid), 404)


def test_what_goes_with_a_store_is_not_also_said_to_be_kept(tenant, shop):
    with database.SessionLocal() as db:
        cid, item = db.get(DBStore, shop["id"]).client_id, ok(add(tenant, shop["id"], "Asked for", "Nos"))["item"]["item_id"]
        ask = DBStoreIndent(client_id=cid, store_id=shop["id"], project_id=shop["job"], number="IND-X")
        db.add(ask)
        db.flush()
        db.add(DBStoreIssue(client_id=cid, store_id=shop["id"], project_id=shop["job"], number="ISS-X", indent_id=ask.id))
        db.commit()
    seen = ok(tenant.get("/api/master/store/%d/delete-preview" % shop["id"]))
    assert item and seen["counts"]["material issues"] == 1 and "material issues" not in seen["kept"]


def test_a_store_another_stores_stock_or_a_bill_rests_on_stays(tenant, shop):
    with database.SessionLocal() as db:
        cid = db.get(DBStore, shop["id"]).client_id
        db.add(DBStoreTransfer(client_id=cid, store_id=shop["id"], to_store_id=shop["two"], number="TRF-X", receipt_status="RECEIVED"))
        grn = DBStoreGrn(client_id=cid, store_id=shop["two"], number="GRN-X")
        db.add(grn)
        db.flush()
        db.add(models.DBBill(client_id=cid, number="BILL-X", grn_id=-grn.id))
        db.commit()
    seen = ok(tenant.get("/api/master/store/%d/delete-preview" % shop["two"]))
    assert not seen["can_delete"] and "BILL-X" in seen["blockers"][0] and "TRF-X" in seen["blockers"][1]
    no(tenant.delete("/api/master/store/%d" % shop["two"]), 409, "BILL-X")
    no(tenant.delete("/api/master/store/%d" % shop["id"]), 409, "TRF-X")


def test_only_the_master_deletes(tenant, shop):
    item = ok(add(tenant, shop["id"], "Kept from others", "Nos"))["item"]["item_id"]
    with As(tenant, "store_incharge", shop["id"]) as c:
        assert c.delete("/api/master/store/%d" % shop["id"]).status_code == 403
        assert c.delete("/api/master/item/%d" % item).status_code == 403


def test_a_switched_off_material_is_not_made_again(tenant, shop, defaults):
    item = ok(add(tenant, shop["id"], "Loose Cement", "Mt"))["item"]["item_id"]
    with database.SessionLocal() as db:
        db.get(models.DBItem, item).is_active = False
        db.commit()
    sid = new_store(tenant, "OFF1")
    assert "Loose Cement" not in listed(tenant, sid) and "River Sand" in listed(tenant, sid)
    with database.SessionLocal() as db:
        assert db.query(DBStoreDefaultItem).filter_by(client_id=db.get(DBStore, sid).client_id, code="ZCE00").one().item_id is None
