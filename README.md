# <img src="static/img/mark.svg" alt="" width="28" height="28"> QuantRisk

QuantRisk shows how far a crypto portfolio can fall, using the prices of the last year. It is a Flask app that tracks holdings, measures their risk, compares ways to split the same coins and replays simple trading rules against buying and holding.

QuantRisk started as an Infosys Springboard 6.0 internship project.

Every figure is calculated from past prices. None of it predicts the future and none of it is financial advice.

![The Risk screen: the deepest fall of an example portfolio over the past year](docs/screenshots/risk.png)

## What each screen shows

| Screen | Contents |
|---|---|
| Risk | The deepest fall of the portfolio from its running high over the past year, drawn as the distance below a waterline. Also bad-day losses (value at risk and expected shortfall at 95%), a stress test against a fall or rise in Bitcoin, a ranking of which holding adds the most risk, and a correlation table. |
| Holdings | Positions with cost, value and profit or loss, a trade log with first-in-first-out realised profit, price alerts and a CSV download. |
| Outlook | Moving-average, RSI, MACD and Bollinger signals for each coin, a Monte Carlo range for the next 30 days, and a one-day return forecast shown with its own back-tested error next to the error of guessing no change. |
| Mixes | The best return found at each level of risk when the same coins are mixed (an efficient frontier), with your current split marked on it. Below it, your holdings are checked against a 40% cap, a 5% floor and a risk-parity share. |
| Backtest | A moving-average, RSI, Bollinger Band or combined rule replayed over one coin next to buying once and holding. Fees and slippage are not modelled. |
| Watch | Search CoinGecko and add coins to a watchlist, with a note per coin. |

![The Backtest screen](docs/screenshots/backtest.png)

## How the numbers are made

- One set of quotes is fetched per request, and every screen reads from it, so the ticker, the cards and the totals agree.
- Prices come from CoinGecko. If it cannot be reached, the app uses the last good response it kept, and then the saved prices in `data/market_snapshot.json`. The page says which one it is using and the date of saved prices. Simulated prices are never made up or stored.
- Series for different coins are aligned by date before any risk figure is calculated.
- Value at risk and expected shortfall are historical, at 95% confidence.
- Mixes use mean-variance optimisation (SciPy SLSQP) with at least 5% in each coin.
- The Monte Carlo range resamples whole past days of the portfolio's own returns, with a fixed seed, so the same holdings and data give the same range.
- The forecast is a ridge regression on lagged returns, tested by walking forward over the last 60 days. If it does not beat guessing no change, the screen says so.

Limits to keep in mind: a year of daily closes is a short history for assets that move this much, and the example portfolio's worst fall will not be the worst fall to come.

## Run it locally

You need Python 3.12.

```bash
git clone https://github.com/harctik/Crypto-Investment-Manager.git
cd Crypto-Investment-Manager
python -m venv venv

# Windows
venv\Scripts\activate
# Linux or macOS
source venv/bin/activate

pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5000. Choose "Open the demo" on the landing page to get your own copy of an example portfolio with no sign-up. Each visitor gets a separate demo account.

To work without a network connection, set `MARKET_OFFLINE=1`. The app then uses only the saved prices.

### Accounts

A new database has no accounts. Use "Create an account" on the sign-in page. Starter accounts can also be created from environment variables, only while the users table is empty and only for variables that are set to a password of at least 8 characters.

| Variable | Account created |
|---|---|
| `SEED_ADMIN_PASSWORD` | `admin`, with the example portfolio |
| `SEED_TRADER_PASSWORD` | `trader` |
| `SEED_DEMO_PASSWORD` | `demo` |

For testing on your own computer, `DEMO_LOGIN=1` enables a fixed sign-in for the `admin` account (see [`demo_login.py`](demo_login.py)). It accepts only requests from the same computer, carries no proxy headers, and stays off in production and on common hosting services.

### Settings

Set these as environment variables or in a `.env` file.

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Signs session cookies. Required when `FLASK_ENV=production` or on Vercel; the app will not start without it. |
| `DATABASE_URL` | A Postgres address. Without it the app uses a SQLite file, which on Vercel lives in temporary storage and is lost on a cold start. |
| `DB_FILE` | Path of the SQLite file when `DATABASE_URL` is not set |
| `HOST`, `PORT` | Where `python app.py` listens. The defaults are `127.0.0.1` and `5000`. |
| `COINGECKO_API_KEY` | Optional CoinGecko key for higher rate limits |
| `MARKET_OFFLINE` | `1` to use saved prices only |
| `RISK_FREE_RATE` | Annual rate used in the ratios, 0.02 by default |
| `ALERT_THRESHOLD_PCT` | Size of a 24-hour move, in percent, that the command-line alert reports. 5 by default. |
| `MONTE_CARLO_SIMS` | Number of Monte Carlo paths, 4000 by default |

## Command line

```bash
python main.py                 # print a risk table for the default coins
python main.py --csv risk.csv  # also write it to a file
python main.py --email         # email coins that moved sharply on live prices
```

Email needs `EMAIL_ENABLED=true`, `EMAIL_SENDER` and `EMAIL_RECIPIENT`, plus either `EMAIL_APP_PASSWORD` (SMTP) or `EMAIL_PROVIDER=resend` and `RESEND_API_KEY`.

## Deploy

`Procfile` and `render.yaml` run the app with gunicorn. Set `SECRET_KEY` and `DATABASE_URL` in the host's settings. `vercel.json` deploys it to Vercel, where `DATABASE_URL` is needed for data to survive a cold start.

## Project layout

| Path | Contents |
|---|---|
| `app.py` | Routes, validation and error handling |
| `security.py` | CSRF tokens, secure cookies, response headers |
| `market.py` | CoinGecko client, cache and saved prices |
| `analytics.py` | Builds each screen's data from one set of quotes |
| `risk_measures.py`, `mix_optimiser.py`, `spread_rules.py`, `backtests.py` | The maths |
| `database.py`, `seed.py` | Storage and the example portfolio |
| `templates/`, `static/` | Pages, styles, scripts and self-hosted IBM Plex fonts (SIL Open Font License) |
| `tests/` | The test suite |

## Tests

```bash
pip install -r requirements-dev.txt
flake8 .
pytest
```

## Author

Avvari Naga Harthikanand (Harthik), Bangalore, Karnataka, India. [GitHub](https://github.com/harctik).
