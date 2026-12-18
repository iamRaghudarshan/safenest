"""Things the library implies, offered rather than done.

Sections 39, 40 and the "automatic" half of 41. The app can see that eleven
photos were taken on one afternoon, that forty documents are sitting loose at
the top level, that nine photos are near-duplicates of each other. Acting on
any of that without asking produces a library somebody has to undo, and the
person who minds most is the one whose library is already large.

So nothing here changes anything. Each suggestion is a proposal with a stable
KEY, and the key is what makes "no" mean no: a dismissal is stored against it,
and the same proposal is never offered again. Without that, "not now" becomes
"ask me every time I open the app", which is how people learn to ignore a
panel entirely.

WHY THE KEY IS DERIVED, NOT STORED. A suggestion is recomputed from the
library each time it is asked for — there is no queue of pending proposals to
keep in step with reality. That means the key has to fall out of the thing
itself ("collage:2026-05-01") rather than being handed out, or a dismissal
would attach to a row that no longer exists and the proposal would come back
wearing a new number.
"""
from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import ist
from .models import Document, GalleryPhoto, Suggestion

#: A day needs at least this many photos before a collage is worth offering.
#: Three is a coincidence; six is an afternoon.
COLLAGE_MIN_PHOTOS = 6

#: And a moving highlight wants more than a collage, because its whole appeal
#: is that there is too much to lay out at once.
REEL_MIN_PHOTOS = 10

#: Loose documents at the top level before "shall I file these?" is worth
#: saying. Below this it is faster to drag them than to read the offer.
FILE_MIN_DOCS = 8

#: How many suggestions to return. A list nobody reaches the end of is a list
#: nobody reads the start of either.
MAX_SUGGESTIONS = 8


def _dismissed(db: Session, user_id: int) -> set[str]:
    return {k for (k,) in db.query(Suggestion.key)
            .filter(Suggestion.user_id == user_id).all()}


def _days_with_photos(db: Session, user_id: int, minimum: int):
    """Days holding at least `minimum` live, unarchived photos, newest first."""
    rows = (db.query(GalleryPhoto.taken_at, func.count(GalleryPhoto.id))
            .filter(GalleryPhoto.user_id == user_id,
                    GalleryPhoto.is_trashed == 0,
                    (GalleryPhoto.is_archived == 0)
                    | (GalleryPhoto.is_archived.is_(None)),
                    GalleryPhoto.taken_at.isnot(None),
                    # A creation of a creation is a hall of mirrors: anything
                    # this module made is excluded from what it looks at.
                    (GalleryPhoto.caption.is_(None))
                    | (~GalleryPhoto.caption.like("Collage %")))
            .group_by(GalleryPhoto.taken_at)
            .having(func.count(GalleryPhoto.id) >= minimum)
            .order_by(GalleryPhoto.taken_at.desc())
            .limit(40).all())
    return [(d, int(n)) for d, n in rows if d]


def _day_words(day) -> str:
    """A date a person would say out loud: "1 May 2026".

    Not strftime("%-d %B %Y"). The dash flag that strips a leading zero is a
    glibc extension: it raises ValueError on Windows, which is where this
    runs, and it would have taken the whole suggestions panel down on the one
    platform it ships to.
    """
    try:
        return "%d %s %d" % (day.day, day.strftime("%B"), day.year)
    except Exception:
        return str(day)


#: Two pictures this alike (CLIP cosine) are the same moment twice — a burst,
#: a retake. A collage holding both looks like a mistake.
SAME_SHOT = 0.93


def _pick_day(db: Session, user_id: int, day) -> dict:
    """The photos of one day worth putting in a creation, and why.

    REPORTED: "it suggested a collage but it is not done intelligently". It
    took the first twelve uploads of the day by id — screenshots, receipts,
    five frames of one burst, a video's poster — and called that a collage.
    Now a picture has to be a PHOTO (not a video, screenshot, document or an
    earlier creation), only one of each near-identical run is kept, and
    photos with people you know, or favourites, come first. They are then
    put back in the order they were taken, because a day reads in time.

    Returns {"ids": chosen, "pool": every usable photo of the day (for the
    editor), "people": names seen}.
    """
    import numpy as np
    from .models import PhotoFace, PhotoVector, Person
    from . import vision

    rows = (db.query(GalleryPhoto)
            .filter(GalleryPhoto.user_id == user_id,
                    GalleryPhoto.is_trashed == 0,
                    (GalleryPhoto.is_archived == 0) | (GalleryPhoto.is_archived.is_(None)),
                    GalleryPhoto.taken_at == day,
                    (GalleryPhoto.kind.is_(None)) | (GalleryPhoto.kind != "video"))
            .all())

    def not_a_photo(p) -> bool:
        name = f"{p.orig_name or ''} {p.caption or ''}".lower()
        return ("screenshot" in name or "screen shot" in name
                or name.lstrip().startswith(("collage ", "highlight "))
                or (p.caption or "").startswith(("Collage", "Highlight")))

    rows = [p for p in rows if not not_a_photo(p)]
    if not rows:
        return {"ids": [], "pool": [], "people": []}
    ids = [p.id for p in rows]

    docs = {pid for (pid,) in db.query(PhotoFace.photo_id)
            .filter(PhotoFace.photo_id.in_(ids), PhotoFace.bbox == "document")}
    vecs = {}
    for pid, blob in db.query(PhotoVector.photo_id, PhotoVector.vec).filter(PhotoVector.photo_id.in_(ids)):
        v = vision.unpack(blob)
        if v.any():
            vecs[pid] = v / (np.linalg.norm(v) or 1.0)
            if vision.looks_like_document(v):
                docs.add(pid)
    rows = [p for p in rows if p.id not in docs]

    faces: dict[int, set] = {}
    for pid, person in (db.query(PhotoFace.photo_id, PhotoFace.person_id)
                        .filter(PhotoFace.photo_id.in_([p.id for p in rows]),
                                PhotoFace.person_id.isnot(None))):
        faces.setdefault(pid, set()).add(person)
    named = {pid: name for pid, name in db.query(Person.id, Person.name)
             .filter(Person.user_id == user_id,
                     (Person.is_hidden.is_(None)) | (Person.is_hidden != 1))
             if name and not name.lower().startswith("person ")}

    def score(p) -> float:
        known = len(faces.get(p.id, set()) & named.keys())
        return (3.0 * known + 1.0 * bool(faces.get(p.id)) + 2.0 * bool(p.is_favorite))

    # Best first, keeping only one of each run of near-identical shots.
    kept = []
    for p in sorted(rows, key=lambda p: (-score(p), p.id)):
        v = vecs.get(p.id)
        if v is not None and any(float(v @ vecs[q.id]) >= SAME_SHOT
                                 for q in kept if q.id in vecs):
            continue
        kept.append(p)

    when = lambda p: (p.shot_at is None, p.shot_at or 0, p.id)  # noqa: E731
    pool = sorted(kept, key=when)
    people: list[str] = []
    for p in sorted(kept, key=lambda p: -score(p)):
        for person in faces.get(p.id, ()):
            nm = named.get(person)
            if nm and nm not in people:
                people.append(nm)
    return {"ids": [p.id for p in pool], "pool": [p.id for p in pool], "people": people[:3],
            "ranked": [p.id for p in kept]}


def _people_words(names: list[str]) -> str:
    if not names:
        return ""
    if len(names) == 1:
        return f" with {names[0]}"
    return " with " + ", ".join(names[:-1]) + f" and {names[-1]}"


def build(db: Session, user_id: int) -> list[dict]:
    """Everything worth offering right now, best first."""
    skip = _dismissed(db, user_id)
    out: list[dict] = []

    # ---- a collage, or a moving highlight, from a busy day -----------------
    for day, _n in _days_with_photos(db, user_id, COLLAGE_MIN_PHOTOS):
        if any(k.endswith(":" + day.isoformat()) for k in skip):
            continue        # said no (or made it) for this day already
        picked = _pick_day(db, user_id, day)
        good = len(picked["pool"])
        if good < COLLAGE_MIN_PHOTOS:
            continue        # a busy day of screenshots is not a memory
        kind = "reel" if good >= REEL_MIN_PHOTOS else "collage"
        key = f"{kind}:{day.isoformat()}"
        # The best photos, shown in the order they were taken.
        best = set(picked["ranked"][:9 if kind == "collage" else 20])
        chosen = [pid for pid in picked["pool"] if pid in best]
        out.append({
            "key": key,
            "kind": kind,
            "title": ("A moving highlight from " if kind == "reel"
                      else "A collage from ") + _day_words(day) + _people_words(picked["people"]),
            "detail": (f"{good} photos" if len(chosen) == good
                       else f"The best {len(chosen)} of {good} photos"),
            "day": day.isoformat(),
            "photo_ids": chosen,
            # Everything usable that day, so the editor can swap photos in.
            "pool": picked["pool"][:60],
        })
        if len(out) >= MAX_SUGGESTIONS:
            return out

    # ---- loose documents --------------------------------------------------
    loose = (db.query(func.count(Document.id))
             .filter(Document.user_id == user_id, Document.is_trashed == 0,
                     Document.folder_id.is_(None)).scalar() or 0)
    if loose >= FILE_MIN_DOCS and "file-loose" not in skip:
        # By KIND, because that is the grouping the classifier already made
        # and the one a person would have used anyway.
        by_kind = (db.query(Document.kind, func.count(Document.id))
                   .filter(Document.user_id == user_id, Document.is_trashed == 0,
                           Document.folder_id.is_(None),
                           Document.kind.isnot(None))
                   .group_by(Document.kind)
                   .order_by(func.count(Document.id).desc()).limit(4).all())
        groups = [{"kind": k, "count": int(n)} for k, n in by_kind if k and n >= 3]
        if groups:
            out.append({
                "key": "file-loose",
                "kind": "file_documents",
                "title": "File loose documents into folders",
                "detail": f"{loose} are sitting at the top level",
                "groups": groups,
            })

    return out[:MAX_SUGGESTIONS]


def dismiss(db: Session, user_id: int, key: str) -> None:
    """Remember a no. Idempotent — saying no twice is still no."""
    key = (key or "").strip()[:120]
    if not key:
        return
    if db.query(Suggestion).filter(Suggestion.user_id == user_id,
                                   Suggestion.key == key).first():
        return
    db.add(Suggestion(user_id=user_id, key=key, created_at=ist.now()))
    db.commit()
