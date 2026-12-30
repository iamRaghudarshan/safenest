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
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from sqlalchemy.orm import Session

from .. import bundler, ist, licensing, mailer, onboarding, personal_copy, weburl
from ..config import settings
from ..database import SessionLocal, get_db, release
from ..helpers import audit
from ..models import LicenceRequest, SiteStat, User
from ..ratelimit import client_ip, rate_limit
from ..helpers import one_line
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
def public_download(request: Request, platform: str = "", db: Session = Depends(get_db)):
    """Serve the current GENERIC build to an anonymous visitor.

    No licence key involved: the download is the software, and the customer
    activates it afterwards with the key they were issued. Reuses the same
    'current release for this platform' logic the update path uses, minus the
    per-licence check that guards the customer update download.
    """
    rate_limit(request, "public-download", limit=30, window=3600)
    # Only the platforms the page links to. An unrecognised value used to fall
    # through to the Windows build, so any string at all produced a download —
    # harmless in itself, but it made every scanner's junk input look like a
    # working endpoint. Empty still means "the default", as it always did.
    platform = (platform or "").strip().lower()
    if platform and platform != "android" and platform not in bundler.TEMPLATES:
        raise HTTPException(404, "No download is available for that platform.")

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

    path, filename = Path(rel.path), rel.filename
    # A ~190 MB download over a home uplink takes minutes; it must not hold a
    # pooled database connection for all of them (database.release).
    release(db)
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
        '.c{background:#fff;border-radius:18px;padding:28px 26px;max-width:440px;'
        'box-shadow:0 10px 30px rgba(22,86,198,.12)}h1{font-size:21px;margin:0 0 8px;color:#1656C6}'
        'h1.ok{color:#15803D}'
        'p{margin:6px 0;color:#334155}p.h{font-size:13.5px;color:#475569}'
        '.s{width:34px;height:34px;border:4px solid #DBE6FB;'
        'border-top-color:#1656C6;border-radius:50%;animation:r 1s linear infinite;margin-bottom:14px}'
        'form{margin:16px 0 10px}'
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
    the licence is revoked or suspended, and it expires after 30 days.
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
    rel = _current_for(platform, db)
    if not rel or not (rel.path and Path(rel.path).is_file()):
        return _page("Not available", f"<h1>Not available yet</h1><p>{brand} for "
                     f"{platform.title()} is not ready to download. Please try again later.</p>")
    version = rel.version
    release(db)
    st = personal_copy.ensure(kid, platform, version)
    if st == "ready":
        path = personal_copy.built_path(kid, platform, version)
        if _starts_the_file(request):
            _note_download(kid, platform)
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


def _renew_offer(db: Session, lic, token: str) -> HTMLResponse:
    """An expired link that is genuinely ours: offer to email a new one.

    A form, because the page may run no script (CSP) and because a new email
    must never be sent by merely opening a link: mail scanners and link
    previews open every link they see.
    """
    import html as _h
    if not mailer.is_configured(db):
        return _expired_page()          # nothing can be sent; the old advice stands
    to = _h.escape(onboarding.mask_email(lic.email))
    action = f"/api/public/my-copy/{_h.escape(token, quote=True)}/renew"
    return _page("Link expired",
                 "<h1>This link has expired</h1>"
                 "<p>Download links work for 30 days. We can send you a new one.</p>"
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
    # Android is a standalone APK in releases/, not a desktop Release row.
    apk = bundler.PROJECT_ROOT / "releases" / "SafeNest-android.apk"
    plats["android"] = ({"available": True, "version": "",
                         "size_bytes": apk.stat().st_size}
                        if apk.is_file() else {"available": False})
    return {"app_name": app_name(db), "platforms": plats}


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

    # One open request per email: a second press, or a spammer, must not pile up
    # duplicate rows for the same person. Idempotent to the visitor either way.
    existing = (db.query(LicenceRequest)
                .filter(LicenceRequest.email == email,
                        LicenceRequest.status == "pending").first())
    if not existing:
        message = (body.get("message") or "").strip()[:500]
        # The page does not say which computer they are on, so read it from the
        # browser: it decides which download the approval email leads with.
        platform = ((body.get("platform") or "").strip().lower()[:16]
                    or onboarding.platform_from_user_agent(request.headers.get("user-agent")))
        req = LicenceRequest(
            name=name, email=email, message=message, platform=platform,
            status="pending",
            source_ip=client_ip(request)[:45],
            created_at=ist.now())
        db.add(req)
        db.commit()
        # Tell the publisher a new request came in, with a button that opens the
        # approve screen. To / CC / BCC come from Administration -> Email / SMTP.
        try:
            subject, text, html = onboarding.request_alert(db, req)
            mailer.enqueue_alert(db, subject, text, kind="request", html=html)
        except Exception as exc:        # the request is saved; never fail it over mail
            print(f"[licence-request] could not queue the alert: {exc}")
        # And tell the person who asked that it arrived, so the wait is not
        # silent. Only for a NEW request: pressing twice sends one email, and
        # one open request per address means nobody can be flooded through it.
        try:
            if mailer.is_configured(db):
                subject, text, html = onboarding.request_received(db, req)
                mailer.enqueue(db, email, subject, text, kind="request-ack", html=html)
        except Exception as exc:
            print(f"[licence-request] could not queue the acknowledgement: {exc}")
    return {"ok": True, "queued": True}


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
    out = []
    for r in rows:
        row = _request_row(r)
        if r.status == "pending":
            # Approving somebody who already holds a licence is refused, so say
            # so before the button is pressed rather than after.
            held = onboarding.existing_licence(db, r.email)
            row["existing"] = ({"id": held.id, "key_id": held.key_id, "name": held.name}
                               if held else None)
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
    lic, token = issue_and_store(db, name=req.name, email=req.email, days=days,
                                 seats=seats, note=note, created_by=admin.id,
                                 allow_duplicate=bool(body.get("allow_duplicate")))
    req.status = "approved"
    req.key_id = lic.key_id
    req.handled_at = ist.now()
    req.handled_by = admin.id
    db.commit(); db.refresh(lic)
    audit(db, admin.id, "licence_issue", "licence", lic.id,
          {"label": f"{req.name} ({lic.key_id})", "email": req.email,
           "via": "storefront", "days": days, "seats": seats}, request=request)

    # A free web address in their name, reserved now and carried inside their
    # download, so the copy answers on it from its first start (E7). Never
    # stops an approval; send {"reserve_address": false} to skip it.
    reserved = ""
    if body.get("reserve_address", True):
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
    return {**_row(lic), "token": token, "emailed": emailed, "download_links": links,
            "reserved_address": reserved,
            "download_link": next(iter(links.values()), "")}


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


@pages.get("/get", include_in_schema=False)
def storefront_page(db: Session = Depends(get_db)):
    """The download / request-a-licence landing page."""
    if _PAGE.is_file():
        _track_visit(db)
        return HTMLResponse(_sign_in_here(_PAGE.read_text(encoding="utf-8"), db))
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
def guide_page():
    """Setting SafeNest up, in six steps. Every button it names is a real one:
    the words come from Welcome.tsx, the phone app and onboarding.ready_email."""
    return _legal("guide")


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


@pages.get("/install-mac.sh", include_in_schema=False)
def install_mac_script(db: Session = Depends(get_db)):
    """A one-line Terminal installer for macOS — the reliable way to install an app
    Apple has not notarised.

    THE PROBLEM. macOS quarantines anything a BROWSER downloads. An app that is not
    signed with an Apple 'Developer ID' certificate AND notarised then reads as
    'damaged' (Apple silicon) or 'unidentified developer', and recent macOS removed
    the right-click -> Open bypass. Even the installer .command is itself blocked,
    because it too was quarantined by the browser.

    THE FIX WITHOUT AN APPLE ACCOUNT. Files fetched with `curl` are NOT quarantined
    (only apps that opt into LSFileQuarantine, i.e. browsers, set the flag). So the
    customer pastes ONE line; curl fetches this script (unquarantined), which curls
    the app (unquarantined), strips any stray attribute, ad-hoc re-signs, moves it to
    Applications and opens it. No Gatekeeper block, no Terminal spelunking.

    The proper fix is notarisation (see .github/workflows/build-mac.yml) — then a
    plain double-click works and this is unnecessary.
    """
    brand = bundler._display_name(app_name(db))
    base = (weburl.public_url(db) or settings.public_base_url or "").rstrip("/")
    dl = f"{base}/api/public/download?platform=mac"
    script = f"""#!/bin/bash
# {brand} installer for macOS. Run via curl so the app is never quarantined.
set -e
BRAND="{brand}"
URL="{dl}"
# Supported on Apple Silicon (arm64), macOS 11+. Fail CLEARLY on anything else
# rather than installing an app the Mac cannot launch and leaving a cryptic crash.
ARCH="$(uname -m)"
if [ "$ARCH" != "arm64" ]; then
  echo ""
  echo "  $BRAND runs on Apple Silicon Macs (M1, M2, M3 or newer)."
  echo "  This Mac reports $ARCH, which looks like an older Intel Mac and is not supported."
  echo ""
  exit 1
fi
OSMAJ="$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)"
if [ -z "$OSMAJ" ]; then OSMAJ=0; fi
if [ "$OSMAJ" -lt 11 ]; then
  echo ""
  echo "  $BRAND needs macOS 11 (Big Sur) or newer. Please update macOS and try again."
  echo ""
  exit 1
fi
echo ""
echo "  Installing $BRAND for macOS..."
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "  Downloading..."
curl -fL# "$URL" -o "$TMP/app.tar.gz"
echo "  Unpacking..."
tar -xzf "$TMP/app.tar.gz" -C "$TMP"
APP="$(/usr/bin/find "$TMP" -maxdepth 3 -name "$BRAND.app" -type d | head -1)"
if [ -z "$APP" ]; then echo "  Could not find $BRAND.app in the download."; exit 1; fi
echo "  Setting up..."
xattr -cr "$APP" 2>/dev/null || true
codesign --force --deep -s - "$APP" 2>/dev/null || true
DEST="/Applications/$BRAND.app"
rm -rf "$DEST" 2>/dev/null || true
if ! cp -R "$APP" /Applications/ 2>/dev/null; then
  # No permission for /Applications (a standard, non-admin Mac account). Install
  # into the user's OWN Applications folder instead. NEVER run from $TMP: the trap
  # above deletes it the instant this script exits, which yanks the app out from
  # under itself and it simply "will not open".
  mkdir -p "$HOME/Applications"
  DEST="$HOME/Applications/$BRAND.app"
  rm -rf "$DEST" 2>/dev/null || true
  if ! cp -R "$APP" "$HOME/Applications/" 2>/dev/null; then
    echo "  Could not install $BRAND. Check you have space and try again."
    exit 1
  fi
  echo "  Installed to your personal Applications folder (~/Applications)."
fi
xattr -cr "$DEST" 2>/dev/null || true
codesign --force --deep -s - "$DEST" 2>/dev/null || true
open "$DEST"
echo ""
echo "  $BRAND is installed. Open it from Applications from now on."
echo ""
"""
    return Response(script, media_type="text/x-shellscript")
