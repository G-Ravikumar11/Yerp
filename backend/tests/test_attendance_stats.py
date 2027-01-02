"""The Today cards on Attendance: who is present, absent, and the average hours so far."""
from datetime import datetime, timedelta

from conftest import make_employee, work_every_day


def _day(emp_id, **kw):
    from app import db as database, models
    with database.SessionLocal() as s:
        e = s.get(models.DBEmployee, emp_id)
        s.add(models.DBAttendance(client_id=e.client_id, employee_id=emp_id, date=datetime.now().strftime("%Y-%m-%d"), **kw))
        s.commit()


def test_a_late_person_is_present_and_hours_count_those_still_at_work(tenant):
    work_every_day(tenant)                                  # nobody is absent on a Sunday
    late, done = make_employee(tenant), make_employee(tenant)
    make_employee(tenant)                                   # stayed away
    now = datetime.now()
    came = max(now - timedelta(hours=1), now.replace(hour=0, minute=0, second=0, microsecond=0))
    _day(late["id"], clock_in=came.strftime("%H:%M:%S"), status="late", check_type="biometric")
    _day(done["id"], clock_in="00:00:00", clock_out="08:00:00", total_hours=8.0, status="completed", check_type="biometric")
    st = tenant.get("/api/attendance/stats").json()
    assert st["present"] == 2 and st["absent"] == 1 and st["total_employees"] == 3
    so_far = (now - came).total_seconds() / 3600
    assert abs(st["avg_hours"] - (8.0 + so_far) / 2) <= 0.1
