"""Notes — a Google-Keep-style module: free-text notes and checklists, with a
colour, labels, pin and archive, plus a recycle bin and search.

A note is either kind='note' (its text is in `body`) or kind='checklist' (its
lines are NoteItem rows). Labels are stored as a JSON array on the note; the list
endpoint also returns every label in use so a client can offer them. Images and a
per-note reminder are stage 2 — the `reminder_at` column already exists so it need
not be migrated in later.
"""
import json

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from .. import ist
from ..database import get_db
from ..helpers import audit, to_dict
from ..models import Note, NoteItem, User
from ..security import guard

router = APIRouter(prefix="/api/notes", tags=["notes"])

# The Keep-like palette. Anything else falls back to 'default' rather than being
# stored, so a client typo cannot put an unrenderable colour on a note.
COLORS = {"default", "red", "orange", "yellow", "green", "teal", "blue",
          "darkblue", "purple", "pink", "brown", "grey"}


def _labels(raw) -> list:
    """A clean list of label strings from either a list or the stored JSON."""
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    try:
        v = json.loads(raw or "[]")
        return [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []
    except Exception:
        return []


def _items_by_note(db: Session, note_ids: list) -> dict:
    """Every checklist line for these notes in ONE query, grouped by note.

    _present used to run one query per note, so a Notes screen of 1000 notes
    was 1001 queries."""
    out: dict = {nid: [] for nid in note_ids}
    if not note_ids:
        return out
    # In slices of 500: an old SQLite allows only 999 bound parameters.
    for i in range(0, len(note_ids), 500):
        rows = (db.query(NoteItem).filter(NoteItem.note_id.in_(note_ids[i:i + 500]))
                .order_by(NoteItem.note_id.asc(), NoteItem.position.asc(),
                          NoteItem.id.asc()).all())
        for it in rows:
            out.setdefault(it.note_id, []).append(it)
    return out


def _present(n: Note, db: Session, items: list | None = None) -> dict:
    d = to_dict(n)
    d["labels"] = _labels(n.labels)
    d["pinned"] = bool(n.pinned)
    d["archived"] = bool(n.archived)
    if items is None:
        items = _items_by_note(db, [n.id])[n.id]
    d["items"] = [{"id": it.id, "text": it.text, "checked": bool(it.checked),
                   "position": it.position} for it in items]
    return d


def _like_escape(s: str) -> str:
    """Make `s` literal inside a LIKE pattern (escape character '!')."""
    return s.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def _set_items(db: Session, note: Note, user: User, items) -> None:
    """Replace a checklist note's lines with the given list. Empty lines drop out,
    the way Keep discards a blank checklist row."""
    db.query(NoteItem).filter(NoteItem.note_id == note.id).delete()
    pos = 0
    for it in (items or []):
        if isinstance(it, dict):
            text = (it.get("text") or "").strip()
            checked = 1 if it.get("checked") else 0
        else:
            text, checked = str(it).strip(), 0
        if not text:
            continue
        db.add(NoteItem(note_id=note.id, user_id=user.id, text=text[:1000],
                        checked=checked, position=pos))
        pos += 1


@router.get("")
def index(bucket: str = "active", label: str = "", q: str = "",
          user: User = Depends(guard("notes", "view")), db: Session = Depends(get_db)):
    sel = db.query(Note).filter(Note.user_id == user.id)
    b = (bucket or "active").lower()
    if b == "archived":
        sel = sel.filter(Note.archived == 1, Note.is_trashed == 0)
    elif b == "trashed":
        sel = sel.filter(Note.is_trashed == 1)
    else:                                      # active: not archived, not binned
        sel = sel.filter(Note.archived == 0, Note.is_trashed == 0)

    if q.strip():
        like = f"%{q.strip()}%"
        hit_items = [r[0] for r in db.query(NoteItem.note_id).filter(
            NoteItem.user_id == user.id, NoteItem.text.ilike(like))]
        sel = sel.filter(or_(Note.title.ilike(like), Note.body.ilike(like),
                             Note.id.in_(hit_items) if hit_items else Note.id == -1))

    lab = label.strip()
    if lab:
        # Filtered in SQL, BEFORE the limit. It was applied in Python to the
        # first 1000 rows, so a label view on a big library silently missed
        # notes. Labels are stored as a JSON array, so a label appears as its
        # JSON string — quotes included, which stops "work" matching "homework".
        # Both escapings are tried: json.dumps writes \uXXXX for non-ASCII by
        # default, and a row written another way may hold the raw text. The
        # exact Python check below drops any LIKE false positive.
        forms = {json.dumps(lab), json.dumps(lab, ensure_ascii=False)}
        sel = sel.filter(or_(*[Note.labels.like(f"%{_like_escape(f)}%", escape="!")
                               for f in forms]))

    # Pinned first, then manual order, then most-recently-touched — Keep's order.
    rows = sel.order_by(Note.pinned.desc(), Note.position.asc(),
                        Note.updated_at.desc()).limit(1000).all()
    if lab:
        rows = [r for r in rows if lab in _labels(r.labels)]
    items = _items_by_note(db, [r.id for r in rows])
    out = [_present(r, db, items.get(r.id, [])) for r in rows]

    # Every label in use (excluding the bin), for the client's label rail.
    all_labels = sorted({lab for r in db.query(Note.labels).filter(
        Note.user_id == user.id, Note.is_trashed == 0) for lab in _labels(r[0])})
    return {"items": out, "labels": all_labels}


@router.post("")
def create(body: dict = Body(...), user: User = Depends(guard("notes", "create")),
           db: Session = Depends(get_db)):
    now = ist.now()
    kind = "checklist" if body.get("kind") == "checklist" else "note"
    color = body.get("color") if body.get("color") in COLORS else "default"
    n = Note(user_id=user.id, title=(body.get("title") or "").strip()[:255],
             body=(body.get("body") or "") if kind == "note" else "",
             kind=kind, color=color,
             labels=json.dumps(_labels(body.get("labels"))),
             pinned=1 if body.get("pinned") else 0,
             archived=0, is_trashed=0, position=0,
             created_at=now, updated_at=now)
    db.add(n); db.commit(); db.refresh(n)
    if kind == "checklist":
        _set_items(db, n, user, body.get("items"))
        db.commit()
    audit(db, user.id, "create", "note", n.id, {"label": n.title or "(note)"})
    return {"item": _present(n, db)}


@router.put("/{id}")
def update(id: int, body: dict = Body(...), user: User = Depends(guard("notes", "edit")),
           db: Session = Depends(get_db)):
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    if "title" in body:
        n.title = (body.get("title") or "").strip()[:255]
    if "kind" in body and body["kind"] in ("note", "checklist"):
        n.kind = body["kind"]
    if "body" in body:
        n.body = body.get("body") or ""
    if "color" in body and body["color"] in COLORS:
        n.color = body["color"]
    if "labels" in body:
        n.labels = json.dumps(_labels(body.get("labels")))
    if "items" in body:
        _set_items(db, n, user, body.get("items"))
    if "pinned" in body:
        n.pinned = 1 if body.get("pinned") else 0
    if "archived" in body:
        n.archived = 1 if body.get("archived") else 0
    if "reminder_at" in body:
        # A NOTE CAN REMIND YOU NOW. The column has been here since the first
        # release with a comment calling it stage 2, and nothing ever set it —
        # stored, shown on the form, acted on by nobody, which is the same
        # shape of dead control that notify_email was. The phone schedules a
        # local alarm from this; empty clears it.
        raw = body.get("reminder_at")
        n.reminder_at = raw if raw else None
    n.updated_at = ist.now(); db.commit(); db.refresh(n)
    audit(db, user.id, "update", "note", id, {"label": n.title or "(note)"})
    return {"item": _present(n, db)}


@router.post("/{id}/pin")
def pin(id: int, user: User = Depends(guard("notes", "edit")), db: Session = Depends(get_db)):
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    n.pinned = 0 if n.pinned else 1
    n.updated_at = ist.now(); db.commit()
    return {"id": id, "pinned": bool(n.pinned)}


@router.post("/{id}/archive")
def archive(id: int, user: User = Depends(guard("notes", "edit")), db: Session = Depends(get_db)):
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    n.archived = 0 if n.archived else 1
    # Un-pin on archive, the way Keep does — a pinned note in the archive would
    # sit above the ones you actually kept out.
    if n.archived:
        n.pinned = 0
    n.updated_at = ist.now(); db.commit()
    return {"id": id, "archived": bool(n.archived)}


@router.post("/{id}/trash")
def trash(id: int, user: User = Depends(guard("notes", "delete")), db: Session = Depends(get_db)):
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    n.is_trashed = 1
    n.updated_at = ist.now(); db.commit()
    audit(db, user.id, "trash", "note", id, {"label": n.title or "(note)"})
    return {"id": id, "trashed": True}


@router.post("/{id}/restore")
def restore(id: int, user: User = Depends(guard("notes", "edit")), db: Session = Depends(get_db)):
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    n.is_trashed = 0
    n.updated_at = ist.now(); db.commit()
    return {"id": id, "trashed": False}


@router.delete("/{id}")
def delete(id: int, user: User = Depends(guard("notes", "delete")), db: Session = Depends(get_db)):
    """Delete for good — its checklist lines go with it."""
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")
    db.query(NoteItem).filter(NoteItem.note_id == id).delete()
    label = n.title
    db.delete(n); db.commit()
    audit(db, user.id, "delete", "note", id, {"label": label or "(note)"})
    return {"deleted": id}


@router.post("/{id}/copy")
def copy(id: int, user: User = Depends(guard("notes", "create")),
         db: Session = Depends(get_db)):
    """Make a copy — Keep's own wording, and the thing a note is most often
    wanted for: a shopping list you used last week, a packing list, a format.

    The copy is NOT pinned and NOT archived however the original was. Pinning is
    a statement about what is at the top of your list right now, and a duplicate
    inheriting it pushes the original out of the way with something identical.
    The reminder is left behind for the same reason: two alarms for one thing is
    the bug this project has just finished fixing elsewhere.
    """
    n = db.query(Note).filter(Note.id == id, Note.user_id == user.id).first()
    if not n:
        raise HTTPException(404, "note not found")

    now = ist.now()
    made = Note(user_id=user.id, title=n.title, body=n.body, kind=n.kind,
                color=n.color, labels=n.labels, pinned=0, archived=0,
                is_trashed=0, position=0, created_at=now, updated_at=now)
    db.add(made); db.commit(); db.refresh(made)

    if n.kind == "checklist":
        items = (db.query(NoteItem).filter(NoteItem.note_id == n.id)
                 .order_by(NoteItem.position.asc(), NoteItem.id.asc()).all())
        for it in items:
            # UNTICKED. A copied shopping list with everything already ticked is
            # of no use to anybody — the reason to copy one is to do it again.
            db.add(NoteItem(note_id=made.id, user_id=user.id, text=it.text,
                            checked=0, position=it.position))
        db.commit()

    audit(db, user.id, "create", "note", made.id,
          {"label": made.title or "(note)", "copied_from": n.id})
    return {"item": _present(made, db)}


#: How many notes one bulk call may touch.
#:
#: Generous, because selecting everything in a bucket and archiving it is a real
#: thing to do, and small enough that a hand-written request cannot ask the
#: server to rewrite a library in one transaction.
BULK_MAX = 200


@router.post("/bulk")
def bulk(body: dict = Body(...), user: User = Depends(guard("notes", "edit")),
         db: Session = Depends(get_db)):
    """One action over several notes.

    ONE REQUEST, NOT ONE PER NOTE. Selecting eleven notes and archiving them was
    eleven round trips from a phone, each able to fail on its own — so a flaky
    connection left some archived and some not, with no way to tell which
    without reading the list.

    Returns how many were changed, and the ids, so the caller can offer Undo
    against exactly those: Keep's whole multi-select is only usable because
    every bulk action can be taken back.
    """
    action = str(body.get("action") or "").strip().lower()
    ids = [int(i) for i in (body.get("ids") or [])
           if isinstance(i, (int, float)) or str(i).lstrip("-").isdigit()]
    ids = ids[:BULK_MAX]
    if not ids:
        raise HTTPException(400, "ids is required")

    rows = (db.query(Note)
            .filter(Note.id.in_(ids), Note.user_id == user.id).all())
    if not rows:
        return {"changed": 0, "ids": []}

    now = ist.now()
    touched = []
    for n in rows:
        if action == "pin":
            n.pinned = 1 if body.get("value", True) else 0
        elif action == "archive":
            n.archived = 1 if body.get("value", True) else 0
            # Archiving unpins, as Keep does: a pinned note at the top of the
            # archive is a contradiction, and it would come back pinned.
            if n.archived:
                n.pinned = 0
        elif action == "trash":
            n.is_trashed = 1 if body.get("value", True) else 0
            if n.is_trashed:
                n.pinned = 0
        elif action == "color":
            colour = body.get("color")
            n.color = colour if colour in COLORS else "default"
        elif action == "label":
            # ADDS, never replaces. Labelling eleven notes "Trip" must not strip
            # whatever else each of them was already filed under.
            have = _labels(n.labels)
            for l in _labels(body.get("labels")):
                if l not in have:
                    have.append(l)
            n.labels = json.dumps(have)
        elif action == "unlabel":
            drop = {l.lower() for l in _labels(body.get("labels"))}
            n.labels = json.dumps(
                [l for l in _labels(n.labels) if l.lower() not in drop])
        else:
            raise HTTPException(400, f"unknown action: {action}")
        n.updated_at = now
        touched.append(n.id)

    db.commit()
    audit(db, user.id, "update", "note", touched[0] if touched else None,
          {"bulk": action, "count": len(touched)})
    return {"changed": len(touched), "ids": touched}
