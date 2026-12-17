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


def _due_after(bill: date, due_day: int) -> date:
    """The pay-by date of the bill made on ``bill``: this month when the due
    day comes after it, otherwise next month. Both clamp to the month's last
    day, so a due day of 31 is 30 April and 28 or 29 February."""
    due = _on_day(bill.year, bill.month, due_day)
    return due if due > bill else _add_month(due, due_day)


def _prev_month(d: date, day: int) -> date:
    y, m = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
    return _on_day(y, m, day)


def card_cycle(bill_day: int, due_day: int, today: date,
               payments: list[tuple[str | None, date | None]] = (),
               edits: dict[str, dict] | None = None) -> dict:
    """Where one card stands on ``today``, on the real calendar.

    - ``last_bill``: the newest statement on or before today, and ``pay_by``
      its due date. ``paid`` is whether that bill has been marked paid: a
      payment dated on or after the bill date, or (for a row with no date)
      one filed under the bill's month. Older rows were filed under the month
      they were PAID in, which for a bill due next month is the wrong month,
      so the date wins.
    - ``next_bill``: the first statement after today; ``next_due`` is what is
      due next — this bill's pay-by while unpaid, the next bill's once paid.
    - ``today``: a purchase made today lands on ``bill`` (today itself counts
      when today is the bill date) and is due ``due``. ``to_bill`` + ``to_pay``
      = ``free_days``, each counted in real days, so a February or 30-day
      month really does give fewer.
    """
    bill_day, due_day = int(bill_day), int(due_day)
    edits = edits or {}

    # Every bill is the automatic one unless the owner changed its dates
    # (``edits``: 'YYYY-MM' of the automatic statement -> stmt/from/to/due).
    def key(n: date) -> str:
        return f"{n.year:04d}-{n.month:02d}"

    def ed(n: date, k: str):
        return (edits.get(key(n)) or {}).get(k)

    def stmt(n: date) -> date:
        return ed(n, "stmt") or n

    def due_of(n: date) -> date:
        return ed(n, "due") or _due_after(stmt(n), due_day)

    cur = _on_day(today.year, today.month, bill_day)
    nat = [_prev_month(_prev_month(cur, bill_day), bill_day), _prev_month(cur, bill_day),
           cur, _add_month(cur, bill_day), _add_month(_add_month(cur, bill_day), bill_day)]
    li = max(i for i in range(len(nat) - 1) if stmt(nat[i]) <= today)
    ln, nn = nat[li], nat[li + 1]
    tn = next(n for n in nat if stmt(n) >= today)

    last = stmt(ln)
    pay_by = due_of(ln)
    period = key(ln)
    paid = any((pd is not None and pd >= last) or (pd is None and per == period)
               for per, pd in payments)
    nxt = stmt(nn)
    t_bill, t_due = stmt(tn), due_of(tn)
    # The billing period the last statement covers, as a statement prints it:
    # the day after the previous statement through the statement date, both
    # days included (13 Nov – 12 Dec = 30 days; 31 Jan – 28 Feb = 29).
    p_to = ed(ln, "to") or last
    p_from = ed(ln, "from") or stmt(_prev_month(ln, bill_day)) + timedelta(days=1)
    # The cycle running now: purchases from the day after the last period
    # go on the next statement.
    o_from = p_to + timedelta(days=1)
    n_due = due_of(nn)
    return {
        "edited": key(ln) in edits,
        "period_from": p_from, "period_to": p_to, "cycle_days": (p_to - p_from).days + 1,
        # Statement to due date. RBI asks issuers for at least 15 days; 18–25 is usual.
        "grace_days": (pay_by - last).days,
        "open_from": o_from, "open_to": nxt, "open_days": (nxt - o_from).days + 1,
        "open_done": (today - last).days, "open_left": (nxt - today).days,
        # Interest-free days a purchase in the running cycle can get: the most
        # on its first day, the fewest on the statement date itself.
        "free_max": (n_due - o_from).days, "free_min": (n_due - nxt).days,
        "last_bill": last, "pay_by": pay_by, "period": period, "paid": paid,
        "days_left": (pay_by - today).days,
        "next_bill": nxt, "next_due": n_due if paid else pay_by,
        "today": {"bill": t_bill, "due": t_due, "to_bill": (t_bill - today).days,
                  "to_pay": (t_due - t_bill).days, "free_days": (t_due - today).days},
    }


def best_today(cards: list[dict], today: date, horizon: int = 40) -> dict | None:
    """The card to spend on today, and from when another card is better.

    ``cards``: dicts with id, bank, bill_day, due_day. Returns the winner's id
    and its free days, plus ``until``/``then_id``/``then_days`` when a different
    card takes over within ``horizon`` days. Ties keep the earlier card.
    """
    def top(day):
        best = None
        for c in cards:
            f = card_cycle(c["bill_day"], c["due_day"], day)["today"]["free_days"]
            if best is None or f > best[1]:
                best = (c["id"], f)
        return best
    if not cards:
        return None
    win = top(today)
    out = {"id": win[0], "free_days": win[1], "until": None, "then_id": None, "then_days": None}
    for i in range(1, horizon + 1):
        day = today + timedelta(days=i)
        t = top(day)
        if t[0] != win[0]:
            out.update(until=day, then_id=t[0], then_days=t[1])
            break
    return out


def card_alert_slots(cycle: dict, today: date) -> list[tuple[str, int, str]]:
    """The card alerts due today as (slot, hour, message).

    The bill date itself; then, while the bill is unpaid, 3 days and 1 day
    before the due date, the due date at 9 and again at 7 pm, and every
    morning once it is late. Marking it paid ends them for that bill.
    """
    out = []
    if cycle["last_bill"] == today:
        out.append(("bill", 9, f"Bill generated today. Pay by {_fmt(cycle['pay_by'])}."))
    if cycle["paid"]:
        return out
    left = cycle["days_left"]
    if left == 3:
        out.append(("d3", 9, f"Bill due in 3 days, on {_fmt(cycle['pay_by'])}."))
    elif left == 1:
        out.append(("d1", 9, "Bill due tomorrow."))
    elif left == 0:
        out.append(("d0", 9, "Bill due today."))
        out.append(("d0pm", 19, "Bill due today and not marked paid yet."))
    elif left < 0:
        out.append(("late", 9, f"Bill is {-left} day{'s' if left != -1 else ''} late. Pay it today."))
    return out


#: Days from statement to payment due on a typical Indian card (18–22 is usual).
GRACE_DAYS = 20


def statement_day_for(due_day: int) -> int:
    """The statement day a card due on ``due_day`` most likely has: GRACE_DAYS
    earlier, wrapping into the previous month (due 5th → statement 16th)."""
    d = int(due_day) - GRACE_DAYS
    return d if d >= 1 else d + 30 if d + 30 <= 28 else 28


def card_days(billing_day, due_date) -> tuple[int, int | None]:
    """(payment due day, statement/bill day or None) for a card.

    The bill day and the due day are different days — the statement is made
    on one and must be paid about twenty days later. Reminders, the digest and
    Home's bills used to read ``billing_day`` FIRST as the due day, so a card
    billed on the 5th and due on the 25th was chased on the 5th. The due day
    comes from ``due_date``; ``billing_day`` is only its fallback.

    Older web cards saved one day into both columns; a bill day equal to the
    due day never happens on a real card, so it is reported as unknown.
    """
    due = due_date.day if due_date else (int(billing_day) if billing_day else 1)
    bill = int(billing_day) if billing_day and int(billing_day) != due else None
    return due, bill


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


# ── 6. The credit-card overview (cards screen, phone and web) ───────────────

_MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _fmt(d: date, weekday: bool = False) -> str:
    s = f"{d.day} {_MON[d.month - 1]}"
    return f"{_DAY[d.weekday()]} {s}" if weekday else s


def inr(v: float) -> str:
    """₹48,200 / ₹3,00,000 — Indian digit grouping, no paise."""
    n = int(round(float(v)))
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + "₹" + s


def _bill_before(due: date, bill_day: int) -> date:
    """The statement date whose bill is due on ``due``."""
    b = _on_day(due.year, due.month, bill_day)
    if b >= due:
        y, m = (due.year - 1, 12) if due.month == 1 else (due.year, due.month - 1)
        b = _on_day(y, m, bill_day)
    return b


#: Indian banks ask for about this share of the bill as the minimum due.
MIN_DUE_SHARE = 0.05


def card_overview(cards: list[dict], today: date) -> dict:
    """Everything the cards screen leads with, from what the person entered.

    Each card: id, bank, last4, limit, amount (this bill, may be None),
    bill_day (None when unknown), due_day, paid (this month), next_due (date),
    days_until. Pure — ``today`` is passed in — so every rule has a test.
    """
    def name(c):
        return f"{c.get('bank') or 'Card'}" + (f" ••{c['last4']}" if c.get("last4") else "")

    unpaid = [c for c in cards if not c.get("paid")]
    with_amount = [c for c in cards if c.get("amount")]
    total_limit = sum(float(c["limit"]) for c in cards if c.get("limit"))
    used = sum(float(c["amount"]) for c in with_amount)
    summary = {
        "to_pay": round(sum(float(c["amount"]) for c in unpaid if c.get("amount"))),
        "to_pay_unknown": sum(1 for c in unpaid if not c.get("amount")),
        "paid": len(cards) - len(unpaid),
        "total": len(cards),
        "total_limit": round(total_limit),
        "used_pct": round(used / total_limit * 100) if total_limit and with_amount else None,
        "month": _MON[today.month - 1],
    }

    nxt = []
    for c in sorted(unpaid, key=lambda c: c["days_until"])[:3]:
        due = c["next_due"]
        bill = _bill_before(due, c["bill_day"]) if c.get("bill_day") else None
        nxt.append({"id": c["id"], "name": name(c), "bank": c.get("bank"),
                    "due": due.isoformat(), "due_fmt": _fmt(due, True), "days": c["days_until"],
                    "amount": c.get("amount"),
                    "bill_fmt": _fmt(bill) if bill else None})

    last = monthrange(today.year, today.month)[1]
    marks = []
    for c in cards:
        marks.append({"id": c["id"], "bank": c.get("bank"), "kind": "due",
                      "day": min(c["due_day"], last), "paid": bool(c.get("paid"))})
        if c.get("bill_day"):
            marks.append({"id": c["id"], "bank": c.get("bank"), "kind": "bill",
                          "day": min(c["bill_day"], last), "paid": False})

    best = []
    for c in cards:
        bd = c.get("bill_day") or statement_day_for(c["due_day"])
        f = free_days(int(bd), int(c["due_day"]), today)
        later = free_days(int(bd), int(c["due_day"]), date.fromisoformat(f["best_day"]))
        best.append({"id": c["id"], "name": name(c), "bank": c.get("bank"), "days": f["days"],
                     "pay_by": f["due"], "pay_by_fmt": _fmt(date.fromisoformat(f["due"])),
                     "best_day": f["best_day"], "best_day_fmt": _fmt(date.fromisoformat(f["best_day"])),
                     "best_days": later["days"], "estimated": not c.get("bill_day")})
    best.sort(key=lambda b: -b["days"])

    tips: list[dict] = []
    for c in sorted(unpaid, key=lambda c: c["days_until"]):
        d = c["days_until"]
        if d < 0:
            tips.append({"tone": "bad", "title": f"{name(c)} bill is {-d} day{'s' if d != -1 else ''} late",
                         "body": "Pay it today. Late fees go up to ₹1,300, and interest is charged on the whole bill."})
        elif d <= 7:
            safe = c["next_due"] - timedelta(days=2)
            when = "today" if safe <= today else f"by {_fmt(safe, True)}"
            tips.append({"tone": "bad" if d <= 3 else "warn", "title": f"Pay {name(c)} {when}",
                         "body": f"It is due {_fmt(c['next_due'], True)}. A bank transfer can take a working day to reach the card."})
    for b in best:
        c = next(x for x in cards if x["id"] == b["id"])
        if not c.get("bill_day"):
            continue
        wait = (date.fromisoformat(b["best_day"]) - today).days
        if 1 <= wait <= 3 and b["best_days"] - b["days"] >= 10:
            tips.append({"tone": "info", "title": f"Wait until {_fmt(date.fromisoformat(b['best_day']), True)} for big {c.get('bank') or 'card'} purchases",
                         "body": f"Its bill is made the day before. Buy then and you get {b['best_days']} days to pay instead of {b['days']}."})
    for c in sorted(unpaid, key=lambda c: c["days_until"]):
        if c.get("amount") and c["days_until"] >= 0:
            amt = float(c["amount"])
            tips.append({"tone": "good", "title": f"Pay the full {inr(amt)} on {c.get('bank') or 'this card'}",
                         "body": f"Paying only the minimum (about {inr(amt * MIN_DUE_SHARE)}) brings interest of about 3.5% a month on the whole bill, and new purchases lose their interest-free days."})
            break
    high = [c for c in with_amount if c.get("limit") and float(c["amount"]) / float(c["limit"]) > 0.30]
    if high:
        c = max(high, key=lambda c: float(c["amount"]) / float(c["limit"]))
        pct = round(float(c["amount"]) / float(c["limit"]) * 100)
        tips.append({"tone": "warn", "title": f"{c.get('bank') or 'A card'} is {pct}% used",
                     "body": "Try to keep each card under 30% used on its bill date. It helps your credit score."})
    elif summary["used_pct"] is not None:
        tips.append({"tone": "good", "title": f"Your cards are {summary['used_pct']}% used",
                     "body": "Under 30% is good for your credit score. Paying before the bill date keeps it low."})
    missing = [c for c in cards if not c.get("bill_day")]
    if missing:
        tips.append({"tone": "info", "title": f"Add the bill date for {name(missing[0])}",
                     "body": "It's on your statement as \"Statement date\". It makes the best-card advice exact."})

    return {"summary": summary, "next": nxt,
            "month": {"days": last, "today": today.day, "label": f"{_MON[today.month - 1]} {today.year}", "marks": marks},
            "best": best, "tips": tips[:4]}
