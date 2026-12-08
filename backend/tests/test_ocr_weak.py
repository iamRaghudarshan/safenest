"""When a text reading is poor enough to read again from an enhanced copy.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_ocr_weak.py -q
"""
from PIL import Image

from app import ocr


def test_nothing_seen_is_not_read_twice():
    assert not ocr.weak([], [])


def test_little_or_unsure_text_is_read_again():
    assert ocr.weak(["Rs 2"], [0.95])                         # too little
    assert ocr.weak(["Electricity bill due 18 Dec 2026 BESCOM"], [0.6])   # unsure
    assert not ocr.weak(["Electricity bill due 18 Dec 2026, account 7712"], [0.97])


def test_the_enhanced_copy_is_bigger_grey_and_rgb():
    out = ocr._enhanced(Image.new("RGB", (400, 200), "white"))
    assert out.mode == "RGB" and max(out.size) == ocr.ENLARGE_TO
