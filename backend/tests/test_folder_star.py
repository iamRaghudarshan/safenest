"""Starred folders: a folder can be starred like a file, and the Starred view
shows starred folders from anywhere in the tree, as Google Drive does.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_folder_star.py -q
"""
from __future__ import annotations

from tests.test_document_one import _client, _doc, _user


def _folder(c, name, parent=None):
    r = c.post("/api/documents/folders", json={"name": name, "parent_id": parent})
    assert r.status_code == 200, r.text
    return r.json()["item"]


def test_folder_starts_unstarred_and_toggles(db):
    c = _client(_user(db))
    f = _folder(c, "Bank")
    assert f["is_favourite"] == 0
    assert c.post(f"/api/documents/folders/{f['id']}/favourite").json()["is_favourite"] == 1
    listed = c.get("/api/documents?folder=0").json()["folders"]
    assert listed[0]["is_favourite"] == 1
    assert c.post(f"/api/documents/folders/{f['id']}/favourite").json()["is_favourite"] == 0


def test_starred_view_has_starred_folders_from_anywhere(db):
    u = _user(db)
    c = _client(u)
    top = _folder(c, "House")
    inner = _folder(c, "Tax 2025", top["id"])
    _folder(c, "Not starred")
    c.post(f"/api/documents/folders/{inner['id']}/favourite")
    _doc(db, u.id, title="Starred file", is_favorite=1)
    _doc(db, u.id, title="Plain file", is_favorite=0)
    r = c.get("/api/documents?fav=1").json()
    assert [f["name"] for f in r["folders"]] == ["Tax 2025"]
    assert [d["title"] for d in r["items"]] == ["Starred file"]


def test_trashed_starred_folder_leaves_starred_view(db):
    c = _client(_user(db))
    f = _folder(c, "Old")
    c.post(f"/api/documents/folders/{f['id']}/favourite")
    c.delete(f"/api/documents/folders/{f['id']}")
    assert c.get("/api/documents?fav=1").json()["folders"] == []


def test_cannot_star_someone_elses_folder(db):
    owner = _client(_user(db, "a@example.com"))
    f = _folder(owner, "Mine")
    other = _client(_user(db, "b@example.com"))
    assert other.post(f"/api/documents/folders/{f['id']}/favourite").status_code == 404
