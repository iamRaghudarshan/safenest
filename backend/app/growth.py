"""Growth: more people in, fewer lost on the way, and a way to be paid.

Publisher-side only: every caller sits behind settings.is_publisher, so none of
this runs in a customer's copy. The list is the owner's, of 31 December 2026
(docs/TASKS.md, section F). The Growth page in Administration shows each item
with its numbers and its switches; this file is what those switches turn.

  F1  no waiting       the licence goes out by itself once the email is confirmed
  F2  follow-up        an email to people who got the link and did not download
  F3  videos           how often each one is played
  F6  before it ends   two emails before the free time runs out
  F8  staying up       an email to the owner when the website is down
  F9  the page         overview(), read(), save()

(F7, renewal by itself, is licences.renew and licensing.fetch_renewal.)

EVERY SWITCH THAT CHANGES WHAT A CUSTOMER RECEIVES STARTS OFF. F1 in particular
replaces a rule the owner set on 23 December 2026 ("no trial, I approve each
request by hand"). That rule stands until the owner turns the switch on.

NOTHING HERE ADDS A COLUMN TO AN EXISTING TABLE. What a job did is one row in
growth_events, and the switches are one JSON document, so the live MySQL
database needs no ALTER for any of it (main.py's list is where that is easy to
forget, and a forgotten line there is a 500 on the live site).
"""
from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import re
import time
from datetime import date, datetime, timedelta
from html import escape as _esc
from pathlib import Path

from sqlalchemy import func, or_

from . import ist, mailer, onboarding, weburl
from .config import settings
from .helpers import one_line
from .models import (GrowthCount, GrowthEvent, GrowthSettings, License, LicenceRequest,
                     SiteOutage)

# ------------------------------------------------------------------ settings
#: Every switch and number, with the value it has until the owner changes it.
#: A key that is not here cannot be saved; a saved value of the wrong type is
#: ignored on read. So this dictionary is the whole of what can be set.
DEFAULTS: dict = {
    "no_waiting": {"on": False, "days": 183, "seats": 5, "per_day": 20},
    "followup": {"on": False, "first_days": 2, "second_days": 7},
    # On from the start: the owner asked for the videos to be on the website.
    # The switches are there to take one off again.
    "videos": {"home": True, "guide": True},
    "stores": {"play_url": "", "appstore_url": ""},
    "payment": {"price": 499, "upi_id": "", "payee": "", "link": ""},
    "expiry": {"on": False, "first_days": 14, "second_days": 3},
    "watch": {"alert": False, "minutes": 5},
}

#: (lowest, highest) allowed for every number.
LIMITS = {
    ("no_waiting", "days"): (7, 3650),
    ("no_waiting", "seats"): (1, 50),
    ("no_waiting", "per_day"): (1, 500),
    ("followup", "first_days"): (1, 14),
    ("followup", "second_days"): (2, 30),
    ("payment", "price"): (1, 100000),
    ("expiry", "first_days"): (2, 60),
    ("expiry", "second_days"): (1, 30),
    ("watch", "minutes"): (2, 120),
}

_URLS = {("stores", "play_url"), ("stores", "appstore_url"), ("payment", "link")}
_UPI = re.compile(r"[A-Za-z0-9._-]{2,256}@[A-Za-z][A-Za-z0-9]{1,63}")
_HTTPS = re.compile(r"https://[^\s<>\"']{4,290}")

#: The page a customer pays on by UPI is not built yet (F5). Until it is, the
#: only way to pay that an email can link to is a payment link.
PAY_PAGE_READY = False


def _merged(raw) -> dict:
    out = copy.deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for sec, vals in raw.items():
            if sec in out and isinstance(vals, dict):
                for k, v in vals.items():
                    # type() and not isinstance(): True is an int to Python,
                    # and a switch saved into a number must not be read as 1.
                    if k in out[sec] and type(v) is type(out[sec][k]):
                        out[sec][k] = v
    return out


def read(db) -> dict:
    """Every setting, with DEFAULTS filling in whatever was never saved."""
    row = db.query(GrowthSettings).filter(GrowthSettings.id == 1).first()
    try:
        raw = json.loads(row.data) if row and row.data else {}
    except ValueError:
        raw = {}
    return _merged(raw)


def _clean(sec: str, key: str, value):
    """One value, checked. Raises ValueError with words fit to show the owner."""
    default = DEFAULTS[sec][key]
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise ValueError(f"{sec}.{key} must be on or off.")
        return value
    if isinstance(default, int):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{sec}.{key} must be a whole number.")
        low, high = LIMITS[(sec, key)]
        if not low <= value <= high:
            raise ValueError(f"{sec}.{key} must be between {low} and {high}.")
        return value
    text = one_line(value)
    if (sec, key) in _URLS:
        if text and not _HTTPS.fullmatch(text):
            raise ValueError("A link must start with https:// and have no spaces.")
        return text
    if (sec, key) == ("payment", "upi_id"):
        if text and not _UPI.fullmatch(text):
            raise ValueError("That does not look like a UPI ID. It looks like name@bank.")
        return text
    return text[:60]


def pay_ready(cfg: dict) -> bool:
    """Is there a way to pay that an email can link to today?"""
    pay = cfg["payment"]
    return bool(pay["link"]) or (PAY_PAGE_READY and bool(pay["upi_id"]))


def save(db, patch, user_id: int | None = None) -> dict:
    """Apply `patch` ({section: {key: value}}) and return every setting.

    Raises ValueError on anything that is not allowed; nothing is saved then.
    """
    if not isinstance(patch, dict) or not patch:
        raise ValueError("Nothing to save.")
    cfg = read(db)
    for sec, vals in patch.items():
        if sec not in DEFAULTS or not isinstance(vals, dict):
            raise ValueError(f"Unknown setting: {sec}.")
        for key, value in vals.items():
            if key not in DEFAULTS[sec]:
                raise ValueError(f"Unknown setting: {sec}.{key}.")
            cfg[sec][key] = _clean(sec, key, value)
    if cfg["followup"]["second_days"] <= cfg["followup"]["first_days"]:
        raise ValueError("The second follow-up must come after the first.")
    if cfg["expiry"]["first_days"] <= cfg["expiry"]["second_days"]:
        raise ValueError("The first reminder must come before the last one.")
    if cfg["expiry"]["on"] and not pay_ready(cfg):
        raise ValueError("Add a way to pay first. The reminder emails have a "
                         "button to pay, and it needs somewhere to go.")
    row = db.query(GrowthSettings).filter(GrowthSettings.id == 1).first()
    if not row:
        row = GrowthSettings(id=1)
        db.add(row)
    row.data = json.dumps(cfg, sort_keys=True)
    row.updated_at = ist.now()
    row.updated_by = user_id
    db.commit()
    return cfg


# ------------------------------------------------------ events and counters
def note(db, kind: str, ref, text: str = "", at: datetime | None = None) -> GrowthEvent:
    """Write down that something was done, so it is not done twice."""
    ev = GrowthEvent(kind=kind[:24], ref=str(ref)[:64], at=at or ist.now(),
                     note=(text or "")[:200])
    db.add(ev)
    db.commit()
    return ev


def noted(db, kind: str, ref) -> GrowthEvent | None:
    """The latest such event for `ref`, or None."""
    return (db.query(GrowthEvent)
            .filter(GrowthEvent.kind == kind, GrowthEvent.ref == str(ref))
            .order_by(GrowthEvent.id.desc()).first())


def times(db, kind: str, ref) -> int:
    """How many such events `ref` has had, ever."""
    return int(db.query(func.count(GrowthEvent.id))
               .filter(GrowthEvent.kind == kind, GrowthEvent.ref == str(ref)).scalar() or 0)


def how_many(db, kind: str, since: datetime | None = None) -> int:
    q = db.query(func.count(GrowthEvent.id)).filter(GrowthEvent.kind == kind)
    if since is not None:
        q = q.filter(GrowthEvent.at >= since)
    return int(q.scalar() or 0)


def bump(db, kind: str, now: datetime | None = None) -> None:
    """Add one to today's number for `kind`."""
    day = (now or ist.now()).date().isoformat()
    row = (db.query(GrowthCount)
           .filter(GrowthCount.kind == kind, GrowthCount.day == day).first())
    if row:
        row.n = int(row.n or 0) + 1
    else:
        db.add(GrowthCount(kind=kind[:24], day=day, n=1))
    db.commit()


def counted(db, kind: str, days: int | None = None, now: datetime | None = None) -> int:
    q = db.query(func.coalesce(func.sum(GrowthCount.n), 0)).filter(GrowthCount.kind == kind)
    if days:
        first = ((now or ist.now()).date() - timedelta(days=days - 1)).isoformat()
        q = q.filter(GrowthCount.day >= first)
    return int(q.scalar() or 0)


def _first_name(name: str | None) -> str:
    from .helpers import mail_name
    return mail_name(name)


def _day_words(d: date, now: datetime) -> str:
    """14 July, or 14 July 2028 when that is not this year."""
    return f"{d.day} {d.strftime('%B')}" + ("" if d.year == now.year else f" {d.year}")


def _good_hour(now: datetime) -> bool:
    """Emails to customers go out in the day, not at three in the morning."""
    return 9 <= now.hour < 20


# ------------------------------------------------------------- F3: videos
VIDEO_DIR = Path(__file__).resolve().parents[1] / "storefront" / "video"
#: The name a page sends when a video is played -> the file it is.
VIDEOS = {"advert": "safenest-advert", "how-to": "safenest-how-to"}


def video_ready(key: str) -> bool:
    return (VIDEO_DIR / f"{VIDEOS[key]}.mp4").is_file()


def count_play(db, key: str) -> bool:
    """One press of Play. A number per day, and nothing about who pressed."""
    if key not in VIDEOS:
        return False
    bump(db, f"play:{key}")
    return True


def _guide_page() -> str:
    try:
        return (VIDEO_DIR.parent / "guide.html").read_text(encoding="utf-8")
    except OSError:
        return ""


def guide_has_video(db=None) -> bool:
    """Does the setup guide show the how-to video right now?

    Read from the page itself, so an email never promises a video the page
    does not have. With a session the owner's switch is asked as well: a video
    that is switched off is cut out as the page is served (page_parts).
    """
    if not (f"storefront-video/{VIDEOS['how-to']}" in _guide_page() and video_ready("how-to")):
        return False
    return db is None or bool(read(db)["videos"]["guide"])


def guide_steps() -> int:
    """How many steps the setup guide has right now, counted on the page. The
    videos say "step 1 of 5"; the Growth page shows when the guide disagrees."""
    return len(re.findall(r'<li class="st" id="step-\d+"', _guide_page()))


# The website's two pages have parts that show only sometimes: a video the
# owner can switch off, and the sentences that change with "no waiting". Each
# such part is marked in the page file itself, in one of two ways:
#
#   <!--if:NAME-->shown as the file stands<!--/if:NAME-->
#   <!--else:NAME: kept inside a comment, so hidden as the file stands-->
#
# and the same two with the words swapped (<!--else:NAME-->...<!--/else:NAME-->
# and <!--if:NAME: ...-->). So the file, opened exactly as it is, is one whole
# and true page: the one for every switch as it was on the day the page was
# written. page_parts() turns it into the other one when a switch says so.
# A hidden part cannot hold a comment of its own, and parts do not nest.
_PART_NAME = r"([a-z]+(?:-[a-z]+)*)"                 # video-home, confirm
_PART = re.compile(r"<!--(if|else):" + _PART_NAME + r"-->(.*?)<!--/\1:\2-->", re.S)
_PART_HIDDEN = re.compile(r"<!--(if|else):" + _PART_NAME + r":\s(.*?)-->", re.S)


def page_parts(html: str, flags: dict[str, bool]) -> str:
    """The page with each marked part kept or cut, by the switches in `flags`.

    A part whose name is not in `flags` is left exactly as it was written.
    """
    def shown(m: re.Match) -> str:
        branch, name, inner = m.group(1), m.group(2), m.group(3)
        if name not in flags:
            return m.group(0)
        return inner if (branch == "if") == bool(flags[name]) else ""
    return _PART_HIDDEN.sub(shown, _PART.sub(shown, html))


# --------------------------------------------------------- F1: no waiting
CONFIRM_DAYS = 7
_CONFIRM = b"safenest/confirm-email/v1"


def _sig(label: bytes, msg: str) -> str:
    key = hashlib.sha256(label + b"|" + settings.jwt_secret.encode()).digest()
    mac = hmac.new(key, msg.encode(), hashlib.sha256).digest()[:18]
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def confirm_token(req_id: int, now: float | None = None) -> str:
    """`<request id>.<expiry>.<signature>`: the link in the "confirm" email.

    Signed under its own label, so it can never be mistaken for a download link
    or a sign-in token, or the reverse. It proves one thing: that whoever holds
    it can read the inbox the request named.
    """
    exp = int((now or time.time()) + CONFIRM_DAYS * 86400)
    body = f"{int(req_id)}.{exp}"
    return f"{body}.{_sig(_CONFIRM, body)}"


def confirm_token_state(token: str, now: float | None = None) -> tuple[int | None, bool]:
    """(request id, expired). The id is None for a forged or broken link."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts[:2]):
        return None, False
    rid, exp, sig = parts
    if not hmac.compare_digest(sig.encode("utf-8", "replace"),
                               _sig(_CONFIRM, f"{rid}.{exp}").encode()):
        return None, False
    return int(rid), int(exp) < (now or time.time())


def free_words(days: int) -> str:
    """The length of the free time, as a person says it: 183 -> "6 months"."""
    if days in (365, 366):
        return "1 year"
    months = round(days / 30.44)
    if 1 <= months <= 24 and abs(days - months * 30.44) <= 3:
        return "1 month" if months == 1 else f"{months} months"
    return f"{days} days"


def confirm_email(db, req: LicenceRequest, url: str, cfg: dict | None = None) -> tuple[str, str, str]:
    """(subject, text, html) asking the person to show the address is theirs.

    It goes to an address a stranger typed, so like "we got your request" it
    carries nothing but their own name and one link.
    """
    brand = onboarding._brand(db)
    first = _first_name(req.name)
    free = free_words(int((cfg or read(db))["no_waiting"]["days"]))
    lead = ("Press the button to show this is your email. "
            "Your download link comes in about a minute.")
    offer = f"Free for {free}, with every feature. No card needed."
    last = f"If you did not ask for {brand}, do nothing."
    subject = f"Confirm your email to get {brand}"
    text = (f"Hi {first},\n\n{lead}\n\nConfirm my email:\n{url}\n\n{offer}\n\n{last}\n")
    extra = onboarding._button("Confirm my email", url) + onboarding._note(offer, top=14)
    html = mailer.alert_html(db, title="Confirm your email", intro=f"Hi {first}, {lead[0].lower()}{lead[1:]}",
                             accent=onboarding.BLUE, emoji="📬", extra_html=extra, footer=last)
    return subject, text, html


def auto_issue_block(db, cfg: dict, email: str, now: datetime) -> str:
    """Why this request cannot be given a licence by itself. "" when it can.

    "limit": today's number is used up, so a person looks at the rest.
    "held":  the email already holds a licence. The owner renews that one; a
             second is never made by itself.
    """
    midnight = datetime(now.year, now.month, now.day)
    if how_many(db, "auto_issue", since=midnight) >= int(cfg["no_waiting"]["per_day"]):
        return "limit"
    if onboarding.existing_licence(db, email):
        return "held"
    return ""


def self_served_alert(db, req: LicenceRequest, lic: License, reserved: str,
                      cfg: dict) -> tuple[str, str, str]:
    """(subject, text, html) telling the owner somebody got their copy by
    themselves. For reading only: nothing is needed from the owner."""
    brand = onboarding._brand(db)
    base = weburl.public_url(db).rstrip("/")
    nw = cfg["no_waiting"]
    until = ist.fmt(lic.expires_on, with_time=False) if lic.expires_on else "never ends"
    rows = [("Email", req.email)]
    plat = onboarding.PLATFORM_NAMES.get(req.platform or "", "")
    if plat:
        rows.append(("Computer", plat))
    rows += [("Licence", lic.key_id),
             ("Free until", until),
             ("Sign-ins", str(nw["seats"])),
             ("Web address", reserved or "None yet")]
    subject = f"New customer - {req.name} (no waiting)"
    text = (f"{req.name} <{req.email}> confirmed their email and got {brand} by "
            f"themselves.\n\n"
            + "".join(f"{k}: {v}\n" for k, v in rows)
            + "\nNothing is needed from you.\n"
            + (f"\nSee the licences: {base}/#/licences\n" if base else ""))
    extra = onboarding._button("See the licences", f"{base}/#/licences") if base else ""
    html = mailer.alert_html(
        db, title="New customer",
        intro=f"{req.name} confirmed their email and got {brand} by themselves.",
        rows=rows, accent=onboarding.GREEN, emoji="🎉", extra_html=extra,
        footer="Nothing is needed from you. To approve by hand again, turn off "
               "No waiting on the Growth page.")
    return subject, text, html


def confirm_marks(db, request_ids: list[int]) -> dict[int, str]:
    """request id -> "sent" (asked to confirm) or "done" (confirmed)."""
    if not request_ids:
        return {}
    out: dict[int, str] = {}
    rows = (db.query(GrowthEvent.kind, GrowthEvent.ref)
            .filter(GrowthEvent.kind.in_(("confirm_sent", "confirmed")),
                    GrowthEvent.ref.in_([str(i) for i in request_ids])).all())
    for kind, ref in rows:
        rid = int(ref)
        if kind == "confirmed":
            out[rid] = "done"
        else:
            out.setdefault(rid, "sent")
    return out


# ----------------------------------------------------------- F2: follow-up
#: The link in the first email works this long. After it, a reminder to press
#: that link would be a reminder to press a dead one.
FOLLOWUP_WINDOW = timedelta(days=30)
#: No reminder within a day of any download email: the owner pressing "Send
#: again" this morning must not be followed by a machine in the afternoon.
QUIET_AFTER_LINK = timedelta(hours=24)
PER_PASS = 20                      # a wrong rule must not email everybody at once
FOLLOWUP_EVERY_SECONDS = 3600
EXPIRY_EVERY_SECONDS = 3600
_ran = {"followups": 0.0, "expiry": 0.0, "site": 0.0}


def due_followups(licences: list[License], sent: dict[str, dict[int, datetime]],
                  now: datetime, first_days: int = 2,
                  second_days: int = 7) -> list[tuple[License, int]]:
    """(licence, 1 or 2) for everyone who got the link and has not downloaded.

    Pure, so every rule has a test: never to a copy that was downloaded or
    opened, never for a licence that is withdrawn, suspended or past its date,
    never more than twice, and never to somebody approved more than a month
    ago (their link has expired). `sent` maps key id -> {1: when, 2: when}.
    """
    out = []
    for lic in licences:
        if lic.revoked_at or lic.suspended_at or not lic.link_sent_at or not lic.created_at:
            continue
        if lic.expires_on and lic.expires_on < now.date():
            continue
        if lic.downloaded_at or (lic.checkins or 0) > 0 or lic.machine_id:
            continue
        age = now - lic.created_at
        if age > FOLLOWUP_WINDOW or now - lic.link_sent_at < QUIET_AFTER_LINK:
            continue
        got = sent.get(lic.key_id) or {}
        if 2 in got:
            continue
        if 1 not in got:
            if age >= timedelta(days=first_days):
                out.append((lic, 1))
        elif (age >= timedelta(days=second_days)
              and now - got[1] >= timedelta(days=max(1, second_days - first_days))):
            out.append((lic, 2))
    return out


def followup_email(db, lic: License, links: dict[str, str], which: int) -> tuple[str, str, str]:
    """(subject, text, html): "your copy is waiting", with a fresh link."""
    brand = onboarding._brand(db)
    base = weburl.public_url(db).rstrip("/")
    first = _first_name(lic.name)
    plats = list(links)
    mine = plats[0]
    name_of = lambda p: onboarding.PLATFORM_NAMES.get(p, p.title())   # noqa: E731
    lead = "Your copy is ready, but it is not downloaded yet. Setting it up takes about 5 minutes."
    if guide_has_video(db):
        see, see_link = "Want to see it first?", "Watch the 2-minute video."
    else:
        see, see_link = "Want to see the steps first?", "Read the short guide."
    help_line = "Stuck? Reply to this email and we will help."
    last = ("This is our last reminder." if which == 2
            else f"You get this because you asked for {brand}.")
    subject = f"Your {brand} copy is waiting"
    text = (f"Hi {first},\n\n{lead}\n\n"
            f"Download {brand} for {name_of(mine)}:\n{links[mine]}\n"
            + "".join(f"Using {'a Mac' if p == 'mac' else name_of(p)} instead? {links[p]}\n"
                      for p in plats[1:])
            + "This link is only for you. It works for 30 days.\n\n"
            + (f"{see} {see_link} {base}/guide\n\n" if base else "")
            + f"{help_line}\n\n{last}\n")
    extra = onboarding._button(f"Download {brand} for {name_of(mine)}", links[mine])
    extra += onboarding._note("This link is only for you. It works for 30 days.")
    for p in plats[1:]:
        extra += onboarding._link(f"Using {'a Mac' if p == 'mac' else name_of(p)}? "
                                  f"Download for {name_of(p)}", links[p])
    if base:
        extra += ('<div style="margin-top:16px;padding-top:14px;border-top:1px solid #EEF1F6;'
                  f'font-size:13.5px;line-height:1.5;color:#334155">{_esc(see)} '
                  f'<a href="{_esc(base, quote=True)}/guide" style="color:{onboarding.BLUE};'
                  f'font-weight:700;text-decoration:none">{_esc(see_link)}</a></div>')
    extra += ('<div style="margin-top:8px;font-size:13.5px;line-height:1.5;color:#334155">'
              f'{_esc(help_line)}</div>')
    html = mailer.alert_html(db, title=f"Your {brand} copy is waiting",
                             intro=f"Hi {first}, {lead[0].lower()}{lead[1:]}",
                             accent="#5B21B6", emoji="👋", extra_html=extra, footer=last)
    return subject, text, html


def _sent_followups(db, key_ids: list[str]) -> dict[str, dict[int, datetime]]:
    out: dict[str, dict[int, datetime]] = {}
    if not key_ids:
        return out
    rows = (db.query(GrowthEvent)
            .filter(GrowthEvent.kind.in_(("followup1", "followup2")),
                    GrowthEvent.ref.in_(key_ids)).all())
    for ev in rows:
        out.setdefault(ev.ref, {})[int(ev.kind[-1])] = ev.at
    return out


def run_followups(db, now: datetime | None = None, force: bool = False) -> int:
    """Send the follow-ups that are due. Returns how many. From the scheduler,
    paced to once an hour and to daytime."""
    if not force and time.time() - _ran["followups"] < FOLLOWUP_EVERY_SECONDS:
        return 0
    _ran["followups"] = time.time()
    if not settings.is_publisher:
        return 0
    cfg = read(db)["followup"]
    now = now or ist.now()
    if not cfg["on"] or not mailer.is_configured(db) or not (force or _good_hour(now)):
        return 0
    rows = (db.query(License)
            .filter(License.downloaded_at.is_(None), License.revoked_at.is_(None),
                    License.created_at >= now - FOLLOWUP_WINDOW).all())
    due = due_followups(rows, _sent_followups(db, [r.key_id for r in rows]), now,
                        cfg["first_days"], cfg["second_days"])
    sent = 0
    for lic, which in due[:PER_PASS]:
        links = onboarding.personal_links(
            db, lic.key_id, onboarding.platforms_for(onboarding.platform_of(db, lic), db))
        if not links:
            continue                       # nothing is released to download: say nothing
        subject, text, html = followup_email(db, lic, links, which)
        mailer.enqueue(db, lic.email, subject, text, kind="followup", html=html)
        lic.link_sent_at = now
        db.add(GrowthEvent(kind=f"followup{which}", ref=lic.key_id, at=now))
        db.commit()
        sent += 1
    if sent:
        print(f"[growth] follow-up email queued for {sent} customer(s)")
    return sent


def followup_results(db) -> dict:
    """How many reminders went out, to how many people, and how many of those
    downloaded afterwards."""
    first: dict[str, datetime] = {}
    emails = 0
    for ev in (db.query(GrowthEvent)
               .filter(GrowthEvent.kind.in_(("followup1", "followup2"))).all()):
        emails += 1
        if ev.ref not in first or ev.at < first[ev.ref]:
            first[ev.ref] = ev.at
    back = 0
    if first:
        for lic in db.query(License).filter(License.key_id.in_(list(first))).all():
            if lic.downloaded_at and lic.downloaded_at >= first[lic.key_id]:
                back += 1
    return {"sent": emails, "people": len(first), "came_back": back}


# ------------------------------------------------------ F6: before it ends
#: At least this long between the first reminder and the last one, so turning
#: the switch on four days before somebody's date is not two emails in two days.
EXPIRY_GAP = timedelta(days=2)


def due_expiry(licences: list[License], sent: dict[tuple[str, str], dict[int, datetime]],
               now: datetime, first_days: int = 14,
               second_days: int = 3) -> list[tuple[License, int, int]]:
    """(licence, 1 or 2, days left) for every copy whose time is running out.

    Pure. Only a copy somebody opened: a person who never installed it has
    nothing to continue. Never for a licence with no end, and never the same
    reminder twice for the same end date; a renewed licence has a new date, so
    it is reminded again next year. `sent` maps (key id, end date) -> {1, 2}.
    """
    out = []
    today = now.date()
    for lic in licences:
        if lic.revoked_at or lic.suspended_at or not lic.expires_on:
            continue
        if not ((lic.checkins or 0) > 0 or lic.machine_id):
            continue
        left = (lic.expires_on - today).days
        if left < 0 or left > first_days:
            continue
        got = sent.get((lic.key_id, lic.expires_on.isoformat())) or {}
        if left <= second_days:
            if 2 in got or (1 in got and now - got[1] < EXPIRY_GAP):
                continue
            out.append((lic, 2, left))
        elif 1 not in got:
            out.append((lic, 1, left))
    return out


def was_renewed(lic: License) -> bool:
    """Has this licence been extended since it was first given? Then the time
    that is ending is a paid year, not the free months."""
    return bool(lic.created_at and lic.issued_on and lic.issued_on > lic.created_at.date())


def pay_url(db, lic: License, cfg: dict | None = None) -> str:
    """Where the "Continue" button goes for this customer. "" when there is no
    way to pay yet, and then no reminder is sent at all."""
    cfg = cfg or read(db)
    return cfg["payment"]["link"] if pay_ready(cfg) else ""


def expiry_email(db, lic: License, which: int, left: int, url: str, price: int,
                 now: datetime | None = None) -> tuple[str, str, str]:
    """(subject, text, html): "14 days left", then "3 days left"."""
    now = now or ist.now()
    brand = onboarding._brand(db)
    first = _first_name(lic.name)
    day = _day_words(lic.expires_on, now)
    paid = was_renewed(lic)
    what = f"your {brand} year" if paid else "your free time"
    subject = (f"{what[0].upper()}{what[1:]} ends today" if left == 0
               else f"1 day left of {what}" if left == 1
               else f"{left} days left of {what}")
    months = free_words((lic.expires_on - lic.issued_on).days) if lic.issued_on else ""
    if paid:
        ends = f"Your year of {brand} ends on {day}."
    elif which == 1 and months.endswith("months"):
        ends = f"Your {months.split()[0]} free months end on {day}."
    else:
        ends = f"Your free time ends on {day}."
    button = f"Continue for ₹{price}"
    if which == 1:
        cost = (f"To keep {brand}, it is ₹{price} a year. "
                f"That is about ₹{round(price / 12)} a month.")
        safe = ("If you stop, your photos and files stay on your computer. "
                "You can always take all of them out.")
        lines = [f"{ends} {cost}"]
    else:
        safe = "Your photos and files stay safe on your computer."
        lines = [f"{ends} After that the app stops until you start again."]
    text = (f"Hi {first},\n\n{lines[0]}\n\n{button}:\n{url}\n\n{safe}\n")
    extra = onboarding._button(button, url, "#C2410C" if which == 1 else "#B5195F")
    html = mailer.alert_html(db, title=subject, intro=f"Hi {first}, {lines[0][0].lower()}{lines[0][1:]}",
                             accent="#C2410C" if which == 1 else "#B5195F", emoji="⏰",
                             extra_html=extra, footer=safe)
    return subject, text, html


def _sent_expiry(db, licences: list[License]) -> dict[tuple[str, str], dict[int, datetime]]:
    out: dict[tuple[str, str], dict[int, datetime]] = {}
    refs = [f"{l.key_id}|{l.expires_on.isoformat()}" for l in licences if l.expires_on]
    if not refs:
        return out
    rows = (db.query(GrowthEvent)
            .filter(GrowthEvent.kind.in_(("expiry1", "expiry2")),
                    GrowthEvent.ref.in_(refs)).all())
    for ev in rows:
        kid, _, exp = ev.ref.partition("|")
        out.setdefault((kid, exp), {})[int(ev.kind[-1])] = ev.at
    return out


def run_expiry(db, now: datetime | None = None, force: bool = False) -> int:
    """Send the reminders that are due. Returns how many. From the scheduler."""
    if not force and time.time() - _ran["expiry"] < EXPIRY_EVERY_SECONDS:
        return 0
    _ran["expiry"] = time.time()
    if not settings.is_publisher:
        return 0
    cfg = read(db)
    ex = cfg["expiry"]
    now = now or ist.now()
    if (not ex["on"] or not pay_ready(cfg) or not mailer.is_configured(db)
            or not (force or _good_hour(now))):
        return 0
    rows = (db.query(License)
            .filter(License.expires_on.isnot(None), License.revoked_at.is_(None),
                    License.expires_on >= now.date(),
                    License.expires_on <= now.date() + timedelta(days=ex["first_days"])).all())
    due = due_expiry(rows, _sent_expiry(db, rows), now, ex["first_days"], ex["second_days"])
    sent = 0
    for lic, which, left in due[:PER_PASS]:
        url = pay_url(db, lic, cfg)
        if not url:
            continue
        subject, text, html = expiry_email(db, lic, which, left, url,
                                           int(cfg["payment"]["price"]), now)
        mailer.enqueue(db, lic.email, subject, text, kind="expiry", html=html)
        db.add(GrowthEvent(kind=f"expiry{which}", at=now,
                           ref=f"{lic.key_id}|{lic.expires_on.isoformat()}"))
        db.commit()
        sent += 1
    if sent:
        print(f"[growth] before-it-ends email queued for {sent} customer(s)")
    return sent


# ------------------------------------------------------- F8: staying up
#: Never more often than this, however the site flaps.
SITE_ALERT_GAP_SECONDS = 30 * 60


def due_site_alert(outages: list[SiteOutage], alerted: set[int], now: datetime,
                   minutes: int = 5) -> SiteOutage | None:
    """The failure the owner should be emailed about now, if any. Pure.

    One that is still running and has lasted `minutes`. Or one that ended in
    the last hour, lasted that long, and was never mailed: the server was off,
    or the email could not get out while the internet was down.
    """
    long_enough = timedelta(minutes=minutes)
    for o in sorted(outages, key=lambda o: o.started_at, reverse=True):
        if o.id in alerted or not o.started_at:
            continue
        if o.ended_at is None:
            if now - o.started_at >= long_enough:
                return o
        elif now - o.ended_at <= timedelta(hours=1) and o.ended_at - o.started_at >= long_enough:
            return o
    return None


def site_alert_email(db, o: SiteOutage, now: datetime) -> tuple[str, str, str]:
    from . import sitewatch
    row = sitewatch.outage_row(o, now)
    still = o.ended_at is None
    mins = row["minutes"]
    length = f"{mins} minute{'s' if mins != 1 else ''}"
    subject = ("The website is not answering" if still
               else f"The website was down for {length}")
    intro = (f"The website has not answered for {length}." if still
             else f"The website did not answer for {length}. It is answering again now.")
    rows = [("From", row["started_at"] or "")]
    if not still:
        rows.append(("Until", row["ended_at"] or ""))
    rows.append(("What failed", row["what_text"] or row["what"] or ""))
    detail = row["detail"]
    text = (f"{intro}\n\n" + "".join(f"{k}: {v}\n" for k, v in rows)
            + (f"\nThe reason seen: {detail}\n" if detail else ""))
    extra = onboarding._quote(detail) if detail else ""
    html = mailer.alert_html(db, title=subject, intro=intro, rows=rows,
                             accent=onboarding.AMBER, emoji="🚨", extra_html=extra,
                             footer="Sent once for each failure. Turn it off on the Growth page.")
    return subject, text, html


def run_site_alert(db, now: datetime | None = None) -> int:
    """Email the owner about a failure that has lasted long enough. 0 or 1."""
    if not settings.is_publisher or time.time() - _ran["site"] < SITE_ALERT_GAP_SECONDS:
        return 0
    cfg = read(db)["watch"]
    if not cfg["alert"] or not mailer.is_configured(db):
        return 0
    now = now or ist.now()
    recent = (db.query(SiteOutage)
              .filter(or_(SiteOutage.ended_at.is_(None),
                          SiteOutage.ended_at >= now - timedelta(hours=1))).all())
    if not recent:
        return 0
    done = {int(ref) for (ref,) in db.query(GrowthEvent.ref)
            .filter(GrowthEvent.kind == "site_alert",
                    GrowthEvent.ref.in_([str(o.id) for o in recent])).all()}
    o = due_site_alert(recent, done, now, int(cfg["minutes"]))
    if not o:
        return 0
    subject, text, html = site_alert_email(db, o, now)
    if mailer.enqueue_alert(db, subject, text, kind="site-down", html=html) is None:
        return 0
    note(db, "site_alert", o.id, at=now)
    _ran["site"] = time.time()
    return 1


def run_lapsed_addresses(db) -> None:
    """Not a Growth switch: housekeeping that is always on. A licence that ran
    out long ago gives up its web address (routers/licences.py, once a day)."""
    from .routers.licences import release_lapsed_addresses
    release_lapsed_addresses(db)


def run_passes(db) -> None:
    """Every Growth job, one after the other, from the scheduler. A job that
    throws must not stop the ones after it."""
    for name, job in (("site alert", run_site_alert), ("follow-up", run_followups),
                      ("before it ends", run_expiry),
                      ("lapsed addresses", run_lapsed_addresses)):
        try:
            job(db)
        except Exception as exc:
            db.rollback()
            print(f"[growth] {name} pass failed: {exc}")


# ------------------------------------------------------ F9: the Growth page
def funnel(db, now: datetime | None = None, days: int = 30) -> dict:
    """Asked -> got the link -> downloaded -> opened, for the last `days`.

    Each step counts the ones after it too: a copy that was opened was
    certainly downloaded, even if it came from a build nobody counted.
    """
    now = now or ist.now()
    since = now - timedelta(days=days)
    asked = int(db.query(func.count(LicenceRequest.id))
                .filter(LicenceRequest.created_at >= since).scalar() or 0)
    link = down = opened = 0
    for lic in db.query(License).filter(License.created_at >= since).all():
        is_open = bool((lic.checkins or 0) > 0 or lic.machine_id)
        is_down = is_open or bool(lic.downloaded_at)
        opened += is_open
        down += is_down
        link += is_down or bool(lic.link_sent_at)
    return {"days": days, "asked": max(asked, link), "link": link,
            "downloaded": down, "opened": opened}


def renewal_state(db) -> dict:
    """How many copies in the field can fetch a renewal by themselves."""
    from . import updates
    from .routers.licences import RENEWS_BY_ITSELF_FROM
    seen = (db.query(License.last_version)
            .filter(License.revoked_at.is_(None), License.last_version.isnot(None)).all())
    ready = sum(1 for (v,) in seen if not updates.is_newer(RENEWS_BY_ITSELF_FROM, v))
    return {"from_version": RENEWS_BY_ITSELF_FROM, "copies": len(seen), "ready": ready}


def using_now(db, now: datetime, days: int = 14) -> int:
    """Copies that checked in during the last `days`: families really using it."""
    return int(db.query(func.count(License.id))
               .filter(License.revoked_at.is_(None),
                       License.last_seen_at >= now - timedelta(days=days)).scalar() or 0)


def ending_soon(db, now: datetime, days: int = 30) -> int:
    """Licences whose time runs out within `days` (the ones F6 will write to)."""
    today = now.date()
    return int(db.query(func.count(License.id))
               .filter(License.revoked_at.is_(None), License.expires_on.isnot(None),
                       License.expires_on >= today,
                       License.expires_on <= today + timedelta(days=days)).scalar() or 0)


#: The emails the owner can read on the Growth page before turning one on.
SAMPLES = ("confirm", "followup1", "followup2", "expiry1", "expiry2", "site-down")


def sample_email(db, which: str, now: datetime | None = None) -> dict:
    """One of the Growth emails as it would be written today, to a made-up
    person, for the owner to read before turning its switch on.

    Built by the same functions that build the real ones, from the settings as
    they stand, and sent to nobody. KeyError for a name that is not in SAMPLES.
    """
    if which not in SAMPLES:
        raise KeyError(which)
    now = now or ist.now()
    cfg = read(db)
    base = weburl.public_url(db).rstrip("/") or "https://example.com"
    who = {"name": "Priya Sharma", "email": "priya@example.in"}
    if which == "confirm":
        subject, text, html = confirm_email(
            db, LicenceRequest(**who), f"{base}/api/public/confirm/example", cfg)
    elif which.startswith("followup"):
        n = int(which[-1])
        born = now - timedelta(days=cfg["followup"]["first_days" if n == 1 else "second_days"])
        lic = License(key_id="L-EXAMPLE", issued_on=born.date(), created_at=born,
                      expires_on=born.date() + timedelta(days=183), **who)
        links = {p: f"{base}/api/public/my-copy/example/{p}" for p in ("windows", "mac")}
        subject, text, html = followup_email(db, lic, links, n)
    elif which.startswith("expiry"):
        n = int(which[-1])
        left = int(cfg["expiry"]["first_days" if n == 1 else "second_days"])
        ends = now.date() + timedelta(days=left)
        born = datetime.combine(ends - timedelta(days=183), datetime.min.time())
        lic = License(key_id="L-EXAMPLE", issued_on=born.date(), created_at=born,
                      expires_on=ends, **who)
        url = pay_url(db, lic, cfg) or "https://example.com/pay"
        subject, text, html = expiry_email(db, lic, n, left, url, int(cfg["payment"]["price"]), now)
    else:
        down = SiteOutage(started_at=now - timedelta(minutes=int(cfg["watch"]["minutes"])),
                          ended_at=None, what="outside",
                          detail="An example: the public address answered with error 530.")
        subject, text, html = site_alert_email(db, down, now)
    return {"which": which, "subject": subject, "text": text, "html": html}


def overview(db, now: datetime | None = None) -> dict:
    """Everything the Growth page shows: the settings and the numbers."""
    from . import sitewatch
    now = now or ist.now()
    cfg = read(db)
    midnight = datetime(now.year, now.month, now.day)
    month = now - timedelta(days=30)
    pending = (db.query(LicenceRequest.id).filter(LicenceRequest.status == "pending").all())
    marks = confirm_marks(db, [i for (i,) in pending])
    pictures = len(list((VIDEO_DIR.parent / "img").glob("guide-step-*.webp")))
    return {
        "settings": cfg,
        "limits": {f"{s}.{k}": list(v) for (s, k), v in LIMITS.items()},
        "mail_ready": mailer.is_configured(db),
        "funnel": funnel(db, now),
        "using_now": using_now(db, now),
        "no_waiting": {
            "issued_today": how_many(db, "auto_issue", since=midnight),
            "issued_30": how_many(db, "auto_issue", since=month),
            "confirmed_30": how_many(db, "confirmed", since=month),
            "asked_to_confirm_30": how_many(db, "confirm_sent", since=month),
            "waiting_to_confirm": sum(1 for v in marks.values() if v == "sent"),
            "pending": len(pending),
        },
        "followup": followup_results(db),
        "videos": {key: {"ready": video_ready(key), "plays_30": counted(db, f"play:{key}", 30, now),
                         "plays": counted(db, f"play:{key}")} for key in VIDEOS},
        "guide": {"pictures": pictures, "steps": guide_steps(), "video_steps": 5,
                  "has_video": guide_has_video()},
        "payment": {"ready": pay_ready(cfg), "page_ready": PAY_PAGE_READY, "to_check": 0},
        "expiry": {"sent_30": how_many(db, "expiry1", since=month)
                              + how_many(db, "expiry2", since=month),
                   "ending_30": ending_soon(db, now)},
        "renewal": renewal_state(db),
        "watch": sitewatch.summary(db, now),
    }
