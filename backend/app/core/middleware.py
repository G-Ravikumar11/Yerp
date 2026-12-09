"""Request limits, idempotency, security headers and timing, in the order they wrap a request."""
import asyncio
import secrets
import contextvars
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta

import itsdangerous
from fastapi import HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from sqlalchemy import event as sa_event
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from app import models
from app.db import engine, SessionLocal

from app.core.application import app
from app.core.auth import WRITE_METHODS
from app.core import origin_guard
from app.core.cache import _WRITE_VERSION
from app.core.config import (
    CLIENT_RESET,
    current_build,
    BODY_LIMIT_APPLICATION,
    BODY_LIMIT_DEFAULT,
    BODY_LIMIT_FORMS,
    CORS_ORIGINS,
    COOKIE_SECURE,
    REMEMBER_MAX_AGE,
    SESSION_MAX_AGE,
    SESSION_SAMESITE,
    SECRET_KEY,
    SLOW_REQUEST_MS,
    SMALL_FORM_PATHS,
    logger,
)


class SessionExpiryMiddleware:
    """Innermost: enforces the session's own `exp` (set at sign-in; stamped on first sight for older sessions)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        session = scope.get("session") if scope["type"] in ("http", "websocket") else None
        if session:
            now = int(time.time())
            if session.get("exp") and session["exp"] < now:
                session.clear()
            elif "exp" not in session:
                session["exp"] = now + SESSION_MAX_AGE
        await self.app(scope, receive, send)


class AttendanceOnlyMiddleware:
    """Innermost: somebody kept for attendance only (signed in on the phone app, see core/permissions.py) reaches the clock
    and their phone and nothing else - many staff routes read the session themselves rather than through
    get_employee_user, so the line is drawn here, for all of them at once."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        session = scope.get("session") if scope["type"] == "http" else None
        path = scope.get("path", "")
        if session and session.get("attendance_only") and session.get("employee_id") and path.startswith("/api/"):
            from app.core.permissions import ATTENDANCE_ONLY_REFUSAL, ATTENDANCE_ONLY_WEB, attendance_only_allows
            refusal = None
            if session.get("channel") != "app":
                refusal = ATTENDANCE_ONLY_WEB if path != "/api/employee/auth/logout" else None
            elif not attendance_only_allows(path):
                refusal = ATTENDANCE_ONLY_REFUSAL
            if refusal:
                await JSONResponse({"detail": refusal, "code": "YE-ACCESS-01"}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class _ClockSafeSigner(itsdangerous.TimestampSigner):
    """The session cookie's signer, untroubled by a clock put back a little.

    The cookie carries the second it was signed, and itsdangerous takes one signed "in the future" as expired. When
    the clock is stepped back (Windows did it by 2 s mid-run; a server's time sync can too), a cookie signed just
    before the step was refused and the person was signed out between two clicks. A stamp up to CLOCK_STEP ahead of
    the clock is taken as now; anything older than its lifetime is refused as before."""

    CLOCK_STEP = 300

    def unsign(self, value, max_age=None, return_timestamp=False):
        try:
            return super().unsign(value, max_age=max_age, return_timestamp=return_timestamp)
        except itsdangerous.SignatureExpired as e:
            ahead = e.date_signed.timestamp() - time.time() if e.date_signed else -1
            if 0 < ahead <= self.CLOCK_STEP:
                return super().unsign(value, max_age=None, return_timestamp=return_timestamp)
            raise


class ClockSafeSessionMiddleware(SessionMiddleware):
    def __init__(self, app, secret_key, **kwargs):
        super().__init__(app, secret_key, **kwargs)
        self.signer = _ClockSafeSigner(str(secret_key))


class SessionCookieLifetimeMiddleware:
    """Outside SessionMiddleware: sets the cookie's Max-Age per sign-in. Remember me gets a persistent cookie; a
    sign-in without it gets none, so the browser drops it on close. (The signature check allows the longest
    lifetime; `exp` above is what actually limits a shorter one.)"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def wrapped(message):
            session = scope.get("session")
            if message["type"] == "http.response.start" and session:
                remember = session.get("remember")
                headers = []
                for k, v in message["headers"]:
                    if k.lower() == b"set-cookie" and v.startswith(b"session=") and not v.startswith(b"session=null"):
                        text = re.sub(r";\s*Max-Age=\d+", "", v.decode("latin-1"), flags=re.I)
                        if remember is True:
                            text += f"; Max-Age={REMEMBER_MAX_AGE}"
                        elif remember is None:
                            text += f"; Max-Age={SESSION_MAX_AGE}"
                        v = text.encode("latin-1")
                    headers.append((k, v))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, wrapped)


app.add_middleware(AttendanceOnlyMiddleware)
app.add_middleware(SessionExpiryMiddleware)
app.add_middleware(
    ClockSafeSessionMiddleware,
    secret_key=SECRET_KEY,
    same_site=SESSION_SAMESITE,
    https_only=COOKIE_SECURE,
    max_age=REMEMBER_MAX_AGE,
)
app.add_middleware(SessionCookieLifetimeMiddleware)

app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)


def body_limit_for(path):
    if path in SMALL_FORM_PATHS:
        return BODY_LIMIT_FORMS
    if path.startswith("/api/recruitment/form/"):
        return BODY_LIMIT_APPLICATION
    return BODY_LIMIT_DEFAULT


class BodyLimitMiddleware:
    """Refuses a request body over its limit - from its declared length, or as it streams in."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in ("GET", "HEAD", "OPTIONS"):
            return await self.app(scope, receive, send)
        limit = body_limit_for(scope["path"])
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await JSONResponse(status_code=413, content={"detail": "That is too large to send.", "code": "YE-FILE-01", "ref": secrets.token_hex(4).upper()})(scope, receive, send)
            return
        seen = [0]

        async def counted():
            message = await receive()
            if message["type"] == "http.request":
                seen[0] += len(message.get("body", b""))
                if seen[0] > limit:
                    raise HTTPException(status_code=413, detail="That is too large to send.")
            return message

        await self.app(scope, counted, send)


app.add_middleware(BodyLimitMiddleware)

_IDEM_LOCKS = {}


@app.middleware("http")
async def foreign_origin_middleware(request: Request, call_next):
    """A change asked for by a page on another website is refused (app/core/origin_guard.py)."""
    if origin_guard.foreign_change(request.method, request.url.path, request.headers):
        return JSONResponse({"detail": "This request came from another website and was refused."}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def idempotency_middleware(request: Request, call_next):
    """A change that carries an Idempotency-Key is made once: sent again with the same key - because the answer
    never reached the phone, and the app kept it to send later - it is answered with the first answer."""
    key = (request.headers.get("idempotency-key") or "").strip()[:80]
    if not key or request.method not in WRITE_METHODS or not request.url.path.startswith("/api/"):
        return await call_next(request)
    scope = "%s %s" % (request.method, request.url.path)
    lock = _IDEM_LOCKS.setdefault(key, asyncio.Lock())
    try:
        async with lock:
            with SessionLocal() as db:
                hit = db.query(models.DBIdempotency).filter(
                    models.DBIdempotency.key == key, models.DBIdempotency.scope == scope).first()
                if hit:
                    return Response(content=hit.body or b"", status_code=hit.status,
                                    headers=dict(json.loads(hit.headers or "{}"), **{"Idempotent-Replay": "true"}))
            response = await call_next(request)
            if not 200 <= response.status_code < 300:
                return response
            body = b"".join([chunk async for chunk in response.body_iterator])
            headers = {k: v for k, v in response.headers.items() if k.lower() in ("content-type", "content-encoding")}
            if len(body) <= 2_000_000:
                try:
                    with SessionLocal() as db:
                        db.query(models.DBIdempotency).filter(models.DBIdempotency.created_at < (
                            datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")).delete()
                        db.add(models.DBIdempotency(key=key, scope=scope, status=response.status_code,
                                                    headers=json.dumps(headers), body=body))
                        db.commit()
                except Exception:
                    logger.exception("Could not keep the answer to a repeatable request")
            return Response(content=body, status_code=response.status_code, headers=headers)
    finally:
        if len(_IDEM_LOCKS) > 2000:
            _IDEM_LOCKS.clear()


# How long each request spends in the database and how many trips it makes. A screen that is slow on the hosted
# database is nearly always one making a trip per row; this names it in the logs (and in the browser's Network
# tab, as Server-Timing) instead of leaving it to be guessed at.
REQUEST_DB = contextvars.ContextVar("request_db", default=None)


@sa_event.listens_for(engine, "before_cursor_execute")
def _db_trip_start(conn, cursor, statement, parameters, context, executemany):
    conn.info.setdefault("trip_started", []).append(time.perf_counter())


@sa_event.listens_for(engine, "after_cursor_execute")
def _db_trip_end(conn, cursor, statement, parameters, context, executemany):
    started = conn.info.get("trip_started")
    took = time.perf_counter() - started.pop() if started else 0.0
    tally = REQUEST_DB.get()
    if tally is not None:
        tally[0] += 1
        tally[1] += took


_STABLE_NAME_FILES = (".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".svg", ".ico", ".woff", ".woff2")


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    # One address only: a passkey belongs to the exact address it was made on, so www.yalavartiinfra.com goes to yalavartiinfra.com.
    host = request.headers.get("host", "").split(":")[0].lower()
    if host.startswith("www.") and host[4:] == os.getenv("WEBAUTHN_RP_ID", "yalavartiinfra.com"):
        return RedirectResponse("https://%s%s" % (host[4:], request.url.path + ("?" + request.url.query if request.url.query else "")), status_code=308)
    tally = [0, 0.0]
    REQUEST_DB.set(tally)
    began = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        total_ms = (time.perf_counter() - began) * 1000
        response.headers["Server-Timing"] = 'db;dur=%.0f;desc="%d queries", app;dur=%.0f' % (
            tally[1] * 1000, tally[0], total_ms)
        if total_ms > SLOW_REQUEST_MS or tally[0] > 200:
            logger.warning("Slow %s %s: %.0f ms, %d database queries taking %.0f ms",
                           request.method, path, total_ms, tally[0], tally[1] * 1000)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        _WRITE_VERSION[0] += 1
    served_html = response.headers.get("content-type", "").startswith("text/html")
    if path.endswith(".html") or path == "/" or (path.startswith("/next") and served_html):
        # The app's own pages included: /next/ and every deep link under it are
        # answered with index.html though no ".html" is in the address. Without
        # this they carried no instruction at all, so a browser could keep a
        # copy that names script files a later deploy has since removed - a
        # blank app until the cache is cleared by hand.
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    elif path.startswith("/next/assets/"):
        # Named by a hash of their contents, so the name changes when they do.
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif path.startswith(("/next/", "/icons/")) and path.endswith(_STABLE_NAME_FILES):
        # Pictures and fonts that keep their name from one deploy to the next:
        # kept for an hour, then checked with the file's ETag (a 304, no body).
        response.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=86400"
    elif path.endswith((".js", ".css")):
        # Revalidate rather than trusting a cached copy. Versioned URLs cover
        # the normal case, but a browser holding an older script alongside a
        # fresh page produces a half-working app that no amount of reloading
        # fixes, and the person has no way to tell that is what they are
        # looking at. One conditional request is a cheap price for that.
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    if path.startswith("/api/"):
        # Which build is live, on every answer: an open app that sees a newer one loads it at the next change of screen
        # (frontend/src/lib/freshness.ts). Costs no extra request.
        build = current_build()
        if build:
            response.headers["X-App-Build"] = build
        if CLIENT_RESET:
            response.headers["X-Client-Reset"] = CLIENT_RESET
    if path.rstrip("/") == "/next/reset":
        # The page that starts a device clean also empties the browser's own HTTP cache for this site. Only the cache:
        # storage holds offline saves not yet sent, and cookies the sign-in; the page itself clears what is safe to.
        response.headers["Clear-Site-Data"] = '"cache"'
    response.headers["X-Content-Type-Options"] = "nosniff"
    # A PDF may be shown inside the app's own pages - so what is on screen is
    # the document that prints - but never framed by anybody else's site.
    # So may the company website, when Settings -> Website shows it as the preview of its draft (/?preview=1).
    framed = response.headers.get("content-type", "").startswith("application/pdf") or (
        path in ("/", "/next/site") and request.query_params.get("preview") == "1")
    response.headers["X-Frame-Options"] = "SAMEORIGIN" if framed else "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Only our own pages may frame ours (the PDF beside a bill), whatever an old browser makes of X-Frame-Options.
    response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
    # The camera (scanning, bill photos), location (attendance) and passkeys (the iPhone clock-in) for this site only; nothing else asked for.
    response.headers["Permissions-Policy"] = "camera=(self), geolocation=(self), microphone=(), payment=(), usb=(), publickey-credentials-create=(self), publickey-credentials-get=(self)"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# A FLOOD OF REQUESTS
#
# One address asking the API more than API_FLOOD_PER_MINUTE times a minute is not a person: the rest of that minute it
# is told to wait (429). Generous - a whole site office behind one connection, every screen open, does not come near
# it - so it only stops a script. 0 turns it off. Counted per real address (ClientAddressMiddleware runs first).
# Several hundred people work from a few offices and sites, each behind one public address, and a screen opens five to ten
# calls: 1,200 a minute stopped a site office of forty people, so the default is 6,000 (100 a second from one address).
class FloodMiddleware:
    def __init__(self, app):
        self.app = app
        self.windows = {}

    @staticmethod
    def limit():
        try:
            return int(os.getenv("API_FLOOD_PER_MINUTE", "6000"))
        except ValueError:
            return 6000

    async def __call__(self, scope, receive, send):
        limit = self.limit()
        if limit > 0 and scope["type"] == "http" and scope.get("path", "").startswith("/api/") \
                and scope.get("path") != "/api/health":
            ip = (scope.get("client") or ("unknown",))[0]
            minute = int(time.time() // 60)
            seen = self.windows.get(ip)
            if not seen or seen[0] != minute:
                if len(self.windows) > 50000:
                    self.windows = {k: v for k, v in self.windows.items() if v[0] == minute}
                seen = [minute, 0]
                self.windows[ip] = seen
            seen[1] += 1
            if seen[1] > limit:
                response = JSONResponse({"detail": "Too many requests from this connection. Wait a minute and try again.",
                                         "code": "YE-BUSY-01"}, status_code=429, headers={"Retry-After": "60"})
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


# HEAVY REQUESTS
#
# A PDF, an Excel export, a big report or an AI question takes seconds of the server, where an ordinary screen takes
# milliseconds. A few people pressing them again and again could slow everyone, and the per-address limit above is far
# too generous to notice (and counts a whole office together). These are counted for each signed-in person instead, by the
# who-is-signed-in part of their session cookie (the rest of it is only a renewed timestamp and signature), or by address when
# there is none: HEAVY_PER_MINUTE exports and documents, AI_PER_MINUTE AI requests.
# 0 turns a limit off. Kept in memory, so with several server processes each has its own count.
_FILE_ROUTE = re.compile(r"(\.pdf|\.xlsx|\.csv|/export|/print|/download)$|/(export|print)/")


def heavy_kind(path):
    """'ai', 'file' or '' for a path that is neither."""
    if path.startswith("/api/ai/"):
        return "" if path == "/api/ai/status" else "ai"
    if path.startswith("/api/") and _FILE_ROUTE.search(path):
        return "file"
    return ""


class HeavyMiddleware:
    LIMITS = {"file": ("HEAVY_PER_MINUTE", 30, "exports and documents"), "ai": ("AI_PER_MINUTE", 20, "AI requests")}

    def __init__(self, app):
        self.app = app
        self.windows = {}

    async def __call__(self, scope, receive, send):
        kind = heavy_kind(scope.get("path", "")) if scope["type"] == "http" and scope.get("method") in ("GET", "POST") else ""
        if kind:
            name, default, what = self.LIMITS[kind]
            try:
                limit = int(os.getenv(name, str(default)))
            except ValueError:
                limit = default
            if limit > 0:
                who = ""
                for k, v in scope.get("headers") or []:
                    if k == b"cookie":
                        m = re.search(rb"(?:^|;\s*)session=([^;.]+)", v)
                        who = hashlib.sha1(m.group(1)).hexdigest()[:16] if m else ""
                        break
                who = who or "ip:" + str((scope.get("client") or ("unknown",))[0])
                minute = int(time.time() // 60)
                key = (kind, who)
                seen = self.windows.get(key)
                if not seen or seen[0] != minute:
                    if len(self.windows) > 50000:
                        self.windows = {k: v for k, v in self.windows.items() if v[0] == minute}
                    seen = [minute, 0]
                    self.windows[key] = seen
                seen[1] += 1
                if seen[1] > limit:
                    response = JSONResponse({"detail": "Too many %s in a minute (the limit is %d). Wait a moment and try again." % (what, limit),
                                             "code": "YE-BUSY-01"}, status_code=429, headers={"Retry-After": "30"})
                    await response(scope, receive, send)
                    return
        await self.app(scope, receive, send)


from app.core.login_guard import ClientAddressMiddleware  # noqa: E402

# Added last, so they run first: the real address is put in place, then the flood is counted against it.
app.add_middleware(HeavyMiddleware)
app.add_middleware(FloodMiddleware)
app.add_middleware(ClientAddressMiddleware)

# Added after every other layer, so it is the outermost: a reply made by an inner layer - the idempotency one rebuilds
# the answer and keeps only its type, a replay never reaches the inner layers at all, the body limit and the flood
# guard answer for themselves - still carries the Access-Control headers. Without them the phone app's browser refuses
# to hand the answer over and reports a dropped connection, though the server did the work.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    # The phone app is another origin, so a header it adds is asked about first (the preflight) and refused if it is not listed:
    # the browser then reports an ordinary network failure, which the offline queue reads as "no signal". Idempotency-Key is sent
    # with every change that may be kept for later (stores/offline.ts), X-Base-Version with an edit sent from the queue.
    allow_headers=["Content-Type", "Authorization", "Idempotency-Key", "X-Base-Version"],
    # The installed phone app talks to the server from another origin; these are read by lib/freshness.ts.
    expose_headers=["X-App-Build", "X-Client-Reset"],
)
