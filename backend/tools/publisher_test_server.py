"""A throwaway SafeNest PUBLISHER, for looking at the Licences screen for real.

    venv/Scripts/python.exe tools/publisher_test_server.py <work dir> [port]

Starts the real app on 127.0.0.1:<port> (default 8196) against an EMPTY temp
database, as a publisher: its own signing key made a moment ago, fresh random
secrets, no Cloudflare, no push, no email, the tunnel off. Nothing it signs is
valid anywhere else and nothing it does reaches the real records, the real
customers or the live site. It never reads the real licence key: every setting
that backend/.env would supply is replaced below, and it stops if one is not.

It seeds, through the real routes, five licence requests and approves three of
them, then marks one licence as downloaded and one as opened (straight in the
temp database), so the Getting started column has all four steps to show. The
last approval is 90 days for 4 people: the next approve sheet must start there.

Into <work dir> it writes:

    seed.json     the owner's session token and the seeded ids
    mail-*.html   the five getting-started emails, built by the real builders
                  (nothing is sent: this database has no email settings)

An approval made in the browser gets a web address from a stand-in (Cloudflare
is off, so the real reserve step would do nothing): see _reserve_stand_in.
The download page (/get) is the real one, served from backend/storefront; a
request sent from it lands in the temp database.

Then drive a real browser through it:

    node tools/licences_browser_check.mjs <work dir>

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
from datetime import timedelta
from pathlib import Path

if len(sys.argv) < 2:
    sys.exit(__doc__)
WORK = Path(sys.argv[1]).resolve()
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8196
BACKEND = Path(__file__).resolve().parents[1]
WORK.mkdir(parents=True, exist_ok=True)

for _old in Path(tempfile.gettempdir()).glob("safenest-publisher-test-*"):
    shutil.rmtree(_old, ignore_errors=True)       # left by a killed earlier run
_TMP = tempfile.mkdtemp(prefix="safenest-publisher-test-")
atexit.register(shutil.rmtree, _TMP, True)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

_seed = secrets.token_bytes(32)
_pub = Ed25519PrivateKey.from_private_bytes(_seed).public_key().public_bytes(
    serialization.Encoding.Raw, serialization.PublicFormat.Raw)
LOCAL = f"http://127.0.0.1:{PORT}"

# Before anything under `app` is imported: app.config reads these at import,
# and every one of them would otherwise come from the real backend/.env.
os.environ.update({
    "DB_ENGINE": "sqlite",
    "DB_FILE": str(Path(_TMP) / "publisher.db"),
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
    # A publisher, but with a key thrown away at exit. Never the real one.
    "LICENSE_SIGNING_KEY_HEX": _seed.hex(),
    "LICENSE_PUBLIC_KEY_HEX": _pub.hex(),
    "LICENSE_CHECK_URL": "",
    # No Cloudflare, no push, and no real address in anything it writes.
    "CF_API_TOKEN": "", "CF_ZONE_ID": "", "CF_ACCOUNT_ID": "",
    "VAPID_PUBLIC_KEY": "", "VAPID_PRIVATE_KEY": "", "FCM_SERVICE_ACCOUNT": "",
    "PUBLIC_BASE_URL": LOCAL,
    "SITE_BASE_URL": "",
    "LICENCE_DOMAIN": "example.invalid",
    # The startup backup writes to %LOCALAPPDATA%\SafeNest Backups and prunes
    # old snapshots there; a throwaway server must not touch a real copy's.
    "LOCALAPPDATA": str(Path(_TMP) / "localappdata"),
    "APPDATA": str(Path(_TMP) / "appdata"),
    "XDG_DATA_HOME": str(Path(_TMP) / "localappdata"),
})
os.chdir(BACKEND)
sys.path.insert(0, str(BACKEND))

import uvicorn  # noqa: E402

from app import ist, models, onboarding  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import LicenceRequest, License, MailSettings, Release, User  # noqa: E402
from app.security import create_token, hash_password  # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), \
    "must never run against the real database"
assert settings.license_signing_key_hex == _seed.hex(), "must never sign with the real key"
assert not settings.cf_api_token and not settings.licence_hosting_enabled, \
    "must never reach Cloudflare"
assert settings.public_base_url == LOCAL and not settings.site_base_url

Base.metadata.create_all(engine)
db = SessionLocal()
assert db.query(MailSettings).count() == 0, "no email settings, so nothing can be sent"
now = ist.now()
owner = User(name="Owner", email="owner@example.com",
             password_hash=hash_password(secrets.token_urlsafe(16)),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
db.add(owner)
# A published desktop release per platform, as the real publisher has: without
# one there is no personal download link to offer. The file is a stand-in;
# nothing here downloads it.
for plat in ("windows", "mac"):
    stand_in = Path(_TMP) / f"stand-in-{plat}.zip"
    stand_in.write_bytes(b"not a real build")
    db.add(Release(version="3.48", notes="", filename=stand_in.name, path=str(stand_in),
                   size_bytes=stand_in.stat().st_size, sha256="0" * 64, manifest="",
                   platform=plat, is_current=1, published_at=now))
db.commit()
db.refresh(owner)
token = create_token(owner)
db.close()

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

WIN = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17.0 Safari/605.1.15"
PEOPLE = [
    ("Priya Nair", "priya@example.com", WIN, "For our family photos."),
    ("Arun Kumar", "arun@example.com", MAC, ""),
    ("Meera Iyer", "meera@example.com", WIN, ""),
    ("Sanjay Rao", "sanjay@example.com", WIN, "Saw it at my brother's house."),
    ("Divya Menon", "divya@example.com", MAC, ""),
]
auth = {"Authorization": f"Bearer {token}"}
seeded: dict = {"token": token, "base": LOCAL, "requests": {}, "licences": {}}
# Not `with TestClient(...)`: the app's startup must run once, under uvicorn below.
c = TestClient(app, base_url=LOCAL, client=("127.0.0.1", 50200))
for name, email, ua, message in PEOPLE:
    r = c.post("/api/public/licence-request",
               json={"name": name, "email": email, "message": message},
               headers={"User-Agent": ua})
    assert r.status_code == 200, (r.status_code, r.text[:200])
rows = c.get("/api/licence-requests", headers=auth).json()
seeded["requests"] = {r["email"]: r["id"] for r in rows["requests"]}
# The last approval is what the next approve sheet must start from.
for email, body in (("arun@example.com", {"days": 365, "seats": 1}),
                    ("meera@example.com", {"days": 365, "seats": 1}),
                    ("divya@example.com", {"days": 90, "seats": 4})):
    r = c.post(f"/api/licence-requests/{seeded['requests'][email]}/approve",
               json=body, headers=auth)
    assert r.status_code == 200, (r.status_code, r.text[:300])
    seeded["licences"][email] = r.json()["id"]

db = SessionLocal()
# Arun was approved four days ago and has not downloaded. Meera downloaded hers
# three days ago and has not opened it. Divya's copy is running.
arun = db.get(License, seeded["licences"]["arun@example.com"])
arun.created_at = now - timedelta(days=4)
meera = db.get(License, seeded["licences"]["meera@example.com"])
meera.created_at = now - timedelta(days=5)
meera.downloaded_at = now - timedelta(days=3)
meera.downloads = 1
meera.download_platform = "windows"
divya = db.get(License, seeded["licences"]["divya@example.com"])
divya.created_at = now - timedelta(days=9)
divya.downloaded_at = now - timedelta(days=8)
divya.downloads = 2
divya.download_platform = "mac"
divya.checkins = 6
divya.last_seen_at = now - timedelta(hours=5)
divya.last_platform = "mac"
divya.last_version = "3.48"
db.commit()


def _save(name: str, parts: tuple[str, str, str]) -> None:
    subject, _text, html = parts
    (WORK / f"{name}.html").write_text(html, encoding="utf-8")
    print(f"  {name}.html  subject: {subject}", flush=True)


# The emails, built and saved, never sent.
print("emails written, not sent:", flush=True)
sanjay = db.get(LicenceRequest, seeded["requests"]["sanjay@example.com"])
_save("mail-0-request-received", onboarding.request_received(db, sanjay))
_save("mail-1-request-alert", onboarding.request_alert(db, sanjay))
links = onboarding.personal_links(
    db, arun.key_id, onboarding.platforms_for(onboarding.platform_of(db, arun), db))
for n, reason in ((2, "approved"), (3, "again")):
    _save(f"mail-{n}-ready-{reason}", onboarding.ready_email(
        db, name=arun.name, links=links, reason=reason, token=arun.token or ""))
divya.hostname = "divya.example.invalid"          # for the email only; rolled back
_save("mail-4-address-off", onboarding.address_off_email(db, divya, now - timedelta(days=2)))
db.rollback()
db.close()

# The seeding above used up the five requests an hour one visitor is allowed
# (it all came from 127.0.0.1). The browser check sends one more from the
# download page, as a new visitor would, so start that count again.
from app import cftunnel, ratelimit  # noqa: E402
from app.routers import licences as _licences  # noqa: E402

ratelimit.reset()


def _reserve_stand_in(db, lic) -> str:
    """Approving reserves a free web address (licences.reserve_address). That
    asks Cloudflare, which is off here, so the real one would reserve nothing
    and the Approved sheet would have no address to show. This writes the name
    the real one would have tried first, and makes nothing anywhere.

    Put in place AFTER the seeding, so only an approval made in the browser
    gets one and the seeded rows stay as they were.
    """
    if not lic.hostname:
        label = cftunnel.free_name_candidates(lic.name or "", lic.email or "")[0]
        lic.hostname = cftunnel.hostname_for(label)
        lic.tunnel_id = "stand-in"
        lic.tunnel_token = "stand-in-token-made-nothing-0123456789"
        db.commit()
    return lic.hostname


_licences.reserve_address = _reserve_stand_in

seed_file = WORK / "seed.json"
seed_file.write_text(json.dumps(seeded), encoding="utf-8")
atexit.register(lambda: seed_file.unlink(missing_ok=True))
print(f"publisher test server on {LOCAL} (data in {_TMP})", flush=True)
uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
