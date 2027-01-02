"""The publisher's customer-facing storefront: download the app, request a licence.

Registered ONLY on the publisher installation (main.py guards on
settings.is_publisher), so it never exists in a customer copy — defence in depth
on top of the admin+publisher gates on the approval endpoints. It moves software
and licences, never anyone's records, so it does not weaken the promise that
customer data stays on the customer's machine.

Three audiences:
  /api/public/...          anonymous visitor — download the generic build, ask for a key
  /api/licence-requests    admin + publisher — review and approve/reject those asks
  /get                     the storefront HTML page itself
"""
import re
import threading
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from sqlalchemy.orm import Session

from .. import (bundler, growth, ist, licensing, mac_signed, mailer, onboarding,
                personal_copy, weburl)
from ..config import settings
from ..database import SessionLocal, get_db, release
from ..helpers import audit
from ..models import LicenceRequest, SiteStat, User
from ..ratelimit import client_ip, rate_limit
from ..helpers import email_key, one_line
from ..security import require_admin
from .branding import app_name
from .licences import _days, _require_publisher, _row, _seats, issue_and_store
from .releases import _current_for

public = APIRouter(prefix="/api/public", tags=["storefront"])
admin_r = APIRouter(prefix="/api/licence-requests", tags=["licence-requests"])
pages = APIRouter()

# backend/storefront/index.html — the page, kept out of frontend/dist so it never
# compiles into the SPA that ships to customers.
_PAGE = Path(__file__).resolve().parents[2] / "storefront" / "index.html"

#: One request becomes a licence at a time (issue_for_request). Two presses in
#: the same moment, a double-click on Approve or on "Send my download link",
#: would each find the request pending and each make a licence, an address and
#: an email. The server is one process, so a lock in it is the whole answer;
#: it is held for the two database writes only, never for Cloudflare or mail.
_granting = threading.Lock()


def _rel_meta(rel) -> dict:
    if rel and rel.path and Path(rel.path).is_file():
        return {"available": True, "version": rel.version,
                "size_bytes": rel.size_bytes or 0, "sha256": rel.sha256,
                "notes": rel.notes or ""}
    return {"available": False}


# HEAD as well as GET. FastAPI, unlike plain Starlette, does not add HEAD to a
# GET route, so `curl -I` and every download manager that checks a file before
# fetching it got a 404 for a link that downloads perfectly — which reads as a
# dead link rather than an unsupported method. This is the one URL customers
# paste into other tools, so it is the one that has to answer both.
@public.api_route("/download", methods=["GET", "HEAD"])
def public_download(request: Request, platform: str = "",
                    form: str = Query("", alias="format"),
                    db: Session = Depends(get_db)):
    """Serve the current GENERIC build to an anonymous visitor.

    No licence key involved: the download is the software, and the customer
    activates it afterwards with the key they were issued. Reuses the same
    'current release for this platform' logic the update path uses, minus the
    per-licence check that guards the customer update download.

    `?platform=mac&format=dmg` is the Mac copy signed by Apple, as a disk image
    (mac_signed.py). It is a separate address on purpose. The address without
    `format` must keep answering with the unsigned tar.gz: the signing job
    fetches the original from that address and refuses any file with another
    hash. (/install-mac.sh unpacked that tar too; it is retired, see below.)
    """
    rate_limit(request, "public-download", limit=30, window=3600)
    # Only the platforms the page links to. An unrecognised value used to fall
    # through to the Windows build, so any string at all produced a download —
    # harmless in itself, but it made every scanner's junk input look like a
    # working endpoint. Empty still means "the default", as it always did.
    platform = (platform or "").strip().lower()
    if platform and platform != "android" and platform not in bundler.TEMPLATES:
        raise HTTPException(404, "No download is available for that platform.")
    # The same rule for the form: the Mac disk image is the only one there is.
    form = (form or "").strip().lower()
    if form and not (form == "dmg" and platform == bundler.MAC):
        raise HTTPException(404, "No download is available in that form.")

    # Android is a plain APK download (Apple forbids the same for iOS, which goes
    # through TestFlight). The CI Android job attaches app-release.apk to the
    # GitHub release; it is dropped into releases/ as SafeNest-android.apk and
    # served here. Not part of the desktop Release table — it is one file, replaced
    # in place, with no per-platform version row.
    if platform == "android":
        apk = bundler.PROJECT_ROOT / "releases" / "SafeNest-android.apk"
        if not apk.is_file():
            raise HTTPException(404, "No Android build is available yet.")
        return FileResponse(str(apk), filename="SafeNest.apk",
                            media_type="application/vnd.android.package-archive")

    rel = _current_for(platform, db)
    if not rel or not (rel.path and Path(rel.path).is_file()):
        raise HTTPException(404, "No download is available yet.")

    path, filename, version = Path(rel.path), rel.filename, rel.version
    # A ~190 MB download over a home uplink takes minutes; it must not hold a
    # pooled database connection for all of them (database.release).
    release(db)
    if form == "dmg":
        # Of this very version or not at all. A signed copy of an older version
        # is not handed out in place of the current one.
        image = mac_signed.disk_image(version)
        if image is None:
            raise HTTPException(404, "The signed Mac copy of this version is not "
                                     "ready yet.")
        return FileResponse(str(image), filename=mac_signed.download_name(image),
                            media_type="application/x-apple-diskimage")
    # Prefer the installer variant if one exists. The release file itself is what the
    # auto-update swap consumes — a bare Mac .app (which macOS quarantines) or a bare
    # Windows App\App.exe (unbranded, no instructions). The installer sibling is the
    # same app renamed to the brand with a one-click setup / README, meant for a
    # person to download and open. See releases.publish + bundler.build_*_release.
    for ext in (".tar.gz", ".zip"):
        if filename.endswith(ext):
            cand = path.with_name(path.name[:-len(ext)] + "-installer" + ext)
            if cand.is_file():
                path, filename = cand, cand.name
            break
    # A Mac release is a tar.gz — a zip cannot carry the Python.framework symlinks.
    kind = ("application/gzip" if filename.endswith(".tar.gz") else "application/zip")
    return FileResponse(str(path), filename=filename, media_type=kind)


def _platforms_for(choice: str, db: Session) -> list[str]:
    """The desktop platforms a customer's personal download is offered for: the
    one they asked from first, then any other (onboarding.platforms_for)."""
    return onboarding.platforms_for(choice, db)


def personal_links(db: Session, kid: str, platforms: list[str]) -> dict:
    return onboarding.personal_links(db, kid, platforms)


def _page(title: str, body: str, refresh: int = 0) -> HTMLResponse:
    """A small self-contained page; the storefront CSP allows no inline script."""
    import html as _h
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    return HTMLResponse(
        f'<!doctype html><html><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">{meta}'
        f'<title>{_h.escape(title)}</title><style>'
        'body{font:16px/1.5 system-ui,Segoe UI,sans-serif;background:#F4F7FD;color:#0F172A;'
        'display:grid;place-items:center;min-height:100vh;margin:0;padding:16px}'
        '.c{background:#fff;border-radius:18px;padding:28px 26px;max-width:440px;min-width:0;box-sizing:border-box;'
        'box-shadow:0 10px 30px rgba(22,86,198,.12)}h1{font-size:21px;margin:0 0 8px;color:#1656C6}'
        'h1.ok{color:#15803D}'
        'p{margin:6px 0;color:#334155}p.h{font-size:13.5px;color:#475569}'
        '.s{width:34px;height:34px;border:4px solid #DBE6FB;'
        'border-top-color:#1656C6;border-radius:50%;animation:r 1s linear infinite;margin-bottom:14px}'
        'form{margin:16px 0 10px}'
        'ol{list-style:none;margin:14px 0 0;padding:0}li{display:grid;grid-template-columns:30px minmax(0,1fr);'
        'gap:12px;margin:0 0 16px}.n{width:30px;height:30px;border-radius:50%;background:#1656C6;'
        'color:#fff;font-weight:800;font-size:14px;display:grid;place-items:center}'
        'li b{display:block}li span{font-size:14.5px;color:#334155}'
        'a.b{display:flex;align-items:center;justify-content:center;min-height:50px;'
        'border-radius:12px;background:#1656C6;color:#fff;font-weight:800;text-decoration:none;'
        'margin-top:8px}a.b:hover{background:#0F3F94}a.b:focus-visible{outline:3px solid #93C5FD;'
        'outline-offset:2px}'
        'textarea{width:100%;box-sizing:border-box;margin-top:8px;padding:10px 12px;'
        'border:1px solid #DBE6FB;border-radius:12px;background:#F4F7FD;color:#0F172A;'
        'font:12.5px/1.45 ui-monospace,Consolas,monospace;resize:none}'
        'button.cp{margin-top:8px;min-height:44px;background:#fff;color:#1656C6;'
        'border:2px solid #1656C6}button.cp:hover{background:#EEF4FF}'
        'p.g{font-size:13.5px;color:#15803D;font-weight:700}'
        'button{width:100%;min-height:50px;border:0;border-radius:12px;background:#1656C6;'
        'color:#fff;font:inherit;font-weight:800;cursor:pointer}'
        'button:hover{background:#0F3F94}button:focus-visible{outline:3px solid #93C5FD;outline-offset:2px}'
        '@keyframes r{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.s{animation:none}}'
        f'</style></head><body><div class="c">{body}</div></body></html>',
        headers={"Cache-Control": "no-store"})


#: The page for a link that cannot be used and cannot be renewed here: forged,
#: mangled, or for a platform that does not exist. It says the same thing in
#: every one of those cases, so it cannot be used to test whether a link is real.
def _expired_page() -> HTMLResponse:
    return _page("Link expired", "<h1>This link has expired</h1><p>Download links "
                 "work for 30 days. Reply to your licence email and we will send a "
                 "new one.</p>")


#: The first desktop version whose Activation screen takes a key handed to it
#: in the address (`#licence=`, frontend Activation.tsx). Older copies ignore
#: it, so the button is only offered from here on; the key to paste stays.
_ONE_PRESS_FROM = (3, 51)


def _takes_a_handed_key(version: str) -> bool:
    try:
        return tuple(int(x) for x in version.split(".")[:2]) >= _ONE_PRESS_FROM
    except ValueError:
        return False


def _mac_signed_page(brand: str, token: str, key: str, image: Path, version: str) -> HTMLResponse:
    """The Mac link's page when a copy signed by Apple exists for this version.

    One signed app is the same for every customer: putting a licence inside it
    would break Apple's seal. So this page gives the signed disk image and shows
    the customer's licence key to paste once (the app's Activation screen).
    The Copy button is /copy-key.js, a file, because the CSP allows no inline
    script; without it the key can still be selected by hand.
    """
    import html as _h
    b = _h.escape(brand)
    mb = max(1, round(image.stat().st_size / 1_000_000))
    href = f"/api/public/my-copy/{_h.escape(token, quote=True)}/mac?file=dmg"
    if _takes_a_handed_key(version):
        # The app answers on this computer, on 8080 unless that port was taken.
        # The key rides in the fragment, which no server is sent.
        from urllib.parse import quote
        here = _h.escape(f"http://127.0.0.1:8080/#licence={quote(key, safe='')}", quote=True)
        last = (f'<li><div class="n">3</div><div><b>Activate</b><span>When {b} is open, '
                f'press this. It is done in one press.</span>'
                f'<a class="b" href="{here}" target="_blank" rel="noopener">Activate {b}</a>'
                f'<span>If that page does not open, copy this key and paste it where {b} '
                f'asks for it.</span>')
    else:
        last = (f'<li><div class="n">3</div><div><b>Paste your key</b>'
                f'<span>{b} asks for it once.</span>')
    return _page(
        f"Your {brand} for Mac",
        f"<h1>Your {b} for Mac</h1><p>Three small steps. It takes about two minutes.</p><ol>"
        f'<li><div class="n">1</div><div><b>Download</b><span>Signed by Apple, so it opens '
        f'with no warning. {mb} MB, version {_h.escape(version)}.</span>'
        f'<a class="b" href="{href}">Download for Mac</a></div></li>'
        f'<li><div class="n">2</div><div><b>Install and open</b><span>Open the downloaded '
        f"file, drag {b} into Applications, then open it and make your sign-in.</span></div></li>"
        f'{last}'
        f'<textarea id="licence-key" rows="4" readonly aria-label="Your licence key">'
        f"{_h.escape(key)}</textarea>"
        f'<button type="button" class="cp" data-copy="licence-key">Copy key</button></div></li>'
        '</ol><p class="g">You can come back to this page any time in 30 days.</p>'
        '<script src="/copy-key.js?v=1" defer></script>')


def _note_download(kid: str, platform: str) -> None:
    """Record that this customer's copy was downloaded (Licences > Getting started).

    Its own short session: the request's connection has already been handed back
    so a long download does not hold it. Best-effort, because a download that
    cannot be counted is still a download the customer must get.
    """
    try:
        from ..models import License
        s = SessionLocal()
        try:
            lic = s.query(License).filter(License.key_id == kid).first()
            if lic:
                lic.downloaded_at = lic.downloaded_at or ist.now()
                lic.download_platform = platform
                lic.downloads = int(lic.downloads or 0) + 1
                s.commit()
        finally:
            s.close()
    except Exception as exc:
        print(f"[my-copy] could not record the download for {kid}: {exc}")


def _starts_the_file(request: Request) -> bool:
    """True for the request that begins a download. A download manager fetches
    one file in many ranged pieces; only the first counts as a download."""
    if request.method != "GET":
        return False
    rng = (request.headers.get("range") or "").replace(" ", "").lower()
    return not rng or rng.startswith("bytes=0-")


# HEAD too, for the same reason as /download above.
@public.api_route("/my-copy/{token}/{platform}", methods=["GET", "HEAD"])
def personal_download(token: str, platform: str, request: Request,
                      db: Session = Depends(get_db)):
    """A customer's own copy: the current release with their licence inside.

    See app/personal_copy.py. The link is the only credential; it is refused once
    the licence is revoked or suspended, it expires after 30 days, and it
    starts at most personal_copy.LINK_USES downloads.
    """
    from ..models import License
    from .releases import _current_for
    rate_limit(request, "my-copy", limit=40, window=3600)
    brand = app_name(db)
    kid, expired = personal_copy.link_token_state(token[:200])
    platform = (platform or "").strip().lower()
    if not kid or platform not in bundler.TEMPLATES:
        return _expired_page()
    lic = db.query(License).filter(License.key_id == kid).first()
    if not lic or lic.revoked_at or lic.suspended_at:
        return _not_active_page()
    if expired:
        return _renew_offer(db, lic, token[:200])
    # A new download (not the next piece of one already under way) through a
    # link that has started LINK_USES of them already: offer a fresh link,
    # emailed to the licence's own address, instead of another copy.
    if _starts_the_file(request) and \
            personal_copy.link_uses(token[:200]) >= personal_copy.LINK_USES:
        return _renew_offer(db, lic, token[:200], used_up=True)
    rel = _current_for(platform, db)
    if not rel or not (rel.path and Path(rel.path).is_file()):
        return _page("Not available", f"<h1>Not available yet</h1><p>{brand} for "
                     f"{platform.title()} is not ready to download. Please try again later.</p>")
    version = rel.version
    release(db)
    # A Mac copy signed by Apple, when one is kept for this version: the page
    # with the key, and `?file=dmg` from its button. `?file=inside` still gives
    # the unsigned copy with the licence inside, for a Mac the signed one does
    # not suit. With no signed copy (or no stored key) nothing changes.
    want = (request.query_params.get("file") or "").strip().lower()
    image = (mac_signed.disk_image(version)
             if platform == bundler.MAC and want != "inside" and (lic.token or "").strip()
             else None)
    if image is not None:
        if want == "dmg":
            if _starts_the_file(request):
                _note_download(kid, platform)
                personal_copy.note_link_use(token[:200])
            return FileResponse(str(image), filename=mac_signed.download_name(image),
                                media_type="application/x-apple-diskimage",
                                headers={"Cache-Control": "no-store"})
        return _mac_signed_page(brand, token[:200], lic.token.strip(), image, version)
    st = personal_copy.ensure(kid, platform, version)
    if st == "ready":
        path = personal_copy.built_path(kid, platform, version)
        if _starts_the_file(request):
            _note_download(kid, platform)
            personal_copy.note_link_use(token[:200])
        return FileResponse(str(path), filename=personal_copy.download_name(platform, path),
                            media_type=personal_copy.media_type(path),
                            headers={"Cache-Control": "no-store"})
    if st != "building":
        return _page("Please try again", f"<h1>Something went wrong</h1><p>{st}</p>"
                     f"<p>Please try the link again in a few minutes.</p>")
    return _page(f"Preparing {brand}", f'<div class="s"></div><h1>Preparing your {brand}</h1>'
                 f"<p>We are setting up your copy with your licence already inside, so "
                 f"there is nothing to type in.</p><p>This takes a minute or two. The "
                 f"download starts by itself; keep this page open.</p>", refresh=15)


def _not_active_page() -> HTMLResponse:
    return _page("Link not active", "<h1>This download is not available</h1>"
                 "<p>The licence it belongs to is no longer active.</p>")


def _renew_offer(db: Session, lic, token: str, used_up: bool = False) -> HTMLResponse:
    """An expired (or used up) link that is genuinely ours: offer to email a
    new one.

    A form, because the page may run no script (CSP) and because a new email
    must never be sent by merely opening a link: mail scanners and link
    previews open every link they see.
    """
    import html as _h
    if not mailer.is_configured(db):
        return _expired_page()          # nothing can be sent; the old advice stands
    to = _h.escape(onboarding.mask_email(lic.email))
    action = f"/api/public/my-copy/{_h.escape(token, quote=True)}/renew"
    head, why = (("This link has been used up",
                  f"One link gives {personal_copy.LINK_USES} downloads. "
                  "We can send you a new one.") if used_up else
                 ("This link has expired",
                  "Download links work for 30 days. We can send you a new one."))
    return _page("Link used up" if used_up else "Link expired",
                 f"<h1>{head}</h1>"
                 f"<p>{why}</p>"
                 f'<form method="post" action="{action}">'
                 '<button type="submit">Email me a new link</button></form>'
                 f'<p class="h">It goes to {to}, the address your licence is under.</p>')


@public.post("/my-copy/{token}/renew")
def renew_personal_link(token: str, request: Request, db: Session = Depends(get_db)):
    """Email a fresh download link to the licence's own address.

    The expired link proves which licence it was for and nothing about who is
    holding it, so the new link goes only to the address on the licence and is
    never shown on the page. At most one email an hour per licence.
    """
    import html as _h
    from datetime import timedelta
    from ..models import License
    rate_limit(request, "my-copy-renew", limit=6, window=3600)
    kid, _expired = personal_copy.link_token_state(token[:200])
    if not kid:
        return _expired_page()
    lic = db.query(License).filter(License.key_id == kid).first()
    if not lic or lic.revoked_at or lic.suspended_at:
        return _not_active_page()
    if not mailer.is_configured(db):
        return _expired_page()
    recent = lic.link_sent_at and ist.now() - lic.link_sent_at < timedelta(hours=1)
    if not recent:
        try:
            onboarding.send_ready_email(db, lic, reason="expired")
        except Exception as exc:
            print(f"[my-copy] could not send a new link for {kid}: {exc}")
            return _page("Please try again", "<h1>Something went wrong</h1>"
                         "<p>We could not send the email. Please try again in a few "
                         "minutes.</p>")
    to = _h.escape(onboarding.mask_email(lic.email))
    return _page("Check your email",
                 '<h1 class="ok">Check your email</h1>'
                 f"<p>We sent a new download link to {to}.</p>"
                 '<p class="h">It can take a minute to arrive. If you do not see it, '
                 "look in your spam folder.</p>")


@public.get("/download/meta")
def public_download_meta(request: Request, db: Session = Depends(get_db)):
    """Version, size and checksum per platform, for the download page to render."""
    rate_limit(request, "public-download-meta", limit=120, window=3600)
    plats = {p: _rel_meta(_current_for(p, db)) for p in bundler.TEMPLATES}
    # Whether `?platform=mac&format=dmg` will answer: there is a signed disk
    # image of the very version on offer, and it is the file that was checked.
    mac = plats.get(bundler.MAC) or {}
    if mac.get("available"):
        image = mac_signed.disk_image(mac.get("version") or "")
        if image is not None:
            mac["dmg"] = {"size_bytes": image.stat().st_size}
    # Android is a standalone APK in releases/, not a desktop Release row.
    apk = bundler.PROJECT_ROOT / "releases" / "SafeNest-android.apk"
    plats["android"] = ({"available": True, "version": "",
                         "size_bytes": apk.stat().st_size}
                        if apk.is_file() else {"available": False})
    return {"app_name": app_name(db), "platforms": plats}


def _no_waiting(db: Session, cfg: dict) -> bool:
    """Is the "no waiting" road open right now (growth.py, F1)?

    It needs the owner's switch, working email, and a public address for the
    link in that email. Asked in two places that must agree: the answer the
    form gets, and the sentences the pages show (_page_flags).
    """
    return bool(cfg["no_waiting"]["on"] and mailer.is_configured(db)
                and weburl.public_url(db))


@public.post("/licence-request")
def request_licence(request: Request, body: dict = Body(...),
                    db: Session = Depends(get_db)):
    """A visitor asks for a licence. Stored for the publisher to approve by hand.

    Never confirms whether an email already has a licence — that would let anyone
    enumerate the customer list. The answer is the same either way.
    """
    rate_limit(request, "licence-request", limit=5, window=3600)
    name = one_line(body.get("name"))[:120]
    email = (body.get("email") or "").strip().lower()[:160]
    if not name:
        raise HTTPException(422, "Please enter your name.")
    if not licensing.looks_like_email(email):
        raise HTTPException(422, "Please enter a valid email address.")
    key = email_key(email)[:160]

    # One open request per inbox: a second press, or a spammer, must not pile up
    # duplicate rows for the same person, and "priya.s+2@gmail.com" is the same
    # person as "priyas@gmail.com". Idempotent to the visitor either way.
    from sqlalchemy import or_
    existing = (db.query(LicenceRequest)
                .filter(or_(LicenceRequest.email_key == key, LicenceRequest.email == email),
                        LicenceRequest.status == "pending").first())
    # "No waiting" (growth.py, off unless the owner turned it on): the person
    # confirms the address is theirs, and the licence then goes out by itself.
    # It needs working email and a public address for the link; without either
    # this is the old road, where a person approves.
    cfg = growth.read(db)
    no_wait = _no_waiting(db, cfg)
    if existing and no_wait:
        # Asking again is how somebody whose first email went astray gets
        # another. Once an hour at most, and never after they confirmed, so
        # the form cannot be used to fill a stranger's inbox.
        # Three emails per request in all: a lost first one is covered twice,
        # and a stranger's address typed in over and over is not.
        from datetime import timedelta
        last = growth.noted(db, "confirm_sent", existing.id)
        if (not growth.noted(db, "confirmed", existing.id)
                and growth.times(db, "confirm_sent", existing.id) < CONFIRM_SENDS
                and (not last or ist.now() - last.at > timedelta(hours=1))):
            _send_confirm(db, existing, cfg)
    if not existing:
        message = (body.get("message") or "").strip()[:500]
        # The page does not say which computer they are on, so read it from the
        # browser: it decides which download the approval email leads with.
        platform = ((body.get("platform") or "").strip().lower()[:16]
                    or onboarding.platform_from_user_agent(request.headers.get("user-agent")))
        req = LicenceRequest(
            name=name, email=email, email_key=key, message=message, platform=platform,
            status="pending",
            source_ip=client_ip(request)[:45],
            created_at=ist.now())
        db.add(req)
        db.commit()
        if no_wait:
            # One email, to them. The owner hears when they confirm: until
            # then nothing is needed from anybody but the person who asked.
            _send_confirm(db, req, cfg)
            return {"ok": True, "queued": True, "confirm": True}
        _tell_the_owner(db, req)
        # And tell the person who asked that it arrived, so the wait is not
        # silent. Only for a NEW request: pressing twice sends one email, and
        # one open request per address means nobody can be flooded through it.
        try:
            if mailer.is_configured(db) and _form_mail_allowed(db, "request-ack"):
                subject, text, html = onboarding.request_received(db, req)
                mailer.enqueue(db, email, subject, text, kind="request-ack", html=html)
        except Exception as exc:
            print(f"[licence-request] could not queue the acknowledgement: {exc}")
    # `confirm` tells the page which sentence to show: "check your email and
    # press Confirm", or "we will look at it". It says how this website works,
    # and nothing about the address that was typed.
    return {"ok": True, "queued": True, "confirm": no_wait}


#: Confirm emails one request may cause, in all (the first, and two more when
#: the same address asks again at least an hour apart).
CONFIRM_SENDS = 3

#: Emails the request form may cause in one day, whoever is asking, by kind.
#: The form is public and every request names an address nobody has proved is
#: theirs, so without a ceiling a script with many addresses and many networks
#: could make this server fill strangers' inboxes, and the owner's. Past the
#: ceiling the requests are still saved and listed; only the email is skipped.
FORM_MAILS_PER_DAY = {"request-ack": 40, "request": 40, "confirm": 60}


def _form_mail_allowed(db: Session, kind: str) -> bool:
    from sqlalchemy import func
    from ..models import MailLog
    now = ist.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent = (db.query(func.count(MailLog.id))
            .filter(MailLog.kind == kind, MailLog.created_at >= midnight).scalar() or 0)
    return int(sent) < FORM_MAILS_PER_DAY.get(kind, 40)


def _tell_the_owner(db: Session, req: LicenceRequest) -> None:
    """Email the publisher that a request is waiting, with a button that opens
    the approve screen. To / CC / BCC come from Administration -> Email / SMTP."""
    try:
        if not _form_mail_allowed(db, "request"):
            return                  # saved, and listed on the Requests screen
        subject, text, html = onboarding.request_alert(db, req)
        mailer.enqueue_alert(db, subject, text, kind="request", html=html)
    except Exception as exc:        # the request is saved; never fail it over mail
        print(f"[licence-request] could not queue the alert: {exc}")


def _send_confirm(db: Session, req: LicenceRequest, cfg: dict) -> None:
    """Email the "confirm your email" link for this request (growth.py, F1)."""
    try:
        if not _form_mail_allowed(db, "confirm"):
            print(f"[licence-request] today's confirm emails are used up; "
                  f"request {req.id} waits for the owner")
            return
        base = weburl.public_url(db).rstrip("/")
        url = f"{base}/api/public/confirm/{growth.confirm_token(req.id)}"
        subject, text, html = growth.confirm_email(db, req, url, cfg)
        mailer.enqueue(db, req.email, subject, text, kind="confirm", html=html)
        growth.note(db, "confirm_sent", req.id)
    except Exception as exc:        # the request is saved; never fail it over mail
        print(f"[licence-request] could not queue the confirmation: {exc}")


def _first_name_html(req: LicenceRequest) -> str:
    import html as _h
    return _h.escape(growth._first_name(req.name))


def _confirm_dead_page() -> HTMLResponse:
    """Forged, mangled, expired, or for a request that was turned down: the
    same words every time, so the page cannot be used to test a link."""
    return _page("Link not active", "<h1>This link is not active</h1>"
                 "<p>Confirm links work for 7 days. Ask again on our website "
                 "and we will send a new one.</p>")


def _confirm_done_page(req: LicenceRequest) -> HTMLResponse:
    return _page("Thank you",
                 f'<h1 class="ok">Thank you, {_first_name_html(req)}.</h1>'
                 "<p>Your download link is on its way. Check your email in a minute.</p>"
                 '<p class="h">If you do not see it, look in your spam folder.</p>')


def _confirm_wait_page(req: LicenceRequest) -> HTMLResponse:
    return _page("Thank you",
                 f'<h1 class="ok">Thank you, {_first_name_html(req)}.</h1>'
                 "<p>Your email is confirmed. We will send your download link "
                 "soon, usually within a day.</p>")


def _confirm_request(token: str, db: Session) -> tuple[LicenceRequest | None, bool]:
    rid, expired = growth.confirm_token_state(token[:200])
    if rid is None:
        return None, False
    return db.query(LicenceRequest).filter(LicenceRequest.id == rid).first(), expired


@public.get("/confirm/{token}")
def confirm_page(token: str, request: Request, db: Session = Depends(get_db)):
    """The page the "Confirm my email" button opens.

    It confirms NOTHING by itself. Mail scanners and link previews open every
    link in a message; if opening this one were enough, a licence would go to
    any address a stranger typed, without its owner ever pressing anything.
    The confirming is the button on this page, a POST, which a scanner does
    not press (the same reason "Email me a new link" is a form).
    """
    import html as _h
    rate_limit(request, "confirm-page", limit=30, window=3600)
    req, expired = _confirm_request(token, db)
    if not req or req.status == "rejected":
        return _confirm_dead_page()
    if req.status != "pending":
        return _confirm_done_page(req)
    if expired:
        return _confirm_dead_page()
    action = f"/api/public/confirm/{_h.escape(token[:200], quote=True)}"
    to = _h.escape(onboarding.mask_email(req.email))
    return _page("Confirm your email",
                 f"<h1>One more press, {_first_name_html(req)}</h1>"
                 "<p>Press the button and we send your download link.</p>"
                 f'<form method="post" action="{action}">'
                 '<button type="submit">Send my download link</button></form>'
                 f'<p class="h">It goes to {to}.</p>')


@public.post("/confirm/{token}")
def confirm_submit(token: str, request: Request, db: Session = Depends(get_db)):
    """The person pressed the button: the address is theirs.

    With "no waiting" on, and today's number not used up, and no licence
    already under that email, the licence goes out now, exactly as if the
    owner had pressed Approve. In every other case the request waits for a
    person as it always did, and the owner is told now.
    """
    rate_limit(request, "confirm", limit=10, window=3600)
    req, expired = _confirm_request(token, db)
    if not req or req.status == "rejected":
        return _confirm_dead_page()
    if req.status != "pending":
        return _confirm_done_page(req)
    if expired:
        return _confirm_dead_page()
    cfg = growth.read(db)
    first_time = growth.noted(db, "confirmed", req.id) is None
    if first_time:
        growth.note(db, "confirmed", req.id)
    block = ("off" if not cfg["no_waiting"]["on"]
             else growth.auto_issue_block(db, cfg, req.email, ist.now()))
    if not block:
        try:
            out = issue_for_request(
                db, req, days=int(cfg["no_waiting"]["days"]),
                seats=int(cfg["no_waiting"]["seats"]),
                note=f"No waiting, request #{req.id}", by=None, via="no-waiting",
                request=request)
        except Exception as exc:
            # Two presses in the same moment: the other one made the licence.
            db.rollback()
            db.refresh(req)
            if req.status == "approved":
                return _confirm_done_page(req)
            print(f"[no-waiting] request {req.id} could not be issued: {exc}")
            block = "failed"
        else:
            growth.note(db, "auto_issue", out["lic"].key_id)
            try:
                subject, text, html = growth.self_served_alert(
                    db, req, out["lic"], out["reserved"], cfg)
                mailer.enqueue_alert(db, subject, text, kind="no-waiting", html=html)
            except Exception as exc:
                print(f"[no-waiting] could not tell the owner about {req.id}: {exc}")
            return _confirm_done_page(req)
    # A person looks at this one. The alert was held back when the form was
    # sent, because nothing was needed from the owner then; it is needed now.
    if first_time or block == "failed":
        _tell_the_owner(db, req)
    return _confirm_wait_page(req)


def _request_row(r: LicenceRequest) -> dict:
    return {"id": r.id, "name": r.name, "email": r.email, "message": r.message,
            "platform": r.platform, "status": r.status, "key_id": r.key_id,
            "reject_reason": r.reject_reason,
            "created_at": ist.fmt(r.created_at), "handled_at": ist.fmt(r.handled_at)}


@admin_r.get("")
def list_requests(status: str = "", admin: User = Depends(require_admin),
                  db: Session = Depends(get_db)):
    _require_publisher()
    q = db.query(LicenceRequest).order_by(LicenceRequest.id.desc())
    if status:
        q = q.filter(LicenceRequest.status == status[:16])
    rows = q.all()
    # With "no waiting": was this person asked to confirm their email ("sent"),
    # and did they ("done")? "" for a request from before it, or with it off.
    marks = growth.confirm_marks(db, [r.id for r in rows if r.status == "pending"])
    out = []
    for r in rows:
        row = _request_row(r)
        if r.status == "pending":
            # Approving somebody who already holds a licence is refused, so say
            # so before the button is pressed rather than after.
            held = onboarding.existing_licence(db, r.email)
            row["existing"] = ({"id": held.id, "key_id": held.key_id, "name": held.name}
                               if held else None)
            row["confirm"] = marks.get(r.id, "")
        out.append(row)
    return {"requests": out,
            "pending": sum(1 for r in rows if r.status == "pending"),
            "defaults": onboarding.approval_defaults(db)}


@admin_r.post("/{req_id}/approve")
def approve_request(req_id: int, request: Request, body: dict = Body(default={}),
                    admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Issue a licence for a pending request. Returns the signed token to hand over.

    Reuses the same signing path as the admin create() screen (issue_and_store),
    so a storefront-issued licence is identical to a hand-issued one.
    """
    _require_publisher()
    req = db.query(LicenceRequest).filter(LicenceRequest.id == req_id).first()
    if not req:
        raise HTTPException(404, "Request not found")
    if req.status != "pending":
        raise HTTPException(409, f"This request is already {req.status}.")

    days = _days(body)          # honours perpetual, and the falsy-zero care
    seats = _seats(body)
    note = (body.get("note") or f"Storefront request #{req.id}").strip()
    out = issue_for_request(db, req, days=days, seats=seats, note=note, by=admin.id,
                            via="storefront",
                            allow_duplicate=bool(body.get("allow_duplicate")),
                            # Never stops an approval; send
                            # {"reserve_address": false} to skip it.
                            reserve=bool(body.get("reserve_address", True)),
                            request=request)
    lic, links = out["lic"], out["links"]
    return {**_row(lic), "token": out["token"], "emailed": out["emailed"],
            "download_links": links, "reserved_address": out["reserved"],
            "download_link": next(iter(links.values()), "")}


def issue_for_request(db: Session, req: LicenceRequest, *, days: int | None, seats: int,
                      note: str, by: int | None, via: str,
                      allow_duplicate: bool = False, reserve: bool = True,
                      request: Request | None = None) -> dict:
    """Turn a pending request into a licence, a reserved address, a personal
    copy being built, and the email that carries the download.

    The one road for both ways a request is granted: the owner's Approve
    button (`by` is their user id, via "storefront") and "no waiting" after
    the email is confirmed (`by` is None, via "no-waiting"; growth.py). Shared
    so the two cannot drift apart. `via` goes into the audit trail, which is
    also where onboarding.approval_defaults() reads the owner's last choice
    from, and it reads "storefront" only: a licence given with no waiting
    never changes what the Approve screen starts with.

    Raises HTTPException(409) when the email already holds a live licence and
    `allow_duplicate` is not set (issue_and_store). Nothing after the licence
    is written can undo it: the address, the copy and the email each fail
    quietly on their own.

    Raises HTTPException(409) too when the request is no longer pending: one
    request is one licence, however many times the button was pressed.

    Returns {"lic", "token", "links", "reserved", "emailed"}.
    """
    with _granting:
        # Another press may have finished while this one waited for its turn.
        # End this session's read before looking: MySQL shows a transaction
        # the database as it was when that transaction began, so without the
        # commit the request would still read "pending" here, and the email
        # would still read as holding no licence in issue_and_store.
        db.commit()
        db.refresh(req)
        if req.status != "pending":
            raise HTTPException(409, f"This request is already {req.status}.")
        lic, token = issue_and_store(db, name=req.name, email=req.email, days=days,
                                     seats=seats, note=note, created_by=by,
                                     allow_duplicate=allow_duplicate)
        req.status = "approved"
        req.key_id = lic.key_id
        req.handled_at = ist.now()
        req.handled_by = by
        db.commit(); db.refresh(lic)
    audit(db, by, "licence_issue", "licence", lic.id,
          {"label": f"{req.name} ({lic.key_id})", "email": req.email,
           "via": via, "days": days, "seats": seats}, request=request)

    # A free web address in their name, reserved now and carried inside their
    # download, so the copy answers on it from its first start (E7).
    reserved = ""
    if reserve:
        from .licences import reserve_address
        reserved = reserve_address(db, lic)
        db.refresh(lic)

    # Their own copy, with the licence inside, is prepared now so it is usually
    # ready before they open the email (personal_copy.py).
    plats = _platforms_for(req.platform or "", db)
    links = personal_links(db, lic.key_id, plats)
    try:
        from .releases import _current_for
        # When we know their computer, only that copy is built now; the other
        # link still works and builds on its first click.
        known = (req.platform or "").strip().lower() in plats
        for p in (plats[:1] if known else plats):
            personal_copy.ensure(lic.key_id, p, _current_for(p, db).version)
    except Exception as exc:        # never undo an issued licence over this
        print(f"[personal-copy] could not start for {lic.key_id}: {exc}")

    # Email the customer their download, if SMTP is configured. Never let a
    # mail failure undo an already-issued licence.
    emailed = False
    try:
        if mailer.is_configured(db):
            subject, text, html = onboarding.ready_email(
                db, name=req.name, links=links, token=token, brand=app_name(db))
            mailer.enqueue(db, req.email, subject, text, kind="licence", html=html)
            lic.link_sent_at = ist.now()
            db.commit(); db.refresh(lic)
            emailed = True
    except Exception as exc:
        print(f"[licence-request] could not email {lic.key_id}: {exc}")
    return {"lic": lic, "token": token, "links": links, "reserved": reserved,
            "emailed": emailed}


@admin_r.post("/{req_id}/reject")
def reject_request(req_id: int, body: dict = Body(default={}),
                   admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    _require_publisher()
    req = db.query(LicenceRequest).filter(LicenceRequest.id == req_id).first()
    if not req:
        raise HTTPException(404, "Request not found")
    if req.status != "pending":
        raise HTTPException(409, f"This request is already {req.status}.")
    req.status = "rejected"
    req.reject_reason = (body.get("reason") or "").strip()[:200]
    req.handled_at = ist.now()
    req.handled_by = admin.id
    db.commit()
    return {"ok": True}


def _track_visit(db: Session) -> None:
    """Count one open of the public site, per day. Best-effort — a tracking error
    must never stop the page loading."""
    try:
        day = ist.today().isoformat()
        row = db.query(SiteStat).filter(SiteStat.day == day).first()
        if row:
            row.visits = int(row.visits or 0) + 1
        else:
            db.add(SiteStat(day=day, visits=1))
        db.commit()
    except Exception:
        db.rollback()


def _sign_in_here(html: str, db: Session) -> str:
    """Point the page's "Sign in" links at the app, when the app lives elsewhere.

    Every other link on this page is relative and must stay that way — the
    downloads, the licence form and the icons are all served by this same origin.
    Sign in is the one exception: with the website on its own hostname, `href="/"`
    is the storefront itself, so the button would reload the page it is on and
    there would be no way into the app from the website at all.

    Rewritten at serve time rather than written into the file, for the same reason
    public_base_url is not a constant: the address is something the owner changes,
    and a domain hard-coded in the HTML is one more place to miss on the day they
    do. When the two share one address — the normal case — nothing is substituted
    and the relative link is left exactly as it was.
    """
    # No separate website address configured: the page is being served from the
    # app's own origin, "/" already IS the app, and rewriting a relative link into
    # an absolute one would be a change for every installation that never asked
    # for the split.
    if not settings.site_host:
        return html
    base = weburl.public_url(db).rstrip("/")
    if not base:
        return html
    if settings.matches_site_host(weburl.hostname_of(base)):
        return html          # one address serves both; "/" is already right
    return html.replace('href="/"', f'href="{base}/"')


def _page_flags(db: Session) -> dict[str, bool]:
    """Which of a page's optional parts show right now (growth.page_parts)."""
    cfg = growth.read(db)
    return {"video-home": bool(cfg["videos"]["home"]) and growth.video_ready("advert"),
            "video-guide": bool(cfg["videos"]["guide"]) and growth.video_ready("how-to"),
            "confirm": _no_waiting(db, cfg)}


def _with_parts(html: str, db: Session) -> str:
    """The page as the owner's switches on the Growth screen say it should read.

    A fault here must never take the website down with it. The file as it
    stands is a whole and true page (both videos shown, and the words for a
    person approving each request), so that is what is served when the
    switches cannot be read.
    """
    try:
        return growth.page_parts(html, _page_flags(db))
    except Exception as exc:
        db.rollback()
        print(f"[site] could not read the page switches, serving the page as written: {exc}")
        return html


@pages.get("/get", include_in_schema=False)
def storefront_page(db: Session = Depends(get_db)):
    """The download / request-a-licence landing page."""
    if _PAGE.is_file():
        _track_visit(db)
        html = _with_parts(_PAGE.read_text(encoding="utf-8"), db)
        return HTMLResponse(_sign_in_here(html, db))
    raise HTTPException(404, "The storefront page is not available.")


# The two public pages both app stores ask for by URL: the privacy policy, and
# (Google Play) how to delete an account. Plain files beside the storefront,
# read per request like it, so an edit needs no restart.
#
# The setup guide is served the same way. It is not a legal page, only the same
# kind of file: the storefront's menu, its "How it works" section and its footer
# all link to /guide, so a missing file there is three dead links at once.
_LEGAL = {"privacy": _PAGE.parent / "privacy.html",
          "delete-account": _PAGE.parent / "delete-account.html",
          "guide": _PAGE.parent / "guide.html"}


@pages.get("/privacy", include_in_schema=False)
def privacy_page():
    return _legal("privacy")


@pages.get("/delete-account", include_in_schema=False)
def delete_account_page():
    return _legal("delete-account")


@pages.get("/guide", include_in_schema=False)
def guide_page(db: Session = Depends(get_db)):
    """Setting SafeNest up, in five steps, with the how-to video above them.
    Every button it names is a real one: the words come from Welcome.tsx, the
    phone app, onboarding.ready_email and growth.confirm_email."""
    path = _LEGAL["guide"]
    if path.is_file():
        return HTMLResponse(_with_parts(path.read_text(encoding="utf-8"), db))
    raise HTTPException(404, "This page is not available.")


def _legal(name: str):
    path = _LEGAL[name]
    if path.is_file():
        return HTMLResponse(path.read_text(encoding="utf-8"))
    raise HTTPException(404, "This page is not available.")


# Served as a separate file, not inline in the page, because the app's CSP is
# script-src 'self' — inline <script> is blocked, a same-origin file is allowed.
_SCRIPT = _PAGE.parent / "storefront.js"


@pages.get("/storefront.js", include_in_schema=False)
def storefront_script():
    if _SCRIPT.is_file():
        return Response(_SCRIPT.read_text(encoding="utf-8"),
                        media_type="application/javascript")
    raise HTTPException(404, "Not found")


# The Copy button on the Mac download page (_mac_signed_page).
_COPY_SCRIPT = _PAGE.parent / "copy-key.js"


@pages.get("/copy-key.js", include_in_schema=False)
def copy_key_script():
    if _COPY_SCRIPT.is_file():
        return Response(_COPY_SCRIPT.read_text(encoding="utf-8"),
                        media_type="application/javascript")
    raise HTTPException(404, "Not found")


# The play button of the two videos, shared by the home page and the guide.
# A file of its own because the guide must not load storefront.js: that one
# rewrites the page title and fills grids only the home page has.
_VIDEO_SCRIPT = _PAGE.parent / "storefront-video.js"


@pages.get("/storefront-video.js", include_in_schema=False)
def storefront_video_script():
    if _VIDEO_SCRIPT.is_file():
        return Response(_VIDEO_SCRIPT.read_text(encoding="utf-8"),
                        media_type="application/javascript")
    raise HTTPException(404, "Not found")


# Product screenshots for the storefront. Same origin because the page's CSP is
# img-src 'self' — which is also the honest arrangement for a product whose pitch
# is that nothing about you is fetched from anybody else's server.
#
# They live beside the page in backend/storefront/img/, deliberately NOT in
# frontend/dist/: vite empties that directory on every build, which is exactly
# how the AI BIT download site went missing.
_IMG = _PAGE.parent / "img"
_IMG_TYPES = {".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg",
              ".svg": "image/svg+xml"}


@pages.get("/storefront-img/{name}", include_in_schema=False)
def storefront_image(name: str):
    """One image out of that folder, by exact name.

    The name is rebuilt rather than joined, so a crafted "../../backend/.env"
    cannot walk out of the directory — the segment arrives URL-decoded.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.(webp|png|jpg|svg)", name):
        raise HTTPException(404, "Not found")
    path = _IMG / name
    if not path.is_file():
        raise HTTPException(404, "Not found")
    r = FileResponse(str(path), media_type=_IMG_TYPES[path.suffix.lower()])
    # Long cache: the filename changes when the picture does.
    r.headers["Cache-Control"] = "public, max-age=604800"
    return r


# The two videos (the advert and "how to get started"), each with a cover
# picture and a subtitle file. Their own folder and their own route, because
# /storefront-img answers for pictures only. Same origin, as the page's CSP
# asks (media-src 'self').
#
# FileResponse answers Range requests, which an iPhone needs before it will
# play a video at all. HEAD is answered too, for the same reason as /download.
#
# The files are small on purpose (720p, about 6 and 10 MB) and the pages load
# them only when Play is pressed: this website is one home computer behind a
# tunnel, not a video service.
_VIDEO = _PAGE.parent / "video"
_VIDEO_TYPES = {".mp4": "video/mp4", ".webp": "image/webp",
                ".vtt": "text/vtt; charset=utf-8"}


@pages.api_route("/storefront-video/{name}", methods=["GET", "HEAD"],
                 include_in_schema=False)
def storefront_video(name: str):
    """One file out of that folder, by exact name (rebuilt, never joined: see
    storefront_image)."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.(mp4|webp|vtt)", name):
        raise HTTPException(404, "Not found")
    path = _VIDEO / name
    if not path.is_file():
        raise HTTPException(404, "Not found")
    r = FileResponse(str(path), media_type=_VIDEO_TYPES[path.suffix.lower()])
    # Long cache: the filename changes when the video does. Cloudflare then
    # serves most plays from its own copy, which is why plays are counted by
    # the page telling us (video_play below) and not by requests seen here.
    r.headers["Cache-Control"] = "public, max-age=604800"
    return r


@public.post("/video-play")
def video_play(request: Request, body: dict = Body(default={}),
               db: Session = Depends(get_db)):
    """One press of Play on a storefront video, for the Growth page.

    A number per day and per video. No cookie, no id, nothing about who
    pressed: the same kind of count as a page opening (SiteStat).
    """
    rate_limit(request, "video-play", limit=20, window=3600)
    try:
        growth.count_play(db, str(body.get("video") or "")[:16])
    except Exception:            # a count must never be an error on the page
        db.rollback()
    return {"ok": True}


@pages.get("/install-mac.sh", include_in_schema=False)
def install_mac_script(db: Session = Depends(get_db)):
    """The old one-line Terminal installer for macOS, RETIRED on 2 January 2027.

    It installed the UNSIGNED copy and then switched Apple's checks off for it
    (`xattr -cr`, an ad-hoc `codesign`), with nothing to prove what it had
    downloaded: anyone able to change that download would have had their program
    installed and opened, with no warning at all. It existed because the Mac
    copy was not signed. It is signed and notarised by Apple now, and opens with
    a double-click, so the honest thing is to stop offering the way around
    Apple's check. Old instructions still paste this line, so it answers with a
    short message and installs nothing.
    """
    # Nothing from settings reaches bash with a character bash would act on.
    brand = "".join(c for c in bundler._display_name(app_name(db)) if c.isalnum() or c in " -")
    base = (weburl.public_url(db) or settings.public_base_url or "").rstrip("/")
    dmg = "".join(c for c in f"{base}/api/public/download?platform=mac&format=dmg"
                  if c not in "\"$`\\\n\r")
    script = f"""#!/bin/bash
# {brand} for macOS: this Terminal installer is no longer used.
echo ""
echo "  {brand} for Mac is now signed by Apple, so it no longer needs Terminal."
echo "  Nothing was installed. Open this link in Safari and double-click the file:"
echo ""
echo "    {dmg}"
echo ""
echo "  Or use the download link in your {brand} email."
echo ""
exit 1
"""
    return Response(script, media_type="text/x-shellscript")


@pages.get("/.well-known/security.txt", include_in_schema=False)
def security_txt(db: Session = Depends(get_db)):
    """Where to report a security problem, in the standard place (RFC 9116).

    Researchers look here first; without it a report has nowhere to go but a
    public post (missing until 2 January 2027). It points at the support form,
    so no email address is published. `Expires` is always six months ahead,
    because the file is written when it is asked for.
    """
    from datetime import datetime, timedelta, timezone
    base = (weburl.public_url(db) or settings.public_base_url or "").rstrip("/")
    expires = (datetime.now(timezone.utc) + timedelta(days=182)).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = (f"Contact: {base}/get#support\n"
            f"Expires: {expires}\n"
            "Preferred-Languages: en\n"
            f"Canonical: {base}/.well-known/security.txt\n")
    return Response(text, media_type="text/plain; charset=utf-8")
