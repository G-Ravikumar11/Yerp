"""Telling people: email, WhatsApp and the in-app alerts."""
import base64
import json
import os
import re
import threading
import uuid

import httpx
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from sqlalchemy.orm import Session

from app import models
from app.db import SessionLocal

from app.core.config import logger
from app.core.push import push_to
from app.constants.common import GMAIL_SCOPES


def default_from_email():
    """The address mail is said to come from: the company's own, never a stranger's."""
    return (os.getenv("FROM_EMAIL", "") or "").strip() or "no-reply@localhost"


def get_gmail_credentials(access_token: str = None, refresh_token: str = None):
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        logger.error("GOOGLE_CLIENT_ID or GOOGLE_CLIENT_SECRET not configured")
        return None
    creds = Credentials(
        token=access_token,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=GMAIL_SCOPES,
    )
    try:
        if creds.expired or not creds.valid:
            creds.refresh(GoogleRequest())
    except Exception as e:
        logger.error(f"Failed to refresh Gmail credentials: {e}")
        return None
    return creds


def get_stored_refresh_token(db: Session, client_id: int = None):
    q = db.query(models.DBSettings).filter(models.DBSettings.key == "GOOGLE_REFRESH_TOKEN")
    if client_id:
        # Try client-specific token first
        setting = q.filter(models.DBSettings.client_id == client_id).first()
        if setting:
            return setting.value
    # Fallback to global token (no client_id) for backward compat
    setting = q.filter(models.DBSettings.client_id == None).first()
    return setting.value if setting else None


def prepare_email_message(to_email, subject, body_text, html_body, from_email, logo_data="", pdf_bytes=None, pdf_filename="invoice.pdf",
                          reply_to=None):
    """Build a properly structured MIME email with CID-embedded logo and PDF attachment."""
    import re as _re
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from email.mime.base import MIMEBase
    from email import encoders as _encoders
    from email.utils import formatdate

    msg = MIMEMultipart('mixed')
    msg['Subject'] = subject
    msg['From'] = from_email
    msg['To'] = to_email
    msg['Reply-To'] = reply_to or from_email
    msg['Date'] = formatdate(localtime=True)
    # A message id in the sender's own domain: mail servers mark one without it, or with a stranger's, as likely spam.
    from email.utils import make_msgid, parseaddr
    domain = (parseaddr(from_email)[1].rpartition("@")[2] or "localhost").strip()
    msg['Message-ID'] = make_msgid(domain=domain)

    alt_part = MIMEMultipart('alternative')
    alt_part.attach(MIMEText(body_text, 'plain', 'utf-8'))

    if html_body and logo_data:
        logo_cid = 'logo_' + uuid.uuid4().hex[:12]
        data_url_match = _re.match(r'^data:(image/\w+);base64,(.+)$', logo_data, _re.DOTALL)
        if data_url_match:
            img_mime = data_url_match.group(1)
            img_b64 = data_url_match.group(2)
            img_sub = img_mime.split('/')[1] if '/' in img_mime else 'png'
            if img_sub == 'jpeg':
                img_sub = 'jpg'
            img_bytes = base64.b64decode(img_b64)
            logo_part = MIMEBase('image', img_sub)
            logo_part.set_payload(img_bytes)
            _encoders.encode_base64(logo_part)
            logo_part.add_header('Content-ID', f'<{logo_cid}>')
            logo_part.add_header('Content-Disposition', 'inline', filename='logo.' + img_sub)
            msg.attach(logo_part)
            html_body = html_body.replace(logo_data, f'cid:{logo_cid}')
        elif logo_data.startswith('http'):
            pass
        else:
            pass

    # A mail app shows the last part it can: an empty HTML part would leave a plain-text email looking blank.
    if html_body:
        alt_part.attach(MIMEText(html_body, 'html', 'utf-8'))
    msg.attach(alt_part)

    if pdf_bytes:
        pdf_part = MIMEBase('application', 'pdf')
        pdf_part.set_payload(pdf_bytes)
        _encoders.encode_base64(pdf_part)
        pdf_part.add_header('Content-Disposition', 'attachment', filename=pdf_filename)
        msg.attach(pdf_part)

    return msg.as_string()


def smtp_ready():
    return bool(os.getenv("SMTP_HOST", "").strip())


def email_sender():
    """Which way mail goes: "smtp" (the server's mail account - Zoho Mail, say - for everything), "gmail" (the Gmail account
    connected in Settings, only), or "auto" (the default: Gmail when one is connected, else SMTP, and SMTP again should
    Gmail fail)."""
    chosen = (os.getenv("EMAIL_SENDER", "auto") or "auto").strip().lower()
    return chosen if chosen in ("smtp", "gmail", "auto") else "auto"


def smtp_from_header(from_email):
    """The From a mail account will send: its own address. Zoho and most others refuse a message "from" any other
    address ("553 sender not allowed"), so the name stays - the company's - and the address is the account's own
    (SMTP_FROM, else SMTP_USER). Replies still go to whoever the message was written for (Reply-To)."""
    from email.utils import formataddr, parseaddr
    name, _ = parseaddr(from_email or "")
    account = (os.getenv("SMTP_FROM", "") or os.getenv("SMTP_USER", "")).strip()
    _, own = parseaddr(account)
    own_name, _ = parseaddr(account)
    return formataddr((name or own_name or "", own or account)) if (own or account) else from_email


def smtp_reason(exc):
    """What went wrong with the mail account, in words a person can act on - never the password or the server's reply."""
    import smtplib
    import socket
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return ("the mail server refused the sign-in: check SMTP_USER is the full mailbox address and SMTP_PASSWORD is an "
                "app password made in Zoho (Accounts > Security > App passwords), with no spaces")
    if isinstance(exc, smtplib.SMTPSenderRefused) or (isinstance(exc, smtplib.SMTPDataError) and exc.smtp_code == 553):
        return "the mail server would not send from that address: the address in SMTP_FROM must be the same mailbox as SMTP_USER"
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return "the mail server refused the address it was sent to"
    if isinstance(exc, (socket.gaierror, ConnectionRefusedError, TimeoutError, socket.timeout, OSError)) and             not isinstance(exc, smtplib.SMTPException):
        return ("the mail server could not be reached: check SMTP_HOST (smtppro.zoho.in for a paid Zoho account on your own "
                "domain, smtppro.zoho.com on zoho.com) and SMTP_PORT (465), then redeploy")
    return "the mail server did not accept the message"


def _send_via_smtp(to_email: str, raw_msg: str):
    """Server-wide mail account (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD) - Zoho Mail: smtp.zoho.in, 465 (SSL) or 587
    (STARTTLS), the mailbox's address and an app-specific password."""
    import smtplib
    import ssl
    host, port = os.getenv("SMTP_HOST", ""), int(os.getenv("SMTP_PORT", "587"))
    user, password = os.getenv("SMTP_USER", ""), os.getenv("SMTP_PASSWORD", "")
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=20)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            server.starttls(context=ssl.create_default_context())
        with server:
            if user:
                server.login(user, password)
            from email.utils import parseaddr
            envelope = parseaddr(os.getenv("SMTP_FROM", ""))[1] or user
            server.sendmail(envelope, [to_email], raw_msg.encode("utf-8"))
        logger.info(f"Email sent via SMTP to {to_email}")
        return True, "Email sent via SMTP"
    except Exception as e:
        logger.error(f"SMTP failed: {type(e).__name__}")
        return False, f"SMTP error: {type(e).__name__} - {smtp_reason(e)}"


def send_email_background(to_email: str, subject: str, body: str, from_email: str, html_body: str = None, pdf_b64: str = None, pdf_filename: str = "invoice.pdf", logo_data: str = "", client_id: int = None):
    pdf_bytes = None
    if pdf_b64:
        try:
            pdf_bytes = base64.b64decode(pdf_b64)
        except Exception as e:
            logger.error(f"Failed to decode PDF: {e}")

    raw_msg = prepare_email_message(to_email, subject, body, html_body or "", from_email, logo_data or "", pdf_bytes, pdf_filename)

    def by_smtp():
        # Sent from the mail account's own address, under the same name; replies go where the message says.
        from email.utils import parseaddr
        reply = from_email if parseaddr(from_email or "")[1] else None
        return _send_via_smtp(to_email, prepare_email_message(
            to_email, subject, body, html_body or "", smtp_from_header(from_email), logo_data or "", pdf_bytes, pdf_filename,
            reply_to=reply))

    sender = email_sender()
    if sender == "smtp":
        if smtp_ready():
            return by_smtp()
        logger.error(f"Email to {to_email} not sent: EMAIL_SENDER is smtp but SMTP_HOST is not set")
        return False, "SMTP is chosen for email but SMTP_HOST is not set"

    with SessionLocal() as db:
        refresh_token = get_stored_refresh_token(db, client_id=client_id)

    if not refresh_token:
        # No Gmail connected in the app: the server's own mail account, if one is configured.
        if sender == "auto" and smtp_ready():
            return by_smtp()
        logger.error(f"Email to {to_email} not sent: no Gmail connected and SMTP_HOST is not set")
        return False, "Gmail refresh token not configured"

    try:
        creds = get_gmail_credentials(access_token=None, refresh_token=refresh_token)
        if creds is None:
            # Google no longer accepts the connection (revoked, the account's password changed, or the Google app still
            # in Testing, where a connection lasts 7 days). The server's own mail account carries it instead, if set.
            if sender == "auto" and smtp_ready():
                logger.warning("Gmail connection has expired - sending to %s by SMTP instead", to_email)
                return by_smtp()
            return False, "Gmail connection has expired - connect Gmail again in Settings"
        service = build('gmail', 'v1', credentials=creds)
        encoded_message = base64.urlsafe_b64encode(raw_msg.encode('utf-8')).decode()
        send_result = service.users().messages().send(userId="me", body={'raw': encoded_message}).execute()
        logger.info(f"Email sent via Gmail API to {to_email} (ID: {send_result['id']})")
        return True, "Email sent via Gmail API"
    except Exception as e:
        logger.error(f"Gmail API failed: {e}")
        if sender == "auto" and smtp_ready():
            return by_smtp()
        return False, f"Gmail API error: {str(e)}"


def notify_employee(db, client_id, employee_id, title, message, link=""):
    """Best-effort in-app notice. A missing notification must never be the
    reason an approval fails to record."""
    if not employee_id:
        return
    try:
        db.add(models.DBNotification(
            client_id=client_id, employee_id=employee_id,
            title=title, message=message, type="info", link=link,
        ))
        push_to(db, client_id, title, message, link, employee_id=employee_id)
    except Exception:
        logger.exception("Could not queue notification for employee %s", employee_id)


def tell_approvers(db, client_id, title, message, rights=(), people=(), exclude=(), link="/next/approvals", owner=True):
    """Put paper that now waits for a decision in front of those who can make it: their bell and, in the phone app, a push.
    `rights` names the rights that decide it (everyone whose access includes one is told), `people` adds employees by id,
    `exclude` leaves out whoever raised it, and the Master is told as well unless `owner` is False. Best-effort, like
    notify_employee: never the reason the thing being raised fails. Does not commit; the caller does."""
    try:
        skip = {e for e in exclude if e}
        told = []
        for right in rights:
            told += [e.id for e in holders_of(db, client_id, right, exclude=skip) if e.id not in told]
        told += [p for p in people if p and p not in skip and p not in told]
        for employee_id in told:
            notify_employee(db, client_id, employee_id, title[:200], (message or title)[:500], link=link)
        if owner:
            push_to(db, client_id, title[:200], (message or title)[:500], link, owner=True)
    except Exception:
        logger.exception("Could not tell the approvers: %s", title)


# NOTIFICATIONS
#
# A bill waiting on a signature, a receipt from a client, a contractor bill to pay:
# each used to sit until somebody happened to open the right screen. They are
# announced now - on the bell in the app for everybody in the office, and by
# email or WhatsApp to whoever the company has named for each kind - and every
# morning the dashboard's list goes out as one digest.
NOTIFY_KINDS = {
    "ra_bill_submitted": "An RA bill is waiting to be certified",
    "ra_bill_certified": "An RA bill has been certified",
    "sub_bill_submitted": "A contractor's bill is waiting to be certified",
    "sub_bill_certified": "A contractor's bill has been certified",
    "subcontract_submitted": "A subcontract order is waiting for approval",
    "variation_submitted": "A variation is waiting for approval",
    "contractor_registered": "A sub contractor's registration is waiting for approval",
    "retention_submitted": "A contractor's retention is waiting to be certified",
    "variation_approved": "A variation has been agreed",
    "budget_submitted": "A project's budget is waiting for your approval",
    "budget_decided": "A project's budget was approved by the MD, or sent back",
    "money_in": "Money received",
    "money_out": "Money paid out",
    "qc_failed": "A quality check failed or an NCR was raised",
    "safety_incident": "A safety incident or near miss was reported",
    "retention_released": "Retention was released - to claim, or to pay a contractor",
    "portal_invoice": "A supplier sent an invoice through the partner portal",
    "portal_details": "A supplier or contractor gave their MSME or bank details through the partner portal",
    "chat_mention": "Somebody was named in a project chat",
    "store_reorder": "A store's stock of an item is down to its reorder level",
    "store_overdue": "Tools or returnable material issued from a store are overdue, or a tool is due for service",
    "daily_digest": "The morning list of what needs looking at",
    "security_lock": "An account was locked after too many wrong passwords",
    "increment_due": "It is a year since somebody's last salary increment",
    "plant_weekly": "The week's alerts for a machine: service, papers, hire return, no logbook",
    "plant_breakdown": "A machine has broken down - emergency",
    "plant_unbilled": "A hired machine has a month with no rental invoice",
    "plant_rental_bill": "A rental bill differs from its agreement, repeats another bill, or is approved and still unpaid",
    "payroll_ready": "A month's payroll was drafted and is ready to review",
    "payroll_failed": "A month's automatic payroll could not run",
    "payroll_check": "Something to put right before a month's payroll is approved (missing PAN, bank, UAN or ESI details, pay that looks wrong)",
    "attendance_late_penalty": "Somebody reached the late-arrival limit for the month",
    "job_lock_weekly": "The week's Site Lock summary: who was refused a clock-in, and who again and again",
    "probation_ending": "Somebody's probation is about to end",
    "contract_ending": "Somebody's contract is about to end",
    "documents_expiring": "An employee's document is about to expire, or has expired",
    "celebration": "A birthday or a special day is being celebrated today",
}
# Out of the box: the bell for everything, email for the money, the digest and a locked account.
# Emailed unless the company turns them off: the Master's own alerts, which go to the Master's address when the company
# has named nobody for alerts. Everything else is emailed only where the company ticks it in Settings.
NOTIFY_DEFAULT_EMAIL = {"daily_digest", "security_lock"}
TO_THE_MASTER = {"daily_digest", "security_lock"}


def notify_settings(db, client_id):
    rows = {s.key: s.value for s in db.query(models.DBSettings).filter(
        models.DBSettings.client_id == client_id,
        models.DBSettings.key.in_(["notify_emails", "notify_whatsapp", "notify_channels",
                                   "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN"])).all()}
    try:
        channels = json.loads(rows.get("notify_channels") or "{}")
    except ValueError:
        channels = {}
    for k in NOTIFY_KINDS:
        channels.setdefault(k, ["email"] if k in NOTIFY_DEFAULT_EMAIL else [])
    split = lambda v: [x.strip() for x in re.split(r"[,;\s]+", v or "") if x.strip()]
    return {"emails": split(rows.get("notify_emails")),
            "whatsapp": [re.sub(r"\D", "", x) for x in split(rows.get("notify_whatsapp"))],
            "channels": channels,
            "whatsapp_ready": bool(rows.get("WHATSAPP_PHONE_NUMBER_ID") and rows.get("WHATSAPP_ACCESS_TOKEN")),
            "wa_phone_id": rows.get("WHATSAPP_PHONE_NUMBER_ID") or "",
            "wa_token": rows.get("WHATSAPP_ACCESS_TOKEN") or ""}


def _send_whatsapp_for(phone_id, token, number, text):
    """One WhatsApp message through the company's own Business number."""
    try:
        r = httpx.post("https://graph.facebook.com/v17.0/%s/messages" % phone_id,
                       headers={"Authorization": "Bearer %s" % token, "Content-Type": "application/json"},
                       json={"messaging_product": "whatsapp", "to": number, "type": "text",
                             "text": {"body": text[:4000]}}, timeout=15)
        r.raise_for_status()
        return True
    except Exception as exc:
        logger.error("WhatsApp to %s failed: %s", number, exc)
        return False


def _deliver(client_id, from_email, emails, numbers, wa_phone_id, wa_token, subject, text, html_body=None):
    """Runs off the request: the person who certified a bill is not kept
    waiting on a mail server."""
    for to in emails:
        try:
            send_email_background(to, subject, text, from_email, html_body=html_body, client_id=client_id)
        except Exception as exc:
            logger.error("Notification email to %s failed: %s", to, exc)
    for n in numbers:
        _send_whatsapp_for(wa_phone_id, wa_token, n, "%s\n\n%s" % (subject, text))


NOTIFY_SYNC = False          # tests set this to deliver inline instead of on a thread


def notify(db, client_id, kind, title, body="", view="", ref_type="", ref_id=None, severity="info", html_body=None):
    """Announce something. Never allowed to break what raised it. `html_body`: the email's formatted copy, if it has one."""
    try:
        n = models.DBAlert(client_id=client_id, kind=kind, title=title[:200], body=(body or "")[:2000],
                                  view=view or "", ref_type=ref_type or "", ref_id=ref_id, severity=severity)
        cfg = notify_settings(db, client_id)
        wanted = cfg["channels"].get(kind, [])
        emails = cfg["emails"] if "email" in wanted else []
        if "email" in wanted and not emails and kind in TO_THE_MASTER:
            master = db.query(models.DBClient.email).filter(models.DBClient.id == client_id).scalar()
            emails = [master] if master else []
        numbers = cfg["whatsapp"] if ("whatsapp" in wanted and cfg["whatsapp_ready"]) else []
        n.sent_to = ", ".join(emails + ["+" + x for x in numbers])
        db.add(n)
        db.commit()
        if kind != "daily_digest":
            push_to(db, client_id, title, body, "/next/" + (view or ""), owner=True)
        # Paper waiting for a decision is also put in front of the people who
        # can make it, in their own notices - the bell alone told everybody,
        # which is the same as telling nobody.
        right = APPROVER_ALERTS.get(kind)
        if right:
            for emp in holders_of(db, client_id, right):
                notify_employee(db, client_id, emp.id, title[:200], (body or title)[:500],
                                link="/next/approvals")
            db.commit()
        if emails or numbers:
            client = db.query(models.DBClient).filter(models.DBClient.id == client_id).first()
            args = (client_id, (client.email if client else "") or "", emails, numbers,
                    cfg["wa_phone_id"], cfg["wa_token"],
                    "%s - %s" % ((client.company_name if client else "") or "Y ERP", title), body or title, html_body)
            if NOTIFY_SYNC:
                _deliver(*args)
            else:
                threading.Thread(target=_deliver, args=args, daemon=True).start()
        return n
    except Exception as exc:
        logger.error("Notification %s failed: %s", kind, exc)
        db.rollback()
        return None


# Tenant notices that mean "somebody has to decide this", and who decides.
# (None now: each of these climbs a route, and is told to the one whose turn it is - see approval_steps.tell.)
APPROVER_ALERTS = {}


# Names this module only needs once it is running. They come from modules that in turn need this one,
# so they are imported last, after everything above has been defined.
from app.services.approvals import holders_of
