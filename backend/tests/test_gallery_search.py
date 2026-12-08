"""The Media page's own search box: words AND looks, with no switch to find.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_gallery_search.py -q
"""
from __future__ import annotations

from datetime import date

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routers import gallery as gallery_router
from app.security import create_token

from test_search import _looks, _photo, _user


def _media(u, q, **params):
    app = FastAPI()
    app.include_router(gallery_router.router)
    r = TestClient(app).get("/api/gallery", params={"q": q, **params},
                            headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    return r.json()


def _ids(res):
    return [i["id"] for i in res["items"]]


def test_gold_finds_jewellery_and_gold_looking_photos(db, monkeypatch):
    u = _user(db)
    ring = _photo(db, u.id, "a1", labels=["jewellery"])
    chain = _photo(db, u.id, "a2", labels=["jewellery"])
    coin = _photo(db, u.id, "a3")                         # no words, only looks
    _photo(db, u.id, "a4", labels=["beach"])              # nothing to do with it
    _looks(monkeypatch, {chain: 0.09, ring: 0.04, coin: 0.06})
    res = _media(u, "gold")
    # Words (the jewellery label) first, best-looking first; then look-alikes.
    assert _ids(res) == [chain, ring, coin]
    assert [i["matched"] for i in res["items"]] == ["text", "text", "looks"]
    assert res["total"] == 3


def test_looks_obey_the_page_filters(db, monkeypatch):
    u = _user(db)
    fav = _photo(db, u.id, "f1")
    other = _photo(db, u.id, "f2")
    binned = _photo(db, u.id, "f3", trashed=1)
    from app.models import GalleryPhoto
    db.query(GalleryPhoto).filter(GalleryPhoto.id == fav).update({"is_favorite": 1})
    db.commit()
    _looks(monkeypatch, {fav: 0.05, other: 0.07, binned: 0.09})
    assert _ids(_media(u, "quokka")) == [other, fav]
    assert _ids(_media(u, "quokka", fav=1)) == [fav]


def test_paging_through_a_mixed_search(db, monkeypatch):
    u = _user(db)
    ids = [_photo(db, u.id, f"p{k}", taken=date(2024, 1, 1 + k)) for k in range(5)]
    _looks(monkeypatch, {i: 0.04 + k / 100 for k, i in enumerate(ids)})
    first = _media(u, "zephyr", limit=2)
    rest = _media(u, "zephyr", limit=2, offset=2)
    assert first["total"] == 5
    assert _ids(first) + _ids(rest) == list(reversed(ids))[:4]


def test_words_still_answer_without_the_vision_model(db):
    u = _user(db)
    named = _photo(db, u.id, "gold-rate-card")
    _photo(db, u.id, "x1")
    assert named in _ids(_media(u, "gold"))
    assert _ids(_media(u, "qwertyuiop")) == []


def test_a_label_word_also_finds_untagged_lookalikes(db, monkeypatch):
    u = _user(db)
    tagged = _photo(db, u.id, "b1", labels=["beach"])
    untagged = _photo(db, u.id, "b2")
    _photo(db, u.id, "b3", labels=["dog"])
    _looks(monkeypatch, {untagged: 0.08, tagged: 0.05})
    assert _ids(_media(u, "beach")) == [tagged, untagged]   # tag first, then looks
    # A category chosen from the chips stays exact.
    assert _ids(_media(u, "", label="beach")) == [tagged]
