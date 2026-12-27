"""Sign-in, account seeding and request protections."""
import os
import secrets

import pytest
from flask import url_for

import app as web
import config
import database
import demo_login
from conftest import browser, member, visitor

SEED_VARIABLES = [variable for _, variable, _ in database.SEED_ACCOUNTS]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("DEMO_LOGIN", "FLASK_ENV", *SEED_VARIABLES, *demo_login._HOSTING_MARKERS):
        monkeypatch.delenv(name, raising=False)


def users():
    with database.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM users ORDER BY id")]


@pytest.mark.parametrize("path", ["/", "/login"])
def test_public_pages_publish_no_sign_in(path):
    page = web.app.test_client().get(path).get_data(as_text=True)
    assert "Demo account" not in page
    assert "<code>admin</code>" not in page


def test_fresh_database_has_no_accounts():
    assert users() == []


def test_only_accounts_with_a_supplied_password_are_seeded(monkeypatch):
    password = secrets.token_urlsafe(12)
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", password)
    monkeypatch.setenv("SEED_TRADER_PASSWORD", "short")
    created = database.init_db()
    assert [u["username"] for u in users()] == ["admin"]
    assert created == [users()[0]["id"]]
    assert database.verify_user("admin", password)


def test_seeding_leaves_existing_users_alone(monkeypatch):
    database.create_user("someone", secrets.token_urlsafe(12))
    before = users()
    for variable in SEED_VARIABLES:
        monkeypatch.setenv(variable, secrets.token_urlsafe(12))
    assert database.init_db() == []
    assert users() == before


def test_registration_works_and_starts_empty():
    client = member("newperson")
    assert client.get("/dashboard").status_code == 200
    assert database.get_portfolio(users()[0]["id"]) == []


def test_taken_name_and_short_password_are_refused():
    member("somebody")
    other = browser()
    taken = other.post("/register", json={"username": "somebody", "password": "x" * 12})
    assert taken.status_code == 409
    short = other.post("/register", json={"username": "another", "password": "short"})
    assert short.status_code == 400


def test_every_api_route_requires_sign_in():
    client = web.app.test_client()
    checked = 0
    for rule in web.app.url_map.iter_rules():
        if not rule.rule.startswith("/api/"):
            continue
        with web.app.test_request_context():
            path = url_for(rule.endpoint, **{argument: 1 for argument in rule.arguments})
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            response = client.open(path, method=method, json={})
            assert response.status_code == 401, (method, path)
            checked += 1
    assert checked > 20
    assert client.get("/dashboard").status_code == 302


def test_no_default_user_id():
    with web.app.test_request_context("/"):
        with pytest.raises(Exception) as error:
            web.current_user_id()
    assert error.value.code == 401


@pytest.mark.parametrize("path", ["/login", "/register", "/demo", "/logout"])
def test_forms_need_a_token(path):
    response = web.app.test_client().post(path, json={"username": "a", "password": "b"})
    assert response.status_code == 403
    assert users() == []


def test_signed_in_changes_need_the_token():
    client = visitor()
    del client.environ_base["HTTP_X_CSRF_TOKEN"]
    assert client.post("/api/position/clear-all", json={}).status_code == 403
    assert client.get("/api/overview").get_json()["positions"]


def test_session_does_not_carry_over_to_a_new_account_with_the_same_id():
    client = member("first")
    with database.conn() as c:
        c.execute("UPDATE users SET salt=? WHERE username=?", ("another-salt", "first"))
    assert client.get("/api/overview").status_code == 401


def test_sign_in_is_rate_limited():
    client = browser()
    codes = [client.post("/login", json={"username": "nobody", "password": "wrong-password"})
             .status_code for _ in range(12)]
    assert codes[:10] == [401] * 10
    assert codes[-1] == 429


def test_sign_in_error_hides_the_detail(monkeypatch):
    def broken(*args):
        raise RuntimeError("internal-detail-123")

    monkeypatch.setattr(database, "verify_user", broken)
    response = browser().post("/login", json={"username": "a", "password": "b"})
    assert response.status_code == 500
    assert "internal-detail-123" not in response.get_data(as_text=True)


def test_response_headers():
    response = web.app.test_client().get("/login")
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Cache-Control"] == "no-store"
    assert "HttpOnly" in response.headers["Set-Cookie"]


@pytest.mark.parametrize("path", ["/", "/login"])
def test_pages_keep_to_the_content_policy(path):
    """Inline styles and inline scripts would be blocked by the policy."""
    page = web.app.test_client().get(path).get_data(as_text=True)
    assert " style=" not in page
    assert "<style" not in page
    assert "onclick=" not in page


@pytest.mark.skipif(bool(os.getenv("SECRET_KEY")), reason="SECRET_KEY is set")
def test_session_key_is_random_without_secret_key():
    assert len(config.APP["secret_key"]) == 64


def sign_in_locally():
    return browser().post(
        "/login", json={"username": demo_login.DEMO_USERNAME, "password": demo_login.DEMO_PASSWORD},
        environ_base={"REMOTE_ADDR": "127.0.0.1"})


def test_local_test_sign_in_creates_admin_only_when_enabled(monkeypatch):
    assert sign_in_locally().status_code == 401
    assert users() == []
    monkeypatch.setenv("DEMO_LOGIN", "1")
    assert sign_in_locally().status_code == 200
    assert [(u["username"], u["role"]) for u in users()] == [("admin", "Admin")]


@pytest.mark.parametrize("role,status", [("Admin", 200), ("Trader", 401)])
def test_local_test_sign_in_keeps_an_existing_account(monkeypatch, role, status):
    database.create_user("admin", secrets.token_urlsafe(12), role=role)
    before = users()
    monkeypatch.setenv("DEMO_LOGIN", "1")
    assert sign_in_locally().status_code == status
    assert users() == before
