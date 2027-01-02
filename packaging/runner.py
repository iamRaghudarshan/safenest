"""Entry point for the packaged executable.

Inside a PyInstaller build there is no `python setup.py` and no virtual
environment — the interpreter, the libraries and this file are all one program.
So the jobs setup.py does at runtime (find the data folder, write configuration,
start uvicorn, open a browser) have to happen here instead, minus everything to
do with installing, which already happened at build time.
"""
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def bundle_dir() -> Path:
    """Where the packaged files live (read-only once installed)."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)      # PyInstaller's extraction/base directory
    return Path(__file__).resolve().parent.parent


def in_app_bundle() -> bool:
    """Running from a macOS .app rather than a plain folder."""
    return ".app/Contents/MacOS" in str(Path(sys.executable).resolve())


def install_dir() -> Path:
    """The folder that owns this copy's records.

    Deliberately not _MEIPASS: in one-file mode that is a temporary directory
    that gets deleted on exit, which would silently discard every record the
    moment the app closed.

    Inside a macOS .app it is not the executable's folder either. Writing into an
    .app breaks its code signature, and everything in there is replaced wholesale
    by an update or a drag to Applications -- a customer's whole history would go
    with it. macOS keeps that sort of thing in Application Support, so that is
    where it goes, and the .app stays read-only as Apple intends.
    """
    if getattr(sys, "frozen", False):
        if in_app_bundle():
            name = Path(sys.executable).resolve().parent.parent.parent.stem
            root = Path.home() / "Library" / "Application Support" / (name or "SafeNest")
            root.mkdir(parents=True, exist_ok=True)
            return root
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def seed_dir() -> Path | None:
    """Where a .app carries the licence it shipped with, read-only.

    The .app cannot be written to, so the licence, the branded database and the
    vault key travel inside it and are copied out to Application Support the first
    time it runs. Without this a customer's copy would start with no licence at
    all and refuse to work.
    """
    if not (getattr(sys, "frozen", False) and in_app_bundle()):
        return None
    contents = Path(sys.executable).resolve().parent.parent
    seed = contents / "Resources" / "seed-data"
    return seed if seed.is_dir() else None


def pause() -> None:
    """Hold the window open so an error can be read — where there is a window.

    Calling input() to report a failure is a trap: if the failure was that there
    is no console, input() raises the very same error and the message the user
    needed is replaced by a traceback they cannot act on.
    """
    try:
        if sys.stdin and sys.stdin.isatty():
            input("  Press Enter to close...")
    except (EOFError, OSError):
        pass


def free_port(preferred: int = 8080) -> int:
    for port in (preferred, *range(8081, 8100)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def address_port(data: Path) -> int | None:
    """The port this copy's web address sends visitors to, when it has one.

    Noted by the app whenever the address is pointed at a port
    (app/tunnelrun.py remember_port), and read here before the app starts.
    """
    try:
        port = int((data / ".web-port").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return port if 1 <= port <= 65535 else None


def choose_port(data: Path) -> tuple[int, str]:
    """The port to listen on, and what to tell the owner ("" when nothing).

    The web address's own port comes first. When the app cannot have it, it
    still starts on the next free one, but the connector stays off for this
    run (SAFENEST_NO_TUNNEL): the address would otherwise hand the family's
    visits, sign-ins included, to whatever program holds that port -- possibly
    another account's on this computer. It used to move silently.
    """
    explicit = os.environ.get("PORT", "").strip()
    noted = address_port(data)
    preferred = int(explicit) if explicit.isdigit() else (noted or 8080)
    port = free_port(preferred)
    if not noted or port == noted:
        return port, ""
    os.environ["SAFENEST_NO_TUNNEL"] = "1"
    why = (f" because another program is using port {noted}" if preferred == noted else "")
    return port, (f"  Your web address sends visitors to port {noted}, but the app is on\n"
                  f"  port {port} this time{why}. The web address stays off until the\n"
                  f"  app runs on port {noted} again, so that no visit can reach another\n"
                  "  program. Close that program and start the app again.\n")


def lan_address() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


POINTER = "data-location.txt"

#: Set when the records folder named by the pointer cannot be used right now.
#: The server reads it and serves the recovery screen instead of the app, rather
#: than starting against a folder it cannot read -- see main.py::storage_gate.
STORAGE_PROBLEM_ENV = "SAFENEST_STORAGE_PROBLEM"


def _volume_of(folder: Path) -> Path:
    """The removable volume `folder` sits on, as far as it can be told.

    NOT Path.anchor, which is what this used to be and is the whole bug. On
    Windows the anchor is "E:\\" and naming it is exactly right. On macOS every
    path's anchor is "/", which is always mounted -- so the "is your drive
    connected?" check could not fail on a Mac and never once fired there. A
    customer's records went onto an external disk, the disk stopped answering, and
    the app started against it anyway: no licence (unreadable), every request a
    500 (unreadable database). The one outcome the hard stop below exists to
    prevent, reached through a door nobody had checked.

    macOS mounts removable volumes at /Volumes/<name>, so that is the unit that
    appears and disappears. Linux uses /media/<user>/<name> or /mnt/<name>.
    """
    parts = folder.parts
    if len(parts) >= 3 and parts[1] in ("Volumes", "mnt"):
        return Path(parts[0], parts[1], parts[2])
    if len(parts) >= 4 and parts[1] == "media":
        return Path(parts[0], parts[1], parts[2], parts[3])
    return Path(folder.anchor or str(folder))


def _has_records(folder: Path) -> bool:
    """Has this folder actually been used, as opposed to merely existing?

    instance.env, not finmate.db, and for the reason stated where the first-run
    check uses the same marker: a licensed bundle SHIPS an empty finmate.db
    carrying the branding, so testing for the database answers yes for a copy
    fresh out of the zip. instance.env holds the per-installation secrets and is
    written on the first real run.

    This is what decides whether an unreadable drive is repaired silently or
    stops the app. Falling back to a folder with records in it keeps somebody
    working. Falling back to an EMPTY one presents a brand-new app to a person
    who has years of records, which is indistinguishable from having lost them --
    and that guess is what makes someone reinstall, reformat, or give up.
    """
    try:
        return (folder / "instance.env").is_file() and (folder / "finmate.db").is_file()
    except OSError:
        return False


def _probe(folder: Path) -> dict | None:
    """Can this folder actually hold records right now? None if it can.

    Three questions, because they need three different answers from the person
    reading them, and lumping them together is what produced a 500 instead of a
    sentence:

      missing     the volume is not mounted            -> plug it in
      unreadable  mounted, but reads fail              -> the disk is faulty
      readonly    readable, but writes fail            -> unlock or remount it

    EXISTING IS NOT THE SAME AS WORKING. os.path.isdir() answers yes for a failing
    exFAT volume that macOS has mounted from an intact header while every read
    underneath returns EIO -- which is precisely the drive this was written for. So
    this reads the directory and writes a marker, because the only reliable way to
    learn whether a disk will serve a database is to ask it to do the thing.
    """
    volume = _volume_of(folder)
    try:
        if not volume.is_dir():
            return {"reason": "missing", "volume": str(volume), "folder": str(folder)}
    except OSError as exc:
        return {"reason": "unreadable", "volume": str(volume),
                "folder": str(folder), "detail": str(exc)}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        os.listdir(folder)
    except OSError as exc:
        return {"reason": "unreadable", "volume": str(volume),
                "folder": str(folder), "detail": str(exc)}
    marker = folder / ".write-test"
    try:
        marker.write_text("ok", encoding="utf-8")
        marker.read_text(encoding="utf-8")
    except OSError as exc:
        return {"reason": "readonly", "volume": str(volume),
                "folder": str(folder), "detail": str(exc)}
    finally:
        try:
            marker.unlink(missing_ok=True)
        except OSError:
            pass          # tidiness, never a reason to refuse to start
    return None



def early_brand() -> str:
    """The app's name, using nothing but the executable.

    Deliberately NOT brand(): everything in this file that runs before
    prepare_environment() is running before the app's secrets exist, and importing
    `app` at that point raises SystemExit out of config.py. That is not catchable
    by `except Exception`, so it does not fall back -- it replaces whatever message
    was being written with a validation error about JWT_SECRET, or kills the first
    run outright. The bundler renames the executable to the product's name, which
    makes its stem the right answer here anyway.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).stem
    return "the app"


def _chosen_location(root: Path) -> Path | None:
    """The folder this copy was told to keep its records in, if it was told one."""
    pointer = root / POINTER
    if not pointer.is_file():
        return None
    text = pointer.read_text(encoding="utf-8").strip()
    return Path(text) if text else None


#: What the first-run window was told, held for ensure_account(). The window has
#: to open before the records folder is settled, which is before the database
#: exists, and the account can only be made after. In memory only, never
#: written anywhere, and let go of the moment it is used.
_first_run: dict | None = None


def _licence_holder(folder: Path) -> tuple[str, str]:
    """(name, email) the licence in `folder` was issued to; ("", "") without one.

    Read, not checked: the app checks the signature when it starts, and a copy
    whose licence fails that never gets as far as signing anybody in.
    """
    import base64
    try:
        body = (folder / "licence.key").read_text(encoding="utf-8").strip().split(".")[1]
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return str(payload.get("name") or ""), str(payload.get("email") or "")
    except Exception:
        return "", ""


def _ask_first_run(default: Path) -> str | None:
    """The first run's one window. Returns the records folder chosen, or None
    for the one already picked.

    It asks for the password in the same window (idea E6: it was two windows),
    so that answer is kept in _first_run for ensure_account() to use once there
    is a database to put the account in.

    Closing the window ends the program with nothing made: no secrets, no
    folder, no account. The next start is a first run again.
    """
    global _first_run
    try:
        # The window opens before the database exists, so the name it shows
        # comes from the executable rather than the branding row.
        os.environ.setdefault("APP_BRAND", early_brand())
        import wizard
    except Exception:
        return None
    name, email = _licence_holder(default)
    try:
        answer = wizard.ask_first_run(
            str(default), {"name": name, "email": email} if email else None,
            in_use=lambda path: _has_records(Path(path)))
    except Exception:
        answer = None
    if answer == wizard.CLOSED:
        raise SystemExit(0)
    if isinstance(answer, dict):
        # No password means the folder chosen holds records already, and their
        # sign-in with them: there is no account to make.
        _first_run = answer if answer.get("password") else None
        return answer.get("path")
    # That window could not be drawn here. The two older ones need less.
    try:
        return wizard.ask_location(str(default))
    except Exception:
        return None


def resolve_data_dir() -> Path:
    """Where this copy's records live — asking on first run, refusing to guess after.

    THE FAILURE THIS IS BUILT AROUND
    Records may sit on an external disk. When that disk is not plugged in, the
    obvious behaviour -- fall back to the default folder and carry on -- creates an
    empty database and presents it as the app. To the owner that is indistinguishable
    from every record they have ever kept being deleted. So a location that was
    chosen and is now unreachable is a hard stop with the path named, never a
    silent fresh start.
    """
    root = install_dir()
    chosen = _chosen_location(root)

    if chosen is not None:
        try:
            problem = _probe(chosen)
        except Exception as exc:
            # Nothing in a probe is worth refusing to start over. If it cannot
            # decide, treat the folder as usable and let the ordinary code paths
            # fail in their own ordinary ways -- which is strictly no worse than
            # the behaviour before this check existed.
            print(f"  [storage] could not probe {chosen}: {exc}")
            problem = None
        if problem is None:
            # This is the branch every launch after the first takes, which is
            # exactly why the repair belongs here: a folder that never received
            # the licence would otherwise stay unlicensed for the life of the
            # installation.
            _restore_from_seed(chosen)
            return chosen

        # THE CHOSEN FOLDER CANNOT BE USED, AND THAT IS NOT A REASON TO START OVER.
        #
        # Falling through to the default here would open an empty app, and to the
        # owner an empty app is indistinguishable from every record they ever kept
        # being deleted. It boots on the default only so there is a server able to
        # SAY so -- storage_gate in main.py refuses every other request while this
        # is set, so nothing can be written into the wrong folder and no second,
        # diverging copy of their records can start accumulating.
        #
        # The pointer file is deliberately left alone. It is the only record of
        # where the records actually are, and the moment the drive answers again
        # the next launch uses it with nothing to put back.
        problem["pointer"] = str(root / POINTER)
        problem["fallback"] = str(root / "data")

        # CARRY ON IF THERE IS SOMETHING TO CARRY ON WITH.
        #
        # The owner should not have to be talked through a repair. If this
        # machine still holds a used records folder -- which it does after any
        # ordinary reinstall, because records live outside the app -- the app
        # opens on it and says so, and the person gets a working app on the
        # day the drive fails rather than a screen and a phone call.
        #
        # "mode" is the whole distinction and the gate in main.py reads it:
        #   fallback  working, on this computer's copy, with a banner saying so
        #   blocked   nothing here to work from -- stop, rather than show an
        #             empty app to someone who has years of records
        #
        # The pointer is untouched either way, so the next launch after the
        # drive comes back uses it again with nothing to put right.
        if _has_records(root / "data"):
            problem["mode"] = "fallback"
            print(f"  [storage] {chosen} cannot be used ({problem['reason']}); "
                  f"working from the records on this computer")
        else:
            problem["mode"] = "blocked"
            print(f"  [storage] {chosen} cannot be used ({problem['reason']}); "
                  f"and there is nothing here to fall back to")
        try:
            os.environ[STORAGE_PROBLEM_ENV] = json.dumps(problem)
        except (TypeError, ValueError):
            os.environ[STORAGE_PROBLEM_ENV] = json.dumps(
                {"reason": "unreadable", "mode": "blocked"})

    default = root / "data"

    # A .app carries its licence read-only inside itself; copy it out the first
    # time, before anything asks whether this copy has been used. Without this the
    # app starts with no licence and refuses to run, which looks like a faulty
    # download rather than a first run.
    seed = seed_dir()
    if seed is not None and not (default / "instance.env").exists():
        default.mkdir(parents=True, exist_ok=True)
        _carry_shipped_data(seed, default)

    # "Has this copy been used yet?" is instance.env, NOT finmate.db.
    #
    # A licensed bundle SHIPS data/finmate.db already made -- an empty database
    # carrying the branding -- so testing for the database meant the question was
    # never asked on the one kind of copy it was written for. instance.env holds
    # the per-installation secrets and is generated on the first real run, so it
    # is the marker that actually distinguishes "fresh out of the zip" from "in
    # use".
    # On macOS there is NO first-run location choice: records always go to the
    # default, which is Application Support — an internal, stable folder. Never
    # beside the .app (it may sit on a removable/read-only volume or in Downloads),
    # and never on an external/cloud drive, which disconnect and kill SQLite with a
    # bus error. The owner can still move them later from Profile → This computer →
    # "Records kept in" (that flow refuses unsafe volumes). The picker is kept for
    # other platforms, where the app can land in a full Downloads folder.
    if not (default / "instance.env").exists() and not in_app_bundle():
        picked = _ask_first_run(default)
        if picked and Path(picked).resolve() != default.resolve():
            target = Path(picked)
            target.mkdir(parents=True, exist_ok=True)
            _carry_shipped_data(default, target)
            _restore_from_seed(target)
            (root / POINTER).write_text(str(target) + "\n", encoding="utf-8")
            return target
    default.mkdir(parents=True, exist_ok=True)
    _restore_from_seed(default)
    return default


#: What the .app carries read-only and the records folder cannot do without.
#: Deliberately NOT carried-secrets.env: it holds the vault key this copy was
#: sealed with, and a copy already running on a generated key has encrypted things
#: with that one. Restoring the other key would make those permanently unreadable,
#: which is a worse fault than the one being repaired.
#:
#: No web address either: a copy asks its supplier for the one kept for it
#: (app/reserved_address.py) instead of carrying it in a file.
_SEED_ESSENTIALS = ("licence.json", "licence.key", "media")


def _seed_source(data: Path) -> Path | None:
    """Where this copy's shipped licence and branding can be read back from.

    Two shapes, one idea. A .app carries them read-only in Contents/Resources,
    because writing inside a bundle breaks its signature. A Windows copy ships
    `data/` beside the executable and keeps working there unless the owner chose
    another folder -- in which case the originals are still sitting beside the
    exe, untouched, and are exactly what a chosen folder missing its licence needs.

    Written as one function because the failure is one failure: a records folder
    without a licence, on a copy that has one a few directories away.
    """
    seed = seed_dir()
    if seed is not None:
        return seed
    try:
        shipped = install_dir() / "data"
    except Exception:
        return None
    if not shipped.is_dir() or shipped.resolve() == data.resolve():
        return None
    return shipped


def _restore_from_seed(data: Path) -> None:
    """Put back anything the bundle ships that the records folder is missing.

    Every launch, not just the first, and this is the point of it.

    A customer's copy was running as an UNLICENSED installation: no licence.json,
    so LICENSED_MODE was never set, so the licence gate was inert, the startup role
    sweep never ran and the admin guard let everything through. They were made an
    administrator of their own licensed copy and shown User management, Licences
    and the whole-installation export. Their branding said "App" too, because the
    database they were using was not the one that shipped.

    It could not correct itself. Once a records folder has been chosen, every later
    launch takes the `chosen is not None` path and returns immediately -- the seed
    was only ever copied on the first run, so a first run that missed it left the
    copy wrong for ever, and installing three updates changed nothing.

    Only ever adds what is absent. It cannot overwrite records, cannot replace a
    database, and cannot change a vault key.
    """
    seed = _seed_source(data)
    if seed is None or not data.is_dir():
        return
    import shutil
    for name in _SEED_ESSENTIALS:
        src, dst = seed / name, data / name
        if not src.exists() or dst.exists():
            continue
        try:
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            print(f"  [restore] put back {name}, which was missing")
        except OSError as exc:
            # Not fatal. A copy that is running is worth more than a tidy one, and
            # the licence gate will say plainly if the licence is still absent.
            print(f"  [restore] could not put back {name}: {exc}")


#: What branding._row() writes when it is asked for a name and finds none. A row
#: holding exactly this was created BY the app, not chosen by anybody.
_STOCK_NAME = "App"


def _is_default_branding(row) -> bool:
    """Is this row the placeholder the app makes for itself, or somebody's choice?

    The distinction is the whole of it, and getting it wrong the first time is why
    a customer went on staring at "App" and a rupee mark after the repair shipped.
    branding._row() CREATES a row the moment anything asks for the name, so a copy
    that ran once without its shipped database does not have an empty table -- it
    has a full one, holding "App", no tagline and no icon. Treating any existing
    row as deliberate meant the repair looked at that and politely declined.

    A row is the placeholder only if every part of it is still the placeholder. A
    customer who renamed their copy to anything at all keeps their name.
    """
    try:
        name = (row["app_name"] or "").strip()
        tagline = (row["tagline"] or "").strip()
        icon = int(row["icon_version"] or 0)
    except (KeyError, IndexError, TypeError, ValueError):
        return False        # an unfamiliar shape is not something to overwrite
    return (not name or name == _STOCK_NAME) and not tagline and icon == 0


def _restore_branding(data: Path) -> None:
    """Give the app its name back, if the database in use never had it.

    The name and icon are a row in the database (§9), and a licensed bundle ships
    one already carrying them. A copy running on a database it made for itself has
    no such row, so it calls itself "App" everywhere -- on the login screen, in the
    tab, on the home-screen shortcut. That is what the customer saw.

    Copies the row out of the shipped database into the one in use. Additive: if
    there is already a branding row it is left alone, because a name that was set
    on purpose must outrank the one that shipped.
    """
    seed = _seed_source(data)
    if seed is None:
        return
    src, dst = seed / "finmate.db", data / "finmate.db"
    if not src.is_file() or not dst.is_file() or src.samefile(dst):
        return
    import sqlite3
    try:
        # A timeout rather than the default of failing at once: if anything else
        # is mid-write, waiting is right and giving up silently is how this went
        # wrong the first time.
        out = sqlite3.connect(dst, timeout=15)
        try:
            cur = out.execute("SELECT name FROM sqlite_master "
                              "WHERE type='table' AND name='branding'")
            if not cur.fetchone():
                return
            out.row_factory = sqlite3.Row
            live = out.execute("SELECT * FROM branding LIMIT 1").fetchone()
            if live is not None and not _is_default_branding(live):
                return          # a name somebody chose; it outranks the shipped one
            src_db = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
            try:
                src_db.row_factory = sqlite3.Row
                row = src_db.execute("SELECT * FROM branding LIMIT 1").fetchone()
            finally:
                src_db.close()
            if row is None:
                return
            cols = [k for k in row.keys()]
            # Clear the placeholder first. INSERT alone leaves the app's own row
            # sitting at id 1, which is the one every reader picks up.
            if live is not None:
                out.execute("DELETE FROM branding")
            out.execute(f"INSERT INTO branding ({','.join(cols)}) VALUES "
                        f"({','.join('?' * len(cols))})", tuple(row[k] for k in cols))
            out.commit()
            print(f"  [restore] put the name and icon back "
                  f"({row['app_name']})")
        finally:
            out.close()
    except Exception as exc:
        # A name is not worth failing a launch over.
        print(f"  [restore] could not restore the branding: {exc}")


def _carry_shipped_data(src: Path, dst: Path) -> None:
    """Take what the bundle shipped over to the folder the owner chose.

    The licensed bundle's data folder is not empty: it holds the signed licence,
    the vault key generated for this copy alone, and a database carrying the app's
    name and icon. Pointing somewhere else without bringing those produces a copy
    that starts with no licence -- so it refuses to run -- and a different vault
    key, which would make saved passwords unreadable. Both look like the choice of
    folder having broken the app.

    Copies rather than moves, and never overwrites: if anything here fails the
    originals are still where they were, and the pointer is written only after
    this returns.
    """
    import shutil
    if not src.is_dir():
        return
    for item in src.iterdir():
        target = dst / item.name
        if target.exists():
            continue
        try:
            if item.is_dir():
                shutil.copytree(item, target)
            else:
                shutil.copy2(item, target)
        except OSError as exc:
            raise SystemExit(
                f"\n  Could not put your records in {dst}:\n    {exc}\n\n"
                f"  Nothing has been changed — start {early_brand()} again and\n"
                f"  choose a different folder.\n")


def _read_env_file(path: Path) -> dict:
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, _, v = line.partition("=")
                values[k.strip()] = v.strip()
    return values


def _new_push_pair() -> dict:
    """This copy's own push identity, or nothing if it cannot be made here.

    Nothing rather than a failed launch: without it push is unavailable, which
    the app already says plainly, and a copy that runs is worth more. It is
    tried again on the next start.
    """
    try:
        from app.vapid_keys import new_pair
        public, private = new_pair()
        return {"VAPID_PUBLIC_KEY": public, "VAPID_PRIVATE_KEY": private}
    except Exception as exc:  # noqa: BLE001 -- see above
        print(f"  [secrets] could not make a push key: {exc}")
        return {}


def instance_secrets(data: Path) -> dict:
    """This installation's secrets: made here on the first start, kept in instance.env.

    Every one of them is made on THIS computer. Baking them into the build would
    give every customer the same JWT signing key, so a token minted on one copy
    would be accepted by every other; and a vault key or push key chosen on the
    supplier's computer is one the supplier's computer could still hold. Until
    3.52 a personal download carried a vault key and push keys made there
    (data/carried-secrets.env); it carries none now.

    carried-secrets.env still wins where it exists. It comes with records moved
    from another computer, whose saved passwords were sealed with the key in it,
    and with copies installed before 3.52, which have used that key ever since.
    """
    import secrets as pysecrets

    keyfile = data / "instance.env"
    values = _read_env_file(keyfile)
    carried = _read_env_file(data / "carried-secrets.env")
    changed = False
    for name, maker in (("JWT_SECRET", lambda: pysecrets.token_urlsafe(48)),
                        ("MEDIA_SECRET", lambda: pysecrets.token_urlsafe(48)),
                        ("VAULT_KEY_HEX", lambda: pysecrets.token_hex(32))):
        if not values.get(name):
            values[name] = maker()
            changed = True

    def has_push(d: dict) -> bool:
        return bool(d.get("VAPID_PUBLIC_KEY") and d.get("VAPID_PRIVATE_KEY"))

    if not has_push(values) and not has_push(carried):
        pair = _new_push_pair()
        if pair:
            values.update(pair)
            changed = True
    if changed:
        keyfile.write_text(
            "# Generated for this installation. Losing VAULT_KEY_HEX makes every\n"
            "# saved password permanently unreadable — back this file up.\n"
            + "\n".join(f"{k}={v}" for k, v in values.items()) + "\n",
            encoding="utf-8")
    values.update(carried)
    return values


def prepare_environment() -> Path:
    """Point the app at a writable data folder and make sure it has its secrets."""
    data = resolve_data_dir()

    # The backend reads configuration through pydantic-settings, which takes
    # environment variables ahead of any .env file. Setting them here means the
    # packaged app needs no .env at all for the values that are always the same.
    os.environ.setdefault("DB_ENGINE", "sqlite")
    os.environ.setdefault("DB_FILE", str(data / "finmate.db"))
    os.environ.setdefault("MEDIA_ROOT", str(data / "media"))
    # Told, not worked out again. The app offers a screen for moving the records
    # folder, and it must write the SAME pointer this launcher reads on the next
    # start — a second copy of install_dir()'s reasoning inside the backend is a
    # second thing to get wrong, and the way to get it wrong is for the app to
    # write a pointer nothing ever reads.
    os.environ.setdefault("APP_DATA_DIR", str(data))
    os.environ.setdefault("APP_DATA_POINTER", str(install_dir() / POINTER))
    os.environ.setdefault("LICENSE_FILE", str(data / "licence.key"))

    for k, v in instance_secrets(data).items():
        os.environ.setdefault(k, v)

    # A packaged copy is ALWAYS a licensed copy, with the supplier's key built
    # into the program (app/publisher_key.py). Both used to come only from
    # licence.json in the records folder, so deleting that one file switched
    # every licence check off, and replacing it swapped the key that proves
    # licences and updates (2 January 2027). Assigned, not defaulted: nothing
    # set before the launch can turn them off.
    built_in = ""
    try:
        from app.publisher_key import PUBLIC_KEY_HEX as built_in
    except ImportError:
        built_in = ""
    if getattr(sys, "frozen", False):
        os.environ["LICENSED_MODE"] = "true"
    if built_in:
        os.environ["LICENSE_PUBLIC_KEY_HEX"] = built_in

    licence = data / "licence.json"
    if licence.exists():
        import json
        try:
            info = json.loads(licence.read_text(encoding="utf-8"))
            os.environ.setdefault("LICENSED_MODE", "true")
            # Only a build made for no supplier takes the key from here.
            os.environ.setdefault("LICENSE_PUBLIC_KEY_HEX", info.get("public_key", ""))
            if info.get("check_url"):
                # LICENSE_CHECK_URL, never PUBLIC_BASE_URL. This is the address of
                # the PUBLISHER's server, and putting it in PUBLIC_BASE_URL made a
                # customer's own copy report the publisher's private domain as
                # "your web address" -- on their Profile screen, on someone else's
                # computer. The customer's address is theirs to set and starts
                # empty. (setup.py, the source-bundle path, always did this right.)
                os.environ.setdefault("LICENSE_CHECK_URL", info["check_url"])
        except ValueError:
            pass
    return data


def ensure_account(data: Path) -> str:
    """First run: create the one account this copy signs in with.

    Returns the email of the account it has just created, and "" on every later
    launch, when one exists already. main() uses that to open the browser
    already signed in on the first run only (first_url below).
    """
    from app.database import Base, SessionLocal, engine
    from app.models import User

    # Taken out of the module at once, whatever happens next: it holds a password.
    global _first_run
    told, _first_run = _first_run, None

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(User).count():
            return ""
    finally:
        db.close()

    from create_account import create

    # Already answered, in the first-run window that also asked for the folder.
    if told:
        create(told["name"], told["email"], told["password"], told["role"])
        print(f"\n  Account created — sign in as {told['email']}\n")
        return told["email"]

    (name, email), role = _licence_holder(data), "user"

    # A window first. Someone who was handed this app should never have to meet a
    # console, and a shortcut-launched copy has no console to meet anyway.
    closed = False
    try:
        # wizard.py is bytecode inside the executable, so the build-time rename the
        # source bundle relies on cannot reach it. Handing it the name and colour
        # through the environment is what stops a renamed app asking for its
        # password under the name it was compiled with.
        try:
            from app.routers.branding import current as _branding
            from app.database import SessionLocal
            _db = SessionLocal()
            try:
                _b = _branding(_db)
                os.environ["APP_BRAND"] = _b["app_name"]
                os.environ["APP_THEME"] = _b["theme_color"]
            finally:
                _db.close()
        except Exception:
            pass        # the window is worth opening even unbranded
        import wizard
        licensed = {"name": name, "email": email} if email else None
        # The same one window as a first run, without the folder card: this is a
        # Mac, which keeps its records in one fixed place, or a copy whose folder
        # was settled on an earlier start that got no further.
        picked = wizard.ask_first_run(None, licensed)
        closed = picked == wizard.CLOSED
        if picked is None:
            picked = wizard.ask_account(licensed)
    except Exception:
        picked = None
    if closed:
        # They closed it. Nothing was made, and the next start asks again.
        raise SystemExit(0)
    if picked:
        create(picked["name"], picked["email"], picked["password"], picked["role"])
        print(f"\n  Account created — sign in as {picked['email']}\n")
        return picked["email"]

    if not sys.stdin or not sys.stdin.isatty():
        # No window and no console: nothing left to ask with.
        raise RuntimeError(
            f"{brand()} needs to set up its first account, which has to be done "
            f"from a console window. Run {brand()} from Terminal or Command Prompt "
            "once, then start it however you like afterwards.")

    print("\n  First run — let's create your sign-in.\n")
    if email:
        print(f"  This copy is licensed to {name} ({email}).")
    else:
        name = input("  Your name: ").strip() or "Owner"
        email = input("  Email address (your username): ").strip()
        role = "admin"          # an unlicensed copy is somebody's own installation
    while True:
        import getpass
        pw = getpass.getpass("  Choose a password (12+ characters): ")
        if len(pw) < 12:
            print("     Use at least 12 characters.")
            continue
        if getpass.getpass("  Type it again: ") != pw:
            print("     They don't match.")
            continue
        break
    create(name, email, pw, role)
    print(f"\n  Account created — sign in as {email}\n")
    return email


def first_url(local: str, created: str) -> str:
    """The address the browser is opened at.

    On the run that created the account it carries a one-time code, so the owner
    is not asked for the password they chose a moment ago. The page swaps the
    code for a session before it shows anything (frontend/src/handoff.ts), and
    the code is made by a plain function call rather than a request, so nothing
    on the network can ask for one (auth.first_run_code).

    That run also opens on the welcome screen, the three steps that finish a
    new copy (frontend/src/screens/Welcome.tsx): `open=welcome` rides along. It
    is kept when the code could not be made, because the page carries it across
    the sign-in screen, so the new owner still lands there after signing in.

    Every other launch gives the plain address: exactly what happened before
    this existed.
    """
    if not created:
        return local
    try:
        from app.routers.auth import first_run_code
        code = first_run_code(created)
    except Exception:
        code = ""
    return f"{local}/?handoff={code}&open=welcome" if code else f"{local}/?open=welcome"


def wait_until_listening(port: int, seconds: float = 60.0) -> bool:
    """True as soon as this computer's own server answers on `port`.

    uvicorn opens the port only once the app has finished starting, so an
    answer means the page will load. False if `seconds` pass without one.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            # Short, because a closed port on Windows is not refused at once:
            # the attempt hangs for a second or two, and that would be the
            # real pace of this loop.
            socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.2)


def open_browser(local: str, port: int, created: str) -> None:
    """Open the app in the browser, as soon as the server is there to answer.

    This used to be a fixed two-second wait. On a slow first start, which is
    when a new owner is watching, the browser arrived before the app did and
    showed "this site can't be reached". It also matters to the first-run
    code, which lives ninety seconds: it is made only now, for a server that
    is up to take it, so none of those seconds are spent waiting.

    If the server never answers, the address is opened and no code is made:
    the owner at least has the address in front of them to reload. A new owner
    still lands on the welcome screen that way, after signing in.
    """
    if wait_until_listening(port):
        webbrowser.open(first_url(local, created))
    else:
        webbrowser.open(f"{local}/?open=welcome" if created else local)


def brand() -> str:
    """What this copy calls itself, for the console a customer actually reads.

    The name is a row in the customer's own database, so this only works once
    prepare_environment() has pointed the app at it -- every caller here runs
    after that. Falls back rather than failing: a banner is not worth a crash.
    """
    try:
        from app.routers.branding import app_name
        return app_name()
    except Exception:
        # The data-location window opens before there is a database to read, so
        # fall back to the executable's own name -- the bundler renames it to the
        # product's name for each customer, which makes it the right answer here.
        if getattr(sys, "frozen", False):
            return Path(sys.executable).stem
        return "the app"


def _register_dll_dirs(base: Path) -> None:
    """Tell Windows where this build's native libraries live.

    onnxruntime_pybind11_state.pyd sits in _internal/onnxruntime/capi/ and needs
    onnxruntime.dll beside it plus the Microsoft C++ runtime, which PyInstaller
    puts in _internal/ itself. Python 3.8 stopped using PATH to resolve an
    extension module's dependencies, so a folder that is not registered simply is
    not searched -- and the failure reads as
    "DLL load failed ... A dynamic link library (DLL) initialization routine
    failed", which sounds like a corrupt file rather than a missing directory.

    Seen on a customer's Windows 10 machine and not on the build machine, which is
    what a search-path difference looks like from the outside.
    """
    if os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    for folder in (base, base / "onnxruntime" / "capi"):
        try:
            if folder.is_dir():
                os.add_dll_directory(str(folder))
        except OSError:
            pass


def _publish_version() -> None:
    """Tell the app which version it is, from the file the build stamped.

    Beside the executable rather than inside it, because the bundler renames the
    executable per customer and a plain file survives that untouched. Without this
    a copy reports "0", treats every release as newer, and offers an update it has
    already installed -- forever.
    """
    for candidate in (install_dir() / "version.txt", bundle_dir() / "version.txt"):
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    os.environ.setdefault("APP_VERSION", value)
                    return
        except OSError:
            pass


def main() -> int:
    base = bundle_dir()
    _register_dll_dirs(base)
    _publish_version()
    # The backend imports `app.*` and reads frontend/dist relative to itself.
    sys.path.insert(0, str(base / "backend"))
    os.chdir(str(base / "backend"))
    # Told, not inferred: inside the package app/ is frozen into the executable,
    # so the backend cannot find the web files by walking up from its own path.
    os.environ["FRONTEND_DIST"] = str(base / "backend" / "frontend" / "dist")

    data = prepare_environment()

    # Before ANYTHING reads the branding, and that ordering is the whole of it.
    # branding._row() creates the default row when it finds none -- so simply
    # printing the banner below was enough to put "App" in the database, after
    # which this function correctly declined to overwrite a name that appeared to
    # have been set. The repair ran, found a row, and did nothing; the customer
    # went on seeing "App".
    #
    # A read that writes is easy to walk past. If you add anything above this line
    # that touches the database, this stops working and nothing will say so.
    _restore_branding(data)

    print("=" * 66)
    print(f"  {brand()}")
    print("=" * 66)
    print(f"  Your data: {data}")

    try:
        created = ensure_account(data)
    except Exception as exc:
        print(f"\n  {exc}\n")
        pause()
        return 1

    port, held_back = choose_port(data)
    if held_back:
        print("\n" + held_back)
    # Publish the port that was actually chosen. free_port() moves on when 8080 is
    # taken, and without this the app's own "open this on your phone" address kept
    # naming 8080 — a link that goes nowhere, which is worse than none at all.
    os.environ["PORT"] = str(port)
    local = f"http://127.0.0.1:{port}"

    # Ask Windows to let phones on the same Wi-Fi through, once, on first run.
    # Without this the phone address below is printed and simply does not answer:
    # uvicorn listens on every interface, but the firewall drops the connection
    # before it arrives, and the usual first-run prompt never appears for a program
    # started from a shortcut or at login.
    lan_ok = True
    try:
        from app import lanaccess
        marker = data / ".lan-asked"
        first_time = not marker.exists()
        if first_time and not lanaccess.exists():
            # Said BEFORE the box appears, not after. An unexplained permission
            # prompt on the first launch of software somebody was handed reads as
            # malware; the same prompt, one line after being told it is coming and
            # what it is for, reads as the app doing what it said it would.
            print("\n  Windows needs permission before your phone can reach this\n"
                  "  computer. A permission box is about to appear:\n"
                  "    Yes  - use it from your phone on this Wi-Fi\n"
                  "    No   - keep it to this computer only\n"
                  "  Either way the app works. You can change it later in Profile.\n")
        # Honours "this computer only" when the owner chose it, and on a Mac
        # remembers the network it was set up on (see lanaccess).
        lanaccess.startup(first_time)
        marker.write_text("asked\n", encoding="utf-8")   # ask once, not every launch
        # Both conditions: a rule on a network Windows calls Public does nothing,
        # and that combination looks identical to having no rule at all.
        lan_ok = lanaccess.reachable()
    except Exception:
        pass

    print(f"\n  On this computer : {local}")
    print(f"  On your phone    : http://{lan_address()}:{port}"
          + ("" if lan_ok else "   (blocked by the firewall — see below)"))
    if not lan_ok:
        try:
            from app import lanaccess
            print("\n" + lanaccess.advice(port))
        except Exception:
            pass
    print(f"\n  Leave this window open. Press Ctrl+C to stop {brand()}.\n")

    # NO_BROWSER exists for anything that starts this copy without a person
    # watching -- a service, a scheduled task, or a test that launches the real
    # executable. Without it those all throw a browser window at whoever happens
    # to be at the machine.
    if os.environ.get("NO_BROWSER", "").strip().lower() not in ("1", "true", "yes"):
        threading.Thread(target=open_browser, args=(local, port, created),
                         daemon=True).start()

    import uvicorn
    from app.main import app
    # server_header=False: do not announce the server software in every
    # response. uvicorn adds it after the app middleware, so this is the
    # only place it can be turned off.
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning",
                access_log=False, server_header=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
