"""Machines that send their punches to Y ERP themselves (ADMS / iClock): known by the serial number the office program
reports from eTimeTrackLite, kept once alongside what the office program sends, and passed on to the server the machines
sent to before - kept and passed on later when that server does not answer."""
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from conftest import make_employee
from test_biometric import TODAY, at, day_of, key_for, send

import uuid

SN = "CEXJ123456"


def fresh_serial():
    """The test database is shared by the tests, and a serial number belongs to one machine."""
    return "T" + uuid.uuid4().hex[:12].upper()


def report_with(machines):
    return {"source": "DeviceLogs", "version": 11, "machine_list": machines}


def name_machines(tenant, key, machines):
    res = tenant.post("/api/biometric/punches", json={"punches": [], "agent": "test", "report": report_with(machines)},
                      headers={"X-Biometric-Key": key})
    assert res.status_code == 200, res.text


def upload(tenant, lines, serial):
    return tenant.post("/iclock/cdata?SN=%s&table=ATTLOG&Stamp=9999" % serial, content="\n".join(lines).encode(),
                       headers={"Content-Type": "text/plain"})


class OldServer:
    """The office's eTimeTrackLite as the machines reach it: says OK to everything and keeps what it got."""

    def __init__(self, port=0):
        got = self.got = []

        class Handler(BaseHTTPRequestHandler):
            def _answer(self, text):
                data = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                got.append(("GET", self.path, b""))
                if self.path.startswith("/iclock/cdata"):
                    self._answer("GET OPTION FROM: %s\nATTLOGStamp=777\nDelay=30\n" % SN)
                else:
                    self._answer("C:12:INFO")

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                got.append(("POST", self.path, body))
                self._answer("OK")

            def log_message(self, *a):
                pass

        HTTPServer.allow_reuse_address = True
        self.server = HTTPServer(("127.0.0.1", port), Handler)
        self.url = "http://127.0.0.1:%d" % self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def anywhere(monkeypatch):
    """The forward address may be this computer, as the test's old server is."""
    from app.services import biometric_push as push
    monkeypatch.setattr(push, "_public", lambda host: True)
    push._down.clear()
    push._last_error.clear()
    push._flushed.clear()
    return push


def test_a_machine_named_by_the_office_program_sends_punches_kept_once(tenant):
    sn = fresh_serial()
    key = key_for(tenant)
    emp = make_employee(tenant)
    assert tenant.put("/api/biometric/employees/%d" % emp["id"], json={"biometric_id": "E-45"}).status_code == 200
    # The office program sent this person's punch under their HR code, with the number on machine 19 beside it.
    send(tenant, key, [{"employee_code": "E-45", "device_number": "45", "time": at("09:02"), "device": "19"}])
    name_machines(tenant, key, [{"id": "19", "name": "Head office gate", "serial": " %s-%s " % (sn[:5].lower(), sn[5:]), "direction": "", "last_ping": "2026-12-08 17:18:05"},
                                {"id": "20", "name": "Store", "serial": "", "direction": "out", "last_ping": ""}])
    st = tenant.get("/api/biometric/status").json()
    gate = next(d for d in st["devices"] if d["device_code"] == "19")
    assert gate["serial"] == sn and gate["name"] == "Head office gate" and gate["office_ping"] == "2026-12-08 17:18:05"
    assert next(d for d in st["devices"] if d["device_code"] == "20")["direction"] == "out"
    # The machine sends the same punch and a later one itself: the first is the one already kept, the second ends the day.
    res = upload(tenant, ["45\t%s\t0\t1\t0\t0" % at("09:02"), "45\t%s\t0\t1\t0\t0" % at("18:05")], serial=sn)
    assert res.status_code == 200 and res.text == "OK:2"
    d = day_of(tenant, emp["id"])
    assert d["clock_in"] == "09:02:00" and d["clock_out"] == "18:05:00"
    # ...and the office program sending that later punch afterwards adds nothing.
    again = send(tenant, key, [{"employee_code": "E-45", "device_number": "45", "time": at("18:05"), "device": "19"}]).json()
    assert again["new"] == 0 and again["duplicates"] == 1
    st = tenant.get("/api/biometric/status").json()
    assert st["push"]["last_push"] and next(d for d in st["devices"] if d["device_code"] == "19")["last_push_at"]
    # The office program having called in is still its own: a machine's call does not make it look alive.
    assert st["last_sync"]


def test_a_machine_nobody_has_is_answered_and_its_punches_wait_for_its_serial(tenant):
    sn = fresh_serial()
    key = key_for(tenant)
    emp = make_employee(tenant)
    tenant.put("/api/biometric/employees/%d" % emp["id"], json={"biometric_id": "77"})
    opts = tenant.get("/iclock/cdata?SN=%s&options=all&pushver=2.4.1" % sn)
    assert opts.status_code == 200 and opts.text.startswith("GET OPTION FROM: %s" % sn) and "Realtime=1" in opts.text
    assert upload(tenant, ["77	%s	0	1" % at("08:30")], serial=sn).text == "OK:1"
    assert tenant.get("/iclock/getrequest?SN=%s" % sn).text == "OK"
    assert day_of(tenant, emp["id"]) is None
    name_machines(tenant, key, [{"id": "31", "name": "Site 4", "serial": "", "direction": ""}])
    st = tenant.get("/api/biometric/status").json()
    site = next(d for d in st["devices"] if d["device_code"] == "31")
    res = tenant.put("/api/biometric/devices/%d" % site["id"], json={"name": "Site 4", "job_id": None, "serial": sn.lower()})
    assert res.status_code == 200 and "1 punches it sent before" in res.json()["message"]
    assert day_of(tenant, emp["id"])["clock_in"] == "08:30:00"
    assert tenant.get("/iclock/cdata?SN=").status_code == 400


def test_a_serial_belongs_to_one_machine(tenant, second_tenant):
    SN = fresh_serial()
    key = key_for(tenant)
    name_machines(tenant, key, [{"id": "19", "name": "Gate", "serial": SN}])
    other_key = key_for(second_tenant)
    name_machines(second_tenant, other_key, [{"id": "5", "name": "Their gate", "serial": SN}])
    theirs = next(d for d in second_tenant.get("/api/biometric/status").json()["devices"] if d["device_code"] == "5")
    assert theirs["serial"] == ""                            # the office program cannot take a serial another has
    res = second_tenant.put("/api/biometric/devices/%d" % theirs["id"], json={"name": "Their gate", "serial": SN})
    assert res.status_code == 400


def test_messages_are_passed_on_and_kept_when_the_old_server_is_down(tenant, anywhere):
    push = anywhere
    SN = fresh_serial()
    key = key_for(tenant)
    emp = make_employee(tenant)
    tenant.put("/api/biometric/employees/%d" % emp["id"], json={"biometric_id": "45"})
    name_machines(tenant, key, [{"id": "19", "name": "Gate", "serial": SN}])
    old = OldServer()
    try:
        res = tenant.put("/api/biometric/forward", json={"url": old.url})
        assert res.status_code == 200, res.text
        # Settings, commands and punches all go to the old server, and the machine hears its answers.
        opts = tenant.get("/iclock/cdata?SN=%s&options=all" % SN)
        assert "ATTLOGStamp=777" in opts.text
        assert tenant.get("/iclock/getrequest?SN=%s" % SN).text == "C:12:INFO"
        line = "45\t%s\t0\t1" % at("09:00")
        assert upload(tenant, [line], SN).text == "OK"
        assert ("POST", "/iclock/cdata?SN=%s&table=ATTLOG&Stamp=9999" % SN, line.encode()) in old.got
        assert day_of(tenant, emp["id"])["clock_in"] == "09:00:00"
    finally:
        old.stop()
    # The old server is off: the machine is still answered - with the settings that server last gave - and what it sends
    # waits for the server.
    assert "ATTLOGStamp=777" in tenant.get("/iclock/cdata?SN=%s&options=all" % SN).text
    late = "45\t%s\t0\t1" % at("18:00")
    assert upload(tenant, [late], SN).text == "OK:1"
    assert tenant.get("/iclock/getrequest?SN=%s" % SN).text == "OK"
    st = tenant.get("/api/biometric/status").json()["push"]
    assert st["waiting"] == 1 and st["forward_answering"] is False and st["forward"] == old.url
    assert day_of(tenant, emp["id"])["clock_out"] == "18:00:00"          # Y ERP has it at once all the same
    # Back on (at the same address): what waited is passed on, oldest first.
    back = OldServer(port=int(old.url.rsplit(":", 1)[1]))
    try:
        from app import db as database
        with database.SessionLocal() as s:
            client_id = s.query(push.DBBiometricDevice).filter(push.DBBiometricDevice.serial == SN).first().client_id
            assert push.flush(s, client_id, force=True) == 1
        assert back.got == [("POST", "/iclock/cdata?SN=%s&table=ATTLOG&Stamp=9999" % SN, late.encode())]
        assert tenant.get("/api/biometric/status").json()["push"]["waiting"] == 0
    finally:
        back.stop()


def test_the_forward_address_is_the_master_s_and_must_be_on_the_internet(tenant):
    from test_payment_approval import person
    for bad in ("192.168.0.7:8081", "http://localhost:8080", "http://10.1.2.3", "ftp://203.0.113.7"):
        assert tenant.put("/api/biometric/forward", json={"url": bad}).status_code == 400, bad
    hr = person(tenant, role="hr")
    try:
        assert hr.put("/api/biometric/forward", json={"url": ""}).status_code == 403
    finally:
        hr.__exit__(None, None, None)
    assert tenant.put("/api/biometric/forward", json={"url": ""}).json()["forward"] == ""


def test_a_machine_that_says_out_or_stands_at_the_exit(tenant):
    from app.services.biometric_push import _direction

    class D:
        direction = ""
    assert _direction(D, "0") == "" and _direction(D, "1") == "out" and _direction(D, "5") == "out"
    D.direction = "in"
    assert _direction(D, "1") == "in"
    assert TODAY
