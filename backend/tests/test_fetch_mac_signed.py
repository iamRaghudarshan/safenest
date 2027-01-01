"""The check made on the signed Mac copy when it comes back from the signing job.

packaging/fetch_mac_signed.py decides whether signing changed only what signing
may change. Nobody here has a Mac, so that comparison is the one look this
machine gets at the signed app. Each rule it enforces has a case below, on a
made-up app of a dozen entries.
"""
import importlib.util
import io
import struct
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "fetch_mac_signed", ROOT / "packaging" / "fetch_mac_signed.py")
fms = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = fms          # dataclasses look their module up by name
_spec.loader.exec_module(fms)


def program(code: bytes, signature: bytes) -> bytes:
    """A made-up 64-bit program file: one load command, which says where the
    signature starts, then the code, then the signature."""
    dataoff = 32 + 16 + len(code)
    header = fms.THIN_64 + struct.pack("<IIIIIII", 0x0100000C, 0, 6, 1, 16, 0, 0)
    command = struct.pack("<IIII", fms.LC_CODE_SIGNATURE, 16, dataoff, len(signature))
    return header + command + code + signature


def archive(path: Path, entries: dict, top: str = "") -> Path:
    """A tar.gz of X.app: bytes make a file, a str makes a link, None a folder."""
    with tarfile.open(path, "w:gz") as tar:
        for rel, what in entries.items():
            info = tarfile.TarInfo(f"{top}X.app/{rel}")
            if what is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            elif isinstance(what, str):
                info.type = tarfile.SYMTYPE
                info.linkname = what
                tar.addfile(info)
            else:
                info.size = len(what)
                tar.addfile(info, io.BytesIO(what))
    return path


CODE = b"the program itself " * 40
LIB = b"a library " * 30
BEFORE = {
    "Contents": None,
    "Contents/Info.plist": b"<plist/>",
    "Contents/MacOS/App": program(CODE, b"ad hoc"),
    "Contents/MacOS/version.txt": b"3.50\n",
    "Contents/MacOS/._version.txt": b"extended attributes, as a Mac archives them",
    "Contents/Frameworks/version.txt": b"3.50\n",
    "Contents/Frameworks/lib.dylib": program(LIB, b"ad hoc"),
    "Contents/Frameworks/Python.framework/Versions/3.13/Resources/Info.plist": b"<plist/>",
    "Contents/Frameworks/base_library.zip": "../Resources/base_library.zip",
    "Contents/Resources/base_library.zip": b"PK the standard library",
    "Contents/Resources/version.txt": b"3.50\n",
    "Contents/Resources/seed-data/licence.json": b'{"licensed": true}',
    "Contents/_CodeSignature/CodeResources": b"the old seal",
}
GONE = object()


def signed(changes: dict | None = None) -> dict:
    """BEFORE as the signing job leaves it, then with `changes` laid over."""
    after = {rel: what for rel, what in BEFORE.items() if "/._" not in rel}
    after["Contents/MacOS/App"] = program(CODE, b"a Developer ID signature, much longer")
    after["Contents/Frameworks/lib.dylib"] = program(LIB, b"a Developer ID signature")
    after["Contents/MacOS/version.txt"] = "../Resources/version.txt"
    after["Contents/Frameworks/version.txt"] = "../Resources/version.txt"
    after["Contents/_CodeSignature/CodeResources"] = b"the new seal"
    after["Contents/CodeResources"] = b"Apple's ticket"
    for rel, what in (changes or {}).items():
        if what is GONE:
            after.pop(rel)
        else:
            after[rel] = what
    return after


def check(tmp_path, after: dict, before: dict = BEFORE):
    # The copy that is sent sits in a folder of its own; the signed one does not.
    a = fms.read_app(archive(tmp_path / "before.tar.gz", before, top="SafeNest-for-Mac/"))
    b = fms.read_app(archive(tmp_path / "after.tar.gz", after))
    return fms.compare(a, b)


def test_a_properly_signed_copy_passes(tmp_path):
    r = check(tmp_path, signed())
    assert r.problems == []
    assert r.facts["programs, code unchanged"] == 2
    assert r.facts["plain files moved to Resources"] == 2
    assert r.facts["other files, identical"] == 5
    assert r.facts["links"] == 1
    assert r.facts["programs, code not comparable"] == 0
    assert len(r.licence_sha) == 64


def test_a_changed_file_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/base_library.zip": b"PK something else"}))
    assert r.problems == ["changed by more than a signature: Contents/Resources/base_library.zip"]


def test_changed_code_is_caught_although_signing_changes_every_program_file(tmp_path):
    # The whole-file hash of a program differs after signing, always. What must
    # not differ is the part between the load commands and the signature.
    other = CODE[:-1] + b"!"
    assert len(other) == len(CODE)
    r = check(tmp_path, signed({"Contents/MacOS/App": program(other, b"a signature")}))
    assert r.problems == ["THE CODE of a program file changed: Contents/MacOS/App"]


def test_a_program_of_another_size_is_not_waved_through(tmp_path):
    r = check(tmp_path, signed({"Contents/MacOS/App": program(CODE + b"more", b"a signature")}))
    assert len(r.problems) == 1 and "layout of a program file changed" in r.problems[0]


def test_somebodys_licence_inside_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/seed-data/licence.key": b"a real licence"}))
    assert any("SOMEBODY'S LICENCE" in p for p in r.problems)
    assert any("seed-data should hold licence.json and nothing else" in p for p in r.problems)


def test_a_copy_that_would_not_ask_for_a_licence_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/seed-data/licence.json": GONE}))
    assert any("seed-data should hold licence.json" in p for p in r.problems)
    assert r.licence_sha == ""


def test_a_copy_without_apples_ticket_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/CodeResources": GONE}))
    assert r.problems == ["Apple's ticket is not inside the app (it was not stapled)"]


def test_a_mac_metadata_file_in_the_signed_copy_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/._base_library.zip": b"attributes"}))
    assert any("a ._ file is inside the signed app" in p for p in r.problems)


def test_a_plain_file_left_in_a_code_folder_is_caught(tmp_path):
    # Left there, macOS keeps its signature in extended attributes, and the
    # archive that carries the app to the customer drops them.
    r = check(tmp_path, signed({"Contents/MacOS/version.txt": b"3.50\n"}))
    assert r.problems == [
        "a plain file in a code folder was not moved to Resources: Contents/MacOS/version.txt"]


def test_a_moved_file_must_keep_its_bytes(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/version.txt": b"9.99\n"}))
    assert any("was not moved to Resources" in p for p in r.problems)


def test_a_new_file_nobody_expects_is_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/extra.bin": b"?"}))
    assert r.problems == ["new after signing, and not expected: Contents/Resources/extra.bin"]


def test_a_folder_one_archive_lists_and_the_other_does_not_is_no_change(tmp_path):
    # The first real signed copy was refused for exactly this. The archive made
    # on this PC lists seed-data only through the licence.json inside it; the
    # Mac's tar lists every folder by itself.
    r = check(tmp_path, signed({"Contents/Resources": None,
                                "Contents/Resources/seed-data": None,
                                "Contents/MacOS": None}))
    assert r.problems == []
    # And the other way round: listed before, only implied after.
    before = dict(BEFORE)
    before["Contents/Resources/seed-data"] = None
    assert check(tmp_path, signed(), before).problems == []


def test_a_new_empty_folder_is_still_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Resources/empty": None}))
    assert r.problems == ["new after signing, and not expected: Contents/Resources/empty"]


def test_a_missing_file_and_a_changed_link_are_caught(tmp_path):
    r = check(tmp_path, signed({"Contents/Info.plist": GONE,
                                "Contents/Frameworks/base_library.zip": "../../elsewhere"}))
    assert sorted(r.problems) == ["a link changed: Contents/Frameworks/base_library.zip",
                                  "gone after signing: Contents/Info.plist"]


def test_a_file_moved_into_a_new_resources_folder_is_allowed(tmp_path):
    before = dict(BEFORE)
    before["Contents/Frameworks/sub"] = None
    before["Contents/Frameworks/sub/data.bin"] = b"plain data"
    after = signed({"Contents/Frameworks/sub": None,
                    "Contents/Frameworks/sub/data.bin": "../../Resources/sub/data.bin",
                    "Contents/Resources/sub": None,
                    "Contents/Resources/sub/data.bin": b"plain data"})
    r = check(tmp_path, after, before)
    assert r.problems == []
    assert r.facts["plain files moved to Resources"] == 3


def test_a_plain_file_inside_a_framework_stays_where_it_is(tmp_path):
    # A framework is a bundle of its own: its Info.plist is not "a plain file in
    # a code folder", and the signed copy passes with it in place.
    rel = "Contents/Frameworks/Python.framework/Versions/3.13/Resources/Info.plist"
    assert not fms._in_code_place(rel)
    assert fms._in_code_place("Contents/Frameworks/version.txt")
    assert fms._in_code_place("Contents/MacOS/version.txt")
    assert not fms._in_code_place("Contents/Resources/version.txt")


def test_code_part_reads_only_what_it_understands():
    body = program(b"code", b"sig")
    start, end = fms.code_part(body)
    assert body[start:end] == b"code"
    assert fms.code_part(b"not a program") is None
    assert fms.code_part(b"\xca\xfe\xba\xbe" + b"\0" * 64) is None      # a "fat" file
    unsigned = fms.THIN_64 + struct.pack("<IIIIIII", 0x0100000C, 0, 6, 0, 0, 0, 0)
    assert fms.code_part(unsigned) is None


def test_only_the_files_the_job_makes_are_taken_from_its_zip(tmp_path):
    z = tmp_path / "artifact.zip"
    with zipfile.ZipFile(z, "w") as zf:
        for name in ("SafeNest-3.50-mac-signed.dmg", "SafeNest-3.50-mac-signed.tar.gz",
                     "SIGNED.txt", "SHA256SUMS.txt", "apple/notary-app-log.json",
                     "apple/notary-dmg-log.json", "../evil.txt", "sub/SIGNED.txt",
                     "run.sh", "apple/other.json"):
            zf.writestr(name, b"x")
    into = tmp_path / "in"
    into.mkdir()
    got = fms.unpack_artifact(z, into)
    assert sorted(got) == ["SHA256SUMS.txt", "SIGNED.txt", "SafeNest-3.50-mac-signed.dmg",
                           "SafeNest-3.50-mac-signed.tar.gz", "apple/notary-app-log.json",
                           "apple/notary-dmg-log.json"]
    assert not (tmp_path / "evil.txt").exists()
    assert sorted(p.name for p in into.rglob("*") if p.is_file()) == sorted(
        n.rsplit("/", 1)[-1] for n in got)


def test_the_record_is_read_by_its_labels():
    text = ("SafeNest 3.50 for Mac, signed and checked by Apple\n\n"
            "its sha256         : 058e34\n"
            "licence.json sha256: abcd\n"
            "team               : P57Y6ND67Y\n")
    assert fms.record_field(text, "its sha256") == "058e34"
    assert fms.record_field(text, "licence.json sha256") == "abcd"
    assert fms.record_field(text, "not there") == ""
