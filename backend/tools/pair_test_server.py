"""A throwaway SafeNest for testing "Connect my phone" end to end.

    venv/Scripts/python.exe tools/pair_test_server.py <token-file> [port]

Starts the real app on 127.0.0.1:<port> (default 8198) against an EMPTY temp
database, with fresh random secrets and the tunnel off, so nothing it issues is
valid anywhere else and nothing it does reaches the real records. It makes one
owner account (owner@example.com) and writes that account's session token to
<token-file>, which the phone's live test reads to make a QR code:

    SAFENEST_E2E_URL=http://127.0.0.1:8198 SAFENEST_E2E_TOKEN_FILE=<token-file> \
        flutter test test/pair_live_server_test.dart

Stop it with Ctrl+C. Its temp folder is removed on exit, and any left by a
killed run are removed the next time it starts.
"""
from __future__ import annotations

import atexit
import os
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

if len(sys.argv) < 2:
    sys.exit(__doc__)
TOKEN_FILE = Path(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8198

# Before anything under `app` is imported: app.config reads these at import.
for _old in Path(tempfile.gettempdir()).glob("safenest-pair-e2e-*"):
    shutil.rmtree(_old, ignore_errors=True)       # left by a killed earlier run
_TMP = tempfile.mkdtemp(prefix="safenest-pair-e2e-")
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
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn  # noqa: E402

from app import ist, models  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.models import User  # noqa: E402
from app.security import create_token, hash_password  # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), \
    "must never run against the real database"

Base.metadata.create_all(engine)
db = SessionLocal()
now = ist.now()
owner = User(name="Owner", email="owner@example.com",
             password_hash=hash_password(secrets.token_urlsafe(16)),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
db.add(owner)
db.commit()
db.refresh(owner)
TOKEN_FILE.write_text(create_token(owner), encoding="utf-8")
db.close()
atexit.register(lambda: TOKEN_FILE.unlink(missing_ok=True))

from app.main import app  # noqa: E402

print(f"pair test server on http://127.0.0.1:{PORT} (data in {_TMP})", flush=True)
uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
