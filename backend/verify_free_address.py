"""End to end: a free address, made for real, reached from the internet, removed.

Uses the REAL Cloudflare account in backend/.env and a throwaway SQLite
database (never the live one). It:

  1. downloads Cloudflare's connector into a temp folder and checks the
     signature, exactly as a customer's computer would;
  2. claims `sncheck-<random>.<licence domain>` through the real
     /api/licence/address endpoint, with a licence signed by the real key;
  3. runs the connector with the token it got back, in front of a tiny local
     server, and fetches https://<name>/api/health from the internet until the
     server's own random marker comes back;
  4. confirms a second claim of the same name is refused;
  5. releases it through /api/licence/address/release and confirms the DNS
     record and the tunnel are gone.

Nothing on the live tunnel or the live site is touched. Cleans up after itself
even when a step fails.

Run from backend/:  venv/Scripts/python.exe verify_free_address.py
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="safenest-free-addr-"))
os.environ.update(DB_ENGINE="sqlite", DB_FILE=str(TMP / "t.db"),
                  MEDIA_ROOT=str(TMP / "media"), LICENSED_MODE="false")
sys.path.insert(0, str(Path(__file__).parent))

import requests  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import cfbinary, cftunnel, ist, licensing, models, tunnelrun  # noqa: E402,F401
from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.routers import licences  # noqa: E402

assert str(settings.sqlite_path).startswith(str(TMP)), "must not touch the real database"
results: list[tuple[str, bool, str]] = []


def step(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)
    return ok


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


MARK = secrets.token_hex(8)


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"service": "finmate-api", "probe": MARK}).encode()
        self.send_response(200 if self.path == "/api/health" else 404)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> int:
    if not settings.licence_hosting_enabled or not settings.license_signing_key_hex:
        print("Cloudflare or the signing key is not configured in backend/.env")
        return 2
    Base.metadata.create_all(engine)
    db = SessionLocal()
    label = "sncheck-" + secrets.token_hex(3)
    host = cftunnel.hostname_for(label)
    mid = secrets.token_hex(32)
    made_tunnel = ""
    proc = None
    try:
        # 1. the connector, fetched and checked like a customer's computer would
        cfbinary.local_dir = lambda: TMP / "connector"
        real_binary = tunnelrun.binary
        tunnelrun.binary = lambda: ""
        t0 = time.time()
        exe = cfbinary.ensure()
        tunnelrun.binary = real_binary
        step("connector downloaded and signed by Cloudflare",
             Path(exe).is_file() and cfbinary.signed_by_cloudflare(Path(exe)),
             f"{Path(exe).stat().st_size // 1_000_000} MB in {time.time() - t0:.0f}s")

        # 2. claim through the real endpoint
        token, _ = licensing.issue(settings.license_signing_key_hex, key_id="CHECK1",
                                   name="Probe", email="probe@example.com", days=1,
                                   issuer="https://app.example.com")
        now = ist.now()
        db.add(models.License(key_id="CHECK1", name="Probe", email="probe@example.com",
                              role="user", issued_on=ist.today(), token=token,
                              machine_id=mid, created_at=now, updated_at=now))
        db.commit()
        app = FastAPI()
        app.include_router(licences.public)
        c = TestClient(app)
        r = c.get("/api/licence/address/check", params={"name": label}).json()
        step("name reported free before claiming", r.get("ok") is True, r.get("hostname", ""))
        port = free_port()
        r = c.post("/api/licence/address", json={"licence": token, "machine_id": mid,
                                                 "name": label, "port": port})
        if not step("claimed through /api/licence/address", r.status_code == 200, r.text[:160]):
            return 1
        got = r.json()
        made_tunnel = got["tunnel_id"]
        step("DNS record exists at Cloudflare", cftunnel.dns_exists(host), host)

        # 3. run it and reach it from the internet
        srv = HTTPServer(("127.0.0.1", port), Health)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log = open(TMP / "connector.log", "w", encoding="utf-8", errors="replace")
        proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "run",
                                 "--token", got["tunnel_token"]],
                                stdout=log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 60:
            if "Registered tunnel connection" in (TMP / "connector.log").read_text(
                    encoding="utf-8", errors="replace"):
                break
            time.sleep(2)
        step("connector connected to Cloudflare",
             "Registered tunnel connection" in (TMP / "connector.log").read_text(
                 encoding="utf-8", errors="replace"), f"in {time.time() - t0:.0f}s")

        # Ask Cloudflare's public resolver, not this PC's: a router that was
        # asked a moment too early caches "no such name" for up to 30 minutes,
        # which says nothing about whether the address works.
        ip = ""
        for _ in range(12):
            try:
                ans = requests.get("https://1.1.1.1/dns-query",
                                   params={"name": host, "type": "A"},
                                   headers={"accept": "application/dns-json"},
                                   timeout=10).json().get("Answer") or []
                ip = next((a["data"] for a in ans if a.get("type") == 1), "")
            except Exception:
                ip = ""
            if ip:
                break
            time.sleep(5)
        step("public DNS resolves the name", bool(ip), ip)
        seen, why, t0 = None, "", time.time()
        while ip and time.time() - t0 < 150:
            out = subprocess.run(["curl", "-s", "--max-time", "10", "--resolve",
                                  f"{host}:443:{ip}", f"https://{host}/api/health"],
                                 capture_output=True, text=True)
            try:
                if json.loads(out.stdout or "{}").get("probe") == MARK:
                    seen = True
                    break
                why = (out.stdout or out.stderr or "no answer")[:80]
            except ValueError:
                why = (out.stdout or "")[:80]
            time.sleep(5)
        step("reached https://%s through the tunnel" % host, bool(seen),
             f"in {time.time() - t0:.0f}s" if seen else f"last: {why}")

        # 4. nobody else can take the name
        r = c.get("/api/licence/address/check", params={"name": label}).json()
        step("same name now reported taken", r.get("ok") is False, r.get("reason", ""))
        r = c.get("/api/licence/address/check", params={"name": "app"}).json()
        step("reserved name refused", r.get("ok") is False, r.get("reason", ""))

        # 5. release
        proc.terminate()
        proc.wait(timeout=20)
        proc = None
        r = c.post("/api/licence/address/release",
                   json={"licence": token, "machine_id": mid})
        step("released through /api/licence/address/release", r.status_code == 200, r.text[:120])
        made_tunnel = "" if r.status_code == 200 else made_tunnel
        time.sleep(3)
        step("DNS record removed", not cftunnel.dns_exists(host))
        t = cftunnel._call("GET", f"/accounts/{settings.cf_account_id}/cfd_tunnel/{got['tunnel_id']}")
        step("tunnel deleted", bool(t.get("deleted_at")), str(t.get("deleted_at")))
    finally:
        if proc:
            proc.terminate()
        if made_tunnel:                      # a failure part-way: leave nothing behind
            cftunnel.deprovision(host, made_tunnel)
            print("cleaned up", host)
        db.close()
    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
