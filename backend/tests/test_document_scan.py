"""POST /api/documents/scan: every page A4, and the scan lands in the folder it
was made in. Also `folder_id` on a plain upload.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_document_scan.py -q
"""
from __future__ import annotations

import io
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app import ist, storage
from app.models import Document, DocumentFolder, User
from app.routers import documents as documents_router
from app.security import create_token, hash_password

A4_PT = (595.28, 841.89)    # 210 x 297 mm in PDF points


def _user(db, email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password("x" * 12),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _client(u):
    app = FastAPI()
    app.include_router(documents_router.router)
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {create_token(u)}"
    return c


def _folder(db, uid, name="Bills") -> DocumentFolder:
    now = ist.now()
    f = DocumentFolder(user_id=uid, name=name, created_at=now, updated_at=now)
    db.add(f)
    db.commit()
    db.refresh(f)
    return f


def _jpeg(w, h, colour=(40, 90, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(buf, format="JPEG")
    return buf.getvalue()


def _pages(sizes):
    return [("files", (f"page{i + 1}.jpg", _jpeg(w, h), "image/jpeg"))
            for i, (w, h) in enumerate(sizes)]


def _media_boxes(pdf: bytes):
    out = []
    for m in re.finditer(rb"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)\s*\]", pdf):
        x0, y0, x1, y1 = (float(v) for v in m.groups())
        out.append((round(x1 - x0, 1), round(y1 - y0, 1)))
    return out


def _stored_pdf(db, item) -> bytes:
    d = db.get(Document, item["id"])
    with open(storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename), "rb") as fh:
        return fh.read()


def _is_a4(box, landscape=False):
    w, h = (A4_PT[1], A4_PT[0]) if landscape else A4_PT
    return abs(box[0] - w) < 1 and abs(box[1] - h) < 1


def test_every_scanned_page_is_a4_whatever_size_it_was_cropped_to(db):
    u = _user(db)
    # Three portrait crops of different sizes, as a scanner returns them.
    r = _client(u).post("/api/documents/scan", data={"title": "Agreement"},
                        files=_pages([(1200, 1700), (980, 1500), (2480, 3508)]))
    assert r.status_code == 200, r.text
    boxes = _media_boxes(_stored_pdf(db, r.json()["item"]))
    assert len(boxes) == 3
    assert all(_is_a4(b) for b in boxes), boxes
    assert r.json()["item"]["pages"] == 3


def test_a_landscape_page_is_a4_turned_sideways(db):
    u = _user(db)
    r = _client(u).post("/api/documents/scan", data={"title": "Card"},
                        files=_pages([(1200, 1700), (1700, 1000)]))
    assert r.status_code == 200, r.text
    boxes = _media_boxes(_stored_pdf(db, r.json()["item"]))
    assert _is_a4(boxes[0]) and _is_a4(boxes[1], landscape=True), boxes


def test_a4_page_keeps_the_shape_and_centres_it_on_white():
    # A tall narrow receipt: fills the height, white either side, not stretched.
    sheet = documents_router.a4_page(Image.new("RGB", (400, 2000), (0, 0, 0)))
    assert sheet.size == documents_router._A4_PX
    assert sheet.getpixel((5, sheet.height // 2)) == (255, 255, 255)
    assert sheet.getpixel((sheet.width // 2, sheet.height // 2)) == (0, 0, 0)
    assert sheet.getpixel((sheet.width // 2, 2)) == (0, 0, 0)
    # A small photo is scaled up to the sheet, never left postage-stamp sized.
    small = documents_router.a4_page(Image.new("RGB", (210, 297), (0, 0, 0)))
    assert small.getpixel((3, 3)) == (0, 0, 0)


def test_a_scan_made_inside_a_folder_is_filed_in_it(db):
    u = _user(db)
    f = _folder(db, u.id)
    r = _client(u).post("/api/documents/scan", data={"title": "Bill", "folder_id": str(f.id)},
                        files=_pages([(800, 1100)]))
    assert r.status_code == 200, r.text
    assert r.json()["item"]["folder_id"] == f.id
    assert db.get(Document, r.json()["item"]["id"]).folder_id == f.id


def test_no_folder_means_the_top_level(db):
    u = _user(db)
    for v in ("", "0"):
        r = _client(u).post("/api/documents/scan", data={"title": "x", "folder_id": v},
                            files=_pages([(800, 1100)]))
        assert r.status_code == 200, r.text
        assert r.json()["item"]["folder_id"] is None


def test_someone_elses_folder_is_refused_and_nothing_is_saved(db):
    u, other = _user(db), _user(db, email="other@example.com")
    theirs = _folder(db, other.id)
    r = _client(u).post("/api/documents/scan", data={"title": "x", "folder_id": str(theirs.id)},
                        files=_pages([(800, 1100)]))
    assert r.status_code == 404
    assert db.query(Document).count() == 0


def test_a_plain_upload_can_go_straight_into_a_folder(db):
    u = _user(db)
    f = _folder(db, u.id)
    r = _client(u).post("/api/documents", data={"title": "Photo", "folder_id": str(f.id)},
                        files={"file": ("photo.jpg", _jpeg(600, 800), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["item"]["folder_id"] == f.id
