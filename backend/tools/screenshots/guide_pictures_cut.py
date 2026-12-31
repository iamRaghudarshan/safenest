"""Cut the guide's pictures out of the shots, as the files the guide shows.

    venv/Scripts/python.exe tools/screenshots/guide_pictures_cut.py <shots folder> <out folder> [v2]

The shots are guide_pictures.py's (1-form.png, 3-welcome-all.png, 5-spare.png)
and guide_setup_window.py's (2-setup.png). Writes guide-<name>-<version>.webp:
form, setup, welcome, address, phone, spare.

The boxes below belong to a 1180px-wide window photographed at 2x. A screen
that has changed needs them measured again, and the pins on the whole Welcome
picture (.pin in guide.html) placed again.

A picture made again needs a NEW version: /storefront-img is cached for a week.
Change the six names and sizes in guide.html to match;
test_the_guide_pictures_are_real_files_of_the_size_the_page_says checks them.
"""
import sys
from pathlib import Path

from PIL import Image

SRC, OUT = Path(sys.argv[1]), Path(sys.argv[2])
VERSION = sys.argv[3] if len(sys.argv) > 3 else "v1"
OUT.mkdir(parents=True, exist_ok=True)


def save(img, name, width=None, **how):
    if width and img.width > width:
        img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    f = OUT / f"guide-{name}-{VERSION}.webp"
    assert not f.exists(), f"{f.name} is there already: give a new version"
    img.convert("RGB").save(f, "WEBP", method=6, **(how or {"quality": 88}))
    print(f"{f.name:26} {img.width}x{img.height}  {f.stat().st_size // 1024} KB")


save(Image.open(SRC / "1-form.png"), "form", 900)
# Flat colours and sharp letters: kept exactly, it is smaller than at quality 90.
save(Image.open(SRC / "2-setup.png"), "setup", lossless=True)

full = Image.open(SRC / "3-welcome-all.png")
# The shot ran 16 CSS px past the window on the right: cut that off.
full = full.crop((0, 0, min(full.width, 2360), full.height))
save(full, "welcome", 1600, quality=84)
# The first two cards without their "STEP n" heads: the guide numbers them 3 and 4.
save(full.crop((90, 437, 768, 744)), "address", 680)
save(full.crop((841, 437, 1519, 1208)), "phone", 680)
# The third card is photographed by itself (5-spare.png), in the same state.
save(Image.open(SRC / "5-spare.png").crop((30, 165, 725, 960)), "spare", 680)
