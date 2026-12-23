"""The first-run sign-in, end to end over real connections, against the real app.

    venv/Scripts/python.exe tools/first_run_check.py

What it checks is the promise "the browser opens already signed in" (idea E6):
the launcher's own open_browser() (packaging/runner.py) runs beside a real
uvicorn serving the real app, exactly as on a customer's first start. The one
thing a script cannot do, opening a browser, is swapped for a function that
then does what the page does with the address (frontend/src/handoff.ts).

Throwaway everything, the way tools/pair_test_server.py does it: an EMPTY temp
database, fresh random secrets, the tunnel off, backups sent to the temp
folder, and listening on 127.0.0.1 only. Nothing it issues is valid anywhere
else and nothing it does reaches the real records or the live server.

Prints one line per check and exits 0 only if every one passed. Run it after
any change to the launcher's start, to the handoff, or to the first-run window.
"""
from __future__ import annotations

import atexit
import http.client
import importlib.util
import json
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

# Before anything under `app` is imported: app.config reads these at import.
for _old in Path(tempfile.gettempdir()).glob("safenest-firstrun-e2e-*"):
    shutil.rmtree(_old, ignore_errors=True)       # left by a killed earlier run
_TMP = tempfile.mkdtemp(prefix="safenest-firstrun-e2e-")
atexit.register(shutil.rmtree, _TMP, True)
os.environ.update({
    "DB_ENGINE": "sqlite",
    "DB_FILE": str(Path(_TMP) / "e2e.db"),
    "MEDIA_ROOT": str(Path(_TMP) / "private"),
    "LICENSED_MODE": "false",
    "SAFENEST_NO_TUNNEL": "1",
    # Random, so a token this server signs is worthless on any real server.
    "JWT_SECRET": secrets.token_urlsafe(48),
    "JWT_SECRET_LEGACY": "",
    "MEDIA_SECRET": secrets.token_urlsafe(48),
    # The startup backup writes to %LOCALAPPDATA%\SafeNest Backups and prunes
    # old snapshots there; a throwaway server must not touch a real copy's.
    "LOCALAPPDATA": str(Path(_TMP) / "localappdata"),
    "APPDATA": str(Path(_TMP) / "appdata"),
    "XDG_DATA_HOME": str(Path(_TMP) / "localappdata"),
})
sys.path.insert(0, str(BACKEND))
os.chdir(str(BACKEND))

from app import models  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import User, UserSession  # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), \
    "must never run against the real database"
Base.metadata.create_all(engine)

_spec = importlib.util.spec_from_file_location("runner_e2e", REPO / "packaging" / "runner.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

from create_account import create  # noqa: E402  (what the launcher calls)
from app.routers.auth import first_run_code  # noqa: E402

TYPED = "Priya.Sharma@Example.com"       # as typed into the first-run window
EMAIL = "priya.sharma@example.com"
PASSWORD = "sunflower-road-2026"
create("Priya Sharma", TYPED, PASSWORD, "user")

with socket.socket() as _s:
    _s.bind(("127.0.0.1", 0))
    PORT = _s.getsockname()[1]
LOCAL = f"http://127.0.0.1:{PORT}"
CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

results: list[tuple[str, bool]] = []


def check(name: str, ok, detail: str = "") -> None:
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""),
          flush=True)


def req(method: str, url: str, body=None, headers=None):
    """One request over a real connection: (status, headers, body)."""
    u = urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=15)
    h = {"User-Agent": CHROME, "Accept": "*/*"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        # What a browser adds to a same-origin fetch POST.
        h.update({"Content-Type": "application/json", "Origin": LOCAL,
                  "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Mode": "cors"})
    h.update(headers or {})
    try:
        conn.request(method, (u.path or "/") + (f"?{u.query}" if u.query else ""),
                     body=data, headers=h)
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


def redeem(code: str, **headers):
    return req("POST", LOCAL + "/api/auth/handoff/redeem", {"code": code}, headers)


def sessions(email: str) -> int:
    db = SessionLocal()
    try:
        u = db.query(User).filter(User.email == email).first()
        return db.query(UserSession).filter(UserSession.user_id == u.id).count()
    finally:
        db.close()


def fresh(n: int) -> tuple[str, str]:
    """Another brand-new account and its code, for a refusal to be tried on."""
    email = f"fresh{n}@example.com"
    create(f"Fresh {n}", email, PASSWORD, "user")
    return email, first_run_code(email)


def page(url: str, took: float) -> None:
    code = urlsplit(url).query.partition("handoff=")[2]
    check("the launcher opened the address with a one-time code",
          url.startswith(LOCAL + "/?handoff=") and len(code) >= 40,
          f"{took:.1f}s after the launcher started waiting; code is {len(code)} characters")
    if not code:
        return

    print("\n-- the page loads")
    st, hd, body = req("GET", url)
    html = body.decode("utf-8", "replace")
    check("that address serves the app's own page",
          st == 200 and "text/html" in hd.get("content-type", "") and "<script" in html,
          f"HTTP {st}, {len(body)} bytes")
    srcs = re.findall(r'<script[^>]+src="([^"]+)"', html)
    spends = False
    for src in srcs:
        s2, _h, js = req("GET", LOCAL + (src if src.startswith("/") else "/" + src))
        spends = spends or (s2 == 200 and b"handoff/redeem" in js)
    check("and that page's script is the one that spends the code", spends,
          f"{len(srcs)} script file(s) read")

    print("\n-- what the page does with it")
    st, _h, body = redeem(code)
    got = json.loads(body) if st == 200 else {}
    token = got.get("token", "")
    check("the code signs this computer's browser in",
          st == 200 and bool(token) and got.get("user", {}).get("email") == EMAIL,
          f"HTTP {st}, signed in as {got.get('user', {}).get('email')}")
    bearer = {"Authorization": f"Bearer {token}"}
    st, _h, _b = req("GET", LOCAL + "/api/auth/me", headers=bearer)
    check("the session it was given works", st == 200, f"HTTP {st}")
    st, _h, body = req("GET", LOCAL + "/api/signins", headers=bearer)
    devices = json.loads(body).get("devices", []) if st == 200 else []
    listed = [(d.get("name"), d.get("how"), d.get("current")) for d in devices]
    check("it is listed under Signed-in devices, and named for what it was",
          listed == [("Chrome on Windows", "Signed in when it was set up", True)], str(listed))
    st, _h, _b = redeem(code)
    check("the same code does not work a second time", st == 401, f"HTTP {st}")
    check("no further code can be made now the account is in use", first_run_code(TYPED) == "")

    print("\n-- anyone else")
    # (Another device on the Wi-Fi is pinned by tests/test_first_run_signin.py:
    # this copy listens on 127.0.0.1 only, so nothing off this computer can
    # reach it to be tried.)
    email, c = fresh(1)
    st, _h, _b = redeem(c, **{"CF-Connecting-IP": "203.0.113.9"})
    st2, _h, _b = redeem(c)
    check("a refused attempt uses the code up, even for the right browser afterwards",
          st == 401 and st2 == 401 and sessions(email) == 0, f"HTTP {st} then {st2}")
    carried = [
        ("CF-Connecting-IP, as the web address sends", {"CF-Connecting-IP": "203.0.113.9",
                                                         "X-Forwarded-For": "203.0.113.9"}),
        ("X-Forwarded-For alone", {"X-Forwarded-For": "203.0.113.9"}),
        ("X-Forwarded-For claiming 127.0.0.1", {"X-Forwarded-For": "127.0.0.1"}),
        ("no such header, but asking for the public address",
         {"Host": "priya.safenesthub.in", "Origin": "https://priya.safenesthub.in"}),
        ("another site's page in this computer's browser",
         {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}),
    ]
    for n, (name, headers) in enumerate(carried, start=2):
        email, c = fresh(n)
        st, _h, _b = redeem(c, **headers)
        check(f"refused: {name}", st != 200 and sessions(email) == 0, f"HTTP {st}")

    print("\n-- what was there before still works")
    st, _h, body = req("POST", LOCAL + "/api/auth/handoff", {}, bearer)
    hcode = json.loads(body).get("code", "") if st == 200 else ""
    st2, _h, body2 = redeem(hcode, **{"CF-Connecting-IP": "203.0.113.9",
                                      "X-Forwarded-For": "203.0.113.9",
                                      "Host": "priya.safenesthub.in",
                                      "X-Forwarded-Proto": "https",
                                      "Origin": "https://priya.safenesthub.in"})
    check("the phone's ordinary handoff through the web address is untouched",
          st == 200 and st2 == 200 and bool(json.loads(body2).get("token")),
          f"HTTP {st} then {st2}")
    st, _h, body = req("POST", LOCAL + "/api/auth/login",
                       {"email": EMAIL, "password": PASSWORD})
    check("the password chosen in the first-run window signs in the ordinary way",
          st == 200 and bool(json.loads(body).get("token")), f"HTTP {st}")


box: dict = {}
t0 = time.monotonic()


def the_browser(url: str) -> bool:
    """Stands in for webbrowser.open: be the page, then stop the server."""
    took = time.monotonic() - t0
    try:
        page(url, took)
    except Exception as exc:  # noqa: BLE001
        check("the flow ran to its end", False, repr(exc))
    finally:
        box["server"].should_exit = True
    return True


runner.webbrowser.open = the_browser
print(f"throwaway copy on {LOCAL} (data in {_TMP})\n\n-- the launcher", flush=True)
# In the launcher's own order: the browser thread first, then the app is loaded.
threading.Thread(target=runner.open_browser, args=(LOCAL, PORT, TYPED), daemon=True).start()

import uvicorn  # noqa: E402
from app.main import app  # noqa: E402

box["server"] = uvicorn.Server(uvicorn.Config(
    app, host="127.0.0.1", port=PORT, log_level="warning",
    access_log=False, server_header=False))
_guard = threading.Timer(180, lambda: setattr(box["server"], "should_exit", True))
_guard.daemon = True
_guard.start()
box["server"].run()

bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)} of {len(results)} checks passed"
      + ("" if not bad else "; FAILED: " + "; ".join(bad)), flush=True)
sys.exit(0 if results and not bad else 1)
