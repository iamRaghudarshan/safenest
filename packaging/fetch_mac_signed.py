"""Bring the signed Mac copy back from the signing job, and check it here.

    python packaging/fetch_mac_signed.py

WHERE IT COMES FROM
The Mac copy is signed with the Developer ID certificate, and checked by Apple,
by a job in the PHONE repository: safenest-mobile, workflow "Sign the Mac copy"
(mac-sign/README.md there says why it lives in that repository). That job builds
nothing. It takes the Mac copy the website serves and hands back a disk image
and a tar.

WHAT THIS DOES
Fetches the newest such job's files into releases/mac-signed/<version>/ and
checks them, as far as a machine that is not a Mac can:

  - the files are the ones the job made (SHA256SUMS.txt);
  - they were signed FROM the Mac copy in releases/ (the job records the hash of
    what it downloaded);
  - inside the signed app nothing changed but the signatures: every other file
    is byte for byte what it was, the code of every program file is what it
    was, and the only files that moved are the plain ones the job says it moves;
  - it carries licence.json, nobody's licence.key, and Apple's ticket;
  - Apple's own two logs say Accepted.

What it cannot check is the signature itself. Only a Mac can, and the job did:
codesign --verify --strict, Gatekeeper, and a real start.

WHAT IS SERVED FROM HERE
One file, at one address: the disk image of the version that is the current Mac
release, as /api/public/download?platform=mac&format=dmg (backend/app/
mac_signed.py, which checks it against SHA256SUMS.txt once more before serving
it). So KEEPING A COPY HERE MAKES IT DOWNLOADABLE by anyone who has that
address, as soon as its version is the one on offer. Nothing else in this folder
is served, and no page links to that address: customers are still sent the
unsigned copy. See CLAUDE.md, "The Mac copy signed by Apple".

WHY releases/ AND NOT dist-app/
dist-app/ is build output: `build_exe.py --clean` empties all of it. A signed
copy costs a signing run and Apple's check to make again, so it is kept beside
the releases, which nothing deletes.

THE TOKEN
GH_TOKEN if it is set, otherwise the one git itself uses for github.com, asked
for through `git credential fill` and never printed. The GITHUB_TOKEN in
backend/.env is NOT used: it is made for the desktop repository alone and cannot
see the phone one.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASES = ROOT / "releases"
DEST = RELEASES / "mac-signed"
WORKFLOW = "sign-mac.yml"
ARTIFACT = "mac-signed"
PHONE_REPO = "safenest-mobile"
API = "https://api.github.com"

# The first four bytes of a program file. The last two are "fat" files, which
# hold one program for each kind of processor.
MACHO = {b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
         b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"}
THIN_64 = b"\xcf\xfa\xed\xfe"          # all an arm64 Mac build holds
LC_CODE_SIGNATURE = 0x1D
TICKET = "Contents/CodeResources"      # what Apple's "staple" adds
SEAL = "_CodeSignature/CodeResources"  # rewritten by every signing
CODE_PLACES = ("Contents/MacOS/", "Contents/Frameworks/")


class Stop(Exception):
    """Something the person running this can fix, printed without a traceback."""


# ------------------------------------------------------- reading an archive
@dataclass
class Entry:
    kind: str                    # file, link, dir
    sha: str = ""                # files
    macho: bool = False
    # Program files: (size of the list of load commands, where the signature
    # starts, sha256 of everything between the two). None when not readable.
    code: tuple | None = None
    target: str = ""             # links


def code_part(body: bytes) -> tuple[int, int] | None:
    """Where a program file's own bytes are: after its load commands, before its
    signature. Signing rewrites the signature and a few numbers in the load
    commands, and must leave this part alone."""
    if body[:4] != THIN_64 or len(body) < 32:
        return None
    ncmds, sizeofcmds = struct.unpack_from("<II", body, 16)
    start, off = 32 + sizeofcmds, 32
    for _ in range(ncmds):
        if off + 8 > len(body):
            return None
        cmd, size = struct.unpack_from("<II", body, off)
        if size < 8:
            return None
        if cmd == LC_CODE_SIGNATURE:
            dataoff = struct.unpack_from("<I", body, off + 8)[0]
            return (start, dataoff) if start <= dataoff <= len(body) else None
        off += size
    return None                  # carries no signature at all


def read_app(archive: Path) -> dict[str, Entry]:
    """Every entry of the .app inside a tar.gz, by its path inside the app.

    Read as a stream and never unpacked: the links inside cannot exist on a
    Windows disk. The app may sit in a folder of its own or at the top.
    """
    out: dict[str, Entry] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar:
            cut = m.name.find(".app/")
            if cut < 0:
                continue
            rel = m.name[cut + 5:].rstrip("/")
            if not rel:
                continue
            if m.issym() or m.islnk():
                out[rel] = Entry("link", target=m.linkname)
            elif m.isdir():
                out[rel] = Entry("dir")
            elif m.isfile():
                f = tar.extractfile(m)
                head = f.read(4)
                digest = hashlib.sha256(head)
                if head in MACHO:
                    body = head + f.read()
                    digest = hashlib.sha256(body)
                    part = code_part(body)
                    code = None
                    if part:
                        sizeofcmds = struct.unpack_from("<I", body, 20)[0]
                        code = (sizeofcmds, part[1],
                                hashlib.sha256(body[part[0]:part[1]]).hexdigest())
                    out[rel] = Entry("file", digest.hexdigest(), True, code)
                else:
                    for block in iter(lambda: f.read(1 << 20), b""):
                        digest.update(block)
                    out[rel] = Entry("file", digest.hexdigest())
    return out


# --------------------------------------------------------------- the checks
@dataclass
class Report:
    problems: list = field(default_factory=list)
    facts: collections.Counter = field(default_factory=collections.Counter)
    licence_sha: str = ""


def _base(rel: str) -> str:
    return rel.rsplit("/", 1)[-1]


def _in_code_place(rel: str) -> bool:
    """A folder where macOS treats every file as code. A framework inside one is
    a bundle of its own, and its plain files are that bundle's business."""
    return rel.startswith(CODE_PLACES) and not any(
        part.endswith(".framework") for part in rel.split("/")[:-1])


def _folders_of(entries: dict[str, Entry]) -> set[str]:
    """Every folder that something in `entries` sits in, listed or not."""
    found: set[str] = set()
    for rel in entries:
        parent = posixpath.dirname(rel)
        while parent and parent not in found:
            found.add(parent)
            parent = posixpath.dirname(parent)
    return found


def compare(before: dict[str, Entry], after: dict[str, Entry]) -> Report:
    """What signing changed, and whether it was only what signing may change.

    `before` is the app that was sent to be signed, `after` the signed one.
    """
    r = Report()
    say = r.problems.append

    for rel, e in after.items():
        if _base(rel).startswith("._"):
            say(f"a ._ file is inside the signed app: {rel}")
        if _base(rel) == "licence.key":
            say(f"SOMEBODY'S LICENCE is sealed inside the signed app: {rel}")
    seed = sorted(rel for rel, e in after.items()
                  if rel.startswith("Contents/Resources/seed-data/") and e.kind == "file")
    if seed != ["Contents/Resources/seed-data/licence.json"]:
        say(f"seed-data should hold licence.json and nothing else; it holds {seed or 'nothing'}")
    else:
        r.licence_sha = after[seed[0]].sha
    if TICKET not in after:
        say("Apple's ticket is not inside the app (it was not stapled)")
    if f"Contents/{SEAL}" not in after:
        say("the app has no seal file at all")

    # What a Mac leaves in an archive beside a file. The signing job drops them.
    before = {rel: e for rel, e in before.items()
              if not _base(rel).startswith("._") and _base(rel) != ".DS_Store"}
    allowed_new = {TICKET}
    implied_before, implied_after = _folders_of(before), _folders_of(after)
    for rel, old in before.items():
        new = after.get(rel)
        if new is None:
            # A folder one archive lists by itself and the other only through
            # what is in it has not gone anywhere.
            if not (old.kind == "dir" and rel in implied_after):
                say(f"gone after signing: {rel}")
        elif old.kind == "dir":
            if new.kind != "dir":
                say(f"was a folder, is not one now: {rel}")
        elif old.kind == "link":
            if new.kind != "link" or new.target != old.target:
                say(f"a link changed: {rel}")
            else:
                r.facts["links"] += 1
        elif rel == TICKET or rel.endswith(SEAL):
            r.facts["seals"] += 1            # rewritten by signing, as it must be
        elif old.macho:
            if new.kind != "file" or not new.macho:
                say(f"was a program file, is not one now: {rel}")
            elif old.code and new.code:
                # Signing a file that was signed before (ad hoc, by the Mac
                # build) puts the new signature where the old one started.
                if old.code[:2] != new.code[:2]:
                    say(f"the layout of a program file changed, so its code cannot be compared: {rel}")
                elif old.code[2] != new.code[2]:
                    say(f"THE CODE of a program file changed: {rel}")
                else:
                    r.facts["programs, code unchanged"] += 1
            else:
                # A "fat" file, or one that carried no signature before.
                r.facts["programs, code not comparable"] += 1
        elif _in_code_place(rel):
            # A plain file where macOS keeps code. The job moves it to Resources
            # and leaves a link, so its signature is not kept where an archive
            # loses it.
            home = "Contents/Resources/" + rel.split("/", 2)[2]
            there = after.get(home)
            points = (posixpath.normpath(posixpath.join(posixpath.dirname(rel), new.target))
                      if new.kind == "link" else "")
            if points == home and there and there.kind == "file" and there.sha == old.sha:
                r.facts["plain files moved to Resources"] += 1
                allowed_new.add(home)
                parent = posixpath.dirname(home)
                while parent and parent != "Contents/Resources":
                    allowed_new.add(parent)
                    parent = posixpath.dirname(parent)
            else:
                say(f"a plain file in a code folder was not moved to Resources: {rel}")
        elif new.kind != "file" or new.sha != old.sha:
            say(f"changed by more than a signature: {rel}")
        else:
            r.facts["other files, identical"] += 1
    for rel in sorted(set(after) - set(before) - allowed_new):
        # The Mac's tar lists every folder. The archive made on this PC lists
        # seed-data only through the licence.json in it. That folder is not new;
        # an EMPTY folder that was not there before still is.
        if after[rel].kind == "dir" and rel in implied_before:
            continue
        say(f"new after signing, and not expected: {rel}")
    return r


# ------------------------------------------------------------------ GitHub
def owner() -> str:
    try:
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT,
                             capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        raise Stop("Could not read the git remote. Say which repository with --repo.")
    m = re.search(r"github\.com[:/]([^/]+)/", url)
    if not m:
        raise Stop(f"The git remote is not a GitHub address: {url}")
    return m.group(1)


def token() -> str:
    if os.environ.get("GH_TOKEN"):
        return os.environ["GH_TOKEN"]
    try:
        out = subprocess.run(["git", "credential", "fill"], cwd=ROOT, text=True,
                             input="protocol=https\nhost=github.com\n\n",
                             capture_output=True, timeout=30,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout
    except Exception:
        out = ""
    for line in out.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1]
    raise Stop("No GitHub token. Set GH_TOKEN, or sign git in to github.com once "
               "(the token `git push` uses is enough).")


class _DropAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """Artifact downloads redirect to blob storage, which rejects our header
    with a 403 that reads as "your token is wrong" and is not."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            new.headers = {k: v for k, v in new.headers.items()
                           if k.lower() != "authorization"}
        return new


def _request(tok: str, url: str) -> urllib.request.Request:
    return urllib.request.Request(url, headers={
        "Authorization": f"Bearer {tok}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "safenest-fetch-mac-signed",
    })


def api(tok: str, path: str) -> dict:
    url = path if path.startswith("http") else f"{API}{path}"
    try:
        with urllib.request.urlopen(_request(tok, url), timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise Stop("GitHub refused the token for that repository.")
        if exc.code == 404:
            raise Stop("GitHub returned 404: the repository name is wrong, or "
                       "the token cannot see it.")
        raise Stop(f"GitHub returned {exc.code} for {url}")


def download(tok: str, url: str, into: Path) -> None:
    """To disk, a block at a time: this is 330 MB and the PC may have little
    memory free."""
    opener = urllib.request.build_opener(_DropAuthOnRedirect())
    got, started, last = 0, time.time(), -1
    with opener.open(_request(tok, url), timeout=900) as resp, into.open("wb") as out:
        total = int(resp.headers.get("content-length") or 0)
        for block in iter(lambda: resp.read(1 << 19), b""):
            out.write(block)
            got += len(block)
            step = got * 10 // total if total else -1
            if step > last:
                last = step
                rate = got / max(time.time() - started, 0.1) / 1048576
                print(f"  {got // 1048576} of {total // 1048576} MB ({rate:.1f} MB/s)",
                      flush=True)
    if total and got != total:
        raise Stop(f"The download stopped early ({got} of {total} bytes).")


def ours(run: dict, slug: str) -> bool:
    """A signing run this script may take a copy from: started on `main` of
    THIS repository, by a push or the button. The repository is public, so a
    run with somebody else's code in it (a pull request from a fork, were the
    workflow ever to allow one) must never be mistaken for ours, however new
    it is. Checked here as well as in the workflow's own `on:` block, so that
    a later edit there cannot open the door by itself."""
    head = (run.get("head_repository") or {}).get("full_name") or ""
    return (run.get("event") in ("push", "workflow_dispatch")
            and run.get("head_branch") == "main"
            and run.get("path") == f".github/workflows/{WORKFLOW}"
            and head.lower() == slug.lower())


def pick_run(tok: str, slug: str, wait: int) -> dict:
    """The newest signing run, waiting out one that is still going."""
    deadline, told = time.time() + wait, False
    appear_by = time.time() + min(wait, 180)
    while True:
        runs = api(tok, f"/repos/{slug}/actions/workflows/{WORKFLOW}/runs"
                        "?per_page=10").get("workflow_runs") or []
        runs = [r for r in runs if ours(r, slug)]
        if not runs:
            # Straight after the push that starts the very first run, GitHub
            # does not list it yet. Give it a moment before calling it "never".
            if time.time() < appear_by:
                time.sleep(15)
                continue
            raise Stop(f"{slug} has never run the signing job.\n"
                       f"  https://github.com/{slug}/actions")
        newest = runs[0]
        if newest["status"] == "completed":
            if newest["conclusion"] != "success":
                raise Stop(f"The newest signing run ended as {newest['conclusion']}. "
                           f"Nothing has been changed here.\n  {newest['html_url']}")
            return newest
        if time.time() > deadline:
            raise Stop("The signing run is still going and I have waited long "
                       f"enough. Try again in a few minutes.\n  {newest['html_url']}")
        if not told:
            print(f"  a signing run is still going; waiting for it\n  {newest['html_url']}")
            told = True
        time.sleep(30)


# --------------------------------------------------------------- the files
def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def unpack_artifact(zip_path: Path, into: Path) -> dict[str, Path]:
    """The artifact's files, by name. Only the names the job is known to make
    are taken, each to a plain name here, so nothing in the zip chooses where
    it lands."""
    got: dict[str, Path] = {}
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            base = name.rsplit("/", 1)[-1]
            if name.startswith("apple/") and re.fullmatch(r"notary-(app|dmg)-log\.json", base):
                target = into / "apple" / base
            elif "/" not in name and re.fullmatch(
                    r"[A-Za-z0-9 ._-]+-mac-signed\.(dmg|tar\.gz)|SIGNED\.txt|SHA256SUMS\.txt", base):
                target = into / base
            else:
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            got[name] = target
    return got


def record_field(text: str, label: str) -> str:
    """One `label   : value` line of SIGNED.txt."""
    m = re.search(rf"^{re.escape(label)}\s*:\s*(.+?)\s*$", text, flags=re.M)
    return m.group(1) if m else ""


def apple_said(log: Path) -> tuple[str, list]:
    try:
        data = json.loads(log.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", []
    return str(data.get("status") or ""), list(data.get("issues") or [])


def main() -> int:
    ap = argparse.ArgumentParser(description="Fetch and check the signed Mac copy.")
    ap.add_argument("--repo", default="", help="owner/name of the repository that signs "
                                               f"(default: this one's owner, {PHONE_REPO})")
    ap.add_argument("--wait", type=int, default=3600,
                    help="seconds to wait for a run in progress (default 3600)")
    ap.add_argument("--again", action="store_true",
                    help="check the files a failed check left in .incoming, "
                         "without fetching 330 MB a second time")
    args = ap.parse_args()

    incoming = DEST / ".incoming"
    if args.again:
        if not incoming.is_dir():
            raise Stop(f"--again checks files fetched earlier, and {incoming} is not there.")
        print("  checking the files fetched earlier; GitHub is not asked again")
        files = {p.relative_to(incoming).as_posix(): p
                 for p in incoming.rglob("*") if p.is_file()}
    else:
        tok = token()
        slug = args.repo or f"{owner()}/{PHONE_REPO}"
        print(f"  signed in  : {slug}")
        run = pick_run(tok, slug, args.wait)
        print(f"  run        : {run['display_title']}  ({run['head_sha'][:7]})")

        items = [a for a in api(tok, f"/repos/{slug}/actions/runs/{run['id']}/artifacts")
                 .get("artifacts") or [] if a.get("name") == ARTIFACT]
        if not items or items[0].get("expired"):
            raise Stop("That run's files are gone (they are kept two days). Run the "
                       f"signing job again.\n  {run['html_url']}")

        shutil.rmtree(incoming, ignore_errors=True)
        incoming.mkdir(parents=True)
        zip_path = incoming / "artifact.zip"
        download(tok, items[0]["archive_download_url"], zip_path)
        files = unpack_artifact(zip_path, incoming)
        zip_path.unlink()

    problems: list[str] = []
    dmg = next((p for n, p in files.items() if n.endswith(".dmg")), None)
    tar = next((p for n, p in files.items() if n.endswith(".tar.gz")), None)
    record_path = files.get("SIGNED.txt")
    sums_path = files.get("SHA256SUMS.txt")
    if not (dmg and tar and record_path and sums_path):
        raise Stop(f"The run's files are not the four expected: {sorted(files)}\n"
                   f"They are in {incoming}")

    # 1. The files are the ones the job made.
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        want, _, name = line.strip().partition("  ")
        path = incoming / name.strip().lstrip("*")
        if not want or not path.is_file():
            continue
        if sha256_of(path) != want.lower():
            problems.append(f"{path.name} is not the file the job made (its hash differs)")
        else:
            print(f"  hash agrees: {path.name}  ({path.stat().st_size / 1048576:.0f} MB)")

    # 2. Signed from our own Mac copy.
    record = record_path.read_text(encoding="utf-8", errors="replace")
    version = (re.search(r"-([0-9][0-9.]*)-mac-signed\.tar\.gz$", tar.name) or [None, ""])[1]
    from_sha = record_field(record, "its sha256")
    originals = sorted(RELEASES.glob(f"*-{version}-mac-installer.tar.gz")) if version else []
    if not originals:
        raise Stop(f"releases/ has no Mac copy of version {version or '?'} to compare with, "
                   f"so the signed one cannot be checked.\nThe files are in {incoming}")
    original = originals[0]
    print(f"  comparing with {original.name} (this takes a minute)")
    if sha256_of(original) != from_sha:
        problems.append(f"the job did not sign {original.name}: it recorded another hash")

    # 3. Nothing changed inside but the signatures.
    result = compare(read_app(original), read_app(tar))
    problems += result.problems
    claimed = record_field(record, "licence.json sha256")
    if result.licence_sha and claimed and result.licence_sha != claimed:
        problems.append("licence.json is not the one the job recorded")

    # 4. Apple's own words.
    for which in ("app", "dmg"):
        status, issues = apple_said(incoming / "apple" / f"notary-{which}-log.json")
        print(f"  Apple, the {'app' if which == 'app' else 'disk image'}: "
              f"{status or 'no log'}, {len(issues)} note(s)")
        for issue in issues[:10]:
            print(f"      [{issue.get('severity')}] {issue.get('path')}: {issue.get('message')}")
        if status != "Accepted":
            problems.append(f"Apple's log for the {which} does not say Accepted")

    for name, count in sorted(result.facts.items()):
        print(f"  {count:5}  {name}")
    if problems:
        listed = "\n".join(f"    - {p}" for p in problems[:40])
        more = f"\n    ...and {len(problems) - 40} more" if len(problems) > 40 else ""
        raise Stop(f"NOT KEPT. {len(problems)} thing(s) are not as they must be:\n\n"
                   f"{listed}{more}\n\nThe files are in {incoming} to look at.")

    final = DEST / (version or "unknown")
    # Windows will not move a folder anything has open: a terminal standing in
    # it, a virus scanner on a 170 MB file. The check passed, so say where the
    # good files are instead of failing with a traceback.
    for pause in (0, 1, 2, 4, 8):
        time.sleep(pause)
        try:
            shutil.rmtree(final, ignore_errors=True)
            incoming.rename(final)
            break
        except OSError as exc:
            last = exc
    else:
        raise Stop(f"Every check passed, but the folder could not be put in place "
                   f"({last}).\n\nThe files are complete in:\n  {incoming}\n\n"
                   "Close whatever has that folder open and run this again with --again.")
    print(f"\n  kept in    : {final}")
    for p in sorted(final.iterdir()):
        if p.is_file():
            print(f"    {p.name}")
    print("\n  When this version is the current Mac release, the server hands the disk")
    print("  image out at  /api/public/download?platform=mac&format=dmg")
    print("  The customer's own Mac link gives it too, on a page with their key.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Stop as exc:
        print(f"\n  {exc}\n")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\n  stopped\n")
        sys.exit(1)
