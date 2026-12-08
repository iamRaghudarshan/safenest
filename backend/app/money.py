"""Loan prepayment and credit-card timing. Pure arithmetic, no database.

Loans are taken as reducing-balance EMIs, which is how Indian banks write
home, car and personal loans: each month the interest is the outstanding
times the monthly rate, and the rest of the EMI goes to the principal.
"""
from __future__ import annotations

import math
from calendar import monthrange
from datetime import date, timedelta


# ── 4. Loans ────────────────────────────────────────────────────────────────

def months_left(outstanding: float, rate_pa: float, emi: float) -> int | None:
    """EMIs still to pay. None when the EMI does not even cover the interest
    — that loan never ends, and the page should say so rather than divide."""
    if outstanding <= 0:
        return 0
    if emi <= 0:
        return None
    r = rate_pa / 1200
    if r <= 0:
        return math.ceil(outstanding / emi)
    if emi <= outstanding * r:
        return None
    return math.ceil(-math.log(1 - r * outstanding / emi) / math.log(1 + r))


def interest_left(outstanding: float, rate_pa: float, emi: float) -> float | None:
    """Interest still to be paid, by walking the schedule (the last EMI is
    smaller, which the closed form gets wrong by up to one EMI)."""
    n = months_left(outstanding, rate_pa, emi)
    if n is None:
        return None
    r = rate_pa / 1200
    bal, paid = outstanding, 0.0
    for _ in range(n):
        i = bal * r
        paid += i
        bal = bal + i - emi
        if bal <= 0:
            break
    return round(paid, 2)


def prepay(outstanding: float, rate_pa: float, emi: float,
           lump: float = 0, extra_monthly: float = 0) -> dict | None:
    """What a one-off prepayment now and/or a bigger EMI saves.

    The bank, by default, keeps the EMI and shortens the loan — the choice
    that saves the most interest — so that is what is modelled.
    """
    base_n = months_left(outstanding, rate_pa, emi)
    base_i = interest_left(outstanding, rate_pa, emi)
    if base_n is None or base_i is None:
        return None
    left = max(0.0, outstanding - max(0.0, lump))
    new_emi = emi + max(0.0, extra_monthly)
    n = months_left(left, rate_pa, new_emi) or 0
    i = interest_left(left, rate_pa, new_emi) or 0.0
    return {"months_before": base_n, "months_after": n, "months_saved": base_n - n,
            "interest_before": base_i, "interest_after": i,
            "interest_saved": round(base_i - i, 2)}


def payoff_order(loans: list[dict]) -> list[dict]:
    """Which loan to put spare money into first: the highest interest rate
    ("avalanche"), which is what saves the most. Ties go to the smaller
    balance, which closes a loan sooner. Each comes back with what ₹10,000
    prepaid on it now would save, so the order explains itself."""
    out = []
    for ln in loans:
        bal, rate, emi = (float(ln.get(k) or 0) for k in ("outstanding", "interest_rate", "emi"))
        if bal <= 0:
            continue
        p = prepay(bal, rate, emi, lump=min(10000.0, bal))
        out.append({"id": ln.get("id"), "lender": ln.get("lender"), "rate": rate,
                    "outstanding": bal, "months_left": months_left(bal, rate, emi),
                    "saves_per_10k": p["interest_saved"] if p else None})
    out.sort(key=lambda x: (-x["rate"], x["outstanding"]))
    return out


# ── 5. Credit cards ─────────────────────────────────────────────────────────

def _on_day(y: int, m: int, day: int) -> date:
    return date(y, m, min(day, monthrange(y, m)[1]))


def _add_month(d: date, day: int) -> date:
    y, m = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return _on_day(y, m, day)


def free_days(billing_day: int, due_day: int, on: date) -> dict:
    """Interest-free days for a purchase made ``on`` this date.

    A purchase lands on the NEXT statement (billing_day), and that statement
    is due ``due_day`` — in the same month if the due day falls after the
    billing day, otherwise the month after. So buying the day after the
    statement is generated gives the longest wait, and buying on statement
    day the shortest.
    """
    stmt = _on_day(on.year, on.month, billing_day)
    if stmt < on:
        stmt = _add_month(stmt, billing_day)
    due = _on_day(stmt.year, stmt.month, due_day)
    if due <= stmt:
        due = _add_month(due, due_day)
    best = stmt + timedelta(days=1)
    return {"statement": stmt.isoformat(), "due": due.isoformat(),
            "days": (due - on).days, "best_day": best.isoformat()}


#: Days from statement to payment due on a typical Indian card (18–22 is usual).
GRACE_DAYS = 20


def statement_day_for(due_day: int) -> int:
    """The statement day a card due on ``due_day`` most likely has: GRACE_DAYS
    earlier, wrapping into the previous month (due 5th → statement 16th)."""
    d = int(due_day) - GRACE_DAYS
    return d if d >= 1 else d + 30 if d + 30 <= 28 else 28


def best_card(cards: list[dict], on: date) -> list[dict]:
    """Cards ranked by interest-free days for a purchase today."""
    out = []
    for c in cards:
        bd = c.get("billing_day")
        dd = c.get("due_date")
        due_day = dd.day if isinstance(dd, date) else None
        if due_day is None and dd:
            try:
                due_day = date.fromisoformat(str(dd)[:10]).day
            except ValueError:
                due_day = None
        if not bd or not due_day:
            continue
        f = free_days(int(bd), int(due_day), on)
        out.append({"id": c.get("id"), "bank": c.get("bank"), "last4": c.get("last4"), **f})
    out.sort(key=lambda x: -x["days"])
    return out
