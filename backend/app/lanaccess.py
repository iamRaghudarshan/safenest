"""Let phones on the same Wi-Fi actually reach this computer.

THE PROBLEM THIS SOLVES
The launcher prints two addresses -- one for this computer, one for your phone --
and the phone one simply did not work. The server was never at fault: uvicorn
binds 0.0.0.0, so it listens on every interface. Windows Firewall silently drops
the inbound connection before it arrives.

A first-run firewall prompt is supposed to cover this, but it only appears for a
program with a visible window in the foreground, and the app is usually launched
from a shortcut or at login by autostart.py. So most people never see the prompt,
and the address they were told to use on their phone just times out with nothing
anywhere explaining why. Printing a longer message would not fix it -- the person
holding the phone cannot act on a firewall rule they do not know how to write.

WHAT IT DOES
Adds one inbound TCP rule for this executable on private networks only. Public
networks -- cafes, airports -- are deliberately left alone: this is a machine
holding somebody's financial records, and it should not answer strangers on a
hotel network because they once wanted it on their phone at home.

ELEVATION
Creating a firewall rule needs administrator rights, which per autostart.py's
reasoning a licensed customer may not have. So it is attempted unelevated first
(it succeeds if they are an admin), and only then falls back to one UAC prompt.
If both fail, `advice()` gives the person something they can actually do.

macOS has no equivalent problem: the application firewall is off by default and
allows incoming connections for signed binaries when on.

THE OWNER'S CHOICE IS KEPT BY THE APP (2 January 2027)
The copy listens on every network connection, and until now the owner's "No"
only skipped the Windows firewall rule. Windows keeps a cafe out by itself --
the rule is for Private networks only -- but a Mac has no such thing, so on a
cafe or office Wi-Fi anybody nearby could open the sign-in page, and the
owner's own phone on that Wi-Fi would connect to it unencrypted. So the choice
is now kept beside the records and honoured by main.py::lan_gate on every
visit from another device, on every platform:

  .lan-off       "this computer only", on every network, until Allow is pressed.
  .lan-networks  (Mac) the networks phones may use it on, one router hardware
                 address a line. The network a copy first starts on is where it
                 was set up and is added by itself; pressing Allow adds the
                 current one. Anywhere else the copy does not answer phones,
                 which is what Windows' Public networks already do.
"""
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from .sysexe import sysexe

_WINDOWS = os.name == "nt"
RULE_PREFIX = "SafeNest LAN"      # a literal, not the brand: see _rule_name()

OFF_MARKER = ".lan-off"
NETWORKS_FILE = ".lan-networks"
#: The ports the launcher chooses from (runner.free_port), so the firewall rule
#: opens those and nothing else the program might ever listen on.
PORTS = "8080-8099"
#: How long an answer about the owner's choice and the current network is kept.
#: lan_gate asks on every visit from another device; netsh and route are slow.
CACHE_SECONDS = 30


def _no_window() -> dict:
    """Keep netsh from flashing a console window over the app."""
    if not _WINDOWS:
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return {"startupinfo": si, "creationflags": 0x08000000}   # CREATE_NO_WINDOW


def _exe() -> str:
    """The program the rule is for -- the packaged .exe, or python when running
    from source (where the rule is a developer convenience, not a shipped one)."""
    return str(Path(sys.executable).resolve())


def _rule_name() -> str:
    """Stable across renames, on purpose.

    The rule is keyed to the executable, not the brand. Naming it after the app
    would leave an orphaned rule behind every time somebody renamed their copy,
    and Windows would accumulate one per name it had ever had.
    """
    return f"{RULE_PREFIX} ({Path(_exe()).stem})"


def exists() -> bool:
    if not _WINDOWS:
        return True
    try:
        r = subprocess.run(
            [sysexe("netsh"), "advfirewall", "firewall", "show", "rule",
             f"name={_rule_name()}"],
            capture_output=True, text=True, timeout=15, **_no_window())
        return r.returncode == 0 and "No rules match" not in (r.stdout or "")
    except Exception:
        return False


def _add_command() -> list:
    return [sysexe("netsh"), "advfirewall", "firewall", "add", "rule",
            f"name={_rule_name()}", "dir=in", "action=allow",
            f"program={_exe()}", "enable=yes",
            # Private only. See the module docstring: a records machine has no
            # business answering an airport network.
            "profile=private", "protocol=TCP",
            # The app's own ports, and only devices on this network. Without
            # these the rule let the program accept anything, from anywhere
            # Windows counts as Private.
            f"localport={PORTS}", "remoteip=localsubnet"]


def ensure(elevate: bool = False) -> tuple[bool, str]:
    """Let devices on this network in: the owner pressed Allow. Returns (allowed, how).

    Clears "this computer only" and, on a Mac, adds the current network. On
    Windows it also makes sure the firewall rule is there.

    `elevate` is opt-in because a UAC dialog appearing unrequested, at login, on
    a machine somebody was handed, is alarming rather than helpful.
    """
    if not _WINDOWS:
        _allow_here()
        return True, "allowed on this network"
    if exists():
        _allow_here()
        return True, "already allowed"
    try:
        r = subprocess.run(_add_command(), capture_output=True, text=True,
                           timeout=20, **_no_window())
        if r.returncode == 0:
            _allow_here()
            return True, "added"
    except Exception:
        pass
    if not elevate:
        return False, "needs administrator"
    try:
        import ctypes
        args = " ".join(f'"{a}"' if " " in a else a for a in _add_command()[1:])
        # ShellExecuteW with "runas" is the only way to raise a UAC prompt from a
        # process that is not already elevated.
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sysexe("netsh"), args, None, 0)
        if int(rc) > 32:
            ok = exists()
            if ok:
                _allow_here()
            return ok, "added with permission"
        return False, "permission refused"
    except Exception as exc:
        return False, f"could not ask: {exc}"


def remove() -> bool:
    """Keep the app to this computer: the owner pressed Block. True when done.

    The choice is written down first, so it holds even when the firewall rule
    cannot be deleted -- and on a Mac, where there is no rule at all and this
    used to report success while changing nothing.
    """
    folder = _records_dir()
    kept = False
    if folder is not None:
        try:
            (folder / OFF_MARKER).write_text("this computer only\n", encoding="utf-8")
            (folder / NETWORKS_FILE).unlink(missing_ok=True)
            kept = True
        except OSError:
            kept = False
    reset_cache()
    if not _WINDOWS:
        return kept
    try:
        r = subprocess.run(
            [sysexe("netsh"), "advfirewall", "firewall", "delete", "rule",
             f"name={_rule_name()}"],
            capture_output=True, text=True, timeout=20, **_no_window())
        return kept or r.returncode == 0
    except Exception:
        return kept


def startup(first_time: bool) -> None:
    """What the launcher does at every start: honour the owner's choice.

    Windows: put the firewall rule back unless the owner chose "this computer
    only", asking with a permission box the first time only. A "No" in that box
    is kept as the choice: an account with administrator rights used to have
    the rule added silently at the next start, whatever the answer had been.
    Mac: remember the network the copy was set up on.
    """
    folder = _records_dir()
    if folder is not None and (folder / OFF_MARKER).exists():
        return
    if not _WINDOWS:
        remember_first_network()
        return
    ok, how = ensure(elevate=first_time)
    if first_time and not ok and how == "permission refused" and folder is not None:
        try:
            (folder / OFF_MARKER).write_text("no, at the first start\n", encoding="utf-8")
        except OSError:
            pass
    reset_cache()


# ---------------------------------------------------------- the owner's choice
_choice: tuple[float, bool] = (0.0, True)
_network: tuple[float, str] = (0.0, "")


def reset_cache() -> None:
    """Forget cached answers, after the choice changes (and in tests)."""
    global _choice, _network
    _choice = (0.0, True)
    _network = (0.0, "")


def _records_dir() -> Path | None:
    """The records folder, where the choice is kept beside the licence."""
    try:
        from .config import settings
        return settings.license_path.parent
    except Exception:
        return None


def _trusted_networks() -> set[str]:
    folder = _records_dir()
    if folder is None:
        return set()
    try:
        text = (folder / NETWORKS_FILE).read_text(encoding="utf-8")
    except OSError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}


def _trust(network: str) -> None:
    folder = _records_dir()
    if folder is None or not network:
        return
    known = _trusted_networks() | {network}
    try:
        (folder / NETWORKS_FILE).write_text("\n".join(sorted(known)) + "\n",
                                            encoding="utf-8")
    except OSError:
        pass


def _allow_here() -> None:
    """Pressing Allow: clear "this computer only", and on a Mac trust this network."""
    folder = _records_dir()
    if folder is not None:
        try:
            (folder / OFF_MARKER).unlink(missing_ok=True)
        except OSError:
            pass
    if not _WINDOWS:
        _trust(network_id())
    reset_cache()


def remember_first_network() -> None:
    """The first network a Mac copy starts on is where it was set up, so phones
    there keep working with nothing to press. Does nothing once one is known."""
    if _WINDOWS or _trusted_networks():
        return
    net = network_id()
    if net:
        _trust(net)
        reset_cache()


def parse_gateway(route_out: str) -> str:
    """The default router's address from `route -n get default`, or ""."""
    m = re.search(r"^\s*gateway:\s*([0-9.]+)\s*$", route_out or "", re.M)
    return m.group(1) if m else ""


def parse_router_id(arp_out: str) -> str:
    """The router's hardware address from `arp -n <address>`, written in full, or ""."""
    m = re.search(r"\sat\s+([0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5})\b", (arp_out or "").lower())
    return ":".join(p.zfill(2) for p in m.group(1).split(":")) if m else ""


def network_id() -> str:
    """Which network this Mac is on, as its router's hardware address, or "".

    A Mac has no "Private" or "Public" network, so the router is what tells home
    from a cafe. Both the routing table and the ARP cache can be read by any
    account. "" when it cannot be told (no network, not a Mac), which keeps the
    old behaviour rather than shutting a phone out on a guess.
    """
    global _network
    if sys.platform != "darwin":
        return ""
    at, value = _network
    if time.time() - at < CACHE_SECONDS:
        return value
    value = ""
    try:
        route = subprocess.run([sysexe("route"), "-n", "get", "default"],
                               capture_output=True, text=True, timeout=5)
        gateway = parse_gateway(route.stdout)
        if gateway:
            arp = subprocess.run([sysexe("arp"), "-n", gateway],
                                 capture_output=True, text=True, timeout=5)
            value = parse_router_id(arp.stdout)
    except Exception:
        value = ""
    _network = (time.time(), value)
    return value


def wanted() -> bool:
    """May other devices on this network use the app right now?

    Asked by main.py::lan_gate on every visit from another device, so the answer
    is cached for CACHE_SECONDS.
    """
    global _choice
    at, value = _choice
    if time.time() - at < CACHE_SECONDS:
        return value
    value = _decide()
    _choice = (time.time(), value)
    return value


def choice_off() -> bool:
    """Has the owner chosen "this computer only"?"""
    folder = _records_dir()
    return bool(folder is not None and (folder / OFF_MARKER).exists())


def _decide() -> bool:
    if choice_off():
        return False
    if _WINDOWS:
        # The rule is the owner's yes; Windows' Private/Public does the rest.
        return exists()
    net = network_id()
    if not net:
        return True
    trusted = _trusted_networks()
    return not trusted or net in trusted


def _powershell(script: str) -> tuple[int, str]:
    try:
        r = subprocess.run(
            [sysexe("powershell"), "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=25, **_no_window())
        return r.returncode, (r.stdout or "").strip()
    except Exception:
        return 1, ""


def networks() -> list:
    """Each connected network and how Windows has classified it.

    This is the other half of the problem, and the half nobody guesses. Windows
    marks most newly joined networks **Public**, and a Public network ignores a
    private-profile firewall rule entirely -- so the rule is present, correct, and
    does nothing. The symptom is identical to having no rule at all: the phone
    just times out.
    """
    if not _WINDOWS:
        return []
    rc, out = _powershell(
        "Get-NetConnectionProfile | ForEach-Object "
        "{ $_.Name + '|' + $_.NetworkCategory }")
    if rc != 0 or not out:
        return []
    rows = []
    for line in out.splitlines():
        name, _, cat = line.partition("|")
        if name.strip():
            rows.append({"name": name.strip(), "category": cat.strip() or "Unknown"})
    return rows


def on_private_network() -> bool:
    """True when at least one connected network is Private or Domain."""
    if not _WINDOWS:
        return True
    nets = networks()
    if not nets:
        return True     # cannot tell; do not claim a problem that may not exist
    return any(n["category"] in ("Private", "DomainAuthenticated", "Domain")
               for n in nets)


def make_private(elevate: bool = True) -> tuple[bool, str]:
    """Reclassify the connected networks as Private.

    Offered rather than done quietly. Marking a network Private is the correct
    thing on somebody's home Wi-Fi and the wrong thing in a hotel, and only the
    person standing there knows which one they are on.
    """
    if not _WINDOWS:
        return True, "not needed on this platform"
    script = ("Get-NetConnectionProfile | Where-Object "
              "{ $_.NetworkCategory -eq 'Public' } | "
              "Set-NetConnectionProfile -NetworkCategory Private")
    rc, _ = _powershell(script)
    if rc == 0 and on_private_network():
        return True, "changed"
    if not elevate:
        return False, "needs administrator"
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sysexe("powershell"),
            f'-NoProfile -NonInteractive -Command "{script}"', None, 0)
        if int(rc) > 32:
            import time
            time.sleep(1.5)      # the elevated process runs detached
            return on_private_network(), "changed with permission"
        return False, "permission refused"
    except Exception as exc:
        return False, f"could not ask: {exc}"


def reachable() -> bool:
    """Can a phone on the same Wi-Fi actually get through right now?

    Both conditions, because either one alone is silently useless.
    """
    return wanted() and on_private_network()


def lan_address() -> str:
    """This machine's address on the local network, or "" if it has none.

    Asks the routing table which interface reaches the internet rather than
    trusting the hostname: on a laptop with a VPN or Docker installed,
    gethostbyname() routinely returns a virtual adapter nothing else can reach.
    """
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))       # no packet is sent by a UDP connect
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        s.close()


_wifi_cache: tuple[float, str] = (0.0, "")


def parse_wifi_name(netsh_out: str) -> str:
    """The SSID from `netsh wlan show interfaces`, or "".

    Matches the "SSID" line only, never "BSSID", and only for an interface
    that is connected. Pure, so it has a test.
    """
    connected = False
    for raw in (netsh_out or "").splitlines():
        key, sep, val = raw.partition(":")
        if not sep:
            continue
        k, v = key.strip().lower(), val.strip()
        if k == "state":
            connected = v.lower() == "connected"
        elif k == "ssid" and connected and v:
            return v
    return ""


def wifi_name() -> str:
    """The Wi-Fi network this computer is on, or "" (cable, none, not Windows).

    Shown by the phone when a direct connection fails ("join PTSPL_WAP 2"), so
    the person compares two names instead of guessing. Cached five minutes:
    the phone asks for addresses often and netsh is slow.
    """
    global _wifi_cache
    if not _WINDOWS:
        return ""
    import time
    at, name = _wifi_cache
    if time.time() - at < 300:
        return name
    try:
        r = subprocess.run([sysexe("netsh"), "wlan", "show", "interfaces"],
                           capture_output=True, text=True, timeout=8, **_no_window())
        name = parse_wifi_name(r.stdout or "")
    except Exception:
        name = ""
    _wifi_cache = (time.time(), name)
    return name


def lan_url(port: int | None = None) -> str:
    ip = lan_address()
    if not ip:
        return ""
    return f"http://{ip}:{port or int(os.environ.get('PORT', '8080'))}"


def advice(port: int) -> str:
    """What to tell someone whose phone cannot reach the app.

    Names the actual command rather than describing the Windows Firewall UI:
    it is one line they can paste, and it does not go stale when Microsoft moves
    the setting again.
    """
    if not _WINDOWS:
        return ""
    lines = ["  Your phone cannot reach this computer yet:"]
    if not exists():
        lines += ["",
                  "  * Windows Firewall is blocking it. In Command Prompt as",
                  "    administrator, run:",
                  "",
                  f'      netsh advfirewall firewall add rule name="{_rule_name()}"',
                  f'        dir=in action=allow program="{_exe()}" enable=yes',
                  f"        profile=private protocol=TCP localport={PORTS}"
                  " remoteip=localsubnet"]
    if not on_private_network():
        nets = ", ".join(n["name"] for n in networks()) or "your Wi-Fi"
        lines += ["",
                  f"  * Windows treats {nets} as a Public network, which hides this",
                  "    computer from your own devices. In Settings > Network &",
                  "    internet > Wi-Fi, open the network and choose Private.",
                  "    Only do this on a network you trust."]
    lines += ["",
              "  Both can be done from inside the app:",
              "  Profile > Use it on another device > Phones on this Wi-Fi.\n"]
    return "\n".join(lines)
