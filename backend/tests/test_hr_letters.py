"""Offer Letters: HR writes an offer, joining, internship or other letter on the company's letterhead from a name and a
few particulars, gets it as a PDF with the authorised signatory's place empty, and emails it from the company's mail -
never unsigned: the signed copy must be uploaded before it can be sent."""
import pytest

from app.documents import form_pdf, hr_letter
from app.routers import hr_letters as router_module
from conftest import make_employee


def sign(c, letter_id, data=b"%PDF-1.4 signed"):
    res = c.post("/api/hr-letters/%d/signed" % letter_id, files={"file": ("signed.pdf", data, "application/pdf")})
    assert res.status_code == 200, res.text


def offer(c, **fields):
    body = {"kind": "offer", "fields": {"salutation": "Mr.", "name": "Ravi Kumar", "email": "ravi@example.com",
                                        "mobile": "+91 98765 43210", "designation": "Site Engineer",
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
    assert "Rs. 6,00,000/- (Rupees Six Lakh Only)" in body and "4th January 2027" in body


def test_hr_makes_an_offer_letter_on_the_company_letterhead(tenant):
    got = offer(tenant)
    assert got["kind"] == "offer" and got["name"] == "Ravi Kumar" and got["status"] == "draft"
    assert "/HR/OL/" in got["number"] and got["number"].endswith("/001")
    assert got["subject"] == "Offer Letter"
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


def test_a_letter_without_the_signature_cannot_be_sent(tenant, monkeypatch):
    sent = []
    monkeypatch.setattr(router_module, "send_email_background", lambda *a, **k: (sent.append(a) or (True, "ok")))
    got = offer(tenant)
    res = tenant.post("/api/hr-letters/%d/send" % got["id"], json={})
    assert res.status_code == 400 and "signed" in res.json()["detail"]
    assert sent == [] and tenant.get("/api/hr-letters/%d" % got["id"]).json()["status"] == "draft"
    sign(tenant, got["id"])
    assert tenant.post("/api/hr-letters/%d/send" % got["id"], json={}).status_code == 200
    # Taking the signed copy away, or changing the letter (which drops it), makes it unsendable again.
    tenant.delete("/api/hr-letters/%d/signed" % got["id"])
    assert tenant.post("/api/hr-letters/%d/send" % got["id"], json={}).status_code == 400
    sign(tenant, got["id"])
    tenant.put("/api/hr-letters/%d" % got["id"], json={"kind": "offer", "fields": got["fields"], "body": "New words."})
    assert tenant.post("/api/hr-letters/%d/send" % got["id"], json={}).status_code == 400


def test_the_signed_letter_is_emailed_to_the_employee(tenant, monkeypatch):
    sent = []
    monkeypatch.setattr(router_module, "send_email_background",
                        lambda to, subject, text, sender, html, pdf_b64, name, logo, client_id=None:
                        (sent.append((to, subject, name, pdf_b64)) or (True, "ok")))
    got = offer(tenant)
    sign(tenant, got["id"])
    res = tenant.post("/api/hr-letters/%d/send" % got["id"], json={})
    assert res.status_code == 200, res.text
    assert sent[0][0] == "ravi@example.com" and sent[0][2] == "Offer_Letter_Ravi_Kumar_signed.pdf"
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
    got = offer(tenant)
    sign(tenant, got["id"])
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
    assert [f["key"] for f in internship["fields"]] == ["start_date", "reporting_to", "location", "accept_by"]
    assert "name" in got["company"]



def test_the_internship_letter_is_the_companys_own_wording_with_the_persons_details():
    subject, body = hr_letter.draft("internship", {"name": "Kethamreddy Nihas Reddy", "start_date": "2026-07-24",
                                                   "reporting_to": "Mr. Chandra Mouli", "location": "Hyderabad",
                                                   "accept_by": "2026-07-24"}, "Yalavarti Infra Projects")
    assert subject == "Internship Offer Letter"
    assert body.split("\n\n") == [
        "Yalavarti Infra Projects is pleased to offer you an internship opportunity.",
        "Your joining date will be 24th July 2026. During this internship, you will report directly to Mr. Chandra "
        "Mouli, and this position is in Hyderabad.",
        "An Intern needs to strictly abide by the company code of conduct and non-disclosure policy during the "
        "internship. The company reserves the right to cancel the internship at any point of time if the candidate is "
        "found to violate any company policies or improper conduct. Additionally, interns do not receive benefits as "
        "part of their internship program.",
        "Please review, sign, and return via email to confirm acceptance, no later than close of business on 24th July "
        "2026.",
        "Congratulations and welcome to the team!",
    ]
    assert hr_letter.acceptance_line("internship", {"start_date": "2026-07-24"}) == \
        "I accept the above offer, and will begin on: 24th July 2026"
    internship = hr_letter.KINDS["internship"][2]
    assert "college" not in str(hr_letter.KINDS) and internship == ["intern_join", "reporting_to", "location", "accept_by"]


def test_a_mobile_number_is_kept_and_a_wrong_one_refused(tenant):
    assert offer(tenant)["fields"]["mobile"] == "+91 98765 43210"
    bad = tenant.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": "X", "mobile": "call me"}})
    assert bad.status_code == 400 and "mobile" in bad.json()["detail"]


def test_the_email_names_no_reference_number(tenant, monkeypatch):
    texts = []
    monkeypatch.setattr(router_module, "send_email_background",
                        lambda to, subject, text, *a, **k: (texts.append(text) or (True, "ok")))
    got = offer(tenant, greeting_name="Ravi")
    sign(tenant, got["id"])
    assert tenant.post("/api/hr-letters/%d/send" % got["id"], json={}).status_code == 200
    assert "Ref" not in texts[0] and got["number"] not in texts[0] and texts[0].startswith("Dear Ravi,")


def _staff(tenant, portal, **extra):
    import uuid
    email = "letters-%s@example.com" % uuid.uuid4().hex[:8]
    emp = make_employee(tenant, email=email, password="EmpPass123", status="active", **extra)
    return emp, portal.post("/api/employee/auth/login", json={"email": email, "password": "EmpPass123"})


def test_hr_reads_and_writes_offer_letters(tenant, portal):
    from app.core.permissions import PORTALS, ROLE_PERMISSIONS
    assert {"letters.view", "letters.manage"} <= ROLE_PERMISSIONS["hr"]
    assert any(p["code"] == "letters" for p in PORTALS)
    _, login = _staff(tenant, portal, permission_role="hr")
    assert login.status_code == 200, login.text
    res = portal.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": "Ravi Kumar"}})
    assert res.status_code == 200, res.text
    lid = res.json()["id"]
    assert portal.get("/api/hr-letters").status_code == 200
    assert portal.get("/api/hr-letters/%d/pdf" % lid).status_code == 200
    assert portal.post("/api/hr-letters/%d/signed" % lid,
                       files={"file": ("s.pdf", b"%PDF-1.4 signed", "application/pdf")}).status_code == 200
    assert portal.delete("/api/hr-letters/%d" % lid).status_code == 200


def test_read_only_offer_letters_open_but_do_not_change(tenant, portal):
    lid = offer(tenant)["id"]
    emp, login = _staff(tenant, portal)
    assert tenant.put("/api/employees/%d" % emp["id"], json={"extra_permissions": "letters.view"}).status_code == 200
    assert login.status_code == 200
    assert portal.get("/api/hr-letters").status_code == 200
    assert portal.get("/api/hr-letters/%d/pdf" % lid).status_code == 200
    assert portal.post("/api/hr-letters", json={"kind": "offer", "fields": {"name": "X"}}).status_code == 403
    assert portal.post("/api/hr-letters/%d/send" % lid, json={}).status_code == 403
    assert portal.delete("/api/hr-letters/%d" % lid).status_code == 403
