"""The daily labour report, on the company's letterhead.

Who was on the site that day: each line of the diary's Labour on site (trade, nature of work, agency, heads, hours and the
mandays they make), named workers where the line was added from Workers & Safety, and the day added up by trade and by agency.
Money stays out, as on the daily progress report: the two go out together.
"""
from datetime import datetime

from app.documents import form_pdf
from app.documents.dpr_pdf import _n
from app.documents.letterhead import letterhead
from app.services.document_authors import raised_line


def _mandays(line, day_hours):
    """A head for the site's working day is one manday; half the day is half (services.projects.recost_diary)."""
    hours = line["hours"] or day_hours
    return (line["headcount"] or 0) * (hours / day_hours if day_hours else 1.0)


def dlr_spec(db, client, d):
    from app.services.projects import diary_dict, job_or_404
    row = diary_dict(db, d, detail=True)
    job = job_or_404(db, client.id, d.job_id)
    company = letterhead(db, client)
    on = row["diary_date"]
    signed = row["status"] == "SUBMITTED"
    day_hours = float(row["working_hours"] or 8)
    labour = row["labour"]
    heads = sum(l["headcount"] or 0 for l in labour)

    blocks = [
        {"type": "header", "company": company, "title": "DAILY LABOUR REPORT",
         "facts": [("Date", form_pdf.date_text(on)), ("Project", job.number or ""), ("Status", "Signed off" if signed else "Draft")]},
        {"type": "party", "label": "Project", "name": job.name or "", "address": job.site_address or "",
         "facts": [("Client", job.customer_name or "-"), ("Work order", row["work_order"] or "-")]},
        {"type": "pairs", "cols": 2, "rows": [
            ("Working hours", _n(day_hours)), ("Weather", row["weather"]),
            ("Heads on site", _n(heads)), ("Mandays", _n(row["total_mandays"])),
            ("Prepared by", row["prepared_by_name"] or "-"), ("Rain", "%s hours" % _n(row["rain_hours"]))]},
        {"type": "band", "text": "Labour on site"},
        {"type": "table", "columns": [("Trade", 40, "L"), ("Nature of work", 50, "L"), ("Agency", 36, "L"), ("Number", 18, "R"),
                                      ("Hours", 16, "R"), ("Mandays", 20, "R")],
         "rows": [[l["trade"] + (" - " + ", ".join(w["name"] for w in l["workers"]) if l["workers"] else ""),
                   l.get("nature_of_work") or "", l["agency"], _n(l["headcount"]), _n(l["hours"] or day_hours),
                   _n(_mandays(l, day_hours))] for l in labour],
         "foot": [["Total", "", "", _n(heads), "", _n(row["total_mandays"])]] if labour else []},
    ]

    # The day added up two ways: what kind of labour it was, and whose payroll it was on.
    for label, key in (("By trade", "trade"), ("By agency", "agency")):
        sums = {}
        for l in labour:
            name = l[key] or ("Own" if key == "agency" else "Unstated")
            got = sums.setdefault(name, [0.0, 0.0])
            got[0] += l["headcount"] or 0
            got[1] += _mandays(l, day_hours)
        if sums:
            blocks += [{"type": "band", "text": label},
                       {"type": "table", "columns": [(label[3:].capitalize(), 120, "L"), ("Number", 30, "R"), ("Mandays", 30, "R")],
                        "rows": [[name, _n(n), _n(m)] for name, (n, m) in sorted(sums.items(), key=lambda kv: -kv[1][1])]}]

    if not labour:
        blocks.append({"type": "text", "text": "No labour was recorded on site this day."})
    blocks.append({"type": "signatures", "boxes": [
        ("Prepared by", row["prepared_by_name"] or ""),
        ("Signed off by", ("%s\n%s" % (row["submitted_by_name"] or "", form_pdf.date_text(row["submitted_at"][:10]) + " " + row["submitted_at"][11:16]))
         if signed else "Not yet signed off"),
        ("For the client", job.customer_name or "")]})
    name = "DLR %s %s" % (job.number or job.name or "", on)
    return {"title": name, "author": company["name"], "watermark": "" if signed else "DRAFT - NOT SIGNED OFF", "blocks": blocks,
            "raised_by": raised_line(db, d),
            "footer": "%s  |  %s  |  Printed %s" % (name, company["name"], datetime.now().strftime("%d/%m/%Y %H:%M"))}


def dlr_pdf(db, client, d):
    """(PDF bytes, file name)."""
    spec = dlr_spec(db, client, d)
    return form_pdf.build_form_pdf(spec), "%s.pdf" % spec["title"].replace("/", "-").replace(" ", "_")
