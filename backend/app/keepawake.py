"""Keep the computer awake while it is plugged in, so a phone can always reach it.

WHY
SafeNest's promise is that your records live on your own computer and your phone
reaches them from anywhere. Starting with the computer (autostart.py) covers a
reboot; it does not cover the computer going to sleep after half an hour of
nobody touching it, which is the default on most PCs and Macs. Then the phone's
request at nine in the evening finds nothing, and from the phone that looks
exactly like a broken app.

WHAT IT DOES, AND WHAT IT DOES NOT
It stops the computer from sleeping on its idle timer while it is on mains
power. It does NOT keep the screen on, it does nothing on battery, and it does
not override closing a laptop's lid: those are the person's own choices about
their machine, and the switch says so in as many words.

NO ADMINISTRATOR RIGHTS
  Windows  SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED), held by
           one long-lived thread and re-checked every minute against
           GetSystemPowerStatus, so it is dropped the moment the charger is
           pulled. The request dies with the process, so a crash cannot leave a
           computer that never sleeps.
  macOS    `caffeinate -s -w <our pid>`. -s holds the system awake only while on
           AC power (Apple's own rule), and -w makes it exit when we do.

Off by default. The choice is a marker file next to the database, like
autostart's own marker, so it survives a restart and needs no schema change.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from .sysexe import sysexe

_WINDOWS = os.name == "nt"
_MAC = sys.platform == "darwin"

MARKER = ".keep-awake"
CHECK_SECONDS = 60

_dir: Path | None = None
_lock = threading.Lock()
_wake = threading.Event()
_stop = threading.Event()
_thread: threading.Thread | None = None
_holding = False                    # Windows: the request is in force right now
_proc: subprocess.Popen | None = None   # macOS: the caffeinate child


def supported() -> bool:
    return _WINDOWS or _MAC


def _marker() -> Path | None:
    return (_dir / MARKER) if _dir else None


def enabled() -> bool:
    m = _marker()
    return bool(m and m.exists())


def on_mains() -> bool | None:
    """True on mains power, False on battery, None when it cannot be told.

    A desktop PC with no battery reports mains, which is what it is.
    """
    try:
        if _WINDOWS:
            import ctypes

            class _Power(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                            ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte),
                            ("SystemStatusFlag", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong),
                            ("BatteryFullLifeTime", ctypes.c_ulong)]
            p = _Power()
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(p)):
                return None
            return {0: False, 1: True}.get(p.ACLineStatus)
        if _MAC:
            out = subprocess.run([sysexe("pmset"), "-g", "batt"], capture_output=True,
                                 text=True, timeout=10).stdout
            if "AC Power" in out:
                return True
            if "Battery Power" in out:
                return False
    except Exception:
        return None
    return None


# ------------------------------------------------------------- holding it awake
def _win_hold(on: bool) -> None:
    """Ask Windows to keep the system (not the display) awake, or stop asking.

    Per-thread: only ever called from the one loop thread, which is what makes
    the request last."""
    import ctypes
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0)
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))


def _mac_start() -> None:
    global _proc
    if _proc is not None and _proc.poll() is None:
        return
    _proc = subprocess.Popen([sysexe("caffeinate"), "-s", "-w", str(os.getpid())],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _mac_stop() -> None:
    global _proc
    if _proc is not None:
        try:
            _proc.terminate()
            _proc.wait(timeout=5)
        except Exception:
            pass
    _proc = None


def _tick() -> None:
    """Make the computer's state match the setting. Called once a minute, and at
    once whenever the setting changes."""
    global _holding
    want = enabled()
    if _WINDOWS:
        # Unknown power source counts as mains: that is a desktop, and holding
        # a desktop awake when asked to is the whole point.
        hold = want and on_mains() is not False
        if hold or _holding:
            _win_hold(hold)
        _holding = hold
    elif _MAC:
        if want:
            _mac_start()
        else:
            _mac_stop()
        _holding = want


def _release() -> None:
    global _holding
    if _WINDOWS and _holding:
        try:
            _win_hold(False)
        except Exception:
            pass
    if _MAC:
        _mac_stop()
    _holding = False


def _loop() -> None:
    while not _stop.is_set():
        try:
            _tick()
        except Exception as exc:
            print(f"[keep-awake] {exc}")
        _wake.wait(CHECK_SECONDS)
        _wake.clear()
    _release()


# ------------------------------------------------------------------------- API
def start(data_dir) -> None:
    """Begin following the setting. Safe to call more than once."""
    global _dir, _thread
    _dir = Path(data_dir)
    if not supported():
        return
    with _lock:
        if _thread is not None and _thread.is_alive():
            _wake.set()
            return
        _stop.clear()
        _thread = threading.Thread(target=_loop, daemon=True, name="keep-awake")
        _thread.start()


def stop() -> None:
    _stop.set()
    _wake.set()


def set_enabled(on: bool) -> dict:
    if not supported():
        raise RuntimeError("Staying awake is only set up for Windows and macOS.")
    m = _marker()
    if m is None:
        raise RuntimeError("The app has not finished starting. Try again in a moment.")
    if on:
        m.parent.mkdir(parents=True, exist_ok=True)
        m.write_text("on\n", encoding="utf-8")
    elif m.exists():
        m.unlink()
    _wake.set()
    return status()


def status() -> dict:
    if not supported():
        return {"supported": False, "enabled": False, "on_mains": None, "awake_now": False,
                "reason": "Staying awake is only set up for Windows and macOS."}
    on = enabled()
    mains = on_mains() if on else None
    return {"supported": True, "enabled": on, "on_mains": mains,
            "awake_now": bool(on and mains is not False)}
