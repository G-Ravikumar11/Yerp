"""A store's item list - the one list the store works from (owner, 1 Dec 2026: one per store, of the materials needed, and
nothing to do with the BOQ). Material received with no order and material asked for are on it; an order's own material
comes onto it by being received.

The list is what was put on it (store_list_item) and whatever the store has ever held, so nothing in stock is ever missing
from it. Opening, received, issued and in stock are read from the stock ledger: opening + received - issued = in stock."""
import io
import re
from decimal import Decimal, InvalidOperation

import openpyxl
from fastapi import HTTPException
from openpyxl.styles import Font
from sqlalchemy import case, func

from app import models
from app.core.person import foot_sheets
from app.core.units import canonical_unit
from app.models.store_core import DBStoreItemSettings, DBStoreStockBalance, DBStoreStockLedger, MovementType
from app.models.store_extras import DBStoreItemLevel
from app.models.store_items import DBStoreListItem
from app.schemas.item_master import MasterItemIn
from app.services import store_levels
from app.services.items import issue_item_codes

ZERO = Decimal("0")
MAX_ROWS = 5000
MAX_QTY = Decimal("1000000000")
OPENING = (MovementType.OPENING_IN.value,)
# What comes back from a site makes the issue smaller; it is not a receipt.
BACK = (MovementType.ISSUE_RETURN_IN.value, MovementType.SUBCON_RETURN_IN.value)
HEADERS = ("Item code", "Material", "Unit", "Category", "Make", "HSN", "Minimum", "Stock now", "Rate", "Weight of one piece (kg)")
ALIASES = {
    "code": ("item code", "code", "material code", "item no"),
    "name": ("material", "item name", "material name", "item", "name", "description"),
    "unit": ("unit", "uom", "units"),
    "category": ("category", "item category", "group"),
    "make": ("make", "brand"),
    "hsn": ("hsn", "hsn / sac", "hsn code", "hsn/sac"),
    "minimum": ("minimum", "min", "min stock", "reorder level", "minimum stock"),
    "stock": ("stock now", "opening stock", "opening", "stock"),
    "rate": ("rate", "purchase rate"),
    "weight": ("weight of one piece (kg)", "weight per piece (kg)", "weight per piece"),
}


def _d(v) -> Decimal:
    return Decimal(str(v or 0))


def _s(v, places="0.001") -> str:
    return format(_d(v).quantize(Decimal(places)), "f")


def _key(name, unit, make="") -> tuple:
    clean = lambda t: " ".join((t or "").split()).lower()  # noqa: E731
    return clean(name), clean(canonical_unit(unit, "") or unit), clean(make)


# --- what is on it ---------------------------------------------------------------------------------------------------------

def listed_ids(db, store_id) -> set:
    """The ids of the items on a store's list: put on it, or ever held there."""
    put = {i for (i,) in db.query(DBStoreListItem.item_id).filter(DBStoreListItem.store_id == store_id).all()}
    return put | {i for (i,) in db.query(DBStoreStockBalance.item_id).filter(DBStoreStockBalance.store_id == store_id).all()}


def has_list(db, store_id) -> bool:
    return db.query(DBStoreListItem.id).filter(DBStoreListItem.store_id == store_id).first() is not None


def check_listed(db, store, items):
    """Refuse material that is not on the store's list. A store nobody has made a list for yet is not held to one."""
    if not has_list(db, store.id):
        return
    on = listed_ids(db, store.id)
    off = {it.id: it for it in items if it.id not in on}
    if off:
        raise HTTPException(400, "%s %s not on the item list of %s. Add %s in Store > Items & Stock first." % (
            ", ".join(sorted("%s %s" % (it.item_code, it.item_name) for it in off.values())), "is" if len(off) == 1 else "are",
            store.name, "it" if len(off) == 1 else "them"))


def movements(db, store_id, item_ids=None):
    """{item_id: (opening, received, issued)}: each movement counted where it belongs, reversals taken off."""
    net = DBStoreStockLedger.qty_in - DBStoreStockLedger.qty_out
    kind = DBStoreStockLedger.movement_type
    opening = case((kind.in_(OPENING), net), else_=0)
    issued = case((kind.in_(BACK), -net), (kind.like("%\\_OUT", escape="\\"), -net), else_=0)
    received = case((kind.in_(OPENING), 0), (kind.in_(BACK), 0), (kind.like("%\\_OUT", escape="\\"), 0), else_=net)
    q = db.query(DBStoreStockLedger.item_id, func.sum(opening), func.sum(received), func.sum(issued)).filter(
        DBStoreStockLedger.store_id == store_id)
    if item_ids is not None:
        q = q.filter(DBStoreStockLedger.item_id.in_(list(item_ids) or [0]))
    return {i: (_d(o), _d(r), _d(s)) for i, o, r, s in q.group_by(DBStoreStockLedger.item_id).all()}


def _all(db, model, column, ids):
    """Rows of `model` whose column is one of `ids`, asked for in lots so a long list does not outgrow one query."""
    ids, out = list(ids), []
    for at in range(0, len(ids), 800):
        out += db.query(model).filter(column.in_(ids[at:at + 800])).all()
    return out


def rows(db, store, only=None):
    """The list as the screen shows it, by name. An item switched off shows only while the store still holds some."""
    ids = listed_ids(db, store.id)
    if only is not None:
        ids &= set(only)
    items = _all(db, models.DBItem, models.DBItem.id, ids)
    settings = {s.item_id: s for s in _all(db, DBStoreItemSettings, DBStoreItemSettings.item_id, ids)}
    levels = {o.item_id: o for o in db.query(DBStoreItemLevel).filter(DBStoreItemLevel.store_id == store.id).all()}
    balances = {b.item_id: b for b in db.query(DBStoreStockBalance).filter(DBStoreStockBalance.store_id == store.id).all()}
    moved = movements(db, store.id)
    out = []
    for it in items:
        b, s = balances.get(it.id), settings.get(it.id)
        qty = _d(b.qty) if b else ZERO
        if (it.is_active is False or it.merged_into_id) and qty <= 0:
            continue
        level, low, _high = store_levels.effective(s, levels.get(it.id))
        level = max(level, low)
        opening, received, issued = moved.get(it.id, (ZERO, ZERO, ZERO))
        out.append({"item_id": it.id, "code": it.item_code, "name": it.item_name, "unit": ((s.base_uom if s else it.units_of_measure) or ""),
                    "category": it.item_category or "", "make": it.make or "", "hsn": it.hsn_code or "", "rate": float(it.purchase_rate or 0),
                    "weight_per_piece_kg": float(it.weight_per_piece_kg) if it.weight_per_piece_kg is not None else None,
                    "minimum": _s(level), "opening": _s(opening), "received": _s(received), "issued": _s(issued), "stock": _s(qty),
                    "avg_rate": _s(b.avg_rate if b else 0, "0.0001"), "value": _s(b.value if b else 0, "0.01"),
                    "low": bool(level > 0 and qty <= level), "moved": it.id in moved})
    return sorted(out, key=lambda r: (r["name"].lower(), r["code"]))


# --- putting items on it ---------------------------------------------------------------------------------------------------

def _put(db, store, item_ids, who):
    have = {i for (i,) in db.query(DBStoreListItem.item_id).filter(DBStoreListItem.store_id == store.id).all()}
    for i in item_ids:
        if i not in have:
            have.add(i)
            db.add(DBStoreListItem(client_id=store.client_id, store_id=store.id, item_id=i, added_by_name=who))
    db.flush()


def set_minimum(db, store, item_id, minimum):
    """The quantity this store reorders the item at. None leaves it as it is."""
    if minimum is None:
        return
    row = db.query(DBStoreItemLevel).filter(DBStoreItemLevel.store_id == store.id, DBStoreItemLevel.item_id == item_id).first()
    if row is None:
        if not minimum:
            return
        row = DBStoreItemLevel(store_id=store.id, item_id=item_id)
        db.add(row)
    row.reorder_level, row.min_qty = minimum, minimum
    if row.max_qty is not None and _d(row.max_qty) and _d(row.max_qty) < minimum:
        row.max_qty = None
    db.flush()


def ensure_category(db, client_id, name, known=None):
    """The category as the company spells it, made if it has none of that name. Blank stays blank."""
    from app.services.item_master import ensure_default_categories
    name = " ".join((name or "").split())[:80]
    if not name:
        return ""
    if known is None:
        known = {}
    if not known:
        ensure_default_categories(db, client_id)
        known.update({(c.name or "").lower(): c.name for c in db.query(models.DBItemCategory).filter(
            models.DBItemCategory.client_id == client_id, models.DBItemCategory.parent_id.is_(None)).all()})
    if name.lower() not in known:
        db.add(models.DBItemCategory(client_id=client_id, name=name))
        db.flush()
        known[name.lower()] = name
    return known[name.lower()]


def _materials(db, client_id):
    """The company's materials as {(name, unit, make): item} and {code: item}. The same material in two stores is one item."""
    found = db.query(models.DBItem).filter(models.DBItem.client_id == client_id, models.DBItem.kind == "RM",
                                           models.DBItem.is_active.isnot(False), models.DBItem.merged_into_id.is_(None)).order_by(models.DBItem.id).all()
    by_key, by_code = {}, {}
    for it in found:
        by_key.setdefault(_key(it.item_name, it.units_of_measure, it.make), it)
        by_code[(it.item_code or "").upper()] = it
    return by_key, by_code


def _body(v, category):
    return MasterItemIn(item_name=v["name"], units_of_measure=v["unit"], item_category=category, make=v.get("make") or "", hsn_code=v.get("hsn") or "",
                        purchase_rate=v.get("rate"), weight_per_piece_kg=v.get("weight"), item_code=v.get("code") or "", kind="RM", item_type="Purchased")


def add(db, store, v, who):
    """One material put on the list: one the company has already (by name, unit and make), or a new one. Returns (item, new?)."""
    from app.services.item_master import create_master_item
    name = " ".join((v.get("name") or "").split())
    if not name:
        raise HTTPException(400, "Give the material's name.")
    if not canonical_unit(v.get("unit"), ""):
        raise HTTPException(400, "Choose the unit it is counted in.")
    by_key, _ = _materials(db, store.client_id)
    item = by_key.get(_key(name, v["unit"], v.get("make")))
    new = item is None
    if not new and item.id in listed_ids(db, store.id):
        raise HTTPException(409, "%s is already on this store's list, as %s." % (item.item_name, item.item_code))
    if new:
        item = create_master_item(db, store.client_id, _body(dict(v, name=name), ensure_category(db, store.client_id, v.get("category"))), who)
    _put(db, store, [item.id], who)
    set_minimum(db, store, item.id, v.get("minimum"))
    return item, new


def edit(db, store, item, v, who):
    """Change a material's details. Its code never changes, and its unit only while none of it has moved in any store."""
    from app.services.item_master import update_master_item
    unit = canonical_unit(v.get("unit"), "")
    if not unit:
        raise HTTPException(400, "Choose the unit it is counted in.")
    s = db.query(DBStoreItemSettings).filter(DBStoreItemSettings.item_id == item.id).first()
    counted = ((s.base_uom if s else item.units_of_measure) or "").strip()
    if unit.lower() != counted.lower():
        if db.query(DBStoreStockLedger.id).filter(DBStoreStockLedger.item_id == item.id).first():
            raise HTTPException(409, "Stock of this item is already counted in %s, so its unit cannot change." % counted)
        if s is not None:
            s.base_uom = unit
    body = _body(v, ensure_category(db, store.client_id, v.get("category")))
    fields = {k: getattr(body, k) for k in ("item_name", "units_of_measure", "item_category", "make", "hsn_code", "purchase_rate", "item_type")}
    if body.weight_per_piece_kg is not None:
        fields["weight_per_piece_kg"] = body.weight_per_piece_kg
    keep = {k: getattr(item, k) or "" for k in ("description", "specification", "preferred_supplier", "remarks", "segment")}
    if (item.description or "") == (item.item_name or ""):
        keep["description"] = ""                               # it only repeated the name, so it goes on doing so
    gst = re.match(r"^(\d+(?:\.\d+)?)", item.item_tax_type or "")
    full = MasterItemIn(**fields, **keep, shelf_life_applicable=bool(item.shelf_life_applicable), shelf_life_days=item.shelf_life_days,
                        expiry_tracking=bool(item.expiry_tracking), gst_percent=None if not gst else float(gst.group(1)))
    update_master_item(db, item, full, who)
    _put(db, store, [item.id], who)
    set_minimum(db, store, item.id, v.get("minimum"))
    return item


def remove(db, store, item):
    """Take a material off the list. One the store holds or has ever moved stays: its history is there."""
    # Every movement leaves a balance behind, if only of nothing.
    if db.query(DBStoreStockBalance.item_id).filter(DBStoreStockBalance.store_id == store.id, DBStoreStockBalance.item_id == item.id).first():
        raise HTTPException(409, "%s has come into or gone out of this store, so it stays on its list." % item.item_name)
    db.query(DBStoreItemLevel).filter(DBStoreItemLevel.store_id == store.id, DBStoreItemLevel.item_id == item.id).delete()
    db.query(DBStoreListItem).filter(DBStoreListItem.store_id == store.id, DBStoreListItem.item_id == item.id).delete()
    db.flush()


def number(v, what, errors=None, zero=True):
    """A quantity or rate as typed, or None when blank."""
    t = str(v if v is not None else "").strip().replace(",", "")
    if not t:
        return None
    try:
        n = Decimal(t)
    except InvalidOperation:
        n = None
    if n is None or not n.is_finite() or n < 0 or n > MAX_QTY or (not zero and n == 0):
        msg = "%s '%s' is not a number from 0 up." % (what, t[:20])
        if errors is None:
            raise HTTPException(400, msg)
        errors.append(msg)
        return None
    return n


# --- Excel -----------------------------------------------------------------------------------------------------------------

def workbook(db, store, template=False):
    """The list in Excel: to keep, or (template) to fill in and upload."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Items"
    heads = HEADERS if template else HEADERS[:7] + ("Opening", "Received", "Issued", "In stock", "Rate", "Value")
    ws.append(list(heads))
    for c in ws[1]:
        c.font = Font(bold=True)
    if not template:
        for r in rows(db, store):
            ws.append([r["code"], r["name"], r["unit"], r["category"], r["make"], r["hsn"], float(r["minimum"]) or None, float(r["opening"]),
                       float(r["received"]), float(r["issued"]), float(r["stock"]), float(r["avg_rate"]), float(r["value"])])
    for i, w in enumerate((14, 42, 10, 20, 16, 12, 12, 12, 12, 14, 12, 14, 16)[:len(heads)], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    if template:
        notes = wb.create_sheet("How to fill")
        for line in ("One row for each material. Material and Unit must be filled; the rest may be left blank.",
                     "Item code: leave blank and one is given. A material already in another store is taken as the same one.",
                     "Minimum: you are told when the stock falls to this.",
                     "Stock now and Rate: what is in the store today and what one unit is worth. They go into an opening stock sheet for you to check and post.",
                     "Weight of one piece (kg): only for steel counted in Nos. Without it that steel cannot be issued where a bar bending schedule is checked.",
                     "If any row is wrong nothing is saved, and every wrong row is listed."):
            notes.append([line])
        notes.column_dimensions["A"].width = 120
    else:
        foot_sheets(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_upload(content):
    """The rows of an uploaded list as [(row no, {field: text})]. The headings may be in any order, on one of the first rows."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, read_only=True, keep_links=False)
        ws = wb.worksheets[0]
        raw = [r for _, r in zip(range(MAX_ROWS + 20), ws.iter_rows(values_only=True))]
    except Exception:
        raise HTTPException(400, "That file could not be read. Upload an Excel file (.xlsx).") from None
    names = {a: f for f, many in ALIASES.items() for a in many}
    for at, row in enumerate(raw[:15]):
        cols = {}
        for i, v in enumerate(row):
            f = names.get(" ".join(str(v or "").split()).lower().rstrip(" *"))
            if f and f not in cols.values():
                cols[i] = f
        if {"name", "unit"} <= set(cols.values()):
            out = []
            for n, r in enumerate(raw[at + 1:], at + 2):
                v = {f: (" ".join(str(r[i]).split()) if i < len(r) and r[i] is not None else "") for i, f in cols.items()}
                if any(v.values()):
                    out.append((n, v))
            if len(out) > MAX_ROWS:
                raise HTTPException(400, "That is more than %d materials in one sheet. Upload it in parts." % MAX_ROWS)
            return out
    raise HTTPException(400, "The sheet needs the headings Material and Unit. Download the template to see them.")


def new_material(db, client_id, v, code, category, who):
    """A material of the company, not added to the session yet. A name too long for its box is cut there and kept whole in the description."""
    from app.services.item_master import CATEGORY_BY_KIND, dup_key
    name = v["name"]
    short = name if len(name) <= 200 else name[:200].rsplit(" ", 1)[0].rstrip(" ,.-/")
    fields = {"item_name": short, "units_of_measure": v["unit"], "make": v.get("make") or "", "specification": ""}
    return models.DBItem(client_id=client_id, kind="RM", item_code=code, description=name, item_type="Purchased", category=CATEGORY_BY_KIND["RM"],
                         sub_category="RM", item_category=category, hsn_code=v.get("hsn") or "", purchase_rate=float(v.get("rate") or 0),
                         weight_per_piece_kg=v.get("weight"), is_active=True, dup_key=dup_key(client_id, "RM", fields),
                         created_by_name=who, updated_by_name=who, **fields)


def upload(db, store, content, who):
    """Put a sheet of materials on the list: all of it, or none of it and what is wrong with each row.
    Returns {added, already, created, repeated, weigh, opening: [{item_id, qty, rate, uom}]}; the caller makes the opening
    stock of the last. A material on more than one row is taken once (`repeated`), unless the rows give different stock. Steel
    counted in pieces with no weight comes in and is listed in `weigh`: until it has one it cannot be issued past the BBS check."""
    from app.services import steel_allowance as steel
    from app.services.item_master import clean_code
    given = read_upload(content)
    if not given:
        raise HTTPException(400, "There is no material on that sheet.")
    by_key, by_code = _materials(db, store.client_id)
    on = listed_ids(db, store.id)
    moved = {i for (i,) in db.query(DBStoreStockLedger.item_id).filter(DBStoreStockLedger.store_id == store.id).distinct().all()}
    codes_taken = {c.upper() for (c,) in db.query(models.DBItem.item_code).all() if c}
    problems, plan, seen, repeated, weigh = [], [], {}, 0, []
    for n, v in given:
        bad = []
        name, unit = v.get("name", ""), canonical_unit(v.get("unit"), "") if v.get("unit") else ""
        if not name:
            bad.append("the material's name is blank.")
        if not unit:
            bad.append("the unit '%s' is not one this app knows." % v["unit"][:20] if v.get("unit") else "the unit is blank.")
        minimum = number(v.get("minimum"), "Minimum", bad)
        stock = number(v.get("stock"), "Stock now", bad)
        rate = number(v.get("rate"), "Rate", bad)
        weight = number(v.get("weight"), "Weight of one piece", bad, zero=False)
        code = ""
        try:
            code = clean_code(v.get("code"))
        except HTTPException as exc:
            bad.append(str(exc.detail))
        if stock and rate is None:
            bad.append("give the rate of what is in stock.")
        item = by_code.get(code) if code else None
        if item is None and name and unit:
            item = by_key.get(_key(name, unit, v.get("make")))
        elif item is not None and name and unit and _key(item.item_name, item.units_of_measure)[:2] != _key(name, unit)[:2]:
            bad.append("code %s is already %s (%s)." % (code, item.item_name, item.units_of_measure))
        if item is None and code and code in codes_taken and not bad:
            bad.append("code %s is already used by another item. Leave it blank to be given one." % code)
        same = item.id if item is not None else _key(name, unit, v.get("make"))
        if not bad and same in seen:
            if not stock and not (code and item is None and ("code", code) in seen):
                repeated += 1
                continue
            bad.append("the same material as row %d, with stock of its own. Give the stock once." % seen[same])
        if not bad and code and item is None and ("code", code) in seen:
            bad.append("the same code as row %d." % seen[("code", code)])
        seen.setdefault(same, n)
        seen.setdefault(("code", code), n)
        if not bad and stock and item is not None and item.id in moved:
            bad.append("%s already has stock in this store's books. Use Count Stock to correct it." % item.item_name)
        if not bad and item is None:
            probe = models.DBItem(kind="RM", item_name=name, description=name, segment="", category="", item_category=v.get("category", ""))
            if steel.is_steel(probe) and steel.is_piece_unit(unit):
                if weight is None:
                    weigh.append(name)
            else:
                weight = None
        if bad:
            problems += ["Row %d: %s" % (n, b) for b in bad]
        else:
            plan.append({"item": item, "name": name, "unit": unit, "code": code, "category": v.get("category", ""), "make": v.get("make", "")[:80],
                         "hsn": v.get("hsn", "")[:20], "minimum": minimum, "stock": stock, "rate": rate, "weight": weight})
    if problems:
        more = ["... and %d more." % (len(problems) - 30)] if len(problems) > 30 else []
        raise HTTPException(400, "\n".join(["Nothing was saved. Correct these rows and upload the sheet again:"] + problems[:30] + more))
    fresh = [p for p in plan if p["item"] is None]
    codes = iter(issue_item_codes(db, len([p for p in fresh if not p["code"]]), codes_taken | {p["code"] for p in fresh if p["code"]}))
    known = {}
    for p in fresh:
        p["item"] = new_material(db, store.client_id, p, p["code"] or next(codes), ensure_category(db, store.client_id, p["category"], known), who)
        db.add(p["item"])
    db.flush()
    added = [p for p in plan if p["item"].id not in on]
    _put(db, store, [p["item"].id for p in plan], who)
    for p in plan:
        set_minimum(db, store, p["item"].id, p["minimum"])
    units = {s.item_id: s.base_uom for s in _all(db, DBStoreItemSettings, DBStoreItemSettings.item_id, [p["item"].id for p in plan if p["stock"]])}
    return {"added": len(added), "already": len(plan) - len(added), "created": len(fresh), "repeated": repeated, "weigh": weigh[:50],
            "opening": [{"item_id": p["item"].id, "qty": str(p["stock"]), "rate": str(p["rate"]), "uom": units.get(p["item"].id) or p["item"].units_of_measure}
                        for p in plan if p["stock"]]}
