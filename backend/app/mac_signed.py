"""The Mac copy signed by Apple, as this server hands it out.

A signed copy is not made here. A job signs the Mac copy the website serves and
has Apple check it, and packaging/fetch_mac_signed.py brings the result back and
keeps it in releases/mac-signed/<version>/ only after comparing it with the
original (CLAUDE.md, "The Mac copy signed by Apple"). So a file in that folder
has been checked once already.

This is the server's half: find the disk image for a version, and make sure it
is still the file that was checked before anyone is given it. The signing job's
own SHA256SUMS.txt is kept beside the files, so the check is the file's hash
against that list. A half-copied or replaced file is not served.

One signed copy is one app for everybody. It carries no licence, so whoever
opens it pastes their licence key once. That is why it is offered beside the
personal download and not in place of it.

On a customer's copy there is no such folder, and every answer here is None.
"""
from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path

from . import bundler

#: A version becomes a folder name here, so only what a version looks like passes.
_VERSION = re.compile(r"[0-9][0-9.]{0,30}")

_checked: dict[tuple, bool] = {}      # (path, size, changed at) -> its hash agreed
_lock = threading.Lock()


def _folder(version: str) -> Path | None:
    version = (version or "").strip()
    if not _VERSION.fullmatch(version):
        return None
    return bundler.PROJECT_ROOT / "releases" / "mac-signed" / version


def _listed_hash(folder: Path, name: str) -> str:
    """The sha256 the signing job wrote down for `name`, or ""."""
    try:
        text = (folder / "SHA256SUMS.txt").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    for line in text.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[1].strip().lstrip("*") == name:
            return parts[0].lower()
    return ""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def disk_image(version: str) -> Path | None:
    """The signed disk image (.dmg) of exactly this version, or None.

    None when there is none, and None when the file on disk is not the one the
    signing job made. Hashing 180 MB takes about a second, so the answer is kept
    until the file's size or time changes.
    """
    return _kept(version, "dmg")


def tarball(version: str) -> Path | None:
    """The signed app as a tar.gz, checked the same way: what a copy that
    carries Apple's seal updates itself from (routers/releases.py)."""
    return _kept(version, "tar.gz")


def _kept(version: str, ext: str) -> Path | None:
    folder = _folder(version)
    if folder is None or not folder.is_dir():
        return None
    images = sorted(folder.glob(f"*-{version.strip()}-mac-signed.{ext}"))
    if not images:
        return None
    image = images[0]
    try:
        st = image.stat()
    except OSError:
        return None
    key = (str(image), st.st_size, st.st_mtime_ns)
    with _lock:
        if key not in _checked:
            want = _listed_hash(folder, image.name)
            try:
                agreed = bool(want) and _sha256(image) == want
            except OSError:
                return None                  # unreadable just now; ask again next time
            if not agreed:
                print(f"[mac-signed] {image.name} is not the file the signing job "
                      "made (its hash is not in SHA256SUMS.txt). It is not served.")
            _checked[key] = agreed
        return image if _checked[key] else None


def download_name(image: Path) -> str:
    """What a browser saves it as: SafeNest-3.50.dmg."""
    return image.name.replace("-mac-signed", "")
