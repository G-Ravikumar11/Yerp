"""Every document says in its footer who raised it (30 Nov 2026): the person, not the company they were signed in as; the same
name whoever prints it later; and never a guess where nobody is on record."""
import ast
import io
import os
import uuid

import openpyxl
import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

import main
from app import db as database, models
from app.core import person
from app.services import document_authors
from conftest import make_employee
from test_approval_steps import As, colleague, people  # noqa: F401  (colleague is a fixture)
from test_subcontract_orders import PASSWORD, masters, priced, sign_in

APP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app")


def pages(content):
    return [p.extract_text() for p in PdfReader(io.BytesIO(content)).pages]


def feet(content):
    """The raised-by line of each page."""
    out = []
    for text in pages(content):
        got = [l.strip() for l in text.splitlines() if l.strip().startswith(("Raised by:", "Prepared by:", "Issued by:"))]
        out.append(got[-1] if got else "")
    return out


def pdf(c, path):
    res = c.get(path)
    assert res.status_code == 200, (path, res.text[:200])
    assert res.headers["content-type"].startswith("application/pdf"), path
    return feet(res.content)


def sheet_feet(c, path):
    res = c.get(path)
    assert res.status_code == 200, (path, res.text[:200])
    return {ws.oddFooter.center.text or "" for ws in openpyxl.load_workbook(io.BytesIO(res.content)).worksheets}


def person_named(tenant, role, first, last="Kumar"):
    return make_employee(tenant, first_name=first, last_name=last, permission_role=role, password=PASSWORD)


@pytest.fixture
def named(tenant):
    """The Master, with a name of their own apart from the company's."""
    with database.SessionLocal() as db:
        c = db.query(models.DBClient).order_by(models.DBClient.id.desc()).first()
        c.contact_name, c.company_name = "Ravikumar", "Yalavarti Infra Projects"
        db.commit()
    return tenant


PO = {"supplier_name": "Steel Co", "line_items": [{"description": "Steel", "qty": 10, "price": 500, "tax_rate": "18%"}]}


# --- who it says -----------------------------------------------------------------------------------------------------------

def test_a_purchase_order_names_the_buyer_who_raised_it_whoever_prints_it(named):
    buyer, pm = person_named(named, "purchase", "Suresh"), person_named(named, "project_manager", "Anil")
    with As(buyer) as c:
        po = c.post("/api/purchase-orders", json=PO).json()["order"]["id"]
        assert pdf(c, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Suresh Kumar"]
    with As(pm) as c:
        assert pdf(c, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Suresh Kumar"]
    assert pdf(named, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Suresh Kumar"]
    assert sheet_feet(named, "/api/purchase-orders/%d/export.xlsx" % po) == {"Raised by: Suresh Kumar"}
    assert set(pdf(named, "/api/purchase-orders/%d/export.pdf" % po)) == {"Raised by: Suresh Kumar"}


def test_the_master_is_named_as_the_master_and_not_as_the_company(named):
    po = named.post("/api/purchase-orders", json=PO).json()["id"]
    assert pdf(named, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Ravikumar (Master)"]


def test_a_colleague_signed_in_as_the_company_is_named_themselves(named, colleague):  # noqa: F811
    po = colleague.post("/api/purchase-orders", json=PO).json()["id"]
    assert pdf(named, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Colleague"]


def test_every_page_of_a_work_order_carries_it_in_both_layouts(named):
    qs = person_named(named, "ho_qs", "Lakshmi", "Rao")
    unit, con, job = masters(named)
    with As(qs) as c:
        res = c.post("/api/wo/orders", json={"business_unit_id": unit["id"], "contractor_id": con["id"], "job_id": job["id"], "work_type": "Civil",
                                             "subject": "Raft", "commencement_date": "2026-05-01", "completion_date": "2026-11-30"})
        assert res.status_code == 200, res.text
        oid = res.json()["order"]["id"]
    assert named.put("/api/wo/orders/%d/boq" % oid, json={"lines": [
        {"activity_no": str(i), "item_description": "Work item number %d with a description long enough to take some room" % i, "uom": "cum", "quantity": 5, "unit_rate": 100}
        for i in range(1, 90)]}).status_code == 200
    for style in ("", "?style=letter"):
        got = pdf(named, "/api/wo/orders/%d/document.pdf%s" % (oid, style))
        assert len(got) > 1 and set(got) == {"Raised by: Lakshmi Rao"}, style
    assert sheet_feet(named, "/api/wo/orders/%d/boq.xlsx" % oid) == {"Raised by: Lakshmi Rao"}


def test_the_copy_sent_to_a_supplier_carries_it_too(named, monkeypatch):
    import base64
    from app.services import po_sending
    buyer = person_named(named, "purchase", "Suresh")
    with As(buyer) as c:
        po = c.post("/api/purchase-orders", json=PO).json()["order"]["id"]
    sent = {}
    monkeypatch.setattr(po_sending, "send_email_background", lambda *a, **k: sent.update(k) or (True, ""))
    with database.SessionLocal() as db:
        order = db.get(models.DBPurchaseOrder, po)
        fn = next(f for n, f in vars(po_sending).items() if callable(f) and getattr(f, "__module__", "") == po_sending.__name__
                  and "to" in f.__code__.co_varnames[:f.__code__.co_argcount] and "order" in f.__code__.co_varnames[:f.__code__.co_argcount])
        args = {"db": db, "client": db.get(models.DBClient, order.client_id), "order": order, "to": "s@example.com", "client_id": order.client_id}
        names = fn.__code__.co_varnames[:fn.__code__.co_argcount]
        fn(*[args.get(n, "") for n in names])
    assert feet(base64.b64decode(sent["pdf_b64"])) == ["Raised by: Suresh Kumar"]


def test_a_sub_contractors_registration_and_its_workbook(named):
    qs = person_named(named, "ho_qs", "Lakshmi", "Rao")
    with As(qs) as c:
        con = c.post("/api/wo/contractors", json={"company_name": "Fresh Works", "pan": "AAAPB1234C"}).json()["id"]
    assert set(pdf(named, "/api/wo/contractors/%d/registration.pdf" % con)) == {"Raised by: Lakshmi Rao"}
    assert sheet_feet(named, "/api/wo/contractors/%d/registration.xlsx" % con) == {"Raised by: Lakshmi Rao"}


def test_the_bills(named):
    from test_measurement_and_ra_bills import line_of, measure, placed_order, raise_bill
    from test_subcontractor_bills import live_order
    from test_subcontract_controls import certified_bill
    wo = placed_order(named)
    measure(named, wo["id"], line_of(named, wo["id"]), 100)
    ra = raise_bill(named, wo["id"]).json()["bill"]["id"]
    assert set(pdf(named, "/api/ra-bills/%d/document.pdf" % ra)) == {"Raised by: Ravikumar (Master)"}
    assert sheet_feet(named, "/api/ra-bills/%d/export.xlsx" % ra) == {"Raised by: Ravikumar (Master)"}
    assert sheet_feet(named, "/api/erp/work-orders/%d/export.xlsx" % wo["id"]) == {"Raised by: Ravikumar (Master)"}
    bill = certified_bill(named, live_order(named, pay_advance=False))
    got = pdf(named, "/api/sub-bills/%d/document.pdf" % bill["id"])
    assert len(got) >= 3 and set(got) == {"Raised by: Ravikumar (Master)"}
    assert sheet_feet(named, "/api/sub-bills/%d/export.xlsx" % bill["id"]) == {"Raised by: Ravikumar (Master)"}


def test_what_a_contractor_downloads_from_the_portal_names_the_same_person(named, portal):
    """Nobody signed in to the portal is staff, so the name can only come from the document itself."""
    from test_partner_portal import contractor_with_a_certified_bill, invite, join
    order, bill = contractor_with_a_certified_bill(named)
    join(portal, invite(named, "contractor", order["contractor_id"], "babu@example.com")["invite_url"])
    for path in ("/api/portal/orders/%d/document.pdf" % order["id"], "/api/portal/bills/%d/document.pdf" % bill["id"]):
        assert set(pdf(portal, path)) == {"Raised by: Ravikumar (Master)"}, path
    # A statement nobody raised is from the company whose letterhead it is on - never from the contractor reading it.
    assert set(pdf(portal, "/api/portal/statement.pdf")) == {"Prepared by: Yalavarti Projects Pvt Ltd"}


# --- every form there is ---------------------------------------------------------------------------------------------------------

def _job(tenant):
    j = tenant.post("/api/jobs", json={"name": "Tower"}).json()
    return j.get("id") or j["job"]["id"]


# Each kind of form printed from its own record: the record as it is stored, and its address.
FORMS = {
    "safety incident": (models.DBSafetyIncident, dict(kind="Near miss", happened_on="2026-11-30"), "/api/safety/incidents/%d/document.pdf"),
    "work permit": (models.DBWorkPermit, dict(kind="Hot work"), "/api/safety/permits/%d/document.pdf"),
    "worker screening": (models.DBWorkerScreening, dict(name="Ramu"), "/api/workers/%d/document.pdf"),
    "inspection": (models.DBInspection, dict(activity="Raft", inspected_on="2026-11-30"), "/api/qc/inspections/%d/document.pdf"),
    "ncr": (models.DBNcr, dict(description="Honeycombing", raised_on="2026-11-30"), "/api/qc/ncrs/%d/document.pdf"),
    "stock issue": (models.DBStockIssue, dict(issued_on="2026-11-30", status="POSTED"), "/api/stock-issues/%d/document.pdf"),
    "material voucher": (models.DBMaterialVoucher, dict(voucher_on="2026-11-30"), "/api/material-vouchers/%d/document.pdf"),
    "site diary": (models.DBSiteDiary, dict(diary_date="2026-11-30", status="DRAFT"), "/api/diary/%d/report.pdf"),
    "payment voucher": (models.DBMoneyEntry, dict(direction="OUT", amount=500, entry_date="2026-11-30", party_type="supplier", party_name="Steel Co"),
                        "/api/money/entries/%d/voucher.pdf"),
    "journal": (models.DBJournal, dict(voucher_date="2026-11-30", status="PENDING"), "/api/journals/%d/voucher.pdf"),
}


def _stored(tenant, model, values, who):
    jid = _job(tenant)
    with database.SessionLocal() as db:
        cid = db.get(models.DBJob, jid).client_id
        cols = set(model.__table__.columns.keys())
        v = {k: x for k, x in values.items() if k in cols}
        if "job_id" in cols:
            v["job_id"] = jid
        if "number" in cols:
            v["number"] = 7 if str(model.__table__.c.number.type).startswith("INT") else "N-%s" % uuid.uuid4().hex[:6]
        if "store_id" in cols and not model.__table__.c.store_id.nullable:
            store = models.DBStore(client_id=cid, name="Main", code="M%s" % uuid.uuid4().hex[:4])
            db.add(store)
            db.flush()
            v["store_id"] = store.id
        token = person.CURRENT_PERSON.set(who)
        try:
            d = model(client_id=cid, **v)
            db.add(d)
            db.commit()
        finally:
            person.CURRENT_PERSON.reset(token)
        return d.id


@pytest.mark.parametrize("kind", sorted(FORMS))
def test_each_form_names_whoever_raised_it(named, kind):
    model, values, path = FORMS[kind]
    id_ = _stored(named, model, values, person.Person("Meena Devi", 5))
    got = pdf(named, path % id_)
    assert got and set(got) == {"Raised by: Meena Devi"}, (kind, got)


@pytest.mark.parametrize("kind", sorted(FORMS))
def test_each_form_with_nobody_on_record_says_so_and_does_not_name_whoever_prints_it(named, kind):
    model, values, path = FORMS[kind]
    id_ = _stored(named, model, values, None)
    assert set(pdf(named, path % id_)) == {"Raised by: not recorded"}, kind


def _has_raised_by(node):
    return any(isinstance(k, ast.Constant) and k.value == "raised_by" for k in node.keys)


# Reports and statements: nobody raises one, so they say who prepared it (form_pdf does that by itself).
REPORTS = {("documents/forms.py", "statement_form_spec"), ("documents/forms.py", "brs_spec"), ("documents/forms.py", "cash_statement_spec"),
           ("documents/store/report_forms.py", "report_pdf_spec"), ("routers/hr.py", "full_and_final_pdf")}


def _sources():
    for folder, _, files in os.walk(APP):
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(folder, f)
                yield os.path.relpath(p, APP).replace(os.sep, "/"), open(p, encoding="utf-8").read()


def test_no_document_is_described_without_saying_who_raised_it():
    """A PDF's description that has a footer has `raised_by` beside it, or is one of the reports named above."""
    missing, seen = [], 0
    for path, text in _sources():
        if '"footer"' not in text or "blocks" not in text:
            continue
        for fn in [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.FunctionDef)]:
            for d in [n for n in ast.walk(fn) if isinstance(n, ast.Dict)]:
                keys = {k.value for k in d.keys if isinstance(k, ast.Constant)}
                if {"footer", "blocks"} <= keys:
                    seen += 1
                    if not _has_raised_by(d) and (path, fn.name) not in REPORTS:
                        missing.append((path, fn.name))
    assert seen >= 20 and not missing, missing


def test_each_form_built_in_its_own_route_is_given_its_record():
    """_field_doc without its record would fall back to naming whoever prints it. Only the bar bending schedule is a report."""
    for path, text in _sources():
        if path == "documents/forms.py":
            continue
        for call in [n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_field_doc"]:
            assert path == "routers/bbs.py" or any(k.arg == "record" for k in call.keywords), (path, call.lineno)


def test_each_single_documents_workbook_is_given_who_raised_it():
    """An address that exports one document by its number passes who raised it; a project's own reports do not."""
    import re
    reports = {"job_budget_export", "job_earned_value_export", "job_pnl_xlsx", "job_pnl_export", "hindrances_xlsx", "hindrance_xlsx"}
    checked = 0
    for path, text in _sources():
        for fn in [n for n in ast.walk(ast.parse(text)) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
            routes = [d.args[0].value for d in fn.decorator_list if isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant)]
            if not any(re.search(r"\{(?!job_id|kind)\w+\}.*\.xlsx$", str(r)) and "template" not in str(r) for r in routes):
                continue
            src = ast.get_source_segment(text, fn)
            if fn.name in reports or "sheet_response(" not in src and "_workbook(" not in src:
                continue
            checked += 1
            assert "raised_line(" in src or "raised_by" in src, (path, fn.name)
    assert checked >= 12, checked


def test_nothing_draws_a_pdf_outside_the_engines_that_put_the_line_in():
    unfooted = {"services/store_codes.py",      # sticky labels: a QR and a code, with no foot to a page
                "documents/hr_letter.py"}       # a letter to the employee: the owner wants no "Raised by" on it (22 Dec 2026)
    known = {"documents/form_pdf.py", "documents/wo_pdf.py", "services/programme_pdf.py"} | unfooted
    drawn = {p for p, t in _sources() if "BaseDocTemplate(" in t or "SimpleDocTemplate(" in t or "canvas.Canvas(" in t}
    assert drawn == known
    for p, t in _sources():
        if p in known - unfooted:
            assert "draw_raised_by(" in t, p


def test_every_workbook_made_is_footed_unless_it_is_a_template_to_fill_in():
    for p, t in _sources():
        if "Workbook()" in t:
            assert "foot_sheets(" in t, p


# --- reports, templates and the rest ------------------------------------------------------------------------------------------------

def test_a_report_says_who_prepared_it(named):
    pm = person_named(named, "project_manager", "Anil")
    assert sheet_feet(named, "/api/wo/contractors.xlsx") == {"Prepared by: Ravikumar (Master)"}
    with As(pm) as c:
        assert sheet_feet(c, "/api/wo/contractors.xlsx") == {"Prepared by: Anil Kumar"}
        assert set(pdf(c, "/api/wo/contractors.pdf")) == {"Prepared by: Anil Kumar"}


def test_a_template_that_is_read_back_in_is_left_alone():
    from app.core.sheets import sheet_response
    token = person.CURRENT_PERSON.set(person.Person("Anil Kumar", 1))
    try:
        made = {name: openpyxl.load_workbook(io.BytesIO(sheet_response(("A", "B"), [(1, 2)], name).body)).active.oddFooter.center.text
                for name in ("items_template.xlsx", "items.xlsx")}
    finally:
        person.CURRENT_PERSON.reset(token)
    assert made == {"items_template.xlsx": None, "items.xlsx": "Prepared by: Anil Kumar"}


def test_the_stores_own_documents(named):
    """Every printed form of the Store Hub, from its own record."""
    from datetime import date
    from app.models import store_control, store_core, store_inward, store_outward
    from app.documents import form_pdf
    from app.documents.store import control_forms, inward_forms, outward_forms
    from app.models.store_core import DocHeader
    jid, done = _job(named), []
    with database.SessionLocal() as db:
        cid = db.get(models.DBJob, jid).client_id
        client = db.get(models.DBClient, cid)
        store = store_core.DBStore(client_id=cid, code="S-%s" % uuid.uuid4().hex[:4], name="Main")
        db.add(store)
        db.commit()
        token = person.CURRENT_PERSON.set(person.Person("Gopal Rao", 4))
        try:
            for mod, forms in ((store_control, control_forms), (store_inward, inward_forms), (store_outward, outward_forms)):
                for model in [m for m in vars(mod).values() if isinstance(m, type) and hasattr(m, "__table__") and m.__module__ == mod.__name__
                              and (issubclass(m, DocHeader) or m.__name__ in ("DBStoreIndent", "DBStoreGatePass"))]:
                    v = {"client_id": cid, "number": "D-%s" % uuid.uuid4().hex[:6]}
                    for c in model.__table__.columns:
                        if c.name in v or c.nullable or c.primary_key or c.default is not None or c.server_default is not None:
                            continue
                        v[c.name] = (store.id if "store" in c.name else jid if "project" in c.name or "job" in c.name
                                     else date(2026, 11, 30) if "DATE" in str(c.type) else 1 if "INT" in str(c.type) else "x")
                    d = model(**v)
                    db.add(d)
                    db.commit()
                    assert document_authors.author_name(db, d) == "Gopal Rao", model.__name__
                    done.append((forms, d))
        finally:
            person.CURRENT_PERSON.reset(token)
        printed = 0
        for forms, d in done:
            for name, (_label, make) in forms.FORMS.items() if hasattr(forms, "FORMS") else ():
                try:
                    spec = make(db, client, d)
                except Exception:
                    db.rollback()
                    continue                                   # a form of another kind of document
                assert feet(form_pdf.build_form_pdf(spec))[0] == "Raised by: Gopal Rao", (forms.__name__, name)
                printed += 1
    assert len(done) >= 9 and printed >= 6, (len(done), printed)


def test_a_filled_budget_sheet_is_still_read_back(named):
    from test_budget_upload import as_file, download
    from test_budgeting import keyed
    jid, _ = keyed(named)
    wb, ws, *_ = download(named, jid)
    assert ws.oddFooter.center.text.startswith("Prepared by:")
    assert named.post("/api/jobs/%d/budget/upload/preview" % jid, files=as_file(wb)).json()["counts"]["error"] == 0


def test_an_employee_opening_their_payslip_is_not_named_as_having_made_it():
    from app.documents import payslip
    token = person.CURRENT_PERSON.set(person.Person("The Employee", 9))
    try:
        assert payslip.raised_line_of({"company": {"name": "Yalavarti Infra"}}) == "Raised by: Yalavarti Infra payroll"
        assert payslip.raised_line_of({"raised_by": "Raised by: HR Person"}) == "Raised by: HR Person"
    finally:
        person.CURRENT_PERSON.reset(token)


# --- documents from before this, and the rest of the rules ------------------------------------------------------------------------------

def _author(tenant, model, **values):
    id_ = _stored(tenant, model, values, None)
    with database.SessionLocal() as db:
        return document_authors.author_name(db, db.get(model, id_))


def test_a_document_from_before_takes_the_name_it_already_carries(named):
    emp = person_named(named, "purchase", "Suresh")
    assert _author(named, models.DBMoneyEntry, direction="OUT", amount=1, recorded_by_name="Asha Rani") == "Asha Rani"
    assert _author(named, models.DBPurchaseOrder, submitted_by=emp["id"], status="Approved") == "Suresh Kumar"
    assert _author(named, models.DBMoneyEntry, direction="OUT", amount=1, recorded_by_name="Ravikumar") == "Ravikumar (Master)"


def test_the_companys_name_is_never_printed_as_a_person(named):
    assert _author(named, models.DBMoneyEntry, direction="OUT", amount=1, recorded_by_name="Yalavarti Infra Projects") == "Master's account"
    assert _author(named, models.DBPurchaseOrder, status="Approved") == "Master's account", "sent, and by nobody on the staff"


def test_nobody_is_named_by_guesswork(named):
    assert _author(named, models.DBPurchaseOrder, status="Draft") == "not recorded"
    assert _author(named, models.DBContractor, company_name="X", registered_by_name="Imported from codes.xlsx") == "not recorded"


def test_a_name_from_another_company_is_never_found(named, second_tenant):
    other = person_named(second_tenant, "purchase", "Stranger")
    assert _author(named, models.DBPurchaseOrder, submitted_by=other["id"], status="Draft") == "not recorded"


def test_an_id_used_again_takes_the_new_documents_author(named):
    id_ = _stored(named, models.DBNcr, {"description": "a"}, person.Person("First", 1))
    with database.SessionLocal() as db:
        n = db.get(models.DBNcr, id_)
        cid, jid = n.client_id, n.job_id
        db.delete(n)
        db.commit()
        token = person.CURRENT_PERSON.set(person.Person("Second", 2))
        try:
            again = models.DBNcr(id=id_, client_id=cid, job_id=jid, number="AGAIN-%s" % uuid.uuid4().hex[:5], description="b")
            db.add(again)
            db.commit()
        finally:
            person.CURRENT_PERSON.reset(token)
        assert document_authors.author_name(db, again) == "Second"


def test_changing_a_document_does_not_change_who_raised_it(named):
    buyer = person_named(named, "purchase", "Suresh")
    with As(buyer) as c:
        po = c.post("/api/purchase-orders", json=PO).json()["order"]["id"]
    with database.SessionLocal() as db:
        token = person.CURRENT_PERSON.set(person.Person("Somebody Else", 99))
        try:
            db.get(models.DBPurchaseOrder, po).notes = "changed"
            db.commit()
        finally:
            person.CURRENT_PERSON.reset(token)
        assert document_authors.author_name(db, db.get(models.DBPurchaseOrder, po)) == "Suresh Kumar"


def test_one_persons_sign_in_does_not_carry_into_anothers_request(named):
    a, b = person_named(named, "purchase", "Suresh"), person_named(named, "project_manager", "Anil")
    with As(a) as ca, As(b) as cb:
        one = ca.post("/api/purchase-orders", json=PO).json()["order"]["id"]
        cb.get("/api/approvals/inbox")
        two = ca.post("/api/purchase-orders", json=PO).json()["order"]["id"]
    for po in (one, two):
        assert pdf(named, "/api/purchase-orders/%d/document.pdf" % po) == ["Raised by: Suresh Kumar"]
    assert person.CURRENT_PERSON.get() is None


def test_a_name_in_another_script_still_prints_and_a_long_one_is_cut(named):
    from app.documents import form_pdf
    out = form_pdf.build_form_pdf({"title": "x", "blocks": [{"type": "text", "text": "x"}], "raised_by": "Raised by: రవి Rao"})
    assert "Rao" in feet(out)[0]
    assert len(person.clean_name("a" * 200)) == 60


def test_an_ampersand_in_a_name_is_not_read_as_a_code_by_excel():
    wb = person.foot_sheets(openpyxl.Workbook(), "Raised by: A & B")
    buf = io.BytesIO()
    wb.save(buf)
    import zipfile
    xml = zipfile.ZipFile(io.BytesIO(buf.getvalue())).read("xl/worksheets/sheet1.xml").decode()
    assert "A &amp;&amp; B" in xml
