"""The last security audit's result, as the apps show it (Profile > Security).

One copy of the numbers for the web app and the phone. docs/SECURITY_TRACKER.md
is the evidence behind each one, and the storefront's #security section shows
the same figures as static HTML: change all three together after an audit.
tests/test_security_round4.py checks the totals add up, so a hand edit that
breaks the arithmetic fails rather than shipping.
"""

AUDIT = {
    "checked": "2026-12-16",
    "passed": 48,
    "waiting": 3,      # BLOCKED in the tracker: needs the owner, not code
    "accepted": 2,     # N/A in the tracker, each with its reason
    "failing": 0,
    "categories": [
        {"key": "signin", "label": "Sign-in", "passed": 8, "total": 9,
         "note": "Locks after 5 wrong tries, and stays locked through a restart. "
                 "Two-step sign-in by app or email. Sessions end after 30 days "
                 "unused. 1 accepted with a reason."},
        {"key": "data", "label": "Your data", "passed": 15, "total": 15,
         "note": "No one can open another person's records. Saved passwords "
                 "encrypted with AES-256. Backups hold no readable secret. "
                 "Every key can be changed without losing data."},
        {"key": "code", "label": "Code", "passed": 13, "total": 14,
         "note": "No known vulnerable packages, no secrets in the code, both "
                 "checked on every change. Every route probed for leaks between "
                 "accounts. 1 cloud key setting to tighten."},
        {"key": "privacy", "label": "Privacy", "passed": 3, "total": 3,
         "note": "No ads, no tracking. Delete your account yourself, from the "
                 "app or the web."},
        {"key": "phone", "label": "Phone apps", "passed": 9, "total": 12,
         "note": "Sign-in kept in the phone's secure storage. 2 store forms to "
                 "file, 1 accepted."},
    ],
    "disclaimer": "Our own review of the code, backed by over 1,800 automated "
                  "tests. Not a certificate from an outside firm, and no "
                  "software is perfectly secure.",
}


def total() -> int:
    return AUDIT["passed"] + AUDIT["waiting"] + AUDIT["accepted"] + AUDIT["failing"]
