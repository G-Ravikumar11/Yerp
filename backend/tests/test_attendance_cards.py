"""The cards on Attendance and the people they open: every figure is exactly the people listed under it."""
from datetime import datetime, timedelta

import pytest

from conftest import make_employee, work_every_day
from test_attendance_stats import _day
from test_custom_holidays import mark

TODAY = datetime.now().strftime("%Y-%m-%d")


def agree(tenant, site=""):
    """The stats and the board, after checking that they count the same people."""
    q = "?site=%s" % site if site else ""
    st, live = tenant.get("/api/attendance/stats" + q).json(), tenant.get("/api/attendance/live" + q).json()
    under = lambda kind: [r["id"] for r in live if r["counted"] == kind]
    assert st["total_employees"] == len(live)
    assert (st["present"], st["absent"], st["elsewhere"]) == (len(under("present")), len(under("absent")), len(under("elsewhere")))
    hours = [r["hours_so_far"] for r in live if r["counted"] == "present"]
    assert abs(st["avg_hours"] - (sum(hours) / len(hours) if hours else 0)) <= 0.11
    return st, {r["id"]: r for r in live}


def _set(emp_id, **kw):
    from app import db as database, models
    with database.SessionLocal() as s:
        e = s.get(models.DBEmployee, emp_id)
        for k, v in kw.items():
            setattr(e, k, v)
        s.commit()
        return e.client_id


def test_the_md_is_never_absent_and_leave_is_named(tenant):
    from app import db as database, models
    work_every_day(tenant)
    here, away, sick, md = (make_employee(tenant)["id"] for _ in range(4))
    _day(here, clock_in="00:00:00", clock_out="08:00:00", total_hours=8.0, status="late")
    client_id = _set(md, permission_role="md")
    with database.SessionLocal() as s:
        s.add(models.DBLeaveRequest(client_id=client_id, employee_id=sick, leave_type="sick", start_date=TODAY, end_date=TODAY, status="approved"))
        s.commit()
    st, live = agree(tenant)
    assert (st["present"], st["absent"]) == (1, 2)
    assert live[md]["counted"] == "exempt" and live[away]["counted"] == "absent"
    assert live[sick]["leave"] == "Sick leave" and live[away]["leave"] == ""


def test_a_site_counts_and_lists_the_same_people(tenant):
    work_every_day(tenant)
    tower, bridge = (tenant.post("/api/jobs", json={"name": n, "number": n[0]}).json()["id"] for n in ("Tower", "Bridge"))
    a, b, c = (make_employee(tenant)["id"] for _ in range(3))
    for e in (a, b):
        tenant.put("/api/employees/%d" % e, json={"site_ids": [tower]})
    _day(a, job_id=bridge, clock_in="08:00:00", clock_out="16:00:00", total_hours=8.0, status="completed")
    _day(c, job_id=tower, clock_in="08:00:00", clock_out="12:00:00", total_hours=4.0, status="completed")
    st, live = agree(tenant, str(tower))
    assert {i: r["counted"] for i, r in live.items()} == {a: "elsewhere", b: "absent", c: "present"}
    agree(tenant)
    agree(tenant, "none")


@pytest.mark.parametrize("why", ["holiday", "weekly_off"])
def test_nobody_is_absent_on_a_day_off(tenant, why, monkeypatch):
    work_every_day(tenant)
    e = make_employee(tenant)["id"]
    assert agree(tenant)[0]["absent"] == 1
    if why == "holiday":
        mark(tenant, TODAY)
    else:
        from app.services import attendance_today
        monkeypatch.setattr(attendance_today, "is_working_day", lambda *a, **k: False)
    st, live = agree(tenant)
    assert st["absent"] == 0 and bool(st[why]) and live[e]["counted"] == "off"


def test_the_late_and_overtime_cards_list_their_clock_ins(tenant):
    late, ot = make_employee(tenant)["id"], make_employee(tenant)["id"]
    _day(late, clock_in="11:00:00", clock_out="18:00:00", total_hours=7.0, status="completed")
    _day(ot, clock_in="08:00:00", clock_out="20:00:00", total_hours=12.0, overtime_hours=3.0, status="completed")
    a = tenant.get("/api/attendance/analytics").json()
    got = {k: tenant.get("/api/attendance/analytics/records?kind=" + k).json()["records"] for k in ("late", "overtime")}
    assert len(got["late"]) == a["late_arrivals"] == 1 and got["late"][0]["employee_id"] == late and got["late"][0]["late_minutes"] > 0
    assert len(got["overtime"]) == a["overtime_sessions"] == 1 and got["overtime"][0]["overtime_hours"] == 3.0
    assert tenant.get("/api/attendance/analytics/records?kind=all").status_code == 400
    assert tenant.get("/api/attendance/analytics/records?kind=late&site=none").json()["records"][0]["employee_id"] == late


def test_maintenance_done_is_dated_by_the_day_it_was_done(tenant):
    """The dashboard's maintenance expenditure counts a job in the month it was finished; its list must as well."""
    from app import db as database, models
    m = tenant.post("/api/assets", json={"name": "Excavator", "category": "Earthmoving"})
    assert m.status_code == 200, m.text
    asset = tenant.get("/api/assets").json()["assets"][0]["id"]
    last_month = (datetime.now() - timedelta(days=40)).strftime("%Y-%m-%d")
    with database.SessionLocal() as s:
        a = s.get(models.DBAsset, asset)
        s.add(models.DBAssetService(client_id=a.client_id, asset_id=asset, kind="Corrective", number="MNT-T1", status="Completed", reported_on=last_month,
                                    service_on=last_month, completed_on=TODAY, description="Bucket", total_cost=500))
        s.commit()
    url = "/api/plant/maintenance?status=%s&date_from=" + TODAY
    assert [r["number"] for r in tenant.get(url % "Completed").json()["maintenance"]] == ["MNT-T1"]
    assert tenant.get(url % "").json()["maintenance"] == []
