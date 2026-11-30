"""Who raised a document, for the small line in its footer.

The records do not agree on this: some keep a name, some an id, some only whoever sent it for approval, and what is made by
anybody signed in as the company keeps the company's name rather than the person's. So whoever is signed in is written down
once, here, when the document is first saved - whatever kind it is - and that is what its footer says.

A document from before this takes the name it already carries. Where none is on record the footer says so: it is never
guessed, since it goes on paper that gets signed.
"""
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import Session

from app import models
from app.core.person import CURRENT_PERSON, clean_name

# The kinds of document that are printed, sent or filed. The Store Hub's own (anything with a DocHeader) are added below.
DOCUMENTS = {
    "DBSubcontractOrder", "DBPurchaseOrder", "DBWorkOrder", "DBRABill", "DBSubBill", "DBPayslip", "DBInvoice", "DBBill",
    "DBEstimate", "DBEwayBill", "DBRfq", "DBGoodsReceipt", "DBStockIssue", "DBMaterialVoucher", "DBContractor",
    "DBSafetyIncident", "DBWorkPermit", "DBWorkerScreening", "DBEquipmentCheck", "DBInspection", "DBNcr", "DBSiteDiary",
    "DBMoneyEntry", "DBJournal", "DBSupplierDebitNote", "DBCreditNote", "DBRetentionRelease", "DBVariationOrder",
    "DBBoqVariation", "DBBoq", "DBStoreIndent", "DBStoreGatePass",
}
NOT_RECORDED = "not recorded"
MASTERS_ACCOUNT = "Master's account"

# Where a document from before this may already carry a name, the likeliest first, and where it carries the person's id.
NAME_FIELDS = ("raised_by_name", "created_by_name", "requested_by_name", "prepared_by_name", "registered_by_name", "recorded_by_name",
               "issued_by_name", "received_by_name", "submitted_by_name", "reported_by", "raised_by", "issued_by", "recorded_by",
               "submitted_by", "inspected_by", "screened_by", "created_by")
ID_FIELDS = ("raised_by", "created_by_id", "requested_by_id", "prepared_by", "registered_by", "issued_by", "recorded_by",
             "received_by", "submitted_by")
# Sent for approval with nobody's id on it: it was sent by somebody signed in as the company.
SENT_FROM_THE_ACCOUNT = {"DBSubcontractOrder": ("DRAFT",), "DBPurchaseOrder": ("Draft",), "DBWorkOrder": ("Draft",),
                         "DBRABill": ("DRAFT",), "DBSubBill": ("DRAFT",)}


def is_document(obj):
    from app.models.store_core import DocHeader
    return type(obj).__name__ in DOCUMENTS or isinstance(obj, DocHeader)


@event.listens_for(Session, "after_flush")
def _write_down_who(session, _ctx):
    person = CURRENT_PERSON.get()
    if person is None:
        return
    made = [o for o in session.new if getattr(o, "id", None) and getattr(o, "client_id", None) and is_document(o)]
    if not made:
        return
    t = models.DBDocumentAuthor.__table__
    conn, now = session.connection(), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for o in made:
        # An id used again (a deleted document's) belongs to the new document.
        conn.execute(t.delete().where(t.c.doc_table == o.__tablename__, t.c.doc_id == o.id))
    conn.execute(t.insert(), [{"client_id": o.client_id, "doc_table": o.__tablename__, "doc_id": o.id, "name": person.name,
                               "employee_id": person.employee_id, "member_id": person.member_id, "created_at": now} for o in made])


def _account(db, client_id):
    """(the names that mean the company's own sign-in and not a person; the Master's own name)."""
    c = db.query(models.DBClient).filter(models.DBClient.id == client_id).first()
    names = {clean_name(x).lower() for x in ((c.company_name, c.email) if c else ())} | {"account holder", "owner", "master", "the master"}
    return names, (clean_name(c.contact_name) if c else "")


def author_name(db, record):
    """The name of whoever raised this document, or NOT_RECORDED."""
    if record is None:
        return NOT_RECORDED
    row = db.query(models.DBDocumentAuthor.name).filter(models.DBDocumentAuthor.doc_table == record.__tablename__,
                                                        models.DBDocumentAuthor.doc_id == record.id).first()
    if row and row[0]:
        return row[0]
    company, master = _account(db, record.client_id)
    from_account = False
    for f in NAME_FIELDS:
        v = getattr(record, f, None)
        if not isinstance(v, str) or not clean_name(v) or clean_name(v).isdigit():
            continue
        v = clean_name(v)
        if v.lower().startswith("imported from"):
            continue                                        # a file's name is not a person
        if v.lower() in company:
            from_account = True
            continue
        return "%s (Master)" % v if master and v.lower() == master.lower() else v
    for f in ID_FIELDS:
        v = getattr(record, f, None)
        if isinstance(v, int) and not isinstance(v, bool):
            e = db.query(models.DBEmployee).filter(models.DBEmployee.id == v, models.DBEmployee.client_id == record.client_id).first()
            name = clean_name("%s %s" % (e.first_name or "", e.last_name or "")) if e else ""
            if name:
                return name
    drafts = SENT_FROM_THE_ACCOUNT.get(type(record).__name__)
    if from_account or (drafts and record.submitted_by is None and (record.status or drafts[0]) not in drafts):
        return MASTERS_ACCOUNT
    return NOT_RECORDED


def raised_line(db, record):
    """The footer line of a document that has a record behind it."""
    return "Raised by: %s" % author_name(db, record)
