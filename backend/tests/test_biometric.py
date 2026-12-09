"""Attendance from the biometric machines: the office program sends punches with a key, each is kept once, matched to its
person by employee code or the number HR set, and the day's clock-in and clock-out are worked out from them."""
from datetime import date, datetime, timedelta

from conftest import make_employee
from test_payment_approval import person

# Yesterday: a punch later than the clock on the wall is refused, and a test may run in the morning.
TODAY = (date.today() - timedelta(days=1)).isoformat()


def at(hhmm, day=TODAY):
    return "%s %s:00" % (day, hhmm)


def key_for(tenant):
    res = tenant.post("/api/biometric/key")
    assert res.status_code == 200, res.text
    return res.json()["key"]


def send(tenant, key, punches, **kw):
    return tenant.post("/api/biometric/punches", json={"punches": punches, "agent": "test"}, headers={"X-Biometric-Key": key}, **kw)


def day_of(tenant, emp_id, day=TODAY):
    from app import db as database, models
    with database.SessionLocal() as s:
        r = s.query(models.DBAttendance).filter(models.DBAttendance.employee_id == emp_id, models.DBAttendance.date == day).first()
        return None if r is None else {"clock_in": r.clock_in or "", "clock_out": r.clock_out or "", "check_type": r.check_type,
                                       "total_hours": r.total_hours, "job_id": r.job_id, "location_label": r.location_label}


def coded(tenant, code, **kw):
    """An employee whose employee code is `code` - what a punch is matched on when HR has set no other number."""
    from app import db as database, models
    emp = make_employee(tenant, **kw)
    with database.SessionLocal() as s:
        s.get(models.DBEmployee, emp["id"]).employee_id = code
        s.commit()
    return emp


def test_punches_need_the_key_and_only_the_master_makes_one(tenant):
    assert tenant.post("/api/biometric/punches", json={"punches": []}).status_code == 401
    assert send(tenant, "ybio_1_" + "x" * 40, []).status_code == 401
    hr = person(tenant, role="hr")
    try:
        assert hr.post("/api/biometric/key").status_code == 403
    finally:
        hr.__exit__(None, None, None)
    key = key_for(tenant)
    assert tenant.get("/api/biometric/ping", headers={"X-Biometric-Key": key}).json()["ok"] is True
    newer = key_for(tenant)
    assert send(tenant, key, []).status_code == 401                 # the old key stops working
    assert send(tenant, newer, []).status_code == 200


def test_a_day_is_the_first_punch_in_and_the_last_out(tenant):
    key = key_for(tenant)
    emp = make_employee(tenant)
    assert tenant.put("/api/biometric/employees/%d" % emp["id"], json={"biometric_id": "0045"}).status_code == 200
    res = send(tenant, key, [{"employee_code": "45", "time": at("09:02"), "device": "3"}])
    assert res.status_code == 200, res.text
    assert res.json()["new"] == 1 and res.json()["unmatched"] == []
    d = day_of(tenant, emp["id"])
    assert d["clock_in"] == "09:02:00" and not d["clock_out"] and d["check_type"] == "biometric"       # inside
    send(tenant, key, [{"employee_code": "45", "time": at("13:00"), "device": "3"},
                       {"employee_code": "45", "time": at("13:00") [:-2] + "20", "device": "3"}])           # pressed twice
    d = day_of(tenant, emp["id"])
    assert d["clock_out"] == "13:00:00" and d["total_hours"] == 3.97
    send(tenant, key, [{"employee_code": "45", "time": at("13:45"), "device": "3"}])                       # back from lunch
    assert not day_of(tenant, emp["id"])["clock_out"]
    send(tenant, key, [{"employee_code": "45", "time": at("18:02"), "device": "3"}])
    d = day_of(tenant, emp["id"])
    assert d["clock_in"] == "09:02:00" and d["clock_out"] == "18:02:00" and d["total_hours"] == 9.0
    # The same punches sent again change nothing.
    again = send(tenant, key, [{"employee_code": "45", "time": at("18:02"), "device": "3"}]).json()
    assert again["new"] == 0 and again["duplicates"] == 1


def test_the_machine_s_own_in_and_out_are_believed(tenant):
    key = key_for(tenant)
    emp = coded(tenant, "E-77")
    send(tenant, key, [{"employee_code": "e-77", "time": at("08:55"), "direction": "in"},
                       {"employee_code": "E-77", "time": at("12:10"), "direction": "in"},
                       {"employee_code": "E-77", "time": at("12:40"), "direction": "in"}])
    assert not day_of(tenant, emp["id"])["clock_out"]                  # three "in"s: still inside
    send(tenant, key, [{"employee_code": "E-77", "time": at("17:30"), "direction": "out"}])
    assert day_of(tenant, emp["id"])["clock_out"] == "17:30:00"


def test_a_punch_for_nobody_waits_and_counts_once_the_number_is_set(tenant):
    key = key_for(tenant)
    emp = make_employee(tenant)
    res = send(tenant, key, [{"employee_code": "912", "time": at("09:10"), "device": "A"},
                             {"employee_code": "912", "time": at("17:40"), "device": "A"},
                             {"employee_code": "", "time": at("09:00")}, {"employee_code": "5", "time": "not a time"},
                             {"employee_code": "5", "time": (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")}]).json()
    assert res["unmatched"] == ["912"] and res["new"] == 2 and res["refused"] == 3
    assert day_of(tenant, emp["id"]) is None
    st = tenant.get("/api/biometric/status").json()
    assert st["unmatched"][0]["biometric_id"] == "912" and st["unmatched"][0]["punches"] == 2 and st["connected"] is True
    done = tenant.put("/api/biometric/employees/%d" % emp["id"], json={"biometric_id": "912"})
    assert done.status_code == 200 and done.json()["matched"] == 2
    d = day_of(tenant, emp["id"])
    assert d["clock_in"] == "09:10:00" and d["clock_out"] == "17:40:00"
    other = make_employee(tenant)
    assert tenant.put("/api/biometric/employees/%d" % other["id"], json={"biometric_id": "0912"}).status_code == 409


def test_a_machine_put_on_a_site_gives_the_day_that_site(tenant):
    key = key_for(tenant)
    emp = coded(tenant, "S9")
    job = tenant.post("/api/jobs", json={"name": "Vizag Bypass"}).json()
    send(tenant, key, [{"employee_code": "S9", "time": at("07:00", (date.today() - timedelta(days=2)).isoformat()), "device": "GATE-1"}])
    [dev] = tenant.get("/api/biometric/status").json()["devices"]
    assert dev["device_code"] == "GATE-1"
    assert tenant.put("/api/biometric/devices/%d" % dev["id"], json={"name": "Site gate", "job_id": job["id"]}).status_code == 200
    send(tenant, key, [{"employee_code": "S9", "time": at("09:00"), "device": "GATE-1"}])
    d = day_of(tenant, emp["id"])
    assert d["job_id"] == job["id"] and d["location_label"] == "Site gate"


def test_one_company_s_key_reaches_only_its_own_people(tenant, second_tenant):
    key = key_for(tenant)
    theirs = coded(second_tenant, "X1")
    res = send(tenant, key, [{"employee_code": "X1", "time": at("09:00")}]).json()
    assert res["unmatched"] == ["X1"]
    assert day_of(second_tenant, theirs["id"]) is None


# --- easier set-up ----------------------------------------------------------------------------------------------------------

def test_the_master_downloads_a_set_up_package_with_the_key_already_in_it(tenant):
    import io
    import zipfile
    hr = person(tenant, role="hr")
    try:
        assert hr.post("/api/biometric/setup-package").status_code == 403
    finally:
        hr.__exit__(None, None, None)
    res = tenant.post("/api/biometric/setup-package")
    assert res.status_code == 200 and res.headers["content-type"] == "application/zip"
    z = zipfile.ZipFile(io.BytesIO(res.content))
    names = set(z.namelist())
    assert {"biometric_sync/YerpBiometric.cs", "biometric_sync/build.bat", "biometric_sync/SETUP.bat", "biometric_sync/config.ini",
            "biometric_sync/START HERE.txt"} <= names
    assert not any(n.endswith((".py", ".ps1", ".exe")) for n in names), "nothing to download or trust beyond the source and batch files"
    config = z.read("biometric_sync/config.ini").decode()
    key = [l.split("=", 1)[1].strip() for l in config.splitlines() if l.startswith("api_key")][0]
    assert key.startswith("ybio_") and "url = https://yalavartiinfra.com" in config.splitlines()      # never the Railway address
    assert tenant.get("/api/biometric/ping", headers={"X-Biometric-Key": key}).json()["ok"] is True      # the key in it works
    assert b"\r\n" in z.read("biometric_sync/SETUP.bat")                                                   # Windows line ends
    assert key_for(tenant) != key and tenant.get("/api/biometric/ping", headers={"X-Biometric-Key": key}).status_code == 401


def test_a_machine_s_name_for_somebody_suggests_who_a_number_is(tenant):
    key = key_for(tenant)
    ravi = make_employee(tenant, first_name="Ravi", last_name="Kumar")
    sita = make_employee(tenant, first_name="Sita", last_name="Rao")
    make_employee(tenant, first_name="Anil", last_name="Kumar")
    send(tenant, key, [{"employee_code": "701", "employee_name": "RAVI KUMAR", "time": at("09:00"), "device": "A"},
                       {"employee_code": "702", "employee_name": "Rao Sita", "time": at("09:01"), "device": "A"},
                       {"employee_code": "703", "employee_name": "Kumar", "time": at("09:02"), "device": "A"},       # too little to go on
                       {"employee_code": "704", "employee_name": "Nobody Here", "time": at("09:03"), "device": "A"}])
    st = {u["biometric_id"]: u for u in tenant.get("/api/biometric/status").json()["unmatched"]}
    assert st["701"]["name"] == "RAVI KUMAR" and st["701"]["suggestion"]["id"] == ravi["id"]
    assert st["702"]["suggestion"]["id"] == sita["id"]                                                           # any order of words
    assert st["703"]["suggestion"] is None and st["704"]["suggestion"] is None
    done = tenant.put("/api/biometric/employees/%d" % ravi["id"], json={"biometric_id": "701"})          # one click on "Match"
    assert done.status_code == 200 and done.json()["matched"] == 1
    assert "701" not in {u["biometric_id"] for u in tenant.get("/api/biometric/status").json()["unmatched"]}


def test_two_people_who_could_be_the_one_get_no_suggestion():
    from app.services.biometric import suggest_person
    people = [(1, "Ravi Kumar Reddy"), (2, "Ravi Kumar Naidu"), (3, "Sita Rao")]
    assert suggest_person(people, "Ravi Kumar") is None
    assert suggest_person(people, "Ravi Kumar Naidu")["id"] == 2
    assert suggest_person(people, "sita rao")["id"] == 3
    assert suggest_person(people, "") is None and suggest_person([], "Sita Rao") is None


def test_the_office_program_s_report_is_kept_and_shown(tenant):
    """Version 4 of the office program says how each run went - an error reading the attendance database, the newest
    punch in it, punches dated ahead of the office clock - and its own clock, so the Biometric tab shows what is wrong at
    the office without anybody opening sync.log there (7 Dec 2026)."""
    key = key_for(tenant)
    office_clock = (datetime.now() + timedelta(minutes=95)).strftime("%Y-%m-%d %H:%M:%S")
    res = tenant.post("/api/biometric/punches", headers={"X-Biometric-Key": key}, json={
        "punches": [], "agent": "OFFICE-PC (not read)",
        "report": {"error": "Login failed for user 'NT AUTHORITY\\SYSTEM'.", "source": "not read", "computer_time": office_clock,
                   "newest_in_db": "2026-10-02 18:01:00", "read": 0, "ahead": 2, "version": 4,
                   "account": "OFFICE-PC$", "detail": "language us_english; AttendanceDate datetime; rows since 2026-12-05: 0"}})
    assert res.status_code == 200, res.text
    r = tenant.get("/api/biometric/status").json()["report"]
    assert "Login failed" in r["error"] and r["newest_in_db"] == "2026-10-02 18:01:00" and r["ahead"] == 2
    assert 93 <= r["clock_off_minutes"] <= 96
    assert r["account"] == "OFFICE-PC$" and "rows since" in r["detail"]
    # The next good run clears the error; a punch refused here is counted.
    future = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    tenant.post("/api/biometric/punches", headers={"X-Biometric-Key": key}, json={
        "punches": [{"employee_code": "77", "time": future}], "agent": "OFFICE-PC (DeviceLogs)",
        "report": {"error": "", "source": "DeviceLogs", "computer_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}})
    r = tenant.get("/api/biometric/status").json()["report"]
    assert r["error"] == "" and r["refused"] == 1 and abs(r["clock_off_minutes"]) <= 1
    # An older program, with no report, leaves the last one as it was.
    send(tenant, key, [])
    assert tenant.get("/api/biometric/status").json()["report"]["refused"] == 1
    assert r["today"] is None and r["software"] == ""                   # an older program says neither
    # Version 6 says how many of today's punches it read and whether eTimeTrackLite is running there.
    tenant.post("/api/biometric/punches", headers={"X-Biometric-Key": key}, json={"punches": [], "agent": "OFFICE-PC (AttendanceLogs)",
        "report": {"source": "AttendanceLogs", "today": 0, "software": "none running", "version": 7,
                   "found": "YPPL_WEB01 as Windows: etimetracklite1 newest 2020-01-31 00:00, etimetracklite newest 2026-12-08 09:12",
                   "login": "yerp_reader (read-only) - the sa password was taken out of config.ini"}})
    r = tenant.get("/api/biometric/status").json()["report"]
    assert r["today"] == 0 and r["software"] == "none running" and r["version"] == "7" and "etimetracklite newest 2026-12-08" in r["found"]
    assert r["login"].startswith("yerp_reader (read-only)")
    # Version 10 reads the machines itself when eTimeTrackLite is closed, and says what each gave.
    tenant.post("/api/biometric/punches", headers={"X-Biometric-Key": key}, json={"punches": [], "agent": "OFFICE-PC (DeviceLogs)",
        "report": {"source": "DeviceLogs", "version": 10, "machines_reached": 1, "direct": 3,
                   "machines": "Office (82) 192.168.0.201: read 1520, newest 08 Dec 17:01, 3 not yet in eTimeTrackLite"}})
    r = tenant.get("/api/biometric/status").json()["report"]
    assert r["machines"].startswith("Office (82) 192.168.0.201: read 1520") and r["machines_reached"] == 1 and r["direct"] == 3


def test_the_set_up_package_reads_two_days_back_and_has_room_for_a_proxy(tenant):
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(tenant.post("/api/biometric/setup-package").content))
    config = z.read("biometric_sync/config.ini").decode()
    assert "overlap_minutes = 2880" in config and "proxy =" in config
    setup = z.read("biometric_sync/SETUP.bat").decode()
    # A folder like "biometric_sync (1)" must not break it: no path inside an if ( ... ) block.
    assert "goto admin" in setup and "if errorlevel 1 (" not in setup


def test_the_office_program_is_told_of_a_newer_version_and_can_fetch_it_with_its_key(tenant):
    """The office program updates itself: every answer names the version this server has, and the source is given to
    the company's key only."""
    import hashlib
    key = key_for(tenant)
    answer = send(tenant, key, []).json()
    got = tenant.get("/api/biometric/program", headers={"X-Biometric-Key": key}).json()
    assert answer["program"] == got["version"] and len(got["version"]) == 16
    assert "class Updater" in got["source"] and "\r" not in got["source"]
    assert hashlib.sha256(got["source"].encode("utf-8")).hexdigest()[:16] == got["version"]
    assert tenant.get("/api/biometric/program", headers={"X-Biometric-Key": "wrong"}).status_code == 401


def test_a_0_names_nobody_and_a_punch_given_to_the_wrong_person_moves(tenant):
    """eTimeTrackLite shows 0 where no code was filled in. One person had 0 as their number in Y ERP, so somebody else's
    punch became their attendance. 0 now names nobody, the machine's own number is used instead, and the wrong day goes."""
    from app import db as database, models
    from app.models.biometric import DBBiometricPunch
    from app.services import biometric as bio
    key = key_for(tenant)
    hr, manasa = make_employee(tenant), make_employee(tenant)
    assert tenant.put("/api/biometric/employees/%d" % manasa["id"], json={"biometric_id": "100482"}).status_code == 200
    refused = tenant.put("/api/biometric/employees/%d" % hr["id"], json={"biometric_id": "000"})
    assert refused.status_code == 400 and "cannot be a number on the machine" in refused.json()["detail"]
    # What was there before: 0 set by hand, and Manasa's 09:08 counted for that person.
    with database.SessionLocal() as s:
        s.get(models.DBEmployee, hr["id"]).biometric_id = "0"
        client_id = s.get(models.DBEmployee, hr["id"]).client_id
        s.add(DBBiometricPunch(client_id=client_id, biometric_id="0", punched_at=at("09:08"), device_code="68", employee_id=hr["id"],
                               employee_name="MANASA BONGURU"))
        s.flush()
        bio.apply_day(s, client_id, hr["id"], TODAY)
        s.commit()
    assert day_of(tenant, hr["id"])["clock_in"] == "09:08:00"
    moved = tenant.post("/api/biometric/rematch").json()
    assert moved["matched"] == 1 and day_of(tenant, hr["id"]) is None
    # A punch sent as 0 with no number goes to nobody, even with 0 still set on somebody.
    res = send(tenant, key, [{"employee_code": "0", "time": at("09:30"), "device": "68"}]).json()
    assert res["unmatched"] == ["0"] and day_of(tenant, hr["id"]) is None
    # The office program now sends the machine's number beside the code: Manasa's punch is hers.
    res = send(tenant, key, [{"employee_code": "0", "device_number": "100482", "time": at("09:08"), "device": "68",
                              "employee_name": "MANASA BONGURU"}]).json()
    assert res["new"] == 1 and res["unmatched"] == []
    assert day_of(tenant, manasa["id"])["clock_in"] == "09:08:00"
    mine = [e for e in tenant.get("/api/biometric/status").json()["employees"] if e["id"] == manasa["id"]][0]
    assert mine["last_punch"]["name"] == "MANASA BONGURU" and mine["last_punch"]["device"] == "68"


def test_numbers_for_nobody_come_newest_first_with_their_count(tenant):
    """A person who punched once today must not be lost behind numbers with many old punches."""
    key = key_for(tenant)
    old = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    send(tenant, key, [{"employee_code": "700", "time": old + " %02d:00:00" % h} for h in range(8, 18)])
    send(tenant, key, [{"employee_code": "100239", "time": at("08:00"), "employee_name": "sathish"}])
    st = tenant.get("/api/biometric/status").json()
    assert [u["biometric_id"] for u in st["unmatched"]] == ["100239", "700"] and st["unmatched_total"] == 2
    assert st["unmatched"][0]["name"] == "sathish"
    assert st["unmatched"][1]["devices"] == [] and st["unmatched"][1]["last_device"] == ""


def test_a_number_for_nobody_says_which_machines_it_punched_on(tenant):
    key = key_for(tenant)
    send(tenant, key, [{"employee_code": "4400", "time": at("08:00"), "device": "82"},
                       {"employee_code": "4400", "time": at("17:00"), "device": "91"},
                       {"employee_code": "4400", "time": at("12:00"), "device": "82"}])
    u = tenant.get("/api/biometric/status").json()["unmatched"][0]
    assert u["biometric_id"] == "4400" and sorted(u["devices"]) == ["82", "91"] and u["last_device"] == "91"


def test_a_persons_punch_history_by_day_and_as_a_workbook(tenant):
    key = key_for(tenant)
    emp = coded(tenant, "E-91")
    yesterday = (date.today() - timedelta(days=2)).isoformat()          # TODAY here is itself yesterday
    send(tenant, key, [{"employee_code": "E-91", "time": at("08:55", yesterday), "device": "82", "direction": "in"},
                       {"employee_code": "E-91", "time": at("17:30", yesterday), "device": "82", "direction": "out"},
                       {"employee_code": "E-91", "time": at("09:05"), "device": "91", "direction": "in"},
                       {"employee_code": "77", "time": at("09:00"), "device": "91"}])          # somebody else's
    h = tenant.get("/api/biometric/employees/%d/punches" % emp["id"]).json()
    assert [p["at"][11:16] for p in h["punches"]] == ["08:55", "17:30", "09:05"]
    assert h["punches"][0]["machine"] == "Machine 82" and h["punches"][0]["site"] == "Head office" and h["punches"][1]["direction"] == "out"
    days = {d["date"]: d for d in h["days"]}
    assert days[yesterday]["first"] == "08:55:00" and days[yesterday]["last"] == "17:30:00" and days[yesterday]["punches"] == 2
    assert days[yesterday]["clock_out"] == "17:30:00" and days[yesterday]["hours"] > 8
    assert days[yesterday]["auto_out"] is False
    # A range: only the days asked for.
    only = tenant.get("/api/biometric/employees/%d/punches?start=%s&end=%s" % (emp["id"], TODAY, TODAY)).json()
    assert [p["at"][11:16] for p in only["punches"]] == ["09:05"]
    assert tenant.get("/api/biometric/employees/%d/punches?start=%s&end=%s" % (emp["id"], TODAY, yesterday)).status_code == 400
    assert tenant.get("/api/biometric/employees/999999/punches").status_code == 404
    book = tenant.get("/api/biometric/punches.xlsx?employee_id=%d" % emp["id"])
    assert book.status_code == 200 and book.content[:2] == b"PK"
    assert tenant.get("/api/biometric/punches.xlsx").status_code == 200          # everybody


def test_a_day_with_one_punch_closed_by_the_auto_clock_out_says_so(tenant):
    from app import db as database, models
    key = key_for(tenant)
    emp = coded(tenant, "E-92")
    send(tenant, key, [{"employee_code": "E-92", "time": at("09:19"), "device": "82"}])
    with database.SessionLocal() as s:                  # what the nightly auto clock-out leaves
        a = s.query(models.DBAttendance).filter(models.DBAttendance.employee_id == emp["id"]).one()
        a.clock_out, a.total_hours, a.status = "19:19:00", 10.0, "completed"
        a.notes = "Clocked out automatically after 10 hours: no clock-out was recorded."
        s.commit()
    d = tenant.get("/api/biometric/employees/%d/punches" % emp["id"]).json()["days"][0]
    assert d["punches"] == 1 and d["first"] == d["last"] == "09:19:00" and d["auto_out"] is True and d["clock_out"] == "19:19:00"


def test_an_earlier_machine_punch_on_a_phone_day_counts_the_hours_again(tenant):
    """In and out on the phone 11:42 - 11:44, then the machine's 09:01 arrives: 09:01 - 11:44 is 2.72 hours, not 0.03."""
    from app import db as database, models
    key = key_for(tenant)
    emp = coded(tenant, "E-93")
    with database.SessionLocal() as s:
        s.add(models.DBAttendance(client_id=s.get(models.DBEmployee, emp["id"]).client_id, employee_id=emp["id"], date=TODAY,
                                  clock_in="11:42:00", clock_out="11:44:00", total_hours=0.03, status="completed", check_type="gps"))
        s.commit()
    send(tenant, key, [{"employee_code": "E-93", "time": at("09:01"), "device": "82"}])
    d = day_of(tenant, emp["id"])
    assert d["clock_in"] == "09:01:00" and d["clock_out"] == "11:44:00" and d["total_hours"] == 2.72


def test_the_master_asks_the_office_program_to_send_again_from_a_day(tenant):
    """greytHR's "back sweep": the Master picks a day, the office program is handed it with its next answer (once) and
    sends everything from that day again; repeats are ignored here."""
    key = key_for(tenant)
    two_days_ago = (date.today() - timedelta(days=2)).isoformat()
    res = tenant.post("/api/biometric/resend", json={"from": two_days_ago})
    assert res.status_code == 200, res.text
    assert tenant.get("/api/biometric/status").json()["resend_from"] == two_days_ago
    assert send(tenant, key, []).json()["resend_from"] == two_days_ago             # handed over with the next answer
    assert "resend_from" not in send(tenant, key, []).json()                         # and only once
    assert tenant.get("/api/biometric/status").json()["resend_from"] == ""
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert tenant.post("/api/biometric/resend", json={"from": tomorrow}).status_code == 400
    assert tenant.post("/api/biometric/resend", json={"from": "2020-01-01"}).status_code == 400
    assert tenant.post("/api/biometric/resend", json={"from": "x"}).status_code == 400
