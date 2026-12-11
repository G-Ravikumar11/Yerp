"""HR letters on the company's letterhead: offer, appointment (joining), internship, internship certificate,
confirmation, salary revision, experience and relieving.

Each kind says which particulars it asks for (KINDS) and writes its own words from them (draft). The words are only a
starting point: HR may change any of them before the letter is made. The PDF is a letter, not a form - the company's
letterhead, reference and date, the addressee, the subject, the body, and at the foot "For <company>" with the
authorised signatory's place left empty for a signature to be put on it, and the signatory's designation beneath.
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
    "location": ("location", "Place of posting", "text"),
    "reporting_to": ("reporting_to", "Reports to", "text"),
    "joining": ("start_date", "Date of joining", "date"),
    "ctc": ("ctc", "Annual CTC (Rs.)", "money"),
    "probation": ("probation_months", "Probation (months)", "number"),
    "notice": ("notice_days", "Notice period (days)", "number"),
    "accept_by": ("accept_by", "Accept by", "date"),
    "intern_from": ("start_date", "Internship starts", "date"),
    "intern_to": ("end_date", "Internship ends", "date"),
    "stipend": ("stipend", "Monthly stipend (Rs.)", "money"),
    "college": ("college", "College / institute", "text"),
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
                   ["designation", "department", "location", "intern_from", "intern_to", "stipend", "reporting_to",
                    "college"],
                   True, True, "HR Manager"),
    "internship_certificate": ("Internship Certificate", "IC",
                               ["designation", "department", "intern_from", "intern_to", "college"],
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
    """2026-12-11 -> 11 December 2026; anything else as it was typed."""
    try:
        d = datetime.strptime((value or "")[:10], "%Y-%m-%d")
    except ValueError:
        return (value or "").strip()
    return "%d %s %d" % (d.day, d.strftime("%B"), d.year)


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
        subject = "Offer of Employment - %s" % role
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
        subject = "Letter of Appointment - %s" % role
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
        role = v("designation", "Intern")
        subject = "Internship Offer - %s" % role
        college = v("college", "")
        stipend = rupees(f.get("stipend"))
        body = [
            "%sWe are pleased to offer you an internship with %s as %s%s%s, from %s to %s."
            % (("With reference to your request from %s, " % college) if college else "",
               co, role, in_dept, at, d("start_date"), d("end_date")),
            ("You will be paid a stipend of %s per month for the period of the internship." % stipend) if stipend else
            "This internship is unpaid; no stipend or other payment is due for it.",
            "During the internship you will%s follow the Company's working hours, rules, safety norms at its sites and "
            "the confidentiality of its information. The internship does not amount to an offer of employment."
            % ((" report to %s and" % reports) if reports else ""),
            "On completing the internship satisfactorily you will be given an internship certificate. Please confirm "
            "your acceptance by signing and returning a copy of this letter.",
            "We look forward to having you with us.",
        ]
    elif kind == "internship_certificate":
        role = v("designation", "Intern")
        subject = "Internship Certificate"
        college = v("college", "")
        body = [
            "This is to certify that %s%s has successfully completed an internship with %s as %s%s from %s to %s."
            % (who, (" of %s" % college) if college else "", co, role, in_dept, d("start_date"), d("end_date")),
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
    # A letter for somebody with a role shown as a line reads oddly in the subject: drop the dash and the line.
    subject = subject.replace(" - %s" % BLANK, "")
    return subject, "\n\n".join(body)


# --- the PDF --------------------------------------------------------------------------------------------------------

NAVY = "#1F3A5F"
GREY = "#555555"


def _p(text):
    return escape(text or "").replace("\n", "<br/>")


def pdf_bytes(letter, company):
    """The letter as PDF bytes. `letter`: kind, number, letter_date, name, salutation, address, subject, body,
    signatory_title, signatory_name. `company`: name, address, phone, email, gstin, pan, logo_url."""
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    from app.documents.form_pdf import _picture

    kind = letter.get("kind") or "offer"
    _label, _code, _fields, addressed, acceptance, _sig = KINDS.get(kind, KINDS["offer"])
    base = dict(fontName="Helvetica", fontSize=10.5, leading=15.5, textColor=colors.black)
    st = {
        "body": ParagraphStyle("body", alignment=TA_JUSTIFY, spaceAfter=8, **base),
        "plain": ParagraphStyle("plain", **base),
        "bold": ParagraphStyle("bold", **dict(base, fontName="Helvetica-Bold")),
        "term": ParagraphStyle("term", alignment=TA_JUSTIFY, spaceAfter=6, leftIndent=16, firstLineIndent=-16,
                               **base),
        "right": ParagraphStyle("right", alignment=TA_RIGHT, **base),
        "title": ParagraphStyle("title", alignment=TA_CENTER, spaceAfter=4,
                                **dict(base, fontName="Helvetica-Bold", fontSize=13, leading=18)),
        "co": ParagraphStyle("co", **dict(base, fontName="Helvetica-Bold", fontSize=17, leading=21,
                                          textColor=colors.HexColor(NAVY))),
        "co_line": ParagraphStyle("co_line", **dict(base, fontSize=8.6, leading=11.5,
                                                    textColor=colors.HexColor(GREY))),
    }
    width = A4[0] - 40 * mm

    # Letterhead: the logo, the company's name, its address and how to reach it.
    lines = [Paragraph(_p(company.get("name", "")).upper(), st["co"])]
    address = ", ".join(x.strip() for x in (company.get("address") or "").splitlines() if x.strip())
    if address:
        lines.append(Paragraph(_p(address), st["co_line"]))
    reach = " | ".join(x for x in (("Phone: " + company["phone"]) if company.get("phone") else "",
                                   ("Email: " + company["email"]) if company.get("email") else "") if x)
    if reach:
        lines.append(Paragraph(_p(reach), st["co_line"]))
    ids = " | ".join(x for x in (("GSTIN: " + company["gstin"]) if company.get("gstin") else "",
                                 ("PAN: " + company["pan"]) if company.get("pan") else "") if x)
    if ids:
        lines.append(Paragraph(_p(ids), st["co_line"]))
    logo = _picture(company.get("logo_url"), 30 * mm, 22 * mm)
    head = Table([[logo, lines]] if logo else [[lines]], colWidths=[34 * mm, width - 34 * mm] if logo else [width])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                              ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                              ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    story = [head, Spacer(1, 3 * mm),
             HRFlowable(width="100%", thickness=1.6, color=colors.HexColor(NAVY), spaceAfter=1.2),
             HRFlowable(width="100%", thickness=0.5, color=colors.HexColor(NAVY), spaceAfter=6 * mm)]

    ref = Table([[Paragraph("<b>Ref:</b> %s" % _p(letter.get("number", "")), st["plain"]),
                  Paragraph("<b>Date:</b> %s" % _p(long_date(letter.get("letter_date"))), st["right"])]],
                colWidths=[width / 2, width / 2])
    ref.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story += [ref, Spacer(1, 6 * mm)]

    who = person(letter) or letter.get("name", "")
    if addressed:
        story.append(Paragraph("To,", st["plain"]))
        story.append(Paragraph(_p(who), st["bold"]))
        for line in (letter.get("address") or "").splitlines():
            if line.strip():
                story.append(Paragraph(_p(line.strip()), st["plain"]))
        story += [Spacer(1, 5 * mm),
                  Paragraph("<b>Subject: <u>%s</u></b>" % _p(letter.get("subject", "")), st["plain"]),
                  Spacer(1, 5 * mm),
                  Paragraph("Dear %s," % _p(who), st["plain"]), Spacer(1, 3 * mm)]
    else:
        story += [Paragraph("<u>%s</u>" % _p((letter.get("subject") or "").upper()), st["title"]),
                  Spacer(1, 2 * mm),
                  Paragraph("<b>TO WHOM IT MAY CONCERN</b>", ParagraphStyle("c", parent=st["plain"],
                                                                         alignment=TA_CENTER)),
                  Spacer(1, 6 * mm)]

    for para in re.split(r"\n\s*\n", (letter.get("body") or "").strip()):
        para = para.strip()
        if not para:
            continue
        numbered = re.match(r"^(\d+[.)])\s+(.*)$", para, re.S)
        if numbered:
            story.append(Paragraph("%s&nbsp;&nbsp;%s" % (numbered.group(1), _p(numbered.group(2))), st["term"]))
        else:
            story.append(Paragraph(_p(para), st["body"]))

    # The signature: "For <company>", an empty space for the authorised signatory to sign, and the designation.
    sign = [Spacer(1, 4 * mm)]
    if addressed:
        sign.append(Paragraph("Yours sincerely,", st["plain"]))
    sign.append(Paragraph("For <b>%s</b>" % _p(company.get("name", "")), st["plain"]))
    sign.append(Spacer(1, 24 * mm))
    sign.append(Paragraph("<b>Authorised Signatory</b>", st["plain"]))
    if (letter.get("signatory_name") or "").strip():
        sign.append(Paragraph(_p(letter["signatory_name"].strip()), st["plain"]))
    if (letter.get("signatory_title") or "").strip():
        sign.append(Paragraph(_p(letter["signatory_title"].strip()), st["plain"]))
    story.append(KeepTogether(sign))

    if acceptance:
        slip = [Spacer(1, 8 * mm),
                HRFlowable(width="100%", thickness=0.5, color=colors.HexColor("#999999"), dash=(3, 2),
                           spaceAfter=4 * mm),
                Paragraph("<b>ACCEPTANCE</b>", st["plain"]), Spacer(1, 2 * mm),
                Paragraph("I, %s, have read and understood the terms of this letter and accept them."
                          % _p(letter.get("name") or BLANK), st["body"]),
                Spacer(1, 10 * mm)]
        marks = Table([[Paragraph("Signature: ____________________", st["plain"]),
                        Paragraph("Date: ______________", st["plain"]),
                        Paragraph("Place: ______________", st["plain"])]],
                      colWidths=[width * 0.44, width * 0.28, width * 0.28])
        marks.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
        slip.append(marks)
        story.append(KeepTogether(slip))

    foot = " | ".join(x for x in (company.get("name", ""), address) if x)
    # The PDF's own font has no letters outside Latin: anything else prints as ? rather than as black boxes.
    foot = foot.encode("cp1252", "replace").decode("cp1252")

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor(NAVY))
        canvas.setLineWidth(0.6)
        canvas.line(20 * mm, 14 * mm, A4[0] - 20 * mm, 14 * mm)
        canvas.setFont("Helvetica", 7.4)
        canvas.setFillColor(colors.HexColor(GREY))
        canvas.drawString(20 * mm, 10 * mm, foot[:150])
        canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, "Page %d" % doc.page)
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=14 * mm,
                            bottomMargin=20 * mm, title=letter.get("subject", ""), author=company.get("name", ""))
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()


def today():
    return date.today().isoformat()
