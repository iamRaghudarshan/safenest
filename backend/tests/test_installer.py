"""The Windows Setup.exe a customer downloads (app/installer.py).

The script is checked as text, because the rules that matter are in it: no
administrator needed, the records folder never overwritten or removed, and the
firewall rule named the way the app will look for it. One test compiles a real
(tiny) Setup when Inno Setup is on this computer; nothing here installs
anything.
"""
from pathlib import Path

import pytest

from app import installer, lanaccess, personal_copy


def _script(**kw):
    args = dict(source=Path(r"C:\work\SafeNest-for-Windows"), out_dir=Path(r"C:\out"),
                out_name="setup", brand="SafeNest", exe_name="SafeNest.exe", version="3.48")
    return installer.script(**{**args, **kw})


def test_it_installs_without_administrator_into_the_users_own_folder():
    s = _script()
    assert "PrivilegesRequired=lowest" in s
    assert r"DefaultDirName={localappdata}\Programs\SafeNest" in s
    assert "AppVersion=3.48" in s


def test_the_records_folder_is_never_overwritten_or_removed():
    s = _script()
    lines = [l for l in s.splitlines() if l.startswith("Source:")]
    program, licence, data = lines
    assert r'Excludes: "\data\*"' in program            # the program line skips data
    assert "licence.key" in licence and "onlyifdoesntexist" not in licence   # licence is refreshed
    assert "onlyifdoesntexist" in data and 'Excludes: "licence.key"' in data
    for line in (licence, data):
        assert "uninsneveruninstall" in line


def test_the_firewall_rule_is_the_one_the_app_looks_for(monkeypatch):
    monkeypatch.setattr(lanaccess, "_exe", lambda: r"C:\x\SafeNest.exe")
    assert installer.firewall_rule("SafeNest.exe") == lanaccess._rule_name()
    s = _script()
    assert f'name=""{lanaccess._rule_name()}""' in s
    assert "profile=private" in s and "Verb: runas" in s and "Tasks: phone" in s


def test_a_brand_with_odd_characters_cannot_break_the_script():
    s = _script(brand='Fin"Mate {Home}', exe_name="Fin{Mate.exe")
    assert 'AppName=Fin"Mate {Home}' in s                    # [Setup] values are not quoted
    assert r'{localappdata}\Programs\Fin"Mate {{Home}' in s    # { doubled where constants expand
    assert r'Name: "{userprograms}\Fin""Mate {{Home}"' in s    # " doubled inside a quoted value
    assert r"{app}\Fin{{Mate.exe" in s


def test_windows_copies_are_a_setup_only_when_one_can_be_made(monkeypatch, tmp_path):
    monkeypatch.setattr(personal_copy.bundler, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(installer, "available", lambda: True)
    assert personal_copy.copy_path("L-1", "windows", "3.48").name == "windows-3.48.exe"
    assert personal_copy.copy_path("L-1", "mac", "3.48").name == "mac-3.48.tar.gz"
    monkeypatch.setattr(installer, "available", lambda: False)
    assert personal_copy.copy_path("L-1", "windows", "3.48").name == "windows-3.48.zip"


def test_a_zip_made_earlier_is_still_served(monkeypatch, tmp_path):
    monkeypatch.setattr(personal_copy.bundler, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(installer, "available", lambda: True)
    assert personal_copy.built_path("L-1", "windows", "3.48") is None
    old = personal_copy.copy_path("L-1", "windows", "3.48", ".zip")
    old.parent.mkdir(parents=True)
    old.write_bytes(b"PK")
    assert personal_copy.built_path("L-1", "windows", "3.48") == old
    assert personal_copy.status("L-1", "windows", "3.48") == "ready"
    assert personal_copy.download_name("windows", old).endswith("-for-Windows.zip")
    new = personal_copy.copy_path("L-1", "windows", "3.48")
    new.write_bytes(b"MZ")
    assert personal_copy.built_path("L-1", "windows", "3.48") == new      # the Setup wins
    assert personal_copy.download_name("windows", new).endswith("-Setup.exe")
    assert personal_copy.media_type(new) != personal_copy.media_type(old)


@pytest.mark.skipif(not installer.available(), reason="Inno Setup is not installed here")
def test_a_real_setup_compiles(tmp_path):
    src = tmp_path / "SafeNest-for-Windows"
    (src / "_internal").mkdir(parents=True)
    (src / "data").mkdir()
    (src / "SafeNest.exe").write_bytes(b"MZ stand-in")
    (src / "_internal" / "lib.txt").write_text("library")
    (src / "data" / "licence.key").write_text("TOKEN")
    (src / "data" / "finmate.db").write_bytes(b"db")
    out = installer.build(source=src, target=tmp_path / "out" / "windows-9.9.exe",
                          brand="SafeNest", exe_name="SafeNest.exe", version="9.9")
    assert out.is_file() and out.read_bytes()[:2] == b"MZ" and out.stat().st_size > 100_000
    assert [p.name for p in out.parent.iterdir()] == ["windows-9.9.exe"]   # nothing left behind


def test_a_missing_program_is_refused_before_compiling(tmp_path):
    if not installer.available():
        pytest.skip("Inno Setup is not installed here")
    (tmp_path / "empty").mkdir()
    with pytest.raises(FileNotFoundError):
        installer.build(source=tmp_path / "empty", target=tmp_path / "x.exe",
                        brand="SafeNest", exe_name="SafeNest.exe", version="1")
