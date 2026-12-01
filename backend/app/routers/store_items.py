"""Store - a store's item list, under /api/store/items/{store_id}: the one list the store works from (services/store_items.py).

Anyone who may see the store's stock, receipts or issues reads it. Whoever makes or posts its receipts or issues keeps it, or
holds items.manage; opening stock put in with a new item or a sheet is a draft opening stock sheet, checked and posted as usual."""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models
from app.core.audit import log_audit
from app.core.permissions import permissions_for
from app.core.store_auth import store_actor
from app.core.units import UNITS_OF_MEASURE
from app.db import get_db, get_read_db
from app.models.store_core import DocStatus
from app.models.store_inward import DBStoreOpening, DBStoreOpeningLine
from app.routers.store_masters import my_store
from app.services import store_items as svc

router = APIRouter(prefix="/api/store/items", tags=["store-items"])

VIEW = ("store.enquiry.view", "store.inward.view", "store.outward.view", "store.masters.view", "store.control.view", "items.manage")
KEEP = ("store.inward.create", "store.inward.post", "store.outward.post", "items.manage")      # not somebody who only asks for material
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class ItemIn(BaseModel):
    name: str = ""
    unit: str = ""
    category: str = ""
    make: str = ""
    hsn: str = ""
    rate: str = ""
    minimum: str = ""
    weight: str = ""
    stock: str = ""                      # only when it is added: what is in the store now


def _held(actor):
    return set(permissions_for(actor.employee)) if actor.employee is not None else None


def _may(actor, *rights):
    held = _held(actor)
    return held is None or bool(held & (set(rights) | {"store.admin"}))


def _who(actor, request):
    return dict(request=request, user_type="employee" if actor.employee is not None else "client", user_name=actor.name)


def _values(body):
    out = {k: " ".join((getattr(body, k) or "").split()) for k in ("name", "unit", "category", "make", "hsn")}
    rate, weight = svc.number(body.rate, "Rate"), svc.number(body.weight, "Weight of one piece", zero=False)
    return dict(out, minimum=svc.number(body.minimum, "Minimum"), rate=None if rate is None else float(rate), weight=weight,
                stock=svc.number(body.stock, "Stock now"))


def _item(db, store, item_id):
    item = db.get(models.DBItem, item_id)
    if item is None or item.client_id != store.client_id or item.kind != "RM" or item.id not in svc.listed_ids(db, store.id):
        raise HTTPException(404, "That material is not on this store's list.")
    return item


def _opening(db, actor, store, lines, request):
    """A draft opening stock sheet of the lines, through the route that makes them. It commits everything before it."""
    if not _may(actor, "store.inward.create"):
        raise HTTPException(403, "Putting in the stock you have needs the right to receive material. Leave the stock blank, or ask for that right.")
    from app.routers.store_inward import OpeningIn, OpeningLineIn, create_opening
    doc = create_opening(OpeningIn(store_id=store.id, as_on_date=date.today().isoformat(), remarks="Stock put in with the item list",
                                   lines=[OpeningLineIn(**l) for l in lines]), request, db)
    return {"id": doc["id"], "number": doc["number"], "lines": len(lines)}


def _commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()                    # somebody added the same material a moment earlier
        raise HTTPException(409, "Someone else has just added that material. Open the list again to see it.") from None


@router.get("/{store_id}")
def item_list(store_id: int, request: Request, db: Session = Depends(get_read_db)):
    actor = store_actor(request, db, VIEW)
    store = my_store(db, actor, store_id)
    rows = svc.rows(db, store)
    cats = [n for (n,) in db.query(models.DBItemCategory.name).filter(models.DBItemCategory.client_id == store.client_id,
                                                                     models.DBItemCategory.parent_id.is_(None)).order_by(models.DBItemCategory.name).all()]
    drafts = (db.query(DBStoreOpening.id, DBStoreOpening.number, func.count(DBStoreOpeningLine.id))
              .outerjoin(DBStoreOpeningLine, DBStoreOpeningLine.opening_id == DBStoreOpening.id)
              .filter(DBStoreOpening.store_id == store.id, DBStoreOpening.status.in_([s.value for s in (DocStatus.DRAFT, DocStatus.SUBMITTED, DocStatus.APPROVED)]))
              .group_by(DBStoreOpening.id, DBStoreOpening.number).order_by(DBStoreOpening.id).all())
    return {"store": {"id": store.id, "code": store.code, "name": store.name}, "items": rows, "waiting": [{"id": i, "number": n, "lines": c} for i, n, c in drafts], "low": sum(1 for r in rows if r["low"]),
            "total_value": svc._s(sum((svc._d(r["value"]) for r in rows), svc.ZERO), "0.01"), "categories": cats, "units": list(UNITS_OF_MEASURE),
            "can_keep": _may(actor, *KEEP), "can_open": _may(actor, "store.inward.create")}


@router.post("/{store_id}")
def add_item(store_id: int, body: ItemIn, request: Request, db: Session = Depends(get_db)):
    actor = store_actor(request, db, KEEP)
    store = my_store(db, actor, store_id)
    v = _values(body)
    if v["stock"] and v["rate"] is None:
        raise HTTPException(400, "Give the rate of what is in stock.")
    opening = None
    try:
        item, new = svc.add(db, store, v, actor.name)
        log_audit(db, store.client_id, "store_item_added", "item", item.id, item.item_code, "%s - %s" % (store.code, item.item_name), **_who(actor, request))
        if v["stock"]:
            uom = next(r["unit"] for r in svc.rows(db, store, {item.id}))
            opening = _opening(db, actor, store, [{"item_id": item.id, "qty": str(v["stock"]), "uom": uom, "rate": str(v["rate"])}], request)
    except Exception:
        db.rollback()
        raise
    _commit(db)
    return {"item": svc.rows(db, store, {item.id})[0], "opening": opening,
            "message": "%s added as %s." % (item.item_name, item.item_code) if new else "%s (%s) is already in the company; it is now on this store's list too." % (item.item_name, item.item_code)}


@router.put("/{store_id}/{item_id}")
def edit_item(store_id: int, item_id: int, body: ItemIn, request: Request, db: Session = Depends(get_db)):
    actor = store_actor(request, db, KEEP)
    store = my_store(db, actor, store_id)
    item = _item(db, store, item_id)
    try:
        svc.edit(db, store, item, _values(body), actor.name)
        log_audit(db, store.client_id, "store_item_changed", "item", item.id, item.item_code, "%s - %s" % (store.code, item.item_name), **_who(actor, request))
    except Exception:
        db.rollback()
        raise
    _commit(db)
    return {"item": svc.rows(db, store, {item.id})[0], "message": "%s saved." % item.item_name}


@router.delete("/{store_id}/{item_id}")
def remove_item(store_id: int, item_id: int, request: Request, db: Session = Depends(get_db)):
    actor = store_actor(request, db, KEEP)
    store = my_store(db, actor, store_id)
    item = _item(db, store, item_id)
    svc.remove(db, store, item)
    log_audit(db, store.client_id, "store_item_removed", "item", item.id, item.item_code, "%s - %s" % (store.code, item.item_name), **_who(actor, request))
    db.commit()
    return {"message": "%s taken off this store's list." % item.item_name}


@router.get("/{store_id}/template.xlsx")
def template(store_id: int, request: Request, db: Session = Depends(get_read_db)):
    store = my_store(db, store_actor(request, db, KEEP), store_id)
    return Response(svc.workbook(db, store, template=True), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="item-list-template.xlsx"'})


@router.get("/{store_id}/list.xlsx")
def export(store_id: int, request: Request, db: Session = Depends(get_read_db)):
    store = my_store(db, store_actor(request, db, VIEW), store_id)
    return Response(svc.workbook(db, store), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="items-%s.xlsx"' % store.code})


@router.post("/{store_id}/upload")
async def upload(store_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    actor = store_actor(request, db, KEEP)
    store = my_store(db, actor, store_id)
    content = await file.read()
    if len(content) > 8 * 1024 * 1024:
        raise HTTPException(400, "That file is over 8 MB.")
    opening = None
    try:
        out = svc.upload(db, store, content, actor.name)
        log_audit(db, store.client_id, "store_items_uploaded", "store", store.id, store.code, "%(added)d added, %(already)d already there" % out, **_who(actor, request))
        lines: List[Optional[dict]] = out.pop("opening")
        if lines:
            opening = _opening(db, actor, store, lines, request)
    except Exception:
        db.rollback()
        raise
    _commit(db)
    said = "%d material%s added to the list" % (out["added"], "" if out["added"] == 1 else "s")
    if out["already"]:
        said += ", %d already there" % out["already"]
    if out["repeated"]:
        said += ", %d repeated row%s taken once" % (out["repeated"], "" if out["repeated"] == 1 else "s")
    return dict(out, opening=opening, message=said + ".")
