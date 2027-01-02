"""The rules and workings behind the boq endpoints."""
import json
import re
import uuid
from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import and_, func, or_

from app import models

from app.constants.approvals import GONE_STATUSES
from app.constants.boq import BOQ_KINDS, BOQ_NOT_LIVE, BOQ_PRICED, BV_TRANSITIONS, boq_grade
from app.core.currency import money, qty3, unit_rate
from app.core.naming import short_name
from app.core.permissions import employee_can
from app.core.queries import by_id, chain_rows, forget_chain
from app.core.units import canonical_unit
from app.services.items import CATEGORY_BY_KIND, issue_item_codes


def boq_client_orders(db, boq):
    """The client's work orders against a BOQ: those made from it, and any opened for its project straight from the
    Client Work Orders page, which are the same project's order and so are against the same BOQ."""
    return db.query(models.DBWorkOrder).filter(
        models.DBWorkOrder.client_id == boq.client_id,
        or_(models.DBWorkOrder.boq_id == boq.id,
            and_(models.DBWorkOrder.boq_id.is_(None), models.DBWorkOrder.job_id == boq.job_id))).order_by(models.DBWorkOrder.id).all()


def boq_of_job(db, client_id, job_id):
    """The project's BOQ (a project has one), or None."""
    if not job_id:
        return None
    return db.query(models.DBBoq).filter(models.DBBoq.client_id == client_id, models.DBBoq.job_id == job_id).first()


def boq_link_orders(db, boq):
    """Ties the project's client work orders that were opened before its BOQ, or without going through it, to the BOQ."""
    for wo in boq_client_orders(db, boq):
        if not wo.boq_id:
            wo.boq_id = boq.id


def boq_or_404(db, client_id, boq_id):
    row = db.query(models.DBBoq).filter(models.DBBoq.id == boq_id, models.DBBoq.client_id == client_id).first()
    if not row:
        raise HTTPException(404, "BOQ not found")
    return row


def boq_revision_of(db, boq, rev_no=None):
    want = boq.current_rev if rev_no is None else rev_no
    rev = db.query(models.DBBoqRevision).filter(
        models.DBBoqRevision.boq_id == boq.id, models.DBBoqRevision.rev_no == want).first()
    if not rev:
        raise HTTPException(404, "That revision of the BOQ does not exist")
    return rev


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").split("\n")[0]).strip().lower()


def boq_lines_of_job(db, client_id, job_id):
    """The priced lines of the project's BOQ as it stands (its current revision), or [] when the project has no BOQ."""
    boq = boq_of_job(db, client_id, job_id)
    if boq is None:
        return []
    rev = db.query(models.DBBoqRevision).filter(models.DBBoqRevision.boq_id == boq.id,
                                                models.DBBoqRevision.rev_no == boq.current_rev).first()
    if rev is None:
        return []
    return db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id,
                                             models.DBBoqLine.kind.in_(BOQ_PRICED)).order_by(models.DBBoqLine.display_order).all()


def boq_tie_subcontract_lines(db, client_id, job_id, lines):
    """A sub contractor work order goes along with the project's BOQ: each of its lines is tied to the BOQ line it is part of. A line
    already tied keeps its tie if that line is on this project's BOQ; one that is not is tied by its item code, or else by
    a description that matches one BOQ line exactly. `lines` are objects with item_code, item_description, boq_key and
    is_header; their boq_key (and a blank item_code) are filled in place. Returns the lines still not on the BOQ."""
    boq_lines = boq_lines_of_job(db, client_id, job_id)
    if not boq_lines:
        return []
    keys = {l.key for l in boq_lines}
    by_code = {(l.item_code or "").upper(): l for l in boq_lines if l.item_code}
    by_desc = {}
    for l in boq_lines:
        by_desc.setdefault(_norm(l.description), []).append(l)
    loose = []
    for line in lines:
        if getattr(line, "is_header", False) or not (line.item_description or "").strip():
            continue
        if getattr(line, "boq_parts", ""):
            continue                      # a line for a whole heading is tied to every line it adds up
        if line.boq_key and line.boq_key in keys:
            continue
        hit = by_code.get((line.item_code or "").strip().upper())
        if hit is None:
            same = by_desc.get(_norm(line.item_description), [])
            hit = same[0] if len(same) == 1 else None
        if hit is None:
            line.boq_key = ""
            loose.append(line)
            continue
        line.boq_key = hit.key
        if not (line.item_code or "").strip():
            line.item_code = hit.item_code or ""
    return loose


def boq_amount(kind, qty, rate, rate_only=False):
    """What a line comes to. A rate-only line (R/o) has a rate and no quantity, so it comes to nothing yet."""
    if rate_only:
        return 0.0
    return money((qty or 0) * (rate or 0)) if kind in BOQ_PRICED else 0.0


def boq_line_dict(l):
    return {"id": l.id, "key": l.key, "kind": l.kind, "item_no": l.item_no or "", "group_code": l.group_code or "", "description": l.description or "",
            "uom": l.uom or "", "quantity": qty3(l.quantity), "rate": unit_rate(l.rate), "amount": money(l.amount),
            "item_code": l.item_code or "", "remarks": l.remarks or "",
            "material": l.material or "", "rate_only": bool(l.rate_only), "ro_quantity": qty3(l.ro_quantity or 0)}


def boq_summary(db, rev, gst_percent=18.0):
    """The BOQ on one page: each section with what it comes to, then the total, the GST on it and the total with GST.

    Also the same money cut by material or grade, and a count of rate-only items, which are priced but not yet
    quantified and so are in no figure here."""
    lines = db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).order_by(
        models.DBBoqLine.display_order, models.DBBoqLine.id).all()
    sections, by_material, current, total = [], {}, None, 0.0
    from app.services.boq_outline import unpriced_lines
    unpriced = unpriced_lines(lines)
    for l in lines:
        if l.key in unpriced:
            continue
        if l.kind == "section":
            current = {"key": l.key, "group_code": l.group_code or "", "title": l.description or "", "items": 0, "rate_only": 0, "amount": 0.0}
            sections.append(current)
        elif l.kind in BOQ_PRICED:
            if current is None:
                current = {"key": "", "group_code": "", "title": "Items outside any section", "items": 0, "rate_only": 0, "amount": 0.0}
                sections.append(current)
            current["items"] += 1
            if l.rate_only:
                current["rate_only"] += 1
                continue
            current["amount"] = money(current["amount"] + (l.amount or 0))
            total += l.amount or 0
            name = (l.material or "").strip() or "Not stated"
            row = by_material.setdefault(name, {"material": name, "items": 0, "amount": 0.0})
            row["items"] += 1
            row["amount"] = money(row["amount"] + (l.amount or 0))
    gst_percent = max(0.0, min(100.0, float(gst_percent or 0)))
    total = money(total)
    gst = money(total * gst_percent / 100.0)
    return {"sections": sections, "total": total, "gst_percent": gst_percent, "gst": gst, "total_with_gst": money(total + gst),
            "by_material": sorted(by_material.values(), key=lambda r: -r["amount"]),
            "rate_only_items": sum(s["rate_only"] for s in sections)}


def boq_lines_with_subtotals(db, rev):
    """The revision's lines in order, each section carrying what its items come to, and the grand total."""
    lines = db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).order_by(
        models.DBBoqLine.display_order, models.DBBoqLine.id).all()
    out, section, total = [], None, 0.0
    from app.services.boq_outline import unpriced_lines
    unpriced = unpriced_lines(lines)
    for l in lines:
        d = boq_line_dict(l)
        if l.key in unpriced:
            d["subtotal"] = 0.0                             # nothing is under it: what follows still counts to the heading above
        elif l.kind == "section":
            section = d
            d["subtotal"] = 0.0
        elif l.kind in BOQ_PRICED:
            total += l.amount or 0
            if section is not None:
                section["subtotal"] = money(section["subtotal"] + (l.amount or 0))
        out.append(d)
    return out, money(total)


def boq_revisions_list(db, boq):
    return [{"rev_no": r.rev_no, "label": r.label or "R%d" % r.rev_no, "note": r.note or "", "status": r.status,
             "created_by_name": r.created_by_name or "", "created_at": r.created_at or "", "issued_at": r.issued_at or ""}
            for r in db.query(models.DBBoqRevision).filter(models.DBBoqRevision.boq_id == boq.id).order_by(
                models.DBBoqRevision.rev_no).all()]


def boq_head(db, boq, rev=None):
    job = by_id(db, models.DBJob, boq.job_id)
    rev = rev or boq_revision_of(db, boq)
    count, total = db.query(func.count(models.DBBoqLine.id), func.coalesce(func.sum(models.DBBoqLine.amount), 0.0)).filter(
        models.DBBoqLine.revision_id == rev.id, models.DBBoqLine.kind.in_(BOQ_PRICED)).one()
    return {"id": boq.id, "number": boq.number or "", "title": boq.title or "", "job_id": boq.job_id,
            "project": ("%s %s" % (job.number, job.name)).strip() if job else "",
            "customer": (job.customer_name if job else "") or "",
            "current_rev": boq.current_rev, "revision": rev.label or "R%d" % rev.rev_no, "status": rev.status,
            "items": count, "total": money(total), "created_at": boq.created_at or ""}


def boq_heads(db, boqs):
    """boq_head for a whole list in three queries - their projects, current revisions and totals - not three a BOQ."""
    if not boqs:
        return []
    jobs = {j.id: j for j in db.query(models.DBJob).filter(models.DBJob.id.in_({b.job_id for b in boqs if b.job_id} or {0})).all()}
    revs = {}
    for r in db.query(models.DBBoqRevision).filter(models.DBBoqRevision.boq_id.in_([b.id for b in boqs])).all():
        revs[(r.boq_id, r.rev_no)] = r
    current = {b.id: revs.get((b.id, b.current_rev)) for b in boqs}
    totals = {rid: (n, t) for rid, n, t in db.query(models.DBBoqLine.revision_id, func.count(models.DBBoqLine.id), func.coalesce(func.sum(models.DBBoqLine.amount), 0.0))
              .filter(models.DBBoqLine.revision_id.in_([r.id for r in current.values() if r] or [0]), models.DBBoqLine.kind.in_(BOQ_PRICED))
              .group_by(models.DBBoqLine.revision_id).all()}
    out = []
    for boq in boqs:
        rev, job = current[boq.id], jobs.get(boq.job_id)
        if rev is None:                         # as boq_head would: a BOQ whose current revision is missing is a 404 there
            out.append(boq_head(db, boq))
            continue
        count, total = totals.get(rev.id, (0, 0.0))
        out.append({"id": boq.id, "number": boq.number or "", "title": boq.title or "", "job_id": boq.job_id,
                    "project": ("%s %s" % (job.number, job.name)).strip() if job else "",
                    "customer": (job.customer_name if job else "") or "",
                    "current_rev": boq.current_rev, "revision": rev.label or "R%d" % rev.rev_no, "status": rev.status,
                    "items": count, "total": money(total), "created_at": boq.created_at or ""})
    return out


def boq_new_key():
    return uuid.uuid4().hex[:12]


def boq_kind_of(description, quantity, rate):
    """What a row of a client's sheet is: a priced item, a section heading, or a note."""
    text = (description or "").strip()
    if quantity or rate:
        return "item"
    if text.isupper() and len(text) < 160:
        return "section"                                  # a heading shouted in capitals
    return "note" if (len(text) > 60 or text.endswith(".")) else "section"


def boq_line_label(l):
    """How a line is named in a message: its group and the start of its description."""
    return ("%s %s" % (l.group_code or "", (l.description or "").split("\n")[0][:60])).strip()


def boq_quantities_lost(db, rev, rows):
    """The lines a save would take the counted quantity off: a line that came to something and would come to nothing -
    its quantity cleared, or made rate only. [(description, unit, quantity, amount)], biggest first. Lines taken out
    altogether are not in it: that is done with the bin, on purpose."""
    before = {l.key: l for l in db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).all()
              if l.kind in BOQ_PRICED and not l.rate_only and (l.quantity or 0) > 0}
    out = []
    for r in rows:
        old = before.get((r.key or "").strip())
        if old is None or not (r.description or "").strip():
            continue
        kind = r.kind if r.kind in BOQ_KINDS else "item"
        if kind not in BOQ_PRICED or getattr(r, "rate_only", False) or qty3(r.quantity or 0) <= 0:
            out.append(((old.description or "").split("\n")[0][:80], old.uom or "", qty3(old.quantity), money(old.amount)))
    return sorted(out, key=lambda x: -x[3])


def _said(text):
    return " ".join((text or "").split("\n")[0].split()).lower()


def boq_fill_plan(lines, sheet):
    """Which of the BOQ's lines with no quantity a sheet's lines give one to. `lines`: the revision's DBBoqLines; `sheet`:
    lines as the BOQ import reads them. A line is filled only when it is plainly the same line: the same item code and
    unit, or (with no code to go by) the same words, unit and rate where no code says it is another line, and only one line of
    the sheet is it. Its rate must
    agree too, so a quantity never lands on a line it was not given for. Rate-only lines and lines that have a quantity
    are left alone. Returns (fills [(line, quantity)], unsure [(line, why)])."""
    given = [s for s in sheet if s.get("kind") in BOQ_PRICED and not s.get("rate_only") and (s.get("quantity") or 0) > 0]
    by_code, by_words = {}, {}
    for s in given:
        if (s.get("item_code") or "").strip():
            by_code.setdefault((s["item_code"].strip().upper(), (s.get("uom") or "").strip().lower()), []).append(s)
        by_words.setdefault((_said(s.get("description")), (s.get("uom") or "").strip().lower(), unit_rate(s.get("rate") or 0)), []).append(s)
    fills, unsure = [], []
    for l in lines:
        if l.kind not in BOQ_PRICED or l.rate_only or (l.quantity or 0) > 0:
            continue
        unit = (l.uom or "").strip().lower()
        code = (l.item_code or "").strip().upper()
        found = by_code.get((code, unit)) if code else None
        if not found:
            # The same words are only the same line where no code says otherwise: "Swimming Pool at Terrace" on wing B2
            # is not the one on wing D2, though the words, unit and rate are the same.
            found = [s for s in by_words.get((_said(l.description), unit, unit_rate(l.rate or 0)), [])
                     if not (s.get("item_code") or "").strip() or (s["item_code"].strip().upper() == code)]
        if not found:
            continue
        if len(found) > 1 and len({qty3(s["quantity"]) for s in found}) > 1:
            unsure.append((l, "the sheet has it %d times with different quantities" % len(found)))
            continue
        s = found[0]
        if abs(unit_rate(s.get("rate") or 0) - unit_rate(l.rate or 0)) > 0.005:
            unsure.append((l, "the sheet's rate %s is not the BOQ's %s" % (unit_rate(s.get("rate") or 0), unit_rate(l.rate or 0))))
            continue
        fills.append((l, qty3(s["quantity"])))
    return fills, unsure


def boq_save_lines(db, boq, rev, rows, issue_codes, client_id):
    """Replace a revision's lines with the rows given (keeping each row's key, giving new rows one). A rate-only line
    keeps the quantity it was given in `ro_quantity`, so taking R/o off brings it back; it counts nowhere."""
    db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).delete()
    kept, seen = [], set()
    for index, r in enumerate(rows):
        text = (r.description or "").strip()
        if not text:
            continue
        kind = r.kind if r.kind in BOQ_KINDS else "item"
        rate_only = bool(getattr(r, "rate_only", False)) and kind in BOQ_PRICED
        given = qty3(r.quantity or 0) if kind in BOQ_PRICED else 0.0
        qty = 0.0 if rate_only else given
        rate = unit_rate(r.rate or 0) if kind in BOQ_PRICED else 0.0
        if given < 0 or rate < 0:
            raise HTTPException(400, "Line %d: quantity and rate cannot be negative." % (index + 1))
        key = (r.key or "").strip()[:40]
        if not key or key in seen:
            key = boq_new_key()
        seen.add(key)
        line = models.DBBoqLine(
            boq_id=boq.id, revision_id=rev.id, key=key, kind=kind, item_no=(getattr(r, "item_no", "") or "").strip()[:20],
            group_code=(r.group_code or "").strip()[:40],
            description=text, uom=(r.uom or "").strip()[:20] if kind in BOQ_PRICED else "", quantity=qty, rate=rate,
            amount=boq_amount(kind, qty, rate, rate_only),
            item_code=(r.item_code or "").strip().upper()[:40] if kind in BOQ_PRICED else "",
            remarks=(r.remarks or "").strip(), display_order=len(kept),
            material=boq_grade(getattr(r, "material", "")) if kind in BOQ_PRICED else "", rate_only=rate_only,
            ro_quantity=given if rate_only else 0.0)
        db.add(line)
        kept.append(line)
    db.flush()
    boq_check_typed_codes(db, client_id, kept)
    issued = 0
    if issue_codes:
        issued = boq_issue_codes(db, client_id, kept)
    boq_stamp_item_ids(db, client_id, kept)
    return kept, issued


def boq_stamp_item_ids(db, client_id, lines):
    """Put the master item's id beside each priced line's code, so the line keeps pointing at the same item.

    The code stays what orders, contractors, measurements and bills match on; the id is the stable reference
    beside it. Derived from the code every time, so the two cannot disagree."""
    codes = {l.item_code for l in lines if l.kind in BOQ_PRICED and l.item_code}
    ids = {}
    if codes:
        ids = {i.item_code: i.id for i in db.query(models.DBItem.id, models.DBItem.item_code).filter(
            models.DBItem.client_id == client_id, models.DBItem.item_code.in_(list(codes))).all()}
    for l in lines:
        l.item_id = ids.get(l.item_code) if l.kind in BOQ_PRICED and l.item_code else None


# What a person may type as an item code on a BOQ line: letters, numbers and - _ / . in any pattern (CIV-RCC-25, RCC025X).
BOQ_ITEM_CODE = re.compile(r"^[A-Z0-9][A-Z0-9._/\-]{0,29}$")


def boq_check_typed_codes(db, client_id, lines):
    """An item code typed on a line is the code of that work everywhere: it must be one code for one line, and it becomes a
    finished good in the item master under that code if it is not there already - so the client's work order, the contractors'
    orders, the measurement book and the bills all carry the very code that was typed. A code that is already one of
    this business's finished goods is taken as it is."""
    seen = {}
    for l in lines:
        if l.kind not in BOQ_PRICED or not l.item_code:
            continue
        if l.item_code in seen:
            raise HTTPException(400, "Item code %s is on two lines (%s and %s). A code is for one line only." % (
                l.item_code, boq_line_label(seen[l.item_code]), boq_line_label(l)))
        if not BOQ_ITEM_CODE.match(l.item_code):
            raise HTTPException(400, "Item code %s: use letters, numbers and - _ / . only, up to 30 characters, with no spaces." % l.item_code)
        seen[l.item_code] = l
    if not seen:
        return
    codes = list(seen)
    known = {}
    for at in range(0, len(codes), 500):
        known.update({i.item_code: i for i in db.query(models.DBItem).filter(models.DBItem.item_code.in_(codes[at:at + 500])).all()})
    for code, l in seen.items():
        item = known.get(code)
        if item is not None:
            if item.client_id != client_id or item.kind != "FG":
                raise HTTPException(409, "Item code %s belongs to something that is not one of your finished goods. "
                                         "Leave the code blank to be given one." % code)
            continue
        name = short_name(l.description, 120) or re.sub(r"\s+", " ", (l.description or "").split("\n")[0]).strip()[:200]
        db.add(models.DBItem(client_id=client_id, kind="FG", item_code=code, item_name=name,
                             description=(l.description or "").strip() or name, category=CATEGORY_BY_KIND["FG"], sub_category="FG",
                             item_type="Work", units_of_measure=canonical_unit(l.uom) or "Nos",
                             source_boq_id=l.boq_id, source_boq_key=l.key))
    db.flush()


def _same_work(item, line, name):
    """Whether a master item is the very work a BOQ line describes. The name alone is not enough: two lines can open with
    the same words and differ in grade, size or make further down, and then they are two items, not one. Spacing and
    letter case are ignored in the comparison only; the stored text is never touched. A line with a unit also needs the
    item to count in that unit."""
    flat = lambda t: re.sub(r"\s+", " ", t or "").strip().lower()
    text = flat(line.description)
    if flat(item.description) != text and not (flat(item.item_name) == text and name.lower() == text):
        return False
    unit = canonical_unit(line.uom)
    return not unit or not item.units_of_measure or item.units_of_measure == unit


def boq_issue_codes(db, client_id, lines):
    """Every priced line without an item code gets one: the code of the master item that is the same work (name, full
    description and unit) and that no other line of this BOQ uses, or a newly issued finished-goods code. Returns how many
    were given."""
    in_use = {l.item_code for l in lines if l.item_code}
    by_name = {}
    for it in db.query(models.DBItem).filter(models.DBItem.client_id == client_id, models.DBItem.kind == "FG").all():
        by_name.setdefault(re.sub(r"\s+", " ", (it.item_name or "")).strip().lower(), []).append(it)
    given, todo = 0, []
    for l in lines:
        if l.kind not in BOQ_PRICED or l.item_code:
            continue
        first = re.sub(r"\s+", " ", (l.description or "").split("\n")[0]).strip()[:200]
        name = short_name(l.description, 120) or first
        # An item made before names were shortened is filed under the whole first line, so look under both.
        found = by_name.get(name.lower(), []) + ([] if first.lower() == name.lower() else by_name.get(first.lower(), []))
        same = [i for i in found if i.item_code not in in_use and _same_work(i, l, first)]
        # Of several items that are the same work, the one this very BOQ line made comes first.
        match = next((i for i in same if i.source_boq_id == l.boq_id and i.source_boq_key == l.key), same[0] if same else None)
        if match is not None:
            l.item_code = match.item_code
            in_use.add(match.item_code)
            given += 1
        else:
            todo.append((l, name))
    if todo:                       # every new code in one go and every new item in one flush, not one round trip each
        codes = issue_item_codes(db, len(todo), in_use)
        for (l, name), code in zip(todo, codes):
            item = models.DBItem(client_id=client_id, kind="FG", item_code=code, item_name=name,
                                 description=(l.description or "").strip() or name, category=CATEGORY_BY_KIND["FG"],
                                 sub_category="FG", item_type="Work", units_of_measure=canonical_unit(l.uom) or "Nos",
                                 source_boq_id=l.boq_id, source_boq_key=l.key)
            db.add(item)
            by_name.setdefault(name.lower(), []).append(item)
            l.item_code = code
            in_use.add(code)
            given += 1
        db.flush()
    return given


def boq_parts_of(item):
    """The BOQ lines a heading-total line adds up: [{"key", "qty"}], or nothing for an ordinary line."""
    try:
        parts = json.loads(item.boq_parts) if getattr(item, "boq_parts", "") else []
    except ValueError:
        return []
    return [p for p in parts if isinstance(p, dict) and p.get("key")]


def boq_shares_of(item):
    """[(boq key, share of the line)] for an order line: all of one BOQ line, or a heading's lines shared out by quantity."""
    parts = boq_parts_of(item)
    if parts:
        whole = sum(float(p.get("qty") or 0) for p in parts) or 1.0
        return [(p["key"], float(p.get("qty") or 0) / whole) for p in parts]
    return [(item.boq_key, 1.0)] if item.boq_key else []


def _unit_key(value):
    raw = re.sub(r"[^a-z0-9]", "", (value or "").lower())
    if raw in ("rft", "runningfeet", "runningfoot"):
        return "rft"                         # running feet are not running metres, whatever the alias table says
    return (canonical_unit(value, default="") or raw).lower()


def same_unit(order_uom, boq_uom):
    """Whether an order line is in its BOQ line's unit, so its quantity can be added to the BOQ's. A contractor may be given
    the work in any unit (the BOQ in km, the order in metres); then only its money is weighed against the budget, never
    its quantity. A line with no unit is taken to be in the BOQ's."""
    a, b = _unit_key(order_uom), _unit_key(boq_uom)
    return not a or not b or a == b


def boq_units(db, keys):
    """{BOQ key: its unit} for these keys."""
    keys = [k for k in set(keys or ()) if k]
    if not keys:
        return {}
    out = {}
    for key, uom in db.query(models.DBBoqLine.key, models.DBBoqLine.uom).filter(models.DBBoqLine.key.in_(keys)).order_by(models.DBBoqLine.id).all():
        if (uom or "").strip():
            out[key] = uom
    return out


def boq_items_naming(db, keys):
    """A filter for the order lines that may be against these BOQ lines: tied to one of them, or a heading total on
    one of the projects they belong to. The heading totals are then sorted out by their parts."""
    total_line = (models.DBSubcontractItem.boq_parts != "") & models.DBSubcontractItem.boq_parts.isnot(None)
    if keys is None:
        tied = (models.DBSubcontractItem.boq_key != "") & models.DBSubcontractItem.boq_key.isnot(None)
        return tied | total_line
    keys = list(keys) or [""]
    jobs = [r[0] for r in db.query(models.DBBoq.job_id).join(models.DBBoqLine, models.DBBoqLine.boq_id == models.DBBoq.id).filter(
        models.DBBoqLine.key.in_(keys)).distinct().all() if r[0]]
    return models.DBSubcontractItem.boq_key.in_(keys) | (total_line & models.DBSubcontractOrder.job_id.in_(jobs or [0]))


def boq_given_to_contractors(db, client_id, keys=None):
    """{boq key: what the contractors have been given against it}, from the orders that are still alive."""
    q = db.query(models.DBSubcontractItem, models.DBSubcontractOrder).join(
        models.DBSubcontractOrder, models.DBSubcontractOrder.id == models.DBSubcontractItem.order_id).filter(
        models.DBSubcontractOrder.client_id == client_id, boq_items_naming(db, keys),
        models.DBSubcontractOrder.status.notin_(BOQ_NOT_LIVE))
    # An order being amended is still live until its revision is approved, and the revision carries the same
    # lines, so counting both would give the same work to the contractor twice. The revision stands for it meanwhile.
    amended = {r[0] for r in db.query(models.DBSubcontractOrder.supersedes_id).filter(
        models.DBSubcontractOrder.client_id == client_id, models.DBSubcontractOrder.supersedes_id.isnot(None),
        models.DBSubcontractOrder.status.notin_(BOQ_NOT_LIVE)).all()}
    out = {}
    billed = {}
    rows = q.all()
    units = boq_units(db, {k for it, _ in rows for k, _ in boq_shares_of(it)})
    for it, order in rows:
        if order.id in amended:
            continue
        if order.status == "CLOSED":
            # A closed order gave the contractor only what it billed; the rest is free to give to somebody else.
            if order.id not in billed:
                from app.services.subcontract_rules import billed_qty_by_item
                billed[order.id] = billed_qty_by_item(db, order.id)
            qty = billed[order.id].get(it.id, 0.0)
            cost = money(qty * (it.unit_rate or 0))
        else:
            qty, cost = it.quantity or 0, it.total_amount or 0
        # An ordinary line is all of one BOQ line; a line for a whole heading is shared out among the lines it adds up.
        for key, share in boq_shares_of(it):
            if keys is not None and key not in keys:
                continue
            g = out.setdefault(key, {"qty": 0.0, "cost": 0.0, "items": [], "orders": [], "share": {}, "rates": {},
                                     "other_unit": False, "other_items": set()})
            # Given in another unit than the BOQ's (metres against km): its money counts, its quantity cannot be added.
            if same_unit(it.uom, units.get(key)):
                g["qty"] += qty * share
            else:
                g["other_unit"] = True
                g["other_items"].add(it.id)
            g["rates"][it.id] = unit_rate(it.unit_rate or 0)
            g["cost"] += cost * share
            g["items"].append(it.id)
            g["share"][it.id] = share
            if order.wo_number not in g["orders"]:
                g["orders"].append(order.wo_number)
    return out


def boq_over_allotments(db, client_id, keys):
    """Words for each BOQ line the given keys name whose contractor orders now add up to more than the BOQ quantity."""
    keys = {k for k in keys if k}
    if not keys:
        return []
    given = boq_given_to_contractors(db, client_id, keys)
    current = {}
    for boq in db.query(models.DBBoq).filter(models.DBBoq.client_id == client_id).all():
        rev = db.query(models.DBBoqRevision.id).filter(
            models.DBBoqRevision.boq_id == boq.id, models.DBBoqRevision.rev_no == boq.current_rev).first()
        if rev:
            current[rev[0]] = boq.id
    out = []
    for l in db.query(models.DBBoqLine).filter(models.DBBoqLine.key.in_(list(keys)),
                                               models.DBBoqLine.revision_id.in_(list(current) or [0])).all():
        g = given.get(l.key)
        if g and not g.get("other_unit") and g["qty"] > (l.quantity or 0) + 0.0001:
            out.append("%s: %s given to contractors against %s in the BOQ" % (boq_line_label(l), qty3(g["qty"]), qty3(l.quantity)))
    return out


def boq_tracker_data(db, client, boq):
    rev = boq_revision_of(db, boq)
    lines = db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).order_by(models.DBBoqLine.display_order).all()
    given = boq_given_to_contractors(db, client.id, {l.key for l in lines if l.kind in BOQ_PRICED})
    item_ids = [i for g in given.values() for i in g["items"]]
    done = dict(db.query(models.DBSubMeasurement.item_id, func.coalesce(func.sum(models.DBSubMeasurement.quantity), 0.0)).filter(
        models.DBSubMeasurement.item_id.in_(item_ids or [0])).group_by(models.DBSubMeasurement.item_id).all())
    billed = dict(db.query(models.DBSubBillLine.item_id, func.coalesce(func.sum(models.DBSubBillLine.this_bill_qty), 0.0)).join(
        models.DBSubBill, models.DBSubBill.id == models.DBSubBillLine.sub_bill_id).filter(
        models.DBSubBillLine.item_id.in_(item_ids or [0]), models.DBSubBill.status != "CANCELLED").group_by(models.DBSubBillLine.item_id).all())
    # The client's side: orders drawn from this BOQ, by item code.
    client_done, client_billed = {}, {}
    for wo in boq_client_orders(db, boq):
        m, b = measured_to_date(db, wo.id), billed_qty_to_date(db, wo.id)
        for wl in db.query(models.DBWorkOrderLine).filter(models.DBWorkOrderLine.work_order_id == wo.id).all():
            code = (wl.fg_code or "").upper()
            client_done[code] = client_done.get(code, 0.0) + m.get(wl.id, 0.0)
            client_billed[code] = client_billed.get(code, 0.0) + b.get(wl.id, 0.0)
    rows, flags = [], {"no_contractor": 0, "over_allotted": 0, "loss": 0, "over_executed": 0}
    totals = {"value": 0.0, "given_cost": 0.0, "client_billed": 0.0, "contractor_billed": 0.0}
    for l in lines:
        if l.kind == "section":
            rows.append({"kind": "section", "group_code": l.group_code or "", "description": l.description})
            continue
        if l.kind not in BOQ_PRICED:
            continue
        g = given.get(l.key, {"qty": 0.0, "cost": 0.0, "items": [], "orders": [], "share": {}, "rates": {}, "other_unit": False, "other_items": set()})
        mixed = g.get("other_unit", False)
        # Lines given in another unit than the BOQ's count in money only: their quantities are never added to the BOQ's.
        same = [i for i in g["items"] if i not in g.get("other_items", ())]
        contractor_rate = unit_rate(g["cost"] / g["qty"]) if g["qty"] and not mixed else 0.0
        executed = qty3(sum(done.get(i, 0.0) * g["share"].get(i, 1.0) for i in same))
        contractor_billed = qty3(sum(billed.get(i, 0.0) * g["share"].get(i, 1.0) for i in same))
        billed_value = sum(billed.get(i, 0.0) * g["share"].get(i, 1.0) * g["rates"].get(i, contractor_rate) for i in g["items"])
        code = (l.item_code or "").upper()
        c_done, c_billed = qty3(client_done.get(code, 0.0)), qty3(client_billed.get(code, 0.0))
        row_flags = []
        if (l.quantity or 0) > 0 and not g["qty"] and not mixed:
            row_flags.append("no_contractor")
        if g["qty"] > (l.quantity or 0) + 0.0001:
            row_flags.append("over_allotted")
        if g["qty"] and contractor_rate > (l.rate or 0) + 0.0001:
            row_flags.append("loss")
        if max(executed, c_done) > (l.quantity or 0) + 0.0001:
            row_flags.append("over_executed")
        for f in row_flags:
            flags[f] += 1
        totals["value"] += l.amount or 0
        totals["given_cost"] += g["cost"]
        totals["client_billed"] += c_billed * (l.rate or 0)
        totals["contractor_billed"] += billed_value
        rows.append({"kind": l.kind, "key": l.key, "group_code": l.group_code or "", "description": l.description, "uom": l.uom or "",
                     "item_code": l.item_code or "", "quantity": qty3(l.quantity), "rate": unit_rate(l.rate), "amount": money(l.amount),
                     "given": qty3(g["qty"]), "contractor_rate": contractor_rate, "contractor_cost": money(g["cost"]), "orders": g["orders"],
                     "left_to_give": qty3(max(0.0, (l.quantity or 0) - g["qty"])),
                     "left_to_execute": qty3(max(0.0, (l.quantity or 0) - max(executed, c_done))),
                     "executed": executed, "contractor_billed": contractor_billed, "client_executed": c_done, "client_billed": c_billed,
                     "margin_percent": round(((l.rate or 0) - contractor_rate) / l.rate * 100, 1) if contractor_rate and l.rate else None,
                     "other_unit": mixed,
                     "percent_done": round(max(executed, c_done) / l.quantity * 100, 1) if l.quantity else 0.0,
                     "flags": row_flags})
    return {"boq": boq_head(db, boq, rev), "rows": rows, "flags": flags,
            "totals": {k: money(v) for k, v in totals.items()}}


def boq_variation_or_404(db, client_id, vid):
    row = db.query(models.DBBoqVariation).filter(
        models.DBBoqVariation.id == vid, models.DBBoqVariation.client_id == client_id).first()
    if not row:
        raise HTTPException(404, "Variation not found")
    return row


def bv_next_number(db, boq):
    n = (db.query(func.max(models.DBBoqVariation.sequence)).filter(models.DBBoqVariation.boq_id == boq.id).scalar() or 0) + 1
    while db.query(models.DBBoqVariation.id).filter(models.DBBoqVariation.client_id == boq.client_id,
                                                    models.DBBoqVariation.number == "%s/BV-%02d" % (boq.number, n)).first():
        n += 1
    return "%s/BV-%02d" % (boq.number, n), n


def bv_write_lines(db, boq, vo, rows):
    """The variation's lines as they are given, checked against the BOQ as it stands now, with what the BOQ already
    says filled in where the person left it blank (description, unit and - for a quantity - its rate)."""
    rev = boq_revision_of(db, boq)
    by_key = {l.key: l for l in db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == rev.id).all()}
    db.query(models.DBBoqVariationLine).filter(models.DBBoqVariationLine.variation_id == vo.id).delete()
    seen, kept = set(), 0
    for index, r in enumerate(rows):
        kind = r.kind if r.kind in ("quantity", "extra") else "quantity"
        change = qty3(r.change_qty or 0)
        label = "Line %d" % (index + 1)
        if kind == "quantity":
            line = by_key.get(r.boq_key or "")
            if not line or line.kind not in BOQ_PRICED:
                raise HTTPException(400, "%s: choose the BOQ line whose quantity changes." % label)
            if r.boq_key in seen:
                raise HTTPException(400, "%s: %s is on this twice." % (label, boq_line_label(line)))
            seen.add(r.boq_key)
            if not change:
                raise HTTPException(400, "%s: say how much is added to (or taken from) %s." % (label, boq_line_label(line)))
            if qty3((line.quantity or 0) + change) < 0:
                raise HTTPException(400, "%s: that would take %s below nothing." % (label, boq_line_label(line)))
            rate = unit_rate(r.rate if r.rate is not None else line.rate)
            db.add(models.DBBoqVariationLine(
                variation_id=vo.id, kind="quantity", boq_key=line.key, description=line.description,
                uom=line.uom or "", old_qty=qty3(line.quantity), change_qty=change, rate=rate, amount=money(change * rate),
                remarks=(r.remarks or "").strip(), display_order=index))
        else:
            text = (r.description or "").strip()
            if not text:
                raise HTTPException(400, "%s: an extra item needs its description." % label)
            if change <= 0:
                raise HTTPException(400, "%s: an extra item needs a quantity." % label)
            rate = unit_rate(r.rate or 0)
            if rate <= 0:
                raise HTTPException(400, "%s: an extra item needs its rate." % label)
            if r.section_key and (by_key.get(r.section_key) is None or by_key[r.section_key].kind != "section"):
                raise HTTPException(400, "%s: that section is not in the BOQ." % label)
            db.add(models.DBBoqVariationLine(
                variation_id=vo.id, kind="extra", section_key=(r.section_key or ""),
                description=text, uom=(r.uom or "").strip()[:20], old_qty=0.0, change_qty=change, rate=rate,
                amount=money(change * rate), remarks=(r.remarks or "").strip(), display_order=index))
        kept += 1
    if not kept:
        raise HTTPException(400, "Add at least one extra item or change.")
    db.flush()
    vo.value = money(sum(l.amount or 0 for l in db.query(models.DBBoqVariationLine).filter(
        models.DBBoqVariationLine.variation_id == vo.id).all()))
    vo.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def bv_dict(db, vo, detail=False):
    boq = db.query(models.DBBoq).filter(models.DBBoq.id == vo.boq_id).first()
    job = by_id(db, models.DBJob, vo.job_id)
    revs = {r.rev_no: (r.label or "R%d" % r.rev_no) for r in db.query(models.DBBoqRevision).filter(models.DBBoqRevision.boq_id == vo.boq_id).all()}
    row = {"id": vo.id, "number": vo.number or "", "boq_id": vo.boq_id, "boq": boq.number if boq else "",
           "project": ("%s %s" % (job.number, job.name)).strip() if job else "", "status": vo.status or "DRAFT",
           "reason": vo.reason or "", "value": money(vo.value), "basis_rev": revs.get(vo.basis_rev, "R%d" % (vo.basis_rev or 0)),
           "applied_rev": revs.get(vo.applied_rev, "") if vo.applied_rev is not None else "",
           "raised_by_name": vo.raised_by_name or "", "approved_by_name": vo.approved_by_name or "",
           "approved_at": vo.approved_at or "", "rejection_reason": vo.rejection_reason or "",
           "actions": sorted(BV_TRANSITIONS.get(vo.status or "DRAFT", {}).keys()),
           "editable": (vo.status or "DRAFT") == "DRAFT", "created_at": vo.created_at or ""}
    route = bv_route(db, vo)
    row["route"] = route
    row["waiting_on"] = next((r["name"] for r in route if r["status"] == "waiting"), "")
    if detail:
        row["lines"] = [{"id": l.id, "kind": l.kind, "boq_key": l.boq_key or "", "section_key": l.section_key or "",
                         "description": l.description or "", "uom": l.uom or "",
                         "old_qty": qty3(l.old_qty), "change_qty": qty3(l.change_qty), "new_qty": qty3((l.old_qty or 0) + (l.change_qty or 0)),
                         "rate": unit_rate(l.rate), "amount": money(l.amount), "remarks": l.remarks or ""}
                        for l in db.query(models.DBBoqVariationLine).filter(models.DBBoqVariationLine.variation_id == vo.id).order_by(
                            models.DBBoqVariationLine.display_order, models.DBBoqVariationLine.id).all()]
    return row


def bv_chain_rows(db, vid):
    return chain_rows(db, "boq_variation", vid)


def bv_route_plan(db, client_id, submitter_id, job_id):
    """Who signs a change to the BOQ this person sends, first to last. The organization chart reads it too."""
    rungs = []
    if submitter_id and not raised_by_owner(db, client_id, submitter_id):
        rungs = hierarchy_chain(db, client_id, submitter_id, "subcontracts.approve", job_id, owner_signs=True, kind="boq_variation")
    return rungs or [chain_rung(None, db, client_id)]


def bv_start_chain(db, client_id, vo, submitter_id):
    forget_chain(db, "boq_variation", vo.id)
    db.query(models.DBApprovalChain).filter(
        models.DBApprovalChain.entity_type == "boq_variation", models.DBApprovalChain.entity_id == vo.id).delete(synchronize_session=False)
    rungs = bv_route_plan(db, client_id, submitter_id, vo.job_id)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for i, rung in enumerate(rungs, 1):
        db.add(models.DBApprovalChain(client_id=client_id, entity_type="boq_variation", entity_id=vo.id, employee_id=submitter_id,
                                      approver_id=rung["employee_id"], level=rung["level"], step=i, status="pending", created_at=now))
    db.flush()


def bv_current_step(db, vo):
    """The step it waits at; an approver who has left or lost the right is passed over, not left to block it."""
    for row in bv_chain_rows(db, vo.id):
        if row.status != "pending":
            continue
        if row.approver_id is None:
            return row
        emp = by_id(db, models.DBEmployee, row.approver_id)
        if emp and (emp.status or "active") not in GONE_STATUSES and employee_can(emp, "subcontracts.approve"):
            return row
        row.status, row.notes = "skipped", "No longer able to approve"
        row.decided_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return None


def bv_route(db, vo):
    rows = bv_chain_rows(db, vo.id)
    current = bv_current_step(db, vo) if (vo.status or "") == "SUBMITTED" else None
    return [{"step": r.step, "name": sub_bill_step_name(db, r), "owner": r.approver_id is None,
             "status": "waiting" if current is not None and r.id == current.id else r.status,
             "notes": r.notes or "", "decided_at": r.decided_at or ""} for r in rows]


def bv_decide(db, client, vo, actor_id, actor_name, approve, comments=""):
    """One signature on a variation. Returns True when it was the last one needed."""
    step = bv_current_step(db, vo)
    owner = actor_id is None
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not owner and vo.raised_by and vo.raised_by == actor_id:
        raise HTTPException(403, "You raised this, so somebody else has to approve it. It is waiting with %s."
                            % (sub_bill_step_name(db, step) or "the Master"))
    if not owner and (step is None or step.approver_id != actor_id):
        raise HTTPException(403, "%s is waiting with %s." % (vo.number, sub_bill_step_name(db, step) or "the Master"))
    if not approve:
        if step is not None:
            step.status, step.notes, step.decided_at = "rejected", (comments or "").strip(), now
        return False
    if owner:
        for row in bv_chain_rows(db, vo.id):
            if row.status == "pending":
                if row.approver_id is None:
                    row.status, row.notes, row.decided_at = "approved", (comments or "").strip(), now
                else:
                    row.status, row.notes, row.decided_at = "skipped", "Signed over by the Master", now
        db.flush()
        return True
    step.status, step.notes, step.decided_at = "approved", (comments or "").strip(), now
    db.flush()
    return bv_current_step(db, vo) is None


def bv_apply(db, client, boq, vo):
    """Move the BOQ to its next revision with the variation's changes in it, and raise the client's work order to match."""
    cur = boq_revision_of(db, boq)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if cur.status == "OPEN":
        cur.status, cur.issued_at = "ISSUED", now
    nxt = models.DBBoqRevision(boq_id=boq.id, rev_no=cur.rev_no + 1, status="OPEN", created_by_name=vo.raised_by_name or "",
                               label="R%d - %s" % (cur.rev_no + 1, (vo.number or "").rsplit("/", 1)[-1]), note=vo.reason or "")
    db.add(nxt)
    db.flush()
    copies = []
    for l in db.query(models.DBBoqLine).filter(models.DBBoqLine.revision_id == cur.id).order_by(models.DBBoqLine.display_order).all():
        copies.append(models.DBBoqLine(boq_id=boq.id, revision_id=nxt.id, key=l.key, kind=l.kind, item_no=l.item_no, group_code=l.group_code, description=l.description,
                                       uom=l.uom, quantity=l.quantity, rate=l.rate, amount=l.amount,
                                       item_code=l.item_code, item_id=l.item_id, remarks=l.remarks, material=l.material, rate_only=l.rate_only,
                                       ro_quantity=l.ro_quantity or 0.0))
    by_key = {c.key: c for c in copies}
    added = []
    for vl in db.query(models.DBBoqVariationLine).filter(models.DBBoqVariationLine.variation_id == vo.id).order_by(
            models.DBBoqVariationLine.display_order, models.DBBoqVariationLine.id).all():
        if vl.kind == "quantity":
            line = by_key.get(vl.boq_key)
            if line is None:
                raise HTTPException(409, "%s is no longer in the BOQ, so this cannot be applied. Send it back and correct it."
                                    % (vl.description[:60]))
            line.quantity = qty3((line.quantity or 0) + vl.change_qty)
            if line.quantity < 0:
                raise HTTPException(409, "%s would fall below nothing. Send it back and correct it." % (vl.description[:60]))
            line.amount = money(line.quantity * (line.rate or 0))
        else:
            # An extra item is grouped under the variation that brought it: V1, V2.
            new = models.DBBoqLine(boq_id=boq.id, revision_id=nxt.id, key=boq_new_key(), kind="item",
                                   group_code="V%d" % (vo.sequence or 1),
                                   description=vl.description, uom=vl.uom, quantity=qty3(vl.change_qty), rate=unit_rate(vl.rate),
                                   amount=money(vl.change_qty * vl.rate), remarks=vl.remarks or "")
            at = len(copies)
            if vl.section_key and vl.section_key in by_key:
                at = copies.index(by_key[vl.section_key]) + 1
                while at < len(copies) and copies[at].kind != "section":
                    at += 1                                   # the end of that section
            copies.insert(at, new)
            added.append(new)
    for i, l in enumerate(copies):
        l.display_order = i
        db.add(l)
    db.flush()
    boq_issue_codes(db, client.id, copies)                    # the extra items get their codes from the item master
    boq_stamp_item_ids(db, client.id, copies)
    boq.current_rev = nxt.rev_no
    # The client's work order drawn from this BOQ follows it.
    for wo in [w for w in boq_client_orders(db, boq) if w.status not in ("Closed", "Rejected")]:
        wo.boq_id = boq.id
        lines = db.query(models.DBWorkOrderLine).filter(models.DBWorkOrderLine.work_order_id == wo.id).all()
        for vl in db.query(models.DBBoqVariationLine).filter(models.DBBoqVariationLine.variation_id == vo.id).all():
            if vl.kind == "quantity":
                code = (by_key[vl.boq_key].item_code or "").upper()
                wl = next((x for x in lines if (x.fg_code or "").upper() == code and code), None)
                if wl:
                    wl.qty = qty3((wl.qty or 0) + vl.change_qty)
                    wl.amount = money(wl.qty * (wl.rate or 0))
        for new in added:
            if new.item_code and not any((x.fg_code or "").upper() == new.item_code.upper() for x in lines):
                db.add(models.DBWorkOrderLine(work_order_id=wo.id, fg_code=new.item_code, item_name=new.description.split("\n")[0][:200],
                                              description=new.description.split("\n")[0][:300], qty=new.quantity, uom=new.uom,
                                              rate=new.rate, amount=new.amount))
        db.flush()
        wo.total_value = money(sum(money(x.amount) for x in db.query(models.DBWorkOrderLine).filter(
            models.DBWorkOrderLine.work_order_id == wo.id).all()))
    vo.applied_rev = nxt.rev_no
    return nxt


# Names this module only needs once it is running. They come from modules that in turn need this one,
# so they are imported last, after everything above has been defined.
from app.services.approvals import chain_rung, hierarchy_chain, raised_by_owner
from app.services.client_billing import billed_qty_to_date, measured_to_date
from app.services.subcontract_billing import sub_bill_step_name
