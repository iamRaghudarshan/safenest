"""Getting a customer from "asked" to "running", with as little typing as possible.

Publisher-side only: every caller sits behind settings.is_publisher, so none of
this exists in a customer's copy. It moves licences, links and emails, never
anybody's records.

What is here, by the idea in docs/TASKS.md it belongs to:

  E2   approval_defaults(), request_alert()        approve from the alert email
  E3   platform_from_user_agent(), ready_email()   one download button, no key
  E10  progress(), send_ready_email()              who is stuck; send the link again
  E11  mask_email(), address_states(),             a new link from an expired one;
       run_address_alerts()                        "your address is not reachable"

WHY "IS THEIR COMPUTER OFF?" IS ANSWERED BY THE ADDRESS AND NOT BY CHECK-INS
A customer's copy asks about its licence once when it starts and then stays quiet
until the licence is nearly due (main.py, _wait_seconds) -- deliberately, so the
app does not look like it reports on its owner. So `last_seen_at` three days old
describes a healthy copy that has simply been left running. What does say whether
a computer is on is the connection behind its web address, which Cloudflare
reports per tunnel. Only customers who took an address have one, and those are
exactly the people for whom "off" breaks something they can see.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta
from html import escape as _esc
from pathlib import Path

from sqlalchemy import func

from . import bundler, cftunnel, ist, mailer, personal_copy, weburl
from .models import AuditLog, License, LicenceRequest

PLATFORM_NAMES = {bundler.WINDOWS: "Windows", bundler.MAC: "Mac"}

BLUE, GREEN, AMBER, PINK = "#2549E0", "#16A34A", "#B45309", "#A21CAF"


def _brand(db) -> str:
    from .routers.branding import app_name
    return app_name(db)


# ------------------------------------------------------------------ platforms
def platform_from_user_agent(ua: str | None) -> str:
    """"windows", "mac", or "" when the browser is on neither.

    Read on the server because the download page does not say. A phone gives "",
    which means "offer both": somebody asking from a phone is not installing on
    the phone. An iPad in desktop mode calls itself a Mac and cannot be told
    apart here, which is one reason the email always carries the other link too.
    """
    s = (ua or "").lower()
    if not s or any(m in s for m in ("iphone", "ipad", "ipod", "android")):
        return ""
    if "windows nt" in s:
        return bundler.WINDOWS
    if "macintosh" in s or "mac os x" in s:
        return bundler.MAC
    return ""


def live_platforms(db) -> list[str]:
    """Desktop platforms with a released build that is really on disk."""
    from .routers.releases import _current_for
    return [p for p in bundler.TEMPLATES
            if (r := _current_for(p, db)) is not None and r.path and Path(r.path).is_file()]


def platforms_for(choice: str, db) -> list[str]:
    """The platforms to offer a customer: their own first, then the rest."""
    live = live_platforms(db)
    choice = (choice or "").strip().lower()
    if choice in live:
        return [choice] + [p for p in live if p != choice]
    return live


def personal_links(db, kid: str, platforms: list[str]) -> dict[str, str]:
    """A fresh 30-day personal download link per platform, in the order given."""
    base = weburl.public_url(db).rstrip("/")
    tok = personal_copy.make_link_token(kid)
    return {p: f"{base}/api/public/my-copy/{tok}/{p}" for p in platforms}


def request_of(db, lic: License) -> LicenceRequest | None:
    """The download-page request this licence was approved from, if any."""
    return (db.query(LicenceRequest).filter(LicenceRequest.key_id == lic.key_id)
            .order_by(LicenceRequest.id.desc()).first())


def platform_of(db, lic: License) -> str:
    """The computer this customer is on, as far as this server can know."""
    req = request_of(db, lic)
    return ((req.platform if req else "") or lic.download_platform
            or lic.last_platform or "").strip().lower()


# ------------------------------------------------------------- small helpers
def mask_email(email: str | None) -> str:
    """pr•••••@gmail.com: enough to know which inbox to open, not the address.

    Always five dots, so the length of the name is not given away either.
    """
    local, _, domain = (email or "").strip().partition("@")
    if not local or not domain:
        return ""
    return f"{local[:2 if len(local) > 3 else 1]}{'•' * 5}@{domain}"


def days_since(when: datetime | None, now: datetime | None = None) -> int | None:
    if when is None:
        return None
    if not isinstance(when, datetime):          # a plain date
        when = datetime(when.year, when.month, when.day)
    return max(0, ((now or ist.now()) - when).days)


def approval_defaults(db) -> dict:
    """The length and seats chosen at the last approval, to start the next from.

    Read from the audit trail, which has recorded both on every approval since
    the download page existed -- so this is right from the first day, and adds no
    column whose only job would be to remember one click.
    """
    from .routers.licences import MAX_DAYS, MAX_SEATS
    rows = (db.query(AuditLog).filter(AuditLog.action == "licence_issue")
            .order_by(AuditLog.id.desc()).limit(40).all())
    for row in rows:
        try:
            meta = json.loads(row.meta or "{}")
        except ValueError:
            continue
        if not isinstance(meta, dict) or meta.get("via") != "storefront" or "days" not in meta:
            continue
        days, seats = meta.get("days"), meta.get("seats", 1)
        if days is not None and not (isinstance(days, int) and 1 <= days <= MAX_DAYS):
            continue
        if not (isinstance(seats, int) and 0 <= seats <= MAX_SEATS):
            seats = 1
        return {"perpetual": days is None, "days": days or 365, "seats": seats}
    return {"perpetual": False, "days": 365, "seats": 1}


def existing_licence(db, email: str) -> License | None:
    """The live licence this email already holds, which approval would refuse.

    Matched on the inbox, not the spelling (helpers.email_key), so
    "priya.s+2@gmail.com" is seen to be the "priyas@gmail.com" that already
    has a licence. Licences keep the address as typed, so the few on the same
    domain are compared here rather than in SQL."""
    from .helpers import email_key
    e = (email or "").strip().lower()
    if not e:
        return None
    exact = (db.query(License)
             .filter(func.lower(License.email) == e, License.revoked_at.is_(None))
             .order_by(License.id.desc()).first())
    if exact or "@" not in e:
        return exact
    key = email_key(e)
    domain = key.rpartition("@")[2]
    domains = ("gmail.com", "googlemail.com") if domain == "gmail.com" else (domain,)
    from sqlalchemy import or_
    rows = (db.query(License)
            .filter(License.revoked_at.is_(None),
                    or_(*[func.lower(License.email).like(f"%@{d}") for d in domains]))
            .order_by(License.id.desc()).limit(500).all())
    return next((r for r in rows if email_key(r.email) == key), None)


def progress(lic: License, now: datetime | None = None) -> dict:
    """Where this customer is between "approved" and "running".

    Steps: 2 approved, 3 downloaded, 4 opened (1, "asked", belongs to a request
    that has no licence yet). A copy that has checked in or activated counts as
    opened even with no recorded download: it may have come from a build made by
    hand, or from before downloads were counted.
    """
    now = now or ist.now()
    opened = bool((lic.checkins or 0) > 0 or lic.machine_id)
    step = 4 if opened else 3 if lic.downloaded_at else 2
    return {
        "step": step,
        "opened": opened,
        "approved_days": days_since(lic.created_at or lic.issued_on, now),
        "downloaded_days": days_since(lic.downloaded_at, now),
        "downloaded_at": ist.fmt(lic.downloaded_at),
        "download_platform": lic.download_platform,
        "downloads": int(lic.downloads or 0),
        "opened_at": ist.fmt(lic.activated_at, with_time=False),
        "link_sent_at": ist.fmt(lic.link_sent_at),
        "link_sent_days": days_since(lic.link_sent_at, now),
    }


# ----------------------------------------------------------------- email parts
# Inline styles and tables only: mail clients drop <style> and most of them
# ignore flex. Every value that came from a person goes through _esc.
def _button(label: str, url: str, bg: str = BLUE) -> str:
    return ('<table width="100%" cellpadding="0" cellspacing="0" style="margin-top:16px">'
            f'<tr><td align="center" bgcolor="{bg}" style="border-radius:12px">'
            f'<a href="{_esc(url, quote=True)}" style="display:block;padding:14px 18px;'
            'color:#ffffff;font-size:15.5px;font-weight:800;text-decoration:none">'
            f'{_esc(label)}</a></td></tr></table>')


def _note(text: str, top: int = 8) -> str:
    return (f'<div style="margin-top:{top}px;font-size:12.5px;line-height:1.5;'
            f'color:#475569;text-align:center">{_esc(text)}</div>')


def _link(label: str, url: str) -> str:
    return ('<div style="margin-top:10px;text-align:center">'
            f'<a href="{_esc(url, quote=True)}" style="font-size:13.5px;font-weight:700;'
            f'color:{BLUE};text-decoration:none">{_esc(label)}</a></div>')


def _steps(title: str, steps: list[str]) -> str:
    rows = "".join(
        '<tr>'
        '<td width="30" valign="top" style="padding:5px 0">'
        '<div style="width:22px;height:22px;border-radius:11px;background:#DBEAFE;'
        'color:#1D4ED8;font-size:12.5px;font-weight:800;line-height:22px;'
        f'text-align:center">{n}</div></td>'
        '<td style="padding:5px 0;font-size:13.5px;line-height:1.45;color:#334155">'
        f'{_esc(s)}</td></tr>'
        for n, s in enumerate(steps, 1))
    return ('<div style="margin-top:16px;padding-top:14px;border-top:1px solid #EEF1F6">'
            f'<div style="font-size:13.5px;font-weight:700;color:#0F172A">{_esc(title)}</div>'
            f'<table width="100%" cellpadding="0" cellspacing="0" style="margin-top:6px">'
            f'{rows}</table></div>')


def _panel(title: str, lines_html: list[str], *, bg: str, border: str, fg: str) -> str:
    body = "".join(f'<div style="margin-top:6px">{x}</div>' for x in lines_html)
    return (f'<div style="margin-top:16px;background:{bg};border:1px solid {border};'
            f'border-radius:12px;padding:11px 12px;font-size:13.5px;line-height:1.45;'
            f'color:{fg}">'
            + (f'<div style="font-weight:700">{_esc(title)}</div>' if title else "")
            + body + '</div>')


def _quote(text: str) -> str:
    return ('<div style="margin-top:14px;background:#F8FAFC;border:1px solid #E2E8F0;'
            'border-radius:12px;padding:10px 12px;font-size:13.5px;line-height:1.45;'
            f'color:#334155;font-style:italic">&ldquo;{_esc(text)}&rdquo;</div>')


# ------------------------------------------------------- E2: the alert to you
def request_alert(db, req: LicenceRequest) -> tuple[str, str, str]:
    """(subject, text, html) telling the publisher somebody asked for a licence.

    The button OPENS the approve screen; it approves nothing. Mail scanners
    follow every link in a message, so a link that approved by itself would hand
    licences to people the publisher never looked at.
    """
    base = weburl.public_url(db).rstrip("/")
    held = existing_licence(db, req.email)
    plat = PLATFORM_NAMES.get(req.platform or "", "")
    choice = approval_defaults(db)
    usual = ("never expires" if choice["perpetual"]
             else "1 year" if choice["days"] == 365 else f"{choice['days']} days")
    people = ("no limit on people" if choice["seats"] == 0
              else "just them" if choice["seats"] == 1 else f"{choice['seats']} people")
    open_url = f"{base}/#/licences:req-{req.id}" if base else ""
    list_url = f"{base}/#/licences:pending" if base else ""

    subject = f"New licence request - {req.name}"
    text = (f"{req.name} <{req.email}> requested a licence"
            + (f" (platform: {req.platform})" if req.platform else "") + ".\n"
            + (f"\nMessage:\n{req.message}\n" if req.message else "")
            + (f"\nThey already hold licence {held.key_id}. Renew that one instead of "
               f"issuing a second.\n" if held else ""))
    if open_url:
        text += (f"\nApprove {req.name}:\n{open_url}\n"
                 f"This opens the app with {usual}, {people} already picked. Nothing is "
                 f"approved until you press Approve there.\n")
    else:
        text += "\nReview and approve it in the app under Licences.\n"

    rows = [("Email", req.email)]
    if plat:
        rows.append(("Computer", plat))
    rows.append(("Already a customer", f"Yes, {held.key_id}" if held else "No"))
    rows.append(("Asked", ist.fmt(req.created_at) or ""))
    extra = _quote(req.message) if req.message else ""
    if open_url:
        extra += _button(f"Review {req.name}" if held else f"Approve {req.name}", open_url, GREEN)
        extra += _note(f"Opens the app with {usual}, {people} already picked. "
                       "You can change it there before you approve.")
        extra += _link("See all requests", list_url)
    html = mailer.alert_html(
        db, title="New licence request",
        intro=f"{req.name} asked for a licence on your download page.",
        rows=rows, accent=PINK, emoji="🔑", extra_html=extra,
        footer="Nothing is approved until you press Approve inside the app.")
    return subject, text, html


def mac_is_signed(db) -> bool:
    """True when the Mac link gives the copy signed by Apple (app/mac_signed.py).

    That copy holds no licence: the customer pastes the key once, from the
    download page. So wherever an email promises "no key to type", a Mac
    customer must be told the other thing while this is true.
    """
    try:
        from . import mac_signed
        from .routers.releases import _current_for
        rel = _current_for(bundler.MAC, db)
        return bool(rel and mac_signed.disk_image(rel.version))
    except Exception as exc:
        print(f"[onboarding] could not tell if the Mac copy is signed: {exc}")
        return False


# ------------------------------------------ E1: "we got your request" email
def request_received(db, req: LicenceRequest, brand: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html) telling the person who asked that it arrived.

    Sent the moment they press the button, so the wait is not silent. It goes
    to an address a stranger typed, so it carries nothing but their own name:
    no link, none of their message, and nothing about whether that address
    already holds a licence.
    """
    from .helpers import mail_name
    brand = brand or _brand(db)
    first = mail_name(req.name)
    steps = ["We look at your request. This is done by a person, usually within a day.",
             "You get a second email with your own download link.",
             f"Open it on your computer. Your copy of {brand} is already activated: "
             "there is no key to paste."]
    if (req.platform or "").strip().lower() == bundler.MAC and mac_is_signed(db):
        steps[2] = (f"Open it on your Mac. The page gives you {brand} and your licence "
                    "key, which you paste once.")
    subject = f"We got your {brand} request"
    text = (f"Hello {first},\n\n"
            f"We got your request for {brand}. Nothing more is needed from you now.\n\n"
            "What happens next:\n"
            + "".join(f"{n}. {s}\n" for n, s in enumerate(steps, 1))
            + "\nIf you did not ask for this, ignore this email. Nothing was created.\n")
    html = mailer.alert_html(
        db, title="We got your request",
        intro=f"Hello {first}, your request for {brand} has arrived. "
              "Nothing more is needed from you now.",
        rows=[], accent=BLUE, emoji="📬",
        extra_html=_steps("What happens next", steps),
        footer="If you did not ask for this, ignore this email. Nothing was created.")
    return subject, text, html


# --------------------------------------------- E3: "your copy is ready" email
def ready_email(db, *, name: str, links: dict[str, str], reason: str = "approved",
                token: str = "", brand: str | None = None) -> tuple[str, str, str]:
    """(subject, text, html) carrying a customer's download.

    `links` is ordered: the first platform is theirs and gets the button, any
    other is a quieter second link. With a personal link there is NO licence key
    in the email, because the copy it downloads already holds it. The key is
    only included when there is no personal link to give, since the generic
    download is the one thing that still asks for it.
    """
    from .helpers import mail_name
    brand = brand or _brand(db)
    name = mail_name(name, whole=True)
    base = weburl.public_url(db).rstrip("/")
    plats = list(links)
    first = plats[0] if plats else ""
    again = reason != "approved"
    subject = (f"Your {brand} is ready to download" if not again
               else f"Your new {brand} download link" if reason == "expired"
               else f"Your {brand} download link")
    lead = ("Here is your download link again." if again
            else f"Your {brand} licence is approved.")
    inside = ("Your copy already has your licence inside, so there is no key to type."
              if links else "")
    # The signed Mac copy is the same for everybody and holds no licence; its
    # download page shows the key to paste once.
    mac_signed_first = bool(links) and first == bundler.MAC and mac_is_signed(db)
    if mac_signed_first:
        inside = ""

    # ---- plain text
    text = f"Hi {name},\n\n{lead}" + (f" {inside}" if inside else "") + "\n\n"
    if links:
        text += ("1. Download your copy (this link is only for you, and works for "
                 "30 days):\n")
        text += f"   {PLATFORM_NAMES.get(first, first.title())}: {links[first]}\n"
        for p in plats[1:]:
            pname = PLATFORM_NAMES.get(p, p.title())
            text += f"   Using {'a Mac' if p == bundler.MAC else pname} instead? {links[p]}\n"
        text += "\n"
    else:
        text += f"1. Download the app: {base}/get\n\n"
    # A personal Windows download is one Setup.exe (installer.py): there is no
    # folder to unpack, but Windows warns about any program it has not seen
    # before, so the email says what that box is and what to press.
    from . import installer
    setup = first == bundler.WINDOWS and installer.available()
    open_it = ("Open the download. If Windows says \"Windows protected your PC\", "
               "click \"More info\", then \"Run anyway\". Then press Next: it "
               "installs and opens by itself." if setup else
               "Open the download and follow the README inside: one double-click "
               "installs it.")
    choose = "Choose a password in the window that opens."
    if mac_signed_first:
        open_it = (f"Press Download on the page that opens. Open the downloaded file, "
                   f"drag {brand} into Applications, then open it.")
        choose = ("Choose a password in the window that opens. Then paste your licence "
                  "key when it asks: the download page shows it, with a Copy button.")
    text += (f"2. {open_it}\n"
             f"3. {choose}" + ("" if mac_signed_first else " That's it.") + "\n\n"
             f"On your phone: install the {brand} app.\n"
             f"  Android: {base}/api/public/download?platform=android\n"
             "  iPhone: it installs through TestFlight.\n"
             "Then on your computer, click \"Connect my phone\" (Profile, Connect "
             "devices), tap \"Scan QR code\" in the phone app and point it at the "
             "code.\n\n")
    if not links and token:
        text += f"When the app asks for a licence key, use this one:\n{token}\n\n"
    text += "Need help? Just reply to this email.\n\nThank you."

    # ---- html
    extra = ""
    if links:
        extra += _button(f"Download for {PLATFORM_NAMES.get(first, first.title())}",
                         links[first])
        extra += _note("This link is only for you. It works for 30 days.")
        for p in plats[1:]:
            label = ("Using a Mac? Download for Mac" if p == bundler.MAC
                     else f"Using {PLATFORM_NAMES.get(p, p.title())}? Download for "
                          f"{PLATFORM_NAMES.get(p, p.title())}")
            extra += _link(label, links[p])
    else:
        extra += _button(f"Download {brand}", f"{base}/get")
    extra += _steps("Then, on your computer", [
        open_it,
        choose,
    ])
    android = f"{base}/api/public/download?platform=android"
    extra += _panel("On your phone", [
        f'Android: <a href="{_esc(android, quote=True)}" style="color:{BLUE};'
        'font-weight:700;text-decoration:none">get the app</a>',
        "iPhone: it installs through TestFlight.",
        "Then click <b>Connect my phone</b> on your computer (Profile, Connect devices) "
        "and scan the code with the app.",
    ], bg="#F5F8FF", border="#DBE6FB", fg="#334155")
    if not links and token:
        extra += _panel("When the app asks for a licence key, use this one", [
            '<div style="font-family:Consolas,Menlo,monospace;font-size:11px;'
            f'word-break:break-all;color:#0F172A">{_esc(token)}</div>',
        ], bg="#F8FAFC", border="#E2E8F0", fg="#334155")
    html = mailer.alert_html(
        db, title=("Your download link" if again else f"Your {brand} is ready"),
        intro=f"Hi {name}, {lead[0].lower()}{lead[1:]}" + (f" {inside}" if inside else ""),
        accent=GREEN, emoji="✅", extra_html=extra,
        footer="Need help? Just reply to this email.")
    return subject, text, html


def send_ready_email(db, lic: License, *, reason: str = "again") -> dict:
    """Email this customer fresh download links. Returns {"emailed", "links"}.

    Used by approval, by "Send again" on the Licences screen, and by the expired
    link page. Always to the licence's own address, whoever asked.
    """
    links = personal_links(db, lic.key_id, platforms_for(platform_of(db, lic), db))
    if not mailer.is_configured(db):
        return {"emailed": False, "links": links}
    subject, text, html = ready_email(db, name=lic.name, links=links, reason=reason,
                                      token=lic.token or "")
    mailer.enqueue(db, lic.email, subject, text, kind="licence", html=html)
    lic.link_sent_at = ist.now()
    db.commit()
    return {"emailed": True, "links": links}


# ------------------------------------------------- E11: is their address up?
ADDRESS_CACHE_SECONDS = 120
OFF_AFTER = timedelta(hours=48)       # shorter than this is a weekend away
OFF_FORGET = timedelta(days=14)       # longer than this is a copy nobody uses
ALERT_EVERY_SECONDS = 6 * 3600

_addr = {"at": 0.0, "rows": {}}
_addr_lock = threading.Lock()
_alerts_at = 0.0


def _when(value) -> datetime | None:
    """Cloudflare's UTC timestamp as this app's clock (naive IST)."""
    if not value:
        return None
    try:
        return (datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                .astimezone(ist.TZ).replace(tzinfo=None))
    except ValueError:
        return None


def address_states(force: bool = False) -> dict[str, dict]:
    """tunnel id -> {"status", "since"} for every address, from ONE Cloudflare call.

    status is Cloudflare's own word: "healthy", "degraded", "down" (it was
    connected and is not now) or "inactive" (it never connected). `since` is
    when it last changed, in this app's clock.

    Empty when Cloudflare is not set up or does not answer. Callers must read a
    missing row as "unknown", never as "off".
    """
    with _addr_lock:
        if not force and time.time() - _addr["at"] < ADDRESS_CACHE_SECONDS:
            return _addr["rows"]
        rows: dict[str, dict] = {}
        try:
            for t in cftunnel.list_tunnels():
                status = str(t.get("status") or "")
                since = _when(t.get("conns_inactive_at") if status == "down"
                              else t.get("conns_active_at"))
                rows[str(t.get("id") or "")] = {"status": status, "since": since}
        except cftunnel.CloudflareError as exc:
            print(f"[onboarding] address check skipped: {exc}")
            return _addr["rows"] if _addr["rows"] else {}
        _addr["at"], _addr["rows"] = time.time(), rows
        return rows


def due_address_alerts(licences: list[License], states: dict[str, dict],
                       now: datetime) -> list[tuple[License, datetime]]:
    """Licences whose address has been unreachable long enough to say so, once.

    Pure, so every rule has a test: only "down" (never "inactive": an address
    that never connected is somebody who has not set up yet, not a computer
    that went off), only between two days and two weeks, never for a licence
    that is withdrawn, suspended or past its date, and never twice for the
    same outage.
    """
    out = []
    for lic in licences:
        if lic.revoked_at or lic.suspended_at or not lic.tunnel_id or not lic.hostname:
            continue
        if lic.expires_on and lic.expires_on < now.date():
            continue
        st = states.get(lic.tunnel_id)
        if not st or st.get("status") != "down" or not st.get("since"):
            continue
        off_for = now - st["since"]
        if off_for < OFF_AFTER or off_for > OFF_FORGET:
            continue
        if lic.off_notified_at and lic.off_notified_at >= st["since"]:
            continue
        out.append((lic, st["since"]))
    return out


def address_off_email(db, lic: License, since: datetime) -> tuple[str, str, str]:
    brand = _brand(db)
    day = f"{since.strftime('%A')}, {since.day} {since.strftime('%B')}"
    where = ("the Start menu" if (lic.last_platform or lic.download_platform) != bundler.MAC
             else "Applications")
    subject = f"Your {brand} address is not reachable"
    off = ["Your phone cannot back up new photos when you are away from home.",
           "You cannot open your files away from home.",
           "Your web address does not open."]
    fix = ["Turn the computer on and check it has internet.",
           f"{brand} starts by itself. If it does not, open {brand} from {where}."]
    safe = ("Your photos and files are safe. They are on your computer, not with us. "
            "We only see that your address stopped answering.")
    last = "We send this once. Switched off on purpose? You can ignore this email."
    from .helpers import mail_name
    who = mail_name(lic.name, whole=True)
    text = (f"Hi {who},\n\n"
            f"Your address {lic.hostname} has not answered since {day}. Your computer "
            f"is probably switched off.\n\n"
            "While it is off:\n" + "".join(f"  - {x}\n" for x in off)
            + "\nTo bring it back:\n" + "".join(f"  {n}. {x}\n" for n, x in enumerate(fix, 1))
            + f"\n{safe}\n\n{last}\n")
    extra = _panel("While it is off", [_esc(x) for x in off],
                   bg="#FFF7ED", border="#FED7AA", fg="#7C2D12")
    extra += _steps("To bring it back", fix)
    extra += _panel("", [_esc(safe)], bg="#F0FDF4", border="#BBF7D0", fg="#14532D")
    html = mailer.alert_html(
        db, title=f"Your {brand} looks switched off",
        intro=f"Hi {who}, your address {lic.hostname} has not answered since {day}. "
              "Your computer is probably switched off.",
        accent=AMBER, emoji="🔌", extra_html=extra, footer=last)
    return subject, text, html


def run_address_alerts(db, now: datetime | None = None, force: bool = False) -> int:
    """Email customers whose address has been unreachable for two days. Returns
    how many were sent. Paced to once every six hours; called from the scheduler."""
    global _alerts_at
    if not force and time.time() - _alerts_at < ALERT_EVERY_SECONDS:
        return 0
    _alerts_at = time.time()
    if not (cftunnel.configured() and mailer.is_configured(db) and address_alerts_on(db)):
        return 0
    now = now or ist.now()
    hosted = db.query(License).filter(License.tunnel_id.isnot(None)).all()
    if not hosted:
        return 0
    sent = 0
    for lic, since in due_address_alerts(hosted, address_states(force=True), now):
        subject, text, html = address_off_email(db, lic, since)
        mailer.enqueue(db, lic.email, subject, text, kind="address-off", html=html)
        lic.off_notified_at = now
        db.commit()
        sent += 1
    if sent:
        print(f"[onboarding] address-off email queued for {sent} customer(s)")
    return sent


def address_alerts_on(db) -> bool:
    """The publisher's switch for the address-off email. On unless turned off."""
    m = mailer.settings_row(db)
    return bool(m) and getattr(m, "address_alerts", None) != 0
