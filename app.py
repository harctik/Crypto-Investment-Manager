"""
app.py: the QuantRisk web server.

Server-rendered pages plus a JSON API. Figures come from analytics.py, prices
from market.py, storage from database.py and request protections from
security.py. The browser polls; there is no persistent connection, so the app
runs on serverless hosts.
"""

import csv
import hmac
import io
import logging
import math
import re
import secrets
from datetime import date, datetime, timezone
from functools import wraps

from flask import (Flask, abort, g, jsonify, make_response, redirect,
                   render_template, request, session, url_for)
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException

import analytics
import database
import demo_login
import market
import security
import seed
from config import (APP, MAX_WATCHLIST, SPREAD, STORAGE_IS_TEMPORARY, symbol_for)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("quantrisk")

COIN_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PASSWORD, MAX_PASSWORD = 8, 128
MAX_POSITIONS, MAX_ALERTS = 50, 50
MAX_SIMS = 10_000
STRATEGIES = ("ma", "rsi", "bollinger", "ensemble")


class StrictJSON(DefaultJSONProvider):
    """NaN and Infinity are not JSON; refuse to send them."""

    def dumps(self, obj, **kwargs):
        kwargs.setdefault("allow_nan", False)
        return super().dumps(obj, **kwargs)


app = Flask(__name__)
app.json = StrictJSON(app)
security.init_app(app)

for _user_id in database.init_db():
    seed.example_portfolio(_user_id)


# ── Errors ────────────────────────────────────────────────────────────────────

class BadRequest(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.message, self.code = message, code


_ERROR_TEXT = {
    404: ("Page not found", "There is nothing at this address."),
    405: ("Not allowed", "That action is not available at this address."),
    413: ("Too large", "That request is larger than the server accepts."),
    429: ("Too many attempts", "Wait a few minutes, then try again."),
    500: ("Something went wrong", "The server hit an error. Try again in a moment."),
}


def _wants_json():
    return request.path.startswith("/api/") or request.is_json


def _error(code, message=None):
    title, default = _ERROR_TEXT.get(code, ("Request failed", "The request could not be handled."))
    message = message or default
    if _wants_json():
        return jsonify({"error": message}), code
    return render_template("error.html", code=code, title=title, message=message), code


@app.errorhandler(BadRequest)
def _bad_request(error):
    return _error(error.code, error.message)


@app.errorhandler(HTTPException)
def _http_error(error):
    return _error(error.code)


@app.errorhandler(Exception)
def _unexpected(error):
    log.exception("Unhandled error on %s %s", request.method, request.path)
    return _error(500)


# ── Input ─────────────────────────────────────────────────────────────────────

def body() -> dict:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Send a JSON object.")
    return data


def number(value, label: str, low: float, high: float) -> float:
    if isinstance(value, str):
        value = value.strip()
    if value in (None, "") or isinstance(value, bool):
        raise BadRequest(f"{label} is required.")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise BadRequest(f"{label} must be a number.")
    if not math.isfinite(result) or not low <= result <= high:
        raise BadRequest(f"{label} must be between {low:,.10g} and {high:,.10g}.")
    return result


def whole(value, label: str, low: int, high: int) -> int:
    result = number(value, label, low, high)
    if result != int(result):
        raise BadRequest(f"{label} must be a whole number.")
    return int(result)


def text(value, label: str, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise BadRequest(f"{label} must be text.")
    value = value.strip()
    if len(value) > limit:
        raise BadRequest(f"{label} must be {limit} characters or fewer.")
    return value


def coin_id(value) -> str:
    if not isinstance(value, str) or not COIN_ID.match(value.strip().lower()):
        raise BadRequest("Choose a coin.")
    return value.strip().lower()


def priced_coin(value) -> tuple:
    """(coin_id, quote) for a coin that has a price."""
    cid = coin_id(value)
    quote = market.get_quotes([cid]).get(cid)
    if not quote:
        raise BadRequest("No price was found for that coin.")
    return cid, quote


# ── Sessions ──────────────────────────────────────────────────────────────────

def _start_session(user: dict):
    session.clear()
    session.permanent = True
    session.update(user_id=user["id"], username=user["username"],
                   demo=bool(user["is_demo"]), theme=user.get("theme") or "dark",
                   key=security.session_key(app.secret_key, user))
    security.csrf_token()


def _new_demo_account(name: str) -> dict:
    """A throwaway account holding the example portfolio."""
    if database.create_user(name, secrets.token_urlsafe(24), role="Demo", is_demo=True):
        seed.example_portfolio(database.user_id_for(name))
    return database.get_user(name)


def current_user():
    """The signed-in account row, or None. A demo session whose row is gone (a
    restart on temporary storage, or the daily clean-up) gets a fresh one."""
    if "user" in g:
        return g.user
    g.user = None
    if "user_id" not in session:
        return None
    if session.get("demo"):
        user = database.get_user(session.get("username", ""))
        if not user or not user["is_demo"]:
            user = _new_demo_account(session["username"])
        session["user_id"] = user["id"]
    else:
        user = database.get_user_by_id(session["user_id"])
        expected = security.session_key(app.secret_key, user) if user else ""
        if not user or not hmac.compare_digest(expected, session.get("key", "")):
            session.clear()
            return None
    g.user = user
    return user


def current_user_id() -> int:
    user = current_user()
    if not user:
        abort(401)
    return user["id"]


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            if request.path.startswith("/api/"):
                return jsonify({"error": "Sign in required"}), 401
            return redirect(url_for("login_page"))
        return view(*args, **kwargs)
    return wrapped


def _limited(action: str, limit: int, window: int) -> bool:
    return database.rate_limit_hit(f"{action}:{request.remote_addr}", limit, window)


# ── Pages ─────────────────────────────────────────────────────────────────────

@app.get("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="img/mark.svg"), 301)


@app.get("/")
def landing_page():
    return render_template("landing.html", signed_in=bool(current_user()),
                           example=analytics.example_drawdown())


@app.get("/login")
def login_page():
    if current_user():
        return redirect(url_for("dashboard"))
    return render_template("login.html", min_password=MIN_PASSWORD,
                           temporary=STORAGE_IS_TEMPORARY,
                           example=analytics.example_drawdown())


@app.post("/login")
def do_login():
    data = body()
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not isinstance(password, str) \
            or not username.strip() or not password or len(password) > MAX_PASSWORD:
        raise BadRequest("Enter your username and password.")
    if _limited("login", 10, 300):
        raise BadRequest("Too many attempts. Wait five minutes, then try again.", 429)
    username = username.strip()
    try:
        user = (demo_login.demo_user(username, password, request.remote_addr, request.headers)
                or database.verify_user(username, password))
    except Exception:
        log.exception("Sign-in failed")
        raise BadRequest("Sign-in failed because of a server error.", 500)
    if not user:
        raise BadRequest("Invalid credentials", 401)
    database.rate_limit_reset(f"login:{request.remote_addr}")
    _start_session(user)
    return jsonify({"ok": True, "redirect": url_for("dashboard")})


@app.post("/register")
def register():
    data = body()
    username, password = data.get("username"), data.get("password")
    if not isinstance(username, str) or not USERNAME.match(username.strip()):
        raise BadRequest("Use 3 to 32 letters, numbers, dots, dashes or underscores.")
    username = username.strip()
    if username.lower().startswith("demo-"):
        raise BadRequest("Names starting with demo- are reserved.")
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise BadRequest(f"Use a password of at least {MIN_PASSWORD} characters.")
    if _limited("register", 5, 3600):
        raise BadRequest("Too many new accounts from this address. Try again later.", 429)
    if not database.create_user(username, password):
        raise BadRequest("That username is taken.", 409)
    _start_session(database.get_user(username))
    return jsonify({"ok": True, "redirect": url_for("dashboard")})


@app.post("/demo")
def start_demo():
    if _limited("demo", 30, 3600):
        raise BadRequest("Too many demo sessions from this address. Try again later.", 429)
    database.delete_demo_users()
    _start_session(_new_demo_account(f"demo-{secrets.token_hex(8)}"))
    return redirect(url_for("dashboard"), 303)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("landing_page"), 303)


@app.get("/dashboard")
@login_required
def dashboard():
    user = current_user()
    return render_template(
        "dashboard.html", demo=bool(user["is_demo"]),
        username="Demo visitor" if user["is_demo"] else user["username"],
        theme=session.get("theme", "dark"), temporary=STORAGE_IS_TEMPORARY)


# ── Figures ───────────────────────────────────────────────────────────────────

@app.get("/api/overview")
@login_required
def api_overview():
    return jsonify(analytics.overview(current_user_id()))


@app.get("/api/risk")
@login_required
def api_risk():
    return jsonify(analytics.risk(current_user_id()))


@app.get("/api/simulate")
@login_required
def api_simulate():
    default = min(max(SPREAD["monte_carlo_sims"], 100), MAX_SIMS)
    sims = whole(request.args.get("sims", default), "Simulations", 100, MAX_SIMS)
    return jsonify(analytics.simulate(current_user_id(), sims))


@app.get("/api/mixes")
@login_required
def api_mixes():
    return jsonify(analytics.mixes(current_user_id()))


@app.get("/api/rules")
@login_required
def api_rules():
    return jsonify(analytics.rules(current_user_id()))


@app.get("/api/signals")
@login_required
def api_signals():
    return jsonify(analytics.signals(current_user_id()))


@app.get("/api/coin/<cid>")
@login_required
def api_coin(cid):
    result = analytics.coin(current_user_id(), coin_id(cid))
    if result is None:
        raise BadRequest("No price was found for that coin.", 404)
    return jsonify(result)


@app.get("/api/backtest")
@login_required
def api_backtest():
    args = request.args
    cid = coin_id(args.get("coin", "bitcoin"))
    strategy = args.get("strategy", "ma")
    if strategy not in STRATEGIES:
        raise BadRequest("Unknown strategy.")
    short_w = whole(args.get("short_w", 10), "Short average", 2, 100)
    long_w = whole(args.get("long_w", 30), "Long average", 3, 200)
    if short_w >= long_w:
        raise BadRequest("The short average must be shorter than the long one.")
    capital = number(args.get("capital", 1000), "Starting amount", 10, 10_000_000)
    result = analytics.backtest(current_user_id(), cid, strategy, short_w, long_w, capital)
    if result is None:
        raise BadRequest("No price was found for that coin.", 404)
    if "error" in result:
        raise BadRequest(result["error"], 422)
    return jsonify(result)


@app.get("/api/export-csv")
@login_required
def api_export_csv():
    rows = analytics.report_rows(current_user_id())
    if not rows:
        raise BadRequest("There are no holdings to export yet.", 404)

    def safe(value):
        # A leading =, +, - or @ would run as a formula in a spreadsheet.
        if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
            return "'" + value
        return value

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows({k: safe(v) for k, v in row.items()} for row in rows)
    response = make_response(buffer.getvalue())
    response.headers["Content-Type"] = "text/csv; charset=utf-8"
    day = datetime.now(timezone.utc).date().isoformat()
    response.headers["Content-Disposition"] = f'attachment; filename="quantrisk-{day}.csv"'
    return response


# ── Holdings ──────────────────────────────────────────────────────────────────

@app.post("/api/position")
@login_required
def api_save_position():
    data = body()
    amount = number(data.get("amount"), "Amount", 1e-8, 1e12)
    avg_buy = number(data.get("avg_buy"), "Average buy price", 1e-8, 1e9)
    cid, quote = priced_coin(data.get("coin_id"))
    user_id = current_user_id()
    held = [r["coin_id"] for r in database.get_portfolio(user_id)]
    if cid not in held and len(held) >= MAX_POSITIONS:
        raise BadRequest(f"A portfolio holds up to {MAX_POSITIONS} coins.")
    database.upsert_position(cid, quote["symbol"], amount, avg_buy, user_id)
    return jsonify({"ok": True, "updated": cid in held})


@app.delete("/api/position/<cid>")
@login_required
def api_delete_position(cid):
    if not database.delete_position(coin_id(cid), current_user_id()):
        raise BadRequest("That coin is not in the portfolio.", 404)
    return jsonify({"ok": True})


@app.post("/api/position/clear-all")
@login_required
def api_clear_positions():
    user_id = current_user_id()
    for row in database.get_portfolio(user_id):
        database.delete_position(row["coin_id"], user_id)
    return jsonify({"ok": True})


@app.post("/api/position/example")
@login_required
def api_example_positions():
    user_id = current_user_id()
    if database.get_portfolio(user_id):
        raise BadRequest("Remove the current holdings first.", 409)
    seed.example_portfolio(user_id)
    return jsonify({"ok": True})


# ── Trades ────────────────────────────────────────────────────────────────────

@app.get("/api/trades")
@login_required
def api_trades():
    user_id = current_user_id()
    return jsonify({"trades": database.get_trades(user_id),
                    "realised": database.get_realised_pnl(user_id)})


@app.post("/api/trades")
@login_required
def api_add_trade():
    data = body()
    side = data.get("side")
    if side not in ("buy", "sell"):
        raise BadRequest("Side must be buy or sell.")
    amount = number(data.get("amount"), "Amount", 1e-8, 1e12)
    price = number(data.get("price"), "Price", 1e-8, 1e9)
    fee = 0.0 if data.get("fee") in (None, "") else number(data.get("fee"), "Fee", 0, 1e9)
    note = text(data.get("note"), "Note", 200)
    traded_at = None
    if data.get("date"):
        try:
            day = date.fromisoformat(str(data["date"]))
        except ValueError:
            raise BadRequest("Date must look like 2026-01-31.")
        if not date(2009, 1, 3) <= day <= datetime.now(timezone.utc).date():
            raise BadRequest("Date must be between 2009-01-03 and today.")
        traded_at = f"{day.isoformat()}T12:00:00Z"
    cid, quote = priced_coin(data.get("coin_id"))
    database.add_trade(current_user_id(), cid, quote["symbol"], side, amount, price,
                       fee=fee, note=note, traded_at=traded_at)
    return jsonify({"ok": True})


# ── Price alerts ──────────────────────────────────────────────────────────────

@app.get("/api/price-alerts")
@login_required
def api_price_alerts():
    alerts = database.get_price_alerts(include_triggered=True, user_id=current_user_id())
    return jsonify({"alerts": alerts})


@app.post("/api/price-alerts")
@login_required
def api_add_price_alert():
    data = body()
    condition = data.get("condition")
    if condition not in ("above", "below"):
        raise BadRequest("Choose above or below.")
    target = number(data.get("target"), "Target price", 1e-8, 1e9)
    note = text(data.get("note"), "Note", 200)
    cid, quote = priced_coin(data.get("coin_id"))
    user_id = current_user_id()
    if len(database.get_price_alerts(include_triggered=True, user_id=user_id)) >= MAX_ALERTS:
        raise BadRequest(f"Remove an alert first. The limit is {MAX_ALERTS}.")
    database.add_price_alert(cid, quote["symbol"], condition, target, note, user_id)
    return jsonify({"ok": True})


@app.delete("/api/price-alerts/<int:alert_id>")
@login_required
def api_delete_price_alert(alert_id):
    if alert_id > 2**62 or not database.delete_price_alert(alert_id, current_user_id()):
        raise BadRequest("That alert was not found.", 404)
    return jsonify({"ok": True})


# ── Watchlist and notes ───────────────────────────────────────────────────────

def _materialise_watchlist(user_id: int):
    """A new account follows the default list. Write it out before the first
    change, so adding a coin adds to the list instead of replacing it."""
    if database.get_user_watchlist(user_id):
        return
    for cid in analytics.watchlist_ids(user_id):
        database.add_to_watchlist(user_id, cid, symbol_for(cid), "")


@app.get("/api/watchlist")
@login_required
def api_watchlist():
    user_id = current_user_id()
    book = analytics.Book(user_id)
    notes = database.get_coin_notes(user_id)
    coins = []
    for cid in analytics.watchlist_ids(user_id):
        quote = book.quotes.get(cid)
        coins.append({"coin_id": cid, "symbol": book.symbol(cid), "name": book.name(cid),
                      "price": quote["price"] if quote else None,
                      "change_24h": quote["change_24h"] if quote else None,
                      "note": notes.get(cid, {}).get("note", "")})
    return jsonify({"coins": coins, "limit": MAX_WATCHLIST, "source": book.source()})


@app.get("/api/watchlist/search")
@login_required
def api_watchlist_search():
    query = text(request.args.get("q"), "Search", 40)
    return jsonify({"results": market.search(query) if len(query) >= 2 else []})


@app.post("/api/watchlist")
@login_required
def api_watch():
    cid, quote = priced_coin(body().get("coin_id"))
    user_id = current_user_id()
    current = analytics.watchlist_ids(user_id)
    if cid not in current:
        if len(current) >= MAX_WATCHLIST:
            raise BadRequest(f"The watchlist holds {MAX_WATCHLIST} coins. Remove one first.")
        _materialise_watchlist(user_id)
        database.add_to_watchlist(user_id, cid, quote["symbol"], quote["name"])
    return jsonify({"ok": True})


@app.delete("/api/watchlist/<cid>")
@login_required
def api_unwatch(cid):
    cid = coin_id(cid)
    user_id = current_user_id()
    current = analytics.watchlist_ids(user_id)
    if cid not in current:
        raise BadRequest("That coin is not on the watchlist.", 404)
    if len(current) == 1:
        raise BadRequest("Keep at least one coin on the watchlist.")
    _materialise_watchlist(user_id)
    database.remove_from_watchlist(user_id, cid)
    return jsonify({"ok": True})


@app.post("/api/notes/<cid>")
@login_required
def api_save_note(cid):
    note = text(body().get("note"), "Note", 500)
    database.upsert_coin_note(current_user_id(), coin_id(cid), note)
    return jsonify({"ok": True})


@app.post("/api/theme")
@login_required
def api_theme():
    theme = body().get("theme")
    if theme not in ("dark", "light"):
        raise BadRequest("Theme must be dark or light.")
    database.update_user_theme(current_user_id(), theme)
    session["theme"] = theme
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host=APP["host"], port=APP["port"], debug=APP["debug"])
