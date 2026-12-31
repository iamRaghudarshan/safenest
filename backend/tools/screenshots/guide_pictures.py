"""Real pictures for the website guide, taken from the throwaway instance.

Only ever 127.0.0.1:8099, and only after guard.py has proved that the server
there is backed by the demo SQLite file. The form is filled in and never sent.

The Welcome screen is shown the way a new owner sees it. A throwaway has no
web address and no phone, so those few answers are given to the page by this
script (the address is an example name, the QR code holds an example code).
Nothing is written to any server for them.

    venv/Scripts/python.exe tools/screenshots/guide_pictures.py <shots folder>

Start the throwaway first (demo_publisher.py). The setup window is not a web
page: guide_setup_window.py photographs that one. guide_pictures_cut.py then
cuts everything to the files the guide shows.
"""
import asyncio
import base64
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websockets

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from guard import assert_throwaway  # noqa: E402

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
PORT = 9243
BASE = "http://127.0.0.1:8099"
OUT = Path(sys.argv[1])
PROFILE = OUT / "chrome-profile"

HOST = "your-name.safenesthub.in"
ADDR = {"lan": "http://192.168.1.20:8080", "wifi": "http://192.168.1.20:8080",
        "public": "https://" + HOST}
STATE = {"phone_done": False}


def welcome(_method, _url):
    done = STATE["phone_done"]
    return {
        "mine": True, "show": True, "all_done": False, "name": "Priya", "platform": "windows",
        "address": {"done": True, "url": ADDR["public"], "host": HOST},
        "free": {"available": True, "domain": "safenesthub.in"},
        "phone": {"done": done, "device": "Priya's phone" if done else "", "count": 1 if done else 0},
        "spare": {"done": False, "at": None, "days": None},
    }


# Longest first: "/api/auth/pair/status" must be tried before "/api/auth/pair".
MOCKS = [
    ("/api/welcome", welcome),
    ("/api/hosting/addresses", lambda m, u: ADDR),
    ("/api/auth/pair/status", lambda m, u: {"state": "waiting"}),
    ("/api/auth/pair", lambda m, u: {"code": "EXAMPLE1", "id": "example", "expires_in": 600}),
    ("/api/hosting/local-network", lambda m, u: {"platform": "windows", "allowed": True,
                                                 "rule": True, "private_network": True}),
    ("/api/hosting/always-on", lambda m, u: {"startup": {"enabled": False},
                                             "awake": {"supported": True, "enabled": False},
                                             "tunnel": {"running": True}}),
]


def call(method, path, token=None, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def target():
    for _ in range(80):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json", timeout=2) as r:
                for t in json.load(r):
                    if t.get("type") == "page":
                        return t["webSocketDebuggerUrl"]
        except Exception:
            pass
        time.sleep(0.5)
    raise SystemExit("Chrome did not start")


class Cdp:
    def __init__(self, ws):
        self.ws, self.n, self.waiting = ws, 0, {}

    async def reader(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if msg.get("id") in self.waiting:
                self.waiting.pop(msg["id"]).set_result(msg)
            elif msg.get("method") == "Fetch.requestPaused":
                asyncio.create_task(self.paused(msg["params"]))

    async def paused(self, p):
        url, method = p["request"]["url"], p["request"]["method"]
        if url.startswith(("data:", "blob:", "about:")):
            await self.send("Fetch.continueRequest", requestId=p["requestId"])
            return
        if not url.startswith(BASE):
            # Nothing but the throwaway is ever asked for anything.
            await self.send("Fetch.failRequest", requestId=p["requestId"], errorReason="BlockedByClient")
            return
        for key, answer in MOCKS:
            if key in url:
                body = json.dumps(answer(method, url)).encode()
                await self.send("Fetch.fulfillRequest", requestId=p["requestId"], responseCode=200,
                                responseHeaders=[{"name": "Content-Type", "value": "application/json"}],
                                body=base64.b64encode(body).decode())
                return
        await self.send("Fetch.continueRequest", requestId=p["requestId"])

    async def send(self, method, **params):
        self.n += 1
        i = self.n
        fut = asyncio.get_running_loop().create_future()
        self.waiting[i] = fut
        await self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        msg = await asyncio.wait_for(fut, 60)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error']}")
        return msg.get("result", {})

    async def ev(self, expr):
        r = await self.send("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")

    async def shot(self, name, selector=None, pad=0):
        clip = None
        if selector:
            box = await self.ev(
                "(() => {const e = document.querySelector(" + json.dumps(selector) + ");"
                "if (!e) return null; e.scrollIntoView({block: 'center'});"
                "const r = e.getBoundingClientRect();"
                "return {x: r.left + scrollX, y: r.top + scrollY, w: r.width, h: r.height}})()")
            if not box:
                print(f"  {name}: NOT FOUND {selector}")
                return
            await asyncio.sleep(0.8)
            clip = {"x": max(0, box["x"] - pad), "y": max(0, box["y"] - pad),
                    "width": box["w"] + 2 * pad, "height": box["h"] + 2 * pad, "scale": 1}
        kw = {"format": "png"}
        if clip:
            kw.update(clip=clip, captureBeyondViewport=True)
        r = await self.send("Page.captureScreenshot", **kw)
        f = OUT / f"{name}.png"
        f.write_bytes(base64.b64decode(r["data"]))
        size = f"{round(clip['width'])}x{round(clip['height'])}" if clip else "window"
        print(f"  {name:22} {size:10} {f.stat().st_size // 1024} KB")


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    token = call("POST", "/api/auth/login",
                 body={"email": "priya@example.com", "password": "DemoHouse#2026"})["token"]
    assert_throwaway(BASE, token)
    # A throwaway calls itself "App" in purple. The pictures are of SafeNest.
    try:
        call("PUT", "/api/branding", token,
             {"app_name": "SafeNest", "short_name": "SafeNest", "theme_color": "#1877F2"})
    except Exception as e:  # the pictures still say what happened
        print("  branding not set:", e)

    chrome = subprocess.Popen(
        [CHROME, "--headless=new", f"--remote-debugging-port={PORT}", f"--user-data-dir={PROFILE}",
         "--no-first-run", "--disable-gpu", "--hide-scrollbars", "--window-size=1240,900", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        async with websockets.connect(target(), max_size=200_000_000) as ws:
            c = Cdp(ws)
            reader = asyncio.create_task(c.reader())
            await c.send("Page.enable")
            await c.send("Runtime.enable")
            await c.send("Fetch.enable", patterns=[{"urlPattern": "*"}])
            await c.send("Emulation.setDeviceMetricsOverride", width=1180, height=860,
                         deviceScaleFactor=2, mobile=False)

            # 1. The form on the website, filled in. Never sent.
            await c.send("Page.navigate", url=BASE + "/get")
            await asyncio.sleep(5)
            await c.ev(
                "(() => {const set = (id, v) => {const e = document.getElementById(id);"
                "e.value = v; e.dispatchEvent(new Event('input', {bubbles: true}))};"
                "set('rn', 'Priya Sharma'); set('re', 'priya@example.com');"
                "set('rm', 'Our family photos and papers.');"
                "document.querySelector('#licence').scrollIntoView({block: 'center'}); return 1})()")
            await asyncio.sleep(2.5)
            await c.shot("1-form", "#licence .panel", pad=14)
            await c.shot("1-form-wide", "#licence .lic-layout", pad=10)

            # 2. The Welcome screen, as a new owner sees it.
            await c.send("Page.navigate", url=BASE + "/")
            await asyncio.sleep(3)
            await c.ev(f"localStorage.setItem('finmate.token', {json.dumps(token)});"
                       "localStorage.setItem('finmate.theme', 'light'); 1")
            await c.send("Page.navigate", url=BASE + "/?open=welcome")
            await asyncio.sleep(7)
            print("  welcome:", await c.ev(
                "(() => [...document.querySelectorAll('.wl-card h2')].map(h => h.textContent).join(' | ')"
                " || document.body.innerText.slice(0, 200))()"))
            await c.shot("3-welcome-window")
            await c.shot("3-welcome-all", ".wl-in", pad=8)
            await c.shot("3-address", ".wl-card:nth-of-type(1)", pad=10)
            await c.shot("4-phone", ".wl-card:nth-of-type(2)", pad=10)
            await c.shot("5-spare-before", ".wl-card:nth-of-type(3)", pad=10)

            # 3. The same screen once the phone is connected: the spare copy is next.
            STATE["phone_done"] = True
            await c.send("Page.navigate", url=BASE + "/?open=welcome")
            await asyncio.sleep(7)
            await c.shot("5-welcome-all", ".wl-in", pad=8)
            await c.shot("5-spare", ".wl-card:nth-of-type(3)", pad=10)
            reader.cancel()
    finally:
        chrome.terminate()


asyncio.run(main())
