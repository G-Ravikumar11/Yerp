"""Attendance from the biometric machines.

A small program in the office reads the attendance system's database and sends each new punch here (see
tools/biometric_sync). Every punch is kept; a day's attendance is worked out again from all of that person's punches
each time one arrives:
    the first punch of the day is the clock-in
    the last is the clock-out - when the machine says it was an "out", or, where the machine does not say, when the
    day has an even number of punches (in, out, in, out). An odd number means the person is inside.
A day somebody also clocked in on the phone keeps the earlier clock-in and the later clock-out of the two.
"""
import hashlib
import hmac
import io
import json
import re
import secrets
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import HTTPException

from app import models
from app.core.tenant_settings import put_setting, tenant_setting
from app.models.biometric import DBBiometricDevice, DBBiometricPunch

KEY_SETTING, LAST_SYNC, LAST_AGENT = "biometric_key_hash", "biometric_last_sync", "biometric_agent"
LAST_REPORT = "biometric_report"    # how the office program's last run went, as it said (JSON)
RESEND_FROM = "biometric_resend_from"   # a day the Master asked the office program to send everything again from
RESEND_MAX_DAYS = 62


def ask_resend(db, client_id, day):
    """The Master's "send again from": the office program is handed it with its next answer, reads everything from that
    day and sends it all again (a repeat is ignored here, so only what was missing is added) - what greytHR's "back
    sweep" does. Returns the day, checked."""
    try:
        d = datetime.strptime(str(day or "")[:10], "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Give the day as YYYY-MM-DD.")
    today = datetime.now()
    if d.date() > today.date():
        raise HTTPException(400, "That day has not come yet.")
    if (today - d).days > RESEND_MAX_DAYS:
        raise HTTPException(400, "Ask for at most %d days back." % RESEND_MAX_DAYS)
    put_setting(db, client_id, RESEND_FROM, d.strftime("%Y-%m-%d"))
    return d.strftime("%Y-%m-%d")


def hand_out_resend(db, client_id):
    """The pending "send again from" day, cleared as it is handed to the office program ("" when none)."""
    day = tenant_setting(db, client_id, RESEND_FROM, "") or ""
    if day:
        put_setting(db, client_id, RESEND_FROM, "")
    return day
MAX_BATCH = 2000
SAME_PUNCH_SECONDS = 60             # a finger pressed twice: one punch


def _hash(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def new_key(db, client_id):
    """A new secret for the office program; the old one stops working. Returned once - only its hash is kept."""
    key = "ybio_%d_%s" % (client_id, secrets.token_urlsafe(32))
    put_setting(db, client_id, KEY_SETTING, _hash(key))
    return key


def client_for_key(db, key):
    """The company a key belongs to, or 401."""
    m = re.match(r"^ybio_(\d+)_[A-Za-z0-9_\-]{20,}$", (key or "").strip())
    if not m:
        raise HTTPException(401, "The biometric key is missing or not of the right form.")
    client = db.query(models.DBClient).filter(models.DBClient.id == int(m.group(1)), models.DBClient.is_active.is_(True)).first()
    kept = tenant_setting(db, client.id, KEY_SETTING, "") if client else ""
    if not kept or not hmac.compare_digest(kept, _hash(key.strip())):
        raise HTTPException(401, "That biometric key is not in use. Make a new one under People > Attendance > Biometric.")
    return client


def norm_id(value):
    """A person's number as it is compared: no spaces, no leading noughts, capitals. "0045", "45" and " 45 " are one."""
    s = re.sub(r"\s", "", str(value or "")).upper()
    return s.lstrip("0") or ("0" if s else "")


def usable(number):
    """A number that can name one person. "0" (and "000") is what an attendance system puts where nobody filled a code
    in: many people can have it, so it names nobody - matching it gave one person's punches to another."""
    return bool(number) and number != "0"


def employee_index(db, client_id):
    """{normalised number: employee} - the biometric number where HR has set one, the employee code otherwise."""
    out = {}
    people = db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client_id).all()
    for e in people:                                    # the employee code first...
        if usable(norm_id(e.employee_id)):
            out.setdefault(norm_id(e.employee_id), e)
    for e in people:                                    # ...then a number HR set by hand, which wins
        if usable(norm_id(e.biometric_id)):
            out[norm_id(e.biometric_id)] = e
    return out


def who_punched(people, code, number=""):
    """The employee a punch is: by the code the attendance system gave the person, else by their number on the machine.
    Neither is taken when it is "0" or empty."""
    for key in (code, number):
        if usable(key) and key in people:
            return people[key]
    return None


def _when(value):
    """YYYY-MM-DD HH:MM:SS from what the program sent, or None."""
    s = str(value or "").strip().replace("T", " ")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _direction(value):
    s = str(value or "").strip().lower()
    if s in ("in", "i", "checkin", "check-in", "0"):
        return "in"
    if s in ("out", "o", "checkout", "check-out", "1"):
        return "out"
    return ""


def keep_report(db, client_id, report, refused, now):
    """What the office program said of its last run, kept for the Biometric tab: an error reading the attendance
    database, where it read from, the newest punch in that database, punches dated ahead of the office clock, punches
    refused here, and how far the office computer's clock is from this server's."""
    if report is None:
        return
    def text(key, size):
        return " ".join(str(report.get(key) or "").split())[:size]
    def number(key):
        try:
            return max(0, int(report.get(key) or 0))
        except (TypeError, ValueError):
            return 0
    office = _when(report.get("computer_time"))
    newest = _when(report.get("newest_in_db"))
    kept = {"at": now.strftime("%Y-%m-%d %H:%M:%S"), "error": text("error", 300), "source": text("source", 40),
            "newest_in_db": newest.strftime("%Y-%m-%d %H:%M:%S") if newest else "", "read": number("read"),
            "ahead": number("ahead"), "refused": refused,
            "clock_off_minutes": int(round((office - now).total_seconds() / 60)) if office else None,
            "version": text("version", 10),
            # From version 6: how many of the punches it read are today's, and whether the attendance software
            # (eTimeTrackLite, its services) is running on that computer - "none running" when not.
            "today": number("today") if "today" in report else None, "software": text("software", 300),
            # From version 7, when a run reads nothing recent: every attendance database the office SQL Servers show, with
            # its newest punch, and "SWITCHED to ..." when the program moved to the live one by itself.
            "found": text("found", 900),
            # From version 8: what the sync signs in to the attendance database as - its own access (Windows/SYSTEM or the
            # read-only yerp_reader), or a kept login such as sa whose password is still in config.ini.
            "login": text("login", 300),
            # From version 10: the machines read directly when eTimeTrackLite is closed or behind - what each gave or why
            # it could not be read, how many answered, and how many punches this run took from them that the database lacked.
            "machines": text("machines", 900), "machines_reached": number("machines_reached"), "direct": number("direct"),
            # Who the program ran as and what it saw in the database, for working out why it reads nothing.
            "account": text("account", 120), "detail": text("detail", 600)}
    put_setting(db, client_id, LAST_REPORT, json.dumps(kept))


def read_report(db, client_id):
    try:
        got = json.loads(tenant_setting(db, client_id, LAST_REPORT, "") or "null")
        return got if isinstance(got, dict) else None
    except ValueError:
        return None


def take_punches(db, client, rows, agent="", report=None, office=True):
    """Keep the punches sent and bring the attendance of everybody they touch up to date. `office` is False for punches a
    machine sent Y ERP itself: they do not count as the office program having called in.
    Returns {"received", "new", "duplicates", "unmatched", "refused", "days"}."""
    if len(rows) > MAX_BATCH:
        raise HTTPException(413, "Send at most %d punches at a time." % MAX_BATCH)
    people = employee_index(db, client.id)
    now = datetime.now()
    new = dup = refused = 0
    unmatched, touched, devices = set(), set(), {}
    # The same punch is one punch: by the code it was sent under, and - as the office program sends a person's HR code
    # where a machine sending to Y ERP itself only knows the number on the machine - by that number on that machine.
    have, have_number = set(), set()
    stamps = [w.strftime("%Y-%m-%d %H:%M:%S") for w in (_when(r.get("time")) for r in rows) if w]
    if stamps:
        for b, t, d, n in db.query(DBBiometricPunch.biometric_id, DBBiometricPunch.punched_at, DBBiometricPunch.device_code,
                                   DBBiometricPunch.device_number).filter(
                DBBiometricPunch.client_id == client.id, DBBiometricPunch.punched_at >= min(stamps),
                DBBiometricPunch.punched_at <= max(stamps)).all():
            have.add((b, t, d))
            if usable(n or ""):
                have_number.add((n, t, d))
    for r in rows:
        bid, number, when = norm_id(r.get("employee_code")), norm_id(r.get("device_number")), _when(r.get("time"))
        if not usable(bid) and usable(number):
            bid = number                                # no code in the attendance system: the machine's number names them
        # A machine with a wrong clock can send next year's punches; one from long ago is history, not attendance to redo.
        if not bid or when is None or when > now + timedelta(minutes=10) or when < now - timedelta(days=120):
            refused += 1
            continue
        stamp, device = when.strftime("%Y-%m-%d %H:%M:%S"), str(r.get("device") or "").strip()[:60]
        if (bid, stamp, device) in have or (usable(number) and (number, stamp, device) in have_number):
            dup += 1
            continue
        have.add((bid, stamp, device))
        if usable(number):
            have_number.add((number, stamp, device))
        emp = who_punched(people, bid, number)
        db.add(DBBiometricPunch(client_id=client.id, biometric_id=bid, punched_at=stamp, device_code=device,
                                direction=_direction(r.get("direction")), employee_id=emp.id if emp else None,
                                employee_name=" ".join(str(r.get("employee_name") or "").split())[:100], device_number=number[:40]))
        new += 1
        if device:
            devices[device] = max(devices.get(device, ""), stamp)
        if emp is None:
            unmatched.add(bid)
        else:
            touched.add((emp.id, stamp[:10]))
    db.flush()
    known = {d.device_code: d for d in db.query(DBBiometricDevice).filter(DBBiometricDevice.client_id == client.id).all()}
    for code, last in devices.items():
        d = known.get(code)
        if d is None:
            d = DBBiometricDevice(client_id=client.id, device_code=code, name="Machine %s" % code)
            db.add(d)
            known[code] = d
        d.last_punch_at = max(d.last_punch_at or "", last)
    db.flush()
    for emp_id, day in sorted(touched):
        apply_day(db, client.id, emp_id, day, known)
    if office:
        put_setting(db, client.id, LAST_SYNC, now.strftime("%Y-%m-%d %H:%M:%S"))
    keep_report(db, client.id, report, refused, now)
    if agent:
        put_setting(db, client.id, LAST_AGENT, str(agent)[:120])
    return {"received": len(rows), "new": new, "duplicates": dup, "unmatched": sorted(unmatched), "refused": refused,
            "days": len(touched)}


def _distinct(punches):
    """The day's punches with a finger pressed twice within a minute counted once."""
    out = []
    for p in punches:
        t = datetime.strptime(p.punched_at, "%Y-%m-%d %H:%M:%S")
        if out and (t - out[-1][0]).total_seconds() < SAME_PUNCH_SECONDS:
            if p.direction and not out[-1][1].direction:
                out[-1] = (out[-1][0], p)
            continue
        out.append((t, p))
    return out


def apply_day(db, client_id, employee_id, day, devices=None):
    """Work one person's day out again from their punches. Does not commit."""
    from app.services.employee_portal import attendance_settings_for, end_shift
    punches = db.query(DBBiometricPunch).filter(
        DBBiometricPunch.client_id == client_id, DBBiometricPunch.employee_id == employee_id,
        DBBiometricPunch.punched_at >= day + " 00:00:00", DBBiometricPunch.punched_at <= day + " 23:59:59").order_by(
        DBBiometricPunch.punched_at).all()
    seen = _distinct(punches)
    if not seen:
        return None
    first, last = seen[0], seen[-1]
    says = last[1].direction
    # Out, when the machine says so; where it does not, an even number of punches (in, out, in, out) ends outside.
    gone = len(seen) > 1 and (says == "out" or (says == "" and len(seen) % 2 == 0))
    bio_in = first[0].strftime("%H:%M:%S")
    bio_out = last[0] if gone else None

    att = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client_id,
                                               models.DBAttendance.employee_id == employee_id, models.DBAttendance.date == day).first()
    if devices is None:
        devices = {d.device_code: d for d in db.query(DBBiometricDevice).filter(DBBiometricDevice.client_id == client_id).all()}
    device = devices.get(first[1].device_code)
    label = (device.name if device and device.name else "Biometric machine %s" % (first[1].device_code or "")).strip()
    moved = False
    if att is None:
        att = models.DBAttendance(client_id=client_id, employee_id=employee_id, date=day, clock_in=bio_in, status="present",
                                  check_type="biometric", device_info="Biometric", location_label=label[:120],
                                  job_id=device.job_id if device else None)
        db.add(att)
        phone = False
    else:
        phone = (att.check_type or "") != "biometric"
        if not att.clock_in or bio_in < att.clock_in:
            att.clock_in = bio_in                           # the earlier of the two
            moved = True
        if (att.status or "") == "absent":
            att.status = "present"
        if not att.job_id and device and device.job_id:
            att.job_id = device.job_id
        if not phone:
            att.location_label = label[:120]
        elif "biometric" not in (att.notes or "").lower():
            att.notes = ((att.notes or "") + " Also punched on the biometric machine.").strip()[:300]

    # Late, by the company's hours - as a clock-in on the phone is judged.
    settings = attendance_settings_for(db, client_id)
    if settings and settings.work_start and (att.status or "") in ("present", "late"):
        try:
            late_by = (datetime.strptime("%s %s" % (day, att.clock_in), "%Y-%m-%d %H:%M:%S")
                       - datetime.strptime("%s %s" % (day, settings.work_start), "%Y-%m-%d %H:%M")).total_seconds() / 60
            att.status = "late" if late_by > (settings.grace_minutes or 0) else "present"
        except (ValueError, TypeError):
            pass

    if bio_out is not None:
        keep = None
        if phone and att.clock_out and att.clock_out > bio_out.strftime("%H:%M:%S"):
            keep = datetime.strptime("%s %s" % (day, att.clock_out), "%Y-%m-%d %H:%M:%S")      # the later of the two
        end_shift(db, att, client_id, keep or bio_out)
    elif not phone and att.clock_out:
        # Back inside after a punch that had looked like leaving: the day is open again.
        att.clock_out, att.total_hours, att.overtime_hours = "", 0.0, 0.0
        if (att.status or "") == "completed":
            att.status = "present"
    elif moved and att.clock_out:
        # Clocked in and out on the phone, then an earlier machine punch moved the clock-in: the hours were still the
        # phone's few minutes (09:01 - 11:44 said 0.03h). Count them again from the new clock-in to the same clock-out.
        try:
            end_shift(db, att, client_id, datetime.strptime("%s %s" % (day, att.clock_out[:8]), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            pass
    return att


REMATCH_DAYS = 62
UNMATCHED_SHOWN = 2000


def rematch(db, client_id):
    """Every punch of the last two months matched again, now that somebody's number may have changed: one waiting for
    its person gets it, and one counted for the wrong person (a number given to two people, or "0") moves - that
    person's day is worked out again without it. Returns how many punches found a person or moved."""
    people = employee_index(db, client_id)
    since = (datetime.now() - timedelta(days=REMATCH_DAYS)).strftime("%Y-%m-%d 00:00:00")
    punches = db.query(DBBiometricPunch).filter(DBBiometricPunch.client_id == client_id, DBBiometricPunch.punched_at >= since).all()
    gained, lost, found = set(), set(), 0
    for p in punches:
        emp = who_punched(people, p.biometric_id, p.device_number or "")
        now_id = emp.id if emp else None
        if now_id == p.employee_id:
            continue
        if p.employee_id is not None:
            lost.add((p.employee_id, p.punched_at[:10]))
        if now_id is not None:
            gained.add((now_id, p.punched_at[:10]))
        p.employee_id = now_id
        found += 1
    db.flush()
    # A day made from the machine alone is made again from the punches left; one clocked on the phone keeps the phone's.
    for emp_id, day in sorted(lost):
        att = db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client_id, models.DBAttendance.employee_id == emp_id,
                                                   models.DBAttendance.date == day).first()
        if att is not None and (att.check_type or "") == "biometric":
            db.delete(att)
    db.flush()
    for emp_id, day in sorted(lost | gained):
        apply_day(db, client_id, emp_id, day)
    return found


def _tokens(name):
    return set(re.sub(r"[^a-z ]", " ", (name or "").lower()).split())


def suggest_person(candidates, name):
    """The one employee a machine's name for somebody most plainly is, or None. `candidates` are (id, display name).
    The same words (in any order) or - from two words up - all the words of the shorter name inside the longer one
    ("Ravi Kumar" is "Ravi Kumar Reddy"). More than one possible person is no suggestion: a wrong match counts someone
    else's attendance."""
    want = _tokens(name)
    if not want:
        return None
    hits = []
    for emp_id, shown in candidates:
        have = _tokens(shown)
        if not have:
            continue
        same = want == have
        inside = min(len(want), len(have)) >= 2 and (want <= have or have <= want)
        if same or inside:
            hits.append((emp_id, shown))
    return {"id": hits[0][0], "name": hits[0][1]} if len(hits) == 1 else None


# The office program travels as source and is made on the office computer by build.bat, with the C# compiler that comes
# with Windows' .NET Framework: nothing to download there, and the same package for every Windows from 7 to 11.
SETUP_FILES = ("YerpBiometric.cs", "build.bat", "SETUP.bat", "run_check.bat", "run_now.bat", "install_task.bat", "remove_task.bat",
               "make_reader_login.sql", "README.md")


TOOL_FOLDER = Path(__file__).resolve().parents[3] / "tools" / "biometric_sync"
_program = {}


def program():
    """The office program's source as this server has it, with its version: the first 16 hex of SHA-256 of the source with
    LF line ends - the office program works its own out the same way, and fetches this one when the two differ."""
    path = TOOL_FOLDER / "YerpBiometric.cs"
    stamp = path.stat().st_mtime if path.exists() else None
    if _program.get("stamp") != stamp:
        source = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n") if path.exists() else ""
        _program.update(stamp=stamp, source=source,
                        version=hashlib.sha256(source.encode("utf-8")).hexdigest()[:16] if source else "")
    return {"version": _program["version"], "source": _program["source"]}


def setup_package(db, client, base_url):
    """The office program as a zip, with its config.ini already holding this company's address and a NEW key (the one
    before it stops working). Unzip on the office computer and double-click SETUP.bat."""
    folder = TOOL_FOLDER
    key = new_key(db, client.id)
    crlf = lambda text: text.replace("\r\n", "\n").replace("\n", "\r\n")        # batch files need Windows line ends
    config = ("; Made by Y ERP for %s. Safe to edit by hand; the set-up fills in the database part.\n"
              "[yerp]\nurl = %s\napi_key = %s\nevery_seconds = 60\noverlap_minutes = 2880\nproxy =\n\n"
              "[database]\nserver =\nname =\nuser =\npassword =\nsource = auto\nsend = code\n"
              % (client.company_name or "this company", base_url.rstrip("/"), key))
    start = ("START HERE\n\n1. Copy this whole folder to the computer that holds the attendance system's database "
             "(for example C:\\YERP\\biometric_sync).\n2. Double-click SETUP.bat and click Yes. It makes the program on the spot "
             "(nothing is downloaded), finds the database, gives the sync read-only access, sends the first punches and starts "
             "the every-minute sync.\n\nAny Windows from 7 SP1 to 11, 32- or 64-bit. Windows 7 needs .NET Framework 4.5 or newer; "
             "SETUP.bat says so if it is missing.\n\n"
             "config.ini holds this company's key. Do not share the folder; if it gets out, make a new key in Y ERP "
             "(People > Attendance > Biometric) and the old one stops working.\n")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in SETUP_FILES:
            path = folder / name
            if path.exists():
                z.writestr("biometric_sync/" + name, crlf(path.read_text(encoding="utf-8")))
        z.writestr("biometric_sync/config.ini", crlf(config))
        z.writestr("biometric_sync/START HERE.txt", crlf(start))
    return out.getvalue()


def status(db, client_id):
    from app.services.hr import employee_name
    today = datetime.now().strftime("%Y-%m-%d")
    last = tenant_setting(db, client_id, LAST_SYNC, "")
    stale = None
    if last:
        try:
            stale = int((datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M:%S")).total_seconds() // 60)
        except ValueError:
            stale = None
    jobs = {j.id: j for j in db.query(models.DBJob).filter(models.DBJob.client_id == client_id).all()}
    waiting = {}
    for bid, at, who, dev in db.query(DBBiometricPunch.biometric_id, DBBiometricPunch.punched_at, DBBiometricPunch.employee_name,
                                      DBBiometricPunch.device_code).filter(
            DBBiometricPunch.client_id == client_id, DBBiometricPunch.employee_id.is_(None)).all():
        w = waiting.setdefault(bid, {"biometric_id": bid, "punches": 0, "last": "", "name": "", "suggestion": None,
                                     "devices": [], "last_device": ""})
        w["punches"] += 1
        if dev and dev not in w["devices"]:
            w["devices"].append(dev)                # the machines this number punched on: what the tab filters by
        if at >= w["last"]:
            w["last"] = at
            w["name"] = who or w["name"]
            w["last_device"] = dev or w["last_device"]
    people = db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client_id).order_by(models.DBEmployee.first_name).all()
    free = [(e.id, employee_name(e)) for e in people if not norm_id(e.biometric_id)
            and (e.status or "active") not in ("terminated", "left", "inactive")]
    for w in waiting.values():
        w["suggestion"] = suggest_person(free, w["name"])
    # Each person's newest punch this week with the name the attendance system gave it: a wrong match shows at a glance.
    last_punch, week = {}, (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d 00:00:00")
    for emp_id, at, who, dev in db.query(DBBiometricPunch.employee_id, DBBiometricPunch.punched_at, DBBiometricPunch.employee_name,
                                         DBBiometricPunch.device_code).filter(
            DBBiometricPunch.client_id == client_id, DBBiometricPunch.employee_id.isnot(None),
            DBBiometricPunch.punched_at >= week).all():
        if emp_id not in last_punch or at > last_punch[emp_id]["at"]:
            last_punch[emp_id] = {"at": at, "name": who or "", "device": dev or ""}
    return {
        "connected": bool(tenant_setting(db, client_id, KEY_SETTING, "")), "last_sync": last, "minutes_since_sync": stale,
        "resend_from": tenant_setting(db, client_id, RESEND_FROM, "") or "",
        "agent": tenant_setting(db, client_id, LAST_AGENT, ""),
        "report": read_report(db, client_id),
        "punches_today": db.query(DBBiometricPunch).filter(DBBiometricPunch.client_id == client_id,
                                                           DBBiometricPunch.punched_at >= today + " 00:00:00").count(),
        "people_today": db.query(models.DBAttendance).filter(models.DBAttendance.client_id == client_id, models.DBAttendance.date == today,
                                                             models.DBAttendance.check_type == "biometric").count(),
        "devices": [{"id": d.id, "device_code": d.device_code, "name": d.name or "", "job_id": d.job_id,
                     "site": (jobs[d.job_id].name if d.job_id in jobs else ""), "last_punch_at": d.last_punch_at or "",
                     "serial": d.serial or "", "direction": d.direction or "", "last_push_at": d.last_push_at or "",
                     "office_ping": d.office_ping or ""}
                    for d in db.query(DBBiometricDevice).filter(DBBiometricDevice.client_id == client_id).order_by(DBBiometricDevice.device_code).all()],
        # Newest first, so a person who punched today is at the top, not lost behind numbers with many old punches.
        "unmatched": sorted(waiting.values(), key=lambda w: w["last"], reverse=True)[:UNMATCHED_SHOWN],
        "unmatched_total": len(waiting),
        "employees": [{"id": e.id, "name": employee_name(e), "employee_code": e.employee_id or "", "biometric_id": e.biometric_id or "",
                       "status": e.status or "", "last_punch": last_punch.get(e.id)}
                      for e in people if (e.status or "active") not in ("terminated", "left", "inactive")],
    }


# --- A person's punches ---------------------------------------------------------------------------------------------------

HISTORY_MAX_DAYS = 366


def history_range(start, end):
    """The days asked for, checked: YYYY-MM-DD each, the start not after the end, at most a year."""
    today = datetime.now().strftime("%Y-%m-%d")
    end = (end or today)[:10]
    start = (start or (datetime.strptime(end, "%Y-%m-%d") - timedelta(days=29)).strftime("%Y-%m-%d"))[:10]
    try:
        a, b = datetime.strptime(start, "%Y-%m-%d"), datetime.strptime(end, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Dates are YYYY-MM-DD.")
    if a > b:
        raise HTTPException(400, "The start is after the end.")
    if (b - a).days >= HISTORY_MAX_DAYS:
        raise HTTPException(400, "Ask for a year at most.")
    return start, end


def punch_history(db, client_id, employee_id, start, end):
    """Every punch of one person (or of everybody, employee_id None) between two days, and each day it makes up:
    {"punches": [...], "days": [{"employee_id", "date", "first", "last", "punches", "hours", "status"}]}."""
    from app.services.hr import employee_name
    start, end = history_range(start, end)
    P = DBBiometricPunch
    q = db.query(P).filter(P.client_id == client_id, P.employee_id.isnot(None),
                           P.punched_at >= start + " 00:00:00", P.punched_at <= end + " 23:59:59")
    if employee_id:
        q = q.filter(P.employee_id == employee_id)
    rows = q.order_by(P.employee_id, P.punched_at).all()
    devices = {d.device_code: d for d in db.query(DBBiometricDevice).filter(DBBiometricDevice.client_id == client_id).all()}
    jobs = {j.id: j.name for j in db.query(models.DBJob.id, models.DBJob.name).filter(models.DBJob.client_id == client_id).all()}
    ids = {r.employee_id for r in rows} | ({employee_id} if employee_id else set())
    people = {e.id: e for e in db.query(models.DBEmployee).filter(models.DBEmployee.client_id == client_id,
                                                                    models.DBEmployee.id.in_(ids)).all()} if ids else {}
    A = models.DBAttendance
    att = {(a.employee_id, a.date): a for a in db.query(A).filter(A.client_id == client_id, A.date >= start, A.date <= end,
                                                                   A.employee_id.in_(ids)).all()} if ids else {}

    def machine(code):
        d = devices.get(code)
        return {"machine": (d.name if d and d.name else ("Machine %s" % code if code else "")),
                "site": (jobs.get(d.job_id, "") if d and d.job_id else "Head office")}

    punches, days = [], {}
    for r in rows:
        e = people.get(r.employee_id)
        punches.append({"employee_id": r.employee_id, "employee": employee_name(e), "code": (e.employee_id or "") if e else "",
                        "at": r.punched_at, "device": r.device_code or "", **machine(r.device_code or ""),
                        "direction": r.direction or "", "name_on_machine": r.employee_name or ""})
        k = (r.employee_id, r.punched_at[:10])
        d = days.setdefault(k, {"employee_id": r.employee_id, "employee": employee_name(e), "date": k[1], "first": r.punched_at[11:19],
                                "last": r.punched_at[11:19], "punches": 0})
        d["punches"] += 1
        d["last"] = r.punched_at[11:19]
    out = []
    for k, d in sorted(days.items(), key=lambda kv: (kv[1]["employee"], kv[0][1]), reverse=False):
        a = att.get(k)
        out.append({**d, "clock_in": (a.clock_in or "") if a else "", "clock_out": (a.clock_out or "") if a else "",
                    "hours": float(a.total_hours or 0) if a else 0.0, "status": (a.status or "") if a else "",
                    # Closed by the auto clock-out (services/attendance_job.py), not by a punch out.
                    "auto_out": bool(a and a.clock_out and "automatically" in (a.notes or "").lower())})
    return {"from": start, "to": end, "punches": punches, "days": out}
