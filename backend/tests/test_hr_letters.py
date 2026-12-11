"""Offer Letters: HR writes an offer, joining, internship or other letter on the company's letterhead from a name and a
few particulars, gets it as a PDF with the authorised signatory's place empty, and emails it from the company's mail -
the signed copy when one has been uploaded."""
import pytest

from app.documents import form_pdf, hr_letter
from app.routers import hr_letters as router_module
from conftest import make_employee


def offer(c, **fields):
    body = {"kind": "offer", "fields": {"salutation": "Mr.", "name": "Ravi Kumar", "email": "ravi@example.com",
                                        "address": "Plot 4, Madhapur\nHyderabad 500081", "designation": "Site Engineer",
                                        "department": "Civil", "location": "Gachibowli site", "start_date": "2027-01-04",
                                        "ctc": "600000", "probation_months": "6", "accept_by": "2026-12-20", **fields}}
    res = c.post("/api/hr-letters", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def test_every_kind_writes_its_own_words_with_the_name_and_company():
    for kind in hr_letter.KINDS:
        subject, body = hr_letter.draft(kind, {"name": "Asha Rao", "salutation": "Ms.", "designation": "Intern",
                                               "start_date": "2026-06-01", "end_date": "2026-08-31",
                                               "ctc": "480000"}, "Yalavarti Infra")
        assert subject and "Yalavarti Infra" in body, kind
        assert "Asha Rao" in body or kind in ("offer", "appointment", "internship", "confirmation", "increment",
                                              "relieving"), kind
    _, body = hr_letter.draft("offer", {"ctc": "600000", "start_date": "2027-01-04"}, "Co")
    assert "Rs. 6,00,000/- (Rupees Six Lakh Only)" in body and "4 January 2027" in body


def test_hr_makes_an_offer_letter_on_the_company_letterhead(tenant):
    got = offer(tenant)
    assert got["kind"] == "offer" and got["name"] == "Ravi Kumar" and got["status"] == "draft"
    assert "/HR/OL/" in got["number"] and got["number"].endswith("/001")
    assert got["subject"] == "Offer of Employment - Site Engineer"
    assert "Rs. 6,00,000/-" in got["body"] and got["signatory_title"] == "HR Manager"
    assert offer(tenant)["number"].endswith("/002"), "each letter has its own number"
    listed = tenant.get("/api/hr-letters").json()
    assert {x["id"] for x in listed} >= {got["id"]} and "body" not in listed[0]


@pytest.mark.skipif(not form_pdf.PDF_AVAILABLE, reason="reportlab not installed")
def test_the_pdf_is_made_with_the_signatory_place_empty(tenant):
    got = offer(tenant)
    res = tenant.get("/api/hr-letters/%d/pdf" % got["id"])
    assert res.status_code == 200 and res.content.startswith(b"%PDF-")
    assert res.headers["content-type"] == "application/pdf"
    assert "Offer_Letter_Ravi_Kumar.pdf" in res.headers["content-disposition"]
    for kind in hr_letter.KINDS:
        assert hr_letter.pdf_bytes({"kind": kind, "name": "A B", "subject": "S", "body": "One.\n\n1. Two."},
                                   {"name": "Co", "address": "Street\nTown"}).startswith(b"%PDF-")


def test_changes_by_hand_are_kept_and_a_name_is_needed(tenant):
    got = offer(tenant)
    res = tenant.put("/api/hr-letters/%d" % got["id"], json={
        "kind": "offer", "fields": {**got["fields"], "name": "Ravi K"}, "subject": "Your offer",
        "body": "Our own words.", "signatory_title": "Director"})
    assert res.status_code == 200, res.text
    assert (res.json()["subject"], res.json()["body"], res.json()["signatory_title"], res.json()["name"]) == \
        ("Your offer", "Our own words.", "Director", "Ravi K")
    assert tenant.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": " "}}).status_code == 400
    assert tenant.post("/api/hr-letters", json={"kind": "nope", "fields": {"name": "X"}}).status_code == 400
    assert tenant.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": "X", "start_date": "soon"}}) \
        .status_code == 400


@pytest.mark.skipif(not form_pdf.PDF_AVAILABLE, reason="reportlab not installed")
def test_the_letter_is_emailed_with_the_pdf_attached(tenant, monkeypatch):
    sent = []
    monkeypatch.setattr(router_module, "send_email_background",
                        lambda to, subject, text, sender, html, pdf_b64, name, logo, client_id=None:
                        (sent.append((to, subject, name, pdf_b64)) or (True, "ok")))
    got = offer(tenant)
    res = tenant.post("/api/hr-letters/%d/send" % got["id"], json={})
    assert res.status_code == 200, res.text
    assert sent[0][0] == "ravi@example.com" and sent[0][2] == "Offer_Letter_Ravi_Kumar.pdf"
    letter = tenant.get("/api/hr-letters/%d" % got["id"]).json()
    assert letter["status"] == "sent" and letter["sent_to"] == "ravi@example.com"


def test_the_signed_copy_is_the_one_emailed(tenant, monkeypatch):
    sent = []
    monkeypatch.setattr(router_module, "send_email_background",
                        lambda to, subject, text, sender, html, pdf_b64, name, logo, client_id=None:
                        (sent.append((to, name, pdf_b64)) or (True, "ok")))
    got = offer(tenant)
    bad = tenant.post("/api/hr-letters/%d/signed" % got["id"], files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 400
    signed = b"%PDF-1.4 signed by the HR Manager"
    res = tenant.post("/api/hr-letters/%d/signed" % got["id"], files={"file": ("signed.pdf", signed, "application/pdf")})
    assert res.status_code == 200, res.text
    assert tenant.get("/api/hr-letters/%d/signed.pdf" % got["id"]).content == signed
    assert tenant.post("/api/hr-letters/%d/send" % got["id"], json={"email": "other@example.com"}).status_code == 200
    import base64
    assert sent[0][0] == "other@example.com" and base64.b64decode(sent[0][2]) == signed
    assert sent[0][1].endswith("_signed.pdf")


def test_a_failed_email_says_so_and_leaves_the_letter_unsent(tenant, monkeypatch):
    monkeypatch.setattr(router_module, "send_email_background", lambda *a, **k: (False, "no mail account"))
    monkeypatch.setattr(router_module, "_pdf_of", lambda db, client, row: b"%PDF-1.4")
    got = offer(tenant)
    res = tenant.post("/api/hr-letters/%d/send" % got["id"], json={})
    assert res.status_code == 502 and "no mail account" in res.json()["detail"]
    assert tenant.get("/api/hr-letters/%d" % got["id"]).json()["status"] == "draft"


def test_staff_without_hr_rights_cannot_see_letters(tenant, portal):
    emp = make_employee(tenant, password="EmpPass123")
    tenant.put("/api/employees/%d" % emp["id"], json={"status": "active"})
    assert portal.post("/api/employee/auth/login", json={"email": emp["email"], "password": "EmpPass123"}).status_code == 200
    assert portal.get("/api/hr-letters").status_code in (401, 403)
    assert portal.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": "X"}}).status_code in (401, 403)


def test_another_company_cannot_open_the_letter(tenant, second_tenant):
    got = offer(tenant)
    assert second_tenant.get("/api/hr-letters/%d" % got["id"]).status_code == 404
    assert second_tenant.get("/api/hr-letters/%d/pdf" % got["id"]).status_code == 404


def test_kinds_list_the_particulars_each_letter_asks_for(tenant):
    got = tenant.get("/api/hr-letters/kinds").json()
    keys = {k["key"] for k in got["kinds"]}
    assert {"offer", "appointment", "internship", "experience", "relieving"} <= keys
    internship = next(k for k in got["kinds"] if k["key"] == "internship")
    assert {"start_date", "end_date", "stipend"} <= {f["key"] for f in internship["fields"]}
    assert "name" in got["company"]

