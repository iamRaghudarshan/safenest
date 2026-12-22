"""Don't sleep while plugged in (Profile > Keep it running).

The rules the switch's own words promise: off by default, held only on mains
power, dropped the moment the charger goes, and released when the app stops.
Run against stubs, so nothing here actually keeps this computer awake.
"""
from __future__ import annotations

import pytest

from app import keepawake


@pytest.fixture
def win(tmp_path, monkeypatch):
    calls: list[bool] = []
    monkeypatch.setattr(keepawake, "_WINDOWS", True)
    monkeypatch.setattr(keepawake, "_MAC", False)
    monkeypatch.setattr(keepawake, "_dir", tmp_path)
    monkeypatch.setattr(keepawake, "_holding", False)
    monkeypatch.setattr(keepawake, "_win_hold", lambda on: calls.append(on))
    power = {"mains": True}
    monkeypatch.setattr(keepawake, "on_mains", lambda: power["mains"])
    return calls, power


def test_off_by_default_holds_nothing(win):
    calls, _ = win
    keepawake._tick()
    assert calls == [] and keepawake.enabled() is False
    assert keepawake.status()["awake_now"] is False


def test_on_mains_it_holds_and_on_battery_it_lets_go(win):
    calls, power = win
    keepawake.set_enabled(True)
    keepawake._tick()
    assert calls[-1] is True and keepawake._holding
    assert keepawake.status() == {"supported": True, "enabled": True,
                                  "on_mains": True, "awake_now": True}

    power["mains"] = False
    keepawake._tick()
    assert calls[-1] is False and not keepawake._holding
    assert keepawake.status()["awake_now"] is False


def test_unknown_power_source_counts_as_mains(win):
    calls, power = win
    power["mains"] = None          # a desktop with no battery to ask about
    keepawake.set_enabled(True)
    keepawake._tick()
    assert calls[-1] is True


def test_turning_it_off_releases_the_hold(win):
    calls, _ = win
    keepawake.set_enabled(True)
    keepawake._tick()
    keepawake.set_enabled(False)
    keepawake._tick()
    assert calls[-1] is False and not keepawake._holding
    # And off stays quiet: no repeated calls while nothing is held.
    n = len(calls)
    keepawake._tick()
    assert len(calls) == n


def test_release_on_stop(win):
    calls, _ = win
    keepawake.set_enabled(True)
    keepawake._tick()
    keepawake._release()
    assert calls[-1] is False


def test_setting_survives_as_a_marker_file(win, tmp_path):
    keepawake.set_enabled(True)
    assert (tmp_path / keepawake.MARKER).is_file()
    keepawake.set_enabled(False)
    assert not (tmp_path / keepawake.MARKER).exists()


def test_unsupported_platform_says_so(monkeypatch, tmp_path):
    monkeypatch.setattr(keepawake, "_WINDOWS", False)
    monkeypatch.setattr(keepawake, "_MAC", False)
    monkeypatch.setattr(keepawake, "_dir", tmp_path)
    assert keepawake.status()["supported"] is False
    with pytest.raises(RuntimeError):
        keepawake.set_enabled(True)


def test_mac_runs_caffeinate_only_while_on(monkeypatch, tmp_path):
    started, stopped = [], []
    monkeypatch.setattr(keepawake, "_WINDOWS", False)
    monkeypatch.setattr(keepawake, "_MAC", True)
    monkeypatch.setattr(keepawake, "_dir", tmp_path)
    monkeypatch.setattr(keepawake, "_mac_start", lambda: started.append(1))
    monkeypatch.setattr(keepawake, "_mac_stop", lambda: stopped.append(1))
    keepawake._tick()
    assert not started
    keepawake.set_enabled(True)
    keepawake._tick()
    assert started
    keepawake.set_enabled(False)
    keepawake._tick()
    assert stopped
