"""First run: the browser opens already signed in (idea E6).

The first-run window has the owner choose a password; the launcher then opens
the browser with a one-time code so that password is not asked for again. This
pins what makes that safe:

  * the code can only be made by a function call, never by a request;
  * and only for an account that is minutes old and not yet signed in to;
  * it signs in exactly once, and only a browser on that same computer;
  * anything carried in from outside (the web address, another device on the
    Wi-Fi) is refused, and the code is spent by the attempt;
  * it dies with a password change, like every other session;
  * the sign-in it makes is listed under Signed-in devices and can be removed.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_first_run_signin.py -q
"""
from __future__ import annotations

import importlib.util
import re
import socket
import threading
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist
from app.models import User, UserSession
from app.routers import auth
from app.routers import signins as signins_router
from app.security import decode_token, hash_password

CHROME_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
EMAIL = "priya@example.com"


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(signins_router.router)
    return app


def _here(address: str = "http://127.0.0.1:8080") -> TestClient:
    """The browser on the computer itself, at the address the launcher opens."""
    return TestClient(_app(), base_url=address, client=("127.0.0.1", 50123))


def _elsewhere() -> TestClient:
    """Another device on the Wi-Fi, reaching the computer directly."""
    return TestClient(_app(), base_url="http://192.168.0.10:8080",
                      client=("192.168.0.44", 50123))


def _user(db, email=EMAIL, status="active", age=timedelta(0)) -> User:
    """An account made `age` ago: just now, unless a test says otherwise."""
    now = ist.now()
    u = User(name="Priya Sharma", email=email, password_hash=hash_password("sunflower-road"),
             role="user", status=status, token_version=0, failed_logins=0,
             created_at=now - age, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _redeem(c: TestClient, code: str, **headers):
    return c.post("/api/auth/handoff/redeem", json={"code": code},
                  headers={"User-Agent": CHROME_WIN, **headers})


def test_the_computers_own_browser_is_signed_in(db):
    user = _user(db)
    code = auth.first_run_code(EMAIL, db)
    assert code

    c = _here()
    r = _redeem(c, code)
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    assert r.json()["user"]["email"] == EMAIL

    me = c.get("/api/auth/me", headers={"Authorization": f"Bearer {token}", "User-Agent": CHROME_WIN})
    assert me.status_code == 200

    # A sign-in of its own, listed like any other and named for what it was.
    row = db.query(UserSession).filter(UserSession.user_id == user.id).one()
    assert row.via == "setup"
    assert decode_token(token)["sid"] == row.sid
    listed = c.get("/api/signins", headers={"Authorization": f"Bearer {token}",
                                            "User-Agent": CHROME_WIN}).json()["devices"]
    assert [(d["name"], d["how"], d["current"]) for d in listed] == [
        ("Chrome on Windows", "Signed in when it was set up", True)]


def test_the_code_works_once(db):
    _user(db)
    code = auth.first_run_code(EMAIL, db)
    c = _here()
    assert _redeem(c, code).status_code == 200
    assert _redeem(c, code).status_code == 401


def test_another_device_cannot_use_it_and_the_attempt_spends_it(db):
    user = _user(db)
    code = auth.first_run_code(EMAIL, db)
    assert _redeem(_elsewhere(), code).status_code == 401
    # Not signed in, and nothing was recorded as a device.
    assert db.query(UserSession).filter(UserSession.user_id == user.id).count() == 0
    # The real browser is now too late: one use, even a refused one.
    assert _redeem(_here(), code).status_code == 401


def test_a_request_carried_in_through_the_web_address_is_refused(db):
    _user(db)
    # cloudflared connects from loopback, and says whom it is carrying.
    for header in ("CF-Connecting-IP", "X-Forwarded-For", "X-Real-IP", "Forwarded"):
        code = auth.first_run_code(EMAIL, db)
        assert _redeem(_here(), code, **{header: "203.0.113.9"}).status_code == 401
    # Claiming to be the computer in that header does not help either.
    code = auth.first_run_code(EMAIL, db)
    assert _redeem(_here(), code, **{"X-Forwarded-For": "127.0.0.1"}).status_code == 401
    # And with every one of those headers gone, the request still names the
    # address it came in by, which is not this computer's own.
    for address in ("https://priya.safenesthub.in", "http://192.168.0.10:8080"):
        code = auth.first_run_code(EMAIL, db)
        assert _redeem(_here(address), code).status_code == 401
    # Nobody was signed in by any of it.
    assert db.query(UserSession).count() == 0


def test_only_the_apps_own_page_can_spend_it(db):
    """The same rule as the records-folder buttons: no other site's page."""
    _user(db)
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"},
                    {"Sec-Fetch-Site": "cross-site"}):
        code = auth.first_run_code(EMAIL, db)
        assert _redeem(_here(), code, **headers).status_code == 401, headers
    assert db.query(UserSession).count() == 0
    # What the page itself sends, from the address the launcher opened.
    code = auth.first_run_code(EMAIL, db)
    r = _redeem(_here(), code, **{"Origin": "http://127.0.0.1:8080",
                                  "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 200, r.text


def test_the_computers_own_names_all_count_as_this_computer(db):
    # Sent as the Host header itself: the test client cannot parse an IPv6 URL.
    for n, host in enumerate(("127.0.0.1:8080", "localhost:8080", "[::1]:8080",
                              "127.0.0.1", "LOCALHOST")):
        email = f"owner{n}@example.com"
        _user(db, email=email)
        r = _redeem(_here(), auth.first_run_code(email, db), Host=host)
        assert r.status_code == 200, host
    # A name that only starts like one of them is somebody else's.
    for n, host in enumerate(("127.0.0.1.example.com", "localhost.example.com:8080", "")):
        email = f"stranger{n}@example.com"
        _user(db, email=email)
        r = _redeem(_here(), auth.first_run_code(email, db), Host=host)
        assert r.status_code == 401, host


def test_a_password_change_kills_the_code(db):
    user = _user(db)
    code = auth.first_run_code(EMAIL, db)
    user.token_version = 1
    db.commit()
    assert _redeem(_here(), code).status_code == 401


def test_no_code_for_an_account_that_is_missing_or_not_active(db):
    assert auth.first_run_code(EMAIL, db) == ""
    assert auth.first_run_code("", db) == ""
    _user(db, status="suspended")
    assert auth.first_run_code(EMAIL, db) == ""


def test_the_email_is_matched_the_way_accounts_store_it(db):
    _user(db)
    assert auth.first_run_code("  Priya@Example.com ", db)


def test_no_code_for_an_account_that_is_not_new(db):
    """First run means minutes old. An account in use never gets one."""
    limit = timedelta(minutes=auth.FIRST_RUN_MINUTES)
    _user(db, age=limit - timedelta(minutes=1))
    assert auth.first_run_code(EMAIL, db)                      # still inside the window

    _user(db, email="old@example.com", age=limit + timedelta(minutes=1))
    assert auth.first_run_code("old@example.com", db) == ""
    # A clock that was wrong when the account was made does not open it either.
    _user(db, email="ahead@example.com", age=-(limit + timedelta(minutes=1)))
    assert auth.first_run_code("ahead@example.com", db) == ""
    # Nor does an account with no date at all.
    undated = _user(db, email="undated@example.com")
    undated.created_at = None
    db.commit()
    assert auth.first_run_code("undated@example.com", db) == ""


def test_no_code_once_somebody_has_signed_in(db):
    _user(db)
    assert _redeem(_here(), auth.first_run_code(EMAIL, db)).status_code == 200
    # The account is in use now: from here on it is signed in to properly.
    assert auth.first_run_code(EMAIL, db) == ""

    # The same after an ordinary sign-in with the password.
    _user(db, email="second@example.com")
    r = _elsewhere().post("/api/auth/login", headers={"User-Agent": CHROME_WIN},
                          json={"email": "second@example.com", "password": "sunflower-road"})
    assert r.status_code == 200, r.text
    assert auth.first_run_code("second@example.com", db) == ""


def test_nothing_on_the_network_can_ask_for_a_code(db):
    """It is a function. No route hands one out, signed in or not."""
    paths = {getattr(r, "path", "") for r in _app().routes}
    assert not any("first" in p for p in paths)
    # And the ordinary handoff endpoint cannot be talked into making one.
    _user(db)
    c = _elsewhere()
    token = c.post("/api/auth/login", json={"email": EMAIL, "password": "sunflower-road"},
                   headers={"User-Agent": CHROME_WIN}).json()["token"]
    r = c.post("/api/auth/handoff", json={"kind": "first-run"},
               headers={"Authorization": f"Bearer {token}", "User-Agent": CHROME_WIN})
    code = r.json()["code"]
    before = db.query(UserSession).count()
    assert _redeem(_elsewhere(), code).status_code == 200     # an ordinary handoff, as before
    assert db.query(UserSession).count() == before            # and it started no sign-in of its own


# ------------------------------------------------------------ the launcher --

def _runner():
    path = Path(__file__).resolve().parents[2] / "packaging" / "runner.py"
    spec = importlib.util.spec_from_file_location("runner_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_launcher_adds_the_code_only_on_the_run_that_made_the_account(db, monkeypatch):
    runner = _runner()
    local = "http://127.0.0.1:8080"
    monkeypatch.setattr(auth, "first_run_code", lambda email: "CODE-" + email)
    assert runner.first_url(local, "") == local
    # The run that made the account also opens on the welcome screen.
    assert runner.first_url(local, EMAIL) == f"{local}/?handoff=CODE-{EMAIL}&open=welcome"


def test_the_launcher_falls_back_to_the_sign_in_page(db, monkeypatch):
    """No code means the sign-in page. The welcome screen is still where the
    new owner lands after signing in: the page keeps `open` across it."""
    runner = _runner()
    local = "http://127.0.0.1:8080"
    monkeypatch.setattr(auth, "first_run_code", lambda email: "")
    assert runner.first_url(local, EMAIL) == f"{local}/?open=welcome"

    def boom(email):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(auth, "first_run_code", boom)
    assert runner.first_url(local, EMAIL) == f"{local}/?open=welcome"


def test_the_welcome_route_is_one_the_page_will_accept():
    """The page applies `open` only if it looks like a route (handoff.ts), and
    the app must have a screen by that name, or the new owner lands on Home."""
    root = Path(__file__).resolve().parents[2] / "frontend" / "src"
    handoff = (root / "handoff.ts").read_text(encoding="utf-8")
    pattern = re.search(r"open && /(\^.+?\$)/\.test\(open\)", handoff)
    assert pattern, "handoff.ts no longer checks `open` the way this test reads it"
    assert re.match(pattern.group(1), "welcome")
    app = (root / "App.tsx").read_text(encoding="utf-8")
    assert "route === 'welcome'" in app and "import('./screens/Welcome')" in app


def test_the_browser_is_opened_once_the_server_answers(monkeypatch):
    runner = _runner()
    local, opened = "http://127.0.0.1:8080", []
    monkeypatch.setattr(runner.webbrowser, "open", opened.append)
    monkeypatch.setattr(auth, "first_run_code", lambda email: "CODE")
    monkeypatch.setattr(runner, "wait_until_listening", lambda port: True)
    runner.open_browser(local, 8080, EMAIL)      # the run that made the account
    runner.open_browser(local, 8080, "")         # every launch after it
    assert opened == [f"{local}/?handoff=CODE&open=welcome", local]


def test_no_code_is_made_for_a_server_that_never_answered(monkeypatch):
    """The code lives ninety seconds. None is spent on a server that is not up."""
    runner = _runner()
    local, opened, asked = "http://127.0.0.1:8080", [], []
    monkeypatch.setattr(runner.webbrowser, "open", opened.append)
    monkeypatch.setattr(auth, "first_run_code", lambda email: asked.append(email) or "CODE")
    monkeypatch.setattr(runner, "wait_until_listening", lambda port: False)
    runner.open_browser(local, 8080, EMAIL)
    # The address, to reload by hand; still headed for the welcome screen.
    assert opened == [f"{local}/?open=welcome"]
    assert asked == []
    runner.open_browser(local, 8080, "")         # not the first run: the plain address
    assert opened[-1] == local


def test_waiting_for_the_server_ends_when_it_starts_answering():
    runner = _runner()
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        # The port is taken but nobody is answering yet, as during a slow start.
        assert runner.wait_until_listening(port, seconds=0.5) is False
        # It starts answering while the launcher is still waiting.
        later = threading.Timer(0.6, server.listen, [1])
        later.start()
        try:
            assert runner.wait_until_listening(port, seconds=15) is True
        finally:
            later.cancel()
