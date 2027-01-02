"""What is raised outside Accounts, and its way into the books.

Machinery hire bills, plant expenses, fuel, repairs and formwork hire are recorded where the machines are. None of it was
in the bank book, the supplier's ledger or the profit and loss until accounts typed it again. Here every such record is listed
until it is in the books one of two ways:

    a supplier bill      drawn from one or more records of the same supplier, as a draft for accounts to check and accept.
                         From there it is any supplier bill: payables, ledger, payment approval, bank file, GST, Tally. What is
                         paid on it is shown back on the records it came from
    already in the books somebody in accounts says it was entered by hand before, and where

The project's cost goes on being counted from the plant registers, so a bill drawn here adds nothing to it
(services/projects.py reads `plant_share_of_bills`).

Tender deposits (EMD) and contractors' mobilisation advances are listed too: they are paid straight from the list, against the
tender or the work order.
"""
from fastapi import HTTPException

from app import models
from app.core.audit import log_audit
from app.core.currency import inr, money
from app.core.dates import days_after
from app.core.serials import next_sequence_number
from app.models.books_links import DBBooksLink
from app.services.invoicing import BILL_DEAD, refuse_duplicate_bill

BILLED = ("hire", "expense", "fuel", "repair", "formwork")          # these become supplier bills
PAID = ("emd", "emd_return", "sub_advance")                         # these are paid or received from the list
NO_CASH_EMD = ("BG", "Exempt")                                      # a guarantee or an exemption moves no money
DECIDED = ("WON", "LOST", "DROPPED")
WHERE = "Accounts > Pay & Receive > Not in Accounts yet"
LABEL = {"hire": "Machinery hire bill", "expense": "Plant expense", "fuel": "Fuel", "repair": "Machine repair",
         "formwork": "Formwork hire", "emd": "Tender deposit (EMD)", "emd_return": "Tender deposit back",
         "sub_advance": "Mobilisation advance"}


def live_links(db, client_id):
    """The links that still hold: a bill that was cancelled, rejected or deleted gives its records back."""
    links = db.query(DBBooksLink).filter(DBBooksLink.client_id == client_id).order_by(DBBooksLink.id).all()
    ids = {l.bill_id for l in links if l.bill_id}
    alive = {b.id for b in db.query(models.DBBill).filter(models.DBBill.client_id == client_id, models.DBBill.id.in_(ids)).all()
             if (b.status or "") not in BILL_DEAD and (b.approval_status or "none") != "rejected"} if ids else set()
    return [l for l in links if not l.bill_id or l.bill_id in alive]


def plant_share_of_bills(db, client_id):
    """{bill id: 1.0} for the bills drawn from the plant registers, whose cost the project already carries from there."""
    return {i: 1.0 for (i,) in db.query(DBBooksLink.bill_id).filter(
        DBBooksLink.client_id == client_id, DBBooksLink.bill_id.isnot(None)).distinct().all()}


def bill_of(db, client_id, source, source_id):
    """The live bill a record is in, if it is in one."""
    for l in live_links(db, client_id):
        if l.bill_id and l.source == source and l.source_id == source_id:
            return db.get(models.DBBill, l.bill_id)
    return None


def refuse_if_billed(db, client_id, source, source_id, doing):
    b = bill_of(db, client_id, source, source_id)
    if b is not None:
        raise HTTPException(409, "It is in Accounts on %s, so it cannot be %s. Cancel that bill first." % (b.number or "a supplier bill", doing))


def pay_from_accounts(db, client_id, source, source_id):
    """Paying is Accounts' work: a payment written only on the plant's own screen never left the bank book."""
    b = bill_of(db, client_id, source, source_id)
    if b is not None:
        raise HTTPException(409, "This is in Accounts on %s. Pay it there; the payment shows here by itself." % (b.number or "a supplier bill"))
    raise HTTPException(409, "Payments are made from Accounts, so they reach the bank book. Accounts bring this in under %s and pay it there." % WHERE)


# --- the records ---------------------------------------------------------------------------------------------------------

def _records(db, client_id):
    """Every record that should be in the books, whatever has become of it: [dict]."""
    c, out = client_id, []
    assets = {a.id: a for a in db.query(models.DBAsset).filter(models.DBAsset.client_id == c).all()}
    providers = {p.id: p.name or "" for p in db.query(models.DBPlantRentalProvider).filter(models.DBPlantRentalProvider.client_id == c).all()}
    rentals = {r.id: r for r in db.query(models.DBPlantRental).filter(models.DBPlantRental.client_id == c).all()}

    def machine(asset_id):
        a = assets.get(asset_id)
        return " ".join(x for x in ((a.code or ""), (a.name or "")) if x) if a else ""

    def add(source, source_id, number, what, on, party, amount, job_id=None, paid=0.0, invoice="", note="", blocked="", running=False):
        out.append({"key": "%s:%d" % (source, source_id), "source": source, "id": source_id, "kind": LABEL[source], "number": number or "",
                    "what": what, "date": (on or "")[:10], "party": (party or "").strip(), "amount": money(amount), "job_id": job_id,
                    "paid_before": money(paid), "invoice_no": invoice or "", "note": note, "blocked": blocked, "running": running})

    for i in db.query(models.DBPlantRentalInvoice).filter(models.DBPlantRentalInvoice.client_id == c).all():
        r = rentals.get(i.rental_id)
        if r is None:
            continue
        a = assets.get(r.asset_id)
        add("hire", i.id, i.invoice_no, "%s, %s%s" % (machine(r.asset_id), r.number or "", (" %s to %s" % (i.period_from, i.period_to)) if i.period_from else ""),
            i.invoice_date, providers.get(r.provider_id, ""), i.amount, a.current_job_id if a else None, i.paid, i.invoice_no,
            blocked="Disputed with the owner: settle the amount first." if i.verification_status == "Disputed" else "")
    paid = {}
    for p in db.query(models.DBPlantExpensePayment).filter(models.DBPlantExpensePayment.client_id == c).all():
        paid[p.expense_id] = paid.get(p.expense_id, 0.0) + (p.amount or 0)
    for e in db.query(models.DBPlantExpense).filter(models.DBPlantExpense.client_id == c, models.DBPlantExpense.approval_status == "Approved").all():
        add("expense", e.id, e.number, "%s, %s: %s" % (e.category or "Other", machine(e.asset_id), e.description or ""), e.spent_on, e.vendor, e.amount, e.job_id,
            paid.get(e.id) or (e.amount if e.payment_status == "Paid" else 0.0), e.invoice_no)
    for f in db.query(models.DBPlantFuel).filter(models.DBPlantFuel.client_id == c).all():
        add("fuel", f.id, f.number, "%g L %s, %s" % (f.litres or 0, f.fuel_type or "fuel", machine(f.asset_id)), f.filled_at, f.supplier, f.amount, f.job_id, invoice=f.voucher_no)
    for s in db.query(models.DBAssetService).filter(models.DBAssetService.client_id == c, models.DBAssetService.status == "Completed",
                                                    models.DBAssetService.total_cost > 0).all():
        add("repair", s.id, s.number, "%s, %s: %s" % (s.kind or "Repair", machine(s.asset_id), (s.work_performed or s.description or "")[:120]),
            s.completed_on or s.service_on, s.vendor, s.total_cost, s.job_id, invoice=s.invoice_no)
    from app.routers.formwork_hire import hire_rows
    for h, _, _, st in hire_rows(db, c):
        out_still = st["out"] > 0
        add("formwork", h.id, h.number, "%s: %s" % (h.kind or "Formwork", h.description or ""), h.start_date, providers.get(h.provider_id, ""), st["payable"], h.job_id,
            st["paid"], note="Still on hire: charged up to today." if out_still else "", running=out_still)
    return out


def _covered(links):
    got = {}
    for l in links:
        k = "%s:%d" % (l.source, l.source_id)
        got[k] = money(got.get(k, 0.0) + (l.amount or 0))
    return got


def emd_state(db, client_id, lead, covered=None):
    """(paid out, come back) on a tender's deposit, as the bank book - or accounts' word - has it."""
    from app.services.crm import settled_on
    covered = _covered(live_links(db, client_id)) if covered is None else covered
    return (money(settled_on(db, client_id, "emd", lead.id) + covered.get("emd:%d" % lead.id, 0.0)),
            money(settled_on(db, client_id, "emd_return", lead.id) + covered.get("emd_return:%d" % lead.id, 0.0)))


def _to_pay(db, client_id, covered):
    """Deposits and mobilisation advances: paid, or received back, straight from the list."""
    out = []

    def add(source, source_id, number, what, on, party, amount, job_id=None, note="", late=False):
        out.append({"key": "%s:%d" % (source, source_id), "source": source, "id": source_id, "kind": LABEL[source], "number": number, "what": what,
                    "date": (on or "")[:10], "party": party or "", "amount": money(amount), "waiting": money(amount), "job_id": job_id, "paid_before": 0.0,
                    "invoice_no": "", "note": note, "blocked": "", "running": False, "action": "receive" if source == "emd_return" else "pay", "late": late})
    for l in db.query(models.DBLead).filter(models.DBLead.client_id == client_id, models.DBLead.emd_amount > 0).all():
        if (l.emd_mode or "") in NO_CASH_EMD:
            continue
        paid, back = emd_state(db, client_id, l, covered)
        name = l.customer_name or l.title or ""
        left = money((l.emd_amount or 0) - paid)
        if left > 0.005:
            if l.emd_returned_on and not paid:
                continue                                     # out and back before this was kept: nothing is out now
            if l.emd_paid_on and not paid:
                add("emd", l.id, l.number, l.title or "", l.emd_paid_on, name, left,
                    note="The tender says paid on %s, but it is not in the bank book. Enter it with that date." % l.emd_paid_on, late=True)
            elif paid or l.status not in DECIDED:
                add("emd", l.id, l.number, l.title or "", l.bid_due_on, name, left, note="Bid due %s." % l.bid_due_on if l.bid_due_on else "")
        out_now = money(paid - back)
        if out_now > 0.005 and (l.emd_returned_on or l.status in DECIDED):
            add("emd_return", l.id, l.number, l.title or "", l.emd_returned_on, name, out_now, late=bool(l.emd_returned_on),
                note=("The tender says it came back on %s. Enter it with that date." % l.emd_returned_on) if l.emd_returned_on
                else "The tender is %s: ask for it back." % (l.status or "").lower())
    from app.services.crm import advance_paid
    contractors = {c.id: c.company_name or "" for c in db.query(models.DBContractor).filter(models.DBContractor.client_id == client_id).all()}
    for o in db.query(models.DBSubcontractOrder).filter(models.DBSubcontractOrder.client_id == client_id, models.DBSubcontractOrder.mobilization_advance_amount > 0,
                                                        models.DBSubcontractOrder.status.in_(("APPROVED", "EXECUTED"))).all():
        left = money((o.mobilization_advance_amount or 0) - advance_paid(db, client_id, o.id) - covered.get("sub_advance:%d" % o.id, 0.0))
        if left > 0.005:
            add("sub_advance", o.id, o.wo_number or "", "Advance agreed on the work order", "", contractors.get(o.contractor_id, ""), left, o.job_id,
                note="Once paid here, the contractor's RA bills take it back.")
    return out


def waiting(db, client_id):
    """Everything raised outside Accounts that is not in the books yet, oldest first, and what was marked as already there."""
    links = live_links(db, client_id)
    covered = _covered(links)
    jobs = {j.id: ("%s %s" % (j.number or "", j.name or "")).strip() for j in db.query(models.DBJob).filter(models.DBJob.client_id == client_id).all()}
    records = _records(db, client_id)
    rows = []
    for r in records:
        r["waiting"] = money(r["amount"] - covered.get(r["key"], 0.0))
        if r["waiting"] > 0.005:
            rows.append({**r, "action": "bill", "late": not r["running"]})
    rows += _to_pay(db, client_id, covered)
    rows.sort(key=lambda r: (r["date"] or "9999", r["key"]))
    for r in rows:
        r["project"] = jobs.get(r["job_id"], "")
    numbers = {r["key"]: r["number"] for r in records}
    marked = [{"id": l.id, "kind": LABEL.get(l.source, l.source), "number": numbers.get("%s:%d" % (l.source, l.source_id), ""), "amount": money(l.amount),
               "note": l.note or "", "by": l.by_name or "", "at": (l.created_at or "")[:10]} for l in reversed(links) if not l.bill_id][:200]
    total = lambda *actions: money(sum(r["waiting"] for r in rows if r["action"] in actions))
    return {"rows": rows, "marked": marked, "summary": {"bill": total("bill"), "pay": total("pay"), "receive": total("receive"), "count": len(rows)}}


# --- bringing them in ----------------------------------------------------------------------------------------------------

def _chosen(db, client, keys, kinds):
    # One at a time for a company: two people pressing the button together cannot both bill the same record.
    db.query(models.DBClient.id).filter(models.DBClient.id == client.id).with_for_update().first()
    keys = list(dict.fromkeys(keys or []))
    if not keys:
        raise HTTPException(400, "Choose at least one line.")
    there = {r["key"]: r for r in waiting(db, client.id)["rows"]}
    gone = [k for k in keys if k not in there]
    if gone:
        raise HTTPException(409, "Some of these are in the books already. Refresh the list and choose again.")
    rows = [there[k] for k in keys]
    if any(r["action"] not in kinds for r in rows):
        raise HTTPException(400, "A deposit or an advance is paid from the list, not billed.")
    return rows


def make_bill(db, client, body, who, request=None):
    """One draft supplier bill for the chosen records, all of one supplier. Committed here."""
    from app.services.crm import norm_name
    from app.services.procurement import supplier_payment_days
    rows = _chosen(db, client, body.keys, ("bill",))
    for r in rows:
        if r["blocked"]:
            raise HTTPException(409, "%s: %s" % (r["number"] or r["kind"], r["blocked"]))
    names = {norm_name(r["party"]): r["party"] for r in rows if r["party"]}
    if len(names) > 1:
        raise HTTPException(400, "These are from different suppliers (%s). One bill is from one supplier." % ", ".join(sorted(names.values())))
    vendor = (body.vendor_name or "").strip() or next(iter(names.values()), "")
    if not vendor:
        raise HTTPException(400, "Who is the supplier? None is written on these.")
    invoice = (body.invoice_no or "").strip()[:80] or (rows[0]["invoice_no"] if len(rows) == 1 else "")
    number = next_sequence_number(db, models.DBBill, client.id, "BILL-")
    if invoice:
        refuse_duplicate_bill(db, client.id, vendor, invoice, number)
    from app.services.money import entry_date
    issued = entry_date(body.bill_date or max(r["date"] for r in rows) or "", "The bill's date")
    jobs = {r["job_id"] for r in rows}
    amount = money(sum(r["waiting"] for r in rows))
    bill = models.DBBill(
        client_id=client.id, number=number, vendor_name=vendor[:200], issue_date=issued,
        due_date=days_after(issued, supplier_payment_days(db, client.id, vendor)), amount=amount, tax_amount=0.0, total=amount,
        status="Draft", category="plant", reference=invoice, job_id=jobs.pop() if len(jobs) == 1 else None,
        notes="From %s. Check it against the supplier's bill, and enter its GST, before accepting it." % ", ".join(
            r["number"] or r["kind"] for r in rows)[:400])
    db.add(bill)
    db.flush()
    for r in rows:
        db.add(models.DBBillLineItem(bill_id=bill.id, description=("%s %s - %s" % (r["kind"], r["number"], r["what"]))[:500], qty=1, price=r["waiting"], tax_rate="0%"))
        db.add(DBBooksLink(client_id=client.id, source=r["source"], source_id=r["id"], bill_id=bill.id, amount=r["waiting"], paid_before=r["paid_before"], by_name=who))
    log_audit(db, client.id, "bill_from_plant", "bill", bill.id, bill.number, "%s: %s" % (vendor, inr(amount)), request)
    db.commit()
    return {"ok": True, "bill": {"id": bill.id, "number": bill.number, "total": amount},
            "message": "%s drawn up for %s, %s. It is a draft: check it under Supplier Bills, then accept it." % (bill.number, vendor, inr(amount))}


def mark_in_books(db, client, body, who, request=None):
    """These were entered in the books by hand before: taken off the list, with who said so and where they are."""
    note = (body.note or "").strip()
    if len(note) < 3:
        raise HTTPException(400, "Say where it is in the books: the bill or voucher number, or why it is not needed.")
    rows = _chosen(db, client, body.keys, ("bill", "pay", "receive"))
    for r in rows:
        db.add(DBBooksLink(client_id=client.id, source=r["source"], source_id=r["id"], bill_id=None, amount=r["waiting"], paid_before=r["paid_before"],
                           note=note[:300], by_name=who))
        log_audit(db, client.id, "marked_in_books", r["source"], r["id"], r["number"], "%s: %s" % (inr(r["waiting"]), note[:200]), request)
    db.commit()
    return {"ok": True, "message": "%d line%s marked as already in the books." % (len(rows), "" if len(rows) == 1 else "s")}


def unmark(db, client, link_id, request=None):
    l = db.query(DBBooksLink).filter(DBBooksLink.id == link_id, DBBooksLink.client_id == client.id, DBBooksLink.bill_id.is_(None)).first()
    if l is None:
        raise HTTPException(404, "That mark is not there any more.")
    log_audit(db, client.id, "unmarked_in_books", l.source, l.source_id, "", "%s: %s" % (inr(l.amount), l.note or ""), request)
    db.delete(l)
    db.commit()
    return {"ok": True, "message": "Back on the list."}


# --- what is paid on the bill, shown back on the records ---------------------------------------------------------------

def show_payments(db, bill, worth):
    """Called whenever what is paid on a supplier bill changes: the hire bill, expense or formwork hire behind it shows the same
    payments. A bill is often more than its records (GST on top), so each record is paid in the proportion the bill is. What its
    own register showed as paid before the bill was drawn is not shown twice."""
    links = db.query(DBBooksLink).filter(DBBooksLink.client_id == bill.client_id, DBBooksLink.bill_id == bill.id).all()
    if not links:
        return
    entries = db.query(models.DBMoneyEntry).filter(
        models.DBMoneyEntry.client_id == bill.client_id, models.DBMoneyEntry.doc_type == "supplier_bill", models.DBMoneyEntry.doc_id == bill.id,
        models.DBMoneyEntry.voided.is_(False)).order_by(models.DBMoneyEntry.paid_on, models.DBMoneyEntry.id).all()
    for model in (models.DBPlantExpensePayment, models.DBFormworkPayment):
        db.query(model).filter(model.client_id == bill.client_id, model.bill_id == bill.id).delete(synchronize_session=False)
    for l in links:
        before, shown, so_far, parts = money(l.paid_before), 0.0, 0.0, []
        for e in entries:
            so_far += e.amount or 0
            share = min(1.0, so_far / worth) if worth > 0 else 1.0
            now = max(0.0, money((l.amount or 0) * share) - before)
            if money(now - shown) > 0:
                parts.append((money(now - shown), e.paid_on or "", e.reference or e.number or "", e.recorded_by_name or "Accounts"))
                shown = now
        if l.source == "hire":
            i = db.get(models.DBPlantRentalInvoice, l.source_id)
            if i is not None:
                i.paid = money(before + shown)
                if parts:
                    i.paid_on, i.payment_ref = parts[-1][1], parts[-1][2][:80]
                elif not before:
                    i.paid_on, i.payment_ref = "", ""
        elif l.source == "expense":
            e = db.get(models.DBPlantExpense, l.source_id)
            if e is not None:
                for amount, on, ref, by in parts:
                    db.add(models.DBPlantExpensePayment(client_id=bill.client_id, expense_id=e.id, amount=amount, paid_on=on, reference=ref[:80], recorded_by=by, bill_id=bill.id))
                total = money(before + shown)
                e.payment_status = "Paid" if total >= (e.amount or 0) - 0.009 else "Part paid" if total > 0 else "Unpaid"
                e.payment_ref = parts[-1][2][:80] if parts else (e.payment_ref if before else "")
        elif l.source == "formwork":
            for amount, on, ref, by in parts:
                db.add(models.DBFormworkPayment(client_id=bill.client_id, hire_id=l.source_id, amount=amount, paid_on=on, reference=ref[:80], recorded_by=by, bill_id=bill.id))
    db.flush()


def forget_bill(db, client_id, bill_id):
    """A bill being deleted gives its records back to the list."""
    db.query(DBBooksLink).filter(DBBooksLink.client_id == client_id, DBBooksLink.bill_id == bill_id).delete(synchronize_session=False)
