"""
security.py: the request protections app.py installs: the secret key check,
session cookies, CSRF tokens, response headers and client addresses.
"""

import hashlib
import hmac
import os
import secrets
from datetime import timedelta

from flask import jsonify, render_template, request, session
from werkzeug.middleware.proxy_fix import ProxyFix

from config import APP, ON_VERCEL, PRODUCTION

CONTENT_SECURITY_POLICY = "; ".join((
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data:",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))


def check_secret_key():
    if PRODUCTION and not os.environ.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY must be set in production. Generate one with: "
                           "python -c \"import secrets; print(secrets.token_hex(32))\"")


def csrf_token() -> str:
    token = session.get("csrf")
    if not token:
        token = session["csrf"] = secrets.token_urlsafe(32)
    return token


def session_key(secret: str, user: dict) -> str:
    """Ties a session to one account row, so a cookie cannot carry over to a
    different account that later reuses the same id."""
    message = f"{user['id']}:{user['salt']}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def _check_csrf():
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    # A signed-out API call has nothing to forge; login_required answers it.
    if request.path.startswith("/api/") and "user_id" not in session:
        return None
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
    expected = session.get("csrf", "")
    if expected and hmac.compare_digest(sent.encode(), expected.encode()):
        return None
    message = "This page has expired. Reload it and try again."
    if request.is_json or request.path.startswith("/api/"):
        return jsonify({"error": message}), 403
    return render_template("error.html", code=403, title="Page expired", message=message), 403


def _add_headers(response):
    response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if PRODUCTION:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if not request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def init_app(app):
    check_secret_key()
    app.secret_key = APP["secret_key"]
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=PRODUCTION,
        PERMANENT_SESSION_LIFETIME=timedelta(days=7),
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if ON_VERCEL:  # one trusted proxy in front: take the visitor's address from it
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    app.before_request(_check_csrf)
    app.after_request(_add_headers)
    app.context_processor(lambda: {"csrf_token": csrf_token})
