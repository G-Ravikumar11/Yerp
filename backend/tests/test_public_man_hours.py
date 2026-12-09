"""The website's live man-hours counter: our employees' hours, at a site or in the office, and the site diaries' labour, from
the first record on, never reset by an injury, still running for anyone at work today; public, cached, totals only."""
from datetime import date, datetime, timedelta

import pytest

from app import db as database, models
from app.routers import website
from app.services.man_hours import worked_hours


@pytest.fixture
def ours(account, monkeypatch):
    """This tenant is the company the website is for, with nothing remembered from another test."""
    with database.SessionLocal() as s:
        cid = s.query(models.DBClient.id).filter(models.DBClient.email == account["email"]).scalar()
    monkeypatch.setattr(website, "_company", lambda db: db.get(models.DBClient, cid))
    monkeypatch.setattr(website, "_man_hours_seen", {})
    return cid


def d(n):
    return (date.today() - timedelta(days=n)).isoformat()


def site(tenant, name="Counter site"):
    j = tenant.post("/api/jobs", json={"name": name, "customer_name": "Kokapet LLP"}).json()
    return j.get("id") or j["job"]["id"]


def diary(tenant, job, on, heads, hours=8):
    res = tenant.post("/api/diary", json={"job_id": job, "diary_date": on, "weather": "Clear", "working_hours": hours,
                                          "labour": [{"trade": "Mason", "headcount": heads, "hours": hours, "rate": 900}]})
    assert res.status_code == 200, res.text


def person(cid, first="Ravi"):
    with database.SessionLocal() as s:
        e = models.DBEmployee(client_id=cid, employee_id="E-" + first, first_name=first, last_name="Kumar", email=first + "@x.in",
                              status="active")
        s.add(e)
        s.commit()
        return e.id


def day(cid, emp, on, job=None, clock_in="09:00:00", clock_out="", hours=0.0):
    with database.SessionLocal() as s:
        s.add(models.DBAttendance(client_id=cid, employee_id=emp, date=on, job_id=job, clock_in=clock_in, clock_out=clock_out,
                                  total_hours=hours, status="completed" if clock_out else "present"))
        s.commit()


def test_employees_and_diary_labour_add_up_office_too_and_an_injury_does_not_reset_it(tenant, client, ours):
    j = site(tenant)
    diary(tenant, j, d(5), 10)                                          # the diary's labour: 10 x 8 = 80
    emp = person(ours)
    day(ours, emp, d(4), j, clock_out="17:00:00", hours=8)              # 8 at the site
    day(ours, emp, d(3), None, clock_out="17:00:00", hours=8)           # 8 in the office
    res = tenant.post("/api/safety/incidents", json={
        "job_id": j, "happened_on": d(2), "kind": "Lost time injury", "lost_days": 3, "happened_at": "10:00", "location": "A",
        "description": "Slipped", "injured_name": "Ravi", "injury": "", "treatment": "", "immediate_action": "Cordoned"})
    assert res.status_code == 200, res.text
    got = client.get("/api/public/safe-man-hours")
    assert got.status_code == 200
    assert got.json() == {"hours": 96, "per_hour": 0}
    assert "max-age" in got.headers["cache-control"] and got.headers["cache-control"].startswith("public")
    assert client.get("/api/public/site").json()["numbers"]["safe_man_hours"] == 96


def test_todays_diary_labour_runs_through_the_working_day(tenant, ours):
    """Draft or signed off, a day's labour counts; today's from the work start (09:00 unless set), for each line's hours."""
    j = site(tenant)
    now = datetime.now().replace(hour=11, minute=0, second=0, microsecond=0)
    today = now.strftime("%Y-%m-%d")
    diary(tenant, j, today, 10)                                         # 10 masons x 8 hours, entered today
    diary(tenant, site(tenant, "Other"), (now - timedelta(days=1)).strftime("%Y-%m-%d"), 5, hours=4)   # yesterday: 20
    diary(tenant, site(tenant, "Later"), (now + timedelta(days=1)).strftime("%Y-%m-%d"), 50)            # tomorrow: nothing yet
    with database.SessionLocal() as s:
        assert worked_hours(s, ours, now.replace(hour=8)) == {"hours": pytest.approx(20), "working_now": 0}   # before the start
        assert worked_hours(s, ours, now) == {"hours": pytest.approx(40), "working_now": 10}                  # 2 hours of 10 men
        assert worked_hours(s, ours, now.replace(second=36))["hours"] == pytest.approx(40.1)                 # every second counts
        assert worked_hours(s, ours, now.replace(hour=19)) == {"hours": pytest.approx(100), "working_now": 0}  # the day done


def test_ten_people_for_eight_hours_make_eighty_counting_as_it_runs(tenant, ours):
    people = [person(ours, "P%d" % n) for n in range(10)]
    now = datetime.now().replace(hour=13, minute=0, second=0, microsecond=0)
    today = now.strftime("%Y-%m-%d")
    for n, p in enumerate(people):
        day(ours, p, today, None if n % 2 else site(tenant, "S%d" % n), clock_in="09:00:00")
    with database.SessionLocal() as s:
        assert worked_hours(s, ours, now) == {"hours": pytest.approx(40), "working_now": 10}        # 4 hours each so far
        assert worked_hours(s, ours, now.replace(hour=17)) == {"hours": pytest.approx(80), "working_now": 10}
        assert worked_hours(s, ours, now.replace(hour=13, second=36))["hours"] == pytest.approx(40.1)   # every second counts


def test_a_finished_day_counts_its_hours_and_a_forgotten_clock_out_stops_at_the_cap(tenant, ours):
    a, b = person(ours, "Ravi"), person(ours, "Sita")
    now = datetime.now().replace(hour=13, minute=30, second=0, microsecond=0)
    today = now.strftime("%Y-%m-%d")
    day(ours, a, today, None, clock_in="09:00:00")                       # 4.5 so far
    day(ours, b, today, None, clock_in="08:00:00", clock_out="12:00:00", hours=4)
    day(ours, a, (now - timedelta(days=1)).strftime("%Y-%m-%d"), None, clock_in="09:00:00")   # yesterday, never clocked out: 0
    with database.SessionLocal() as s:
        assert worked_hours(s, ours, now) == {"hours": pytest.approx(8.5), "working_now": 1}
        # A forgotten clock-out stops counting at the auto clock-out (10 hours by default).
        assert worked_hours(s, ours, now.replace(hour=23)) == {"hours": pytest.approx(14), "working_now": 0}


def test_the_count_goes_on_between_counts_and_is_worked_out_once_a_minute(ours, monkeypatch, client):
    calls = []
    monkeypatch.setattr(website, "worked_hours", lambda db, cid, now: calls.append(now) or {"hours": 100.0, "working_now": 2})
    clock = [1_000_000.0]
    monkeypatch.setattr(website, "_clock", lambda: clock[0])
    assert client.get("/api/public/safe-man-hours").json() == {"hours": 100, "per_hour": 2}
    clock[0] += 36                                                      # 36 seconds, two people: 0.02 of an hour
    assert client.get("/api/public/safe-man-hours").json() == {"hours": 100.02, "per_hour": 2}
    assert len(calls) == 1
    clock[0] += 24                                                      # a minute since the count: counted again
    client.get("/api/public/safe-man-hours")
    assert len(calls) == 2


def test_it_says_nothing_about_any_person(tenant, client, ours):
    j = site(tenant)
    emp = person(ours, "Lakshmi")
    day(ours, emp, date.today().isoformat(), j, clock_in="00:00:01")
    body = client.get("/api/public/safe-man-hours").json()
    assert set(body) == {"hours", "per_hour"}
    assert "Lakshmi" not in str(body) and "E-Lakshmi" not in str(body)


def test_it_needs_no_sign_in_and_takes_no_writes(client, ours):
    assert client.get("/api/public/safe-man-hours").status_code == 200
    assert client.post("/api/public/safe-man-hours").status_code == 405
