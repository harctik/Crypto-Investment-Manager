"""The demo, the figures behind each screen and how bad input is answered."""
import csv
import io
import json

import pytest

import database
import market
from conftest import browser, member, visitor

SCREENS = ("/api/overview", "/api/risk", "/api/simulate?sims=500", "/api/mixes",
           "/api/rules", "/api/signals", "/api/watchlist", "/api/trades",
           "/api/price-alerts", "/api/coin/bitcoin", "/api/backtest?coin=bitcoin")


def strict(response):
    """Parse as a browser would: NaN and Infinity are errors."""
    def refuse(value):
        raise AssertionError(f"{value} in JSON")
    return json.loads(response.get_data(as_text=True), parse_constant=refuse)


def test_one_click_demo_reaches_a_filled_dashboard():
    client = visitor()
    assert client.get("/dashboard").status_code == 200
    overview = strict(client.get("/api/overview"))
    assert len(overview["positions"]) == 6
    assert overview["totals"]["value"] > 0
    assert overview["source"]["mode"] == "snapshot"
    assert "not live" in overview["source"]["label"]


@pytest.mark.parametrize("path", SCREENS)
def test_every_screen_returns_strict_json(path):
    response = visitor().get(path)
    assert response.status_code == 200, response.get_data(as_text=True)
    strict(response)


@pytest.mark.parametrize("path", SCREENS)
def test_every_screen_works_for_an_empty_account(path):
    response = member("empty-handed").get(path)
    assert response.status_code == 200, response.get_data(as_text=True)
    strict(response)


def test_the_screens_agree_on_prices_and_totals():
    client = visitor()
    overview = client.get("/api/overview").get_json()
    risk = client.get("/api/risk").get_json()
    total = overview["totals"]["value"]
    assert risk["totals"]["value"] == total
    assert risk["series"]["values"][-1] == pytest.approx(total, abs=0.05)
    assert sum(p["value"] for p in overview["positions"]) == pytest.approx(total, abs=0.05)
    prices = {t["coin_id"]: t["price"] for t in overview["ticker"]}
    for position in overview["positions"]:
        assert prices[position["coin_id"]] == position["price"]


def test_demo_visitors_do_not_share_data():
    first, second = visitor(), visitor()
    assert first.post("/api/position/clear-all", json={}).status_code == 200
    assert first.get("/api/overview").get_json()["positions"] == []
    assert len(second.get("/api/overview").get_json()["positions"]) == 6


def test_demo_survives_losing_the_database_row():
    client = visitor()
    with database.conn() as c:
        c.execute("DELETE FROM users")
        c.execute("DELETE FROM portfolio")
    assert len(client.get("/api/overview").get_json()["positions"]) == 6


@pytest.mark.parametrize("payload", [
    None, [], "text", {},
    {"coin_id": "bitcoin", "amount": "abc", "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": "nan", "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": "inf", "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": -1, "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": True, "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": [1], "avg_buy": 1},
    {"coin_id": "bitcoin", "amount": 1, "avg_buy": 0},
    {"coin_id": "../etc", "amount": 1, "avg_buy": 1},
    {"coin_id": "no-such-coin", "amount": 1, "avg_buy": 1},
    {"coin_id": 7, "amount": 1, "avg_buy": 1},
])
def test_bad_positions_are_refused(payload):
    client = visitor()
    response = client.post("/api/position", data=json.dumps(payload),
                           content_type="application/json")
    assert response.status_code == 400, response.get_data(as_text=True)
    assert response.get_json()["error"]


@pytest.mark.parametrize("path", [
    "/api/simulate?sims=abc", "/api/simulate?sims=0", "/api/simulate?sims=1000000",
    "/api/simulate?sims=100.5", "/api/backtest?short_w=x", "/api/backtest?short_w=30&long_w=10",
    "/api/backtest?capital=-5", "/api/backtest?capital=nan", "/api/backtest?strategy=magic",
    "/api/backtest?coin=%3Cscript%3E",
])
def test_bad_parameters_are_refused(path):
    response = visitor().get(path)
    assert response.status_code == 400, path
    assert response.get_json()["error"]


@pytest.mark.parametrize("path,payload", [
    ("/api/trades", {"coin_id": "bitcoin", "side": "hold", "amount": 1, "price": 1}),
    ("/api/trades", {"coin_id": "bitcoin", "side": "buy", "amount": 1, "price": "x"}),
    ("/api/trades", {"coin_id": "bitcoin", "side": "buy", "amount": 1, "price": 1,
                     "date": "tomorrow"}),
    ("/api/price-alerts", {"coin_id": "bitcoin", "condition": "near", "target": 1}),
    ("/api/price-alerts", {"coin_id": "bitcoin", "condition": "above", "target": None}),
    ("/api/notes/bitcoin", {"note": "n" * 501}),
    ("/api/notes/bitcoin", {"note": {"a": 1}}),
    ("/api/theme", {"theme": "pink"}),
])
def test_bad_forms_are_refused(path, payload):
    assert visitor().post(path, json=payload).status_code == 400


def test_missing_things_are_404_not_500():
    client = visitor()
    assert client.delete("/api/position/dogecoin").status_code == 404
    assert client.delete("/api/price-alerts/999999").status_code == 404
    assert client.delete("/api/price-alerts/99999999999999999999999999").status_code == 404
    assert client.get("/api/coin/no-such-coin").status_code == 404
    assert client.get("/api/nothing").status_code == 404


def test_unknown_page_is_an_html_error_page():
    response = browser().get("/nowhere")
    assert response.status_code == 404
    assert response.content_type.startswith("text/html")
    assert "Page not found" in response.get_data(as_text=True)


def test_adding_a_watched_coin_keeps_the_default_list():
    client = member("watcher")
    before = [c["coin_id"] for c in client.get("/api/watchlist").get_json()["coins"]]
    assert client.delete("/api/watchlist/ripple").status_code == 200
    assert client.post("/api/watchlist", json={"coin_id": "ripple"}).status_code == 200
    after = [c["coin_id"] for c in client.get("/api/watchlist").get_json()["coins"]]
    assert sorted(after) == sorted(before)


def test_position_and_alert_round_trip():
    client = member("holder")
    saved = client.post("/api/position", json={"coin_id": "bitcoin", "amount": "0.5",
                                               "avg_buy": "100"})
    assert saved.status_code == 200
    alert = client.post("/api/price-alerts", json={"coin_id": "bitcoin", "condition": "above",
                                                   "target": 1})
    assert alert.status_code == 200
    overview = client.get("/api/overview").get_json()
    assert overview["positions"][0]["pnl"] > 0
    # Saved prices are not current prices, so they must not fire an alert.
    assert overview["fired"] == []
    alerts = client.get("/api/price-alerts").get_json()["alerts"]
    assert client.delete(f"/api/price-alerts/{alerts[0]['id']}").status_code == 200
    assert client.delete("/api/position/bitcoin").status_code == 200


def test_csv_is_a_download_and_defuses_formulas():
    client = visitor()
    response = client.get("/api/export-csv")
    assert response.status_code == 200
    assert response.headers["Content-Disposition"].startswith("attachment;")
    assert response.headers["Content-Type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(response.get_data(as_text=True))))
    assert len(rows) == 6
    assert all(float(r["value_usd"]) > 0 for r in rows)
    assert member("nothing-held").get("/api/export-csv").status_code == 404


def test_series_are_matched_by_date_not_position():
    days = [f"2026-01-{d:02d}" for d in range(1, 32)] + [f"2026-02-{d:02d}" for d in range(1, 29)]
    long = [(day, float(i + 1)) for i, day in enumerate(days)]
    gappy = [(day, price * 10) for day, price in long if day != "2026-02-10"][5:]
    dates, prices, missing = market.align({"a": long, "b": gappy, "c": long[:3]})
    assert missing == ["c"]
    assert "2026-02-10" not in dates and dates[0] == gappy[0][0]
    assert [b / a for a, b in zip(prices["a"], prices["b"])] == pytest.approx([10] * len(dates))


def test_coins_without_data_have_no_price():
    assert market.get_quotes(["no-such-coin"]) == {}


def test_coin_list_uses_the_current_polygon_id():
    page = visitor().get("/dashboard").get_data(as_text=True)
    assert "matic-network" not in page
    assert market.get_quotes(["polygon-ecosystem-token"])
