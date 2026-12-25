"""A throwaway copy somebody has just installed, for looking at the welcome
screen for real.

    venv/Scripts/python.exe tools/welcome_test_server.py <work dir> [port]

Starts the real app on 127.0.0.1:<port> (default 8197) against an EMPTY temp
database, as a new copy: one owner (Priya), no web address, no phone, no spare
copy. No signing key, no Cloudflare, no push, no email, the tunnel off. Nothing
it does reaches the real records, the real customers or the live site, and every
setting that backend/.env would supply is replaced below.

Three things a throwaway cannot do for real are stood in for INSIDE THIS
PROCESS, so the screen's buttons can be pressed and the real routes answer:

  the free-address supplier   "which names are free" and "take this name" are
                              answered here. No name is reserved and no tunnel
                              is made; the address lands in the temp database
                              only. `taken` is always taken, so a refusal can be
                              seen too.
  the copy tool's build       pressing "Make the spare copy" runs a three-second
                              stand-in that writes one small folder in the temp
                              directory. The real one copies this machine's app
                              to the Desktop, which a check must never do.
  this computer itself        the firewall, "start with the computer" and "don't
                              sleep" are answered from a note in memory, never
                              read from or written to this PC. The Wi-Fi address
                              in the QR code is made up.

The phone IS real: the browser check redeems the screen's own QR code at the
real route, with the phone app's User-Agent.

Into <work dir> it writes seed.json: the address, the owner's session token and
a plain member's (who must be sent Home, not shown the steps).

Two routes exist only here, for the checks to set a scene:

    POST /__test/firewall {"allowed": false}    Windows hides this computer
    POST /__test/app-links {"android": "https://...", "ios": "https://..."}
    POST /__test/kept-address {"name": "priya", "ask": 2, "fetch": 8}
                                                start the first-start ask for a
                                                kept address, as a licensed copy
                                                does (reserved_address.py); the
                                                supplier and connector are stand-ins
                                                where /connect says the phone app is

Set FRONTEND_DIST to try a build that is not the live one:

    FRONTEND_DIST=<folder> venv/Scripts/python.exe tools/welcome_test_server.py <work dir>

Then drive a real browser through it:

    node tools/welcome_browser_check.mjs <work dir>

Stop it with Ctrl+C. Its temp folder is removed on exit, and any left by a
killed run are removed the next time it starts.
"""
from __future__ import annotations

import atexit
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from pathlib import Path

if len(sys.argv) < 2:
    sys.exit(__doc__)
WORK = Path(sys.argv[1]).resolve()
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8197
BACKEND = Path(__file__).resolve().parents[1]
WORK.mkdir(parents=True, exist_ok=True)

for _old in Path(tempfile.gettempdir()).glob("safenest-welcome-test-*"):
    shutil.rmtree(_old, ignore_errors=True)       # left by a killed earlier run
_TMP = tempfile.mkdtemp(prefix="safenest-welcome-test-")
atexit.register(shutil.rmtree, _TMP, True)
LOCAL = f"http://127.0.0.1:{PORT}"
DOMAIN = "safenesthub.in"

# Before anything under `app` is imported: app.config reads these at import,
# and every one of them would otherwise come from the real backend/.env.
os.environ.update({
    "DB_ENGINE": "sqlite",
    "DB_FILE": str(Path(_TMP) / "welcome.db"),
    "MEDIA_ROOT": str(Path(_TMP) / "private"),
    "LICENSED_MODE": "false",
    "SAFENEST_NO_TUNNEL": "1",
    # Random, so a token or link this server signs is worthless anywhere else.
    "JWT_SECRET": secrets.token_urlsafe(48),
    "JWT_SECRET_LEGACY": "",
    "MEDIA_SECRET": secrets.token_urlsafe(48),
    "MEDIA_SECRET_LEGACY": "",
    "VAULT_KEY_HEX": secrets.token_hex(32),
    "VAULT_KEY_LEGACY_HEX": "",
    # Not a publisher: a copy somebody is setting up has no signing key.
    "LICENSE_SIGNING_KEY_HEX": "",
    "LICENSE_CHECK_URL": "",
    # No Cloudflare, no push, and no address until the screen chooses one.
    "CF_API_TOKEN": "", "CF_ZONE_ID": "", "CF_ACCOUNT_ID": "",
    "VAPID_PUBLIC_KEY": "", "VAPID_PRIVATE_KEY": "", "FCM_SERVICE_ACCOUNT": "",
    "PUBLIC_BASE_URL": "",
    "SITE_BASE_URL": "",
    # The startup backup writes to %LOCALAPPDATA%\SafeNest Backups and prunes
    # old snapshots there; a throwaway server must not touch a real copy's.
    "LOCALAPPDATA": str(Path(_TMP) / "localappdata"),
    "APPDATA": str(Path(_TMP) / "appdata"),
    "XDG_DATA_HOME": str(Path(_TMP) / "localappdata"),
})
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

import uvicorn  # noqa: E402

from starlette.responses import JSONResponse  # noqa: E402
from starlette.routing import Route  # noqa: E402

from app import autostart, bundler, cfbinary, ist, keepawake, lanaccess, models, tunnelrun  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import MailSettings, User  # noqa: E402
from app.routers import connectpage, hosting  # noqa: E402
from app.security import create_token, hash_password  # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), \
    "must never run against the real database"
assert not settings.is_publisher, "a new copy holds no signing key"
assert not settings.cf_api_token and not settings.licence_hosting_enabled, \
    "must never reach Cloudflare"
assert not settings.public_base_url and not settings.site_base_url

# ------------------------------------------------- the stand-in supplier ---
_TAKEN = {"taken", "app", "www"}


def _supplier(method: str, path: str, **kw) -> dict:
    """Answers what the real supplier would, and touches nothing."""
    kw.pop("ctx", None)
    if path.endswith("/check-many"):
        names = (kw.get("json") or {}).get("names") or []
        return {"free": [n for n in names if n not in _TAKEN]}
    if path.endswith("/check"):
        name = (kw.get("params") or {}).get("name", "")
        if name in _TAKEN:
            return {"ok": False, "reason": f"{name}.{DOMAIN} is taken. Try another name."}
        return {"ok": True, "reason": ""}
    if path.endswith("/release"):
        return {}
    if path.endswith("/address") and method == "POST":
        name = (kw.get("json") or {}).get("name", "")
        time.sleep(1.5)            # long enough to see "Setting up your address"
        return {"url": f"https://{name}.{DOMAIN}", "hostname": f"{name}.{DOMAIN}",
                "tunnel_id": "stand-in", "tunnel_token": "stand-in"}
    raise AssertionError(f"the stand-in supplier was asked something new: {method} {path}")


hosting._ask_supplier = _supplier
hosting._licence_ctx = lambda: {"licence": "stand-in", "machine_id": "m" * 64,
                                "issuer": "http://supplier.invalid"}
hosting._holder = lambda: ("Priya Sharma", "priya@example.com")
hosting.free_domain = lambda: DOMAIN
hosting._wait_public_dns = lambda host, budget=30: True
cfbinary.ensure = lambda timeout=240: "stand-in"
tunnelrun.restart = lambda: None

# ---------------------------------------------- the stand-in for the copy ---
def _build(platform, include_data, out_root=None, progress=lambda step, pct: None, **kw):
    """Three seconds, one small folder in the temp directory. The real build
    copies this machine's whole app to the Desktop."""
    for pct, step in ((10, "Getting ready"), (45, "Copying photos and files"),
                      (80, "Copying records"), (95, "Finishing")):
        progress(step, pct)
        time.sleep(0.75)
    mine = bool(kw.get("user_id"))
    folder = Path(_TMP) / "copies" / f"SafeNest-for-{platform.title()}{kw.get('folder_suffix', '')}"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "stand-in.txt").write_text("not a real copy", encoding="utf-8")
    return {"platform": platform, "folder": str(folder), "bytes": 15,
            "media_files": 0, "with_data": bool(include_data), "database": True,
            "scope": "mine" if mine else "all", "app_name": "SafeNest",
            "launcher": "Start SafeNest (Mac).command" if platform == "mac"
                        else "Start SafeNest (Windows).bat"}


bundler.build = _build
bundler.installed_root = lambda: None
bundler.default_output_root = lambda: Path(_TMP) / "copies"

# ------------------------------------------ the stand-in for this computer ---
# Everything the app would read from or change on this PC, kept in memory.
_pc = {"firewall": True, "startup": False, "awake": False}
lanaccess.exists = lambda: _pc["firewall"]
lanaccess.on_private_network = lambda: True
lanaccess.networks = lambda: [{"name": "Home Wi-Fi", "category": "Private"}]
lanaccess.ensure = lambda elevate=False: (_pc.__setitem__("firewall", True) or True, "")
lanaccess.make_private = lambda elevate=True: (True, "")
lanaccess.remove = lambda: not _pc.__setitem__("firewall", False)
lanaccess.lan_url = lambda port=None: f"http://192.168.1.20:{port or PORT}"
lanaccess.wifi_name = lambda: "Home Wi-Fi"
autostart.status = lambda: {"enabled": _pc["startup"], "supported": True, "path": ""}
autostart.enable = lambda: (_pc.__setitem__("startup", True), autostart.status())[1]
autostart.disable = lambda: (_pc.__setitem__("startup", False), autostart.status())[1]
keepawake.status = lambda: {"supported": True, "enabled": _pc["awake"]}
keepawake.set_enabled = lambda on: (_pc.__setitem__("awake", bool(on)), keepawake.status())[1]

# ------------------------------- where /connect says the phone app is ---
# A new copy has no licence to read the supplier's site from, so the page
# would name no download. The check sets one to see both pictures.
_links = {"android": "", "ios": ""}
connectpage.android_url = lambda: _links["android"]
connectpage.ios_url = lambda: _links["ios"]

# ------------------------------------------------------------ the people ---
Base.metadata.create_all(engine)
db = SessionLocal()
assert db.query(MailSettings).count() == 0, "no email settings, so nothing can be sent"
now = ist.now()
owner = User(name="Priya Sharma", email="priya@example.com",
             password_hash=hash_password(secrets.token_urlsafe(16)),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
member = User(name="Arjun Sharma", email="arjun@example.com",
              password_hash=hash_password(secrets.token_urlsafe(16)),
              role="user", status="active", token_version=0, failed_logins=0,
              created_at=now, updated_at=now)
db.add_all([owner, member])
db.commit()
db.refresh(owner)
db.refresh(member)
seed = {"base": LOCAL, "token": create_token(owner), "member_token": create_token(member),
        "domain": DOMAIN}
db.close()

from app.main import app  # noqa: E402



async def _firewall(request):
    _pc["firewall"] = bool((await request.json()).get("allowed"))
    return JSONResponse({"allowed": _pc["firewall"]})

async def _app_links(request):
    body = await request.json()
    _links.update({"android": str(body.get("android") or ""), "ios": str(body.get("ios") or "")})
    return JSONResponse(_links)

async def _kept_address(request):
    """A licensed copy's first start, with an address kept for it.

    This server is not in licensed mode (the licence gate would block every
    screen), so the asker's own "should I ask?" is stood in for. Everything
    after it is the real code: the progress the welcome screen reads, the save,
    the marker. `ask` and `fetch` are the seconds the supplier and the connector
    download take.
    """
    import threading as _th
    from app import reserved_address as ra
    body = await request.json()
    name = str(body.get("name") or "priya")
    ask_s, fetch_s = float(body.get("ask", 2)), float(body.get("fetch", 8))
    marks = Path(_TMP) / "kept-address"
    marks.mkdir(exist_ok=True)

    def ask(ctx, port):
        time.sleep(ask_s)
        return {"hostname": f"{name}.{DOMAIN}", "url": f"https://{name}.{DOMAIN}",
                "tunnel_token": "stand-in-connector-token-0123456789", "tunnel_id": "stand-in"}

    def ensure(timeout=240):
        time.sleep(fetch_s)
        return "stand-in"

    ra.wanted = lambda db, directory=None: not ra._has_address(db) and not ra.asked(directory)
    ra._ask = ask
    cfbinary.ensure = ensure
    with ra._lock:
        ra._first.update(going=True, since=time.monotonic(), host="")
        ra._answered.clear()
        ra._thread = _th.Thread(target=ra._run, args=(marks,), daemon=True)
        ra._thread.start()
    return JSONResponse({"asking": True})

# First in the list: the web app is mounted at "/" and would answer for it.
app.router.routes.insert(0, Route("/__test/firewall", _firewall, methods=["POST"]))
app.router.routes.insert(0, Route("/__test/app-links", _app_links, methods=["POST"]))
app.router.routes.insert(0, Route("/__test/kept-address", _kept_address, methods=["POST"]))

(WORK / "seed.json").write_text(json.dumps(seed, indent=1), encoding="utf-8")
print(f"\nA new copy is at {LOCAL} (owner: Priya, nothing set up).")
print(f"seed.json is in {WORK}")
print(f"Web app served from: {os.environ.get('FRONTEND_DIST') or 'frontend/dist (the live build)'}")
print("Next:  node tools/welcome_browser_check.mjs", WORK, "\n", flush=True)

uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
