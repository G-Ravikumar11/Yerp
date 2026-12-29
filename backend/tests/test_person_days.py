"""One person's days over a pay month, as payroll counts them."""
import json
from datetime import date

import pytest

from app import db as database
from app import models
from app.services import lop, pay_period
from app.services.attendance_days import person_days
from conftest import make_employee

TODAY = date(2026, 12, 30)


@pytest.fixture
def db():
    s = database.SessionLocal()
    yield s
    s.close()


@pytest.fixture
def emp(tenant, db):
    """On the 26th-to-25th month, at work 09:00 with 15 minutes' grace, Monday to Friday."""
    assert tenant.put("/api/attendance/settings", json={"working_days": "1,2,3,4,5", "work_start": "09:00", "grace_minutes": 15}).status_code == 200
    row = db.query(models.DBEmployee).filter_by(id=make_employee(tenant, salary=22000, start_date="2026-01-01")["id"]).one()
    pay_period.put_setting(db, row.client_id, pay_period.KEY, json.dumps([{"from_month": "2026-12", "start_day": 26, "first_start": "2026-11-26"}]))
    db.commit()
    return db.query(models.DBEmployee).filter_by(id=row.id).one()


def clock(db, emp, day, came="09:00:00", went="18:00:00", hours=9.0, **kw):
    db.add(models.DBAttendance(client_id=emp.client_id, employee_id=emp.id, date=day, clock_in=came, clock_out=went, total_hours=hours,
                               **{"status": "completed", **kw}))
    db.commit()


def seen(db, emp, **kw):
    got = person_days(db, emp.client_id, emp, today=TODAY, **kw)
    return got, {d["date"]: d for d in got["days"]}


def test_every_day_of_the_pay_month_says_what_it_was(tenant, db, emp):
    clock(db, emp, "2026-11-26")
    clock(db, emp, "2026-11-27", came="09:40:00", hours=8.33)
    clock(db, emp, "2026-11-28", hours=4, overtime_hours=4)                       # a Saturday
    clock(db, emp, "2026-12-01", went="", hours=0, status="present")
    db.add(models.DBAttendance(client_id=emp.client_id, employee_id=emp.id, date="2026-12-02", status="absent"))
    db.add(models.DBLeaveRequest(client_id=emp.client_id, employee_id=emp.id, leave_type="sick", start_date="2026-12-03", end_date="2026-12-04", days=2, status="approved"))
    db.add(models.DBCustomHoliday(client_id=emp.client_id, date="2026-12-25", name="Christmas"))
    db.commit()
    got, day = seen(db, emp)
    assert (got["month"], got["period_start"], got["period_end"], len(got["days"])) == ("2026-12", "2026-11-26", "2026-12-25", 30)
    assert {d: day[d]["kind"] for d in ("2026-11-26", "2026-11-28", "2026-11-29", "2026-12-02", "2026-12-03", "2026-12-07", "2026-12-25")} == {
        "2026-11-26": "present", "2026-11-28": "present", "2026-11-29": "off", "2026-12-02": "absent", "2026-12-03": "leave", "2026-12-07": "absent", "2026-12-25": "holiday"}
    assert day["2026-11-27"]["late_minutes"] == 25 and day["2026-11-26"]["late_minutes"] == 0
    assert day["2026-12-01"]["no_clock_out"] and day["2026-12-03"]["label"] == "Sick leave" and day["2026-12-25"]["label"] == "Christmas"
    c = got["counts"]
    assert (c["present"], c["leave"], c["holiday"], c["late"], c["no_clock_out"], c["on_days_off"]) == (4, 2, 1, 1, 1, 1)
    assert (c["hours"], c["overtime"], c["average_hours"]) == (21.33, 4, 7.11)


def test_the_count_is_the_payslips_own(tenant, db, emp):
    for d in ("2026-11-26", "2026-11-27", "2026-12-01"):
        clock(db, emp, d)
    got, _ = seen(db, emp)
    pay = lop.pay_days(db, emp.client_id, emp, "2026-11-26", "2026-12-25", today=TODAY)
    assert (got["pay"]["paid_days"], got["pay"]["lop_days"], got["pay"]["absent"]) == (pay["paid_days"], pay["lop_days"], pay["absent"])
    assert got["pay"]["paid_days"] == 3 and got["counts"]["absent"] == pay["absent"]
    assert got["payslip"] is None
    res = tenant.post("/api/payroll/run", json={"period_start": "2026-11-26", "period_end": "2026-12-25", "pay_date": "2026-12-25",
                                                "employee_ids": [emp.id], "overrides": {str(emp.id): {"paid_days": 20}}})
    assert res.status_code == 200, res.text
    got, _ = seen(db, emp)
    assert got["payslip"]["paid_days"] == 20 and got["pay"]["paid_days"] == 3, "HR's correction is shown beside the attendance"


def test_days_to_come_and_days_not_employed_are_not_absences(tenant, db, emp):
    emp.start_date = "2026-12-28"
    db.commit()
    clock(db, emp, "2026-12-28")
    got, day = seen(db, emp, month="2027-01")
    assert [day[d]["kind"] for d in ("2026-12-26", "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31")] == ["away", "present", "absent", "ahead", "ahead"]
    assert day["2026-12-30"]["label"] == "Not in yet"


def test_somebody_who_never_clocks_in_is_not_called_absent(tenant, db, emp):
    got, day = seen(db, emp)
    assert day["2026-12-01"]["kind"] == "unrecorded" and got["counts"]["absent"] == 0 and got["pay"]["paid_days"] == got["pay"]["working_days"]


def test_the_month_is_chosen_and_the_last_twelve_offered(tenant, db, emp):
    got, _ = seen(db, emp, month="2026-11")
    assert (got["period_start"], got["period_end"]) == ("2026-11-01", "2026-11-30"), "months before the change keep their dates"
    assert len(got["months"]) == 12 and got["months"][0]["month"] == "2027-01" and got["months"][1]["period_start"] == "2026-11-26"


def test_who_may_see_it(tenant, second_tenant, emp):
    url = "/api/attendance/person/%d" % emp.id
    assert tenant.get(url).status_code == 200 and tenant.get(url, params={"month": "2026-12"}).json()["month"] == "2026-12"
    assert tenant.get(url, params={"month": "December"}).status_code == 400
    assert second_tenant.get(url).status_code == 404 and tenant.get("/api/attendance/person/999999").status_code == 404
