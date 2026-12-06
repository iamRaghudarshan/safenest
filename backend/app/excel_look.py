"""How Excel DRAWS a workbook, for an editor that is not Excel.

sheetfile.py moves cells, values and per-cell formats between an .xlsx and the
browser editor (Univer). That alone is not what you see in Excel, for three
reasons this module answers:

1. COLOURS ARE THEME REFERENCES. A cell coloured "Blue, Accent 1, Lighter 80%"
   stores `theme=4 tint=0.8`, not a colour. The colour comes from the file's
   own theme (xl/theme/theme1.xml). Excel 2023+ ships a different default theme
   from Excel 2013 (accent 1 is #156082, not #4472C4), so a fixed table of
   colours was wrong for every new workbook. `Palette` reads the file's theme.

2. "FORMAT AS TABLE" IS NOT CELL FORMATTING. The banded rows, the coloured
   header and the borders of an Excel table are drawn from a table STYLE
   (TableStyleMedium2, ...) at display time; the cells themselves are usually
   plain. `table_looks` draws them the way Excel does, from Excel's own
   built-in style definitions (excel_table_styles.py) or the workbook's custom
   ones, underneath whatever the cell sets for itself.

3. CONDITIONAL FORMATTING IS RULES. `cf_to_univer` turns Excel's rules into
   Univer's conditional-formatting model so they are drawn live and follow
   edits; `cf_from_univer` turns an edited set back into Excel's rules.

Pure: openpyxl objects and dictionaries in, dictionaries out.
"""
from __future__ import annotations

import colorsys
import json
import re
import xml.etree.ElementTree as ET
from typing import Any

from openpyxl.styles.colors import COLOR_INDEX

from .excel_table_styles import STYLES as BUILTIN_TABLE_STYLES

#: The default Office theme of Excel 2013-2022, by THEME INDEX as a cell uses
#: it: 0 lt1, 1 dk1, 2 lt2, 3 dk2, 4-9 accent1-6, 10 hlink, 11 folHlink. Note
#: the order: a cell's theme=0 is lt1 (white), the reverse of how the theme
#: file lists dk1 and lt1. Used only for a file that carries no theme.
OFFICE_2013_THEME = ["FFFFFF", "000000", "E7E6E6", "44546A", "4472C4", "ED7D31",
                     "A5A5A5", "FFC000", "5B9BD5", "70AD47", "0563C1", "954F72"]

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_THEME_SLOTS = ["lt1", "dk1", "lt2", "dk2", "accent1", "accent2", "accent3",
                "accent4", "accent5", "accent6", "hlink", "folHlink"]
_HEX6 = re.compile(r"^[0-9A-Fa-f]{6}$")


def theme_colours(xml: bytes | str | None) -> list[str]:
    """The 12 theme colours of a workbook, in cell theme-index order.

    Falls back slot by slot to the 2013 Office theme, so a damaged or partial
    theme still gives a full palette.
    """
    out = list(OFFICE_2013_THEME)
    if not xml:
        return out
    raw = xml.encode("utf-8") if isinstance(xml, str) else bytes(xml)
    # A theme never needs a DTD; refusing one closes entity-expansion tricks.
    # The byte test is a fast path only — a UTF-16 file spells "<!DOCTYPE"
    # differently — so the real refusal is in the parser (safe_fromstring).
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        return out
    from .officedoc import UnsafeXml, safe_fromstring
    try:
        root = safe_fromstring(raw)
    except (ET.ParseError, UnsafeXml):
        return out
    scheme = root.find(f".//{_A}clrScheme")
    if scheme is None:
        return out
    for i, slot in enumerate(_THEME_SLOTS):
        el = scheme.find(_A + slot)
        if el is None or not len(el):
            continue
        c = el[0]
        val = c.get("val") if c.tag == _A + "srgbClr" else c.get("lastClr")
        if val and _HEX6.match(val):
            out[i] = val.upper()
    return out


def apply_tint(rgb: str, tint: float) -> str:
    """Excel's tint on a hex colour: positive lightens, negative darkens.

    On the HLS luminance only, as the spec describes, so a tinted accent keeps
    its hue. "Blue, Accent 1, Lighter 80%" of #4472C4 comes out #D9E1F2, the
    colour Excel shows.
    """
    r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if tint < 0:
        l = l * (1 + tint)
    else:
        l = l * (1 - tint) + tint
    r, g, b = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l)), s)
    return "".join(f"{round(x * 255):02X}" for x in (r, g, b))


class Palette:
    """Resolves Excel colours against one workbook's theme."""

    def __init__(self, theme: list[str] | None = None):
        self.theme = theme or list(OFFICE_2013_THEME)

    @classmethod
    def of(cls, wb) -> "Palette":
        return cls(theme_colours(getattr(wb, "loaded_theme", None)))

    def rgb(self, color) -> str | None:
        """'#RRGGBB' for an openpyxl Color, or None when it is 'no colour'."""
        if color is None:
            return None
        try:
            kind = color.type
        except AttributeError:
            return None
        rgb = None
        if kind == "rgb" and isinstance(color.rgb, str):
            raw = color.rgb.upper()
            if len(raw) not in (6, 8) or not all(c in "0123456789ABCDEF" for c in raw):
                return None
            rgb = raw[-6:]
            # openpyxl reports a missing colour as "00000000" — alpha zero.
            if len(raw) == 8 and raw[:2] == "00" and rgb == "000000":
                return None
        elif kind == "theme" and isinstance(color.theme, int) and 0 <= color.theme < len(self.theme):
            rgb = self.theme[color.theme]
        elif kind == "indexed" and isinstance(color.indexed, int) and 0 <= color.indexed < len(COLOR_INDEX):
            # 64 and 65 are "system foreground/background", which are not colours.
            if color.indexed >= 64:
                return None
            rgb = COLOR_INDEX[color.indexed][-6:]
        if rgb is None:
            return None
        tint = getattr(color, "tint", 0) or 0
        if tint:
            rgb = apply_tint(rgb, float(tint))
        return "#" + rgb

    def ref(self, d: dict | None) -> str | None:
        """'#RRGGBB' for a colour as excel_table_styles.py writes it."""
        if not isinstance(d, dict):
            return None
        rgb = None
        if "theme" in d and 0 <= int(d["theme"]) < len(self.theme):
            rgb = self.theme[int(d["theme"])]
        elif "rgb" in d and _HEX6.match(str(d["rgb"])[-6:]):
            rgb = str(d["rgb"])[-6:].upper()
        elif "indexed" in d and 0 <= int(d["indexed"]) < 64:
            rgb = COLOR_INDEX[int(d["indexed"])][-6:]
        if rgb is None:
            return None
        if d.get("tint"):
            rgb = apply_tint(rgb, float(d["tint"]))
        return "#" + rgb


# ----------------------------------------------------------------------------
# Differential formats (a table style element, a conditional format)

#: openpyxl border style name -> Univer BorderStyleTypes.
BORDER_TO_UNIVER = {
    "thin": 1, "hair": 2, "dotted": 3, "dashed": 4, "dashDot": 5, "dashDotDot": 6,
    "double": 7, "medium": 8, "mediumDashed": 9, "mediumDashDot": 10,
    "mediumDashDotDot": 11, "slantDashDot": 12, "thick": 13,
}


def _dxf_fill(fill, pal: Palette) -> str | None:
    """The colour a differential fill paints. In a dxf a solid fill keeps its
    colour in bgColor (the reverse of a cell's fill), but files written by
    other tools put it in fgColor, so either is read."""
    if fill is None:
        return None
    if getattr(fill, "patternType", None) not in (None, "solid"):
        return pal.rgb(getattr(fill, "fgColor", None))
    return pal.rgb(getattr(fill, "bgColor", None)) or pal.rgb(getattr(fill, "fgColor", None))


def dxf_to_look(dxf, pal: Palette) -> dict:
    """An openpyxl DifferentialStyle as the plain look dictionary used here:
    {"font": {"b", "i", "u", "st", "color"}, "fill": "#hex", "border": {side: (style, "#hex")}}."""
    out: dict[str, Any] = {}
    if dxf is None:
        return out
    f = getattr(dxf, "font", None)
    if f is not None:
        fd: dict[str, Any] = {}
        if f.b:
            fd["b"] = 1
        if f.i:
            fd["i"] = 1
        if f.u:
            fd["u"] = 1
        if f.strike:
            fd["st"] = 1
        c = pal.rgb(f.color)
        if c:
            fd["color"] = c
        if fd:
            out["font"] = fd
    c = _dxf_fill(getattr(dxf, "fill", None), pal)
    if c:
        out["fill"] = c
    b = getattr(dxf, "border", None)
    if b is not None:
        bd = {}
        for side in ("left", "right", "top", "bottom", "vertical", "horizontal"):
            s = getattr(b, side, None)
            if s is not None and s.style in BORDER_TO_UNIVER:
                bd[side] = (s.style, pal.rgb(s.color) or "#000000")
        if bd:
            out["border"] = bd
    return out


def _preset_look(el: dict, pal: Palette) -> dict:
    """A built-in table style element (excel_table_styles.py) as a look."""
    out: dict[str, Any] = {}
    f = el.get("font")
    if f:
        fd: dict[str, Any] = {}
        if f.get("b"):
            fd["b"] = 1
        if f.get("i"):
            fd["i"] = 1
        c = pal.ref(f.get("color"))
        if c:
            fd["color"] = c
        if fd:
            out["font"] = fd
    c = pal.ref(el.get("fill"))
    if c:
        out["fill"] = c
    bd = {}
    for side, s in (el.get("border") or {}).items():
        if s.get("s") in BORDER_TO_UNIVER:
            bd[side] = (s["s"], pal.ref(s.get("c")) or "#000000")
    if bd:
        out["border"] = bd
    if el.get("size"):
        out["size"] = int(el["size"])
    return out


def look_to_style(look: dict) -> dict:
    """A look dictionary as Univer IStyleData (bl/it/cl/bg/bd...)."""
    st: dict[str, Any] = {}
    f = look.get("font") or {}
    if f.get("b"):
        st["bl"] = 1
    if f.get("i"):
        st["it"] = 1
    if f.get("u"):
        st["ul"] = {"s": 1}
    if f.get("st"):
        st["st"] = {"s": 1}
    if f.get("color"):
        st["cl"] = {"rgb": f["color"]}
    if look.get("fill"):
        st["bg"] = {"rgb": look["fill"]}
    return st


# ----------------------------------------------------------------------------
# Excel tables ("Format as Table")

#: Table style elements in the order Excel layers them, lowest first: a later
#: element's formatting replaces an earlier one's where both say something.
_LAYER_ORDER = ["wholeTable", "firstColumnStripe", "secondColumnStripe",
                "firstRowStripe", "secondRowStripe", "lastColumn", "firstColumn",
                "headerRow", "totalRow", "firstHeaderCell", "lastHeaderCell",
                "firstTotalCell", "lastTotalCell"]


def _table_style(wb, name: str | None, pal: Palette) -> dict[str, dict]:
    """element type -> look, for a built-in or this workbook's custom style."""
    if not name:
        return {}
    custom = None
    try:
        for ts in (wb._table_styles.tableStyle or []):
            if ts.name == name:
                custom = ts
                break
    except AttributeError:
        custom = None
    if custom is not None:
        out = {}
        dxfs = wb._differential_styles
        for el in (custom.tableStyleElement or []):
            try:
                look = dxf_to_look(dxfs[el.dxfId], pal) if el.dxfId is not None else {}
            except (IndexError, TypeError):
                look = {}
            if el.size:
                look["size"] = int(el.size)
            if look:
                out[el.type] = look
        return out
    preset = BUILTIN_TABLE_STYLES.get(name)
    if not preset:
        return {}
    return {k: _preset_look(v, pal) for k, v in preset.items()}


def table_looks(ws, pal: Palette) -> dict[tuple[int, int], dict]:
    """(row, col) 0-based -> the look Excel's table style gives that cell.

    Regions follow the spec: the whole table; row stripes and column stripes
    over the DATA rows only, in bands of the element's size; first/last
    column over the full height; the header and total rows; and the four
    corner cells. A border side on a region's edge uses the element's outer
    side (top/bottom/left/right); inside the region, horizontal/vertical.
    """
    out: dict[tuple[int, int], dict] = {}
    wb = ws.parent
    try:
        tables = list(ws.tables.values())
    except AttributeError:
        return out
    for t in tables:
        info = t.tableStyleInfo
        if info is None or not info.name:
            continue
        style = _table_style(wb, info.name, pal)
        if not style:
            continue
        try:
            from openpyxl.utils.cell import range_boundaries
            c0, r0, c1, r1 = range_boundaries(t.ref)
        except Exception:
            continue
        r0, c0, r1, c1 = r0 - 1, c0 - 1, r1 - 1, c1 - 1
        hdr = 1 if t.headerRowCount is None else int(t.headerRowCount)
        tot = int(t.totalsRowCount or 0)
        d0, d1 = r0 + hdr, r1 - tot          # data rows, inclusive

        regions: list[tuple[str, int, int, int, int]] = []   # (element, top, left, bottom, right)

        def add(el, top, left, bottom, right):
            if el in style and top <= bottom and left <= right:
                regions.append((el, top, left, bottom, right))

        for el in _LAYER_ORDER:
            if el == "wholeTable":
                add(el, r0, c0, r1, c1)
            elif el in ("firstColumnStripe", "secondColumnStripe") and info.showColumnStripes:
                s1 = style.get("firstColumnStripe", {}).get("size", 1)
                s2 = style.get("secondColumnStripe", {}).get("size", 1)
                c, first = c0, True
                while c <= c1:
                    w = s1 if first else s2
                    if (el == "firstColumnStripe") == first:
                        add(el, d0, c, d1, min(c1, c + w - 1))
                    c += w
                    first = not first
            elif el in ("firstRowStripe", "secondRowStripe") and info.showRowStripes:
                s1 = style.get("firstRowStripe", {}).get("size", 1)
                s2 = style.get("secondRowStripe", {}).get("size", 1)
                r, first = d0, True
                while r <= d1:
                    h = s1 if first else s2
                    if (el == "firstRowStripe") == first:
                        add(el, r, c0, min(d1, r + h - 1), c1)
                    r += h
                    first = not first
            elif el == "lastColumn" and info.showLastColumn:
                add(el, r0, c1, r1, c1)
            elif el == "firstColumn" and info.showFirstColumn:
                add(el, r0, c0, r1, c0)
            elif el == "headerRow" and hdr:
                add(el, r0, c0, r0 + hdr - 1, c1)
            elif el == "totalRow" and tot:
                add(el, r1 - tot + 1, c0, r1, c1)
            elif el == "firstHeaderCell" and hdr and info.showFirstColumn:
                add(el, r0, c0, r0, c0)
            elif el == "lastHeaderCell" and hdr and info.showLastColumn:
                add(el, r0, c1, r0, c1)
            elif el == "firstTotalCell" and tot and info.showFirstColumn:
                add(el, r1, c0, r1, c0)
            elif el == "lastTotalCell" and tot and info.showLastColumn:
                add(el, r1, c1, r1, c1)

        for el, top, left, bottom, right in regions:
            look = style[el]
            font, fill, border = look.get("font"), look.get("fill"), look.get("border") or {}
            for r in range(top, bottom + 1):
                for c in range(left, right + 1):
                    cur = out.setdefault((r, c), {})
                    if font:
                        cur.setdefault("font", {}).update(font)
                    if fill:
                        cur["fill"] = fill
                    if border:
                        sides = {
                            "t": border.get("top") if r == top else border.get("horizontal"),
                            "b": border.get("bottom") if r == bottom else border.get("horizontal"),
                            "l": border.get("left") if c == left else border.get("vertical"),
                            "r": border.get("right") if c == right else border.get("vertical"),
                        }
                        for k, v in sides.items():
                            if v:
                                cur.setdefault("border", {})[k] = v
    return out


def merge_table_look(st: dict | None, look: dict) -> dict:
    """A cell's own Univer style with its table look UNDERNEATH it.

    Direct formatting wins over a table style in Excel, so the look only fills
    what the cell leaves unset: no fill of its own, the automatic font colour,
    a border side it does not draw. Bold and italic add.
    """
    out = dict(st or {})
    base = look_to_style(look)
    # What came from the table and not from the cell, recorded beside it as
    # TABLE_LOOK_KEY. A save strips exactly these back off (strip_table_look),
    # so the table's look is never written into the cells — Excel keeps
    # drawing it from the table style, and re-bands the stripes when rows are
    # added — while anything the person sets on the cell is kept.
    taken: dict[str, Any] = {}
    if "bg" not in out and "bg" in base:
        out["bg"] = taken["bg"] = base["bg"]
    if "cl" not in out and "cl" in base:
        out["cl"] = taken["cl"] = base["cl"]
    for k in ("bl", "it"):
        if base.get(k) and not out.get(k):
            out[k] = taken[k] = 1
    tb = look.get("border") or {}
    if tb:
        bd = dict(out.get("bd") or {})
        tbd = {}
        for side, (style, colour) in tb.items():
            if side not in bd:
                bd[side] = tbd[side] = {"s": BORDER_TO_UNIVER[style], "cl": {"rgb": colour}}
        out["bd"] = bd
        if tbd:
            taken["bd"] = tbd
    if taken:
        out[TABLE_LOOK_KEY] = taken
    return out


#: The style member that records which parts of a style a table drew.
TABLE_LOOK_KEY = "xtl"


def strip_table_look(st: dict | None) -> dict:
    """A cell's style with the table's contribution removed — the formatting
    the CELL itself carries. A part the person has since changed (a different
    fill on a banded row) no longer equals what the table drew, so it stays."""
    if not isinstance(st, dict):
        return {}
    out = {k: v for k, v in st.items() if k != TABLE_LOOK_KEY}
    taken = st.get(TABLE_LOOK_KEY)
    if not isinstance(taken, dict):
        return out
    for k in ("bg", "cl", "bl", "it"):
        if k in taken and _same(out.get(k), taken[k]):
            out.pop(k, None)
    tbd = taken.get("bd")
    if isinstance(tbd, dict) and isinstance(out.get("bd"), dict):
        bd = dict(out["bd"])
        for side, v in tbd.items():
            if _same(bd.get(side), v):
                bd.pop(side, None)
        if bd:
            out["bd"] = bd
        else:
            out.pop("bd", None)
    return out


def _same(a, b) -> bool:
    """Equal, reading colours case-insensitively (the editor may lower-case)."""
    return json.dumps(a, sort_keys=True).lower() == json.dumps(b, sort_keys=True).lower()


def sync_table_headers(ws) -> None:
    """Make each table's column names match its header cells.

    Excel requires them to agree: a header renamed in the editor but not in
    the table definition is a file Excel opens with "We found a problem with
    some content" and then repairs. Names must be unique and non-empty, as
    Excel's own renaming makes them.
    """
    try:
        tables = list(ws.tables.values())
    except AttributeError:
        return
    from openpyxl.utils.cell import range_boundaries
    for t in tables:
        if t.headerRowCount == 0:
            continue
        try:
            c0, r0, c1, _ = range_boundaries(t.ref)
        except Exception:
            continue
        cols = list(t.tableColumns or [])
        if len(cols) != c1 - c0 + 1:
            continue
        seen: set[str] = set()
        for i, col in enumerate(cols):
            cell = ws.cell(row=r0, column=c0 + i)
            v = cell.value
            name = "" if v is None else (str(v) if not isinstance(v, float) or not v.is_integer() else str(int(v)))
            name = name.replace("\n", " ").strip() or f"Column{i + 1}"
            base, n = name, 2
            while name.lower() in seen:
                name = f"{base}{n}"
                n += 1
            seen.add(name.lower())
            if col.name != name:
                col.name = name
            # The header cell must hold the name as TEXT, as Excel writes it.
            if cell.value != name:
                cell.value = name


# ----------------------------------------------------------------------------
# Conditional formatting: Excel rules <-> Univer's model

CF_PLUGIN = "SHEET_CONDITIONAL_FORMATTING_PLUGIN"

_NUM_OPS = {"greaterThan", "greaterThanOrEqual", "lessThan", "lessThanOrEqual",
            "equal", "notEqual", "between", "notBetween"}
_FORMULA_OPS = {"greaterThan": ">", "greaterThanOrEqual": ">=", "lessThan": "<",
                "lessThanOrEqual": "<=", "equal": "=", "notEqual": "<>"}
_TEXT_TYPES = {"containsText": "containsText", "notContainsText": "notContainsText",
               "beginsWith": "beginsWith", "endsWith": "endsWith",
               "containsBlanks": "containsBlanks", "notContainsBlanks": "notContainsBlanks",
               "containsErrors": "containsErrors", "notContainsErrors": "notContainsErrors"}
_TIME_PERIODS = {"today", "yesterday", "tomorrow", "last7Days", "thisMonth",
                 "lastMonth", "nextMonth", "thisWeek", "lastWeek", "nextWeek"}
_CFVO_TO_UNIVER = {"min": "min", "max": "max", "num": "num", "percent": "percent",
                   "percentile": "percentile", "formula": "formula"}
_ICON_SETS = {"3Arrows", "3ArrowsGray", "4Arrows", "4ArrowsGray", "5Arrows",
              "5ArrowsGray", "3Triangles", "3TrafficLights1", "3Signs",
              "3TrafficLights2", "4RedToBlack", "4TrafficLights", "3Symbols",
              "3Symbols2", "3Flags", "4Rating", "5Rating", "5Quarters", "5Boxes",
              "3Stars"}


def _num(s):
    try:
        f = float(str(s))
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def _cfvo(o) -> dict:
    t = _CFVO_TO_UNIVER.get(getattr(o, "type", None) or "", "num")
    out: dict[str, Any] = {"type": t}
    val = getattr(o, "val", None)
    if t in ("num", "percent", "percentile"):
        n = _num(val)
        if n is not None:
            out["value"] = n
        elif val is not None:
            out = {"type": "formula", "value": "=" + str(val).lstrip("=")}
    elif t == "formula" and val is not None:
        out["value"] = "=" + str(val).lstrip("=")
    return out


def _ranges(sqref) -> list[dict]:
    out = []
    for rng in getattr(sqref, "ranges", []) or []:
        out.append({"startRow": rng.min_row - 1, "endRow": rng.max_row - 1,
                    "startColumn": rng.min_col - 1, "endColumn": rng.max_col - 1})
    return out


def _top_left(ranges: list[dict]) -> str:
    from openpyxl.utils import get_column_letter
    r = ranges[0]
    return f"{get_column_letter(r['startColumn'] + 1)}{r['startRow'] + 1}"


def _rule_to_univer(rule, ranges: list[dict], pal: Palette) -> dict | None:
    """One Excel rule as a Univer rule config, or None when it has no equivalent."""
    t = rule.type
    style = look_to_style(dxf_to_look(rule.dxf, pal)) if rule.dxf is not None else {}
    fx = [str(f) for f in (rule.formula or [])]
    if t == "cellIs" and rule.operator in _NUM_OPS:
        nums = [_num(f) for f in fx]
        if all(n is not None for n in nums) and nums:
            if rule.operator in ("between", "notBetween"):
                if len(nums) < 2:
                    return None
                return {"type": "highlightCell", "subType": "number", "operator": rule.operator,
                        "value": [nums[0], nums[1]], "style": style}
            return {"type": "highlightCell", "subType": "number", "operator": rule.operator,
                    "value": nums[0], "style": style}
        # Against text or a reference: the same test, as a formula from the
        # range's top-left cell, which is how Excel evaluates it.
        cell = _top_left(ranges)
        if rule.operator in ("between", "notBetween") and len(fx) >= 2:
            f = f"AND({cell}>={fx[0]},{cell}<={fx[1]})"
            if rule.operator == "notBetween":
                f = f"NOT({f})"
        elif rule.operator in _FORMULA_OPS and fx:
            f = f"{cell}{_FORMULA_OPS[rule.operator]}{fx[0]}"
        else:
            return None
        return {"type": "highlightCell", "subType": "formula", "value": "=" + f, "style": style}
    if t == "expression" and fx:
        return {"type": "highlightCell", "subType": "formula", "value": "=" + fx[0].lstrip("="),
                "style": style}
    if t in _TEXT_TYPES:
        out = {"type": "highlightCell", "subType": "text", "operator": _TEXT_TYPES[t], "style": style}
        if rule.text is not None:
            out["value"] = str(rule.text)
        return out
    if t == "duplicateValues":
        return {"type": "highlightCell", "subType": "duplicateValues", "style": style}
    if t == "uniqueValues":
        return {"type": "highlightCell", "subType": "uniqueValues", "style": style}
    if t == "top10":
        return {"type": "highlightCell", "subType": "rank", "isBottom": bool(rule.bottom),
                "isPercent": bool(rule.percent), "value": int(rule.rank or 10), "style": style}
    if t == "aboveAverage":
        above = rule.aboveAverage is None or bool(rule.aboveAverage)
        eq = bool(rule.equalAverage)
        op = ("greaterThanOrEqual" if eq else "greaterThan") if above else \
             ("lessThanOrEqual" if eq else "lessThan")
        return {"type": "highlightCell", "subType": "average", "operator": op, "style": style}
    if t == "timePeriod" and rule.timePeriod in _TIME_PERIODS:
        return {"type": "highlightCell", "subType": "timePeriod", "operator": rule.timePeriod,
                "style": style}
    if t == "colorScale" and rule.colorScale is not None:
        cs = rule.colorScale
        cfvo, colours = list(cs.cfvo or []), list(cs.color or [])
        if len(cfvo) < 2 or len(cfvo) != len(colours):
            return None
        return {"type": "colorScale", "config": [
            {"index": i, "color": pal.rgb(colours[i]) or "#FFFFFF", "value": _cfvo(cfvo[i])}
            for i in range(len(cfvo))]}
    if t == "dataBar" and rule.dataBar is not None:
        db = rule.dataBar
        cfvo = list(db.cfvo or [])
        if len(cfvo) < 2:
            return None
        return {"type": "dataBar", "isShowValue": db.showValue is not False, "config": {
            "min": _cfvo(cfvo[0]), "max": _cfvo(cfvo[1]),
            # Excel 2010+ draws data bars as a gradient unless told otherwise.
            "isGradient": True,
            "positiveColor": pal.rgb(db.color) or "#638EC6",
            "nativeColor": "#FF0000"}}
    if t == "iconSet" and rule.iconSet is not None:
        ic = rule.iconSet
        name = ic.iconSet or "3TrafficLights1"
        cfvo = list(ic.cfvo or [])
        if name not in _ICON_SETS or len(cfvo) < 2:
            return None
        n = len(cfvo)
        config = []
        # Excel lists thresholds lowest first; Univer lists icons best first.
        for k, i in enumerate(range(n - 1, 0, -1)):
            gte = getattr(cfvo[i], "gte", None)
            config.append({"operator": "greaterThan" if gte is False else "greaterThanOrEqual",
                           "value": _cfvo(cfvo[i]), "iconType": name,
                           "iconId": str(n - 1 - k if ic.reverse else k)})
        config.append({"operator": "lessThanOrEqual",
                       "value": {"type": "num", "value": 9007199254740991},
                       "iconType": name, "iconId": str(0 if ic.reverse else n - 1)})
        return {"type": "iconSet", "isShowValue": ic.showValue is not False, "config": config}
    return None


def cf_to_univer(ws, pal: Palette) -> tuple[list[dict], list]:
    """(Univer rules for this sheet, highest priority first; the Excel rules
    that have no Univer equivalent and must be carried through a save untouched)."""
    found = []
    kept = []
    try:
        blocks = list(ws.conditional_formatting)
    except Exception:
        return [], []
    for block in blocks:
        ranges = _ranges(block.sqref)
        if not ranges:
            continue
        for rule in block.rules:
            conv = None
            try:
                conv = _rule_to_univer(rule, ranges, pal)
            except Exception:
                conv = None
            if conv is None:
                kept.append((block.sqref, rule))
                continue
            found.append((rule.priority or 0, ranges, bool(rule.stopIfTrue), conv))
    found.sort(key=lambda x: x[0])
    out = [{"cfId": f"x{i + 1}", "ranges": ranges, "stopIfTrue": stop, "rule": conv}
           for i, (_, ranges, stop, conv) in enumerate(found)]
    return out, kept


# -- back again ---------------------------------------------------------------

def _hex(value) -> str | None:
    if not isinstance(value, str):
        return None
    m = re.match(r"^#?([0-9a-fA-F]{6})", value.strip())
    if m:
        return m.group(1).upper()
    m = re.match(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", value.strip())
    if m:
        return "".join(f"{max(0, min(255, int(x))):02X}" for x in m.groups())
    m = re.match(r"^#([0-9a-fA-F]{3})$", value.strip())
    if m:
        return "".join(ch * 2 for ch in m.group(1)).upper()
    return None


def _style_to_dxf(style: dict):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.styles.differential import DifferentialStyle
    font_kw: dict[str, Any] = {}
    if not isinstance(style, dict):
        style = {}
    if style.get("bl"):
        font_kw["b"] = True
    if style.get("it"):
        font_kw["i"] = True
    if isinstance(style.get("ul"), dict) and style["ul"].get("s"):
        font_kw["u"] = "single"
    if isinstance(style.get("st"), dict) and style["st"].get("s"):
        font_kw["strike"] = True
    cl = _hex((style.get("cl") or {}).get("rgb")) if isinstance(style.get("cl"), dict) else None
    if cl:
        font_kw["color"] = "FF" + cl
    bg = _hex((style.get("bg") or {}).get("rgb")) if isinstance(style.get("bg"), dict) else None
    return DifferentialStyle(
        font=Font(**font_kw) if font_kw else None,
        fill=PatternFill(patternType="solid", bgColor="FF" + bg, fgColor="FF" + bg) if bg else None)


def _cfvo_back(v: dict):
    from openpyxl.formatting.rule import FormatObject
    t = (v or {}).get("type") or "num"
    val = (v or {}).get("value")
    if t in ("min", "max"):
        return FormatObject(type=t)
    if isinstance(val, str):
        val = val.lstrip("=")
    return FormatObject(type=t if t in ("num", "percent", "percentile", "formula") else "num",
                        val=val if val is not None else 0)


def _rule_from_univer(cfg: dict, ranges: list[dict], priority: int, stop: bool):
    from openpyxl.formatting.rule import ColorScale, DataBar, IconSet, Rule
    from openpyxl.styles.colors import Color
    t = cfg.get("type")
    kw: dict[str, Any] = {"priority": priority}
    if stop:
        kw["stopIfTrue"] = True
    if t == "highlightCell":
        dxf = _style_to_dxf(cfg.get("style") or {})
        sub = cfg.get("subType")
        op = cfg.get("operator")
        if sub == "number" and op in _NUM_OPS:
            val = cfg.get("value")
            fx = [str(x) for x in val] if isinstance(val, list) else [str(val if val is not None else 0)]
            return Rule(type="cellIs", operator=op, formula=fx, dxf=dxf, **kw)
        if sub == "formula" and cfg.get("value"):
            return Rule(type="expression", formula=[str(cfg["value"]).lstrip("=")], dxf=dxf, **kw)
        if sub == "text" and op in _TEXT_TYPES.values():
            cell = _top_left(ranges)
            text = str(cfg.get("value") or "")
            q = text.replace('"', '""')
            fx = {
                "containsText": f'NOT(ISERROR(SEARCH("{q}",{cell})))',
                "notContainsText": f'ISERROR(SEARCH("{q}",{cell}))',
                "beginsWith": f'LEFT({cell},LEN("{q}"))="{q}"',
                "endsWith": f'RIGHT({cell},LEN("{q}"))="{q}"',
                "containsBlanks": f"LEN(TRIM({cell}))=0",
                "notContainsBlanks": f"LEN(TRIM({cell}))>0",
                "containsErrors": f"ISERROR({cell})",
                "notContainsErrors": f"NOT(ISERROR({cell}))",
            }
            if op in ("equal", "notEqual"):
                return Rule(type="cellIs", operator=op, formula=[f'"{q}"'], dxf=dxf, **kw)
            r = Rule(type=op, formula=[fx[op]], dxf=dxf, **kw)
            if op in ("containsText", "notContainsText", "beginsWith", "endsWith"):
                r.text = text
                r.operator = op if op != "notContainsText" else "notContains"
            return r
        if sub == "duplicateValues":
            return Rule(type="duplicateValues", dxf=dxf, **kw)
        if sub == "uniqueValues":
            return Rule(type="uniqueValues", dxf=dxf, **kw)
        if sub == "rank":
            return Rule(type="top10", rank=int(cfg.get("value") or 10),
                        bottom=bool(cfg.get("isBottom")) or None,
                        percent=bool(cfg.get("isPercent")) or None, dxf=dxf, **kw)
        if sub == "average":
            above = op in ("greaterThan", "greaterThanOrEqual")
            eq = op in ("greaterThanOrEqual", "lessThanOrEqual")
            return Rule(type="aboveAverage", aboveAverage=None if above else False,
                        equalAverage=True if eq else None, dxf=dxf, **kw)
        if sub == "timePeriod" and op in _TIME_PERIODS:
            cell = _top_left(ranges)
            fx = {"today": f"FLOOR({cell},1)=TODAY()",
                  "yesterday": f"FLOOR({cell},1)=TODAY()-1",
                  "tomorrow": f"FLOOR({cell},1)=TODAY()+1",
                  "last7Days": f"AND(TODAY()-FLOOR({cell},1)<=6,FLOOR({cell},1)<=TODAY())",
                  "thisMonth": f"AND(MONTH({cell})=MONTH(TODAY()),YEAR({cell})=YEAR(TODAY()))",
                  "lastMonth": f"AND(MONTH({cell})=MONTH(EDATE(TODAY(),0-1)),YEAR({cell})=YEAR(EDATE(TODAY(),0-1)))",
                  "nextMonth": f"AND(MONTH({cell})=MONTH(EDATE(TODAY(),0+1)),YEAR({cell})=YEAR(EDATE(TODAY(),0+1)))",
                  "thisWeek": f"AND(TODAY()-ROUNDDOWN({cell},0)<=WEEKDAY(TODAY())-1,ROUNDDOWN({cell},0)-TODAY()<=7-WEEKDAY(TODAY()))",
                  "lastWeek": f"AND(TODAY()-ROUNDDOWN({cell},0)>=(WEEKDAY(TODAY())),TODAY()-ROUNDDOWN({cell},0)<(WEEKDAY(TODAY())+7))",
                  "nextWeek": f"AND(ROUNDDOWN({cell},0)-TODAY()>(7-WEEKDAY(TODAY())),ROUNDDOWN({cell},0)-TODAY()<(15-WEEKDAY(TODAY())))"}
            return Rule(type="timePeriod", timePeriod=op, formula=[fx[op]], dxf=dxf, **kw)
        return None
    if t == "colorScale":
        cfg_list = sorted(cfg.get("config") or [], key=lambda x: x.get("index", 0))
        if len(cfg_list) < 2:
            return None
        cs = ColorScale(cfvo=[_cfvo_back(c.get("value")) for c in cfg_list],
                        color=[Color(rgb="FF" + (_hex(c.get("color")) or "FFFFFF")) for c in cfg_list])
        return Rule(type="colorScale", colorScale=cs, **kw)
    if t == "dataBar":
        c = cfg.get("config") or {}
        db = DataBar(cfvo=[_cfvo_back(c.get("min")), _cfvo_back(c.get("max"))],
                     color=Color(rgb="FF" + (_hex(c.get("positiveColor")) or "638EC6")),
                     showValue=None if cfg.get("isShowValue", True) else False)
        return Rule(type="dataBar", dataBar=db, **kw)
    if t == "iconSet":
        items = cfg.get("config") or []
        if len(items) < 2:
            return None
        name = items[0].get("iconType")
        if name not in _ICON_SETS:
            return None
        n = len(items)
        cfvo = [_cfvo_back({"type": "percent", "value": 0})]
        for it in reversed(items[:-1]):
            fo = _cfvo_back(it.get("value"))
            if it.get("operator") == "greaterThan":
                fo.gte = False
            cfvo.append(fo)
        reverse = items[0].get("iconId") not in (None, "0") and str(items[0].get("iconId")) == str(n - 1)
        ic = IconSet(iconSet=name, cfvo=cfvo, showValue=None if cfg.get("isShowValue", True) else False,
                     reverse=True if reverse else None)
        return Rule(type="iconSet", iconSet=ic, **kw)
    return None


def cf_from_univer(ws, rules: list[dict], base_rules: list[dict], original) -> None:
    """Replace this sheet's conditional formatting with the editor's rules.

    A rule the editor left exactly as it was loaded keeps the ORIGINAL Excel
    rule object, so nothing about it is re-derived; only new or changed rules
    are converted. Rules Excel has that the editor cannot show (`original`'s
    kept list) are carried through untouched.
    """
    from openpyxl.formatting.formatting import ConditionalFormattingList
    from openpyxl.utils import get_column_letter
    base_by_id = {r.get("cfId"): r for r in base_rules}
    orig_by_id = original.get("by_id", {})
    new = ConditionalFormattingList()
    priority = 1

    def sqref(ranges):
        parts = []
        for r in ranges:
            a = f"{get_column_letter(r['startColumn'] + 1)}{r['startRow'] + 1}"
            b = f"{get_column_letter(r['endColumn'] + 1)}{r['endRow'] + 1}"
            parts.append(a if a == b else f"{a}:{b}")
        return " ".join(parts)

    for r in rules:
        ranges = [x for x in (r.get("ranges") or []) if isinstance(x, dict)
                  and all(isinstance(x.get(k), int) and x.get(k) >= 0
                          for k in ("startRow", "endRow", "startColumn", "endColumn"))]
        if not ranges:
            continue
        cid = r.get("cfId")
        same = cid in base_by_id and _canon(base_by_id[cid]) == _canon(r) and cid in orig_by_id
        if same:
            rule = orig_by_id[cid]
            rule.priority = priority
        else:
            try:
                rule = _rule_from_univer(r.get("rule") or {}, ranges, priority, bool(r.get("stopIfTrue")))
            except Exception:
                rule = None
            if rule is None:
                continue
        new.add(sqref(ranges), rule)
        priority += 1
    for ref, rule in original.get("kept", []):
        rule.priority = priority
        new.add(str(ref), rule)
        priority += 1
    ws.conditional_formatting = new


def original_cf(ws) -> dict:
    """The Excel rule objects behind cf_to_univer's ids, for cf_from_univer."""
    try:
        blocks = list(ws.conditional_formatting)
    except Exception:
        return {"by_id": {}, "kept": []}
    found, kept = [], []
    pal = Palette()
    for block in blocks:
        ranges = _ranges(block.sqref)
        for rule in block.rules:
            try:
                conv = _rule_to_univer(rule, ranges, pal) if ranges else None
            except Exception:
                conv = None
            if conv is None:
                kept.append((block.sqref, rule))
            else:
                found.append((rule.priority or 0, rule))
    found.sort(key=lambda x: x[0])
    return {"by_id": {f"x{i + 1}": rule for i, (_, rule) in enumerate(found)}, "kept": kept}


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"), default=str)
