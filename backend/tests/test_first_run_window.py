"""The first-run window's rules, and what the launcher does with its answer (E6).

The window itself is opened for real by tools/first_run_window_check.py; a test
run has no screen to open it on. What is pinned here needs none: the words a
password is refused with, what is said about a folder, how long text is broken,
and the launcher's side of it -- ONE window, its answer held until there is a
database to make the account in, and nothing made at all when it is closed.
"""
from __future__ import annotations

import base64
import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.models import User
from app.security import MIN_PASSWORD_LEN, check_password_strength, verify_password

REPO = Path(__file__).resolve().parents[2]
NAME, EMAIL, PASSWORD = "Priya Sharma", "priya.sharma@example.com", "sunflower-road"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wizard = _load("wizard_under_test", REPO / "bundle" / "wizard.py")


def _runner():
    return _load("runner_under_test", REPO / "packaging" / "runner.py")


def _licence(folder: Path, name: str = NAME, email: str = EMAIL) -> None:
    """A licence file as the launcher reads it: only the middle part is looked at."""
    body = base64.urlsafe_b64encode(json.dumps({"name": name, "email": email}).encode())
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "licence.key").write_text(f"head.{body.decode().rstrip('=')}.sig",
                                        encoding="utf-8")


def _answer(path=None, password: str = PASSWORD) -> dict:
    return {"name": NAME, "email": EMAIL, "password": password, "role": "user",
            "path": None if path is None else str(path)}


class _Window:
    """Stands in for bundle/wizard.py: answers as told, and notes what it was asked."""
    CLOSED = wizard.CLOSED

    def __init__(self, first_run=None, location=None, account=None):
        self.answers = {"first_run": first_run, "location": location, "account": account}
        self.asked: list = []

    def ask_first_run(self, default, licensed=None, in_use=None):
        self.asked.append(("first_run", default, licensed, in_use))
        return self.answers["first_run"]

    def ask_location(self, default):
        self.asked.append(("location", default))
        return self.answers["location"]

    def ask_account(self, licensed=None):
        self.asked.append(("account", licensed))
        return self.answers["account"]


def _installed(tmp_path, monkeypatch, window):
    """A launcher sitting in a fresh copy: licence shipped, never started."""
    runner = _runner()
    home = tmp_path / "Programs" / "SafeNest"
    _licence(home / "data")
    monkeypatch.setattr(runner, "install_dir", lambda: home)
    monkeypatch.setitem(sys.modules, "wizard", window)
    monkeypatch.delenv("APP_BRAND", raising=False)
    monkeypatch.delenv(runner.STORAGE_PROBLEM_ENV, raising=False)
    return runner, home


# ------------------------------------------------------------ the window's rules --

def test_the_window_refuses_exactly_the_passwords_the_server_refuses():
    assert wizard.MIN_PASSWORD == MIN_PASSWORD_LEN
    for pw in ("", "short", "elevenchars", "twelve-chars", "aaaaaaaaaaaa", "abababababab",
               "abcdeabcdeab", "abcdabcdabcd", PASSWORD, "correct horse battery"):
        try:
            check_password_strength(pw)
            server_takes_it = True
        except HTTPException:
            server_takes_it = False
        assert (wizard.password_problem(pw) == "") is server_takes_it, pw


def test_a_refused_password_is_told_why_in_plain_words():
    assert "at least 12 characters" in wizard.password_problem("short")
    assert "repeats too much" in wizard.password_problem("aaaaaaaaaaaaaa")


def test_a_cloud_folder_is_refused_and_says_why(tmp_path):
    got = wizard.review_folder(str(tmp_path / "OneDrive" / "Family" / "data"))
    assert got["kind"] == "bad" and got["pill"] == "Cannot be used"
    assert "cloud folder" in got["note"]


def test_an_ordinary_folder_is_accepted_with_its_free_space(tmp_path):
    got = wizard.review_folder(str(tmp_path / "Photos" / "data"), in_use=lambda p: False)
    assert got["kind"] == "ok" and got["note"] == ""
    assert got["pill"].endswith(" free") or got["pill"] == "Ready"


def test_a_folder_that_holds_the_records_is_known_for_what_it_is(tmp_path):
    got = wizard.review_folder(str(tmp_path), in_use=lambda p: True)
    assert got == {"kind": "used", "pill": "Your records are here", "note": ""}

    def boom(path):
        raise OSError("drive not ready")
    assert wizard.review_folder(str(tmp_path), in_use=boom)["kind"] == "ok"   # asked, not trusted


def test_a_picked_folder_gets_a_data_folder_unless_it_is_the_records_folder(tmp_path):
    picked = str(tmp_path).replace("\\", "/")             # as the folder dialog gives it
    assert wizard.records_folder_for(picked) == str(tmp_path / "data")
    assert wizard.records_folder_for(picked, in_use=lambda p: True) == str(tmp_path)


def test_long_text_is_broken_to_fit_and_none_of_it_is_lost():
    count = len                                            # one unit a character
    path = r"C:\Users\Priya\Documents\A very long folder name\Photos 2026\data"
    lines = wizard.wrap_anywhere(path, count, 30, "\\/")
    assert "".join(lines) == path and all(len(line) <= 30 for line in lines)
    assert all(line.endswith("\\") for line in lines[:-1])          # broken after a separator
    solid = "x" * 70                                       # nowhere good to break: still fits
    assert [len(line) for line in wizard.wrap_anywhere(solid, count, 30, "\\/")] == [30, 30, 10]
    mail = "venkatanarasimha.subramanian@protonmail.example.com"
    assert "".join(wizard.wrap_anywhere(mail, count, 24, "@.")) == mail
    assert wizard.wrap_anywhere("short", count, 30, "@.") == ["short"]


def test_sentences_wrap_between_words_and_a_long_name_is_cut_short():
    count = len
    lines = wizard.wrap_words("Picked for you. Change it only if you want to.", count, 20)
    assert " ".join(lines) == "Picked for you. Change it only if you want to."
    assert all(len(line) <= 20 for line in lines)
    assert wizard.fit("Welcome, Priya", count, 30) == "Welcome, Priya"
    cut = wizard.fit("Welcome, Venkatanarasimharajuvaripeta", count, 20)
    assert cut.endswith("…") and len(cut) <= 20 and cut.startswith("Welcome, Venkat")


def test_every_picture_the_window_draws_is_a_line_inside_its_square():
    for name, strokes in wizard._ICONS.items():
        assert strokes, name
        for pts in strokes:
            assert len(pts) >= 2, name
            assert all(0 <= x <= 24 and 0 <= y <= 24 for x, y in pts), name


def test_the_window_survives_being_renamed_for_a_source_bundle():
    # bundler.BRAND_TOKEN ("App") is swapped for the product's name through this
    # whole file, case-sensitively. A name with a space in it must still leave
    # working Python: no identifier, key or path may carry the token.
    text = (REPO / "bundle" / "wizard.py").read_text(encoding="utf-8")
    compile(text.replace("App", "My Vault 2"), "wizard.py", "exec")


# ------------------------------------------------- the launcher: one window, first --

def test_one_window_answers_both_questions(tmp_path, monkeypatch):
    chosen = tmp_path / "Photos disk" / "data"
    window = _Window(first_run=_answer(chosen))
    runner, home = _installed(tmp_path, monkeypatch, window)

    assert runner.resolve_data_dir() == chosen
    (kind, default, licensed, in_use), = window.asked     # asked once, and only this window
    assert kind == "first_run" and default == str(home / "data")
    assert licensed == {"name": NAME, "email": EMAIL}     # read from the licence, not typed
    assert in_use(str(home / "data")) is False            # fresh out of the download
    assert (home / runner.POINTER).read_text(encoding="utf-8").strip() == str(chosen)
    assert (chosen / "licence.key").is_file()             # the licence went with the records
    assert runner._first_run == _answer(chosen)           # held for the account step


def test_keeping_the_folder_already_picked_writes_no_pointer(tmp_path, monkeypatch):
    window = _Window()
    runner, home = _installed(tmp_path, monkeypatch, window)
    window.answers["first_run"] = _answer(home / "data")
    assert runner.resolve_data_dir() == home / "data"
    assert not (home / runner.POINTER).exists()
    assert runner._first_run["password"] == PASSWORD


def test_closing_the_window_ends_the_start_with_nothing_made(tmp_path, monkeypatch):
    window = _Window(first_run=wizard.CLOSED)
    runner, home = _installed(tmp_path, monkeypatch, window)
    before = sorted(p.name for p in home.rglob("*"))

    with pytest.raises(SystemExit) as stopped:
        runner.resolve_data_dir()
    assert stopped.value.code == 0                        # a choice, not a failure
    assert sorted(p.name for p in home.rglob("*")) == before      # no folder, pointer or secrets
    assert runner._first_run is None
    assert [a[0] for a in window.asked] == ["first_run"]  # and no second window after it


def test_a_folder_that_holds_records_leaves_no_password_to_use(tmp_path, monkeypatch):
    old = tmp_path / "Old computer" / "data"
    old.mkdir(parents=True)
    for name in ("instance.env", "finmate.db"):
        (old / name).write_text("stand-in\n", encoding="utf-8")
    window = _Window(first_run=_answer(old, password=""))
    runner, _home = _installed(tmp_path, monkeypatch, window)

    assert runner.resolve_data_dir() == old
    assert window.asked[0][3](str(old)) is True           # the launcher's own rule, handed in
    assert runner._first_run is None


def test_where_that_window_cannot_be_drawn_the_older_ones_are_used(tmp_path, monkeypatch):
    chosen = tmp_path / "Elsewhere" / "data"
    window = _Window(first_run=None, location=str(chosen))
    runner, _home = _installed(tmp_path, monkeypatch, window)

    assert runner.resolve_data_dir() == chosen
    assert [a[0] for a in window.asked] == ["first_run", "location"]
    assert runner._first_run is None                      # so the account window still asks


def test_a_copy_that_has_started_before_is_not_asked_again(tmp_path, monkeypatch):
    window = _Window(first_run=_answer(tmp_path / "x"))
    runner, home = _installed(tmp_path, monkeypatch, window)
    (home / "data" / "instance.env").write_text("JWT_SECRET=x\n", encoding="utf-8")
    assert runner.resolve_data_dir() == home / "data"
    assert window.asked == []


def test_the_licence_holder_is_read_without_trusting_the_file(tmp_path):
    runner = _runner()
    assert runner._licence_holder(tmp_path) == ("", "")             # no licence at all
    (tmp_path / "licence.key").write_text("not a licence", encoding="utf-8")
    assert runner._licence_holder(tmp_path) == ("", "")
    _licence(tmp_path)
    assert runner._licence_holder(tmp_path) == (NAME, EMAIL)


# ------------------------------------------------ the launcher: the account, after --

def test_the_account_is_made_from_the_answer_with_no_second_window(db, tmp_path, monkeypatch):
    window = _Window()
    runner, home = _installed(tmp_path, monkeypatch, window)
    runner._first_run = _answer(home / "data")

    assert runner.ensure_account(home / "data") == EMAIL
    assert window.asked == []                             # nothing more was asked
    assert runner._first_run is None                      # the password is let go of
    user = db.query(User).one()
    assert (user.name, user.email, user.role) == (NAME, EMAIL, "user")
    assert verify_password(PASSWORD, user.password_hash)
    assert runner.ensure_account(home / "data") == ""     # every later start: nothing to do


def test_an_answer_is_dropped_when_the_records_already_have_an_account(db, tmp_path,
                                                                       monkeypatch):
    from create_account import create
    create("Earlier Owner", "earlier@example.com", "an-older-password", "user")
    window = _Window()
    runner, home = _installed(tmp_path, monkeypatch, window)
    runner._first_run = _answer(home / "data")

    assert runner.ensure_account(home / "data") == ""
    assert runner._first_run is None
    assert [u.email for u in db.query(User).all()] == ["earlier@example.com"]


def test_a_copy_with_its_folder_settled_gets_the_same_window_without_the_folder(
        db, tmp_path, monkeypatch):
    # A Mac (its records have one fixed place), or a start that got no further
    # than the folder last time.
    window = _Window(first_run=_answer(None))
    runner, home = _installed(tmp_path, monkeypatch, window)

    assert runner.ensure_account(home / "data") == EMAIL
    (kind, default, licensed, _in_use), = window.asked
    assert kind == "first_run" and default is None and licensed == {"name": NAME, "email": EMAIL}
    assert db.query(User).one().email == EMAIL


def test_closing_it_there_makes_no_account(db, tmp_path, monkeypatch):
    window = _Window(first_run=wizard.CLOSED)
    runner, home = _installed(tmp_path, monkeypatch, window)

    with pytest.raises(SystemExit) as stopped:
        runner.ensure_account(home / "data")
    assert stopped.value.code == 0
    assert db.query(User).count() == 0
    assert [a[0] for a in window.asked] == ["first_run"]  # the older window is not tried


def test_the_older_account_window_is_the_fallback(db, tmp_path, monkeypatch):
    window = _Window(first_run=None, account=_answer(None))
    runner, home = _installed(tmp_path, monkeypatch, window)

    assert runner.ensure_account(home / "data") == EMAIL
    assert [a[0] for a in window.asked] == ["first_run", "account"]
    assert db.query(User).one().email == EMAIL


def test_a_copy_with_no_licence_makes_its_own_administrator(db, tmp_path, monkeypatch):
    window = _Window()
    runner, home = _installed(tmp_path, monkeypatch, window)
    (home / "data" / "licence.key").unlink()
    runner._first_run = {"name": "Raghu", "email": "owner@example.com", "password": PASSWORD,
                         "role": "admin", "path": str(home / "data")}

    assert runner.ensure_account(home / "data") == "owner@example.com"
    assert db.query(User).one().role == "admin"
