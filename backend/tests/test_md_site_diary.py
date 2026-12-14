"""The MD reads the site diary on every site: the days, the labour on each site, and the daily reports (DPR and DLR)."""
from test_contracts_flow import staff_session
from test_dpr_pdf import a_day


def test_the_md_reads_every_sites_diary_and_its_reports(tenant, portal):
    job, did, _ = a_day(tenant)
    job_id = job["id"]
    md = staff_session(tenant, portal, "md")
    assert any(d["id"] == did for d in (lambda b: b.get("diaries") or b.get("rows") or b)(md.get("/api/diary").json()))
    for path in ("/api/diary/%d" % did, "/api/diary/%d/report.pdf" % did, "/api/diary/%d/labour.pdf" % did,
                 "/api/diary/%d/reports" % did, "/api/diary/%d/export.xlsx" % did, "/api/diary-labour/%d" % job_id):
        res = md.get(path)
        assert res.status_code == 200, (path, res.status_code, res.text[:200])
