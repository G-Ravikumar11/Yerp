"""Every link Y ERP sends out opens the company's own domain, https://yalavartiinfra.com - never the Railway address the
request happened to come in on (yerp-production.up.railway.app). Each request here comes in on the Railway address, as the
reset that was reported did, and the link in what goes out must still be the domain.
"""
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest

import main
from app.core.public_url import public_origin, public_url
from app.services import daily_email, rfq_chasers
from conftest import make_employee
from _patching import patch_app
from test_daily_email import _job, _po_waiting_on, _run

DOMAIN = "https://yalavartiinfra.com"
RAILWAY = {"host": "yerp-production.up.railway.app", "x-forwarded-proto": "https"}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    main.rate_limiter._hits.clear()
    monkeypatch.delenv("APP_BASE_URL", raising=False)


@pytest.fixture
def mail(monkeypatch):
    sent = []

    def keep(to, subject, body, sender, html_body=None, *a, **k):
        sent.append({"to": to, "subject": subject, "text": body, "html": html_body or k.get("html_body") or ""})
        return True, ""
    patch_app(monkeypatch, "NOTIFY_SYNC", True)
    monkeypatch.setattr(daily_email, "SYNC", True)
    patch_app(monkeypatch, "send_email_background", keep)
    return sent


def on_the_domain(message, path):
    whole = message["text"] + message["html"]
    assert DOMAIN + path in whole, whole
    assert "railway.app" not in whole and "testserver" not in whole


def test_the_address_is_one_setting_with_the_domain_when_unset(monkeypatch):
    assert public_origin() == DOMAIN and public_url("/next/login") == DOMAIN + "/next/login"
    assert public_url("next/login") == DOMAIN + "/next/login"
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:8931/")
    assert public_url("/next/login") == "http://localhost:8931/next/login"


def test_the_masters_reset_email_opens_the_domain(client, mail):
    email = "owner-%s@example.com" % uuid.uuid4().hex[:10]
    assert client.post("/api/client/register", json={"email": email, "password": "Passw0rdTest",
                                                     "company_name": "Links Ltd"}).status_code == 200
    mail.clear()
    assert client.post("/api/client/forgot-password", json={"email": email}, headers=RAILWAY).status_code == 200
    reset = [m for m in mail if m["to"] == email and m["subject"] == "Reset your password"]
    assert reset, mail
    on_the_domain(reset[0], "/next/reset-password?token=")


def test_the_staff_reset_email_opens_the_domain(tenant, portal, mail):
    emp = make_employee(tenant, password="Given1Pass", org_email="org-%s@acme.example" % uuid.uuid4().hex[:8])
    welcome = [m for m in mail if m["to"] == emp["org_email"]]
    assert welcome, "the welcome, with its set-your-password link"
    on_the_domain(welcome[0], "/next/reset-password?token=")
    on_the_domain(welcome[0], "/next/login")
    mail.clear()
    assert portal.post("/api/employee/forgot-password", json={"email": emp["email"]}, headers=RAILWAY).status_code == 200
    reset = [m for m in mail if m["subject"] == "Reset your password"]
    assert reset, mail
    on_the_domain(reset[0], "/next/reset-password?token=")
    assert "&portal=employee" in reset[0]["text"]


def test_the_morning_approvals_email_opens_the_domain(tenant, mail):
    jid = _job(tenant)
    meena = make_employee(tenant, first_name="Meena", email="meena-%s@example.com" % uuid.uuid4().hex[:6])
    _po_waiting_on(jid, meena["id"], "PO-0778")
    _run(datetime(2026, 11, 27, 8, 0))
    hers = [m for m in mail if m["to"] == meena["email"]]
    assert hers and "Approvals pending with you" in hers[0]["text"]
    on_the_domain(hers[0], "/next/approvals")


def test_a_suppliers_quote_link_is_on_the_domain_even_for_an_enquiry_made_on_railway():
    """Enquiries made before this kept the address the buyer was on; their reminders still go out on the domain."""
    rfq = SimpleNamespace(link_base="https://yerp-production.up.railway.app")
    assert rfq_chasers.link_of(rfq, SimpleNamespace(token="abc")) == DOMAIN + "/next/quote?token=abc"


def test_the_search_engine_files_name_the_domain(client):
    robots = client.get("/robots.txt", headers=RAILWAY).text
    assert "Sitemap: %s/sitemap.xml" % DOMAIN in robots and "railway.app" not in robots
