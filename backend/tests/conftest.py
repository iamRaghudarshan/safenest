"""Test setup: a throwaway SQLite database and media folder, never the real ones.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q

The environment is pointed at a temporary directory BEFORE anything under `app`
is imported, because app.config and app.database read it at import time. Env
vars win over backend/.env (pydantic-settings), so the secrets still come from
.env but the database and the media tree are a fresh temp copy that is deleted
afterwards. Nothing here can reach MySQL on 3307 or backend/private/.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="safenest-test-")
os.environ["DB_ENGINE"] = "sqlite"
os.environ["DB_FILE"] = str(Path(_TMP) / "test.db")
os.environ["MEDIA_ROOT"] = str(Path(_TMP) / "private")
os.environ["LICENSED_MODE"] = "false"

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import models  # noqa: E402,F401  (registers every table on Base)
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), \
    "tests must never run against the real database"


@pytest.fixture(autouse=True)
def fresh_db():
    """Every test starts from empty tables."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _clear_rate_limits():
    from app import ratelimit
    ratelimit._buckets.clear()
    yield


def pytest_sessionfinish(session, exitstatus):
    try:
        engine.dispose()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
