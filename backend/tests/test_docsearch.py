"""Drive-like document search (17 Dec 2026): ranking, reading Office and text
files, scanned PDFs, byte clipping, re-reading old files, and the endpoints.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_docsearch.py -q
"""
from __future__ import annotations

import io
import os
import zipfile
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import docsearch, indexer, ist, officedoc, storage
from app.models import Document, DocumentFolder, User
from app.security import create_token, hash_password


def _user(db, role="admin"):
    now = ist.now()
    u = User(name="Owner", email="o@example.com", password_hash=hash_password("x" * 12),
             role=role, status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def _doc(db, uid, title, ext="pdf", text="", orig=None, folder=None, fav=0, **kw):
    now = ist.now()
    d = Document(user_id=uid, title=title, ext=ext, filename=f"{title}.{ext}",
                 orig_name=orig or f"{title}.{ext}", mime="application/octet-stream",
                 size_bytes=1, ocr_text=text, ocr_at=now, folder_id=folder,
                 is_favorite=fav, is_trashed=0, created_at=now, updated_at=now, **kw)
    db.add(d)
    db.commit()
    return d


def _titles(db, uid, q, query=None):
    hits, relaxed = docsearch.rank(db, uid, q, query)
    return [h["doc"].title for h in hits], relaxed, hits


# ------------------------------------------------------------------ ranking ---

def test_words_in_any_order_and_typos(db):
    u = _user(db)
    _doc(db, u.id, "Rental agreement 2024")
    _doc(db, u.id, "Car insurance")
    assert _titles(db, u.id, "agreement rental")[0] == ["Rental agreement 2024"]
    assert _titles(db, u.id, "rentl agreemnt")[0] == ["Rental agreement 2024"]
    assert _titles(db, u.id, "insurence")[0] == ["Car insurance"]


def test_title_beats_a_mention_inside_another_file(db):
    u = _user(db)
    _doc(db, u.id, "Monthly report", text="mentions the passport once")
    _doc(db, u.id, "Passport")
    assert _titles(db, u.id, "passport")[0] == ["Passport", "Monthly report"]


def test_file_name_folder_and_type_words(db):
    u = _user(db)
    top = DocumentFolder(user_id=u.id, name="Tax", is_trashed=0,
                         created_at=ist.now(), updated_at=ist.now())
    db.add(top)
    db.commit()
    sub = DocumentFolder(user_id=u.id, name="2024", parent_id=top.id, is_trashed=0,
                         created_at=ist.now(), updated_at=ist.now())
    db.add(sub)
    db.commit()
    _doc(db, u.id, "Scan 001", orig="form16_employer.pdf")
    _doc(db, u.id, "Receipt", folder=sub.id)
    _doc(db, u.id, "Budget", ext="xlsx")
    _doc(db, u.id, "Budget notes", ext="docx")
    names, _, hits = _titles(db, u.id, "form16")
    # "form16" is a synonym of "tax", so the receipt in Tax/2024 comes second.
    assert names[0] == "Scan 001" and hits[0]["why"] == "file name"
    names, _, hits = _titles(db, u.id, "tax receipt")
    assert names == ["Receipt"]
    assert _titles(db, u.id, "budget excel")[0][0] == "Budget"
    assert _titles(db, u.id, "spreadsheet")[0] == ["Budget"]
    assert _titles(db, u.id, "budget word")[0][0] == "Budget notes"


def test_phrase_is_required_and_exclusion_drops(db):
    u = _user(db)
    _doc(db, u.id, "Rental agreement")
    _doc(db, u.id, "Agreement for rental of car")
    _doc(db, u.id, "Amazon invoice")
    _doc(db, u.id, "Flipkart invoice")
    assert _titles(db, u.id, '"rental agreement"')[0] == ["Rental agreement"]
    assert _titles(db, u.id, "invoice -amazon")[0] == ["Flipkart invoice"]


def test_content_match_has_a_snippet_and_repetition_counts(db):
    u = _user(db)
    _doc(db, u.id, "Scan A", text="Lots of words here. Policy number 99812 for the vehicle.")
    _doc(db, u.id, "Scan B", text="vehicle vehicle vehicle vehicle registration")
    _doc(db, u.id, "Scan C", text="a vehicle")
    names, _, hits = _titles(db, u.id, "99812")
    assert names == ["Scan A"]
    assert hits[0]["why"] == "inside the file" and "99812" in hits[0]["snippet"]
    names, _, _ = _titles(db, u.id, "vehicle")
    assert names.index("Scan B") < names.index("Scan C")


def test_relaxed_when_no_file_has_every_word(db):
    u = _user(db)
    _doc(db, u.id, "Electricity bill")
    names, relaxed, _ = _titles(db, u.id, "electricity zebra")
    assert names == ["Electricity bill"] and relaxed


def test_scoped_query_stays_scoped(db):
    u = _user(db)
    _doc(db, u.id, "Plan", ext="xlsx")
    _doc(db, u.id, "Plan", ext="docx")
    base = db.query(Document).filter(Document.user_id == u.id, Document.ext == "xlsx")
    hits, _ = docsearch.rank(db, u.id, "plan", base)
    assert [h["doc"].ext for h in hits] == ["xlsx"]


def test_folders_found_by_name(db):
    u = _user(db)
    db.add(DocumentFolder(user_id=u.id, name="Insurance papers", is_trashed=0,
                          created_at=ist.now(), updated_at=ist.now()))
    db.commit()
    assert [f.name for f in docsearch.rank_folders(db, u.id, "insurence")] == ["Insurance papers"]


# -------------------------------------------------------------- extraction ---

def _zip(parts: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in parts.items():
            z.writestr(k, v)
    return buf.getvalue()


def test_reads_docx_xlsx_and_text(tmp_path):
    import docx
    import openpyxl
    d = docx.Document()
    d.add_paragraph("Lease between landlord and tenant")
    d.save(tmp_path / "a.docx")
    assert "landlord" in officedoc.text_for_search(str(tmp_path / "a.docx"), "docx")

    wb = openpyxl.Workbook()
    wb.active.title = "Groceries"
    wb.active["A1"] = "Basmati rice"
    wb.active["B1"] = 420
    wb.save(tmp_path / "b.xlsx")
    got = officedoc.text_for_search(str(tmp_path / "b.xlsx"), "xlsx")
    assert "Basmati" in got and "Groceries" in got

    (tmp_path / "c.txt").write_text("plain words here", encoding="utf-8")
    assert "plain words" in officedoc.text_for_search(str(tmp_path / "c.txt"), "txt")
    (tmp_path / "d.html").write_text("<p>Hello &amp; welcome</p>", encoding="utf-8")
    assert officedoc.text_for_search(str(tmp_path / "d.html"), "html").strip() == "Hello & welcome"
    # Broken files never raise.
    (tmp_path / "e.docx").write_bytes(b"not a zip")
    assert officedoc.text_for_search(str(tmp_path / "e.docx"), "docx") == ""


def test_clip_is_by_bytes_and_keeps_characters_whole():
    text = "₹" * 40000            # 3 bytes each in UTF-8
    out = officedoc.clip_bytes(text, 1000)
    assert len(out.encode("utf-8")) <= 1000
    out.encode("utf-8")           # no half character


def test_indexer_reads_a_sheet_and_scanned_pdf_falls_back(db, monkeypatch):
    import openpyxl
    u = _user(db)
    d = _doc(db, u.id, "Budget", ext="xlsx", text=None)
    d.ocr_at = None
    db.commit()
    path = storage.media_path(storage.DOCUMENTS, u.id, storage.ORIGINAL, d.filename)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb = openpyxl.Workbook()
    wb.active["A1"] = "School fees"
    wb.save(path)
    assert indexer.index_ocr_doc(db, d) == 1
    assert "School fees" in d.ocr_text

    p = _doc(db, u.id, "Scan", ext="pdf", text=None)
    monkeypatch.setattr(indexer.ocr, "read_pdf", lambda _p: "")
    monkeypatch.setattr(indexer.ocr, "read_pdf_scanned", lambda _p: "scanned words")
    assert indexer.index_ocr_doc(db, p) == 1 and p.ocr_text == "scanned words"


def test_files_read_empty_before_the_upgrade_are_read_again(db):
    u = _user(db)
    old = _doc(db, u.id, "Old sheet", ext="xlsx", text="")
    old.ocr_at = datetime(2026, 12, 1)
    new = _doc(db, u.id, "New sheet", ext="xlsx", text="")
    new.ocr_at = indexer.CONTENT_INDEX_SINCE
    db.commit()
    ids = [d.id for d in indexer._pending_content_docs(db)]
    assert old.id in ids and new.id not in ids


# --------------------------------------------------------------- endpoints ---

def _client(router, u):
    app = FastAPI()
    app.include_router(router)
    return TestClient(app), {"Authorization": f"Bearer {create_token(u)}"}


def test_files_endpoint_ranks_and_explains(db):
    from app.routers import documents
    u = _user(db)
    _doc(db, u.id, "Notes", text="the IFSC code is HDFC0001234")
    _doc(db, u.id, "HDFC statement")
    db.add(DocumentFolder(user_id=u.id, name="HDFC", is_trashed=0,
                          created_at=ist.now(), updated_at=ist.now()))
    db.commit()
    c, h = _client(documents.router, u)
    r = c.get("/api/documents", params={"q": "hdfc"}, headers=h).json()
    assert [i["title"] for i in r["items"]] == ["HDFC statement", "Notes"]
    assert r["items"][1]["why"] == "inside the file" and "HDFC0001234" in r["items"][1]["snippet"]
    assert [f["name"] for f in r["folders"]] == ["HDFC"]
    r = c.get("/api/documents", params={"q": "hdfc", "sort": "name"}, headers=h).json()
    assert [i["title"] for i in r["items"]] == ["HDFC statement", "Notes"]


def test_docs_and_sheets_endpoints_search_contents(db):
    from app.routers import docs, sheets
    u = _user(db)
    _doc(db, u.id, "Untitled document", ext="docx", text="minutes of the society meeting")
    _doc(db, u.id, "Other", ext="docx", text="nothing")
    _doc(db, u.id, "Sheet 1", ext="xlsx", text="electricity units per month")
    c, h = _client(docs.router, u)
    r = c.get("/api/docs", params={"q": "society"}, headers=h).json()
    assert [i["title"] for i in r["items"]] == ["Untitled document"]
    c, h = _client(sheets.router, u)
    r = c.get("/api/sheets", params={"q": "electricity units"}, headers=h).json()
    assert [i["title"] for i in r["items"]] == ["Sheet 1"]
    assert len(c.get("/api/sheets", headers=h).json()["items"]) == 1
