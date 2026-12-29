"""The pay month may start on any day the company chooses: 26 November to 25 December is December's payroll."""
import json
from datetime import date, datetime

import pytest
from fastapi import HTTPException

import main
from app import db as database
from app import models
from app.documents.payslip import month_with_dates
from app.services import attendance_job, lop, pay_period, payroll, settlement
from conftest import make_employee

TODAY = date(2026, 12, 29)


@pytest.fixture
def db():
    s = database.SessionLocal()
    yield s
    s.close()


def client_id(db, emp):
    return db.query(models.DBEmployee).filter_by(id=emp["id"]).one().client_id


def slip(tenant, emp, start, end, **extra):
    res = tenant.post("/api/payslips", json={"employee_id": emp["id"], "period_start": start, "period_end": end, "pay_date": end, **extra})
    assert res.status_code == 200, res.text
    return res.json()["id"]


def on_the_26th(db, cid, month="2026-12", first="2026-11-26"):
    pay_period.put_setting(db, cid, pay_period.KEY, json.dumps([{"from_month": month, "start_day": 26, "first_start": first}]))
    db.commit()


def span(row):
    return row["period_start"], row["period_end"]


def run(name, when):
    return main.run_due_jobs(now=when, only=name)[0]


def test_nothing_chosen_is_the_calendar_month(tenant, db):
    cid = client_id(db, make_employee(tenant))
    assert pay_period.bounds(db, cid, "2026-02") == ("2026-02-01", "2026-02-28")
    assert tenant.get("/api/payroll/period").json()["start_day"] == 1


def test_a_cycle_joins_on_and_every_later_month_follows(tenant, db):
    cid = client_id(db, make_employee(tenant))
    done = pay_period.save(db, cid, 26, "2026-12", today=TODAY)
    db.commit()
    assert span(done["first"]) == ("2026-11-26", "2026-12-25")
    assert pay_period.bounds(db, cid, "2027-01") == ("2026-12-26", "2027-01-25")
    assert pay_period.bounds(db, cid, "2027-03") == ("2027-02-26", "2027-03-25")
    assert pay_period.bounds(db, cid, "2026-11") == ("2026-11-01", "2026-11-30"), "months before the change keep their dates"


def test_days_already_on_a_payslip_are_not_counted_again(tenant, db):
    emp = make_employee(tenant)
    slip(tenant, emp, "2026-11-01", "2026-11-30")
    cid = client_id(db, emp)
    done = pay_period.plan(db, cid, 26, "2026-12", today=TODAY)
    assert span(done["first"]) == ("2026-12-01", "2026-12-25") and not done["overlaps"]
    chosen = pay_period.plan(db, cid, 26, "2026-12", "2026-11-26", today=TODAY)
    assert span(chosen["first"]) == ("2026-11-26", "2026-12-25") and chosen["overlaps"]


def test_going_back_to_the_calendar_leaves_no_day_out(tenant, db):
    cid = client_id(db, make_employee(tenant))
    pay_period.save(db, cid, 26, "2026-12", today=TODAY)
    db.commit()
    done = pay_period.save(db, cid, 1, "2027-01", today=TODAY)
    assert span(done["first"]) == ("2026-12-26", "2027-01-31")
    assert span(done["next"]) == ("2027-02-01", "2027-02-28")


@pytest.mark.parametrize("day,month,first", [(0, "2026-12", ""), (29, "2026-12", ""), ("x", "2026-12", ""), (26, "2028-01", ""),
                                             (26, "2026-12", "2026-12-05"), (26, "2026-12", "2026-11-20"), (26, "2026-12", "soon")])
def test_a_change_that_makes_no_sense_is_refused(tenant, db, day, month, first):
    cid = client_id(db, make_employee(tenant))
    with pytest.raises(HTTPException) as e:
        pay_period.plan(db, cid, day, month, first, today=TODAY)
    assert e.value.status_code == 400


def test_an_approved_month_cannot_change(tenant, db):
    emp = make_employee(tenant)
    slip(tenant, emp, "2026-11-01", "2026-11-30")
    assert tenant.post("/api/payroll/month/approve", json={"month": "2026-11"}).status_code == 200
    cid = client_id(db, emp)
    with pytest.raises(HTTPException) as e:
        pay_period.plan(db, cid, 26, "2026-11", today=TODAY)
    assert e.value.status_code == 409
    assert pay_period.choices(db, cid, TODAY)[0] == "2026-12"


def test_the_screen_can_look_at_a_change_and_save_it(tenant):
    make_employee(tenant)
    start_from = tenant.get("/api/payroll/period").json()["can_start_from"][-1]
    look = tenant.get("/api/payroll/period/preview", params={"start_day": 26, "from_month": start_from})
    assert look.status_code == 200, look.text
    assert tenant.get("/api/payroll/period").json()["upcoming"] == [], "looking saves nothing"
    res = tenant.put("/api/payroll/period", json={"start_day": 26, "from_month": start_from})
    assert res.status_code == 200, res.text
    assert res.json()["upcoming"][0]["start_day"] == 26 and look.json()["first"]["period_end"] == start_from + "-25"


def test_a_locked_month_does_not_stop_the_next_cycle(tenant, db):
    emp = make_employee(tenant)
    slip(tenant, emp, "2026-10-26", "2026-11-25")
    for action in ("approve", "pay", "lock"):
        assert tenant.post("/api/payroll/month/" + action, json={"month": "2026-11"}).status_code == 200
    body = {"period_start": "2026-11-26", "period_end": "2026-12-25", "pay_date": "2026-12-25"}
    assert tenant.post("/api/payroll/preview", json=body).status_code == 200
    assert len(tenant.post("/api/payroll/run", json=body).json()["created"]) == 1


def test_the_cycle_is_drafted_the_day_after_it_ends_and_once(tenant, db):
    emp = make_employee(tenant)
    on_the_26th(db, client_id(db, emp), "2026-11", "2026-10-26")
    run("cycle_payroll", datetime(2026, 11, 25, 6))
    assert tenant.get("/api/payslips").json() == [] or span(tenant.get("/api/payslips").json()[0])[1] != "2026-11-25"
    run("cycle_payroll", datetime(2026, 11, 26, 6))
    rows = tenant.get("/api/payslips").json()
    assert [span(r) for r in rows] == [("2026-10-26", "2026-11-25")]
    assert tenant.delete("/api/payslips/%d" % rows[0]["id"]).status_code == 200
    run("cycle_payroll", datetime(2026, 11, 27, 6))
    assert tenant.get("/api/payslips").json() == [], "one the Master deleted is not made again"
    run("monthly_payroll", datetime(2026, 12, 1, 6))
    assert tenant.get("/api/payslips").json() == [], "the calendar job leaves this company alone"


def test_somebody_blocked_by_an_earlier_payslip_is_reported(tenant, db):
    emp = make_employee(tenant)
    slip(tenant, emp, "2026-11-01", "2026-11-30")
    cid = client_id(db, emp)
    on_the_26th(db, cid)
    run("cycle_payroll", datetime(2026, 12, 26, 6))
    assert len(tenant.get("/api/payslips").json()) == 1
    assert "not drafted" in db.query(models.DBAlert).filter_by(client_id=cid, kind="payroll_failed").one().title


def test_a_draft_month_is_made_again_for_the_new_dates(tenant, db):
    a, b = make_employee(tenant), make_employee(tenant)
    slip(tenant, a, "2026-11-01", "2026-11-30", bonus=500, notes="Festival bonus")
    slip(tenant, b, "2026-10-01", "2026-10-31")
    kept = slip(tenant, b, "2026-11-01", "2026-11-30")
    on_the_26th(db, client_id(db, a), "2026-11", "2026-10-26")
    assert {m["month"]: m["off_dates"] for m in tenant.get("/api/payroll/months").json()} == {"2026-11": 2, "2026-10": 0}
    res = tenant.post("/api/payroll/month/redraft", json={"month": "2026-11"})
    assert res.status_code == 200, res.text
    assert len(res.json()["created"]) == 1 and len(res.json()["kept"]) == 1
    november = [r for r in tenant.get("/api/payslips").json() if r["month"] == "2026-11"]
    assert {r["employee_id"]: span(r) for r in november} == {
        a["id"]: ("2026-10-26", "2026-11-25"), b["id"]: ("2026-11-01", "2026-11-30")}
    assert tenant.get("/api/payslips/%d" % kept).status_code == 200, "October already covers part of it: left as it was"
    made = tenant.get("/api/payslips/%d" % next(r["id"] for r in november if r["employee_id"] == a["id"])).json()
    assert made["bonus"] == 500 and made["notes"] == "Festival bonus"


def test_an_approved_month_is_not_made_again(tenant, db):
    emp = make_employee(tenant)
    slip(tenant, emp, "2026-11-01", "2026-11-30")
    on_the_26th(db, client_id(db, emp), "2026-11", "2026-10-26")
    tenant.post("/api/payroll/month/approve", json={"month": "2026-11"})
    assert tenant.post("/api/payroll/month/redraft", json={"month": "2026-11"}).status_code == 409


def test_leave_past_the_entitlement_counts_on_both_sides_of_new_year(tenant, db):
    row = db.query(models.DBEmployee).filter_by(id=make_employee(tenant)["id"]).one()
    row.sick_leave_entitlement = 1
    for day in ("2026-12-28", "2026-12-29", "2027-01-05", "2027-01-06"):
        db.add(models.DBLeaveRequest(client_id=row.client_id, employee_id=row.id, leave_type="sick", start_date=day, end_date=day,
                                     days=1, status="approved"))
    db.flush()
    days = lop.pay_days(db, row.client_id, row, "2026-12-26", "2027-01-25", today=date(2027, 1, 25))
    assert days["excess_leave"] == 2, "one over in each year, each with its own entitlement"


def test_the_last_salary_covers_the_pay_month_not_the_calendar_month(tenant, db):
    row = db.query(models.DBEmployee).filter_by(id=make_employee(tenant)["id"]).one()
    on_the_26th(db, row.client_id)
    row = db.query(models.DBEmployee).filter_by(id=row.id).one()
    final = settlement.final_month(db, row, date(2026, 11, 27))
    assert final["paid_days"] == 2, "26 and 27 November belong to December"


def test_lates_are_counted_over_the_pay_month(tenant, db):
    assert tenant.put("/api/attendance/settings", json={"work_start_time": "09:00", "grace_minutes": 15}).status_code == 200
    row = db.query(models.DBEmployee).filter_by(id=make_employee(tenant)["id"]).one()
    on_the_26th(db, row.client_id)
    for day in ("2026-11-24", "2026-11-26", "2026-12-01"):
        db.add(models.DBAttendance(client_id=row.client_id, employee_id=row.id, date=day, clock_in="13:00:00", status="late"))
    db.commit()
    from app.services.employee_portal import attendance_settings_for
    late = attendance_job.late_arrivals(db, row.client_id, attendance_settings_for(db, row.client_id), date(2026, 12, 1))
    assert [count for _e, _m, count in late] == [2]


def test_the_payslip_prints_the_dates_when_they_are_not_the_calendar_month():
    assert month_with_dates("2026-11-01", "2026-11-30") == "Nov-26"
    assert "26-" in month_with_dates("2026-11-26", "2026-12-25") and "25-" in month_with_dates("2026-11-26", "2026-12-25")
