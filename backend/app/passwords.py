"""How strong a password is, and which ones are shared between sites.

Everything here runs on this computer. Nothing is sent anywhere — no
breach-lookup service is asked — because the point of the Vault is that the
passwords never leave the house.

Strength is an estimate of guesses, not a list of rules. "Password@123" has
an upper case letter, a digit and a symbol and still falls in seconds,
because it is a dictionary word with the decorations everyone adds. So the
score starts from the character set, then takes away for what attackers try
first: common passwords, a word with a number and symbol on the end,
keyboard runs, repeats, dates and phone numbers.
"""
from __future__ import annotations

import hashlib
import math
import re

#: The passwords tried first, in some form, in every real attack. Short on
#: purpose: the patterns below catch the long tail.
COMMON = set("""
password passw0rd pass123 123456 1234567 12345678 123456789 1234567890 qwerty
qwerty123 abc123 111111 000000 123123 iloveyou admin welcome login letmein
monkey dragon master sunshine princess football cricket india india123
mumbai bangalore chennai delhi hyderabad krishna ganesh shiva sairam omsairam
jaishriram 987654321 654321 asdfgh asdfghjkl zxcvbnm 1q2w3e4r qazwsx
""".split())

_KEYBOARD = ["qwertyuiop", "asdfghjkl", "zxcvbnm", "1234567890", "abcdefghijklmnopqrstuvwxyz"]


def _charset(pw: str) -> int:
    n = 0
    if re.search(r"[a-z]", pw):
        n += 26
    if re.search(r"[A-Z]", pw):
        n += 26
    if re.search(r"[0-9]", pw):
        n += 10
    if re.search(r"[^a-zA-Z0-9]", pw):
        n += 33
    return n


def _runs(s: str) -> int:
    """Characters that are part of a keyboard or alphabet run of 3+."""
    low = s.lower()
    hit = [False] * len(low)
    for row in _KEYBOARD:
        for seq in (row, row[::-1]):
            for i in range(len(low) - 2):
                if low[i:i + 3] in seq:
                    hit[i] = hit[i + 1] = hit[i + 2] = True
    return sum(hit)


def strength(pw: str | None) -> dict:
    """``{"score": 0-4, "label", "reasons": [...]}``.

    0 very weak … 4 strong. ``bits`` is the estimated entropy after the
    deductions, which is what the score is cut from.
    """
    pw = pw or ""
    reasons: list[str] = []
    if not pw:
        return {"score": 0, "label": "Empty", "bits": 0, "reasons": ["No password"]}
    bits = len(pw) * math.log2(max(_charset(pw), 1))

    core = re.sub(r"[^a-z]", "", pw.lower())
    stripped = re.sub(r"[\d\W_]+$", "", pw.lower())
    if pw.lower() in COMMON or stripped in COMMON or core in COMMON:
        reasons.append("A very common password")
        bits = min(bits, 10)
    elif re.fullmatch(r"[A-Za-z]+[\d\W_]{1,6}", pw) and len(core) <= 10:
        # Word + digits/symbols on the end: guessed with the word list.
        reasons.append("A word with numbers or a symbol added")
        bits = min(bits, 28)

    r = _runs(pw)
    if r >= 3:
        reasons.append("Keyboard or alphabet sequence")
        bits -= r * 2.5
    reps = sum(len(m.group(0)) - 1 for m in re.finditer(r"(.)\1{2,}", pw))
    if reps:
        reasons.append("Repeated characters")
        bits -= reps * 3
    if re.search(r"(19|20)\d\d", pw) or re.search(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}", pw):
        reasons.append("Contains a year or date")
        bits -= 10
    if re.search(r"(?<!\d)[6-9]\d{9}(?!\d)", pw):
        reasons.append("Contains a phone number")
        bits = min(bits, 30)
    if len(pw) < 8:
        reasons.append("Shorter than 8 characters")
    bits = max(0.0, bits)
    score = 0 if bits < 28 else 1 if bits < 36 else 2 if bits < 50 else 3 if bits < 65 else 4
    if len(pw) < 8:
        score = min(score, 1)
    label = ["Very weak", "Weak", "Fair", "Good", "Strong"][score]
    return {"score": score, "label": label, "bits": round(bits, 1), "reasons": reasons}


def fingerprint(pw: str) -> str:
    """A key for spotting reuse without keeping the password in memory
    longer than this call. Never returned to a client."""
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def health(items: list[tuple[int, str | None]]) -> dict:
    """Per-item strength and reuse for ``[(item id, password), ...]``.

    The result names items and reasons only; no password or hash leaves.
    """
    groups: dict[str, list[int]] = {}
    out: dict[int, dict] = {}
    for iid, pw in items:
        if not pw:
            continue
        s = strength(pw)
        out[iid] = {"id": iid, "score": s["score"], "label": s["label"],
                    "reasons": s["reasons"], "reused_with": []}
        groups.setdefault(fingerprint(pw), []).append(iid)
    for ids in groups.values():
        if len(ids) > 1:
            for i in ids:
                out[i]["reused_with"] = [j for j in ids if j != i]
    rows = list(out.values())
    weak = sum(1 for r in rows if r["score"] <= 1)
    reused = sum(1 for r in rows if r["reused_with"])
    # One number for the top of the screen: share of passwords with no problem.
    ok = sum(1 for r in rows if r["score"] >= 3 and not r["reused_with"])
    return {"items": rows, "weak": weak, "reused": reused, "checked": len(rows),
            "score": round(100 * ok / len(rows)) if rows else None}
