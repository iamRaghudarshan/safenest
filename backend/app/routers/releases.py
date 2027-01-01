"""Publishing a new version, and letting copies already out there fetch it.

THE PUBLISHER SIDE of updates.py. Two audiences, one file:

  * the operator, who builds a version and releases it to everyone, and
  * a customer's copy, which asks what the current version is and downloads it.

The customer-facing half is on `public`, alongside the licence check and the
announcements feed, because it is reached by copies that are not signed in to
this server and never will be. It is keyed on the licence id and refuses anyone
whose licence is not live: an update is part of what a licence pays for.
"""
import shutil
from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from .. import bundler, ist, licensing, updates, weburl
from ..config import settings
from ..database import get_db, release
from ..helpers import audit
from ..models import Broadcast, License, Release, User
from ..ratelimit import rate_limit
from ..security import require_admin

router = APIRouter(prefix="/api/releases", tags=["releases"])
public = APIRouter(prefix="/api/licence", tags=["releases"])


def _require_publisher():
    if not settings.is_publisher:
        from .branding import app_name
        raise HTTPException(409, f"This copy of {app_name()} cannot publish "
                                 "releases — it has no signing key.")


def _releases_dir() -> Path:
    d = bundler.PROJECT_ROOT / "releases"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _row(r: Release) -> dict:
    return {
        "id": r.id,
        "version": r.version,
        "notes": r.notes or "",
        "filename": r.filename,
        "size_bytes": r.size_bytes or 0,
        "size_mb": round((r.size_bytes or 0) / 1048576, 1),
        "sha256": (r.sha256 or "")[:12],
        "platform": r.platform,
        "is_current": bool(r.is_current),
        "published_at": ist.fmt(r.published_at),
        "available": bool(r.path and Path(r.path).is_file()),
    }


@router.get("")
def listing(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.query(Release).order_by(Release.id.desc()).all()
    live = db.query(License).filter(License.revoked_at.is_(None)).count()
    return {"releases": [_row(r) for r in rows],
            "running": updates.current_version(),
            "customers": live,
            "can_publish": settings.is_publisher}


@router.post("")
def publish(request: Request, body: dict = Body(...),
            admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Package the compiled build as a release and sign a manifest for it.

    Takes what is in dist-app right now, so the thing customers receive is the
    thing that was tested here — not a rebuild that happens to be running the same
    source. `bundler.compiled_available()` refuses if there is nothing built,
    rather than quietly publishing an empty archive.
    """
    _require_publisher()
    version = (body.get("version") or "").strip()
    notes = (body.get("notes") or "").strip()
    if not version:
        raise HTTPException(422, "Give it a version, like 2.1")
    # Every platform there is a build for, in one go. Publishing one at a time
    # meant "release 2.4" quietly meant "release 2.4 for Windows", and the Mac
    # half stayed on whatever was last done — which is how a Mac customer ends up
    # being offered a Windows program.
    wanted = body.get("platforms") or bundler.ready_platforms()
    wanted = [p for p in wanted if p in bundler.TEMPLATES]
    if not wanted:
        raise HTTPException(409, "There is no compiled build to release. Run:\n"
                                 "  python packaging/build_exe.py --native")
    existing = {r.platform for r in
                db.query(Release).filter(Release.version == version).all()}
    todo = [p for p in wanted if p not in existing]
    if not todo:
        raise HTTPException(409, f"Version {version} has already been published "
                                 f"for {', '.join(sorted(existing))}. Use a new "
                                 "number — copies decide by comparing it with "
                                 "what they are running.")

    out = _releases_dir()
    now = ist.now()
    rows = []
    for plat in todo:
        stem = f"{bundler.current_app_name()}-{version}-{plat}".replace(" ", "-")
        if plat == bundler.MAC:
            # Copied, not repacked. The Mac build arrives from CI as a tar.gz and
            # must stay one: a zip cannot hold the symlinks inside
            # Python.framework, and flattening them makes macOS refuse to load
            # the app at all — on the customer's machine, not here.
            src = bundler.mac_tarball()
            if not src.is_file():
                raise HTTPException(409, "There is no Mac build to release. Run "
                                         "Get Mac Build.bat first.")
            archive = out / f"{stem}.tar.gz"
            archive.unlink(missing_ok=True)
            shutil.copy2(src, archive)
            # The bare copy above is the UPDATE artifact (updates.unpack resolves it
            # and keeps the customer's own .app name). Separately, build the WEBSITE
            # download: the same app renamed to the brand, with a one-click installer
            # and a README, so a fresh download opens instead of being quarantined as
            # a bare unsigned .app. Served by storefront.public_download; sibling of
            # the release by naming convention. Non-fatal if it cannot be built.
            try:
                bundler.build_mac_release(out / f"{stem}-installer.tar.gz")
            except Exception as exc:  # pragma: no cover - never block a release on it
                (out / f"{stem}-installer.tar.gz").unlink(missing_ok=True)
                print(f"[release] mac installer variant not built: {exc}")
        else:
            if not bundler.compiled_available(plat):
                raise HTTPException(409, "There is no compiled Windows build to "
                                         "release. Run:\n"
                                         "  python packaging/build_exe.py --native")
            archive = out / f"{stem}.zip"
            archive.unlink(missing_ok=True)
            # Zipped straight from the compiled folder. The customer's own data
            # folder is not in there — dist-app has no data/ — so an update cannot
            # carry anyone's records to anyone else.
            src = bundler.compiled_dir(plat)
            shutil.make_archive(str(archive.with_suffix("")), "zip",
                                root_dir=str(src.parent), base_dir=src.name)
            # The bare zip above is the UPDATE artifact (top-level App\App.exe, which
            # the swap expects). Separately build the WEBSITE download: the app renamed
            # to the brand (SafeNest.exe) with a README about the SmartScreen prompt,
            # so a fresh download is branded and explained. Served by
            # storefront.public_download. Non-fatal if it cannot be built.
            try:
                bundler.build_windows_release(out / f"{stem}-installer.zip")
            except Exception as exc:  # pragma: no cover - never block a release on it
                (out / f"{stem}-installer.zip").unlink(missing_ok=True)
                print(f"[release] windows installer variant not built: {exc}")

        sha = updates.digest(archive)
        size = archive.stat().st_size
        token, _payload = updates.sign(settings.license_signing_key_hex,
                                       version=version, sha256=sha, size=size,
                                       notes=notes, filename=archive.name)
        rel = Release(version=version, notes=notes, filename=archive.name,
                      path=str(archive), size_bytes=size, sha256=sha,
                      manifest=token, platform=plat, is_current=0,
                      published_at=now, published_by=admin.id, created_at=now)
        db.add(rel)
        db.commit()
        db.refresh(rel)
        audit(db, admin.id, "release_publish", "release", rel.id,
              {"label": f"{version} ({plat})", "size": size}, request=request)
        rows.append(rel)

    first = _row(rows[0])
    return {**first, "published": [_row(r) for r in rows],
            "platforms": [r.platform for r in rows]}


@router.post("/{release_id}/release-to-all")
def release_to_all(release_id: int, request: Request, body: dict = Body(default={}),
                   admin: User = Depends(require_admin),
                   db: Session = Depends(get_db)):
    """Make this the version every licensed copy is offered.

    Also posts an announcement, because the copies poll for those already and a
    person who is told "version 2.1 is ready" understands what the update prompt
    in their app is for. Silent is worse: an app that suddenly offers to replace
    itself, with no word from anyone, is exactly what people are taught to refuse.
    """
    _require_publisher()
    rel = db.query(Release).filter(Release.id == release_id).first()
    if not rel:
        raise HTTPException(404, "No such release")

    # Every platform's copy of this version, so "release 2.4" reaches Mac and
    # Windows customers together. Releasing one row used to clear `is_current`
    # across all platforms, so offering the Windows build withdrew the Mac one.
    group = db.query(Release).filter(Release.version == rel.version).all()
    group = [r for r in group if r.path and Path(r.path).is_file()]
    if not group:
        raise HTTPException(409, "That release's file is missing from this "
                                 "computer, so nobody could download it.")
    for r in group:
        db.query(Release).filter(Release.is_current == 1,
                                 Release.platform == r.platform,
                                 Release.id != r.id).update({"is_current": 0})
        r.is_current = 1
    db.commit()
    rel = group[0]

    told = 0
    if body.get("announce", True):
        now = ist.now()
        # Matches how every other broadcast is written — audience "all", and the
        # version in app_version, which is the column that exists for exactly this.
        msg = Broadcast(kind="update", audience="all",
                        app_version=rel.version[:20],
                        title=f"Version {rel.version} is available",
                        body=(rel.notes or "").strip()
                        or f"Open {bundler.current_app_name()} and choose "
                           "Check for updates to install it.",
                        created_at=now, created_by=admin.id)
        db.add(msg)
        db.commit()
        told = db.query(License).filter(License.revoked_at.is_(None)).count()

    audit(db, admin.id, "release_to_all", "release", rel.id,
          {"label": rel.version, "customers": told}, request=request)
    return {**_row(rel), "announced_to": told}


@router.delete("/{release_id}")
def withdraw(release_id: int, request: Request,
             admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Stop offering a release. The file and the record are both kept."""
    rel = db.query(Release).filter(Release.id == release_id).first()
    if not rel:
        raise HTTPException(404, "No such release")
    rel.is_current = 0
    db.commit()
    audit(db, admin.id, "release_withdraw", "release", rel.id,
          {"label": rel.version}, request=request)
    return _row(rel)


# ------------------------------------------------- what a customer's copy asks
def _live_licence(key_id: str, db: Session) -> License | None:
    """The licence, or None when it is unknown OR withdrawn.

    The two used to answer differently (404 "Unknown licence" against 403
    "withdrawn"), which made these unauthenticated routes a way to test whether
    a key id exists — something /check deliberately refuses to reveal. The
    customer's copy reads only `available` from /update, so one indistinct
    answer costs it nothing.
    """
    lic = db.query(License).filter(License.key_id == (key_id or "")[:16]).first()
    if not lic or lic.revoked_at:
        return None
    return lic


def _current_for(platform: str, db: Session) -> Release | None:
    """The release being offered to copies of this platform.

    A Windows zip is not an update for a Mac and a .app is not one for Windows,
    so "the current release" is a question that only means anything once you say
    which kind of machine is asking. Before this there was one current release for
    everybody, and it was whichever the publisher happened to build last -- a Mac
    customer pressing update downloaded 317 MB of Windows program, which the
    installer then refused. Correctly, but after the whole download.

    A copy that does not say (anything older than 2.4) is answered with Windows,
    which is exactly what it would have been given before. Older Mac copies are no
    worse off than they already were, and their installer still refuses.
    """
    plat = (platform or "").strip().lower()
    if plat not in bundler.TEMPLATES:
        plat = bundler.WINDOWS
    return (db.query(Release)
            .filter(Release.is_current == 1, Release.platform == plat)
            .order_by(Release.id.desc()).first())


@public.get("/update/{key_id}")
def offered(key_id: str, request: Request, platform: str = "", seal: str = "",
            db: Session = Depends(get_db)):
    """The current release, as a signed manifest. Called by customers' copies.

    Returns the manifest and a download address, and nothing else. The copy checks
    the signature itself; this endpoint being wrong, or impersonated, cannot make
    it install anything.
    """
    rate_limit(request, "update-check", limit=60, window=60)
    if _live_licence(key_id, db) is None:
        return {"available": False}
    rel = _current_for(platform, db)
    if not rel:
        return {"available": False}
    base = weburl.public_url(db).rstrip("/")
    if seal:
        # A Mac copy that carries Apple's seal says so. It may only be handed
        # the copy Apple signed: the ordinary archive would have to be re-signed
        # on the customer's Mac, which strips the seal. No signed copy of this
        # version yet means no update yet, and the reply says why.
        offer = _sealed_offer(rel) if (seal == "apple" and rel.platform == "mac") else None
        if offer is None:
            return {"available": False, "seal": seal,
                    "reason": "The signed copy of the newest version is not ready yet."}
        return {**offer, "notes": rel.notes or "", "platform": rel.platform, "seal": "apple",
                "url": f"{base}/api/licence/download/{key_id}?platform=mac&seal=apple"}
    return {
        "available": True,
        "version": rel.version,
        "notes": rel.notes or "",
        "size_bytes": rel.size_bytes or 0,
        "manifest": rel.manifest,
        "platform": rel.platform,
        "url": f"{base}/api/licence/download/{key_id}?platform={rel.platform}",
    }


#: (path, size, mtime) of a signed tar -> its signed manifest, so 170 MB is
#: hashed once and not on every update check.
_SEALED: dict = {}


def _sealed_offer(rel) -> dict | None:
    """The update manifest for the Apple-signed copy of this release, or None."""
    from .. import mac_signed
    tar = mac_signed.tarball(rel.version)
    if tar is None or not settings.license_signing_key_hex:
        return None
    st = tar.stat()
    key = (str(tar), st.st_size, st.st_mtime_ns)
    if key not in _SEALED:
        token, _ = updates.sign(settings.license_signing_key_hex, version=rel.version,
                                sha256=updates.digest(tar), size=st.st_size,
                                notes=rel.notes or "", filename=tar.name)
        _SEALED.clear()
        _SEALED[key] = token
    return {"available": True, "version": rel.version, "size_bytes": st.st_size,
            "manifest": _SEALED[key]}


@public.get("/download/{key_id}")
def download(key_id: str, request: Request, platform: str = "", seal: str = "",
             db: Session = Depends(get_db)):
    """The release file itself."""
    rate_limit(request, "update-download", limit=6, window=600)
    lic = _live_licence(key_id, db)
    rel = _current_for(platform, db) if lic else None
    if not rel or not (rel.path and Path(rel.path).is_file()):
        raise HTTPException(404, "No release is available")
    if seal:
        from .. import mac_signed
        tar = (mac_signed.tarball(rel.version)
               if seal == "apple" and rel.platform == "mac" else None)
        if tar is None:
            raise HTTPException(404, "No release is available")
        release(db)
        return FileResponse(str(tar), filename=tar.name, media_type="application/gzip")
    # A Mac release is a tar.gz, because a zip cannot carry the symlinks inside
    # Python.framework and the code signature seals that structure.
    kind = ("application/gzip" if rel.filename.endswith(".tar.gz")
            else "application/zip")
    rel_path, rel_name = rel.path, rel.filename
    # A release is ~190 MB; free the pooled connection before it streams.
    release(db)
    return FileResponse(rel_path, filename=rel_name, media_type=kind)
