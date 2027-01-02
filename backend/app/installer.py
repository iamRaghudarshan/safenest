"""One Setup.exe for a Windows customer, instead of a zip to unpack.

WHY
The Windows download was a zip. The customer had to unpack it, find the program
inside, and run it from wherever the unpacked folder happened to land -- usually
Downloads, which is also where people clean up. The first launch then raised an
administrator prompt nobody had mentioned. A Setup.exe is the thing people
already know how to use: double-click, Next, done.

WHAT THE SETUP DOES
  - installs to the user's own Programs folder, so it needs no administrator
    and the app can still update itself in place;
  - adds Start menu and desktop icons, and an uninstaller;
  - offers (ticked) to let phones on the same Wi-Fi reach this computer. That
    one step needs Windows' permission box, and it now appears during install,
    where a permission box is expected, with a sentence saying what it is for.
    It writes exactly the rule lanaccess.py would, so the app finds it there on
    first run and does not ask again;
  - starts the app when it finishes.
Starting with Windows is still switched on by the app itself on first run
(autostart.ensure_default), because that is where the customer can turn it off.

WHAT IT MUST NEVER DO
Overwrite or remove the customer's records. Installing again over an existing
copy replaces the program and the licence and leaves everything else in `data`
alone; uninstalling leaves `data` behind.

HOW
Inno Setup's command-line compiler, run here on the publisher's computer when a
personal copy is prepared (personal_copy.py). When it is not installed nothing
breaks: `available()` is False and the customer gets the zip as before.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import lanaccess

#: Identifies the product to Windows across versions, so a newer Setup upgrades
#: the installed copy instead of adding a second one. Never change it.
APP_ID = "{{7E1B0C5A-52C4-4A9B-9D0E-5AFE4E570001}"
COMPILE_TIMEOUT = 20 * 60


def iscc_path() -> Path | None:
    """Inno Setup's compiler, or None.

    Only from places another Windows account cannot write to: the path named
    in the settings (INNO_SETUP_ISCC), the machine-wide Program Files, and the
    folder of the account this server runs under. Every account's own folder
    used to be searched as well, so any account on the computer could put a
    program called ISCC.exe in its own folder and have this server run it --
    as the system account -- while it built a customer's Setup (2 January
    2027). A per-user install elsewhere is named in the settings instead.
    """
    from .config import settings
    named = (settings.inno_setup_iscc or os.environ.get("INNO_SETUP_ISCC", "")).strip()
    places = [Path(named)] if named else []
    for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.environ.get("LOCALAPPDATA") and str(Path(os.environ["LOCALAPPDATA"]) / "Programs")):
        if root:
            places.append(Path(root) / "Inno Setup 6" / "ISCC.exe")
    for p in places:
        try:
            if p.is_file():
                return p
        except OSError:
            continue
    return None


def available() -> bool:
    return os.name == "nt" and iscc_path() is not None


def _q(value: str) -> str:
    """A value inside a quoted Inno Setup string: its only escape is "" for "."""
    return str(value).replace('"', '""')


def _const(value: str) -> str:
    """Text that Inno expands constants in: a literal { must be doubled."""
    return _q(value).replace("{", "{{")


def _plain(value: str) -> str:
    """A [Setup] value. Those are not quoted, so nothing is escaped; a line
    break is the only thing that could end one early."""
    return " ".join(str(value).split())


def firewall_rule(exe_name: str) -> str:
    """The rule name lanaccess.py looks for, for an executable of this name."""
    return f"{lanaccess.RULE_PREFIX} ({Path(exe_name).stem})"


def script(*, source: Path, out_dir: Path, out_name: str, brand: str, exe_name: str,
           version: str, icon: Path | None = None) -> str:
    """The Inno Setup script for one customer's copy.

    `source` is the folder build_licensed made: the program, `_internal`, and
    `data` holding the licence, an empty database and this copy's own keys.
    """
    brand_c, exe_c = _const(brand), _const(exe_name)
    brand_s, exe_s = _plain(brand), _plain(exe_name)
    brand_dir, exe_dir = brand_s.replace("{", "{{"), exe_s.replace("{", "{{")
    rule = _q(firewall_rule(exe_name))
    icon_line = f'SetupIconFile={icon}\n' if icon and icon.is_file() else ""
    return f"""; Written by app/installer.py. Not kept: made again for every copy.
[Setup]
AppId={APP_ID}
AppName={brand_s}
AppVersion={_plain(version or "1")}
AppPublisher={brand_s}
DefaultDirName={{localappdata}}\\Programs\\{brand_dir}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
OutputDir={out_dir}
OutputBaseFilename={_plain(out_name)}
{icon_line}UninstallDisplayIcon={{app}}\\{exe_dir}
UninstallDisplayName={brand_s}
WizardStyle=modern
Compression=lzma2/fast
SolidCompression=no
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This sets up [name] on this computer. It takes about a minute.%n%nYour photos and files stay on this computer. Your licence is already inside, so there is nothing to type.
FinishedLabel=[name] is ready. It opens in your browser, where you create your account.

[Tasks]
Name: "phone"; Description: "Let my phone use it on this Wi-Fi (Windows will ask for permission once)"
Name: "desktopicon"; Description: "Put an icon on the desktop"

[Files]
; The program. Replaced on every install.
Source: "{source}\\*"; DestDir: "{{app}}"; Excludes: "\\data\\*"; Flags: recursesubdirs createallsubdirs ignoreversion
; The licence is replaced too: a fresh download carries the current one.
Source: "{source}\\data\\licence.key"; DestDir: "{{app}}\\data"; Flags: ignoreversion uninsneveruninstall skipifsourcedoesntexist
; Everything else in data is the customer's from the moment it lands. Never
; overwritten by installing again, never removed by uninstalling.
Source: "{source}\\data\\*"; DestDir: "{{app}}\\data"; Excludes: "licence.key"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{{userprograms}}\\{brand_c}"; Filename: "{{app}}\\{exe_c}"; WorkingDir: "{{app}}"
Name: "{{userdesktop}}\\{brand_c}"; Filename: "{{app}}\\{exe_c}"; WorkingDir: "{{app}}"; Tasks: desktopicon

[Run]
; Private networks only, the same rule app/lanaccess.py writes. "runas" is what
; raises Windows' permission box; refusing it changes nothing else.
Filename: "{{sys}}\\netsh.exe"; Parameters: "advfirewall firewall add rule name=""{rule}"" dir=in action=allow program=""{{app}}\\{exe_c}"" enable=yes profile=private protocol=TCP localport=8080-8099 remoteip=localsubnet"; Verb: runas; Flags: shellexec runhidden waituntilterminated; Tasks: phone; StatusMsg: "Asking Windows to let your phone connect..."
Filename: "{{app}}\\{exe_c}"; WorkingDir: "{{app}}"; Description: "Open {brand_c} now"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
; What the app adds for itself on first run (app/autostart.py).
Type: files; Name: "{{userstartup}}\\SafeNest.cmd"
"""


def _icon(png: Path, target: Path) -> Path | None:
    """A Windows .ico made from the brand's picture. None if it cannot be made;
    the Setup then carries Inno's own icon, which is not worth failing over."""
    try:
        from PIL import Image
        with Image.open(png) as im:
            im.convert("RGBA").save(target, format="ICO",
                                    sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (256, 256)])
        return target
    except Exception as exc:
        print(f"[installer] no icon: {exc}")
        return None


def build(*, source: Path, target: Path, brand: str, exe_name: str, version: str,
          icon_png: Path | None = None) -> Path:
    """Compile `source` (a build_licensed folder) into the Setup.exe at `target`."""
    iscc = iscc_path()
    if os.name != "nt" or iscc is None:
        raise FileNotFoundError("Inno Setup is not installed on this computer")
    source, target = Path(source).resolve(), Path(target).resolve()
    if not (source / exe_name).is_file():
        raise FileNotFoundError(f"{exe_name} is not in {source}")
    work = target.parent
    work.mkdir(parents=True, exist_ok=True)
    stem = target.stem + ".building"
    iss = work / f"{stem}.iss"
    ico = _icon(icon_png, work / f"{stem}.ico") if icon_png and icon_png.is_file() else None
    try:
        # UTF-8 with a BOM: how Inno Setup knows the script is not ANSI.
        iss.write_text(script(source=source, out_dir=work, out_name=stem, brand=brand,
                              exe_name=exe_name, version=version, icon=ico),
                       encoding="utf-8-sig", newline="\r\n")
        r = subprocess.run([str(iscc), "/Q", str(iss)], capture_output=True, text=True,
                           timeout=COMPILE_TIMEOUT, errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        made = work / f"{stem}.exe"
        if r.returncode != 0 or not made.is_file():
            tail = ((r.stderr or "") + (r.stdout or "")).strip()[-400:]
            raise RuntimeError(f"Inno Setup failed ({r.returncode}): {tail}")
        made.replace(target)                 # appears whole or not at all
        return target
    finally:
        for f in (iss, ico, work / f"{stem}.exe"):
            try:
                if f:
                    f.unlink()
            except OSError:
                pass
