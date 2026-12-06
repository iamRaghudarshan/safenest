"""Regression tests for the December 2026 performance/correctness review.

  * expense totals were summed over the first 300 rows listed, not the month;
  * the Notes label filter ran in Python AFTER `LIMIT 1000`, so a label view
    on a big library silently missed notes (and each note cost a query);
  * file routes held their pooled DB connection for the whole transfer,
    because FastAPI closes a Depends(get_db) session only after the last byte;
  * signed media URLs changed every second, so nothing could be cached;
  * startup put every lookup index on gallery_photos, whatever its table.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import json
import os
from datetime import date
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import ist, storage
from app.database import engine
from app.models import Document, Expense, GalleryPhoto, Note, NoteItem, User
from app.security import create_token, hash_password


def _client(*routers) -> TestClient:
    app = FastAPI()
    for r in routers:
        app.include_router(r)
    return TestClient(app)


def _admin(db) -> User:
    now = ist.now()
    u = User(name="Owner", email="owner@example.com",
             password_hash=hash_password("correct horse battery staple"),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _auth(u: User) -> dict:
    return {"Authorization": f"Bearer {create_token(u)}"}


# ------------------------------------------------------------------ expenses --

def test_expense_totals_cover_the_whole_month_not_the_first_300_rows(db):
    from app.routers import expenses
    u = _admin(db)
    now = ist.now()
    rows = []
    for i in range(320):
        rows.append(Expense(user_id=u.id, kind="expense", category="Food",
                            amount=Decimal("10.50"), txn_date=date(2026, 5, 1 + i % 28),
                            created_at=now, updated_at=now))
    for i in range(5):
        rows.append(Expense(user_id=u.id, kind="income", category="Salary",
                            amount=Decimal("1000"), txn_date=date(2026, 5, 2),
                            created_at=now, updated_at=now))
    # Outside the month and another user's: neither may count.
    rows.append(Expense(user_id=u.id, kind="expense", category="Food",
                        amount=Decimal("999"), txn_date=date(2026, 6, 1),
                        created_at=now, updated_at=now))
    rows.append(Expense(user_id=u.id, kind="expense", category="Food",
                        amount=Decimal("999"), txn_date=date(2026, 4, 30),
                        created_at=now, updated_at=now))
    rows.append(Expense(user_id=u.id + 1, kind="expense", category="Food",
                        amount=Decimal("999"), txn_date=date(2026, 5, 3),
                        created_at=now, updated_at=now))
    db.add_all(rows)
    db.commit()

    r = _client(expenses.router).get("/api/expenses?month=2026-05", headers=_auth(u))
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 300                 # the list is still capped
    assert body["totals"]["expense"] == pytest.approx(320 * 10.50)
    assert body["totals"]["income"] == pytest.approx(5000.0)

    only = _client(expenses.router).get("/api/expenses?month=2026-05&kind=income",
                                        headers=_auth(u)).json()
    assert len(only["items"]) == 5
    assert only["totals"] == {"income": 5000.0, "expense": 0.0}

    december = _client(expenses.router).get("/api/expenses?month=2026-12",
                                            headers=_auth(u)).json()
    assert december["items"] == [] and december["totals"] == {"income": 0.0, "expense": 0.0}


# --------------------------------------------------------------------- notes --

def test_notes_label_filter_reaches_past_the_first_1000_notes(db):
    from app.routers import notes
    u = _admin(db)
    now = ist.now()
    # 1000 pinned, unlabelled notes sort ahead of everything else...
    db.add_all([Note(user_id=u.id, title=f"n{i}", body="", kind="note",
                     labels="[]", pinned=1, archived=0, is_trashed=0, position=0,
                     created_at=now, updated_at=now) for i in range(1000)])
    # ...so these used to fall outside LIMIT 1000 before the label was applied.
    hit = Note(user_id=u.id, title="tax", body="", kind="checklist",
               labels=json.dumps(["work", "बिल"]), pinned=0, archived=0,
               is_trashed=0, position=0, created_at=now, updated_at=now)
    near_miss = Note(user_id=u.id, title="homework", body="", kind="note",
                     labels=json.dumps(["homework"]), pinned=0, archived=0,
                     is_trashed=0, position=0, created_at=now, updated_at=now)
    db.add_all([hit, near_miss])
    db.commit()
    db.add_all([NoteItem(note_id=hit.id, user_id=u.id, text="second", checked=1, position=1),
                NoteItem(note_id=hit.id, user_id=u.id, text="first", checked=0, position=0)])
    db.commit()

    c = _client(notes.router)
    work = c.get("/api/notes?label=work", headers=_auth(u)).json()
    assert [n["title"] for n in work["items"]] == ["tax"]       # not "homework"
    # Checklist lines still arrive, in order, from the batched lookup.
    assert [it["text"] for it in work["items"][0]["items"]] == ["first", "second"]

    hindi = c.get("/api/notes?label=बिल", headers=_auth(u)).json()
    assert [n["title"] for n in hindi["items"]] == ["tax"]

    everything = c.get("/api/notes", headers=_auth(u)).json()
    assert len(everything["items"]) == 1000
    assert sorted(everything["labels"]) == sorted(["work", "बिल", "homework"])


# ------------------------------------------------- file routes free the pool --

@pytest.fixture
def pool_seen_while_streaming(monkeypatch):
    """Records how many pooled connections are checked out at the moment each
    FileResponse starts sending — which is when FastAPI would still be holding
    a Depends(get_db) session that the route did not release."""
    seen: list[int] = []
    original = FileResponse.__call__

    async def spy(self, scope, receive, send):
        seen.append(engine.pool.checkedout())
        return await original(self, scope, receive, send)

    monkeypatch.setattr(FileResponse, "__call__", spy)
    return seen


def test_gallery_media_releases_its_connection_before_streaming(db, pool_seen_while_streaming):
    from app.routers import gallery
    from app.signing import sign
    u = _admin(db)
    now = ist.now()
    db.add(GalleryPhoto(user_id=u.id, filename="a.jpg", kind="photo", is_trashed=0,
                        created_at=now, updated_at=now))
    db.commit()
    uid = u.id
    db.close()                       # the test's own session holds nothing either
    storage.save(storage.GALLERY, uid, storage.THUMB, "a.jpg", b"\xff\xd8\xff fake jpeg")

    name = f"{storage.THUMB}/a.jpg"
    r = _client(gallery.router).get(f"/api/gallery/media/{name}?t={sign(uid, name)}")
    assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")
    assert r.headers["cache-control"] == "private, max-age=3600"
    assert pool_seen_while_streaming == [0]


def test_document_file_and_thumb_release_their_connection(db, pool_seen_while_streaming):
    from app.routers import documents
    u = _admin(db)
    now = ist.now()
    d = Document(user_id=u.id, title="Passport", category="id", filename="p.pdf",
                 orig_name="passport.pdf", mime="application/pdf", ext="pdf",
                 size_bytes=10, has_thumb=1, is_trashed=0, created_at=now, updated_at=now)
    db.add(d)
    db.commit()
    doc_id, uid, headers = d.id, u.id, _auth(u)
    db.close()
    storage.save(storage.DOCUMENTS, uid, storage.ORIGINAL, "p.pdf", b"%PDF-1.4 test")
    storage.save(storage.DOCUMENTS, uid, storage.THUMB, "p.pdf.jpg", b"\xff\xd8\xff")

    c = _client(documents.router)
    assert c.get(f"/api/documents/{doc_id}/file", headers=headers).status_code == 200
    assert c.get(f"/api/documents/{doc_id}/thumb", headers=headers).status_code == 200
    assert pool_seen_while_streaming == [0, 0]


def test_document_upload_is_streamed_and_still_validated(db):
    from app.routers import documents
    u = _admin(db)
    c = _client(documents.router)
    ok = c.post("/api/documents", headers=_auth(u),
                files={"file": ("bill.pdf", b"%PDF-1.4 hello", "application/pdf")},
                data={"title": "Bill"})
    assert ok.status_code == 200, ok.text
    item = ok.json()["item"]
    assert item["size_bytes"] == len(b"%PDF-1.4 hello") and item["ext"] == "pdf"
    stored = db.query(Document).get(item["id"]).filename
    path = storage.media_path(storage.DOCUMENTS, u.id, storage.ORIGINAL, stored)
    with open(path, "rb") as fh:
        assert fh.read() == b"%PDF-1.4 hello"

    bad = c.post("/api/documents", headers=_auth(u),
                 files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 415
    empty = c.post("/api/documents", headers=_auth(u),
                   files={"file": ("e.pdf", b"", "application/pdf")})
    assert empty.status_code == 400


# ------------------------------------------------------ stable signed URLs --

def test_signed_media_urls_are_stable_and_never_shorter_than_the_ttl(monkeypatch):
    from app import signing
    t0 = 1_800_000_000 + 17          # an arbitrary second inside an hour
    monkeypatch.setattr(signing.time, "time", lambda: t0)
    a = signing.sign(7, "thumb/x.jpg", ttl=86400)
    monkeypatch.setattr(signing.time, "time", lambda: t0 + 600)
    b = signing.sign(7, "thumb/x.jpg", ttl=86400)
    assert a == b                    # same URL for the bucket: the cache can work
    exp = int(a.split(".")[0])
    assert 86400 <= exp - (t0 + 600) <= 86400 + 3600
    assert signing.verify(7, "thumb/x.jpg", b)
    assert not signing.verify(8, "thumb/x.jpg", b)
    # A short-lived link stays short-lived.
    short = int(signing.sign(7, "x", ttl=60).split(".")[0])
    assert 60 <= short - (t0 + 600) <= 75


# ------------------------------------------------------------------ indexes --

def test_startup_indexes_land_on_their_own_tables_and_rerun_cleanly():
    from app import main
    main._ensure_indexes()
    main._ensure_indexes()           # idempotent
    with engine.connect() as c:
        got = {(n, t) for n, t in c.execute(text(
            "SELECT name, tbl_name FROM sqlite_master WHERE type = 'index'"))}
    for name, table, _cols in main._LOOKUP_INDEXES:
        assert (name, table) in got, f"{name} missing on {table}"
    assert ("ix_documents_content_hash", "documents") in got
    assert ("ix_gallery_photos_filename", "gallery_photos") in got
