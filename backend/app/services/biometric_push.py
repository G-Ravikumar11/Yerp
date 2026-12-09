"""Biometric machines that send their punches to Y ERP themselves, over the internet.

ZKTeco and eSSL machines can be given a "cloud server" (ADMS, also called iClock or push): the machine calls that server
every few seconds - GET /iclock/cdata to ask for its settings, POST /iclock/cdata?table=ATTLOG with each new punch,
GET /iclock/getrequest to ask for commands, POST /iclock/devicecmd with what a command did. A machine holds one such
address, so for its punches to reach both Y ERP and the office's eTimeTrackLite, the machine is given Y ERP's address and
Y ERP passes every message on, unchanged, to the server it was sending to before (the "forward" address on the Biometric
tab), and answers the machine with that server's answer - so the old software works as it did.

When that server does not answer, Y ERP answers the machine itself ("OK", or the settings that server last gave), keeps
what the machine sent, and passes it on when the server is back. A machine whose serial number no company has yet is
answered too and its messages are held (30 days at most) until one does.

A punch from a machine is the punch the office program sends from eTimeTrackLite: same number, same time, same machine
id - kept once (see biometric.take_punches)."""
import ipaddress
import logging
import re
import socket
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

from app import models
from app.core.tenant_settings import put_setting, tenant_setting
from app.models.biometric import DBBiometricDevice, DBBiometricMessage, DBBiometricPunch
from app.services import biometric as bio

logger = logging.getLogger(__name__)

FORWARD = "biometric_forward"            # the server the machines sent to before, e.g. http://203.0.113.7:8081
LAST_PUSH = "biometric_last_push"        # when a machine last called Y ERP itself
OPTIONS = "biometric_options:%s"          # what that server last answered a machine asking for its settings, per serial

KEEP_DAYS = 30                           # a message not passed on, or held, this long is dropped
HELD_MAX = 20000                         # held messages from unknown machines, all together...
HELD_PER_SERIAL = 3000                   # ...and from one
REPLY_MAX = 1024 * 1024
RETRY_SECONDS = 60                       # how often waiting messages are tried again, and how long a server that did not
                                         # answer is left before a machine's own call goes to it again
RETRY_BATCH = 200
TIMEOUT = httpx.Timeout(8.0, connect=4.0)
LOOP_HEADER = "X-Yerp-Forwarded"

_down = {}                               # forward address -> time it may be tried again
_last_error = {}                         # forward address -> what went wrong last
_flushed = {}                            # client id -> when its waiting messages were last tried
_flush_locks = {}
_guard = threading.Lock()


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def clean_serial(value):
    """A machine's serial number as compared: letters and digits only, capitals."""
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()[:40]


# --- the forward address ----------------------------------------------------------------------------------------------------

def _public(host):
    """Every address `host` stands for is on the internet - not this server, its private network, or a link-local one."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def clean_forward(value, own_host=""):
    """http(s)://host[:port] from what the Master typed, or "" for none. Refused: an address that is not on the internet
    (Y ERP cannot reach the office's own network), and Y ERP itself (`own_host`: its address, or several)."""
    s = str(value or "").strip()
    if not s:
        return ""
    if "://" not in s:
        s = "http://" + s
    p = urlsplit(s)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        raise HTTPException(400, "Give the address the machines send to now, such as http://203.0.113.7:8081.")
    try:
        port = p.port
    except ValueError:
        raise HTTPException(400, "That port is not a number between 1 and 65535.")
    host = p.hostname.lower()
    own = {h.lower().split(":")[0] for h in ((own_host,) if isinstance(own_host, str) else own_host) if h}
    if host in own:
        raise HTTPException(400, "That is Y ERP's own address. Give the one the machines were sending to before.")
    if not _public(host):
        raise HTTPException(400, "%s is not an address on the internet. Y ERP is not in the office, so it needs the office "
                                 "server's public address - the one the machines at the sites send to." % host)
    return "%s://%s%s" % (p.scheme, host if ":" not in host else "[%s]" % host, ":%d" % port if port else "")


def forward_of(db, client_id):
    return tenant_setting(db, client_id, FORWARD, "") or ""


def pass_on(base, method, target, body, content_type, user_agent, force=False):
    """Send one machine message to `base` as the machine sent it. Returns (status, content, content type), or None when the
    server did not answer or failed (5xx). A server that did not answer is left for a minute: machines call every few
    seconds and each call would wait for it."""
    now = time.time()
    if not force and _down.get(base, 0) > now:
        return None
    host = urlsplit(base).hostname or ""
    if not _public(host):
        _last_error[base] = "%s is not an address on the internet" % host
        _down[base] = now + RETRY_SECONDS
        return None
    headers = {LOOP_HEADER: "1"}
    if content_type:
        headers["Content-Type"] = content_type
    if user_agent:
        headers["User-Agent"] = user_agent
    try:
        with httpx.Client(timeout=TIMEOUT, follow_redirects=False, trust_env=False) as c:
            r = c.request(method, base + target, content=body or None, headers=headers)
        if r.status_code >= 500:
            raise RuntimeError("answered %d" % r.status_code)
    except Exception as exc:                                             # noqa: BLE001 - any failure: keep it and try later
        _last_error[base] = ("%s: %s" % (type(exc).__name__, exc))[:200]
        _down[base] = now + RETRY_SECONDS
        return None
    _down.pop(base, None)
    _last_error.pop(base, None)
    return r.status_code, r.content[:REPLY_MAX], r.headers.get("content-type", "text/plain")


def forward_health(base):
    """For the Biometric tab: whether the forward address answered the last time, and what went wrong if not."""
    return {"answering": base not in _last_error, "error": _last_error.get(base, "")}


# --- what a machine sent ----------------------------------------------------------------------------------------------------

def _direction(device, status):
    """In or out: the machine's own, when it stands at one way only; else an "out" key pressed on it (1 check-out, 2 break
    out, 5 overtime out). A machine that never has its keys pressed says 0 ("in") for everybody, so 0 says nothing."""
    if device is not None and device.direction in ("in", "out"):
        return device.direction
    return "out" if status in ("1", "2", "5") else ""


def attlog_rows(db, client_id, device, body):
    """The punches in an ATTLOG upload: one per line, PIN<tab>YYYY-MM-DD HH:MM:SS<tab>status<tab>verify... Each is sent
    under the code the office program uses for that number on that machine (a person's HR code), when it has sent one."""
    text = (body or b"").decode("utf-8", "replace")
    lines = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip() and parts[1].strip():
            lines.append((bio.norm_id(parts[0]), parts[1].strip(), parts[2].strip() if len(parts) > 2 else ""))
    numbers = sorted({n for n, _, _ in lines if bio.usable(n)})
    known = {}
    for i in range(0, len(numbers), 500):
        for n, b, who in db.query(DBBiometricPunch.device_number, DBBiometricPunch.biometric_id, DBBiometricPunch.employee_name).filter(
                DBBiometricPunch.client_id == client_id, DBBiometricPunch.device_number.in_(numbers[i:i + 500])).order_by(
                DBBiometricPunch.punched_at.desc()).limit(5000).all():
            known.setdefault(n, (b, who or ""))
    rows = []
    for number, when, status in lines:
        code, name = known.get(number, (number, ""))
        rows.append({"employee_code": code, "employee_name": name, "device_number": number, "time": when,
                     "device": device.device_code if device is not None else "", "direction": _direction(device, status)})
    return rows


def take_attlog(db, client, device, body):
    rows = attlog_rows(db, client.id, device, body)
    total = {"received": 0, "new": 0}
    for i in range(0, len(rows), bio.MAX_BATCH):
        got = bio.take_punches(db, client, rows[i:i + bio.MAX_BATCH], office=False)
        total["received"] += got["received"]
        total["new"] += got["new"]
    return total


def _count(body):
    return len([x for x in (body or b"").decode("utf-8", "replace").splitlines() if x.strip()])


def own_answer(db, client_id, serial, method, path, params, body):
    """What Y ERP says to a machine when no other server answered."""
    if path.endswith("/cdata") and method == "GET":
        if client_id:
            kept = tenant_setting(db, client_id, OPTIONS % serial, "")
            if kept:
                return kept                                  # what the old server last said: the machine carries on the same
        return "\n".join([
            "GET OPTION FROM: %s" % serial, "ATTLOGStamp=None", "OPERLOGStamp=9999", "ATTPHOTOStamp=None",
            "ErrorDelay=30", "Delay=10", "TransTimes=00:00;14:05", "TransInterval=1",
            "TransFlag=TransData AttLog OpLog AttPhoto EnrollUser ChgUser EnrollFP ChgFP UserPic",
            "Realtime=1", "Encrypt=None", ""])
    if path.endswith("/cdata") and method == "POST":
        return "OK:%d" % _count(body)
    return "OK"


def _hold(db, serial, method, target, body, content_type, user_agent):
    """A message from a machine no company has: kept for when one adds it, within limits a stranger cannot fill."""
    cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    held = db.query(DBBiometricMessage).filter(DBBiometricMessage.state == "held")
    if held.filter(DBBiometricMessage.received_at < cutoff).first() is not None:
        held.filter(DBBiometricMessage.received_at < cutoff).delete(synchronize_session=False)
    if held.count() >= HELD_MAX or held.filter(DBBiometricMessage.serial == serial).count() >= HELD_PER_SERIAL:
        return
    db.add(DBBiometricMessage(client_id=None, serial=serial, state="held", method=method, target=target[:500],
                              content_type=content_type[:120], user_agent=user_agent[:200], body=body))


def device_for(db, serial):
    if not serial:
        return None
    return db.query(DBBiometricDevice).join(models.DBClient, models.DBClient.id == DBBiometricDevice.client_id).filter(
        DBBiometricDevice.serial == serial, models.DBClient.is_active.is_(True)).order_by(DBBiometricDevice.id).first()


def handle(db, method, path, query, params, body, content_type="", user_agent="", forwarded=False):
    """One call from a machine. Returns (status, text or bytes, content type) for the machine, and the client id whose
    waiting messages are worth trying again now (or None). Commits."""
    serial = clean_serial(params.get("SN") or params.get("sn"))
    target = path + ("?" + query if query else "")
    table = str(params.get("table") or "").upper()
    if not serial:
        return (400, "SN missing", "text/plain"), None
    device = device_for(db, serial)
    if device is None:
        if method == "POST" and body:
            _hold(db, serial, method, target, body, content_type, user_agent)
        db.commit()
        return (200, own_answer(db, None, serial, method, path, params, body), "text/plain"), None
    client = db.get(models.DBClient, device.client_id)
    now = _now()
    device.last_push_at = now
    put_setting(db, client.id, LAST_PUSH, now)
    if method == "POST" and path.endswith("/cdata") and table == "ATTLOG":
        take_attlog(db, client, device, body)
    base = "" if forwarded else forward_of(db, client.id)
    reply = None
    if base:
        reply = pass_on(base, method, target, body, content_type, user_agent)
        if reply is None and method == "POST":
            db.add(DBBiometricMessage(client_id=client.id, serial=serial, state="forward", method=method, target=target[:500],
                                      content_type=content_type[:120], user_agent=user_agent[:200], body=body,
                                      error=_last_error.get(base, "")[:200]))
        elif reply is not None and method == "GET" and path.endswith("/cdata") and reply[0] == 200 and b"OPTION" in reply[1].upper():
            text = reply[1].decode("utf-8", "replace")[:4000]
            if tenant_setting(db, client.id, OPTIONS % serial, "") != text:
                put_setting(db, client.id, OPTIONS % serial, text)
    db.commit()
    if reply is not None:
        return reply, (client.id if base else None)
    return (200, own_answer(db, client.id, serial, method, path, params, body), "text/plain"), (client.id if base else None)


# --- passing on what is waiting -------------------------------------------------------------------------------------------

def flush(db, client_id, force=False):
    """Pass on, oldest first, what the forward server missed; stop at the first it does not take. At most once a minute
    unless `force`. Returns how many were passed on."""
    with _guard:
        lock = _flush_locks.setdefault(client_id, threading.Lock())
    if not lock.acquire(blocking=False):
        return 0
    try:
        if not force and time.time() - _flushed.get(client_id, 0) < RETRY_SECONDS:
            return 0
        _flushed[client_id] = time.time()
        waiting = db.query(DBBiometricMessage).filter(DBBiometricMessage.client_id == client_id, DBBiometricMessage.state == "forward")
        cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
        waiting.filter(DBBiometricMessage.received_at < cutoff).delete(synchronize_session=False)
        base = forward_of(db, client_id)
        sent = 0
        if base:
            for m in waiting.order_by(DBBiometricMessage.id).limit(RETRY_BATCH).all():
                got = pass_on(base, m.method, m.target, m.body, m.content_type or "", m.user_agent or "", force=True)
                if got is None:
                    m.tries, m.tried_at, m.error = (m.tries or 0) + 1, _now(), _last_error.get(base, "")[:200]
                    break
                db.delete(m)
                sent += 1
        db.commit()
        return sent
    finally:
        lock.release()


def flush_later(client_id):
    """After the machine has its answer: a session of its own, as the request's is closed by then."""
    from app.db import SessionLocal
    try:
        with SessionLocal() as db:
            flush(db, client_id)
    except Exception:                                                    # noqa: BLE001 - tried again next minute
        logger.exception("Passing on waiting biometric machine messages failed")


# --- machines named --------------------------------------------------------------------------------------------------------

def take_held(db, client, device):
    """A machine now known by its serial: what it sent while it was not, taken in - and passed on where the company has
    a forward address."""
    base = forward_of(db, client.id)
    taken = 0
    for m in db.query(DBBiometricMessage).filter(DBBiometricMessage.state == "held", DBBiometricMessage.serial == device.serial).order_by(
            DBBiometricMessage.id).all():
        path, _, query = (m.target or "").partition("?")
        params = dict(p.split("=", 1) if "=" in p else (p, "") for p in query.split("&") if p)
        if m.method == "POST" and path.endswith("/cdata") and str(params.get("table") or "").upper() == "ATTLOG":
            taken += take_attlog(db, client, device, m.body)["new"]
        if base:
            m.client_id, m.state = client.id, "forward"
        else:
            db.delete(m)
    return taken


def note_machines(db, client, listed):
    """eTimeTrackLite's machines as the office program listed them: each one's serial number (when Y ERP has none for it),
    the way it faces, and when it last called eTimeTrackLite. A new serial takes in what that machine sent while unknown."""
    if not isinstance(listed, list):
        return
    known = {d.device_code: d for d in db.query(DBBiometricDevice).filter(DBBiometricDevice.client_id == client.id).all()}
    named = []
    for m in listed[:300]:
        if not isinstance(m, dict):
            continue
        code = str(m.get("id") or "").strip()[:60]
        if not code:
            continue
        d = known.get(code)
        name = " ".join(str(m.get("name") or "").split())[:80]
        if d is None:
            d = DBBiometricDevice(client_id=client.id, device_code=code, name=name or "Machine %s" % code)
            db.add(d)
            known[code] = d
        elif name and (not d.name or d.name == "Machine %s" % code):
            d.name = name
        way = bio._direction(m.get("direction"))
        if (d.direction or "") != way:
            d.direction = way
        ping = bio._when(m.get("last_ping"))
        ping = ping.strftime("%Y-%m-%d %H:%M:%S") if ping else ""
        if (d.office_ping or "") != ping:
            d.office_ping = ping
        serial = clean_serial(m.get("serial"))
        if serial and not d.serial and device_for(db, serial) is None:
            d.serial = serial
            named.append(d)
    db.flush()
    for d in named:
        take_held(db, client, d)


def set_serial(db, client, device, value):
    """The Master or HR typed a machine's serial number (from the machine's System Info screen)."""
    serial = clean_serial(value)
    if serial == (device.serial or ""):
        return 0
    if serial:
        other = device_for(db, serial)
        if other is not None and other.id != device.id:
            raise HTTPException(400, "Serial number %s is already given to another machine." % serial)
    device.serial = serial
    db.flush()
    return take_held(db, client, device) if serial else 0


def push_status(db, client_id, public_base):
    base = forward_of(db, client_id)
    waiting = db.query(DBBiometricMessage).filter(DBBiometricMessage.client_id == client_id, DBBiometricMessage.state == "forward")
    oldest = waiting.order_by(DBBiometricMessage.id).first()
    host = urlsplit(public_base).hostname or public_base
    return {"forward": base, "last_push": tenant_setting(db, client_id, LAST_PUSH, "") or "",
            "waiting": waiting.count(), "oldest_waiting": oldest.received_at if oldest else "",
            "forward_answering": forward_health(base)["answering"] if base else None,
            "forward_error": forward_health(base)["error"] if base else "",
            "server": host}
