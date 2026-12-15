"""Thumbnails for documents that are not pictures: PDF, Word, Excel,
PowerPoint, text and CSV.

WHY. A folder of forty ID scans that all show the same red "PDF" icon has to be
opened one by one to find the right one. Every file manager people know —
Drive, Windows, the iPhone's Files — shows the first page instead, and that is
what the eye looks for.

HOW, per type:
  * PDF: page one drawn by PDFium (pypdfium2), the engine inside Chrome.
    Apache/BSD licensed — PyMuPDF was the other candidate and is AGPL, which a
    product that is sold cannot ship.
  * Word / Excel / PowerPoint: the preview picture Office saves inside the file
    (docProps/thumbnail.jpeg) when there is one. Otherwise a page is DRAWN from
    the file's own text and cells, read by officedoc.py. That is a likeness,
    not a rendering — real layout would need LibreOffice, which officedoc.py
    explains this product does not ship — but the heading, the first lines and
    the shape of a table are what tell one letter or sheet from the next.
  * Text and CSV: drawn the same way.

THE PICTURE. 480x360 (the 4:3 of the web tile), the whole first page on a light
backdrop rather than its top cropped off, because an ID card may sit anywhere
on a scanned page. A small coloured tag says the type (PDF red, Word blue,
Excel green, PowerPoint orange), kept clear of the corners the apps draw on and
inside the square the phone's list crops to.

Everything here is best-effort: a file that cannot be drawn (password, damage,
the old binary .doc/.xls) simply keeps its icon. Nothing raises.
"""
from __future__ import annotations

import csv
import io
import threading
import zipfile

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 480, 360
BACKDROP = (238, 241, 245)
INK = (30, 41, 59)
SOFT = (100, 116, 139)
RULE = (203, 213, 225)

TAGS = {
    "pdf": ("PDF", (220, 38, 38)),
    "doc": ("DOC", (37, 99, 235)), "docx": ("DOCX", (37, 99, 235)),
    "xls": ("XLS", (22, 163, 74)), "xlsx": ("XLSX", (22, 163, 74)), "csv": ("CSV", (22, 163, 74)),
    "ppt": ("PPT", (234, 88, 12)), "pptx": ("PPTX", (234, 88, 12)),
    "txt": ("TXT", (100, 116, 139)), "md": ("MD", (100, 116, 139)),
}
#: What this module can draw. Anything else keeps its icon.
DRAWABLE = {"pdf", "docx", "xlsx", "pptx", "txt", "md", "csv"}

_pdf_lock = threading.Lock()      # PDFium is not thread-safe
_fonts: dict[tuple[int, bool], ImageFont.ImageFont] = {}


def _font(size: int, bold: bool = False):
    key = (size, bold)
    if key not in _fonts:
        names = (["arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"] if bold
                 else ["arial.ttf", "Arial.ttf", "DejaVuSans.ttf"])
        names += ["/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf"]
        f = None
        for n in names:
            try:
                f = ImageFont.truetype(n, size)
                break
            except OSError:
                continue
        _fonts[key] = f or ImageFont.load_default(size=size)
    return _fonts[key]


def _fit(text: str, font, width: int) -> str:
    """`text` cut with an ellipsis to fit `width` pixels.

    A halving search over a capped string. The first version dropped one
    character at a time and measured again, which is quadratic: a single
    64 KB "word" (a pasted link, base64, or a binary file named .txt) kept a
    CPU core and Python's lock busy for minutes and slowed the whole server
    to a crawl, uploads included. Nothing wider than a page needs measuring."""
    text = text[:300]
    if font.getlength(text) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.getlength(text[:mid] + "…") <= width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + "…"


def _wrap(text: str, font, width: int, max_lines: int) -> list[str]:
    out: list[str] = []
    line = ""
    # A page shows a few hundred characters at most; never wrap more than that.
    for word in text[:max_lines * 200].split():
        trial = f"{line} {word}".strip()
        if font.getlength(trial) <= width:
            line = trial
            continue
        if line:
            out.append(line)
            if len(out) >= max_lines:
                return out
        line = _fit(word, font, width)
    if line and len(out) < max_lines:
        out.append(line)
    return out


def _canvas() -> Image.Image:
    return Image.new("RGB", (W, H), BACKDROP)


def _place(base: Image.Image, page: Image.Image) -> tuple[int, int, int, int]:
    """Fit `page` inside the tile with a margin and a soft shadow; returns its box."""
    page = page.convert("RGB")
    page.thumbnail((W - 40, H - 28), Image.LANCZOS)
    x = (W - page.width) // 2
    y = (H - page.height) // 2
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).rectangle((x + 2, y + 3, x + page.width + 2, y + page.height + 3), fill=70)
    base.paste((148, 163, 184), (0, 0), shadow.filter(ImageFilter.GaussianBlur(4)))
    base.paste(page, (x, y))
    return x, y, x + page.width, y + page.height


def _tag(base: Image.Image, ext: str) -> None:
    label, colour = TAGS.get(ext, (ext.upper()[:4], SOFT))
    f = _font(15, True)
    tw = int(f.getlength(label))
    pad_x, h = 8, 24
    # Right inset of 64px keeps it inside the centred square a phone list crops to.
    x1 = W - 64
    x0 = x1 - tw - 2 * pad_x
    y1 = H - 12
    y0 = y1 - h
    d = ImageDraw.Draw(base)
    d.rounded_rectangle((x0, y0, x1, y1), radius=6, fill=colour)
    d.text(((x0 + x1) // 2, (y0 + y1) // 2), label, font=f, fill=(255, 255, 255), anchor="mm")


# ---- page sources ---------------------------------------------------------

def _locked_page() -> Image.Image:
    """For a PDF that needs a password: a page that says so, with a padlock.
    More use than the plain icon — it answers "why will this not open"."""
    pw, ph = 470, 664
    page = Image.new("RGB", (pw, ph), (255, 255, 255))
    d = ImageDraw.Draw(page)
    cx, cy = pw // 2, ph // 2 - 40
    d.rounded_rectangle((cx - 70, cy - 10, cx + 70, cy + 100), radius=16, fill=(100, 116, 139))
    d.arc((cx - 48, cy - 80, cx + 48, cy + 20), start=180, end=360, fill=(100, 116, 139), width=18)
    d.rectangle((cx - 48 - 9, cy - 32, cx - 48 + 9, cy - 8), fill=(100, 116, 139))
    d.rectangle((cx + 48 - 9, cy - 32, cx + 48 + 9, cy - 8), fill=(100, 116, 139))
    d.ellipse((cx - 14, cy + 30, cx + 14, cy + 58), fill=(255, 255, 255))
    d.text((cx, cy + 150), "Password protected", font=_font(34, True), fill=INK, anchor="mt")
    return page


def _pdf_page(path: str) -> Image.Image | None:
    import pypdfium2 as pdfium
    with _pdf_lock:
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as e:
            if "password" in str(e).lower():
                return _locked_page()
            raise
        try:
            if len(pdf) < 1:
                return None
            page = pdf[0]
            try:
                w, h = page.get_size()
                # Drawn at about twice the size it is shown, then scaled down:
                # sharper text than drawing at the final size.
                scale = min(2.0 * (W - 40) / max(w, 1), 2.0 * (H - 28) / max(h, 1))
                return page.render(scale=max(scale, 0.1)).to_pil().convert("RGB")
            finally:
                page.close()
        finally:
            pdf.close()


def _embedded_preview(path: str) -> Image.Image | None:
    """The picture Office saved inside the file, if it saved one we can read."""
    try:
        with zipfile.ZipFile(path) as z:
            for name in ("docProps/thumbnail.jpeg", "docProps/thumbnail.jpg", "docProps/thumbnail.png"):
                try:
                    info = z.getinfo(name)
                except KeyError:
                    continue
                if info.file_size > 5 * 1024 * 1024:
                    return None
                im = Image.open(io.BytesIO(z.read(info)))
                im.load()
                return im.convert("RGB") if min(im.size) >= 64 else None
    except (zipfile.BadZipFile, OSError, ValueError):
        return None
    return None


def _text_page(title: str, lines: list[str]) -> Image.Image:
    """A portrait page with a heading and body text, about A4 in shape."""
    pw, ph = 470, 664
    page = Image.new("RGB", (pw, ph), (255, 255, 255))
    d = ImageDraw.Draw(page)
    m = 40
    y = m
    tf, bf = _font(30, True), _font(19)
    for ln in _wrap(title, tf, pw - 2 * m, 2):
        d.text((m, y), ln, font=tf, fill=INK)
        y += 38
    y += 14
    for para in lines:
        if y > ph - m - 24:
            break
        if not para.strip():
            y += 12
            continue
        for ln in _wrap(para, bf, pw - 2 * m, 6):
            if y > ph - m - 24:
                break
            d.text((m, y), ln, font=bf, fill=SOFT)
            y += 27
        y += 8
    return page


def _sheet_page(rows: list[list[str]]) -> Image.Image:
    """A landscape grid of the first rows and columns, header row shaded."""
    pw, ph = 880, 620
    page = Image.new("RGB", (pw, ph), (255, 255, 255))
    d = ImageDraw.Draw(page)
    rows = [r for r in rows if any((c or "").strip() for c in r)][:18]
    ncols = min(max((len(r) for r in rows), default=1), 6)
    rh = 34
    hf, bf = _font(19, True), _font(18)
    # Column widths from the content, so a name column is wider than a number one.
    want = [40] * ncols
    for ri, r in enumerate(rows[:12]):
        f = hf if ri == 0 else bf
        for i in range(min(ncols, len(r))):
            want[i] = max(want[i], min(260, int(f.getlength(str(r[i]))) + 22))
    # Stretched (up to double) or squeezed to the page width, so the table
    # fills the sheet the way a real one does instead of hugging the left.
    scale = min(2.0, (pw - 2) / sum(want))
    widths = [int(w * scale) for w in want]
    d.rectangle((0, 0, pw - 1, rh), fill=(220, 252, 231))
    y = 0
    for ri, r in enumerate(rows):
        if y + rh > ph:
            break
        x = 0
        for ci in range(ncols):
            cell = str(r[ci]) if ci < len(r) else ""
            f = hf if ri == 0 else bf
            d.text((x + 8, y + rh // 2), _fit(cell, f, widths[ci] - 14), font=f,
                   fill=INK if ri == 0 else SOFT, anchor="lm")
            x += widths[ci]
            d.line((x, 0, x, ph), fill=RULE)
        y += rh
        d.line((0, y, pw, y), fill=RULE)
    while y + rh <= ph:          # empty grid below, so it reads as a sheet
        y += rh
        d.line((0, y, pw, y), fill=RULE)
    return page


def _slide_page(slides: list[list[str]]) -> Image.Image:
    pw, ph = 880, 495
    page = Image.new("RGB", (pw, ph), (255, 255, 255))
    d = ImageDraw.Draw(page)
    d.rectangle((0, 0, pw, 14), fill=(234, 88, 12))
    lines = next((s for s in slides if s), [])
    title = lines[0] if lines else ""
    y = 130 if len(lines) > 1 else ph // 2 - 30
    for ln in _wrap(title, _font(44, True), pw - 120, 2):
        d.text((pw // 2, y), ln, font=_font(44, True), fill=INK, anchor="mt")
        y += 56
    y += 20
    for extra in lines[1:4]:
        for ln in _wrap(extra, _font(26), pw - 160, 1):
            d.text((pw // 2, y), ln, font=_font(26), fill=SOFT, anchor="mt")
            y += 38
    return page


def _office_page(path: str, ext: str, title: str) -> Image.Image | None:
    from . import officedoc
    pic = _embedded_preview(path)
    if pic is not None:
        return pic
    try:
        info = officedoc.read(path, ext)
    except officedoc.OfficeError:
        return None
    if info["kind"] == "doc":
        paras = info.get("paragraphs") or []
        head = next((p for p in paras if p.strip()), "") or title
        rest = paras[paras.index(head) + 1:] if head in paras else paras
        return _text_page(head, rest)
    if info["kind"] == "sheet":
        return _sheet_page(info.get("rows") or [])
    return _slide_page(info.get("slides") or [])


def _plain_page(path: str, ext: str, title: str) -> Image.Image | None:
    with open(path, "rb") as fh:
        raw = fh.read(64 * 1024)
    # UTF-16 only with its BOM: without one, any even run of bytes "decodes"
    # as UTF-16 into printable CJK, so a binary file passed as text. Otherwise
    # a NUL byte means binary.
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encs = ("utf-16",)
    elif b"\x00" in raw[:4096]:
        return None
    else:
        encs = ("utf-8-sig", "latin-1")
    for enc in encs:
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        return None
    # Not really text (a binary file with a .txt name): keep the icon rather
    # than draw a page of noise.
    sample = text[:4096]
    if "\x00" in sample or sum(c.isprintable() or c in "\r\n\t" for c in sample) < 0.9 * max(1, len(sample)):
        return None
    if ext == "csv":
        rows = list(csv.reader(io.StringIO(text)))[:20]
        return _sheet_page(rows) if rows else None
    lines = text.splitlines()
    head = next((ln for ln in lines if ln.strip()), title).strip().lstrip("#").strip()
    rest = lines[lines.index(next((ln for ln in lines if ln.strip()), "")) + 1:] if lines else []
    return _text_page(head or title, rest[:60])


def _cell_text(c) -> str:
    """A cell as Excel would show it, roughly: dates as dates, whole numbers
    without ".0", large numbers with separators, booleans as words."""
    import datetime as _dt
    v = c.value
    if v is None:
        return ""
    if isinstance(v, _dt.datetime):
        return v.strftime("%H:%M") if v.date() == _dt.date(1899, 12, 30) else v.strftime("%d-%m-%Y")
    if isinstance(v, _dt.date):
        return v.strftime("%d-%m-%Y")
    if isinstance(v, _dt.time):
        return v.strftime("%H:%M")
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        fmt = (getattr(c, "number_format", "") or "").lower()
        if "%" in fmt:
            return f"{v * 100:.0f}%"
        if float(v).is_integer():
            n = int(v)
            return f"{n:,}" if abs(n) >= 10000 or "," in fmt else str(n)
        return f"{v:,.2f}"
    return str(v)


def _xlsx_rows(path: str) -> list[list[str]]:
    """The first rows of the first visible sheet, with cached formula results."""
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = next((s for s in wb.worksheets if getattr(s, "sheet_state", "visible") == "visible"), wb.active)
        rows = []
        for r in ws.iter_rows(max_row=40, max_col=10):
            rows.append([_cell_text(c) for c in r])
            if len(rows) >= 20 and sum(1 for x in rows if any(x)) >= 18:
                break
        return rows
    finally:
        wb.close()


def sheet_card(path: str, ext: str) -> bytes | None:
    """The bare cell grid of a spreadsheet's first rows, for a Sheets card.

    Unlike render() there is no backdrop, shadow or type tag, and a picture
    Excel embedded is ignored: the card shows what the cells say now."""
    ext = (ext or "").lower()
    try:
        if ext in ("xlsx", "xlsm"):
            rows = _xlsx_rows(path)
        elif ext in ("csv", "tsv"):
            with open(path, "rb") as fh:
                text = fh.read(64 * 1024).decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text), delimiter="\t" if ext == "tsv" else ","))[:20]
        else:
            return None
        page = _sheet_page(rows).resize((440, 310), Image.LANCZOS)
        out = io.BytesIO()
        page.save(out, format="JPEG", quality=84)
        return out.getvalue()
    except Exception as e:  # best-effort: the card falls back to its type badge
        print(f"[doc-thumb] no sheet card for a {ext}: {type(e).__name__}: {e}")
        return None


def doc_card(path: str) -> bytes | None:
    """The first page of a .docx as plain text on white, for a Docs card."""
    try:
        from . import docfile
        with open(path, "rb") as fh:
            tree, _meta = docfile.read_docx(fh.read())
        head, rest = docfile.plain_lines(tree, 60)
        page = _text_page(head or " ", rest)
        page = page.resize((376, 531), Image.LANCZOS)
        out = io.BytesIO()
        page.save(out, format="JPEG", quality=84)
        return out.getvalue()
    except Exception as e:
        print(f"[doc-thumb] no doc card: {type(e).__name__}: {e}")
        return None


def render(path: str, ext: str, title: str = "") -> bytes | None:
    """A 480x360 JPEG for this document, or None to keep the icon."""
    ext = (ext or "").lower()
    if ext not in DRAWABLE:
        return None
    try:
        if ext == "pdf":
            page = _pdf_page(path)
        elif ext in ("docx", "xlsx", "pptx"):
            page = _office_page(path, ext, title)
        else:
            page = _plain_page(path, ext, title)
        if page is None:
            return None
        base = _canvas()
        _place(base, page)
        _tag(base, ext)
        out = io.BytesIO()
        base.save(out, format="JPEG", quality=82)
        return out.getvalue()
    except Exception as e:  # best-effort by design: the icon is the fallback
        print(f"[doc-thumb] could not draw a {ext}: {type(e).__name__}: {e}")
        return None
