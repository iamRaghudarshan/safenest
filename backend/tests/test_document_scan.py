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


def test_a_landscape_page_is_the_same_portrait_a4_sheet(db):
    # One page size per file: a landscape scan is laid across the portrait
    # sheet, never given a sideways sheet of its own.
    u = _user(db)
    r = _client(u).post("/api/documents/scan", data={"title": "Card"},
                        files=_pages([(1200, 1700), (1700, 1000), (3000, 900), (500, 2600)]))
    assert r.status_code == 200, r.text
    boxes = _media_boxes(_stored_pdf(db, r.json()["item"]))
    assert len(boxes) == 4 and len(set(boxes)) == 1, boxes
    assert _is_a4(boxes[0]), boxes


def test_landscape_content_is_laid_across_the_sheet_not_rotated():
    sheet = documents_router.a4_page(Image.new("RGB", (1700, 1000), (0, 0, 0)))
    assert sheet.size == documents_router._A4_PX
    # Full width, white above and below.
    assert sheet.getpixel((3, sheet.height // 2)) == (0, 0, 0)
    assert sheet.getpixel((sheet.width // 2, 5)) == (255, 255, 255)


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


# --- auto clean-up --------------------------------------------------------

def _photographed_page():
    """White paper, black text, a yellow lamp, a dim corner and a hand shadow."""
    import numpy as np
    from PIL import ImageDraw, ImageFilter
    w, h = 1240, 1754
    img = Image.new("RGB", (w, h), (255, 255, 255))
    d = ImageDraw.Draw(img)
    for i in range(30):
        d.rectangle((90, 220 + i * 48, 1100, 236 + i * 48), fill=(25, 25, 25))   # lines of "text"
    d.ellipse((900, 1450, 1120, 1650), outline=(30, 60, 200), width=10)          # blue stamp
    clean = np.asarray(img)
    arr = clean.astype(np.float32)
    yy, xx = np.mgrid[0:h, 0:w]
    light = 0.95 - 0.45 * np.clip((xx / w * 0.7 + yy / h * 0.6) - 0.4, 0, 1)
    shadow = np.where((xx > 700) & (yy < 700), 0.65, 1.0)
    tint = np.array([1.0, 0.93, 0.75])
    photo = np.clip(arr * light[..., None] * shadow[..., None] * tint, 0, 255).astype(np.uint8)
    return clean, Image.fromarray(photo).filter(ImageFilter.GaussianBlur(1.1))


def test_cleanup_makes_the_paper_evenly_white_and_neutral():
    import numpy as np
    clean, photo = _photographed_page()
    out = np.asarray(documents_router.enhance_page(photo)).astype(int)
    before = np.asarray(photo).astype(int)
    paper = clean.min(axis=2) > 250
    assert before[paper].mean() < 190                     # dim and shadowed
    assert out[paper].mean() > 245                        # white
    assert np.percentile(out[paper].mean(axis=1), 10) > 225   # evenly: even the darkest corner
    cast = (out[paper][:, 2] - out[paper][:, 0]).mean()
    assert abs(cast) < 6                                  # yellow lamp gone


def test_cleanup_makes_text_black_and_keeps_coloured_ink():
    import numpy as np
    clean, photo = _photographed_page()
    out = np.asarray(documents_router.enhance_page(photo)).astype(int)
    before = np.asarray(photo).astype(int)
    ink = clean.max(axis=2) < 60
    assert out[ink].mean() < before[ink].mean() and out[ink].mean() < 20   # near-black
    stamp = (clean[..., 2] > 150) & (clean[..., 0] < 60)
    r, g, b = out[stamp].mean(axis=0)
    assert b > r + 25                                     # still blue, not grey


def test_cleanup_never_costs_the_page(monkeypatch):
    # A blank page has no ink: stays white, does not turn to noise.
    import numpy as np
    blank = Image.new("RGB", (800, 1100), (236, 232, 220))
    out = np.asarray(documents_router.enhance_page(blank)).astype(int)
    assert out.mean() > 245 and out.std() < 4
    # Anything going wrong inside returns the page as it was.
    import cv2
    monkeypatch.setattr(cv2, "cvtColor", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    src = Image.new("RGB", (50, 60), (10, 20, 30))
    assert documents_router.enhance_page(src).getpixel((0, 0)) == (10, 20, 30)


def test_scan_cleans_up_only_when_asked(db):
    import numpy as np
    u = _user(db)
    _, photo = _photographed_page()
    buf = io.BytesIO()
    photo.save(buf, format="JPEG", quality=90)
    files = [("files", ("p.jpg", buf.getvalue(), "image/jpeg"))]
    c = _client(u)
    plain = c.post("/api/documents/scan", data={"title": "a"}, files=files).json()["item"]
    clean = c.post("/api/documents/scan", data={"title": "b", "enhance": "1"}, files=files).json()["item"]
    # The thumbnail is the first page: brighter paper when cleaned up.
    def thumb_mean(item):
        d = db.get(Document, item["id"])
        p = storage.media_path(storage.DOCUMENTS, d.user_id, storage.THUMB, f"{d.filename}.jpg")
        return np.asarray(Image.open(p).convert("L")).mean()
    assert thumb_mean(clean) > thumb_mean(plain) + 20


def test_an_image_upload_can_be_cleaned_up_too(db):
    u = _user(db)
    _, photo = _photographed_page()
    buf = io.BytesIO()
    photo.save(buf, format="PNG")
    r = _client(u).post("/api/documents", data={"title": "Page", "enhance": "1"},
                        files={"file": ("page.png", buf.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    item = r.json()["item"]
    d = db.get(Document, item["id"])
    assert d.ext == "jpg" and d.mime == "image/jpeg"
    with open(storage.media_path(storage.DOCUMENTS, d.user_id, storage.ORIGINAL, d.filename), "rb") as fh:
        assert fh.read(3) == bytes([0xFF, 0xD8, 0xFF])   # really a JPEG now


def _id_card():
    from PIL import ImageDraw
    card = Image.new("RGB", (1700, 1070), (170, 205, 235))
    d = ImageDraw.Draw(card)
    d.rectangle((0, 0, 1700, 180), fill=(20, 70, 150))          # blue band
    d.rectangle((80, 260, 480, 760), fill=(150, 110, 90))       # face photo
    for i in range(6):
        d.rectangle((560, 300 + i * 70, 1500, 330 + i * 70), fill=(60, 60, 70))
    return card


def test_a_colourful_card_keeps_its_colours_and_its_photo():
    # Found on the first real check: a flat-coloured area was divided by
    # itself and came out WHITE. A card is now recognised and only sharpened.
    card = _id_card()
    out = documents_router.enhance_page(card)
    bg0, bg1 = card.getpixel((1000, 900)), out.getpixel((1000, 900))
    assert all(abs(a - b) <= 10 for a, b in zip(bg0, bg1)), (bg0, bg1)   # still pale blue
    p0, p1 = card.getpixel((200, 500)), out.getpixel((200, 500))
    assert p1[0] > p1[2] + 40 and sum(p1) < sum(p0)                     # photo still brown, not white
    t0, t1 = card.getpixel((800, 315)), out.getpixel((800, 315))
    assert sum(t1) < sum(t0) - 60                                        # text darker
    band = out.getpixel((800, 90))
    assert band[2] > band[0] + 60                                        # band still blue


def test_a_photo_on_a_paper_page_is_kept_not_erased():
    import numpy as np
    from PIL import ImageDraw
    doc = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(doc)
    for i in range(20):
        d.rectangle((90, 700 + i * 48, 1100, 714 + i * 48), fill=(25, 25, 25))
    yy, xx = np.mgrid[0:360, 0:300]
    face = np.clip(90 + 60 * np.sin(xx / 40) + 40 * np.cos(yy / 50), 0, 255).astype(np.uint8)
    doc.paste(Image.fromarray(np.stack([face] * 3, axis=-1)), (90, 200))
    out = np.asarray(documents_router.enhance_page(doc)).astype(int)[200:560, 90:390]
    assert out.mean() < 215                       # not washed to white
    assert out.std() > face.std() * 0.8           # its detail is still there
