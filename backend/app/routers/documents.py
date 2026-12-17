"""Secure document locker — ID cards, policies, certificates, etc.

Files are stored in a PRIVATE directory that is NOT mounted at /uploads, and are
served only through authenticated, ownership-checked streaming endpoints. Accepts
images and PDFs, with size/type validation and image thumbnails."""
import hashlib
import io
import os
import shutil
import uuid
import zipfile
import tempfile
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Request, UploadFile
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask
from PIL import Image, ImageFilter, ImageOps
from sqlalchemy import func
from sqlalchemy.orm import Session, defer

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

from .. import doc_thumbs, doctype, ist, ocr
from .. import sheetfile
from .. import storage
from ..config import settings
from .. import docsearch, officedoc
from .. import indexer
from ..database import get_db, release
from ..helpers import audit
from ..models import Document, DocumentFolder, DocumentVersion, User
from ..security import guard
from ..signing import sign, verify

router = APIRouter(prefix="/api/documents", tags=["documents"])

# Files live under private/documents/<user_id>/{original,thumb}/ — see app/storage.py.
# Never under a static mount; every read goes through the endpoints below.


def doc_path(d: Document, variant: str) -> str:
    """Absolute path of one variant, derived from the owning row."""
    name = d.filename if variant == storage.ORIGINAL else f"{d.filename}.jpg"
    return storage.media_path(storage.DOCUMENTS, d.user_id, variant, name)


THUMB_MAX = 480
# Per document, from settings so it can be raised without a new build. It was
# 25 MB hard-coded, which a scanned passport or a year of statements goes past
# without trying -- and the refusal said only "max 25 MB", with nothing to
# change. See config.document_max_mb.
# 0 disables the cap entirely, which is the default. See config.document_max_mb.
MAX_BYTES = settings.document_max_mb * 1024 * 1024


def _too_big(what: str = "File") -> str:
    """The refusal, quoting the real limit rather than one frozen at build time."""
    return f"{what} too large (max {settings.document_max_mb} MB)"
CATEGORIES = ["id", "financial", "medical", "property", "vehicle", "education", "insurance", "other"]
IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "bmp"}

#: File types, grouped the way somebody looking for a file thinks of them.
#:
#: Not by extension: "was it .xls or .xlsx, and did I save that one as .csv?"
#: is the question the filter exists to avoid having to answer. `other` is
#: deliberately not listed — it is everything the named groups did not claim,
#: which keeps a new extension appearing in the library from falling out of the
#: filter entirely.
TYPE_GROUPS = {
    "pdf": {"pdf"},
    "image": IMAGE_EXT,
    "doc": {"doc", "docx", "odt", "rtf", "txt", "md", "pages"},
    "sheet": {"xls", "xlsx", "ods", "csv", "numbers"},
    "slides": {"ppt", "pptx", "odp", "key"},
    "archive": {"zip", "rar", "7z", "tar", "gz"},
}

# Any file may be stored — a spreadsheet, a Word document, a zip of scans. What
# varies is how it is SERVED, and that is the whole security question here.
#
# INLINE_MIME lists the only types the browser is allowed to render in place. The
# stored MIME comes from this table and never from the client's Content-Type,
# because a file that renders as HTML or SVG would run script on our own origin
# and read everything the signed-in user can. Everything outside this table is
# sent as a download with a neutral type, which is inert whatever it contains.
INLINE_MIME = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
    "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp",
    "heic": "image/heic", "heif": "image/heif", "pdf": "application/pdf",
}
SAFE_MIME = INLINE_MIME          # kept for older callers

# Named only so the file downloads with a sensible type; none of these are ever
# rendered in place.
DOWNLOAD_MIME = {
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "csv": "text/csv", "txt": "text/plain", "rtf": "application/rtf",
    "zip": "application/zip", "rar": "application/vnd.rar", "7z": "application/x-7z-compressed",
    "odt": "application/vnd.oasis.opendocument.text",
    "ods": "application/vnd.oasis.opendocument.spreadsheet",
    "json": "application/json", "xml": "application/xml",
    "mp3": "audio/mpeg", "mp4": "video/mp4", "mov": "video/quicktime",
}

# Extensions refused outright: programs, scripts and shortcuts, anything
# Windows, macOS or Linux will RUN when it is double-clicked after download.
# Storing them offers nothing to a documents feature, and a shared link would
# turn the account into a way of delivering malware. (Briefly emptied on 15 Dec
# 2026 and restored the same day at the owner's request.) Everything else is
# allowed, of any size.
BLOCKED_EXT = {"exe", "com", "bat", "cmd", "msi", "msp", "msc", "scr", "pif", "cpl",
               "jar", "app", "dmg", "pkg", "sh", "bash", "zsh", "ps1", "psm1",
               "vbs", "vbe", "js", "jse", "wsf", "wsh", "wsc", "hta", "reg", "dll",
               "so", "dylib", "lnk", "scf", "url", "inf", "gadget", "application"}


def _blocked_name(name: str) -> bool:
    # Trailing dots and spaces stripped first: Windows drops them when saving,
    # so "tool.exe." and "tool.exe " are .exe files the moment they land.
    return os.path.splitext((name or "").rstrip(" .\t"))[1].lstrip(".").lower() in BLOCKED_EXT

MAX_NAME = 200


def _read_capped_sync(file: UploadFile, limit: int) -> bytes:
    """Read an upload into memory, aborting once it exceeds `limit`.

    Sync on purpose: the routes calling it are plain `def` (threadpooled).
    limit <= 0 is "no limit". The owner asked for no ceiling on their own
    files, and an invented one is not something they can argue with."""
    chunks, total = [], 0
    while True:
        chunk = file.file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if limit > 0 and total > limit:
            raise HTTPException(413, _too_big())
        chunks.append(chunk)
    return b"".join(chunks)


def _spool(file: UploadFile, limit: int) -> tuple[str, int]:
    """Copy an upload to a temporary file in 8 MB pieces; (path, size).

    The upload used to be joined into one bytes object, and document_max_mb
    defaults to 0 (no limit), so a 4 GB file meant 4 GB of RAM — the "RAM ran
    out" class of outage. On disk the cost is the file's size on disk, which
    it is going to occupy anyway. The caller owns the temp file."""
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".upload")
    total = 0
    try:
        with tmp:
            while True:
                chunk = file.file.read(8 * 1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if limit > 0 and total > limit:
                    raise HTTPException(413, _too_big())
                tmp.write(chunk)
    except BaseException:
        _unlink_quiet(tmp.name)
        raise
    return tmp.name, total


def _unlink_quiet(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def _fmt(d) -> str | None:
    return d.strftime("%d-%m-%Y") if d else None


def _parse_date(s):
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except (ValueError, TypeError):
            continue
    return None


def _present(d: Document) -> dict:
    days = (d.expiry_date - ist.today()).days if d.expiry_date else None
    status = None
    if days is not None:
        status = "expired" if days < 0 else "soon" if days <= 30 else "ok"
    return {
        "id": d.id,
        "title": d.title,
        "category": d.category,
        "doc_number": d.doc_number,
        "issue_date": d.issue_date.isoformat() if d.issue_date else None,
        "issue_fmt": _fmt(d.issue_date),
        "expiry_date": d.expiry_date.isoformat() if d.expiry_date else None,
        "expiry_fmt": _fmt(d.expiry_date),
        "days_until_expiry": days,
        "expiry_status": status,
        "notes": d.notes,
        "ext": d.ext,
        "mime": d.mime,
        "is_pdf": d.ext == "pdf",
        # Only an image can be shown in an <img>. Everything else — spreadsheets,
        # Word files, archives — gets the download card instead of a broken picture.
        "is_image": d.ext in IMAGE_EXT,
        # Can this be shown as text rather than offered as a download? The UI
        # cannot work it out from the extension alone without repeating the
        # list, and two lists drift.
        "is_text": (d.ext or "").lower() in TEXT_EXT
                   or (d.ext or "").lower() in CSV_EXT
                   or (d.ext or "").lower() in OFFICE_EXT,
        # Playable where it stands. The viewer reaches for <video> or <audio>
        # and streams /file; nothing is pre-read.
        "is_video": (d.ext or "").lower() in VIDEO_EXT,
        "is_audio": (d.ext or "").lower() in AUDIO_EXT,
        # A spreadsheet of any kind, and whether the editor can open it (.xlsx
        # and .csv yes; the old binary .xls and .ods no — see sheetfile). The
        # server decides, so neither the web app nor the phone keeps the list.
        "is_sheet": (d.ext or "").lower() in sheetfile.SHEET_EXT,
        "sheet_editable": (d.ext or "").lower() in sheetfile.EDITABLE_EXT,
        "size_bytes": d.size_bytes,
        "pages": int(d.pages or 1),
        "file_url": f"/api/documents/{d.id}/file",
        "thumb_url": f"/api/documents/{d.id}/thumb" if d.has_thumb else None,
        "is_favourite": int(d.is_favorite or 0),
        # What the classifier read this as, and who decided. The UI needs both:
        # a suggestion is offered for correction, a correction is not.
        "kind": d.kind,
        "kind_source": d.kind_source,
        "folder_id": d.folder_id,
        "is_trashed": int(d.is_trashed or 0),
        "trashed_fmt": _fmt(d.trashed_at) if d.trashed_at else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        # "Edited 2 h ago" in Sheets needs the last change, not the upload.
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


@router.get("")
def index(category: str = "", q: str = "", fav: int = 0, folder: str = "",
          sort: str = "", ftype: str = "", since: str = "", until: str = "",
          user: User = Depends(guard("documents", "view")), db: Session = Depends(get_db)):
    # Trashed documents are hidden everywhere except the recycle bin below.
    base = db.query(Document).filter(Document.user_id == user.id, Document.is_trashed == 0)
    query = base

    # Folder scoping. `folder=` (absent) means "everything, wherever it is",
    # which is what search and the category chips want. `folder=0` means the
    # top level specifically. A number means inside that folder.
    #
    # The distinction matters: browsing a tree must NOT show you the whole
    # library flattened, and searching must NOT be limited to the folder you
    # happen to be standing in. They are different questions and the old single
    # endpoint could only ask one of them.
    in_folder = None
    if folder != "":
        try:
            in_folder = int(folder)
        except ValueError:
            in_folder = 0
        query = query.filter(Document.folder_id.is_(None) if in_folder == 0
                             else Document.folder_id == in_folder)

    if category and category in CATEGORIES:
        query = query.filter(Document.category == category)
    if fav:
        query = query.filter(Document.is_favorite == 1)
    # A search is ranked by docsearch, below, after the other filters: words in
    # any order, typos, file name, folder, type words, "phrases", -exclusions
    # and the words inside the file. It used to be LIKE '%q%', which needed the
    # exact wording and ranked nothing.
    q = (q or "").strip()
    # Type and date, which are the two questions a category cannot answer:
    # "the spreadsheet, not the scan of it" and "the one from last March".
    grp = (ftype or "").strip().lower()
    if grp:
        exts = TYPE_GROUPS.get(grp)
        if exts:
            query = query.filter(Document.ext.in_(sorted(exts)))
        elif grp == "other":
            known = sorted({e for g in TYPE_GROUPS.values() for e in g})
            # NOT IN misses NULL in SQL, and a document with no extension is
            # exactly the kind of thing "other" is meant to catch.
            query = query.filter(Document.ext.is_(None) | ~Document.ext.in_(known))

    for raw, op in ((since, "ge"), (until, "le")):
        text = (raw or "").strip()[:10]
        if not text:
            continue
        try:
            when = date.fromisoformat(text)
        except ValueError:
            continue        # a half-typed date filters nothing, rather than 400
        col = func.date(Document.created_at)
        query = query.filter(col >= when if op == "ge" else col <= when)

    # Sort like a file manager. Favourites still float on the default, because
    # that is what the star is for; choosing an explicit order turns that off,
    # since someone who asked for "by name" means by name.
    key = (sort or "").strip().lower()
    if key == "name":
        order = [Document.title.asc(), Document.id.asc()]
    elif key == "oldest":
        order = [Document.created_at.asc(), Document.id.asc()]
    elif key == "largest":
        order = [Document.size_bytes.desc(), Document.id.desc()]
    elif key == "smallest":
        order = [Document.size_bytes.asc(), Document.id.asc()]
    else:
        order = [Document.is_favorite.desc(), Document.created_at.desc(),
                 Document.id.desc()]
    found: dict[int, dict] = {}
    relaxed = False
    if q:
        hits, relaxed = docsearch.rank(db, user.id, q, query)
        found = {h["doc"].id: h for h in hits}
        rows = [h["doc"] for h in hits]
        if key in ("name", "oldest", "largest", "smallest"):
            # An explicit order still means that order, among the matches.
            pos = {d.id: i for i, d in enumerate(
                query.options(defer(Document.ocr_text)).order_by(*order).all())}
            rows.sort(key=lambda d: pos.get(d.id, 0))
    else:
        # ocr_text is never sent; deferring it keeps a whole page of scanned
        # text out of every list response's memory.
        rows = query.options(defer(Document.ocr_text)).order_by(*order).all()

    # The folders sitting alongside these files, when browsing a tree.
    folders = []
    if in_folder is not None:
        fq = (db.query(DocumentFolder)
              .filter(DocumentFolder.user_id == user.id,
                      DocumentFolder.is_trashed == 0)
              .filter(DocumentFolder.parent_id.is_(None) if in_folder == 0
                      else DocumentFolder.parent_id == in_folder)
              .order_by(DocumentFolder.name.asc()))
        frows = fq.all()
        fcounts = _folder_counts(db, user.id, [f.id for f in frows])
        folders = [_folder(db, f, fcounts) for f in frows]
    elif fav and not q and not category and not grp:
        # The Starred view shows starred folders as well as starred files,
        # from anywhere in the tree - the same question asked of both.
        frows = (db.query(DocumentFolder)
                 .filter(DocumentFolder.user_id == user.id,
                         DocumentFolder.is_trashed == 0,
                         DocumentFolder.is_favorite == 1)
                 .order_by(DocumentFolder.name.asc()).all())
        fcounts = _folder_counts(db, user.id, [f.id for f in frows])
        folders = [_folder(db, f, fcounts) for f in frows]
    elif q and not fav and not category and not grp and not since and not until:
        # Searching finds folders too, as Drive does.
        frows = docsearch.rank_folders(db, user.id, q)
        fcounts = _folder_counts(db, user.id, [f.id for f in frows])
        folders = [_folder(db, f, fcounts) for f in frows]
    # per-category counts (ignores current filter, for the chip badges)
    counts = dict(db.query(Document.category, func.count(Document.id))
                  .filter(Document.user_id == user.id, Document.is_trashed == 0)
                  .group_by(Document.category).all())
    items = []
    for d in rows:
        item = _present(d)
        hit = found.get(d.id)
        if hit:
            item["why"] = hit["why"]
            item["snippet"] = hit["snippet"]
        items.append(item)
    out = {
        "items": items,
        "folders": folders,
        "path": _breadcrumb(db, user.id, in_folder) if in_folder else [],
        "total": base.count(),
        "counts": {c: int(counts.get(c, 0)) for c in CATEGORIES},
        "trashed": db.query(Document).filter(Document.user_id == user.id,
                                             Document.is_trashed == 1).count(),
    }
    if relaxed:
        out["relaxed"] = True     # nothing had every word; these have most
    return out


# -------------------------------------------------------------------- folders

def _folder_counts(db: Session, uid: int, fids: list) -> tuple[dict, dict]:
    """Document and sub-folder counts for many folders in two grouped queries,
    instead of two COUNTs per folder tile (an N+1 on every folder view)."""
    if not fids:
        return {}, {}
    docs = dict(db.query(Document.folder_id, func.count(Document.id))
                .filter(Document.user_id == uid, Document.folder_id.in_(fids),
                        Document.is_trashed == 0)
                .group_by(Document.folder_id).all())
    subs = dict(db.query(DocumentFolder.parent_id, func.count(DocumentFolder.id))
                .filter(DocumentFolder.user_id == uid,
                        DocumentFolder.parent_id.in_(fids),
                        DocumentFolder.is_trashed == 0)
                .group_by(DocumentFolder.parent_id).all())
    return docs, subs


def _folder(db: Session, f: DocumentFolder, counts: tuple | None = None) -> dict:
    """One folder, with the counts a file manager shows on the tile.

    `counts` is _folder_counts()'s result when listing many folders at once."""
    if counts is None:
        counts = _folder_counts(db, f.user_id, [f.id])
    docs = counts[0].get(f.id, 0)
    subs = counts[1].get(f.id, 0)
    return {"id": f.id, "name": f.name, "parent_id": f.parent_id,
            "documents": int(docs), "folders": int(subs),
            "is_favourite": int(f.is_favorite or 0),
            "updated_at": f.updated_at.isoformat() if f.updated_at else None}


def _breadcrumb(db: Session, uid: int, fid: int | None) -> list:
    """Top-level-downwards path to `fid`.

    Walks parents rather than reading a stored path, and stops after 64 hops.
    The move endpoint refuses to build a cycle, but a cycle that somehow
    existed would otherwise hang this loop forever and take the request thread
    with it — a bound costs nothing and turns a hang into a short path.
    """
    out = []
    seen = set()
    cur = fid
    for _ in range(64):
        if not cur or cur in seen:
            break
        seen.add(cur)
        f = (db.query(DocumentFolder)
             .filter(DocumentFolder.id == cur, DocumentFolder.user_id == uid).first())
        if not f:
            break
        out.append({"id": f.id, "name": f.name})
        cur = f.parent_id
    return list(reversed(out))


def _descendants(db: Session, uid: int, fid: int) -> set:
    """Every folder at or below `fid`. Used to refuse a move into itself."""
    out = {fid}
    edge = [fid]
    while edge:
        rows = (db.query(DocumentFolder.id)
                .filter(DocumentFolder.user_id == uid,
                        DocumentFolder.parent_id.in_(edge)).all())
        edge = [r[0] for r in rows if r[0] not in out]
        out.update(edge)
    return out


def _own_folder(db: Session, uid: int, fid: int) -> DocumentFolder:
    f = (db.query(DocumentFolder)
         .filter(DocumentFolder.id == fid, DocumentFolder.user_id == uid).first())
    if not f:
        raise HTTPException(404, "Folder not found")
    return f


@router.get("/folders")
def folder_tree(user: User = Depends(guard("documents", "view")),
                db: Session = Depends(get_db)):
    """The whole tree in one call, for a move dialog's folder picker.

    Small by nature — folders are made by hand, so there are tens of them, not
    the thousands the documents themselves run to.
    """
    rows = (db.query(DocumentFolder)
            .filter(DocumentFolder.user_id == user.id, DocumentFolder.is_trashed == 0)
            .order_by(DocumentFolder.name.asc()).all())
    return {"items": [_folder(db, f) for f in rows]}


@router.post("/folders")
def create_folder(body: dict = Body(...),
                  user: User = Depends(guard("documents", "create")),
                  db: Session = Depends(get_db)):
    name = (body.get("name") or "").strip()[:160]
    if not name:
        raise HTTPException(400, "Folder needs a name")
    parent = body.get("parent_id")
    parent_id = int(parent) if parent else None
    if parent_id:
        _own_folder(db, user.id, parent_id)     # 404s rather than silently re-homing
    clash = (db.query(DocumentFolder)
             .filter(DocumentFolder.user_id == user.id,
                     DocumentFolder.parent_id.is_(None) if parent_id is None
                     else DocumentFolder.parent_id == parent_id,
                     DocumentFolder.name == name,
                     DocumentFolder.is_trashed == 0).first())
    if clash:
        raise HTTPException(409, f"There is already a folder called {name} here")
    now = ist.now()
    f = DocumentFolder(user_id=user.id, parent_id=parent_id, name=name,
                       is_trashed=0, created_at=now, updated_at=now)
    db.add(f); db.commit(); db.refresh(f)
    audit(db, user.id, "create", "folder", f.id, {"label": name})
    return {"item": _folder(db, f)}


@router.put("/folders/{fid}")
def update_folder(fid: int, body: dict = Body(...),
                  user: User = Depends(guard("documents", "edit")),
                  db: Session = Depends(get_db)):
    """Rename and/or move a folder."""
    f = _own_folder(db, user.id, fid)
    if "name" in body:
        name = (body.get("name") or "").strip()[:160]
        if not name:
            raise HTTPException(400, "Folder needs a name")
        f.name = name
    if "parent_id" in body:
        raw = body.get("parent_id")
        new_parent = int(raw) if raw else None
        # The move that destroys a tree: putting a folder inside itself, or
        # inside one of its own children. Both detach the whole subtree from
        # the top level — it still exists, it is simply unreachable, and the
        # breadcrumb walk loops. Refused rather than repaired afterwards.
        if new_parent is not None:
            if new_parent in _descendants(db, user.id, fid):
                raise HTTPException(400, "A folder cannot be moved inside itself")
            _own_folder(db, user.id, new_parent)
        f.parent_id = new_parent
    f.updated_at = ist.now()
    db.commit()
    audit(db, user.id, "update", "folder", f.id, {"label": f.name})
    return {"item": _folder(db, f)}


@router.post("/folders/{fid}/favourite")
def favourite_folder(fid: int, user: User = Depends(guard("documents", "edit")),
                     db: Session = Depends(get_db)):
    """Star or unstar a folder, with the same rights as starring a file."""
    f = _own_folder(db, user.id, fid)
    f.is_favorite = 0 if f.is_favorite else 1
    db.commit()
    return {"id": fid, "is_favourite": int(f.is_favorite)}


@router.delete("/folders/{fid}")
def trash_folder(fid: int, user: User = Depends(guard("documents", "delete")),
                 db: Session = Depends(get_db)):
    """Bin a folder and everything under it.

    The whole subtree goes, because a folder whose contents stayed visible at
    the top level would look like the delete silently failed — and a folder
    that vanished while its documents became unreachable would be worse.
    Soft only: restoring is a separate act and nothing is removed from disk.
    """
    f = _own_folder(db, user.id, fid)
    ids = _descendants(db, user.id, fid)
    now = ist.now()
    (db.query(DocumentFolder)
     .filter(DocumentFolder.user_id == user.id, DocumentFolder.id.in_(ids))
     .update({DocumentFolder.is_trashed: 1, DocumentFolder.trashed_at: now},
             synchronize_session=False))
    n = (db.query(Document)
         .filter(Document.user_id == user.id, Document.folder_id.in_(ids),
                 Document.is_trashed == 0)
         .update({Document.is_trashed: 1, Document.trashed_at: now},
                 synchronize_session=False))
    db.commit()
    audit(db, user.id, "trash", "folder", fid,
          {"label": f.name, "documents": int(n), "folders": len(ids)})
    return {"deleted": fid, "documents": int(n), "folders": len(ids)}


@router.post("/move")
def move_documents(body: dict = Body(...),
                   user: User = Depends(guard("documents", "edit")),
                   db: Session = Depends(get_db)):
    """Move documents into a folder (or to the top level with folder_id null)."""
    raw = body.get("ids") or []
    ids = [int(x) for x in raw if str(x).lstrip("-").isdigit()][:2000]
    if not ids:
        return {"moved": 0}
    target = body.get("folder_id")
    folder_id = int(target) if target else None
    if folder_id:
        _own_folder(db, user.id, folder_id)
    n = (db.query(Document)
         .filter(Document.user_id == user.id, Document.id.in_(ids))
         .update({Document.folder_id: folder_id, Document.updated_at: ist.now()},
                 synchronize_session=False))
    db.commit()
    audit(db, user.id, "move", "document", None,
          {"count": int(n), "folder_id": folder_id})
    return {"moved": int(n), "folder_id": folder_id}


# ---------------------------------------------------------------- recycle bin

@router.get("/trash")
def trash_list(user: User = Depends(guard("documents", "view")), db: Session = Depends(get_db)):
    rows = (db.query(Document)
            .filter(Document.user_id == user.id, Document.is_trashed == 1)
            .order_by(Document.trashed_at.desc(), Document.id.desc()).all())
    return {"items": [_present(d) for d in rows], "total": len(rows)}


#: Extensions this can show as text. Deliberately a list, not "anything that
#: decodes": a .bin that happens to be valid UTF-8 is not a document anybody
#: wants rendered as a wall of characters.
TEXT_EXT = {"txt", "md", "log", "json", "xml", "yml", "yaml", "ini", "conf"}
CSV_EXT = {"csv", "tsv"}

#: Office files, read as CONTENT rather than rendered — see officedoc.py for
#: why there is no LibreOffice here.
OFFICE_EXT = {"docx", "xlsx", "pptx"}

#: Playable in the browser's own <video>/<audio>. Not previewed through this
#: endpoint at all: the file is streamed straight from /file, because sending
#: a 300MB recording through a JSON preview to play it would be absurd. The
#: flag only tells the UI which element to reach for.
VIDEO_EXT = {"mp4", "webm", "mov", "m4v", "ogv"}
AUDIO_EXT = {"mp3", "m4a", "aac", "wav", "ogg", "oga", "flac", "opus"}

#: How much of a file is read for a preview.
#:
#: A preview is for recognising a file, not for reading it — and a household
#: machine serving a 40 MB log into a phone browser has spent everything it
#: has to render something nobody will scroll to the end of. Whatever is cut
#: is REPORTED, because a preview that silently stops looks like a truncated
#: file, and somebody would go looking for the missing half.
PREVIEW_BYTES = 256 * 1024
PREVIEW_ROWS = 200
PREVIEW_COLS = 30


@router.get("/{id}/preview")
def preview(id: int, user: User = Depends(guard("documents", "view")),
            db: Session = Depends(get_db)):
    """The first part of a text or CSV file, as text or as rows.

    Done here rather than in the browser so the whole file never crosses the
    wire for a glance at the top of it, and so a CSV arrives already split —
    the browser would otherwise need its own parser for quoting rules that
    Python already has.
    """
    d = _owned(db, user.id, id)
    ext = (d.ext or "").lower()
    if ext not in TEXT_EXT and ext not in CSV_EXT and ext not in OFFICE_EXT:
        raise HTTPException(415, "That kind of file has no text preview")

    path = storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, d.filename)
    if not os.path.isfile(path):
        raise HTTPException(410, "That file is no longer on the disk")

    size = os.path.getsize(path)

    if ext in OFFICE_EXT:
        # Read from the file on disk rather than from bytes: the reader opens
        # the zip and pulls out the two or three parts it needs, so a 40MB
        # deck never has 40MB pulled into memory to show its first slide.
        try:
            out = officedoc.read(path, ext)
        except officedoc.OfficeError as exc:
            raise HTTPException(422, str(exc))
        except Exception as exc:
            print(f"[preview] office read failed for {id}: {exc}")
            raise HTTPException(422, "That file could not be read")
        out["size_bytes"] = size
        return out

    with open(path, "rb") as fh:
        raw = fh.read(PREVIEW_BYTES)
    clipped = size > len(raw)

    # errors="replace" rather than a guessed encoding. A spreadsheet exported
    # from a Windows machine is often cp1252, and a preview that 500s on one
    # smart quote is worse than one that shows a replacement character.
    text = raw.decode("utf-8", "replace")
    if clipped:
        # Drop the last line: reading a fixed number of BYTES almost always
        # lands mid-line, and half a row shown as if it were a row is a lie
        # about the data.
        cut = text.rfind("\n")
        if cut > 0:
            text = text[:cut]

    if ext in CSV_EXT:
        import csv as _csv
        delim = "\t" if ext == "tsv" else ","
        rows = []
        try:
            for i, row in enumerate(_csv.reader(io.StringIO(text), delimiter=delim)):
                if i >= PREVIEW_ROWS:
                    break
                rows.append([c[:200] for c in row[:PREVIEW_COLS]])
        except Exception as exc:
            # A malformed CSV is still worth showing as text — that is usually
            # how somebody works out WHY it is malformed.
            print(f"[preview] csv parse failed for {id}: {exc}")
            return {"kind": "text", "text": text, "truncated": clipped,
                    "size_bytes": size}
        return {"kind": "csv", "rows": rows,
                "truncated": clipped or len(rows) >= PREVIEW_ROWS,
                "size_bytes": size}

    return {"kind": "text", "text": text, "truncated": clipped, "size_bytes": size}


#: Formats that do not shrink when zipped (see export_zip).
_PRECOMPRESSED = {"pdf", "jpg", "jpeg", "png", "webp", "gif", "heic", "heif",
                  "mp4", "mov", "mp3", "zip", "rar", "7z", "gz",
                  "docx", "xlsx", "pptx", "odt", "ods", "odp"}


@router.post("/export")
def export_zip(body: dict = Body(...),
               user: User = Depends(guard("documents", "view")),
               db: Session = Depends(get_db)):
    """Bundle documents into one zip the owner can send themselves.

    THIS IS WHAT "SHARING" IS HERE, AND THE DIFFERENCE IS THE POINT.
    Drive shares by putting a file behind a URL and deciding who may fetch it.
    That model needs accounts, permissions and a public surface, and this
    product has none of the three: it runs on one household's own computer and
    its whole promise is that nothing leaves it. A link would be a door into
    somebody's paperwork that stays open as long as the link exists, which is
    exactly the thing they installed this instead of.

    So the file comes to the owner, and what happens next is their decision on
    their own terms — email it, put it on a stick, hand it over. No door.

    Streamed to a temporary file rather than built in memory: a folder of
    scans is hundreds of megabytes, and holding all of it while zipping is how
    an export of somebody's whole library takes the server down.
    """
    raw = body.get("ids") or []
    ids = [int(x) for x in raw if str(x).lstrip("-").isdigit()][:500]
    folder = body.get("folder_id")
    docs = []
    if ids:
        docs = (db.query(Document)
                .filter(Document.user_id == user.id, Document.id.in_(ids),
                        Document.is_trashed == 0).all())
    elif folder is not None:
        fid = int(folder) if folder else None
        q = db.query(Document).filter(Document.user_id == user.id,
                                      Document.is_trashed == 0)
        q = q.filter(Document.folder_id.is_(None) if fid is None
                     else Document.folder_id == fid)
        docs = q.limit(500).all()
    if not docs:
        raise HTTPException(404, "Nothing to export")

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    used: set[str] = set()
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for d in docs:
                path = storage.media_path(storage.DOCUMENTS, user.id,
                                          storage.ORIGINAL, d.filename)
                if not os.path.isfile(path):
                    continue        # reported by reconcile; not this job's problem
                # A readable name, not the opaque stored one — and made unique,
                # because two documents may legitimately share a title and a
                # zip that silently drops one is a zip that loses a file.
                base = "".join(c for c in (d.title or "document")
                               if c.isalnum() or c in " -_.").strip() or "document"
                name = f"{base}.{d.ext or 'bin'}"
                n = 2
                while name.lower() in used:
                    name = f"{base} ({n}).{d.ext or 'bin'}"
                    n += 1
                used.add(name.lower())
                # PDFs, photos, videos and Office files are already compressed;
                # deflating them again burns CPU for nothing.
                ctype = (zipfile.ZIP_STORED if (d.ext or "").lower() in _PRECOMPRESSED
                         else zipfile.ZIP_DEFLATED)
                z.write(path, arcname=name, compress_type=ctype)
    finally:
        tmp.close()

    if not used:
        os.unlink(tmp.name)
        raise HTTPException(409, "None of those files are on the disk")

    audit(db, user.id, "export", "document", None, {"count": len(used)})
    release(db)   # see database.release
    return FileResponse(
        tmp.name, media_type="application/zip",
        filename=f"documents-{ist.now().strftime('%Y-%m-%d')}.zip",
        background=BackgroundTask(lambda: os.path.exists(tmp.name)
                                  and os.unlink(tmp.name)))


def _clean_part(s: str, fallback: str) -> str:
    return "".join(c for c in (s or "") if c.isalnum() or c in " -_.").strip(" .") or fallback


#: No longer applied (15 Dec 2026): the owner asked for no limit, and the
#: zip is streamed, so a folder of any size costs only its query.
EXPORT_MAX_FILES = 0


def _export_docs(db: Session, uid: int, ids: list[int], folder) -> list[tuple[Document, str]]:
    """(document, folder path inside the zip) for an export, owner only, never
    the bin. A folder takes in its subfolders too, kept as folders in the zip:
    downloading a folder and finding its subfolders missing is a lost file."""
    q = db.query(Document).filter(Document.user_id == uid, Document.is_trashed == 0)
    if ids:
        return [(d, "") for d in q.filter(Document.id.in_(ids)).all()]
    if folder is None:
        return []
    # 0 / "" is My files itself, which means EVERYTHING: the loose files at
    # the top plus every folder under it, as folders in the zip. It used to be
    # the loose files only, so "download all my files" quietly left out every
    # file that had been put in a folder.
    fid = int(folder) if folder else None
    rows = (db.query(DocumentFolder.id, DocumentFolder.parent_id, DocumentFolder.name)
            .filter(DocumentFolder.user_id == uid, DocumentFolder.is_trashed == 0).all())
    kids: dict = {}
    for r in rows:
        kids.setdefault(r.parent_id or None, []).append(r)
    rel = {fid: ""}
    todo = [fid]
    while todo:
        cur = todo.pop()
        for r in kids.get(cur, []):
            if r.id in rel:
                continue            # a cycle in bad data must not loop forever
            rel[r.id] = f"{rel[cur]}{_clean_part(r.name, 'folder')}/"
            todo.append(r.id)
    inner = [k for k in rel if k is not None]
    if fid is None:
        q = q.filter(Document.folder_id.is_(None) | Document.folder_id.in_(inner)) if inner             else q.filter(Document.folder_id.is_(None))
    else:
        q = q.filter(Document.folder_id.in_(inner))
    docs = q.order_by(Document.id).all()
    return [(d, rel.get(d.folder_id, "")) for d in docs]


class _ZipSink(io.RawIOBase):
    """Where zipfile writes while streaming: bytes collect here and are handed
    to the response between writes. Not seekable, so zipfile writes each entry
    with a data descriptor instead of going back to patch its header."""

    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def writable(self):
        return True

    def write(self, b):
        self.buf += b
        self.pos += len(b)
        return len(b)

    def tell(self):
        return self.pos

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


def _zip_stream(files: list[tuple[str, str, int]]):
    """Yield a zip of (path, arcname, compress_type) as it is built.

    Zipping first and sending after meant a large folder sent nothing until
    the whole zip existed, and Cloudflare gives up on a response after about
    100 seconds of silence. Streamed, the first bytes leave at once and the
    browser shows the download growing."""
    sink = _ZipSink()
    with zipfile.ZipFile(sink, "w") as z:
        for path, arc, ctype in files:
            try:
                info = zipfile.ZipInfo.from_file(path, arc)
            except OSError:
                continue
            info.compress_type = ctype
            with open(path, "rb") as src, z.open(info, "w") as dst:
                while chunk := src.read(1024 * 1024):
                    dst.write(chunk)
                    if len(sink.buf) >= 1024 * 1024:
                        yield sink.take()
            yield sink.take()
    yield sink.take()


@router.post("/export/link")
def export_link(body: dict = Body(...),
                user: User = Depends(guard("documents", "view")),
                db: Session = Depends(get_db)):
    """A short-lived signed URL that streams the export zip (see _zip_stream).
    The same selection rules as /export; the selection itself is signed, so the
    link cannot be edited to take in other files."""
    raw = body.get("ids") or []
    ids = sorted({int(x) for x in raw if str(x).lstrip("-").isdigit()})[:500]
    folder = body.get("folder_id")
    if not ids and folder is None:
        raise HTTPException(404, "Nothing to export")
    if not _export_docs(db, user.id, ids, folder):
        raise HTTPException(404, "Nothing to export")
    sel = ",".join(map(str, ids)) if ids else ""
    fol = "" if ids else str(int(folder) if folder else 0)
    t = sign(user.id, f"doc-zip/{sel}/{fol}", ttl=DOWNLOAD_LINK_TTL)
    q = f"ids={sel}" if ids else f"folder={fol}"
    return {"url": f"/api/documents/export/dl?u={user.id}&{q}&t={t}"}


@router.get("/export/dl")
def export_download(u: int, t: str, ids: str = "", folder: str = "",
                    db: Session = Depends(get_db)):
    """The zip behind an /export/link URL, streamed while it is written."""
    if not verify(u, f"doc-zip/{ids}/{folder}", t):
        raise HTTPException(404, "Not found")
    id_list = [int(x) for x in ids.split(",") if x.isdigit()]
    fid = None if id_list else (int(folder) if folder.isdigit() else None)
    if not id_list and fid is None:
        raise HTTPException(404, "Not found")
    docs = _export_docs(db, u, id_list, fid)
    files, used = [], set()
    for d, where in docs:
        path = storage.media_path(storage.DOCUMENTS, u, storage.ORIGINAL, d.filename)
        if not os.path.isfile(path):
            continue
        # Readable, unique names, as /export makes them, inside their folder.
        base = where + _clean_part(d.title, "document")
        ext = d.ext or "bin"
        if base.lower().endswith("." + ext.lower()):
            base = base[:-(len(ext) + 1)]
        name = f"{base}.{ext}"
        n = 2
        while name.lower() in used:
            name = f"{base} ({n}).{ext}"
            n += 1
        used.add(name.lower())
        ctype = (zipfile.ZIP_STORED if (d.ext or "").lower() in _PRECOMPRESSED
                 else zipfile.ZIP_DEFLATED)
        files.append((path, name, ctype))
    if not files:
        raise HTTPException(404, "Not found")
    audit(db, u, "export", "document", None, {"count": len(files)})
    label = "documents"
    if fid:
        f = db.query(DocumentFolder).filter(DocumentFolder.id == fid,
                                            DocumentFolder.user_id == u).first()
        if f and f.name:
            label = _clean_part(f.name, label)
    release(db)   # see database.release
    fname = f"{label}-{ist.now().strftime('%Y-%m-%d')}.zip"
    from urllib.parse import quote
    return StreamingResponse(
        _zip_stream(files), media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
                 "Cache-Control": "no-store"})


@router.post("/bulk")
def bulk(body: dict = Body(...),
         user: User = Depends(guard("documents", "edit")),
         db: Session = Depends(get_db)):
    """One action over a selection, in a single round trip.

    Same reasoning as the gallery's /bulk: selecting a folder's worth of files
    is easily a hundred documents, and a hundred POSTs is a hundred commits
    plus a progress bar somebody watches crawl — and a tab closed halfway
    leaves the selection half-applied with nothing saying which half.

    Scoped by user_id inside the filter rather than checked afterwards, so a
    document belonging to somebody else simply does not match. It is not an
    error to report; it was never theirs.

    `trash` is here and permanent delete is not: a bulk soft-delete is
    recoverable from the bin, a bulk hard-delete is the one mistake that
    cannot be taken back.
    """
    action = str(body.get("action") or "").strip().lower()
    raw = body.get("ids") or []
    ids = [int(x) for x in raw if str(x).lstrip("-").isdigit()][:2000]
    if not ids:
        return {"changed": 0}

    now = ist.now()
    sel = db.query(Document).filter(Document.user_id == user.id,
                                    Document.id.in_(ids))
    if action == "star":
        vals = {Document.is_favorite: 1, Document.updated_at: now}
    elif action == "unstar":
        vals = {Document.is_favorite: 0, Document.updated_at: now}
    elif action == "trash":
        vals = {Document.is_trashed: 1, Document.trashed_at: now,
                Document.updated_at: now}
    elif action == "restore":
        # Clearing trashed_at matters: a restored document that kept its stamp
        # would be swept away later by a retention pass that never saw it come
        # back.
        vals = {Document.is_trashed: 0, Document.trashed_at: None,
                Document.updated_at: now}
    else:
        raise HTTPException(400, "Unknown action")

    n = sel.update(vals, synchronize_session=False)
    db.commit()
    audit(db, user.id, f"bulk_{action}", "document", None, {"count": int(n)})
    return {"changed": int(n), "action": action}


@router.post("/trash/empty")
def empty_trash(user: User = Depends(guard("documents", "delete")), db: Session = Depends(get_db)):
    """Permanently delete every trashed document and its files."""
    rows = (db.query(Document)
            .filter(Document.user_id == user.id, Document.is_trashed == 1).all())
    for d in rows:
        _delete_files(d, db)
        db.delete(d)
    db.commit()
    audit(db, user.id, "empty_trash", "document", None, {"deleted": len(rows)})
    return {"deleted": len(rows)}


def _checked_upload(filename: str | None, raw: bytes | None = None,
                    path: str | None = None) -> tuple[str, str]:
    """The extension and MIME type an uploaded document is stored under.

    Shared by create and replace. Replace used to skip all of it — any
    extension, no byte check, and the MIME taken from the client's
    Content-Type — so a file refused on the way in could be swapped in
    afterwards over a harmless one.

    Takes the bytes, or the path of a spooled upload (create streams to disk).
    """
    ext = (os.path.splitext((filename or "").rstrip(" .\t"))[1].lstrip(".") or "").lower()[:12]
    if ext == "jpe":
        ext = "jpg"
    if not ext:
        ext = "bin"
    if ext in BLOCKED_EXT:
        raise HTTPException(415, "Programs and scripts (.exe, .bat, .js and similar) can't be stored, for safety.")

    # Only the types that get rendered in place need their bytes checked, because
    # only those can be made to run something. A spreadsheet is sent as a download
    # and is inert no matter what is inside it, so demanding it prove its format
    # would reject perfectly good files for no gain.
    if ext == "pdf":
        if raw is not None:
            head = raw[:5]
        else:
            with open(path, "rb") as fh:
                head = fh.read(5)
        if not head.startswith(b"%PDF-"):
            raise HTTPException(415, "That file isn't a valid PDF")
    elif ext in IMAGE_EXT:
        try:
            with Image.open(io.BytesIO(raw) if raw is not None else path) as im:
                im.verify()
        except Exception:
            raise HTTPException(415, "That file isn't a valid image")

    # MIME comes from our allowlist only — never from the client's Content-Type.
    mime = INLINE_MIME.get(ext) or DOWNLOAD_MIME.get(ext) or "application/octet-stream"
    return ext, mime


@router.post("")
def create(file: UploadFile = File(...), title: str = Form(""), category: str = Form("other"),
           doc_number: str = Form(""), issue_date: str = Form(""), expiry_date: str = Form(""),
           notes: str = Form(""), folder_id: str = Form(""), enhance: str = Form(""),
           user: User = Depends(guard("documents", "create")), db: Session = Depends(get_db)):
    # A plain `def`, so FastAPI runs it on the threadpool. As `async def` the
    # image check, thumbnailing, disk writes and DB commit all ran ON the event
    # loop and froze every other request while a big file was filed.
    fid = _folder_field(db, user.id, folder_id)
    tmp, size = _spool(file, MAX_BYTES)
    return _file_upload(db, user, tmp, size, file.filename, fid, title=title,
                        category=category, doc_number=doc_number,
                        issue_date=issue_date, expiry_date=expiry_date,
                        notes=notes, enhance=enhance)


def _make_thumb(user_id: int, stored: str, ext: str, dest: str, title: str = "") -> int:
    """Thumbnail (best-effort); 0 means none and the file shows its type icon.

    Images are scaled down; PDF, Word, Excel, PowerPoint, text and CSV get a
    picture of their first page from doc_thumbs, so a folder of documents can
    be told apart without opening each one."""
    if ext in doc_thumbs.DRAWABLE:
        jpg = doc_thumbs.render(dest, ext, title)
        if not jpg:
            return 0
        try:
            storage.save(storage.DOCUMENTS, user_id, storage.THUMB, f"{stored}.jpg", jpg)
            return 1
        except OSError:
            return 0
    if ext not in IMAGE_EXT:
        return 0
    try:
        with Image.open(dest) as src:
            pil = src.convert("RGB") if src.mode not in ("RGB", "L") else src
            pil.thumbnail((THUMB_MAX, THUMB_MAX))
            tbuf = io.BytesIO(); pil.save(tbuf, format="JPEG", quality=80)
        storage.save(storage.DOCUMENTS, user_id, storage.THUMB, f"{stored}.jpg", tbuf.getvalue())
        return 1
    except Exception:
        return 0


def _replace_from_path(db: Session, user: User, d: Document, tmp: str, size: int,
                       filename: str | None) -> dict:
    """Put a finished upload at `tmp` in place of document `d`, keeping the old
    file as a version. The same rules as /{id}/replace, for a file that came
    in pieces: chosen as "Replace" when an upload met a file of the same name,
    so a large file can replace one too, which a single request cannot carry
    past Cloudflare's 100 MB limit."""
    try:
        if not size:
            raise HTTPException(400, "Empty file")
        ext, mime = _checked_upload(filename, path=tmp)
        stored = f"{uuid.uuid4().hex}.{ext}"
        dest = storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, stored)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(tmp, dest)
    finally:
        _unlink_quiet(tmp)

    now = ist.now()
    nxt = (db.query(func.coalesce(func.max(DocumentVersion.version), 0))
           .filter(DocumentVersion.document_id == d.id).scalar() or 0) + 1
    db.add(DocumentVersion(
        user_id=user.id, document_id=d.id, version=int(nxt),
        filename=d.filename, orig_name=d.orig_name, mime=d.mime, ext=d.ext,
        size_bytes=d.size_bytes, content_hash=d.content_hash,
        note="Replaced by an upload", created_at=now))
    d.filename = stored
    d.orig_name = (filename or "")[-255:] or d.orig_name
    d.ext, d.mime, d.size_bytes, d.content_hash = ext, mime, size, None
    d.has_thumb = _make_thumb(user.id, stored, ext, dest, d.title or "")
    # The text and the type described the old file; see replace().
    d.ocr_text = None
    d.ocr_at = None
    if (d.kind_source or "auto") != "user":
        d.kind = None
        d.kind_confidence = None
        d.kind_source = None
    d.updated_at = now
    db.commit()
    indexer.document_changed()
    dropped = _trim_versions(db, d.id, user.id)
    audit(db, user.id, "replace", "document", d.id,
          {"label": d.title, "version": int(nxt), "dropped": dropped})
    return {"item": _present(d), "kept_as_version": int(nxt)}


def _file_upload(db: Session, user: User, tmp: str, size: int, filename: str | None,
                 fid: int | None, title: str = "", category: str = "other",
                 doc_number: str = "", issue_date: str = "", expiry_date: str = "",
                 notes: str = "", enhance: str = "") -> dict:
    """File an upload that is already complete on disk at `tmp` (consumed).

    Shared by the one-request upload and the chunked one, so a file sent in
    pieces is checked, thumbnailed and recorded exactly as a small one is."""
    try:
        if not size:
            raise HTTPException(400, "Empty file")

        ext, mime = _checked_upload(filename, path=tmp)
        if _wants(enhance) and ext in ("jpg", "jpeg", "png", "webp"):
            # A scanned page saved as an image gets the same clean-up as a
            # PDF page. Re-encoded as JPEG, so the stored type is what it is.
            with Image.open(tmp) as src:
                page = enhance_page(ImageOps.exif_transpose(src))
            page.save(tmp, format="JPEG", quality=90)
            size = os.path.getsize(tmp)
            ext, mime = "jpg", INLINE_MIME.get("jpg", "image/jpeg")

        if category not in CATEGORIES:
            category = "other"

        stored = f"{uuid.uuid4().hex}.{ext}"
        dest = storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, stored)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        # move, not replace: the records folder may be on another drive.
        shutil.move(tmp, dest)
    finally:
        _unlink_quiet(tmp)      # gone already after a successful move

    has_thumb = _make_thumb(user.id, stored, ext, dest, title.strip() or os.path.splitext(filename or "")[0])

    now = ist.now()
    doc = Document(
        user_id=user.id, title=(title.strip() or os.path.splitext(filename or "")[0] or "Document"),
        category=category, doc_number=doc_number.strip() or None,
        issue_date=_parse_date(issue_date), expiry_date=_parse_date(expiry_date),
        notes=notes.strip() or None, filename=stored, orig_name=filename,
        mime=mime, ext=ext, size_bytes=size, has_thumb=has_thumb, is_favorite=0,
        folder_id=fid, created_at=now, updated_at=now,
    )
    db.add(doc); db.commit(); db.refresh(doc)
    indexer.document_changed()
    audit(db, user.id, "create", "document", doc.id, {"label": doc.title, "category": category})
    return {"item": _present(doc)}


# ---------------------------------------------------------------------------
# Chunked, resumable upload — how the web app sends EVERY file now.
#
# One request per file failed in two ways, both seen on 14 Dec 2026. Over the
# internet the app sits behind Cloudflare, which refuses any request body over
# 100 MB, so a large file could never arrive at all. And a request that
# stalled in the tunnel never answered, so the upload sat on "51 of 67"
# forever. In pieces of a few MB, each piece is small enough to pass any proxy
# and quick enough to time out and retry, and a broken connection costs one
# piece rather than the whole file. The size limit is the computer's free
# disk space and nothing else.
#
# Pieces land in a part file on the SAME volume as the documents, so filing a
# huge file is a rename rather than a copy. Finishing is made safe to repeat:
# the last piece's reply can be lost (Cloudflare gives up on a reply after
# 100 s, and filing a very large file can take that long), so the result is
# remembered in a `.done` file and /upload/status reports it — the browser
# asks, instead of sending the file again.
# ---------------------------------------------------------------------------

_DISK_HEADROOM = 512 * 1024 * 1024
_WRITE_BATCH = 8 * 1024 * 1024


def _doc_partial(user_id: int, upload_id: str, suffix: str = ".part") -> str:
    safe = "".join(c for c in upload_id if c.isalnum() or c in "-_")[:64]
    if not safe:
        raise HTTPException(422, "Bad upload id")
    base = os.path.dirname(storage.media_dir(storage.DOCUMENTS, user_id, storage.ORIGINAL))
    d = os.path.join(base, "partial")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, safe + suffix)


def _done_item(db: Session, user_id: int, upload_id: str) -> dict | None:
    marker = _doc_partial(user_id, upload_id, ".done")
    try:
        with open(marker, encoding="utf-8") as fh:
            did = int(fh.read().strip() or 0)
    except (OSError, ValueError):
        return None
    doc = db.query(Document).filter(Document.id == did, Document.user_id == user_id).first()
    return _present(doc) if doc else None


@router.get("/upload/status")
def doc_upload_status(upload_id: str, user: User = Depends(guard("documents", "create")),
                      db: Session = Depends(get_db)):
    """How much of this upload the computer holds, and whether it is filed.

    `filing` is true while the last piece is being filed; `item` is the
    finished document once it is. An unknown id answers received 0."""
    item = _done_item(db, user.id, upload_id)
    if item:
        return {"upload_id": upload_id, "received": item.get("size_bytes") or 0,
                "complete": True, "item": item}
    part = _doc_partial(user.id, upload_id)
    filing = os.path.exists(_doc_partial(user.id, upload_id, ".filing"))
    return {"upload_id": upload_id,
            "received": os.path.getsize(part) if os.path.exists(part) else 0,
            "complete": False, "filing": filing}


@router.post("/upload/chunk")
async def doc_upload_chunk(request: Request, upload_id: str, offset: int = 0, total: int = 0,
                           filename: str = "", folder_id: str = "", replace_id: int = 0,
                           user: User = Depends(guard("documents", "create")),
                           db: Session = Depends(get_db)):
    """Append one piece at `offset`; file the document when `total` is reached.

    Same offset rules as the photo backup's chunk route: a piece re-sent after
    a dropped reply rewinds the part file (the bytes after `offset` are the
    ones being re-sent), and a gap is refused with 409 so a file can never be
    the right size and silently corrupt."""
    if total <= 0:
        raise HTTPException(422, "The file's total size is required")
    if _blocked_name(filename):
        # Refused at the first piece, not after a 2 GB .exe has arrived. The
        # piece is read first: an answer sent over an unread body reaches the
        # client through the tunnel as a dropped connection, which it retries.
        async for _ in request.stream():
            pass
        raise HTTPException(415, "Programs and scripts (.exe, .bat, .js and similar) can't be stored, for safety.")
    done = _done_item(db, user.id, upload_id)
    if done:
        return {"upload_id": upload_id, "received": total, "complete": True, "item": done}
    fid = _folder_field(db, user.id, folder_id)
    if replace_id:
        _owned(db, user.id, replace_id)     # refused before any bytes arrive
    release(db)     # no connection held while bytes stream in

    path = _doc_partial(user.id, upload_id)
    filing = _doc_partial(user.id, upload_id, ".filing")
    if os.path.exists(filing):
        raise HTTPException(409, "This file is already being saved")
    have = os.path.getsize(path) if os.path.exists(path) else 0
    if offset < have:
        with open(path, "r+b") as f:
            f.truncate(offset)
        have = offset
    elif offset > have:
        raise HTTPException(409, f"Expected offset {have}, got {offset}")

    if MAX_BYTES > 0 and total > MAX_BYTES:
        raise HTTPException(413, _too_big())
    try:
        free = shutil.disk_usage(os.path.dirname(path)).free
    except OSError:
        free = None
    if free is not None and free < (total - have) + _DISK_HEADROOM:
        raise HTTPException(
            507, "Not enough space left on your computer for this file "
                 f"({free // (1024 * 1024)} MB free, "
                 f"{max(0, total - have) // (1024 * 1024)} MB needed).")

    written = have
    buf = bytearray()

    async def _flush(f) -> None:
        if not buf:
            return
        data = bytes(buf)
        buf.clear()
        try:
            await run_in_threadpool(f.write, data)
        except OSError as e:
            raise HTTPException(507, "Your computer ran out of space while saving this file.") from e

    with open(path, "ab") as f:
        async for piece in request.stream():
            if not piece:
                continue
            written += len(piece)
            if written > total:
                break
            buf.extend(piece)
            if len(buf) >= _WRITE_BATCH:
                await _flush(f)
        await _flush(f)

    if written > total:
        _unlink_quiet(path)
        raise HTTPException(400, "More bytes arrived than the file's size")
    if written < total:
        return {"upload_id": upload_id, "received": written, "complete": False}

    # Complete. Renamed first, so a repeated last piece cannot append to it
    # and /upload/status can say "filing" while this runs.
    os.replace(path, filing)

    def _finish() -> dict:
        out = (_replace_from_path(db, user, _owned(db, user.id, replace_id), filing, written,
                                  filename or "upload")
               if replace_id else _file_upload(db, user, filing, written, filename or "upload", fid))
        try:
            with open(_doc_partial(user.id, upload_id, ".done"), "w", encoding="utf-8") as fh:
                fh.write(str(out["item"]["id"]))
        except OSError:
            pass
        return out

    try:
        out = await run_in_threadpool(_finish)
    finally:
        _unlink_quiet(filing)
    return {**out, "upload_id": upload_id, "received": written, "complete": True}


@router.post("/upload/check")
def doc_upload_check(body: dict = Body(...), user: User = Depends(guard("documents", "view")),
                     db: Session = Depends(get_db)):
    """The files already in these folders (0 = the top level), by name and size.

    Asked before an upload starts, so a file that is already there can be
    skipped or replaced instead of silently becoming a second copy: uploading
    the same folder twice used to double every file in it."""
    try:
        ids = {int(x) for x in (body.get("folders") or [])}
    except (TypeError, ValueError):
        raise HTTPException(422, "folders must be a list of folder ids")
    if not ids or len(ids) > 20000:
        return {"items": []}
    q = db.query(Document.id, Document.folder_id, Document.orig_name, Document.title,
                 Document.ext, Document.size_bytes).filter(
        Document.user_id == user.id, Document.is_trashed == 0)
    inner = [i for i in ids if i]
    if 0 in ids and inner:
        q = q.filter((Document.folder_id.is_(None)) | (Document.folder_id.in_(inner)))
    elif 0 in ids:
        q = q.filter(Document.folder_id.is_(None))
    else:
        q = q.filter(Document.folder_id.in_(inner))
    return {"items": [
        {"id": r.id, "folder_id": r.folder_id or 0,
         "name": r.orig_name or (f"{r.title}.{r.ext}" if r.ext else r.title),
         "size": int(r.size_bytes or 0)}
        for r in q.all()]}


@router.post("/upload/abandon")
def doc_upload_abandon(upload_id: str, user: User = Depends(guard("documents", "create"))):
    """Throw away a part-uploaded file the browser has given up on."""
    for suffix in (".part", ".done"):
        _unlink_quiet(_doc_partial(user.id, upload_id, suffix))
    return {"upload_id": upload_id, "removed": True}


_SCAN_MAX_SIDE = 3508

# Every page of a scanned PDF is the SAME sheet: A4 portrait, 210 x 297 mm. It
# used to be each photo's own size at 150 dpi, and since every scan is cropped
# to the paper it found, no two pages matched. A landscape page (an ID card, a
# wide receipt) is not given a sideways sheet either -- that is a second page
# size in the same file -- it is laid across the portrait sheet, as a photocopy
# would be. Shape kept, centred on white. 200 dpi: sharp text, and the sheet
# is exactly A4 because the PDF is written at the same dpi.
_A4_DPI = 200
_A4_PX = (1654, 2339)      # 210 x 297 mm at 200 dpi


def _folder_field(db: Session, uid: int, raw: str) -> int | None:
    """An optional `folder_id` form field: the caller's own folder, or None."""
    raw = (raw or "").strip()
    if not raw or raw in ("0", "null"):
        return None
    try:
        fid = int(raw)
    except ValueError:
        raise HTTPException(400, "Bad folder")
    _own_folder(db, uid, fid)
    return fid


def a4_page(im: "Image.Image") -> "Image.Image":
    """One scanned page placed on an A4 portrait sheet (see _A4_PX). Pure."""
    w, h = _A4_PX
    scale = min(w / im.width, h / im.height)
    size = (max(1, round(im.width * scale)), max(1, round(im.height * scale)))
    fitted = im.convert("RGB").resize(size, Image.LANCZOS)
    sheet = Image.new("RGB", (w, h), "white")
    sheet.paste(fitted, ((w - size[0]) // 2, (h - size[1]) // 2))
    return sheet


def enhance_page(im: "Image.Image") -> "Image.Image":
    """Clean up a photographed page the way a phone's Notes scanner does.

    1. Lighting is evened out: the paper's own brightness is estimated across
       the page (a dilate + median blur of the lightness, which erases the
       text and keeps the paper) and every pixel is divided by it. Shadows
       from a hand or phone, and the fall-off towards a corner, go; the paper
       becomes evenly white.
    2. The paper is made neutral: where the page is now near-white, the colour
       cast of the lamp (yellow, blue) is removed, so white is white.
    3. Text is darkened by stretching the darkest 1% to black.
    4. A light unsharp mask makes edges of letters crisp.

    Works on lightness only (Lab), so stamps, signatures in blue ink and photos
    keep their colours. Pure; any failure returns the page untouched -- a
    clean-up must never cost somebody their scan.

    TWO GUARDS, because "divide by the paper" is only right where there IS
    paper. Anything wider than the ink -- the photo on a passport page, a
    coloured box -- would otherwise be divided by itself and come out white.
    (1) A page that is colourful all over (an ID card, a certificate, a
    photograph) is not flattened at all: it only gets white balance, a gentle
    contrast stretch and sharpening -- `_enhance_colour_page`. (2) On a paper
    page, the lighting estimate may never fall far below the paper around it
    (`_PHOTO_GUARD`), so a photo or dark box inside the page is brightened a
    little with the paper, not erased.
    """
    try:
        import cv2
        import numpy as np
        rgb = np.asarray(im.convert("RGB"))
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        L, A, B = cv2.split(lab)
        h, w = L.shape
        # The background is estimated small (long side 1000) -- the same answer
        # for a fraction of the time -- then scaled back up.
        f = 1000.0 / max(h, w) if max(h, w) > 1000 else 1.0
        sw, sh = max(1, int(w * f)), max(1, int(h * f))
        small = cv2.resize(L, (sw, sh), interpolation=cv2.INTER_AREA)
        if _colourful(cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)):
            return _enhance_colour_page(rgb, L, A, B)
        # A closing (dilate then erode) removes the ink, which is thinner
        # than the kernel, and keeps the edge of a shadow where it is -- a blur
        # would smear it and leave a line along it after the division.
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (19, 19))
        bg = cv2.morphologyEx(small, cv2.MORPH_CLOSE, k)
        bg = cv2.medianBlur(bg, 7)
        # The paper level over a wide area (~12% of the page). A photo smaller
        # than that sits well below it; real lighting changes slowly and stays
        # close to it.
        big = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (121, 121))
        env = cv2.GaussianBlur(cv2.dilate(bg, big), (0, 0), 25)
        bg = np.maximum(bg.astype(np.float32), env.astype(np.float32) * _PHOTO_GUARD)
        bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR)
        flat = np.clip(L.astype(np.float32) * 255.0 / np.maximum(bg, 1.0), 0, 255)
        # Ink to black: the darkest 1% becomes 0. Paper to pure white:
        # anything within a few levels of it is camera noise, and left grey it
        # shows as a dirty texture once the page is evened out.
        lo = float(np.percentile(flat, 1.0))
        lo = min(lo, 180.0)          # a blank page has no ink to stretch
        hi = 243.0
        flat = np.clip((flat - lo) * 255.0 / max(hi - lo, 1.0), 0, 255)
        # Paper that is now near-white loses its colour cast; ink and colour
        # keep theirs. A smooth ramp, so there is no visible edge.
        t = np.clip((flat - 200.0) / 40.0, 0.0, 1.0)
        A2 = A.astype(np.float32) * (1 - t) + 128.0 * t
        B2 = B.astype(np.float32) * (1 - t) + 128.0 * t
        out = cv2.merge([flat.astype(np.uint8), A2.astype(np.uint8), B2.astype(np.uint8)])
        rgb2 = cv2.cvtColor(out, cv2.COLOR_LAB2RGB)
        result = Image.fromarray(rgb2)
        return result.filter(ImageFilter.UnsharpMask(radius=1.4, percent=70, threshold=3))
    except Exception:
        return im.convert("RGB")


# How far below the surrounding paper the lighting estimate may fall (0..1).
# Lower lets deeper shadows go fully white; higher protects photos more.
# Measured on a hand shadow and an inset grey photo: 0.75 left a grey band
# along the shadow; 0.62 clears the shadow and the photo stays recognisable
# (more contrast, like a photocopy). Colour photos never reach this path.
_PHOTO_GUARD = 0.62


def _colourful(rgb_small) -> bool:
    """Is this page colour all over (a card, a certificate, a photo) rather
    than ink on paper? Pure.

    Measured as the share of the page whose SHADE of colour (r, g, b as
    fractions of their sum) differs from the page's usual shade. A shade does
    not change with brightness, so a lamp's yellow cast -- in the light or in
    a shadow -- is the page's usual shade and does not count; and dark pixels
    (ink), whose shade is mostly noise, are left out. A first version measured
    Lab colour instead, and thick black text in yellow light counted as
    "colourful", so a plain letter kept its shadow.
    """
    import numpy as np
    x = rgb_small.astype(np.float32)
    s = x.sum(axis=2)
    lit = s > 150.0                     # not ink, not deep shadow
    if lit.mean() < 0.2:
        return False
    shade = x[lit] / s[lit][:, None]
    dev = np.abs(shade - np.median(shade, axis=0)).sum(axis=1)
    # 0.06 is about the difference between white paper and a pale blue card.
    return float((dev > 0.06).sum()) / float(s.size) > 0.18


def _enhance_colour_page(rgb, L, A, B):
    """The gentle clean-up for a colourful page (a card, a certificate, a
    photo): darker, crisper text and nothing else. Colours are left exactly
    as captured -- on a colourful page a lamp's tint and the card's own pale
    blue look the same, and correcting one turned the other grey in testing.
    Both phone scanners already white-balance what they hand over."""
    import cv2
    import numpy as np
    Lf = L.astype(np.float32)
    # Darks only: the darkest ink is pulled to black and the pull fades out
    # towards the light end, so backgrounds and photos keep their brightness.
    lo = min(float(np.percentile(Lf, 0.5)), 70.0)
    L2 = np.clip(Lf - lo * ((255.0 - Lf) / 255.0) ** 2, 0, 255)
    out = cv2.merge([L2.astype(np.uint8), A, B])
    result = Image.fromarray(cv2.cvtColor(out, cv2.COLOR_LAB2RGB))
    return result.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=3))


def _wants(flag: str) -> bool:
    return (flag or "").strip().lower() in ("1", "true", "yes", "on")


@router.post("/scan")
def scan(files: list[UploadFile] = File(...), title: str = Form(""),
         category: str = Form("other"), doc_number: str = Form(""),
         issue_date: str = Form(""), expiry_date: str = Form(""), notes: str = Form(""),
         folder_id: str = Form(""), enhance: str = Form(""),
         user: User = Depends(guard("documents", "create")), db: Session = Depends(get_db)):
    """Assemble captured page images into a single multi-page PDF.

    The client sends already-enhanced JPEGs (one per page, in order); Pillow writes
    them into one PDF so a scanned passport or agreement stays one document rather
    than a pile of loose photos.

    A plain `def` (threadpooled): decoding up to 30 pages and writing a PDF used
    to run on the event loop and stall every other request meanwhile."""
    if not files:
        raise HTTPException(400, "No pages captured")
    if len(files) > 30:
        raise HTTPException(413, "Too many pages (max 30)")
    fid = _folder_field(db, user.id, folder_id)

    pages, total = [], 0
    for f in files:
        raw = _read_capped_sync(f, MAX_BYTES)
        total += len(raw)
        if MAX_BYTES > 0 and total > MAX_BYTES:
            raise HTTPException(413, _too_big("Scan"))
        try:
            im = Image.open(io.BytesIO(raw))
            # Bound each page before decoding it to RGB: 30 decoded 12 MP pages
            # were ~1 GB of RAM. 3508 px is the long side of A4 at 300 dpi —
            # already twice the 150 dpi the PDF is written at. draft() lets a
            # JPEG decode at reduced scale; thumbnail() never upscales.
            im.draft("RGB", (_SCAN_MAX_SIDE, _SCAN_MAX_SIDE))
            im.load()
        except Exception:
            raise HTTPException(415, "One of the pages isn't a readable image")
        # A photo from the gallery can carry its rotation as EXIF rather than
        # in its pixels; without this it lands on the sheet sideways.
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((_SCAN_MAX_SIDE, _SCAN_MAX_SIDE))
        if _wants(enhance):
            im = enhance_page(im)
        pages.append(a4_page(im))
        im.close()

    if category not in CATEGORIES:
        category = "other"

    stored = f"{uuid.uuid4().hex}.pdf"
    pdf = io.BytesIO()
    pages[0].save(pdf, format="PDF", save_all=True, append_images=pages[1:],
                  resolution=float(_A4_DPI), quality=88)
    data = pdf.getvalue()
    if MAX_BYTES > 0 and len(data) > MAX_BYTES:
        raise HTTPException(413, _too_big("Scan"))
    storage.save(storage.DOCUMENTS, user.id, storage.ORIGINAL, stored, data)

    # First page doubles as the thumbnail, so scans look like everything else.
    has_thumb = 0
    try:
        cover = pages[0].copy()
        cover.thumbnail((THUMB_MAX, THUMB_MAX))
        tbuf = io.BytesIO(); cover.save(tbuf, format="JPEG", quality=80)
        storage.save(storage.DOCUMENTS, user.id, storage.THUMB, f"{stored}.jpg", tbuf.getvalue())
        has_thumb = 1
    except Exception:
        has_thumb = 0

    now = ist.now()
    doc = Document(
        user_id=user.id, title=(title.strip() or f"Scan {now.strftime('%d-%m-%Y')}"),
        category=category, doc_number=doc_number.strip() or None,
        issue_date=_parse_date(issue_date), expiry_date=_parse_date(expiry_date),
        notes=notes.strip() or None, filename=stored, orig_name=f"{title.strip() or 'scan'}.pdf",
        mime="application/pdf", ext="pdf", size_bytes=len(data), has_thumb=has_thumb,
        is_favorite=0, pages=len(pages), is_trashed=0, folder_id=fid,
        created_at=now, updated_at=now,
    )
    db.add(doc); db.commit(); db.refresh(doc)
    indexer.document_changed()
    audit(db, user.id, "scan", "document", doc.id,
          {"label": doc.title, "pages": len(pages), "category": category})
    return {"item": _present(doc)}


def _owned(db: Session, uid: int, doc_id: int) -> Document:
    d = db.query(Document).filter(Document.id == doc_id, Document.user_id == uid).first()
    if not d:
        raise HTTPException(404, "Document not found")
    return d


@router.get("/{id}/suggestions")
def suggestions(id: int, user: User = Depends(guard("documents", "view")),
                db: Session = Depends(get_db)):
    """What the text in this document says its fields should be.

    Returned for confirmation, never written. The values come from a reader that
    is right most of the time, and a wrong expiry date that filled itself in is
    worse than an empty one — nobody re-checks a field they did not type.
    """
    d = _owned(db, user.id, id)
    if d.ocr_at is None:
        return {"ready": False, "reason": "not read yet", "has_text": False}
    if not d.ocr_text:
        return {"ready": True, "has_text": False, "fields": {}, "text": ""}

    found = ocr.extract(d.ocr_text)
    # Only offer what is not already filled in — replacing something the owner
    # typed with a guess is exactly the behaviour people distrust.
    fields = {}
    if found["expiry_date"] and not d.expiry_date:
        fields["expiry_date"] = ocr.iso(found["expiry_date"])
    if found["issue_date"] and not d.issue_date:
        fields["issue_date"] = ocr.iso(found["issue_date"])
    if found["doc_number"] and not d.doc_number:
        fields["doc_number"] = found["doc_number"]
    return {
        "ready": True, "has_text": True, "fields": fields,
        "amounts": found["amounts"],
        "dates": [ocr.iso(x) for x in found["dates"]],
        "text": d.ocr_text,
        "preview": ocr.summarise(d.ocr_text),
    }


@router.get("/{id}/file")
def get_file(id: int, user: User = Depends(guard("documents", "view")), db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    path = doc_path(d, storage.ORIGINAL)
    if not os.path.exists(path):
        raise HTTPException(404, "File missing")
    # Re-derive the type from the stored extension rather than trusting the `mime`
    # column, which on rows created by older builds came from the uploader.
    #
    # Anything outside INLINE_MIME is forced to download. Serving an arbitrary file
    # inline is how a stored .html or .svg turns into script running on this origin,
    # with access to everything the signed-in user has. A download is inert.
    inline = d.ext in INLINE_MIME
    media_type = INLINE_MIME[d.ext] if inline else "application/octet-stream"
    filename = d.orig_name or f"document.{d.ext}"
    # Free the pooled connection before the file streams (database.release).
    release(db)
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline" if inline else "attachment")


@router.get("/{id}/thumb")
def get_thumb(id: int, user: User = Depends(guard("documents", "view")), db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    if not d.has_thumb:
        raise HTTPException(404, "No thumbnail")
    path = doc_path(d, storage.THUMB)
    release(db)   # see database.release
    if not os.path.exists(path):
        raise HTTPException(404, "No thumbnail")
    return FileResponse(path, media_type="image/jpeg", content_disposition_type="inline")


#: How long a download link from /link stays usable. Only long enough for the
#: browser to start the download; a download already running is not cut off
#: when it lapses, and a resume after that asks for a fresh link.
DOWNLOAD_LINK_TTL = 300


@router.post("/{id}/link")
def download_link(id: int, version: int = 0,
                  user: User = Depends(guard("documents", "view")),
                  db: Session = Depends(get_db)):
    """A short-lived signed URL for downloading one file (or one old version).

    The web app used to fetch the file into a Blob with the bearer token and
    then save the Blob, so the whole file sat in the tab's memory first: a few
    hundred MB was slow and a few GB failed outright, with no progress shown.
    A plain link cannot carry the Authorization header, so it carries an HMAC
    instead (the gallery's scheme, app/signing.py) and the browser's own
    download manager does the rest: any size, real progress, and Range resume.
    """
    _owned(db, user.id, id)
    if version:
        exists = (db.query(DocumentVersion.id)
                  .filter(DocumentVersion.user_id == user.id,
                          DocumentVersion.document_id == id,
                          DocumentVersion.version == version).first())
        if not exists:
            raise HTTPException(404, "No such version")
    t = sign(user.id, f"doc-dl/{id}/{version}", ttl=DOWNLOAD_LINK_TTL)
    v = f"&v={version}" if version else ""
    return {"url": f"/api/documents/{id}/dl?u={user.id}{v}&t={t}"}


@router.get("/{id}/dl")
def signed_download(id: int, u: int, t: str, v: int = 0, db: Session = Depends(get_db)):
    """The file behind a /link URL. No session: the token is the permission.

    Always an attachment whatever the type, so nothing fetched this way is ever
    rendered on this origin. 404 for every failure, so a bad token says nothing
    about whether the document exists.
    """
    if not verify(u, f"doc-dl/{id}/{v}", t):
        raise HTTPException(404, "Not found")
    d = db.query(Document).filter(Document.id == id, Document.user_id == u).first()
    if not d:
        raise HTTPException(404, "Not found")
    if v:
        row = (db.query(DocumentVersion)
               .filter(DocumentVersion.user_id == u, DocumentVersion.document_id == id,
                       DocumentVersion.version == v).first())
        if not row:
            raise HTTPException(404, "Not found")
        path = storage.media_path(storage.DOCUMENTS, u, storage.ORIGINAL, row.filename)
        name = row.orig_name or f"version-{v}.{row.ext or 'bin'}"
        ext = (row.ext or "").lower()
    else:
        path = doc_path(d, storage.ORIGINAL)
        ext = (d.ext or "").lower()
        # Named as the owner sees it in the list (a rename changes the title),
        # as the old in-tab download did, with the extension put back on.
        title = "".join(c if c not in '\\/:*?"<>|' else "_" for c in (d.title or "")).strip()[:120]
        if title:
            name = title if not ext or title.lower().endswith("." + ext) else f"{title}.{ext}"
        else:
            name = d.orig_name or f"document.{ext or 'bin'}"
    release(db)   # see database.release
    if not os.path.isfile(path):
        raise HTTPException(404, "Not found")
    media = INLINE_MIME.get(ext) or DOWNLOAD_MIME.get(ext) or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=name,
                        content_disposition_type="attachment")


@router.put("/{id}")
def update(id: int, body: dict = Body(...),
           user: User = Depends(guard("documents", "edit")), db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    if "title" in body:
        d.title = (body["title"] or "").strip() or d.title
    if "category" in body and body["category"] in CATEGORIES:
        d.category = body["category"]
    if "doc_number" in body:
        d.doc_number = (body["doc_number"] or "").strip() or None
    if "issue_date" in body:
        d.issue_date = _parse_date(body["issue_date"])
    if "expiry_date" in body:
        d.expiry_date = _parse_date(body["expiry_date"])
    if "notes" in body:
        d.notes = (body["notes"] or "").strip() or None
    d.updated_at = ist.now()
    db.commit()
    audit(db, user.id, "update", "document", id, {"label": d.title})
    return {"item": _present(d)}


@router.post("/{id}/kind")
def set_kind(id: int, body: dict = Body(...),
             user: User = Depends(guard("documents", "edit")),
             db: Session = Depends(get_db)):
    """Correct what kind of document this is.

    The classifier suggests; this is how a person disagrees. Recording the
    source as 'user' is what stops the next indexing pass putting the guess
    back — see indexer.index_ocr_doc. Passing null clears the type entirely,
    for the documents that are not any of the kinds on the list.
    """
    d = _owned(db, user.id, id)
    raw = body.get("kind")
    kind = (raw or "").strip().lower() or None
    if kind is not None and kind not in doctype.KINDS:
        raise HTTPException(422, f"Unknown kind: {kind}")
    d.kind = kind
    # A human is certain by definition, and their choice is not a score.
    d.kind_confidence = None
    d.kind_source = "user" if kind else None
    d.updated_at = ist.now()
    db.commit()
    audit(db, user.id, "classify", "document", id, {"kind": kind})
    return {"id": id, "kind": kind, "kind_source": d.kind_source}


@router.get("/kinds")
def kinds(user: User = Depends(guard("documents", "view"))):
    """The types the classifier knows about, for a correction menu."""
    return {"items": list(doctype.KINDS)}


def _copy_file(d: Document, new_name: str) -> None:
    """Duplicate a document's bytes on disk under a new opaque name."""
    src = storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename)
    with open(src, "rb") as f:
        storage.save(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, new_name, f.read())
    if d.has_thumb:
        tsrc = storage.media_path(storage.DOCUMENTS, d.user_id, storage.THUMB,
                                  f"{d.filename}.jpg")
        if os.path.exists(tsrc):
            with open(tsrc, "rb") as f:
                storage.save(storage.DOCUMENTS, d.user_id, storage.THUMB,
                             f"{new_name}.jpg", f.read())


@router.post("/{id}/copy")
def copy(id: int, body: dict = Body(...),
         user: User = Depends(guard("documents", "create")),
         db: Session = Depends(get_db)):
    """Duplicate a document, optionally into another folder.

    A real copy of the bytes, not a second row pointing at one file. Sharing
    the file would mean deleting either copy destroys both, which is not what
    anybody means by "copy" — and the alternative, reference counting, is a
    lot of machinery to save a few megabytes of paperwork.

    The OCR text and classification come along, because they describe the
    contents and the contents are identical. Re-running them would cost a
    minute and reach the same answer.
    """
    src = _owned(db, user.id, id)
    folder = body.get("folder_id", "keep")
    folder_id = src.folder_id if folder == "keep" else (int(folder) if folder else None)
    if folder_id:
        _own_folder(db, user.id, folder_id)

    new_name = f"{uuid.uuid4().hex}.{(src.ext or 'bin')}"
    try:
        _copy_file(src, new_name)
    except FileNotFoundError:
        raise HTTPException(409, "The original file is missing, so it cannot be copied")

    now = ist.now()
    title = (body.get("title") or "").strip()[:160] or f"{src.title} (copy)"
    dup = Document(
        user_id=user.id, title=title, category=src.category,
        doc_number=src.doc_number, issue_date=src.issue_date,
        expiry_date=src.expiry_date, notes=src.notes,
        filename=new_name, orig_name=src.orig_name, mime=src.mime, ext=src.ext,
        size_bytes=src.size_bytes, ocr_text=src.ocr_text, ocr_at=src.ocr_at,
        has_thumb=src.has_thumb, is_favorite=0, pages=src.pages,
        folder_id=folder_id, content_hash=None,
        kind=src.kind, kind_confidence=src.kind_confidence,
        kind_source=src.kind_source,
        is_trashed=0, created_at=now, updated_at=now)
    # content_hash is left null on purpose: it is the exact-duplicate key, and
    # a copy the owner deliberately asked for must not be reported back to them
    # as an accidental duplicate.
    db.add(dup); db.commit(); db.refresh(dup)
    audit(db, user.id, "copy", "document", dup.id, {"from": id, "label": title})
    return {"item": _present(dup)}


@router.get("/recent")
def recent(limit: int = 30, user: User = Depends(guard("documents", "view")),
           db: Session = Depends(get_db)):
    """Recently added and recently changed, as two lists.

    Kept apart rather than merged into one "recent" feed. They answer
    different questions — "what did I just put in here" and "what did I just
    work on" — and a single list sorted by whichever timestamp is larger
    answers neither reliably.
    """
    base = db.query(Document).filter(Document.user_id == user.id,
                                     Document.is_trashed == 0)
    limit = min(max(1, limit), 100)
    added = base.order_by(Document.created_at.desc(), Document.id.desc()).limit(limit).all()
    changed = (base.filter(Document.updated_at.isnot(None))
               .order_by(Document.updated_at.desc(), Document.id.desc())
               .limit(limit).all())
    starred = (base.filter(Document.is_favorite == 1)
               .order_by(Document.updated_at.desc(), Document.id.desc())
               .limit(limit).all())
    return {"added": [_present(d) for d in added],
            "changed": [_present(d) for d in changed],
            "starred": [_present(d) for d in starred]}


@router.get("/{id:int}")
def one(id: int, user: User = Depends(guard("documents", "view")),
        db: Session = Depends(get_db)):
    """One document, in the same shape as a row of the list.

    For opening a search result directly. The list cannot be relied on to
    contain it: browsing shows one folder, and the list's own search does not
    look at the original file name, which is what an untitled document is
    found by. `:int` keeps the literal paths (/folders, /trash, /kinds,
    /recent) from ever being read as an id. A trashed document is not found —
    it opens from the recycle bin, not from here.
    """
    d = _owned(db, user.id, id)
    if d.is_trashed:
        raise HTTPException(404, "Document not found")
    return {"item": _present(d)}


@router.get("/{id}/versions")
def versions(id: int, user: User = Depends(guard("documents", "view")),
             db: Session = Depends(get_db)):
    """Previous copies of this document, newest first."""
    _owned(db, user.id, id)
    rows = (db.query(DocumentVersion)
            .filter(DocumentVersion.user_id == user.id,
                    DocumentVersion.document_id == id)
            .order_by(DocumentVersion.version.desc()).all())
    return {"items": [{"id": v.id, "version": v.version,
                       "orig_name": v.orig_name, "ext": v.ext,
                       "size_bytes": int(v.size_bytes or 0),
                       "note": v.note,
                       "created_at": v.created_at.isoformat() if v.created_at else None}
                      for v in rows],
            "total": len(rows)}


#: How many previous copies of one document are kept.
#:
#: Versions were unbounded: every replace added a file and nothing removed
#: one, so a document edited weekly for a year held fifty-two copies of itself
#: on a household disk. Ten is enough to undo a mistake several times over,
#: which is what the feature is for — it is not an archive of every draft.
MAX_VERSIONS = 10


def _trim_versions(db: Session, doc_id: int, user_id: int) -> int:
    """Drop the oldest versions past MAX_VERSIONS, files included."""
    rows = (db.query(DocumentVersion)
            .filter(DocumentVersion.user_id == user_id,
                    DocumentVersion.document_id == doc_id)
            .order_by(DocumentVersion.version.desc()).all())
    dead = rows[MAX_VERSIONS:]
    for v in dead:
        # Files first, then the row. A file left without its row is invisible
        # and wastes space; a row left without its file is a Restore button
        # that fails, which is worse.
        try:
            storage.remove(storage.DOCUMENTS, user_id, storage.ORIGINAL, v.filename)
        except Exception:
            pass
        db.delete(v)
    if dead:
        db.commit()
    return len(dead)


@router.get("/{id}/versions/{version}/file")
def version_file(id: int, version: int,
                 user: User = Depends(guard("documents", "view")),
                 db: Session = Depends(get_db)):
    """Download one old version without making it current.

    The common case for looking at an old copy is checking which one you want
    before restoring — and a Restore that has to happen first, to find out, is
    a Restore somebody then has to undo.
    """
    _owned(db, user.id, id)
    v = (db.query(DocumentVersion)
         .filter(DocumentVersion.user_id == user.id,
                 DocumentVersion.document_id == id,
                 DocumentVersion.version == version).first())
    if not v:
        raise HTTPException(404, "No such version")
    path = storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, v.filename)
    if not os.path.isfile(path):
        raise HTTPException(410, "That version's file is no longer on disk")
    name = v.orig_name or f"version-{version}.{v.ext or 'bin'}"
    # The type is re-derived from the extension, as /file does, never taken from
    # the stored `mime` — rows written by replace before it was fixed carry the
    # uploader's Content-Type. Always an attachment, so it is never rendered here.
    ext = (v.ext or "").lower()
    media = INLINE_MIME.get(ext) or DOWNLOAD_MIME.get(ext) or "application/octet-stream"
    release(db)   # see database.release
    return FileResponse(path, media_type=media, filename=name,
                        content_disposition_type="attachment")


@router.post("/{id}/replace")
def replace(id: int, file: UploadFile = File(...),
            note: str = Form(""),
            user: User = Depends(guard("documents", "edit")),
            db: Session = Depends(get_db)):
    """Put a new file in this document's place, keeping the old one.

    Replacing used to overwrite, so a wrong scan uploaded over a right one
    destroyed the right one. That is the most expensive mistake a document
    store can allow, because what it was holding is usually irreplaceable.

    The outgoing file becomes a version. It is not copied to make the version
    — the row simply takes ownership of the filename that is already on disk,
    and the incoming file gets a new one. Nothing is rewritten and nothing can
    be half-written.
    """
    d = _owned(db, user.id, id)
    raw = file.file.read()
    if not raw:
        raise HTTPException(400, "Empty file")
    # MAX_BYTES > 0 first: document_max_mb is 0 on an installation with no
    # limit, and without this guard "unlimited" means "reject everything".
    # Every other size check in this file has the guard; this one did not, and
    # a 45-byte test PDF came back 413.
    if MAX_BYTES > 0 and len(raw) > MAX_BYTES:
        raise HTTPException(413, "That file is too large")

    ext, mime = _checked_upload(file.filename, raw)
    new_name = f"{uuid.uuid4().hex}.{ext}"
    storage.save(storage.DOCUMENTS, user.id, storage.ORIGINAL, new_name, raw)
    new_thumb = _make_thumb(user.id, new_name, ext,
                            storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, new_name), d.title or "")

    now = ist.now()
    nxt = (db.query(func.coalesce(func.max(DocumentVersion.version), 0))
           .filter(DocumentVersion.document_id == id).scalar() or 0) + 1
    db.add(DocumentVersion(
        user_id=user.id, document_id=id, version=int(nxt),
        filename=d.filename, orig_name=d.orig_name, mime=d.mime, ext=d.ext,
        size_bytes=d.size_bytes, content_hash=d.content_hash,
        note=(note or "").strip()[:200] or None, created_at=now))

    d.filename = new_name
    d.orig_name = (file.filename or "")[-255:] or d.orig_name
    d.ext = ext
    d.mime = mime
    d.size_bytes = len(raw)
    d.has_thumb = new_thumb
    d.content_hash = hashlib.sha256(raw).hexdigest()
    # The text and the type describe the OLD file. Clearing them puts this
    # document back in the indexing queue rather than leaving it searchable by
    # contents it no longer has.
    d.ocr_text = None
    d.ocr_at = None
    if (d.kind_source or "auto") != "user":
        d.kind = None
        d.kind_confidence = None
        d.kind_source = None
    d.updated_at = now
    db.commit()
    indexer.document_changed()
    dropped = _trim_versions(db, id, user.id)
    audit(db, user.id, "replace", "document", id,
          {"label": d.title, "version": int(nxt), "dropped": dropped})
    return {"item": _present(d), "kept_as_version": int(nxt),
            "dropped_oldest": dropped}


@router.post("/{id}/versions/{version}/restore")
def restore_version(id: int, version: int,
                    user: User = Depends(guard("documents", "edit")),
                    db: Session = Depends(get_db)):
    """Make an old version the current file again.

    A swap, not an overwrite: the file being replaced becomes a version of its
    own, so restoring is itself undoable. A restore that discarded the current
    file would be the same trap as the overwrite this feature exists to close.
    """
    d = _owned(db, user.id, id)
    v = (db.query(DocumentVersion)
         .filter(DocumentVersion.user_id == user.id,
                 DocumentVersion.document_id == id,
                 DocumentVersion.version == version).first())
    if not v:
        raise HTTPException(404, "No such version")

    now = ist.now()
    nxt = (db.query(func.coalesce(func.max(DocumentVersion.version), 0))
           .filter(DocumentVersion.document_id == id).scalar() or 0) + 1
    db.add(DocumentVersion(
        user_id=user.id, document_id=id, version=int(nxt),
        filename=d.filename, orig_name=d.orig_name, mime=d.mime, ext=d.ext,
        size_bytes=d.size_bytes, content_hash=d.content_hash,
        note=f"replaced by restoring v{version}", created_at=now))

    d.filename, d.orig_name = v.filename, v.orig_name
    d.mime, d.ext = v.mime, v.ext
    d.size_bytes, d.content_hash = v.size_bytes, v.content_hash
    d.ocr_text = None
    d.ocr_at = None
    d.updated_at = now
    db.delete(v)
    db.commit()
    indexer.document_changed()
    audit(db, user.id, "restore_version", "document", id,
          {"label": d.title, "version": version})
    return {"item": _present(d), "restored": version, "previous_kept_as": int(nxt)}


@router.post("/{id}/favourite")
def favourite(id: int, user: User = Depends(guard("documents", "edit")), db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    d.is_favorite = 0 if d.is_favorite else 1
    db.commit()
    return {"id": id, "is_favourite": int(d.is_favorite)}


def _delete_files(d: Document, db: Session | None = None) -> None:
    """Every file this document owns, and its version rows with them.

    THE VERSIONS ARE NOT OPTIONAL HOUSEKEEPING. Deleting a document used to
    leave document_versions behind, which goes wrong twice over:

      * the version FILES stay on the disk for ever, on a machine whose whole
        job is to hold somebody's photographs and papers; and
      * ids get reused, so the next document to take that id inherits a
        deleted document's history — the old copies are listed under the new
        file, and Restore will happily make one of them current.

    The second is the serious one. It surfaced as a test suite that started
    reporting "a fresh document has no versions: 10", which is exactly what it
    looks like from the inside: paperwork somebody deleted, reappearing inside
    an unrelated file.

    `db` is optional only so the existing callers that had no session to hand
    keep working; every delete path passes one.
    """
    storage.remove(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename)
    storage.remove(storage.DOCUMENTS, d.user_id, storage.THUMB, f"{d.filename}.jpg")
    if db is None:
        return
    for v in (db.query(DocumentVersion)
              .filter(DocumentVersion.user_id == d.user_id,
                      DocumentVersion.document_id == d.id).all()):
        # File first, then the row — the same order _trim_versions uses, and
        # for the same reason: a row without its file is a Restore button that
        # fails, which is worse than a file nothing points at.
        try:
            storage.remove(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, v.filename)
        except Exception:
            pass
        db.delete(v)


#: How long a binned document is kept. The same 30 days the gallery uses, on
#: purpose: two bins in one product that empty on different schedules is a
#: thing nobody can hold in their head, and the one they guess wrong about is
#: the one holding something irreplaceable.
TRASH_RETENTION_DAYS = 30


#: Documents a background pass could not draw, so it does not try them again
#: every minute (a password-protected PDF stays unreadable). Per run: a
#: restart tries them once more, which is cheap and picks up a better renderer.
_thumb_tried: set[int] = set()


def backfill_thumbs(db: Session, limit: int = 12) -> int:
    """Draw first-page thumbnails for documents that have none yet, a few at a
    time. Called every minute by the scheduler, so a library of thousands is
    covered within hours without ever holding the computer up."""
    q = (db.query(Document)
         .filter(Document.has_thumb == 0, Document.is_trashed == 0,
                 Document.ext.in_(sorted(doc_thumbs.DRAWABLE)))
         .order_by(Document.id.desc()))
    if _thumb_tried:
        q = q.filter(Document.id.notin_(list(_thumb_tried)[-5000:]))
    made = 0
    for d in q.limit(limit).all():
        _thumb_tried.add(d.id)
        path = doc_path(d, storage.ORIGINAL)
        if not os.path.exists(path):
            continue
        if _make_thumb(d.user_id, d.filename, (d.ext or "").lower(), path, d.title or ""):
            d.has_thumb = 1
            made += 1
    if made:
        db.commit()
    return made


# How long a half-sent file may sit untouched before it is thrown away. Long,
# because a multi-terabyte upload can be paused for days and still resume; each
# piece that arrives resets the clock.
PARTIAL_IDLE_DAYS = 14


def sweep_partials(db: Session, idle_days: int = PARTIAL_IDLE_DAYS) -> int:
    """Delete half-sent Files uploads nobody has touched for `idle_days`.

    Cancel asks the computer to drop the half-sent copy, but a browser closed
    mid-file never asks, and on Windows a delete that arrives while the last
    piece is still being written fails (an open file cannot be removed). Either
    way the copy would sit in the partial folder for ever, unseen in Storage."""
    import time
    cutoff = time.time() - idle_days * 86400
    done_cutoff = time.time() - 86400
    n = 0
    for (uid,) in db.query(User.id).all():
        base = os.path.dirname(storage.media_dir(storage.DOCUMENTS, uid, storage.ORIGINAL))
        d = os.path.join(base, "partial")
        if not os.path.isdir(d):
            continue
        for name in os.listdir(d):
            f = os.path.join(d, name)
            try:
                age = os.path.getmtime(f)
                if (name.endswith(".part") and age < cutoff) or (name.endswith(".done") and age < done_cutoff):
                    os.remove(f)
                    n += 1
            except OSError:
                pass
    return n


def sweep_trash(db: Session, days: int = TRASH_RETENTION_DAYS) -> int:
    """Permanently delete documents binned longer than `days`, and their files.

    Documents have had a trashed_at column since July 2026 and nothing has ever
    read it, so the bin grew forever. Rows binned before this ran get STAMPED
    and not deleted on the same pass, so shipping it does not empty an existing
    bin on the next restart.

    Folders whose whole subtree is gone are removed too, otherwise the tree
    fills with empty binned folders nobody can see or clear.
    """
    now = ist.now()
    unstamped = (db.query(Document)
                 .filter(Document.is_trashed == 1, Document.trashed_at.is_(None)).all())
    if unstamped:
        for d in unstamped:
            d.trashed_at = now
        db.commit()
        print("[sweep] started the retention clock on %d document(s) already in the bin"
              % len(unstamped))

    cutoff = now - timedelta(days=days)
    due = (db.query(Document)
           .filter(Document.is_trashed == 1, Document.trashed_at.isnot(None),
                   Document.trashed_at < cutoff).all())
    n = 0
    for d in due:
        # Files first, then the row, one document at a time. A failure part way
        # through leaves the remainder still in the bin rather than a half
        # committed batch, and each one is independent of the others.
        try:
            _delete_files(d, db)
        except Exception:
            pass
        db.delete(d)
        n += 1
    folders = (db.query(DocumentFolder)
               .filter(DocumentFolder.is_trashed == 1,
                       DocumentFolder.trashed_at.isnot(None),
                       DocumentFolder.trashed_at < cutoff).all())
    for f in folders:
        db.delete(f)
    if n or folders:
        db.commit()
        print("[sweep] permanently deleted %d document(s) and %d folder(s) binned before %s"
              % (n, len(folders), cutoff.date()))
    return n


@router.delete("/{id}")
def destroy(id: int, user: User = Depends(guard("documents", "delete")), db: Session = Depends(get_db)):
    """Move to the recycle bin. Files stay on disk until the bin is emptied, so a
    mis-tap on an irreplaceable ID scan is recoverable."""
    d = _owned(db, user.id, id)
    d.is_trashed = 1
    d.trashed_at = ist.now()
    db.commit()
    audit(db, user.id, "trash", "document", id, {"label": d.title})
    return {"trashed": id}


@router.post("/{id}/restore")
def restore(id: int, user: User = Depends(guard("documents", "edit")), db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    d.is_trashed = 0
    d.trashed_at = None
    db.commit()
    audit(db, user.id, "restore", "document", id, {"label": d.title})
    return {"item": _present(d)}


@router.delete("/{id}/permanent")
def destroy_permanent(id: int, user: User = Depends(guard("documents", "delete")), db: Session = Depends(get_db)):
    """Irreversible: removes the row and both stored files. Only from the bin."""
    d = _owned(db, user.id, id)
    if not d.is_trashed:
        raise HTTPException(422, "Move the document to the recycle bin first")
    label = d.title
    _delete_files(d, db)
    db.delete(d); db.commit()
    audit(db, user.id, "delete", "document", id, {"label": label})
    return {"deleted": id}


# ---------------------------------------------------------------- where on disk
#
# The owner asked to SEE where their files are, so they can copy them straight
# off the computer. Paths are only ever for the caller's own files. Worth being
# plain about on screen: on disk a file has a coded name (<uuid>.pdf) in one
# flat folder per person; the real names and the folders live in the database,
# which is why "Download all" is the way to get them with their names.

@router.get("/disk-path")
def disk_paths(user: User = Depends(guard("documents", "view"))):
    return {
        "files": storage.media_dir(storage.DOCUMENTS, user.id, storage.ORIGINAL),
        "photos": storage.media_dir(storage.GALLERY, user.id, storage.ORIGINAL),
        "root": storage.PRIVATE_ROOT,
    }


@router.get("/{id}/disk-path")
def doc_disk_path(id: int, user: User = Depends(guard("documents", "view")),
                  db: Session = Depends(get_db)):
    d = _owned(db, user.id, id)
    path = storage.media_path(storage.DOCUMENTS, user.id, storage.ORIGINAL, d.filename)
    return {"path": path, "folder": os.path.dirname(path), "exists": os.path.isfile(path)}
