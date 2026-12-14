"""The auth endpoints."""
import os
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from sqlalchemy import func as sqlfunc
from sqlalchemy.orm import Session

from app import models
from app.core import identity as identity_core, login_guard, passwords
from app.db import get_db, get_read_db

from app.constants.common import ALLOW_SELF_REGISTRATION, GMAIL_SCOPES, GOOGLE_SIGNIN_SCOPES
from app.core.audit import log_audit, log_login
from app.core import app_limits
from app.core.permissions import is_no_access
from app.core.auth import current_role, end_every_session, get_client_user, set_session_lifetime
from app.core.auth import require_items_access
from app.core.config import LOGIN_PER_MINUTE, logger
from app.core.notifications import default_from_email, send_email_background
from app.core.oauth import oauth
from app.core.security import (
    RESET_TOKEN_TTL_MINUTES,
    hash_password,
    issue_reset_token,
    rate_limiter,
    upgrade_password_hash,
    validate_password_strength,
    verify_password,
)
from app.schemas.auth import (
    ClientLogin,
    ClientOnboard,
    ClientRegister,
    ForgotPasswordIn,
    LogoUpdate,
    ResetPasswordIn,
)
from app.services.employee_portal import stop_the_clock
from app.services.auth import (
    find_valid_reset,
    reset_email_bodies,
    superadmin_google_emails,
    yahoo_configured,
)
from app.services.partner_portal import _portal_signed_in
from app.services.subcontract_billing import portal_party


router = APIRouter()


@router.get("/api/captcha")
def captcha(request: Request):
    """The check a sign-in page shows when it has been asked for one: Turnstile's site key, or a picture of letters
    with the token to send back beside the answer. Rate limited like the sign-ins it guards."""
    if rate_limiter.is_rate_limited("captcha:" + login_guard.client_ip(request), max_requests=30, window=300):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    return login_guard.challenge()


@router.post("/api/client/register")
def client_register(body: ClientRegister, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if rate_limiter.is_rate_limited(f"register:{ip}", max_requests=5, window=300):
        raise HTTPException(status_code=429, detail="Too many registration attempts. Try again later.")
    login_guard.guard(request, "", login_guard.body_of(body))

    # This install belongs to one business. Registration exists to create that
    # business once; left open afterwards, anybody who finds the address can
    # sign themselves up on the same database and appear in the same admin
    # panel. Staff are added by the owner, with a role, not by registering.
    if not ALLOW_SELF_REGISTRATION and db.query(models.DBClient).count():
        raise HTTPException(
            status_code=403,
            detail="This system is already set up. Ask the Master to add you as "
                   "an employee - staff sign in with the account they are given, "
                   "not by registering.")

    validate_password_strength(body.password)
    email = (body.email or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Email is required")
    existing = db.query(models.DBClient).filter(sqlfunc.lower(models.DBClient.email) == email).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered")
    client = models.DBClient(
        email=email,
        password_hash=hash_password(body.password),
        company_name=body.company_name,
        contact_name=body.contact_name,
    )
    db.add(client)
    db.commit()
    db.refresh(client)
    return {"message": "Account created", "client_id": client.id}


@router.post("/api/client/login")
def client_login(body: ClientLogin, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if rate_limiter.is_rate_limited(f"login:{ip}", max_requests=LOGIN_PER_MINUTE, window=60):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
    # Emails are not case-sensitive and a stray space from a paste or autofill is not part of one.
    email = (body.email or "").strip().lower()
    client = db.query(models.DBClient).filter(sqlfunc.lower(models.DBClient.email) == email).first()
    # The company's Master is never locked out - otherwise anybody who knew their email could keep them out.
    login_guard.guard(request, email, login_guard.body_of(body), lockable=client is None)
    if client and verify_password(body.password, client.password_hash):
        upgrade_password_hash(client, "password_hash", body.password)
    if not client or not verify_password(body.password, client.password_hash):
        # Not the account owner - it may be one of their colleagues.
        member = db.query(models.DBTeamMember).filter(
            sqlfunc.lower(models.DBTeamMember.email) == email
        ).first()
        if (member and member.is_active and member.password_hash
                and verify_password(body.password, member.password_hash)):
            upgrade_password_hash(member, "password_hash", body.password)
            owner = db.query(models.DBClient).filter(
                models.DBClient.id == member.client_id).first()
            if not owner or not owner.is_active:
                raise HTTPException(status_code=403, detail="Account disabled")
            request.session.pop("employee_id", None)
            request.session.pop("employee_client_id", None)
            request.session.pop("portal_user_id", None)
            request.session["client_id"] = owner.id
            request.session["member_id"] = member.id
            set_session_lifetime(request, body.remember_me, body.channel)
            member.last_login = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            log_login(db, owner.id, member.email, "member", "password", request, "success")
            login_guard.succeeded(request, email)
            db.commit()
            return {"message": "Logged in", "is_onboarded": owner.is_onboarded,
                    "company_name": owner.company_name, "role": member.role}
        log_login(db, None, body.email, "client", "password", request, "failed")
        if client or member:
            # A wrong password on a real account. An email that is nobody's here is not counted: the sign-in page
            # tries the staff door next, and that door counts it if it is nobody's there either.
            login_guard.failed(request, email, db, client.id if client else member.client_id)
        # For the error log: a wrong password on a known account is filed under its company. An email that is no
        # owner's or colleague's is not a failure here - the sign-in page tries the staff sign-in next.
        request.state.error_who = email
        request.state.error_client_id = client.id if client else (member.client_id if member else None)
        request.state.error_skip = not client and not member
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if not client.is_active:
        log_login(db, client.id, body.email, "client", "password", request, "disabled")
        request.state.error_who, request.state.error_client_id = email, client.id
        raise HTTPException(status_code=403, detail="Account disabled")
    request.session.pop("employee_id", None)
    request.session.pop("employee_client_id", None)
    request.session.pop("portal_user_id", None)
    request.session["client_id"] = client.id
    request.session.pop("member_id", None)
    set_session_lifetime(request, body.remember_me, body.channel)
    log_login(db, client.id, body.email, "client", "password", request, "success")
    login_guard.succeeded(request, email)
    return {"message": "Logged in", "is_onboarded": client.is_onboarded, "company_name": client.company_name}


@router.post("/api/client/logout")
def client_logout(request: Request, db: Session = Depends(get_db)):
    # This ends every sign-in the browser holds, a member of staff's included, so their clock stops with it.
    if stop_the_clock(db, request.session.get("employee_id"), request.session.get("employee_client_id")):
        db.commit()
    end_every_session(request)
    return {"message": "Logged out"}


@router.get("/api/client/me")
def client_me(request: Request, db: Session = Depends(get_read_db)):
    client = get_client_user(request, db)
    return {
        "id": client.id,
        "email": client.email,
        "company_name": client.company_name,
        "contact_name": client.contact_name,
        "phone_number": client.phone_number,
        "logo_url": identity_core.logo_link(client.id, client.logo_url),
        "address": client.address,
        "website": client.website,
        "abn": client.abn,
        "industry": client.industry,
        "is_onboarded": client.is_onboarded,
        "created_at": client.created_at,
        # The account holder or a colleague: the screens show the Master's controls only to the former.
        "role": current_role(request, db),
        # Where this session signed in, and which app rights apply to it (the screens match the server's limits).
        **app_limits.summary(request, app_limits.account_rights(current_role(request, db)),
                             app_limits.free_account(current_role(request, db))),
    }


@router.post("/api/client/onboard")
def client_onboard(body: ClientOnboard, request: Request, db: Session = Depends(get_db)):
    client = get_client_user(request, db)
    client.company_name = body.company_name or client.company_name
    client.contact_name = body.contact_name or client.contact_name
    client.phone_number = body.phone_number or client.phone_number
    client.address = body.address or client.address
    client.website = body.website or client.website
    client.abn = body.abn or client.abn
    client.industry = body.industry or client.industry
    if body.logo_url and not identity_core.is_logo_link(body.logo_url):
        client.logo_url = body.logo_url
    client.is_onboarded = True
    db.commit()
    return {"message": "Onboarding complete"}


@router.post("/api/client/logo")
def upload_logo(request: Request, db: Session = Depends(get_db)):

    client = require_items_access(request, db, 'settings.company')
    return {"logo_url": client.logo_url or ""}


@router.get("/api/client/logo")
def get_logo(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, 'settings.company')
    return {"logo_url": client.logo_url or ""}


@router.put("/api/client/logo")
def save_logo(body: LogoUpdate, request: Request, db: Session = Depends(get_db)):
    client = require_items_access(request, db, 'settings.company')
    if not identity_core.is_logo_link(body.logo_url):      # the link to the logo already kept is not a new one
        client.logo_url = body.logo_url
    db.commit()
    return {"message": "Logo saved"}


@router.get("/api/auth/login")
async def login(request: Request, role: str = "client", portal: str = None):
    request.session['oauth_role'] = role
    if portal:
        request.session['oauth_portal'] = portal
    # GOOGLE_REDIRECT_URI is sent exactly as written: the address registered on the Google client (a laptop behind the
    # dev proxy, say). Without it the address is worked out from the request, as on the live site.
    redirect_uri = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip() or str(request.url_for('auth_callback'))
    if redirect_uri.startswith('http://') and 'localhost' not in redirect_uri:
        redirect_uri = redirect_uri.replace('http://', 'https://', 1)
    # Connecting Gmail asks only to send mail (GMAIL_SCOPES). The platform console's sign-in asks only who somebody is,
    # since it is their email that says whether they are an admin.
    scope = GOOGLE_SIGNIN_SCOPES if role == "superadmin" else " ".join(GMAIL_SCOPES)
    return await oauth.google.authorize_redirect(request, redirect_uri, scope=scope, access_type='offline', prompt='consent')


@router.get("/api/auth/callback")
async def auth_callback(request: Request, db: Session = Depends(get_db)):
    """Back from Google with permission to send mail as the company.

    It attaches that Gmail to the company already signed in, and nothing else: it never signs anybody in as
    somebody else and never creates an account. (It used to create a new company for any Google address it
    did not know, which let anyone with a Gmail account into the system.) Signing in with Google is
    /api/auth/google/start."""
    try:
        token = await oauth.google.authorize_access_token(request)
    except Exception as e:
        logger.error("Google token exchange failed: %s", type(e).__name__)
        return RedirectResponse(url="/next/login?error=auth_failed")
    user = token.get('userinfo') or {}
    refresh_token = token.get('refresh_token')
    oauth_role = request.session.pop('oauth_role', 'client')
    oauth_portal = request.session.pop('oauth_portal', 'invoicing')
    target_dashboard = ("/next/people/employees" if oauth_portal == "hr"
                        else "/next/settings?gmail=connected" if oauth_portal == "settings" else "/next/")
    google_email = (user.get('email') or '').strip().lower()
    verified = user.get("email_verified") is not False

    if oauth_role == 'superadmin':
        sa_user = db.query(models.DBSuperAdmin).filter(
            sqlfunc.lower(models.DBSuperAdmin.email) == google_email).first() \
            if google_email and verified and google_email in superadmin_google_emails() else None
        if sa_user:
            request.session['superadmin_id'] = sa_user.id
            log_login(db, None, google_email, "superadmin", "google", request, "success")
            return RedirectResponse(url="/next/superadmin")
        log_login(db, None, google_email or "superadmin", "superadmin", "google", request, "failed")
        return RedirectResponse(url="/next/superadmin/login?error=not_admin")

    client_id = request.session.get("client_id")
    if not client_id or not db.query(models.DBClient).filter(models.DBClient.id == client_id).first():
        return RedirectResponse(url="/next/login?error=gmail_sign_in_first")
    # Which mailbox the company's mail goes out from is the Master's decision, not a colleague's.
    if request.session.get("member_id"):
        return RedirectResponse(url="/next/settings?gmail=master_only")
    # Who the Gmail belongs to, for the screen that says which address mail goes out from. Never the tokens:
    # the session lives in a cookie, and a cookie is no place for the key to somebody's mailbox.
    request.session['user'] = {"email": google_email, "name": user.get("name", "")}
    if refresh_token:
        try:
            setting = db.query(models.DBSettings).filter(
                models.DBSettings.key == "GOOGLE_REFRESH_TOKEN",
                models.DBSettings.client_id == client_id
            ).first()
            if not setting:
                db.add(models.DBSettings(key="GOOGLE_REFRESH_TOKEN", value=refresh_token, client_id=client_id))
            else:
                setting.value = refresh_token
            log_audit(db, client_id, "gmail_connected", "client", client_id, google_email, "", request)
            db.commit()
        except Exception as e:
            logger.error("Failed to save the Gmail connection: %s", type(e).__name__)
    return RedirectResponse(url=target_dashboard)


@router.get("/api/auth/google/status")
def google_status():
    """Whether a Google sign-in button should be offered: never now - Yahoo has taken its place. (An older page still asks.)"""
    return {"configured": False}


# Sign in with Google has been retired in favour of Yahoo (and email and password). The Google client stays: it is what
# connects Gmail for sending mail (/api/auth/login, /api/auth/callback). An old link or bookmark to the Google sign-in,
# or Google coming back to it, lands on the sign-in page with a message saying so.
@router.get("/api/auth/google/start")
@router.get("/api/auth/google/callback", name="google_signin_callback")
def google_signin_retired(request: Request, who: str = ""):
    page = "/next/portal" if who == "portal" or request.session.pop("google_for", "") == "portal" else "/next/login"
    return RedirectResponse(page + "?error=google_retired")


def _sign_in_with_identity(request: Request, db: Session, info: dict, provider: str):
    """Sign in whoever the identity provider says this is, if the address belongs to an account here.

    Shared by Google and Yahoo: only the provider's name differs, in the log and in the error codes."""
    portal = request.session.pop("google_for", "") == "portal"
    page = "/next/portal" if portal else "/next/login"
    email = (info.get("email") or "").strip().lower()
    if not email:
        return RedirectResponse(page + f"?error={provider}_no_email")
    if info.get("email_verified") is False:
        return RedirectResponse(page + f"?error={provider}_unverified")

    target = request.session.pop("google_next", "/next/")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if portal:
        u = db.query(models.DBPortalUser).filter(sqlfunc.lower(models.DBPortalUser.email) == email,
                                                 models.DBPortalUser.is_active.is_(True)).first()
        if not u:
            log_login(db, None, email, "partner", provider, request, status="failed")
            db.commit()
            return RedirectResponse(f"/next/portal?error={provider}_unknown")
        client = db.query(models.DBClient).filter(models.DBClient.id == u.client_id).first()
        party, _ = portal_party(db, u.client_id, u.party_type, u.party_id)
        if not client or not client.is_active or not party or party.is_active is False:
            return RedirectResponse("/next/portal?error=account_disabled")
        _portal_signed_in(request, db, u, method=provider)
        return RedirectResponse("/next/portal")

    client = db.query(models.DBClient).filter(
        sqlfunc.lower(models.DBClient.email) == email).first()
    if client:
        if not client.is_active:
            return RedirectResponse("/next/login?error=account_disabled")
        request.session.pop("employee_id", None)
        request.session.pop("employee_client_id", None)
        request.session.pop("portal_user_id", None)
        request.session.pop("member_id", None)
        request.session["client_id"] = client.id
        log_login(db, client.id, email, "client", provider, request)
        return RedirectResponse(target if client.is_onboarded else "/next/onboard")

    # A colleague on the Master's team: signing in with the Google account their invite went to is as good as
    # accepting it.
    member = db.query(models.DBTeamMember).filter(
        sqlfunc.lower(models.DBTeamMember.email) == email, models.DBTeamMember.is_active.is_(True)).first()
    if member:
        owner = db.query(models.DBClient).filter(models.DBClient.id == member.client_id).first()
        if not owner or not owner.is_active:
            return RedirectResponse("/next/login?error=account_disabled")
        for k in ("employee_id", "employee_client_id", "portal_user_id"):
            request.session.pop(k, None)
        request.session["client_id"] = owner.id
        request.session["member_id"] = member.id
        member.accepted_at = member.accepted_at or now
        member.last_login = now
        log_login(db, owner.id, member.email, "member", provider, request, "success")
        db.commit()
        return RedirectResponse(target)

    # Yahoo signs staff in by the address the organisation issued them, never by their personal one.
    emp_col = models.DBEmployee.org_email if provider == "yahoo" else models.DBEmployee.email
    emp = db.query(models.DBEmployee).filter(sqlfunc.lower(emp_col) == email).first()
    if emp and emp.status != "terminated" and not is_no_access(emp):
        request.session.pop("client_id", None)
        request.session.pop("member_id", None)
        request.session.pop("portal_user_id", None)
        request.session["employee_id"] = emp.id
        request.session["employee_client_id"] = emp.client_id
        log_login(db, emp.client_id, email, "employee", provider, request)
        return RedirectResponse(target)

    # Deliberately no account creation. On a system where HR issues the
    # addresses, anyone with a Google account could otherwise let themselves
    # in and land in a tenancy they have nothing to do with.
    log_login(db, None, email, provider, provider, request, status="failed")
    return RedirectResponse(f"/next/login?error={provider}_unknown")


@router.get("/api/auth/yahoo/status")
def yahoo_status():
    """Whether the Yahoo button should be offered at all."""
    return {"configured": yahoo_configured()}


@router.get("/api/auth/yahoo/start")
async def yahoo_signin_start(request: Request, next: str = "/next/", who: str = ""):
    if not yahoo_configured():
        return RedirectResponse("/next/login?error=yahoo_unconfigured")
    request.session["google_next"] = next if next.startswith("/") and not next.startswith("//") else "/next/"
    request.session["google_for"] = "portal" if who == "portal" else ""
    # YAHOO_REDIRECT_URI is sent exactly as written: the address registered on the Yahoo app (an https tunnel on a
    # laptop, say). Without it the address is worked out from the request, as on the live site.
    redirect_uri = (os.getenv("YAHOO_REDIRECT_URI") or "").strip() or str(request.url_for("yahoo_signin_callback"))
    if redirect_uri.startswith("http://") and "localhost" not in redirect_uri:
        redirect_uri = redirect_uri.replace("http://", "https://", 1)
    return await oauth.yahoo.authorize_redirect(request, redirect_uri)


@router.get("/api/auth/yahoo/callback", name="yahoo_signin_callback")
async def yahoo_signin_callback(request: Request, db: Session = Depends(get_db)):
    """Back from Yahoo: the same account matching as before, and no account creation."""
    page = "/next/portal" if request.session.get("google_for", "") == "portal" else "/next/login"
    if request.query_params.get("error"):
        # Cancelled at Yahoo's page, or consent refused.
        request.session.pop("google_for", None)
        denied = request.query_params.get("error") in ("access_denied", "consent_required", "login_required")
        return RedirectResponse(page + ("?error=yahoo_denied" if denied else "?error=yahoo_failed"))
    try:
        token = await oauth.yahoo.authorize_access_token(request)
    except Exception as exc:
        request.session.pop("google_for", None)
        # Only the kind of failure is logged: never the code, the token or what came back with them.
        name, text = type(exc).__name__, str(exc).lower()
        if name == "MismatchingStateError" or "state" in text:
            return RedirectResponse(page + "?error=yahoo_state")       # not a sign-in this browser started
        if "invalid_grant" in text:
            return RedirectResponse(page + "?error=yahoo_expired")     # the code was used already or has run out
        logger.error("Yahoo sign-in failed at the token exchange: %s", name)
        return RedirectResponse(page + "?error=yahoo_failed")
    info = token.get("userinfo")
    if not info:
        try:
            info = await oauth.yahoo.userinfo(token=token)
        except Exception:
            logger.error("Yahoo userinfo request failed")
            info = {}
    return _sign_in_with_identity(request, db, dict(info or {}), "yahoo")


@router.get("/api/auth/me")
def get_current_user(request: Request, db: Session = Depends(get_read_db)):
    user = request.session.get('user')
    client_id = request.session.get('client_id')
    if user:
        return {"user": user}
    if client_id:
        client = db.query(models.DBClient).filter(models.DBClient.id == client_id).first()
        if client:
            return {"user": {"email": client.email, "name": client.contact_name or client.company_name}}
    return JSONResponse(status_code=401, content={"error": "Not authenticated"})


@router.get("/api/auth/logout")
def logout(request: Request, db: Session = Depends(get_db)):
    if stop_the_clock(db, request.session.get("employee_id"), request.session.get("employee_client_id")):
        db.commit()
    request.session.clear()
    return RedirectResponse(url="/")


@router.post("/api/client/forgot-password")
def forgot_password(body: ForgotPasswordIn, background_tasks: BackgroundTasks,
                    request: Request, db: Session = Depends(get_db)):
    """Send a reset link.

    The reply is the same whether or not the address has an account. Saying
    "no such account" would turn this into a way to find out who banks here.
    """
    ip = request.client.host if request.client else "unknown"
    if rate_limiter.is_rate_limited(f"forgot:{ip}", max_requests=5, window=300):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")
    # Always a CAPTCHA here: a form that sends email to any address is a way to flood somebody's inbox.
    login_guard.guard(request, "", login_guard.body_of(body), always=True)

    generic = {"message": "If that email has an account, a reset link is on its way."}
    email = (body.email or "").strip().lower()
    if not email:
        return generic

    client = db.query(models.DBClient).filter(
        sqlfunc.lower(models.DBClient.email) == email).first()
    if not client or not client.is_active:
        return generic

    token = issue_reset_token(db, "client", client.id, ip)
    log_login(db, client.id, client.email, "client", "password_reset_requested",
              request, "requested")
    db.commit()

    from app.core.public_url import public_url
    link = public_url(f"/next/reset-password?token={token}")
    company = client.company_name or "your account"
    from_email = default_from_email()

    text_body, html_body = reset_email_bodies(link, company, RESET_TOKEN_TTL_MINUTES)

    background_tasks.add_task(
        send_email_background, client.email, "Reset your password",
        text_body, f"Y ERP <{from_email}>", html_body, None, "", "",
        client_id=client.id,
    )
    return generic


@router.get("/api/client/reset-password")
def check_reset_token(token: str = "", db: Session = Depends(get_read_db)):
    """So the page can say the link is dead before someone types a new password."""
    return {"valid": find_valid_reset(db, token) is not None}


@router.post("/api/client/reset-password")
def reset_password(body: ResetPasswordIn, request: Request, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    if rate_limiter.is_rate_limited(f"reset:{ip}", max_requests=10, window=300):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again later.")

    row = find_valid_reset(db, body.token)
    if not row:
        raise HTTPException(status_code=400, detail="That reset link is invalid or has expired")
    validate_password_strength(body.password)

    if row.user_type == "member":
        subject = db.query(models.DBTeamMember).filter(
            models.DBTeamMember.id == row.member_id).first()
        if not subject or not subject.is_active:
            raise HTTPException(status_code=400,
                                detail="That link is invalid or has expired")
        subject.password_hash = hash_password(body.password)
        # Setting a password is how an invite is accepted.
        if not subject.accepted_at:
            subject.accepted_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        client_id, who = subject.client_id, subject.email
    elif row.user_type == "employee":
        subject = db.query(models.DBEmployee).filter(
            models.DBEmployee.id == row.employee_id).first()
        if not subject or subject.status == "terminated":
            raise HTTPException(status_code=400,
                                detail="That reset link is invalid or has expired")
        subject.password_hash = passwords.hash_password(body.password)
        client_id, who = subject.client_id, subject.email
    else:
        subject = db.query(models.DBClient).filter(
            models.DBClient.id == row.client_id).first()
        if not subject:
            raise HTTPException(status_code=400,
                                detail="That reset link is invalid or has expired")
        subject.password_hash = hash_password(body.password)
        client_id, who = subject.id, subject.email

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    row.used_at = now
    # Spend every other outstanding link for the same account as well.
    spent = db.query(models.DBPasswordReset).filter(
        models.DBPasswordReset.user_type == row.user_type,
        models.DBPasswordReset.used_at == "",
    )
    spent_column, spent_value = {
        "client": (models.DBPasswordReset.client_id, row.client_id),
        "employee": (models.DBPasswordReset.employee_id, row.employee_id),
        "member": (models.DBPasswordReset.member_id, row.member_id),
    }[row.user_type]
    spent = spent.filter(spent_column == spent_value)
    spent.update({"used_at": now}, synchronize_session=False)

    log_login(db, client_id, who, row.user_type, "password_reset", request, "success")
    log_audit(db, client_id, "password_reset", row.user_type,
              row.employee_id or row.client_id, who, "", request)
    db.commit()
    # A new password, proved by the emailed link: whatever was counted against the account no longer stands.
    login_guard.clear_account(who)
    return {"message": "Password updated. You can sign in now."}
