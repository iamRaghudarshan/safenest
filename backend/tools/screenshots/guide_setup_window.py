"""One picture of the real first-run window, with example answers, for the guide.

    venv/Scripts/python.exe tools/screenshots/guide_setup_window.py <shots folder>

The window is bundle/wizard.py's own (_FirstRun). It opens on THIS screen for
about two seconds and is photographed there, as tools/first_run_window_check.py
does: a tk window cannot be photographed without a screen.

Nothing is installed, made or signed in. The example folder is not on this
computer, so the one function that would look at the disk is told the answer,
and the window is closed without its button being pressed. The password is
turned to dots so nobody copies an example one off the website.

Saves 2-setup.png beside guide_pictures.py's shots.
"""
import os
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OUT = Path(sys.argv[1]) / "2-setup.png"
os.environ["APP_BRAND"] = "SafeNest"        # the launcher sets this from the program's name
sys.path.insert(0, str(REPO / "bundle"))
import wizard  # noqa: E402
from PIL import ImageGrab  # noqa: E402

EXAMPLE = "C:\\Users\\Priya\\SafeNest\\data"
PRIYA = {"name": "Priya Sharma", "email": "priya@example.com"}
wizard.review_folder = lambda path, in_use=None: {"kind": "ok", "pill": "182 GB free", "note": ""}
wizard.filedialog.askdirectory = lambda **_k: ""

win = wizard._FirstRun(EXAMPLE, PRIYA, None)
root = win.root
try:
    # As large as this screen holds, so the picture is sharp on the website.
    room = root.winfo_screenheight() - 100
    best = min(2.0, room / 620.0)
    if best > win.s:
        win.s = best
        win.cache.clear()
        win._fonts()
        win.draw()
    root.update_idletasks()
    w = win.canvas.winfo_reqwidth()
    root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}+0")
    root.deiconify()
    root.lift()
    root.attributes("-topmost", True)
    win.entry.focus_force()
    win.entry.insert(0, "sunflower-road")
    root.update()
    win._toggle()                           # dots: nobody copies an example password
    root.focus_set()                        # no blinking line in the picture
    for _ in range(12):
        root.update()
        time.sleep(0.05)
    x, y = win.canvas.winfo_rootx(), win.canvas.winfo_rooty()
    box = (x, y, x + win.canvas.winfo_width(), y + win.canvas.winfo_height())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    shot = ImageGrab.grab(bbox=box)
    shot.save(OUT)
    print("saved", OUT, shot.size, "at scale", round(win.s, 3))
finally:
    root.destroy()
