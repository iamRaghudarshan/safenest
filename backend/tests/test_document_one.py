"""GET /api/documents/{id}: one row, for opening a search result directly.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_document_one.py -q
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist
from app.models import Document, User
from app.routers import documents as documents_router
from app.security import create_token, hash_password


def _user(db, email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password("x" * 12),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _client(u):
    app = FastAPI()
    app.include_router(documents_router.router)
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {create_token(u)}"
    return c


def _doc(db, uid, **kw) -> Document:
    now = ist.now()
    kw.setdefault("is_trashed", 0)
    d = Document(user_id=uid, created_at=now, updated_at=now, **kw)
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


def test_one_document_has_the_list_row_shape(db):
    u = _user(db)
    d = _doc(db, u.id, title="PAN card", category="id")
    c = _client(u)
    item = c.get(f"/api/documents/{d.id}").json()["item"]
    listed = c.get("/api/documents").json()["items"][0]
    assert item == listed
    assert item["id"] == d.id and item["title"] == "PAN card"


def test_untitled_document_is_reachable_by_id(db):
    # The list's own search does not look at the original file name, so a
    # document with no title could not be opened by pre-filling that search.
    u = _user(db)
    d = _doc(db, u.id, title="", orig_name="IMG_1234.pdf")
    assert _client(u).get(f"/api/documents/{d.id}").status_code == 200


def test_trashed_and_foreign_documents_are_not_found(db):
    u, other = _user(db), _user(db, email="other@example.com")
    trashed = _doc(db, u.id, title="Old", is_trashed=1)
    theirs = _doc(db, other.id, title="Theirs")
    c = _client(u)
    assert c.get(f"/api/documents/{trashed.id}").status_code == 404
    assert c.get(f"/api/documents/{theirs.id}").status_code == 404
    assert c.get("/api/documents/999999").status_code == 404


def test_literal_paths_still_win(db):
    u = _user(db)
    c = _client(u)
    for path in ("folders", "trash", "kinds", "recent"):
        assert c.get(f"/api/documents/{path}").status_code == 200, path
