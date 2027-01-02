"""Shipping a new version to copies already in customers' hands.

THE SHAPE OF IT
Same arrangement as licences, for the same reason: the publisher signs, the
customer verifies offline, and nothing trusts the network. A release manifest is
an Ed25519-signed statement of "version X, this many bytes, this SHA-256". A copy
that downloads something which does not match the manifest throws it away.

That signature is the whole security story. An update replaces the executable a
customer runs against their entire financial history, so "we fetched it over
HTTPS" is not enough — HTTPS says the bytes arrived unaltered from whoever
answered, not that it was us who answered. The manifest is signed by the same key
that signs licences, which the customer's copy already holds the public half of.

THE DATA IS NOT PART OF THE UPDATE
Only the program is replaced: the executable and _internal. `data/` — the
database, the media, the licence, the vault key — is never touched, and the
staged copy is unpacked somewhere else entirely so a half-finished download
cannot land on top of anything. Schema changes are handled on the next launch by
main.py::_sqlite_topup(), which backs the database up before it alters it.

WHY THE SWAP NEEDS A HELPER SCRIPT
Windows will not let a running program overwrite its own .exe. So the app writes
a small script, starts it, and exits; the script waits for the process to go,
swaps the folders, and starts the new version. There is no way around this on
Windows and it is what every desktop updater does.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

from . import ist
from .licensing import _b64, _canonical, _private_key, _public_key, _unb64
from .sysexe import sysexe

PREFIX = "FMUPD"
CHUNK = 1024 * 256


class UpdateError(Exception):
    """Something a person can act on — shown to them as written."""


# ------------------------------------------------------------ publisher: sign
def sign(private_key_hex: str, *, version: str, sha256: str, size: int,
         notes: str = "", filename: str = "") -> tuple[str, dict]:
    """Sign a release manifest. Returns (token, payload)."""
    payload = {
        "version": version.strip(),
        "sha256": sha256.lower(),
        "size": int(size),
        "notes": (notes or "").strip()[:2000],
        "filename": filename or "",
        "released": ist.today().isoformat(),
    }
    signature = _private_key(private_key_hex).sign(_canonical(payload))
    return f"{PREFIX}.{_b64(_canonical(payload))}.{_b64(signature)}", payload


# --------------------------------------------------------- customer: verify
def verify(token: str, public_key_hex: str) -> dict:
    """Check a manifest's signature. Raises UpdateError rather than returning junk.

    Raises rather than returning a state, unlike licensing.parse(): a licence that
    cannot be read is a screen to show someone, but an update that cannot be
    verified is simply not applied, and there is nothing to display about it.
    """
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise UpdateError("That is not a release manifest.")
    try:
        payload = json.loads(_unb64(parts[1]))
        _public_key(public_key_hex).verify(_unb64(parts[2]), _canonical(payload))
    except UpdateError:
        raise
    except Exception:
        raise UpdateError("This update was not signed by your supplier. "
                          "It has been discarded.")
    if not payload.get("version") or not payload.get("sha256"):
        raise UpdateError("This update's details are incomplete.")
    return payload


def digest(path: Path, progress=lambda done, total: None) -> str:
    """SHA-256 of a file, read in chunks so a 400 MB build does not sit in memory."""
    total = path.stat().st_size
    done = 0
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            done += len(block)
            progress(done, total)
    return h.hexdigest()


# --------------------------------------------------------------- versions
def current_version() -> str:
    """What this copy is running.

    APP_VERSION is set by runner.py in a packaged copy. When it is missing (running
    from source, or a build that didn't stamp it) fall back to a version file rather
    than returning "0" — several callers report this as the app version, and "0" (or
    a hard-coded constant) is exactly what made a 3.14 copy look like 2.0."""
    v = (os.environ.get("APP_VERSION") or "").strip()
    if v:
        return v
    for p in (Path(sys.executable).resolve().parent / "version.txt",
              Path(__file__).resolve().parents[2] / "VERSION"):
        try:
            t = p.read_text().strip()
            if t:
                return t
        except Exception:
            pass
    return "0"


def is_newer(candidate: str, running: str) -> bool:
    """Compare dotted versions numerically, so 2.10 beats 2.9.

    String comparison gets that backwards, and the first customer to see it would
    be told they were up to date on a version months behind.
    """
    def parts(v):
        out = []
        for chunk in str(v or "0").split("."):
            digits = "".join(c for c in chunk if c.isdigit())
            out.append(int(digits or 0))
        return out
    a, b = parts(candidate), parts(running)
    length = max(len(a), len(b))
    a += [0] * (length - len(a))
    b += [0] * (length - len(b))
    return a > b


# ------------------------------------------------------- customer: install
def install_root() -> Path | None:
    """What an update replaces: the .app bundle, or the folder holding the program.

    On macOS this is the whole `.app`, not the directory the executable sits in --
    that is Contents/MacOS, inside the bundle. Looking for `_internal` there found
    nothing (PyInstaller puts it in Contents/Frameworks) and the updater refused
    every Mac copy with "Updates only apply to an installed copy".

    Replacing the whole bundle is also the only correct unit: a .app is signed as
    one thing, and swapping pieces of it invalidates the signature.
    """
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    root = exe.parent
    return root if (root / "_internal").is_dir() else None


def is_app_bundle(path: Path | None = None) -> bool:
    p = path or install_root()
    return bool(p and p.suffix == ".app")


def staging_dir() -> Path:
    """Where a download is unpacked. Beside the app, never inside it.

    Inside would put a half-finished copy of the program in the folder the program
    is being read from, which is exactly the state the swap exists to avoid.
    """
    root = install_root() or Path.cwd()
    return root.parent / f".{root.name}-update"


def this_platform() -> str:
    """Which build this copy needs. Sent when asking what is on offer.

    A Windows zip is not an update for a Mac. The publisher used to have one
    "current release" for everybody, so a Mac customer pressing update downloaded
    a Windows program and the installer refused it -- correctly, but only after
    the whole download.
    """
    return "mac" if sys.platform == "darwin" else "windows"


_UNSAFE_PATH = ("This update contains an unsafe file path and has been discarded.")
_UNSAFE_LINK = ("This update contains a link pointing outside itself and has been "
                "discarded.")
_MAX_LINK_HOPS = 40


def _parts(name: str) -> list[str] | None:
    """An archive path as components, or None if it is absolute or drive-bound.

    Both separators are honoured — a Windows-built archive may use either, and
    os.path on Windows treats "\\" as one — and a drive letter or a colon (an
    NTFS alternate data stream, "file:stream") is refused outright.
    """
    norm = (name or "").replace("\\", "/")
    if not norm or norm.startswith("/") or ":" in norm or "\x00" in norm:
        return None
    return [p for p in norm.split("/") if p not in ("", ".")]


def _resolve_inside(parts: list[str], links: dict[str, str]) -> list[str] | None:
    """Where a path really lands once the archive's own symlinks are followed.

    A purely lexical check is not enough, and the gap is concrete: with a link
    `a -> .`, a second link `a/x -> ..` looks like "stays in the folder" on paper
    (a/x/.. is a) but on disk `a/x` sits in the root, so `..` is the parent of
    the install folder. So this walks the components the way the filesystem
    will, substituting each symlink's target as it is reached. None means the
    path climbs out (or loops).
    """
    stack: list[str] = []
    queue = list(parts)
    hops = 0
    while queue:
        part = queue.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if not stack:
                return None
            stack.pop()
            continue
        stack.append(part)
        target = links.get("/".join(stack))
        if target is not None:
            hops += 1
            tparts = _parts(target)
            if hops > _MAX_LINK_HOPS or tparts is None:
                return None
            # Targets are stored root-relative (see _check_tar_members), so
            # following one restarts from the top of the folder.
            stack = []
            queue = tparts + queue
    return stack


def _check_tar_members(members) -> None:
    """Refuse an archive any of whose entries would land outside the folder.

    Symlinks are allowed only because a Mac release cannot exist without them
    (Python.framework's Versions/Current etc. — flatten them and the bundle's
    signature fails). Every one must be relative and must resolve, through any
    other link in the archive, to somewhere inside it. Hard links likewise.
    Device nodes and FIFOs have no business in a program folder and are refused.
    """
    links: dict[str, str] = {}
    entries = []
    for m in members:
        parts = _parts(m.name)
        if parts is None or ".." in parts:
            raise UpdateError(_UNSAFE_PATH)
        if m.ischr() or m.isblk() or m.isfifo() or m.isdev():
            raise UpdateError(_UNSAFE_PATH)
        if m.issym():
            if _parts(m.linkname) is None:          # absolute / drive / ADS target
                raise UpdateError(_UNSAFE_LINK)
            links["/".join(parts)] = "/".join(parts[:-1] + [m.linkname.replace("\\", "/")])
        entries.append((m, parts))

    for m, parts in entries:
        # The entry itself: its parent directories may be links.
        parent = _resolve_inside(parts[:-1], links)
        if parent is None:
            raise UpdateError(_UNSAFE_PATH)
        if m.issym():
            tparts = _parts(links["/".join(parts)])
            if tparts is None or _resolve_inside(tparts, links) is None:
                raise UpdateError(_UNSAFE_LINK)
        elif m.islnk():
            # A hard link's target is named from the archive root, not the entry.
            tparts = _parts(m.linkname)
            if tparts is None or _resolve_inside(tparts, links) is None:
                raise UpdateError(_UNSAFE_LINK)


def _check_zip_members(infos) -> None:
    """Zip entries: no traversal, no absolute paths, and no symlinks at all.

    A zip CAN carry a symlink (Unix mode bits in external_attr) and nothing we
    ship as a zip — the Windows build — has one, so any is refused rather than
    reasoned about.
    """
    import stat
    for info in infos:
        parts = _parts(info.filename)
        if parts is None or ".." in parts:
            raise UpdateError(_UNSAFE_PATH)
        mode = (info.external_attr >> 16) & 0xFFFF
        if mode and stat.S_ISLNK(mode):
            raise UpdateError(_UNSAFE_LINK)


def _check_extracted(into: Path) -> None:
    """After extraction: every link on disk must resolve inside `into`."""
    root = os.path.realpath(into)
    for dirpath, dirnames, filenames in os.walk(into):
        for name in dirnames + filenames:
            path = os.path.join(dirpath, name)
            if not os.path.islink(path):
                continue
            real = os.path.realpath(path)
            try:
                inside = os.path.commonpath([root, real]) == root
            except ValueError:                      # different drives
                inside = False
            if not inside:
                shutil.rmtree(into, ignore_errors=True)
                raise UpdateError(_UNSAFE_LINK)


def unpack(archive: Path, into: Path) -> Path:
    """Extract the release, refusing any entry that points outside the folder.

    An archive is untrusted even when the manifest is signed -- the signature says
    who built it, not that every path inside is sane. An entry named
    ../../Windows/System32/... would otherwise be written exactly there.

    A Mac release arrives as a tar.gz rather than a zip, and has to: a zip cannot
    carry the symlinks inside Python.framework, and the code signature seals that
    structure. Flatten them and macOS refuses to load the interpreter at all.
    """
    if into.exists():
        shutil.rmtree(into, ignore_errors=True)
    into.mkdir(parents=True)

    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as tf:
            _check_tar_members(tf.getmembers())
        # The paths and links were validated above; extract with NATIVE tar where
        # it exists. Python's tarfile with filter="data" re-checks and chmods
        # every member, and on macOS — where the OS scans each of ~3,400 extracted
        # files — that crawled for HOURS and left a customer stuck at "Unpacking…"
        # for two. Native tar does the same job in seconds and preserves the
        # Python.framework symlinks the bundle's signature depends on. The curl
        # installer already uses native tar, which is why it never hung.
        if os.name != "nt" and shutil.which("tar"):
            subprocess.run([sysexe("tar"), "-xzf", str(archive), "-C", str(into)],
                           check=True, timeout=1200)
        else:
            # `data` is the strict filter: it drops device nodes, setuid bits and
            # absolute paths. Only reached on Windows / a box without tar.
            with tarfile.open(archive) as tf2:
                try:
                    tf2.extractall(into, filter="data")
                except TypeError:                   # older Pythons: no filters
                    tf2.extractall(into)
    else:
        with zipfile.ZipFile(archive) as zf:
            _check_zip_members(zf.infolist())
            zf.extractall(into)
    # Belt and braces, after the fact: whatever the extractor actually wrote,
    # nothing in the folder may lead outside it. Pre-checks reason about names;
    # this looks at the disk.
    _check_extracted(into)
    # A bundle unzips to a single folder; use it if that is what we got.
    entries = [p for p in into.iterdir() if not p.name.startswith(".")]
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return into


_SEAL: dict = {}


def apple_sealed(app_root: Path | None = None) -> bool:
    """True when this Mac copy carries Apple's Developer ID seal and it is whole.

    Such a copy must be updated from the copy Apple signed and left exactly as
    it arrives: renaming inside it, or the ad-hoc re-sign every other Mac copy
    gets, throws the seal away. Anything unsure answers False, which is the
    way every Mac copy was updated before there was a seal.
    """
    root = app_root or install_root()
    if sys.platform != "darwin" or root is None or root.suffix != ".app":
        return False
    key = str(root)
    if key not in _SEAL:
        try:
            ok = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(root)],
                                capture_output=True, timeout=120).returncode == 0
            info = subprocess.run(["/usr/bin/codesign", "-dv", "--verbose=2", str(root)],
                                  capture_output=True, text=True, timeout=60)
            _SEAL[key] = ok and "Authority=Developer ID Application" in (
                (info.stderr or "") + (info.stdout or ""))
        except Exception as exc:
            print(f"[update] could not read this copy's seal: {exc}", flush=True)
            _SEAL[key] = False
    return _SEAL[key]


def seal() -> str:
    """What an update check tells the supplier: "apple" or ""."""
    return "apple" if apple_sealed() else ""


#: How long a swap waits for this program to close before it gives up and
#: leaves everything as it was. The program closes itself two seconds after
#: handing over, so this is only ever reached when something is wrong -- and
#: replacing the files of a program that is still running would break it.
WAIT_SECONDS = 300

#: The only folders a Mac swap takes its tools from. The app may have been
#: started from a Terminal whose PATH names folders the user can write to.
_POSIX_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def _posix_wait(pid: int) -> str:
    """Shell lines that wait for THIS process to end, and for nothing else.

    It used to wait while any process had the app's name in its command line,
    which a Finder preview or a second copy elsewhere also has.
    """
    return (
        f"PATH={_POSIX_PATH}; export PATH\n"
        "N=0\n"
        f"while kill -0 {int(pid)} 2>/dev/null; do\n"
        f'  N=$((N+1)); [ "$N" -ge {WAIT_SECONDS} ] && exit 1\n'
        "  sleep 1\n"
        "done\n")


def _sealed_swap_body(new_root: Path, app_root: Path, pid: int | None = None) -> str:
    """The Mac swap for a copy that carries Apple's seal.

    The incoming bundle is put in place untouched: no names written back, no
    attributes stripped, no re-sign. Then its seal is checked, and if it does
    not hold the old copy goes back, so a bad update costs nothing.
    """
    return (
        "#!/bin/sh\n"
        + _posix_wait(pid or os.getpid()) +
        "sleep 1\n"
        f'rm -rf "{app_root}.old"\n'
        f'mv "{app_root}" "{app_root}.old" 2>/dev/null\n'
        f'ditto "{new_root}" "{app_root}"\n'
        f'if [ ! -d "{app_root}/Contents/MacOS" ] || '
        f'! /usr/bin/codesign --verify --deep --strict "{app_root}" 2>/dev/null; then\n'
        f'  rm -rf "{app_root}"; mv "{app_root}.old" "{app_root}"\n'
        f'  open "{app_root}"; rm -rf "{new_root.parent}"; rm -- "$0"; exit 0\n'
        "fi\n"
        f'rm -rf "{app_root}.old"\n'
        f'open "{app_root}"\n'
        f'rm -rf "{new_root.parent}"\n'
        'rm -- "$0"\n')


def _swap_script(new_root: Path, app_root: Path, exe: Path,
                 src_exe_name: str | None = None, sealed: bool = False,
                 pid: int | None = None) -> Path:
    """The script that does the replacing once this program has exited.

    `src_exe_name` is what the executable is called INSIDE the update — the build
    ships it as the generic `App.exe`, while an issued copy was renamed to the
    brand (`SafeNest.exe`) when it was licensed. If those differ the swap has to
    rename the incoming file to the customer's name, or robocopy would leave the
    new `App.exe` sitting beside the stale `SafeNest.exe`, `start` would relaunch
    the OLD one, and every update check afterwards would offer the same version
    again — the update appearing to reach 100% and then never take.

    The script waits for this process by its number, not by its name, and gives
    up after WAIT_SECONDS without touching anything. Every Windows tool in it is
    named by its full path: the script runs in the folder that holds the app --
    often Downloads -- and cmd looks a bare name up in the current folder before
    System32, so a planted tasklist.exe or robocopy.exe there would run instead.
    """
    src_exe_name = src_exe_name or exe.name
    pid = int(pid or os.getpid())
    if os.name == "nt":
        rename = ""
        if src_exe_name.lower() != exe.name.lower():
            rename = (
                f'if exist "{app_root}\\{exe.name}" del /q "{app_root}\\{exe.name}"\r\n'
                f'if exist "{app_root}\\{src_exe_name}" '
                f'move /y "{app_root}\\{src_exe_name}" "{app_root}\\{exe.name}" >nul\r\n')
        tasklist, find, ping, robocopy = (
            sysexe(n) for n in ("tasklist", "find", "ping", "robocopy"))
        script = app_root.parent / f".{app_root.name}-apply.cmd"
        script.write_text(
            "@echo off\r\n"
            "rem Written by the app. Waits for it to close, swaps the program\r\n"
            "rem files, and starts the new version. data\\ is never touched.\r\n"
            f'cd /d "{app_root.parent}"\r\n'
            "set TRIES=0\r\n"
            ":wait\r\n"
            f'"{tasklist}" /FI "PID eq {pid}" /FI "IMAGENAME eq {exe.name}" /NH '
            f'| "{find}" /I "{exe.name}" >nul\r\n'
            "if errorlevel 1 goto gone\r\n"
            "set /a TRIES+=1\r\n"
            f"if %TRIES% GEQ {WAIT_SECONDS} exit /b 1\r\n"
            # ping, not timeout: this runs with no console, and timeout refuses
            # to run without one, which turned the wait into a busy loop.
            f'"{ping}" -n 2 127.0.0.1 >nul\r\n'
            "goto wait\r\n"
            ":gone\r\n"
            # Only the program. Anything else in the folder -- above all data\ --
            # is left exactly where it is.
            f'if exist "{app_root}\\_internal" rmdir /s /q "{app_root}\\_internal"\r\n'
            f'"{robocopy}" "{new_root}" "{app_root}" /E /XD data /NFL /NDL /NJH /NJS >nul\r\n'
            # The build's App.exe carries the customer's brand name back.
            f'{rename}'
            f'start "" "{exe}"\r\n'
            f'rmdir /s /q "{new_root.parent}"\r\n'
            'del "%~f0"\r\n',
            encoding="ascii")
        return script

    script = app_root.parent / f".{app_root.name}-apply.sh"
    script.write_text(_posix_swap_body(new_root, app_root, exe, sealed, pid),
                      encoding="ascii")
    script.chmod(0o755)
    return script


def _posix_swap_body(new_root: Path, app_root: Path, exe: Path, sealed: bool,
                     pid: int) -> str:
    """The Mac (and other Unix) half of _swap_script, as text."""
    if app_root.suffix == ".app" and sealed:
        body = _sealed_swap_body(new_root, app_root, pid)
    elif app_root.suffix == ".app":
        # Replace the bundle whole, and use `ditto` rather than `cp`: it keeps the
        # symlinks inside Python.framework and the extended attributes the code
        # signature is stored in. `cp -R` would flatten the first and drop the
        # second, and macOS then refuses to load the app at all.
        #
        # Records are not in here -- they live in ~/Library/Application Support --
        # so replacing the bundle cannot touch them.
        body = (
            "#!/bin/sh\n"
            + _posix_wait(pid) +
            "sleep 1\n"
            f'rm -rf "{app_root}.old"\n'
            # Moved aside rather than deleted: if the copy fails there is still a
            # working application to put back, instead of none at all.
            f'mv "{app_root}" "{app_root}.old" 2>/dev/null\n'
            f'ditto "{new_root}" "{app_root}"\n'
            f'if [ ! -d "{app_root}/Contents/MacOS" ]; then\n'
            f'  rm -rf "{app_root}"; mv "{app_root}.old" "{app_root}"\n'
            f'  xattr -dr com.apple.quarantine "{app_root}" 2>/dev/null\n'
            f'  open "{app_root}"; rm -- "$0"; exit 0\n'
            "fi\n"
            # One release goes to every Mac customer, so the bundle inside it is
            # named for the build and not for them. Copied in as-is, the folder
            # stays <Their Name>.app but the Dock, the menu bar and the app
            # switcher all read the build's name -- so an update quietly renames
            # the product on their machine.
            #
            # So the names are read off the copy being replaced and written back
            # afterwards, which is why the old bundle is kept until this is done.
            #
            # From the old Info.plist and NOT from the executable's filename. The
            # bundler leaves the executable called "App" and puts the product name
            # only in the plist, so deriving it from the file would have set the
            # Dock to "App" and called that a fix.
            #
            # Editing inside a bundle breaks its signature, and on macOS that means
            # the interpreter will not load at all, so it is re-signed. If any of
            # that fails the old plist goes back and the app is left exactly as
            # ditto produced it: a wrong name in the Dock is a blemish, an app that
            # will not start is not.
            f'PL="{app_root}/Contents/Info.plist"\n'
            f'OLDPL="{app_root}.old/Contents/Info.plist"\n'
            'if [ -f "$OLDPL" ] && [ -f "$PL" ]; then\n'
            '  cp -p "$PL" "$PL.bak"\n'
            '  CHANGED=0\n'
            '  for k in CFBundleName CFBundleDisplayName; do\n'
            '    WAS=$(/usr/libexec/PlistBuddy -c "Print :$k" "$OLDPL" 2>/dev/null)\n'
            '    NOW=$(/usr/libexec/PlistBuddy -c "Print :$k" "$PL" 2>/dev/null)\n'
            '    if [ -n "$WAS" ] && [ "$WAS" != "$NOW" ]; then\n'
            '      /usr/libexec/PlistBuddy -c "Set :$k $WAS" "$PL" 2>/dev/null'
            ' && CHANGED=1\n'
            '    fi\n'
            '  done\n'
            '  if [ "$CHANGED" = "1" ]; then\n'
            f'    if codesign --force --deep --sign - "{app_root}" 2>/dev/null; then\n'
            '      rm -f "$PL.bak"\n'
            '    else\n'
            '      mv "$PL.bak" "$PL"\n'
            '    fi\n'
            '  else\n'
            '    rm -f "$PL.bak"\n'
            '  fi\n'
            "fi\n"
            f'rm -rf "{app_root}.old"\n'
            # Match the proven curl installer (storefront.install-mac.sh), which is
            # why THAT works while an in-app update "did not take": strip ALL
            # extended attributes (not just the quarantine flag) and ad-hoc re-sign
            # the whole bundle ALWAYS, not only when the name changed. ditto copies
            # the freshly downloaded bundle; without a clean re-sign macOS can refuse
            # to launch it, the swap "fails", and the same version is offered again.
            f'xattr -cr "{app_root}" 2>/dev/null || true\n'
            f'codesign --force --deep -s - "{app_root}" 2>/dev/null || true\n'
            f'open "{app_root}"\n'
            f'rm -rf "{new_root.parent}"\n'
            'rm -- "$0"\n')
    else:
        body = (
            "#!/bin/sh\n"
            + _posix_wait(pid) +
            f'rm -rf "{app_root}/_internal"\n'
            f'ditto "{new_root}" "{app_root}"\n'
            f'chmod +x "{exe}" 2>/dev/null\n'
            f'open "{exe}" 2>/dev/null || "{exe}" &\n'
            f'rm -rf "{new_root.parent}"\n'
            'rm -- "$0"\n')
    return body


def apply_staged(new_root: Path) -> Path:
    """Hand the swap to a helper and return the script's path.

    The caller is expected to stop the server immediately afterwards: the script
    is already waiting for this process to disappear.
    """
    app_root = install_root()
    if app_root is None:
        raise UpdateError("Updates only apply to an installed copy.")
    exe = Path(sys.executable).resolve()
    # Set before the branch: only the Windows branch below names it, and a Mac
    # bundle reached the call at the end with it unset, so every Mac in-app
    # update stopped there with "The update did not finish".
    src_exe_name = None

    if is_app_bundle(app_root):
        # The whole bundle is the unit. Find the .app inside what was unpacked --
        # its name may differ from the installed one if the product was renamed
        # between releases, and matching on the old name would reject a perfectly
        # good update.
        # The archive holds one folder, so unpack() has already stepped into it —
        # meaning new_root IS the .app, not something containing one. Searching
        # inside it for a bundle found nothing and refused the update with "this
        # update does not contain an application", on an archive that contained
        # exactly that. It failed the same way every time, so the Mac updater had
        # never once completed.
        if new_root.suffix == ".app" and new_root.is_dir():
            source = new_root
        else:
            found = [p for p in new_root.rglob("*.app") if p.is_dir()]
            found = [p for p in found if ".app/" not in str(p.relative_to(new_root))]
            if not found:
                raise UpdateError("This update does not contain an application.")
            source = found[0]
    else:
        src_exe_name = exe.name
        if not (new_root / exe.name).exists():
            # The update ships the generic App.exe; an issued copy was renamed to
            # the brand (SafeNest.exe) when it was licensed. A single top-level .exe
            # IS that file under its build name — so match on "there is exactly one
            # executable", not on a name that was deliberately changed. Requiring the
            # renamed name here refused every real customer's update, since the
            # artifact is one build shared by everyone and cannot carry each brand.
            # More than one .exe, or none, is a genuinely wrong archive.
            exes = [p for p in new_root.iterdir() if p.suffix.lower() == ".exe"]
            if len(exes) == 1:
                src_exe_name = exes[0].name
            else:
                names = [p.name for p in new_root.iterdir() if p.suffix in (".exe", "")]
                raise UpdateError(f"This update does not contain {exe.name} "
                                  f"(found: {', '.join(names[:4]) or 'nothing'}).")
        source = new_root

    script = _swap_script(source, app_root, exe, src_exe_name=src_exe_name,
                          sealed=apple_sealed(app_root))
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | \
            getattr(subprocess, "DETACHED_PROCESS", 0)
        subprocess.Popen([sysexe("cmd"), "/c", str(script)], creationflags=flags,
                         close_fds=True)
    else:
        subprocess.Popen(["/bin/sh", str(script)], start_new_session=True,
                         close_fds=True)
    return script
