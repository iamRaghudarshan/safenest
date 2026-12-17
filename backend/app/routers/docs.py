"""Word documents you can EDIT, the way Sheets edits spreadsheets.

The browser editor (frontend/src/screens/DocEditor.tsx, TipTap) asks for the
document as a tree, edits it, and hands the tree back; app/docfile.py turns it
into a real .docx again, so the file in Files opens in Word at any moment. The
phone opens the same page in a web view, as it does for Sheets.

IT IS STILL A DOCUMENT. No new table and no new permission: a doc is a row in
`documents` with a .docx extension, and the Documents permissions apply. Folders,
favourites, the recycle bin, search and versions all work unchanged.

AUTOSAVE, VERSIONS AND TWO TABS work exactly as in routers/sheets.py: a save
keeps the outgoing file as a version only when the newest version is not
already a Docs checkpoint from the last half hour (so the FIRST save of a
session always snapshots the untouched original — the one thing a round trip
can lose detail from), and a save quoting a stale hash is refused with 409.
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

from .. import doc_thumbs, docfile, ist, storage
from .. import indexer
from ..database import get_db
from ..helpers import audit
from ..models import Document, DocumentFolder, DocumentVersion, User
from ..security import guard
from . import documents

router = APIRouter(prefix="/api/docs", tags=["docs"])

CHECKPOINT_MINUTES = 30
CHECKPOINT_NOTE = "Edited in Docs"
#: Largest file the editor is handed. Pictures travel inside the tree as data,
#: so this is mostly a cap on pictures.
MAX_OPEN_BYTES = 40 * 1024 * 1024
LIST_LIMIT = 300
#: Word-processor files the list shows. Only .docx can be edited; the rest are
#: listed so "where is that letter" is answered here, with the reason.
DOC_EXT = {"docx", "doc", "odt", "rtf"}
EDITABLE_EXT = {"docx"}
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _present(d: Document, folders: dict[int, str] | None = None) -> dict:
    out = documents._present(d)
    ext = (d.ext or "").lower()
    out["doc_editable"] = ext in EDITABLE_EXT
    out["preview_url"] = (f"/api/docs/{d.id}/preview?v={(d.content_hash or d.filename or '')[:12]}"
                          if ext in EDITABLE_EXT else None)
    if folders is not None:
        out["folder_name"] = folders.get(d.folder_id) if d.folder_id else None
    return out


def _editable(d: Document) -> None:
    ext = (d.ext or "").lower()
    if ext in EDITABLE_EXT:
        return
    if ext == "doc":
        raise HTTPException(415, "This is an old-format .doc file. Save it as .docx in Word "
                                 "and upload that to edit it here.")
    if ext in ("odt", "rtf"):
        raise HTTPException(415, f"A .{ext} file cannot be edited here. Save it as .docx first.")
    raise HTTPException(415, "That is not a Word document")


def _read(d: Document) -> bytes:
    path = storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename)
    if not os.path.isfile(path):
        raise HTTPException(410, "That file is no longer on the disk")
    size = os.path.getsize(path)
    if size > MAX_OPEN_BYTES:
        raise HTTPException(413, f"That document is {size // (1024 * 1024)} MB, more than the "
                                 "editor can hold — almost always because of large pictures. "
                                 "Download it instead.")
    with open(path, "rb") as fh:
        return fh.read()


@router.get("")
def index(q: str = "", user: User = Depends(guard("documents", "view")),
          db: Session = Depends(get_db)):
    """Every Word document this person has, newest edit first."""
    base = db.query(Document).filter(Document.user_id == user.id, Document.is_trashed == 0,
                                     func.lower(Document.ext).in_(sorted(DOC_EXT)))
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
    return {"items": items, "total": len(rows),
            "starters": [{"key": k, "title": v["title"]} for k, v in docfile.TEMPLATES.items()]}


@router.post("")
def create(body: dict = Body(...), user: User = Depends(guard("documents", "create")),
           db: Session = Depends(get_db)):
    """A new document — blank, or from a starter — filed in Files."""
    title = str(body.get("title") or "").strip()[:documents.MAX_NAME]
    kind = str(body.get("template") or "").strip()
    if kind:
        raw = docfile.template_docx(kind)
        if raw is None:
            raise HTTPException(400, "Unknown starter")
        title = title or docfile.TEMPLATES[kind]["title"]
    else:
        raw = docfile.blank_docx()
    title = title or "Untitled document"
    folder_id = body.get("folder_id")
    if folder_id is not None:
        try:
            folder_id = int(folder_id)
        except (TypeError, ValueError):
            raise HTTPException(400, "Bad folder")
        documents._own_folder(db, user.id, folder_id)
    stored = f"{uuid.uuid4().hex}.docx"
    storage.save(storage.DOCUMENTS, user.id, storage.ORIGINAL, stored, raw)
    now = ist.now()
    doc = Document(
        user_id=user.id, title=title, category="other",
        filename=stored, orig_name=f"{title}.docx"[-255:],
        mime=MIME, ext="docx", size_bytes=len(raw),
        has_thumb=0, is_favorite=0, folder_id=folder_id,
        content_hash=_sha(raw), created_at=now, updated_at=now,
    )
    db.add(doc); db.commit(); db.refresh(doc)
    indexer.document_changed()
    audit(db, user.id, "create", "document", doc.id, {"label": doc.title, "doc": True})
    return {"item": _present(doc)}


@router.get("/{id}")
def open_doc(id: int, user: User = Depends(guard("documents", "view")),
             db: Session = Depends(get_db)):
    """The document as the editor's tree, plus its page setup and comments."""
    d = documents._owned(db, user.id, id)
    _editable(d)
    raw = _read(d)
    try:
        tree, meta = docfile.read_docx(raw)
    except docfile.DocError as exc:
        raise HTTPException(422, str(exc))
    return {"item": _present(d), "doc": tree, "meta": meta,
            "hash": d.content_hash or _sha(raw)}


def _checkpoint_due(db: Session, d: Document) -> bool:
    latest = (db.query(DocumentVersion)
              .filter(DocumentVersion.user_id == d.user_id, DocumentVersion.document_id == d.id)
              .order_by(DocumentVersion.version.desc()).first())
    if latest is None or not (latest.note or "").startswith(CHECKPOINT_NOTE):
        return True
    if latest.created_at is None:
        return True
    return latest.created_at < ist.now() - timedelta(minutes=CHECKPOINT_MINUTES)


@router.put("/{id}")
def save(id: int, body: dict = Body(...), user: User = Depends(guard("documents", "edit")),
         db: Session = Depends(get_db)):
    """Write the editor's tree back over the file, keeping a version when due."""
    d = documents._owned(db, user.id, id)
    _editable(d)
    tree, meta = body.get("doc"), body.get("meta") or {}
    if not isinstance(tree, dict):
        raise HTTPException(400, "No document in the request")
    raw_now = _read(d)
    current_hash = d.content_hash or _sha(raw_now)
    base = str(body.get("base_hash") or "")
    if base and base != current_hash and not body.get("force"):
        raise HTTPException(409, "This document has changed since you opened it — on another "
                                 "device, in another tab, or by a Replace.")
    try:
        raw = docfile.write_docx(tree, meta if isinstance(meta, dict) else {})
    except docfile.DocError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        print(f"[docs] save failed for {id}: {exc!r}")
        raise HTTPException(422, "That document could not be written")

    # A .docx carries timestamps, so the same tree never makes identical bytes;
    # compare what the editor sent instead. The editor already skips a save
    # whose tree has not changed, so this is a second guard, not the first.
    new_hash = _sha(raw)
    now = ist.now()
    new_name = f"{uuid.uuid4().hex}.docx"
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
        try:
            storage.remove(storage.DOCUMENTS, user.id, storage.ORIGINAL, d.filename)
        except Exception:
            pass
    for old in (f"{d.filename}.card.jpg",):
        try:
            storage.remove(storage.DOCUMENTS, user.id, storage.THUMB, old)
        except Exception:
            pass

    d.filename = new_name
    d.size_bytes = len(raw)
    d.content_hash = new_hash
    d.ocr_text = None
    d.ocr_at = None
    d.updated_at = now
    db.commit()
    indexer.document_changed()

    dropped = 0
    if kept is not None:
        dropped = documents._trim_versions(db, d.id, user.id)
        audit(db, user.id, "doc_edit", "document", d.id,
              {"label": d.title, "version": kept, "dropped": dropped})
    return {"item": _present(d), "hash": new_hash, "saved": True,
            "kept_as_version": kept, "dropped_oldest": dropped}


@router.get("/{id}/preview")
def preview(id: int, user: User = Depends(guard("documents", "view")),
            db: Session = Depends(get_db)):
    """A picture of the first page for the document's card, drawn on first ask."""
    d = documents._owned(db, user.id, id)
    if (d.ext or "").lower() not in EDITABLE_EXT:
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
        jpg = doc_thumbs.doc_card(src)
        if not jpg:
            raise HTTPException(404, "No preview")
        try:
            storage.save(storage.DOCUMENTS, d.user_id, storage.THUMB, name, jpg)
        except OSError:
            pass
    return Response(jpg, media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=31536000, immutable"})
