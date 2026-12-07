"""The one search box: every module, any word order, typos, permissions.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_search.py -q
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist
from app.models import (Album, CreditCard, Document, DocumentFolder, Expense,
                        GalleryPhoto, Habit, Memory, Note, NoteItem, Person,
                        PhotoLabel, User, UserModule, VaultItem)
from app.routers import search as search_router
from app.routers.search import _distance, parse
from app.security import create_token, hash_password


def _user(db, role="admin", email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password("x" * 12),
             role=role, status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _search(u, q):
    app = FastAPI()
    app.include_router(search_router.router)
    c = TestClient(app)
    r = c.get("/api/search", params={"q": q},
              headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.status_code == 200, r.text
    return r.json()


def _titles(res, kind):
    for g in res["groups"]:
        if g["kind"] == kind:
            return [i["title"] for i in g["items"]]
    return []


def _seed(db, uid):
    now = ist.now()
    db.add_all([
        Document(user_id=uid, title="PAN card", category="id", doc_number="ABCDE1234F",
                 is_trashed=0, created_at=now, updated_at=now),
        Document(user_id=uid, title="Rental agreement", category="property",
                 ocr_text="This agreement between the landlord and tenant",
                 is_trashed=0, created_at=now, updated_at=now),
        Document(user_id=uid, title="Old PAN copy", is_trashed=1, created_at=now,
                 updated_at=now),
        DocumentFolder(user_id=uid, name="Tax papers", is_trashed=0, created_at=now),
        Expense(user_id=uid, kind="expense", category="Electricity bill",
                amount=Decimal("2450"), txn_date=date(2025, 3, 4), note="March",
                created_at=now, updated_at=now),
        Expense(user_id=uid, kind="expense", category="Petrol", amount=Decimal("900"),
                txn_date=date(2026, 1, 2), created_at=now, updated_at=now),
        CreditCard(user_id=uid, bank="HDFC Bank", last4="4321", created_at=now),
        VaultItem(user_id=uid, title="Netbanking", username="raghu",
                  password_enc="secret-hdfc", created_at=now),
        Habit(user_id=uid, name="Morning walk", kind="build", goal_type="daily"),
        Memory(user_id=uid, body="Parked the car on level 3 near the lift",
               said_at=now, created_at=now),
        Album(user_id=uid, name="Goa trip", created_at=now),
        Person(user_id=uid, name="Meera", is_hidden=0),
    ])
    note = Note(user_id=uid, title="Shopping", kind="checklist", labels='["home"]',
                is_trashed=0, archived=0, created_at=now, updated_at=now)
    db.add(note)
    db.commit()
    db.add(NoteItem(note_id=note.id, user_id=uid, text="Basmati rice"))
    p = GalleryPhoto(user_id=uid, filename="a.jpg", caption="", place="Goa",
                     taken_at=date(2024, 12, 25), is_trashed=0, kind="photo")
    db.add(p)
    db.commit()
    db.add(PhotoLabel(user_id=uid, photo_id=p.id, label="beach", score=0.9))
    db.commit()


def test_new_modules_are_searchable(db):
    u = _user(db)
    _seed(db, u.id)
    assert _titles(_search(u, "rice"), "notes") == ["Shopping"]       # checklist item
    assert _titles(_search(u, "walk"), "habits") == ["Morning walk"]
    assert _titles(_search(u, "parked car"), "memories")
    assert _titles(_search(u, "goa"), "albums") == ["Goa trip"]
    assert _titles(_search(u, "tax"), "folders") == ["Tax papers"]
    assert _titles(_search(u, "meera"), "people") == ["Meera"]
    assert _search(u, "beach")["total"] >= 1                          # photo label
    assert _search(u, "goa")["groups"]                                 # photo place


def test_word_order_and_typos(db):
    u = _user(db)
    _seed(db, u.id)
    assert _titles(_search(u, "bill electricity"), "expenses") == ["Electricity bill"]
    assert _titles(_search(u, "hdcf"), "cards") == ["HDFC Bank"]      # swapped letters
    assert _titles(_search(u, "electrcity"), "expenses") == ["Electricity bill"]
    assert _titles(_search(u, "agreemnt"), "documents") == ["Rental agreement"]


def test_module_word_beside_other_words_does_not_hide_other_modules(db):
    u = _user(db)
    _seed(db, u.id)
    # Was: "pan card" searched only Cards for "pan" and found nothing.
    assert _titles(_search(u, "pan card"), "documents") == ["PAN card"]
    # A module word on its own lists that module.
    assert _titles(_search(u, "show my cards"), "cards") == ["HDFC Bank"]


def test_amounts_dates_synonyms_and_scan_text(db):
    u = _user(db)
    _seed(db, u.id)
    assert _titles(_search(u, "2,450"), "expenses") == ["Electricity bill"]
    assert _titles(_search(u, "fuel"), "expenses") == ["Petrol"]       # synonym
    assert _titles(_search(u, "expenses 2025"), "expenses") == ["Electricity bill"]
    hits = [i for g in _search(u, "landlord")["groups"] for i in g["items"]]
    assert hits and hits[0]["title"] == "Rental agreement" and hits[0]["inside"]


def test_trash_and_secrets_never_match(db):
    u = _user(db)
    _seed(db, u.id)
    assert _titles(_search(u, "old pan copy"), "documents") == []
    assert _titles(_search(u, "secret"), "vault") == []
    assert _titles(_search(u, "netbanking"), "vault") == ["Netbanking"]


def test_permissions_are_respected(db):
    owner = _user(db)
    _seed(db, owner.id)
    member = _user(db, role="user", email="kid@example.com")
    now = ist.now()
    db.add(VaultItem(user_id=member.id, title="Game login", created_at=now))
    db.add(UserModule(user_id=member.id, module_key="notes", can_view=1))
    db.commit()
    assert _titles(_search(member, "game"), "vault") == []


def test_relaxed_when_nothing_matches_every_word(db):
    u = _user(db)
    _seed(db, u.id)
    res = _search(u, "morning walk zzzqqq")
    assert res.get("relaxed") and _titles(res, "habits") == ["Morning walk"]


def test_parse_months_do_not_eat_ordinary_words():
    p = parse("decision market junk")
    assert p["month"] is None and p["terms"] == ["decision", "market", "junk"]
    assert parse("expenses march 2025")["month"] == 3
    assert parse("you may come")["month"] is None


def test_distance_counts_a_swap_as_one():
    assert _distance("hdcf", "hdfc", 1) == 1
    assert _distance("insurence", "insurance", 2) == 1
