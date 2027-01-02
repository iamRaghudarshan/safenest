"""Emailing customers — licence keys on approval, and announcements/ads.

Publisher-side only. Uses the SMTP settings an admin configures (the mail_settings
row); the password is AES-decrypted from crypto.py at send time and never logged.
Delivery is best-effort: an email failure must never break issuing a licence or
posting a broadcast.
"""
import smtplib
import threading
import time
from email.message import EmailMessage
from html import escape as _esc

from . import crypto, ist
from .database import SessionLocal
from .models import MailLog, MailSettings

_wake = threading.Event()


def settings_row(db):
    return db.query(MailSettings).filter(MailSettings.id == 1).first()


def is_configured(db) -> bool:
    m = settings_row(db)
    return bool(m and m.enabled and m.host and m.from_addr)


def _password(m) -> str:
    if not m.password_enc:
        return ""
    try:
        return crypto.decrypt(m.password_enc)
    except Exception:
        return ""


#: Mail servers a password may be sent to without encryption: this computer only.
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def _connect(m):
    """Connect and sign in, CHECKING THE SERVER'S CERTIFICATE.

    Until 2 January 2027 neither `SMTP_SSL` nor `starttls()` was given a context,
    and Python then encrypts without checking who it is talking to. Anyone on
    the path (a café's Wi-Fi, a compromised router) could have posed as Gmail
    and read the mail password and every email: sign-in codes, licence keys,
    download links. `create_default_context()` checks the certificate and the
    server's name, as a browser does.
    """
    import ssl
    sec = (m.security or "tls").lower()
    ctx = ssl.create_default_context()
    try:
        # certifi's roots as well as the system's: a packaged Mac copy's Python
        # knows no system roots at all, and would then refuse every server.
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    if sec == "ssl":
        srv = smtplib.SMTP_SSL(m.host, int(m.port or 465), timeout=20, context=ctx)
    else:
        srv = smtplib.SMTP(m.host, int(m.port or 587), timeout=20)
        if sec == "tls":
            srv.starttls(context=ctx)
        elif m.username and (m.host or "").strip().lower() not in _LOOPBACK:
            srv.close()
            raise smtplib.SMTPException(
                "Refused to send the mail password without encryption. Choose "
                "TLS (port 587) or SSL (port 465) on the Email settings screen.")
    if m.username:
        srv.login(m.username, _password(m))
    return srv


def _header(value) -> str:
    """One line, with no control characters: a line break in a header value
    made EmailMessage raise, and see send() for what that did to the queue."""
    from .helpers import one_line
    return one_line(value)


def parse_addresses(raw: str | None) -> list[str]:
    """'a@x.com, b@y.com; c@z.com' -> ['a@x.com', 'b@y.com', 'c@z.com'].

    Accepts commas, semicolons, spaces and new lines between addresses, drops
    duplicates (case-insensitive) and keeps the order typed. Raises ValueError
    naming the first entry that is not an email address, so the settings screen
    can say which one is wrong instead of silently dropping it."""
    import re
    from .licensing import looks_like_email
    out, seen = [], set()
    for part in re.split(r"[,;\s]+", raw or ""):
        a = part.strip().strip("<>")
        if not a:
            continue
        if not looks_like_email(a):
            raise ValueError(a)
        if a.lower() not in seen:
            seen.add(a.lower())
            out.append(a)
    return out


def _join(addrs) -> str:
    if isinstance(addrs, str):
        return addrs.strip()
    return ", ".join(a for a in (addrs or []) if a)


def send(db, to: str, subject: str, body: str, html: str | None = None,
         cc: str | None = None, bcc: str | None = None) -> tuple[bool, str]:
    """Send one email. Returns (ok, message). Never raises.

    `to`, `cc` and `bcc` are comma-separated strings. BCC goes on the message
    only so smtplib's send_message picks the addresses up as recipients; it
    strips the Bcc header before transmitting, so nobody sees those names."""
    m = settings_row(db)
    if not (m and m.host and m.from_addr):
        return False, "Email is not configured."
    if not (to or "").strip():
        return False, "No recipient."
    # Everything from here is inside the try. Setting a header raises on a line
    # break, and it used to sit outside: one card named "Visa<Enter>Gold" made
    # the bill email raise, the row stayed "queued", and the worker, which
    # always takes the oldest queued row first, tried it again every ten
    # seconds for ever, so NO email went out after it: no sign-in codes, no
    # password resets, no licences. Header values are also made one line here,
    # which mends rows queued before enqueue() cleaned them.
    try:
        msg = EmailMessage()
        msg["Subject"] = _header(subject)
        name = _header(m.from_name)
        msg["From"] = f"{name} <{_header(m.from_addr)}>" if name else _header(m.from_addr)
        msg["To"] = _header(to)
        if _header(cc):
            msg["Cc"] = _header(cc)
        if _header(bcc):
            msg["Bcc"] = _header(bcc)
        msg.set_content(body or "")
        if html:
            msg.add_alternative(html, subtype="html")
        srv = _connect(m)
        try:
            srv.send_message(msg)
        finally:
            try:
                srv.quit()
            except Exception:
                pass
        return True, "sent"
    except Exception as exc:
        import ssl
        if isinstance(exc, ssl.SSLCertVerificationError):
            return False, ("The mail server's certificate did not match its name, so "
                           "nothing was sent. Use the server's own name (for Gmail: "
                           f"smtp.gmail.com). Detail: {exc.verify_message or exc}")
        return False, f"{exc.__class__.__name__}: {exc}"


def test(db, to: str) -> tuple[bool, str]:
    from .routers.branding import app_name
    name = app_name(db)
    return send(db, to, f"{name} - test email",
                f"This is a test email from {name}. If you can read this, your "
                f"SMTP settings are working.")


# ------------------------------------------------------------- branded template
def alert_html(db, *, title: str, intro: str,
               rows: list[tuple[str, str]] | None = None,
               items: list[str] | None = None,
               footer: str | None = None,
               accent: str = "#0176D3", emoji: str = "🔔",
               extra_html: str = "") -> str:
    """A branded, COLOURFUL single-column HTML email for an alert.

    Inline styles only — email clients strip <style> and external CSS, so every
    rule lives on the element. A brand-gradient header carries the app name and an
    emoji, a thin `accent` strip gives the alert its own colour, and the message
    sits in a white card: values become tinted pills and a list gets accent
    bullets. Gradients degrade to a solid colour in Outlook; everything else is
    plain tables, so it renders the same in Gmail, Apple Mail and iOS.

    `extra_html` is placed under the rows and the list, as written: a button, a
    numbered list, a panel (see onboarding.py). It is NOT escaped here, so the
    caller must escape every value in it that came from a person."""
    from .routers.branding import app_name
    name = app_name(db)
    b1, b2 = "#0176D3", "#1B96FF"            # brand gradient
    pill_bg = "#eef2f8"                       # safe neutral pill fill

    rows_html = ""
    if rows:
        cells = "".join(
            f'<tr>'
            f'<td style="padding:7px 0;color:#5a5d78;font-size:13px">{_esc(k)}</td>'
            f'<td align="right" style="padding:7px 0">'
            f'<span style="background:{pill_bg};color:{accent};font-weight:700;'
            f'font-size:13px;padding:5px 13px;border-radius:999px;'
            f'white-space:nowrap">{_esc(v)}</span></td></tr>'
            for k, v in rows)
        rows_html = ('<table width="100%" style="margin-top:16px;'
                     f'border-collapse:collapse">{cells}</table>')

    items_html = ""
    if items:
        lis = "".join(
            f'<tr>'
            f'<td width="20" valign="top" style="color:{accent};font-size:17px;'
            f'font-weight:900;padding:8px 0;line-height:1.2">&bull;</td>'
            f'<td style="padding:8px 0;color:#1a1a2e;font-size:14px;'
            f'border-bottom:1px solid #eef1f6">{_esc(x)}</td></tr>'
            for x in items)
        items_html = ('<table width="100%" style="margin-top:12px;'
                      f'border-collapse:collapse">{lis}</table>')

    foot = _esc(footer) if footer else f"Sent by {_esc(name)} from your own computer."
    return (
        '<!doctype html><html><body style="margin:0;padding:0;background:#eef1f6;'
        'font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif">'
        '<table width="100%" cellpadding="0" cellspacing="0" '
        'style="background:#eef1f6;padding:24px 12px"><tr><td align="center">'
        '<table width="100%" cellpadding="0" cellspacing="0" '
        'style="max-width:480px;background:#ffffff;border-radius:18px;'
        'overflow:hidden;box-shadow:0 8px 28px rgba(20,30,60,0.10)">'
        # Brand gradient header (solid fallback for Outlook) with an emoji.
        f'<tr><td style="background:{b1};'
        f'background:linear-gradient(135deg,{b1},{b2});padding:20px 22px">'
        f'<span style="font-size:22px;vertical-align:middle">{emoji}</span>'
        f'<span style="color:#ffffff;font-size:18px;font-weight:800;'
        f'letter-spacing:-0.3px;margin-left:9px;vertical-align:middle">{_esc(name)}</span>'
        '</td></tr>'
        # The alert's own colour, a thin strip.
        f'<tr><td style="height:5px;background:{accent};line-height:5px;'
        'font-size:0">&nbsp;</td></tr>'
        '<tr><td style="padding:24px 22px 8px">'
        f'<div style="font-size:20px;font-weight:800;color:{accent};'
        f'margin-bottom:6px">{_esc(title)}</div>'
        f'<div style="font-size:14px;color:#34364e;line-height:1.5">{_esc(intro)}</div>'
        f'{rows_html}{items_html}{extra_html}</td></tr>'
        '<tr><td style="padding:18px 22px 24px;color:#8a8da3;font-size:12px;'
        f'line-height:1.5">{foot}</td></tr>'
        '</table></td></tr></table></body></html>')


# ---------------------------------------------------------------- queued sending
def enqueue(db, to: str, subject: str, body: str, kind: str = "broadcast",
            html: str | None = None, cc: str | None = None,
            bcc: str | None = None) -> int:
    """Add one email to the queue (a mail_log row). A background worker sends it
    one at a time, so a bulk send never blocks the request that started it. An
    optional HTML part rides alongside the plain-text body."""
    row = MailLog(to_addr=_join(to)[:255], subject=_header(subject)[:255],
                  body=body or "", html=html, kind=kind, status="queued",
                  attempts=0, created_at=ist.now(),
                  cc_addrs=_join(cc)[:500] or None, bcc_addrs=_join(bcc)[:500] or None)
    db.add(row)
    db.commit()
    _wake.set()
    return row.id


def alert_recipients(m) -> tuple[str, str, str]:
    """(to, cc, bcc) for website alerts. `to` falls back to the From address, so
    a copy set up before these fields existed keeps alerting where it did."""
    def safe(raw):
        try:
            return _join(parse_addresses(raw))
        except ValueError:      # saved before validation existed: keep the good ones
            return _join([a for a in (raw or "").replace(";", ",").split(",")
                          if "@" in a])
    to = safe(getattr(m, "alert_to", None)) or (m.from_addr or "")
    return to, safe(getattr(m, "alert_cc", None)), safe(getattr(m, "alert_bcc", None))


def enqueue_alert(db, subject: str, body: str, kind: str,
                  html: str | None = None) -> int | None:
    """Queue a website alert (new contact message, new licence request) to the
    recipients set on the Email / SMTP screen. None when mail is not set up."""
    m = settings_row(db)
    if not (is_configured(db) and m):
        return None
    to, cc, bcc = alert_recipients(m)
    if not to:
        return None
    return enqueue(db, to, subject, body, kind=kind, html=html,
                   cc=cc or None, bcc=bcc or None)


def _worker_loop() -> None:
    """Drain the queue, one email at a time, recording each outcome."""
    while True:
        try:
            db = SessionLocal()
            try:
                if not is_configured(db):
                    _wake.wait(timeout=60); _wake.clear(); continue
                pending = (db.query(MailLog).filter(MailLog.status == "queued")
                           .order_by(MailLog.id.asc()).limit(100).all())
                if not pending:
                    _wake.wait(timeout=30); _wake.clear(); continue
                for row in pending:
                    try:
                        ok, msg = send(db, row.to_addr, row.subject, row.body,
                                       html=row.html, cc=row.cc_addrs, bcc=row.bcc_addrs)
                    except Exception as exc:     # send() should not raise; if it
                        ok, msg = False, f"{exc.__class__.__name__}: {exc}"  # does, fail
                    row.attempts = (row.attempts or 0) + 1   # THIS row, not the queue
                    row.status = "sent" if ok else "failed"
                    row.error = None if ok else msg[:300]
                    row.sent_at = ist.now()
                    db.commit()
                    time.sleep(0.4)      # a gentle, one-by-one pace
            finally:
                db.close()
        except Exception as exc:         # a worker must never die on one bad send
            print(f"[mailer] worker error: {exc}")
            time.sleep(10)


def start_worker() -> None:
    threading.Thread(target=_worker_loop, daemon=True, name="mailer").start()
