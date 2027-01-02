"""One search box for the whole app.

Everything a person keeps here is searchable from one place: the eight record
modules, documents and folders, notes (their checklists and labels too), habits,
spoken memories, passwords (names only), photos, albums and people.

HOW IT MATCHES, AND WHY IT IS NOT A SQL LIKE ANY MORE
The first version ran `LIKE '%<the whole query>%'`. That only finds the words
in the order typed, touching, spelt right: "bill electricity" missed the
"Electricity bill", "hdcf" missed HDFC, and "pan card" was read as "search the
Cards module for pan", so the PAN document never came back.

Now each word is scored on its own against every field of a row:
  exact word 1.0 · start of a word 0.85 · inside a word 0.7 · a typo (one or two
  letters off, by length) 0.45
times the field's weight (a title counts more than a scan's text). A row must
match EVERY word to be found; if nothing at all does, it retries asking for
most of the words and says so (`relaxed`). Words with the same meaning are
tried together (aadhar/aadhaar, petrol/fuel). The personal tables are small, so
rows are scored in Python; only photos, which can run to tens of thousands, are
narrowed in SQL first.

Module words ("cards", "notes") on their own LIST that module; next to other
words they only rank that module first, so "pan card" still finds the document.

Words lead, and meaning fills the gap (`meaning.py`, a 22 MB sentence model):
a row that shares no word with the query but means the same — "mortgage" and
"SBI home loan EMI" — is found below the word matches, and word matches are
nudged by how close their meaning is. An earlier note here said an embedding
model would lose to words on short rows; measured on paraphrased queries it
found the right record 34 times in 36 against 29 for words and synonyms, so it
is added beside the words rather than replacing them. Photos have no words and
go through CLIP.
"""
from __future__ import annotations

import json
import math
import re
import threading
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Body, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import docsearch, ist, meaning, photoindex, storage, vision
from ..database import get_db
from ..models import (Album, CreditCard, Document, DocumentFolder, Expense,
                      GalleryPhoto, Habit, Insurance, Investment, Loan, Memory,
                      Note, NoteItem, Person, PhotoLabel, PhotoPerson, Reminder,
                      SearchOpen, Todo, User, UserModule, VaultItem)
from ..security import get_current_user
from .gallery import _present as _photo_fields, media_url

router = APIRouter(prefix="/api/search", tags=["search"])

PER_KIND = 6
#: The most of one kind a caller may ask for. "Show more" asks again with a
#: larger limit rather than an offset, so every answer is one ranking and two
#: pages can never disagree about what came before.
MAX_LIMIT = 200
#: Most rows of one kind read for scoring. Far above any real household's notes
#: or loans; it only stops a pathological table from being read whole.
ROW_CAP = 2000
#: Photos narrowed by SQL before they are scored.
PHOTO_CANDIDATES = 400

# Which permission each kind of result is behind — the same module keys the
# routers guard with. Search used to answer across every module whatever the
# person was allowed to open, so a family member barred from Passwords could
# still read the titles here.
KIND_MODULE = {
    "expenses": "expenses", "documents": "documents", "folders": "documents",
    "reminders": "reminders", "loans": "loans", "cards": "cards",
    "insurance": "insurance", "investments": "investments", "todos": "todo",
    "vault": "vault", "photos": "gallery", "albums": "gallery",
    "people": "gallery", "notes": "notes", "habits": "habits",
    "memories": "memory",
}

# The order groups appear in when nothing else decides it.
KIND_ORDER = ["people", "photos", "albums", "documents", "folders", "notes",
              "expenses", "reminders", "todos", "cards", "loans", "insurance",
              "investments", "habits", "memories", "vault"]

# Words that name a kind of thing.
MODULE_WORDS = {
    "expense": "expenses", "expenses": "expenses", "spend": "expenses",
    "spent": "expenses", "spending": "expenses", "bill": "expenses",
    "bills": "expenses", "income": "expenses", "payment": "expenses",
    "payments": "expenses",
    "loan": "loans", "loans": "loans", "emi": "loans",
    "card": "cards", "cards": "cards", "credit": "cards",
    "insurance": "insurance", "policy": "insurance", "policies": "insurance",
    "investment": "investments", "investments": "investments", "sip": "investments",
    "reminder": "reminders", "reminders": "reminders", "due": "reminders",
    "todo": "todos", "todos": "todos", "task": "todos", "tasks": "todos",
    "document": "documents", "documents": "documents", "doc": "documents",
    "docs": "documents", "scan": "documents", "scans": "documents",
    "file": "documents", "files": "documents", "pdf": "documents",
    "sheet": "documents", "sheets": "documents", "excel": "documents",
    "spreadsheet": "documents",
    "folder": "folders", "folders": "folders",
    "photo": "photos", "photos": "photos", "picture": "photos",
    "pictures": "photos", "image": "photos", "images": "photos",
    "pic": "photos", "pics": "photos", "video": "photos", "videos": "photos",
    "album": "albums", "albums": "albums",
    "people": "people", "person": "people", "face": "people", "faces": "people",
    "note": "notes", "notes": "notes", "checklist": "notes", "checklists": "notes",
    "habit": "habits", "habits": "habits",
    "memory": "memories", "memories": "memories", "diary": "memories",
    "journal": "memories",
    "password": "vault", "passwords": "vault", "vault": "vault", "login": "vault",
    "logins": "vault",
}

# Words with the same meaning, tried together. A word in a group matches any
# member. Kept to spellings and everyday Indian household vocabulary: no brand
# names, and nothing so loose that it floods a search.
SYNONYMS = [
    {"aadhaar", "aadhar", "adhar", "adhaar", "uidai"},
    {"pan", "pancard"},
    {"passport"},
    {"licence", "license", "dl"},
    {"electricity", "electric", "power", "eb", "current"},
    {"petrol", "fuel", "diesel"},
    {"grocery", "groceries", "provisions", "vegetables", "supermarket"},
    {"medical", "medicine", "medicines", "hospital", "doctor", "pharmacy", "health"},
    {"phone", "mobile", "recharge"},
    {"car", "vehicle"},
    {"bike", "scooter", "vehicle"},
    {"rent", "rental"},
    {"salary", "pay", "payslip"},
    {"school", "fees", "tuition"},
    {"gas", "lpg", "cylinder"},
    {"water"},
    {"internet", "broadband", "wifi"},
    {"tv", "television", "dth"},
    {"food", "restaurant", "dining", "meal"},
    {"travel", "trip", "flight", "train", "bus", "ticket", "tickets"},
    {"mf", "mutual"},
    {"fd", "deposit"},
    {"photo", "photos", "pic", "pics", "picture", "pictures", "image", "images"},
    {"birthday", "bday"},
    {"wedding", "marriage"},
    {"receipt", "receipts", "invoice", "invoices", "bill", "bills"},
    {"tax", "itr", "gst"},
    {"favourite", "favourites", "favorite", "favorites", "starred"},
    # Words that MEAN the same thing in a household's papers, so a search by
    # meaning finds a record named differently: "vehicle cover" → the policy
    # called "Car insurance". Curated rather than learned: measured on 8 Dec
    # 2026, the CLIP text model ranked the right related word in its top three
    # only 7 times in 15 ("cover" → "insurance" came 25th), which is noise.
    {"insurance", "insured", "policy", "policies", "cover", "coverage", "premium",
     "mediclaim", "lic", "insurer", "assurance"},
    {"mediclaim", "health"},
    {"car", "auto", "automobile", "motor", "fourwheeler"},
    {"bike", "motorbike", "motorcycle", "scooty", "twowheeler"},
    {"vehicle", "car", "bike", "rc"},
    {"loan", "loans", "emi", "mortgage", "borrowing"},
    {"house", "home", "flat", "apartment", "property", "villa"},
    {"rent", "lease", "landlord", "tenancy", "tenant"},
    {"salary", "wages", "income", "ctc", "stipend", "earnings"},
    {"school", "college", "education", "course", "university", "admission"},
    {"certificate", "certificates", "cert", "degree", "diploma", "marksheet"},
    {"voter", "epic", "election"},
    {"bank", "passbook", "statement", "savings"},
    {"investment", "investments", "sip", "stocks", "shares", "equity", "portfolio"},
    {"gold", "jewellery", "jewelry", "ornament", "ornaments"},
    {"warranty", "guarantee"},
    {"electricity", "bescom", "tneb", "msedcl", "tangedco"},
    {"doctor", "clinic", "prescription", "checkup"},
    {"travel", "holiday", "vacation", "tour", "hotel", "booking"},
    {"phone", "cellphone", "smartphone"},
    {"property", "deed", "khata", "patta"},
    {"tax", "incometax", "form16", "tds"},
    {"subscription", "subscriptions", "netflix", "ott", "streaming"},
    {"marriage", "spouse", "husband", "wife"},
]
_SYN: dict[str, set[str]] = {}
for _group in SYNONYMS:
    for _w in _group:
        _SYN.setdefault(_w, set()).update(_group)

_MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3,
           "april": 4, "apr": 4, "may": 5, "june": 6, "jun": 6, "july": 7,
           "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
           "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12,
           "dec": 12}

#: Words that only say "a photo", and so add nothing to a description of one.
#: ("selfie" is not here, nor a module word: it is something a photo shows.)
_PHOTO_NOUNS = {"photo", "photos", "picture", "pictures", "image", "images",
                "pic", "pics", "video", "videos", "album", "albums"}

STOP = {"a", "an", "the", "my", "me", "of", "in", "on", "for", "to", "and",
        "or", "all", "show", "find", "search", "get", "open", "with", "from",
        "where", "is", "are", "what", "which", "last", "this", "year", "month",
        "i", "our", "we", "any", "some"}

_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
_WORD = re.compile(r"[a-z0-9]+")


def _norm(s) -> str:
    """Lower case without accents, so "Café" and "cafe" are one word."""
    s = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def parse(query: str) -> dict:
    """Read the obvious structure out of a question before matching words."""
    text = re.sub(r"\s+", " ", (query or "").strip())
    # "5,000" and "5000" are one amount, not the words "5" and "000".
    low = re.sub(r"(?<=\d),(?=\d)", "", _norm(text))
    out = {"text": text, "modules": set(), "year": None, "month": None,
           "terms": [], "videos": False, "favourites": False}
    words = _WORD.findall(low)

    year = _YEAR.search(low)
    today = ist.today()
    if year:
        out["year"] = int(year.group(1))
    elif "last year" in low:
        out["year"] = today.year - 1
    elif "this year" in low:
        out["year"] = today.year
    if "last month" in low:
        first = today.replace(day=1) - timedelta(days=1)
        out["year"], out["month"] = first.year, first.month
    elif "this month" in low:
        out["year"], out["month"] = today.year, today.month

    for w in words:
        if w in MODULE_WORDS:
            out["modules"].add(MODULE_WORDS[w])
        if w in ("video", "videos"):
            out["videos"] = True
        if w in ("favourite", "favourites", "favorite", "favorites", "starred"):
            out["favourites"] = True
        # "may" is a month only beside a year; otherwise it is the verb.
        if w in _MONTHS and (w != "may" or out["year"]):
            out["month"] = _MONTHS[w]

    terms, describe = [], []
    for w in words:
        if w in STOP:
            continue
        if w in _MONTHS and (w != "may" or out["year"]):
            continue
        if out["year"] and w == str(out["year"]):
            continue
        if w in ("favourite", "favourites", "favorite", "favorites", "starred"):
            continue
        if len(w) < 2 and not w.isdigit():
            continue
        # What a picture would be described as keeps the words that name a
        # kind of record — "people eating", "birthday card" — because to the
        # vision model they are part of the picture. Only the words that just
        # mean "a photo" are dropped.
        if w not in _PHOTO_NOUNS and w not in describe:
            describe.append(w)
        if w in MODULE_WORDS:
            continue
        if w not in terms:
            terms.append(w)
    out["terms"] = terms
    out["describe"] = describe
    return out


# ── scoring ───────────────────────────────────────────────────────────────────

def _typo_limit(n: int) -> int:
    """How many letters a word may be off by: none when short, else 1 or 2."""
    return 0 if n < 4 else 1 if n < 8 else 2


def _distance(a: str, b: str, cap: int) -> int:
    """Edit distance counting a swap of two letters as one (hdcf ↔ hdfc).

    Stops early once every path is over `cap`, which is all the caller asks.
    """
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev2 = None
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2]
                    and a[i - 2] == b[j - 1]):
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > cap:
            return cap + 1
        prev2, prev = prev, cur
    return prev[-1]


class _Field:
    __slots__ = ("text", "words", "weight", "why")

    def __init__(self, value, weight: float, why: str | None = None):
        self.text = _norm(value)
        self.words = set(_WORD.findall(self.text))
        self.weight = weight
        self.why = why


def _hit(alts: set[str], f: _Field, fuzzy: bool) -> float:
    """How well one query word (or any word meaning the same) matches a field."""
    best = 0.0
    for a in alts:
        if a in f.words:
            return 1.0
        if len(a) >= 2 and any(w.startswith(a) for w in f.words):
            best = max(best, 0.85)
        # Inside a word only in a headline field: "rice" inside "price" on a
        # scanned receipt is noise, while "card" inside "PANcard" is not.
        elif len(a) >= 3 and f.weight >= 0.8 and a in f.text:
            best = max(best, 0.7)
    if best or not fuzzy:
        return best
    for a in alts:
        cap = _typo_limit(len(a))
        if not cap or a.isdigit():
            continue
        for w in f.words:
            if w.isdigit():
                continue
            # Against the whole word, and against its start for a word still
            # being typed ("insurence" → "insurance", "hdcf" → "hdfc").
            # The start-of-word form only from five letters: at four, "rice"
            # is one letter from the start of "receipt".
            if (_distance(a, w, cap) <= cap
                    or (len(a) >= 5 and len(w) > len(a)
                        and _distance(a, w[:len(a)], cap) <= cap)):
                return 0.45
    return best


#: What a perfect meaning match adds. A meaning-only row scores at most this,
#: so it sits under any whole-word match (1.0 plus its own meaning bonus).
MEANING_WEIGHT = 1.0


def _meanings(phrase: str, kept) -> list[float] | None:
    """Meaning closeness of each kept row to the query, from its headline fields.

    Only the headline fields (titles, names, labels): a scan's text is long and
    mostly boilerplate, and would blur what the row is about.
    """
    if not phrase:
        return None
    texts = [" ".join(f.text for f in fs if f.text and f.weight >= 0.8)[:300]
             for _, _, fs, _ in kept]
    sims = meaning.similarities(phrase, [t or "-" for t in texts])
    if sims is None:
        return None
    return [s if t else 0.0 for s, t in zip(sims, texts)]


def _score(fields: list[_Field], terms: list[set[str]], phrase: str):
    """(score, words matched, why) for one row."""
    total, matched, why, top = 0.0, 0, None, 0.0
    for alts in terms:
        best, best_field = 0.0, None
        for f in fields:
            if not f.text:
                continue
            h = _hit(alts, f, fuzzy=f.weight >= 0.6) * f.weight
            if h > best:
                best, best_field = h, f
        if best:
            matched += 1
            total += best
            if best > top:
                top, why = best, best_field.why
    # The words together, in order, in a headline field: the strongest signal.
    if phrase and len(terms) > 1 and any(
            phrase in f.text for f in fields if f.weight >= 0.8):
        total += 0.75
    return total, matched, why


def _money(v) -> str:
    try:
        n = float(v or 0)
    except (TypeError, ValueError):
        return ""
    return str(int(n)) if n else ""


# ── what each kind of thing is searched by ────────────────────────────────────
# Each entry: (kind, label, model, fields(row), present(row), date(row) or None,
# extra filter). `present` returns the item the screens draw.

def _when(d) -> str:
    return ist.fmt(d, with_time=False) if d else ""


def _note_sub(n: Note, items: list[str]) -> str:
    if n.kind == "checklist":
        sub = f"Checklist · {len(items)} item{'s' if len(items) != 1 else ''}"
    else:
        sub = (n.body or "").strip().split("\n", 1)[0][:80]
    return ("Archived · " + sub) if n.archived else sub


def _labels(raw) -> str:
    try:
        v = json.loads(raw or "[]")
        return " ".join(str(x) for x in v) if isinstance(v, list) else str(v)
    except (ValueError, TypeError):
        return str(raw or "")


def _sources(db: Session, uid: int, text: str):
    """Everything except photos, people and albums, which need SQL help."""
    note_items: dict[int, list[str]] = {}
    for it in (db.query(NoteItem.note_id, NoteItem.text)
               .filter(NoteItem.user_id == uid).limit(ROW_CAP * 5)):
        note_items.setdefault(it.note_id, []).append(it.text or "")
    low = _norm(text)
    _paths: list = []

    def paths() -> dict:
        if not _paths:
            _paths.append(docsearch.folder_paths(db, uid))
        return _paths[0]

    return [
        ("documents", "Documents",
         lambda: db.query(Document).filter(Document.user_id == uid,
                                           Document.is_trashed == 0),
         # The same fields the Files screen ranks by (docsearch): file name,
         # type words ("pdf", "excel"), the folders it sits in, and the words
         # inside the file - Word, Excel and text files as well as scans.
         lambda r: docsearch.fields(r, paths()),
         lambda r: {"id": r.id, "title": r.title or r.orig_name or "Document",
                    "sub": " · ".join(x for x in (paths().get(r.folder_id) if r.folder_id
                                                  else "", r.category) if x),
                    "when": _when(r.expiry_date),
                    "route": "documents",
                    "folder_id": r.folder_id,
                    "inside": bool(r.ocr_text and low in _norm(r.ocr_text)
                                   and low not in _norm(r.title)),
                    "snippet": (docsearch.snippet((r.ocr_text or "")[:docsearch.CONTENT_CHARS],
                                                  [{w} for w in _WORD.findall(low)])
                                if r.ocr_text and low not in _norm(r.title) else None)},
         None),
        ("folders", "Folders",
         lambda: db.query(DocumentFolder).filter(DocumentFolder.user_id == uid,
                                                 DocumentFolder.is_trashed == 0),
         lambda r: [_Field(r.name, 1.0), _Field(paths().get(r.id, ""), 0.55, "folder")],
         lambda r: {"id": r.id, "title": r.name or "Folder",
                    "sub": paths().get(r.parent_id, "") if r.parent_id else "Folder",
                    "route": "documents"},
         None),
        ("notes", "Notes",
         lambda: db.query(Note).filter(Note.user_id == uid, Note.is_trashed == 0),
         lambda r: [_Field(r.title, 1.0), _Field(_labels(r.labels), 0.8, "label"),
                    _Field(r.body, 0.6, "in the note"),
                    _Field(" ".join(note_items.get(r.id, [])), 0.6, "in the checklist")],
         lambda r: {"id": r.id, "title": r.title or (r.body or "").strip()[:60] or "Note",
                    "sub": _note_sub(r, note_items.get(r.id, [])), "route": "notes"},
         None),
        ("expenses", "Expenses",
         lambda: db.query(Expense).filter(Expense.user_id == uid),
         lambda r: [_Field(r.category, 1.0), _Field(r.note, 0.9),
                    _Field(r.method, 0.6), _Field(r.kind, 0.5),
                    _Field(_money(r.amount), 0.9, "amount")],
         lambda r: {"id": r.id, "title": r.category or "Expense", "sub": r.note or "",
                    "amount": float(r.amount or 0), "when": _when(r.txn_date),
                    "route": "expenses"},
         lambda r: r.txn_date),
        ("reminders", "Reminders",
         lambda: db.query(Reminder).filter(Reminder.user_id == uid),
         lambda r: [_Field(r.title, 1.0), _Field(r.module_ref, 0.6),
                    _Field(r.recurrence, 0.4)],
         lambda r: {"id": r.id, "title": r.title, "sub": r.module_ref or "",
                    "when": _when(r.due_date), "route": "reminders"},
         lambda r: r.due_date),
        ("todos", "Tasks",
         lambda: db.query(Todo).filter(Todo.user_id == uid),
         lambda r: [_Field(r.title, 1.0), _Field(r.priority, 0.4), _Field(r.status, 0.4)],
         lambda r: {"id": r.id, "title": r.title,
                    "sub": "Done" if r.status == "done" else (r.priority or "").capitalize(),
                    "when": _when(r.due_date), "route": "todo"},
         lambda r: r.due_date),
        ("cards", "Cards",
         lambda: db.query(CreditCard).filter(CreditCard.user_id == uid),
         lambda r: [_Field(r.bank, 1.0), _Field(r.last4, 1.0, "last 4 digits"),
                    _Field(r.status, 0.4)],
         lambda r: {"id": r.id, "title": r.bank or "Card",
                    "sub": f"•••• {r.last4}" if r.last4 else "", "route": "cards"},
         None),
        ("loans", "Loans",
         lambda: db.query(Loan).filter(Loan.user_id == uid),
         lambda r: [_Field(r.lender, 1.0), _Field(r.loan_type, 0.9),
                    _Field(r.notes, 0.6, "notes"), _Field(r.status, 0.4),
                    _Field(f"{_money(r.emi)} {_money(r.principal)}", 0.8, "amount")],
         lambda r: {"id": r.id, "title": r.lender or "Loan", "sub": r.loan_type or "",
                    "amount": float(r.outstanding or r.principal or 0), "route": "loans"},
         None),
        ("insurance", "Insurance",
         lambda: db.query(Insurance).filter(Insurance.user_id == uid),
         lambda r: [_Field(r.provider, 1.0), _Field(r.policy_type, 0.9),
                    _Field(r.policy_no, 0.9, "policy number"), _Field(r.frequency, 0.4)],
         lambda r: {"id": r.id, "title": r.provider or r.policy_type or "Policy",
                    "sub": r.policy_type or "", "when": _when(r.renewal_date),
                    "route": "insurance"},
         None),
        ("investments", "Investments",
         lambda: db.query(Investment).filter(Investment.user_id == uid),
         lambda r: [_Field(r.name, 1.0), _Field(r.broker, 0.8), _Field(r.invest_type, 0.8)],
         lambda r: {"id": r.id, "title": r.name or "Investment",
                    "sub": r.broker or r.invest_type or "", "route": "investments"},
         None),
        ("habits", "Habits",
         lambda: db.query(Habit).filter(Habit.user_id == uid),
         lambda r: [_Field(r.name, 1.0), _Field(r.unit, 0.4)],
         lambda r: {"id": r.id, "title": f"{r.icon or ''} {r.name or 'Habit'}".strip(),
                    "sub": ("Archived · " if r.archived else "")
                    + ("Break" if r.kind == "break" else "Build") + " · "
                    + (r.goal_type or "daily"), "route": "habits"},
         None),
        ("memories", "Memories",
         lambda: db.query(Memory).filter(Memory.user_id == uid),
         lambda r: [_Field(r.body, 1.0)],
         lambda r: {"id": r.id, "title": (r.body or "").strip()[:70] or "Memory",
                    "sub": _when(r.said_at or r.created_at), "route": "memory"},
         lambda r: r.said_at or r.created_at),
        # Names only. The secret itself is encrypted and is never searched —
        # that is the entire point of the vault.
        ("vault", "Passwords",
         lambda: db.query(VaultItem).filter(VaultItem.user_id == uid),
         lambda r: [_Field(r.title, 1.0), _Field(r.username, 0.8, "username"),
                    _Field(r.url, 0.6, "website"), _Field(r.category, 0.5)],
         lambda r: {"id": r.id, "title": r.title, "sub": r.username or "",
                    "route": "vault"},
         None),
    ]


def _in_period(d, year, month) -> bool:
    if not year and not month:
        return True
    if not d:
        return False
    if year and d.year != year:
        return False
    return not (month and d.month != month)


def _period(year, month):
    """(first, last) dates of the asked-for year or month, for SQL."""
    if not year:
        return None
    if month:
        first = date(year, month, 1)
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        return first, nxt - timedelta(days=1)
    return date(year, 1, 1), date(year, 12, 31)


def _allowed(db: Session, user: User) -> set[str] | None:
    """Module keys this person may view; None means everything (admins)."""
    if user.role == "admin":
        return None
    return {m.module_key for m in db.query(UserModule)
            .filter(UserModule.user_id == user.id, UserModule.can_view == 1)}


# ── the endpoint ──────────────────────────────────────────────────────────────

_warming = threading.Lock()


def _warm_models() -> None:
    """Load the two text models search uses, so the first query is not the one
    that pays for loading them (about 1.5 s). Loaded on demand rather than at
    startup because together they hold well over 100 MB, and this PC has run
    out of memory before; a search box opening is the signal they are wanted."""
    if not _warming.acquire(blocking=False):
        return                                  # already loading
    try:
        meaning.available()
        if vision.clip_available():
            vision._clip_text()
    except Exception:  # noqa: BLE001 - warming is a nicety; search loads them anyway
        pass
    finally:
        _warming.release()


@router.post("/warm")
def warm(user: User = Depends(get_current_user)):
    """Called when a search box opens. Returns at once; the loading happens
    behind it, while the person is still typing."""
    threading.Thread(target=_warm_models, name="search-warm", daemon=True).start()
    return {"ok": True}


@router.get("")
def search(q: str = "", limit: int = PER_KIND,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Everything matching, grouped by what kind of thing it is, best first."""
    from ..docsearch import MAX_QUERY_CHARS, MAX_TERMS
    # Bounded like the documents search: each word is matched, with typo
    # tolerance, against every row of every module.
    intent = parse((q or "")[:MAX_QUERY_CHARS])
    intent["terms"] = intent["terms"][:MAX_TERMS]
    text = intent["text"]
    if len(text) < 2:
        return {"query": text, "groups": [], "total": 0, "understood": {}}

    limit = max(1, min(int(limit or PER_KIND), MAX_LIMIT))
    uid = user.id
    allowed = _allowed(db, user)
    wanted = intent["modules"]
    year, month = intent["year"], intent["month"]
    terms = [(_SYN.get(t) or {t}) | {t} for t in intent["terms"]]
    phrase = " ".join(intent["terms"])

    def permitted(kind: str) -> bool:
        return allowed is None or KIND_MODULE.get(kind) in allowed

    # Only module words, or only a date: LIST rather than match. "show my cards"
    # matched against every column finds nothing while four cards sit there.
    browsing = not terms and bool(wanted or year)

    def run(strict: bool):
        groups = []
        need = len(terms) if strict else max(1, (len(terms) + 1) // 2)

        def add(kind, label, scored, present):
            if not scored:
                return
            if learned:
                scored = [(sc + learned.get((kind, getattr(r, "id", None)), 0.0), r, why)
                          for sc, r, why in scored]
            scored.sort(key=lambda s: -s[0])
            items = []
            for sc, row, why in scored[:limit]:
                item = present(row)
                if why and not item.get("why"):
                    item["why"] = why
                items.append(item)
            groups.append({"kind": kind, "label": label, "count": len(scored),
                           "items": items, "_top": scored[0][0]})

        for kind, label, query, fields, present, when in _sources(db, uid, text):
            if not permitted(kind):
                continue
            if browsing and (wanted and kind not in wanted):
                continue
            if browsing and not wanted and when is None:
                continue          # a bare date lists only things that have one
            qq = query()
            model = qq.column_descriptions[0]["entity"]
            # Newest first, so the cap keeps the recent rows and ties go to them.
            rows = qq.order_by(model.id.desc()).limit(ROW_CAP).all()
            scored = []
            kept = []
            for i, r in enumerate(rows):
                if (year or month) and when is not None and not _in_period(when(r), year, month):
                    continue
                if browsing:
                    scored.append((1.0 - i * 1e-6, r, None))
                    continue
                fs = fields(r)
                kept.append((i, r, fs, _score(fs, terms, phrase)))
            # "life insurance": the module word is dropped from the word terms
            # but is half of what the person means, so meaning reads it all.
            sims = _meanings(" ".join(intent["describe"]), kept) if kept and terms else None
            for k, (i, r, fs, (s, m, why)) in enumerate(kept):
                sim = max(0.0, sims[k]) if sims else 0.0
                # Newer rows win ties: a tiny bonus by position, never more
                # than a fraction of one word's worth.
                tie = 0.05 / (1 + i)
                if m >= need and s > 0:
                    word_hits[0] += 1
                    scored.append((s * (1 if strict else 0.6) + MEANING_WEIGHT * sim + tie,
                                   r, why))
                elif sim >= meaning.FLOOR:
                    # No shared word, same meaning ("mortgage" → home loan).
                    # Under any whole-word match, so words still lead.
                    scored.append((MEANING_WEIGHT * sim * (1 if strict else 0.6) + tie,
                                   r, None))
            add(kind, label, scored, present)

        for g in _visual(db, uid, intent, terms, phrase, need, limit, browsing,
                         wanted, permitted, strict):
            if learned:
                # Photos, people and albums arrive already cut to `limit`, so
                # here an opened item can only move up within what is shown.
                pos = {id(it): i for i, it in enumerate(g["items"])}
                g["items"].sort(key=lambda it: (-learned.get((g["kind"], it.get("id")), 0.0),
                                                pos[id(it)]))
            word_hits[0] += 1       # photos stop the relaxed retry, as before
            groups.append(g)
        return groups

    learned = _learned(db, uid, intent["terms"]) if not browsing else {}

    word_hits = [0]
    groups = run(strict=True)
    relaxed = False
    # Meaning alone found things but no row has every word: that is still a
    # partial answer, so the word-relaxed pass runs and says so, as before.
    if (not groups or not word_hits[0]) and len(terms) > 1:
        groups, relaxed = run(strict=False), True

    order = {k: i for i, k in enumerate(KIND_ORDER)}
    groups.sort(key=lambda g: (g["kind"] not in wanted, -round(g.pop("_top"), 3),
                               order.get(g["kind"], 99)))
    total = sum(g["count"] for g in groups)
    understood = {k: v for k, v in {
        "modules": sorted(wanted), "year": year, "month": month,
    }.items() if v}
    out = {"query": text, "groups": groups, "total": total, "understood": understood}
    if relaxed and groups:
        out["relaxed"] = True
    return out


# ── learning from what is opened ─────────────────────────────────────────────

#: The most an item can be lifted by having been chosen before: under one
#: whole-word match (1.0), so learning reorders close results and never puts
#: an unrelated item above a real match.
LEARN_MOST = 0.35
#: Interest in a past choice halves every this many days.
LEARN_HALF_LIFE = 60
_KINDS_LEARNED = 64            # per query, enough for every group's first page


def _query_key(terms: list[str]) -> str:
    return " ".join(sorted(set(terms)))[:80]


def _learned(db, uid: int, terms: list[str]) -> dict[tuple[str, int], float]:
    """(kind, id) → bonus for items opened from this query or one sharing a
    word with it. The exact same query counts fully, a shared word half."""
    if not terms:
        return {}
    key = _query_key(terms)
    words = set(terms)
    now = ist.now()
    out: dict[tuple[str, int], float] = {}
    rows = (db.query(SearchOpen).filter(SearchOpen.user_id == uid)
            .order_by(SearchOpen.last_at.desc()).limit(2000).all())
    for r in rows:
        qw = set((r.query or "").split())
        same = r.query == key
        if not same and not (qw & words):
            continue
        try:
            age = max(0.0, (now - r.last_at).total_seconds() / 86400) if r.last_at else 365
        except TypeError:
            age = 30
        b = LEARN_MOST * min(1.0, math.log1p(r.count or 1) / math.log(6))
        b *= 0.5 ** (age / LEARN_HALF_LIFE) * (1.0 if same else 0.5)
        k = (r.kind, r.item_id)
        out[k] = min(LEARN_MOST, out.get(k, 0.0) + b)
    return out


@router.post("/opened")
def opened(body: dict = Body(...), user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    """Record that a result was opened from a search. Fire-and-forget from the
    client; a bad body is ignored rather than failing the tap it came from."""
    terms = parse(str(body.get("q") or ""))["terms"]
    kind = str(body.get("kind") or "")[:20]
    try:
        item_id = int(body.get("id"))
    except (TypeError, ValueError):
        return {"ok": False}
    if not terms or kind not in KIND_ORDER:
        return {"ok": False}
    key = _query_key(terms)
    row = (db.query(SearchOpen).filter(SearchOpen.user_id == user.id, SearchOpen.query == key,
                                       SearchOpen.kind == kind, SearchOpen.item_id == item_id)
           .first())
    if row:
        row.count = (row.count or 0) + 1
        row.last_at = ist.now()
    else:
        db.add(SearchOpen(user_id=user.id, query=key, kind=kind, item_id=item_id,
                          count=1, last_at=ist.now()))
    db.commit()
    return {"ok": True}


# ── photos, albums and people ─────────────────────────────────────────────────

# How photos are found, in order of how sure the answer is:
#
#   1. WORDS — the caption, the place, who is tagged in it, what the indexer
#      labelled it ("beach", "receipt"), the file name, text read out of it.
#   2. LOOKS — CLIP, through photoindex: photos whose margin over their own
#      baseline clears the match line. Marked "looks" so the screen can say so.
#
# A photo found by its words is then ORDERED with the help of how it looks, so
# of six hundred photos labelled "temple" the most temple-like lead instead of
# merely the newest. And a query the vision model cannot read ("mnbvcx") gets
# no look-alikes at all, where it used to get the six nearest photos whatever
# was typed. photoindex.py has the measurements.

#: Everyday words for the indexer's labels. The label list is short and fixed
#: (vision.LABELS), so this is too: only words that MEAN the label.
LABEL_ALIASES: dict[str, tuple[str, ...]] = {
    "puppy": ("dog",), "puppies": ("dog",), "kitten": ("cat",),
    "sea": ("beach", "water"), "ocean": ("beach", "water"), "seaside": ("beach",),
    "river": ("water",), "lake": ("water",), "waterfall": ("water",),
    "kid": ("child",), "kids": ("child",), "children": ("child",),
    "infant": ("baby",), "newborn": ("baby",),
    "bike": ("bicycle", "motorbike"), "cycle": ("bicycle",), "scooter": ("motorbike",),
    "plane": ("aeroplane",), "airplane": ("aeroplane",), "flight": ("aeroplane",),
    "laptop": ("computer",), "mobile": ("phone",),
    "bill": ("receipt",), "invoice": ("receipt",),
    "hill": ("mountain",), "hills": ("mountain",),
    "party": ("birthday party",), "bday": ("birthday party",), "marriage": ("wedding",),
    "pool": ("swimming pool",), "drawing": ("painting",), "idol": ("statue",),
    "jewelry": ("jewellery",), "jewel": ("jewellery",), "necklace": ("jewellery",),
    "gold": ("jewellery",), "ornament": ("jewellery",), "ornaments": ("jewellery",),
    "bangle": ("jewellery",), "bangles": ("jewellery",),
    "earring": ("jewellery",), "earrings": ("jewellery",),
    "dress": ("clothing",), "clothes": ("clothing",),
    "street": ("road",), "shop": ("market",), "graph": ("chart",),
    "sunrise": ("sunset",), "meal": ("food",),
    "dinner": ("food",), "lunch": ("food",), "breakfast": ("food",),
    "juice": ("drink",), "coffee": ("drink",), "tea": ("drink",),
    "sofa": ("furniture",), "chair": ("furniture",), "table": ("furniture",),
    "sneakers": ("shoes",), "sandals": ("shoes",), "ship": ("boat",),
    "crackers": ("fireworks",), "dessert": ("cake", "food"), "sweets": ("cake", "food"),
}

#: How much the look of a photo can add to a match found by its words: enough
#: to order photos that matched equally, never enough to lift a label match
#: over a caption match (0.8 against 1.0). It approaches this, never reaches
#: it and never flattens, so two strong look-alikes still differ.
LOOK_MOST = 0.19
LOOK_SCALE = 0.06
#: Where a photo found ONLY by its looks starts — under any match by words.
LOOK_BASE = 0.3
#: How many look-alikes to consider per search.
LOOK_HITS = 80


def _singular(word: str) -> set[str]:
    out = {word}
    if len(word) > 4 and word.endswith("ies"):
        out.add(word[:-3] + "y")
    elif len(word) > 4 and word.endswith("es"):
        out.add(word[:-2])
    if len(word) > 3 and word.endswith("s"):
        out.add(word[:-1])
    return out


def _labels_for(word: str) -> set[str]:
    """The indexer labels this one typed word names.

    Strict on purpose. The general matcher forgives one wrong letter from four
    letters up, which is right for "insurence" and wrong here: "lake" is one
    letter from "cake", and a search for lakes must not answer with cakes.
    So: the word itself, its singular, a known alias, the start of a label
    from three letters, and a typo only from six.
    """
    forms = _singular(word)
    out: set[str] = set()
    for f in forms:
        out.update(LABEL_ALIASES.get(f, ()))
    for lab in vision.LABELS:
        words = lab.split()
        if forms & set(words) or any(len(f) >= 3 and w.startswith(f)
                                     for f in forms for w in words):
            out.add(lab)
    if not out and len(word) >= 6:
        # A typo only when the word means nothing as it stands — or "dessert"
        # would be corrected to "desert".
        out = {lab for lab in vision.LABELS
               if any(_distance(word, w, 1) <= 1 for w in lab.split())}
    return out


def _visual(db, uid, intent, terms, phrase, need, limit, browsing, wanted,
            permitted, strict):
    out = []
    year, month = intent["year"], intent["month"]

    def group(kind, label, scored, top=None, count=None):
        if not scored:
            return
        out.append({"kind": kind, "label": label, "count": count or len(scored),
                    "items": scored[:limit],
                    "_top": top if top is not None else 1.0})

    # People — by the name given to a face.
    if permitted("people") and ((not browsing and terms)
                                or (browsing and "people" in wanted)):
        people = (db.query(Person).filter(Person.user_id == uid, Person.is_hidden == 0,
                                          Person.name.isnot(None), Person.name != "")
                  .limit(ROW_CAP).all())
        hits = []
        for p in people:
            if browsing:
                hits.append((1.0, p))
                continue
            s, m, _ = _score([_Field(p.name, 1.0)], terms, phrase)
            if m >= need and s > 0:
                hits.append((s, p))
        hits.sort(key=lambda h: -h[0])
        covers = _covers(db, [p.cover_id for _, p in hits[:limit]])
        group("people", "People", [
            {"id": p.id, "title": p.name, "sub": "Person", "route": "gallery",
             "thumb_url": covers.get(p.cover_id, "")} for _, p in hits],
            hits[0][0] + 0.2 if hits else None)

    # Albums — by name.
    if permitted("albums") and (not browsing or "albums" in wanted):
        albums = db.query(Album).filter(Album.user_id == uid).limit(ROW_CAP).all()
        hits = []
        for a in albums:
            if browsing:
                hits.append((1.0, a))
                continue
            s, m, _ = _score([_Field(a.name, 1.0)], terms, phrase)
            if m >= need and s > 0:
                hits.append((s, a))
        hits.sort(key=lambda h: -h[0])
        covers = _covers(db, [a.cover_id for _, a in hits[:limit]])
        group("albums", "Albums", [
            {"id": a.id, "title": a.name or "Album", "sub": "Album", "route": "gallery",
             "thumb_url": covers.get(a.cover_id, "")} for _, a in hits],
            hits[0][0] if hits else None)

    if permitted("photos") and (not browsing or not wanted or "photos" in wanted):
        rows, top, count = _photos(db, uid, intent, terms, phrase, need, limit,
                                   browsing, strict)
        group("photos", "Photos", rows, top, count)
    return out


def _covers(db, ids) -> dict:
    ids = [i for i in ids if i]
    if not ids:
        return {}
    return {p.id: media_url(p.user_id, storage.THUMB, p.filename)
            for p in db.query(GalleryPhoto).filter(GalleryPhoto.id.in_(ids))}


def _photos(db, uid, intent, terms, phrase, need, limit, browsing, strict):
    base = db.query(GalleryPhoto).filter(GalleryPhoto.user_id == uid,
                                         GalleryPhoto.is_trashed == 0)
    period = _period(intent["year"], intent["month"])
    if period:
        base = base.filter(GalleryPhoto.taken_at >= period[0],
                           GalleryPhoto.taken_at <= period[1])
    if intent["videos"]:
        base = base.filter(GalleryPhoto.kind == "video")
    if intent["favourites"]:
        base = base.filter(GalleryPhoto.is_favorite == 1)
    narrowed = bool(period or intent["videos"] or intent["favourites"])

    if browsing or not terms:
        # "videos", "favourite photos", "photos 2024": the newest that fit.
        if not (browsing or intent["videos"] or intent["favourites"]):
            return [], None, 0
        rows = base.order_by(GalleryPhoto.taken_at.desc()).limit(limit).all()
        return [_photo_row(p, "browse") for p in rows], 1.0, base.count()

    words = intent["terms"]                 # as typed, one per entry of `terms`
    # Asking for more ("Show more") widens what is considered in step, so the
    # hundredth result is chosen as carefully as the sixth.
    window = max(PHOTO_CANDIDATES, limit * 4)

    # WHAT. Labels each typed word names, matched strictly (see _labels_for).
    word_labels = [_labels_for(w) for w in words]
    label_hits = set().union(*word_labels) if word_labels else set()

    # WHO. A word that is the name of somebody in the library is that person,
    # not a description: "meera beach" is Meera, at a beach. A name still being
    # typed ("mee") finds the person's photos too, but only a whole name word
    # is taken out of the description — and not when it is also something to
    # look for: "baby" stays a baby even if somebody called Baby is tagged.
    who: dict[int, str] = {}
    sure: set[int] = set()                  # people named by a whole word
    named: set[int] = set()                 # typed words that were such a name
    for pid, name in (db.query(Person.id, Person.name)
                      .filter(Person.user_id == uid, Person.is_hidden == 0,
                              Person.name.isnot(None), Person.name != "")
                      .limit(ROW_CAP)):
        f = _Field(name, 1.0)
        for k, w in enumerate(words):
            if w in f.words:
                who[pid] = name
                if not word_labels[k]:
                    sure.add(pid)
                    named.add(k)
            elif len(w) >= 3 and any(x.startswith(w) for x in f.words):
                who[pid] = name
    in_photo: dict[int, list[str]] = {}
    of_sure: set[int] = set()               # photos with a surely-named person
    if who:
        for photo_id, person_id in (db.query(PhotoPerson.photo_id, PhotoPerson.person_id)
                                    .filter(PhotoPerson.person_id.in_(sorted(who)))
                                    .limit(50_000)):
            in_photo.setdefault(photo_id, []).append(who[person_id])
            if person_id in sure:
                of_sure.add(photo_id)

    # Narrow in SQL: any word in any text column, a matching label, or a
    # matching person. Scoring below decides which of these really answer.
    likes = []
    for alts in terms:
        for a in alts:
            pat = f"%{a}%"
            likes += [GalleryPhoto.caption.like(pat), GalleryPhoto.orig_name.like(pat),
                      GalleryPhoto.ocr_text.like(pat), GalleryPhoto.place.like(pat),
                      GalleryPhoto.camera.like(pat)]
    labelled = None
    if label_hits:
        labelled = GalleryPhoto.id.in_(
            db.query(PhotoLabel.photo_id).filter(PhotoLabel.user_id == uid,
                                                 PhotoLabel.label.in_(sorted(label_hits))))
        likes.append(labelled)
    if who:
        # A subquery, not the id list: one person can be in tens of thousands.
        likes.append(GalleryPhoto.id.in_(
            db.query(PhotoPerson.photo_id).filter(PhotoPerson.person_id.in_(sorted(who)))))
    cands = {p.id: p for p in (base.filter(or_(*likes))
                               .order_by(GalleryPhoto.taken_at.desc())
                               .limit(window))}

    # LOOKS. The description is the question as asked — including words that
    # name a kind of record ("people eating", "birthday card") — less the
    # names of people. Only on the strict pass: look-alikes for half a query
    # are not an answer. And only for words: a bare number describes nothing.
    looks: dict[int, float] = {}
    names = {words[k] for k in named}
    describe = " ".join(w for w in intent.get("describe", words) if w not in names)
    visual = bool(strict and any(c.isalpha() for c in describe)
                  and not intent["videos"] and vision.clip_available())
    if visual:
        try:
            # Somebody named: only their photos. A date or "favourites": only
            # those, when that set is small enough to hand over; otherwise the
            # filter is applied to what comes back, below.
            within = None
            if sure:
                within = of_sure
            elif narrowed:
                ids = [i for (i,) in base.with_entities(GalleryPhoto.id).limit(50_001)]
                if len(ids) <= 50_000:
                    within = set(ids)
            looks = dict(photoindex.search(db, uid, describe,
                                           limit=max(LOOK_HITS, limit), within=within))
            missing = [i for i in looks if i not in cands]
            if missing:
                # Through `base`, so a trashed photo or one outside the date
                # asked for never comes back just because it looks right.
                for p in base.filter(GalleryPhoto.id.in_(missing)):
                    cands[p.id] = p
            looks = {i: m for i, m in looks.items() if i in cands}
        except Exception:  # noqa: BLE001 — looks are a bonus; words still answer
            looks = {}

    labels: dict[int, list[str]] = {}
    if cands and label_hits:
        ids = sorted(cands)
        for i in range(0, len(ids), 900):
            for pid, lab in (db.query(PhotoLabel.photo_id, PhotoLabel.label)
                             .filter(PhotoLabel.photo_id.in_(ids[i:i + 900]),
                                     PhotoLabel.label.in_(sorted(label_hits)))):
                labels.setdefault(pid, []).append(lab or "")

    # A typed word also matches the labels it names: "puppy" is satisfied by a
    # photo labelled "dog".
    photo_terms = [alts | word_labels[k] for k, alts in enumerate(terms)]

    # How each candidate looks, to order the ones that matched equally by word.
    margin: dict[int, float] = dict(looks)
    if visual and cands:
        try:
            margin.update(photoindex.margins(
                db, uid, describe, [i for i in cands if i not in margin]))
        except Exception:  # noqa: BLE001
            pass

    newest = sorted(cands.values(), key=lambda p: (str(p.taken_at or ""), p.id), reverse=True)
    scored = []
    for i, p in enumerate(newest):
        fields = [_Field(p.caption, 1.0),
                  _Field(" ".join(in_photo.get(p.id, [])), 0.95, "who is in it"),
                  _Field(p.place, 0.9, "place"),
                  _Field(" ".join(labels.get(p.id, [])), 0.8, "what is in it"),
                  _Field(p.orig_name, 0.6, "file name"),
                  _Field((p.ocr_text or "")[:5000], 0.5, "text in the photo"),
                  _Field(p.camera, 0.4, "camera")]
        s, m, why = _score(fields, photo_terms, phrase)
        look = LOOK_MOST * math.tanh(max(0.0, margin.get(p.id, 0.0)) / LOOK_SCALE)
        if m >= need and s > 0:
            scored.append((s * (1 if strict else 0.6) + 0.05 / (1 + i) + look,
                           p, "text", why))
        elif p.id in looks:
            scored.append((LOOK_BASE + look, p, "looks", None))
    scored.sort(key=lambda s: -s[0])

    out = []
    for _, p, matched, why in scored[:limit]:
        row = _photo_row(p, matched)
        if why:
            row["why"] = why
        out.append(row)
    count = len(scored)
    if strict and labelled is not None and len(terms) == 1 and count >= window:
        # Only the newest few hundred were scored. For one word that names a
        # label, every photo carrying the label is a match, and the label
        # index can count those without reading a single photo.
        count = max(count, base.filter(labelled).count())
    return out, (scored[0][0] if scored else None), count


def _photo_row(p, matched: str) -> dict:
    """The gallery's own photo fields (url, thumb, date, kind…) so a result can
    open straight in the photo viewer, plus what a search row shows."""
    row = _photo_fields(p)
    row.update({
        "title": p.caption or p.place or p.orig_name or "Photo",
        "sub": " · ".join(x for x in (ist.fmt(p.taken_at, with_time=False) or "",
                                      p.place or "") if x),
        "matched": matched, "route": "gallery",
    })
    return row
