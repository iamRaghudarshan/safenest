// Drives a real headless Chrome through the welcome screen of the throwaway
// new copy (tools/welcome_test_server.py) and says what it saw.
//
//     node tools/welcome_browser_check.mjs <work dir> [path to chrome.exe]
//
// <work dir> is the one given to the server: seed.json is read from it, and
// the pictures are saved into it (01-new.png ... 14-profile-done.png).
// Look at the pictures afterwards: the checks prove the flow, not the looks.
//
// It walks the screen the way a new owner would: lands on it from the
// launcher's address, sees three cards, tries a taken name, looks at "my own
// domain", skips the address, then takes a free one, connects a phone (the
// screen's own QR code, redeemed at the real route as the phone app would),
// makes a spare copy, and ends on "You are all set". Then the reminder in
// Profile, a member who is not the owner, a phone-sized window and dark mode.
// Needs Node 22+ (WebSocket, fetch). Start the server fresh for each run: the
// walk goes one way, from a new copy to a finished one.
import { spawn } from 'node:child_process'
import { readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

// With --kept it checks only the first start of a copy whose supplier kept an
// address for it ("getting it ready", then done). Use a fresh server for it too.
const KEPT = process.argv.includes('--kept')
process.argv = process.argv.filter((a) => a !== '--kept')
const WORK = resolve(process.argv[2] || '')
const CHROME = process.argv[3] || process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
if (!process.argv[2]) { console.error('usage: node tools/welcome_browser_check.mjs <work dir> [chrome]'); process.exit(2) }
const DEBUG_PORT = 9334
const seed = JSON.parse(readFileSync(join(WORK, 'seed.json'), 'utf8'))
const BASE = seed.base
const PROFILE = join(WORK, 'chrome-profile')
const PHONE_APP = 'SafeNest/2.0.15 (Android 14; Pixel 8)'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
rmSync(PROFILE, { recursive: true, force: true })

const proc = spawn(CHROME, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${DEBUG_PORT}`,
  `--user-data-dir=${PROFILE}`, '--window-size=1366,900', 'about:blank'], { stdio: 'ignore' })
const problems = []
const pairs = []          // every one-time code the page asked the server for
let asMember = false
let failed = 0
let passed = 0
const check = (ok, what, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${detail ? `  [${detail}]` : ''}`)
  if (ok) passed++; else failed++
}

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
  const urls = new Map()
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
    if (m.method === 'Network.responseReceived') {
      urls.set(m.params.requestId, m.params.response.url)
      // A member is refused two owner-only reads on Profile: the app's, not this screen's.
      const memberOnly = asMember && m.params.response.status === 403 && /\/api\/(update|household)$/.test(m.params.response.url)
      if (m.params.response.status >= 400 && !memberOnly) problems.push(`HTTP ${m.params.response.status} ${m.params.response.url.replace(BASE, '')}`)
    }
    // The page's own sign-in codes, read off the wire: what a phone would
    // read out of the QR code.
    if (m.method === 'Network.loadingFinished' && /\/api\/auth\/pair$/.test(urls.get(m.params.requestId) || '')) {
      send('Network.getResponseBody', { requestId: m.params.requestId })
        .then((r) => { try { pairs.push(JSON.parse(r.result.body)) } catch {} })
    }
  })
  const ev = async (expression) => {
    const r = await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (r.result?.exceptionDetails) return `EVAL ERROR ${r.result.exceptionDetails.text}`
    return r.result?.result?.value
  }
  const waitFor = async (expression, ms = 15000) => {
    const end = Date.now() + ms
    while (Date.now() < end) {
      const v = await ev(expression)
      if (v && !(typeof v === 'string' && v.startsWith('EVAL ERROR'))) return v
      await sleep(150)
    }
    return null
  }
  const size = (width, height) => send('Emulation.setDeviceMetricsOverride',
    { width, height, deviceScaleFactor: 1, mobile: width < 600 })
  /** The whole page, however tall. */
  const shot = async (name) => {
    const h = await ev('Math.max(document.documentElement.scrollHeight, window.innerHeight)')
    const w = await ev('window.innerWidth')
    const s = await send('Page.captureScreenshot',
      { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width: w, height: h, scale: 1 } })
    writeFileSync(join(WORK, `${name}.png`), Buffer.from(s.result.data, 'base64'))
  }
  /** Only what is in the window: a sheet is fixed over the page. */
  const shotView = async (name) => {
    const s = await send('Page.captureScreenshot', { format: 'png' })
    writeFileSync(join(WORK, `${name}.png`), Buffer.from(s.result.data, 'base64'))
  }
  const fresh = async (url) => {              // a new page load, as a new tab would be
    await send('Page.navigate', { url: 'about:blank' }); await sleep(300)
    await send('Page.navigate', { url })
  }
  const text = (sel) => ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : '' })()`)
  const card = (n) => `.wl-cards > .wl-card:nth-child(${n})`
  const cardText = (n) => text(card(n))
  /** Press the button with exactly this label, inside `scope`. */
  const press = (scope, label) => ev(`(() => {
    const root = document.querySelector(${JSON.stringify(scope)})
    if (!root) return 'no ' + ${JSON.stringify(scope)}
    const all = [...root.querySelectorAll('button')]
    const b = all.find((x) => x.innerText.replace(/\\s+/g, ' ').trim() === ${JSON.stringify(label)})
    if (!b) return 'no button, only: ' + all.map((x) => x.innerText.trim()).join(' / ')
    if (b.disabled) return 'disabled'
    b.click(); return 'pressed'
  })()`)
  const type = (sel, value) => ev(`(() => {
    const el = document.querySelector(${JSON.stringify(sel)})
    if (!el) return 'no input'
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, ${JSON.stringify(value)})
    el.dispatchEvent(new Event('input', { bubbles: true }))
    return 'typed'
  })()`)
  const pillsJs = `[...document.querySelectorAll('.wl-pills li')].map((l) => (l.classList.contains('done') ? 'done' : l.classList.contains('on') ? 'on' : 'todo') + ':' + l.querySelector('span').firstChild.textContent).join(' ')`
  const dialogJs = `(() => { const d = document.querySelector('[role="dialog"][aria-modal="true"]'); return d ? (d.getAttribute('aria-label') || '?') + ' :: ' + d.innerText.replace(/\\s+/g, ' ').trim() : '' })()`
  const noOverflow = `document.documentElement.scrollWidth <= window.innerWidth`
  const welcome = `${BASE}/#/welcome`

  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable')
  await send('Emulation.setFocusEmulationEnabled', { enabled: true })
  await send('Browser.grantPermissions', { origin: BASE, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] })
  await size(1366, 900)

  if (KEPT) {
    console.log('\n-- first start, with an address kept for this copy')
    await send('Page.navigate', { url: BASE }); await sleep(1500)
    await ev(`localStorage.setItem('finmate.token', ${JSON.stringify(seed.token)}); 'ok'`)
    const started = await (await fetch(`${BASE}/__test/kept-address`, { method: 'POST',
      headers: { 'content-type': 'application/json' }, body: JSON.stringify({ name: 'priya', ask: 25, fetch: 9 }) })).json()
    check(started.asking === true, 'the copy starts asking its supplier')
    const t0 = Date.now()
    await fresh(welcome)
    await waitFor(`document.querySelector('${card(1)}')`)
    const asking = await cardText(1)
    check(/Checking whether a web address was kept for you/.test(asking) && !(await ev(`!!document.querySelector('#wl-name')`)),
      'while the supplier is asked: a waiting line, no name box', asking.slice(0, 100))
    check(Date.now() - t0 >= 3000, 'the page held its first answer a moment for the supplier', `${Date.now() - t0} ms`)
    await shot('k1-checking')
    const got = await waitFor(`/Getting priya\.safenesthub\.in ready/.test(document.querySelector('${card(1)}').innerText) && 'yes'`, 40000)
    check(got === 'yes', 'then names the kept address while the connector is fetched', (await cardText(1)).slice(0, 120))
    check(await ev(`!!document.querySelector('${card(1)} [role="status"]')`) === true, 'and says so to a screen reader')
    check(await ev(pillsJs) === 'on:Address todo:Phone todo:Spare copy', 'the address is still the step in hand', await ev(pillsJs))
    await shot('k2-getting-ready')
    const done = await waitFor(`document.querySelector('${card(1)} .wl-ok')?.innerText`, 20000)
    check(/Your address is ready/.test(done || '') && /priya\.safenesthub\.in/.test(done || ''),
      'then shows it ready, by itself', (done || 'never').replace(/\s+/g, ' '))
    check(/done:Address/.test(await ev(pillsJs)), 'and step 1 is ticked', await ev(pillsJs))
    await shot('k3-ready')
    const again = await (await fetch(`${BASE}/api/welcome`, { headers: { authorization: `Bearer ${seed.token}` } })).json()
    check(again.address.done && !again.address.pending && again.address.url === 'https://priya.safenesthub.in',
      'the copy now answers on it', JSON.stringify(again.address))
    await size(390, 844)
    await fresh(welcome)
    await waitFor(`document.querySelector('${card(1)} .wl-ok')`)
    check(await ev(noOverflow) === true, 'phone width fits')
    console.log('\n-- what the browser complained about')
    if (problems.length) for (const p of [...new Set(problems)]) console.log('   ', p)
    else console.log('    nothing')
    check(problems.length === 0, 'no errors, no failed requests')
    ws.close()
    proc.kill()
    console.log(`\n${passed} passed, ${failed} failed`)
    process.exit(failed ? 1 : 0)
  }

  // ---------------------------------------------------------------- arriving
  console.log('\n-- arriving from the launcher')
  await send('Page.navigate', { url: BASE }); await sleep(1500)
  await ev(`localStorage.setItem('finmate.token', ${JSON.stringify(seed.token)}); 'ok'`)
  // The address the launcher opens when it could not make a sign-in code. The
  // code itself is checked by tools/first_run_check.py; this is the route.
  await fresh(`${BASE}/?open=welcome`)
  const h1 = await waitFor(`document.querySelector('.wl-head h1')?.innerText`)
  check(h1 === 'Welcome, Priya', 'the launcher\'s address lands on the welcome screen', h1 || 'no heading')
  const where = await ev('location.href')
  check(!/open=/.test(where) && where.endsWith('#/welcome'), 'and the address is left clean', where.replace(BASE, ''))
  check(await ev(`!document.querySelector('.app') && !document.querySelector('.tabbar')`) === true,
    'whole window: no menu and no tab bar behind it')
  const sub = await text('.wl-hello p')
  check(/is running on this computer\. Three small steps finish it\./.test(sub), 'says what is left', sub)
  await waitFor(`document.querySelector('.wl-pill.ok')`)
  check(await ev(pillsJs) === 'on:Address todo:Phone todo:Spare copy', 'three steps, the address first', await ev(pillsJs))

  console.log('\n-- a new copy')
  const c1 = await cardText(1)
  check(/STEP 1 Your web address 1 min/.test(c1) && /Type any name you like/.test(c1), 'card 1 asks for a name', c1.slice(0, 90))
  check(await ev(`document.querySelector('#wl-name').value`) === 'priya', 'a free name is already in the box',
    await ev(`document.querySelector('#wl-name').value`))
  check(/\.safenesthub\.in/.test(c1) && /This name is free/.test(c1), 'and it is marked free')
  const alts = await ev(`[...document.querySelectorAll('.wl-alts button')].map((b) => b.innerText).join(' ')`)
  check(alts === 'priyasharma priya-home priya2', 'three more names on offer', alts)
  const c2 = await cardText(2)
  check(/Your QR code appears here/.test(c2) && /Choose your web address first/.test(c2), 'card 2 waits for the address')
  check(await ev(`!document.querySelector('.wl-qr')`) === true && pairs.length === 0,
    'no sign-in code is made behind the locked card', `${pairs.length} made`)
  const c3 = await cardText(3)
  check(/Plug in a USB drive/.test(c3) && /Make a spare copy$/.test(c3), 'card 3 offers the spare copy')
  check(/You can open this again from Profile at any time/.test(await text('.wl-foot')), 'the footnote says how to come back')
  const boxes = await ev(`JSON.stringify([...document.querySelectorAll('.wl-card')].map((c) => { const r = c.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.height), Math.round(r.width)] }))`)
  const b = JSON.parse(boxes)
  check(b.length === 3 && b.every((x) => x[0] === b[0][0] && x[1] === b[0][1] && Math.abs(x[2] - b[0][2]) <= 1),
    'three cards in one row, the same size', boxes)
  check(await ev(noOverflow) === true, 'nothing runs off the side')
  await shot('01-new')

  // ------------------------------------------------------------ the name box
  console.log('\n-- the name box')
  await type('#wl-name', 'taken')
  const refused = await waitFor(`document.querySelector('.wl-pill.bad')?.innerText`)
  check(/taken\.safenesthub\.in is taken\. Try one of these\./.test(refused || ''), 'a taken name is refused in plain words', refused || '')
  const like = await waitFor(`document.querySelector('.wl-alts') && document.querySelector('.wl-alts').previousElementSibling.innerText === 'Free names like it:' ? [...document.querySelectorAll('.wl-alts button')].map((b) => b.innerText).join(' ') : ''`)
  check(!!like, 'with free names like it to pick instead', like || '')
  check(await press(card(1), 'Use this address') === 'disabled', 'and the button will not take it')
  await shot('02-taken')
  await type('#wl-name', 'Priya S')
  await sleep(300)
  check(await ev(`document.querySelector('#wl-name').value`) === 'priya-s', 'capitals and spaces are tidied as they are typed',
    await ev(`document.querySelector('#wl-name').value`))
  await type('#wl-name', 'ab')
  check(await waitFor(`document.querySelector('.wl-pill.bad')?.innerText === 'Use at least 3 letters.'`) === true, 'a name that is too short says so')
  await type('#wl-name', 'taken'); await waitFor(`document.querySelector('.wl-alts button')`)
  const picked = await ev(`(() => { const x = document.querySelector('.wl-alts button'); const n = x.innerText; x.click(); return n })()`)
  check(await waitFor(`document.querySelector('#wl-name').value === ${JSON.stringify(picked)} && !!document.querySelector('.wl-pill.ok')`) === true,
    'picking an offered name fills the box and it is free', picked)

  // ------------------------------------------------------------- own domain
  console.log('\n-- my own domain')
  check(await press(card(1), 'Use my own domain instead') === 'pressed', 'pressed "Use my own domain instead"')
  const own = await waitFor(`document.querySelector('#wl-domain') ? document.querySelector('${card(1)}').innerText.replace(/\\s+/g, ' ') : ''`)
  check(/Use a name you own, like photos\.yourname\.com\./.test(own || '') && /You need a domain and a free Cloudflare account/.test(own || ''),
    'the card explains what is needed')
  await type('#wl-domain', 'https://bad address')
  check(await waitFor(`document.querySelector('${card(1)} .wl-pill.bad')?.innerText`) !== null
    && await press(card(1), 'Set up my domain') === 'disabled', 'an address that is not one is refused')
  await type('#wl-domain', 'Photos.PriyaSharma.com')
  await sleep(200)
  await shot('03-own-domain')
  check(await press(card(1), 'Set up my domain') === 'pressed', 'pressed "Set up my domain"')
  const guide = await waitFor(`document.querySelector('#cp-dom') ? ${dialogJs} : ''`)
  check(/^Connect your phone ::/.test(guide || '') && /Add your domain to Cloudflare/.test(guide || ''), 'the step-by-step guide opens', (guide || '').slice(0, 80))
  check(await ev(`document.querySelector('#cp-dom').value`) === 'photos.priyasharma.com', 'with the domain already typed, tidied',
    await ev(`document.querySelector('#cp-dom').value`))
  const buy = await ev(`(() => { const a = document.querySelector('.cp-buy a'); return a ? document.querySelector('.cp-buy').innerText.replace(/\\s+/g, ' ').trim() + ' -> ' + a.href + ' ' + a.target : '' })()`)
  check(/^No domain yet\? Buy one in Cloudflare Then steps 1 and 2 are already done for you\. Buy a domain ↗ -> https:\/\/dash\.cloudflare\.com\/\?to=\/:account\/registrar\/register _blank$/.test(buy || ''),
    'and offers to buy a domain inside Cloudflare, in a new tab', buy || 'no tip')
  await sleep(400)
  await shotView('04-own-guide')
  await ev(`document.querySelector('[role="dialog"] .cp-x').click(); 'ok'`)
  check(await waitFor(`!document.querySelector('[role="dialog"]')`) === true, 'closing it comes back to the welcome screen')
  await waitFor(`document.querySelector('.wl-head h1')`)
  // The own-domain card is still the one showing; go back to the free name.
  await waitFor(`[...document.querySelectorAll('${card(1)} button')].some((x) => x.innerText.trim() === 'Back to the free address' || x.innerText.trim() === 'Use my own domain instead')`)
  const backed = await press(card(1), 'Back to the free address')
  if (backed === 'pressed') await waitFor(`document.querySelector('#wl-name')`)
  check(await waitFor(`!!document.querySelector('#wl-name')`) === true, 'and the free name is still on offer', backed)

  // -------------------------------------------------- the reminder in Profile
  console.log('\n-- the reminder in Profile')
  await fresh(`${BASE}/#/profile`)
  const entry = await waitFor(`document.querySelector('.wl-entry')?.innerText.replace(/\\s+/g, ' ')`)
  check(/Finish setting up 3 steps left: web address, phone, spare copy/.test(entry || ''), 'Profile shows what is left', entry || 'no entry')
  await sleep(500)
  await shotView('05-profile-entry')
  await ev(`document.querySelector('.wl-entry').click(); 'ok'`)
  check(await waitFor(`document.querySelector('.wl-head h1')?.innerText`) === 'Welcome, Priya', 'and it opens the welcome screen')

  // ------------------------------------------------------------ Wi-Fi only
  console.log('\n-- skipping the address')
  await waitFor(`document.querySelector('.wl-pill.ok')`)
  check(await press(card(2), 'Skip the address, use home Wi-Fi only') === 'pressed', 'pressed "Skip the address, use home Wi-Fi only"')
  const cap = await waitFor(`document.querySelector('.wl-qr svg') ? document.querySelector('.wl-qr-cap').innerText : ''`)
  check(cap === 'Works on your home Wi-Fi only', 'the QR code appears and says where it works', cap || 'no code')
  check(pairs.length === 1 && !!pairs[0].code, 'one sign-in code was made, now that it is wanted', `${pairs.length} made`)
  check(/Anyone who scans this is signed in as you/.test(await cardText(2)), 'with the warning about who may scan it')
  check(await ev(pillsJs) === 'todo:Address on:Phone todo:Spare copy', 'the phone is the step in hand', await ev(pillsJs))
  check(/Waiting for your phone/.test(await cardText(2)), 'and the card is waiting')
  await shot('06-wifi-only')

  console.log('\n-- when Windows hides this computer')
  await fetch(`${BASE}/__test/firewall`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allowed: false }) })
  await fresh(welcome)
  await waitFor(`document.querySelector('.wl-pill.ok')`)
  await press(card(2), 'Skip the address, use home Wi-Fi only')
  const hidden = await waitFor(`document.querySelector('${card(2)} .wl-note.amber')?.innerText.replace(/\\s+/g, ' ')`)
  check(/Windows is hiding this computer from phones on your Wi-Fi\. Fix this/.test(hidden || ''), 'the card says so, with a way to fix it', hidden || 'nothing said')
  await shot('07-firewall')
  await ev(`document.querySelector('${card(2)} .wl-note.amber button').click(); 'ok'`)
  const fix = await waitFor(`/Windows Firewall is blocking phones on this Wi-Fi/.test(document.querySelector('[role="dialog"]')?.innerText || '') ? ${dialogJs} : ''`)
  check(!!fix, '"Fix this" opens the full guide, on the line that has the Allow button', (fix || '').slice(0, 60))
  await fetch(`${BASE}/__test/firewall`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ allowed: true }) })
  await ev(`document.querySelector('[role="dialog"] .cp-x').click(); 'ok'`)
  await waitFor(`!document.querySelector('[role="dialog"]')`)

  // -------------------------------------------------------- taking the name
  console.log('\n-- taking the free address')
  await fresh(welcome)
  await waitFor(`document.querySelector('.wl-pill.ok')`)
  check(await ev(`!document.querySelector('.wl-qr')`) === true, 'a new visit starts locked again: skipping is not saved')
  const before = pairs.length
  check(await press(card(1), 'Use this address') === 'pressed', 'pressed "Use this address"')
  const busy = await waitFor(`[...document.querySelectorAll('${card(1)} button')].some((x) => x.innerText.trim() === 'Setting up your address…') ? document.querySelector('${card(1)} .wl-busy')?.innerText : ''`, 1200)
  check(busy === 'This takes about a minute. Keep this page open.', 'it says it is working, and to wait', busy || 'nothing said')
  const ready = await waitFor(`document.querySelector('${card(1)} .wl-ok') ? document.querySelector('${card(1)}').innerText.replace(/\\s+/g, ' ') : ''`)
  check(/Done/.test(ready || '') && /Your address is ready priya\.safenesthub\.in Always https\. Works on any phone or computer\./.test(ready || ''),
    'the card turns to "Your address is ready"', (ready || '').slice(0, 120))
  const cap2 = await waitFor(`document.querySelector('.wl-qr svg') ? document.querySelector('.wl-qr-cap').innerText : ''`)
  check(cap2 === 'Works at home and at priya.safenesthub.in', 'card 2 unlocks by itself, with the address in the code', cap2 || 'still locked')
  for (let i = 0; i < 20 && pairs.length === before; i++) await sleep(150)   // the body is read off the wire a moment later
  check(pairs.length === before + 1, 'and its code is new',`${pairs.length - before} made`)
  check(await ev(pillsJs) === 'done:Address on:Phone todo:Spare copy', 'step 1 is ticked', await ev(pillsJs))
  check(/Two small steps are left\./.test(await text('.wl-hello p')), 'the heading counts down')
  await shot('08-address-ready')
  check(await press(card(1), 'Copy the address') === 'pressed', 'pressed "Copy the address"')
  await sleep(300)
  const clip = await ev(`navigator.clipboard.readText().catch((e) => 'CLIPBOARD ' + e.message)`)
  check(clip === 'https://priya.safenesthub.in', 'the address is on the clipboard', clip)

  // --------------------------------------------------------------- the phone
  console.log('\n-- the phone scans the code')
  const code = pairs[pairs.length - 1].code
  const r = await fetch(`${BASE}/api/auth/pair/redeem`, { method: 'POST',
    headers: { 'Content-Type': 'application/json', 'User-Agent': PHONE_APP },
    body: JSON.stringify({ code, device: 'Android phone' }) })
  check(r.status === 200, 'the phone app redeems the screen\'s own code', `HTTP ${r.status}`)
  const phone = await waitFor(`document.querySelector('${card(2)} .wl-ok') ? document.querySelector('${card(2)}').innerText.replace(/\\s+/g, ' ') : ''`, 8000)
  check(/Phone connected Pixel 8 New photos arrive here by themselves, at home and away\./.test(phone || ''),
    'the card turns to "Phone connected", by name, within seconds', (phone || '').slice(0, 140))
  check(await ev(pillsJs) === 'done:Address done:Phone on:Spare copy', 'step 2 is ticked', await ev(pillsJs))
  const keep = await waitFor(`document.querySelector('${card(2)} .wl-note.amber')?.innerText.replace(/\\s+/g, ' ')`, 4000)
  check(/Turn on Keep it running/.test(keep || ''), 'and it says to keep the computer running, while that is off', keep || 'nothing said')
  await shot('09-phone-connected')
  check(await press(card(2), 'Connect another phone') === 'pressed', 'pressed "Connect another phone"')
  check(await waitFor(`!!document.querySelector('.wl-qr svg')`) === true && await press(card(2), 'Not now') === 'pressed',
    'a new code shows, and "Not now" puts it away')
  check(await waitFor(`!!document.querySelector('${card(2)} .wl-ok')`) === true, 'back to "Phone connected"')

  // ------------------------------------------------------------ spare copy
  console.log('\n-- the spare copy')
  check(await press(card(3), 'Make a spare copy') === 'pressed', 'pressed "Make a spare copy"')
  const form = await waitFor(`/Make the spare copy/.test(document.querySelector('[role="dialog"]')?.innerText || '') ? ${dialogJs} : ''`)
  check(/^Make a spare copy ::/.test(form || ''), 'the copy tool opens under that name', (form || '').slice(0, 60))
  check(/holds every account's photos, files and records/.test(form || ''), 'and says what the copy holds')
  const kind = await text('[role="dialog"] .exp-choice.on')
  check(/Windows$/.test(kind), 'this kind of computer is already chosen', kind || 'none')
  check(!/Include (my|everyone's) data/.test(form || ''), 'an empty copy is not offered')
  await sleep(300)
  await shotView('10-spare-form')
  check(await press('[role="dialog"]', 'Make the spare copy') === 'pressed', 'pressed "Make the spare copy"')
  await waitFor(`/this takes a few minutes/.test(document.querySelector('[role="dialog"]')?.innerText || '')`, 4000)
  check(await press('[role="dialog"]', 'Close and let it run') === 'pressed', 'closed the window while it works')
  const making = await waitFor(`[...document.querySelectorAll('${card(3)} button')].map((x) => x.innerText.trim()).find((t) => /^Making the copy… \\d+%$/.test(t)) || ''`, 4000)
  check(!!making, 'the card says the copy is being made', making || 'nothing said')
  await shot('11-spare-making')
  const made = await waitFor(`document.querySelector('${card(3)} .wl-ok') ? document.querySelector('${card(3)}').innerText.replace(/\\s+/g, ' ') : ''`, 20000)
  check(/Spare copy made Today Keep the USB drive away from this computer\. Make a new copy next month\./.test(made || ''),
    'and turns to "Spare copy made" by itself when it is', (made || '').slice(0, 140))

  console.log('\n-- all three done')
  check(await waitFor(`document.querySelector('.wl-head.done h1')?.innerText`) === 'You are all set, Priya', 'the heading changes', await text('.wl-head h1'))
  check(await ev(pillsJs) === 'done:Address done:Phone done:Spare copy', 'all three ticked', await ev(pillsJs))
  check(/Everything is ready\. Enjoy your photos and files\./.test(await text('.wl-hello p')), 'with nothing left to do')
  await shot('12-all-done')
  check(await press(card(3), 'Make another copy') === 'pressed', 'pressed "Make another copy"')
  await waitFor(`/Make the spare copy/.test(document.querySelector('[role="dialog"]')?.innerText || '')`)
  await press('[role="dialog"]', 'Make the spare copy')
  const done = await waitFor(`/Your spare copy is ready/.test(document.querySelector('[role="dialog"]')?.innerText || '') ? ${dialogJs} : ''`, 20000)
  check(/Keep the drive somewhere safe, away from this computer\./.test(done || '') && /If this computer ever breaks/.test(done || ''),
    'watched to the end, it says what to do with the copy', (done || '').slice(0, 70))
  check(!/delete the copy from the drive/.test(done || '') && /Keep the drive where only you can reach it/.test(done || ''),
    'and to keep the drive, not to wipe it')
  await sleep(300)
  await shotView('13-spare-ready')
  await press('[role="dialog"]', 'Done')
  await waitFor(`!document.querySelector('[role="dialog"]')`)
  check(await press('.wl-head', 'Open my photos') === 'pressed', 'pressed "Open my photos"')
  check(await waitFor(`location.hash === '#/gallery' && !!document.querySelector('.app')`) === true, 'and the app opens on the photos', await ev('location.hash'))

  await fresh(`${BASE}/#/profile`)
  await waitFor(`document.querySelector('.pf-me')`)
  await sleep(1200)
  check(await ev(`!document.querySelector('.wl-entry')`) === true, 'Profile no longer shows the reminder')
  await shotView('14-profile-done')

  // ------------------------------------------------------------ other eyes
  console.log('\n-- someone who is not the owner')
  asMember = true
  await ev(`localStorage.setItem('finmate.token', ${JSON.stringify(seed.member_token)}); 'ok'`)
  await fresh(welcome)
  check(await waitFor(`location.hash === '#/home' && !!document.querySelector('.app') && !document.querySelector('.wl-head')`) === true,
    'is sent Home, not shown the steps', await ev('location.hash'))
  await fresh(`${BASE}/#/profile`)
  await waitFor(`document.querySelector('.pf-me')`)
  await sleep(1200)
  check(await ev(`!document.querySelector('.wl-entry')`) === true, 'and gets no reminder')
  await ev(`localStorage.setItem('finmate.token', ${JSON.stringify(seed.token)}); 'ok'`)
  await sleep(500)
  asMember = false

  console.log('\n-- other windows')
  await size(390, 844)
  await fresh(welcome)
  await waitFor(`document.querySelector('${card(3)} .wl-ok')`)
  const tops = JSON.parse(await ev(`JSON.stringify([...document.querySelectorAll('.wl-card')].map((c) => { const r = c.getBoundingClientRect(); return [Math.round(r.top), Math.round(r.left), Math.round(r.width)] }))`))
  check(tops[0][0] < tops[1][0] && tops[1][0] < tops[2][0] && tops.every((t) => t[1] === tops[0][1] && t[2] === tops[0][2]),
    'on a phone the cards stack, in step order', JSON.stringify(tops))
  check(await ev(noOverflow) === true, 'and nothing runs off the side')
  await shot('15-phone-width')
  await size(820, 1100)
  await fresh(welcome)
  await waitFor(`document.querySelector('${card(3)} .wl-ok')`)
  check(await ev(noOverflow) === true, 'a tablet-sized window fits too')
  await shot('16-tablet-width')
  await size(1366, 900)
  await ev(`localStorage.setItem('finmate.theme', 'dark'); 'ok'`)
  await fresh(welcome)
  await waitFor(`document.querySelector('${card(3)} .wl-ok')`)
  const dark = await ev(`JSON.stringify([getComputedStyle(document.querySelector('.wl')).backgroundColor, getComputedStyle(document.querySelector('.wl-card')).backgroundColor, getComputedStyle(document.querySelector('.wl-ttl h2')).color])`)
  check(dark === '["rgb(13, 14, 22)","rgb(23, 24, 38)","rgb(242, 243, 251)"]', 'dark mode has its own page, cards and ink', dark)
  await shot('17-dark')
  await ev(`localStorage.setItem('finmate.theme', 'light'); 'ok'`)

  console.log('\n-- what the browser complained about')
  if (problems.length) for (const p of [...new Set(problems)]) console.log('   ', p)
  else console.log('    nothing')
  check(problems.length === 0, 'no errors, no failed requests')
  ws.close()
} catch (e) {
  console.error('the check itself failed:', e)
  failed++
} finally {
  proc.kill()
}
console.log(`\n${passed} passed, ${failed} failed`)
process.exit(failed ? 1 : 0)
