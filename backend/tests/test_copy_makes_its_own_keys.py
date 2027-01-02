"""A copy makes its own secret keys, on the computer it runs on (2 January 2027).

A personal download used to carry a vault key and push keys made on the
supplier's computer (data/carried-secrets.env). The vault key seals the
passwords a family saves, so one made there was a key the supplier's computer,
and every backup of it, could still hold. A copy now makes them itself the
first time it starts. A key that came with moved records, or that a copy
installed before this has used ever since, still wins.
"""
import base64
import importlib.util
import sys
from pathlib import Path

from app import vapid_keys

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _runner():
    return _load("runner_own_keys", ROOT / "packaging" / "runner.py")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _env(path: Path) -> dict:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            out[k] = v
    return out


def test_a_push_key_pair_has_the_shape_push_needs():
    public, private = vapid_keys.new_pair()
    assert len(_unb64(public)) == 65 and _unb64(public)[0] == 4   # uncompressed P-256
    assert len(_unb64(private)) == 32
    assert vapid_keys.new_pair() != (public, private)


def test_a_new_copy_makes_every_key_itself_and_keeps_them(tmp_path):
    runner = _runner()
    first = runner.instance_secrets(tmp_path)
    for name in ("JWT_SECRET", "MEDIA_SECRET", "VAULT_KEY_HEX",
                 "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY"):
        assert first.get(name), name
    assert len(bytes.fromhex(first["VAULT_KEY_HEX"])) == 32
    kept = _env(tmp_path / "instance.env")
    assert kept["VAULT_KEY_HEX"] == first["VAULT_KEY_HEX"]
    assert kept["VAPID_PRIVATE_KEY"] == first["VAPID_PRIVATE_KEY"]
    # The next start reads them back. Nothing is made twice.
    assert runner.instance_secrets(tmp_path) == first


def test_a_copy_from_before_gets_push_keys_and_keeps_its_vault_key(tmp_path):
    runner = _runner()
    (tmp_path / "instance.env").write_text(
        "JWT_SECRET=j\nMEDIA_SECRET=m\nVAULT_KEY_HEX=" + "ab" * 32 + "\n", encoding="utf-8")
    got = runner.instance_secrets(tmp_path)
    assert got["VAULT_KEY_HEX"] == "ab" * 32 and got["JWT_SECRET"] == "j"
    assert got["VAPID_PUBLIC_KEY"] and got["VAPID_PRIVATE_KEY"]
    assert _env(tmp_path / "instance.env")["VAULT_KEY_HEX"] == "ab" * 32


def test_a_key_that_came_with_the_copy_still_wins(tmp_path):
    """Moved records were sealed with it; a copy installed before 3.52 has used it since."""
    runner = _runner()
    (tmp_path / "carried-secrets.env").write_text(
        "# kept\nVAULT_KEY_HEX=" + "cd" * 32 + "\nVAPID_PUBLIC_KEY=pub\nVAPID_PRIVATE_KEY=priv\n",
        encoding="utf-8")
    got = runner.instance_secrets(tmp_path)
    assert got["VAULT_KEY_HEX"] == "cd" * 32
    assert (got["VAPID_PUBLIC_KEY"], got["VAPID_PRIVATE_KEY"]) == ("pub", "priv")
    # No second push identity is made beside the one it already has.
    assert "VAPID_PRIVATE_KEY" not in _env(tmp_path / "instance.env")


def test_a_copy_still_starts_when_it_cannot_make_a_push_key(tmp_path, monkeypatch):
    runner = _runner()
    monkeypatch.setattr(runner, "_new_push_pair", lambda: {})
    got = runner.instance_secrets(tmp_path)
    assert got["VAULT_KEY_HEX"] and "VAPID_PRIVATE_KEY" not in got
    # It tries again on the next start rather than never.
    monkeypatch.setattr(runner, "_new_push_pair",
                        lambda: {"VAPID_PUBLIC_KEY": "p", "VAPID_PRIVATE_KEY": "q"})
    assert runner.instance_secrets(tmp_path)["VAPID_PRIVATE_KEY"] == "q"


def _setup(monkeypatch, tmp_path):
    setup = _load("bundle_setup_own_keys", ROOT / "bundle" / "setup.py")
    monkeypatch.setattr(setup, "BACKEND", ROOT / "backend")
    monkeypatch.setattr(setup, "venv_python", lambda: Path(sys.executable))
    monkeypatch.setattr(setup, "ENV_FILE", tmp_path / "backend.env")
    return setup


def test_a_source_copy_makes_its_own_keys(tmp_path, monkeypatch):
    setup = _setup(monkeypatch, tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    setup.write_env({"data_dir": str(data), "db_engine": "sqlite"})
    env = _env(tmp_path / "backend.env")
    assert len(bytes.fromhex(env["VAULT_KEY_HEX"])) == 32
    assert len(_unb64(env["VAPID_PUBLIC_KEY"])) == 65
    assert len(_unb64(env["VAPID_PRIVATE_KEY"])) == 32


def test_a_source_copy_keeps_the_keys_its_records_came_with(tmp_path, monkeypatch):
    setup = _setup(monkeypatch, tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    (data / "carried-secrets.env").write_text(
        "VAULT_KEY_HEX=" + "ef" * 32 + "\nVAPID_PUBLIC_KEY=pub\nVAPID_PRIVATE_KEY=priv\n",
        encoding="utf-8")
    setup.write_env({"data_dir": str(data), "db_engine": "sqlite"})
    env = _env(tmp_path / "backend.env")
    assert env["VAULT_KEY_HEX"] == "ef" * 32
    assert (env["VAPID_PUBLIC_KEY"], env["VAPID_PRIVATE_KEY"]) == ("pub", "priv")
