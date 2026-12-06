"""A new work order chooses the project first, then the sub contractors on it (6 Dec 2026): a contractor is on a project
named on their registration form (typed, so matched to the project's number or name) or one they already have work on."""
from test_subcontract_orders import draft


def jobs_of(tenant, cid):
    return next(c for c in tenant.get("/api/wo/contractors").json()["contractors"] if c["id"] == cid)["job_ids"]


def test_a_contractor_is_on_the_projects_they_have_work_on_and_the_one_their_form_names(tenant):
    iconica = tenant.post("/api/jobs", json={"number": "YIP-ICONICA-001", "name": "Construction of Highrise Buildings", "customer_name": "X"}).json()
    kokapet = tenant.post("/api/jobs", json={"number": "YIP-KOK-002", "name": "Kokapet Towers", "customer_name": "Y"}).json()
    order = draft(tenant, job_id=kokapet["id"])
    cid = order["contractor_id"]
    assert jobs_of(tenant, cid) == [kokapet["id"]]                       # given work there
    me = next(c for c in tenant.get("/api/wo/contractors").json()["contractors"] if c["id"] == cid)
    res = tenant.put("/api/wo/contractors/%d" % cid, json={"company_name": me["company_name"], "pan": me["pan"],
                                                          "gst_number": me["gst_number"], "registered_project": "Iconica"})
    assert res.status_code == 200, res.text
    assert sorted(jobs_of(tenant, cid)) == sorted([iconica["id"], kokapet["id"]])   # "Iconica" is YIP-ICONICA-001
    # Nobody else is listed on Iconica for it.
    others = [c for c in tenant.get("/api/wo/contractors").json()["contractors"] if c["id"] != cid]
    assert all(iconica["id"] not in c["job_ids"] for c in others)
