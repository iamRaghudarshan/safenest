"""Word documents (.docx) <-> the Docs editor's own model.

The web editor (frontend/src/screens/DocEditor.tsx, TipTap on ProseMirror)
edits a JSON tree; this module turns a .docx into that tree on open and the
tree back into a real .docx on save, so the FILE stays the source of truth and
Word opens whatever was typed here. Pure: bytes in, bytes or dicts out, no
database and no request — tests/test_docfile.py runs it directly.

THE TREE. ProseMirror's JSON, with TipTap's node and mark names:

    doc > paragraph | heading{level} | bulletList | orderedList{start} |
          taskList | table | image | horizontalRule | pageBreak | blockquote
    bulletList/orderedList > listItem > paragraph | bulletList | orderedList
    taskList > taskItem{checked} > paragraph
    table > tableRow > tableHeader | tableCell {colspan} > paragraph
    text marks: bold italic underline strike superscript subscript
                link{href} textStyle{color fontFamily fontSize}
                highlight{color} comment{commentId}

Paragraph-level attrs: textAlign (left|center|right|justify), lineHeight
(a multiple, e.g. "1.5"), indent (0..8 steps of 1.27 cm).

THE META travels beside the tree: page size, orientation and margins; the
header and footer as plain text; the comment threads; the default font. A
save takes the same shape back.

WHAT A ROUND TRIP LOSES. A file made in Word can carry text boxes, columns,
section breaks, fields, footnotes, tracked changes and custom styles, none of
which the editor models. A save writes a FRESH document from the tree, so
those are gone from the saved file — which is why the save route keeps the
original as a version first (routers/docs.py), exactly as Sheets does.
Tracked insertions are read as plain text and tracked deletions dropped, which
is "accept all changes", the only reading of them an editor without
suggestion mode can show.
"""
from __future__ import annotations

import base64
import copy
import io
import re
import warnings
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Emu, Pt, RGBColor

# python-docx warns on every by-id style lookup it does internally for "Normal".
warnings.filterwarnings("ignore", message="style lookup by style_id")

# ---------------------------------------------------------------------------
# Shared constants

#: Page sizes in millimetres (portrait). Anything else reads as "custom".
PAGE_SIZES = {"A4": (210.0, 297.0), "Letter": (215.9, 279.4), "Legal": (215.9, 355.6)}
#: One indent step, in EMU (1.27 cm, Word's default tab).
INDENT_EMU = 457200
EMU_PER_MM = 36000
EMU_PER_PX = 9525
#: The editor's default text, written into Normal on every save so Word shows
#: the page as the editor did.
DEFAULT_FONT = "Arial"
DEFAULT_SIZE = 11
#: Largest picture accepted from the editor, decoded.
MAX_IMAGE_BYTES = 15 * 1024 * 1024

#: Word's named highlight colours and how they look.
HIGHLIGHT_HEX = {
    "yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF", "magenta": "#FF00FF",
    "blue": "#0000FF", "red": "#FF0000", "darkBlue": "#000080", "darkCyan": "#008080",
    "darkGreen": "#008000", "darkMagenta": "#800080", "darkRed": "#800000",
    "darkYellow": "#808000", "darkGray": "#808080", "lightGray": "#C0C0C0", "black": "#000000",
    "white": "#FFFFFF",
}

TASK_OPEN, TASK_DONE = "☐", "☑"     # ☐ ☑ — how a checklist survives in Word

ALIGN_IN = {"center": "center", "right": "right", "both": "justify", "distribute": "justify",
            "left": "left", "start": "left", "end": "right"}
ALIGN_OUT = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT,
             "justify": WD_ALIGN_PARAGRAPH.JUSTIFY, "left": WD_ALIGN_PARAGRAPH.LEFT}


class DocError(Exception):
    """A document that cannot be read or written, with a sentence for the person."""


def _rgb(hexstr: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", (hexstr or "").strip())
    if not m:
        m3 = re.fullmatch(r"#?([0-9a-fA-F]{3})", (hexstr or "").strip())
        if not m3:
            rgbm = re.fullmatch(r"rgba?\((\d+),\s*(\d+),\s*(\d+).*\)", (hexstr or "").strip())
            return (int(rgbm[1]), int(rgbm[2]), int(rgbm[3])) if rgbm else None
        h = "".join(c * 2 for c in m3[1])
    else:
        h = m[1]
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _nearest_highlight(hexstr: str) -> str:
    rgb = _rgb(hexstr)
    if not rgb:
        return "yellow"
    best, dist = "yellow", 1e9
    for name, hx in HIGHLIGHT_HEX.items():
        r = _rgb(hx)
        d = sum((a - b) ** 2 for a, b in zip(rgb, r))
        if d < dist:
            best, dist = name, d
    return best


# ---------------------------------------------------------------------------
# Blank and starter documents


def blank_docx() -> bytes:
    """A new, empty document with the editor's default font."""
    return write_docx({"type": "doc", "content": [{"type": "paragraph"}]}, {})


def _p(text: str = "", marks: list | None = None, **attrs) -> dict:
    node: dict = {"type": "paragraph"}
    if attrs:
        node["attrs"] = attrs
    if text:
        t: dict = {"type": "text", "text": text}
        if marks:
            t["marks"] = marks
        node["content"] = [t]
    return node


def _h(level: int, text: str) -> dict:
    return {"type": "heading", "attrs": {"level": level}, "content": [{"type": "text", "text": text}]}


def _bullets(items: list[str], ordered: bool = False) -> dict:
    return {"type": "orderedList" if ordered else "bulletList",
            "content": [{"type": "listItem", "content": [_p(t)]} for t in items]}


def _tasks(items: list[tuple[str, bool]]) -> dict:
    return {"type": "taskList",
            "content": [{"type": "taskItem", "attrs": {"checked": c}, "content": [_p(t)]} for t, c in items]}


def _table(rows: list[list[str]]) -> dict:
    out = []
    for i, r in enumerate(rows):
        out.append({"type": "tableRow", "content": [
            {"type": "tableHeader" if i == 0 else "tableCell", "content": [_p(c)]} for c in r]})
    return {"type": "table", "content": out}


BOLD = [{"type": "bold"}]

#: Starters on the Docs page: title, then the tree. Plain, sensible content a
#: person edits rather than deletes.
TEMPLATES: dict[str, dict] = {
    "letter": {"title": "Letter", "content": [
        _p("Your name"), _p("Your address"), _p("Phone · email"), _p(),
        _p("Date: "), _p(),
        _p("To"), _p("The Branch Manager"), _p("Bank name, branch"), _p(),
        _p("Subject: ", BOLD), _p(),
        _p("Dear Sir / Madam,"), _p(),
        _p("I am writing to request …"), _p(),
        _p("Thank you."), _p(), _p("Yours faithfully,"), _p(), _p("Your name"),
    ]},
    "resume": {"title": "Resume", "content": [
        {"type": "heading", "attrs": {"level": 1, "textAlign": "center"}, "content": [{"type": "text", "text": "Your Name"}]},
        _p("City · phone · email · linkedin.com/in/you", textAlign="center"),
        _h(2, "Summary"), _p("Two or three lines about what you do and what you are looking for."),
        _h(2, "Experience"), _p("Job title — Company, City", BOLD), _p("Month Year – Present"),
        _bullets(["What you did, with a number that shows the result", "Another achievement"]),
        _h(2, "Education"), _p("Degree — College, Year", BOLD),
        _h(2, "Skills"), _p("Skill · Skill · Skill"),
    ]},
    "meeting": {"title": "Meeting notes", "content": [
        _h(1, "Meeting notes"), _p("Date · time · place"),
        _h(2, "Present"), _p("Names"),
        _h(2, "Agenda"), _bullets(["First item", "Second item"], ordered=True),
        _h(2, "Decisions"), _bullets(["Decision"]),
        _h(2, "Action items"), _tasks([("Task — owner — due date", False)]),
        _h(2, "Next meeting"), _p("Date"),
    ]},
    "report": {"title": "Report", "content": [
        {"type": "heading", "attrs": {"level": 1}, "content": [{"type": "text", "text": "Report title"}]},
        _p("Prepared by · date"),
        _h(2, "1. Summary"), _p("The main finding in a few sentences."),
        _h(2, "2. Background"), _p("Why this report was written."),
        _h(2, "3. Findings"), _table([["Item", "Value", "Note"], ["", "", ""], ["", "", ""]]),
        _h(2, "4. Recommendations"), _bullets(["Recommendation"], ordered=True),
    ]},
    "leave": {"title": "Leave application", "content": [
        _p("To"), _p("The Manager"), _p("Company name"), _p(),
        _p("Date: "), _p(),
        _p("Subject: Application for leave from … to …", BOLD), _p(),
        _p("Dear Sir / Madam,"), _p(),
        _p("I request leave for … days, from … to …, because …. "
           "My work will be handled by … during this time."), _p(),
        _p("Thank you."), _p(), _p("Yours sincerely,"), _p("Name"), _p("Employee ID"),
    ]},
    "todo": {"title": "To-do list", "content": [
        _h(1, "To do"), _tasks([("First thing", False), ("Second thing", False), ("Done already", True)]),
    ]},
}


def template_docx(kind: str) -> bytes | None:
    t = TEMPLATES.get(kind)
    if not t:
        return None
    return write_docx({"type": "doc", "content": copy.deepcopy(t["content"])}, {})


# ---------------------------------------------------------------------------
# Reading: .docx -> tree


class _Reader:
    def __init__(self, doc):
        self.doc = doc
        self.part = doc.part
        self.styles: dict[str, Any] = {}
        for s in doc.styles:
            try:
                self.styles[s.style_id] = s
            except Exception:
                pass
        self.num_fmt: dict[tuple[str, int], str] = {}
        self._numbering()

    # ---- numbering: which numIds are bullets and which are numbers
    def _numbering(self):
        try:
            numbering = self.part.numbering_part.element
        except Exception:
            return
        abstract: dict[str, dict[int, str]] = {}
        for an in numbering.findall(qn("w:abstractNum")):
            aid = an.get(qn("w:abstractNumId"))
            lv = {}
            for lvl in an.findall(qn("w:lvl")):
                fmt = lvl.find(qn("w:numFmt"))
                lv[int(lvl.get(qn("w:ilvl")) or 0)] = fmt.get(qn("w:val")) if fmt is not None else "decimal"
            abstract[aid] = lv
        for num in numbering.findall(qn("w:num")):
            nid = num.get(qn("w:numId"))
            a = num.find(qn("w:abstractNumId"))
            if a is None:
                continue
            for ilvl, fmt in abstract.get(a.get(qn("w:val")), {}).items():
                self.num_fmt[(nid, ilvl)] = fmt

    def style_name(self, sid: str | None) -> str:
        s = self.styles.get(sid or "")
        return (s.name or "") if s is not None else ""

    def _style_numpr(self, sid: str | None):
        s = self.styles.get(sid or "")
        seen = 0
        while s is not None and seen < 6:
            ppr = s.element.find(qn("w:pPr"))
            if ppr is not None and ppr.find(qn("w:numPr")) is not None:
                return ppr.find(qn("w:numPr"))
            s = s.base_style
            seen += 1
        return None

    # ---- body
    def body(self) -> list[dict]:
        out: list[dict] = []
        self._blocks(self.doc.element.body, out)
        return _group_lists(out) or [{"type": "paragraph"}]

    def _blocks(self, parent, out: list[dict]):
        for el in parent.iterchildren():
            tag = el.tag
            if tag == qn("w:p"):
                out.extend(self.paragraph(el))
            elif tag == qn("w:tbl"):
                out.append(self.table(el))
            elif tag == qn("w:sdt"):
                c = el.find(qn("w:sdtContent"))
                if c is not None:
                    self._blocks(c, out)

    def table(self, tbl) -> dict:
        rows = []
        for ri, tr in enumerate(tbl.findall(qn("w:tr"))):
            trpr = tr.find(qn("w:trPr"))
            header = ri == 0 and trpr is not None and trpr.find(qn("w:tblHeader")) is not None
            cells = []
            for tc in tr.findall(qn("w:tc")):
                tcpr = tc.find(qn("w:tcPr"))
                span = 1
                if tcpr is not None:
                    vm = tcpr.find(qn("w:vMerge"))
                    if vm is not None and vm.get(qn("w:val")) != "restart":
                        # Continuation of a vertical merge: an empty cell keeps the grid.
                        pass
                    gs = tcpr.find(qn("w:gridSpan"))
                    if gs is not None:
                        try:
                            span = max(1, int(gs.get(qn("w:val"))))
                        except (TypeError, ValueError):
                            span = 1
                content: list[dict] = []
                for p in tc.findall(qn("w:p")):
                    for node in self.paragraph(p):
                        if node["type"] in ("paragraph", "heading"):
                            content.append({k: v for k, v in node.items() if k != "_list"})
                for inner in tc.findall(qn("w:tbl")):
                    # Nested tables are flattened to their text, one paragraph a row.
                    for r in self.table(inner)["content"]:
                        txt = " | ".join(_plain(c) for c in r["content"])
                        content.append(_p(txt))
                cell: dict = {"type": "tableHeader" if header else "tableCell",
                              "content": content or [{"type": "paragraph"}]}
                if span > 1:
                    cell["attrs"] = {"colspan": span}
                cells.append(cell)
            if cells:
                rows.append({"type": "tableRow", "content": cells})
        return {"type": "table", "content": rows or [
            {"type": "tableRow", "content": [{"type": "tableCell", "content": [{"type": "paragraph"}]}]}]}

    def paragraph(self, p) -> list[dict]:
        """One w:p as one or more nodes (a page break splits it)."""
        ppr = p.find(qn("w:pPr"))
        sid = None
        attrs: dict = {}
        numpr = None
        if ppr is not None:
            ps = ppr.find(qn("w:pStyle"))
            sid = ps.get(qn("w:val")) if ps is not None else None
            jc = ppr.find(qn("w:jc"))
            if jc is not None and ALIGN_IN.get(jc.get(qn("w:val")) or "") not in (None, "left"):
                attrs["textAlign"] = ALIGN_IN[jc.get(qn("w:val"))]
            sp = ppr.find(qn("w:spacing"))
            if sp is not None and sp.get(qn("w:line")) and (sp.get(qn("w:lineRule")) in (None, "auto")):
                try:
                    lh = round(int(sp.get(qn("w:line"))) / 240, 2)
                    if abs(lh - 1) > 0.05:
                        attrs["lineHeight"] = str(lh)
                except ValueError:
                    pass
            ind = ppr.find(qn("w:ind"))
            numpr = ppr.find(qn("w:numPr"))
            if ind is not None and numpr is None:
                left = ind.get(qn("w:left")) or ind.get(qn("w:start"))
                try:
                    steps = round(int(left) / 720) if left else 0
                    if steps > 0:
                        attrs["indent"] = min(8, steps)
                except ValueError:
                    pass
        name = self.style_name(sid).lower()
        if numpr is None:
            numpr = self._style_numpr(sid)

        inline, breaks_after = self.runs(p)
        if breaks_after and len(inline) == 1 and not inline[0]:
            return [{"type": "pageBreak"}]
        nodes: list[dict] = []
        for seg_i, seg in enumerate(inline):
            node = self._shape(name, attrs, numpr, seg)
            nodes.append(node)
            if seg_i < len(inline) - 1:
                nodes.append({"type": "pageBreak"})
        if breaks_after:
            nodes.append({"type": "pageBreak"})
        return nodes

    def _shape(self, name: str, attrs: dict, numpr, content: list[dict]) -> dict:
        # A checklist line, as this module writes one.
        first = content[0] if content else None
        if first and first.get("type") == "text" and first["text"][:1] in (TASK_OPEN, TASK_DONE):
            checked = first["text"][:1] == TASK_DONE
            first = dict(first, text=first["text"][1:].lstrip(" "))
            rest = ([first] if first["text"] else []) + content[1:]
            node = {"type": "paragraph", "content": rest} if rest else {"type": "paragraph"}
            node["_list"] = ("task", 0, checked)
            return node
        level = None
        if name == "title":
            level = 1
        else:
            m = re.match(r"heading\s*(\d)", name)
            if m:
                level = min(4, max(1, int(m[1])))
            elif name == "subtitle":
                level = 2
        node: dict
        if level:
            node = {"type": "heading", "attrs": {"level": level, **attrs}}
        else:
            node = {"type": "paragraph"}
            if attrs:
                node["attrs"] = dict(attrs)
        if content:
            node["content"] = content
        if numpr is not None and not level:
            il = numpr.find(qn("w:ilvl"))
            ni = numpr.find(qn("w:numId"))
            ilvl = int(il.get(qn("w:val")) or 0) if il is not None else 0
            nid = ni.get(qn("w:val")) if ni is not None else None
            # "List Bullet 2" carries its level in its NAME; its own numbering
            # starts at level 0 of a separate list.
            mlv = re.match(r"list (bullet|number)\s*(\d)$", name)
            if mlv:
                ilvl = int(mlv[2]) - 1
            if nid and nid != "0":
                fmt = self.num_fmt.get((nid, 0 if mlv else ilvl), "bullet" if "bullet" in name else "decimal")
                if mlv:
                    fmt = "bullet" if mlv[1] == "bullet" else "decimal"
                kind = "bullet" if fmt in ("bullet", "none") else "ordered"
                node["_list"] = (kind, min(ilvl, 6), nid)
                node.get("attrs", {}).pop("indent", None)
        elif not level and ("list bullet" in name or "list number" in name):
            m = re.search(r"(\d)$", name)
            node["_list"] = ("bullet" if "bullet" in name else "ordered",
                             (int(m[1]) - 1) if m else 0, name)
        return node

    def runs(self, p) -> tuple[list[list[dict]], bool]:
        """Inline content of a paragraph, split at page breaks.

        Returns the segments and whether the paragraph ENDS with a break
        (Word puts "page break before" in the next paragraph's pPr too)."""
        segs: list[list[dict]] = [[]]
        open_comments: list[str] = []
        ppr = p.find(qn("w:pPr"))
        if ppr is not None and ppr.find(qn("w:pageBreakBefore")) is not None:
            pass  # rare in practice; treated as a normal paragraph

        def add(text: str, marks: list[dict]):
            if not text:
                return
            node: dict = {"type": "text", "text": text}
            if marks:
                node["marks"] = marks
            segs[-1].append(node)

        def walk(el, link: str | None):
            for c in el.iterchildren():
                tag = c.tag
                if tag == qn("w:r"):
                    self._run(c, link, open_comments, add, segs)
                elif tag == qn("w:hyperlink"):
                    href = None
                    rid = c.get(qn("r:id"))
                    if rid and rid in self.part.rels:
                        try:
                            href = self.part.rels[rid].target_ref
                        except Exception:
                            href = None
                    anchor = c.get(qn("w:anchor"))
                    if not href and anchor:
                        href = "#" + anchor
                    walk(c, href)
                elif tag in (qn("w:ins"), qn("w:smartTag"), qn("w:fldSimple"), qn("w:customXml")):
                    walk(c, link)
                elif tag == qn("w:sdt"):
                    cc = c.find(qn("w:sdtContent"))
                    if cc is not None:
                        walk(cc, link)
                elif tag == qn("w:commentRangeStart"):
                    open_comments.append(c.get(qn("w:id")))
                elif tag == qn("w:commentRangeEnd"):
                    cid = c.get(qn("w:id"))
                    if cid in open_comments:
                        open_comments.remove(cid)
                # w:del (tracked deletion), w:bookmark*, w:proofErr: nothing to show
        walk(p, None)
        ends_with_break = False
        if len(segs) > 1 and not segs[-1]:
            segs.pop()
            ends_with_break = True
        return segs, ends_with_break

    def _run(self, r, link, open_comments, add, segs):
        rpr = r.find(qn("w:rPr"))
        marks = self._marks(rpr)
        if link:
            # Word draws a link blue and underlined through the run itself; the
            # editor draws that from the link mark, so drop the copies.
            marks = [m for m in marks if m["type"] != "underline"]
            for m in marks:
                if m["type"] == "textStyle":
                    m["attrs"].pop("color", None) if str(m["attrs"].get("color", "")).upper() in ("#1155CC", "#0563C1", "#0000FF") else None
            marks = [m for m in marks if not (m["type"] == "textStyle" and not m["attrs"])]
            marks.append({"type": "link", "attrs": {"href": link}})
        for cid in open_comments:
            marks.append({"type": "comment", "attrs": {"commentId": str(cid)}})
        for c in r.iterchildren():
            tag = c.tag
            if tag == qn("w:t"):
                add(c.text or "", marks)
            elif tag == qn("w:tab"):
                add("\t", marks)
            elif tag == qn("w:br"):
                if c.get(qn("w:type")) == "page":
                    segs.append([])
                else:
                    segs[-1].append({"type": "hardBreak"})
            elif tag == qn("w:cr"):
                segs[-1].append({"type": "hardBreak"})
            elif tag == qn("w:sym"):
                ch = c.get(qn("w:char"))
                try:
                    add(chr(int(ch, 16)) if ch else "", marks)
                except ValueError:
                    pass
            elif tag in (qn("w:drawing"), qn("w:pict")):
                img = self._image(c)
                if img:
                    segs[-1].append(img)

    def _marks(self, rpr) -> list[dict]:
        if rpr is None:
            return []
        marks: list[dict] = []

        def on(tag):
            el = rpr.find(qn(tag))
            return el is not None and (el.get(qn("w:val")) or "true").lower() not in ("0", "false", "none")
        if on("w:b"):
            marks.append({"type": "bold"})
        if on("w:i"):
            marks.append({"type": "italic"})
        u = rpr.find(qn("w:u"))
        if u is not None and (u.get(qn("w:val")) or "single") != "none":
            marks.append({"type": "underline"})
        if on("w:strike") or on("w:dstrike"):
            marks.append({"type": "strike"})
        va = rpr.find(qn("w:vertAlign"))
        if va is not None:
            if va.get(qn("w:val")) == "superscript":
                marks.append({"type": "superscript"})
            elif va.get(qn("w:val")) == "subscript":
                marks.append({"type": "subscript"})
        style: dict = {}
        col = rpr.find(qn("w:color"))
        if col is not None and (col.get(qn("w:val")) or "auto").lower() not in ("auto", "000000"):
            style["color"] = "#" + col.get(qn("w:val")).upper()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None and (fonts.get(qn("w:ascii")) or fonts.get(qn("w:hAnsi"))):
            style["fontFamily"] = fonts.get(qn("w:ascii")) or fonts.get(qn("w:hAnsi"))
        sz = rpr.find(qn("w:sz"))
        if sz is not None and sz.get(qn("w:val")):
            try:
                pt = int(sz.get(qn("w:val"))) / 2
                style["fontSize"] = f"{pt:g}pt"
            except ValueError:
                pass
        if style:
            marks.append({"type": "textStyle", "attrs": style})
        hl = rpr.find(qn("w:highlight"))
        if hl is not None and hl.get(qn("w:val")) in HIGHLIGHT_HEX:
            marks.append({"type": "highlight", "attrs": {"color": HIGHLIGHT_HEX[hl.get(qn("w:val"))]}})
        else:
            shd = rpr.find(qn("w:shd"))
            fill = shd.get(qn("w:fill")) if shd is not None else None
            if fill and fill.lower() not in ("auto", "ffffff"):
                marks.append({"type": "highlight", "attrs": {"color": "#" + fill.upper()}})
        return marks

    def _image(self, el) -> dict | None:
        blip = el.find(".//" + qn("a:blip"))
        if blip is None:
            return None
        rid = blip.get(qn("r:embed"))
        if not rid or rid not in self.part.rels:
            return None
        try:
            ip = self.part.rels[rid].target_part
            blob, ctype = ip.blob, ip.content_type
        except Exception:
            return None
        if len(blob) > MAX_IMAGE_BYTES:
            return None
        width = None
        ext = el.find(".//" + qn("wp:extent"))
        if ext is not None:
            try:
                width = round(int(ext.get("cx")) / EMU_PER_PX)
            except (TypeError, ValueError):
                width = None
        src = f"data:{ctype};base64,{base64.b64encode(blob).decode()}"
        node = {"type": "image", "attrs": {"src": src}}
        if width:
            node["attrs"]["width"] = width
        return node

    # ---- meta
    def meta(self) -> dict:
        out: dict = {}
        try:
            sec = self.doc.sections[0]
            w, h = sec.page_width, sec.page_height
            if w and h:
                wmm, hmm = w / EMU_PER_MM, h / EMU_PER_MM
                landscape = wmm > hmm
                pw, ph = (hmm, wmm) if landscape else (wmm, hmm)
                size = "custom"
                for name, (sw, sh) in PAGE_SIZES.items():
                    if abs(pw - sw) < 3 and abs(ph - sh) < 3:
                        size = name
                out["page"] = {
                    "size": size, "orientation": "landscape" if landscape else "portrait",
                    "width_mm": round(wmm, 1), "height_mm": round(hmm, 1),
                    "margins_mm": {k: round((getattr(sec, f"{k}_margin") or 0) / EMU_PER_MM, 1)
                                   for k in ("top", "bottom", "left", "right")},
                }
            out["header"] = "\n".join(p.text for p in sec.header.paragraphs).strip()
            out["footer"] = "\n".join(p.text for p in sec.footer.paragraphs).strip()
        except Exception:
            pass
        try:
            normal = self.doc.styles["Normal"]
            out["font"] = normal.font.name or _theme_font(self.doc) or DEFAULT_FONT
            out["size"] = normal.font.size.pt if normal.font.size else DEFAULT_SIZE
        except Exception:
            out["font"], out["size"] = DEFAULT_FONT, DEFAULT_SIZE
        out["comments"] = self.comments()
        return out

    def comments(self) -> list[dict]:
        threads = []
        try:
            for c in self.doc.comments:
                paras = [p.text for p in c.paragraphs]
                body, replies = (paras[0] if paras else ""), []
                for extra in paras[1:]:
                    m = re.match(r"^↳\s*(.+?):\s(.*)$", extra)
                    if m:
                        replies.append({"author": m[1], "text": m[2]})
                    elif extra.strip():
                        body = (body + "\n" + extra).strip()
                threads.append({
                    "id": str(c.comment_id), "author": c.author or "", "text": body,
                    "created": c.timestamp.isoformat() if getattr(c, "timestamp", None) else None,
                    "replies": replies,
                })
        except Exception:
            pass
        return threads


def _theme_font(doc) -> str | None:
    """The body font a theme gives Normal when Normal names none (Calibri, Aptos…)."""
    try:
        rpr = doc.styles.element.find(qn("w:docDefaults")).find(".//" + qn("w:rFonts"))
        if rpr is not None:
            f = rpr.get(qn("w:ascii"))
            if f:
                return f
            theme = rpr.get(qn("w:asciiTheme"))
            if theme and "minor" in theme:
                return "Calibri"
            if theme and "major" in theme:
                return "Calibri Light"
    except Exception:
        pass
    return None


def _plain(node: dict) -> str:
    if node.get("type") == "text":
        return node.get("text", "")
    return "".join(_plain(c) for c in node.get("content", []) or [])


def _group_lists(flat: list[dict]) -> list[dict]:
    """Paragraphs tagged `_list` -> nested bulletList/orderedList/taskList."""
    out: list[dict] = []
    i = 0
    while i < len(flat):
        node = flat[i]
        tag = node.get("_list")
        if not tag:
            out.append(node)
            i += 1
            continue
        if tag[0] == "task":
            items = []
            while i < len(flat) and (flat[i].get("_list") or ("",))[0] == "task":
                n = flat[i]
                checked = n["_list"][2]
                p = {k: v for k, v in n.items() if k != "_list"}
                items.append({"type": "taskItem", "attrs": {"checked": bool(checked)}, "content": [p]})
                i += 1
            out.append({"type": "taskList", "content": items})
            continue
        run = []
        while i < len(flat) and flat[i].get("_list") and flat[i]["_list"][0] != "task":
            run.append(flat[i])
            i += 1
        out.extend(_nest(run, 0))
    return out


def _nest(run: list[dict], level: int) -> list[dict]:
    lists: list[dict] = []
    current: dict | None = None
    j = 0
    while j < len(run):
        kind, lvl, _ = run[j]["_list"]
        if lvl > level and current is not None:
            k = j
            while k < len(run) and run[k]["_list"][1] > level:
                k += 1
            current["content"][-1]["content"].extend(_nest(run[j:k], level + 1))
            j = k
            continue
        ltype = "bulletList" if kind == "bullet" else "orderedList"
        if current is None or current["type"] != ltype:
            current = {"type": ltype, "content": []}
            lists.append(current)
        p = {k: v for k, v in run[j].items() if k != "_list"}
        current["content"].append({"type": "listItem", "content": [p]})
        j += 1
    return lists


def read_docx(data: bytes) -> tuple[dict, dict]:
    """(tree, meta) for a .docx, or DocError with the reason."""
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:
        raise DocError("That file could not be read as a Word document.") from exc
    r = _Reader(doc)
    return {"type": "doc", "content": r.body()}, r.meta()


# ---------------------------------------------------------------------------
# Writing: tree -> .docx


class _Writer:
    def __init__(self, meta: dict):
        self.doc = Document()
        self.meta = meta or {}
        self.comments = {str(c.get("id")): c for c in (self.meta.get("comments") or []) if c.get("id") is not None}
        self.comment_runs: dict[str, list] = {}
        self._num_restart: dict[str, int] = {}
        self._setup()

    def _setup(self):
        d = self.doc
        normal = d.styles["Normal"]
        normal.font.name = str(self.meta.get("font") or DEFAULT_FONT)[:60]
        try:
            normal.font.size = Pt(float(self.meta.get("size") or DEFAULT_SIZE))
        except (TypeError, ValueError):
            normal.font.size = Pt(DEFAULT_SIZE)
        # East-Asian and complex-script slots too, or Word mixes fonts in one line.
        rpr = normal.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is not None:
            for k in ("w:eastAsia", "w:cs", "w:hAnsi"):
                fonts.set(qn(k), normal.font.name)
        # Headings in the body font and black, as the editor shows them.
        for lvl, size in ((1, 20), (2, 16), (3, 14), (4, 12)):
            try:
                st = d.styles[f"Heading {lvl}"]
                st.font.name = normal.font.name
                st.font.size = Pt(size)
                st.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
                st.font.bold = True
                st.font.italic = False
            except KeyError:
                pass
        page = self.meta.get("page") or {}
        sec = d.sections[0]
        size = page.get("size") or "A4"
        if size in PAGE_SIZES:
            w, h = PAGE_SIZES[size]
        else:
            w, h = float(page.get("width_mm") or 210), float(page.get("height_mm") or 297)
            if w > h:
                w, h = h, w
        land = page.get("orientation") == "landscape"
        sec.orientation = WD_ORIENT.LANDSCAPE if land else WD_ORIENT.PORTRAIT
        sec.page_width, sec.page_height = (Emu(int(h * EMU_PER_MM)), Emu(int(w * EMU_PER_MM))) if land \
            else (Emu(int(w * EMU_PER_MM)), Emu(int(h * EMU_PER_MM)))
        m = page.get("margins_mm") or {}
        for k in ("top", "bottom", "left", "right"):
            try:
                v = float(m.get(k, 25.4))
            except (TypeError, ValueError):
                v = 25.4
            setattr(sec, f"{k}_margin", Emu(int(max(0, min(v, 100)) * EMU_PER_MM)))
        for part, text in ((sec.header, self.meta.get("header")), (sec.footer, self.meta.get("footer"))):
            lines = str(text or "").split("\n")
            if any(x.strip() for x in lines):
                part.paragraphs[0].text = lines[0]
                for extra in lines[1:]:
                    part.add_paragraph(extra)
        # Document() starts with one empty paragraph; remove it so the body is ours.
        body = d.element.body
        for p in list(body.findall(qn("w:p"))):
            body.remove(p)

    @property
    def content_width_px(self) -> int:
        sec = self.doc.sections[0]
        return int((sec.page_width - sec.left_margin - sec.right_margin) / EMU_PER_PX)

    # ---- blocks
    def blocks(self, nodes: list[dict], container=None):
        for n in nodes or []:
            self.block(n, container)

    def _new_p(self, container, style: str | None = None):
        target = container if container is not None else self.doc
        p = target.add_paragraph()
        if style:
            try:
                p.style = self.doc.styles[style]
            except KeyError:
                pass
        return p

    def block(self, n: dict, container=None, list_style: str | None = None, num_id: str | None = None):
        t = n.get("type")
        attrs = n.get("attrs") or {}
        if t in ("paragraph", "heading"):
            style = list_style
            if t == "heading":
                style = f"Heading {min(4, max(1, int(attrs.get('level') or 1)))}"
            p = self._new_p(container, style)
            self._para_attrs(p, attrs, listed=bool(list_style))
            if num_id:
                self._set_num(p, num_id)
            self.inline(p, n.get("content") or [])
        elif t in ("bulletList", "orderedList"):
            self.list_(n, container, 1)
        elif t == "taskList":
            for item in n.get("content") or []:
                checked = bool((item.get("attrs") or {}).get("checked"))
                first = True
                for child in item.get("content") or []:
                    if child.get("type") in ("paragraph", "heading") and first:
                        p = self._new_p(container)
                        self._para_attrs(p, child.get("attrs") or {})
                        p.add_run((TASK_DONE if checked else TASK_OPEN) + " ")
                        self.inline(p, child.get("content") or [])
                        first = False
                    else:
                        self.block(child, container)
        elif t == "table":
            self.table(n, container)
        elif t == "image":
            p = self._new_p(container)
            self._image(p, attrs)
        elif t == "horizontalRule":
            p = self._new_p(container)
            ppr = p._p.get_or_add_pPr()
            bdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "999999")):
                bottom.set(qn(k), v)
            bdr.append(bottom)
            ppr.append(bdr)
        elif t == "pageBreak":
            p = self._new_p(container)
            p.add_run().add_break(WD_BREAK.PAGE)
        elif t == "blockquote":
            for child in n.get("content") or []:
                if child.get("type") in ("paragraph", "heading"):
                    p = self._new_p(container, "Quote")
                    self._para_attrs(p, child.get("attrs") or {})
                    self.inline(p, child.get("content") or [])
                else:
                    self.block(child, container)
        elif t == "codeBlock":
            p = self._new_p(container)
            run = p.add_run(_plain(n))
            run.font.name = "Consolas"
        elif n.get("content"):
            self.blocks(n["content"], container)

    def list_(self, n: dict, container, depth: int):
        ordered = n.get("type") == "orderedList"
        base = "List Number" if ordered else "List Bullet"
        style = base if depth == 1 else f"{base} {min(depth, 3)}"
        num_id = self._fresh_num(style) if ordered else None
        for item in n.get("content") or []:
            first = True
            for child in item.get("content") or []:
                ct = child.get("type")
                if ct in ("bulletList", "orderedList"):
                    self.list_(child, container, depth + 1)
                elif ct in ("paragraph", "heading") and first:
                    self.block(child, container, list_style=style, num_id=num_id)
                    first = False
                elif ct in ("paragraph", "heading"):
                    p = self._new_p(container, "List Continue" if depth == 1 else f"List Continue {min(depth, 3)}")
                    self.inline(p, child.get("content") or [])
                else:
                    self.block(child, container)

    def _fresh_num(self, style_name: str) -> str | None:
        """A new numbering instance for an ordered list, so it starts at 1.

        Word's "List Number" style shares one counter across the whole file;
        two numbered lists separated by text would read 1-3, then 4-6."""
        try:
            st = self.doc.styles[style_name]
            numpr = st.element.pPr.find(qn("w:numPr"))
            nid = numpr.find(qn("w:numId")).get(qn("w:val"))
            numbering = self.doc.part.numbering_part.element
            src = next(x for x in numbering.findall(qn("w:num")) if x.get(qn("w:numId")) == nid)
            aid = src.find(qn("w:abstractNumId")).get(qn("w:val"))
        except Exception:
            return None
        used = {int(x.get(qn("w:numId"))) for x in numbering.findall(qn("w:num"))}
        new_id = str(max(used) + 1)
        num = OxmlElement("w:num")
        num.set(qn("w:numId"), new_id)
        a = OxmlElement("w:abstractNumId")
        a.set(qn("w:val"), aid)
        num.append(a)
        ov = OxmlElement("w:lvlOverride")
        ov.set(qn("w:ilvl"), "0")
        so = OxmlElement("w:startOverride")
        so.set(qn("w:val"), "1")
        ov.append(so)
        num.append(ov)
        numbering.append(num)
        return new_id

    def _set_num(self, p, num_id: str):
        ppr = p._p.get_or_add_pPr()
        numpr = OxmlElement("w:numPr")
        il = OxmlElement("w:ilvl")
        il.set(qn("w:val"), "0")
        ni = OxmlElement("w:numId")
        ni.set(qn("w:val"), num_id)
        numpr.append(il)
        numpr.append(ni)
        ppr.append(numpr)

    def _para_attrs(self, p, attrs: dict, listed: bool = False):
        al = attrs.get("textAlign")
        if al in ALIGN_OUT and al != "left":
            p.alignment = ALIGN_OUT[al]
        lh = attrs.get("lineHeight")
        if lh:
            try:
                p.paragraph_format.line_spacing = max(0.5, min(float(lh), 4.0))
            except (TypeError, ValueError):
                pass
        ind = attrs.get("indent")
        if ind and not listed:
            try:
                p.paragraph_format.left_indent = Emu(INDENT_EMU * max(0, min(int(ind), 8)))
            except (TypeError, ValueError):
                pass

    def table(self, n: dict, container):
        rows = [r for r in (n.get("content") or []) if r.get("type") == "tableRow"]
        if not rows:
            return
        widths = [sum(int((c.get("attrs") or {}).get("colspan") or 1) for c in r.get("content") or []) for r in rows]
        ncols = max(1, max(widths))
        target = container if container is not None else self.doc
        tbl = target.add_table(rows=len(rows), cols=ncols)
        try:
            tbl.style = self.doc.styles["Table Grid"]
        except KeyError:
            pass
        for ri, r in enumerate(rows):
            ci = 0
            is_header_row = all(c.get("type") == "tableHeader" for c in r.get("content") or [])
            if is_header_row and ri == 0:
                trpr = tbl.rows[0]._tr.get_or_add_trPr()
                trpr.append(OxmlElement("w:tblHeader"))
            for cell_node in r.get("content") or []:
                if ci >= ncols:
                    break
                span = max(1, int((cell_node.get("attrs") or {}).get("colspan") or 1))
                cell = tbl.cell(ri, ci)
                if span > 1 and ci + span - 1 < ncols:
                    cell = cell.merge(tbl.cell(ri, ci + span - 1))
                # The cell starts with one empty paragraph; write into it first.
                first_p = cell.paragraphs[0]
                used_first = False
                for child in cell_node.get("content") or []:
                    if child.get("type") in ("paragraph", "heading") and not used_first:
                        self._para_attrs(first_p, child.get("attrs") or {})
                        self.inline(first_p, child.get("content") or [],
                                    bold=cell_node.get("type") == "tableHeader")
                        used_first = True
                    else:
                        self.block(child, cell)
                if cell_node.get("type") == "tableHeader":
                    tcpr = cell._tc.get_or_add_tcPr()
                    shd = OxmlElement("w:shd")
                    shd.set(qn("w:val"), "clear")
                    shd.set(qn("w:color"), "auto")
                    shd.set(qn("w:fill"), "EEF2F7")
                    tcpr.append(shd)
                ci += span

    # ---- inline
    def inline(self, p, nodes: list[dict], bold: bool = False):
        for n in nodes:
            t = n.get("type")
            if t == "text":
                self._text(p, n.get("text") or "", n.get("marks") or [], bold)
            elif t == "hardBreak":
                p.add_run().add_break()
            elif t == "image":
                self._image(p, n.get("attrs") or {})

    def _text(self, p, text: str, marks: list[dict], force_bold: bool):
        link = next(((m.get("attrs") or {}).get("href") for m in marks if m.get("type") == "link"), None)
        parts = text.split("\t")
        runs = []
        for i, part in enumerate(parts):
            if i:
                r = self._run(p, "", marks, force_bold, link)
                r.add_tab()
                runs.append(r)
            if part:
                runs.append(self._run(p, part, marks, force_bold, link))
        for m in marks:
            if m.get("type") == "comment":
                cid = str((m.get("attrs") or {}).get("commentId") or "")
                if cid in self.comments:
                    self.comment_runs.setdefault(cid, []).extend(runs)

    def _run(self, p, text: str, marks: list[dict], force_bold: bool, link: str | None):
        if link:
            run = self._hyperlink_run(p, link, text)
        else:
            run = p.add_run(text)
        f = run.font
        if force_bold:
            f.bold = True
        for m in marks:
            mt, a = m.get("type"), m.get("attrs") or {}
            if mt == "bold":
                f.bold = True
            elif mt == "italic":
                f.italic = True
            elif mt == "underline":
                f.underline = True
            elif mt == "strike":
                f.strike = True
            elif mt == "superscript":
                f.superscript = True
            elif mt == "subscript":
                f.subscript = True
            elif mt == "textStyle":
                rgb = _rgb(a.get("color") or "")
                if rgb:
                    f.color.rgb = RGBColor(*rgb)
                fam = (a.get("fontFamily") or "").split(",")[0].strip().strip("'\"")
                if fam:
                    f.name = fam[:60]
                    rpr = run._r.get_or_add_rPr()
                    fonts = rpr.find(qn("w:rFonts"))
                    if fonts is not None:
                        for k in ("w:eastAsia", "w:cs", "w:hAnsi"):
                            fonts.set(qn(k), f.name)
                size = str(a.get("fontSize") or "")
                msz = re.match(r"^\s*([\d.]+)\s*(pt|px)?\s*$", size)
                if msz:
                    v = float(msz[1])
                    if msz[2] == "px":
                        v = v * 0.75
                    if 1 <= v <= 400:
                        f.size = Pt(v)
            elif mt == "highlight":
                col = a.get("color") or "#FFFF00"
                name = next((k for k, v in HIGHLIGHT_HEX.items() if v.lower() == str(col).lower()), None)
                rpr = run._r.get_or_add_rPr()
                if name:
                    hl = OxmlElement("w:highlight")
                    hl.set(qn("w:val"), name)
                    rpr.append(hl)
                else:
                    rgb = _rgb(col)
                    if rgb:
                        shd = OxmlElement("w:shd")
                        shd.set(qn("w:val"), "clear")
                        shd.set(qn("w:color"), "auto")
                        shd.set(qn("w:fill"), "%02X%02X%02X" % rgb)
                        rpr.append(shd)
        if link:
            f.underline = True if f.underline is None else f.underline
            if f.color.rgb is None:
                f.color.rgb = RGBColor(0x11, 0x55, 0xCC)
        return run

    def _hyperlink_run(self, p, href: str, text: str):
        from docx.opc.constants import RELATIONSHIP_TYPE as RT
        from docx.text.run import Run
        h = OxmlElement("w:hyperlink")
        if href.startswith("#"):
            h.set(qn("w:anchor"), href[1:])
        else:
            rid = p.part.relate_to(href, RT.HYPERLINK, is_external=True)
            h.set(qn("r:id"), rid)
        r = OxmlElement("w:r")
        t = OxmlElement("w:t")
        t.text = text
        t.set(qn("xml:space"), "preserve")
        r.append(t)
        h.append(r)
        p._p.append(h)
        return Run(r, p)

    def _image(self, p, attrs: dict):
        src = str(attrs.get("src") or "")
        m = re.match(r"^data:(image/[\w.+-]+);base64,(.+)$", src, re.S)
        if not m:
            return
        try:
            raw = base64.b64decode(m[2], validate=False)
        except Exception:
            return
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            return
        width_px = attrs.get("width")
        try:
            width_px = int(float(width_px)) if width_px else None
        except (TypeError, ValueError):
            width_px = None
        cap = self.content_width_px
        if not width_px or width_px > cap:
            width_px = cap
        try:
            p.add_run().add_picture(io.BytesIO(raw), width=Emu(width_px * EMU_PER_PX))
        except Exception:
            # A format Word cannot hold (WebP, SVG): convert through Pillow.
            try:
                from PIL import Image
                im = Image.open(io.BytesIO(raw))
                buf = io.BytesIO()
                im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB").save(buf, format="PNG")
                buf.seek(0)
                p.add_run().add_picture(buf, width=Emu(width_px * EMU_PER_PX))
            except Exception:
                pass

    def finish(self) -> bytes:
        for cid, runs in self.comment_runs.items():
            c = self.comments[cid]
            if c.get("resolved") or not runs:
                continue
            try:
                com = self.doc.add_comment(runs, text=str(c.get("text") or ""),
                                           author=str(c.get("author") or "SafeNest")[:60] or "SafeNest",
                                           initials="".join(w[:1] for w in str(c.get("author") or "S").split()[:2]).upper() or "S")
                for rep in c.get("replies") or []:
                    com.add_paragraph(f"↳ {rep.get('author') or 'Reply'}: {rep.get('text') or ''}")
            except Exception as exc:
                print(f"[docfile] comment {cid} not written: {exc!r}")
        if not self.doc.element.body.findall(qn("w:p")) and not self.doc.element.body.findall(qn("w:tbl")):
            self.doc.add_paragraph()
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def write_docx(tree: dict, meta: dict) -> bytes:
    """A .docx from the editor's tree and meta."""
    if not isinstance(tree, dict) or tree.get("type") != "doc":
        raise DocError("That is not a document")
    w = _Writer(meta if isinstance(meta, dict) else {})
    w.blocks(tree.get("content") or [])
    # A body must end with a paragraph after a table, or Word reports damage.
    body = w.doc.element.body
    kids = [k for k in body.iterchildren() if k.tag != qn("w:sectPr")]
    if kids and kids[-1].tag == qn("w:tbl"):
        w.doc.add_paragraph()
    return w.finish()


def plain_lines(tree: dict, limit: int = 60) -> tuple[str, list[str]]:
    """(first heading or line, the lines after it) for a card picture."""
    lines: list[str] = []

    def walk(n):
        if len(lines) >= limit:
            return
        t = n.get("type")
        if t in ("paragraph", "heading"):
            lines.append(_plain(n))
            return
        if t == "taskItem":
            lines.append(("☑ " if (n.get("attrs") or {}).get("checked") else "☐ ") + _plain(n))
            return
        if t == "listItem":
            for c in n.get("content") or []:
                if c.get("type") in ("paragraph", "heading"):
                    lines.append("• " + _plain(c))
                else:
                    walk(c)
            return
        if t == "tableRow":
            lines.append("  ".join(_plain(c) for c in n.get("content") or []))
            return
        for c in n.get("content") or []:
            walk(c)
    walk(tree)
    lines = [x for x in lines]
    head_i = next((i for i, x in enumerate(lines) if x.strip()), None)
    if head_i is None:
        return "", []
    return lines[head_i].strip(), lines[head_i + 1:]
