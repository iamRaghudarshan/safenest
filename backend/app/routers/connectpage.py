"""/connect: the page a phone's own camera opens from the QR code (idea E8).

The QR code on the computer is to become a link:

    https://<address>/connect#sn=1&c=<one-time code>&l=<home address>&p=<web address>

A phone that has never seen the app can open that with its camera. This page
then does two things and no more: says how to install the app, and offers ONE
button that hands the same four fields to the app:

    safenest://connect?sn=1&c=...&l=...&p=...

Rules this page keeps, each of them a promise made in docs/TASKS.md (E8):

  * The fields sit after the `#`. A browser never sends that part to a server,
    so the code does not pass through here, through Cloudflare, or into a log.
    The script (connect.js) makes NO request of any kind; it only reads the
    address it was opened with.
  * The page cannot open the app by itself (a browser needs a tap for that) and
    cannot know whether the phone connected. So it never says "connected".
  * The app does the deciding: it shows where it is about to connect and waits
    for a press (safenest-mobile, lib/pair_link.dart). This page is only a
    doorway, and a copy of it on somebody else's server gains nothing.

Both files are Python strings, not files beside the module: backend/app is
compiled into the customer's program, where a loose .html would not exist.
The script is a separate address because the app's Content-Security-Policy is
script-src 'self': an inline <script> would be blocked.
"""
from __future__ import annotations

from html import escape

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, Response

from .. import bundler
from ..config import settings
from .branding import app_name

pages = APIRouter()

# The path the publisher serves the Android app at (routers/storefront.py).
_APK_PATH = "/api/public/download?platform=android"


def android_url() -> str:
    """Where this copy's owner gets the Android app, or '' when it cannot say.

    The publisher's own installation serves the file. A customer's copy does
    not hold it; it names the site its licence came from, which is where the
    owner downloaded the program in the first place.
    """
    try:
        if settings.is_publisher:
            apk = bundler.PROJECT_ROOT / "releases" / "SafeNest-android.apk"
            return _APK_PATH if apk.is_file() else ""
        if not settings.licensed_mode:
            return ""
        from .. import licensing
        seen = licensing.parse(licensing.read_token(settings.license_path),
                               settings.license_public_key_hex)
        issuer = str(seen.get("issuer") or "").strip().rstrip("/")
        if seen.get("state") != licensing.OK or not issuer.startswith("https://"):
            return ""
        return issuer + _APK_PATH
    except Exception as e:     # the page must still open; it then points at the email
        print(f"[connect] could not work out the Android download: {e}", flush=True)
        return ""


def ios_url() -> str:
    """The TestFlight invitation, or '' until there is a public one."""
    url = (settings.ios_testflight_url or "").strip()
    return url if url.startswith("https://testflight.apple.com/") else ""


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<meta name="referrer" content="no-referrer">
<meta name="color-scheme" content="light dark">
<title>Connect this phone</title>
<link rel="icon" href="/favicon.svg">
<style>
:root{--page:#F4F7FD;--card:#FFFFFF;--ink:#0F172A;--soft:#475569;--blue:#2549E0;--blue-line:#C7D4FB;--blue-ink:#1E40AF;
--violet:#7C3AED;--violet-line:#DDD0FB;--violet-ink:#6D28D9;--ok-bg:#F0FDF4;--ok-line:#BBF7D0;--ok-ink:#166534;--ok:#15803D;
--warn-bg:#FFFBEB;--warn-line:#FDE68A;--warn-ink:#92400E;--bad-bg:#FEF2F2;--bad-line:#FECACA;--bad-ink:#991B1B}
@media (prefers-color-scheme:dark){:root{--page:#0D0E16;--card:#171826;--ink:#F2F3FB;--soft:#A9B0C7;--blue-line:#2B3A7A;--blue-ink:#A5B8FF;
--violet-line:#43327A;--violet-ink:#C4B5FD;--ok-bg:#10251A;--ok-line:#1F5132;--ok-ink:#86EFAC;--ok:#4ADE80;
--warn-bg:#2A2110;--warn-line:#5C4712;--warn-ink:#FCD34D;--bad-bg:#2A1416;--bad-line:#5F2327;--bad-ink:#FCA5A5}}
*{box-sizing:border-box}
html,body{margin:0}
body{font-family:"Segoe UI",Roboto,system-ui,-apple-system,sans-serif;background:var(--page);color:var(--ink);
min-height:100vh;min-height:100dvh;display:flex;flex-direction:column;-webkit-text-size-adjust:100%}
.wrap{width:100%;max-width:460px;margin:0 auto;flex:1;display:flex;flex-direction:column}
header{background:linear-gradient(135deg,#2549E0,#4F46E5);color:#fff;display:flex;align-items:center;gap:14px;
padding:calc(22px + env(safe-area-inset-top,0px)) max(18px,env(safe-area-inset-right,0px)) 20px max(18px,env(safe-area-inset-left,0px))}
.mark{width:46px;height:46px;border-radius:13px;background:rgba(255,255,255,.18);display:flex;align-items:center;justify-content:center;flex-shrink:0}
h1{margin:0;font-size:21px;line-height:26px;text-wrap:balance}
header p{margin:2px 0 0;font-size:13.5px;line-height:19px;color:#E0E7FF}
main{flex:1;display:flex;flex-direction:column;gap:14px;
padding:18px max(16px,env(safe-area-inset-right,0px)) calc(20px + env(safe-area-inset-bottom,0px)) max(16px,env(safe-area-inset-left,0px))}
.card{background:var(--card);border:1.5px solid var(--blue-line);border-radius:16px;padding:16px;display:flex;flex-direction:column;gap:12px}
.card.two{border-color:var(--violet-line)}
.top{display:flex;align-items:center;gap:12px}
.ic{width:40px;height:40px;border-radius:12px;background:var(--blue);display:flex;align-items:center;justify-content:center;flex-shrink:0}
.two .ic{background:var(--violet)}
.step{display:block;font-size:11px;line-height:14px;font-weight:700;letter-spacing:.08em;color:var(--blue-ink)}
.two .step{color:var(--violet-ink)}
h2{margin:2px 0 0;font-size:17px;line-height:22px}
.card p{margin:0;font-size:14px;line-height:1.45;color:var(--soft)}
.card p.small{font-size:13px;line-height:1.4}
.btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:48px;padding:8px 14px;border:0;border-radius:12px;
background:var(--blue);color:#fff;font:inherit;font-weight:700;font-size:15px;text-align:center;text-decoration:none;cursor:pointer}
.two .btn{background:var(--violet)}
.two .btn.again{background:var(--card);color:var(--violet-ink);border:1.5px solid var(--violet-line)}
.btn:focus-visible{outline:3px solid #93C5FD;outline-offset:2px}
.note{border-radius:12px;padding:10px 12px;font-size:13px;line-height:1.4;background:var(--warn-bg);border:1px solid var(--warn-line);color:var(--warn-ink)}
.note.bad{background:var(--bad-bg);border-color:var(--bad-line);color:var(--bad-ink);font-size:14px;padding:14px}
.note.bad b{display:block;margin-bottom:4px;font-size:15px}
.have{display:flex;align-items:flex-start;gap:10px;border-radius:14px;padding:12px 14px;font-size:13px;line-height:1.4;
background:var(--ok-bg);border:1px solid var(--ok-line);color:var(--ok-ink)}
.have svg{flex-shrink:0;stroke:var(--ok)}
.grow{flex:1}
.foot{display:flex;align-items:flex-start;gap:8px;font-size:12.5px;line-height:18px;color:var(--soft)}
.foot svg{flex-shrink:0;margin-top:1px;stroke:var(--soft)}
[hidden]{display:none!important}
</style>
</head>
<body data-app="__APP__" data-android="__ANDROID__" data-ios="__IOS__">
<div class="wrap">
<header>
<div class="mark" aria-hidden="true"><svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg></div>
<div><h1>Connect this phone</h1><p>to the __APP__ on your computer</p></div>
</header>
<main>
<noscript><div class="note bad"><b>This page needs JavaScript</b>Turn it on in your browser, or install the __APP__ app and tap Scan QR code in it.</div></noscript>

<div id="bad" class="note bad" role="alert" hidden><b>This link is not complete</b>On your computer, click Connect my phone, then point this phone's camera at the code again.</div>

<div id="computer" class="note bad" hidden><b>This page is for your phone</b>Point your phone's camera at the code on your computer. It opens this page on the phone.</div>

<section id="one" class="card" hidden>
<div class="top">
<div class="ic" aria-hidden="true"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11"/><path d="M7.5 11l4.5 4.5 4.5-4.5"/><path d="M5 20h14"/></svg></div>
<div><span class="step">STEP 1</span><h2>Install the app</h2></div>
</div>
<div id="android" hidden>
<p id="android-say" style="margin-bottom:12px">Free. Your phone asks if it may install it: say yes.</p>
<a id="android-get" class="btn" rel="noreferrer" hidden>Download the app</a>
</div>
<div id="ios" hidden>
<p id="ios-say" style="margin-bottom:12px">Free. It installs through TestFlight, Apple's own app for this.</p>
<a id="ios-get" class="btn" rel="noreferrer" hidden>Open TestFlight</a>
</div>
</section>

<section id="two" class="card two" hidden>
<div class="top">
<div class="ic" aria-hidden="true"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M10 12.2l1.6 1.6 2.6-3"/></svg></div>
<div><span class="step">STEP 2</span><h2 id="two-title">Open the app and connect</h2></div>
</div>
<p id="two-say">Come back to this page and press the button. The app asks once, then connects. No password to type.</p>
<div id="nothing" class="note" hidden>Nothing opened? The app is not on this phone yet. Do step 1, then press the button again.</div>
<a id="go" class="btn" href="#">Open __APP__ and connect</a>
<p id="late" class="small">Took too long? Open the app, tap Scan QR code, and point it at the code on your computer again.</p>
</section>

<div id="have" class="have" hidden>
<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>
<span>Already have the app? Skip step 1 and press the button in step 2.</span>
</div>

<span class="grow"></span>
<div class="foot">
<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4.5" y="10.5" width="15" height="10" rx="2.2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/></svg>
<span>The code works once, for two minutes. Scan only the code on your own computer.</span>
</div>
</main>
</div>
<script src="/connect.js"></script>
</body>
</html>
"""

# No request is made from here, of any kind: see the module's note.
_SCRIPT = r"""(function () {
  'use strict'
  var $ = function (id) { return document.getElementById(id) }
  var show = function (id) { $(id).hidden = false }
  var app = document.body.dataset.app || 'the app'

  // The four fields, from after the #. They are read here and nowhere else.
  function fields() {
    var out = {}
    var raw = (location.hash || '').replace(/^#/, '')
    if (!raw || raw.length > 2048) return null
    try {
      raw.split('&').forEach(function (part) {
        var i = part.indexOf('=')
        if (i < 1) return
        out[decodeURIComponent(part.slice(0, i))] = decodeURIComponent(part.slice(i + 1).replace(/\+/g, ' '))
      })
    } catch (e) { return null }            // a broken %-escape
    return out
  }
  function address(v, schemes) {
    if (typeof v !== 'string' || !v || v.length > 300) return ''
    var m = /^(https?):\/\/[^\s\/?#@]+$/i.exec(v.trim())
    return m && schemes.indexOf(m[1].toLowerCase()) >= 0 ? v.trim() : ''
  }

  var f = fields()
  var code = f && f.sn === '1' && /^[A-Za-z0-9_-]{20,128}$/.test(f.c || '') ? f.c : ''
  var home = f ? address(f.l, ['http', 'https']) : ''
  var web = f ? address(f.p, ['https']) : ''
  if (!code || (!home && !web)) { show('bad'); return }

  var ua = navigator.userAgent || ''
  var iphone = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)
  var android = /Android/.test(ua)
  if (!iphone && !android) { show('computer'); return }

  // Step 1: where the app comes from. The addresses are this computer's own
  // answer (data- attributes), never something the link said.
  var get = iphone ? document.body.dataset.ios : document.body.dataset.android
  if (iphone) {
    show('ios')
    if (get) { $('ios-get').href = get; show('ios-get') }
    else $('ios-say').textContent = 'Free. It installs through TestFlight, Apple’s own app for this. Reply to your ' + app + ' email to get the invitation.'
  } else {
    show('android')
    if (get) { $('android-get').href = get; show('android-get') }
    else $('android-say').textContent = 'Free. The download link is in your ' + app + ' email. Your phone asks if it may install it: say yes.'
  }
  show('one'); show('two'); show('have')

  // Step 2: hand the same four fields to the app. The app asks before it
  // connects; this page cannot know what happened next, and does not say.
  var q = ['sn=1', 'c=' + encodeURIComponent(code)]
  if (home) q.push('l=' + encodeURIComponent(home))
  if (web) q.push('p=' + encodeURIComponent(web))
  var go = $('go')
  go.href = 'safenest://connect?' + q.join('&')
  go.addEventListener('click', function () {
    // Leave the link to do the opening; only change the words, a moment later,
    // so they are what the person sees when they come back.
    setTimeout(function () {
      $('two-title').textContent = 'Now look at the app'
      $('two-say').textContent = app + ' asks you once, then connects. No password to type.'
      show('nothing')
      go.textContent = 'Open ' + app + ' again'
      go.className = 'btn again'
    }, 600)
  })
})()
"""

_NO_STORE = {"Cache-Control": "no-store"}


@pages.get("/connect", include_in_schema=False)
@pages.get("/connect/", include_in_schema=False)
def connect_page():
    name = escape(app_name(), quote=True)
    html = (_PAGE.replace("__APP__", name)
            .replace("__ANDROID__", escape(android_url(), quote=True))
            .replace("__IOS__", escape(ios_url(), quote=True)))
    return HTMLResponse(html, headers=_NO_STORE)


@pages.get("/connect.js", include_in_schema=False)
def connect_script():
    return Response(_SCRIPT, media_type="application/javascript", headers=_NO_STORE)
