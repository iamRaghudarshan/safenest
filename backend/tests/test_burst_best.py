"""The cover of a burst is its best frame: sharpest, faces count.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_burst_best.py -q
"""
from types import SimpleNamespace

import numpy as np
from PIL import Image, ImageFilter

from app import bursts


def _p(i):
    return SimpleNamespace(id=i)


def test_sharpest_frame_wins():
    run = [_p(1), _p(2), _p(3)]
    assert bursts.best(run, {1: 40, 2: 300, 3: 120}, {}).id == 2


def test_faces_break_a_near_tie_but_not_a_blur():
    run = [_p(1), _p(2)]
    assert bursts.best(run, {1: 300, 2: 280}, {2: 2}).id == 2     # nearly as sharp, faces in it
    assert bursts.best(run, {1: 300, 2: 60}, {2: 3}).id == 1      # faces cannot rescue a blur


def test_unmeasured_burst_keeps_its_first_frame():
    run = [_p(5), _p(6), _p(7)]
    assert bursts.best(run, {}, {}).id == 5


def test_sharpness_reads_focus_from_the_file(tmp_path):
    rng = np.random.default_rng(1)
    img = Image.fromarray((rng.random((300, 300)) * 255).astype("uint8"))
    sharp, soft = tmp_path / "a.jpg", tmp_path / "b.jpg"
    img.save(sharp)
    img.filter(ImageFilter.GaussianBlur(4)).save(soft)
    assert bursts.sharpness(str(sharp)) > 5 * bursts.sharpness(str(soft))
    assert bursts.sharpness(str(tmp_path / "missing.jpg")) == 0.0
