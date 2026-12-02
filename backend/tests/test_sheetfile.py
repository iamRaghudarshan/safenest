"""sheetfile: an .xlsx into the editor's model and back, without losing what it had.

Run from backend/:  venv/Scripts/python.exe -m unittest tests.test_sheetfile -v

Pure — nothing here touches the disk, the database or the network. Every case
is a shape that a real spreadsheet has and that a naive conversion gets wrong.
"""
from __future__ import annotations

import datetime as dt
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook, load_workbook  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402

from app import sheetfile as sf  # noqa: E402


def _book_bytes(wb: Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _sample() -> bytes:
    """One workbook with every feature the round trip promises to keep."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws["A1"] = "Item"
    ws["B1"] = "Amount"
    ws["A1"].font = Font(bold=True, color="FFFFFFFF", name="Arial", size=14)
    ws["A1"].fill = PatternFill(patternType="solid", fgColor="FF0D9488")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws["A2"] = "Rent"
    ws["B2"] = 12000
    ws["A3"] = "Food"
    ws["B3"] = 4500.5
    ws["B4"] = "=SUM(B2:B3)"
    ws["C2"] = "007"                       # a string that looks like a number
    ws["D2"] = True
    ws["E2"] = dt.date(2026, 11, 27)
    ws["E2"].number_format = "dd-mm-yyyy"
    ws["B2"].number_format = "#,##0.00"
    ws["B2"].border = Border(bottom=Side(style="thin", color="FFFF0000"))
    ws["F2"] = "tilted"
    ws["F2"].alignment = Alignment(textRotation=45)
    ws.merge_cells("A6:C6")
    ws["A6"] = "merged heading"
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["C"].hidden = True
    ws.row_dimensions[2].height = 30
    ws.freeze_panes = "B2"
    ws.sheet_properties.tabColor = "FF00FF"
    hidden = wb.create_sheet("Notes")
    hidden["A1"] = "secret"
    hidden.sheet_state = "hidden"
    return _book_bytes(wb)


class ReadXlsx(unittest.TestCase):
    def setUp(self):
        self.book = sf.read_xlsx(_sample(), "Budget", "doc-1")
        self.s1 = self.book["sheets"][self.book["sheetOrder"][0]]
        self.cells = self.s1["cellData"]

    def cell(self, r, c):
        return self.cells[str(r)][str(c)]

    def style(self, r, c):
        return self.book["styles"][self.cell(r, c)["s"]]

    def test_shape_is_univer_workbook(self):
        self.assertEqual(self.book["id"], "doc-1")
        self.assertEqual(self.book["locale"], "enUS")
        self.assertEqual(len(self.book["sheetOrder"]), 2)
        self.assertEqual(self.s1["name"], "Budget")
        self.assertIn("styles", self.book)

    def test_values_and_types(self):
        self.assertEqual(self.cell(0, 0), {"v": "Item", "t": sf.CT_STRING, "s": self.cell(0, 0)["s"]})
        self.assertEqual(self.cell(1, 1)["v"], 12000)
        self.assertEqual(self.cell(1, 1)["t"], sf.CT_NUMBER)
        self.assertEqual(self.cell(2, 1)["v"], 4500.5)
        # "007" must survive as text, or the next save turns it into 7.
        self.assertEqual(self.cell(1, 2), {"v": "007", "t": sf.CT_FORCE_STRING})
        self.assertEqual(self.cell(1, 3), {"v": 1, "t": sf.CT_BOOLEAN})

    def test_formula_kept_as_formula(self):
        c = self.cell(3, 1)
        self.assertEqual(c["f"], "=SUM(B2:B3)")
        # openpyxl wrote no cached value, so there is none to show.
        self.assertNotIn("v", c)

    def test_date_is_a_serial_with_a_date_format(self):
        c = self.cell(1, 4)
        self.assertEqual(c["t"], sf.CT_NUMBER)
        self.assertAlmostEqual(c["v"], 46353.0)      # 2026-11-27 in Excel's 1900 system
        self.assertEqual(self.style(1, 4)["n"]["pattern"], "dd-mm-yyyy")

    def test_header_style(self):
        st = self.style(0, 0)
        self.assertEqual(st["bl"], 1)
        self.assertEqual(st["ff"], "Arial")
        self.assertEqual(st["fs"], 14)
        self.assertEqual(st["cl"], {"rgb": "#FFFFFF"})
        self.assertEqual(st["bg"], {"rgb": "#0D9488"})
        self.assertEqual(st["ht"], sf.H_CENTER)
        self.assertEqual(st["vt"], sf.V_MIDDLE)
        self.assertEqual(st["tb"], sf.WRAP)

    def test_number_format_and_border(self):
        st = self.style(1, 1)
        self.assertEqual(st["n"]["pattern"], "#,##0.00")
        self.assertEqual(st["bd"]["b"], {"s": 1, "cl": {"rgb": "#FF0000"}})

    def test_rotation(self):
        self.assertEqual(self.style(1, 5)["tr"], {"a": 45})

    def test_merge_width_height_hidden_freeze(self):
        self.assertEqual(self.s1["mergeData"],
                         [{"startRow": 5, "endRow": 5, "startColumn": 0, "endColumn": 2}])
        self.assertEqual(self.s1["columnData"]["0"]["w"], 145)       # 20 chars -> 20*7+5
        self.assertEqual(self.s1["columnData"]["2"]["hd"], 1)
        self.assertEqual(self.s1["rowData"]["1"]["h"], 40)            # 30 pt -> 40 px
        self.assertEqual(self.s1["freeze"],
                         {"startRow": 1, "startColumn": 1, "xSplit": 1, "ySplit": 1})

    def test_tab_colour_and_hidden_sheet(self):
        self.assertEqual(self.s1["tabColor"], "#FF00FF")
        s2 = self.book["sheets"][self.book["sheetOrder"][1]]
        self.assertEqual(s2["name"], "Notes")
        self.assertEqual(s2["hidden"], 1)

    def test_grid_has_room_beyond_the_data(self):
        self.assertGreaterEqual(self.s1["rowCount"], sf.MIN_ROWS)
        self.assertGreaterEqual(self.s1["columnCount"], sf.MIN_COLS)

    def test_styles_are_deduplicated(self):
        wb = Workbook()
        ws = wb.active
        for r in range(1, 51):
            ws.cell(row=r, column=1, value=r).font = Font(bold=True)
        book = sf.read_xlsx(_book_bytes(wb), "t", "u")
        self.assertEqual(len(book["styles"]), 1)

    def test_not_a_zip_is_refused_with_a_sentence(self):
        with self.assertRaises(sf.SheetError) as cm:
            sf.read_xlsx(b"\xd0\xcf\x11\xe0 this is an old .xls", "t", "u")
        self.assertIn("xlsx", str(cm.exception))

    def test_too_many_cells_is_refused(self):
        old = sf.MAX_CELLS
        sf.MAX_CELLS = 10
        try:
            wb = Workbook()
            ws = wb.active
            for r in range(1, 13):
                ws.cell(row=r, column=1, value=r)
            with self.assertRaises(sf.SheetError):
                sf.read_xlsx(_book_bytes(wb), "t", "u")
        finally:
            sf.MAX_CELLS = old


class RoundTrip(unittest.TestCase):
    """read -> write -> read again lands on the same book."""

    def setUp(self):
        self.first = sf.read_xlsx(_sample(), "Budget", "u")
        self.raw = sf.write_xlsx(self.first)
        self.wb = load_workbook(io.BytesIO(self.raw))
        self.ws = self.wb["Budget"]

    def test_values(self):
        self.assertEqual(self.ws["A1"].value, "Item")
        self.assertEqual(self.ws["B2"].value, 12000)
        self.assertEqual(self.ws["B3"].value, 4500.5)
        self.assertEqual(self.ws["B4"].value, "=SUM(B2:B3)")
        self.assertEqual(self.ws["C2"].value, "007")
        self.assertIs(self.ws["D2"].value, True)
        # Written as the serial plus the format. openpyxl reads that back as a
        # datetime — which is the point: Excel will show a date.
        self.assertEqual(self.ws["E2"].value, dt.datetime(2026, 11, 27))
        self.assertEqual(self.ws["E2"].number_format, "dd-mm-yyyy")

    def test_styles(self):
        a1 = self.ws["A1"]
        self.assertTrue(a1.font.b)
        self.assertEqual(a1.font.name, "Arial")
        self.assertEqual(float(a1.font.sz), 14.0)
        self.assertEqual(a1.font.color.rgb[-6:], "FFFFFF")
        self.assertEqual(a1.fill.fgColor.rgb[-6:], "0D9488")
        self.assertEqual(a1.alignment.horizontal, "center")
        self.assertEqual(a1.alignment.vertical, "center")
        self.assertTrue(a1.alignment.wrap_text)
        self.assertEqual(self.ws["B2"].number_format, "#,##0.00")
        self.assertEqual(self.ws["B2"].border.bottom.style, "thin")
        self.assertEqual(self.ws["B2"].border.bottom.color.rgb[-6:], "FF0000")
        self.assertEqual(self.ws["F2"].alignment.textRotation, 45)

    def test_layout(self):
        self.assertEqual([str(r) for r in self.ws.merged_cells.ranges], ["A6:C6"])
        self.assertAlmostEqual(self.ws.column_dimensions["A"].width, 20, places=1)
        self.assertTrue(self.ws.column_dimensions["C"].hidden)
        self.assertAlmostEqual(self.ws.row_dimensions[2].height, 30, places=1)
        self.assertEqual(self.ws.freeze_panes, "B2")
        self.assertEqual(self.ws.sheet_properties.tabColor.rgb[-6:], "FF00FF")
        self.assertEqual(self.wb["Notes"].sheet_state, "hidden")

    def test_second_read_matches_first(self):
        again = sf.read_xlsx(self.raw, "Budget", "u")
        s_a = self.first["sheets"][self.first["sheetOrder"][0]]
        s_b = again["sheets"][again["sheetOrder"][0]]
        self.assertEqual(s_a["cellData"].keys(), s_b["cellData"].keys())
        for r in s_a["cellData"]:
            for c in s_a["cellData"][r]:
                a, b = dict(s_a["cellData"][r][c]), dict(s_b["cellData"][r][c])
                a.pop("s", None); b.pop("s", None)
                self.assertEqual(a, b, f"cell {r},{c}")
        self.assertEqual(s_a["mergeData"], s_b["mergeData"])
        self.assertEqual(s_a["freeze"], s_b["freeze"])
        self.assertEqual(s_a["columnData"], s_b["columnData"])


class Deterministic(unittest.TestCase):
    def test_same_book_same_bytes(self):
        """The router tells "no change" from "change" by hash. That only works
        if writing the same book twice gives the same bytes — openpyxl's
        default timestamps would have made every autosave a change."""
        book = sf.read_xlsx(_sample(), "Budget", "u")
        first = sf.write_xlsx(book)
        # Across a second boundary, which is where zip entry stamps differed.
        import time
        time.sleep(2.1)
        self.assertEqual(first, sf.write_xlsx(book))


class WriteFromEditor(unittest.TestCase):
    """Shapes the EDITOR produces that a file never does."""

    def _one(self, entry, styles=None):
        book = {"sheetOrder": ["s"], "sheets": {"s": {"name": "S", "cellData": {"0": {"0": entry}}}},
                "styles": styles or {}}
        ws = load_workbook(io.BytesIO(sf.write_xlsx(book))).active
        return ws["A1"]

    def test_inline_style_and_rgb_function_colour(self):
        c = self._one({"v": "x", "t": 1, "s": {"bl": 1, "cl": {"rgb": "rgb(255, 0, 0)"},
                                               "bg": {"rgb": "rgba(0,0,255,0.5)"}}})
        self.assertTrue(c.font.b)
        self.assertEqual(c.font.color.rgb[-6:], "FF0000")
        self.assertEqual(c.fill.fgColor.rgb[-6:], "0000FF")

    def test_boolean_shapes(self):
        self.assertIs(self._one({"v": 1, "t": 3}).value, True)
        self.assertIs(self._one({"v": 0, "t": 3}).value, False)
        self.assertIs(self._one({"v": "TRUE", "t": 3}).value, True)

    def test_number_sent_as_string_is_still_a_number(self):
        self.assertEqual(self._one({"v": "42", "t": 2}).value, 42)
        self.assertEqual(self._one({"v": "4.5", "t": 2}).value, 4.5)

    def test_force_string_stays_text(self):
        self.assertEqual(self._one({"v": "007", "t": 4}).value, "007")

    def test_rich_text_becomes_its_plain_text(self):
        p = {"body": {"dataStream": "Hello world\r\n", "textRuns": [{"st": 0, "ed": 5, "ts": {"bl": 1}}]}}
        self.assertEqual(self._one({"p": p}).value, "Hello world")

    def test_formula_without_equals_gets_one(self):
        self.assertEqual(self._one({"f": "SUM(A2:A3)"}).value, "=SUM(A2:A3)")

    def test_shared_formula_is_shifted_from_its_origin(self):
        book = {"sheetOrder": ["s"], "sheets": {"s": {"name": "S", "cellData": {
            "0": {"2": {"f": "=A1+B1", "si": "k1"}},
            "1": {"2": {"si": "k1"}},
            "2": {"2": {"si": "k1"}},
        }}}, "styles": {}}
        ws = load_workbook(io.BytesIO(sf.write_xlsx(book))).active
        self.assertEqual(ws["C1"].value, "=A1+B1")
        self.assertEqual(ws["C2"].value, "=A2+B2")
        self.assertEqual(ws["C3"].value, "=A3+B3")

    def test_sheet_names_are_made_legal_and_unique(self):
        book = {"sheetOrder": ["a", "b"], "sheets": {
            "a": {"name": "Q1/Q2: plan?", "cellData": {}},
            "b": {"name": "Q1 Q2  plan ", "cellData": {}}}, "styles": {}}
        wb = load_workbook(io.BytesIO(sf.write_xlsx(book)))
        self.assertEqual(wb.sheetnames, ["Q1 Q2  plan", "Q1 Q2  plan (2)"])

    def test_widths_heights_merges_freeze(self):
        book = {"sheetOrder": ["s"], "sheets": {"s": {
            "name": "S", "cellData": {"0": {"0": {"v": 1, "t": 2}}},
            "columnData": {"0": {"w": 145}, "1": {"hd": 1}},
            "rowData": {"0": {"h": 40}, "1": {"h": 60, "ia": 1}, "2": {"hd": 1}},
            "mergeData": [{"startRow": 3, "endRow": 4, "startColumn": 0, "endColumn": 1}],
            "freeze": {"startRow": 2, "startColumn": 1, "xSplit": 1, "ySplit": 2},
        }}, "styles": {}}
        ws = load_workbook(io.BytesIO(sf.write_xlsx(book))).active
        self.assertAlmostEqual(ws.column_dimensions["A"].width, 20, places=1)
        self.assertTrue(ws.column_dimensions["B"].hidden)
        self.assertAlmostEqual(ws.row_dimensions[1].height, 30, places=1)
        self.assertIsNone(ws.row_dimensions[2].height)       # auto height is Excel's to measure
        self.assertTrue(ws.row_dimensions[3].hidden)
        self.assertEqual([str(r) for r in ws.merged_cells.ranges], ["A4:B5"])
        self.assertEqual(ws.freeze_panes, "B3")

    def test_garbage_is_refused_not_crashed(self):
        with self.assertRaises(sf.SheetError):
            sf.write_xlsx({"sheets": "nope"})
        with self.assertRaises(sf.SheetError):
            sf.write_xlsx({"sheets": {}})
        # Junk cells are skipped, not fatal.
        ws = load_workbook(io.BytesIO(sf.write_xlsx({"sheets": {"s": {"cellData": {
            "x": {"0": {"v": 1}}, "0": {"y": {"v": 2}, "-1": {"v": 3}, "0": "not a cell", "1": {"v": 9, "t": 2}}}}}}))).active
        self.assertEqual(ws["B1"].value, 9)


class ShiftFormula(unittest.TestCase):
    def test_relative_moves_absolute_stays(self):
        self.assertEqual(sf.shift_formula("=A1+$B$1+C$1+$D1", 2, 1), "=B3+$B$1+D$1+$D3")

    def test_ranges_and_sheet_qualified(self):
        self.assertEqual(sf.shift_formula("=SUM(A1:A10)", 0, 2), "=SUM(C1:C10)")
        self.assertEqual(sf.shift_formula("=Data!A1*2", 1, 0), "=Data!A2*2")
        self.assertEqual(sf.shift_formula("='My Sheet'!B2", 1, 1), "='My Sheet'!C3")
        # A sheet called Q12 is a name, not a cell.
        self.assertEqual(sf.shift_formula("=Q12!A1", 1, 0), "=Q12!A2")

    def test_function_names_and_strings_are_not_references(self):
        self.assertEqual(sf.shift_formula('=LOG10(A1)&"A1"', 1, 0), '=LOG10(A2)&"A1"')
        self.assertEqual(sf.shift_formula("=ATAN2(A1,B1)", 0, 1), "=ATAN2(B1,C1)")

    def test_off_sheet_becomes_ref_error(self):
        self.assertEqual(sf.shift_formula("=A1", -1, 0), "=#REF!")
        self.assertEqual(sf.shift_formula("=A1", 0, -1), "=#REF!")

    def test_lowercase_columns(self):
        self.assertEqual(sf.shift_formula("=a1+b2", 1, 1), "=B2+C3")

    def test_no_shift_is_identity(self):
        self.assertEqual(sf.shift_formula("=A1", 0, 0), "=A1")


class Csv(unittest.TestCase):
    def test_read_types(self):
        book = sf.read_csv(b"\xef\xbb\xbfname,qty,code,price\nTea,3,007,4.50\n", "t", "u")
        cells = book["sheets"]["sheet-1"]["cellData"]
        self.assertEqual(cells["0"]["0"], {"v": "name", "t": sf.CT_STRING})
        self.assertEqual(cells["1"]["1"], {"v": 3, "t": sf.CT_NUMBER})
        self.assertEqual(cells["1"]["2"], {"v": "007", "t": sf.CT_STRING})
        self.assertEqual(cells["1"]["3"], {"v": 4.5, "t": sf.CT_NUMBER})

    def test_write_uses_computed_value_for_formulas(self):
        book = sf.read_csv(b"a,b\n1,2\n", "t", "u")
        book["sheets"]["sheet-1"]["cellData"]["1"]["2"] = {"f": "=A2+B2", "v": 3, "t": 2}
        book["sheets"]["sheet-1"]["cellData"]["2"] = {"0": {"v": 1, "t": 3}}
        out = sf.write_csv(book).decode()
        self.assertEqual(out, "a,b,\r\n1,2,3\r\nTRUE,,\r\n")

    def test_tsv_delimiter(self):
        book = sf.read_csv(b"a\tb\n", "t", "u", delimiter="\t")
        self.assertEqual(book["sheets"]["sheet-1"]["cellData"]["0"]["1"]["v"], "b")
        self.assertEqual(sf.write_csv(book, delimiter="\t").decode(), "a\tb\r\n")


class Colours(unittest.TestCase):
    def test_hex_shapes(self):
        self.assertEqual(sf._hex_of("#0d9488"), "0D9488")
        self.assertEqual(sf._hex_of("0D9488FF"), "0D9488")
        self.assertEqual(sf._hex_of("rgb(13,148,136)"), "0D9488")
        self.assertIsNone(sf._hex_of("transparent"))
        self.assertIsNone(sf._hex_of(None))

    def test_tint(self):
        self.assertEqual(sf._apply_tint("4472C4", 0.0), "4472C4")
        lighter = sf._apply_tint("4472C4", 0.6)
        darker = sf._apply_tint("4472C4", -0.5)
        self.assertGreater(int(lighter[:2], 16), 0x44)
        self.assertLess(int(darker[:2], 16), 0x44)

    def test_theme_colour_round_trips_to_a_real_colour(self):
        wb = Workbook()
        ws = wb.active
        ws["A1"] = "x"
        from openpyxl.styles.colors import Color
        ws["A1"].fill = PatternFill(patternType="solid", fgColor=Color(theme=4, tint=0.4))
        book = sf.read_xlsx(_book_bytes(wb), "t", "u")
        st = book["styles"][book["sheets"]["sheet-1"]["cellData"]["0"]["0"]["s"]]
        self.assertTrue(st["bg"]["rgb"].startswith("#"))
        self.assertNotEqual(st["bg"]["rgb"], "#4472C4")     # tinted, not the raw accent


class Blank(unittest.TestCase):
    def test_blank_opens(self):
        book = sf.read_xlsx(sf.blank_xlsx(), "New", "u")
        self.assertEqual(book["sheets"]["sheet-1"]["name"], "Sheet1")
        self.assertEqual(book["sheets"]["sheet-1"]["cellData"], {})


if __name__ == "__main__":
    unittest.main()
