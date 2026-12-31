"""Throwaway SafeNest in PUBLISHER mode on 8099, to look at the screens only the
supplier has: Growth, Licences, Support.

demo_env.bat starts a throwaway with NO signing key, which is right for product
pictures and wrong here: without a key the copy is not a publisher, the
publisher-only routes are not registered, and the Growth page shows only "this
copy does not issue licences" (409).

This one has its own SQLite file in %TEMP%\\safenest-demo, no tunnel, no public
address, no Cloudflare account, and every secret made up on the spot, the
signing key included: it signs nothing real, and nothing it signs outlives the
folder. The live MySQL on 3307 and the service on 8080 are not touched.

Why it is Python and not a .bat: the first attempt set the made-up key with a
`for /f` line, which fails on a quoted path with spaces in it. The key was then
not set at all and the instance read backend/.env, where the REAL signing key
is. Every value is set here, in one dict, before the server starts.

    venv\\Scripts\\python.exe tools\\screenshots\\demo_publisher.py

It starts the server, makes the demo admin (priya@example.com, the same one
mkdemo.bat makes) once the tables exist, and stays up until it is stopped.
Then stop the python that listens on 8099 and delete %TEMP%\\safenest-demo.

With no email set up and no public address, "No waiting" cannot really send a
confirm email here. To see a waiting request in its three states on the
Licences list, write the `growth_events` rows with `growth.note(db,
"confirm_sent", <request id>)` and `"confirmed"`, from a script that sets the
same DB_ENGINE and DB_FILE first and checks `settings.database_url` is this
SQLite file before it writes.
"""
import os
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
PY = str(BACKEND / "venv" / "Scripts" / "python.exe")
PORT = "8099"


def main() -> int:
    home = Path(os.environ["TEMP"]) / "safenest-demo"
    home.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.update({
        "DB_ENGINE": "sqlite", "DB_FILE": str(home / "demo.db"), "MEDIA_ROOT": str(home / "media"),
        "SAFENEST_NO_TUNNEL": "1", "PUBLIC_BASE_URL": "", "LICENSED_MODE": "false",
        "CF_API_TOKEN": "", "CF_ACCOUNT_ID": "", "CF_ZONE_ID": "",
        "JWT_SECRET": secrets.token_hex(32), "VAULT_KEY_HEX": secrets.token_hex(32),
        "LICENSE_SIGNING_KEY_HEX": secrets.token_hex(32),
    })
    server = subprocess.Popen([PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                               "--port", PORT, "--no-access-log"], cwd=str(BACKEND), env=env)
    try:
        for _ in range(90):
            if server.poll() is not None:
                # Most often: something else already holds the port. guard.py
                # tells the story of what answered on 8099 the last time.
                print(f"the server stopped at once (exit {server.returncode}); is {PORT} in use?", flush=True)
                return 1
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=3).read()
                break
            except Exception:
                time.sleep(1)
        made = subprocess.run([PY, "create_admin.py", "Priya Sharma", "priya@example.com", "DemoHouse#2026"],
                              cwd=str(BACKEND), env=env, capture_output=True, text=True)
        print("demo admin:", made.returncode, (made.stdout or made.stderr).strip()[-200:], flush=True)
        server.wait()
    finally:
        if server.poll() is None:
            server.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
