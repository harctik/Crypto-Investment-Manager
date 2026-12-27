# Keeps the repo root on sys.path, so a plain `pytest tests/` (as CI runs it) can import the app modules.
import os
import secrets
import tempfile

# Tests use a throwaway database and never call CoinGecko.
# These must be set before the app modules are imported.
os.environ["DB_FILE"] = os.path.join(tempfile.mkdtemp(prefix="quantrisk-tests-"), "test.db")
os.environ["MARKET_OFFLINE"] = "1"
os.environ["DATABASE_URL"] = ""
for _name in ("SEED_ADMIN_PASSWORD", "SEED_TRADER_PASSWORD", "SEED_DEMO_PASSWORD"):
    os.environ[_name] = ""

import pytest  # noqa: E402

import database  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    """An empty database for each test."""
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "fresh.db"))
    previous = getattr(database._local, "connection", None)
    database._local.connection = None
    database.init_db()
    yield
    database._local.connection.close()
    database._local.connection = previous


def refresh_token(client):
    """Give the client the CSRF token of its current session, as a page would."""
    with client.session_transaction() as session:
        client.environ_base["HTTP_X_CSRF_TOKEN"] = session["csrf"]
    return client


def browser():
    """A signed-out client that has loaded the sign-in page."""
    import app as web
    client = web.app.test_client()
    client.get("/login")
    return refresh_token(client)


def member(name, password=None):
    """Register an account and return a signed-in client."""
    client = browser()
    password = password or secrets.token_urlsafe(12)
    response = client.post("/register", json={"username": name, "password": password})
    assert response.status_code == 200, response.get_json()
    return refresh_token(client)


def visitor():
    """A client holding a fresh one-click demo session."""
    client = browser()
    assert client.post("/demo").status_code == 303
    return refresh_token(client)
