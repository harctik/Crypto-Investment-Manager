"""The pages, the files they load and the policy that governs them."""
import re
from pathlib import Path

import pytest

import app as web
import security
from conftest import browser, visitor

ROOT = Path(web.__file__).parent


def local_assets(html):
    return sorted(set(re.findall(r'(?:src|href)="(/static/[^"?#]+)', html)))


@pytest.mark.parametrize("path", ["/", "/login"])
def test_public_pages_reference_files_that_exist(path):
    page = browser().get(path).get_data(as_text=True)
    assets = local_assets(page)
    assert assets
    for asset in assets:
        assert (ROOT / asset.lstrip("/")).is_file(), asset


def test_dashboard_references_files_that_exist():
    page = visitor().get("/dashboard").get_data(as_text=True)
    for asset in local_assets(page):
        assert (ROOT / asset.lstrip("/")).is_file(), asset


def test_every_static_asset_is_served_and_cacheable():
    client = web.app.test_client()
    for name in ("css/app.css", "js/core.js", "js/charts.js", "js/dashboard.js",
                 "js/public.js", "img/mark.svg"):
        response = client.get("/static/" + name)
        assert response.status_code == 200, name
        assert response.headers["Cache-Control"] != "no-store", name
    for font in (ROOT / "static" / "fonts").glob("*.woff2"):
        assert client.get("/static/fonts/" + font.name).status_code == 200


def test_policy_names_no_outside_host():
    """Fonts are self-hosted, so nothing but this site may serve styles or fonts."""
    assert "http" not in security.CONTENT_SECURITY_POLICY
    for page in ("/", "/login"):
        html = browser().get(page).get_data(as_text=True)
        assert "fonts.googleapis" not in html


@pytest.mark.parametrize("path", ["/", "/login"])
def test_pages_have_no_inline_script_or_style(path):
    html = browser().get(path).get_data(as_text=True)
    assert not re.search(r"<script(?![^>]*(?:src=|application/json))", html)
    assert " style=" not in html


def test_dashboard_carries_the_csrf_token_and_a_skip_link():
    html = visitor().get("/dashboard").get_data(as_text=True)
    assert 'name="csrf-token"' in html
    assert 'class="skip"' in html or "Skip to" in html


def test_landing_page_shows_the_example_drawdown_as_text():
    """The figure must be readable with scripts and animation off."""
    html = browser().get("/").get_data(as_text=True)
    assert "below its high at the worst point" in html
    assert 'id="waterline-data"' in html
    # dates read as "6 Dec 2026", not as ISO strings
    import re
    caption = html.split("below its high at the worst point", 1)[1][:200]
    assert re.search(r"\d{1,2} [A-Z][a-z]{2} \d{4}", caption)
    assert not re.search(r"\d{4}-\d{2}-\d{2}</time>", caption)


def test_error_page_keeps_the_site_shell():
    response = browser().get("/nowhere")
    html = response.get_data(as_text=True)
    assert response.status_code == 404
    assert "QuantRisk" in html
    assert "/static/css/app.css" in html


def test_favicon_is_served():
    response = web.app.test_client().get("/favicon.ico")
    assert response.status_code in (200, 301, 302, 308)
    if response.status_code != 200:
        assert response.headers["Location"].endswith("/static/img/mark.svg")
