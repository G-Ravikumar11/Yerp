"""One person's payslip sent on its own: who may send it, which may go, to what address, and sending it again."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import main
from app import db as database
from app import models
from conftest import make_employee

SLIP = {"period_start": "2026-07-01", "period_end": "2026-07-31", "pay_date": "2026-07-31"}
MONTH = {"month": "2026-07"}
TODAY = datetime.now().strftime("%Y-%m-%d")


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr("app.routers.payroll.send_email_background", lambda *a, **k: sent.append(a))
    return sent


def make_slip(tenant, emp):
    res = tenant.post("/api/payslips", json={"employee_id": emp["id"], **SLIP})
    assert res.status_code == 200, res.text
    return res.json()["id"]


def approve(tenant):
    res = tenant.post("/api/payroll/month/approve", json=MONTH)
    assert res.status_code == 200, res.text
    return res.json()


def send(who, sid):
    return who.post("/api/payslips/%d/send" % sid)


def listed(tenant, sid):
    return next(p for p in tenant.get("/api/payslips").json() if p["id"] == sid)


def change(model, row_id, **values):
    with database.SessionLocal() as s:
        s.query(model).filter(model.id == row_id).update(values)
        s.commit()


def test_only_that_person_gets_it_and_only_theirs_is_marked_sent(tenant, outbox):
    one, other = make_employee(tenant), make_employee(tenant)
    sid, theirs = make_slip(tenant, one), make_slip(tenant, other)
    approve(tenant)
    assert listed(tenant, sid)["sent"] == "" and listed(tenant, sid)["can_send"] is True
    res = send(tenant, sid)
    assert res.status_code == 200, res.text
    assert one["email"] in res.json()["message"] and "again" not in res.json()["message"]
    assert [m[0] for m in outbox] == [one["email"]]
    row = listed(tenant, sid)
    assert row["sent"] == TODAY and row["status"] == "Sent"
    assert listed(tenant, theirs)["sent"] == ""
    with database.SessionLocal() as s:
        log = s.query(models.DBAuditLog).filter(models.DBAuditLog.action == "payslip_emailed", models.DBAuditLog.entity_id == str(sid)).all()
        assert len(log) == 1


def test_a_draft_of_a_month_not_approved_does_not_go(tenant, outbox):
    emp = make_employee(tenant)
    sid = make_slip(tenant, emp)
    assert listed(tenant, sid)["can_send"] is False
    res = send(tenant, sid)
    assert res.status_code == 409 and "not approved" in res.json()["detail"]
    assert outbox == [] and listed(tenant, sid)["sent"] == "" and listed(tenant, sid)["status"] == "Draft"


def test_one_marked_paid_goes_though_its_month_is_still_open(tenant, outbox):
    sid = make_slip(tenant, make_employee(tenant))
    assert tenant.post("/api/payslips/%d/mark-paid" % sid).status_code == 200
    assert send(tenant, sid).status_code == 200
    assert len(outbox) == 1 and listed(tenant, sid)["status"] == "Paid"


def test_one_of_a_paid_and_locked_month_still_goes(tenant, outbox):
    sid = make_slip(tenant, make_employee(tenant))
    approve(tenant)
    for step in ("pay", "lock"):
        assert tenant.post("/api/payroll/month/%s" % step, json=MONTH).status_code == 200
    assert send(tenant, sid).status_code == 200
    assert len(outbox) == 1


def test_a_void_one_never_goes(tenant, outbox):
    sid = make_slip(tenant, make_employee(tenant))
    approve(tenant)
    change(models.DBPayslip, sid, status="Void")
    assert listed(tenant, sid)["can_send"] is False
    res = send(tenant, sid)
    assert res.status_code == 409 and "void" in res.json()["detail"] and outbox == []


@pytest.mark.parametrize("address, words", [("", "no email address"), ("not-an-address", "not a valid one")])
def test_without_a_usable_address_nothing_is_sent_or_marked(tenant, outbox, address, words):
    emp = make_employee(tenant)
    sid = make_slip(tenant, emp)
    approve(tenant)
    change(models.DBEmployee, emp["id"], email=address)
    res = send(tenant, sid)
    assert res.status_code == 400 and words in res.json()["detail"] and emp["last_name"] in res.json()["detail"]
    assert outbox == [] and listed(tenant, sid)["sent"] == ""


def test_sending_again_is_allowed_and_says_so(tenant, outbox):
    sid = make_slip(tenant, make_employee(tenant))
    approve(tenant)
    send(tenant, sid)
    change(models.DBPayslip, sid, sent="2026-08-01")
    res = send(tenant, sid)
    assert res.status_code == 200 and "sent again" in res.json()["message"]
    assert len(outbox) == 2 and listed(tenant, sid)["sent"] == TODAY


def test_one_already_sent_is_not_sent_twice_when_they_all_go_out(tenant, outbox):
    body = {"working_days": "1,2,3,4,5", "work_start": "09:00", "grace_minutes": 15, "auto_clockout_hours": 10, "late_threshold": 3,
            "late_penalty_lop": 0.5, "require_location": False, "auto_email_on_approval": True}
    assert tenant.put("/api/attendance/settings", json=body).status_code == 200
    one, other = make_employee(tenant), make_employee(tenant)
    sid, theirs = make_slip(tenant, one), make_slip(tenant, other)
    tenant.post("/api/payslips/%d/mark-paid" % sid)
    assert send(tenant, sid).status_code == 200
    assert approve(tenant)["emails"]["queued"] == 1
    assert [m[0] for m in outbox] == [one["email"], other["email"]]
    assert listed(tenant, theirs)["sent"] == TODAY


def test_another_company_cannot_send_it(tenant, second_tenant, outbox):
    sid = make_slip(tenant, make_employee(tenant))
    approve(tenant)
    assert send(second_tenant, sid).status_code == 404 and outbox == []


@pytest.mark.parametrize("role, answer", [("hr", 200), ("accounts", 403), ("staff", 403)])
def test_hr_may_send_and_no_other_staff_may(tenant, outbox, role, answer):
    sid = make_slip(tenant, make_employee(tenant))
    approve(tenant)
    who = make_employee(tenant, password="EmpPass123", permission_role=role)
    with TestClient(main.app) as c:
        assert send(c, sid).status_code in (401, 403)
        assert c.post("/api/employee/auth/login", json={"email": who["email"], "password": "EmpPass123"}).status_code == 200
        assert send(c, sid).status_code == answer
    assert len(outbox) == (1 if answer == 200 else 0)
