"""Read what is inside a .docx, .xlsx or .pptx — with no converter installed.

WHY THIS EXISTS RATHER THAN LIBREOFFICE. The obvious way to preview an Office
file is to render it, which means shipping LibreOffice or calling a conversion
service. The first adds hundreds of megabytes to a build that currently ships
about 450, on a machine somebody keeps in their house; the second sends the
household's paperwork to a third party, which is the one thing this product
promises never to do.

So this does not render anything. It reads the CONTENT — paragraphs, cells,
slide text — because the question somebody actually has in front of a file
list is "which letter is this?", and the first twenty lines answer it. What it
cannot show is layout, images and formatting, and the screen says so rather
than pretending the plain text is the document.

HOW IT WORKS. Every modern Office file is a ZIP of XML. `zipfile` and
`xml.etree` are both standard library, so the whole feature costs nothing to
install and cannot fail because a binary is missing.

WHAT IT REFUSES. A zip bomb is a real file shape, not a hypothetical: a few
kilobytes can expand to gigabytes, and a preview that decompresses whatever it
is given hands anyone who can upload a document a way to exhaust the machine.
Every part is size-checked before it is read.
"""
from __future__ import annotations

import re
import zipfile
from xml.etree import ElementTree as ET

try:                                    # preferred: the maintained hardening
    from defusedxml import ElementTree as _DefusedET
    from defusedxml.common import DefusedXmlException as _Defused
except ImportError:                     # pragma: no cover - depends on install
    _DefusedET = None

    class _Defused(ValueError):
        pass


class UnsafeXml(ValueError):
    """An uploaded XML part that declares a DTD or entities.

    OOXML never needs either. A DOCTYPE in an uploaded document is an attack —
    entity expansion ("billion laughs") to exhaust memory, or an external entity
    pointing at a local file or URL — not a dialect to be accommodated.
    """


def _refuse_dtd(*_args, **_kwargs):
    raise UnsafeXml("XML declares a DTD or entity")


def safe_fromstring(raw: bytes | str):
    """ElementTree.fromstring for UNTRUSTED XML: no DTD, no entities, ever.

    Uses defusedxml when installed (forbid_dtd on, entities and external
    references refused). Without it, the same refusals are made by hooking the
    expat parser directly — the check is on the PARSER, not a substring test on
    the bytes, so a UTF-16 document (where "<!DOCTYPE" is not those bytes)
    cannot slip past it. Raises UnsafeXml, or ET.ParseError for broken XML.
    """
    if _DefusedET is not None:
        try:
            return _DefusedET.fromstring(raw, forbid_dtd=True, forbid_entities=True,
                                         forbid_external=True)
        except _Defused as exc:
            raise UnsafeXml(str(exc)) from None
    # The C-accelerated ET.XMLParser does not expose its expat object, so the
    # refusals run as a first pass through a bare expat parser (which detects
    # the encoding exactly as ElementTree will), then the tree is built.
    from xml.parsers import expat as _expat
    scan = _expat.ParserCreate()
    scan.StartDoctypeDeclHandler = _refuse_dtd
    scan.EntityDeclHandler = _refuse_dtd
    scan.UnparsedEntityDeclHandler = _refuse_dtd
    scan.ExternalEntityRefHandler = _refuse_dtd
    try:
        scan.Parse(raw if isinstance(raw, bytes) else raw.encode("utf-8"), True)
    except _expat.ExpatError as exc:
        raise ET.ParseError(str(exc)) from None
    return ET.fromstring(raw)

#: Namespaces, by the prefix each format uses. Written out rather than read
#: from the file because they have been stable since 2007 and a missing
#: namespace declaration should fail the parse, not silently match nothing.
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

EXT = {"docx": "doc", "xlsx": "sheet", "pptx": "slides"}

#: Caps. Each is the point past which more content stops answering "which
#: file is this?" and starts being a way to spend the machine's memory.
MAX_PART_BYTES = 12 * 1024 * 1024     # one XML part, decompressed
MAX_TOTAL_BYTES = 40 * 1024 * 1024    # all parts of one file
MAX_PARAGRAPHS = 400
MAX_ROWS = 200
MAX_COLS = 30
MAX_SLIDES = 60
MAX_CELL_CHARS = 200


class OfficeError(ValueError):
    """A file that cannot be read, with a sentence for the person."""


def _read_part(z: zipfile.ZipFile, name: str, budget: list[int]) -> bytes | None:
    """One part, refused if it is too big to be worth trusting."""
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES or info.file_size > budget[0]:
        raise OfficeError("That file is too large to preview")
    budget[0] -= info.file_size
    with z.open(info) as fh:
        return fh.read(MAX_PART_BYTES + 1)


def _text_of(node, tag: str) -> str:
    """All text under a node, in document order."""
    return "".join(t.text or "" for t in node.iter(tag))


def _docx(z: zipfile.ZipFile, budget: list[int]) -> dict:
    raw = _read_part(z, "word/document.xml", budget)
    if raw is None:
        raise OfficeError("That document has no readable text part")
    root = safe_fromstring(raw)
    paras: list[str] = []
    truncated = False
    for p in root.iter(W + "p"):
        if len(paras) >= MAX_PARAGRAPHS:
            truncated = True
            break
        # w:t holds the text; a paragraph is often several runs, and joining
        # them is what turns "Dear " + "Priya" back into a sentence.
        line = _text_of(p, W + "t").strip()
        # Blank paragraphs are spacing, not content. Keeping every one of them
        # makes a two-page letter scroll like a ten-page one.
        if line or (paras and paras[-1]):
            paras.append(line)
    while paras and not paras[-1]:
        paras.pop()
    return {"kind": "doc", "paragraphs": paras, "truncated": truncated}


def _xlsx(z: zipfile.ZipFile, budget: list[int]) -> dict:
    # Shared strings are the trap: a cell of type "s" holds an INDEX into this
    # table, not the text. Reading the sheet alone gives a grid of integers
    # that looks like data and is not.
    shared: list[str] = []
    raw = _read_part(z, "xl/sharedStrings.xml", budget)
    if raw:
        for si in safe_fromstring(raw).iter(S + "si"):
            shared.append(_text_of(si, S + "t")[:MAX_CELL_CHARS])

    sheet = None
    for name in z.namelist():
        if name.startswith("xl/worksheets/sheet") and name.endswith(".xml"):
            sheet = name
            break
    if sheet is None:
        raise OfficeError("That workbook has no sheets")
    raw = _read_part(z, sheet, budget)
    if raw is None:
        raise OfficeError("That workbook could not be read")

    root = safe_fromstring(raw)
    rows: list[list[str]] = []
    truncated = False
    for r in root.iter(S + "row"):
        if len(rows) >= MAX_ROWS:
            truncated = True
            break
        cells: list[str] = []
        for cxml in r.iter(S + "c"):
            if len(cells) >= MAX_COLS:
                truncated = True
                break
            v = cxml.find(S + "v")
            text = ""
            if cxml.get("t") == "s":
                try:
                    text = shared[int(v.text)] if v is not None else ""
                except (ValueError, IndexError):
                    text = ""
            elif cxml.get("t") == "inlineStr":
                text = _text_of(cxml, S + "t")
            elif v is not None:
                text = v.text or ""
            cells.append(text[:MAX_CELL_CHARS])
        # A row of nothing is a formatting artefact; a spreadsheet full of
        # them reads as a broken preview.
        if any(c.strip() for c in cells):
            rows.append(cells)
    return {"kind": "sheet", "rows": rows, "truncated": truncated}


def _pptx(z: zipfile.ZipFile, budget: list[int]) -> dict:
    names = sorted(
        (n for n in z.namelist()
         if n.startswith("ppt/slides/slide") and n.endswith(".xml")),
        # slide10 must not sort before slide2, which is what a plain sort does
        # and what makes a deck's preview read in the wrong order.
        key=lambda n: int("".join(ch for ch in n.rsplit("/", 1)[-1]
                                  if ch.isdigit()) or 0))
    slides: list[list[str]] = []
    truncated = len(names) > MAX_SLIDES
    for name in names[:MAX_SLIDES]:
        raw = _read_part(z, name, budget)
        if raw is None:
            continue
        root = safe_fromstring(raw)
        lines =[t.strip() for t in
                 ("".join(x.text or "" for x in p.iter(A + "t"))
                  for p in root.iter(A + "p"))
                 if t.strip()]
        slides.append(lines)
    if not slides:
        raise OfficeError("That presentation has no readable slides")
    return {"kind": "slides", "slides": slides, "truncated": truncated}


#: Text kept for search, in BYTES of UTF-8. The column is a MySQL TEXT (64 KB);
#: past this a write fails outright on a strict server. Far more than any
#: household letter or budget sheet; for a very long file the start is what
#: names it.
SEARCH_TEXT_BYTES = 60_000


def clip_bytes(text: str, limit: int = SEARCH_TEXT_BYTES) -> str:
    """`text` cut to `limit` bytes of UTF-8, never through a character."""
    raw = (text or "").encode("utf-8")
    if len(raw) <= limit:
        return text or ""
    return raw[:limit].decode("utf-8", "ignore")


def _search_docx(z: zipfile.ZipFile, budget: list[int]) -> list[str]:
    out: list[str] = []
    # The body, then headers and footers: a letterhead or a reference number
    # in the footer is exactly what somebody searches by.
    names = ["word/document.xml"] + sorted(
        n for n in z.namelist()
        if n.startswith(("word/header", "word/footer", "word/footnotes")) and n.endswith(".xml"))
    for name in names:
        raw = _read_part(z, name, budget)
        if raw is None:
            continue
        for p in safe_fromstring(raw).iter(W + "p"):
            line = _text_of(p, W + "t").strip()
            if line:
                out.append(line)
    return out


def _search_xlsx(z: zipfile.ZipFile, budget: list[int]) -> list[str]:
    """Every sheet, not only the first: the preview reads one, search reads all."""
    shared: list[str] = []
    raw = _read_part(z, "xl/sharedStrings.xml", budget)
    if raw:
        shared = [_text_of(si, S + "t") for si in safe_fromstring(raw).iter(S + "si")]
    out: list[str] = []
    raw = _read_part(z, "xl/workbook.xml", budget)
    if raw:      # sheet names are words too ("Rent 2025")
        out += [s.get("name") or "" for s in safe_fromstring(raw).iter(S + "sheet")]
    for name in sorted(n for n in z.namelist()
                       if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
        raw = _read_part(z, name, budget)
        if raw is None:
            continue
        for r in safe_fromstring(raw).iter(S + "row"):
            cells = []
            for c in r.iter(S + "c"):
                v = c.find(S + "v")
                if c.get("t") == "s":
                    try:
                        cells.append(shared[int(v.text)] if v is not None else "")
                    except (ValueError, IndexError, TypeError):
                        pass
                elif c.get("t") == "inlineStr":
                    cells.append(_text_of(c, S + "t"))
                elif v is not None and v.text:
                    cells.append(v.text)
            line = " ".join(x for x in cells if x and x.strip())
            if line:
                out.append(line)
    return out


def _search_pptx(z: zipfile.ZipFile, budget: list[int]) -> list[str]:
    out: list[str] = []
    for name in sorted(n for n in z.namelist()
                       if (n.startswith("ppt/slides/slide") or n.startswith("ppt/notesSlides/"))
                       and n.endswith(".xml")):
        raw = _read_part(z, name, budget)
        if raw is None:
            continue
        for p in safe_fromstring(raw).iter(A + "p"):
            line = "".join(x.text or "" for x in p.iter(A + "t")).strip()
            if line:
                out.append(line)
    return out


#: Plain-text formats read as they are (HTML with its tags taken out).
PLAIN_EXT = {"txt", "md", "csv", "tsv", "json", "log", "xml", "html", "htm", "rtf"}
#: Everything text_for_search can read.
SEARCH_EXT = set(EXT) | PLAIN_EXT


_CLOSING = {"script": re.compile(r"</script", re.I), "style": re.compile(r"</style", re.I)}


def strip_markup(text: str) -> str:
    """The words of an HTML or XML file: tags out, script and style bodies out.

    A scanner, not the two regular expressions it replaced
    (`<(script|style)\\b.*?</\\1>` and `<[^>]+>`). Both take time that grows
    with the SQUARE of the file on text with many "<" and no ">": 2 MB of "<"
    took over an hour (measured 1 January 2027), and the indexer held the
    interpreter all that time, so the whole server answered nobody because one
    file had been uploaded. Every step here moves forward, so the time grows
    with the file, not its square. Never lower-case the whole text to search
    it: a few letters (the Turkish dotted I) change length when lowered, and
    every position after them would then point at the wrong character.
    """
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        lt = text.find("<", i)
        if lt < 0:
            out.append(text[i:])
            break
        out.append(text[i:lt])
        gt = text.find(">", lt + 1)
        if gt < 0:                      # "<" and no ">" after it: the rest is text
            out.append(text[lt:])
            break
        out.append(" ")
        i = gt + 1
        if text[lt + 1:lt + 2] in ("s", "S"):
            for name, closing in _CLOSING.items():
                after = text[lt + 1 + len(name):lt + 2 + len(name)]
                if (text[lt + 1:lt + 1 + len(name)].lower() == name
                        and not (after.isalnum() or after == "_")):
                    m = closing.search(text, i)
                    i = n if m is None else (text.find(">", m.end()) + 1 or n)
                    break
    return "".join(out)


def _plain(path: str, ext: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read(2 * 1024 * 1024)
    for enc in (("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ()) + ("utf-8",):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("latin-1", "replace")
    if ext in ("html", "htm", "xml"):
        text = strip_markup(text)
        import html as _html
        text = _html.unescape(text)
    elif ext == "rtf":
        text = re.sub(r"\\[a-z]+-?\d* ?|[{}]", " ", text)
    return text


def text_for_search(path: str, ext: str) -> str:
    """All the words in a Word, Excel, PowerPoint or plain-text file, for search.

    Never raises: a file that cannot be read gives "" and is stamped as read,
    like a blank page. Same zip-bomb and XML guards as the preview."""
    ext = (ext or "").lower()
    try:
        if ext in PLAIN_EXT:
            text = _plain(path, ext)
        elif ext in EXT:
            budget = [MAX_TOTAL_BYTES]
            with zipfile.ZipFile(path) as z:
                lines = (_search_docx if ext == "docx" else
                         _search_xlsx if ext == "xlsx" else _search_pptx)(z, budget)
            text = "\n".join(lines)
        else:
            return ""
    except Exception:  # noqa: BLE001 - unreadable, encrypted, a .doc renamed .docx…
        return ""
    return clip_bytes(" ".join(text.split()) if ext not in EXT else text.strip())


def read(path: str, ext: str) -> dict:
    """Content of one Office file. Raises OfficeError with a readable reason."""
    ext = (ext or "").lower()
    if ext not in EXT:
        raise OfficeError("That is not an Office file this can read")
    budget = [MAX_TOTAL_BYTES]
    try:
        with zipfile.ZipFile(path) as z:
            if ext == "docx":
                out = _docx(z, budget)
            elif ext == "xlsx":
                out = _xlsx(z, budget)
            else:
                out = _pptx(z, budget)
    except OfficeError:
        raise
    except zipfile.BadZipFile:
        # The common cause is a genuine .doc/.xls — the pre-2007 binary
        # formats, which are not zips at all and which this cannot read.
        raise OfficeError("That file is not in the modern Office format")
    except UnsafeXml:
        raise OfficeError("That file contains something unsafe and was not opened")
    except ET.ParseError:
        raise OfficeError("That file's contents could not be read")
    out["text_only"] = True
    return out
