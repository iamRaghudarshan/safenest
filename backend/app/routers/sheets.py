"""Spreadsheets you can EDIT, not only keep.

An .xlsx uploaded to Documents used to open as a page of plain rows and a
Download button, and editing it meant: download, open in Excel, save, come back,
Replace. This router is the other half of the loop. The browser editor (Univer,
see frontend/src/screens/SheetEditor.tsx) asks for the workbook as its own
data model, edits it, and hands it back; the file on disk becomes a real .xlsx
again — openable in Excel, Numbers or LibreOffice on any machine. The phone
opens the same editor in a web view, so there is one editor and one behaviour.

IT IS STILL A DOCUMENT. There is no new table and no new permission: a
spreadsheet is a row in `documents` with a spreadsheet extension, and the
Documents permissions apply — view to open, edit to save, create for a new
one. Folders, favourites, the recycle bin, search and versions all work on it
unchanged, because nothing here knows it is special. The conversion itself
lives in app/sheetfile.py, which is pure and has the tests.

AUTOSAVE AND VERSIONS. The editor saves a couple of seconds after the last
keystroke, so a "version per save" would spend the ten-version cap in half a
minute. Instead the save KEEPS THE FILE IT IS REPLACING AS A VERSION only when
the newest version is not already a Sheets checkpoint from the last thirty
minutes — so the first save of a session always snapshots the untouched
original (the thing a round trip can lose: charts, pivots, macros), and a long
session leaves a checkpoint every half hour, not a version per keystroke.

TWO TABS. A save carries the hash of the file it was opened from. If the file
has changed since — another tab, another device, a Replace — the save is
refused with 409 and the current hash, and the editor asks rather than
silently overwriting whichever copy saved last.
"""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import timedelta

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import doc_thumbs, ist, sheetfile, storage
from .. import indexer
from ..database import get_db
from ..helpers import audit
from ..models import Document, DocumentFolder, DocumentVersion, User
from ..security import guard
from . import documents

router = APIRouter(prefix="/api/sheets", tags=["sheets"])

#: A checkpoint version is kept at most this often during one editing session.
CHECKPOINT_MINUTES = 30
#: What a Sheets checkpoint's note starts with — how the next save recognises it.
CHECKPOINT_NOTE = "Edited in Sheets"

#: Largest file the editor will be handed. The in-memory model is several times
#: the file, and a 30 MB workbook is a few million cells, which the editor would
#: not survive in a browser tab anyway.
MAX_OPEN_BYTES = 30 * 1024 * 1024

#: How many spreadsheets the list shows. It is a launcher, not a search.
LIST_LIMIT = 200


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _present(d: Document, folders: dict[int, str] | None = None) -> dict:
    out = documents._present(d)
    ext = (d.ext or "").lower()
    out["sheet_editable"] = ext in sheetfile.EDITABLE_EXT
    # The card picture follows the file: a new hash is a new URL, so a browser
    # never shows yesterday's cells from its cache.
    out["preview_url"] = (f"/api/sheets/{d.id}/preview?v={(d.content_hash or d.filename or '')[:12]}"
                          if ext in CARD_EXT else None)
    if folders is not None:
        out["folder_name"] = folders.get(d.folder_id) if d.folder_id else None
    return out


#: Spreadsheets the card preview can draw (the old .xls and .ods cannot be read).
CARD_EXT = {"xlsx", "xlsm", "csv", "tsv"}


def _editable(d: Document) -> str:
    """The save format for this document, or a 415 with the reason it cannot be edited."""
    ext = (d.ext or "").lower()
    fmt = sheetfile.EDITABLE_EXT.get(ext)
    if fmt:
        return fmt
    if ext == "xls":
        raise HTTPException(415, "This is an old-format .xls file. Save it as .xlsx in Excel "
                                 "and upload that to edit it here.")
    if ext in ("ods", "numbers"):
        raise HTTPException(415, f"A .{ext} file cannot be edited here. Export it as .xlsx first.")
    raise HTTPException(415, "That is not a spreadsheet")


def _read(d: Document) -> tuple[bytes, str]:
    path = storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename)
    if not os.path.isfile(path):
        raise HTTPException(410, "That file is no longer on the disk")
    size = os.path.getsize(path)
    if size > MAX_OPEN_BYTES:
        raise HTTPException(413, f"That workbook is {size // (1024 * 1024)} MB, which is more than "
                                 "the editor can hold. Download it instead.")
    with open(path, "rb") as fh:
        raw = fh.read()
    return raw, path


@router.get("")
def index(q: str = "", user: User = Depends(guard("documents", "view")),
          db: Session = Depends(get_db)):
    """Every spreadsheet this person has, newest edit first."""
    base = db.query(Document).filter(Document.user_id == user.id, Document.is_trashed == 0,
                                     func.lower(Document.ext).in_(sorted(sheetfile.SHEET_EXT)))
    hits = {}
    if (q or "").strip():
        # Ranked by what the file says, not only its title (see docsearch).
        ranked, _relaxed = documents.docsearch.rank(db, user.id, q, base)
        hits = {h["doc"].id: h for h in ranked}
        rows = [h["doc"] for h in ranked][:LIST_LIMIT]
    else:
        rows = (base.order_by(Document.updated_at.desc(), Document.id.desc())
                .limit(LIST_LIMIT).all())
    ids = {d.folder_id for d in rows if d.folder_id}
    folders = ({f.id: f.name for f in db.query(DocumentFolder)
                .filter(DocumentFolder.user_id == user.id, DocumentFolder.id.in_(ids))}
               if ids else {})
    items = [_present(d, folders) for d in rows]
    for it in items:
        h = hits.get(it["id"])
        if h:
            it["why"], it["snippet"] = h["why"], h["snippet"]
    return {"items": items, "total": len(rows)}


@router.get("/{id}/preview")
def preview(id: int, user: User = Depends(guard("documents", "view")),
            db: Session = Depends(get_db)):
    """A picture of the sheet's first rows for its card, drawn on first ask.

    Cached beside the thumbnails under the stored file's name, which changes on
    every save, so an edited sheet is redrawn on its next view and never
    shows stale cells."""
    d = documents._owned(db, user.id, id)
    ext = (d.ext or "").lower()
    if ext not in CARD_EXT:
        raise HTTPException(404, "No preview")
    name = f"{d.filename}.card.jpg"
    cached = storage.media_path(storage.DOCUMENTS, d.user_id, storage.THUMB, name)
    if os.path.isfile(cached):
        with open(cached, "rb") as fh:
            jpg = fh.read()
    else:
        src = storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename)
        if not os.path.isfile(src) or os.path.getsize(src) > MAX_OPEN_BYTES:
            raise HTTPException(404, "No preview")
        jpg = doc_thumbs.sheet_card(src, ext)
        if not jpg:
            raise HTTPException(404, "No preview")
        try:
            storage.save(storage.DOCUMENTS, d.user_id, storage.THUMB, name, jpg)
        except OSError:
            pass
    return Response(jpg, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.post("")
def create(body: dict = Body(...), user: User = Depends(guard("documents", "create")),
           db: Session = Depends(get_db)):
    """A new, empty workbook, filed as a document."""
    title = str(body.get("title") or "").strip()[:documents.MAX_NAME] or "Untitled spreadsheet"
    folder_id = body.get("folder_id")
    if folder_id is not None:
        try:
            folder_id = int(folder_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "Bad folder")
        documents._own_folder(db, user.id, folder_id)      # 404 if it is not theirs

    kind = str(body.get("template") or "").strip()
    raw = None
    if kind:
        raw = sheetfile.template_xlsx(kind)
        if raw is None:
            raise HTTPException(400, "Unknown starter")
        if not str(body.get("title") or "").strip():
            title = sheetfile.TEMPLATES[kind]["title"]
    raw = raw or sheetfile.blank_xlsx()
    stored = f"{uuid.uuid4().hex}.xlsx"
    storage.save(storage.DOCUMENTS, user.id, storage.ORIGINAL, stored, raw)
    now = ist.now()
    doc = Document(
        user_id=user.id, title=title, category="other",
        filename=stored, orig_name=f"{title}.xlsx"[-255:],
        mime=documents.DOWNLOAD_MIME["xlsx"], ext="xlsx", size_bytes=len(raw),
        has_thumb=0, is_favorite=0, folder_id=folder_id,
        content_hash=_sha(raw), created_at=now, updated_at=now,
    )
    db.add(doc); db.commit(); db.refresh(doc)
    indexer.document_changed()
    audit(db, user.id, "create", "document", doc.id, {"label": doc.title, "sheet": True})
    return {"item": _present(doc)}


@router.get("/{id}")
def open_sheet(id: int, user: User = Depends(guard("documents", "view")),
               db: Session = Depends(get_db)):
    """The workbook as the editor loads it, plus the hash a save must quote."""
    d = documents._owned(db, user.id, id)
    fmt = _editable(d)
    raw, _ = _read(d)
    ext = (d.ext or "").lower()
    try:
        if fmt == "csv":
            book = sheetfile.read_csv(raw, d.title or "Sheet", f"doc-{d.id}",
                                      delimiter="\t" if ext == "tsv" else ",")
        else:
            book = sheetfile.read_xlsx(raw, d.title or "Workbook", f"doc-{d.id}")
    except sheetfile.SheetError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:                      # a shape openpyxl has not met
        print(f"[sheets] open failed for {id}: {exc!r}")
        raise HTTPException(422, "That workbook could not be read")
    return {
        "item": _present(d),
        "workbook": book,
        "hash": d.content_hash or _sha(raw),
        "format": fmt,
        # Said once, on open, by the editor: a CSV keeps values only.
        "keeps_formatting": fmt == "xlsx",
    }


def _checkpoint_due(db: Session, d: Document) -> bool:
    """Should this save keep the outgoing file as a version?

    Yes unless the newest version is a Sheets checkpoint from the last half
    hour. That makes the FIRST save of a session always keep the original, and
    a long session leave a checkpoint every CHECKPOINT_MINUTES rather than one
    per keystroke.
    """
    latest = (db.query(DocumentVersion)
              .filter(DocumentVersion.user_id == d.user_id,
                      DocumentVersion.document_id == d.id)
              .order_by(DocumentVersion.version.desc()).first())
    if latest is None or not (latest.note or "").startswith(CHECKPOINT_NOTE):
        return True
    if latest.created_at is None:
        return True
    return latest.created_at < ist.now() - timedelta(minutes=CHECKPOINT_MINUTES)


@router.put("/{id}")
def save(id: int, body: dict = Body(...), user: User = Depends(guard("documents", "edit")),
         db: Session = Depends(get_db)):
    """Write the editor's workbook back over the file, keeping a version when due."""
    d = documents._owned(db, user.id, id)
    fmt = _editable(d)
    book = body.get("workbook")
    if not isinstance(book, dict):
        raise HTTPException(400, "No workbook in the request")

    raw_now, path_now = _read(d)
    current_hash = d.content_hash or _sha(raw_now)
    base = str(body.get("base_hash") or "")
    if base and base != current_hash and not body.get("force"):
        raise HTTPException(409, "This file has changed since you opened it — on another "
                                 "device, in another tab, or by a Replace. Reload to see it, "
                                 "or save anyway to overwrite it.")

    ext = (d.ext or "").lower()
    try:
        if fmt == "csv":
            raw = sheetfile.write_csv(book, delimiter="\t" if ext == "tsv" else ",")
        else:
            # Written INTO the file on disk, so what the editor does not model
            # (Excel tables, validation, names, the theme) survives the save.
            # None means the book changed nothing.
            structure = body.get("structure")
            raw = sheetfile.write_xlsx(book, original=raw_now,
                                       structure=structure if isinstance(structure, list) else None)
    except sheetfile.SheetError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        print(f"[sheets] save failed for {id}: {exc!r}")
        raise HTTPException(422, "That workbook could not be written")

    new_hash = _sha(raw) if raw is not None else current_hash
    if new_hash == current_hash:
        # Nothing changed — a save the editor sent out of caution. No file, no
        # version, no audit row: a no-op must not look like an edit.
        return {"item": _present(d), "hash": current_hash, "saved": False,
                "kept_as_version": None}

    now = ist.now()
    # .xlsm saves as .xlsx: the macros are gone either way (neither the editor
    # nor openpyxl carries them), and a file called .xlsm with none inside is
    # a file Excel opens with a warning. .csv stays .csv; .tsv stays .tsv.
    new_ext = "xlsx" if fmt == "xlsx" else ext
    new_name = f"{uuid.uuid4().hex}.{new_ext}"
    storage.save(storage.DOCUMENTS, user.id, storage.ORIGINAL, new_name, raw)

    kept = None
    if _checkpoint_due(db, d):
        nxt = (db.query(func.coalesce(func.max(DocumentVersion.version), 0))
               .filter(DocumentVersion.document_id == d.id).scalar() or 0) + 1
        db.add(DocumentVersion(
            user_id=user.id, document_id=d.id, version=int(nxt),
            filename=d.filename, orig_name=d.orig_name, mime=d.mime, ext=d.ext,
            size_bytes=d.size_bytes, content_hash=current_hash,
            note=f"{CHECKPOINT_NOTE} — before {now.strftime('%d-%m-%Y %H:%M')}",
            created_at=now))
        kept = int(nxt)
    else:
        # The outgoing file is covered by a recent checkpoint; it is not kept.
        # Removed AFTER the new one is safely on disk, never before.
        try:
            storage.remove(storage.DOCUMENTS, user.id, storage.ORIGINAL, d.filename)
        except Exception:
            pass

    try:   # the old card picture describes the old cells
        storage.remove(storage.DOCUMENTS, user.id, storage.THUMB, f"{d.filename}.card.jpg")
    except Exception:
        pass
    d.filename = new_name
    if new_ext != ext:
        d.ext = new_ext
        d.mime = documents.DOWNLOAD_MIME.get(new_ext, d.mime)
        stem = os.path.splitext(d.orig_name or d.title or "workbook")[0]
        d.orig_name = f"{stem}.{new_ext}"[-255:]
    d.size_bytes = len(raw)
    d.content_hash = new_hash
    # The indexed text describes the old contents; clearing it re-queues the
    # document for indexing, the same as Replace does.
    d.ocr_text = None
    d.ocr_at = None
    d.updated_at = now
    db.commit()
    indexer.document_changed()

    dropped = 0
    if kept is not None:
        dropped = documents._trim_versions(db, d.id, user.id)
        audit(db, user.id, "sheet_edit", "document", d.id,
              {"label": d.title, "version": kept, "dropped": dropped})

    return {"item": _present(d), "hash": new_hash, "saved": True,
            "kept_as_version": kept, "dropped_oldest": dropped}
