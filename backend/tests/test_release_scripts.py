"""The two scripts that bring a build from GitHub onto this computer only ever
take OUR build (security re-audit, 2 January 2027).

Both repositories are public, so the Actions run list also shows runs with
somebody else's code in them: a pull request from a fork can name its branch
"android-9.9". publish_android_build.py takes only release.yml runs of this
repository and then refuses an APK not signed with the SafeNest release key;
fetch_mac_signed.py takes only sign-mac.yml runs on main of this repository.
"""
import hashlib
import importlib.util
import io
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "packaging" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


pab = _load("publish_android_build")
fms = _load("fetch_mac_signed")
SLUG = "iamRaghudarshan/safenest-mobile"


def _run(**kw):
    base = {"event": "push", "path": ".github/workflows/release.yml",
            "head_repository": {"full_name": SLUG}, "head_branch": "android-2.0.0",
            "conclusion": "success", "status": "completed", "run_number": 7, "id": 1}
    base.update(kw)
    return base


def test_only_our_release_runs_are_taken():
    assert pab._ours(_run(), SLUG)
    assert pab._ours(_run(event="workflow_dispatch"), SLUG)
    assert not pab._ours(_run(event="pull_request"), SLUG)
    assert not pab._ours(_run(head_repository={"full_name": "someone/safenest-mobile"}), SLUG)
    assert not pab._ours(_run(path=".github/workflows/other.yml"), SLUG)


def test_a_newer_run_from_a_fork_is_passed_over(monkeypatch):
    fork = _run(id=2, head_branch="android-9.9", event="pull_request",
                head_repository={"full_name": "someone/safenest-mobile"})
    mine = _run(id=1)
    monkeypatch.setattr(pab, "api", lambda _t, _p: {"workflow_runs": [fork, mine]})
    assert pab.pick_run("t", SLUG, None)["id"] == 1
    with pytest.raises(pab.Stop):
        pab.pick_run("t", SLUG, "android-9.9")


def _apk_signed_by(der: bytes) -> bytes:
    """A tiny zip with an APK signing block (v2) naming one certificate."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("AndroidManifest.xml", b"x")
    data = buf.getvalue()
    eocd = data.rfind(b"PK\x05\x06")
    cd = int.from_bytes(data[eocd + 16:eocd + 20], "little")

    def lp(b):
        return len(b).to_bytes(4, "little") + b
    signed = lp(b"") + lp(lp(der)) + lp(b"")            # digests, certificates, extras
    value = lp(lp(lp(signed) + lp(b"") + lp(b"")))      # one signer
    pair = (len(value) + 4).to_bytes(8, "little") + (0x7109871A).to_bytes(4, "little") + value
    size = len(pair) + 24
    block = size.to_bytes(8, "little") + pair + size.to_bytes(8, "little") + b"APK Sig Block 42"
    out = data[:cd] + block + data[cd:]
    at = eocd + len(block) + 16
    return out[:at] + (cd + len(block)).to_bytes(4, "little") + out[at + 4:]


def test_the_signer_is_read_from_the_signing_block(monkeypatch):
    der = b"not really a certificate, but bytes are bytes"
    apk = _apk_signed_by(der)
    assert zipfile.ZipFile(io.BytesIO(apk)).namelist() == ["AndroidManifest.xml"]
    assert pab.signing_certificates(apk) == {hashlib.sha256(der).hexdigest()}
    monkeypatch.setattr(pab, "_apksigner", lambda: None)
    with pytest.raises(pab.Stop):                    # somebody else's key
        pab.check_signer(apk)
    monkeypatch.setattr(pab, "RELEASE_CERT_SHA256", hashlib.sha256(der).hexdigest())
    assert "release key" in pab.check_signer(apk)


def test_an_unsigned_apk_is_refused(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("AndroidManifest.xml", b"x")
    monkeypatch.setattr(pab, "_apksigner", lambda: None)
    with pytest.raises(pab.Stop):
        pab.check_signer(buf.getvalue())


def _mac_run(**kw):
    base = {"event": "push", "head_branch": "main", "path": ".github/workflows/sign-mac.yml",
            "head_repository": {"full_name": SLUG}, "status": "completed",
            "conclusion": "success", "html_url": "u", "id": 1}
    base.update(kw)
    return base


def test_only_signing_runs_on_our_main_are_taken():
    assert fms.ours(_mac_run(), SLUG)
    assert fms.ours(_mac_run(event="workflow_dispatch"), SLUG)
    assert not fms.ours(_mac_run(head_branch="try-something"), SLUG)
    assert not fms.ours(_mac_run(event="pull_request"), SLUG)
    assert not fms.ours(_mac_run(head_repository={"full_name": "someone/x"}), SLUG)


def test_the_newest_of_our_own_signing_runs_is_the_one_used(monkeypatch):
    theirs = _mac_run(id=9, event="pull_request", head_repository={"full_name": "a/b"})
    monkeypatch.setattr(fms, "api", lambda _t, _p: {"workflow_runs": [theirs, _mac_run(id=3)]})
    assert fms.pick_run("t", SLUG, wait=0)["id"] == 3
