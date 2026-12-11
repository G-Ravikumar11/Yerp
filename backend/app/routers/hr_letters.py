"""Offer Letters: offer, appointment (joining), internship and the other letters HR issues, written on the company's
letterhead from a few particulars, made into a PDF with the authorised signatory's place left empty, and emailed to the
person from the company's mail. HR and the Master only.

A letter is emailed only once it is signed: the signed copy is uploaded back here, and that copy is what is sent.
"""
import base64
import json
import os
import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session, defer

from app import models
from app.core.audit import log_audit
from app.core.auth import require_hr_or_master
from app.core.notifications import default_from_email, send_email_background
from app.db import get_db, get_read_db
from app.documents import hr_letter
from app.documents.letterhead import letterhead
from app.routers.celebrations import _viewer
from app.services.wallet_ai import require_credit

router = APIRouter()

# Who may: HR and the Master, and anybody the Master has set on the Offer Letters card. Read only opens the screen, the
# letters and their PDFs; Read & write also makes, changes, signs, deletes and emails them.
READ = ("letters.view", "letters.manage")
WRITE = "letters.manage"
MAX_SIGNED_BYTES = 10 * 1024 * 1024
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MOBILE_RE = re.compile(r"^\+?[\d\s\-()]{7,20}$")
FIELD_KEYS = {"salutation", "name", "greeting_name", "mobile", "email", "address"} | {f[0] for f in hr_letter.F.values()}


class LetterIn(BaseModel):
    kind: str
    employee_id: Optional[int] = None
    letter_date: Optional[str] = ""
    fields: dict = {}
    subject: Optional[str] = ""
    body: Optional[str] = ""
    signatory_title: Optional[str] = ""
    signatory_name: Optional[str] = ""


class DraftIn(BaseModel):
    kind: str
    fields: dict = {}


class SendIn(BaseModel):
    email: Optional[str] = ""
    message: Optional[str] = ""


def _clean_fields(raw):
    """Only the particulars a letter knows, each as short text."""
    out = {}
    for k, v in (raw or {}).items():
        if k in FIELD_KEYS and v not in (None, ""):
            limit = 600 if k == "address" else 200
            out[k] = str(v).strip()[:limit]
    if out.get("salutation") not in hr_letter.SALUTATIONS:
        out.pop("salutation", None)
    return out


def _company(db, client):
    """The company as its letterhead prints it, with its phone and email."""
    head = letterhead(db, client)
    got = {s.key: s.value or "" for s in db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client.id,
        models.DBSettings.key.in_(["phone_number", "email", "company_name"])).all()}
    return {**head, "name": head.get("name") or got.get("company_name") or client.company_name or "",
            "phone": client.phone_number or got.get("phone_number", ""),
            "email": got.get("email") or client.email or "", "website": (client.website or "").strip()}


def _letter_or_404(db, client_id, letter_id, with_signed=False):
    q = db.query(models.DBHrLetter).filter(models.DBHrLetter.id == letter_id,
                                           models.DBHrLetter.client_id == client_id)
    if not with_signed:
        q = q.options(defer(models.DBHrLetter.signed_pdf))
    row = q.first()
    if not row:
        raise HTTPException(status_code=404, detail="Letter not found")
    return row


def _fields(row):
    try:
        return json.loads(row.fields or "{}") or {}
    except ValueError:
        return {}


def _as_dict(row, has_signed=None):
    return {"id": row.id, "number": row.number, "kind": row.kind,
            "kind_label": hr_letter.KINDS.get(row.kind, (row.kind,))[0],
            "employee_id": row.employee_id, "name": row.name, "email": row.email, "letter_date": row.letter_date,
            "fields": _fields(row), "subject": row.subject, "body": row.body,
            "signatory_title": row.signatory_title, "signatory_name": row.signatory_name,
            "status": row.status, "sent_at": row.sent_at, "sent_to": row.sent_to,
            "signed_name": row.signed_name,
            "has_signed": bool(row.signed_name) if has_signed is None else has_signed,
            "created_by": row.created_by, "created_at": row.created_at}


def _check_date(value, label):
    value = (value or "").strip()
    if not value:
        return ""
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=400, detail="%s must be a date." % label)
    return value


def _next_number(db, client, company, kind, letter_date):
    """<company code>/HR/<letter code>/<year>/001 - one run of numbers per kind of letter a year."""
    code = re.sub(r"[^A-Z0-9]", "", (company.get("code") or "").upper()) or \
        "".join(w[0] for w in re.findall(r"[A-Za-z]+", company.get("name") or "") if w)[:5].upper() or "CO"
    prefix = "%s/HR/%s/%s/" % (code, hr_letter.KINDS[kind][1], (letter_date or hr_letter.today())[:4])
    taken = [n for (n,) in db.query(models.DBHrLetter.number).filter(
        models.DBHrLetter.client_id == client.id, models.DBHrLetter.number.like(prefix + "%")).all()]
    last = max((int(n[len(prefix):]) for n in taken if n[len(prefix):].isdigit()), default=0)
    return "%s%03d" % (prefix, last + 1)


def _apply(db, client, row, body: LetterIn, company):
    if body.kind not in hr_letter.KINDS:
        raise HTTPException(status_code=400, detail="Choose a kind of letter.")
    fields = _clean_fields(body.fields)
    if not fields.get("name"):
        raise HTTPException(status_code=400, detail="Write the name of the person the letter is for.")
    email = fields.get("email", "")
    if email and not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="That email address does not look right.")
    if fields.get("mobile") and not MOBILE_RE.match(fields["mobile"]):
        raise HTTPException(status_code=400, detail="That mobile number does not look right.")
    if body.employee_id:
        emp = db.query(models.DBEmployee.id).filter(models.DBEmployee.id == body.employee_id,
                                                    models.DBEmployee.client_id == client.id).first()
        if not emp:
            raise HTTPException(status_code=400, detail="Employee not found")
    for key, label, kind in (hr_letter.F[f] for f in hr_letter.KINDS[body.kind][2]):
        if kind == "date" and fields.get(key):
            fields[key] = _check_date(fields[key], label)
    subject, words = hr_letter.draft(body.kind, fields, company.get("name"))
    row.kind = body.kind
    row.employee_id = body.employee_id or None
    row.name = fields["name"]
    row.email = email
    row.letter_date = _check_date(body.letter_date, "The letter's date") or row.letter_date or hr_letter.today()
    row.fields = json.dumps(fields)
    row.subject = (body.subject or "").strip()[:200] or subject
    row.body = (body.body or "").strip()[:20000] or words
    row.signatory_title = (body.signatory_title or "").strip()[:100] or hr_letter.KINDS[body.kind][5]
    row.signatory_name = (body.signatory_name or "").strip()[:100]


def _pdf_of(db, client, row):
    return hr_letter.pdf_bytes({"kind": row.kind, "number": row.number, "letter_date": row.letter_date,
                                **_fields(row), "name": row.name, "subject": row.subject, "body": row.body,
                                "signatory_title": row.signatory_title, "signatory_name": row.signatory_name},
                               _company(db, client))


def _file_name(row, signed=False):
    label = re.sub(r"[^A-Za-z0-9]+", "_", hr_letter.KINDS.get(row.kind, ("Letter",))[0]).strip("_")
    who = re.sub(r"[^A-Za-z0-9]+", "_", row.name or "").strip("_")
    return "%s_%s%s.pdf" % (label, who or row.id, "_signed" if signed else "")


@router.get("/api/hr-letters/kinds")
def letter_kinds(request: Request, db: Session = Depends(get_read_db)):
    """The kinds of letter, the particulars each asks for, and the company they will be written for."""
    client = require_hr_or_master(request, db, READ)
    company = _company(db, client)
    return {"kinds": hr_letter.kinds_for_screen(), "salutations": hr_letter.SALUTATIONS,
            "company": {k: company.get(k, "") for k in ("name", "address", "phone", "email", "website", "gstin")},
            "mail_ready": bool(os.getenv("SMTP_HOST", "").strip()) or bool(
                db.query(models.DBSettings.id).filter(models.DBSettings.key == "GOOGLE_REFRESH_TOKEN").first())}


@router.post("/api/hr-letters/draft")
def letter_draft(request: Request, body: DraftIn, db: Session = Depends(get_read_db)):
    """The words of a letter from its particulars, for HR to read and change before it is made."""
    client = require_hr_or_master(request, db, WRITE)
    if body.kind not in hr_letter.KINDS:
        raise HTTPException(status_code=400, detail="Choose a kind of letter.")
    subject, words = hr_letter.draft(body.kind, _clean_fields(body.fields), _company(db, client).get("name"))
    return {"subject": subject, "body": words, "signatory_title": hr_letter.KINDS[body.kind][5]}


@router.get("/api/hr-letters")
def list_letters(request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, READ)
    rows = db.query(models.DBHrLetter).options(defer(models.DBHrLetter.signed_pdf), defer(models.DBHrLetter.body)) \
        .filter(models.DBHrLetter.client_id == client.id).order_by(models.DBHrLetter.id.desc()).limit(500).all()
    return [{k: v for k, v in _as_dict(r).items() if k != "body"} for r in rows]


@router.get("/api/hr-letters/{letter_id}")
def get_letter(letter_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, READ)
    return _as_dict(_letter_or_404(db, client.id, letter_id))


@router.post("/api/hr-letters")
def create_letter(request: Request, body: LetterIn, db: Session = Depends(get_db)):
    client = require_hr_or_master(request, db, WRITE)
    company = _company(db, client)
    row = models.DBHrLetter(client_id=client.id)
    _apply(db, client, row, body, company)
    row.number = _next_number(db, client, company, row.kind, row.letter_date)
    row.created_by = _viewer(request, db)[2]
    db.add(row)
    db.flush()
    log_audit(db, client.id, "hr_letter_created", "hr_letter", row.id, row.number,
              "%s for %s" % (hr_letter.KINDS[row.kind][0], row.name), request)
    db.commit()
    db.refresh(row)
    return _as_dict(row, has_signed=False)


@router.put("/api/hr-letters/{letter_id}")
def update_letter(letter_id: int, request: Request, body: LetterIn, db: Session = Depends(get_db)):
    """Changes the letter. A signed copy uploaded earlier no longer matches it, so it is dropped."""
    client = require_hr_or_master(request, db, WRITE)
    row = _letter_or_404(db, client.id, letter_id, with_signed=True)
    if body.kind != row.kind:
        raise HTTPException(status_code=400, detail="A letter keeps its kind. Make a new letter for another kind.")
    _apply(db, client, row, body, _company(db, client))
    row.signed_pdf, row.signed_name = None, ""
    row.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_audit(db, client.id, "hr_letter_changed", "hr_letter", row.id, row.number, row.name, request)
    db.commit()
    db.refresh(row)
    return _as_dict(row, has_signed=False)


@router.delete("/api/hr-letters/{letter_id}")
def delete_letter(letter_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_hr_or_master(request, db, WRITE)
    row = _letter_or_404(db, client.id, letter_id)
    log_audit(db, client.id, "hr_letter_deleted", "hr_letter", row.id, row.number, row.name, request)
    db.delete(row)
    db.commit()
    return {"message": "Letter deleted"}


@router.get("/api/hr-letters/{letter_id}/pdf")
def letter_pdf(letter_id: int, request: Request, download: bool = False, db: Session = Depends(get_read_db)):
    """The letter as the app makes it, the authorised signatory's place empty."""
    client = require_hr_or_master(request, db, READ)
    row = _letter_or_404(db, client.id, letter_id)
    data = _pdf_of(db, client, row)
    how = "attachment" if download else "inline"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": '%s; filename="%s"' % (how, _file_name(row)),
                             "Cache-Control": "no-store"})


@router.post("/api/hr-letters/{letter_id}/signed")
async def upload_signed(letter_id: int, request: Request, file: UploadFile = File(...), db: Session = Depends(get_db)):
    """The letter once signed (digitally or on paper and scanned), as a PDF: from now on this copy is the one emailed."""
    client = require_hr_or_master(request, db, WRITE)
    row = _letter_or_404(db, client.id, letter_id)
    data = await file.read(MAX_SIGNED_BYTES + 1)
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The signed letter must be a PDF.")
    if len(data) > MAX_SIGNED_BYTES:
        raise HTTPException(status_code=413, detail="That PDF is over 10 MB.")
    row.signed_pdf = data
    row.signed_name = (file.filename or _file_name(row, signed=True))[:200]
    log_audit(db, client.id, "hr_letter_signed_copy", "hr_letter", row.id, row.number, row.signed_name, request)
    db.commit()
    return {"message": "Signed copy saved", "signed_name": row.signed_name}


@router.delete("/api/hr-letters/{letter_id}/signed")
def remove_signed(letter_id: int, request: Request, db: Session = Depends(get_db)):
    client = require_hr_or_master(request, db, WRITE)
    row = _letter_or_404(db, client.id, letter_id, with_signed=True)
    row.signed_pdf, row.signed_name = None, ""
    db.commit()
    return {"message": "Signed copy removed"}


@router.get("/api/hr-letters/{letter_id}/signed.pdf")
def signed_pdf(letter_id: int, request: Request, db: Session = Depends(get_read_db)):
    client = require_hr_or_master(request, db, READ)
    row = _letter_or_404(db, client.id, letter_id, with_signed=True)
    if not row.signed_pdf:
        raise HTTPException(status_code=404, detail="No signed copy has been uploaded")
    return Response(row.signed_pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="%s"' % _file_name(row, signed=True),
                             "Cache-Control": "no-store"})


@router.post("/api/hr-letters/{letter_id}/send")
def send_letter(letter_id: int, request: Request, body: Optional[SendIn] = None, db: Session = Depends(get_db)):
    """Emails the signed letter to the person from the company's mail. A letter is never sent unsigned: the copy
    the app makes has the signatory's place empty, so the signed copy must be uploaded first. Sent now, not queued, so
    HR is told at once whether the mail went."""
    client = require_hr_or_master(request, db, WRITE)
    row = _letter_or_404(db, client.id, letter_id, with_signed=True)
    if not row.signed_pdf:
        raise HTTPException(status_code=400, detail="Upload the signed letter first. A letter cannot be sent to the "
                                                    "employee without the signature.")
    to = ((body.email if body else "") or row.email or "").strip()
    if not to or not EMAIL_RE.match(to):
        raise HTTPException(status_code=400, detail="Write the email address to send the letter to.")
    company = _company(db, client)
    label = hr_letter.KINDS.get(row.kind, ("Letter",))[0]
    data, file_name = row.signed_pdf, _file_name(row, signed=True)

    co = company.get("name") or "the Company"
    note = ((body.message if body else "") or "").strip()[:2000]
    greeting = "Dear %s," % (hr_letter.greeting(_fields(row)) or row.name)
    text = "\n\n".join(x for x in (
        greeting,
        "Please find attached your %s from %s." % (label.lower(), co),
        note,
        "Regards,\n%s\n%s" % ("HR Department", co),
        " | ".join(x for x in (company.get("phone"), company.get("email")) if x),
    ) if x)
    esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    html = ("<div style=\"font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1e293b;line-height:1.6\">"
            + "".join("<p>%s</p>" % esc(p).replace("\n", "<br>") for p in text.split("\n\n")) + "</div>")
    subject = "%s - %s" % (row.subject or label, co)

    require_credit(db, client.id, "letter_send", 1, row.number)
    ok, why = send_email_background(to, subject, text, "%s <%s>" % (co, default_from_email()), html,
                                    base64.b64encode(data).decode("ascii"), file_name, "", client_id=client.id)
    if not ok:
        db.rollback()
        raise HTTPException(status_code=502, detail="The email was not sent: %s" % why)
    row.status = "sent"
    row.sent_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row.sent_to = to
    log_audit(db, client.id, "hr_letter_sent", "hr_letter", row.id, row.number,
              "to %s (signed copy)" % to, request)
    db.commit()
    return {"message": "Sent to %s" % to, "sent_at": row.sent_at, "signed": bool(row.signed_name)}
