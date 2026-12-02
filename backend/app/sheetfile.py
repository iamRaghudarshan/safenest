"""A spreadsheet file as the editor sees it, and back again.

WHAT THIS IS FOR. Documents could already SHOW an .xlsx — officedoc.py reads the
first sheet's cells as text. This is the other half: the editor in the browser
needs the whole workbook — every sheet, the formulas as formulas, bold and
colours and borders, merged cells, column widths, frozen panes — and it needs
to hand the result back so the file on disk is a real .xlsx again, openable in
Excel on any machine. Both directions live here, with no I/O: bytes in, a
dictionary out, and the reverse. The router does the files and the database.

THE SHAPE IN THE MIDDLE IS THE EDITOR'S OWN. The browser editor is Univer, and
the dictionary here is its `IWorkbookData` exactly — sheets keyed by id,
`cellData[row][col] = {v, t, f, s}`, a `styles` table, `mergeData`, `freeze`.
Choosing the editor's model rather than inventing a neutral one means the
browser does no conversion at all: what the server sends is loaded as-is, and
what the editor saves is sent back as-is. One translation, on one side, in one
language with a test suite.

WHY openpyxl AND NOT THE STDLIB READER. officedoc.py reads XML by hand because a
preview needs twenty lines of text and nothing else. An editor needs styles,
which in OOXML are an index into a table of indexes into other tables — fonts,
fills, borders, number formats, cell-xfs — and WRITING them back correctly is a
few thousand lines of spec. openpyxl is pure Python, MIT, 1 MB, and has done
that correctly for fifteen years.

WHAT A ROUND TRIP KEEPS AND WHAT IT LOSES. Kept: values, formulas, number
formats, fonts, fills, borders, alignment, wrapping, rotation, merges, column
widths, row heights, hidden rows and columns, frozen panes, sheet names, tab
colours, hidden sheets, gridlines. Lost, because neither openpyxl nor the editor
carries them: charts, images, pivot tables, macros, data validation, comments,
defined names. That is why the router keeps the untouched original as a
version before the first save of a session — see sheets.py — and why the
editor says so on screen.

LIMITS. A workbook is held in memory twice over (openpyxl's objects, then the
dictionary) and sent as JSON. `MAX_CELLS` is the point past which the editor
would be unusable anyway; it is refused with a sentence rather than attempted.
"""
from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, time, timedelta
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.colors import COLOR_INDEX
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import to_excel

#: Extensions this can OPEN in the editor, and what each saves back as.
#: .xls (the pre-2007 binary format), .ods and .numbers are not here: openpyxl
#: reads none of them. They stay downloadable; the editor says why.
EDITABLE_EXT = {"xlsx": "xlsx", "xlsm": "xlsx", "csv": "csv", "tsv": "csv"}

#: Every extension that is a spreadsheet of SOME kind, for listing.
SHEET_EXT = {"xlsx", "xlsm", "xls", "csv", "tsv", "ods", "numbers"}

MAX_CELLS = 250_000
MAX_SHEETS = 64

#: Univer's defaults, in pixels. Excel's default column is 8.43 characters
#: (64 px) and its default row 15 pt (20 px); the editor draws an 11 pt font
#: and clips at 20, so rows get a little more room than Excel gives them.
DEFAULT_COL_PX = 73
DEFAULT_ROW_PX = 24

#: Grid room beyond the data, so a sheet with ten rows is not a ten-row sheet.
MIN_ROWS = 100
MIN_COLS = 26
PAD_ROWS = 50
PAD_COLS = 6

# ----------------------------------------------------------------------------
# Univer's enums, written out. Numbers rather than names in the JSON, so the
# names live here and nowhere else.

CT_STRING, CT_NUMBER, CT_BOOLEAN, CT_FORCE_STRING = 1, 2, 3, 4
H_LEFT, H_CENTER, H_RIGHT, H_JUSTIFIED = 1, 2, 3, 4
V_TOP, V_MIDDLE, V_BOTTOM = 1, 2, 3
WRAP = 3

#: openpyxl border style name -> Univer BorderStyleTypes.
BORDER_TO_UNIVER = {
    "thin": 1, "hair": 2, "dotted": 3, "dashed": 4, "dashDot": 5, "dashDotDot": 6,
    "double": 7, "medium": 8, "mediumDashed": 9, "mediumDashDot": 10,
    "mediumDashDotDot": 11, "slantDashDot": 12, "thick": 13,
}
BORDER_FROM_UNIVER = {v: k for k, v in BORDER_TO_UNIVER.items()}

H_TO_UNIVER = {"left": H_LEFT, "center": H_CENTER, "right": H_RIGHT,
               "justify": H_JUSTIFIED, "centerContinuous": H_CENTER,
               "distributed": H_JUSTIFIED}
H_FROM_UNIVER = {H_LEFT: "left", H_CENTER: "center", H_RIGHT: "right",
                 H_JUSTIFIED: "justify"}
V_TO_UNIVER = {"top": V_TOP, "center": V_MIDDLE, "bottom": V_BOTTOM,
               "justify": V_MIDDLE, "distributed": V_MIDDLE}
V_FROM_UNIVER = {V_TOP: "top", V_MIDDLE: "center", V_BOTTOM: "bottom"}

#: The default Office theme, by THEME INDEX as a cell style uses it. Note the
#: order: a cell's theme=0 is lt1 (white) and theme=1 is dk1 (black), the
#: reverse of how the theme file lists them. A workbook that ships its own
#: theme gets these approximations; the alternative is reading theme1.xml's
#: DrawingML, which openpyxl exposes only as a string.
THEME_RGB = ["FFFFFF", "000000", "E7E6E6", "44546A", "4472C4", "ED7D31",
             "A5A5A5", "FFC000", "5B9BD5", "70AD47", "0563C1", "954F72"]


class SheetError(ValueError):
    """A file this cannot open, with a sentence for the person."""


# ----------------------------------------------------------------------------
# Colours

def _apply_tint(rgb: str, tint: float) -> str:
    """Excel's tint, applied to a hex colour. Positive lightens, negative darkens.

    Done in HLS the way the spec describes, on the luminance only, so a tinted
    accent keeps its hue — a plain blend towards white would wash it grey.
    """
    import colorsys
    r, g, b = (int(rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if tint < 0:
        l = l * (1 + tint)
    else:
        l = l * (1 - tint) + tint
    r, g, b = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l)), s)
    return "".join(f"{round(x * 255):02X}" for x in (r, g, b))


def _rgb_of(color) -> str | None:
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
        # ARGB most of the time; six characters when the alpha was omitted.
        rgb = raw[-6:] if len(raw) in (6, 8) and all(c in "0123456789ABCDEF" for c in raw) else None
        if rgb is None:
            return None
        # openpyxl reports a missing fill colour as "00000000" — alpha zero.
        if len(raw) == 8 and raw[:2] == "00" and rgb == "000000":
            return None
    elif kind == "theme" and isinstance(color.theme, int) and 0 <= color.theme < len(THEME_RGB):
        rgb = THEME_RGB[color.theme]
    elif kind == "indexed" and isinstance(color.indexed, int) and 0 <= color.indexed < len(COLOR_INDEX):
        idx = COLOR_INDEX[color.indexed]
        # 64 and 65 are "system foreground/background", which are not colours.
        if color.indexed >= 64:
            return None
        rgb = idx[-6:]
    if rgb is None:
        return None
    tint = getattr(color, "tint", 0) or 0
    if tint:
        rgb = _apply_tint(rgb, float(tint))
    return "#" + rgb


_HEX = re.compile(r"^#?([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$")
_RGB = re.compile(r"^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")


def _hex_of(value) -> str | None:
    """'RRGGBB' for a colour as the editor writes it: '#RRGGBB', 'rgb(r,g,b)'
    or 'rgba(r,g,b,a)'. None for anything else, including transparent."""
    if not isinstance(value, str):
        return None
    m = _HEX.match(value.strip())
    if m:
        return m.group(1).upper()
    m = _RGB.match(value.strip())
    if m:
        parts = [max(0, min(255, int(x))) for x in m.groups()]
        return "".join(f"{p:02X}" for p in parts)
    return None


# ----------------------------------------------------------------------------
# Styles: openpyxl cell -> Univer IStyleData -> openpyxl objects

def _style_of(cell) -> dict | None:
    """The Univer style of one cell, or None when it has nothing worth saying."""
    out: dict[str, Any] = {}
    f = cell.font
    if f is not None:
        if f.name and f.name != "Calibri":
            out["ff"] = f.name
        if f.sz and float(f.sz) != 11.0:
            out["fs"] = float(f.sz) if float(f.sz) != int(f.sz) else int(f.sz)
        if f.b:
            out["bl"] = 1
        if f.i:
            out["it"] = 1
        if f.u:
            out["ul"] = {"s": 1}
        if f.strike:
            out["st"] = {"s": 1}
        c = _rgb_of(f.color)
        if c and c != "#000000":
            out["cl"] = {"rgb": c}
    fill = cell.fill
    if fill is not None and getattr(fill, "patternType", None) == "solid":
        c = _rgb_of(fill.fgColor)
        if c:
            out["bg"] = {"rgb": c}
    a = cell.alignment
    if a is not None:
        if a.horizontal in H_TO_UNIVER:
            out["ht"] = H_TO_UNIVER[a.horizontal]
        if a.vertical in V_TO_UNIVER:
            out["vt"] = V_TO_UNIVER[a.vertical]
        if a.wrap_text:
            out["tb"] = WRAP
        rot = a.textRotation or 0
        if rot == 255:
            out["tr"] = {"a": 0, "v": 1}
        elif rot:
            # Excel: 0-90 anticlockwise, 91-180 is 90 + clockwise degrees.
            out["tr"] = {"a": int(rot) if rot <= 90 else 90 - int(rot)}
    b = cell.border
    if b is not None:
        bd: dict[str, Any] = {}
        for key, side in (("t", b.top), ("b", b.bottom), ("l", b.left), ("r", b.right)):
            if side is not None and side.style in BORDER_TO_UNIVER:
                bd[key] = {"s": BORDER_TO_UNIVER[side.style],
                           "cl": {"rgb": _rgb_of(side.color) or "#000000"}}
        if bd:
            out["bd"] = bd
    nf = cell.number_format
    if nf and nf != "General":
        out["n"] = {"pattern": nf}
    return out or None


def _apply_style(cell, st: dict) -> None:
    """Put a Univer IStyleData onto an openpyxl cell."""
    if not isinstance(st, dict):
        return
    font_kw: dict[str, Any] = {}
    if st.get("ff"):
        font_kw["name"] = str(st["ff"])[:64]
    if st.get("fs"):
        try:
            font_kw["sz"] = float(st["fs"])
        except (TypeError, ValueError):
            pass
    if st.get("bl"):
        font_kw["bold"] = True
    if st.get("it"):
        font_kw["italic"] = True
    ul = st.get("ul")
    if isinstance(ul, dict) and ul.get("s"):
        font_kw["underline"] = "single"
    stk = st.get("st")
    if isinstance(stk, dict) and stk.get("s"):
        font_kw["strike"] = True
    cl = st.get("cl")
    if isinstance(cl, dict):
        hx = _hex_of(cl.get("rgb"))
        if hx:
            font_kw["color"] = "FF" + hx
    if font_kw:
        cell.font = Font(**font_kw)

    bg = st.get("bg")
    if isinstance(bg, dict):
        hx = _hex_of(bg.get("rgb"))
        if hx:
            cell.fill = PatternFill(patternType="solid", fgColor="FF" + hx, bgColor="FF" + hx)

    al_kw: dict[str, Any] = {}
    if st.get("ht") in H_FROM_UNIVER:
        al_kw["horizontal"] = H_FROM_UNIVER[st["ht"]]
    if st.get("vt") in V_FROM_UNIVER:
        al_kw["vertical"] = V_FROM_UNIVER[st["vt"]]
    if st.get("tb") == WRAP:
        al_kw["wrap_text"] = True
    tr = st.get("tr")
    if isinstance(tr, dict):
        if tr.get("v"):
            al_kw["textRotation"] = 255
        else:
            try:
                a = int(tr.get("a") or 0)
            except (TypeError, ValueError):
                a = 0
            if a:
                a = max(-90, min(90, a))
                al_kw["textRotation"] = a if a >= 0 else 90 - a
    if al_kw:
        cell.alignment = Alignment(**al_kw)

    bd = st.get("bd")
    if isinstance(bd, dict):
        sides: dict[str, Side] = {}
        for key, name in (("t", "top"), ("b", "bottom"), ("l", "left"), ("r", "right")):
            side = bd.get(key)
            if not isinstance(side, dict):
                continue
            style = BORDER_FROM_UNIVER.get(side.get("s"))
            if not style:
                continue
            hx = None
            if isinstance(side.get("cl"), dict):
                hx = _hex_of(side["cl"].get("rgb"))
            sides[name] = Side(style=style, color=("FF" + hx) if hx else "FF000000")
        if sides:
            cell.border = Border(**sides)

    n = st.get("n")
    if isinstance(n, dict) and n.get("pattern"):
        pat = str(n["pattern"])[:255]
        if pat and pat != "General":
            cell.number_format = pat


# ----------------------------------------------------------------------------
# Reading

def _value_of(cell, cached) -> tuple[Any, int | None, str | None]:
    """(v, t, f) for one openpyxl cell.

    `cached` is the same cell from a data_only load — the value Excel last
    computed for a formula — so the editor shows a number the instant the file
    opens and not a blank until its own engine has caught up.
    """
    v = cell.value
    f = None
    if cell.data_type == "f" or (isinstance(v, str) and v.startswith("=")):
        # ArrayFormula and DataTableFormula objects stringify to their text.
        f = v if isinstance(v, str) else getattr(v, "text", None) or str(v)
        if f and not f.startswith("="):
            f = "=" + f
        v = cached.value if cached is not None else None
        if isinstance(v, str) and v.startswith("="):
            v = None
    if v is None:
        return None, None, f
    if isinstance(v, bool):
        return (1 if v else 0), CT_BOOLEAN, f
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
            return None, None, f
        return v, CT_NUMBER, f
    if isinstance(v, datetime):
        return float(to_excel(v)), CT_NUMBER, f
    if isinstance(v, date):
        return float(to_excel(v)), CT_NUMBER, f
    if isinstance(v, time):
        return float(to_excel(v)), CT_NUMBER, f
    if isinstance(v, timedelta):
        return v.total_seconds() / 86400.0, CT_NUMBER, f
    s = str(v)
    # A string that LOOKS like a number must stay a string, or "007" becomes 7
    # on the next save. FORCE_STRING is Univer's name for exactly that.
    t = CT_FORCE_STRING if _looks_numeric(s) else CT_STRING
    return s, t, f


_NUMERIC = re.compile(r"^\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*%?$")


def _looks_numeric(s: str) -> bool:
    return bool(s) and bool(_NUMERIC.match(s))


def _px_from_chars(width) -> int | None:
    try:
        w = float(width)
    except (TypeError, ValueError):
        return None
    if w <= 0:
        return None
    return int(round(w * 7 + 5))


def _chars_from_px(px) -> float | None:
    try:
        p = float(px)
    except (TypeError, ValueError):
        return None
    if p <= 0:
        return None
    return round(max(0.5, (p - 5) / 7), 2)


def _sheet_id(n: int) -> str:
    return f"sheet-{n}"


def read_xlsx(data: bytes, title: str, unit_id: str) -> dict:
    """An .xlsx as Univer IWorkbookData. Raises SheetError with a readable reason."""
    try:
        wb = load_workbook(io.BytesIO(data), data_only=False)
        cached_wb = load_workbook(io.BytesIO(data), data_only=True)
    except Exception as exc:  # openpyxl raises half a dozen types here
        msg = str(exc)
        if "not a zip file" in msg.lower() or "BadZipFile" in type(exc).__name__:
            raise SheetError("That file is not in the modern Excel format (.xlsx)")
        raise SheetError("That workbook could not be read")

    if len(wb.worksheets) > MAX_SHEETS:
        raise SheetError(f"That workbook has more than {MAX_SHEETS} sheets")

    styles: dict[str, dict] = {}
    style_ids: dict[str, str] = {}

    def style_id(st: dict) -> str:
        key = json.dumps(st, sort_keys=True, separators=(",", ":"))
        sid = style_ids.get(key)
        if sid is None:
            sid = f"s{len(style_ids) + 1}"
            style_ids[key] = sid
            styles[sid] = st
        return sid

    sheets: dict[str, dict] = {}
    order: list[str] = []
    total_cells = 0

    for n, ws in enumerate(wb.worksheets, start=1):
        cws = cached_wb[ws.title] if ws.title in cached_wb.sheetnames else None
        sid = _sheet_id(n)
        cell_data: dict[str, dict[str, dict]] = {}
        max_r = max_c = 0

        for row in ws.iter_rows():
            for cell in row:
                if cell.value is None and not cell.has_style:
                    continue
                r, c = cell.row - 1, cell.column - 1
                entry: dict[str, Any] = {}
                v, t, f = _value_of(cell, cws.cell(row=cell.row, column=cell.column) if cws else None)
                if v is not None:
                    entry["v"] = v
                if t is not None:
                    entry["t"] = t
                if f:
                    entry["f"] = f
                if cell.has_style:
                    st = _style_of(cell)
                    if st:
                        entry["s"] = style_id(st)
                if not entry:
                    continue
                total_cells += 1
                if total_cells > MAX_CELLS:
                    raise SheetError(f"That workbook has more than {MAX_CELLS:,} filled cells, "
                                     "which is more than the editor can hold")
                cell_data.setdefault(str(r), {})[str(c)] = entry
                max_r, max_c = max(max_r, r + 1), max(max_c, c + 1)

        # Column widths. openpyxl keys dimensions by letter and a dimension may
        # span min..max when Excel grouped equal columns.
        column_data: dict[str, dict] = {}
        for letter, dim in ws.column_dimensions.items():
            if dim is None:
                continue
            lo = dim.min or ws[letter + "1"].column
            hi = dim.max or lo
            px = _px_from_chars(dim.width) if dim.width else None
            for ci in range(lo, hi + 1):
                d: dict[str, Any] = {}
                if px and dim.customWidth:
                    d["w"] = px
                if dim.hidden:
                    d["hd"] = 1
                if d:
                    column_data[str(ci - 1)] = d
                    max_c = max(max_c, ci)

        row_data: dict[str, dict] = {}
        for ri, dim in ws.row_dimensions.items():
            if dim is None:
                continue
            d = {}
            if dim.height:
                d["h"] = int(round(float(dim.height) * 96 / 72))
            if dim.hidden:
                d["hd"] = 1
            if d:
                row_data[str(int(ri) - 1)] = d
                max_r = max(max_r, int(ri))

        merges = []
        for rng in ws.merged_cells.ranges:
            merges.append({"startRow": rng.min_row - 1, "endRow": rng.max_row - 1,
                           "startColumn": rng.min_col - 1, "endColumn": rng.max_col - 1})
            max_r, max_c = max(max_r, rng.max_row), max(max_c, rng.max_col)

        freeze = {"startRow": -1, "startColumn": -1, "xSplit": 0, "ySplit": 0}
        fp = ws.freeze_panes
        if fp:
            try:
                top_left = ws[fp]
                rows_frozen, cols_frozen = top_left.row - 1, top_left.column - 1
                if rows_frozen or cols_frozen:
                    freeze = {"startRow": rows_frozen, "startColumn": cols_frozen,
                              "xSplit": cols_frozen, "ySplit": rows_frozen}
            except Exception:
                pass

        default_col = DEFAULT_COL_PX
        if ws.sheet_format is not None and ws.sheet_format.defaultColWidth:
            default_col = _px_from_chars(ws.sheet_format.defaultColWidth) or DEFAULT_COL_PX
        default_row = DEFAULT_ROW_PX
        if ws.sheet_format is not None and ws.sheet_format.customHeight and ws.sheet_format.defaultRowHeight:
            default_row = int(round(float(ws.sheet_format.defaultRowHeight) * 96 / 72))

        tab = None
        try:
            tab = _rgb_of(ws.sheet_properties.tabColor) if ws.sheet_properties.tabColor else None
        except Exception:
            tab = None

        sheets[sid] = {
            "id": sid,
            "name": ws.title,
            "tabColor": tab or "",
            "hidden": 0 if ws.sheet_state == "visible" else 1,
            "rowCount": max(MIN_ROWS, max_r + PAD_ROWS),
            "columnCount": max(MIN_COLS, max_c + PAD_COLS),
            "zoomRatio": 1,
            "freeze": freeze,
            "scrollTop": 0,
            "scrollLeft": 0,
            "defaultColumnWidth": default_col,
            "defaultRowHeight": default_row,
            "mergeData": merges,
            "cellData": cell_data,
            "rowData": row_data,
            "columnData": column_data,
            "showGridlines": 0 if (ws.sheet_view is not None and ws.sheet_view.showGridLines is False) else 1,
            "rowHeader": {"width": 46, "hidden": 0},
            "columnHeader": {"height": 20, "hidden": 0},
            "rightToLeft": 0,
        }
        order.append(sid)

    if not order:
        raise SheetError("That workbook has no sheets")

    return {
        "id": unit_id,
        "name": title,
        "appVersion": "",
        "locale": "enUS",
        "sheetOrder": order,
        "sheets": sheets,
        "styles": styles,
        "resources": [],
    }


def read_csv(data: bytes, title: str, unit_id: str, delimiter: str = ",") -> dict:
    """A CSV as a one-sheet workbook. Numbers become numbers; everything else stays text."""
    text = data.decode("utf-8-sig", "replace")
    cell_data: dict[str, dict[str, dict]] = {}
    max_r = max_c = 0
    total = 0
    for r, row in enumerate(csv.reader(io.StringIO(text), delimiter=delimiter)):
        for c, raw in enumerate(row):
            if raw == "":
                continue
            total += 1
            if total > MAX_CELLS:
                raise SheetError(f"That file has more than {MAX_CELLS:,} filled cells, "
                                 "which is more than the editor can hold")
            entry: dict[str, Any] = {}
            num = _parse_number(raw)
            if num is not None:
                entry["v"], entry["t"] = num, CT_NUMBER
            else:
                entry["v"], entry["t"] = raw, CT_STRING
            cell_data.setdefault(str(r), {})[str(c)] = entry
            max_r, max_c = max(max_r, r + 1), max(max_c, c + 1)
    sid = _sheet_id(1)
    return {
        "id": unit_id, "name": title, "appVersion": "", "locale": "enUS",
        "sheetOrder": [sid],
        "sheets": {sid: {
            "id": sid, "name": "Sheet1", "tabColor": "", "hidden": 0,
            "rowCount": max(MIN_ROWS, max_r + PAD_ROWS),
            "columnCount": max(MIN_COLS, max_c + PAD_COLS),
            "zoomRatio": 1,
            "freeze": {"startRow": -1, "startColumn": -1, "xSplit": 0, "ySplit": 0},
            "scrollTop": 0, "scrollLeft": 0,
            "defaultColumnWidth": DEFAULT_COL_PX, "defaultRowHeight": DEFAULT_ROW_PX,
            "mergeData": [], "cellData": cell_data, "rowData": {}, "columnData": {},
            "showGridlines": 1,
            "rowHeader": {"width": 46, "hidden": 0}, "columnHeader": {"height": 20, "hidden": 0},
            "rightToLeft": 0,
        }},
        "styles": {}, "resources": [],
    }


def _parse_number(s: str):
    """int or float for a plain numeric string, else None. Leading zeros and
    anything with letters stay text: "007" and "1e5" are not quantities in a CSV."""
    t = s.strip()
    if not t or t != s.strip(" "):
        return None
    if re.match(r"^[-+]?0\d", t):
        return None
    if re.match(r"^[-+]?\d+$", t):
        try:
            return int(t)
        except ValueError:
            return None
    if re.match(r"^[-+]?(\d+\.\d*|\.\d+)$", t):
        try:
            return float(t)
        except ValueError:
            return None
    return None


def blank_xlsx(sheet_name: str = "Sheet1") -> bytes:
    """A new, empty workbook."""
    wb = Workbook()
    wb.active.title = _safe_sheet_name(sheet_name, set())
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ----------------------------------------------------------------------------
# Writing

_BAD_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


def _safe_sheet_name(name, taken: set[str]) -> str:
    base = _BAD_SHEET_CHARS.sub(" ", str(name or "Sheet")).strip().strip("'")[:31] or "Sheet"
    out, n = base, 2
    while out.lower() in taken:
        suffix = f" ({n})"
        out = base[:31 - len(suffix)] + suffix
        n += 1
    taken.add(out.lower())
    return out


def _plain_text(p) -> str | None:
    """The text of a rich-text cell. Formatting runs are dropped — openpyxl
    writes rich text, but the editor's run model is not Excel's, and a plain
    string is a smaller loss than a mangled one."""
    try:
        s = p["body"]["dataStream"]
    except (KeyError, TypeError):
        return None
    if not isinstance(s, str):
        return None
    return s.rstrip("\r\n")


def _cell_value(entry: dict):
    """The Python value to write for one Univer cell, or None."""
    f = entry.get("f")
    if isinstance(f, str) and f.strip():
        f = f.strip()
        return f if f.startswith("=") else "=" + f
    if entry.get("p") is not None:
        txt = _plain_text(entry["p"])
        if txt:
            return txt
    v = entry.get("v")
    t = entry.get("t")
    if v is None:
        return None
    if t == CT_BOOLEAN:
        if isinstance(v, str):
            return v.strip().upper() in ("TRUE", "1")
        return bool(v)
    if t in (CT_STRING, CT_FORCE_STRING):
        return str(v)
    if t == CT_NUMBER:
        if isinstance(v, bool):
            return 1 if v else 0
        if isinstance(v, (int, float)):
            return v
        try:
            fv = float(str(v))
            return int(fv) if fv.is_integer() and "." not in str(v) and "e" not in str(v).lower() else fv
        except ValueError:
            return str(v)
    # No type: trust the JSON type.
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    return str(v)


def write_xlsx(book: dict) -> bytes:
    """Univer IWorkbookData -> .xlsx bytes. Raises SheetError on a malformed book."""
    if not isinstance(book, dict) or not isinstance(book.get("sheets"), dict):
        raise SheetError("That is not a workbook")
    sheets = book["sheets"]
    order = [s for s in (book.get("sheetOrder") or []) if s in sheets]
    order += [s for s in sheets if s not in order]
    if not order:
        raise SheetError("That workbook has no sheets")
    if len(order) > MAX_SHEETS:
        raise SheetError(f"That workbook has more than {MAX_SHEETS} sheets")
    styles = book.get("styles") if isinstance(book.get("styles"), dict) else {}

    wb = Workbook()
    wb.remove(wb.active)
    taken: set[str] = set()
    total = 0

    for sid in order:
        sh = sheets[sid]
        if not isinstance(sh, dict):
            continue
        ws = wb.create_sheet(title=_safe_sheet_name(sh.get("name"), taken))
        if sh.get("hidden"):
            ws.sheet_state = "hidden"
        tab = _hex_of(sh.get("tabColor"))
        if tab:
            ws.sheet_properties.tabColor = tab
        if sh.get("showGridlines") == 0:
            ws.sheet_view.showGridLines = False

        # Shared formulas: a cell may carry only `si` and take its formula from
        # the cell with the same id, shifted by their offset. The editor resolves
        # these before sending, so this is the safety net, not the plan.
        origins: dict[str, tuple[int, int, str]] = {}
        cell_data = sh.get("cellData") if isinstance(sh.get("cellData"), dict) else {}
        for r_s, cols in cell_data.items():
            if not isinstance(cols, dict):
                continue
            for c_s, entry in cols.items():
                if isinstance(entry, dict) and entry.get("si") and isinstance(entry.get("f"), str):
                    try:
                        origins.setdefault(str(entry["si"]), (int(r_s), int(c_s), entry["f"]))
                    except ValueError:
                        pass

        for r_s, cols in cell_data.items():
            if not isinstance(cols, dict):
                continue
            try:
                r = int(r_s)
            except ValueError:
                continue
            for c_s, entry in cols.items():
                if not isinstance(entry, dict):
                    continue
                try:
                    c = int(c_s)
                except ValueError:
                    continue
                if r < 0 or c < 0 or r >= 1_048_576 or c >= 16_384:
                    continue
                if entry.get("si") and not entry.get("f") and str(entry["si"]) in origins:
                    orow, ocol, of = origins[str(entry["si"])]
                    entry = dict(entry, f=shift_formula(of, r - orow, c - ocol))
                value = _cell_value(entry)
                style = entry.get("s")
                if isinstance(style, str):
                    style = styles.get(style)
                if value is None and not isinstance(style, dict):
                    continue
                total += 1
                if total > MAX_CELLS:
                    raise SheetError(f"That workbook has more than {MAX_CELLS:,} filled cells")
                cell = ws.cell(row=r + 1, column=c + 1)
                if value is not None:
                    cell.value = value
                if isinstance(style, dict):
                    _apply_style(cell, style)

        col_data = sh.get("columnData") if isinstance(sh.get("columnData"), dict) else {}
        for c_s, d in col_data.items():
            if not isinstance(d, dict):
                continue
            try:
                c = int(c_s)
            except ValueError:
                continue
            if c < 0 or c >= 16_384:
                continue
            letter = get_column_letter(c + 1)
            w = _chars_from_px(d.get("w"))
            if w is not None:
                ws.column_dimensions[letter].width = w
            if d.get("hd"):
                ws.column_dimensions[letter].hidden = True

        row_data = sh.get("rowData") if isinstance(sh.get("rowData"), dict) else {}
        for r_s, d in row_data.items():
            if not isinstance(d, dict):
                continue
            try:
                r = int(r_s)
            except ValueError:
                continue
            if r < 0 or r >= 1_048_576:
                continue
            h = d.get("h")
            # `ia` is "auto height": a stored height that the editor measured,
            # not one somebody set. Excel will measure it again, so leave it.
            if h and not d.get("ia"):
                try:
                    ws.row_dimensions[r + 1].height = round(float(h) * 72 / 96, 2)
                except (TypeError, ValueError):
                    pass
            if d.get("hd"):
                ws.row_dimensions[r + 1].hidden = True

        for m in (sh.get("mergeData") or []):
            if not isinstance(m, dict):
                continue
            try:
                r1, r2 = int(m["startRow"]), int(m["endRow"])
                c1, c2 = int(m["startColumn"]), int(m["endColumn"])
            except (KeyError, TypeError, ValueError):
                continue
            if r1 == r2 and c1 == c2:
                continue
            if min(r1, r2, c1, c2) < 0:
                continue
            ws.merge_cells(start_row=min(r1, r2) + 1, end_row=max(r1, r2) + 1,
                           start_column=min(c1, c2) + 1, end_column=max(c1, c2) + 1)

        fz = sh.get("freeze")
        if isinstance(fz, dict):
            try:
                ys, xs = int(fz.get("ySplit") or 0), int(fz.get("xSplit") or 0)
            except (TypeError, ValueError):
                ys = xs = 0
            if ys > 0 or xs > 0:
                ws.freeze_panes = ws.cell(row=max(0, ys) + 1, column=max(0, xs) + 1)

        dc = _chars_from_px(sh.get("defaultColumnWidth"))
        if dc and abs(dc - (_chars_from_px(DEFAULT_COL_PX) or 0)) > 0.01:
            ws.sheet_format.defaultColWidth = dc

    # DETERMINISTIC OUTPUT, on purpose. openpyxl stamps docProps/core.xml with
    # "now" twice, so the same workbook written twice gave different bytes — and
    # the router decides "nothing changed" by comparing hashes, which is what
    # stops an autosave that carried no edit from writing a file and spending a
    # version. The dates are pinned; the file's real history is the versions.
    wb.properties.created = _EPOCH
    wb.properties.modified = _EPOCH
    wb.properties.creator = "SafeNest"
    wb.properties.lastModifiedBy = "SafeNest"
    buf = io.BytesIO()
    wb.save(buf)
    return _normalise_zip(buf.getvalue())


_EPOCH = datetime(2000, 1, 1)


def _normalise_zip(raw: bytes) -> bytes:
    """The same zip with every entry's timestamp pinned.

    The second half of deterministic output: zipfile stamps each entry with the
    wall clock, so two writes straddling a second boundary differed. Found as
    a test that failed one run in a few.
    """
    import zipfile
    src = zipfile.ZipFile(io.BytesIO(raw))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "docProps/core.xml":
                # openpyxl stamps `modified` with the clock at save time,
                # whatever the property was set to beforehand.
                data = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*(</dcterms:modified>)",
                              rb"\g<1>2000-01-01T00:00:00Z\g<2>", data)
            zi = zipfile.ZipInfo(info.filename, date_time=(2000, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = info.external_attr
            dst.writestr(zi, data)
    return out.getvalue()


def write_csv(book: dict, delimiter: str = ",") -> bytes:
    """The FIRST sheet's values as CSV. A CSV has one sheet and no formulas, so
    a formula cell writes the value the editor last computed for it."""
    if not isinstance(book, dict) or not isinstance(book.get("sheets"), dict):
        raise SheetError("That is not a workbook")
    sheets = book["sheets"]
    order = [s for s in (book.get("sheetOrder") or []) if s in sheets] or list(sheets)
    if not order:
        raise SheetError("That workbook has no sheets")
    sh = sheets[order[0]]
    cell_data = sh.get("cellData") if isinstance(sh.get("cellData"), dict) else {}
    grid: dict[int, dict[int, str]] = {}
    max_r = max_c = -1
    for r_s, cols in cell_data.items():
        if not isinstance(cols, dict):
            continue
        try:
            r = int(r_s)
        except ValueError:
            continue
        for c_s, entry in cols.items():
            if not isinstance(entry, dict):
                continue
            try:
                c = int(c_s)
            except ValueError:
                continue
            v = entry.get("v")
            if v is None and entry.get("p") is not None:
                v = _plain_text(entry["p"])
            if v is None:
                continue
            if entry.get("t") == CT_BOOLEAN:
                v = "TRUE" if (v in (1, True, "1", "TRUE", "true")) else "FALSE"
            elif isinstance(v, float) and v.is_integer():
                v = int(v)
            grid.setdefault(r, {})[c] = str(v)
            max_r, max_c = max(max_r, r), max(max_c, c)
    out = io.StringIO()
    w = csv.writer(out, delimiter=delimiter, lineterminator="\r\n")
    for r in range(max_r + 1):
        row = grid.get(r, {})
        w.writerow([row.get(c, "") for c in range(max_c + 1)])
    return out.getvalue().encode("utf-8")


# ----------------------------------------------------------------------------
# Formula reference shifting, for shared formulas

_REF = re.compile(
    r"""
    (?P<q>"(?:[^"]|"")*")                                   # a string literal, kept whole
    |(?<![A-Za-z0-9_.$])                                      # not inside a name; `!` before is a sheet prefix
     (?P<c1>\$?)(?P<col>[A-Za-z]{1,3})(?P<r1>\$?)(?P<row>[0-9]{1,7})
     (?![A-Za-z0-9_(!])                                       # not LOG10(, not a name, not a sheet called Q12
    """, re.X)


def _col_num(letters: str) -> int:
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def shift_formula(formula: str, dr: int, dc: int) -> str:
    """`formula` as it reads `dr` rows down and `dc` columns right.

    Relative references move; a `$` pins its half. A reference pushed off the
    sheet becomes #REF!, which is what Excel writes too. Text in quotes is
    left alone, and a letters-then-digits run that is part of a longer name
    (LOG10, a sheet called Q12) is not a reference.
    """
    if not dr and not dc:
        return formula

    def sub(m: re.Match) -> str:
        if m.group("q") is not None:
            return m.group("q")
        col_abs, row_abs = m.group("c1") == "$", m.group("r1") == "$"
        col = _col_num(m.group("col"))
        row = int(m.group("row"))
        if not col_abs:
            col += dc
        if not row_abs:
            row += dr
        if col < 1 or row < 1 or col > 16_384 or row > 1_048_576:
            return "#REF!"
        return f"{m.group('c1')}{get_column_letter(col)}{m.group('r1')}{row}"

    return _REF.sub(sub, formula)
