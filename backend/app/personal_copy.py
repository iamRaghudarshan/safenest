"""A customer's own download: the released app with their licence already inside.

WHY THIS EXISTS
The approval email used to carry a long licence key to copy into the app, and that
paste is where new customers slipped up. Now the email carries a personal link
instead. It serves the CURRENT RELEASE with that customer's `licence.key` added,
so the copy opens already activated and there is nothing to type.

WHAT IT IS BUILT FROM
The released files (the Release row's archive), never dist-app. dist-app may hold a
newer build that is still being tested; handing that to a customer because they
happened to be approved that afternoon is exactly the mistake this avoids.

HOW IT IS SERVED
Building a copy takes a minute or two, longer than Cloudflare holds a request open,
so copies are made on a background thread: started at approval time, and again on
demand if the release has moved on since. Until it is ready the link answers with a
page that refreshes itself.

THE LINK
`<kid>.<expiry>.<signature>`, an HMAC under a key derived from jwt_secret with its
own label, so it can never be mistaken for a sign-in token or the reverse. It
grants nothing the emailed licence key did not already grant, and it is refused
once the licence is revoked or suspended.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import shutil
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from . import bundler, installer
from .config import settings

LINK_DAYS = 30
#: Built copies older than this are deleted; a link after that rebuilds on demand.
KEEP_DAYS = 14

_jobs: dict[tuple, str] = {}        # (kid, platform, version) -> "building" | error text
_lock = threading.Lock()
_queue: list[tuple] = []
_worker: threading.Thread | None = None


# ---------------------------------------------------------------- the link
def _key() -> bytes:
    return hashlib.sha256(b"safenest/personal-download/v1|" +
                          settings.jwt_secret.encode()).digest()


def _sig(msg: str) -> str:
    mac = hmac.new(_key(), msg.encode(), hashlib.sha256).digest()[:18]
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def make_link_token(kid: str, days: int = LINK_DAYS, now: float | None = None) -> str:
    exp = int((now or time.time()) + days * 86400)
    body = f"{kid}.{exp}"
    return f"{body}.{_sig(body)}"


def link_token_state(token: str, now: float | None = None) -> tuple[str | None, bool]:
    """(licence key id, expired). The key id is None for a forged or broken link.

    An EXPIRED link still proves which licence it was made for: the signature
    covers the key id and the expiry together, so only this server could have
    written it. That is what lets the expired page offer "email me a new link"
    without asking who is there. It proves nothing more than that, so the new
    link is only ever sent to the licence's own email address.
    """
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or not parts[0] or not parts[1].isdigit():
        return None, False
    kid, exp, sig = parts
    # Bytes, not str: compare_digest raises on a non-ASCII str, and this is a
    # path segment anyone can type.
    if not hmac.compare_digest(sig.encode("utf-8", "replace"),
                               _sig(f"{kid}.{exp}").encode()):
        return None, False
    return kid, int(exp) < (now or time.time())


def read_link_token(token: str, now: float | None = None) -> str | None:
    """The licence key id the link is for, or None if it is forged or expired."""
    kid, expired = link_token_state(token, now)
    return None if expired else kid


#: Downloads one link may start. A family reinstalling, a download that broke
#: half way, and a mail scanner opening the link all fit. A link that was
#: forwarded around or posted somewhere runs out, and whoever holds it is
#: offered a new one, sent only to the licence's own email address.
LINK_USES = 6


def _uses_key(token: str) -> str:
    return "my-copy-uses:" + (token or "").strip().split(".")[-1][:40]


def link_uses(token: str) -> int:
    """Downloads started through this link so far."""
    from . import shared_state
    return int(shared_state.get(_uses_key(token)) or 0)


def note_link_use(token: str, now: float | None = None) -> int:
    """Count one more download started through this link. Kept until the link
    itself expires. Returns the count so far."""
    from . import shared_state
    parts = (token or "").strip().split(".")
    exp = int(parts[1]) if len(parts) == 3 and parts[1].isdigit() else 0
    ttl = max(3600.0, exp - (now or time.time()))

    def bump(cur):
        n = int(cur or 0) + 1
        return n, n
    return shared_state.update(_uses_key(token), bump, ttl=ttl)


# ---------------------------------------------------------------- the files
def _root() -> Path:
    d = bundler.PROJECT_ROOT / "releases" / "personal"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe(kid: str) -> str:
    return "".join(c for c in kid if c.isalnum() or c in "-_")[:40] or "x"


def copy_path(kid: str, platform: str, version: str, ext: str | None = None) -> Path:
    """Where a copy is kept. Windows is a Setup.exe when this computer can make
    one (installer.py) and a zip when it cannot; `ext` names one outright."""
    if ext is None:
        ext = (".tar.gz" if platform == bundler.MAC
               else ".exe" if installer.available() else ".zip")
    return _root() / _safe(kid) / f"{platform}-{version}{ext}"


def built_path(kid: str, platform: str, version: str) -> Path | None:
    """The copy that is on disk for this version, in whichever form, or None.

    Either Windows form is a complete copy, so a zip made before Setup.exe
    existed (or when the installer could not be compiled) is still served
    rather than making the customer wait for a rebuild.
    """
    exts = (".tar.gz",) if platform == bundler.MAC else (".exe", ".zip")
    for ext in exts:
        p = copy_path(kid, platform, version, ext)
        if p.is_file():
            return p
    return None


def download_name(platform: str, path: Path | None = None) -> str:
    brand = bundler._display_name(bundler.current_app_name())
    if platform == bundler.MAC:
        return f"{brand}-for-Mac.tar.gz"
    if path is not None and path.suffix.lower() == ".exe":
        return f"{brand}-Setup.exe"
    return f"{brand}-for-Windows.zip"


def media_type(path: Path) -> str:
    name = path.name.lower()
    return ("application/gzip" if name.endswith(".tar.gz")
            else "application/vnd.microsoft.portable-executable" if name.endswith(".exe")
            else "application/zip")


def status(kid: str, platform: str, version: str) -> str:
    """"ready", "building", or an error sentence."""
    if built_path(kid, platform, version) is not None:
        return "ready"
    return _jobs.get((kid, platform, version)) or "missing"


# ---------------------------------------------------------------- building
def _build(kid: str, platform: str, version: str, release_path: Path,
           licence_token: str) -> Path:
    target = copy_path(kid, platform, version)
    tmp = Path(tempfile.mkdtemp(prefix="personal-copy-"))
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if platform == bundler.MAC:
            res = bundler.build_licensed(platform, licence_token, out_root=tmp / "out",
                                         tarball=release_path, version=version)
        else:
            # The released Windows archive is the compiled folder zipped with
            # `App/` at the top (releases.publish), so it unpacks straight into
            # a source build_licensed can copy from.
            with zipfile.ZipFile(release_path) as z:
                for name in z.namelist():
                    if name.startswith("/") or ".." in Path(name).parts:
                        raise ValueError(f"unsafe entry in release archive: {name}")
                z.extractall(tmp / "src")
            src = next((p for p in (tmp / "src").iterdir() if p.is_dir()), None)
            if src is None:
                raise FileNotFoundError("the release archive holds no app folder")
            res = bundler.build_licensed(platform, licence_token, out_root=tmp / "out",
                                         source=src, version=version)
            if target.suffix == ".exe":
                # One Setup.exe instead of a zip to unpack. If it cannot be made
                # the zip is a complete copy too, so the customer gets that
                # rather than nothing.
                try:
                    return installer.build(
                        source=Path(res["folder"]), target=target,
                        brand=bundler._display_name(res["app_name"]),
                        exe_name=res["launcher"], version=version,
                        icon_png=bundler.PROJECT_ROOT / "packaging" / "brand" / "icon-512.png")
                except Exception as exc:
                    print(f"[personal-copy] no Setup.exe for {kid}, sending the zip: {exc}")
                    target = copy_path(kid, platform, version, ".zip")
        part = target.with_name(target.name + ".part")
        shutil.move(res["zip"], part)
        part.replace(target)            # appears whole or not at all
        return target
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _cleanup(keep: set[Path]) -> None:
    """Old versions and old copies go; the one just built stays."""
    cutoff = time.time() - KEEP_DAYS * 86400
    for f in _root().glob("*/*"):
        if f in keep:
            continue
        try:
            if f.name.endswith(".part") or f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def _run() -> None:
    global _worker
    from .database import SessionLocal
    from .models import License, Release
    while True:
        with _lock:
            if not _queue:
                _worker = None
                return
            kid, platform, version = _queue.pop(0)
        key = (kid, platform, version)
        db = SessionLocal()
        try:
            lic = db.query(License).filter(License.key_id == kid).first()
            rel = (db.query(Release)
                   .filter(Release.platform == platform, Release.version == version)
                   .order_by(Release.id.desc()).first())
            if not lic or not lic.token:
                raise ValueError("No licence with that key")
            if not rel or not rel.path or not Path(rel.path).is_file():
                raise FileNotFoundError("That release's file is missing")
            # Only the licence goes in. A web address reserved for them is
            # NOT carried: the copy asks for it on its first start
            # (reserved_address.py), because a file cannot know which computer
            # it was installed on or whether the name has changed since.
            token, rpath = lic.token, Path(rel.path)
        except Exception as exc:
            _jobs[key] = str(exc)[:200]
            db.close()
            continue
        db.close()
        try:
            built = _build(kid, platform, version, rpath, token)
            _jobs.pop(key, None)
            print(f"[personal-copy] ready: {built.name} for {kid}")
            _cleanup({built})
        except Exception as exc:
            _jobs[key] = f"Could not prepare the download: {exc}"[:200]
            print(f"[personal-copy] {kid} {platform} failed: {exc}")


def ensure(kid: str, platform: str, version: str) -> str:
    """Start building this copy if it is neither built nor being built."""
    global _worker
    st = status(kid, platform, version)
    if st == "ready":
        return st
    key = (kid, platform, version)
    with _lock:
        if _jobs.get(key) == "building":
            return "building"
        _jobs[key] = "building"
        _queue.append(key)
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, daemon=True, name="personal-copy")
            _worker.start()
    return "building"
