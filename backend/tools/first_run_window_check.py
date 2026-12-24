"""The first-run window itself, opened for real and worked like a person would.

    venv/Scripts/python.exe tools/first_run_window_check.py <work dir>

The one window a new customer meets before anything else (idea E6,
bundle/wizard.py ask_first_run). This opens it on THIS screen, several times,
for a few seconds each: it types, presses the drawn buttons where they are,
picks folders, and saves a picture of every state into <work dir> to look at.
Leave the mouse alone while it runs.

Nothing is installed, created or signed in. The window only returns what was
typed; the folders it is pointed at are made in a temp folder and removed.
The folder dialog is the one thing swapped out (it is Windows' own window and
cannot be pressed from here): it answers with the folder each step names.

Prints one line per check and exits 0 only if every one passed. Run it after
any change to the first-run window. The launcher's use of the answer is
checked separately, by tools/first_run_check.py.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

if len(sys.argv) < 2:
    sys.exit(__doc__)
WORK = Path(sys.argv[1]).resolve()
WORK.mkdir(parents=True, exist_ok=True)
BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

os.environ["APP_BRAND"] = "SafeNest"        # the launcher sets this from the program's name
sys.path.insert(0, str(REPO / "bundle"))
import wizard  # noqa: E402

_spec = importlib.util.spec_from_file_location("runner_window", REPO / "packaging" / "runner.py")
runner = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runner)

from PIL import ImageGrab  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="safenest-firstwin-"))
PLAIN = TMP / "Photos disk"
CLOUD = TMP / "OneDrive" / "Family"
OLD = TMP / "Old computer"
for folder in (PLAIN, CLOUD, OLD / "data"):
    folder.mkdir(parents=True)
for name in ("instance.env", "finmate.db"):         # what a used records folder holds
    (OLD / "data" / name).write_text("stand-in\n", encoding="utf-8")
DEFAULT = TMP / "Programs" / "SafeNest" / "data"
DEFAULT.parent.mkdir(parents=True)

PRIYA = {"name": "Priya Sharma", "email": "priya.sharma@gmail.com"}
GOOD = "sunflower-road"
in_use = lambda path: runner._has_records(Path(path))  # noqa: E731  (the launcher's own rule)

results: list[tuple[str, bool]] = []
picks: list[str] = []
wizard.filedialog.askdirectory = lambda **_k: picks.pop(0) if picks else ""


def check(name: str, ok, detail: str = "") -> None:
    results.append((name, bool(ok)))
    print(("  PASS  " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""),
          flush=True)


def words(win) -> str:
    """Every word the window is showing, top to bottom."""
    c = win.canvas
    return " | ".join(c.itemcget(i, "text") for i in c.find_all() if c.type(i) == "text")


def press(win, tag: str) -> None:
    """Press a drawn button where it is, the way the mouse would."""
    c = win.canvas
    x0, y0, x1, y1 = c.bbox(tag)
    x, y = (x0 + x1) // 2, (y0 + y1) // 2
    for event in ("<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
        c.event_generate(event, x=x, y=y)
        c.update()


def picture(win, name: str) -> None:
    root = win.root
    root.attributes("-topmost", True)
    root.lift()
    root.update()
    x, y = win.canvas.winfo_rootx(), win.canvas.winfo_rooty()
    box = (x, y, x + win.canvas.winfo_width(), y + win.canvas.winfo_height())
    ImageGrab.grab(bbox=box).save(WORK / f"{name}.png")


def show(steps, default, licensed):
    """Open the real window and work it with `steps`, on its own event loop."""
    real_run = wizard._FirstRun.run

    def run(win):
        gen = steps(win)

        def tick():
            try:
                wait = next(gen)
            except StopIteration:
                return
            except Exception as exc:  # noqa: BLE001
                check("the steps ran to their end", False, repr(exc))
                win.root.quit()
                return
            win.root.after(wait or 120, tick)

        win.root.after(700, tick)
        return real_run(win)

    wizard._FirstRun.run = run
    try:
        return wizard.ask_first_run(str(default) if default else None, licensed, in_use=in_use)
    finally:
        wizard._FirstRun.run = real_run


# ------------------------------------------------------------- 1. a first run
def first_run(win):
    seen = words(win)
    picture(win, "1-first")
    check("it greets them by first name", "Welcome, Priya" in seen, seen[:90])
    check("it says who signs in, from the licence",
          "You sign in as" in seen and PRIYA["email"] in seen and "Licence inside" in seen)
    check("the folder is already picked, with its free space",
          str(DEFAULT) in seen.replace(" | ", "") and "free" in seen
          and "Picked for you" in seen, seen[-160:])
    check("the button says what it will do",
          "Create my account and open SafeNest" in seen
          and "Your browser opens next, already signed in." in seen)
    check("the password is asked for once", win.canvas.find_withtag("show") != ()
          and seen.count("Choose a password") == 1 and "again" not in seen.lower())
    yield

    press(win, "go")
    seen = words(win)
    check("no password: it says so and stays open",
          "Use at least 12 characters" in seen and win.out is None, seen[-80:])
    picture(win, "2-refused")
    yield

    win.entry.focus_force()
    win.entry.insert(0, "aaaaaaaaaaaa")
    win.root.update()
    seen = words(win)
    check("typing clears the refusal", "Use at least 12 characters" not in seen)
    fills = [win.canvas.itemcget(txt, "fill") for _i, txt, _s, _t in win.chips]
    check("twelve of one letter: the length rule is met, the other is not",
          fills == [win.GOOD[1], win.IDLE[1]], str(fills))
    press(win, "go")
    check("and it is refused in words", "repeats too much" in words(win))
    yield

    win.entry.delete(0, "end")
    win.entry.insert(0, GOOD)
    win.root.update()
    fills = [win.canvas.itemcget(txt, "fill") for _i, txt, _s, _t in win.chips]
    check("a good password ticks both rules", fills == [win.GOOD[1]] * 2, str(fills))
    check("it is shown as typed, so it can be checked", win.entry.cget("show") == "")
    picture(win, "3-typed")
    press(win, "show")
    check("Hide covers it, and the button turns to Show",
          win.entry.cget("show") == "•"
          and win.canvas.itemcget(win.show_text, "text") == "Show")
    press(win, "show")
    check("Show uncovers it again", win.entry.cget("show") == ""
          and win.canvas.itemcget(win.show_text, "text") == "Hide")
    yield

    picks.append(str(CLOUD).replace("\\", "/"))         # as the dialog gives it
    press(win, "change")
    seen = words(win)
    check("a cloud folder is refused, with the reason",
          "Cannot be used" in seen and "cloud folder" in seen, seen[-200:])
    picture(win, "4-cloud-folder")
    press(win, "go")
    check("and the button will not go on with it",
          "That folder cannot be used" in words(win) and win.out is None)
    yield

    picks.append(str(OLD).replace("\\", "/"))
    press(win, "change")
    seen = words(win)
    check("a folder with records in it is recognised",
          "Your records are here" in seen and "Your records are already here" in seen
          and str(OLD / "data") in seen.replace(" | ", "")
          and seen.count("Nothing is replaced") == 1, seen[-220:])
    check("no password is asked for there, and the button says Open",
          "Choose a password" not in seen and "Open SafeNest" in seen
          and "Create my account" not in seen and "password you already use" in seen)
    picture(win, "5-old-records")
    yield

    picks.append(str(OLD / "data").replace("\\", "/"))
    press(win, "change")
    check("picking the records folder itself does not nest another inside it",
          win.folder == str(OLD / "data"), win.folder)
    yield

    picks.append(str(PLAIN).replace("\\", "/"))
    press(win, "change")
    seen = words(win)
    check("an ordinary folder gets its own data folder inside, and is accepted",
          win.folder == str(PLAIN / "data") and "You picked this folder." in seen
          and "free" in seen and "Choose a password" in seen, win.folder)
    check("the password typed before is still there", win.pw.get() == GOOD)
    picture(win, "6-own-folder")
    yield

    picks.append("")                                    # the dialog was cancelled
    press(win, "change")
    check("cancelling the folder dialog changes nothing", win.folder == str(PLAIN / "data"))
    press(win, "go")


answer = show(first_run, DEFAULT, PRIYA)
check("pressing the button returns what was chosen",
      answer == {"name": "Priya Sharma", "email": "priya.sharma@gmail.com", "password": GOOD,
                 "role": "user", "path": str(PLAIN / "data")}, str(
          {k: v for k, v in answer.items() if k != "password"} if isinstance(answer, dict)
          else answer))


# ------------------------------------------------------- 2. closed, not finished
def closed(win):
    win.entry.insert(0, GOOD)
    yield
    # What the X in the corner runs: the handler the window registered for it.
    win.root.tk.call(win.root.protocol("WM_DELETE_WINDOW"))


answer = show(closed, DEFAULT, PRIYA)
check("closing the window says CLOSED, never an answer", answer == wizard.CLOSED, repr(answer))


# ------------------------------------- 3. a Mac, or a copy whose folder is settled
def no_folder(win):
    seen = words(win)
    picture(win, "7-no-folder")
    check("with no folder to choose there is no folder card",
          "Where everything is kept" not in seen and win.canvas.find_withtag("change") == ()
          and "Choose a password" in seen)
    win.entry.insert(0, GOOD)
    yield
    win.root.event_generate("<Return>")


answer = show(no_folder, None, PRIYA)
check("Enter finishes it, and no folder comes back",
      isinstance(answer, dict) and answer["path"] is None and answer["password"] == GOOD
      and answer["role"] == "user")


# ------------------------------------------------------- 4. a copy with no licence
def unlicensed(win):
    seen = words(win)
    check("with no licence it asks for a name and an email",
          "Your name" in seen and "Email address" in seen and "You sign in as" not in seen
          and "Welcome" in seen and "Welcome," not in seen)
    win.entry.insert(0, GOOD)
    press(win, "go")
    check("a missing name is refused", "Type your name." in words(win))
    win.fields["name"].insert(0, "Raghu")
    win.fields["email"].insert(0, "not-an-email")
    press(win, "go")
    check("so is something that is not an email address",
          "Type your email address" in words(win))
    yield
    win.fields["email"].delete(0, "end")
    win.fields["email"].insert(0, "  Owner@Example.com ")
    win.root.update()
    picture(win, "8-no-licence")
    yield
    press(win, "go")


answer = show(unlicensed, DEFAULT, None)
check("its account is the installation's administrator, email tidied",
      isinstance(answer, dict) and answer["role"] == "admin" and answer["name"] == "Raghu"
      and answer["email"] == "owner@example.com" and answer["path"] == str(DEFAULT),
      str({k: v for k, v in answer.items() if k != "password"} if isinstance(answer, dict)
          else answer))


# --------------------------------------------- 5. long things, which must not spill
LONG = {"name": "Venkatanarasimharajuvaripeta Subramanian",
        "email": "venkatanarasimha.subramanian.family.photos@protonmail.example.com"}
DEEP = TMP / "A very long folder name for the family" / "Photos and documents 2026" / "data"


def long_things(win):
    c = win.canvas
    picture(win, "9-long")
    width = c.winfo_reqwidth()
    spill = [c.itemcget(i, "text") for i in c.find_all()
             if c.type(i) == "text" and (c.bbox(i)[0] < 0 or c.bbox(i)[2] > width)]
    check("a long name, email and folder all stay inside the window", not spill, str(spill))
    seen = words(win).replace(" | ", "")
    check("and none of the email or the folder is lost",
          LONG["email"] in seen and str(DEEP) in seen)
    check("the window is no taller than the screen",
          c.winfo_reqheight() + 40 <= win.root.winfo_screenheight(),
          f"{c.winfo_reqheight()} of {win.root.winfo_screenheight()}")
    yield
    win.root.quit()


show(long_things, DEEP, LONG)

shutil.rmtree(TMP, ignore_errors=True)
bad = [n for n, ok in results if not ok]
print(f"\n{len(results) - len(bad)} of {len(results)} checks passed"
      + ("" if not bad else "; FAILED: " + "; ".join(bad))
      + f"\npictures in {WORK}", flush=True)
sys.exit(0 if results and not bad else 1)
