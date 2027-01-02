"""Attendance narrowed to one site: its people are those put on it and whoever clocked in there."""
from datetime import datetime

import pytest

from conftest import make_employee, work_every_day
from test_attendance_stats import _day
from test_departments_and_approvals import person
from test_approval_steps import As
from test_list_query_counts import queries

TODAY = datetime.now().strftime("%Y-%m-%d")
PATHS = ["/api/attendance", "/api/attendance/stats", "/api/attendance/live", "/api/attendance/analytics", "/api/attendance/export",
         "/api/attendance/overtime/logs"]


@pytest.fixture
def crew(tenant):
    """Two sites. On Tower: one in there, one in at Bridge, one not in. A visitor on no site clocks in at Tower, another at no site."""
    work_every_day(tenant)                                  # nobody is absent on a Sunday
    tower, bridge = (tenant.post("/api/jobs", json={"name": n, "number": n[0]}).json()["id"] for n in ("Tower", "Bridge"))
    who = {}
    for name, sites in (("here", [tower]), ("away", [tower, bridge]), ("absent", [tower]), ("visitor", []), ("office", []), ("other", [bridge])):
        who[name] = make_employee(tenant)["id"]
        if sites:
            assert tenant.put("/api/employees/%d" % who[name], json={"site_ids": sites}).status_code == 200
    for name, job, hours in (("here", tower, 8.0), ("visitor", tower, 4.0), ("away", bridge, 9.0), ("office", None, 6.0)):
        _day(who[name], job_id=job, clock_in="08:00:00", clock_out="16:00:00", total_hours=hours, status="completed")
    return {"tower": tower, "bridge": bridge, **who}


def names(rows, crew, key="employee_id"):
    back = {v: k for k, v in crew.items() if k not in ("tower", "bridge")}
    return sorted(back[r[key]] for r in rows)


def test_a_sites_cards_count_its_own_people(tenant, crew):
    st = tenant.get("/api/attendance/stats?site=%d" % crew["tower"]).json()
    assert (st["total_employees"], st["present"], st["elsewhere"], st["absent"]) == (4, 2, 1, 1)
    assert st["avg_hours"] == 6.0
    everybody = tenant.get("/api/attendance/stats").json()
    assert (everybody["total_employees"], everybody["present"], everybody["elsewhere"], everybody["absent"]) == (6, 4, 0, 2)


def test_its_board_says_who_is_in_somewhere_else(tenant, crew):
    rows = tenant.get("/api/attendance/live?site=%d" % crew["tower"]).json()
    assert names(rows, crew, "id") == ["absent", "away", "here", "visitor"]
    assert [r["site"] for r in rows if r["elsewhere"]] == ["B Bridge"]


def test_its_record_and_file_are_the_clock_ins_made_there(tenant, crew):
    assert names(tenant.get("/api/attendance?site=%d" % crew["tower"]).json(), crew) == ["here", "visitor"]
    assert names(tenant.get("/api/attendance?site=none&date=%s" % TODAY).json(), crew) == ["office"]
    assert {r["site"] for r in tenant.get("/api/attendance").json()} == {"T Tower", "B Bridge", ""}
    assert [r["Site"] for r in tenant.get("/api/attendance/export?site=%d" % crew["bridge"]).json()] == ["B Bridge"]


def test_its_thirty_days_never_pass_a_hundred_per_cent(tenant, crew):
    a = tenant.get("/api/attendance/analytics?site=%d" % crew["tower"]).json()
    assert a["total_records"] == 2 and a["avg_attendance_rate"] == 50.0


def test_at_no_site_is_those_put_on_none(tenant, crew):
    st = tenant.get("/api/attendance/stats?site=none").json()
    assert (st["total_employees"], st["present"], st["elsewhere"], st["absent"]) == (2, 1, 1, 0)


def test_overtime_is_the_sites_people(tenant, crew):
    for name in ("here", "other"):
        assert tenant.post("/api/attendance/overtime/announce", json={"employee_id": crew[name], "hours": 2, "date": TODAY}).status_code == 200
    assert names(tenant.get("/api/attendance/overtime/logs?site=%d" % crew["tower"]).json(), crew) == ["here"]


def test_the_sites_offered_and_who_may_ask(tenant, second_tenant, crew):
    assert [s["name"] for s in tenant.get("/api/attendance/sites").json()["sites"]] == ["B Bridge", "T Tower"]
    for path in PATHS:
        assert second_tenant.get("%s?site=%d" % (path, crew["tower"])).status_code == 404, path
        assert tenant.get(path + "?site=abc").status_code == 400, path
    hr, plain = person(tenant, "hr"), person(tenant, "staff")
    with As(hr) as c:
        assert c.get("/api/attendance/sites").status_code == 200
    with As(plain) as c:
        assert c.get("/api/attendance/sites").status_code == 403


def test_it_does_not_ask_once_per_clock_in(tenant, crew):
    before = {p: queries(tenant, p) for p in PATHS}
    for i in range(5):
        job = tenant.post("/api/jobs", json={"name": "More %d" % i}).json()["id"]
        _day(make_employee(tenant)["id"], job_id=job, clock_in="08:00:00", status="present")
    for p in PATHS:
        assert queries(tenant, p) <= before[p] + 1, p
