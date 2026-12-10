"""Registering a phone for push, and the sender doing nothing until Firebase is set up."""
from app import models
from app.core import push


def test_push_is_off_without_firebase(monkeypatch):
    monkeypatch.delenv("FCM_PROJECT_ID", raising=False)
    monkeypatch.delenv("FCM_SERVICE_ACCOUNT_JSON", raising=False)
    assert push.push_ready() is False
    push.push_to(None, 1, "Title")  # no database touched, no error


def test_status_endpoint(client):
    assert client.get("/api/devices/status").json() == {"enabled": push.push_ready()}


def test_registering_needs_sign_in(client):
    r = client.post("/api/devices", json={"token": "x" * 20, "platform": "ios"})
    assert r.status_code in (401, 403)


def test_test_notice_needs_sign_in(client):
    assert client.post("/api/devices/test").status_code in (401, 403)


def test_test_notice_goes_only_to_own_phones(tenant, monkeypatch):
    monkeypatch.setenv("FCM_PROJECT_ID", "p")
    monkeypatch.setenv("FCM_SERVICE_ACCOUNT_JSON", "{}")
    sent = []
    monkeypatch.setattr("app.routers.devices.push_to", lambda db, cid, title, body, link, employee_id=None: sent.append((cid, employee_id, title)))
    assert tenant.post("/api/devices/test").json() == {"sent": 0}
    assert sent == []
    tenant.post("/api/devices", json={"token": "t" * 40, "platform": "android"})
    assert tenant.post("/api/devices/test").json() == {"sent": 1}
    assert sent and sent[0][1] is None and sent[0][2] == "Test notification"


def test_test_notice_says_when_push_is_off(tenant, monkeypatch):
    monkeypatch.delenv("FCM_PROJECT_ID", raising=False)
    assert tenant.post("/api/devices/test").status_code == 409
