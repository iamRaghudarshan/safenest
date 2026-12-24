"""A setup window, for people who should never have to meet a terminal.

Standard library only — tkinter and nothing else. This runs BEFORE the
dependencies are installed, so anything from pip is unavailable by definition,
and it has to work on a machine that has never seen this app.

Everything here is optional. `run()` returns None when there is no display, no
tkinter, or the person closes the window, and setup.py falls back to asking the
same questions at the prompt. A missing GUI toolkit must never be the reason
somebody cannot install the app.

One window is the exception to "tkinter and nothing else": ask_first_run(), the
packaged copy's first run, is painted with Pillow, which that copy always
carries. It imports Pillow only when it is called, and answers None where
there is none, so the caller falls back to the two plain windows below it.
"""
from __future__ import annotations

import math
import os
import queue
import sys
import threading
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, ttk
    # macOS ships an ancient Tk 8.5 with its Command Line Tools Python. Apple has
    # deprecated it and it is known to hang or crash outright on recent macOS —
    # which is worse than having no window at all, because a crash takes the whole
    # installer down instead of falling back. Anything below 8.6 uses the prompts.
    HAVE_TK = float(tk.TkVersion) >= 8.6
except Exception:                       # headless Linux, or a Python built without Tk
    HAVE_TK = False

# The brand shown to the person installing. Written capitalised on purpose: a
# SOURCE bundle has this constant rewritten case-sensitively at build time
# (bundler.BRAND_TOKEN). A COMPILED copy cannot be rewritten -- the file is
# bytecode inside the executable -- so it reads APP_BRAND from the environment,
# which the packaged launcher sets from the database before opening this window.
# Without that, a renamed app asked for its password under the old name.
BRAND_NAME = "App"


def brand() -> str:
    import os
    return (os.environ.get("APP_BRAND") or "").strip() or BRAND_NAME


def _title() -> str:
    return f"{brand()} Setup"


WIDTH, HEIGHT = 760, 720

# Kept close to the app's own palette so the installer and the app look related.
STEPS = (("1", "Your data"), ("2", "Access"), ("3", "Sign in"))

# Named sizes rather than numbers scattered through the layout — the previous
# 8pt hints were genuinely hard to read on a laptop screen.
F_TITLE = ("Segoe UI", 24, "bold")
F_SUB = ("Segoe UI", 11)
F_H = ("Segoe UI", 17, "bold")
F_BODY = ("Segoe UI", 11)
F_LABEL = ("Segoe UI", 11, "bold")
F_HINT = ("Segoe UI", 10)
F_BTN = ("Segoe UI", 12, "bold")

# Usable text width: window minus the 214px rail minus the pane's own padding.
TEXTW = WIDTH - 214 - 96

BRAND = "#5b5bd6"


def accent() -> str:
    """The app's theme colour, so the installer matches the app it installs.

    Same reasoning as brand(): a renamed app with its own colour should not open
    a setup window in the colour it was compiled with.
    """
    import os
    import re
    v = (os.environ.get("APP_THEME") or "").strip()
    return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v or "") else BRAND


def _shade(hex_colour: str, factor: float) -> str:
    """Darken a #rrggbb colour. Used for button hover and pressed states."""
    try:
        r, g, b = (int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
        return "#%02x%02x%02x" % (int(r * factor), int(g * factor), int(b * factor))
    except Exception:
        return hex_colour


INK = "#1a1a2e"
SOFT = "#6b7280"
LINE = "#e5e7eb"
BG = "#f7f7fb"
CARD = "#ffffff"
OK_ = "#16a34a"
WARN = "#d97706"


def _dpi_aware() -> None:
    """Tell Windows this program draws its own pixels.

    Without it Windows renders the window at 96 DPI and then stretches the result
    to the display's scaling factor, so on any laptop set to 125% or 150% — which
    is most of them now — every label comes out visibly soft and the window lands
    in the wrong place. Harmless everywhere else; macOS handles this itself.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()        # older Windows
        except Exception:
            pass


def _is_system_folder(p: Path) -> bool:
    """Folders Windows guards, which must never be written to as a test.

    Named rather than detected: there is no portable way to ask "will writing here
    stall?", and the answer is only ever yes for this handful.
    """
    if os.name != "nt":
        return False
    try:
        resolved = p.resolve()
    except OSError:
        resolved = p
    drive = Path(resolved.anchor)
    guarded = {drive / n for n in ("Users", "Windows",
                                   "Program Files", "Program Files (x86)")}
    return resolved in guarded


def writability(path: str) -> tuple[bool, str]:
    """Can the app actually save into this folder? (ok, reason-if-not)

    Checked here, at the moment the folder is chosen, because the alternative is
    what used to happen: the whole setup ran, seventy packages downloaded, and
    only then did the first write fail with a Python traceback. The usual culprit
    is a drive formatted on Windows — macOS mounts NTFS read-only, so it looks
    perfectly fine right up until something tries to write to it.
    """
    target = Path(path).expanduser()
    probe = target
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent          # nearest folder that exists is what we can test
    if not probe.exists():
        return False, "That location does not exist."
    if not probe.is_dir():
        return False, "That is a file, not a folder."

    # NEVER write into a folder the app does not own, even to test it. Windows
    # Controlled Folder Access intercepts a write to C:\Users and does not return
    # -- measured here: no result after two minutes -- so probing an ancestor froze
    # the setup window solid for anyone who typed a path under one. Existence and
    # the read-only flag are metadata reads and always answer.
    if _is_system_folder(probe):
        if probe == target:
            return False, ("Windows protects that folder. Choose somewhere inside "
                           "your own user folder, or another drive.")
        # They typed a path whose parent does not exist either -- usually a
        # mistyped user name. Saying "Windows protects that folder" about a folder
        # they did not type is true of the ancestor and baffling to read.
        return False, (f"That folder cannot be created, because {probe} does not "
                       "allow it. Check the path, or pick one with Browse.")
    if probe != target:
        # The folder itself does not exist yet, so there is nothing safe to write
        # into. mkdir at the moment it is used is what proves it, and that failure
        # is reported with the path in it.
        if not os.access(probe, os.W_OK):
            return False, "That location cannot be written to."
        return True, ""

    try:
        import tempfile
        with tempfile.NamedTemporaryFile(dir=probe, prefix=".finmate-", suffix=".tmp"):
            pass
    except OSError as exc:
        if getattr(exc, "errno", None) == 30 or "read-only" in str(exc).lower():
            # Test the path the user actually typed, not the parent we probed —
            # on an unmounted or missing path the probe walks up to "/", which
            # would hide the very clue that explains the failure.
            if "/Volumes/" in target.as_posix():   # as_posix: str() gives \ on Windows
                return False, ("This drive is read-only. Drives formatted on Windows "
                               "(NTFS) cannot be written to by macOS — reformat it as "
                               "exFAT, or choose a folder in your home directory.")
            return False, "This location is read-only, so nothing can be saved there."
        return False, f"{brand()} cannot write here: {exc.strerror or exc}"
    return True, ""


def _scale_for_dpi(root) -> None:
    """Size the text to the screen rather than to an assumption about it."""
    try:
        dpi = root.winfo_fpixels("1i")
        if dpi > 0:
            root.tk.call("tk", "scaling", dpi / 72.0)
    except Exception:
        pass


class Btn:
    """A button that looks the same on Windows and macOS.

    tk.Button cannot be used for anything coloured: on macOS the Aqua theme draws
    its own control and IGNORES bg entirely, so a "purple button with white text"
    arrives as white text on a light grey button — effectively invisible, which is
    exactly what happened. A Frame with a Label inside honours colour on every
    platform, so this draws the button rather than asking the toolkit for one.
    """

    def __init__(self, parent, text, command, kind="primary"):
        self.command = command
        self.kind = kind
        self.enabled = True
        fill, ink, edge = self._palette(kind)
        self.frame = tk.Frame(parent, bg=fill, highlightthickness=1,
                              highlightbackground=edge, highlightcolor=edge,
                              cursor="hand2")
        self.label = tk.Label(self.frame, text=text, bg=fill, fg=ink,
                              font=F_BTN if kind == "primary" else F_BODY,
                              padx=30 if kind == "primary" else 20, pady=11)
        self.label.pack()
        for w in (self.frame, self.label):
            w.bind("<Button-1>", self._press)
            w.bind("<ButtonRelease-1>", self._release)
            w.bind("<Enter>", lambda e: self._paint(hover=True))
            w.bind("<Leave>", lambda e: self._paint())
        self._paint()

    @staticmethod
    def _palette(kind, hover=False, down=False):
        if kind == "primary":
            base = accent()
            # Hover and pressed are the theme colour darkened, so a rebranded app
            # gets matching states instead of the old hard-coded purple.
            fill = _shade(base, 0.80) if down else (_shade(base, 0.90) if hover else base)
            return fill, "white", fill
        if kind == "danger":
            return (BG if not hover else "#f0e6e6"), "#b91c1c", LINE
        return (BG if not hover else "#ececf6"), INK, LINE

    def _paint(self, hover=False, down=False):
        if not self.enabled:
            self.frame.config(bg=LINE, highlightbackground=LINE)
            self.label.config(bg=LINE, fg=SOFT)
            return
        fill, ink, edge = self._palette(self.kind, hover, down)
        self.frame.config(bg=fill, highlightbackground=edge)
        self.label.config(bg=fill, fg=ink)

    def _press(self, _e):
        if self.enabled:
            self._paint(down=True)

    def _release(self, _e):
        if not self.enabled:
            return
        self._paint(hover=True)
        self.command()

    def set_text(self, text):
        self.label.config(text=text)

    def set_enabled(self, on: bool):
        self.enabled = bool(on)
        self.frame.config(cursor="hand2" if on else "arrow")
        self._paint()

    def pack(self, **kw):
        self.frame.pack(**kw)
        return self

    def pack_forget(self):
        self.frame.pack_forget()

    def is_shown(self):
        return bool(self.frame.winfo_ismapped())


class Wizard:
    """Three steps: where the data lives, how it is reached, who signs in."""

    def __init__(self, cfg: dict, licensed: dict | None = None,
                 needs_account: bool = True, default_dir: str = ""):
        self.cfg = dict(cfg)
        self.licensed = licensed or {}
        self.needs_account = needs_account
        self.result: dict | None = None
        self.step = 0

        _dpi_aware()
        self.root = tk.Tk()
        self.root.title(_title())
        self.root.configure(bg=BG)
        _scale_for_dpi(self.root)
        self.root.minsize(WIDTH, HEIGHT)
        self._centre()

        style = ttk.Style()
        # 'aqua' on macOS and 'vista' on Windows are the native themes; 'clam' is
        # the reasonable fallback anywhere else. Picking one that does not exist
        # raises, so only ever set one that the platform reports.
        for name in ("aqua", "vista", "clam", "default"):
            if name in style.theme_names():
                style.theme_use(name)
                break

        self.vars = {
            "data_dir": tk.StringVar(value=self.cfg.get("data_dir") or default_dir),
            "port": tk.StringVar(value=str(self.cfg.get("port", "8080"))),
            "lan": tk.BooleanVar(value=bool(self.cfg.get("lan", True))),
            # A bought copy defaults to local-only. Anything else asks the customer
            # for infrastructure they were never sold.
            "internet": tk.StringVar(value=self.cfg.get("internet", "none")),
            "tunnel_token": tk.StringVar(value=self.cfg.get("tunnel_token", "")),
            "public_url": tk.StringVar(value=self.cfg.get("public_url", "")),
            "name": tk.StringVar(value=self.licensed.get("name", "")),
            "email": tk.StringVar(value=self.licensed.get("email", "")),
            "pw1": tk.StringVar(),
            "pw2": tk.StringVar(),
        }

        self._chrome()
        self._scroller()
        self._render()
        self.root.protocol("WM_DELETE_WINDOW", self._confirm_cancel)

    # ------------------------------------------------------------------ layout
    def _centre(self):
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - WIDTH) // 2
        y = max(0, (self.root.winfo_screenheight() - HEIGHT) // 3)
        self.root.geometry(f"{WIDTH}x{HEIGHT}+{x}+{y}")

    def _chrome(self):
        """The layout every desktop installer uses: branded rail on the left with
        the steps, white working area on the right, buttons along the bottom.

        People have installed software before. Matching the shape they already know
        means the window explains itself before they read a word of it."""
        # Bottom bar first: in tk, whatever packs to a side claims its space, so
        # the content area must be packed last to take what is left.
        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", side="bottom")
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x", side="bottom")

        self.next_btn = Btn(foot, "Next", self._next, "primary")
        self.next_btn.pack(side="right", padx=(0, 26), pady=18)
        self.back_btn = Btn(foot, "Back", self._back, "quiet")
        self.back_btn.pack(side="right", padx=(0, 12), pady=18)
        self.cancel_btn = Btn(foot, "Cancel", self._confirm_cancel, "quiet")
        self.cancel_btn.pack(side="left", padx=26, pady=18)
        self.dots = tk.Label(foot, text="", bg=BG, fg=SOFT, font=F_HINT)
        self.dots.pack(side="left")

        main = tk.Frame(self.root, bg=CARD)
        main.pack(fill="both", expand=True)

        rail = tk.Frame(main, bg=BRAND, width=214)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)      # keep the rail's width whatever it contains
        tk.Label(rail, text=brand(), bg=accent(), fg="white", font=F_TITLE,
                 anchor="w").pack(fill="x", padx=22, pady=(26, 2))
        tk.Label(rail, text="Setup", bg=BRAND, fg="#c9c9ef", font=F_SUB,
                 anchor="w").pack(fill="x", padx=22, pady=(0, 26))

        self.pips = []
        for num, label in STEPS:
            row = tk.Frame(rail, bg=BRAND)
            row.pack(fill="x", pady=2)
            dot = tk.Label(row, text=num, bg=BRAND, fg="#b9b9e8", width=3,
                           font=("Segoe UI", 11, "bold"), anchor="e")
            dot.pack(side="left", padx=(14, 0), pady=7)
            txt = tk.Label(row, text=label, bg=BRAND, fg="#b9b9e8", font=F_BODY,
                           anchor="w")
            txt.pack(side="left", fill="x", expand=True, padx=(10, 14), pady=7)
            self.pips.append((row, dot, txt))

        self.sub = tk.Label(rail, text="", bg=BRAND, fg="#a9a9dd", font=F_HINT,
                            anchor="w", justify="left", wraplength=170)
        self.sub.pack(side="bottom", fill="x", padx=22, pady=22)

        self.stage = tk.Frame(main, bg=CARD)
        self.stage.pack(side="left", fill="both", expand=True)

    def _mark_steps(self):
        """Colour the rail: done, current, still to come."""
        for i, (row, dot, txt) in enumerate(self.pips):
            if i == self.step:
                dot.config(fg="white", bg="#4a4ac4")
                txt.config(fg="white", font=("Segoe UI", 11, "bold"))
                row.config(bg="#4a4ac4")
            else:
                done = i < self.step
                dot.config(fg="#dcdcf5" if done else "#9a9ad4", bg=BRAND,
                           text=f"  {'✓' if done else STEPS[i][0]}  ")
                txt.config(fg="#dcdcf5" if done else "#9a9ad4", font=F_BODY)
                row.config(bg=BRAND)

    def _scroller(self):
        """A scrolling working area inside the stage.

        The tallest step does not fit once a display is scaled, and a field you
        can neither see nor scroll to is worse than an ugly layout. The scrollbar
        only appears when there is something below the fold.
        """
        outer = tk.Frame(self.stage, bg=CARD)
        outer.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(outer, bg=CARD, highlightthickness=0)
        self._bar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)

        self.body = tk.Frame(self.canvas, bg=CARD)
        self._window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>",
                       lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        # Match the inner frame to the canvas width, or every card collapses to
        # the width of its longest single word.
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self.canvas.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(
            int(-e.delta / 120), "units"))

    def _on_scroll(self, first: str, last: str):
        """Show the scrollbar only while it has a job to do."""
        self._bar.set(first, last)
        needed = not (float(first) <= 0.0 and float(last) >= 1.0)
        if needed and not self._bar.winfo_ismapped():
            self._bar.pack(side="right", fill="y")
        elif not needed and self._bar.winfo_ismapped():
            self._bar.pack_forget()

    def _card(self, title: str, blurb: str = "") -> tk.Frame:
        for w in self.body.winfo_children():
            w.destroy()
        self.canvas.yview_moveto(0)     # a new step starts at its top, not mid-scroll
        wrap = tk.Frame(self.body, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=30, pady=26)
        tk.Label(wrap, text=title, bg=CARD, fg=INK, font=F_H,
                 anchor="w").pack(fill="x")
        if blurb:
            tk.Label(wrap, text=blurb, bg=CARD, fg=SOFT, font=F_BODY,
                     anchor="w", justify="left", wraplength=TEXTW).pack(
                fill="x", pady=(6, 4))
        tk.Frame(wrap, bg=LINE, height=1).pack(fill="x", pady=(14, 0))
        card = tk.Frame(wrap, bg=CARD)
        card.pack(fill="both", expand=True)
        return card

    def _field(self, parent, label: str, var, hint: str = "", show: str = "",
               width: int = 44):
        tk.Label(parent, text=label, bg=CARD, fg=INK, font=F_LABEL,
                 anchor="w").pack(fill="x", padx=2, pady=(18, 6))
        entry = self._entry(parent, var, show=show)
        if hint:
            tk.Label(parent, text=hint, bg=CARD, fg=SOFT, font=F_HINT,
                     anchor="w", justify="left", wraplength=TEXTW).pack(
                fill="x", padx=2, pady=(6, 0))
        return entry

    def _entry(self, parent, var, show: str = ""):
        """A text box with a soft border that lights up when focused.

        tk.Entry's own border is a hard hairline drawn by the toolkit: harsh on
        Windows, and a different shape again under Aqua, so the two platforms
        never match. Putting a borderless Entry inside a Frame means the border
        is ours — same colour, same thickness, same padding everywhere — and it
        can respond to focus, which a bare Entry cannot.
        """
        box = tk.Frame(parent, bg="white", highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=LINE)
        box.pack(fill="x", padx=2)
        entry = tk.Entry(box, textvariable=var, font=F_BODY, relief="flat",
                         borderwidth=0, bg="white", fg=INK, show=show,
                         highlightthickness=0, insertbackground=INK)
        entry.pack(fill="x", padx=12, pady=10)
        entry.bind("<FocusIn>",
                   lambda e: box.config(highlightbackground=BRAND, highlightcolor=BRAND))
        entry.bind("<FocusOut>",
                   lambda e: box.config(highlightbackground=LINE, highlightcolor=LINE))
        return entry

    def _error(self, parent, text: str):
        tk.Label(parent, text="⚠  " + text, bg=CARD, fg="#dc2626", font=F_BODY,
                 anchor="w", justify="left", wraplength=TEXTW).pack(
            fill="x", padx=2, pady=(14, 4))

    # ------------------------------------------------------------------- steps
    def _steps(self) -> list:
        steps = [self._step_data, self._step_access]
        if self.needs_account:
            steps.append(self._step_account)
        return steps

    def _render(self):
        steps = self._steps()
        self.step = max(0, min(self.step, len(steps) - 1))
        self.dots.config(text=f"Step {self.step + 1} of {len(steps)}")
        self._mark_steps()
        if self.step == 0:
            self.back_btn.pack_forget()
        elif not self.back_btn.is_shown():
            self.back_btn.pack(side="right", padx=(0, 12), pady=18)
        self.next_btn.set_text("Finish" if self.step == len(steps) - 1 else "Next")
        steps[self.step]()

    def _step_data(self):
        self.sub.config(text="Where your information is kept")
        card = self._card(
            "Choose where to keep your data",
            "Your records, photos and documents all live in this one folder. "
            "Back it up and you have backed up everything.")
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=18, pady=(18, 0))
        tk.Label(row, text="Data folder", bg=CARD, fg=INK,
                 font=F_LABEL, anchor="w").pack(fill="x")
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=2, pady=(6, 0))
        box = tk.Frame(inner, bg="white", highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=LINE)
        box.pack(side="left", fill="x", expand=True)
        # Chosen with Browse (or a click), not typed — same reasoning as the
        # first-run picker.
        folder = tk.Entry(box, textvariable=self.vars["data_dir"], font=F_BODY,
                          relief="flat", borderwidth=0, bg="white", fg=INK,
                          highlightthickness=0, insertbackground=INK,
                          state="readonly", readonlybackground="white",
                          cursor="hand2")
        folder.pack(fill="x", padx=12, pady=10)
        folder.bind("<Button-1>", lambda _e: self._browse())
        Btn(inner, "Browse…", self._browse, "quiet").pack(side="left", padx=(10, 0))

        chosen = self.vars["data_dir"].get() or "."
        can_write, why = writability(chosen)
        existing = Path(chosen) / "finmate.db"
        if not can_write:
            tk.Label(card, text="⚠  " + why, bg=CARD, fg="#dc2626",
                     font=F_BODY, anchor="w", justify="left",
                     wraplength=TEXTW).pack(fill="x", padx=18, pady=(12, 0))
        elif existing.exists():
            mb = existing.stat().st_size / 1048576
            tk.Label(card, text=f"✓  Existing {brand()} data found here ({mb:.1f} MB). "
                                f"It will be used as it is — nothing is overwritten.",
                     bg=CARD, fg=OK_, font=F_BODY, anchor="w",
                     justify="left", wraplength=TEXTW).pack(
                fill="x", padx=18, pady=(12, 0))
        else:
            tk.Label(card, text=f"A new, empty {brand()} will be set up here.",
                     bg=CARD, fg=SOFT, font=F_BODY, anchor="w").pack(
                fill="x", padx=18, pady=(12, 0))
        if getattr(self, "_err_data", ""):
            self._error(card, self._err_data)

    def _step_access(self):
        self.sub.config(text=f"How you reach {brand()}")
        card = self._card(
            f"How should {brand()} be reached?",
            "It always works on this computer. These settings decide who else can open it.")

        self._field(card, "Port", self.vars["port"],
                    "Leave this at 8080 unless something else on this computer uses it.",
                    width=10)

        tk.Checkbutton(card, text=f"  Let phones and tablets on my Wi-Fi open {brand()}",
                       variable=self.vars["lan"], bg=CARD, fg=INK, activebackground=CARD,
                       font=("Segoe UI", 10), anchor="w", selectcolor="white").pack(
            fill="x", padx=16, pady=(16, 0))

        tk.Label(card, text="From outside your home network",
                 bg=CARD, fg=INK, font=("Segoe UI", 10, "bold"), anchor="w").pack(
            fill="x", padx=18, pady=(16, 4))

        # A web address that came with the copy is a fact to state, not a choice to
        # offer. There is nothing here the customer could usefully change, and a
        # radio button would only let them switch off what they were given.
        hosted = self.cfg.get("_hosted_url")
        if hosted:
            tk.Label(card, text=f"✓  Your {brand()} is already set up at\n     {hosted}",
                     bg=CARD, fg=OK_, font=("Segoe UI", 10), anchor="w",
                     justify="left").pack(fill="x", padx=18, pady=(2, 4))
            tk.Label(card, text="It works from anywhere, on any device you sign in on. "
                                "Nothing to configure.",
                     bg=CARD, fg=SOFT, font=F_HINT, anchor="w",
                     justify="left", wraplength=TEXTW).pack(fill="x", padx=18)
            if getattr(self, "_err_access", ""):
                self._error(card, self._err_access)
            return

        carried = bool(self.cfg.get("_carried_tunnel"))
        # Somebody who was handed a licensed copy has no Cloudflare account and no
        # idea what a tunnel token is. Offering it as an equal choice sends them
        # looking for a value that does not exist, and whatever they paste is
        # rejected as invalid — which reads as "the app is broken".
        bought = bool(self.licensed.get("email")) and not carried
        options = [
            ("none", "No — this computer and my Wi-Fi only",
             "The right choice for almost everyone. Your phone still works over Wi-Fi."),
            ("quick", "Yes — a temporary free link",
             f"{brand()} creates a web address for you. Nothing to sign up for. "
             "The address changes each time you restart."),
            ("tunnel",
             ("Yes — keep the address this copy came with" if carried
              else "Yes — my own Cloudflare account (advanced)"),
             (self.cfg.get("public_url") or "Everything needed travelled with the bundle.")
             if carried else
             ("Only if you already own a domain on Cloudflare and have made a tunnel "
              "for it. Skip this if that means nothing to you.")),
        ]
        # Local-only first for a bought copy; for your own move, the tunnel is
        # usually the point, so leave the order that already made sense there.
        if not bought:
            options = [options[0], options[2], options[1]]

        for value, label, hint in options:
            tk.Radiobutton(card, text="  " + label, value=value,
                           variable=self.vars["internet"], bg=CARD, fg=INK,
                           activebackground=CARD, font=("Segoe UI", 10), anchor="w",
                           selectcolor="white", command=self._render).pack(
                fill="x", padx=16, pady=(6, 0))
            tk.Label(card, text=hint, bg=CARD, fg=SOFT, font=F_HINT,
                     anchor="w", justify="left", wraplength=TEXTW - 62).pack(
                fill="x", padx=(46, 8), pady=(0, 4))

        if self.vars["internet"].get() == "tunnel" and not carried:
            self._field(card, "Tunnel token", self.vars["tunnel_token"],
                        "From: cloudflared tunnel token YOUR-TUNNEL-NAME. "
                        "A long string starting 'ey'.")
            self._field(card, "Your web address", self.vars["public_url"],
                        "The address already pointed at THAT tunnel in Cloudflare.")
            # Typing an address here does not create it. It only labels this copy,
            # so links and notifications are built from the right origin. Two people
            # have now pasted the token of a DIFFERENT tunnel alongside an address
            # that was never created, joined the wrong tunnel, and taken down the
            # site that tunnel was already serving.
            tk.Label(card, text=(
                "Both must belong to the SAME tunnel. Typing an address here does not\n"
                "create it — set it up first with:\n"
                "    cloudflared tunnel create my-tunnel\n"
                "    cloudflared tunnel route dns my-tunnel my.example.com\n"
                "Using another computer's tunnel token will take that computer offline."),
                bg=CARD, fg=WARN, font=F_HINT, anchor="w",
                justify="left").pack(fill="x", padx=18, pady=(10, 0))
        if getattr(self, "_err_access", ""):
            self._error(card, self._err_access)

    def _step_account(self):
        self.sub.config(text="Your sign-in")
        if self.licensed.get("email"):
            card = self._card(
                "Set your password",
                f"This copy is licensed to {self.licensed.get('name', '')} "
                f"({self.licensed['email']}). Choose the password you will sign in with.")
        else:
            card = self._card("Create your account",
                              "This is the account you will sign in with. "
                              "It stays on this computer.")
            self._field(card, "Your name", self.vars["name"])
            self._field(card, "Email address", self.vars["email"],
                        "You will use this as your username.")

        self._field(card, "Password", self.vars["pw1"],
                    "At least 12 characters.", show="•")
        self._field(card, "Confirm password", self.vars["pw2"], show="•")
        if getattr(self, "_err_account", ""):
            self._error(card, self._err_account)

    # ------------------------------------------------------------- navigation
    def _browse(self):
        chosen = filedialog.askdirectory(title=f"Where should {brand()} keep your data?",
                                         initialdir=self.vars["data_dir"].get() or None)
        if chosen:
            self.vars["data_dir"].set(chosen)
            self._render()

    def _validate(self) -> str:
        if self.step == 0:
            chosen = self.vars["data_dir"].get().strip()
            if not chosen:
                return "Choose a folder for your data."
            ok_, why = writability(chosen)
            return "" if ok_ else why
        if self.step == 1:
            port = self.vars["port"].get().strip()
            if not port.isdigit() or not (1 <= int(port) <= 65535):
                return "The port must be a number between 1 and 65535."
            if self.cfg.get("_hosted_url"):
                return ""       # nothing on this step was theirs to get wrong
            if self.vars["internet"].get() == "tunnel" and not self.cfg.get("_carried_tunnel"):
                if not self.vars["tunnel_token"].get().strip():
                    return "Paste your tunnel token, or choose one of the other options."
                if not self.vars["public_url"].get().strip():
                    return "Enter the web address this tunnel serves."
            return ""
        if not self.licensed.get("email"):
            if len(self.vars["name"].get().strip()) < 2:
                return "Enter your name."
            email = self.vars["email"].get().strip()
            if "@" not in email or "." not in email.split("@")[-1]:
                return "Enter a valid email address."
        pw = self.vars["pw1"].get()
        if len(pw) < 12:
            return "Use a password of at least 12 characters."
        if len(set(pw)) < 5:
            return "That password is too repetitive — mix in more different characters."
        if pw != self.vars["pw2"].get():
            return "The two passwords do not match."
        return ""

    def _next(self):
        problem = self._validate()
        key = ("_err_data", "_err_access", "_err_account")[min(self.step, 2)]
        setattr(self, key, problem)
        if problem:
            self._render()
            return
        setattr(self, key, "")
        if self.step < len(self._steps()) - 1:
            self.step += 1
            self._render()
        else:
            self._finish()

    def _back(self):
        self.step = max(0, self.step - 1)
        self._render()

    def _finish(self):
        v = self.vars
        out = dict(self.cfg)
        out.update({
            "data_dir": str(Path(v["data_dir"].get()).expanduser().resolve()),
            "port": v["port"].get().strip(),
            "lan": bool(v["lan"].get()),
            "internet": v["internet"].get(),
            "db_engine": self.cfg.get("db_engine", "sqlite"),
        })
        if out["internet"] == "tunnel" and not self.cfg.get("_carried_tunnel"):
            url = v["public_url"].get().strip()
            if url and not url.startswith(("http://", "https://")):
                url = "https://" + url
            out["tunnel_token"] = v["tunnel_token"].get().strip()
            out["public_url"] = url.rstrip("/")
        elif out["internet"] != "tunnel":
            out.pop("tunnel_token", None)
            out["public_url"] = ""
        if self.needs_account:
            out["_account"] = {
                "name": (self.licensed.get("name") or v["name"].get()).strip(),
                "email": (self.licensed.get("email") or v["email"].get()).strip().lower(),
                "password": v["pw1"].get(),
                "role": "user" if self.licensed.get("email") else "admin",
            }
        out.pop("_carried_tunnel", None)
        self.result = out
        self.root.destroy()

    def _confirm_cancel(self):
        from tkinter import messagebox
        if messagebox.askyesno(
                "Quit setup?",
                f"{brand()} is not set up yet.\n\n"
                "Quit and lose the answers you have given so far?",
                parent=self.root, default="no", icon="question"):
            self._cancel()

    def _cancel(self):
        self.result = None
        self.root.destroy()

    def run(self) -> dict | None:
        self.root.mainloop()
        return self.result


def run(cfg: dict, licensed: dict | None = None, needs_account: bool = True,
        default_dir: str = "") -> dict | None:
    """Show the setup window. None means "fall back to the terminal"."""
    if not HAVE_TK:
        return None
    try:
        return Wizard(cfg, licensed, needs_account, default_dir).run()
    except Exception:
        # A broken display, a remote session without X, a Tk that will not start —
        # all of them mean the prompts, not a failed installation.
        return None


# --------------------------------------------------------------------- progress
class Progress:
    """A window that shows what setup is doing while it does it.

    Installing takes minutes on a first run. Without this the window would sit
    frozen and look crashed, which is when people force-quit halfway through.
    """

    def __init__(self, title: str = ""):
        self.q: queue.Queue = queue.Queue()
        self.done = threading.Event()
        self.failed: str | None = None
        self._ok = HAVE_TK
        if not self._ok:
            return
        try:
            _dpi_aware()
            self.root = tk.Tk()
            self.root.title(title)
            self.root.configure(bg=BG)
            _scale_for_dpi(self.root)
            self.root.geometry("480x180")
            self.root.resizable(False, False)
            tk.Label(self.root, text=f"Setting up {brand()}", bg=BG, fg=INK,
                     font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=24, pady=(24, 2))
            self.msg = tk.Label(self.root, text="Starting…", bg=BG, fg=SOFT,
                                font=F_BODY, anchor="w", wraplength=430,
                                justify="left")
            self.msg.pack(fill="x", padx=24)
            self.bar = ttk.Progressbar(self.root, mode="indeterminate", length=430)
            self.bar.pack(padx=24, pady=18)
            self.bar.start(12)
        except Exception:
            self._ok = False

    def step(self, text: str):
        if self._ok:
            self.q.put(text)

    def pump(self):
        """Drain queued messages and keep the window responsive."""
        if not self._ok:
            return
        try:
            while True:
                self.msg.config(text=self.q.get_nowait())
        except queue.Empty:
            pass
        if self.done.is_set():
            self.bar.stop()
            self.root.destroy()
            return
        self.root.after(120, self.pump)

    def run_until(self, work):
        """Run `work()` on a thread while this window stays alive."""
        if not self._ok:
            return work()
        result = {}

        def runner():
            try:
                result["value"] = work()
            except Exception as exc:
                result["error"] = exc
            finally:
                self.done.set()

        threading.Thread(target=runner, daemon=True).start()
        self.root.after(120, self.pump)
        self.root.mainloop()
        if "error" in result:
            raise result["error"]
        return result.get("value")


# ------------------------------------------------------------- account-only dialog
def free_space(path: str) -> str:
    """Room left on the drive holding `path`, or "" if it cannot be read."""
    import shutil as _sh
    probe = Path(path).expanduser()
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        gb = _sh.disk_usage(str(probe)).free / (1024 ** 3)
    except Exception:
        return ""
    return f"{gb:,.0f} GB free" if gb >= 1 else f"{gb * 1024:,.0f} MB free"


def _blocked_location(path: str) -> str:
    """Reasons a folder must be REFUSED outright — it corrupts records even while
    it is connected, so no watchdog can make it safe. "" if it is fine.

    A cloud folder (iCloud, OneDrive, Dropbox…) silently evicts files to reclaim
    space, so the database file can be pulled out from under the running app with
    the drive still "connected". There is no guarding that — keep it off cloud
    storage. A plain external disk is a different matter; see _caution_location.
    """
    p = path.replace("\\", "/").lower()
    for token in ("/library/mobile documents", "/library/cloudstorage", "/icloud",
                  "/onedrive", "/dropbox", "/google drive", "/googledrive", "/pcloud"):
        if token in p:
            return ("A cloud folder (iCloud, OneDrive, Dropbox…) removes files to "
                    "save space, which corrupts the records. Keep them on this "
                    "computer's own disk or a plain external drive instead.")
    return ""


def _caution_location(path: str) -> str:
    """A folder that WORKS but can be pulled out — allowed, with a warning shown.

    External and network drives are fine while connected; the historical danger was
    a yank mid-write killing the app with a SIGBUS and corrupting the file. The app
    now guards that on both sides: the database opens with memory-mapping off (a
    vanished drive raises a catchable error, not a crash), and a watchdog closes the
    app cleanly the instant the folder disappears. So these are now permitted —
    the owner just has to know the drive must stay plugged in while the app is open.
    """
    p = path.replace("\\", "/").lower()
    if sys.platform == "darwin" and p.startswith("/volumes/"):
        return ("This is an external drive — fine to use. It must stay plugged in "
                "while the app is open; if you unplug it, the app closes to protect "
                "your records and reopens when you plug it back in.")
    if path.replace("/", "\\").startswith("\\\\"):
        return ("This is a network location — fine to use. It must stay reachable "
                "while the app is open; if the connection drops, the app closes to "
                "protect your records.")
    return ""


def ask_location(default: str) -> str | None:
    """Where should this copy keep its records? None means "use the default".

    Asked because the app carries the whole of somebody's life admin — years of
    photos and scanned documents — and the folder it was unzipped into is often a
    Downloads folder on a full C: drive. The default is a stable spot on the
    internal disk; another local folder is fine, and so is an external/USB drive
    (the app closes cleanly if it is ever unplugged). Only cloud-synced folders are
    refused — they evict files and corrupt the database even while connected.
    """
    if not HAVE_TK:
        return None
    acc = accent()
    try:
        _dpi_aware()
        root = tk.Tk()
        root.title(_title())
        root.configure(bg=BG)
        _scale_for_dpi(root)
        root.resizable(False, False)

        head = tk.Frame(root, bg=acc)
        head.pack(fill="x")
        tk.Label(head, text=brand(), bg=acc, fg="white",
                 font=("Segoe UI", 19, "bold")).pack(anchor="w", padx=24, pady=(14, 0))
        tk.Label(head, text="Where should your records be kept?", bg=acc, fg="#e8ecf8",
                 font=("Segoe UI", 10)).pack(anchor="w", padx=24, pady=(0, 14))

        wrap = tk.Frame(root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=24, pady=18)
        tk.Label(wrap, text="The suggested folder on this computer is best. You can "
                            "pick another local folder, or an external/USB drive — if "
                            "the drive is ever unplugged the app closes cleanly and "
                            "your records are safe. Only cloud folders "
                            "(iCloud/OneDrive/Dropbox) are not allowed: they evict "
                            "files and corrupt your records.",
                 bg=BG, fg=SOFT, font=F_HINT, anchor="w", justify="left",
                 wraplength=520).pack(fill="x", pady=(0, 12))

        card = tk.Frame(wrap, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)

        chosen = tk.StringVar(value=default)
        out: dict = {}

        tk.Label(card, text="Folder", bg=CARD, fg=INK, font=F_LABEL,
                 anchor="w").pack(fill="x", padx=18, pady=(16, 6))
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=18)
        box = tk.Frame(row, bg="white", highlightthickness=1,
                       highlightbackground=LINE, highlightcolor=LINE)
        box.pack(side="left", fill="x", expand=True)
        # Read-only on purpose: the folder is CHOSEN with Browse (or by clicking
        # the field), never hand-typed. A typed path was the commonest way to
        # point the app at a place that did not exist, was misspelt, or could not
        # be written — and then the wizard had to reject it after the fact.
        entry = tk.Entry(box, textvariable=chosen, font=F_BODY, relief="flat",
                         borderwidth=0, bg="white", fg=INK, highlightthickness=0,
                         insertbackground=INK, state="readonly",
                         readonlybackground="white", cursor="hand2")
        entry.pack(fill="x", padx=12, pady=10)

        note = tk.Label(card, text="", bg=CARD, fg=SOFT, font=F_HINT,
                        anchor="w", justify="left", wraplength=500)
        note.pack(fill="x", padx=18, pady=(6, 0))

        def review(*_a):
            path = chosen.get().strip()
            if not path:
                note.config(text="Choose a folder.", fg=WARN)
                return
            blocked = _blocked_location(path)
            if blocked:
                note.config(text=blocked, fg=WARN)
                return
            ok, why = writability(path)
            if not ok:
                note.config(text=why, fg=WARN)
                return
            # Writable and not a cloud folder. An external/network drive is allowed
            # now — show its caution (the drive must stay connected) but let it be
            # chosen; the app guards the disconnect. Otherwise report the free space.
            caution = _caution_location(path)
            if caution:
                note.config(text=caution, fg=WARN)
            else:
                space = free_space(path)
                note.config(text=f"{space} on this drive." if space else "Ready.", fg=OK_)

        chosen.trace_add("write", review)

        def browse():
            picked = filedialog.askdirectory(
                title=f"Where should {brand()} keep your records?",
                mustexist=True, parent=root)
            if picked:
                chosen.set(str(Path(picked) / "data"))

        Btn(row, "Browse", browse, "ghost").frame.pack(side="left", padx=(10, 0))
        # Clicking anywhere in the field opens the picker too, so the whole row
        # reads as "choose a folder", not "type here".
        entry.bind("<Button-1>", lambda _e: browse())

        def finish():
            path = chosen.get().strip()
            blocked = _blocked_location(path)   # cloud only — corrupts even connected
            if blocked:
                note.config(text=blocked, fg=WARN)
                return
            ok, why = writability(path)
            if not ok:
                note.config(text=why, fg=WARN)
                return
            # An external/network drive is permitted; its caution has already been
            # shown in the note. The app closes cleanly if it is unplugged, so
            # choosing it is a real choice, not a trap.
            out["path"] = path
            root.destroy()

        foot = tk.Frame(root, bg=BG)
        foot.pack(fill="x", pady=(0, 14))
        Btn(foot, "Use this folder", finish, "primary").frame.pack(side="right", padx=24)

        review()
        root.bind("<Return>", lambda e: finish())
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        root.update_idletasks()
        root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_width()) // 2}"
                      f"+{max(0, (root.winfo_screenheight() - root.winfo_height()) // 3)}")
        root.mainloop()
        return out.get("path")
    except Exception:
        return None


def ask_account(licensed: dict | None = None) -> dict | None:
    """Just the sign-in, for the packaged app's first run.

    The packaged build has already decided where its data lives and which port to
    use, so the three-step wizard would be two steps of nothing. None means no
    window was possible and the caller should ask at the console instead.
    """
    if not HAVE_TK:
        return None
    licensed = licensed or {}
    try:
        _dpi_aware()
        acc = accent()
        root = tk.Tk()
        root.title(_title())
        root.configure(bg=BG)
        _scale_for_dpi(root)
        root.resizable(False, False)

        head = tk.Frame(root, bg=acc)
        head.pack(fill="x")
        tk.Label(head, text=brand(), bg=acc, fg="white",
                 font=("Segoe UI", 19, "bold")).pack(anchor="w", padx=24, pady=(14, 0))
        tk.Label(head, text="Welcome — let's set up your sign-in", bg=acc, fg="#e8ecf8",
                 font=("Segoe UI", 10)).pack(anchor="w", padx=24, pady=(0, 14))

        wrap = tk.Frame(root, bg=BG)
        wrap.pack(fill="both", expand=True, padx=24, pady=18)
        if licensed.get("email"):
            tk.Label(wrap, text=f"This copy is licensed to {licensed.get('name', '')}",
                     bg=BG, fg=INK, font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
            tk.Label(wrap, text=licensed["email"], bg=BG, fg=SOFT,
                     font=("Segoe UI", 10), anchor="w").pack(fill="x", pady=(2, 12))
        card = tk.Frame(wrap, bg=CARD, highlightbackground=LINE, highlightthickness=1)
        card.pack(fill="both", expand=True)

        v = {k: tk.StringVar(value=licensed.get(k, "")) for k in ("name", "email")}
        v["pw1"] = tk.StringVar()
        v["pw2"] = tk.StringVar()
        out: dict = {}

        entries: dict = {}

        def field(key, label, var, hint="", secret=False):
            tk.Label(card, text=label, bg=CARD, fg=INK, font=F_LABEL,
                     anchor="w").pack(fill="x", padx=18, pady=(16, 6))
            box = tk.Frame(card, bg="white", highlightthickness=1,
                           highlightbackground=LINE, highlightcolor=LINE)
            box.pack(fill="x", padx=18)
            e = tk.Entry(box, textvariable=var, font=F_BODY, relief="flat",
                         borderwidth=0, bg="white", fg=INK, show="•" if secret else "",
                         highlightthickness=0, insertbackground=INK)
            e.pack(side="left", fill="x", expand=True, padx=(12, 0), pady=10)
            entries[key] = e
            if secret:
                # Typing a 12-character password blind, twice, with no way to check
                # it is how people end up locked out of a copy nobody can reset.
                def toggle(_ev=None, _e=e):
                    shown = _e.cget("show") == ""
                    _e.config(show="•" if shown else "")
                    eye.config(text="show" if shown else "hide")
                eye = tk.Label(box, text="show", bg="white", fg=acc, font=F_HINT,
                               cursor="hand2", padx=12)
                eye.pack(side="right")
                eye.bind("<Button-1>", toggle)
            e.bind("<FocusIn>",
                   lambda ev: box.config(highlightbackground=acc, highlightcolor=acc))
            e.bind("<FocusOut>",
                   lambda ev: box.config(highlightbackground=LINE, highlightcolor=LINE))
            if hint:
                tk.Label(card, text=hint, bg=CARD, fg=SOFT, font=F_HINT,
                         anchor="w").pack(fill="x", padx=18, pady=(3, 0))

        if not licensed.get("email"):
            field("name", "Your name", v["name"])
            field("email", "Email address", v["email"],
                  "You will use this as your username.")
        field("pw1", "Password", v["pw1"], secret=True)

        # A live checklist rather than one error at a time. The old screen accepted
        # the form, then rejected it on submit for a rule it had never shown --
        # so people met "too repetitive" only after typing it twice.
        rules = tk.Frame(card, bg=CARD)
        rules.pack(fill="x", padx=18, pady=(8, 0))
        checks = [
            ("At least 12 characters", lambda p, c: len(p) >= 12),
            ("A mix of characters, not one repeated", lambda p, c: len(set(p)) >= 5),
            ("Both entries match", lambda p, c: bool(p) and p == c),
        ]
        marks = []
        for text, _ in checks:
            row = tk.Label(rules, text=f"○  {text}", bg=CARD, fg=SOFT,
                           font=F_HINT, anchor="w")
            row.pack(fill="x", pady=1)
            marks.append(row)

        field("pw2", "Confirm password", v["pw2"], secret=True)
        err = tk.Label(card, text="", bg=CARD, fg="#dc2626", font=F_BODY,
                       anchor="w", wraplength=420, justify="left")
        err.pack(fill="x", padx=18, pady=(10, 0))

        def review(*_a):
            pw, cf = v["pw1"].get(), v["pw2"].get()
            for row, (text, test) in zip(marks, checks):
                good = test(pw, cf)
                row.config(text=f"{'●' if good else '○'}  {text}",
                           fg=OK_ if good else SOFT)
        v["pw1"].trace_add("write", review)
        v["pw2"].trace_add("write", review)

        def finish():
            if not licensed.get("email"):
                if len(v["name"].get().strip()) < 2:
                    err.config(text="Enter your name."); return
                mail = v["email"].get().strip()
                if "@" not in mail or "." not in mail.split("@")[-1]:
                    err.config(text="Enter a valid email address."); return
            pw = v["pw1"].get()
            if len(pw) < 12:
                err.config(text="Use a password of at least 12 characters."); return
            if len(set(pw)) < 5:
                err.config(text="That password is too repetitive."); return
            if pw != v["pw2"].get():
                err.config(text="The two passwords do not match."); return
            out.update({
                "name": (licensed.get("name") or v["name"].get()).strip(),
                "email": (licensed.get("email") or v["email"].get()).strip().lower(),
                "password": pw,
                "role": "user" if licensed.get("email") else "admin",
            })
            root.destroy()

        foot = tk.Frame(root, bg=BG)
        foot.pack(fill="x", pady=(0, 14))
        Btn(foot, "Create my account", finish, "primary").pack(side="right", padx=24)

        root.bind("<Return>", lambda e: finish())
        root.protocol("WM_DELETE_WINDOW", root.destroy)
        root.update_idletasks()
        root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_width()) // 2}"
                      f"+{max(0, (root.winfo_screenheight() - root.winfo_height()) // 3)}")
        root.mainloop()
        return out or None
    except Exception:
        return None


# --------------------------------------------------- the one first-run window
#: What ask_first_run() returns when the window was closed and not finished.
CLOSED = "closed"

# The same two rules the server enforces (security.check_password_strength).
# Shown in the window while the password is typed, so nobody first meets them
# as a refusal.
MIN_PASSWORD = 12
MIN_DISTINCT = 5


def password_problem(pw: str) -> str:
    """Why this password is refused, in words for the person typing; "" if fine."""
    if len(pw) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters in your password."
    if len(set(pw)) < MIN_DISTINCT:
        return "That password repeats too much. Mix in other letters."
    return ""


def records_folder_for(picked: str, in_use=None) -> str:
    """The records folder meant by a folder picked in the dialog.

    A folder that already holds the records is used as it is. Anywhere else gets
    a `data` folder of its own inside, so the records never land loose among
    somebody's other files.
    """
    try:
        if in_use and in_use(picked):
            return str(Path(picked))
    except Exception:
        pass
    return str(Path(picked) / "data")


def review_folder(path: str, in_use=None) -> dict:
    """What the first-run window says about a records folder.

    kind   "bad"      it is refused, and `note` says why
           "used"     it already holds this copy's records, sign-in included
                      (the window says so in the password's place)
           "caution"  it works, and `note` is the warning that goes with it
           "ok"       nothing to add
    pill   the short label beside the heading
    """
    blocked = _blocked_location(path)
    if blocked:
        return {"kind": "bad", "pill": "Cannot be used", "note": blocked}
    ok, why = writability(path)
    if not ok:
        return {"kind": "bad", "pill": "Cannot be used", "note": why}
    try:
        used = bool(in_use and in_use(path))
    except Exception:
        used = False
    if used:
        return {"kind": "used", "pill": "Your records are here", "note": ""}
    caution = _caution_location(path)
    return {"kind": "caution" if caution else "ok",
            "pill": free_space(path) or "Ready", "note": caution}


def wrap_words(text: str, measure, width: int) -> list[str]:
    """`text` as lines no wider than `width`, broken between words."""
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}" if line else word
        if line and measure(trial) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    return lines + [line] if line else lines


def wrap_anywhere(text: str, measure, width: int, seps: str) -> list[str]:
    """`text` as lines no wider than `width`, for text with no spaces to break at.

    A folder path or an email address. Broken after one of `seps` where the line
    has one, and in the middle of a word only when it has none.
    """
    lines, line = [], ""
    for ch in text:
        if line and measure(line + ch) > width:
            cut = max(line.rfind(s) for s in seps) if seps else -1
            if 0 <= cut < len(line) - 1:
                lines.append(line[:cut + 1])
                line = line[cut + 1:] + ch
            else:
                lines.append(line)
                line = ch
        else:
            line += ch
    return lines + [line] if line else lines


def fit(text: str, measure, width: int) -> str:
    """`text`, cut short with "…" if it is wider than `width`."""
    if measure(text) <= width:
        return text
    while text and measure(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _rgb(colour: str) -> tuple:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _curve(p0, c1, c2, p3, n: int = 10) -> list:
    """Points along a cubic curve, without its first point."""
    out = []
    for i in range(1, n + 1):
        t = i / n
        a = 1 - t
        out.append((a ** 3 * p0[0] + 3 * a * a * t * c1[0] + 3 * a * t * t * c2[0] + t ** 3 * p3[0],
                    a ** 3 * p0[1] + 3 * a * a * t * c1[1] + 3 * a * t * t * c2[1] + t ** 3 * p3[1]))
    return out


def _turn(cx, cy, r, a0, a1, n: int = 8) -> list:
    """Points round a circle from angle a0 to a1, in degrees, with y pointing down."""
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
            for i in range(n + 1)]


def _box(x, y, w, h, r) -> list:
    """The outline of a rounded box, as one closed line."""
    pts = (_turn(x + w - r, y + r, r, -90, 0) + _turn(x + w - r, y + h - r, r, 0, 90)
           + _turn(x + r, y + h - r, r, 90, 180) + _turn(x + r, y + r, r, 180, 270))
    return pts + [pts[0]]


# The window's pictures, as lines on a 24-unit square (the size the design drew
# them at). Lines only, so one routine paints every one of them.
_ICONS = {
    "check": [[(5, 12.5), (9.5, 17), (19, 7.5)]],
    "ring": [_turn(12, 12, 7.5, 0, 360, 28)],
    "alert": [_turn(12, 12, 8, 0, 360, 28), [(12, 7.8), (12, 12.6)], [(12, 16), (12, 16.05)]],
    "arrow": [[(5, 12), (19, 12)], [(13, 6), (19, 12), (13, 18)]],
    "person": [_turn(12, 8, 3.6, 0, 360, 24),
               [(4.8, 20)] + _curve((4.8, 20), (5.7, 16.4), (8.6, 14.4), (12, 14.4))
               + _curve((12, 14.4), (15.4, 14.4), (18.3, 16.4), (19.2, 20))],
    "lock": [_box(4.5, 10.5, 15, 10, 2.2),
             [(8, 10.5), (8, 7.5)] + _turn(12, 7.5, 4, 180, 360, 12) + [(16, 10.5)]],
    "folder": [[(3, 7)] + _turn(5, 7, 2, 180, 270) + [(9, 5), (11, 7)]
               + _turn(19, 9, 2, 270, 360) + _turn(19, 17, 2, 0, 90)
               + _turn(5, 17, 2, 90, 180) + [(3, 7)]],
    "shield": [[(12, 3), (19, 6), (19, 11)]
               + _curve((19, 11), (19, 15.6), (16, 19.3), (12, 21))
               + _curve((12, 21), (8, 19.3), (5, 15.6), (5, 11)) + [(5, 6), (12, 3)],
               [(8.8, 12.2), (11.1, 14.5), (15.3, 10)]],
}


class _FirstRun:
    """The window behind ask_first_run().

    Painted, not assembled from widgets. tk has no rounded corners and no smooth
    edges, so every shape is drawn with Pillow at four times its size and scaled
    down, and tk is left to place the words and the boxes that are typed into.
    All sizes are the design's, multiplied by the screen's scale (px).
    """

    SS = 4                      # how much larger the shapes are painted
    PAGE = "#F4F7FD"
    INK = "#0F172A"
    MUTED = "#475569"
    EDGE = "#DBE3F0"
    BLUE = "#2549E0"
    BLUE2 = "#4F46E5"
    VIOLET = "#7C3AED"
    AMBER = "#B45309"
    GREEN = "#15803D"
    GOOD = ("#DCFCE7", "#166534")       # (fill, ink) of a pill
    IDLE = ("#F1F5F9", "#475569")
    WARNED = ("#FEF3C7", "#92400E")
    RULES = (("12 characters or more", lambda p: len(p) >= MIN_PASSWORD),
             ("Not one letter repeated", lambda p: len(set(p)) >= MIN_DISTINCT))

    def __init__(self, default, licensed, in_use):
        from PIL import Image, ImageDraw
        self.Image, self.Draw = Image, ImageDraw
        self._lanczos = getattr(Image, "Resampling", Image).LANCZOS
        self.licensed = dict(licensed) if (licensed or {}).get("email") else {}
        self.in_use = in_use
        self.default = self.folder = str(default) if default else None
        self.fstate = review_folder(self.folder, in_use) if self.folder else None
        self.error = ""
        self.out = None
        self.failed = False
        self.cache: dict = {}
        self.chips: list = []
        self.show = True
        self.show_text = None
        _dpi_aware()
        self.root = root = tk.Tk()
        try:
            root.withdraw()             # shown once it is laid out, not while
            root.title(_title())
            root.configure(bg=self.PAGE)
            root.resizable(False, False)
            if sys.platform == "win32" and getattr(sys, "frozen", False):
                try:                    # the program's own icon, not tk's feather
                    root.iconbitmap(default=sys.executable)
                except Exception:
                    pass
            self.s = (1.0 if sys.platform == "darwin"
                      else max(1.0, root.winfo_fpixels("1i") / 96.0))
            self.canvas = tk.Canvas(root, bg=self.PAGE, highlightthickness=0, bd=0)
            self.canvas.pack()
            self.pw = tk.StringVar(root)
            self.who = {k: tk.StringVar(root) for k in ("name", "email")}
            self.entry = self._typed_into(self.pw, "#FAF8FF")
            self.fields = {k: self._typed_into(v, "#FFFFFF") for k, v in self.who.items()}
            self._fonts()
            self.draw()
            room = root.winfo_screenheight() - 90
            if self.height > room and self.s > 0.75:
                # A short screen. Smaller is better than a button below its edge.
                self.s = max(0.75, self.s * room / self.height)
                self.cache.clear()
                self._fonts()
                self.draw()
            self.pw.trace_add("write", self._typed)
            for var in self.who.values():
                var.trace_add("write", self._typed)
            root.bind("<Return>", self._finish)
            root.protocol("WM_DELETE_WINDOW", root.quit)
        except Exception:
            root.destroy()
            raise

    # ------------------------------------------------------------ the tools
    def px(self, v) -> int:
        return int(v * self.s + 0.5)

    def _typed_into(self, var, fill):
        return tk.Entry(self.canvas, textvariable=var, relief="flat", bd=0,
                        highlightthickness=0, bg=fill, fg=self.INK,
                        insertbackground=self.INK)

    def _fonts(self):
        root = self.root
        have = set(tkfont.families(root))
        base = ("Segoe UI" if "Segoe UI" in have
                else tkfont.nametofont("TkDefaultFont").actual("family"))
        semi = "Segoe UI Semibold" if "Segoe UI Semibold" in have else ""
        mono = (next((f for f in ("Consolas", "Cascadia Mono", "Menlo", "DejaVu Sans Mono")
                      if f in have), "")
                or tkfont.nametofont("TkFixedFont").actual("family"))

        def f(size, kind=""):
            size = -max(8, self.px(size))            # negative: pixels, not points
            if kind == "mono":
                return tkfont.Font(root=root, family=mono, size=size)
            if kind == "semi" and semi:
                return tkfont.Font(root=root, family=semi, size=size)
            return tkfont.Font(root=root, family=base, size=size,
                               weight="bold" if kind else "normal")

        # Kept on the object: a tk font is deleted when Python lets go of it.
        self.fonts = {"title": f(22, "bold"), "sub": f(13.5), "small": f(12.5),
                      "pill": f(12.5, "semi"), "strong": f(15, "bold"),
                      "input": f(15, "semi"), "btn": f(13.5, "semi"),
                      "path": f(12, "mono"), "go": f(15.5, "bold")}
        for entry in (self.entry, *self.fields.values()):
            entry.config(font=self.fonts["input"])

    def _photo(self, img):
        # Plain PPM: tk reads it with no decoder, and nothing here is see-through
        # (every shape is painted on the colour it will sit on).
        data = b"P6 %d %d 255\n" % img.size + img.tobytes()
        try:
            return tk.PhotoImage(master=self.root, data=data, format="ppm")
        except tk.TclError:
            import base64
            import io
            buf = io.BytesIO()
            img.save(buf, "PNG")
            return tk.PhotoImage(master=self.root, data=base64.b64encode(buf.getvalue()),
                                 format="png")

    def _make(self, key, w, h, backdrop, paint):
        """The picture called `key`, painted once: paint(d, sheet) draws on a w x h
        sheet of `backdrop`. Kept, because tk drops a picture nothing refers to."""
        got = self.cache.get(key)
        if got is None:
            k = self.SS
            sheet = self.Image.new("RGB", (w * k, h * k), backdrop)
            paint(self.Draw.Draw(sheet), sheet)
            got = self.cache[key] = self._photo(sheet.resize((w, h), self._lanczos))
        return got

    def _rrect(self, d, x0, y0, x1, y1, r, fill, edge=None, width=0.0):
        """A rounded box. Places and radius in screen pixels, `width` in the design's."""
        k = self.SS
        box = (x0 * k, y0 * k, x1 * k - 1, y1 * k - 1)
        if edge:
            d.rounded_rectangle(box, radius=r * k, fill=fill, outline=edge,
                                width=max(1, int(width * self.s * k + 0.5)))
        else:
            d.rounded_rectangle(box, radius=r * k, fill=fill)

    def _strokes(self, d, name, x, y, size, colour, sw):
        """One of _ICONS at `size` pixels from (x, y), `sw` thick on its own square."""
        k = self.SS
        u = size / 24.0
        w = max(1, int(sw * u * k + 0.5))
        for pts in _ICONS[name]:
            xy = [((x + a * u) * k, (y + b * u) * k) for a, b in pts]
            d.line(xy, fill=colour, width=w, joint="curve")
            for cx, cy in (xy[0], xy[-1]):          # round ends, as drawn
                d.ellipse((cx - w / 2, cy - w / 2, cx + w / 2, cy + w / 2), fill=colour)

    def _gradient(self, w, h):
        """The header's colour, running corner to corner as the design's does."""
        a, b = _rgb(self.BLUE), _rgb(self.BLUE2)
        n = w + h
        strip = b"".join(bytes(int(a[i] + (b[i] - a[i]) * t / (n - 1) + 0.5) for i in range(3))
                         for t in range(n))
        return self.Image.frombytes(
            "RGB", (w, h), b"".join(strip[3 * y:3 * (y + w)] for y in range(h)))

    def _card(self, d, w, h):
        self._rrect(d, 0, 0, w, h, self.px(14), "#FFFFFF", self.EDGE, 1)

    def _tile(self, d, x, y, colour, icon):
        P = self.px
        self._rrect(d, x, y, x + P(40), y + P(40), P(12), colour)
        self._strokes(d, icon, x + P(10), y + P(10), P(20), "#FFFFFF",
                      2.8 if icon == "check" else 2.2)

    def _pill_w(self, text, gap=5) -> int:
        P = self.px
        return P(9) + P(13) + P(gap) + self.fonts["pill"].measure(text) + P(11)

    def _pill(self, d, x, y, w, colours, icon):
        P = self.px
        self._rrect(d, x, y, x + w, y + P(28), P(28) / 2, colours[0])
        self._strokes(d, icon, x + P(9), y + (P(28) - P(13)) // 2, P(13), colours[1],
                      3.2 if icon == "check" else 2.6)

    def _pill_text(self, x, y, text, colours, gap=5):
        P = self.px
        return self.canvas.create_text(x + P(9) + P(13) + P(gap), y + P(28) // 2, anchor="w",
                                       text=text, font=self.fonts["pill"], fill=colours[1])

    def _head_room(self, w, hint, pill_w):
        """(the hint's lines, the height of a card's heading row)."""
        P = self.px
        room = w - self._tx() - P(16) - (pill_w + P(12) if pill_w else 0)
        lines = wrap_words(hint, self.fonts["small"].measure, room)
        return lines, max(P(40), P(21) + P(2) + P(17) * len(lines))

    def _tx(self) -> int:
        P = self.px
        return P(16) + P(40) + P(12)        # past the coloured tile

    def _head_text(self, x, y, head, title, lines):
        c, P, F = self.canvas, self.px, self.fonts
        top = y + P(14) + (head - (P(21) + P(2) + P(17) * len(lines))) // 2
        c.create_text(x + self._tx(), top + P(21) // 2, anchor="w", text=title,
                      font=F["strong"], fill=self.INK)
        for i, line in enumerate(lines):
            c.create_text(x + self._tx(), top + P(21) + P(2) + P(17) * i + P(17) // 2,
                          anchor="w", text=line, font=F["small"], fill=self.MUTED)

    def _button(self, tag, x, y, w, h, r, text, font, ink, fills, edge, backdrop,
                command, icon=""):
        """A drawn button. `fills` are its colours at rest, under the mouse, pressed."""
        c, P = self.canvas, self.px
        tw = font.measure(text)
        gap, isz = (P(10), P(18)) if icon else (0, 0)
        gx = (w - tw - gap - isz) // 2

        def shot(fill):
            def paint(d, _sheet):
                self._rrect(d, 0, 0, w, h, r, fill, edge, 1.5)
                if icon:
                    self._strokes(d, icon, gx + tw + gap, (h - isz) // 2, isz, ink, 2.6)
            return self._make(("button", tag, w, h, fill, gx, tw), w, h, backdrop, paint)

        shots = [shot(fill) for fill in fills]
        img = c.create_image(x, y, anchor="nw", image=shots[0], tags=(tag,))
        txt = c.create_text(x + gx + tw // 2, y + h // 2, text=text, font=font, fill=ink,
                            tags=(tag,))

        def look(i, cursor):
            c.itemconfigure(img, image=shots[i])
            c.config(cursor=cursor)

        def released(_e):
            look(1, "hand2")
            # Not from inside the button's own event. What it starts may redraw
            # the window, which removes this very button, or close it: doing
            # either here crashed tk outright ("alloc: invalid block").
            c.after_idle(command)

        c.tag_bind(tag, "<Enter>", lambda e: look(1, "hand2"))
        c.tag_bind(tag, "<Leave>", lambda e: look(0, ""))
        c.tag_bind(tag, "<ButtonPress-1>", lambda e: look(2, "hand2"))
        c.tag_bind(tag, "<ButtonRelease-1>", released)
        return txt

    # ----------------------------------------------------------- the layout
    @property
    def asks_password(self) -> bool:
        # A folder that already holds the records holds their sign-in too.
        return not (self.fstate and self.fstate["kind"] == "used")

    def draw(self):
        c, P = self.canvas, self.px
        c.delete("all")
        self.chips = []
        w, pad = P(560), P(24)
        inner = w - 2 * pad
        y = self._header(w) + P(16)
        y = self._who(pad, y, inner)
        y = self._password(pad, y, inner) if self.asks_password else self._kept(pad, y, inner)
        if self.folder is not None:
            y = self._where(pad, y + P(12), inner)
        if self.error:
            words, ink = self.error, "#B91C1C"
        elif self.asks_password:
            words, ink = "Your browser opens next, already signed in.", self.MUTED
        else:
            words, ink = ("Your browser opens next. Sign in with the password you "
                          "already use."), self.MUTED
        lines = wrap_words(words, self.fonts["small"].measure, inner)
        block = P(52) + P(8) + P(18) * len(lines)
        # The design's window is 620 tall with the button at the bottom. Taller
        # only when a card needed more room; shorter when there is no folder card.
        height = max(P(620) if self.folder is not None else 0,
                     y + P(16) + block + P(18))
        self._go(pad, height - P(18) - block, inner, lines, ink)
        c.config(width=w, height=height)
        self.height = height

    def _header(self, w) -> int:
        c, P, F = self.canvas, self.px, self.fonts
        h = P(80)
        first = (self.licensed.get("name") or "").split()
        tag = "Takes 1 minute"
        tw, th = F["pill"].measure(tag) + 2 * P(12), P(28)
        tx0, ty0 = w - P(24) - tw, (h - th) // 2

        def paint(d, sheet):
            sheet.paste(self._gradient(*sheet.size))
            veil = self.Image.new("L", sheet.size, 0)       # white, laid on thinly
            v = self.Draw.Draw(veil)
            self._rrect(v, P(24), P(16), P(24) + P(48), P(16) + P(48), P(13), 46)
            self._rrect(v, tx0, ty0, tx0 + tw, ty0 + th, th / 2, 36)
            sheet.paste((255, 255, 255), (0, 0), veil)
            self._strokes(d, "shield", P(24) + P(12), P(16) + P(12), P(24), "#FFFFFF", 2)

        c.create_image(0, 0, anchor="nw",
                       image=self._make(("header", w, h, tw), w, h, self.BLUE, paint))
        x = P(24) + P(48) + P(14)
        room = tx0 - P(14) - x
        c.create_text(x, P(29.5), anchor="w", font=F["title"], fill="#FFFFFF",
                      text=fit(f"Welcome, {first[0]}" if first else "Welcome",
                               F["title"].measure, room))
        c.create_text(x, P(54.5), anchor="w", font=F["sub"], fill="#E0E7FF",
                      text=fit(f"One small step and {brand()} opens.", F["sub"].measure, room))
        c.create_text(tx0 + tw // 2, ty0 + th // 2, text=tag, font=F["pill"], fill="#FFFFFF")
        return h

    def _who(self, x, y, w) -> int:
        """Who signs in: read from the licence, or typed where there is none."""
        c, P, F = self.canvas, self.px, self.fonts
        if self.licensed:
            tag = "Licence inside"
            tw = self._pill_w(tag)
            lines = wrap_anywhere(self.licensed["email"], F["strong"].measure,
                                  w - self._tx() - P(12) - tw - P(16), "@.")
            text_h = P(17) + P(1) + P(21) * len(lines)
            h = 2 * P(14) + max(P(40), text_h)
            px0, py0 = w - P(16) - tw, (h - P(28)) // 2

            def paint(d, _sheet):
                self._card(d, w, h)
                self._tile(d, P(16), P(14), self.BLUE, "person")
                self._pill(d, px0, py0, tw, self.GOOD, "check")

            c.create_image(x, y, anchor="nw",
                           image=self._make(("who", w, h, tw), w, h, self.PAGE, paint))
            top = y + (h - text_h) // 2
            c.create_text(x + self._tx(), top + P(17) // 2, anchor="w", text="You sign in as",
                          font=F["small"], fill=self.MUTED)
            for i, line in enumerate(lines):
                c.create_text(x + self._tx(), top + P(17) + P(1) + P(21) * i + P(21) // 2,
                              anchor="w", text=line, font=F["strong"], fill=self.INK)
            self._pill_text(x + px0, y + py0, tag, self.GOOD)
            return y + h + P(12)
        if not self.asks_password:
            return y            # the folder's own sign-in is kept: nothing to type
        lines, head = self._head_room(w, "You will sign in with this email.", 0)
        half = (w - 2 * P(16) - P(8)) // 2
        by = P(14) + head + P(10) + P(17) + P(4)
        h = by + P(46) + P(14)

        def paint(d, _sheet):
            self._card(d, w, h)
            self._tile(d, P(16), P(14), self.BLUE, "person")
            for i in (0, 1):
                bx = P(16) + i * (half + P(8))
                self._rrect(d, bx, by, bx + half, by + P(46), P(11), "#FFFFFF", "#94A3B8", 1.5)

        c.create_image(x, y, anchor="nw",
                       image=self._make(("typed", w, h), w, h, self.PAGE, paint))
        self._head_text(x, y, head, "Your sign-in", lines)
        for i, (label, key) in enumerate((("Your name", "name"), ("Email address", "email"))):
            bx = x + P(16) + i * (half + P(8))
            c.create_text(bx, y + by - P(4) - P(17) // 2, anchor="w", text=label,
                          font=F["small"], fill=self.MUTED)
            c.create_window(bx + P(12), y + by + P(23), anchor="w", window=self.fields[key],
                            width=half - 2 * P(12), height=P(30))
        return y + h + P(12)

    def _password(self, x, y, w) -> int:
        c, P, F = self.canvas, self.px, self.fonts
        lines, head = self._head_room(w, "Typed once. Shown so you can check it. "
                                         "Keep it safe.", 0)
        iy = P(14) + head + P(10)
        bw = P(76)
        iw = w - 2 * P(16) - P(8) - bw
        cx, cy, spots = P(16), iy + P(46) + P(10), []
        for text, _test in self.RULES:              # side by side, wrapping if they must
            cw = self._pill_w(text, gap=6)
            if cx > P(16) and cx + cw > w - P(16):
                cx, cy = P(16), cy + P(28) + P(8)
            spots.append((cx, cy, cw))
            cx += cw + P(8)
        h = cy + P(28) + P(14)

        def paint(d, _sheet):
            self._card(d, w, h)
            self._tile(d, P(16), P(14), self.VIOLET, "lock")
            self._rrect(d, P(16), iy, P(16) + iw, iy + P(46), P(11), "#FAF8FF", self.VIOLET, 1.5)

        c.create_image(x, y, anchor="nw",
                       image=self._make(("password", w, h), w, h, self.PAGE, paint))
        self._head_text(x, y, head, "Choose a password", lines)
        c.create_window(x + P(16) + P(12), y + iy + P(23), anchor="w", window=self.entry,
                        width=iw - 2 * P(12), height=P(30))
        self.show_text = self._button(
            "show", x + P(16) + iw + P(8), y + iy, bw, P(46), P(11),
            "Hide" if self.show else "Show", F["btn"], "#6D28D9",
            ("#FFFFFF", "#F5F3FF", "#EDE9FE"), "#DDD0FB", "#FFFFFF", self._toggle)
        for (text, test), (sx, sy, cw) in zip(self.RULES, spots):
            shots = [self._make(("rule", cw, good), cw, P(28), "#FFFFFF",
                                lambda d, _s, cw=cw, good=good: self._pill(
                                    d, 0, 0, cw, self.GOOD if good else self.IDLE,
                                    "check" if good else "ring"))
                     for good in (False, True)]
            img = c.create_image(x + sx, y + sy, anchor="nw", image=shots[0])
            txt = self._pill_text(x + sx, y + sy, text, self.IDLE, gap=6)
            self.chips.append((img, txt, shots, test))
        self._mark()
        return y + h

    def _kept(self, x, y, w) -> int:
        """In the password's place, when the folder chosen has a sign-in already."""
        c, P = self.canvas, self.px
        lines, head = self._head_room(w, "Nothing is replaced. You sign in with the "
                                         "password you already use.", 0)
        h = 2 * P(14) + head

        def paint(d, _sheet):
            self._card(d, w, h)
            self._tile(d, P(16), P(14), self.GREEN, "check")

        c.create_image(x, y, anchor="nw", image=self._make(("kept", w, h), w, h, self.PAGE, paint))
        self._head_text(x, y, head, "Your records are already here", lines)
        return y + h

    def _where(self, x, y, w) -> int:
        c, P, F = self.canvas, self.px, self.fonts
        st = self.fstate
        bad = st["kind"] == "bad"
        colours, icon = (self.WARNED, "alert") if bad else (self.GOOD, "check")
        tw = self._pill_w(st["pill"])
        same = Path(self.folder) == Path(self.default)
        lines, head = self._head_room(
            w, "Picked for you. Change it only if you want to." if same
            else "You picked this folder.", tw)
        bw = F["btn"].measure("Change") + 2 * P(16)
        box_w = w - 2 * P(16) - P(10) - bw
        path = wrap_anywhere(self.folder, F["path"].measure, box_w - 2 * P(12), "\\/")
        box_h = 2 * P(12) + P(18) * len(path)
        row_h = max(box_h, P(44))
        ry = P(14) + head + P(10)
        by = ry + (row_h - box_h) // 2
        note = wrap_words(st["note"], F["small"].measure, w - 2 * P(16)) if st["note"] else []
        h = ry + row_h + (P(8) + P(18) * len(note) if note else 0) + P(14)
        px0, py0 = w - P(16) - tw, P(14) + (P(40) - P(28)) // 2

        def paint(d, _sheet):
            self._card(d, w, h)
            self._tile(d, P(16), P(14), self.AMBER, "folder")
            self._pill(d, px0, py0, tw, colours, icon)
            self._rrect(d, P(16), by, P(16) + box_w, by + box_h, P(10), "#FFFBEB", "#FDE68A", 1)

        c.create_image(x, y, anchor="nw", image=self._make(
            ("where", w, h, tw, bad, box_w, box_h, by), w, h, self.PAGE, paint))
        self._head_text(x, y, head, "Where everything is kept", lines)
        self._pill_text(x + px0, y + py0, st["pill"], colours)
        for i, line in enumerate(path):
            c.create_text(x + P(16) + P(12), y + by + P(12) + P(18) * i + P(18) // 2,
                          anchor="w", text=line, font=F["path"], fill=self.INK)
        self._button("change", x + w - P(16) - bw, y + ry + (row_h - P(44)) // 2, bw, P(44),
                     P(11), "Change", F["btn"], "#92400E", ("#FFFFFF", "#FFFBEB", "#FEF3C7"),
                     "#FCD34D", "#FFFFFF", self._change)
        ink = "#B91C1C" if bad else "#92400E"
        for i, line in enumerate(note):
            c.create_text(x + P(16), y + ry + row_h + P(8) + P(18) * i + P(18) // 2,
                          anchor="w", text=line, font=F["small"], fill=ink)
        return y + h

    def _go(self, x, y, w, lines, ink):
        c, P, F = self.canvas, self.px, self.fonts
        label = (f"Create my account and open {brand()}" if self.asks_password
                 else f"Open {brand()}")
        self._button("go", x, y, w, P(52), P(12),
                     fit(label, F["go"].measure, w - 2 * P(16) - P(28)), F["go"], "#FFFFFF",
                     (self.BLUE, _shade(self.BLUE, 0.90), _shade(self.BLUE, 0.80)),
                     None, self.PAGE, self._finish, icon="arrow")
        for i, line in enumerate(lines):
            c.create_text(x + w // 2, y + P(52) + P(8) + P(18) * i + P(18) // 2, text=line,
                          font=F["small"], fill=ink)

    # ------------------------------------------------------- what it does
    def _mark(self):
        """Tick the password rules that are met, as it is typed."""
        pw = self.pw.get()
        for img, txt, shots, test in self.chips:
            good = bool(test(pw))
            self.canvas.itemconfigure(img, image=shots[good])
            self.canvas.itemconfigure(txt, fill=(self.GOOD if good else self.IDLE)[1])

    def _typed(self, *_a):
        if self.error:                  # they are putting it right: stop saying so
            self.error = ""
            self._redraw()
        else:
            self._mark()

    def _toggle(self):
        self.show = not self.show
        self.entry.config(show="" if self.show else "•")
        self.canvas.itemconfigure(self.show_text, text="Hide" if self.show else "Show")
        self.entry.focus_set()

    def _change(self):
        picked = filedialog.askdirectory(
            title=f"Where should {brand()} keep your records?", mustexist=True,
            parent=self.root)
        if not picked:
            return
        self.folder = records_folder_for(picked, self.in_use)
        self.fstate = review_folder(self.folder, self.in_use)
        self.error = ""
        self._redraw()

    def _redraw(self):
        try:
            had = self.root.focus_get()
        except Exception:
            had = None
        try:
            self.draw()
        except Exception:
            # Half a window is worse than none. Close it; the caller falls back.
            self.failed = True
            self.root.quit()
            return
        if had is not None:             # redrawing lifts the box out and back in
            try:
                had.focus_set()
            except Exception:
                pass

    def _finish(self, *_a):
        lic = self.licensed
        if self.folder is not None:     # asked again: a drive can be pulled out meanwhile
            self.fstate = review_folder(self.folder, self.in_use)
        name = (lic.get("name") or self.who["name"].get()).strip()
        email = (lic.get("email") or self.who["email"].get()).strip().lower()
        problem = ""
        if self.asks_password:
            if not lic and len(name) < 2:
                problem = "Type your name."
            elif not lic and ("@" not in email or "." not in email.split("@")[-1]):
                problem = "Type your email address, like name@example.com."
            else:
                problem = password_problem(self.pw.get())
        if not problem and self.fstate and self.fstate["kind"] == "bad":
            problem = "That folder cannot be used. Press Change and pick another."
        if problem:
            self.error = problem
            self._redraw()
            return
        self.out = {"name": name or email.split("@")[0], "email": email,
                    "password": self.pw.get() if self.asks_password else "",
                    "role": "user" if lic else "admin", "path": self.folder}
        self.root.quit()

    def run(self):
        root = self.root
        root.update_idletasks()
        w, h = self.canvas.winfo_reqwidth(), self.canvas.winfo_reqheight()
        root.geometry(f"+{(root.winfo_screenwidth() - w) // 2}"
                      f"+{max(0, (root.winfo_screenheight() - h) // 3)}")
        root.deiconify()
        try:
            # In front of whatever started it, once; not pinned there.
            root.lift()
            root.attributes("-topmost", True)
            root.after(400, self._settle)
            root.focus_force()
        except Exception:
            pass
        (self.entry if self.licensed else self.fields["name"]).focus_set()
        # Every way out (the button, Enter, the X, a failed redraw) only LEAVES
        # this loop. The window is taken down here, once nothing of its own is
        # still running.
        root.mainloop()
        try:
            root.destroy()
        except Exception:
            pass
        if self.failed:
            return None
        return self.out if self.out is not None else CLOSED

    def _settle(self):
        try:
            self.root.attributes("-topmost", False)
        except Exception:
            pass


def ask_first_run(default: str | None, licensed: dict | None = None, in_use=None):
    """The packaged copy's whole first run in ONE window: a password, and the folder.

    It was two windows, one after the other: where to keep the records, then an
    account with the password typed twice. The name and email are in the licence,
    the folder is already picked, and a password that is shown needs typing once.

    Returns
      a dict  name, email, password, role, path -- the button was pressed
      CLOSED  the window was closed: nothing was chosen, nothing must be made
      None    no such window can be drawn here (no tk, or no Pillow to paint it
              with). The caller falls back to ask_location() and ask_account(),
              which need neither.

    `default` is the records folder already picked for them. None leaves the
    folder card out: a Mac keeps its records in one fixed place, and a copy that
    has its folder already is not asked twice. "path" is None then.

    `licensed` is {"name", "email"} from the licence; without one both are typed
    and the account is this installation's administrator.

    `in_use(path)` says whether a folder already holds this copy's records. Such
    a folder has its sign-in already, so no password is asked for and "password"
    comes back "".
    """
    if not HAVE_TK:
        return None
    try:
        return _FirstRun(default, licensed, in_use).run()
    except Exception:
        return None
