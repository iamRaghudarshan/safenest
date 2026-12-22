"""Fetch Cloudflare's connector (cloudflared) for a computer that does not have it.

A free address needs the connector running on the customer's computer, and the
installer does not ship it. Asking them to install it would put back the very
step the free address exists to remove, so the app fetches Cloudflare's own
release the first time it is needed.

It is an executable from the internet, so it is only kept when Cloudflare's
code signature checks out: Authenticode on Windows, codesign on a Mac. A file
that fails is deleted, never run. Linux has no such signature to check, so
there it is not fetched at all and the screen asks for the package instead.
"""
from __future__ import annotations

import os
import platform
import subprocess
import tarfile
import tempfile
from pathlib import Path

from .sysexe import sysexe

RELEASES = "https://github.com/cloudflare/cloudflared/releases/latest/download/"


class ConnectorError(RuntimeError):
    """Shown to the person verbatim."""


def local_dir() -> Path:
    """Where a fetched connector lives: per-user, writable, outside the app folder
    (an update replaces the app folder)."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif platform.system() == "Darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "SafeNest" / "connector"


def local_binary() -> Path:
    return local_dir() / ("cloudflared.exe" if os.name == "nt" else "cloudflared")


def asset_name(system: str | None = None, machine: str | None = None) -> str:
    """Cloudflare's file for this computer, or "" when there is none we fetch."""
    s = (system or platform.system()).lower()
    m = (machine or platform.machine()).lower()
    if s == "windows":
        return "cloudflared-windows-amd64.exe" if m in ("amd64", "x86_64") \
            else "cloudflared-windows-386.exe" if m in ("x86", "i386", "i686") else ""
    if s == "darwin":
        return "cloudflared-darwin-arm64.tgz" if m in ("arm64", "aarch64") \
            else "cloudflared-darwin-amd64.tgz"
    return ""


def signed_by_cloudflare(path: Path) -> bool:
    """True only when the OS says this file carries Cloudflare's valid signature."""
    try:
        if os.name == "nt":
            ps = ("$s = Get-AuthenticodeSignature -LiteralPath $env:SN_FILE; "
                  "Write-Output $s.Status; Write-Output $s.SignerCertificate.Subject")
            out = subprocess.run(
                [sysexe("powershell"), "-NoProfile", "-NonInteractive", "-Command", ps],
                capture_output=True, text=True, timeout=60,
                env={**os.environ, "SN_FILE": str(path)},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            lines = [x.strip() for x in out.splitlines() if x.strip()]
            return len(lines) >= 2 and lines[0] == "Valid" and "cloudflare" in lines[1].lower()
        if platform.system() == "Darwin":
            ok = subprocess.run([sysexe("codesign"), "--verify", "--strict", str(path)],
                                capture_output=True, timeout=60).returncode == 0
            info = subprocess.run([sysexe("codesign"), "-dv", "--verbose=2", str(path)],
                                  capture_output=True, text=True, timeout=60).stderr
            return ok and "Authority=Developer ID Application: Cloudflare" in info
    except Exception:
        return False
    return False


def ensure(timeout: float = 240) -> str:
    """The connector's path, fetching it first if this computer has none."""
    from . import tunnelrun
    found = tunnelrun.binary()
    if found:
        return found
    asset = asset_name()
    if not asset:
        raise ConnectorError(
            "This computer needs Cloudflare's connector (cloudflared). Install it "
            "from Cloudflare's website, then try again.")
    import requests
    dest = local_binary()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        raw = Path(tmp) / asset
        try:
            with requests.get(RELEASES + asset, stream=True, timeout=30) as r:
                r.raise_for_status()
                with open(raw, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
        except Exception as exc:
            raise ConnectorError(
                "Could not download Cloudflare's connector. Check the internet "
                f"connection and try again. ({type(exc).__name__})") from exc
        exe = raw
        if asset.endswith(".tgz"):
            with tarfile.open(raw) as tar:
                member = next((m for m in tar.getmembers()
                               if m.isfile() and Path(m.name).name == "cloudflared"), None)
                if member is None:
                    raise ConnectorError("Cloudflare's download was not what we expected.")
                member.name = "cloudflared"          # no paths from inside the archive
                tar.extract(member, tmp)
            exe = Path(tmp) / "cloudflared"
            exe.chmod(0o755)
        if not signed_by_cloudflare(exe):
            raise ConnectorError(
                "The downloaded connector is not signed by Cloudflare, so it was "
                "deleted and not run.")
        os.replace(exe, dest)
    return str(dest)
