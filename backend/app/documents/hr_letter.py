"""HR letters on the company's letterhead: offer, appointment (joining), internship, internship certificate,
confirmation, salary revision, experience and relieving.

Each kind says which particulars it asks for (KINDS) and writes its own words from them (draft). The words are only a
starting point: HR may change any of them before the letter is made.

Every letter is set the way the company's own internship offer letter is: the logo at the top, the letter's title
centred and underlined, the date on the right, the person's name with their mobile and email under it, "Dear <name>",
the body, "Yours sincerely" with an empty place for the signature above the signatory's name, designation, the company
and its email, the acceptance line where the letter has one, and the company's details in the foot of every page. Only
what the application holds about the company is printed.
"""
import io
import re
from datetime import date, datetime
from xml.sax.saxutils import escape

from app.core.currency import amount_in_words, inr

BLANK = "__________"

# (key, label, input type). The four common to every letter (salutation, name, email, address) are not repeated here.
F = {
    "employee_code": ("employee_code", "Employee ID", "text"),
    "designation": ("designation", "Designation", "text"),
    "department": ("department", "Department", "text"),
    "location": ("location", "Location", "text"),
    "reporting_to": ("reporting_to", "Reports to", "text"),
    "joining": ("start_date", "Date of joining", "date"),
    "ctc": ("ctc", "Annual CTC (Rs.)", "money"),
    "probation": ("probation_months", "Probation (months)", "number"),
    "notice": ("notice_days", "Notice period (days)", "number"),
    "accept_by": ("accept_by", "Accept by", "date"),
    "intern_join": ("start_date", "Joining date", "date"),
    "intern_from": ("start_date", "Internship starts", "date"),
    "intern_to": ("end_date", "Internship ends", "date"),
    "stipend": ("stipend", "Monthly stipend (Rs.)", "money"),
    "effective": ("effective_date", "With effect from", "date"),
    "revised_ctc": ("ctc", "Revised annual CTC (Rs.)", "money"),
    "last_day": ("end_date", "Last working day", "date"),
    "resigned_on": ("resignation_date", "Resignation letter dated", "date"),
}

# key: (label, short code for the number, fields, addressed to the person (else "to whom it may concern"),
#       has an acceptance slip, the signatory's usual designation)
KINDS = {
    "offer": ("Offer Letter", "OL",
              ["designation", "department", "location", "joining", "ctc", "probation", "reporting_to", "accept_by"],
              True, True, "HR Manager"),
    "appointment": ("Appointment / Joining Letter", "AL",
                    ["employee_code", "designation", "department", "location", "joining", "ctc", "probation", "notice",
                     "reporting_to"],
                    True, True, "HR Manager"),
    "internship": ("Internship Offer Letter", "IL",
                   ["intern_join", "reporting_to", "location", "accept_by"],
                   True, True, "VP - Human Relations"),
    "internship_certificate": ("Internship Certificate", "IC",
                               ["designation", "department", "intern_from", "intern_to"],
                               False, False, "HR Manager"),
    "confirmation": ("Confirmation Letter", "CL",
                     ["employee_code", "designation", "department", "joining", "effective"],
                     True, False, "HR Manager"),
    "increment": ("Salary Revision Letter", "SR",
                  ["employee_code", "designation", "department", "revised_ctc", "effective"],
                  True, False, "Director"),
    "experience": ("Experience Certificate", "EC",
                   ["employee_code", "designation", "department", "joining", "last_day"],
                   False, False, "HR Manager"),
    "relieving": ("Relieving Letter", "RL",
                  ["employee_code", "designation", "department", "joining", "last_day", "resigned_on"],
                  True, False, "HR Manager"),
}

SALUTATIONS = ["", "Mr.", "Ms.", "Mrs.", "Dr."]


def kinds_for_screen():
    """What the form needs: each kind with the particulars it asks for."""
    return [{"key": k, "label": label, "addressed": addressed, "acceptance": acceptance, "signatory": sig,
             "fields": [{"key": F[f][0], "label": F[f][1], "type": F[f][2]} for f in fields]}
            for k, (label, _code, fields, addressed, acceptance, sig) in KINDS.items()]


def long_date(value):
    """2026-07-24 -> 24th July 2026; anything else as it was typed."""
    try:
        d = datetime.strptime((value or "")[:10], "%Y-%m-%d")
    except ValueError:
        return (value or "").strip()
    suffix = "th" if 10 <= d.day % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(d.day % 10, "th")
    return "%d%s %s %d" % (d.day, suffix, d.strftime("%B"), d.year)


def rupees(value):
    """6,00,000/- (Rupees Six Lakh Only), or blank when there is no figure."""
    try:
        n = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    # The rupee sign is not in the PDF's own font: "Rs." is written instead.
    figure = re.sub(r"^[^\d]+", "", inr(n))
    if figure.endswith(".00"):
        figure = figure[:-3]
    return "Rs. %s/- (%s)" % (figure, amount_in_words(n))


def person(f):
    """Mr. Ravi Kumar - how the letter names its addressee."""
    return " ".join(x for x in ((f.get("salutation") or "").strip(), (f.get("name") or "").strip()) if x)


def greeting(f):
    """The name after "Dear": the one HR gave for it (Nihas), else the full name."""
    return (f.get("greeting_name") or "").strip() or (f.get("name") or "").strip()


def acceptance_line(kind, f):
    """What the person signs under, on a letter with an acceptance slip."""
    joining = long_date(f.get("start_date")) or BLANK
    if kind == "appointment":
        return "I accept the above terms of appointment, and will begin on: %s" % joining
    return "I accept the above offer, and will begin on: %s" % joining


def draft(kind, f, company_name):
    """(subject, body) for a kind of letter from its particulars. Paragraphs are separated by a blank line; a paragraph
    starting "1. " is a numbered term. Anything not filled in is left as a line to write on."""
    if kind not in KINDS:
        raise ValueError("Unknown letter")

    def v(key, default=BLANK):
        return (str(f.get(key) or "")).strip() or default

    def d(key):
        return long_date(f.get(key)) or BLANK

    co = company_name or "the Company"
    who = person(f) or BLANK
    role, dept = v("designation"), v("department", "")
    in_dept = (" in the %s department" % dept) if dept else ""
    at = (" at %s" % v("location", "")) if v("location", "") else ""
    ctc = rupees(f.get("ctc")) or "Rs. " + BLANK
    probation = v("probation_months", "6")
    notice = v("notice_days", "30")
    reports = v("reporting_to", "")
    code = v("employee_code", "")
    code_note = (" (Employee ID: %s)" % code) if code else ""

    if kind == "offer":
        subject = "Offer Letter"
        body = [
            "With reference to your application and the discussions you had with us, we are pleased to offer you the "
            "position of %s%s of %s%s." % (role, in_dept, co, at),
            "Your annual Cost to Company (CTC) will be %s. The detailed break-up of your salary will be given with your "
            "appointment letter, and all payments will be subject to statutory deductions as applicable." % ctc,
            "You are requested to join us on or before %s.%s At the time of joining, please bring the originals and "
            "one self-attested copy of your educational certificates, relieving and experience letters from previous "
            "employers, the last three months' payslips, PAN card, Aadhaar card, bank details and two passport-size "
            "photographs." % (d("start_date"), (" You will report to %s." % reports) if reports else ""),
            "You will be on probation for %s months from the date of joining. This offer is subject to satisfactory "
            "verification of your documents, credentials and references, and to your being found medically fit."
            % probation,
            "This offer will stand withdrawn if it is not accepted by %s. Please sign and return a copy of this letter "
            "as a token of your acceptance." % d("accept_by"),
            "We look forward to welcoming you to %s." % co,
        ]
    elif kind == "appointment":
        subject = "Appointment Letter"
        body = [
            "Further to our offer and your acceptance, we are pleased to appoint you as %s%s of %s with effect from %s, "
            "on the following terms and conditions:" % (role, in_dept, co, d("start_date")),
            "1. Place of posting: You will be posted%s. You may be transferred to any office, site or project of the "
            "Company as its business requires." % (at or " as the Company decides"),
            "2. Remuneration: Your annual Cost to Company (CTC) will be %s, paid monthly and subject to statutory "
            "deductions such as Provident Fund, ESI, Professional Tax and Income Tax, as applicable." % ctc,
            "3. Probation: You will be on probation for %s months from the date of joining. On its satisfactory "
            "completion your services will be confirmed in writing. Until confirmed, you will be deemed to be on "
            "probation." % probation,
            "4. Notice period: During probation either party may end this appointment with 15 days' notice. After "
            "confirmation, either party may end it with %s days' notice in writing, or salary in lieu of the notice."
            % notice,
            "5. Reporting: You will report to %s, or to whoever the Company names from time to time."
            % (reports or "the head of your department"),
            "6. Working hours and leave: You will follow the Company's working hours, attendance, leave and holiday "
            "rules, including the safety rules at its sites, as in force from time to time.",
            "7. Confidentiality: You will not disclose any information about the Company, its clients, projects, "
            "drawings, rates or business to anyone outside the Company, during your employment or after it.",
            "8. Company property: Everything the Company gives you for your work remains its property and must be "
            "returned when you leave, or earlier if asked.",
            "9. General: You will be governed by the Company's rules, regulations and policies as amended from time to "
            "time. Any false information given by you may lead to the end of your employment without notice.",
            "Please sign a copy of this letter in acceptance of these terms. We welcome you to %s and wish you a long "
            "and rewarding career with us." % co,
        ]
    elif kind == "internship":
        # Word for word the company's own internship offer letter, with this person's details put in.
        subject = "Internship Offer Letter"
        body = [
            "%s is pleased to offer you an internship opportunity." % co,
            "Your joining date will be %s. During this internship, you will report directly to %s, and this position "
            "is in %s." % (d("start_date"), v("reporting_to"), v("location")),
            "An Intern needs to strictly abide by the company code of conduct and non-disclosure policy during the "
            "internship. The company reserves the right to cancel the internship at any point of time if the candidate "
            "is found to violate any company policies or improper conduct. Additionally, interns do not receive "
            "benefits as part of their internship program.",
            "Please review, sign, and return via email to confirm acceptance, no later than close of business on %s."
            % d("accept_by"),
            "Congratulations and welcome to the team!",
        ]
    elif kind == "internship_certificate":
        role = v("designation", "Intern")
        subject = "Internship Certificate"
        body = [
            "This is to certify that %s has successfully completed an internship with %s as %s%s from %s to %s."
            % (who, co, role, in_dept, d("start_date"), d("end_date")),
            "During this period %s was found to be sincere, hardworking and eager to learn, and the conduct shown "
            "throughout was good." % who,
            "We wish %s every success in the years ahead." % who,
        ]
    elif kind == "confirmation":
        subject = "Confirmation of Employment"
        body = [
            "We are pleased to inform you that, on the successful completion of your probation, your services as %s%s"
            "%s are confirmed with effect from %s." % (role, in_dept, code_note, d("effective_date")),
            "Your date of joining remains %s. All other terms and conditions of your appointment remain unchanged."
            % d("start_date"),
            "We appreciate your contribution and look forward to your continued association with %s." % co,
        ]
    elif kind == "increment":
        subject = "Revision of Salary"
        body = [
            "In recognition of your performance and contribution to %s, we are pleased to revise your annual Cost to "
            "Company (CTC) to %s with effect from %s." % (co, ctc, d("effective_date")),
            "You will continue as %s%s%s. All other terms and conditions of your employment remain unchanged."
            % (role, in_dept, code_note),
            "This letter is confidential, and we expect you not to discuss its contents with others. We thank you for "
            "your efforts and wish you continued success.",
        ]
    elif kind == "experience":
        subject = "Experience Certificate"
        body = [
            "This is to certify that %s%s was employed with %s as %s%s from %s to %s."
            % (who, code_note, co, role, in_dept, d("start_date"), d("end_date")),
            "During the tenure with us, %s was found to be sincere, dependable and hardworking, and the conduct shown "
            "was good throughout." % who,
            "We wish %s every success in future endeavours." % who,
        ]
    else:  # relieving
        subject = "Relieving Letter"
        resigned = long_date(f.get("resignation_date"))
        body = [
            "%sThis is to confirm that you are relieved from the services of %s with effect from the close of working "
            "hours on %s." % (("With reference to your resignation letter dated %s, " % resigned) if resigned else "",
                              co, d("end_date")),
            "You worked with us as %s%s%s from %s to %s." % (role, in_dept, code_note, d("start_date"), d("end_date")),
            "We confirm that you have handed over your charge and the Company's property, and that your full and final "
            "settlement will be made as per the Company's policy.",
            "We thank you for your contribution and wish you success in your future endeavours.",
        ]
    return subject, "\n\n".join(body)


# --- the PDF --------------------------------------------------------------------------------------------------------

BLUE = "#3B5B98"
GREY = "#5F6368"


def _p(text):
    """Text for a paragraph: escaped, line breaks kept, and 24th written with the "th" raised as on a typed letter."""
    out = escape(text or "").replace("\n", "<br/>")
    return re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1<super>\2</super>", out)


def pdf_bytes(letter, company):
    """The letter as PDF bytes. `letter`: kind, letter_date, salutation, name, greeting_name, mobile, email, start_date,
    subject, body, signatory_title, signatory_name. `company`: name, address, phone, email, website, gstin, logo_url."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer

    from app.documents.form_pdf import _picture

    kind = letter.get("kind") or "offer"
    _label, _code, _fields, addressed, acceptance, _sig = KINDS.get(kind, KINDS["offer"])
    base = dict(fontName="Helvetica", fontSize=10.5, leading=15, textColor=colors.black)
    st = {
        "body": ParagraphStyle("body", alignment=TA_JUSTIFY, spaceAfter=7, **base),
        "plain": ParagraphStyle("plain", **base),
        "term": ParagraphStyle("term", alignment=TA_JUSTIFY, spaceAfter=6, leftIndent=16, firstLineIndent=-16,
                               **base),
        "right": ParagraphStyle("right", alignment=TA_RIGHT, **base),
        "centre": ParagraphStyle("centre", alignment=TA_CENTER, **base),
        "title": ParagraphStyle("title", alignment=TA_CENTER, **dict(base, fontName="Helvetica-Bold", fontSize=11)),
        "co": ParagraphStyle("co", alignment=TA_CENTER, **dict(base, fontName="Helvetica-Bold", fontSize=17,
                                                               leading=21, textColor=colors.HexColor(BLUE))),
        "foot": ParagraphStyle("foot", alignment=TA_CENTER, **dict(base, fontSize=6.6, leading=8.4,
                                                                   textColor=colors.HexColor("#333333"))),
    }

    # The top of the page: the company's logo, centred - its name only when there is no logo on file.
    logo = _picture(company.get("logo_url"), 55 * mm, 24 * mm)
    if logo is not None:
        logo.hAlign = "CENTER"
        story = [logo]
    else:
        story = [Paragraph(_p(company.get("name", "")), st["co"])]
    story += [Spacer(1, 6 * mm),
              Paragraph("<u>%s</u>" % _p((letter.get("subject") or _label).upper()), st["title"]),
              Spacer(1, 3 * mm),
              Paragraph("Date: %s" % _p(long_date(letter.get("letter_date"))), st["right"]),
              Spacer(1, 2 * mm)]

    if addressed:
        story.append(Paragraph("To,", st["plain"]))
        story.append(Paragraph("<b>%s</b>" % _p(person(letter) or letter.get("name", "")), st["plain"]))
        if (letter.get("mobile") or "").strip():
            story.append(Paragraph("Mobile: %s" % _p(letter["mobile"].strip()), st["plain"]))
        if (letter.get("email") or "").strip():
            story.append(Paragraph("Email: %s" % _p(letter["email"].strip()), st["plain"]))
        story += [Spacer(1, 6 * mm),
                  Paragraph("Dear <b>%s</b>," % _p(greeting(letter)), st["plain"]), Spacer(1, 3 * mm)]
    else:
        story += [Spacer(1, 3 * mm), Paragraph("<b>TO WHOM IT MAY CONCERN</b>", st["centre"]), Spacer(1, 5 * mm)]

    for para in re.split(r"\n\s*\n", (letter.get("body") or "").strip()):
        para = para.strip()
        if not para:
            continue
        numbered = re.match(r"^(\d+[.)])\s+(.*)$", para, re.S)
        if numbered:
            story.append(Paragraph("%s&nbsp;&nbsp;%s" % (numbered.group(1), _p(numbered.group(2))), st["term"]))
        else:
            story.append(Paragraph(_p(para), st["body"]))

    # "Yours sincerely", the empty place for the signature, then who signs: name, designation, company, its email.
    sign = [Paragraph("Yours sincerely" if addressed else "For %s" % _p(company.get("name", "")), st["plain"]),
            Spacer(1, 18 * mm)]
    for line in ((letter.get("signatory_name") or "").strip(), (letter.get("signatory_title") or "").strip(),
                 company.get("name", "") if addressed else ""):
        if line:
            sign.append(Paragraph("<b>%s</b>" % _p(line), st["plain"]))
    if addressed and company.get("email"):
        sign.append(Paragraph('<font color="#1155CC"><u>%s</u></font>' % _p(company["email"]), st["plain"]))
    story.append(KeepTogether(sign))

    if acceptance:
        story.append(KeepTogether([
            Spacer(1, 12 * mm),
            Paragraph(_p(acceptance_line(kind, letter)), st["plain"]),
            Spacer(1, 6 * mm),
            Paragraph("______________________/_________ Signature and Date", st["plain"]),
        ]))

    # The foot of every page: a rule, the company's email, website and particulars, and a band of two colours.
    def clean(text):
        # The PDF's own font has no letters outside Latin: anything else prints as ? rather than as black boxes.
        return (text or "").encode("cp1252", "replace").decode("cp1252")

    address = ", ".join(x.strip() for x in (company.get("address") or "").splitlines() if x.strip())
    particulars = "<b>%s</b>" % _p(clean(company.get("name", "")))
    if address:
        particulars += "<br/>" + _p(clean(address))
    extra = "&nbsp;&nbsp;".join(x for x in (
        ("<b>Phone</b>: %s" % _p(company["phone"])) if company.get("phone") else "",
        ("<b>GSTIN</b>: %s" % _p(company["gstin"])) if company.get("gstin") else "") if x)
    if extra:
        particulars += "<br/>" + extra
    page_w = A4[0]

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor(BLUE))
        canvas.setLineWidth(0.6)
        canvas.line(8 * mm, 36 * mm, page_w - 8 * mm, 36 * mm)
        canvas.setFont("Helvetica", 7.2)
        canvas.setFillColor(colors.HexColor("#333333"))
        thirds = (page_w - 16 * mm) / 3.0
        for i, text in enumerate((company.get("email") or "", company.get("website") or "")):
            if text:
                canvas.drawCentredString(8 * mm + thirds * (i + 0.5), 20 * mm, clean(text)[:60])
        block = Paragraph(particulars, st["foot"])
        _w, h = block.wrap(thirds, 26 * mm)
        block.drawOn(canvas, 8 * mm + thirds * 2, 33 * mm - h)
        canvas.setFillColor(colors.HexColor(BLUE))
        canvas.rect(0, 0, page_w / 2.0, 5 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.HexColor(GREY))
        canvas.rect(page_w / 2.0, 0, page_w / 2.0, 5 * mm, stroke=0, fill=1)
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=25 * mm, rightMargin=25 * mm, topMargin=10 * mm,
                            bottomMargin=40 * mm, title=letter.get("subject", ""), author=company.get("name", ""))
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


def today():
    return date.today().isoformat()
