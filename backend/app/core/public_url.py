"""The address every link that leaves Y ERP is written with: emails, WhatsApp text, supplier and partner links, payment
return pages, the biometric set-up and the website's own search-engine files.

One setting, APP_BASE_URL, and the company's own domain when it is not set. Never the address a request happened to come
in on: behind Railway that is yerp-production.up.railway.app, and a link written from it sends people to the wrong place.
The local demo sets APP_BASE_URL to its own localhost address, so its links stay on the laptop.
"""
import os

DEFAULT_ORIGIN = "https://yalavartiinfra.com"


def public_origin() -> str:
    """https://yalavartiinfra.com, or whatever APP_BASE_URL says; never with a trailing slash."""
    return ((os.getenv("APP_BASE_URL") or "").strip() or DEFAULT_ORIGIN).rstrip("/")


def public_url(path: str = "") -> str:
    """The full address of a path on the site: public_url("/next/login") -> https://yalavartiinfra.com/next/login."""
    if not path:
        return public_origin()
    return public_origin() + (path if path.startswith("/") else "/" + path)
