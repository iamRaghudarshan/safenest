"""Vault password health: strength estimates and reuse, nothing sent out.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_passwords.py -q
"""
from app import passwords


def score(pw):
    return passwords.strength(pw)["score"]


def test_decorated_dictionary_words_are_weak():
    for pw in ("Password@123", "india123", "Cricket#2024", "qwerty123", "Krishna@1"):
        assert score(pw) <= 1, pw


def test_patterns_cost_strength():
    assert score("abcdefgh12") <= 1
    assert score("aaaaaaaa") == 0
    assert score("9876543210") <= 1
    r = passwords.strength("Ravi9845012345")["reasons"]
    assert "Contains a phone number" in r


def test_long_random_and_passphrases_are_strong():
    assert score("t7#Vq!x2Lm$9pZr") == 4
    assert score("purple-tiger-ladder-sings") >= 3


def test_short_is_never_better_than_weak():
    assert score("X#9q!") <= 1
    assert passwords.strength("")["label"] == "Empty"


def test_reuse_is_found_and_nothing_secret_comes_back():
    out = passwords.health([(1, "Shared#Pass-2291x"), (2, "Shared#Pass-2291x"),
                            (3, "t7#Vq!x2Lm$9pZr"), (4, None)])
    by = {i["id"]: i for i in out["items"]}
    assert by[1]["reused_with"] == [2] and by[2]["reused_with"] == [1]
    assert by[3]["reused_with"] == [] and 4 not in by
    assert out["reused"] == 2 and out["checked"] == 3
    assert out["score"] == 33
    flat = repr(out)
    assert "Shared#Pass" not in flat and passwords.fingerprint("Shared#Pass-2291x") not in flat
