"""Bill and reminder alerts: what they say, what is live, and the email.

One place for the words, so the phone's push, the bell, the Alerts page and
the email all say the same thing about the same bill (design "2A action
cards", 22 Dec 2026). The old texts were "Bill due today." under a title of
just the card's name, and "Due now — 9:00 AM" under a reminder's: true, and
no help deciding anything. Each now names the card, the amount when it is
known, and the date.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from datetime import date, datetime, timedelta

from .money import inr, _fmt

#: How the four states are drawn everywhere (web, phone and email agree).
TONES = {
    "late": ("#DC2626", "#FEE2E2", "#B91C1C"),
    "today": ("#D97706", "#FEF3C7", "#B45309"),
    "soon": ("#2563EB", "#DBEAFE", "#1D4ED8"),
    "remind": ("#7C3AED", "#EDE9FE", "#6D28D9"),
}

#: Cards due within this many days are listed under "Coming up".
UPCOMING_DAYS = 21


def card_name(c) -> str:
    return (c.bank or "Card") + (f" ••{c.last4}" if c.last4 else "")


def _amount(c) -> float:
    try:
        return float(c.statement_amount or 0)
    except (TypeError, ValueError):
        return 0.0


def card_status(days_left: int) -> tuple[str, str]:
    """(tone, words) for a bill that is not paid."""
    if days_left < 0:
        n = -days_left
        return "late", f"{n} day{'s' if n != 1 else ''} late"
    if days_left == 0:
        return "today", "Due today"
    if days_left == 1:
        return "today", "Due tomorrow"
    return "soon", f"In {days_left} days"


def card_text(slot: str, name: str, amount: float, pay_by: date, days_left: int) -> tuple[str, str]:
    """The push / bell title and body for one card alert slot."""
    amt = inr(amount) if amount > 0 else ""
    when = _fmt(pay_by)
    if slot == "bill":
        return (f"{name} bill is ready",
                f"{amt + ' to pay' if amt else 'Pay'} by {when} · {max(days_left, 0)} days left")
    if slot == "d3":
        return f"{name} is due in 3 days", f"{amt + ' to pay' if amt else 'Pay'} by {when}"
    if slot == "d1":
        return f"{name} is due tomorrow", f"{amt + ' to pay' if amt else 'Pay'} by {when}"
    if slot == "d0":
        return f"{name} is due today", f"{amt + ' to pay' if amt else 'Pay it'} by tonight"
    if slot == "d0pm":
        return f"{name} is still unpaid", "Due today. Mark it paid once it is paid."
    if slot == "late":
        n = -days_left
        return (f"{name} is {n} day{'s' if n != 1 else ''} late",
                f"{amt + ' still to pay' if amt else 'Still not paid'}. Pay it today.")
    return name, f"Pay by {when}"


_REPEAT = {"daily": "every day", "weekly": "every week", "monthly": "every month",
           "yearly": "every year"}


def reminder_body(when: str, recurrence: str | None) -> str:
    rep = _REPEAT.get((recurrence or "").lower())
    return f"Reminder · {when}" + (f" · repeats {rep}" if rep else "")


# --------------------------------------------------------------- live list

def live(db, user_id: int, now: datetime) -> dict:
    """What needs doing now and what is coming, worked out fresh — not read
    back from old notifications, so a bill paid a minute ago is simply gone."""
    from .digest import pretty_time
    from .models import CreditCard, Reminder
    from .routers.cards import cycle_for

    today = now.date()
    needs, upcoming = [], []
    week_total, late, due = 0.0, 0, 0
    for c in db.query(CreditCard).filter(CreditCard.user_id == user_id).all():
        try:
            cy = cycle_for(c, db, today)
        except Exception:
            continue                                   # a card with no dates yet
        if cy["paid"]:
            continue
        left = int(cy["days_left"])
        if left > UPCOMING_DAYS:
            continue
        tone, words = card_status(left)
        amt = _amount(c)
        item = {
            "type": "card", "id": c.id, "tone": tone, "status": words,
            "title": card_name(c), "amount": amt or None,
            "body": " · ".join(x for x in [
                inr(amt) if amt else "",
                f"was due {_fmt(cy['pay_by'])}" if left < 0 else f"pay by {_fmt(cy['pay_by'])}",
            ] if x),
            "pay_by": cy["pay_by"].isoformat(), "url": "/cards",
        }
        if left <= 3:
            needs.append(item)
            late += left < 0
            due += left >= 0
        else:
            upcoming.append(item)
        if left <= 7:
            week_total += amt

    minute = now.strftime("%H:%M")
    soon = today + timedelta(days=7)
    for r in (db.query(Reminder)
              .filter(Reminder.user_id == user_id, Reminder.is_done == 0,
                      Reminder.due_date.isnot(None), Reminder.due_date <= soon).all()):
        d = r.due_date
        if isinstance(d, datetime):
            d = d.date()
        when = pretty_time(r.due_time) if r.due_time else "any time"
        rang = d < today or (d == today and (not r.due_time or r.due_time <= minute))
        item = {
            "type": "reminder", "id": r.id, "tone": "remind",
            "status": "Overdue" if d < today else ("Now" if rang else _day_word(d, today)),
            "title": r.title or "Reminder",
            "body": reminder_body(when if d == today else f"{_fmt(d)}, {when}", r.recurrence),
            "can_snooze": (r.recurrence or "none") == "none",
            "url": "/reminders",
        }
        (needs if rang else upcoming).append(item)

    order = {"late": 0, "today": 1, "remind": 2, "soon": 3}
    needs.sort(key=lambda x: (order[x["tone"]], x.get("pay_by") or ""))
    upcoming.sort(key=lambda x: (x.get("pay_by") or "", x["title"]))
    return {"needs": needs, "upcoming": upcoming, "week_total": week_total,
            "late": late, "due": due}


def _day_word(d: date, today: date) -> str:
    n = (d - today).days
    return "Today" if n == 0 else "Tomorrow" if n == 1 else f"In {n} days"


# --------------------------------------------------- the email's paid link

#: An "I've paid it" link in an email works for this long.
PAID_LINK_DAYS = 10


def _key() -> bytes:
    from .config import settings
    return hashlib.sha256(("card-paid:" + settings.jwt_secret).encode()).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign_paid(card_id: int, user_id: int, period: str, now: float | None = None) -> str:
    """A token for ONE card, ONE bill, ONE person, that expires. Forwarding the
    email can mark that one bill paid and nothing else."""
    body = json.dumps({"c": card_id, "u": user_id, "p": period,
                       "e": int((now or time.time()) + PAID_LINK_DAYS * 86400)},
                      separators=(",", ":")).encode()
    sig = hmac.new(_key(), body, hashlib.sha256).digest()
    return _b64(body) + "." + _b64(sig)


def verify_paid(token: str, now: float | None = None) -> dict | None:
    try:
        b, s = (token or "").split(".", 1)
        body = _unb64(b)
        if not hmac.compare_digest(hmac.new(_key(), body, hashlib.sha256).digest(), _unb64(s)):
            return None
        d = json.loads(body)
        if int(d["e"]) < (now or time.time()):
            return None
        return {"card_id": int(d["c"]), "user_id": int(d["u"]), "period": str(d["p"])}
    except Exception:
        return None


# --------------------------------------------------------------- the email

def _e(s) -> str:
    import html
    return html.escape(str(s or ""), quote=True)


def email_html(*, app: str, chip: str, tone: str, date_line: str, kicker: str,
               headline: str, sub: str, facts: list[tuple[str, str]],
               buttons: list[tuple[str, str, bool]], also: list[tuple[str, str]],
               footer: str) -> str:
    """The alert email, as drawn on the design canvas. Tables and inline
    styles only, because mail clients strip everything else."""
    solid, soft, ink = TONES[tone]
    facts_html = "".join(
        f'<td style="padding:12px 14px;border-left:{"0" if i == 0 else "1px solid #E5E7EB"}">'
        f'<div style="font-size:11.5px;color:#4B5563;font-weight:600">{_e(k)}</div>'
        f'<div style="font-size:14px;font-weight:700;color:#111827;margin-top:3px">{_e(v)}</div></td>'
        for i, (k, v) in enumerate(facts))
    btn_html = "".join(
        f'<a href="{_e(url)}" style="display:inline-block;margin:0 8px 8px 0;text-decoration:none;'
        f'font-size:14px;font-weight:700;border-radius:10px;padding:12px 18px;'
        f'{"background:#2549E0;color:#ffffff" if primary else "background:#EEF2FF;color:#1D4ED8"}">{_e(label)}</a>'
        for label, url, primary in buttons)
    also_html = ""
    if also:
        rows = "".join(
            f'<tr><td style="padding:4px 0;font-size:13px;color:#111827">{_e(a)}</td>'
            f'<td align="right" style="padding:4px 0;font-size:13px;font-weight:700;color:#111827">{_e(b)}</td></tr>'
            for a, b in also)
        also_html = (f'<div style="border-top:1px solid #EEF0F4;margin-top:18px;padding-top:14px">'
                     f'<div style="font-size:13px;font-weight:700;color:#111827;margin-bottom:6px">Also coming up</div>'
                     f'<table width="100%" style="border-collapse:collapse">{rows}</table></div>')
    return f"""<!doctype html><html><body style="margin:0;background:#EEF0F6;font-family:Inter,Segoe UI,Roboto,Arial,sans-serif">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#EEF0F6;padding:24px 12px"><tr><td align="center">
<table width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:16px;overflow:hidden">
<tr><td style="background:#1D2B6B;padding:16px 22px;color:#ffffff;font-size:17px;font-weight:800">{_e(app)}
<span style="float:right;color:#C7D0EA;font-size:12.5px;font-weight:600;line-height:24px">{_e(kicker)}</span></td></tr>
<tr><td style="padding:22px">
<div><span style="font-size:12px;font-weight:800;color:{ink};background:{soft};border-radius:99px;padding:3px 10px">{_e(chip)}</span>
<span style="font-size:12.5px;color:#4B5563;margin-left:8px">{_e(date_line)}</span></div>
<div style="font-size:30px;font-weight:800;color:#111827;margin-top:14px;letter-spacing:-.5px">{_e(headline)}</div>
<div style="font-size:14px;color:#374151;margin-top:4px">{_e(sub)}</div>
{f'<table width="100%" cellpadding="0" cellspacing="0" style="border:1px solid #E5E7EB;border-radius:12px;margin-top:16px;border-collapse:separate"><tr>{facts_html}</tr></table>' if facts else ''}
<div style="margin-top:18px">{btn_html}</div>
{also_html}
</td></tr></table>
<div style="max-width:560px;font-size:11.5px;color:#4B5563;line-height:1.5;padding:14px 20px 0">{_e(footer)}</div>
</td></tr></table></body></html>"""
