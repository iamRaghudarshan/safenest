"""/connect: the page a phone's camera opens from the QR code (idea E8).

Pins the promises the page makes. The one-time code sits after the `#`, so it
never reaches a server, and the page's script must make no request that could
carry it anywhere. The page is only a doorway: it names where the app comes
from (this computer's own answer, never the link's) and hands the app the same
four fields.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_connect_page.py -q
"""
from __future__ import annotations

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import bundler, licensing
from app.config import settings
from app.routers import branding, connectpage


@pytest.fixture(autouse=True)
def customer_copy(monkeypatch):
    """A copy somebody is setting up: no signing key, no licence, no TestFlight."""
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    monkeypatch.setattr(settings, "licensed_mode", False)
    monkeypatch.setattr(settings, "ios_testflight_url", "")
    monkeypatch.setattr(connectpage, "app_name", lambda: "SafeNest")


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(connectpage.pages)
    return TestClient(app)


def _licence(monkeypatch, **seen):
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(licensing, "read_token", lambda path: "token")
    monkeypatch.setattr(licensing, "parse",
                        lambda token, key: {"state": licensing.OK, **seen})


# ---------------------------------------------------------------- the page ---

def test_the_page_opens_without_signing_in():
    r = _client().get("/connect")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert "Connect this phone" in r.text
    assert "to the SafeNest on your computer" in r.text


def test_a_trailing_slash_is_the_same_page():
    assert _client().get("/connect/").status_code == 200


def test_the_page_is_never_kept_by_a_browser_or_a_proxy():
    c = _client()
    assert c.get("/connect").headers["cache-control"] == "no-store"
    assert c.get("/connect.js").headers["cache-control"] == "no-store"


def test_the_page_has_no_inline_script():
    """The app's policy is script-src 'self': an inline script would be blocked,
    and the page would then be a set of hidden boxes."""
    html = _client().get("/connect").text
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, flags=re.S)
    assert scripts == [""]
    assert '<script src="/connect.js"></script>' in html
    assert not re.search(r"\son[a-z]+\s*=", html), "no onclick= and the like either"


def test_the_page_loads_nothing_from_anywhere_else():
    html = _client().get("/connect").text
    for attr in re.findall(r'(?:src|href)="([^"]*)"', html):
        assert attr.startswith("/") or attr == "#", attr


def test_search_engines_are_told_to_keep_out():
    assert '<meta name="robots" content="noindex, nofollow">' in _client().get("/connect").text


def test_the_app_name_is_this_copys_own_and_cannot_break_the_page(monkeypatch):
    monkeypatch.setattr(connectpage, "app_name", lambda: 'Asha\'s "Home" <b>')
    html = _client().get("/connect").text
    assert "Asha&#x27;s &quot;Home&quot; &lt;b&gt;" in html
    assert "<b>" not in html.split("<main>")[0]
    assert "__APP__" not in html and "__ANDROID__" not in html and "__IOS__" not in html


def test_the_real_app_serves_it_ahead_of_the_web_app():
    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    r = c.get("/connect")
    assert r.status_code == 200 and "Connect this phone" in r.text
    assert "script-src 'self'" in r.headers["content-security-policy"]
    js = c.get("/connect.js")
    assert js.status_code == 200
    assert js.headers["content-type"].startswith("application/javascript")


# -------------------------------------------------------------- the script ---

def _script() -> str:
    r = _client().get("/connect.js")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/javascript")
    return r.text


@pytest.mark.parametrize("word", [
    "fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "EventSource",
    "new Image", ".src =", ".src=", "import(", "document.cookie", "localStorage",
    "sessionStorage", "postMessage", "window.open", "document.write", "innerHTML",
    "eval(",
])
def test_the_script_cannot_send_the_code_anywhere(word):
    """The code is after the #. Nothing in the script may make a request, keep
    it, or write markup with it."""
    assert word not in _script()


def test_the_script_reads_the_fields_from_after_the_hash_only():
    js = _script()
    assert "location.hash" in js
    assert "location.search" not in js and "location.href" not in js


def test_the_script_hands_the_app_the_same_four_fields():
    js = _script()
    assert "'safenest://connect?'" in js
    assert "['sn=1', 'c=' + encodeURIComponent(code)]" in js
    assert "'l=' + encodeURIComponent(home)" in js
    assert "'p=' + encodeURIComponent(web)" in js


def test_the_script_accepts_the_same_code_shape_as_the_phone_app():
    """lib/pairing.dart in the phone app: ^[A-Za-z0-9_-]{20,128}$"""
    assert "/^[A-Za-z0-9_-]{20,128}$/" in _script()


def test_the_script_takes_the_download_address_from_the_page_not_the_link():
    js = _script()
    assert "document.body.dataset.ios : document.body.dataset.android" in js
    for field in ("f.c", "f.l", "f.p", "f.sn"):
        assert js.count(field) >= 1
    assert "f.a" not in js and "f.d" not in js and "f.u" not in js


def test_the_script_never_says_the_phone_connected():
    text = (_script() + _client().get("/connect").text).lower()
    assert "connected" not in text
    assert "you are connected" not in text and "success" not in text


# ------------------------------------------- where the app is downloaded ---

def test_an_unlicensed_copy_names_no_download():
    assert connectpage.android_url() == ""
    assert 'data-android=""' in _client().get("/connect").text


def test_a_customers_copy_names_the_site_its_licence_came_from(monkeypatch):
    _licence(monkeypatch, issuer="https://app.example.in/")
    assert connectpage.android_url() == "https://app.example.in/api/public/download?platform=android"
    assert ('data-android="https://app.example.in/api/public/download?platform=android"'
            in _client().get("/connect").text)


@pytest.mark.parametrize("issuer", ["", "http://app.example.in", "javascript:alert(1)",
                                    "//app.example.in", "app.example.in"])
def test_only_an_https_site_is_named(monkeypatch, issuer):
    _licence(monkeypatch, issuer=issuer)
    assert connectpage.android_url() == ""


def test_a_licence_that_is_not_good_names_no_download(monkeypatch):
    _licence(monkeypatch, issuer="https://app.example.in")
    monkeypatch.setattr(licensing, "parse",
                        lambda token, key: {"state": "expired", "issuer": "https://app.example.in"})
    assert connectpage.android_url() == ""


def test_a_licence_that_cannot_be_read_still_lets_the_page_open(monkeypatch):
    monkeypatch.setattr(settings, "licensed_mode", True)

    def broken(path):
        raise OSError("no such file")
    monkeypatch.setattr(licensing, "read_token", broken)
    assert connectpage.android_url() == ""
    assert _client().get("/connect").status_code == 200


def test_the_publisher_serves_the_app_itself_when_it_has_it(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "license_signing_key_hex", "ab" * 32)
    monkeypatch.setattr(bundler, "PROJECT_ROOT", tmp_path)
    assert settings.is_publisher
    assert connectpage.android_url() == ""
    (tmp_path / "releases").mkdir()
    (tmp_path / "releases" / "SafeNest-android.apk").write_bytes(b"apk")
    assert connectpage.android_url() == "/api/public/download?platform=android"


def test_the_iphone_button_needs_a_real_testflight_address(monkeypatch):
    assert connectpage.ios_url() == ""
    for bad in ("http://testflight.apple.com/join/abc", "https://example.com/join",
                "https://testflight.apple.com.evil.example/join/abc", "javascript:alert(1)"):
        monkeypatch.setattr(settings, "ios_testflight_url", bad)
        assert connectpage.ios_url() == "", bad
    monkeypatch.setattr(settings, "ios_testflight_url", " https://testflight.apple.com/join/AbC123 ")
    assert connectpage.ios_url() == "https://testflight.apple.com/join/AbC123"
    assert 'data-ios="https://testflight.apple.com/join/AbC123"' in _client().get("/connect").text


def test_the_name_helper_is_the_branding_one():
    assert connectpage.app_name is not None and callable(branding.app_name)
