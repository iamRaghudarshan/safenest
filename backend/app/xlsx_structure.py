"""Rows and columns inserted or deleted in the editor, applied to the .xlsx.

The save writes the editor's cells INTO the original file (sheetfile.py), and
compares them position by position. A row inserted in the editor moves every
cell below it, and also everything in the file that is addressed by position
and that the editor never sends back: an Excel table's range, data validation
lists, named ranges, hyperlinks, the autofilter. Left where they were, a table
would stop one row short of its data and a validation list would sit on the
wrong cells.

So the editor reports each insert and delete (`structure` in the save), and
they are replayed here on the original workbook BEFORE the cells are compared,
with every positional thing moved the way Excel moves it: a range that starts
at or below an inserted row shifts down; one that spans it grows; rows deleted
from inside a range shrink it, and a range deleted entirely is dropped.

Formulas are not rewritten here — the editor has already rewritten every
formula that referred across the change, and the cell comparison writes them.
"""
from __future__ import annotations

import re
from typing import Iterable

from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import column_index_from_string, range_boundaries
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange

ROW_INSERT, ROW_REMOVE = "insert-row", "remove-rows"
COL_INSERT, COL_REMOVE = "insert-col", "remove-col"
KINDS = {ROW_INSERT, ROW_REMOVE, COL_INSERT, COL_REMOVE}

MAX_ROW, MAX_COL = 1_048_576, 16_384


def shift_span(lo: int, hi: int, at: int, n: int, insert: bool) -> tuple[int, int] | None:
    """A 1-based inclusive span after `n` rows (or columns) are inserted
    before `at`, or deleted starting at `at`. None when it is deleted whole."""
    if insert:
        if lo >= at:
            return lo + n, hi + n
        if hi >= at:
            return lo, hi + n
        return lo, hi
    d0, d1 = at, at + n - 1
    if hi < d0:
        return lo, hi
    if lo > d1:
        return lo - n, hi - n
    overlap = min(hi, d1) - max(lo, d0) + 1
    remaining = (hi - lo + 1) - overlap
    if remaining <= 0:
        return None
    # The first surviving row is the span's own start, or — if that was
    # deleted — whatever now sits where the deletion began.
    new_lo = lo if lo < d0 else d0
    return new_lo, new_lo + remaining - 1


def _shift_bounds(b: tuple[int, int, int, int], rows: bool, at: int, n: int,
                  insert: bool) -> tuple[int, int, int, int] | None:
    c0, r0, c1, r1 = b
    if rows:
        s = shift_span(r0, r1, at, n, insert)
        if s is None:
            return None
        r0, r1 = s
    else:
        s = shift_span(c0, c1, at, n, insert)
        if s is None:
            return None
        c0, c1 = s
    return c0, r0, c1, r1


def _ref(b: tuple[int, int, int, int]) -> str:
    c0, r0, c1, r1 = b
    a = f"{get_column_letter(c0)}{r0}"
    z = f"{get_column_letter(c1)}{r1}"
    return a if a == z else f"{a}:{z}"


def _shift_ref(ref: str, rows: bool, at: int, n: int, insert: bool) -> str | None:
    try:
        b = range_boundaries(ref)
    except Exception:
        return ref
    if None in b:
        return ref
    nb = _shift_bounds(b, rows, at, n, insert)
    return None if nb is None else _ref(nb)


def _shift_multi(ranges: Iterable, rows: bool, at: int, n: int, insert: bool) -> list[str]:
    out = []
    for r in ranges:
        nr = _shift_ref(str(r), rows, at, n, insert)
        if nr:
            out.append(nr)
    return out


# -- references inside a defined name's text ------------------------------------

_SHEET = r"(?:'(?:[^']|'')+'|[A-Za-z0-9_.À-￿]+)"
_AREA = re.compile(
    rf"(?P<sheet>{_SHEET})!"
    r"(?P<a>\$?[A-Za-z]{1,3}\$?\d+|\$?[A-Za-z]{1,3}|\$?\d+)"
    r"(?::(?P<b>\$?[A-Za-z]{1,3}\$?\d+|\$?[A-Za-z]{1,3}|\$?\d+))?")
_PART = re.compile(r"^(\$?)([A-Za-z]{0,3})(\$?)(\d*)$")


def _sheet_name(token: str) -> str:
    return token[1:-1].replace("''", "'") if token.startswith("'") else token


def shift_name_text(text: str, sheet: str, rows: bool, at: int, n: int, insert: bool) -> str:
    """A defined name's formula text with references to `sheet` moved."""
    def sub(m: re.Match) -> str:
        if _sheet_name(m.group("sheet")) != sheet:
            return m.group(0)
        a, b = m.group("a"), m.group("b") or m.group("a")
        pa, pb = _PART.match(a), _PART.match(b)
        if not pa or not pb:
            return m.group(0)
        if rows:
            if not pa.group(4) or not pb.group(4):
                return m.group(0)              # a whole-column reference: no rows to move
            s = shift_span(int(pa.group(4)), int(pb.group(4)), at, n, insert)
            if s is None:
                return f"{m.group('sheet')}!#REF!"
            na = f"{pa.group(1)}{pa.group(2)}{pa.group(3)}{s[0]}"
            nb = f"{pb.group(1)}{pb.group(2)}{pb.group(3)}{s[1]}"
        else:
            if not pa.group(2) or not pb.group(2):
                return m.group(0)              # a whole-row reference
            s = shift_span(column_index_from_string(pa.group(2)),
                           column_index_from_string(pb.group(2)), at, n, insert)
            if s is None:
                return f"{m.group('sheet')}!#REF!"
            na = f"{pa.group(1)}{get_column_letter(s[0])}{pa.group(3)}{pa.group(4)}"
            nb = f"{pb.group(1)}{get_column_letter(s[1])}{pb.group(3)}{pb.group(4)}"
        return f"{m.group('sheet')}!{na}" + (f":{nb}" if m.group("b") else "")

    return _AREA.sub(sub, text)


# -- one operation on one sheet ----------------------------------------------------

def _shift_dimensions(ws, rows: bool, at: int, n: int, insert: bool) -> None:
    from copy import copy
    if rows:
        old = dict(ws.row_dimensions)
        ws.row_dimensions.clear()
        for idx, dim in old.items():
            s = shift_span(idx, idx, at, n, insert)
            if s is None:
                continue
            nd = copy(dim)
            nd.index = s[0]
            ws.row_dimensions[s[0]] = nd
        return
    # Columns: one entry per column first, so a group B:F cannot straddle.
    per_col: dict[int, object] = {}
    for _, dim in list(ws.column_dimensions.items()):
        lo, hi = dim.min or 0, dim.max or 0
        if not lo:
            continue
        for ci in range(lo, max(lo, hi) + 1):
            nd = copy(dim)
            per_col[ci] = nd
    ws.column_dimensions.clear()
    for ci, dim in sorted(per_col.items()):
        s = shift_span(ci, ci, at, n, insert)
        if s is None:
            continue
        letter = get_column_letter(s[0])
        dim.index = letter
        dim.min = dim.max = s[0]
        ws.column_dimensions[letter] = dim


def _shift_tables(ws, rows: bool, at: int, n: int, insert: bool) -> None:
    from openpyxl.worksheet.table import TableColumn
    for name in list(ws.tables.keys()):
        t = ws.tables[name]
        try:
            b = range_boundaries(t.ref)
        except Exception:
            continue
        nb = _shift_bounds(b, rows, at, n, insert)
        hdr = 1 if t.headerRowCount is None else int(t.headerRowCount)
        if nb is None or (rows and nb[3] - nb[1] + 1 < hdr + int(t.totalsRowCount or 0)):
            del ws.tables[name]                       # the whole table was deleted
            continue
        if not rows:
            # The table's column list must stay one entry per column.
            c0, c1 = b[0], b[2]
            cols = list(t.tableColumns or [])
            if insert and c0 < at <= c1:
                k = at - c0
                nid = max((c.id for c in cols), default=0) + 1
                cols[k:k] = [TableColumn(id=nid + i, name=f"Column{nid + i}") for i in range(n)]
            elif not insert:
                keep = [c for i, c in enumerate(cols) if not (at <= c0 + i <= at + n - 1)]
                cols = keep
            for i, c in enumerate(cols):
                c.id = i + 1
            t.tableColumns = cols
        t.ref = _ref(nb)
        if t.autoFilter is not None:
            t.autoFilter.ref = _ref((nb[0], nb[1], nb[2], nb[3] - int(t.totalsRowCount or 0)))


def apply_op(wb, ws, op: dict) -> None:
    kind = op.get("kind")
    try:
        start, end = int(op["start"]), int(op["end"])
    except (KeyError, TypeError, ValueError):
        return
    if kind not in KINDS or start < 0 or end < start:
        return
    rows = kind in (ROW_INSERT, ROW_REMOVE)
    insert = kind in (ROW_INSERT, COL_INSERT)
    at, n = start + 1, end - start + 1
    if (rows and at + n > MAX_ROW) or (not rows and at + n > MAX_COL):
        return

    # Merged ranges, before the cells move (openpyxl does not move them).
    merges = [str(r) for r in ws.merged_cells.ranges]
    for r in merges:
        ws.unmerge_cells(r)

    if rows:
        (ws.insert_rows if insert else ws.delete_rows)(at, n)
    else:
        (ws.insert_cols if insert else ws.delete_cols)(at, n)

    for r in _shift_multi(merges, rows, at, n, insert):
        if ":" in r:
            ws.merge_cells(r)

    _shift_dimensions(ws, rows, at, n, insert)
    _shift_tables(ws, rows, at, n, insert)

    if ws.auto_filter is not None and ws.auto_filter.ref:
        ws.auto_filter.ref = _shift_ref(ws.auto_filter.ref, rows, at, n, insert)

    for dv in list(ws.data_validations.dataValidation):
        kept = _shift_multi(dv.sqref.ranges, rows, at, n, insert)
        if kept:
            dv.sqref = MultiCellRange(" ".join(kept))
        else:
            ws.data_validations.dataValidation.remove(dv)

    # Conditional formatting ranges move too, so the rules the editor left
    # alone compare equal afterwards and are kept exactly as Excel wrote them.
    from openpyxl.formatting.formatting import ConditionalFormattingList
    new_cf = ConditionalFormattingList()
    for block in ws.conditional_formatting:
        kept = _shift_multi(block.sqref.ranges, rows, at, n, insert)
        if kept:
            for rule in block.rules:
                new_cf.add(" ".join(kept), rule)
    ws.conditional_formatting = new_cf

    # A hyperlink travels with its cell, but remembers the address it was
    # set at, which is what gets written; point each at where it now is.
    for cell in list(ws._cells.values()):
        link = getattr(cell, "_hyperlink", None)
        if link is not None:
            link.ref = cell.coordinate

    if ws.freeze_panes:
        try:
            fb = range_boundaries(ws.freeze_panes)
            c, r = fb[0], fb[1]
            if rows and insert and r > at:
                r += n
            elif rows and not insert and r > at:
                r = max(at, r - n)
            elif not rows and insert and c > at:
                c += n
            elif not rows and not insert and c > at:
                c = max(at, c - n)
            ws.freeze_panes = f"{get_column_letter(c)}{r}"
        except Exception:
            pass

    title = ws.title
    for holder in (getattr(wb, "defined_names", None), getattr(ws, "defined_names", None)):
        if holder is None:
            continue
        try:
            items = list(holder.values())
        except AttributeError:
            items = list(holder)
        for dn in items:
            if getattr(dn, "attr_text", None):
                dn.attr_text = shift_name_text(dn.attr_text, title, rows, at, n, insert)
    if ws.print_area:
        try:
            pa = ws.print_area
            ws.print_area = shift_name_text(pa if "!" in pa else f"'{title}'!{pa}", title, rows,
                                            at, n, insert).split("!", 1)[-1]
        except Exception:
            pass


def apply_structure(wb, sheet_of: dict, ops: list) -> int:
    """Replay the editor's inserts and deletes; returns how many were applied."""
    done = 0
    for op in ops or []:
        if not isinstance(op, dict):
            continue
        ws = sheet_of.get(op.get("sheet"))
        if ws is None:
            continue
        apply_op(wb, ws, op)
        done += 1
    return done


def cellrange_ok(ref: str) -> bool:
    try:
        CellRange(ref)
        return True
    except Exception:
        return False
