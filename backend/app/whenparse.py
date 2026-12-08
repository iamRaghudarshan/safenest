"""Read a date, a time and a repeat out of what somebody typed.

"Pay rent every 5th", "call bank tomorrow 4pm", "car service next friday",
"renew passport on 12 March", "medicine every day 9am". The words that set the
date are taken out and the rest is the title.

Pure: ``today`` is passed in. English only, and deliberately conservative —
a word is only read as a date when it can mean nothing else, because a wrong
date filled in silently is worse than none (nobody checks a field they did
not type). "May" is a month only beside a day number; "march" likewise.
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WD = {w: i for i, w in enumerate(WEEKDAYS)}
_WD.update({w[:3]: i for i, w in enumerate(WEEKDAYS)})
_WD.update({"tues": 1, "thur": 3, "thurs": 3})
MONTHS = {m: i + 1 for i, m in enumerate(
    "january february march april may june july august september october november december".split())}
MONTHS.update({m[:3]: n for m, n in list(MONTHS.items())})
MONTHS["sept"] = 9
_PART = {"morning": "09:00", "noon": "12:00", "afternoon": "15:00",
         "evening": "18:00", "tonight": "20:00", "night": "21:00"}


def _add_months(d: date, n: int, day: int | None = None) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(day or d.day, monthrange(y, m)[1]))


def _next_day_of_month(today: date, day: int) -> date:
    d = date(today.year, today.month, min(day, monthrange(today.year, today.month)[1]))
    return d if d >= today else _add_months(d.replace(day=1), 1, day)


def _next_weekday(today: date, wd: int, skip_this_week: bool = False) -> date:
    ahead = (wd - today.weekday()) % 7
    if ahead == 0:
        ahead = 7
    if skip_this_week and ahead < 7 and today.weekday() < wd:
        ahead += 7
    return today + timedelta(days=ahead)


def _clock(h: int, m: int, ampm: str | None) -> str | None:
    if ampm:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if ampm.startswith("p") else 0)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return None
    return f"{h:02d}:{m:02d}"


def parse(text: str, today: date, yearly: bool = True) -> dict:
    """``{"title", "due_date" (ISO or None), "due_time" ("HH:MM" or None),
    "recurrence" ("none"|"daily"|"weekly"|"monthly"|"yearly"),
    "priority" ("high" or None), "found": [the phrases read]}``.

    ``yearly=False`` for to-dos, whose column has no yearly repeat.
    """
    s = " " + re.sub(r"\s+", " ", text or "").strip() + " "
    low = s.lower()
    found: list[str] = []
    due: date | None = None
    clock: str | None = None
    rec = "none"
    prio = None

    def take(m: re.Match) -> None:
        nonlocal s, low
        found.append(s[m.start():m.end()].strip())
        s = s[:m.start()] + " " + s[m.end():]
        low = s.lower()

    # Priority.
    m = re.search(r"\s(urgent|asap|important|!{2,})(?=\s)", low)
    if m:
        prio = "high"
        take(m)

    # Repeats — "every day", "daily", "every monday", "every 5th", "every month".
    m = re.search(r"\s(every ?day|daily|each day)(?=\s)", low)
    if m:
        rec = "daily"
        take(m)
    if rec == "none":
        m = re.search(r"\s(?:every|each) (" + "|".join(sorted(_WD, key=len, reverse=True)) + r")\b", low)
        if m:
            rec, due = "weekly", _next_weekday(today, _WD[m.group(1)]) if \
                _WD[m.group(1)] != today.weekday() else today
            take(m)
    if rec == "none":
        m = re.search(r"\s(?:every|each|on the) (\d{1,2})(?:st|nd|rd|th)?(?: of (?:every|each|the) month)?(?=\s)", low)
        if m and (m.group(0).strip().startswith(("every", "each")) or "month" in m.group(0)) \
                and 1 <= int(m.group(1)) <= 31:
            rec, due = "monthly", _next_day_of_month(today, int(m.group(1)))
            take(m)
    if rec == "none":
        m = re.search(r"\s(every ?week|weekly|each week)(?=\s)", low)
        if m:
            rec = "weekly"
            take(m)
    if rec == "none":
        m = re.search(r"\s(every ?month|monthly|each month)(?=\s)", low)
        if m:
            rec = "monthly"
            take(m)
    if rec == "none" and yearly:
        m = re.search(r"\s(every ?year|yearly|annually|each year)(?=\s)", low)
        if m:
            rec = "yearly"
            take(m)

    # Time — "4pm", "4:30 pm", "at 16:00", "at 9", "morning".
    m = re.search(r"\s(?:at |by |@)?(\d{1,2})(?::|\.)(\d{2}) ?(am|pm|a\.m\.|p\.m\.)?(?=\s)", low)
    if m:
        c = _clock(int(m.group(1)), int(m.group(2)), m.group(3))
        if c:
            clock = c
            take(m)
    if not clock:
        m = re.search(r"\s(?:at |by |@)?(\d{1,2}) ?(am|pm|a\.m\.|p\.m\.)(?=\s)", low)
        if m:
            c = _clock(int(m.group(1)), 0, m.group(2))
            if c:
                clock = c
                take(m)
    if not clock:
        m = re.search(r"\s(?:at|@) (\d{1,2})(?=\s)", low)
        if m and 1 <= int(m.group(1)) <= 12:
            h = int(m.group(1))
            clock = _clock(h + 12 if h < 8 else h, 0, None)   # "at 4" is 4pm
            take(m)
    if not clock:
        m = re.search(r"\s(?:in the |this )?(morning|noon|afternoon|evening|tonight|night)(?=\s)", low)
        if m:
            clock = _PART[m.group(1)]
            if m.group(1) == "tonight" and not due:
                due = today
            take(m)

    # Date.
    if due is None:
        m = re.search(r"\s(?:on |by )?(day after tomorrow|tomorrow|tmrw|tmr|today)(?=\s)", low)
        if m:
            w = m.group(1)
            due = today + timedelta(days=2 if w.startswith("day after") else
                                    0 if w == "today" else 1)
            take(m)
    if due is None:
        m = re.search(r"\s(?:in|after) (\d{1,3}) (day|days|week|weeks|month|months)(?=\s)", low)
        if m:
            n, unit = int(m.group(1)), m.group(2)
            due = (_add_months(today, n) if unit.startswith("month")
                   else today + timedelta(days=n * (7 if unit.startswith("week") else 1)))
            take(m)
    if due is None:
        m = re.search(r"\s(?:on |by )?(next week|next month)(?=\s)", low)
        if m:
            due = (_next_weekday(today, 0) if "week" in m.group(1)
                   else _add_months(today.replace(day=1), 1))
            take(m)
    if due is None:
        names = "|".join(sorted(_WD, key=len, reverse=True))
        m = re.search(r"\s(?:on |by )?(next |this )?(" + names + r")(?=\s)", low)
        if m:
            due = _next_weekday(today, _WD[m.group(2)], skip_this_week=bool(m.group(1) == "next "))
            take(m)
    if due is None:
        mon = "|".join(sorted(MONTHS, key=len, reverse=True))
        m = (re.search(r"\s(?:on |by )?(\d{1,2})(?:st|nd|rd|th)? (?:of )?(" + mon + r")(?: (\d{4}))?(?=\s)", low)
             or re.search(r"\s(?:on |by )?(" + mon + r") (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?(?=\s)", low))
        if m:
            a, b, y = m.group(1), m.group(2), m.group(3)
            day, month = (int(a), MONTHS[b]) if a.isdigit() else (int(b), MONTHS[a])
            year = int(y) if y else today.year
            if 1 <= day <= monthrange(year, month)[1]:
                d = date(year, month, day)
                if not y and d < today:
                    d = date(year + 1, month, min(day, monthrange(year + 1, month)[1]))
                due = d
                take(m)
    if due is None:
        m = re.search(r"\s(?:on |by )?(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?(?=\s)", low)
        if m:
            day, month = int(m.group(1)), int(m.group(2))      # Indian order: day first
            y = m.group(3)
            year = (int(y) + 2000 if y and len(y) == 2 else int(y)) if y else today.year
            if 1 <= month <= 12 and 1 <= day <= monthrange(year, month)[1]:
                d = date(year, month, day)
                if not y and d < today:
                    d = date(year + 1, month, day) if day <= monthrange(year + 1, month)[1] else d
                due = d
                take(m)
    if due is None:
        m = re.search(r"\s(?:on |by )(?:the )?(\d{1,2})(?:st|nd|rd|th)(?=\s)", low)
        if m and 1 <= int(m.group(1)) <= 31:
            due = _next_day_of_month(today, int(m.group(1)))
            take(m)

    # A repeat with no date starts today; a time with no date is today if
    # still ahead, which the client knows better than we do, so leave it.
    if rec != "none" and due is None:
        due = today

    title = re.sub(r"\s+", " ", s).strip(" ,.-")
    title = re.sub(r"\b(on|at|by|for)$", "", title, flags=re.I).strip(" ,.-")
    title = title[:1].upper() + title[1:] if title else (text or "").strip()
    return {"title": title, "due_date": due.isoformat() if due else None,
            "due_time": clock, "recurrence": rec, "priority": prio, "found": found}
