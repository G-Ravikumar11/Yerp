"""The budget filled in Excel and uploaded back - the sheet the Budgeting page's Excel button gives.

Somebody without a steady connection downloads the budget, fills our cost per unit for the lines still to be budgeted, and
the Master uploads it. The rules, so the upload can never make a mess:

* Each row is found in the BOQ by its item number, description, unit, quantity and rate (the sheet carries no ids). Lines
  alike in all five are told apart by their order alone, so they are filled only when every one of them is in the sheet and
  the sheet is still in the BOQ's order. A row that could be more than one line is refused, never guessed.
* Only a line not budgeted in the app is filled. A line already budgeted is left exactly as it is, even if the sheet shows
  other figures for it - what was done in the app is never overwritten or entered a second time.
* A row with no cost in it is left for later; nothing is made for it.
* A figure that is not a number, or is below zero, or a row whose line is not in the BOQ, is listed and skipped.
* Uploading the same sheet twice adds nothing the second time: by then every line it filled is budgeted.

The upload is looked at first (preview) and saved only on the Master's word (commit), checked again at that moment against
the budget as it then stands.
"""
import io
import math
import re
from datetime import datetime

import openpyxl
from fastapi import HTTPException

from app import models
from app.core.currency import money
from app.services.boq import boq_lines_of_job
from app.services.budgeting import KIND_LABEL, replace_items, unit_costs

MAX_ROWS = 20000
KINDS = ("MATERIAL", "LABOUR", "OTHER")
# The sheet's headings, squeezed to letters and digits: what each figure is in it.
PER_UNIT = {"MATERIAL": "materialperunit", "LABOUR": "labourperunit", "OTHER": "plantotherperunit"}
AMOUNT = {"MATERIAL": "material", "LABOUR": "labour", "OTHER": "plantother"}


def _head(v):
    return re.sub(r"[^a-z0-9]", "", str(v or "").lower())


def _words(v):
    """A description as compared: case, spacing and line breaks do not count."""
    return " ".join(str(v or "").split()).lower()


def _no(v):
    """An item number as compared. Excel may have turned "2.10" into the number 2.1, so a number is read as it shows."""
    if v is None:
        return ""
    if isinstance(v, float):
        v = ("%f" % v).rstrip("0").rstrip(".")
    return str(v).strip().lower()


def _number(v):
    """A cell as a figure: empty is None; "1,250.50" and "Rs 1250" are read; anything else is an error (ValueError)."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError
    if isinstance(v, (int, float)):
        return _sane(float(v))
    s = str(v).strip().replace(",", "").replace("₹", "")
    s = re.sub(r"^(rs\.?|inr)\s*", "", s, flags=re.I)
    if s in ("", "-"):
        return None
    return _sane(float(s))


def _sane(v):
    if not math.isfinite(v) or abs(v) > 1e9:
        raise ValueError
    return v


def _same(a, b):
    """A quantity or rate in the sheet against the BOQ's, as the sheet shows it (two decimals)."""
    try:
        return abs((_number(a) or 0.0) - money(b)) < 0.006
    except ValueError:
        return False


def read_rows(content: bytes):
    """The table out of the workbook: [{row, item_no, description, quantity, per_unit{kind}, amount{kind}}]. The heading row is
    the first with all the headings a row is found and costed by; the table ends at the Total row."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True, keep_links=False)
    except Exception:
        raise HTTPException(400, "That file could not be read. Upload the .xlsx downloaded from this page, filled in.")
    ws = wb.worksheets[0]
    need = {"item", "description", "unit", "quantity", "boqrate"} | set(PER_UNIT.values())
    cols, out = None, []
    for n, r in enumerate(ws.iter_rows(values_only=True), 1):
        if n > MAX_ROWS:
            raise HTTPException(400, "That sheet has more than %d rows." % MAX_ROWS)
        if cols is None:
            heads = [_head(c) for c in r]
            if need <= set(heads):
                cols = {h: heads.index(h) for h in heads if h}
            continue
        cell = lambda h: r[cols[h]] if h in cols and cols[h] < len(r) else None
        if not any(c not in (None, "") for c in r):
            continue
        if _head(cell("item")) == "total" and not cell("description"):
            break
        out.append({"row": n, "item_no": cell("item"), "description": cell("description"), "quantity": cell("quantity"),
                    "unit": cell("unit"), "rate": cell("boqrate"),
                    "per_unit": {k: cell(PER_UNIT[k]) for k in KINDS}, "amount": {k: cell(AMOUNT[k]) for k in KINDS}})
    wb.close()
    if cols is None:
        raise HTTPException(400, "This is not the budget sheet: the headings Item, Description, Unit, Quantity, BOQ rate and the three per unit were not all found. "
                                 "Download the Excel from this page, fill it and upload that.")
    return out


def _budgeted_keys(db, client_id, job_id):
    return {k for (k,) in db.query(models.DBBoqBudgetItem.boq_key).filter(
        models.DBBoqBudgetItem.client_id == client_id, models.DBBoqBudgetItem.job_id == job_id).distinct()}


def match(rows, lines):
    """Which BOQ line each row is: (line of each row, why not for the rows that are none)."""
    place = {l.key: n for n, l in enumerate(lines)}
    found, why = {}, {}

    def alike(r, l):
        return _words(r["unit"]) == _words(l.uom) and _same(r["quantity"], l.quantity) and _same(r["rate"], l.rate)

    by_both, by_words = {}, {}
    for l in lines:
        by_both.setdefault((_no(l.item_no), _words(l.description)), []).append(l)
        by_words.setdefault(_words(l.description), []).append(l)
    groups = {}
    for n, r in enumerate(rows):
        known = by_both.get((_no(r["item_no"]), _words(r["description"])), [])
        # Excel may have turned the number 2.10 into 2.1: then the words, unit, quantity and rate say which it is.
        can = [l for l in known or by_words.get(_words(r["description"]), []) if alike(r, l)]
        if not can and len(known) == 1 and _words(r["unit"]) == _words(known[0].uom):
            can = known                                     # its quantity or rate was revised since the download
        if can:
            groups.setdefault(tuple(l.key for l in can), []).append(n)
        else:
            why[n] = ("The unit, quantity or rate is not what the BOQ has now. Download the sheet again and fill this line in it."
                      if known else "This line is not in the project's BOQ now.")
    by_key = {l.key: l for l in lines}
    several = []
    for keys, at in groups.items():
        if len(keys) == 1 and len(at) == 1:
            found[at[0]] = by_key[keys[0]]
        elif len(keys) == 1:
            why.update({n: "This line is in the sheet more than once." for n in at})
        else:
            several.append((keys, at))
    sure = [place[found[n].key] for n in sorted(found)]
    in_order = sure == sorted(sure)
    for keys, at in several:
        if len(keys) == len(at) and in_order:
            found.update({n: by_key[k] for n, k in zip(sorted(at), keys)})
        else:
            why.update({n: "The BOQ has %d lines exactly like this one and the sheet's rows were deleted, added or sorted, so which "
                           "is which cannot be told. Budget this line on the page." % len(keys) for n in at})
    # One line, one row - whichever way each was found.
    owners = {}
    for n, l in found.items():
        owners.setdefault(l.key, []).append(n)
    for at in owners.values():
        if len(at) > 1:
            for n in at:
                found.pop(n)
                why[n] = "This line is in the sheet more than once."
    return found, why


def _unit_cost(r, line):
    """The row's cost per unit of each kind: the per unit figure, else the whole line's amount worked back. ValueError says
    what is wrong with it."""
    try:
        per_unit = {k: _number(r["per_unit"][k]) or 0.0 for k in KINDS}
        amount = {k: _number(r["amount"][k]) or 0.0 for k in KINDS}
    except (TypeError, ValueError):
        raise ValueError("A cost is not a number. Type figures only, like 1250.50.")
    if any(v < 0 for v in list(per_unit.values()) + list(amount.values())):
        raise ValueError("A cost is below zero.")
    out = {}
    for k in KINDS:
        out[k] = per_unit[k]
        if not amount[k] or line is None:
            continue
        qty = line.quantity or 0.0
        same_qty = bool(qty) and _same(r["quantity"], qty)
        if not per_unit[k]:
            if not same_qty:
                raise ValueError("%s is filled for the whole line, but its quantity is not the BOQ's. Fill it per unit." % KIND_LABEL[k])
            out[k] = amount[k] / qty
        elif same_qty and abs(per_unit[k] * qty - amount[k]) > max(1.0, 0.005 * amount[k]):
            raise ValueError("%s per unit and %s for the whole line do not agree. Clear one of them." % (KIND_LABEL[k], KIND_LABEL[k].lower()))
    return out


def _filled(r):
    return any(v not in (None, "", 0) for v in list(r["per_unit"].values()) + list(r["amount"].values()))


def plan(db, client_id, job, content: bytes):
    """What the upload would do, row by row, saving nothing."""
    rows = read_rows(content)
    lines = boq_lines_of_job(db, client_id, job.id)
    budgeted = _budgeted_keys(db, client_id, job.id)
    in_app = unit_costs(db, client_id, job.id)
    # Every row finds its line before any figure is read, so a bad figure never hands its line to the next row.
    found, why = match(rows, lines)
    out = []
    for n, r in enumerate(rows):
        line = found.get(n)
        if line is None and not _filled(r):
            continue                                       # nothing to put in, so nothing to find
        label = ("%s %s" % (_no(r["item_no"]), " ".join(str(r["description"] or "").split())[:80])).strip()
        entry = {"row": r["row"], "item": label, "key": line.key if line else "", "status": "", "message": "", "unit": {k: 0.0 for k in KINDS}}
        out.append(entry)
        try:
            unit, wrong = _unit_cost(r, line), ""
        except ValueError as e:
            unit, wrong = {k: 0.0 for k in KINDS}, str(e)
        entry["unit"] = {k: round(v, 4) for k, v in unit.items()}
        if line is None:
            entry.update(status="error", message=why[n])
        elif line.key in budgeted:
            have = in_app.get(line.key) or {}
            differs = bool(wrong) or (any(unit.values()) and any(abs(unit[k] - (have.get(k) or 0)) > 0.01 for k in KINDS))
            entry.update(status="kept", message="Already budgeted in the app - left as it is." + (
                " The sheet has other figures for it; change it on the page if they are right." if differs else ""))
        elif wrong:
            entry.update(status="error", message=wrong)
        elif not any(entry["unit"].values()):
            entry.update(status="empty", message="No cost filled - left for later.")
        else:
            entry.update(status="add", uom=line.uom or "", message="Will be added: " + ", ".join(
                "%s %s" % (KIND_LABEL[k].lower(), ("%.4f" % unit[k]).rstrip("0").rstrip(".")) for k in KINDS if entry["unit"][k])
                + " per %s" % (line.uom or "unit"))
    counts = {s: len([e for e in out if e["status"] == s]) for s in ("add", "kept", "empty", "error")}
    return {"rows": out, "counts": counts, "lines": len(lines), "budgeted_before": len(budgeted)}


def commit(db, client_id, job, content: bytes, who):
    """Add the lines the plan says to add, checked against the budget as it stands now. Returns the plan with what was done."""
    from app.services import budget_approval
    budget_approval.open_to_change(db, client_id, job)
    p = plan(db, client_id, job, content)
    added = 0
    for e in p["rows"]:
        if e["status"] != "add":
            continue
        items = [{"kind": k, "description": "%s (from the Excel budget)" % KIND_LABEL[k], "uom": e.get("uom", ""),
                  "coefficient": 1, "rate": e["unit"][k], "wastage_percent": 0} for k in KINDS if e["unit"][k]]
        replace_items(db, client_id, job.id, e["key"], items, who)
        added += 1
    if added:
        budget_approval.changed(db, client_id, job, who)
    p["added"] = added
    p["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return p
