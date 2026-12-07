"""Another website cannot make a signed-in person's browser change anything here."""
import pytest

from app.core import origin_guard as og

HOST = {"host": "yalavartiinfra.com"}


@pytest.fixture(autouse=True)
def enforced(monkeypatch):
    monkeypatch.setattr(og, "ENFORCE", True)


def test_a_change_from_another_site_is_refused():
    assert og.foreign_change("POST", "/api/invoices", {**HOST, "origin": "https://evil.example"})
    assert og.foreign_change("DELETE", "/api/projects/1", {**HOST, "origin": "https://yalavartiinfra.com.evil.example"})
    assert og.foreign_change("PUT", "/api/x", {**HOST, "origin": "null"})


def test_our_own_site_and_the_phone_app_are_let_through():
    assert not og.foreign_change("POST", "/api/invoices", {**HOST, "origin": "https://yalavartiinfra.com"})
    assert not og.foreign_change("POST", "/api/invoices", {"host": "internal:8080", "x-forwarded-host": "yalavartiinfra.com", "origin": "https://yalavartiinfra.com"})
    for app_origin in ("https://localhost", "capacitor://localhost", "ionic://localhost"):
        assert not og.foreign_change("POST", "/api/invoices", {**HOST, "origin": app_origin})


def test_requests_that_are_not_a_browser_changing_something_are_left_alone():
    assert not og.foreign_change("POST", "/api/biometric/punches", HOST)                       # no Origin: the office program
    assert not og.foreign_change("GET", "/api/invoices", {**HOST, "origin": "https://evil.example"})
    assert not og.foreign_change("POST", "/api/public/enquiry", {**HOST, "origin": "https://company-site.example"})
    assert not og.foreign_change("POST", "/api/recruitment/form/abc", {**HOST, "origin": "https://company-site.example"})


def test_local_development_is_not_blocked(monkeypatch):
    monkeypatch.setattr(og, "ENFORCE", False)
    assert not og.foreign_change("POST", "/api/invoices", {"host": "localhost:8000", "origin": "http://localhost:5173"})


def test_the_server_answers_403_to_a_foreign_change(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    res = TestClient(main.app).post("/api/client/login", json={}, headers={"Origin": "https://evil.example"})
    assert res.status_code == 403
    assert TestClient(main.app).post("/api/client/login", json={}, headers={"Origin": "http://testserver"}).status_code != 403
