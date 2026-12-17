"""The subcontract orders endpoints."""
import base64
import io
import json
import os
import re
from types import SimpleNamespace
from datetime import date, datetime

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import func as sqlfunc, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.validators import import_guard
from app import models
from app.documents import sheet_forms
from app.db import get_db, get_read_db

from app.constants.approvals import GONE_STATUSES
from app.constants.boq import BOQ_HEADER_ALIASES, BOQ_PRICED
from app.constants.subcontract_orders import (
    REGISTRATION_DOCUMENTS,
    WIPE_PHRASE,
    WO_CLAUSE_CATEGORIES,
    WO_EDITABLE,
    WO_TRANSITIONS,
)
from app.core.audit import log_audit
from app.core.auth import (
    STAFF_VIEWER,
    get_client_user,
    require_erp_read,
    require_items_access,
    require_owner,
    session_can,
    session_employee,
    wo_actor,
)
from app.core.auth import is_colleague, refuse_colleague
from app.core.auth import holds_master_or, master_or  # noqa: F401
from app.core.permissions import employee_can
from app.services.document_authors import raised_line
from app.services import approval_steps
from app.core.config import logger
from app.core.currency import format_money_plain, inr, money, qty3, sheet_number, unit_rate
from app.core.dates import financial_year_label
from app.core.files import file_counts, file_headers, image_data_url, served_type
from app.core.gst import state_from_gstin
from app.core.notifications import default_from_email, notify, notify_employee, send_email_background
from app.core.queries import prime, prime_chains
from app.core.serials import next_wo_number
from app.core.sheets import (
    map_headers_with,
    mapping_report,
    read_sheet_rows,
    rows_from,
    sheet_note,
    sheet_response,
)
from app.core.tenant_settings import put_setting
from app.core.units import UNITS_OF_MEASURE
from app.documents import form_pdf
from app.documents.forms import (
    WO_STANDARD_TERMS,
    form_pdf_response,
    registration_form_spec,
    wo_document_payload,
    wo_form_spec,
)
from app.documents.letterhead import company_terms, fill_terms, letterhead
from app.routers.client_orders import erp_delete_work_order
from app.schemas.subcontract_orders import (
    BoqIn,
    BusinessUnitIn,
    ChargeBudgetIn,
    ContractorIn,
    ProjectBudgetIn,
    TermsIn,
    WoActionIn,
    WorkOrderHeadIn,
    WorkTypeIn,
)
from app.services.approvals import owner_label, raised_by_owner
from app.services.boq import boq_given_to_contractors, boq_over_allotments, boq_parts_of, boq_tie_subcontract_lines, same_unit
from app.services.boq_outline import (
    arrange_schedule,
    blended_rate,
    boq_current_lines,
    header_row,
    headings_over,
    line_materials,
    make_cumulative,
    order_outline,
    rate_suggestions,
    split_cumulative,
    schedule_row_out,
    unpriced_lines,
)
from app.services.crm import norm_name
from app.services.subcontract_orders import (
    wo_tell_master,
    _vendor_or_404,
    _vendor_report,
    budget_breaks_vendor_limit,
    cascade_delete_referrers,
    contractor_dict,
    contractor_form_fields,
    contractor_or_404,
    ensure_company_unit,
    may_administer,
    next_vendor_code,
    prime_wo_item_counts,
    record_wo_action,
    recost_order,
    registration_form_data,
    run_bulk_delete,
    seed_work_types,
    wo_apply,
    wo_billing_cycle,
    wo_budget_rows,
    wo_chain_rows,
    wo_changes,
    wo_committed_by_budget,
    wo_copy_lines,
    wo_decide_step,
    wo_delete_order_now,
    wo_delete_report,
    wo_department_choices,
    wo_department_for,
    wo_department_sites,
    wo_dict,
    wo_involved_ids,
    wo_matches,
    wo_or_404,
    wo_percent,
    wo_snapshot,
    wo_step_name,
    wo_valid_budget_id,
    work_type_dict,
)
from app.validators.common import clean_rich_text, clean_tax_ids
from app.core.queries import by_id
from app.schemas.subcontract_orders import CloseOrderIn
from app.services.subcontract_rules import (
    check_order_dates,
    checked_date,
    owned_or_400,
    registration_missing,
    statutory_tds,
    tds_enforced,
)


router = APIRouter()


@router.get("/api/wo/orders/{order_id}/access")
def wo_access_get(order_id: int, request: Request, db: Session = Depends(get_db)):
    """Who may see this order besides the owner: the one who made it, those who sign it, and whoever
    was let in. The owner and the maker choose the last."""
    client = require_erp_read(request, db)
    order = wo_or_404(db, client.id, order_id)
    # Whoever made it or the Master - not head office, which sees every order but did not make this one.
    me = session_employee(request, db)
    if me and order.submitted_by != me.id and not employee_can(me, "workorders.share"):
        raise HTTPException(403, "Only the Master, whoever made the order, or whoever the Master gave \"Choose who sees any work order\" decides who sees it.")
    shared = {r[0] for r in db.query(models.DBOrderAccess.employee_id).filter(models.DBOrderAccess.order_id == order.id).all()}
    route = {r.approver_id for r in wo_chain_rows(db, order.id) if r.approver_id}
    people = []
    for e in db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client.id).order_by(models.DBEmployee.first_name).all():
        if (e.status or "active") in GONE_STATUSES or e.id == order.submitted_by:
            continue
        people.append({"id": e.id, "name": ("%s %s" % (e.first_name or "", e.last_name or "")).strip(),
                       "department": getattr(e, "department", "") or "", "shared": e.id in shared, "on_route": e.id in route})
    return {"people": people}


@router.put("/api/wo/orders/{order_id}/access")
def wo_access_put(order_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    order = wo_or_404(db, client.id, order_id)
    # Whoever made it or the Master - not head office, which sees every order but did not make this one.
    me = session_employee(request, db)
    if me and order.submitted_by != me.id and not employee_can(me, "workorders.share"):
        raise HTTPException(403, "Only the Master, whoever made the order, or whoever the Master gave \"Choose who sees any work order\" decides who sees it.")
    want = {int(i) for i in (body.get("employee_ids") or []) if str(i).isdigit() or isinstance(i, int)}
    valid = {r[0] for r in db.query(models.DBEmployee.id).filter(models.DBEmployee.client_id == client.id, models.DBEmployee.id.in_(list(want) or [0])).all()}
    db.query(models.DBOrderAccess).filter(models.DBOrderAccess.order_id == order.id).delete(synchronize_session=False)
    for emp_id in sorted(valid):
        db.add(models.DBOrderAccess(client_id=client.id, order_id=order.id, employee_id=emp_id))
    log_audit(db, client.id, "subcontract_shared", "subcontract_order", order.id, order.wo_number or "",
              "%d people" % len(valid), request)
    db.commit()
    return {"ok": True, "message": "%s is shared with %d %s." % (order.wo_number, len(valid), "person" if len(valid) == 1 else "people")}


@router.get("/api/wo/orders/{order_id}/document")
def wo_document(order_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    return wo_document_payload(db, client, wo_or_404(db, client.id, order_id))


# Only an order that has been approved goes to the sub contractor: a draft or one waiting for a decision is still ours.
WO_EMAILABLE = ("APPROVED", "EXECUTED", "CLOSED")


def wo_email_draft(db, client, order):
    con = by_id(db, models.DBContractor, order.contractor_id)
    company = client.company_name or "Our company"
    what = (" for " + order.subject) if order.subject else ""
    return {"to": (con.email if con else "") or "", "contractor": con.company_name if con else "",
            "subject": "Work order %s%s - %s" % (order.wo_number, what, company),
            "body": "Dear %s,\n\nPlease find our work order %s%s attached. Kindly sign and return a copy "
                    "as your acceptance, and let us know when you can start.\n\nRegards,\n%s"
                    % ((con.contact_person or con.company_name) if con else "Sir/Madam", order.wo_number, what, company),
            "attachment": "%s.pdf" % re.sub(r"[^A-Za-z0-9]+", "_", order.wo_number or "work_order").strip("_")}


@router.get("/api/wo/orders/{order_id}/email-draft")
def wo_email_draft_view(order_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    return wo_email_draft(db, client, wo_or_404(db, client.id, order_id))


@router.post("/api/wo/orders/{order_id}/send-email")
def wo_send_email(order_id: int, request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Emails the order, with its PDF, to the sub contractor. Sent only when somebody asks for it."""
    client, _, actor = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EMAILABLE:
        raise HTTPException(409, "%s can be emailed once it is approved. It is %s now." % (order.wo_number, (order.status or "").lower()))
    body = body or {}
    draft = wo_email_draft(db, client, order)
    to = (body.get("to") or draft["to"] or "").strip()
    if not re.match(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$", to):
        raise HTTPException(400, "Give a valid email address to send %s to." % order.wo_number)
    if not form_pdf.PDF_AVAILABLE:
        raise HTTPException(503, "The PDF library is not installed on this server, so the order cannot be attached.")
    subject = (body.get("subject") or draft["subject"]).strip()[:200]
    text = (body.get("body") or draft["body"]).strip()
    pdf = form_pdf.build_form_pdf(wo_form_spec(db, client, order))
    ok, message = send_email_background(
        to, subject, text, "%s <%s>" % (client.company_name or "Y ERP", default_from_email()), client_id=client.id,
        pdf_b64=base64.b64encode(pdf).decode(), pdf_filename=draft["attachment"])
    if not ok:
        raise HTTPException(502, "%s was not sent: %s" % (order.wo_number, message))
    log_audit(db, client.id, "subcontract_emailed", "subcontract_order", order.id, order.wo_number,
              "Sent to %s by %s" % (to, actor or "the Master"), request)
    db.commit()
    return {"ok": True, "to": to, "message": "%s sent to %s." % (order.wo_number, to)}


@router.get("/api/wo/orders/{order_id}/document.pdf")
def wo_document_pdf(order_id: int, request: Request, db: Session = Depends(get_db)):
    """The order as the document that gets signed.

    Rendered on the server rather than in the browser: this copy is attached
    to bills and produced in disputes, so what it looks like must not depend
    on which machine printed it or what was installed on it.
    """
    client = require_erp_read(request, db)
    order = wo_or_404(db, client.id, order_id)
    # The trade's ruled form is the default; the letter-style layout it
    # replaced stays one parameter away for anybody who preferred it.
    if request.query_params.get("style") != "letter":
        return form_pdf_response(wo_form_spec(db, client, order), order.wo_number or "work_order")
    doc = wo_document_payload(db, client, order)
    doc["raised_by"] = raised_line(db, order)

    from app.documents import wo_pdf
    if not wo_pdf.PDF_AVAILABLE:
        raise HTTPException(
            503, "The PDF library is not installed on this server, so the "
                 "order cannot be produced as a PDF. The schedule is still "
                 "available as a workbook.")
    pdf = wo_pdf.build_work_order_pdf(doc)
    name = re.sub(r"[^A-Za-z0-9]+", "_", doc["wo_number"] or "work_order")
    # Streamed with its length declared, so a two-hundred-line schedule shows
    # a real progress bar on a site connection instead of an empty tab.
    return StreamingResponse(
        io.BytesIO(pdf), media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="%s.pdf"' % name,
                 "Content-Length": str(len(pdf))})


@router.get("/api/wo/orders/{order_id}/boq.xlsx")
def wo_boq_xlsx(order_id: int, request: Request, db: Session = Depends(get_db)):
    """The schedule as a workbook, which is where it gets checked."""
    client = require_erp_read(request, db)
    order = wo_or_404(db, client.id, order_id)
    doc = wo_dict(db, order, detail=True)
    doc["company"] = client.company_name or ""

    # Headings as the sheet has them: their text in the description column and nothing priced against them.
    rows = [[i["activity_no"], i["item_code"], i["item_description"], i.get("material") or "", i["uom"],
             "" if i["is_header"] else i["quantity"], "" if i["is_header"] else i["unit_rate"],
             "" if i["is_header"] else i["total_amount"]] for i in doc["items"]]
    preamble = [
        ["Work Order", "", "", "", "", "", "", doc["company"]],
        ["No: " + doc["wo_number"] + ("  (" + doc["status"] + ")")],
        ["Contractor: " + doc["contractor"]],
        ["Project: " + doc["project"]],
        ["Subject: " + doc["subject"]],
        [],
    ]
    closing = [
        [],
        ["", "", "", "", "", "", "Gross", doc["gross_amount"]],
        ["", "", "", "", "", "", "GST @ %s%%" % doc["gst_rate"], doc["gst_amount"]],
        ["", "", "", "", "", "", "TDS @ %s%%" % doc["tds_rate"], -doc["tds_amount"]],
        ["", "", "", "", "", "", "Net order value", doc["net_order_value"]],
    ]
    return sheet_response(
        ["Activity", "Item Code", "Description", "Material", "UOM", "Quantity", "Rate", "Amount"],
        rows, "work_order_%s.xlsx" % re.sub(r"[^A-Za-z0-9]+", "_", doc["wo_number"]), raised_by=raised_line(db, order),
        preamble=preamble, closing=closing)


@router.get("/api/wo/business-units")
def wo_list_business_units(request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    ensure_company_unit(db, client)
    rows = db.query(models.DBBusinessUnit).filter(
        models.DBBusinessUnit.client_id == client.id).order_by(
            models.DBBusinessUnit.name).all()
    return {"business_units": [
        {"id": b.id, "name": b.name or "", "code": b.code or "",
         "gstin": b.gstin or "", "pan": b.pan or "", "address": b.address or "",
         "logo_url": b.logo_url or ""}
        for b in rows]}


@router.post("/api/wo/business-units")
def wo_create_business_unit(body: BusinessUnitIn, request: Request,
                            db: Session = Depends(get_db)):
    client = require_items_access(request, db, "workorders.manage")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "The business unit needs a name")
    unit = models.DBBusinessUnit(
        client_id=client.id, name=name, code=(body.code or "").strip().upper(),
        gstin=(body.gstin or "").strip().upper(), pan=(body.pan or "").strip().upper(),
        address=(body.address or "").strip(),
        logo_url=(body.logo_url or "").strip())
    db.add(unit)
    db.commit()
    db.refresh(unit)
    return {"id": unit.id, "name": unit.name, "message": name + " added."}


@router.get("/api/wo/contractors/{con_id}/documents/{key}")
def wo_contractor_document(con_id: int, key: str, request: Request, db: Session = Depends(get_read_db)):
    """One of the registration form's uploaded documents, as the file it was given."""
    client = require_erp_read(request, db)
    con = db.query(models.DBContractor).filter(models.DBContractor.id == con_id,
                                                models.DBContractor.client_id == client.id).first()
    if not con:
        raise HTTPException(404, "Contractor not found")
    try:
        files = json.loads(con.document_files or "{}")
    except Exception:
        files = {}
    entry = files.get(key)
    if not entry or not entry.get("data"):
        raise HTTPException(404, "No file has been uploaded for that document.")
    m = re.match(r"^data:([^;]+);base64,(.+)$", entry["data"], re.DOTALL)
    if not m:
        raise HTTPException(500, "That file could not be read back.")
    media, raw = served_type(m.group(1)), base64.b64decode(m.group(2))
    name = re.sub(r'[^A-Za-z0-9._ -]', "_", entry.get("name") or (key + ".bin"))
    return StreamingResponse(io.BytesIO(raw), media_type=media,
        headers=dict(file_headers(media), **{
            "Content-Disposition": '%s; filename="%s"' % ("inline" if media != "application/octet-stream" else "attachment", name)}))


@router.get("/api/wo/contractors")
def wo_list_contractors(request: Request, q: str = "", status: str = "", db: Session = Depends(get_read_db)):
    client = require_erp_read(request, db)
    query = db.query(models.DBContractor).filter(
        models.DBContractor.client_id == client.id)
    if q:
        query = query.filter(or_(
            models.DBContractor.company_name.ilike("%" + q + "%"),
            models.DBContractor.vendor_code.ilike("%" + q + "%"),
            models.DBContractor.nature_of_work.ilike("%" + q + "%"),
            models.DBContractor.gst_number.ilike("%" + q + "%")))
    every = query.order_by(models.DBContractor.company_name).limit(2000).all()
    # The counts are of everybody, so each status tab shows its number
    # whichever tab is open.
    rows = [c for c in every if not status or (c.registration_status or "APPROVED") == status.upper()]
    # Whose turn it is on the ones waiting, so the list offers Approve to that person and tells the rest.
    me, waiting = session_employee(request, db), [c for c in rows if c.registration_status == "PENDING"]
    prime_chains(db, "contractor", [c.id for c in waiting])
    with_whom = {c.id: approval_steps.waits_with(db, "contractor", c) for c in waiting}
    master = me is None and not is_colleague(request)

    from app.services.subcontract_orders import contractor_projects
    on = contractor_projects(db, client.id, rows)

    def row(c):
        name, approver = with_whom.get(c.id, ("", None))
        return dict(contractor_dict(c), waiting_on=name, job_ids=on.get(c.id, []),
                    my_turn=c.id in with_whom and (master or (me is not None and approver == me.id)))
    return {"contractors": [row(c) for c in rows],
            "summary": {"registered": len([c for c in every if (c.registration_status or "APPROVED") == "APPROVED"]),
                        "pending": len([c for c in every if c.registration_status == "PENDING"]),
                        "sent_back": len([c for c in every if c.registration_status == "REJECTED"])}}


@router.post("/api/wo/contractors")
def wo_create_contractor(body: ContractorIn, request: Request,
                         db: Session = Depends(get_db)):
    # HO QS (or the Master) opens vendor codes, and so does anybody given "Register subcontractors": they register the
    # contractor and give its code (left blank, the next in the series). The form waits for approval as before.
    registers_only = not session_can(request, db, "vendors.create") and session_can(request, db, "contractors.register")
    client, actor_id, actor_name = wo_actor(request, db, "contractors.register" if registers_only else "vendors.create")
    name = (body.company_name or "").strip()
    if not name:
        raise HTTPException(400, "The contractor needs a company name")
    clash = db.query(models.DBContractor).filter(
        models.DBContractor.client_id == client.id,
        sqlfunc.lower(models.DBContractor.company_name) == name.lower()).first()
    if clash:
        raise HTTPException(409, "'" + name + "' is already on the contractor list")

    code = (body.vendor_code or "").strip().upper()
    if code and db.query(models.DBContractor).filter(
            models.DBContractor.client_id == client.id,
            sqlfunc.upper(models.DBContractor.vendor_code) == code).first():
        raise HTTPException(409, "Vendor code %s is already taken." % code)
    code = code or next_vendor_code(db, client.id)
    # The same checks an edit makes: a PAN or GSTIN typed wrong at
    # registration went straight onto work orders, bills and the TDS return.
    gstin, pan = clean_tax_ids(body.gst_number, body.pan)
    ifsc = (body.bank_ifsc or "").strip().upper()
    if ifsc and not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", ifsc):
        raise HTTPException(400, "An IFSC is eleven characters: four letters, a zero, then six (for example SBIN0001234).")

    # Registered by the owner, it is signed off as it is made. Registered by
    # somebody on site, it waits for someone with the right to approve it.
    owner = not is_colleague(request) and (actor_id is None or raised_by_owner(db, client.id, actor_id))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    con = models.DBContractor(
        client_id=client.id, company_name=name, vendor_code=code,
        contact_person=(body.contact_person or "").strip(),
        email=(body.email or "").strip(), phone_number=(body.phone_number or "").strip(),
        pan=pan, gst_number=gstin,
        bank_name=(body.bank_name or "").strip(),
        bank_account=re.sub(r"\s", "", body.bank_account or ""),
        bank_ifsc=ifsc,
        address=(body.address or "").strip(),
        registration_status="APPROVED" if owner else "PENDING",
        registered_by=actor_id, registered_by_name=actor_name,
        approved_by_name=(owner_label(db, client.id) if actor_id is None else actor_name) if owner else "",
        approved_at=now if owner else "")
    contractor_form_fields(con, body)
    if body.msme_type or body.udyam_no:
        from app.services.payouts import clean_msme
        con.msme_type, con.udyam_no = clean_msme(body.msme_type, body.udyam_no)
    db.add(con)
    log_audit(db, client.id, "contractor_created", "contractor", None, name, code, request)
    db.flush()
    step = None if owner else approval_steps.start(db, "contractor", con, actor_id)
    waits = approval_steps.name_of(db, step) if step is not None else ""
    db.commit()
    if not owner:
        approval_steps.tell(db, "contractor", con, "%s registered by %s. Approve the registration form before an order is issued to them."
                            % (code, actor_name))
        db.commit()
    db.refresh(con)
    return {"id": con.id, "vendor_code": con.vendor_code, "company_name": con.company_name,
            "registration_status": con.registration_status,
            "tds_rate": statutory_tds(con)[0], "tds_basis": statutory_tds(con)[1],
            "message": con.vendor_code + (" added." if owner else " registered - it now waits with %s." % waits)}


@router.get("/api/wo/work-types")
def wo_list_work_types(request: Request, department: str = "",
                       db: Session = Depends(get_db)):
    """The list to pick from, and separately what is waiting on an administrator."""
    client = require_erp_read(request, db)
    seed_work_types(db, client.id)
    rows = db.query(models.DBWorkType).filter(
        models.DBWorkType.client_id == client.id).order_by(
            models.DBWorkType.department, models.DBWorkType.name).all()
    active = [w for w in rows if (w.status or "active") == "active"]
    if department:
        # Narrowed to the discipline, but only when that leaves something to
        # pick: a business whose types are not filed by department would see
        # an empty list and no way to tell why.
        narrowed = [w for w in active if (w.department or "") == department]
        active = narrowed or active
    return {
        "work_types": [work_type_dict(w) for w in active],
        "requested": [work_type_dict(w) for w in rows if w.status == "requested"],
        "may_administer": may_administer(request, db, "worktypes.approve"),
    }


@router.post("/api/wo/work-types")
def wo_create_work_type(body: WorkTypeIn, request: Request,
                        db: Session = Depends(get_db)):
    """Added outright by an administrator, or asked for by anybody else."""
    client = require_items_access(request, db, "workorders.manage")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "The work type needs a name")
    clash = db.query(models.DBWorkType).filter(
        models.DBWorkType.client_id == client.id,
        sqlfunc.lower(models.DBWorkType.name) == name.lower()).first()
    if clash:
        raise HTTPException(
            409, "'%s' is already on the list%s." %
                 (name, " and waiting to be approved"
                  if clash.status == "requested" else ""))

    administers = may_administer(request, db, "worktypes.approve")
    _, actor_id, actor_name = wo_actor(request, db)
    work_type = models.DBWorkType(
        client_id=client.id, name=name, code=(body.code or "").strip().upper(),
        department=(body.department or "").strip(),
        status="active" if administers else "requested",
        requested_by=actor_id, requested_by_name=actor_name,
        request_reason=(body.request_reason or "").strip(),
        decided_by_name=actor_name if administers else "",
        decided_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S") if administers else "")
    db.add(work_type)
    db.commit()
    db.refresh(work_type)
    return {"work_type": work_type_dict(work_type),
            "message": (name + " added to the work types.") if administers else
                       ("Asked for '" + name + "'. It can be used once whoever "
                        "administers the system approves it.")}


@router.post("/api/wo/work-types/{type_id}/decide")
def wo_decide_work_type(type_id: int, request: Request, approve: bool = True,
                        db: Session = Depends(get_db)):
    client = require_items_access(request, db, "worktypes.approve")
    _, actor_id, actor_name = wo_actor(request, db, "worktypes.approve")
    work_type = db.query(models.DBWorkType).filter(
        models.DBWorkType.id == type_id,
        models.DBWorkType.client_id == client.id).first()
    if not work_type:
        raise HTTPException(404, "Work type not found")
    if work_type.status != "requested":
        raise HTTPException(409, "That work type has already been decided.")
    work_type.status = "active" if approve else "declined"
    work_type.decided_by_name = actor_name
    work_type.decided_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    db.commit()
    return {"work_type": work_type_dict(work_type),
            "message": "%s %s." % (work_type.name,
                                   "is now available" if approve else "was declined")}


@router.get("/api/wo/projects/{job_id}/budgets")
def wo_list_budgets(job_id: int, request: Request, order_id: int = 0,
                    db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    job = db.query(models.DBJob).filter(
        models.DBJob.id == job_id, models.DBJob.client_id == client.id).first()
    if not job:
        raise HTTPException(404, "Project not found")
    order = None
    if order_id:
        order = wo_or_404(db, client.id, order_id)
    rows = wo_budget_rows(db, client.id, job_id, order)
    return {
        "project": ("%s %s" % (job.number or "", job.name or "")).strip(),
        "job_budget": money(job.budget),
        "budgets": rows,
        "totals": {
            "allocated": money(sum(r["allocated"] for r in rows)),
            "committed": money(sum(r["committed"] + r["this_order"] for r in rows)),
            "available": money(sum(r["available"] for r in rows)),
        },
    }


@router.post("/api/wo/projects/{job_id}/budgets")
def wo_create_budget(job_id: int, body: ProjectBudgetIn, request: Request,
                     db: Session = Depends(get_db)):
    client = require_items_access(request, db, ("workorders.manage", "budget.edit"))
    job = db.query(models.DBJob).filter(
        models.DBJob.id == job_id, models.DBJob.client_id == client.id).first()
    if not job:
        raise HTTPException(404, "Project not found")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "The cost centre needs a name")
    budget_breaks_vendor_limit(db, client.id, body.order_id, body.allocated_amount)
    if money(body.allocated_amount or 0) < 0:
        raise HTTPException(400, "An allocation cannot be negative.")
    who, approver = budget_setter(request, db, client)
    budget = models.DBProjectBudget(
        client_id=client.id, job_id=job_id, name=name,
        code=(body.code or "").strip().upper(),
        department=(body.department or "").strip(),
        allocated_amount=money(body.allocated_amount or 0),
        notes=(body.notes or "").strip(), set_by_name=who, confirmed=approver,
        confirmed_by_name=who if approver else "")
    db.add(budget)
    db.flush()
    log_audit(db, client.id, "budget_allocated", "job", job_id, name,
              "%s allocated by %s%s" % (format_money_plain(budget.allocated_amount), who,
                                        "" if approver else " - to be confirmed by an approver"), request)
    db.commit()
    db.refresh(budget)
    return {"id": budget.id, "confirmed": approver,
            "message": name + " allocated " + format_money_plain(budget.allocated_amount) + "." +
            ("" if approver else " An approver confirms it when they approve an order that spends it.")}


@router.put("/api/wo/projects/budgets/{budget_id}")
def wo_update_budget(budget_id: int, body: ProjectBudgetIn, request: Request,
                     db: Session = Depends(get_db)):
    """Re-allocating is allowed; allocating less than is already committed is
    not, because the money has already been promised to somebody."""
    client = require_items_access(request, db, ("workorders.manage", "budget.edit"))
    budget = db.query(models.DBProjectBudget).filter(
        models.DBProjectBudget.id == budget_id,
        models.DBProjectBudget.client_id == client.id).first()
    if not budget:
        raise HTTPException(404, "Cost centre not found")
    wanted = money(body.allocated_amount or 0)
    if wanted < 0:
        raise HTTPException(400, "An allocation cannot be negative.")
    budget_breaks_vendor_limit(db, client.id, body.order_id, wanted)
    committed = wo_committed_by_budget(db, client.id).get(budget.id, 0.0)
    # Nought included: an allocation of nothing is read as one never set, which would let an order past the check.
    if committed > 0 and wanted < committed - 0.009:
        raise HTTPException(
            409, "%s is already committed against this cost centre. Cancel or "
                 "amend those orders before reducing the allocation below it."
                 % format_money_plain(committed))
    was = money(budget.allocated_amount or 0)
    who, approver = budget_setter(request, db, client)
    budget.name = (body.name or budget.name or "").strip()
    budget.code = (body.code or "").strip().upper()
    budget.department = (body.department or "").strip()
    budget.allocated_amount = wanted
    budget.notes = (body.notes or "").strip()
    if wanted > was + 0.009:
        # More money is a decision: somebody who cannot approve orders raising it leaves it to be confirmed.
        budget.set_by_name = who
        budget.confirmed = approver
        budget.confirmed_by_name = who if approver else ""
    elif approver and budget.confirmed is False:
        budget.confirmed, budget.confirmed_by_name = True, who
    log_audit(db, client.id, "budget_changed", "job", budget.job_id, budget.name,
              "%s -> %s by %s" % (format_money_plain(was), format_money_plain(wanted), who), request)
    db.commit()
    return {"id": budget.id, "confirmed": budget.confirmed is not False, "message": budget.name + " updated."}


def budget_setter(request, db, client):
    """(name, may approve orders) of whoever is setting a budget figure."""
    emp = session_employee(request, db)
    if emp is None:
        return owner_label(db, client.id), True
    from app.core.permissions import employee_can
    name = ("%s %s" % (emp.first_name or "", emp.last_name or "")).strip() or "staff"
    # The MD sets budgets too: what they allocate or raise is confirmed as they set it.
    return name, bool(employee_can(emp, "subcontracts.approve") or employee_can(emp, "budgets.approve"))


@router.get("/api/wo/vocabulary")
def wo_vocabulary(request: Request, db: Session = Depends(get_db)):
    """Everything the wizard needs to populate its pickers in one call."""
    client = require_erp_read(request, db)
    # Seeded first: its save would otherwise make every project already read go back to the database again.
    seed_work_types(db, client.id)
    jobs = db.query(models.DBJob).filter(
        models.DBJob.client_id == client.id).order_by(models.DBJob.id.desc()).all()
    types = db.query(models.DBWorkType).filter(
        models.DBWorkType.client_id == client.id,
        models.DBWorkType.status == "active").order_by(
            models.DBWorkType.department, models.DBWorkType.name).all()
    return {
        "departments": wo_department_choices(db, client.id),
        # The sites each department was added to, by name: one missing here is on no site.
        "department_sites": wo_department_sites(db, client.id),
        "uoms": list(UNITS_OF_MEASURE),
        "clause_categories": list(WO_CLAUSE_CATEGORIES),
        "statuses": list(WO_TRANSITIONS.keys()),
        "jobs": [{"id": j.id, "number": j.number, "name": j.name} for j in jobs],
        "work_types": [work_type_dict(w) for w in types],
        # The statutory choices, named rather than typed. A GST rate that is
        # not one of these is a typing mistake, and 194C is the section every
        # one of these orders is deducted under.
        "gst_rates": [0, 5, 12, 18, 28],
        "tds_options": [
            {"rate": 1, "label": "1% - Section 194C, individual or HUF"},
            {"rate": 2, "label": "2% - Section 194C, company or firm"},
            {"rate": 20, "label": "20% - Section 206AA, no PAN given"},
            {"rate": 0, "label": "Nil - exempt or lower-deduction certificate held"},
        ],
        "may_administer": may_administer(request, db, "worktypes.approve"),
        "next_number_year": financial_year_label(),
    }


@router.get("/api/wo/orders")
def wo_list_orders(request: Request, status: str = "", q: str = "",
                   contractor_id: int = 0, job_id: int = 0,
                   db: Session = Depends(get_db)):
    """The register. Filtered the way it is searched - by who, where and
    what - because three hundred rows is not a list anybody reads."""
    client = require_erp_read(request, db)
    query = db.query(models.DBSubcontractOrder).filter(
        models.DBSubcontractOrder.client_id == client.id)
    if status:
        query = query.filter(models.DBSubcontractOrder.status == status.upper())
    if contractor_id:
        query = query.filter(models.DBSubcontractOrder.contractor_id == contractor_id)
    if job_id:
        query = query.filter(models.DBSubcontractOrder.job_id == job_id)
    viewer = STAFF_VIEWER.get()
    if viewer:
        query = query.filter(models.DBSubcontractOrder.id.in_(wo_involved_ids(db, client.id, viewer) or [0]))
    rows = query.order_by(models.DBSubcontractOrder.id.desc()).limit(300).all()
    prime_wo_item_counts(db, [o.id for o in rows])
    prime(db, models.DBBusinessUnit, [o.business_unit_id for o in rows])
    prime(db, models.DBContractor, [o.contractor_id for o in rows])
    prime(db, models.DBJob, [o.job_id for o in rows])
    orders = [d for d in (wo_dict(db, o) for o in rows) if wo_matches(d, q)]
    counts = file_counts(db, client.id, "subcontract_order", [o["id"] for o in orders])
    for o in orders:
        o["files"] = counts.get(o["id"], {"files": 0, "drawings": 0, "photos": 0})
    return {
        "orders": orders,
        "summary": {
            "total": len(orders),
            "draft": len([o for o in orders if o["status"] == "DRAFT"]),
            "awaiting": len([o for o in orders if o["status"] == "PROVISIONAL"]),
            "approved": len([o for o in orders if o["status"] == "APPROVED"]),
            "executed": len([o for o in orders if o["status"] == "EXECUTED"]),
            "value": money(sum(o["net_order_value"] for o in orders
                               if o["status"] not in ("CANCELLED", "AMENDED"))),
        },
    }


def wo_take_head(db, client, order, body, creating):
    """The order's head as the form sent it, checked: the contractor, project and business unit are this
    company's own, every percentage is a percentage, the dates are dates and run forwards."""
    order.business_unit_id = owned_or_400(db, models.DBBusinessUnit, client.id, body.business_unit_id, "business unit")
    was_contractor = order.contractor_id
    # An order keeps its sub contractor: a save that leaves the field blank (or does not send it) changes the others.
    chosen = body.contractor_id if (creating or body.contractor_id) else was_contractor
    order.contractor_id = owned_or_400(db, models.DBContractor, client.id, chosen, "contractor")
    order.job_id = owned_or_400(db, models.DBJob, client.id, body.job_id, "project")
    order.work_type = (body.work_type or "").strip()
    order.subject = (body.subject or "").strip()
    order.scope_of_work = clean_rich_text(body.scope_of_work)
    order.commencement_date = checked_date(body.commencement_date, "commencement date")
    order.completion_date = checked_date(body.completion_date, "completion date")
    check_order_dates(order)
    order.duration_months = max(0.0, float(body.duration_months or 0))
    order.defect_liability_months = max(0, int(body.defect_liability_months or 0))
    order.bank_guarantee_applicable = bool(body.bank_guarantee_applicable)
    order.bank_guarantee_amount = max(0.0, money(body.bank_guarantee_amount or 0))
    order.bank_guarantee_validity = checked_date(body.bank_guarantee_validity, "bank guarantee validity")
    order.bank_guarantee_number = (body.bank_guarantee_number or "").strip()[:60]
    order.bank_guarantee_bank = (body.bank_guarantee_bank or "").strip()[:120]
    if body.gst_rate is not None or creating:
        order.gst_rate = wo_percent(18.0 if body.gst_rate is None else body.gst_rate, "GST rate")
    if body.tds_rate is not None:
        order.tds_rate = wo_percent(body.tds_rate, "TDS rate")
    elif creating or order.contractor_id != was_contractor:
        # Nobody said: the rate the law sets for this contractor.
        rate = statutory_tds(by_id(db, models.DBContractor, order.contractor_id))[0] if tds_enforced() else None
        if rate is not None:
            order.tds_rate = rate
        elif creating:
            order.tds_rate = 1.0
    order.retention_percent = wo_percent(body.retention_percent, "retention")
    order.mobilization_advance_percent = wo_percent(body.mobilization_advance_percent, "mobilisation advance")
    order.advance_recovery_percent = wo_percent(body.advance_recovery_percent, "advance recovery")
    order.labour_cess_percent = wo_percent(body.labour_cess_percent, "labour cess")
    order.ld_percent_per_week = wo_percent(body.ld_percent_per_week, "liquidated damages a week")
    order.ld_cap_percent = wo_percent(body.ld_cap_percent, "liquidated damages cap")
    order.billing_cycle = wo_billing_cycle(body.billing_cycle)
    order.payment_days = max(0, int(body.payment_days or 0))
    if creating and not order.contractor_id:
        raise HTTPException(400, "Choose the sub contractor this work order is for before opening it.")


@router.post("/api/wo/orders")
def wo_create_order(body: WorkOrderHeadIn, request: Request,
                    db: Session = Depends(get_db)):
    """Opens a draft. The number is issued now so it can be quoted while the
    BOQ is still being priced, which is how the site office refers to it.
    Work orders are opened at head office, by HO QS (or the Master)."""
    client, actor_id, actor_name = wo_actor(request, db, "workorders.create")
    # Decided, not chosen: the department of whoever raises it (the Master's: its kind of work's), and so its series.
    dept = wo_department_for(db, client.id, actor_id, body.work_type or "")
    order = models.DBSubcontractOrder(
        client_id=client.id, status="DRAFT",
        wo_number=next_wo_number(db, client.id, dept, body.commencement_date),
        department=dept, submitted_by=actor_id)
    wo_take_head(db, client, order, body, creating=True)
    db.add(order)
    db.flush()
    recost_order(db, order)
    record_wo_action(db, client, order, actor_id, actor_name, "CREATE", "", "")
    log_audit(db, client.id, "subcontract_created", "subcontract_order", order.id,
              order.wo_number, "", request)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " opened as a draft."}


@router.get("/api/wo/orders.xlsx")
def wo_register_xlsx(request: Request, status: str = "", q: str = "",
                     contractor_id: int = 0, job_id: int = 0,
                     db: Session = Depends(get_db)):
    """The register as the workbook it is reconciled in."""
    client = require_erp_read(request, db)
    data = wo_list_orders(request, status, q, contractor_id, job_id, db)
    rows = [(o["wo_number"], o["status"], o["contractor"], o["project"],
             o["department"], o["work_type"], o["subject"],
             o["commencement_date"], o["completion_date"], o["item_count"],
             o["gross_amount"], o["gst_amount"], o["tds_amount"],
             o["labour_cess_amount"], o["net_order_value"],
             o["retention_percent"], o["mobilization_advance_percent"],
             o["approved_at"][:10]) for o in data["orders"]]
    s = data["summary"]
    return sheet_response(
        ("WO number", "Status", "Contractor", "Project", "Department", "Work type",
         "Subject", "Commencement", "Completion", "Items", "Gross", "GST", "TDS",
         "Labour cess", "Net value", "Retention %", "Mob. advance %", "Approved on"),
        rows, "work_order_register.xlsx",
        preamble=[("WORK ORDER REGISTER", client.company_name or ""),
                  ("Orders", s["total"], "Committed value", s["value"]), ()])


@router.get("/api/wo/orders/{order_id}")
def wo_get_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    return {"order": wo_dict(db, wo_or_404(db, client.id, order_id), detail=True)}


@router.get("/api/wo/orders/{order_id}/budget-check")
def wo_budget_check(order_id: int, request: Request, db: Session = Depends(get_read_db)):
    """What the HO QS budget says of this order before it is sent: its own BOQ lines still to budget and the lines it takes
    past the contractor budget left, in money (both stop it), and those past the BOQ quantity left, unit for unit (the Master
    overrides at approval). Every line with its budget, what other orders have, this order and what is left. The same
    figures the server checks at sending and approval. The BOQ's own values only for those who see budgets."""
    from app.core.auth import session_can
    from app.services.budget_control import order_check
    client = require_erp_read(request, db)
    c = order_check(db, wo_or_404(db, client.id, order_id))
    if not (session_can(request, db, "budget.view") or session_can(request, db, "budget.edit")):
        for m in c["missing"]:
            m["value"] = None
    c["can_send"] = not c["missing"] and not c["over_value"]
    return c


@router.post("/api/wo/orders/{order_id}/copy")
def wo_copy_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    """A new draft that starts as this order did.

    The same trade on the next site is the same schedule with different
    quantities and mostly the same clauses. What is not copied is anything
    that was decided about this order in particular: its number, its dates,
    its approval and its history. A copy is a new order, so it is HO QS's to make.
    """
    client, actor_id, actor_name = wo_actor(request, db, "workorders.create")
    source = wo_or_404(db, client.id, order_id)
    dept = wo_department_for(db, client.id, actor_id, source.work_type or "")     # whoever makes the copy raises it
    order = models.DBSubcontractOrder(
        client_id=client.id, status="DRAFT",
        wo_number=next_wo_number(db, client.id, dept),
        business_unit_id=source.business_unit_id, contractor_id=source.contractor_id,
        job_id=source.job_id, department=dept, work_type=source.work_type,
        subject=source.subject, scope_of_work=source.scope_of_work,
        duration_months=source.duration_months,
        defect_liability_months=source.defect_liability_months,
        bank_guarantee_applicable=source.bank_guarantee_applicable,
        bank_guarantee_amount=source.bank_guarantee_amount,
        ld_percent_per_week=source.ld_percent_per_week or 0, ld_cap_percent=source.ld_cap_percent or 0,
        gst_rate=source.gst_rate, tds_rate=source.tds_rate,
        retention_percent=source.retention_percent,
        mobilization_advance_percent=source.mobilization_advance_percent,
        advance_recovery_percent=source.advance_recovery_percent,
        labour_cess_percent=source.labour_cess_percent,
        billing_cycle=source.billing_cycle, payment_days=source.payment_days,
        copied_from_id=source.id, submitted_by=actor_id)
    db.add(order)
    db.flush()
    wo_copy_lines(db, source, order)
    db.flush()
    recost_order(db, order)
    record_wo_action(db, client, order, actor_id, actor_name, "COPY", "",
                     "Copied from " + (source.wo_number or ""))
    log_audit(db, client.id, "subcontract_copied", "subcontract_order", order.id,
              order.wo_number, "from " + (source.wo_number or ""), request)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": "%s opened as a copy of %s. Set its dates before it goes out."
                       % (order.wo_number, source.wo_number)}


@router.get("/api/wo/rates")
def wo_last_rates(request: Request, item_code: str = "", description: str = "",
                  db: Session = Depends(get_read_db)):
    """What this line was last ordered at, and from whom.

    Farvision's "copy rate": the rate on the previous order for the same
    code is the one figure a billing engineer wants beside the cell while
    pricing a new one. Drafts are left out - a rate nobody signed is not a
    rate anybody paid.
    """
    client = require_erp_read(request, db)
    code = (item_code or "").strip().lower()
    words = (description or "").strip().lower()
    if not code and not words:
        return {"rates": []}
    rows = db.query(models.DBSubcontractItem, models.DBSubcontractOrder).join(
        models.DBSubcontractOrder,
        models.DBSubcontractOrder.id == models.DBSubcontractItem.order_id).filter(
            models.DBSubcontractOrder.client_id == client.id,
            models.DBSubcontractOrder.status.in_(("APPROVED", "EXECUTED", "AMENDED")),
            models.DBSubcontractItem.is_header.is_(False)).order_by(
                models.DBSubcontractOrder.id.desc()).limit(2000).all()
    out = []
    for item, order in rows:
        if code and (item.item_code or "").strip().lower() != code:
            continue
        if not code and words not in (item.item_description or "").lower():
            continue
        con = db.query(models.DBContractor).filter(
            models.DBContractor.id == order.contractor_id).first()
        out.append({"order_id": order.id, "wo_number": order.wo_number,
                    "contractor": con.company_name if con else "",
                    "on": (order.approved_at or order.created_at or "")[:10],
                    "item_code": item.item_code or "", "uom": item.uom or "",
                    "description": (item.item_description or "").split("\n")[0],
                    "unit_rate": unit_rate(item.unit_rate)})
        if len(out) >= 8:
            break
    return {"rates": out}


@router.put("/api/wo/orders/{order_id}")
def wo_update_order(order_id: int, body: WorkOrderHeadIn, request: Request,
                    db: Session = Depends(get_db)):
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EDITABLE:
        raise HTTPException(
            409, order.wo_number + " is " + order.status.lower() +
                 " and cannot be edited. Amend it instead.")
    before = wo_snapshot(order)
    old_number = (order.wo_number or "").strip()
    wo_take_head(db, client, order, body, creating=False)

    manual_number = None
    if body.wo_number is not None:
        cleaned = body.wo_number.strip()
        if not cleaned:
            raise HTTPException(400, "Give the work order a number or name.")
        if len(cleaned) > 120:
            raise HTTPException(400, "Work order number/name is too long (max 120 characters).")
        if cleaned != old_number:
            dup = db.query(models.DBSubcontractOrder.id).filter(
                models.DBSubcontractOrder.client_id == client.id,
                models.DBSubcontractOrder.id != order.id,
                sqlfunc.lower(models.DBSubcontractOrder.wo_number) == cleaned.lower(),
            ).first()
            if dup:
                raise HTTPException(409, "Another work order already uses %s." % cleaned)
            order.wo_number = cleaned
            manual_number = cleaned

    # The department is decided, not typed: the raiser's, or for an order the Master raised, its kind of work's - which can
    # be set or changed while it is a draft. The number carries the department, so a change reissues it unless edited manually.
    dept = wo_department_for(db, client.id, order.submitted_by, order.work_type or "")
    if dept != (order.department or ""):
        order.department = dept
        if manual_number is None:
            order.wo_number = next_wo_number(db, client.id, dept, order.commencement_date)

    recost_order(db, order)
    changes = wo_changes(before, order)
    if changes:
        record_wo_action(db, client, order, actor_id, actor_name, "EDIT",
                         order.status, "; ".join(changes))
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True), "message": "Saved."}


@router.post("/api/wo/orders/{order_id}/boq/import")
async def wo_import_boq(order_id: int, request: Request, file: UploadFile = File(...),
                        sheet: str = Form(""), db: Session = Depends(get_db)):
    """Read a BOQ off a sheet and hand it back priced, without saving it.

    Nothing is written here. The lines land in the grid where they can be
    read against the file they came from and corrected, and it is the ordinary
    save that commits them - so an import that read a column wrongly is a
    thing somebody notices rather than a thing they discover on the order.
    """
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EDITABLE:
        raise HTTPException(409, "The schedule of a " + order.status.lower() +
                                 " order cannot be changed.")

    header, body = await read_sheet_rows(file, sheet)
    mapping, unmapped = map_headers_with(header, BOQ_HEADER_ALIASES)
    fields = set(mapping.values())
    if "item_description" not in fields:
        raise HTTPException(
            400, "No description column found. Expected something headed "
                 "'Description', 'Description of work' or 'Particulars'." + sheet_note())
    if "quantity" not in fields or "unit_rate" not in fields:
        raise HTTPException(
            400, "A quantity and a rate column are both needed to price the "
                 "schedule. Found: " + (", ".join(sorted(fields)) or "nothing")
                 + "." + sheet_note())

    lines, skipped = [], 0
    for index, row in enumerate(rows_from(header, body, mapping), start=1):
        description = (row.get("item_description") or "").strip()
        quantity = qty3(sheet_number(row.get("quantity")))
        rate = unit_rate(sheet_number(row.get("unit_rate")))
        # A sheet off a real desk ends in its own grand total: a number with
        # no description against it. Counted and reported rather than read as
        # a line with no name, and rather than refused.
        if not description:
            skipped += 1
            continue
        if not quantity and not rate:
            # No quantity and no rate: the sheet's heading over the lines below it, as the BOQ has its headings.
            lines.append({"activity_no": (row.get("activity_no") or "").strip(), "item_code": "",
                          "item_description": description, "technical_spec": (row.get("technical_spec") or "").strip(),
                          "material": "", "uom": "", "quantity": 0, "unit_rate": 0, "total_amount": 0,
                          "budget_id": None, "cost_centre": "", "is_header": True, "heading_level": 1})
            continue
        lines.append({
            "activity_no": (row.get("activity_no") or "").strip() or "%d.0" % index,
            "item_code": (row.get("item_code") or "").strip(),
            "item_description": description,
            "technical_spec": (row.get("technical_spec") or "").strip(),
            "material": (row.get("material") or "").strip(),
            "uom": (row.get("uom") or "").strip(),
            "quantity": quantity, "unit_rate": rate,
            "total_amount": money(quantity * rate),
            "budget_id": None, "cost_centre": "",
        })

    if not any(not l.get("is_header") for l in lines):
        raise HTTPException(
            400, "Nothing on that sheet read as a priced line." + sheet_note())

    # On a project with a BOQ the lines are matched to it (by item code, else by the same words) and laid out under
    # its headings with their grades, as if they had been picked from it; anything not on the BOQ stays as it came.
    every = boq_current_lines(db, client.id, order.job_id)
    if any(l.kind in BOQ_PRICED for l in every):
        heads, path, place = order_outline(every)
        priced = [SimpleNamespace(item_code=l["item_code"], item_description=l["item_description"], boq_key="",
                                  is_header=False, boq_parts="", line=l) for l in lines if not l.get("is_header")]
        boq_tie_subcontract_lines(db, client.id, order.job_id, priced)
        for p in priced:
            p.line["boq_key"], p.line["item_code"] = p.boq_key, p.item_code
        sheet_heads = [l for l in lines if l.get("is_header")]
        tied = [l for l in lines if not l.get("is_header") and l.get("boq_key")]
        # The sheet's own headings give way to the BOQ's when its lines are all on the BOQ.
        keep = lines if len(tied) < len(lines) - len(sheet_heads) else [l for l in lines if not l.get("is_header")]
        lines = [dict(l, total_amount=money((l.get("quantity") or 0) * (l.get("unit_rate") or 0)))
                 for l in arrange_schedule([], heads, path, place, bring=keep, materials=line_materials(every, heads, path))]
        for l in lines:
            l.setdefault("budget_id", None)
            l.setdefault("cost_centre", "")

    return {
        "lines": lines,
        "read_as": mapping_report(header, mapping),
        "ignored_columns": unmapped,
        "skipped_rows": skipped,
        "gross_amount": money(sum(line.get("total_amount") or 0 for line in lines)),
        "message": "%d line(s) read%s. Check them against the sheet, then save."
                   % (len(lines),
                      ", %d row(s) with no description left out" % skipped
                      if skipped else ""),
    }


@router.put("/api/wo/orders/{order_id}/boq")
def wo_set_boq(order_id: int, body: BoqIn, request: Request,
               db: Session = Depends(get_db)):
    """Replaces the BOQ wholesale, because that is how it is edited: the
    schedule is worked on in one place and saved as a whole."""
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EDITABLE:
        raise HTTPException(409, "The schedule of a " + order.status.lower() +
                                 " order cannot be changed.")

    db.query(models.DBSubcontractItem).filter(
        models.DBSubcontractItem.order_id == order.id).delete()
    kept = 0
    dropped = []
    every = boq_current_lines(db, client.id, order.job_id)
    project_boq = {l.key: l for l in every if l.kind in BOQ_PRICED}
    sections = {l.key for l in every if l.kind == "section"}
    not_headings = unpriced_lines(every)
    for index, line in enumerate(body.lines):
        description = (line.item_description or "").strip()
        if not description:
            continue
        header = bool(line.is_header)
        if header and (line.boq_key or "") in not_headings:
            continue                                        # came down as a heading and is none: nobody chose it
        # A heading is a heading: it prices nothing and is never measured.
        qty = 0.0 if header else qty3(line.quantity or 0)
        rate = 0.0 if header else unit_rate(line.unit_rate or 0)
        if qty < 0 or rate < 0:
            raise HTTPException(400, "Line %d: quantity and rate cannot be negative"
                                     % (index + 1))
        tolerance = 0.0 if header else wo_percent(line.tolerance_percent,
                                                  "tolerance on line %d" % (index + 1))
        parts, gone = ([], 0) if header else wo_checked_parts(line.boq_parts, qty, project_boq)
        if gone:
            dropped.append("line %d: %d of the BOQ lines it adds up %s no longer on the project BOQ" % (
                index + 1, gone, "is" if gone == 1 else "are"))
        db.add(models.DBSubcontractItem(
            order_id=order.id, activity_no=(line.activity_no or "").strip(),
            item_code=(line.item_code or "").strip(), item_description=description,
            technical_spec=(line.technical_spec or "").strip(),
            uom="" if header else (line.uom or "").strip(), quantity=qty, unit_rate=rate,
            total_amount=money(qty * rate), is_header=header, tolerance_percent=tolerance,
            budget_id=None if header else wo_valid_budget_id(db, client.id, order, line.budget_id),
            cost_centre=(line.cost_centre or "").strip(), display_order=index,
            boq_key=wo_line_key(line, header, parts, sections),
            boq_parts=json.dumps(parts) if parts else "",
            material=(line.material or "").strip()[:60] if not header else "",
            heading_level=max(0, min(9, int(line.heading_level or 0))) if header else 0))
        kept += 1

    db.flush()
    # The order goes along with the project's BOQ: lines typed or pasted in are tied to the BOQ line they are part of.
    saved = db.query(models.DBSubcontractItem).filter(models.DBSubcontractItem.order_id == order.id).all()
    loose = boq_tie_subcontract_lines(db, client.id, order.job_id, saved)
    recost_order(db, order)
    db.commit()
    db.refresh(order)
    over = boq_over_allotments(db, client.id, [l.boq_key or "" for l in saved] + [p["key"] for l in saved for p in boq_parts_of(l)])
    over = over + dropped
    if loose:
        over = over + ["%d line%s not on the project BOQ (first: %s) - pick %s from the BOQ, or add %s to the BOQ first" % (
            len(loose), "" if len(loose) == 1 else "s", loose[0].item_description[:40],
            "it" if len(loose) == 1 else "them", "it" if len(loose) == 1 else "them")]
    return {"order": wo_dict(db, order, detail=True), "warnings": over,
            "message": "%d line%s saved. Gross %s.%s" % (kept, "" if kept == 1 else "s", inr(order.gross_amount),
                                                        (" Over the BOQ - " + "; ".join(over) + ".") if over else "")}


@router.put("/api/wo/orders/{order_id}/terms")
def wo_set_terms(order_id: int, body: TermsIn, request: Request,
                 db: Session = Depends(get_db)):
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EDITABLE:
        raise HTTPException(409, "The terms of a " + order.status.lower() +
                                 " order cannot be changed.")
    db.query(models.DBSubcontractTerm).filter(
        models.DBSubcontractTerm.order_id == order.id).delete()
    for index, term in enumerate(body.terms):
        text = (term.clause_text or "").strip()
        if not text:
            continue
        db.add(models.DBSubcontractTerm(
            order_id=order.id, clause_category=(term.clause_category or "").strip(),
            clause_text=text, display_order=index))
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True), "message": "Terms saved."}


@router.get("/api/wo/terms/library")
def wo_terms_library(request: Request, db: Session = Depends(get_read_db)):
    """The clauses this trade puts on nearly every order.

    Offered as a starting point rather than imposed: they are edited per order,
    but nobody should be retyping the measurement mode from memory.
    """
    client = require_erp_read(request, db)
    own = company_terms(db, client.id, fallback=False)
    head = letterhead(db, client)
    mine = [dict(t, clause_text=fill_terms(t.get("clause_text"), head)) for t in (own or WO_STANDARD_TERMS)]
    return {"library": mine, "custom": bool(own), "standard": WO_STANDARD_TERMS}


@router.put("/api/wo/terms/library")
def wo_save_terms_library(body: TermsIn, request: Request, db: Session = Depends(get_db)):
    """The company's own general conditions, printed on every work order
    that has none of its own. Saving an empty list goes back to the standard."""
    client = require_items_access(request, db, 'settings.company')
    clauses = [{"clause_category": (t.clause_category or "").strip()[:80],
                "clause_text": (t.clause_text or "").strip()[:4000]}
               for t in body.terms if (t.clause_text or "").strip()][:80]
    put_setting(db, client.id, "wo_terms_library", json.dumps(clauses) if clauses else "")
    db.commit()
    return {"library": clauses or WO_STANDARD_TERMS, "custom": bool(clauses),
            "message": ("%d conditions saved. Every work order without its own prints these." % len(clauses))
                       if clauses else "Back to the standard conditions."}


@router.post("/api/wo/orders/{order_id}/submit")
def wo_submit(order_id: int, body: WoActionIn, request: Request,
              db: Session = Depends(get_db)):
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    wo_apply(db, client, order, "SUBMIT", actor_id, actor_name, body.comments)
    log_audit(db, client.id, "subcontract_submitted", "subcontract_order", order.id,
              order.wo_number, "", request)
    db.commit()
    db.refresh(order)
    wo_tell_master(db, client, order)
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " submitted for approval."}


@router.post("/api/wo/orders/{order_id}/self-approve")
def wo_self_approve(order_id: int, body: WoActionIn, request: Request,
                    db: Session = Depends(get_db)):
    """The owner's own order, approved as it is issued.

    The owner answers to nobody, so sending their own order into a queue to
    wait for their own signature is a step with no one on the other end. It
    is still checked as any order is - complete, on a budget, and any overrun
    explained - and the history says the owner raised and approved it.
    Staff cannot do this: the person who prices an order is not the person
    who commits the business to it.
    """
    client = get_client_user(request, db)
    refuse_colleague(request)
    order = wo_or_404(db, client.id, order_id)
    actor_name = client.contact_name or client.company_name or "Master"
    if order.status == "DRAFT":
        wo_apply(db, client, order, "SUBMIT", None, actor_name, "Raised by the Master", quiet=True)
    # The Master's own words only: a reason filled in on their behalf would count as one where a rule asks for it.
    wo_apply(db, client, order, "APPROVE", None, actor_name,
             (body.comments or "").strip(), override=bool(body.override), quiet=True)
    log_audit(db, client.id, "subcontract_self_approved", "subcontract_order", order.id,
              order.wo_number, "approved by the Master as issued", request)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " approved and ready to issue."}


@router.post("/api/wo/orders/{order_id}/approve")
def wo_approve(order_id: int, body: WoActionIn, request: Request,
               db: Session = Depends(get_db)):
    """The project head's decision. A separate right from raising the order,
    because the whole point of the provisional state is that the person who
    priced it is not the person who commits the business to it."""
    client, actor_id, actor_name = wo_actor(request, db, ("subcontracts.approve", "budgets.approve"))
    refuse_colleague(request)
    order = wo_or_404(db, client.id, order_id)
    nxt = wo_decide_step(db, client, order, actor_id, actor_name, True, body.comments,
                         override=bool(body.override))
    log_audit(db, client.id, "subcontract_approved" if nxt is None else "subcontract_step_approved",
              "subcontract_order", order.id, order.wo_number, "", request)
    db.commit()
    db.refresh(order)
    if nxt is not None:
        wo_tell_master(db, client, order, actor_name)
        db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": (order.wo_number + " approved.") if nxt is None else
                       ("%s approved by you and passed to %s." % (order.wo_number, wo_step_name(db, nxt)))}


@router.post("/api/wo/orders/{order_id}/reject")
def wo_reject(order_id: int, body: WoActionIn, request: Request,
              db: Session = Depends(get_db)):
    client, actor_id, actor_name = wo_actor(request, db, ("subcontracts.approve", "budgets.approve"))
    refuse_colleague(request)
    order = wo_or_404(db, client.id, order_id)
    wo_decide_step(db, client, order, actor_id, actor_name, False, body.comments)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " sent back to draft."}


@router.post("/api/wo/orders/{order_id}/execute")
def wo_execute(order_id: int, body: WoActionIn, request: Request,
               db: Session = Depends(get_db)):
    """Counter-signed and returned. From here it can carry RA bills."""
    client, actor_id, actor_name = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    wo_apply(db, client, order, "EXECUTE", actor_id, actor_name, body.comments)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " is executed and open for RA bills."}


@router.post("/api/wo/orders/{order_id}/cancel")
def wo_cancel(order_id: int, body: WoActionIn, request: Request,
              db: Session = Depends(get_db)):
    client, actor_id, actor_name = wo_actor(request, db, "subcontracts.approve")
    order = wo_or_404(db, client.id, order_id)
    if not (body.comments or "").strip():
        raise HTTPException(400, "Say why it is being cancelled.")
    wo_apply(db, client, order, "CANCEL", actor_id, actor_name, body.comments)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": order.wo_number + " cancelled."}


@router.post("/api/wo/orders/{order_id}/close")
def wo_close(order_id: int, body: CloseOrderIn, request: Request, db: Session = Depends(get_db)):
    """The work is over. Recorded with the date it actually finished - the defects period and the retention due at
    its end run from there - and the part of the order never done goes back to the project's budget and BOQ.

    Only once every bill on it is certified or cancelled and every measured quantity billed, so nothing done is left
    unpaid; and with the mobilisation advance recovered, unless the Master closes it past that with a reason."""
    client, actor_id, actor_name = wo_actor(request, db, "subcontracts.approve")
    order = wo_or_404(db, client.id, order_id)
    finished = checked_date(body.actual_completion_date, "actual completion date")
    if not finished:
        raise HTTPException(400, "When did the work actually finish? The defects period runs from that date.")
    if finished > date.today().isoformat():
        raise HTTPException(400, "The work cannot have finished on %s - that is still to come." % finished)
    if order.commencement_date and finished < order.commencement_date:
        raise HTTPException(400, "The work cannot have finished (%s) before it started (%s)."
                                 % (finished, order.commencement_date))
    order.actual_completion_date = finished
    wo_apply(db, client, order, "CLOSE", actor_id, actor_name, body.comments)
    log_audit(db, client.id, "subcontract_closed", "subcontract_order", order.id, order.wo_number,
              "finished %s: %s" % (finished, order.close_reason), request)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": "%s closed. Work finished %s; what was never done is back in the budget." % (
                order.wo_number, finished)}


@router.post("/api/wo/orders/{order_id}/bank-guarantee/return")
def wo_return_bank_guarantee(order_id: int, body: WoActionIn, request: Request, db: Session = Depends(get_db)):
    """The guarantee handed back to the contractor (or allowed to lapse with nothing owed under it): it stops
    being watched."""
    client, actor_id, actor_name = wo_actor(request, db, "subcontracts.approve")
    order = wo_or_404(db, client.id, order_id)
    if not order.bank_guarantee_applicable:
        raise HTTPException(409, "%s carries no bank guarantee." % order.wo_number)
    if order.bank_guarantee_returned_at:
        raise HTTPException(409, "The guarantee on %s was already returned on %s."
                                 % (order.wo_number, order.bank_guarantee_returned_at[:10]))
    if order.status not in ("CLOSED", "CANCELLED") and not (body.comments or "").strip():
        raise HTTPException(400, "%s is still open. Say why its guarantee is being returned early." % order.wo_number)
    order.bank_guarantee_returned_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    record_wo_action(db, client, order, actor_id, actor_name, "BG RETURNED", order.status,
                     (body.comments or "").strip() or "Bank guarantee returned")
    log_audit(db, client.id, "bank_guarantee_returned", "subcontract_order", order.id, order.wo_number,
              (body.comments or "").strip(), request)
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": "The guarantee on %s is marked as returned." % order.wo_number}


@router.get("/api/wo/orders/{order_id}/delete-preview")
def wo_delete_preview(order_id: int, request: Request, db: Session = Depends(get_db)):
    client = master_or(request, db, 'records.delete')
    order = wo_or_404(db, client.id, order_id)
    rep = wo_delete_report(db, client, order)
    return {"numbers": rep["numbers"], "counts": rep["counts"], "blockers": [], "warnings": rep["warnings"],
            "can_delete": True}


@router.delete("/api/wo/orders/{order_id}")
def wo_delete_order(order_id: int, request: Request, db: Session = Depends(get_db)):
    try:
        return wo_delete_order_now(order_id, request, db)
    except IntegrityError as exc:
        # Say which constraint stopped it, rather than a generic clash.
        db.rollback()
        logger.warning("Work order %s could not be deleted: %s", order_id, exc)
        raise HTTPException(409, "Could not delete it: %s" % str(getattr(exc, "orig", exc)).splitlines()[0][:240])


@router.get("/api/wo/contractors/{con_id}/delete-preview")
def vendor_delete_preview(con_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = master_or(request, db, 'records.delete')
    con = _vendor_or_404(db, client, con_id)
    ids, bills, paid, logins = _vendor_report(db, client, con)
    warnings = ["%s has %s paid against it - those payments are deleted too." % (con.company_name, inr(paid))] if paid > 0 else []
    return {"numbers": [con.company_name], "blockers": [], "warnings": warnings, "can_delete": True,
            "counts": {"orders": len(ids), "bills": bills, "logins": logins}}


@router.delete("/api/wo/contractors/{con_id}")
def vendor_delete(con_id: int, request: Request, db: Session = Depends(get_db)):
    """A vendor goes with every work order, bill, measurement, payment and portal login that is theirs."""
    client = master_or(request, db, 'records.delete')
    con = _vendor_or_404(db, client, con_id)
    name = con.company_name
    ids, _, _, _ = _vendor_report(db, client, con)
    for oid in ids:
        if db.query(models.DBSubcontractOrder).filter(models.DBSubcontractOrder.id == oid).first():
            wo_delete_order_now(oid, request, db)       # each order with everything attached, as when deleted by itself
    drop = lambda q: q.delete(synchronize_session=False)
    rel_ids = [r.id for r in db.query(models.DBRetentionRelease.id).filter(models.DBRetentionRelease.contractor_id == con.id).all()]
    for rid in rel_ids:
        approval_steps.forget(db, "retention_release", rid)
    approval_steps.forget(db, "contractor", con.id)
    if rel_ids:
        drop(db.query(models.DBMoneyEntry).filter(models.DBMoneyEntry.doc_type == "retention_release", models.DBMoneyEntry.doc_id.in_(rel_ids)))
        drop(db.query(models.DBRetentionRelease).filter(models.DBRetentionRelease.id.in_(rel_ids)))
    drop(db.query(models.DBMoneyEntry).filter(
        models.DBMoneyEntry.client_id == client.id, models.DBMoneyEntry.party_type == "contractor", models.DBMoneyEntry.party_id == con.id))
    drop(db.query(models.DBPortalUser).filter(
        models.DBPortalUser.client_id == client.id, models.DBPortalUser.party_type == "contractor", models.DBPortalUser.party_id == con.id))
    cascade_delete_referrers(db, "contractors", [con.id])
    drop(db.query(models.DBContractor).filter(models.DBContractor.id == con.id))
    log_audit(db, client.id, "vendor_deleted", "contractor", con_id, name, "Deleted with their orders and bills", request)
    db.commit()
    return {"ok": True, "message": "%s deleted, with their orders, bills and payments." % name}


@router.get("/api/work-orders/delete-all-preview")
def work_orders_delete_all_preview(request: Request, db: Session = Depends(get_read_db)):
    client = master_or(request, db, 'records.delete')
    return {"phrase": WIPE_PHRASE,
            "subcontract": db.query(models.DBSubcontractOrder).filter(
                models.DBSubcontractOrder.client_id == client.id).count(),
            "client": db.query(models.DBWorkOrder).filter(models.DBWorkOrder.client_id == client.id).count(),
            "sub_bills": db.query(models.DBSubBill).filter(models.DBSubBill.client_id == client.id).count(),
            "ra_bills": db.query(models.DBRABill).filter(models.DBRABill.client_id == client.id).count()}


@router.post("/api/work-orders/delete-all")
def work_orders_delete_all(request: Request, body: dict = None, db: Session = Depends(get_db)):
    """Every work order - given to contractors and received from clients - with everything attached
    to each. The owner's alone, and only with the phrase typed out: there is no undoing it,
    so a backup is taken first (Settings, Alerts & data)."""
    client = master_or(request, db, 'records.delete')
    if ((body or {}).get("confirm") or "").strip() != WIPE_PHRASE:
        raise HTTPException(400, "Type %s to confirm." % WIPE_PHRASE)
    scope = (body or {}).get("scope") or "all"
    gone = {"subcontract": 0, "client": 0}
    if scope in ("all", "subcontract"):
        for oid in [o.id for o in db.query(models.DBSubcontractOrder.id).filter(
                models.DBSubcontractOrder.client_id == client.id).order_by(models.DBSubcontractOrder.id.desc()).all()]:
            if not db.query(models.DBSubcontractOrder).filter(models.DBSubcontractOrder.id == oid).first():
                continue  # went with an earlier version of the same order
            try:
                wo_delete_order_now(oid, request, db)
            except IntegrityError as exc:
                db.rollback()
                raise HTTPException(409, "Could not delete order %s: %s" % (oid, str(getattr(exc, "orig", exc)).splitlines()[0][:220]))
            gone["subcontract"] += 1
    if scope in ("all", "client"):
        for wid in [w.id for w in db.query(models.DBWorkOrder.id).filter(models.DBWorkOrder.client_id == client.id).all()]:
            try:
                erp_delete_work_order(wid, request, db)
            except IntegrityError as exc:
                db.rollback()
                raise HTTPException(409, "Could not delete client order %s: %s" % (wid, str(getattr(exc, "orig", exc)).splitlines()[0][:220]))
            gone["client"] += 1
    log_audit(db, client.id, "work_orders_wiped", "work_order", None, "all", "Deleted %d subcontract and %d client work orders" % (
        gone["subcontract"], gone["client"]), request)
    db.commit()
    return {"ok": True, **gone, "message": "Deleted %d subcontract and %d client work orders, with everything attached." % (
        gone["subcontract"], gone["client"])}


@router.post("/api/wo/orders/{order_id}/amend")
def wo_amend(order_id: int, body: WoActionIn, request: Request,
             db: Session = Depends(get_db)):
    """Supersede an order with a revision.

    The original is not edited and not deleted: it was signed, so it stays as
    it was signed. The revision is a new draft carrying everything across, and
    the two are linked so the history reads in one line. The revision is a
    new order under a new number, so HO QS opens it as it opens any other.
    """
    client, actor_id, actor_name = wo_actor(request, db, "workorders.create")
    order = wo_or_404(db, client.id, order_id)
    if "AMEND" not in WO_TRANSITIONS.get(order.status or "", {}):
        raise HTTPException(409, "%s is %s, so it cannot be amended." % (order.wo_number, (order.status or "").lower()))
    pending = db.query(models.DBSubcontractOrder).filter(
        models.DBSubcontractOrder.supersedes_id == order.id,
        models.DBSubcontractOrder.status.in_(("DRAFT", "PROVISIONAL"))).first()
    if pending:
        raise HTTPException(409, "%s is already amending %s. Finish or cancel it first."
                                 % (pending.wo_number, order.wo_number))
    reason = (body.comments or "").strip()
    if not reason:
        raise HTTPException(400, "Say why the order is being amended - more quantity, a new completion date, a "
                                 "changed rate - so the revision's history says so.")

    revision = models.DBSubcontractOrder(
        client_id=client.id, status="DRAFT",
        wo_number="%s-REV-%02d" % (
            re.sub(r"-REV-\d+$", "", order.wo_number or ""), (order.amendment_no or 0) + 1),
        amendment_no=(order.amendment_no or 0) + 1, supersedes_id=order.id,
        business_unit_id=order.business_unit_id, contractor_id=order.contractor_id,
        job_id=order.job_id, department=order.department, work_type=order.work_type,
        subject=order.subject, scope_of_work=order.scope_of_work,
        commencement_date=order.commencement_date, completion_date=order.completion_date,
        duration_months=order.duration_months,
        defect_liability_months=order.defect_liability_months,
        bank_guarantee_applicable=order.bank_guarantee_applicable,
        bank_guarantee_amount=order.bank_guarantee_amount,
        bank_guarantee_validity=order.bank_guarantee_validity,
        bank_guarantee_number=order.bank_guarantee_number, bank_guarantee_bank=order.bank_guarantee_bank,
        ld_percent_per_week=order.ld_percent_per_week or 0, ld_cap_percent=order.ld_cap_percent or 0,
        gst_rate=order.gst_rate, tds_rate=order.tds_rate,
        retention_percent=order.retention_percent,
        mobilization_advance_percent=order.mobilization_advance_percent,
        advance_recovery_percent=order.advance_recovery_percent,
        labour_cess_percent=order.labour_cess_percent,
        billing_cycle=order.billing_cycle, payment_days=order.payment_days,
        submitted_by=actor_id)
    db.add(revision)
    db.flush()
    wo_copy_lines(db, order, revision)
    db.flush()
    recost_order(db, revision)
    # The original stays live - measured and billed as before - until the
    # revision is approved and takes its history over.
    record_wo_action(db, client, order, actor_id, actor_name, "REVISE", order.status,
                     revision.wo_number + " drawn up to amend it: " + reason)
    record_wo_action(db, client, revision, actor_id, actor_name, "CREATE", "",
                     "Amends " + (order.wo_number or "") + ": " + reason)
    log_audit(db, client.id, "subcontract_amended", "subcontract_order", revision.id,
              revision.wo_number, "amends " + (order.wo_number or ""), request)
    db.commit()
    db.refresh(revision)
    return {"order": wo_dict(db, revision, detail=True),
            "message": revision.wo_number + " opened to amend " + order.wo_number +
                       ". The original stays open for measuring and billing until the revision is approved."}


@router.post("/api/wo/orders/bulk-delete")
def wo_bulk_delete(body: dict, request: Request, db: Session = Depends(get_db)):
    return run_bulk_delete(body.get("ids"), lambda i: wo_delete_order_now(i, request, db), db)


@router.post("/api/wo/contractors/bulk-delete")
def vendor_bulk_delete(body: dict, request: Request, db: Session = Depends(get_db)):
    return run_bulk_delete(body.get("ids"), lambda i: vendor_delete(i, request, db), db)


@router.put("/api/wo/business-units/{unit_id}")
def wo_update_business_unit(unit_id: int, body: BusinessUnitIn, request: Request,
                            db: Session = Depends(get_db)):
    """The letterhead: name, address, GSTIN, PAN and logo, as they print at
    the top of every work order, bill and purchase order this unit issues."""
    client = require_items_access(request, db, "workorders.manage")
    unit = db.query(models.DBBusinessUnit).filter(models.DBBusinessUnit.id == unit_id,
                                                  models.DBBusinessUnit.client_id == client.id).first()
    if not unit:
        raise HTTPException(404, "Business unit not found")
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(400, "The business unit needs a name")
    gstin, pan = clean_tax_ids(body.gstin, body.pan)
    unit.name, unit.code = name, (body.code or "").strip().upper()
    unit.gstin, unit.pan = gstin, pan
    unit.address = (body.address or "").strip()
    unit.logo_url = image_data_url(body.logo_url, "The logo") if (body.logo_url or "").startswith("data:") \
        else ("" if not body.logo_url else unit.logo_url)
    log_audit(db, client.id, "business_unit_updated", "business_unit", unit.id, name, gstin, request)
    db.commit()
    return {"id": unit.id, "name": unit.name, "message": "%s saved. Documents print with it from now on." % name}


# What a contractor is paid by and taxed on. Changed on an approved contractor by anybody but the Master, it goes back for
# approval by somebody else, the Master is told, and no payment file takes them until it is approved - a changed account
# number is how money is sent to the wrong person.
MONEY_DETAILS = (("bank_name", "Bank"), ("bank_account", "Account"), ("bank_ifsc", "IFSC"), ("pan", "PAN"), ("gst_number", "GSTIN"))


def money_details(con):
    return tuple((getattr(con, f) or "").strip() for f, _ in MONEY_DETAILS)


def _shown(field, value):
    return ("..." + value[-4:] if len(value) > 4 else value) if field == "bank_account" else value


def hold_changed_details(db, client, con, before, actor_id, actor_name, request):
    """After an edit: log the money details that changed (old -> new, the account number masked), and when somebody other
    than the Master changed them, start the approval again - whether it was approved or still waiting - with whoever changed
    them kept off it. On an approved contractor the Master is told as well."""
    after = money_details(con)
    if before == after:
        return False
    what = "; ".join("%s %s -> %s" % (label, _shown(f, b) or "(blank)", _shown(f, a) or "(blank)")
                     for (f, label), b, a in zip(MONEY_DETAILS, before, after) if b != a)
    log_audit(db, client.id, "contractor_money_details_changed", "contractor", con.id, con.company_name or "",
              ("%s by %s" % (what, actor_name or "the Master"))[:900], request)
    if (actor_id is None and not is_colleague(request)) or con.id is None:
        return False
    was_approved = (con.registration_status or "APPROVED") == "APPROVED"
    con.registration_status = "PENDING"
    if actor_id is not None:
        con.details_changers = ",".join(str(i) for i in sorted(approval_steps.changers(con) | {actor_id}))
    con.details_changed_by = actor_id
    db.flush()
    approval_steps.start(db, "contractor", con, actor_id)
    if was_approved:
        notify(db, client.id, "contractor_details_changed",
               "%s's bank or tax details were changed - waiting for approval" % con.company_name,
               "Changed by %s: %s. Nothing is paid to them until somebody else approves it." % (actor_name, what),
               view="approvals-view", ref_type="contractor", ref_id=con.id, severity="action")
    step = approval_steps.current(db, "contractor", con)
    if step is not None and step.approver_id:
        approval_steps.tell(db, "contractor", con, "Bank or tax details changed by %s: %s." % (actor_name, what))
    elif not was_approved:
        approval_steps.tell(db, "contractor", con, "Bank or tax details changed by %s: %s." % (actor_name, what))
    return True


@router.put("/api/wo/contractors/{con_id}")
def wo_update_contractor(con_id: int, body: ContractorIn, request: Request,
                         db: Session = Depends(get_db)):
    """The contractor's particulars as the order, the bill and the TDS return need them."""
    client = require_items_access(request, db, "contractors.edit")
    con = db.query(models.DBContractor).filter(models.DBContractor.id == con_id,
                                               models.DBContractor.client_id == client.id).first()
    if not con:
        raise HTTPException(404, "Contractor not found")
    name = (body.company_name or "").strip()
    if not name:
        raise HTTPException(400, "The contractor needs a company name")
    clash = db.query(models.DBContractor).filter(
        models.DBContractor.client_id == client.id, models.DBContractor.id != con.id,
        sqlfunc.lower(models.DBContractor.company_name) == name.lower()).first()
    if clash:
        raise HTTPException(409, "'" + name + "' is already on the contractor list")
    gstin, pan = clean_tax_ids(body.gst_number, body.pan)
    ifsc = (body.bank_ifsc or "").strip().upper()
    if ifsc and not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", ifsc):
        raise HTTPException(400, "An IFSC is eleven characters: four letters, a zero, then six (for example SBIN0001234).")
    before = money_details(con)
    editor = session_employee(request, db)
    con.company_name = name
    con.contact_person = (body.contact_person or "").strip()
    con.email = (body.email or "").strip()
    con.phone_number = (body.phone_number or "").strip()
    con.pan, con.gst_number = pan, gstin
    con.bank_name = (body.bank_name or "").strip()
    con.bank_account = re.sub(r"\s", "", body.bank_account or "")
    con.bank_ifsc = ifsc
    con.address = (body.address or "").strip()
    if body.msme_type is not None or body.udyam_no is not None:
        from app.services.payouts import clean_msme
        con.msme_type, con.udyam_no = clean_msme(body.msme_type if body.msme_type is not None else con.msme_type,
                                                 body.udyam_no if body.udyam_no is not None else con.udyam_no)
    code = (body.vendor_code or "").strip().upper()
    if code and code != (con.vendor_code or "").upper():
        if not session_can(request, db, "vendors.create"):
            raise HTTPException(403, "Vendor codes are given by HO QS - ask HO QS to change %s's code."
                                % (con.vendor_code or name))
        if db.query(models.DBContractor).filter(
                models.DBContractor.client_id == client.id, models.DBContractor.id != con.id,
                sqlfunc.upper(models.DBContractor.vendor_code) == code).first():
            raise HTTPException(409, "Vendor code %s is already taken." % code)
        con.vendor_code = code
    contractor_form_fields(con, body)
    # A form that was sent back and has been put right goes back for approval.
    resent = (con.registration_status or "") == "REJECTED"
    if resent:
        con.registration_status = "PENDING"
    held = hold_changed_details(db, client, con, before, editor.id if editor else None,
                                ("%s %s" % (editor.first_name or "", editor.last_name or "")).strip() if editor else "", request)
    if resent and not held:
        approval_steps.start(db, "contractor", con, editor.id if editor else con.registered_by)
    log_audit(db, client.id, "contractor_updated", "contractor", con.id, name, pan, request)
    db.commit()
    if resent and not held:
        approval_steps.tell(db, "contractor", con, "Put right and sent again.")
        db.commit()
    return {"id": con.id, "company_name": con.company_name, "registration_status": con.registration_status,
            "message": ("%s saved. The bank or tax details changed, so it now waits for somebody else's approval; nothing "
                        "is paid to them until then." % name) if held else "%s saved." % name}


@router.get("/api/wo/contractors/{con_id}/registration.pdf")
def contractor_registration_pdf(con_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_erp_read(request, db)
    con = contractor_or_404(db, client.id, con_id)
    return form_pdf_response(registration_form_spec(db, client, con), "registration_%s" % (con.vendor_code or con.id))


@router.get("/api/wo/contractors/{con_id}/registration.xlsx")
def contractor_registration_xlsx(con_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_erp_read(request, db)
    con = contractor_or_404(db, client.id, con_id)
    data = sheet_forms.registration_workbook(registration_form_data(db, client, con), letterhead(db, client), raised_line(db, con))
    name = re.sub(r"[^A-Za-z0-9]+", "_", "registration_%s" % (con.vendor_code or con.id)).strip("_")
    return Response(content=data,
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="%s.xlsx"' % name})


@router.get("/api/wo/contractors.xlsx")
def contractors_register_xlsx(request: Request, db: Session = Depends(get_read_db)):
    """Every sub contractor on the books with their vendor code, as the office's
    vendor list - its PDF twin beside it."""
    client = require_erp_read(request, db)
    rows = [contractor_dict(c) for c in db.query(models.DBContractor).filter(
        models.DBContractor.client_id == client.id).order_by(models.DBContractor.vendor_code).all()]
    labels = dict(REGISTRATION_DOCUMENTS)
    headers = ("Vendor Code", "Name of the Sub Contractor", "Project", "Nature of Work", "Contact Person", "Tel no.",
               "E-mail", "PAN", "GST Reg No", "Aadhaar", "Address", "City", "State", "Pin Code", "Bank",
               "Account no", "IFSC", "Branch", "Date of Joining", "Documents", "Status")
    body = [(r["vendor_code"], r["company_name"], r["registered_project"], r["nature_of_work"], r["contact_person"],
             r["phone_number"], r["email"], r["pan"], r["gst_number"], r["aadhaar"], r["address"], r["city"],
             r["state"], r["pin_code"], r["bank_name"], r["bank_account"], r["bank_ifsc"], r["bank_branch"],
             r["joining_date"], ", ".join(labels[d].split(") ", 1)[-1] for d in r["documents"] if d in labels),
             {"APPROVED": "Registered", "PENDING": "Awaiting approval", "REJECTED": "Sent back"}.get(
                 r["registration_status"], r["registration_status"])) for r in rows]
    return sheet_response(headers, body, "sub_contractors.xlsx",
                          preamble=[("SUB CONTRACTOR REGISTER", client.company_name or ""),
                                    ("As at", date.today().isoformat()), ()])


@router.post("/api/wo/contractors/import")
async def import_registration_forms(request: Request, file: UploadFile = File(...),
                                    db: Session = Depends(get_db)):
    """The vendor-codes workbook the office kept - one Sub Contractor
    Registration Form per sheet - brought in once. Each form becomes a
    registered sub contractor under the code written on it; one already on
    the books (by code, else by name) has its form filled in from the sheet.

    Nothing that would be wrong is stored: a PAN, GSTIN or IFSC that is not
    the right shape is left blank and listed back, and a code already taken
    by somebody else is not reused - the code in the sheet's own name is used
    when it is free, which is how a copied form that kept its original's
    code is usually put right. Vendor codes are HO QS's to open, so the import is too."""
    client, actor_id, actor_name = wo_actor(request, db, "vendors.create")
    raw = await file.read()
    try:
        import_guard.check_workbook_bytes(raw, file.filename)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    try:
        import openpyxl
        book = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, keep_links=False)
    except Exception:
        raise HTTPException(400, "That file could not be read as an Excel workbook. Open it in Excel and save it again as .xlsx.")
    forms = sheet_forms.read_registration_forms(book)
    if not forms:
        raise HTTPException(400, "No Sub Contractor Registration Form was found in that workbook - "
                                 "each form needs a VENDOR CODE and the Name of the Sub Contractor.")
    existing = db.query(models.DBContractor).filter(models.DBContractor.client_id == client.id).all()
    by_code = {(c.vendor_code or "").strip().upper(): c for c in existing if c.vendor_code}
    by_name = {norm_name(c.company_name): c for c in existing if c.company_name}
    created, updated, skipped, warnings = [], [], [], []
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    source = os.path.basename(file.filename or "workbook")
    # The Master's import is signed off as it is made. Anybody else's is registered one by one, and each climbs its route.
    by_master = not is_colleague(request) and (actor_id is None or raised_by_owner(db, client.id, actor_id))
    for f in forms:
        name = (f.get("company_name") or "").strip()
        code = re.sub(r"\s", "", f.get("vendor_code") or "").upper()
        where = "%s (sheet '%s')" % (code or name, f["sheet"])
        if not name:
            skipped.append("%s: no name of the sub contractor." % where)
            continue
        con = by_code.get(code) if code else None
        if con is not None and norm_name(con.company_name) != norm_name(name) \
                and by_name.get(norm_name(name)) is not None:
            # Already on the books under a code of its own - brought up to date there.
            con, code = by_name[norm_name(name)], ""
        elif con is not None and norm_name(con.company_name) != norm_name(name):
            # The code is somebody else's. The sheet's own name often carries the right one.
            m = re.match(r"^\s*([A-Za-z]+\d+)", f["sheet"])
            alt = m.group(1).upper() if m else ""
            if alt and alt != code and alt not in by_code:
                warnings.append("%s: %s is already %s, so %s was registered as %s, the code in the sheet's name."
                                % (where, code, con.company_name, name, alt))
                code, con = alt, None
            else:
                skipped.append("%s: %s is already %s. Give %s its own code and import again, or add it by hand."
                               % (where, code, con.company_name, name))
                continue
        if con is None:
            con = by_name.get(norm_name(name))
        if con is None:
            con = models.DBContractor(client_id=client.id, company_name=name[:200],
                                      vendor_code=code or next_vendor_code(db, client.id),
                                      registration_status="APPROVED" if by_master else "PENDING", registered_by=actor_id,
                                      registered_by_name=("Imported from %s" % source) if by_master else "%s, from %s" % (actor_name, source),
                                      approved_by_name="Registration form on file" if by_master else "",
                                      approved_at=now if by_master else "")
            db.add(con)
            created.append(con)
        elif con not in created:
            updated.append(con)
        if code and not con.vendor_code:
            con.vendor_code = code
        # Tax and bank identifiers go in only when they are the right shape.
        pan = re.sub(r"\s", "", f.get("pan") or "").upper()
        gstin = re.sub(r"\s", "", f.get("gst_number") or "").upper()
        ifsc = re.sub(r"\s", "", f.get("bank_ifsc") or "").upper()
        aadhaar = re.sub(r"\s", "", f.get("aadhaar") or "")
        if gstin and not (len(gstin) == 15 and state_from_gstin(gstin) and
                          re.match(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$", gstin)):
            warnings.append("%s: GST Reg No '%s' is not a GSTIN - left blank." % (where, f.get("gst_number")))
            gstin = ""
        if pan and not re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", pan):
            warnings.append("%s: PAN '%s' is not a PAN - left blank." % (where, f.get("pan")))
            pan = ""
        if not pan and gstin:
            pan = gstin[2:12]
        if ifsc and not re.match(r"^[A-Z]{4}0[A-Z0-9]{6}$", ifsc):
            warnings.append("%s: IFSC '%s' is not an IFSC - left blank." % (where, f.get("bank_ifsc")))
            ifsc = ""
        if aadhaar and not re.match(r"^\d{12}$", aadhaar):
            warnings.append("%s: Aadhaar '%s' is not twelve digits - left blank." % (where, f.get("aadhaar")))
            aadhaar = ""
        values = {"contact_person": f.get("contact_person"), "email": f.get("email"),
                  "phone_number": f.get("phone_number"), "address": f.get("address"),
                  "bank_name": f.get("bank_name"), "bank_account": re.sub(r"\s", "", f.get("bank_account") or ""),
                  "bank_branch": f.get("bank_branch"), "registered_project": f.get("registered_project"),
                  "joining_date": f.get("joining_date"), "pin_code": f.get("pin_code"), "city": f.get("city"),
                  "state": f.get("state"), "nature_of_work": f.get("nature_of_work"),
                  "entity_type": f.get("entity_type"), "pan": pan, "gst_number": gstin, "bank_ifsc": ifsc,
                  "aadhaar": aadhaar}
        before = money_details(con)
        for key, value in values.items():
            value = (value or "").strip() if isinstance(value, str) else value
            if value:
                setattr(con, key, str(value)[:300])
        if con not in created:
            hold_changed_details(db, client, con, before, actor_id, actor_name, request)
        con.declaration_signed = True
        if code:
            by_code[code] = con
        by_name[norm_name(name)] = con
        db.flush()
    if not by_master and created:
        first = {}
        for con in created:
            step = approval_steps.start(db, "contractor", con, actor_id)
            first.setdefault(step.approver_id, []).append(con)
        for approver, cons in first.items():          # told once, however many came in the workbook
            if approver:
                notify_employee(db, client.id, approver, "%d sub contractor registrations waiting for you" % len(cons),
                                "Imported by %s: %s." % (actor_name, ", ".join(c.company_name for c in cons[:5]) + (" and more" if len(cons) > 5 else "")),
                                link="/next/approvals")
    log_audit(db, client.id, "contractors_imported", "contractor", None, source,
              "%d new, %d updated, %d skipped" % (len(created), len(updated), len(skipped)), request)
    db.commit()
    if not by_master and created and None in first:
        approval_steps.tell(db, "contractor", first[None][0], "%d imported by %s." % (len(first[None]), actor_name))
        db.commit()
    return {"ok": True, "created": len(created), "updated": len(set(c.id for c in updated)),
            "skipped": skipped, "warnings": warnings,
            "message": "%d sub contractor%s registered from the workbook%s, %d brought up to date%s." % (
                len(created), "" if len(created) == 1 else "s", "" if by_master or not created else " and sent for approval", len(set(c.id for c in updated)),
                (", %d not imported" % len(skipped)) if skipped else "")}


@router.post("/api/wo/contractors/{con_id}/{action}")
def decide_contractor_registration(con_id: int, action: str, request: Request, body: dict = None,
                                   db: Session = Depends(get_db)):
    """Taking a sub contractor on: the registration form approved, or sent
    back with what is wrong on it. Not by the person who filled it in."""
    client, actor_id, actor_name = wo_actor(request, db, "subcontracts.approve")
    con = db.query(models.DBContractor).filter(models.DBContractor.id == con_id,
                                               models.DBContractor.client_id == client.id).first()
    if not con:
        raise HTTPException(404, "Contractor not found")
    move = (action or "").lower()
    if move not in ("approve", "reject"):
        raise HTTPException(404, "Unknown action")
    comments = ((body or {}).get("comments") or "").strip()
    if (con.registration_status or "APPROVED") != "PENDING":
        raise HTTPException(409, "%s is not waiting for approval." % (con.vendor_code or con.company_name))
    refuse_colleague(request)
    if actor_id and con.registered_by == actor_id:
        raise HTTPException(403, "You registered %s, so somebody else has to approve it." % con.company_name)
    if actor_id and actor_id in approval_steps.changers(con):
        raise HTTPException(403, "You changed %s's bank or tax details, so somebody else has to approve them." % con.company_name)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    who = actor_name if actor_id else owner_label(db, client.id)
    if move == "approve":
        missing = registration_missing(con)
        if missing:
            raise HTTPException(409, "%s's registration form still needs %s - they are paid on what it says. Send it "
                                     "back to be completed." % (con.company_name, ", ".join(missing)))
        if not approval_steps.decide(db, "contractor", con, actor_id, who, True, comments):
            log_audit(db, client.id, "contractor_step_approved", "contractor", con.id, con.company_name or "", comments, request)
            db.commit()
            step = approval_steps.tell(db, "contractor", con, "%s is to be registered." % (con.vendor_code or con.company_name), who)
            waits = approval_steps.name_of(db, step)
            db.commit()
            return {"ok": True, "contractor": contractor_dict(con),
                    "message": "Signed. %s now waits with %s." % (con.vendor_code or con.company_name, waits)}
        con.registration_status, con.approved_by_name, con.approved_at = "APPROVED", who, now
        con.rejection_reason = ""
        con.details_changed_by, con.details_changers = None, ""
    else:
        if not comments:
            raise HTTPException(400, "Say what is wrong with the form, so it can be put right.")
        approval_steps.decide(db, "contractor", con, actor_id, who, False, comments)
        con.registration_status, con.rejection_reason = "REJECTED", comments
    log_audit(db, client.id, "contractor_%s" % ("approved" if move == "approve" else "sent_back"), "contractor",
              con.id, con.company_name or "", comments, request)
    if con.registered_by:
        notify_employee(db, client.id, con.registered_by,
                        "Registration %s: %s" % ("approved" if move == "approve" else "sent back", con.company_name),
                        ("%s is now a registered sub contractor." % con.vendor_code) if move == "approve"
                        else "Put right: " + comments, link="/next/subcontractors/vendors")
    db.commit()
    return {"ok": True, "contractor": contractor_dict(con),
            "message": "%s %s." % (con.vendor_code or con.company_name,
                                   "approved - an order can now be issued to them" if move == "approve"
                                   else "sent back")}


@router.post("/api/wo/orders/{order_id}/charge-budget")
def wo_charge_budget(order_id: int, body: ChargeBudgetIn, request: Request,
                     db: Session = Depends(get_db)):
    """Charge the schedule to one cost centre in a single move - the lines
    not yet charged, or every line. Most orders spend one allocation, and
    picking it on two hundred lines one at a time is how lines get missed."""
    client, _, _ = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    if order.status not in WO_EDITABLE:
        raise HTTPException(409, "Only a draft order can be re-charged.")
    budget_id = wo_valid_budget_id(db, client.id, order, body.budget_id)
    if not budget_id:
        raise HTTPException(400, "That cost centre is not on this order's project.")
    n = 0
    for item in db.query(models.DBSubcontractItem).filter(
            models.DBSubcontractItem.order_id == order.id).all():
        if item.is_header or (body.only_blank and item.budget_id):
            continue
        item.budget_id = budget_id
        n += 1
    db.commit()
    db.refresh(order)
    return {"order": wo_dict(db, order, detail=True),
            "message": "%d line%s charged." % (n, "" if n == 1 else "s")}


def wo_line_key(line, header, parts, sections):
    """The BOQ line a schedule line is: a heading keeps the BOQ heading it came from, a line for a whole heading the
    heading it stands for (its parts carry the BOQ lines), and any other line the BOQ line it is."""
    key = (line.boq_key or "").strip()[:40]
    if header or parts:
        return key if key in sections else ""
    return key


def wo_checked_parts(raw, quantity, project_boq):
    """The BOQ lines a heading-total line adds up, and how many of them are no longer on this project's BOQ.

    The parts are scaled to the quantity on the line, so editing the total in the schedule shares the change out
    instead of leaving them out of step. A quantity cleared to nothing leaves them as they were, so typing it back
    in later still knows which BOQ lines it is. A part whose BOQ line a revision took away is let go, and the save
    says so, as it does for any other line that is not on the BOQ."""
    parts, gone = [], 0
    for p in raw or []:
        key = str((p or {}).get("key") or "")
        qty = qty3((p or {}).get("qty") or 0)
        if not key:
            continue
        if key not in project_boq or project_boq[key].kind not in BOQ_PRICED:
            gone += 1
            continue
        if qty > 0:
            part = {"key": key, "qty": qty}
            if (p or {}).get("rate"):
                part["rate"] = unit_rate(p["rate"])        # its own rate before it was added up, for splitting it back
            parts.append(part)
    total = sum(p["qty"] for p in parts)
    if parts and total > 0 and quantity > 0 and abs(total - quantity) > 0.0001:
        scale = quantity / total
        parts = [dict(p, qty=qty3(p["qty"] * scale)) for p in parts]
    return parts, gone


@router.post("/api/wo/orders/{order_id}/boq-lines")
def wo_add_boq_lines(order_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    """Lines of the project BOQ, ready to go into a contractor order's schedule (nothing saved).

    `lines` are BOQ lines taken one by one, `groups` headings taken as one line each (their quantities added up at one
    rate). Each comes back with its grade and the text of its heading, at the rate asked for or, if none, the rate
    the budget (or the last order) suggests. `headings` are the headings over them, and when `current` (the schedule
    on screen) is sent, `rows` is the whole schedule with them in it, laid out like the sheet and numbered. A line
    that would take more than the BOQ has left is warned of, not refused."""
    client, _, _ = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    wanted = body.get("lines") or []
    groups = body.get("groups") or []
    every = boq_current_lines(db, client.id, order.job_id)
    heads, path, place = order_outline(every)
    grade_of = line_materials(every, heads, path)
    found = {l.key: l for l in every if l.kind in BOQ_PRICED}
    keys = {str(w.get("key") or "") for w in wanted} | {str(p.get("key") or "") for g in groups for p in (g.get("parts") or [])}
    given = boq_given_to_contractors(db, client.id, keys)
    suggest = rate_suggestions(db, client.id, order.job_id, keys)
    out, warn = [], []
    leave_out = {str(h) for h in body.get("leave_out") or []}   # headings the person said not to bring

    def check(l, qty):
        if (given.get(l.key) or {}).get("other_unit") or suggest.get(l.key, (0, ""))[1] == "budget":
            return                                  # a budgeted line is weighed in money, on the budget; one given in another unit too
        total = (given.get(l.key) or {"qty": 0.0})["qty"] + qty
        if total > (l.quantity or 0) + 0.0001:
            warn.append("%s: %s would be given in all against %s in the BOQ" % (l.description[:30], qty3(total), qty3(l.quantity)))

    # A heading taken as one line. Lines of different units are never added together, so a heading in two units comes
    # back as two lines; the grade is the one they share, or none when they do not.
    for g in groups:
        heading = str(g.get("heading_key") or "")
        heading = heading if heading in heads else ""
        by_unit = {}
        for p in g.get("parts") or []:
            l = found.get(str(p.get("key") or ""))
            qty = qty3(p.get("quantity") or 0)
            if l and qty > 0:
                by_unit.setdefault((l.uom or "").strip(), []).append((l, qty))
        for uom, members in by_unit.items():
            qty = qty3(sum(q for _, q in members))
            if g.get("rate") is not None and str(g.get("rate")).strip() != "":
                rate, source = unit_rate(g.get("rate") or 0), ""
            else:
                rate, source = blended_rate([(l.key, q) for l, q in members], suggest)
            grades = {grade_of.get(l.key, "") for l, _ in members}
            out.append({"boq_key": heading, "boq_parts": [{"key": l.key, "qty": q} for l, q in members],
                        "activity_no": str(g.get("group_code") or ""), "item_code": "",
                        "item_description": str(g.get("description") or (heads[heading]["description"] if heading else members[0][0].description))
                        + ((" (%s)" % uom) if len(by_unit) > 1 and uom else ""),
                        # The heading's own text: what is written over it goes on the heading rows above.
                        "technical_spec": "\n".join(heads[heading]["notes"]) if heading else "", "uom": uom,
                        "quantity": qty, "unit_rate": rate, "rate_from": source,
                        "material": grades.pop() if len(grades) == 1 else "", "heading_level": 0})
            for l, q in members:
                check(l, q)
    for w in wanted:
        l = found.get(str(w.get("key") or ""))
        if not l:
            continue
        qty = qty3(w.get("quantity") if w.get("quantity") is not None else l.quantity)
        # The unit the contractor is given it in, chosen in the picker (the BOQ's when none is said): any unit goes, the
        # budget being weighed in money.
        uom = str(w.get("uom") or "").strip()[:20] or (l.uom or "")
        if w.get("rate") is not None and str(w.get("rate")).strip() != "":
            rate, source = unit_rate(w.get("rate") or 0), ""
        else:
            rate, source = suggest.get(l.key, (0.0, ""))
        out.append({"boq_key": l.key, "activity_no": l.item_no or l.group_code or "", "item_code": l.item_code or "",
                    "item_description": l.description, "technical_spec": l.remarks or "", "uom": uom,
                    "quantity": qty, "unit_rate": rate, "rate_from": source, "material": grade_of.get(l.key, ""),
                    "boq_parts": [], "heading_level": 0})
        if same_unit(uom, l.uom):
            check(l, qty)

    above = []
    for r in out:
        for h in headings_over(r, heads, path):
            if h not in above and h not in leave_out:
                above.append(h)
    reply = {"lines": out, "headings": [header_row(heads, h) for h in sorted(above, key=lambda k: place[k])], "warnings": warn}
    if isinstance(body.get("current"), list):
        reply["rows"] = [schedule_row_out(r) for r in arrange_schedule(list(body["current"]), heads, path, place, bring=out,
                                                                       leave_out=leave_out, materials=grade_of)]
    return reply


@router.post("/api/wo/orders/{order_id}/schedule/arrange")
def wo_arrange_schedule(order_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    """The schedule on screen laid out like the BOQ: in the sheet's order, every line under the headings that are on it,
    and numbered - the blank numbers, or all of them with `renumber`. It adds no line and no heading. Nothing is saved."""
    client, _, _ = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    every = boq_current_lines(db, client.id, order.job_id)
    heads, path, place = order_outline(every)
    rows = arrange_schedule(list(body.get("rows") or []), heads, path, place, renumber=bool(body.get("renumber")),
                            materials=line_materials(every, heads, path))
    return {"rows": [schedule_row_out(r) for r in rows]}


@router.post("/api/wo/orders/{order_id}/schedule/cumulative")
def wo_cumulative_schedule(order_id: int, body: dict, request: Request, db: Session = Depends(get_db)):
    """The schedule on screen made cumulative: its BOQ lines added up into one line per heading (`level` 0 the main
    headings, 1 the sub-headings ...), per unit and, with `keep_grades`, per grade - or, with `split`, every such line
    put back as the BOQ lines it stands for. The order's value stays as it was. Laid out and numbered; nothing saved."""
    client, _, _ = wo_actor(request, db)
    order = wo_or_404(db, client.id, order_id)
    every = boq_current_lines(db, client.id, order.job_id)
    heads, path, place = order_outline(every)
    materials = line_materials(every, heads, path)
    rows = list(body.get("rows") or [])
    if body.get("split"):                                       # the lines put back come with the headings over them
        rows = split_cumulative(rows, {l.key: l for l in every if l.kind in BOQ_PRICED}, materials)
    else:
        rows = make_cumulative(arrange_schedule(rows, heads, path, place, materials=materials), heads, path,
                               level=max(0, int(body.get("level") or 0)), keep_grades=body.get("keep_grades", True) is not False,
                               materials=materials)
    rows = arrange_schedule(rows, heads, path, place, renumber=True, materials=materials)
    return {"rows": [schedule_row_out(r) for r in rows]}
