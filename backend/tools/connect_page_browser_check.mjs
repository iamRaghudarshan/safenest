// Opens /connect in a real headless Chrome as an Android phone, an iPhone and
// a computer, and says what each one saw (idea E8).
//
//     node tools/connect_page_browser_check.mjs <work dir> [path to chrome.exe]
//
// Needs tools/welcome_test_server.py running with the same <work dir> (it is
// the real app, so the page is served under the real Content-Security-Policy).
// Pictures are saved into <work dir> as connect-*.png: look at them.
//
// The promise it checks hardest: the one-time code is after the #, and the
// browser sends it NOWHERE. Every request the page makes is listed and none
// may carry it.
import { spawn } from 'node:child_process'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

const WORK = resolve(process.argv[2] || '')
const CHROME = process.argv[3] || process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
if (!process.argv[2]) { console.error('usage: node tools/connect_page_browser_check.mjs <work dir> [chrome]'); process.exit(2) }
const DEBUG_PORT = 9335
const BASE = JSON.parse(readFileSync(join(WORK, 'seed.json'), 'utf8')).base
const PROFILE = join(WORK, 'chrome-profile-connect')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
rmSync(PROFILE, { recursive: true, force: true })

const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36'
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1'
const WINDOWS = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
const CODE = 'Zk3vN8pQ1xT5bW7yR2dF6hJ9mL4sC0aE'          // the shape of secrets.token_urlsafe(24)
const HOME = 'http://192.168.1.20:8080'
const WEB = 'https://priya.safenesthub.in'
const hash = (o) => '#' + Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&')
const GOOD = hash({ sn: 1, c: CODE, l: HOME, p: WEB })
const APK = 'https://supplier.example.in/api/public/download?platform=android'
const TESTFLIGHT = 'https://testflight.apple.com/join/AbC123xy'

const proc = spawn(CHROME, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${DEBUG_PORT}`,
  `--user-data-dir=${PROFILE}`, '--window-size=390,760', 'about:blank'], { stdio: 'ignore' })
const problems = []
let requests = []
let failed = 0
let passed = 0
const check = (ok, what, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${detail ? `  [${detail}]` : ''}`)
  if (ok) passed++; else failed++
}
const links = (android, ios) => fetch(`${BASE}/__test/app-links`, { method: 'POST',
  headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ android, ios }) })

try {
  let target
  for (let i = 0; i < 80 && !target; i++) {
    await sleep(250)
    try { target = (await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json`)).json()).find((t) => t.type === 'page') } catch {}
  }
  if (!target) throw new Error(`Chrome did not start: ${CHROME}`)
  const ws = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((r) => ws.addEventListener('open', r))
  let id = 0
  const pending = new Map()
  const send = (method, params = {}) => new Promise((r) => {
    const n = ++id
    pending.set(n, r)
    ws.send(JSON.stringify({ id: n, method, params }))
  })
  ws.addEventListener('message', (e) => {
    const m = JSON.parse(e.data)
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return }
    if (m.method === 'Runtime.exceptionThrown') {
      const d = m.params.exceptionDetails
      problems.push(`exception: ${(d.exception?.description || d.text || '').slice(0, 300)}`)
    }
    if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      problems.push(`console.error: ${m.params.args.map((a) => a.value ?? a.description ?? '').join(' ').slice(0, 300)}`)
    }
    // A blocked inline script or style would be reported here.
    if (m.method === 'Log.entryAdded' && m.params.entry.level === 'error') {
      problems.push(`browser: ${m.params.entry.text.slice(0, 300)}`)
    }
    if (m.method === 'Network.requestWillBeSent') {
      requests.push({ url: m.params.request.url, body: m.params.request.postData || '',
        referer: m.params.request.headers.Referer || m.params.request.headers.referer || '' })
    }
    if (m.method === 'Network.responseReceived' && m.params.response.status >= 400) {
      problems.push(`HTTP ${m.params.response.status} ${m.params.response.url.replace(BASE, '')}`)
    }
  })
  const ev = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (r.result?.exceptionDetails) return `EVAL ERROR ${r.result.exceptionDetails.text}`
    return r.result?.result?.value
  }
  const shot = async (name) => {
    const h = await ev('Math.max(document.documentElement.scrollHeight, window.innerHeight)')
    const w = await ev('window.innerWidth')
    const s = await send('Page.captureScreenshot',
      { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width: w, height: h, scale: 1 } })
    writeFileSync(join(WORK, `${name}.png`), Buffer.from(s.result.data, 'base64'))
  }
  /** Open the page as this kind of device. */
  const open = async (ua, fragment, { width = 390, height = 760, dark = false } = {}) => {
    await send('Emulation.setUserAgentOverride', { userAgent: ua, platform: /iPhone/.test(ua) ? 'iPhone' : /Android/.test(ua) ? 'Linux armv81' : 'Win32' })
    await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 600 })
    await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: dark ? 'dark' : 'light' }] })
    await send('Page.navigate', { url: 'about:blank' }); await sleep(200)
    requests = []
    await send('Page.navigate', { url: `${BASE}/connect${fragment}` })
    for (let i = 0; i < 60; i++) {
      if (await ev(`document.readyState === 'complete' && !!document.getElementById('go')`) === true) break
      await sleep(100)
    }
    await sleep(250)
  }
  const seen = () => ev(`['bad','computer','one','android','android-get','ios','ios-get','two','nothing','have'].filter((i) => { const e = document.getElementById(i); return e && e.offsetParent !== null }).join(' ')`)
  const txt = (i) => ev(`(document.getElementById(${JSON.stringify(i)})?.innerText || '').replace(/\\s+/g, ' ').trim()`)
  const attr = (i, a) => ev(`document.getElementById(${JSON.stringify(i)})?.getAttribute(${JSON.stringify(a)})`)
  const fits = () => ev('document.documentElement.scrollWidth <= window.innerWidth')

  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable'); await send('Log.enable')

  // ------------------------------------------------------------- Android
  console.log('\n-- an Android phone, the app download known')
  await links(APK, TESTFLIGHT)
  await open(ANDROID, GOOD)
  check(await ev('document.title') === 'Connect this phone', 'the page opens', await ev('document.title'))
  check(/^Connect this phone to the .+ on your computer$/.test(await ev(`document.querySelector('header').innerText.replace(/\\s+/g, ' ').trim()`)),
    'and says what it is for', await ev(`document.querySelector('header').innerText.replace(/\\s+/g, ' ').trim()`))
  check(await seen() === 'one android android-get two have', 'two steps, for Android', await seen())
  check(await txt('android') === 'Free. Your phone asks if it may install it: say yes. Download the app', 'step 1 says how to install', await txt('android'))
  check(await attr('android-get', 'href') === APK, 'and the button is the address this computer gave', await attr('android-get', 'href'))
  const want = `safenest://connect?sn=1&c=${CODE}&l=${encodeURIComponent(HOME)}&p=${encodeURIComponent(WEB)}`
  check(await attr('go', 'href') === want, 'step 2 hands the app the same four fields', await attr('go', 'href'))
  check(/^Open .+ and connect$/.test(await txt('go')), 'on one button', await txt('go'))
  check(await txt('two-title') === 'Open the app and connect', 'under "Open the app and connect"')
  check(/Already have the app\? Skip step 1/.test(await txt('have')), 'and says a phone with the app skips step 1')
  check(await fits() === true, 'nothing runs off the side')
  const boxes = JSON.parse(await ev(`JSON.stringify(['android-get','go'].map((i) => Math.round(document.getElementById(i).getBoundingClientRect().height)))`))
  check(boxes.every((h) => h >= 48), 'both buttons are big enough for a thumb', boxes.join(' and ') + ' px')
  await shot('connect-01-android')

  console.log('\n-- what left the phone')
  const mine = requests.map((r) => r.url.replace(BASE, ''))
  check(mine.every((u) => ['/connect', '/connect.js', '/favicon.svg'].includes(u)), 'only the page, its script and its icon were asked for', mine.join(' '))
  check(requests.every((r) => !r.url.includes(CODE) && !r.body.includes(CODE) && !r.referer.includes(CODE)),
    'and the code went with none of them')
  check(await ev('location.hash.length > 20') === true, 'the code is still in the address, for when they come back from installing')

  console.log('\n-- pressing the button')
  await ev(`document.getElementById('go').click(); 'ok'`)
  await sleep(1100)
  check(await txt('two-title') === 'Now look at the app', 'the step now says to look at the app', await txt('two-title'))
  check(/asks you once, then connects\. No password to type\./.test(await txt('two-say')), 'and that the app asks once')
  check(/Nothing opened\? The app is not on this phone yet\. Do step 1, then press the button again\./.test(await txt('nothing')), 'and what to do if nothing opened')
  check(/^Open .+ again$/.test(await txt('go')) && await attr('go', 'href') === want, 'the button can be pressed again, with the same fields', await txt('go'))
  check(!/connected|success/i.test(await ev('document.body.innerText')), 'it never says the phone connected: it cannot know')
  await shot('connect-02-pressed')

  console.log('\n-- an Android phone, the download not known')
  await links('', '')
  await open(ANDROID, GOOD)
  check(await seen() === 'one android two have', 'no button to nowhere', await seen())
  check(/^Free\. The download link is in your .+ email\. Your phone asks if it may install it: say yes\.$/.test(await txt('android')), 'it says where the link is', await txt('android'))
  await shot('connect-03-android-no-link')

  // -------------------------------------------------------------- iPhone
  console.log('\n-- an iPhone')
  await links(APK, TESTFLIGHT)
  await open(IPHONE, GOOD)
  check(await seen() === 'one ios ios-get two have', 'two steps, for iPhone', await seen())
  check(await txt('ios') === "Free. It installs through TestFlight, Apple's own app for this. Open TestFlight", 'step 1 is TestFlight', await txt('ios'))
  check(await attr('ios-get', 'href') === TESTFLIGHT, 'with the invitation this computer gave', await attr('ios-get', 'href'))
  check(await attr('go', 'href') === want, 'step 2 is the same button')
  await shot('connect-04-iphone')
  await links(APK, '')
  await open(IPHONE, GOOD)
  check(await seen() === 'one ios two have', 'with no public invitation there is no button', await seen())
  check(/Reply to your .+ email to get the invitation\.$/.test(await txt('ios')), 'and it says how to get one', await txt('ios'))
  await shot('connect-05-iphone-no-link')

  // ------------------------------------------------------------ a computer
  console.log('\n-- opened on a computer')
  await open(WINDOWS, GOOD, { width: 1100, height: 760 })
  check(await seen() === 'computer', 'it says the page is for a phone, and offers nothing to press', await seen())
  check(/This page is for your phone/.test(await txt('computer')), 'in plain words', await txt('computer'))
  await shot('connect-06-computer')

  // ------------------------------------------------------------- bad links
  console.log('\n-- links that are not ours')
  const bad = {
    'no fields at all': '',
    'an empty #': '#',
    'the wrong kind': hash({ sn: 2, c: CODE, l: HOME, p: WEB }),
    'no kind': hash({ c: CODE, l: HOME, p: WEB }),
    'a code that is too short': hash({ sn: 1, c: 'abc123', l: HOME, p: WEB }),
    'a code with markup in it': hash({ sn: 1, c: '<img src=x onerror=alert(1)>aaaaaaaaaaaa', l: HOME, p: WEB }),
    'no address': hash({ sn: 1, c: CODE }),
    'a web address that is not https, and no home one': hash({ sn: 1, c: CODE, p: 'http://priya.safenesthub.in' }),
    'an address that is a script': hash({ sn: 1, c: CODE, l: 'javascript:alert(1)' }),
    'an address with a path': hash({ sn: 1, c: CODE, p: 'https://evil.example/steal?x=' }),
    'an address hiding where it goes': hash({ sn: 1, c: CODE, p: 'https://priya.safenesthub.in@evil.example' }),
    'a broken escape': `#sn=1&c=${CODE}&l=%E0%A4%A`,
  }
  for (const [what, fragment] of Object.entries(bad)) {
    await open(ANDROID, fragment)
    const s = await seen()
    const href = await attr('go', 'href')
    check(s === 'bad' && href === '#', `refused: ${what}`, `${s}; button goes to ${href}`)
  }
  check(/This link is not complete/.test(await txt('bad')) && /Connect my phone/.test(await txt('bad')), 'and it says what to do instead', await txt('bad'))
  await shot('connect-07-bad-link')

  console.log('\n-- one address is enough')
  await open(ANDROID, hash({ sn: 1, c: CODE, l: HOME }))
  check(await attr('go', 'href') === `safenest://connect?sn=1&c=${CODE}&l=${encodeURIComponent(HOME)}`, 'home Wi-Fi only', await attr('go', 'href'))
  await open(ANDROID, hash({ sn: 1, c: CODE, p: WEB }))
  check(await attr('go', 'href') === `safenest://connect?sn=1&c=${CODE}&p=${encodeURIComponent(WEB)}`, 'web address only', await attr('go', 'href'))
  await open(ANDROID, hash({ sn: 1, c: CODE, l: HOME, p: WEB, x: 'https://evil.example', a: 'https://evil.example/app.apk' }))
  await links(APK, TESTFLIGHT)
  await open(ANDROID, hash({ sn: 1, c: CODE, l: HOME, p: WEB, x: 'https://evil.example', a: 'https://evil.example/app.apk' }))
  check(await attr('go', 'href') === want && await attr('android-get', 'href') === APK,
    'anything else in the link is dropped', await attr('go', 'href'))

  console.log('\n-- other windows')
  await links(APK, TESTFLIGHT)
  await open(ANDROID, GOOD, { width: 320, height: 640 })
  check(await fits() === true, 'a small phone fits')
  await shot('connect-08-small')
  await open(ANDROID, GOOD, { dark: true })
  const dark = await ev(`JSON.stringify([getComputedStyle(document.body).backgroundColor, getComputedStyle(document.getElementById('one')).backgroundColor, getComputedStyle(document.querySelector('h2')).color])`)
  check(dark === '["rgb(13, 14, 22)","rgb(23, 24, 38)","rgb(242, 243, 251)"]', 'a phone in dark mode gets a dark page', dark)
  await shot('connect-09-dark')
  await links('', '')

  console.log('\n-- what the browser complained about')
  // Chrome on a computer has no app for safenest://, and says so. A phone asks the app.
  const real = [...new Set(problems)].filter((p) => !/safenest:\/\/connect.*(scheme does not have a registered handler|because the scheme)/i.test(p))
  if (real.length) for (const p of real) console.log('   ', p)
  else console.log('    nothing')
  check(real.length === 0, 'no errors, nothing blocked, no failed requests')
  ws.close()
} catch (e) {
  console.error('the check itself failed:', e)
  failed++
} finally {
  proc.kill()
}
console.log(`\n${passed} passed, ${failed} failed`)
process.exit(failed ? 1 : 0)
