"""Test fixtures.

Each test module gets a throwaway SQLite database so tests never touch the
real one and can run in any order.
"""
import os
import sys
import tempfile
import uuid

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

# Must be set before `database` is imported, since it reads the env at import.
_TMP_DB = os.path.join(tempfile.gettempdir(), f"invoicing_test_{uuid.uuid4().hex}.db")
# TEST_DATABASE_URL runs the suite on another database - Postgres, which is what the live site uses and where a delete
# that forgot a table is refused. Unset, each run gets its own SQLite file.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_TMP_DB}"
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-used-in-production")
# A real install is one business and shuts registration once it exists. The
# suite is the exception the flag is there for: every module builds its own
# company, and several build a second one to prove they cannot see each other.
os.environ["ALLOW_SELF_REGISTRATION"] = "1"
os.environ.setdefault("COOKIE_SECURE", "false")
os.environ.setdefault("SUPERADMIN_PASSWORD", "TestSuper123")
os.environ.setdefault("SUPERADMIN_EMAILS", "hello@billing.com")
# The suite's bills have no paper behind them; the rule that one must is tested where it matters.
os.environ.setdefault("REQUIRE_BILL_SCAN", "0")
# Nor do its contractors hold labour licences, or (mostly) PANs: the rules that refuse to pay them, or that set TDS at
# the statutory rate, are switched back on in test_subcontract_controls.py where they are what is being tested.
os.environ.setdefault("REQUIRE_CONTRACTOR_COMPLIANCE", "0")
os.environ.setdefault("ENFORCE_STATUTORY_TDS", "0")
# Hashing a password costs real time on purpose; the suite hashes thousands.
os.environ.setdefault("PASSWORD_ITERATIONS", "1000")
# Tests drive run_due_jobs() directly; a loop ticking in the background would
# race them and claim periods out from under the assertions.
os.environ.setdefault("SCHEDULER_ENABLED", "0")
# The per-person limit on exports and AI requests would trip over a suite that makes dozens in a minute as the same test user;
# tests/test_traffic_limits.py sets them itself.
os.environ.setdefault("HEAVY_PER_MINUTE", "0")
os.environ.setdefault("AI_PER_MINUTE", "0")
# Most tests add people in bulk without an emergency contact; the rule has its own tests (test_emergency_and_ids.py).
os.environ["REQUIRE_EMERGENCY_CONTACT"] = "0"
os.environ["REQUIRE_GENDER"] = "0"
# A new store starts with the company's 2,000 materials; hundreds of tests make stores of their own. test_default_materials.py turns it on.
os.environ["DEFAULT_MATERIALS"] = "0"
# The old store is retired; these suites still prove what its history rests on. test_old_store_retired closes it.
os.environ["OLD_STORE_OPEN"] = "1"
# Thousands of sign-ins and requests from one test address: the CAPTCHA and the flood limit are switched back on
# in test_login_guard.py, where they are what is being tested.
os.environ.setdefault("CAPTCHA_MODE", "off")
os.environ.setdefault("API_FLOOD_PER_MINUTE", "0")
# The suite must never send real mail: .env holds the live SMTP account, and load_dotenv keeps anything already set.
for _k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"):
    os.environ[_k] = ""

from fastapi.testclient import TestClient  # noqa: E402

# Every test browser says it is an iPhone's Safari: the website clocks staff in on an iPhone only (employee_portal.
# refuse_web_clock), and the clock tests are written for one. A test about another browser sends its own User-Agent.
IPHONE_AGENT = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/17.5 Mobile/15E148 Safari/604.1")
_plain_init = TestClient.__init__


def _as_iphone(self, *args, headers=None, **kwargs):
    _plain_init(self, *args, headers={"user-agent": IPHONE_AGENT, **(headers or {})}, **kwargs)


TestClient.__init__ = _as_iphone


@pytest.fixture(autouse=True)
def _unsigned_clock_for_older_tests():
    """Every staff clock is signed by an approved phone (device_clock.signed_required). Most tests clock in to test something
    else - a site's fence, a late mark, payroll - and were written with plain punches, so they keep them; a test about the
    signing asks for the `signed_only` fixture, which is how the application always runs."""
    from app.services import device_clock
    device_clock.UNSIGNED_ALLOWED = True
    yield
    device_clock.UNSIGNED_ALLOWED = False


@pytest.fixture
def signed_only():
    """The application as it runs: no clock-in or clock-out counts unless the person's approved phone signed it."""
    from app.services import device_clock
    device_clock.UNSIGNED_ALLOWED = False
    yield

from app import db as database  # noqa: E402
import main  # noqa: E402
from app import models  # noqa: E402
from app.models.store_core import DBStoreBatch  # noqa: E402

# SQLite hands a deleted row's id to the next row made. The live database (Postgres) never does, and a test that removes
# a row would leave whatever still points at its id attached to a stranger. So here too an id is used once.
if database.engine.dialect.name == "sqlite":
    for _t in models.Base.metadata.tables.values():
        _t.dialect_options["sqlite"]["autoincrement"] = True


# START-UP ONCE
# Opening a TestClient runs the application's whole start-up: every migration step and three back-fills that read whole
# tables. That is right for a server, which starts once; the suite opens a client for nearly every one of its ~4,800
# tests, so it was paying for start-up thousands of times over (and paying more as the test database filled). Here it
# runs the first time and is skipped after. A test that is about start-up itself asks for the real thing with
# @pytest.mark.full_startup.
from contextlib import asynccontextmanager  # noqa: E402

_real_lifespan = main.app.router.lifespan_context
_startup = {"done": False, "force": False}


@asynccontextmanager
async def _startup_once(app):
    if _startup["done"] and not _startup["force"]:
        yield
        return
    async with _real_lifespan(app):
        _startup["done"] = True
        yield


main.app.router.lifespan_context = _startup_once


def pytest_configure(config):
    config.addinivalue_line("markers", "full_startup: run the application's real start-up for this test")


@pytest.fixture(autouse=True)
def _startup_mode(request):
    _startup["force"] = request.node.get_closest_marker("full_startup") is not None
    yield
    _startup["force"] = False


@pytest.fixture(scope="session", autouse=True)
def _create_schema():
    models.Base.metadata.create_all(bind=database.engine)
    yield
    database.engine.dispose()
    try:
        os.remove(_TMP_DB)
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _no_real_mail(request, monkeypatch):
    # A test of the SMTP sender itself is marked fake_smtp: it replaces smtplib with a fake server, so it runs the real
    # sender with nothing leaving the machine. Everywhere else the sender is not reached at all.
    if request.node.get_closest_marker("fake_smtp") is None:
        from app.core import notifications
        monkeypatch.setattr(notifications, "_send_via_smtp", lambda to_email, raw_msg: (True, "not sent in tests"))
    yield


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    """Registration/login are deliberately rate limited per IP. Every test comes
    from the same testserver address, so clear the window between tests instead
    of weakening the limit itself."""
    main.rate_limiter._hits.clear()
    main._READ_CACHE.clear()
    from app.core import job_lock
    job_lock.forget()                  # the locked projects of the last test's database are not this one's
    from app.core.login_guard import failures
    failures.reset()
    yield


def pytest_collection_modifyitems(config, items):
    """TEST_SHARD=2/6 runs the second of six shares of the test files, so the suite can be spread over several machines.
    Whole files stay together. The biggest file goes first, each to the share with the fewest tests so far, so the
    shares come out even and every file lands in exactly one."""
    shard = os.environ.get("TEST_SHARD", "")
    if not shard:
        return
    index, total = (int(n) for n in shard.split("/"))
    count = {}
    for item in items:
        name = item.nodeid.split("::")[0]
        count[name] = count.get(name, 0) + 1
    load, mine = [0] * total, set()
    for name in sorted(count, key=lambda f: (-count[f], f)):
        least = load.index(min(load))
        load[least] += count[name]
        if least == index - 1:
            mine.add(name)
    skipped = [item for item in items if item.nodeid.split("::")[0] not in mine]
    if skipped:
        config.hook.pytest_deselected(items=skipped)
        items[:] = [item for item in items if item.nodeid.split("::")[0] in mine]


@pytest.fixture
def client():
    with TestClient(main.app) as c:
        yield c


# The credentials of the account holder in the test currently running, so a
# test that signs somebody in as staff can get back to the owner's own screens.
_OWNER = {}


def as_owner(client):
    """Sign back in as the account holder.

    A session holds one identity at a time - signing in as staff ends the
    owner's session, which is the point: otherwise a member of staff keeps the
    owner's rights underneath. A test that switches between the two has to
    sign in again, exactly as a person would in a second browser.
    """
    if not _OWNER:
        return client          # nobody to return to; leave the session alone
    res = client.post("/api/client/login", json=dict(_OWNER))
    assert res.status_code == 200, res.text
    return client


@pytest.fixture(autouse=True)
def _clear_global_codes():
    """Empty the item master between tests.

    Item codes are unique across the whole system, not per tenant, so unlike
    every other table this one is a shared namespace. The suite runs on a
    single database, so without this two tests that both use a literal code
    collide - and the second one fails for a reason that has nothing to do
    with what it is testing.
    """
    yield
    session = database.SessionLocal()
    try:
        session.query(models.DBItem).delete()
        # SQLite gives a deleted item's id to the next one: its batches are cut loose, or it would inherit them and their holds.
        session.query(DBStoreBatch).update({DBStoreBatch.item_id: -DBStoreBatch.id}, synchronize_session=False)
        # The sequence is deliberately left where it is. Resetting it made the
        # next test reuse a code that an earlier test's work order still
        # pointed at, and the item then looked to be in use. A real sequence
        # never goes backwards either.
        session.commit()
    finally:
        session.close()


@pytest.fixture
def portal():
    """A second browser.

    A session holds one identity, so a test covering both the owner's screens
    and the staff portal needs two clients - one cookie jar each - rather than
    signing in twice on the same one and hoping both survive.
    """
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def account(client):
    """A registered, logged-in tenant. Returns the TestClient with its session
    cookie already set, plus the credentials used."""
    email = f"user-{uuid.uuid4().hex[:10]}@example.com"
    password = "Passw0rdTest"
    res = client.post("/api/client/register", json={
        "email": email, "password": password, "company_name": "Acme Ltd",
    })
    assert res.status_code == 200, res.text
    res = client.post("/api/client/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    _OWNER.clear()
    _OWNER.update({"email": email, "password": password})
    return {"client": client, "email": email, "password": password}


@pytest.fixture
def tenant(account):
    return account["client"]


@pytest.fixture
def second_tenant():
    """Somebody else's business, signed in on their own browser.

    Needed for the tests that check one tenancy cannot reach into another's
    records. It has to be a separate client because a session holds one
    identity, so signing in here must not disturb the first tenant's cookie.
    """
    import uuid as _uuid
    with TestClient(main.app) as c:
        email = f"other-{_uuid.uuid4().hex[:10]}@example.com"
        c.post("/api/client/register", json={
            "email": email, "password": "Passw0rdTest", "company_name": "Rival Ltd"})
        assert c.post("/api/client/login", json={
            "email": email, "password": "Passw0rdTest"}).status_code == 200
        yield c


def make_employee(tenant, **overrides):
    """Create an employee and return its API representation."""
    payload = {
        "first_name": "Test", "last_name": f"Person{uuid.uuid4().hex[:6]}",
        "email": f"emp-{uuid.uuid4().hex[:10]}@example.com",
        "salary": 3000.0, "tax_rate": 20.0, "status": "active",
    }
    payload.update(overrides)
    res = tenant.post("/api/employees", json=payload)
    assert res.status_code == 200, res.text
    return res.json()


def make_invoice(tenant, line_items=None, **overrides):
    payload = {
        "contact": "Customer Ltd",
        "email": "customer@example.com",
        "issue_date": "2026-01-01",
        "due_date": "2026-01-31",
        "tax_type": "exclusive",
        "line_items": line_items or [
            {"description": "Consulting", "qty": 1, "price": 100.0, "tax_rate": "20% VAT"},
        ],
    }
    payload.update(overrides)
    res = tenant.post("/api/invoices", json=payload)
    assert res.status_code == 200, res.text
    return res.json()


def working_week(n=37):
    """Monday to Friday of one week of this year, as dates. A leave balance counts this year's leave only, so a test of one
    takes its days from here: a week written out as a date goes red on the next 1 January."""
    from datetime import date
    return [date.fromisocalendar(date.today().year, n, day).isoformat() for day in range(1, 6)]


def work_every_day(tenant):
    """Treat every day as a working day for this tenant.

    Signing in only starts a shift on a working day, which is the intended
    behaviour - somebody opening the portal on a Sunday to check a document is
    not at work. A test about the clock-in mechanics must not also depend on
    which day the suite happens to run, or it goes red every weekend.
    """
    res = tenant.put("/api/attendance/settings", json={"working_days": "1,2,3,4,5,6,7", "require_location": False})
    assert res.status_code == 200, res.text


def fund_order(tenant, order, amount=100_000_000.0, name="Works"):
    """Give a subcontract order's project a cost centre and charge the
    order's schedule to it - every work order spends a budget before it can
    be sent for approval."""
    budget = tenant.post("/api/wo/projects/%d/budgets" % order["job_id"],
                         json={"name": name, "allocated_amount": amount})
    assert budget.status_code == 200, budget.text
    res = tenant.post("/api/wo/orders/%d/charge-budget" % order["id"],
                      json={"budget_id": budget.json()["id"]})
    assert res.status_code == 200, res.text
    return res.json()["order"]


def owner_places(tenant, wo_id, note="Approved"):
    """The owner placing their own client work order: it is sent, waits in
    the owner's Approvals, and the owner signs it off - two deliberate steps,
    not one click that approves itself."""
    sent = tenant.post("/api/erp/work-orders/%d/place-order" % wo_id)
    assert sent.status_code == 200, sent.text
    if sent.json()["work_order"]["approval_status"] == "approved":
        return sent.json()
    res = tenant.post("/api/erp/work-orders/%d/decide" % wo_id, json={"decision": "approve", "note": note})
    assert res.status_code == 200, res.text
    return res.json()


def budget_all(tenant, job_id, per_unit=10_000_000, skip=()):
    """Budget every priced BOQ line of a project (labour at `per_unit`, far above any test's contractor rate), so a work
    order on it can be sent: an order on a live BOQ project is sent only once the whole BOQ is budgeted. `skip` leaves
    the named BOQ keys alone, for a test that budgets (or leaves unbudgeted) its own line itself."""
    rows = tenant.get("/api/jobs/%d/budget" % job_id).json().get("rows", [])
    for r in rows:
        if r["key"] in skip:
            continue
        res = tenant.put("/api/jobs/%d/budget/lines/%s" % (job_id, r["key"]), json={"items": [
            {"kind": "LABOUR", "description": "Labour", "uom": "unit", "coefficient": 1, "rate": per_unit}]})
        assert res.status_code == 200, res.text
