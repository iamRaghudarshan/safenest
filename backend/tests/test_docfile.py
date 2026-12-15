"""docfile: a .docx into the Docs editor's tree and back, without losing what it had.

Run from backend/:  venv/Scripts/python.exe -m unittest tests.test_docfile -v

Pure — nothing here touches the disk, the database or the network. Each case is
something the editor can produce and Word has to open unchanged.
"""
from __future__ import annotations

import unittest

from app import docfile as df


def _p(*runs, **attrs):
    node = {"type": "paragraph", "content": list(runs)}
    if attrs:
        node["attrs"] = attrs
    return node


def _t(text, *marks):
    node = {"type": "text", "text": text}
    if marks:
        node["marks"] = list(marks)
    return node


def _round(tree, meta=None):
    return df.read_docx(df.write_docx(tree, meta or {}))


def _texts(node):
    if node.get("type") == "text":
        return node["text"]
    return "".join(_texts(c) for c in node.get("content", []))


def _marks(tree, text):
    """The mark types on the run that carries `text`."""
    found = []

    def walk(n):
        if n.get("type") == "text" and text in n.get("text", ""):
            found.append({m["type"]: m.get("attrs", {}) for m in n.get("marks", [])})
        for c in n.get("content", []):
            walk(c)
    walk(tree)
    return found[0] if found else {}


class RoundTrip(unittest.TestCase):
    def test_marks_survive(self):
        tree = {"type": "doc", "content": [_p(
            _t("bold", {"type": "bold"}), _t(" "),
            _t("ital", {"type": "italic"}), _t(" "),
            _t("under", {"type": "underline"}), _t(" "),
            _t("strike", {"type": "strike"}), _t(" "),
            _t("sup", {"type": "superscript"}), _t(" "),
            _t("red", {"type": "textStyle", "attrs": {"color": "#C00000", "fontFamily": "Georgia", "fontSize": "14pt"}}),
            _t(" "), _t("lit", {"type": "highlight", "attrs": {"color": "#FFF176"}}),
        )]}
        back, _ = _round(tree)
        self.assertIn("bold", _marks(back, "bold"))
        self.assertIn("italic", _marks(back, "ital"))
        self.assertIn("underline", _marks(back, "under"))
        self.assertIn("strike", _marks(back, "strike"))
        self.assertIn("superscript", _marks(back, "sup"))
        style = _marks(back, "red")["textStyle"]
        self.assertEqual(style.get("color", "").upper(), "#C00000")
        self.assertEqual(style.get("fontFamily"), "Georgia")
        self.assertEqual(style.get("fontSize"), "14pt")
        self.assertIn("highlight", _marks(back, "lit"))

    def test_link_is_not_also_underlined_and_coloured(self):
        tree = {"type": "doc", "content": [_p(_t("site", {"type": "link", "attrs": {"href": "https://example.com"}}))]}
        back, _ = _round(tree)
        m = _marks(back, "site")
        self.assertEqual(m["link"]["href"], "https://example.com")
        self.assertNotIn("underline", m)
        self.assertNotIn("textStyle", m)

    def test_headings_alignment_indent_spacing(self):
        tree = {"type": "doc", "content": [
            {"type": "heading", "attrs": {"level": 2, "textAlign": "center"}, "content": [_t("Title")]},
            _p(_t("Indented"), indent=2, lineHeight="1.5"),
        ]}
        back, _ = _round(tree)
        h, p = back["content"][0], back["content"][1]
        self.assertEqual((h["type"], h["attrs"]["level"], h["attrs"].get("textAlign")), ("heading", 2, "center"))
        self.assertEqual(p["attrs"].get("indent"), 2)
        self.assertEqual(float(p["attrs"].get("lineHeight")), 1.5)

    def test_nested_lists_and_checklist(self):
        item = lambda text, *kids: {"type": "listItem", "content": [_p(_t(text)), *kids]}  # noqa: E731
        tree = {"type": "doc", "content": [
            {"type": "bulletList", "content": [item("one", {"type": "bulletList", "content": [item("inner")]}), item("two")]},
            {"type": "orderedList", "content": [item("first"), item("second")]},
            {"type": "taskList", "content": [
                {"type": "taskItem", "attrs": {"checked": True}, "content": [_p(_t("done"))]},
                {"type": "taskItem", "attrs": {"checked": False}, "content": [_p(_t("open"))]},
            ]},
        ]}
        back, _ = _round(tree)
        types = [n["type"] for n in back["content"]]
        self.assertEqual(types, ["bulletList", "orderedList", "taskList"])
        outer = back["content"][0]["content"]
        self.assertEqual(len(outer), 2)
        self.assertEqual(outer[0]["content"][1]["type"], "bulletList")
        self.assertEqual(_texts(outer[0]["content"][1]), "inner")
        tasks = back["content"][2]["content"]
        self.assertEqual([t["attrs"]["checked"] for t in tasks], [True, False])
        self.assertEqual([_texts(t) for t in tasks], ["done", "open"])

    def test_table_with_header(self):
        cell = lambda kind, text: {"type": kind, "content": [_p(_t(text))]}  # noqa: E731
        tree = {"type": "doc", "content": [{"type": "table", "content": [
            {"type": "tableRow", "content": [cell("tableHeader", "A"), cell("tableHeader", "B")]},
            {"type": "tableRow", "content": [cell("tableCell", "1"), cell("tableCell", "2")]},
        ]}]}
        back, _ = _round(tree)
        rows = back["content"][0]["content"]
        self.assertEqual([[_texts(c) for c in r["content"]] for r in rows], [["A", "B"], ["1", "2"]])

    def test_page_break_and_rule(self):
        tree = {"type": "doc", "content": [_p(_t("before")), {"type": "pageBreak"}, _p(_t("after")), {"type": "horizontalRule"}]}
        back, _ = _round(tree)
        types = [n["type"] for n in back["content"]]
        self.assertIn("pageBreak", types)
        self.assertLess(types.index("pageBreak"), [i for i, n in enumerate(back["content"]) if _texts(n) == "after"][0])
        # A page break is its own block, not an empty paragraph beside one.
        before_break = back["content"][types.index("pageBreak") - 1]
        self.assertEqual(_texts(before_break), "before")

    def test_page_setup_header_footer_font(self):
        meta = {"page": {"size": "Letter", "orientation": "landscape",
                         "margins_mm": {"top": 20, "bottom": 20, "left": 15, "right": 15}},
                "header": "Top line", "footer": "Bottom line", "font": "Georgia", "size": 12}
        _, back = _round({"type": "doc", "content": [_p(_t("x"))]}, meta)
        self.assertEqual(back["page"]["size"], "Letter")
        self.assertEqual(back["page"]["orientation"], "landscape")
        self.assertAlmostEqual(back["page"]["margins_mm"]["left"], 15, delta=0.2)
        self.assertEqual((back["header"], back["footer"]), ("Top line", "Bottom line"))
        self.assertEqual((back["font"], float(back["size"])), ("Georgia", 12.0))

    def test_comments_with_replies_and_resolved_dropped(self):
        tree = {"type": "doc", "content": [_p(
            _t("keep", {"type": "comment", "attrs": {"commentId": "a"}}), _t(" and "),
            _t("gone", {"type": "comment", "attrs": {"commentId": "b"}}),
        )]}
        meta = {"comments": [
            {"id": "a", "author": "Asha", "text": "Check this", "replies": [{"author": "Ravi", "text": "Done"}]},
            {"id": "b", "author": "Asha", "text": "Old", "replies": [], "resolved": True},
        ]}
        back, m = _round(tree, meta)
        self.assertEqual(len(m["comments"]), 1)
        c = m["comments"][0]
        self.assertEqual((c["author"], c["text"]), ("Asha", "Check this"))
        self.assertEqual(c["replies"], [{"author": "Ravi", "text": "Done"}])
        self.assertIn("comment", _marks(back, "keep"))
        self.assertNotIn("comment", _marks(back, "gone"))

    def test_every_starter_opens(self):
        for kind in df.TEMPLATES:
            with self.subTest(kind=kind):
                tree, meta = df.read_docx(df.template_docx(kind))
                self.assertTrue(_texts(tree).strip())
                self.assertIn("page", meta)

    def test_blank_round_trips(self):
        tree, meta = df.read_docx(df.blank_docx())
        again, _ = _round(tree, meta)
        self.assertEqual(_texts(again), _texts(tree))


if __name__ == "__main__":
    unittest.main()
