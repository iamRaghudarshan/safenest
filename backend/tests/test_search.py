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
    # The live "PAN card" may come back by meaning; the binned copy never does.
    assert "Old PAN copy" not in _titles(_search(u, "old pan copy"), "documents")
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


# ── photos: by words, by who, by what, and by how they look ──────────────────

def _photo(db, uid, name, labels=(), people=(), taken=date(2025, 6, 1), **kw):
    from app.models import PhotoPerson
    p = GalleryPhoto(user_id=uid, filename=name + ".jpg", orig_name=name + ".jpg",
                     caption=kw.get("caption", ""), place=kw.get("place"),
                     taken_at=taken, is_trashed=kw.get("trashed", 0), kind="photo")
    db.add(p)
    db.commit()
    for lab in labels:
        db.add(PhotoLabel(user_id=uid, photo_id=p.id, label=lab, score=0.9))
    for person in people:
        db.add(PhotoPerson(photo_id=p.id, person_id=person))
    db.commit()
    return p.id


def _photo_ids(res):
    for g in res["groups"]:
        if g["kind"] == "photos":
            return [i["id"] for i in g["items"]]
    return []


def _looks(monkeypatch, found: dict, seen: list | None = None):
    """Stand in for the vision model: `found` is {photo id: margin}."""
    from app import photoindex, vision

    def fake_search(db, uid, query, limit=300, within=None, floor=None):
        if seen is not None:
            seen.append((query, None if within is None else set(within)))
        hits = [(i, m) for i, m in found.items() if within is None or i in within]
        return sorted((h for h in hits if h[1] >= 0.03), key=lambda h: -h[1])[:limit]

    monkeypatch.setattr(vision, "clip_available", lambda: True)
    monkeypatch.setattr(photoindex, "search", fake_search)
    monkeypatch.setattr(photoindex, "margins",
                        lambda db, uid, query, ids: {i: found[i] for i in ids if i in found})


def test_a_label_is_not_guessed_from_a_near_spelling(db):
    u = _user(db)
    cake = _photo(db, u.id, "c1", labels=["cake"])
    desert = _photo(db, u.id, "d1", labels=["desert"])
    assert _photo_ids(_search(u, "lake")) == []            # one letter from "cake"
    assert _photo_ids(_search(u, "dessert")) == [cake]     # not the desert
    assert _photo_ids(_search(u, "desert")) == [desert]
    assert _photo_ids(_search(u, "cakes")) == [cake]       # plural
    assert _photo_ids(_search(u, "desrt")) == []           # too short to guess at


def test_everyday_words_for_what_is_in_a_photo(db):
    u = _user(db)
    dog = _photo(db, u.id, "p1", labels=["dog"])
    bike = _photo(db, u.id, "p2", labels=["motorbike"])
    res = _search(u, "puppy")
    assert _photo_ids(res) == [dog]
    assert res["groups"][0]["items"][0]["why"] == "what is in it"
    assert _photo_ids(_search(u, "bike")) == [bike]
    # A money synonym must not leak in: "ticket" means trains for expenses only.
    train = _photo(db, u.id, "p3", labels=["train"])
    assert train not in _photo_ids(_search(u, "ticket"))


def test_a_named_person_in_a_photo(db):
    u = _user(db)
    meera = Person(user_id=u.id, name="Meera", is_hidden=0)
    db.add(meera)
    db.commit()
    both = _photo(db, u.id, "m1", labels=["beach"], people=[meera.id])
    _photo(db, u.id, "m2", labels=["beach"])               # a beach without her
    alone = _photo(db, u.id, "m3", people=[meera.id])       # her, not at a beach
    res = _search(u, "meera beach")
    assert _photo_ids(res) == [both]
    assert set(_photo_ids(_search(u, "meera"))) == {both, alone}
    assert set(_photo_ids(_search(u, "mee"))) == {both, alone}     # still typing


def test_lookalikes_follow_the_words_and_obey_the_filters(db, monkeypatch):
    u = _user(db)
    tagged = _photo(db, u.id, "t1", labels=["temple"])
    looks = _photo(db, u.id, "t2")                          # no words at all
    old = _photo(db, u.id, "t3", taken=date(2019, 1, 1))
    binned = _photo(db, u.id, "t4", trashed=1)
    _looks(monkeypatch, {tagged: 0.05, looks: 0.06, old: 0.07, binned: 0.09})

    items = next(g for g in _search(u, "temple")["groups"] if g["kind"] == "photos")["items"]
    assert [i["id"] for i in items] == [tagged, old, looks]  # words first, then by look
    assert [i["matched"] for i in items] == ["text", "looks", "looks"]
    # A year narrows the look-alikes too; the bin never comes back.
    assert _photo_ids(_search(u, "temple 2025")) == [tagged, looks]


def test_the_look_orders_photos_that_matched_equally(db, monkeypatch):
    u = _user(db)
    a = _photo(db, u.id, "a", labels=["beach"], taken=date(2025, 6, 3))
    b = _photo(db, u.id, "b", labels=["beach"], taken=date(2025, 6, 2))
    c = _photo(db, u.id, "c", labels=["beach"], taken=date(2025, 6, 1))
    captioned = _photo(db, u.id, "d", caption="Beach day", taken=date(2020, 1, 1))
    _looks(monkeypatch, {a: 0.01, b: 0.05, c: 0.08, captioned: 0.0})
    # Its caption says so: first. Then the most beach-like, not the newest.
    assert _photo_ids(_search(u, "beach")) == [captioned, c, b, a]


def test_a_name_is_taken_out_of_the_description(db, monkeypatch):
    u = _user(db)
    meera = Person(user_id=u.id, name="Meera", is_hidden=0)
    baby = Person(user_id=u.id, name="Baby", is_hidden=0)
    db.add_all([meera, baby])
    db.commit()
    hers = _photo(db, u.id, "h1", people=[meera.id])
    other = _photo(db, u.id, "h2")
    seen: list = []
    _looks(monkeypatch, {hers: 0.05, other: 0.09}, seen)
    assert _photo_ids(_search(u, "meera sunset")) == [hers]
    assert seen[-1] == ("sunset", {hers})                  # her photos, by look
    # "baby" is something to look for even though somebody is called Baby.
    _search(u, "baby")
    assert seen[-1] == ("baby", None)


def test_no_lookalikes_for_half_a_query_or_for_noise(db, monkeypatch):
    u = _user(db)
    p = _photo(db, u.id, "n1")
    seen: list = []
    _looks(monkeypatch, {}, seen)
    assert _photo_ids(_search(u, "mnbvcx")) == []          # the index declined it
    assert p not in _photo_ids(_search(u, "zzz qqq"))


def test_the_description_keeps_words_that_name_a_kind_of_record(db, monkeypatch):
    u = _user(db)
    _photo(db, u.id, "e1")
    seen: list = []
    _looks(monkeypatch, {}, seen)
    _search(u, "people eating")
    assert seen[-1][0] == "people eating"                  # not just "eating"
    _search(u, "photos of a birthday card 2024")
    assert seen[-1][0] == "birthday card"                  # no "photos", no year
    _search(u, "selfie")
    assert seen[-1][0] == "selfie"                         # looked for, not a listing
    before = len(seen)
    _search(u, "5000")
    assert len(seen) == before                             # a number describes nothing


def test_selfie_searches_rather_than_listing_every_photo(db):
    u = _user(db)
    _photo(db, u.id, "s1", caption="Selfie at the fort")
    _photo(db, u.id, "s2", caption="Garden")
    res = _search(u, "selfie")
    assert [i["title"] for g in res["groups"] if g["kind"] == "photos"
            for i in g["items"]] == ["Selfie at the fort"]


def test_show_more_asks_for_a_larger_limit(db, monkeypatch):
    u = _user(db)
    for n in range(60):
        _photo(db, u.id, f"b{n}", labels=["beach"])
    app = FastAPI()
    app.include_router(search_router.router)
    c = TestClient(app)

    def ask(limit):
        r = c.get("/api/search", params={"q": "beach", "limit": limit},
                  headers={"Authorization": f"Bearer {create_token(u)}"})
        g = next(g for g in r.json()["groups"] if g["kind"] == "photos")
        return [i["id"] for i in g["items"]], g["count"]

    first, count = ask(25)
    more, _ = ask(50)
    assert len(first) == 25 and len(more) == 50 and count == 60
    assert more[:25] == first                              # one ranking, extended
    assert len(ask(9999)[0]) == 60                         # capped at MAX_LIMIT, not at 25

    # More matches than were scored: the label index still knows how many.
    monkeypatch.setattr(search_router, "PHOTO_CANDIDATES", 8)
    shown, count = ask(2)
    assert len(shown) == 2 and count == 60


def test_what_was_opened_ranks_higher_next_time(db):
    u = _user(db)
    now = ist.now()
    for title in ("Electricity bill March", "Electricity bill April"):
        db.add(Note(user_id=u.id, title=title, body="", kind="note", labels="[]",
                    pinned=0, archived=0, is_trashed=0, created_at=now, updated_at=now))
    db.commit()
    first = _titles(_search(u, "electricity bill"), "notes")
    older = db.query(Note).filter(Note.title == first[-1]).first()
    app = FastAPI()
    app.include_router(search_router.router)
    r = TestClient(app).post("/api/search/opened",
                             json={"q": "Electricity bill", "kind": "notes", "id": older.id},
                             headers={"Authorization": f"Bearer {create_token(u)}"})
    assert r.json() == {"ok": True}
    assert _titles(_search(u, "electricity bill"), "notes")[0] == older.title
    # A shared word still helps, and an unrelated search is untouched.
    assert _titles(_search(u, "electricity"), "notes")[0] == older.title


def test_a_search_by_meaning_finds_a_record_named_differently(db):
    u = _user(db)
    now = ist.now()
    for title in ("Car insurance renewal", "Flat rent agreement", "Grocery list"):
        db.add(Note(user_id=u.id, title=title, body="", kind="note", labels="[]",
                    pinned=0, archived=0, is_trashed=0, created_at=now, updated_at=now))
    db.commit()
    assert _titles(_search(u, "vehicle cover"), "notes") == ["Car insurance renewal"]
    assert _titles(_search(u, "house lease"), "notes") == ["Flat rent agreement"]


def test_meaning_finds_records_that_share_no_word(db):
    """'mortgage' and 'heart doctor' share no word with what they mean."""
    import pytest
    from app import meaning
    if not meaning.available():
        pytest.skip("meaning model not installed")
    u = _user(db)
    now = ist.now()
    for t in ("SBI home loan EMI schedule", "Doctor appointment cardiology",
              "Netflix subscription", "Passport"):
        db.add(Document(user_id=u.id, title=t, is_trashed=0, created_at=now,
                        updated_at=now))
    db.commit()
    assert _titles(_search(u, "mortgage"), "documents")[:1] == ["SBI home loan EMI schedule"]
    assert _titles(_search(u, "heart doctor"), "documents")[:1] == ["Doctor appointment cardiology"]
    # Words still lead: an exact word beats anything found by meaning.
    assert _titles(_search(u, "passport"), "documents")[:1] == ["Passport"]
    # And nothing unrelated is dragged in.
    assert _titles(_search(u, "pizza recipe"), "documents") == []
