"""ocr.read_pdf on REAL PDFs.

Every other test hands the app a few bytes that start with %PDF, or replaces
read_pdf outright, so nothing ran the one function that uses pypdf. That let a
major pypdf upgrade (6 -> 7, 25 December 2026, for CVE-2026-150312) pass the
whole suite without proving anything. These build real PDFs with a text layer
by hand (no other library) and read them through the app's own function.
"""
import io

import pytest

pypdf = pytest.importorskip("pypdf")

from app import ocr  # noqa: E402


def text_pdf(pages: list[str]) -> bytes:
    """A minimal, valid PDF with one line of Helvetica text per page."""
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    pages_id = len(objs) + 1 + 2 * len(pages)       # after every page and its stream
    kids = []
    for line in pages:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 14 Tf 40 700 Td ({safe}) Tj ET".encode("latin-1")
        content = add(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        kids.append(add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] "
                        b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                        % (pages_id, font, content)))
    got = add(b"<< /Type /Pages /Count %d /Kids [%s] >>"
              % (len(kids), b" ".join(b"%d 0 R" % k for k in kids)))
    assert got == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % n + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n" % (len(objs) + 1))
    out.write(b"0000000000 65535 f \n")
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
              % (len(objs) + 1, catalog, xref))
    return out.getvalue()


LINE = "Invoice 12345 for Priya Sharma"


@pytest.fixture
def one(tmp_path):
    f = tmp_path / "one.pdf"
    f.write_bytes(text_pdf([LINE]))
    return f


def _encrypted(src, dst, user_password: str):
    w = pypdf.PdfWriter()
    for p in pypdf.PdfReader(str(src)).pages:
        w.add_page(p)
    w.encrypt(user_password=user_password, owner_password="owner-secret")
    with open(dst, "wb") as fh:
        w.write(fh)
    return dst


def test_the_library_is_found():
    assert ocr.pdf_available() is True


def test_one_page_of_text(one):
    assert ocr.read_pdf(str(one)) == LINE


def test_pages_come_back_in_order(tmp_path):
    f = tmp_path / "three.pdf"
    f.write_bytes(text_pdf(["First page", "Second (page) two", "Third page 2026"]))
    lines = [x.strip() for x in ocr.read_pdf(str(f)).splitlines() if x.strip()]
    assert lines == ["First page", "Second (page) two", "Third page 2026"]


def test_reading_stops_at_the_page_limit(tmp_path):
    f = tmp_path / "many.pdf"
    f.write_bytes(text_pdf([f"Page number {n}" for n in range(1, ocr.PDF_MAX_PAGES + 6)]))
    text = ocr.read_pdf(str(f))
    assert f"Page number {ocr.PDF_MAX_PAGES}" in text
    assert f"Page number {ocr.PDF_MAX_PAGES + 1}" not in text


def test_the_text_kept_is_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "PDF_MAX_CHARS", 25)
    f = tmp_path / "long.pdf"
    f.write_bytes(text_pdf(["0123456789 " * 4, "abcdefghij " * 4]))
    assert len(ocr.read_pdf(str(f))) <= 25


def test_a_pdf_locked_with_an_empty_password_is_read(one, tmp_path):
    """What "encrypted" usually means: a permissions flag, not a secret."""
    f = _encrypted(one, tmp_path / "flagged.pdf", "")
    assert pypdf.PdfReader(str(f)).is_encrypted
    assert ocr.read_pdf(str(f)) == LINE


def test_a_pdf_locked_with_a_real_password_gives_nothing(one, tmp_path):
    f = _encrypted(one, tmp_path / "locked.pdf", "a real password")
    assert ocr.read_pdf(str(f)) == ""


@pytest.mark.parametrize("name, body", [
    ("rubbish", b"%PDF-1.4 this is not a pdf at all"),
    ("empty", b""),
    ("not a pdf", b"hello"),
])
def test_a_damaged_file_gives_nothing_and_never_raises(tmp_path, name, body):
    f = tmp_path / f"{name}.pdf"
    f.write_bytes(body)
    assert ocr.read_pdf(str(f)) == ""


def test_a_cut_off_file_gives_nothing(one, tmp_path):
    f = tmp_path / "cut.pdf"
    f.write_bytes(one.read_bytes()[:120])
    assert ocr.read_pdf(str(f)) == ""


def test_a_missing_file_gives_nothing(tmp_path):
    assert ocr.read_pdf(str(tmp_path / "nope.pdf")) == ""


def test_a_page_with_no_text_gives_nothing(tmp_path):
    f = tmp_path / "blank.pdf"
    w = pypdf.PdfWriter()
    w.add_blank_page(200, 200)
    with open(f, "wb") as fh:
        w.write(fh)
    assert ocr.read_pdf(str(f)) == ""
