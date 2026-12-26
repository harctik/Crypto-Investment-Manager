# Contributing

## Set up

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements-dev.txt
MARKET_OFFLINE=1 python app.py  # Windows PowerShell: $env:MARKET_OFFLINE=1; python app.py
```

Tests run without a network connection and with a throwaway database:

```bash
flake8 .
pytest
```

## Guidelines

- Keep a change focused, and add a test for any bug it fixes.
- Every JSON route returns `{"error": "..."}` with a 4xx status for bad input. Validation belongs in `app.py`, not in the browser.
- Scripts and styles must work under the content security policy in `security.py`: no inline scripts, no inline `style` attributes, no outside hosts.
- Do not store or show a price that did not come from CoinGecko or the saved prices.
- Respect `prefers-reduced-motion`. Anything that moves needs a still equivalent.
- Dependencies are pinned in `requirements.txt`. Say why in the pull request when you change one.
