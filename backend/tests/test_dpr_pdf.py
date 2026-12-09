"""The daily progress report as a PDF on the letterhead: weather, labour and plant, the plan against the day's work, the hindrances,
the photographs, and who signed it off - with changes made after sign-off shown, and no money on it (it goes to the client)."""
import io
from datetime import date, timedelta

from pypdf import PdfReader

from test_project_files import upload


def pdf_text(res):
    assert res.status_code == 200, res.text
    assert res.headers["content-type"] == "application/pdf"
    return " ".join(p.extract_text() for p in PdfReader(io.BytesIO(res.content)).pages)


def photo():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 120, 40)).save(buf, "JPEG")
    return buf.getvalue()


def a_day(tenant):
    on = (date.today() - timedelta(days=1)).isoformat()
    job = tenant.post("/api/jobs", json={"name": "Lakeview Towers", "customer_name": "Lakeview Ltd", "site_address": "Gachibowli"}).json()
    act = tenant.post("/api/jobs/%d/schedule/activities" % job["id"], json={
        "name": "Raft concrete", "planned_start": (date.today() - timedelta(days=5)).isoformat(), "planned_finish": (date.today() + timedelta(days=5)).isoformat()})
    aid = act.json()["schedule"]["activities"][0]["id"]
    d = tenant.post("/api/diary", json={
        "job_id": job["id"], "diary_date": on, "weather": "Rain", "rain_hours": 2, "working_hours": 8,
        "work_done": "Raft poured in bay 2", "holdups": "Pump broke down at noon", "visitors": "Client engineer Mr Rao",
        "labour": [{"trade": "Mason", "nature_of_work": "Raft concreting", "agency": "Own", "headcount": 6, "hours": 8, "rate": 950}],
        "plant": [{"plant": "Concrete pump", "worked_hours": 4, "idle_hours": 4, "rate": 2500, "remarks": "broke down"}],
        "work_updates": [{"activity_id": aid, "percent": 35}]})
    assert d.status_code == 200, d.text
    did = d.json()["diary"]["id"]
    assert tenant.post("/api/jobs/%d/hindrances" % job["id"], json={"cause": "Plant breakdown", "description": "Pump hydraulic failure",
                                                                     "from_date": on, "responsibility": "Contractor"}).status_code == 200
    assert upload(tenant, "diary", did, data=photo(), name="bay2.jpg", caption="Bay 2 after the pour").status_code == 200
    return job, did, on


def test_the_report_carries_the_day(tenant):
    job, did, on = a_day(tenant)
    text = pdf_text(tenant.get("/api/diary/%d/report.pdf" % did))
    for words in ("DAILY PROGRESS REPORT", "Lakeview Towers", "Lakeview Ltd", "Rain", "Raft poured in bay 2", "Planned against actual",
                  "Raft concrete", "35%", "Mason", "Nature of work", "Raft concreting", "Concrete pump", "Hindrances", "H-001", "Plant breakdown", "Pump broke down at noon",
                  "Client engineer Mr Rao", "Photographs", "Bay 2 after the pour", "Not yet signed off", "DRAFT"):
        assert words in text, words
    # Money stays out: the report goes to the client.
    assert "950" not in text and "2,500" not in text and "Labour cost" not in text


def test_signed_off_and_changed_after(tenant):
    job, did, on = a_day(tenant)
    assert tenant.post("/api/diary/%d/submit" % did).status_code == 200
    text = pdf_text(tenant.get("/api/diary/%d/report.pdf" % did))
    assert "Signed off by" in text and "Not yet signed off" not in text and "DRAFT - NOT SIGNED OFF" not in text
    assert tenant.get("/api/diary/%d" % did).json()["submitted_by_name"]
    assert tenant.post("/api/diary/%d/reopen" % did, json={"reason": "Mandays were wrong"}).status_code == 200
    assert tenant.post("/api/diary/%d/submit" % did).status_code == 200
    text = pdf_text(tenant.get("/api/diary/%d/report.pdf" % did))
    assert "Changed after it was signed off" in text and "Mandays were wrong" in text


def test_a_day_with_little_on_it_still_prints(tenant):
    job = tenant.post("/api/jobs", json={"name": "Quiet site", "customer_name": "X"}).json()
    d = tenant.post("/api/diary", json={"job_id": job["id"], "diary_date": date.today().isoformat(), "work_done": "Cleaning"}).json()["diary"]["id"]
    assert "Cleaning" in pdf_text(tenant.get("/api/diary/%d/report.pdf" % d))


def test_another_sites_report_is_not_served(tenant, portal):
    from test_site_scope import staff_on, two_projects
    a, b = two_projects(tenant)
    d = tenant.post("/api/diary", json={"job_id": b["id"], "diary_date": date.today().isoformat(), "work_done": "x"}).json()["diary"]["id"]
    staff_on(tenant, portal, [a["id"]], role="site_engineer")      # holds "Download the daily reports", on site A only
    for path in ("report.pdf", "labour.pdf"):
        assert portal.get("/api/diary/%d/%s" % (d, path)).status_code in (403, 404), path


# --- The Daily Labour Report, and who may download the two --------------------------------------------------------------

def test_the_labour_report_carries_the_crews(tenant):
    job, did, on = a_day(tenant)
    text = pdf_text(tenant.get("/api/diary/%d/labour.pdf" % did))
    for words in ("DAILY LABOUR REPORT", "Lakeview Towers", "Labour on site", "Mason", "Raft concreting", "Own", "By trade",
                  "By agency", "Mandays", "Not yet signed off", "DRAFT"):
        assert words in text, words
    assert "950" not in text, "no money on it"


def test_a_day_with_no_labour_still_prints_its_labour_report(tenant):
    job = tenant.post("/api/jobs", json={"name": "Quiet site", "customer_name": "X"}).json()
    d = tenant.post("/api/diary", json={"job_id": job["id"], "diary_date": date.today().isoformat(), "work_done": "Cleaning"}).json()["diary"]["id"]
    assert "No labour was recorded" in pdf_text(tenant.get("/api/diary/%d/labour.pdf" % d))


def test_only_those_given_the_daily_reports_download_them(tenant, portal):
    from test_site_scope import staff_on
    job, did, on = a_day(tenant)
    e = staff_on(tenant, portal, [job["id"]])                            # plain staff: not given it
    for path in ("report.pdf", "labour.pdf"):
        assert portal.get("/api/diary/%d/%s" % (did, path)).status_code == 403, path
    # Given it by hand on the Access screen, on their own site: both download.
    me = tenant.get("/api/employees/%d" % e["id"]).json()
    res = tenant.put("/api/employees/%d/permissions" % e["id"], json={
        "permission_role": "staff", "permissions": sorted(set(me["permissions"]) | {"diary.reports"}), "site_ids": [job["id"]]})
    assert res.status_code == 200, res.text
    for path in ("report.pdf", "labour.pdf"):
        assert portal.get("/api/diary/%d/%s" % (did, path)).status_code == 200, path


def test_the_site_roles_hold_it_and_plain_staff_do_not():
    from app.core.permissions import ROLE_PERMISSIONS
    for role in ("md", "hod", "project_manager", "site_engineer", "ho_qs", "construction_manager", "owner"):
        assert "diary.reports" in ROLE_PERMISSIONS[role], role
    for role in ("staff", "engineer", "hr", "store_keeper", "attendance"):
        assert "diary.reports" not in ROLE_PERMISSIONS[role], role


def test_a_photo_sent_with_no_type_is_still_a_photo_in_the_report(tenant):
    """A photo saved from a phone's editor (cropped, marked up) comes with no type: it is read from its bytes, kept as a photo,
    and printed on the report like any other."""
    job, did, on = a_day(tenant)
    res = upload(tenant, "diary", did, data=photo(), name="edited.jpg", ctype="application/octet-stream", caption="Marked up after the pour")
    assert res.status_code == 200, res.text
    kept = res.json()["file"]
    assert kept["content_type"] == "image/jpeg" and kept["kind"] == "photo" and kept["is_image"]
    reply = tenant.get("/api/diary/%d/report.pdf" % did)
    assert "Marked up after the pour" in pdf_text(reply)
    assert sum(len(p.images) for p in PdfReader(io.BytesIO(reply.content)).pages) >= 1
    # The report is never kept by the browser: a photo added later prints the next time.
    assert reply.headers.get("cache-control") == "no-store"


def test_a_file_with_no_type_that_is_not_a_picture_stays_a_document(tenant):
    job, did, on = a_day(tenant)
    res = upload(tenant, "diary", did, data=b"%PDF-1.4 not a picture", name="notes.pdf", ctype="application/octet-stream")
    assert res.status_code == 200, res.text
    assert res.json()["file"]["kind"] == "document" and not res.json()["file"]["is_image"]


def test_every_photo_of_the_day_is_printed(tenant):
    """No limit: a day with a dozen photographs prints all twelve, the last one taken included."""
    job, did, on = a_day(tenant)
    for n in range(2, 13):
        assert upload(tenant, "diary", did, data=photo(), name="p%d.jpg" % n, caption="Photo number %d" % n).status_code == 200
    text = pdf_text(tenant.get("/api/diary/%d/report.pdf" % did))
    assert "Bay 2 after the pour" in text
    for n in range(2, 13):
        assert "Photo number %d" % n in text, n


def test_a_downloaded_report_is_kept_with_its_photos_after_they_are_deleted(tenant):
    """The DPR is kept as downloaded: a photo deleted from the day afterwards is still on the kept copy, while a fresh download
    shows the day as it is now. An unchanged day downloaded again is not kept twice. A kept copy goes only when deleted."""
    job, did, on = a_day(tenant)
    first = tenant.get("/api/diary/%d/report.pdf" % did)
    assert "Bay 2 after the pour" in pdf_text(first)
    again = tenant.get("/api/diary/%d/report.pdf" % did)
    assert again.content == first.content
    kept = tenant.get("/api/diary/%d/reports" % did).json()["reports"]
    assert [(r["kind"], r["photos"]) for r in kept] == [("DPR", 1)]

    photo_id = tenant.get("/api/files", params={"attached_type": "diary", "attached_id": did}).json()["files"][0]["id"]
    assert tenant.delete("/api/files/%d" % photo_id).status_code == 200
    assert "Bay 2 after the pour" not in pdf_text(tenant.get("/api/diary/%d/report.pdf" % did))

    kept = tenant.get("/api/diary/%d/reports" % did).json()["reports"]
    assert [(r["kind"], r["photos"]) for r in kept] == [("DPR", 0), ("DPR", 1)]
    old = kept[1]
    assert "Bay 2 after the pour" in pdf_text(tenant.get(old["url"]))

    assert tenant.delete("/api/diary-reports/%d" % old["id"]).status_code == 200
    assert [r["photos"] for r in tenant.get("/api/diary/%d/reports" % did).json()["reports"]] == [0]
    assert tenant.get(old["url"]).status_code == 404


def test_the_dlr_is_kept_too_and_goes_with_a_deleted_draft(tenant):
    job, did, on = a_day(tenant)
    assert tenant.get("/api/diary/%d/labour.pdf" % did).status_code == 200
    assert [r["kind"] for r in tenant.get("/api/diary/%d/reports" % did).json()["reports"]] == ["DLR"]
    assert tenant.delete("/api/diary/%d" % did).status_code == 200


def test_kept_reports_are_for_those_who_may_download_them(tenant, portal):
    from test_site_scope import staff_on, two_projects
    a, b = two_projects(tenant)
    d = tenant.post("/api/diary", json={"job_id": b["id"], "diary_date": date.today().isoformat(), "work_done": "x"}).json()["diary"]["id"]
    assert tenant.get("/api/diary/%d/report.pdf" % d).status_code == 200
    kept = tenant.get("/api/diary/%d/reports" % d).json()["reports"][0]
    staff_on(tenant, portal, [a["id"]], role="site_engineer")      # holds the right, on site A only
    assert portal.get("/api/diary/%d/reports" % d).status_code in (403, 404)
    assert portal.get(kept["url"]).status_code in (403, 404)
    assert portal.delete("/api/diary-reports/%d" % kept["id"]).status_code in (403, 404)
