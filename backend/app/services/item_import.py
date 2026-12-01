"""Bringing items in from a sheet: every row is read, checked and sorted into New, Update, Duplicate or Error before anything is saved."""
import re

from fastapi import HTTPException

from app import models
from app.core.currency import unit_rate
from app.core.sheets import HINT_PHRASES
from app.core.units import BOQ_ITEM_TYPES, UNITS_OF_MEASURE, canonical_unit
from app.schemas.item_master import MasterItemIn
from app.services import item_master as im
from app.services.store_levels import item_reorder_levels, set_item_reorder_level

MAX_ROWS = 5000

# The columns of the template, in order, and the names a sheet might use for each. Matched by name, so a sheet may
# reorder them, leave some out or call them what its own desk calls them.
TEMPLATE_HEADERS = ["Item code", "Item name", "What is it?", "Category", "Subcategory", "Unit", "Grade or specification", "Usual purchase rate",
                    "Usual selling rate", "GST %", "HSN / SAC", "Item type", "Usual supplier", "Minimum stock", "Description", "Remarks",
                    "Make", "Segment"]
TEMPLATE_SAMPLE = [
    ["", "Cement - OPC 53 grade", "Material", "Cement", "", "Bags", "OPC 53 grade, 50 kg bag", 415, "", 18, "2523", "Purchased", "", 200, "", "",
     "UltraTech", ""],
    ["PCC-M15", "PCC M15 in foundation", "Work item", "Concrete (PCC / RCC)", "", "cum", "M15", "", "", 18, "", "Work", "", "", "", "", "", ""],
]
ALIASES = {
    "item_code": ["itemcode", "code", "materialcode", "sku", "erpcode", "itemno", "productcode"],
    "item_name": ["itemname", "name", "material", "materialname", "particulars", "product", "productname", "item"],
    "kind": ["whatisit", "kind", "itemkind", "materialorwork"],
    "item_category": ["category", "itemcategory", "maincategory", "group"],
    "item_subcategory": ["subcategory", "subcat", "itemsubcategory", "subgroup"],
    "units_of_measure": ["unit", "uom", "units", "unitofmeasure", "unitsofmeasure", "measure"],
    "specification": ["gradeorspecification", "specification", "grade", "materialgrade", "spec"],
    "purchase_rate": ["usualpurchaserate", "purchaserate", "buyingrate", "purchaseprice", "costrate", "cost"],
    "selling_rate": ["usualsellingrate", "sellingrate", "salesrate", "saleprice", "rate", "price"],
    "gst_percent": ["gst", "gstrate", "gstpercent", "taxrate", "tax", "taxpercent", "itemtaxtype", "taxtype", "itemtax"],
    "hsn_code": ["hsnsac", "hsn", "hsncode", "sac"],
    "item_type": ["itemtype", "type"],
    "preferred_supplier": ["usualsupplier", "preferredsupplier", "supplier", "vendor"],
    "reorder_level": ["minimumstock", "minimumstocklevel", "minstock", "reorderlevel", "reorder"],
    "description": ["description", "desc", "longdescription", "details"],
    "remarks": ["remarks", "notes", "note", "comments"],
    "make": ["make", "brand", "makebrand", "brandname", "manufacturer"],
    "segment": ["segment", "division", "businesssegment", "businessunit"],
}
FIELDS = list(ALIASES)
# What a sheet row, once read, is compared and saved as, field by field.
COMPARE = {"item_name": "item_name", "description": "description", "units_of_measure": "units_of_measure", "item_category": "item_category",
           "item_subcategory": "item_subcategory", "item_type": "item_type", "specification": "specification", "hsn_code": "hsn_code",
           "preferred_supplier": "preferred_supplier", "remarks": "remarks", "make": "make", "segment": "segment"}
# The old ERP's item list says what an item is in its Category column (RAW MATERIAL / FINISHED GOOD) and again in
# Sub Category (RM / FG). That is this master's "What is it?", not a category of work: read it as that.
KIND_WORDS = {"raw material": "RM", "raw materials": "RM", "rm": "RM", "material": "RM", "materials": "RM",
              "finished good": "FG", "finished goods": "FG", "fg": "FG"}
# Cells a template leaves holding its own prompt ("Make List", "Please Select Option From Dropdown"): nothing was chosen.
PLACEHOLDERS = {"make list", "select", "-select-", "--select--", "na", "n/a", "none", "nil"}
PROMPTED = ("kind", "item_category", "item_subcategory", "units_of_measure", "item_type", "gst_percent", "hsn_code", "make", "segment",
            "preferred_supplier")


def _money(text, label, problems):
    t = re.sub(r"[₹,\s]|rs\.?", "", (text or "").lower())
    if not t:
        return ""
    try:
        v = float(t)
    except ValueError:
        problems.append("%s '%s' is not a number." % (label, text))
        return text
    if v < 0 or v > 1e9:
        problems.append("%s must be 0 or more." % label)
        return text
    return ("%g" % v)


def _kind(text):
    t = (text or "").strip().lower()
    if not t:
        return "FG"
    if t in ("rm", "m") or "material" in t or "raw" in t or "store" in t:
        return "RM"
    if t in ("fg", "w") or "work" in t or "finished" in t or "boq" in t:
        return "FG"
    return ""


def clean_values(db, client_id, raw, categories):
    """One row's values, tidied and checked: (values as text for the screen, problems as sentences)."""
    problems = []
    v = {k: re.sub(r"\s+", " ", str(raw.get(k) or "")).strip() for k in FIELDS}
    v["description"] = str(raw.get("description") or "").strip()          # a description keeps its own line breaks
    v["remarks"] = str(raw.get("remarks") or "").strip()
    for field in PROMPTED:
        if v[field].lower() in PLACEHOLDERS or HINT_PHRASES.search(v[field]):
            v[field] = ""
    # The old ERP's "RAW MATERIAL / RM" in the category columns is what the item is, unless the business really has a
    # category by that name.
    said = ""
    for field in ("item_category", "item_subcategory"):
        word = v[field].lower()
        if word in KIND_WORDS and not (field == "item_category" and word in categories):
            said = said or KIND_WORDS[word]
            v[field] = ""
    if said and not v["kind"]:
        v["kind"] = "Material" if said == "RM" else "Work item"
    v["item_code"] = v["item_code"].upper()
    if v["item_code"] and " " in v["item_code"]:
        problems.append("The code has a space in it. Use letters, numbers and - _ / . only.")
    elif v["item_code"]:
        try:
            im.clean_code(v["item_code"])
        except HTTPException as exc:
            problems.append(exc.detail)
    if not v["item_name"]:
        problems.append("The item has no name.")
    kind = _kind(v["kind"])
    if not kind:
        problems.append("'%s' is not Material or Work item." % v["kind"])
    v["kind"] = kind or v["kind"]
    if not v["units_of_measure"]:
        problems.append("The unit is missing. Use one of: %s." % ", ".join(UNITS_OF_MEASURE))
    else:
        unit = canonical_unit(v["units_of_measure"], default="")
        if unit:
            v["units_of_measure"] = unit
        else:
            problems.append("'%s' is not a unit this app knows. Use one of: %s." % (v["units_of_measure"], ", ".join(UNITS_OF_MEASURE)))
    if v["item_type"]:
        match = next((t for t in BOQ_ITEM_TYPES if t.lower() == v["item_type"].lower()), "")
        if match:
            v["item_type"] = match
        else:
            problems.append("'%s' is not an item type. Use one of: %s." % (v["item_type"], ", ".join(BOQ_ITEM_TYPES)))
    elif kind:
        v["item_type"] = "Purchased" if kind == "RM" else "Work"
    cat = v["item_category"]
    if cat:
        # A category (or subcategory) the business has not set up yet is added with the import, not refused: a migrated list
        # brings its own categories, and setting up dozens by hand first was the whole of the work.
        if len(cat) > 60:
            problems.append("The category '%s...' is too long. Keep it to 60 characters." % cat[:30])
        found = categories.get(cat.lower())
        if found:
            v["item_category"] = found["name"]
            if v["item_subcategory"]:
                v["item_subcategory"] = found["subs"].get(v["item_subcategory"].lower(), v["item_subcategory"])
        if len(v["item_subcategory"]) > 60:
            problems.append("The subcategory '%s...' is too long. Keep it to 60 characters." % v["item_subcategory"][:30])
    elif v["item_subcategory"]:
        problems.append("A subcategory needs its category.")
    v["purchase_rate"] = _money(v["purchase_rate"], "The purchase rate", problems)
    v["selling_rate"] = _money(v["selling_rate"], "The selling rate", problems)
    v["reorder_level"] = _money(v["reorder_level"], "The minimum stock", problems)
    if v["gst_percent"]:
        t = v["gst_percent"].replace("%", "").strip()
        try:
            g = float(t)
            g = g * 100 if 0 < g < 1 else g
        except ValueError:
            g = None
        if g is None or g not in im.ALLOWED_GST:
            problems.append("GST '%s' is not one of 0, 5, 12, 18 or 28." % v["gst_percent"])
        else:
            v["gst_percent"] = "%g" % g
    return v, problems


def category_map(db, client_id):
    im.ensure_default_categories(db, client_id)
    rows = db.query(models.DBItemCategory).filter(models.DBItemCategory.client_id == client_id).all()
    out = {}
    for r in rows:
        if not r.parent_id:
            out[r.name.lower()] = {"id": r.id, "name": r.name, "subs": {}}
    by_id = {c["id"]: c for c in out.values()}
    for r in rows:
        if r.parent_id in by_id:
            by_id[r.parent_id]["subs"][r.name.lower()] = r.name
    return out


def _name_key(text):
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split())


def _changes(item, v, level=0):
    """What the sheet would change on an item that already exists: only what it actually says, and only where it differs.
    `level` is the item's one reorder level (the Store Hub's), which the sheet's minimum stock is compared with."""
    out = []
    for field in COMPARE:
        new = v.get(field, "")
        if new and (getattr(item, field, "") or "") != new:
            out.append(field)
    for field in ("purchase_rate", "selling_rate"):
        new = v.get(field, "")
        if new != "" and unit_rate(getattr(item, field, 0) or 0) != unit_rate(float(new)):
            out.append(field)
    if v.get("reorder_level", "") != "" and item.kind == "RM" and round(float(level), 3) != round(float(v["reorder_level"]), 3):
        out.append("reorder_level")
    if v.get("gst_percent") != "" and (item.item_tax_type or "") != "%s%%" % v["gst_percent"]:
        out.append("gst_percent")
    return out


def classify(db, client_id, entries):
    """Sort entries ({line, values, action}) into New / Update / Duplicate / Error, each with its reason.

    Reads the database once for the whole list. Nothing is written: this is what the preview shows and what a commit
    re-runs, so a row's status is never taken on trust from the screen."""
    categories = category_map(db, client_id)
    codes = {(e["values"].get("item_code") or "").strip().upper() for e in entries} - {""}
    existing, elsewhere = {}, set()
    if codes:
        for i in db.query(models.DBItem).filter(models.DBItem.item_code.in_(list(codes))).all():
            if i.client_id == client_id:
                existing[i.item_code] = i
            else:
                elsewhere.add(i.item_code)
    levels = item_reorder_levels(db, list(existing.values()))
    by_name = {}
    for i in db.query(models.DBItem.id, models.DBItem.item_code, models.DBItem.item_name).filter(models.DBItem.client_id == client_id).all():
        by_name.setdefault(_name_key(i.item_name), i)
    seen_code, seen_name, out = {}, {}, []
    for e in entries:
        v, problems = clean_values(db, client_id, e["values"], categories)
        code, line = v["item_code"], e["line"]
        chosen = e.get("action")
        row = {"line": line, "values": v, "status": "New", "reason": "", "changes": [], "existing_id": None, "kind_of_duplicate": "",
               "action": chosen or "import"}
        if problems:
            row.update(status="Error", reason=" ".join(problems), action="skip")
        elif code and code in seen_code:
            row.update(status="Duplicate", reason="Line %d has the same code. This repeat is left out." % seen_code[code], kind_of_duplicate="code_in_file", action="skip")
        elif code and code in elsewhere:
            row.update(status="Error", reason="This code is already used by another item. Use a different code.", action="skip")
        elif code and code in existing:
            item = existing[code]
            changes = _changes(item, v, levels.get(item.id, (0, ""))[0])
            row["existing_id"] = item.id
            if changes:
                row.update(status="Update", changes=changes, reason="Already in the master as '%s'. Changes: %s." % (item.item_name, ", ".join(c.replace("_", " ") for c in changes)))
            else:
                row.update(status="Duplicate", reason="Already in the master as '%s' with the same details." % item.item_name, kind_of_duplicate="unchanged", action="skip")
        elif not code and _name_key(v["item_name"]) in by_name:
            twin = by_name[_name_key(v["item_name"])]
            row.update(status="Duplicate", kind_of_duplicate="same_name", action=chosen or "skip",
                       reason="Same name as '%s' (code %s). Skip it, or give it a code of its own to add it as a new item." % (twin.item_name, twin.item_code))
        elif not code and _name_key(v["item_name"]) in seen_name:
            row.update(status="Duplicate", kind_of_duplicate="code_in_file", action="skip",
                       reason="Line %d has the same name. This repeat is left out." % seen_name[_name_key(v["item_name"])])
        else:
            row["reason"] = "Will be given the next free code." if not code else "A new item."
        adds = new_categories(categories, v) if row["status"] in ("New", "Update") else []
        if adds:
            row["reason"] = (row["reason"] + " " + " ".join("New subcategory '%s' under %s will be added." % (b, a) if b else
                                                           "New category '%s' will be added." % a for a, b in adds)).strip()
        if row["status"] not in ("Error",) and row["kind_of_duplicate"] != "code_in_file":
            if code:
                seen_code.setdefault(code, line)
            seen_name.setdefault(_name_key(v["item_name"]), line)
        out.append(row)
    return out


def new_categories(categories, v):
    """What this row's category and subcategory would add to the business's list: [(category, subcategory or '')]."""
    cat, sub = v.get("item_category") or "", v.get("item_subcategory") or ""
    if not cat:
        return []
    found = categories.get(cat.lower())
    out = [] if found else [(cat, "")]
    if sub and not (found and sub.lower() in found["subs"]):
        out.append((cat, sub))
    return out


def add_categories(db, client_id, categories, v):
    """Set up the row's category and subcategory if the business does not have them yet (kept in `categories` as they are made)."""
    for cat, sub in new_categories(categories, v):
        if not sub:
            row = models.DBItemCategory(client_id=client_id, name=cat)
            db.add(row)
            db.flush()
            categories[cat.lower()] = {"id": row.id, "name": cat, "subs": {}}
        else:
            parent = categories[cat.lower()]
            db.add(models.DBItemCategory(client_id=client_id, name=sub, parent_id=parent["id"]))
            db.flush()
            parent["subs"][sub.lower()] = sub


def summarise(rows):
    s = {"total": len(rows), "new": 0, "update": 0, "duplicate": 0, "error": 0}
    for r in rows:
        s[r["status"].lower()] += 1
    return s


def read_rows(header, body):
    """Entries from a read sheet. The first row the sheet gives is its header; rows with nothing in any known column are dropped."""
    from app.core.sheets import map_headers_with, mapping_report, rows_from
    mapping, unmapped = map_headers_with(header, ALIASES)
    if "item_name" not in mapping.values():
        raise HTTPException(400, "No item name column found. Expected a column headed 'Item name' (or 'Name', 'Material', 'Particulars'). Download the template for the layout.")
    rows = rows_from(header, body, mapping)
    if len(rows) > MAX_ROWS:
        raise HTTPException(400, "That sheet has %d rows. Split it into parts of %d or fewer." % (len(rows), MAX_ROWS))
    return [{"line": r["_line"], "values": {k: r.get(k, "") for k in FIELDS}} for r in rows], mapping_report(header, mapping), unmapped


def apply_update(db, item, v, who):
    """Change only what the sheet actually says: a blank cell never wipes what the master already holds."""
    for field in COMPARE:
        if v.get(field):
            setattr(item, field, v[field])
    if v.get("purchase_rate") != "":
        item.purchase_rate = unit_rate(float(v["purchase_rate"]))
    if v.get("selling_rate") != "":
        item.selling_rate = unit_rate(float(v["selling_rate"]))
    if v.get("reorder_level") != "":
        set_item_reorder_level(db, item, v["reorder_level"])             # the one level, the Store Hub's
    if v.get("gst_percent") != "":
        item.item_tax_type = "%s%%" % v["gst_percent"]
    from app.services import steel_allowance as steel
    if not steel.is_piece_unit(item.units_of_measure):
        item.weight_per_piece_kg = None                       # not counted in numbers: no obsolete weight per piece kept
    item.updated_by_name, item.updated_at = who, im.now()


def _piece_weight_refusal(item, v):
    """A sheet that moves a steel item to Numbers cannot say what one piece weighs: refused for that row, with why, rather than leaving steel that cannot be weighed."""
    from app.services import steel_allowance as steel
    if v.get("units_of_measure") and steel.is_steel(item) and steel.is_piece_unit(v["units_of_measure"]) and steel.piece_weight(item) is None:
        return "'%s' is steel and would be counted in Numbers, which needs its weight per piece: set the weight of one piece in Store > Items & Stock first." % item.item_name
    return ""


def new_item_body(v):
    num = lambda t: float(t) if t != "" else None
    return MasterItemIn(item_code=v["item_code"], item_name=v["item_name"], description=v["description"], kind=v["kind"],
                        item_category=v["item_category"], item_subcategory=v["item_subcategory"], item_type=v["item_type"],
                        units_of_measure=v["units_of_measure"], specification=v["specification"], purchase_rate=num(v["purchase_rate"]),
                        selling_rate=num(v["selling_rate"]), hsn_code=v["hsn_code"], gst_percent=num(v["gst_percent"]),
                        preferred_supplier=v["preferred_supplier"], reorder_level=num(v["reorder_level"]), remarks=v["remarks"],
                        make=v["make"], segment=v["segment"])


def commit(db, client_id, entries, who):
    """Save what the person chose to import, after checking every row again. All the good rows go in together or none do.

    Returns {created, updated, skipped, errors}; a row that is skipped or fails is listed with the reason."""
    rows = classify(db, client_id, entries)
    categories = category_map(db, client_id)
    created = updated = skipped = 0
    problems = []
    taken = set()
    for r in rows:
        v, line = r["values"], r["line"]
        wants = r["action"] == "import"
        if not wants:
            skipped += 1
            problems.append({"line": line, "code": v["item_code"], "name": v["item_name"], "reason": "Skipped. " + r["reason"] if r["status"] != "Error" else r["reason"]})
            continue
        if r["status"] == "Error" or r["kind_of_duplicate"] in ("code_in_file", "unchanged"):
            skipped += 1
            problems.append({"line": line, "code": v["item_code"], "name": v["item_name"], "reason": r["reason"]})
            continue
        if r["status"] == "Update":
            item = db.query(models.DBItem).get(r["existing_id"])
            why = _piece_weight_refusal(item, v)
            if why:
                skipped += 1
                problems.append({"line": line, "code": v["item_code"], "name": v["item_name"], "reason": why})
                continue
            add_categories(db, client_id, categories, v)
            apply_update(db, item, v, who)
            updated += 1
            continue
        try:
            add_categories(db, client_id, categories, v)
            item = im.create_master_item(db, client_id, new_item_body(v), who, taken)
            taken.add(item.item_code)
            created += 1
        except HTTPException as exc:
            skipped += 1
            problems.append({"line": line, "code": v["item_code"], "name": v["item_name"], "reason": str(exc.detail)})
    return {"created": created, "updated": updated, "skipped": skipped, "errors": problems}
