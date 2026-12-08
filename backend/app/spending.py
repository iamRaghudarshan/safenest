"""What the expense list implies: a category for a new entry, the payments
that come back every month, and the months that look unusual.

Pure: rows in, answers out. No database, no clock (``today`` is passed in),
so every rule here is pinned by a test.

Rows are plain dicts or objects with ``kind``, ``category``, ``amount``,
``txn_date`` and ``note`` — exactly what the ``expenses`` table holds.
"""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import median

#: The category list both apps offer (Expenses.tsx EXP_CATS).
CATEGORIES = ["Food", "Groceries", "Transport", "Shopping", "Bills", "Health",
              "Entertainment", "Rent", "Education", "Others"]

#: Words that already say the category on a fresh install. Learned history
#: outweighs these as soon as there is any: a household that files Amazon under
#: Groceries is right about its own Amazon.
PRIOR: dict[str, str] = {}
for cat, words in {
    "Food": "swiggy zomato restaurant cafe hotel dinner lunch breakfast pizza burger "
            "dominos kfc mcdonalds starbucks biryani tea coffee snacks bakery eatsure",
    "Groceries": "grocery groceries bigbasket blinkit zepto instamart dmart vegetables "
                 "fruits milk supermarket kirana ration reliance-fresh more jiomart",
    "Transport": "uber ola rapido petrol diesel fuel hp bpcl iocl indianoil shell "
                 "metro bus train irctc cab taxi auto parking toll fastag flight indigo",
    "Shopping": "amazon flipkart myntra ajio meesho nykaa clothes shoes mall store "
                "shopping croma decathlon ikea",
    "Bills": "electricity bescom tneb water gas cylinder broadband wifi airtel jio "
             "vi vodafone bsnl recharge dth tatasky postpaid bill insurance lic premium emi",
    "Health": "pharmacy medical medicine apollo medplus netmeds pharmeasy hospital "
              "clinic doctor dental lab diagnostic gym",
    "Entertainment": "netflix hotstar prime spotify youtube movie pvr inox bookmyshow "
                     "concert game zee5 sonyliv",
    "Rent": "rent landlord maintenance society lease",
    "Education": "school college fees tuition course udemy coursera books exam stationery",
}.items():
    for w in words.split():
        PRIOR[w] = cat

_WORD = re.compile(r"[a-z0-9]+")


def tokens(text: str | None) -> list[str]:
    """Lower-case words, with digits-only words dropped: an order number names
    nothing, and "swiggy 48213" is still Swiggy."""
    return [w for w in _WORD.findall((text or "").lower()) if not w.isdigit()]


def _get(row, key):
    return row.get(key) if isinstance(row, dict) else getattr(row, key, None)


def _day(v) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except (TypeError, ValueError):
        return None


def merchant(note: str | None) -> str:
    """The name a payment is recognised by: its first two real words.
    "Netflix subscription Dec" and "NETFLIX  subscription" are one merchant."""
    t = tokens(note)
    return " ".join(t[:2])


# ── 1. A category for a new entry ───────────────────────────────────────────

def suggest_category(note: str | None, history: list, amount: float | None = None) -> dict | None:
    """The likeliest category for an expense described as ``note``.

    Naive Bayes over the household's own past entries, word by word, with
    the built-in words as a weak prior. Returns None when nothing in the
    note says anything — guessing "Food" for "abc" is worse than no guess,
    because a filled-in field is not checked.

    ``{"category", "confidence" (0–1), "source": "history"|"common"}``
    """
    words = tokens(note)
    if not words:
        return None
    seen: dict[str, Counter] = defaultdict(Counter)    # word → category counts
    per_cat: Counter = Counter()
    for r in history:
        if (_get(r, "kind") or "expense") != "expense":
            continue
        cat = _get(r, "category") or ""
        if not cat:
            continue
        per_cat[cat] += 1
        for w in set(tokens(_get(r, "note"))):
            seen[w][cat] += 1

    # Exact merchant seen before: its most frequent category, outright.
    m = merchant(note)
    if m:
        same = Counter(_get(r, "category") for r in history
                       if (_get(r, "kind") or "expense") == "expense"
                       and merchant(_get(r, "note")) == m and _get(r, "category"))
        if same:
            cat, n = same.most_common(1)[0]
            return {"category": cat, "confidence": round(n / sum(same.values()), 2),
                    "source": "history"}

    scores: dict[str, float] = {}
    total = sum(per_cat.values())
    cats = set(CATEGORIES) | set(per_cat)
    evidence = False
    for cat in cats:
        s = math.log((per_cat[cat] + 1) / (total + len(cats)))
        for w in words:
            learned = seen.get(w, {}).get(cat, 0)
            prior = 2 if PRIOR.get(w) == cat else 0
            if learned or PRIOR.get(w):
                evidence = True
            s += math.log((learned * 3 + prior + 0.1) / (per_cat[cat] * 3 + 2.2))
        scores[cat] = s
    if not evidence:
        return None
    best = max(scores, key=scores.get)
    # Softmax for a confidence the UI can show or hide on.
    top = scores[best]
    z = sum(math.exp(v - top) for v in scores.values())
    conf = 1 / z
    learned_any = any(seen.get(w, {}).get(best) for w in words)
    return {"category": best, "confidence": round(conf, 2),
            "source": "history" if learned_any else "common"}


# ── 2. Payments that come back ──────────────────────────────────────────────

def recurring(rows: list, today: date, min_times: int = 3) -> list[dict]:
    """Merchants paid at a steady interval — monthly, weekly, yearly.

    A merchant counts when it has been paid at least ``min_times`` times and
    the gaps between payments sit close to one period (their median within a
    tolerance). Each comes back with what it costs a month, when it is next
    due, and whether the last payment was dearer than usual — the "your
    subscription went up" warning.
    """
    by: dict[str, list] = defaultdict(list)
    for r in rows:
        if (_get(r, "kind") or "expense") != "expense":
            continue
        m = merchant(_get(r, "note"))
        d = _day(_get(r, "txn_date"))
        if m and d:
            by[m].append((d, float(_get(r, "amount") or 0), _get(r, "category") or "Others",
                          _get(r, "note") or m))
    out = []
    # name, length in days, tolerance in days, times a year
    periods = [("weekly", 7, 2, 52), ("monthly", 30.4, 5, 12),
               ("quarterly", 91, 10, 4), ("yearly", 365, 20, 1)]
    for m, pays in by.items():
        if len(pays) < min_times:
            continue
        pays.sort()
        # One payment a day: two the same day are a split bill, not a cycle.
        days = sorted({d for d, *_ in pays})
        if len(days) < min_times:
            continue
        gaps = [(b - a).days for a, b in zip(days, days[1:])]
        g = median(gaps)
        match = next(((name, p, yearly) for name, p, tol, yearly in periods
                      if abs(g - p) <= tol and all(abs(x - p) <= tol * 2 for x in gaps[-3:])),
                     None)
        if not match:
            continue
        name, p, per_year = match
        amounts = [a for _, a, *_ in pays]
        usual = median(amounts[:-1]) if len(amounts) > 1 else amounts[-1]
        last = amounts[-1]
        last_day = days[-1]
        nxt = last_day + timedelta(days=round(p))
        # Stopped: no payment for well over one period.
        if (today - last_day).days > p * 1.8:
            continue
        out.append({
            "merchant": pays[-1][3], "key": m, "category": pays[-1][2],
            "every": name, "times": len(days),
            "amount": round(last, 2), "usual": round(usual, 2),
            "per_month": round(last * per_year / 12, 2),
            "next_due": nxt.isoformat(), "last_paid": last_day.isoformat(),
            "went_up": bool(usual and last > usual * 1.05 and last - usual >= 1),
        })
    out.sort(key=lambda x: -x["per_month"])
    return out


# ── 3. Months that look unusual, and where this one will end ────────────────

def month_outlook(rows: list, today: date, months_back: int = 6) -> dict:
    """This month against the household's usual, category by category.

    "Usual" is the MEDIAN of the previous ``months_back`` whole months, not the
    mean: one month with a wedding in it must not make every later month look
    thrifty. A category is unusual when this month is already past 1.5× its
    usual and at least ₹500 over — percentages alone flag ₹40 against ₹20.

    The forecast scales spending so far by the days left, but only the
    DAY-TO-DAY part: a rent paid on the 1st is not going to be paid thirty
    times. Recurring payments still to come are added once each.
    """
    start = today.replace(day=1)
    days_in = ((start + timedelta(days=32)).replace(day=1) - start).days
    elapsed = today.day
    months: list[tuple[date, date]] = []
    m_end = start
    for _ in range(months_back):
        m_start = (m_end - timedelta(days=1)).replace(day=1)
        months.append((m_start, m_end))
        m_end = m_start

    this: Counter = Counter()
    past: dict[str, list[float]] = defaultdict(lambda: [0.0] * months_back)
    has_month = [False] * months_back
    for r in rows:
        if (_get(r, "kind") or "expense") != "expense":
            continue
        d = _day(_get(r, "txn_date"))
        if not d:
            continue
        cat = _get(r, "category") or "Others"
        amt = float(_get(r, "amount") or 0)
        if start <= d <= today:
            this[cat] += amt
        for i, (a, b) in enumerate(months):
            if a <= d < b:
                past[cat][i] += amt
                has_month[i] = True
    known = [i for i in range(months_back) if has_month[i]]

    rec = recurring(rows, today)
    fixed_cats = {x["category"] for x in rec if x["every"] in ("monthly", "quarterly", "yearly")}
    # A monthly payment not yet made this month, due before it ends. One
    # already paid this month is in `this` and is not due again.
    month_end = start + timedelta(days=days_in)
    still_due = sum(x["amount"] for x in rec
                    if x["every"] == "monthly" and _day(x["last_paid"]) < start
                    and today < _day(x["next_due"]) < month_end)
    fixed_so_far = sum(v for c, v in this.items() if c in fixed_cats)
    flexible = sum(this.values()) - fixed_so_far
    forecast = (fixed_so_far + still_due
                + (flexible * days_in / elapsed if elapsed else flexible))

    cats = []
    for cat in set(this) | set(past):
        usual = median([past[cat][i] for i in known]) if known else 0.0
        now = this.get(cat, 0.0)
        cats.append({"category": cat, "so_far": round(now, 2), "usual": round(usual, 2),
                     "unusual": bool(len(known) >= 2 and now > usual * 1.5 and now - usual >= 500)})
    cats.sort(key=lambda c: -c["so_far"])
    usual_total = median([sum(past[c][i] for c in past) for i in known]) if known else 0.0
    return {
        "month": start.isoformat()[:7], "spent": round(sum(this.values()), 2),
        "forecast": round(forecast, 2), "usual": round(usual_total, 2),
        "months_compared": len(known), "categories": cats,
        "unusual": [c for c in cats if c["unusual"]],
    }
