"""Security helpers for AIDA: CSRF, headers and lightweight rate limiting.

Flask-Limiter is used when installed. A small in-process fallback keeps the
application runnable before dependencies are installed; for multi-worker
production deployments, install Flask-Limiter and use a shared storage backend.
"""
import os
import secrets
import time
from collections import defaultdict, deque
from functools import wraps

from flask import abort, request, session

try:
    from flask_limiter import Limiter
    from flask_limiter.util import get_remote_address
except ImportError:  # pragma: no cover - dependency is optional at source checkout
    Limiter = None
    get_remote_address = None

CSRF_SESSION_KEY = "_aida_csrf_token"
_RATE_EVENTS = defaultdict(deque)


def init_security(app):
    """Configure security defaults and install request/response protections."""
    app.config.setdefault("SESSION_COOKIE_HTTPONLY", True)
    app.config.setdefault("SESSION_COOKIE_SAMESITE", "Lax")
    app.config.setdefault(
        "SESSION_COOKIE_SECURE",
        os.getenv("COOKIE_SECURE", "0").strip().lower() in {"1", "true", "yes"},
    )
    app.config.setdefault("MAX_CONTENT_LENGTH", 10 * 1024 * 1024)

    if Limiter is not None:
        limiter = Limiter(
            key_func=get_remote_address,
            app=app,
            default_limits=[],
            storage_uri=os.getenv("RATELIMIT_STORAGE_URI", "memory://"),
            headers_enabled=True,
        )
        app.extensions["aida_limiter"] = limiter

    @app.before_request
    def _csrf_guard():
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            # The token is required for browser state-changing requests.
            # API clients must obtain it from /api/csrf while authenticated.
            if not validate_csrf(request):
                abort(400, description="Invalid or missing CSRF token.")

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), payment=()")
        response.headers.setdefault(
            
            "Content-Security-Policy",
            "default-src 'self'; "
            "base-uri 'self'; frame-ancestors 'none'; form-action 'self'; "
            "img-src 'self' data:; "
            "media-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "script-src 'self' 'unsafe-inline'; "
            "connect-src 'self'; "
            "frame-src http://127.0.0.1:8000; "
            "object-src 'none'",

        )
        return response


def csrf_token():
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def validate_csrf(req):
    expected = session.get(CSRF_SESSION_KEY)
    provided = req.headers.get("X-CSRFToken") or req.headers.get("X-CSRF-Token")
    if not provided:
        provided = req.form.get("csrf") if req.form is not None else None
    if not expected or not provided:
        return False
    return secrets.compare_digest(str(expected), str(provided))


def rotate_csrf():
    token = secrets.token_urlsafe(32)
    session[CSRF_SESSION_KEY] = token
    session.modified = True
    return token


def rate_limit(limit=30, window=60, key_prefix="default"):
    """Fallback decorator; Flask-Limiter is preferred when installed."""
    def decorator(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            # If Flask-Limiter is installed, endpoint decorators can be added
            # separately. This fallback still protects the app if it is absent.
            key = f"{key_prefix}:{request.remote_addr or 'unknown'}"
            now = time.time()
            events = _RATE_EVENTS[key]
            while events and events[0] <= now - window:
                events.popleft()
            if len(events) >= limit:
                abort(429, description="Too many requests. Please try again later.")
            events.append(now)
            return fn(*args, **kwargs)
        return wrapped
    return decorator


def login_rate_key(identifier):
    identifier = (identifier or "").strip().lower()[:254]
    return f"login:{request.remote_addr or 'unknown'}:{identifier}"
