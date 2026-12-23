"""The materials every store starts with (owner, 23 Dec 2026: "add these as default").

The list is constants/default_materials.csv, from the company's "Materials Codes.xlsx" with its units spelt the way this app
spells them. It is brought into a company once, when the app starts or its first store is made. From then on the materials are
ordinary items: changing one changes it everywhere, and one the Master deletes is not brought back or given to a new store."""
import csv
import os

from sqlalchemy.exc import IntegrityError

from app import models
from app.core.config import logger
from app.models.store_core import DBStore
from app.models.store_items import DBStoreDefaultItem
from app.services import store_items as svc
from app.services.item_master import dup_key
from app.services.items import issue_item_codes

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "constants", "default_materials.csv")
WHO = "Default materials"


def switched_on():
    """The test suite makes hundreds of stores and turns this off; test_default_materials.py turns it back on."""
    return os.getenv("DEFAULT_MATERIALS", "1") != "0"


def materials():
    with open(PATH, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def brought_in(db, client_id):
    return db.query(DBStoreDefaultItem.id).filter(DBStoreDefaultItem.client_id == client_id).first() is not None


def bring_in(db, client_id):
    """The code list as the company's items: one it has already is used as it is, and the rest are made. A material that is on
    the list twice under two codes is one item, the first code's. A code another item holds already is not taken from it."""
    if brought_in(db, client_id):
        return
    by_key, by_code = svc._materials(db, client_id)
    taken = {c.upper() for (c,) in db.query(models.DBItem.item_code).all() if c}
    # A material the company switched off stays off: it is not made again, and new stores do not start with it.
    off = {k for (k,) in db.query(models.DBItem.dup_key).filter(models.DBItem.client_id == client_id, models.DBItem.dup_key.isnot(None),
                                                                models.DBItem.is_active.is_(False)).all()}
    known, rows = {}, []
    for m in materials():
        key = svc._key(m["name"], m["unit"])
        item = by_code.get(m["code"])
        if item is None or svc._key(item.item_name, item.units_of_measure)[:2] != key[:2]:
            item = by_key.get(key)
        if item is None and dup_key(client_id, "RM", {"item_name": m["name"], "units_of_measure": m["unit"]}) in off:
            rows.append((m["code"], None))
            continue
        if item is None:
            code = m["code"] if m["code"] not in taken else issue_item_codes(db, 1, taken)[0]
            taken.add(code)
            item = by_key[key] = svc.new_material(db, client_id, m, code, svc.ensure_category(db, client_id, m["category"], known), WHO)
            db.add(item)
        rows.append((m["code"], item))
    db.flush()
    db.add_all([DBStoreDefaultItem(client_id=client_id, code=code, item_id=item.id if item else None) for code, item in rows])
    db.flush()


def put_on(db, store):
    """Put the company's default materials on a store's list."""
    if not switched_on():
        return
    bring_in(db, store.client_id)
    ids = [i for (i,) in db.query(DBStoreDefaultItem.item_id).join(models.DBItem, models.DBItem.id == DBStoreDefaultItem.item_id).filter(
        DBStoreDefaultItem.client_id == store.client_id, models.DBItem.is_active.isnot(False), models.DBItem.merged_into_id.is_(None))
        .distinct().order_by(DBStoreDefaultItem.item_id).all()]
    svc._put(db, store, ids, WHO)


def put_on_all():
    """At start-up: the stores of a company that has not had the list yet get it, all of them or none. Once for each company."""
    if not switched_on():
        return
    from app.db import SessionLocal
    with SessionLocal() as db:
        for (client_id,) in db.query(DBStore.client_id).distinct().all():
            if brought_in(db, client_id):
                continue
            try:
                for store in db.query(DBStore).filter(DBStore.client_id == client_id).order_by(DBStore.id).all():
                    put_on(db, store)
                db.commit()
            except IntegrityError:
                db.rollback()            # another copy of the app was starting at the same moment and did it
                logger.info("Default materials of company %s were brought in by another process", client_id)
