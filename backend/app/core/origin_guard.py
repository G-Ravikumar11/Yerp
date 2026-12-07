"""A change asked for by another website is refused.

The session cookie goes with every request to this server, including one a page on another site makes with the signed-in
person's browser (the phone app needs the cookie to be SameSite=None, so the browser's own default protection is off there).
Every browser puts an Origin on such a request, so a change (POST, PUT, PATCH, DELETE) whose Origin is not this site, the
phone app, or an origin listed in CORS_ORIGINS is turned away. A request with no Origin (the office biometric program, a
script, the server's own checks) is not a browser acting for a signed-in person and is left alone, as are the public forms that
other sites may post to.
"""
from urllib.parse import urlsplit

from app.core.config import CORS_ORIGINS, COOKIE_SECURE

# Local development serves the page from another port than the server; the check is for the real, secure-cookie site.
ENFORCE = COOKIE_SECURE
APP_ORIGINS = {"capacitor://localhost", "https://localhost", "ionic://localhost"}
CHANGING = ("POST", "PUT", "PATCH", "DELETE")
# Forms a company puts on its own website: no sign-in is involved, so another site posting to them is the point.
OPEN_PREFIXES = ("/api/public/", "/api/recruitment/form/")


def foreign_change(method, path, headers) -> bool:
    """True when this is a change a browser is making from a page that is not ours."""
    if not ENFORCE or method.upper() not in CHANGING or not path.startswith("/api/"):
        return False
    if any(path.startswith(p) for p in OPEN_PREFIXES):
        return False
    origin = (headers.get("origin") or "").strip().lower()
    if not origin:
        return False
    if origin in APP_ORIGINS or origin in {o.lower().rstrip("/") for o in CORS_ORIGINS}:
        return False
    host = (headers.get("x-forwarded-host") or headers.get("host") or "").split(",")[0].strip().lower()
    try:
        return urlsplit(origin).hostname != host.split(":")[0]
    except ValueError:
        return True
