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

Deliberately NOT an embedding model over the records: a personal finance
database is a small set of short, structured rows, where matching the words
beats vector similarity and needs no extra download. Photos are the exception:
they have no words, so they also go through CLIP, which is already here.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import ist, storage, vision
from ..database import get_db
from ..models import (Album, CreditCard, Document, DocumentFolder, Expense,
                      GalleryPhoto, Habit, Insurance, Investment, Loan, Memory,
                      Note, NoteItem, Person, PhotoLabel, Reminder, Todo, User,
                      UserModule, VaultItem)
from ..security import get_current_user
from .gallery import _present as _photo_fields, media_url

router = APIRouter(prefix="/api/search", tags=["search"])

PER_KIND = 6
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
    "selfie": "photos", "selfies": "photos",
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

    terms = []
    for w in words:
        if w in STOP or w in MODULE_WORDS:
            continue
        if w in _MONTHS and (w != "may" or out["year"]):
            continue
        if out["year"] and w == str(out["year"]):
            continue
        if w in ("favourite", "favourites", "favorite", "favorites", "starred"):
            continue
        if len(w) < 2 and not w.isdigit():
            continue
        if w not in terms:
            terms.append(w)
    out["terms"] = terms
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

    return [
        ("documents", "Documents",
         lambda: db.query(Document).filter(Document.user_id == uid,
                                           Document.is_trashed == 0),
         lambda r: [_Field(r.title, 1.0), _Field(r.orig_name, 0.8),
                    _Field(r.doc_number, 0.9, "number"), _Field(r.category, 0.6),
                    _Field(r.notes, 0.6, "notes"),
                    _Field((r.ocr_text or "")[:20000], 0.45, "inside the scan")],
         lambda r: {"id": r.id, "title": r.title or r.orig_name or "Document",
                    "sub": r.category or "", "when": _when(r.expiry_date),
                    "route": "documents",
                    "inside": bool(r.ocr_text and low in _norm(r.ocr_text)
                                   and low not in _norm(r.title))},
         None),
        ("folders", "Folders",
         lambda: db.query(DocumentFolder).filter(DocumentFolder.user_id == uid,
                                                 DocumentFolder.is_trashed == 0),
         lambda r: [_Field(r.name, 1.0)],
         lambda r: {"id": r.id, "title": r.name or "Folder", "sub": "Folder",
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

@router.get("")
def search(q: str = "", limit: int = PER_KIND,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Everything matching, grouped by what kind of thing it is, best first."""
    intent = parse(q)
    text = intent["text"]
    if len(text) < 2:
        return {"query": text, "groups": [], "total": 0, "understood": {}}

    limit = max(1, min(int(limit or PER_KIND), 25))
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
            for i, r in enumerate(rows):
                if (year or month) and when is not None and not _in_period(when(r), year, month):
                    continue
                if browsing:
                    scored.append((1.0 - i * 1e-6, r, None))
                    continue
                s, m, why = _score(fields(r), terms, phrase)
                if m >= need and s > 0:
                    # Newer rows win ties: a tiny bonus by position, never more
                    # than a fraction of one word's worth.
                    scored.append((s * (1 if strict else 0.6) + 0.05 / (1 + i), r, why))
            add(kind, label, scored, present)

        for g in _visual(db, uid, intent, terms, phrase, need, limit, browsing,
                         wanted, permitted, strict):
            groups.append(g)
        return groups

    groups = run(strict=True)
    relaxed = False
    if not groups and len(terms) > 1:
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


# ── photos, albums and people ─────────────────────────────────────────────────

# Below this many photos, CLIP's nearest neighbour means nothing: it returns the
# closest of a handful whatever is asked. Measured on this library — "qwertyuiop"
# scored HIGHER than "food" (0.247 vs 0.222). Raw CLIP cosine is not comparable
# across queries, so no threshold can fix it; only having enough photos can.
CLIP_MIN_LIBRARY = 50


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

    if browsing or not terms:
        # "videos", "favourite photos", "photos 2024": the newest that fit.
        if not (browsing or intent["videos"] or intent["favourites"]):
            return [], None, 0
        rows = base.order_by(GalleryPhoto.taken_at.desc()).limit(limit).all()
        return [_photo_row(p, "browse") for p in rows], 1.0, base.count()

    # Labels the photos were tagged with ("beach", "food"), matched forgivingly
    # against the user's own vocabulary of labels — a short list.
    vocab = [r[0] for r in db.query(PhotoLabel.label)
             .filter(PhotoLabel.user_id == uid).distinct().limit(3000) if r[0]]
    label_hits = set()
    for alts in terms:
        for lab in vocab:
            if _hit(alts, _Field(lab, 1.0), fuzzy=True) > 0:
                label_hits.add(lab)
    tagged = set()
    if label_hits:
        tagged = {r[0] for r in db.query(PhotoLabel.photo_id)
                  .filter(PhotoLabel.user_id == uid,
                          PhotoLabel.label.in_(sorted(label_hits))).limit(5000)}

    # Narrow in SQL: any word in any text column, or a matching label.
    likes = []
    for alts in terms:
        for a in alts:
            pat = f"%{a}%"
            likes += [GalleryPhoto.caption.like(pat), GalleryPhoto.orig_name.like(pat),
                      GalleryPhoto.ocr_text.like(pat), GalleryPhoto.place.like(pat),
                      GalleryPhoto.camera.like(pat)]
    if tagged:
        likes.append(GalleryPhoto.id.in_(sorted(tagged)[:5000]))
    cands = (base.filter(or_(*likes)).order_by(GalleryPhoto.taken_at.desc())
             .limit(PHOTO_CANDIDATES).all())

    labels: dict[int, list[str]] = {}
    if cands:
        for pid, lab in (db.query(PhotoLabel.photo_id, PhotoLabel.label)
                         .filter(PhotoLabel.photo_id.in_([c.id for c in cands]))):
            labels.setdefault(pid, []).append(lab or "")

    scored = []
    for i, p in enumerate(cands):
        fields = [_Field(p.caption, 1.0), _Field(p.place, 0.9, "place"),
                  _Field(" ".join(labels.get(p.id, [])), 0.8, "what is in it"),
                  _Field(p.orig_name, 0.6, "file name"),
                  _Field((p.ocr_text or "")[:5000], 0.5, "text in the photo"),
                  _Field(p.camera, 0.4, "camera")]
        s, m, why = _score(fields, terms, phrase)
        if m >= need and s > 0:
            scored.append((s * (1 if strict else 0.6) + 0.05 / (1 + i), p, why))
    scored.sort(key=lambda s: -s[0])
    out = []
    for _, p, why in scored[:limit]:
        row = _photo_row(p, "text")
        if why:
            row["why"] = why
        out.append(row)
    top = scored[0][0] if scored else None
    count = len(scored)

    # Then by what they look like, when the library is big enough for that
    # guess to carry information. Flagged as a resemblance, not a match.
    if strict and len(out) < limit and vision.clip_available() and not intent["videos"]:
        library = base.count()
        if library >= CLIP_MIN_LIBRARY:
            seen = {r["id"] for r in out}
            try:
                from .. import indexer
                for pid, _score_ in indexer.search(db, uid, intent["text"], limit=limit * 2):
                    if pid in seen:
                        continue
                    photo = db.query(GalleryPhoto).filter(GalleryPhoto.id == pid).first()
                    if photo and not photo.is_trashed and photo.user_id == uid:
                        out.append(_photo_row(photo, matched="looks"))
                        seen.add(pid)
                        count += 1
                    if len(out) >= limit:
                        break
            except Exception:  # noqa: BLE001 — CLIP is a bonus; words still answered
                pass
            if top is None and out:
                top = 0.3
    return out, top, max(count, len(out))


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
