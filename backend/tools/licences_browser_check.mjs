// Drives a real headless Chrome through the Licences screen of the throwaway
// publisher (tools/publisher_test_server.py) and says what it saw.
//
//     node tools/licences_browser_check.mjs <work dir> [path to chrome.exe]
//
// <work dir> is the one given to the server: seed.json is read from it, and
// the pictures are saved into it (1-list.png ... 9-get-form-phone.png,
// mail-*.png). Look at the pictures afterwards: the checks prove the flow, not
// the looks.
//
// It checks what the owner does with a new customer: the list and its four
// steps, Approve starting from the last approval, the Approved sheet with its
// download link and the web address reserved for them, Copy link and Send
// again on a row, the link in the "new request" email, and the phone width.
// Then where it starts: the request form on the download page (/get), which
// after a request must say the download comes by email and must not reveal
// the generic download. Start the server fresh for each run: the check sends
// one request and approves one. Needs Node 22+ (WebSocket, fetch).
import { spawn } from 'node:child_process'
import { readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'

const WORK = resolve(process.argv[2] || '')
const CHROME = process.argv[3] || process.env.CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe'
if (!process.argv[2]) { console.error('usage: node tools/licences_browser_check.mjs <work dir> [chrome]'); process.exit(2) }
const DEBUG_PORT = 9333
const seed = JSON.parse(readFileSync(join(WORK, 'seed.json'), 'utf8'))
const BASE = seed.base
const PROFILE = join(WORK, 'chrome-profile')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
rmSync(PROFILE, { recursive: true, force: true })

const proc = spawn(CHROME, ['--headless=new', '--disable-gpu', `--remote-debugging-port=${DEBUG_PORT}`,
  `--user-data-dir=${PROFILE}`, '--window-size=1366,900', 'about:blank'], { stdio: 'ignore' })
const problems = []
const dialogs = []
let failed = 0
const check = (ok, what, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${detail ? `  [${detail}]` : ''}`)
  if (!ok) failed++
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
    if (m.method === 'Network.responseReceived' && m.params.response.status >= 400) {
      problems.push(`HTTP ${m.params.response.status} ${m.params.response.url.replace(BASE, '')}`)
    }
    if (m.method === 'Page.javascriptDialogOpening') {
      dialogs.push(`${m.params.type}: ${m.params.message.replace(/\s+/g, ' ')}`)
      send('Page.handleJavaScriptDialog', { accept: true })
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
      await sleep(200)
    }
    return null
  }
  const size = (width, height) => send('Emulation.setDeviceMetricsOverride',
    { width, height, deviceScaleFactor: 1, mobile: width < 600 })
  const shot = async (name, clip) => {
    const s = await send('Page.captureScreenshot', clip
      ? { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, scale: 1, ...clip } }
      : { format: 'png' })
    writeFileSync(join(WORK, `${name}.png`), Buffer.from(s.result.data, 'base64'))
  }
  const fresh = async (url) => {              // a new page load, as a new tab would be
    await send('Page.navigate', { url: 'about:blank' }); await sleep(300)
    await send('Page.navigate', { url })
  }
  const rowsJs = `[...document.querySelectorAll('tbody tr')].map((r) => [...r.cells].map((c) => c.innerText.replace(/\\s+/g, ' ').trim()).join(' | '))`
  const clickIn = (rowText, btnText) => ev(`(() => {
    const row = [...document.querySelectorAll('tbody tr')].find((r) => r.innerText.includes(${JSON.stringify(rowText)}))
    if (!row) return 'no row'
    const all = [...row.querySelectorAll('button')]
    const b = all.find((x) => x.innerText.trim().includes(${JSON.stringify(btnText)}))
    if (!b) return 'no button, only: ' + all.map((x) => x.innerText.trim()).join(' / ')
    b.click(); return 'clicked'
  })()`)
  const dialogJs = (label) => `(() => {
    const d = [...document.querySelectorAll('[role="dialog"][aria-modal="true"]')].find((x) => (x.getAttribute('aria-label') || '').startsWith(${JSON.stringify(label)}))
    return d ? d.innerText.replace(/\\n+/g, ' / ') : ''
  })()`
  const clickInDialog = (btnText) => ev(`(() => {
    const d = document.querySelector('[role="dialog"][aria-modal="true"]')
    if (!d) return 'no dialog'
    const b = [...d.querySelectorAll('button')].find((x) => x.innerText.trim() === ${JSON.stringify(btnText)})
    if (!b) return 'no button, only: ' + [...d.querySelectorAll('button')].map((x) => x.innerText.trim()).join(' / ')
    b.click(); return 'clicked'
  })()`)
  const chipsJs = `[...document.querySelectorAll('[role="dialog"][aria-modal="true"] .chip.on')].map((c) => c.innerText.trim()).join(' + ')`
  const toastJs = `[...document.querySelectorAll('[class*="toast"]')].map((t) => t.innerText.trim()).filter(Boolean).join(' || ')`
  const clipJs = `navigator.clipboard.readText().catch((e) => 'CLIPBOARD ' + e.message)`

  await send('Page.enable'); await send('Runtime.enable'); await send('Network.enable')
  await send('Emulation.setFocusEmulationEnabled', { enabled: true })
  await send('Browser.grantPermissions', { origin: BASE, permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite'] })
  await size(1366, 900)

  // 1. Signed in as the owner, on the Licences screen.
  await send('Page.navigate', { url: BASE }); await sleep(1500)
  await ev(`localStorage.setItem('finmate.token', ${JSON.stringify(seed.token)}); 'ok'`)
  await fresh(`${BASE}/#/licences`)
  const header = await waitFor(`[...document.querySelectorAll('th')].map((t) => t.innerText).join(' | ')`)
  check(!!header && /getting started/i.test(header), 'the Licences table is on screen', header || 'no table')
  await sleep(800)
  const rows = await ev(rowsJs) || []
  console.log('--- rows as shown')
  for (const r of rows) console.log('   ', r)
  check(rows.length === 5, 'five customers listed', `${rows.length}`)
  const row = (name) => rows.find((r) => r.includes(name)) || ''
  check(/Pending/.test(row('Sanjay Rao')) && /Asked/.test(row('Sanjay Rao')), 'a new request shows as Asked')
  check(/Approved 4 days ago · has not downloaded/.test(row('Arun Kumar')), 'approved, not downloaded')
  check(/Downloaded 3 days ago \(Windows\)/.test(row('Meera Iyer')), 'downloaded, not opened')
  check(/Running/.test(row('Divya Menon')), 'a copy that checked in shows as running')
  check(await ev(`document.body.innerText.includes('The four steps: Asked · Approved · Downloaded · Opened')`) === true,
    'the four-step legend is shown')
  await shot('1-list')

  // 2. Approve from the row: the sheet starts from the last approval (90 days, 4 people).
  check(await clickIn('Priya Nair', 'Approve') === 'clicked', 'pressed Approve on Priya')
  const sheet = await waitFor(dialogJs('Approve · Priya Nair')) || ''
  check(!!sheet, 'the approve sheet opened', sheet.slice(0, 200))
  const on = await ev(chipsJs)
  check(on === '90d + 4 people', 'it starts from the last approval', on)
  check(sheet.includes('Same as your last approval'), 'and says so')
  check(sheet.includes('For our family photos.'), "the customer's message is quoted")
  await shot('2-approve-sheet')

  // 3. Approve: the Approved sheet. This copy has no email set up, so it must say so.
  check(await clickInDialog('Approve and send their download') === 'clicked', 'pressed Approve and send')
  const done = await waitFor(dialogJs('Approved')) || ''
  check(!!done, 'the Approved sheet opened', done.slice(0, 300))
  check(done.includes('No email was sent'), 'it says no email was sent')
  check(done.includes('Copy download link'), 'Copy download link is offered')
  // Approving reserves a web address for them (a stand-in here: no Cloudflare).
  const reserved = (done.match(/[a-z0-9-]+\.example\.invalid/) || [''])[0]
  check(done.includes('Web address') && !!reserved, 'the address reserved for her is shown', reserved || 'none')
  check(/reserved for Priya Nair/.test(done) && /change the name later in Profile/.test(done),
    'and it says her copy uses it and she can rename it')
  await shot('3-approved-sheet')
  check(await clickInDialog('Copy download link') === 'clicked', 'pressed Copy download link')
  await sleep(600)
  const link = String(await ev(clipJs) || '')
  let shape = link
  try {
    const u = new URL(link)
    shape = `${u.origin}${u.pathname.replace(/[A-Za-z0-9_.-]{24,}/g, (m) => `<${m.length} chars>`)}`
  } catch {}
  check(link.startsWith(`${BASE}/api/public/my-copy/`) && link.endsWith('/windows'),
    'her own Windows link was copied, on this copy and nowhere else', shape)
  check(/copied/i.test(await ev(toastJs) || ''), 'and the screen says it was copied')
  check(await clickInDialog('Done') === 'clicked', 'pressed Done')
  await sleep(900)

  // 4. Back on the list: Priya is now Approved; the buttons on a row.
  const after = await ev(rowsJs) || []
  const priya = after.find((r) => r.includes('Priya Nair')) || ''
  check(/Approved/.test(priya) && /has not downloaded/.test(priya), 'Priya moved to Approved, not downloaded', priya.slice(0, 160))
  check(await clickIn('Arun Kumar', 'Copy link') === 'clicked', 'pressed Copy link on Arun')
  await sleep(900)
  const link2 = String(await ev(clipJs) || '')
  check(link2.startsWith(`${BASE}/api/public/my-copy/`) && link2.endsWith('/mac') && link2 !== link,
    "Arun's own Mac link was copied")
  check(await clickIn('Meera Iyer', 'Send again') === 'clicked', 'pressed Send again on Meera')
  await sleep(1200)
  const refused = await ev(toastJs) || ''
  check(/Email is not set up/.test(refused), 'Send again says email is not set up, instead of pretending', refused.slice(0, 160))
  await shot('4-after')

  // 5. The button in the "new request" email opens that request.
  await fresh(`${BASE}/#/licences:req-${seed.requests['sanjay@example.com']}`)
  const deep = await waitFor(dialogJs('Approve · Sanjay Rao')) || ''
  check(!!deep, 'the email button opens the approve sheet for that request')
  check(await ev(chipsJs) === '90d + 4 people', 'with the same starting choices')

  // 6. The same list at phone width: the page itself must not scroll sideways.
  await send('Page.navigate', { url: 'about:blank' }); await sleep(300)
  await size(390, 844)
  await send('Page.navigate', { url: `${BASE}/#/licences` })
  await waitFor(`document.body.innerText.includes('Priya Nair')`)
  await sleep(800)
  const wide = await ev(`document.documentElement.scrollWidth - window.innerWidth`)
  check(wide <= 0, 'no sideways scroll at phone width', `${wide}px over`)
  await shot('5-phone')

  // 7. Where it all starts: the request form on the download page (/get).
  //    After a request the page must say the download comes by email, already
  //    activated, and must NOT reveal the generic download that needs a key.
  const visibleJs = (id) => `(() => { const el = document.getElementById(${JSON.stringify(id)}); return !!el && getComputedStyle(el).display !== 'none' })()`
  const textJs = (id) => `(() => { const el = document.getElementById(${JSON.stringify(id)}); return el ? el.innerText.replace(/\\s+/g, ' ').trim() : '' })()`
  await send('Page.navigate', { url: 'about:blank' }); await sleep(300)
  await size(1366, 900)
  await send('Page.navigate', { url: `${BASE}/get` })
  check(!!await waitFor(`!!document.getElementById('req')`), 'the download page opened')
  await sleep(1500)
  const how = await ev(`[...document.querySelectorAll('#how .stp')].map((s) => s.innerText.replace(/\\s+/g, ' ').trim()).join(' || ')`) || ''
  check(/We reply by email/.test(how) && /already activated/.test(how) && /No key to paste/.test(how),
    'the three steps say: ask, open your download, choose a password', how.slice(0, 320))
  const seen = await ev(`document.body.innerText`) || ''
  check(!/paste the key|activation screen|paste it in when it arrives|unlocks on this page/i.test(seen),
    'nothing on the page still tells them to paste a key')
  const heading = await ev(`(document.querySelector('#licence h2') || {}).innerText || ''`) || ''
  check(heading.trim() === 'Request a licence.', 'the heading asks for a licence, not a key', heading)
  check(await ev(visibleJs('req-download')) === false, 'the generic download is hidden before a request')
  await ev(`document.getElementById('how').scrollIntoView(); 'ok'`); await sleep(900)
  await shot('6-get-steps')
  await ev(`(() => {
    const set = (id, v) => { const el = document.getElementById(id); el.value = v; el.dispatchEvent(new Event('input', { bubbles: true })) }
    set('rn', 'Kavya Reddy'); set('re', 'kavya@example.com'); set('rm', 'For my family.')
    document.getElementById('req-btn').click(); return 'ok' })()`)
  const sent = await waitFor(`${visibleJs('req-ok')} ? ${textJs('req-ok')} : ''`) || ''
  check(/Request received/.test(sent), 'the page says the request was received', sent.slice(0, 260))
  check(/emailed you/.test(sent) && /comes by email/.test(sent) && /already activated/.test(sent) && /no key to paste/.test(sent),
    'and that the download comes by email, already activated, no key to paste')
  check(await ev(visibleJs('req-download')) === false, 'the generic download is NOT revealed after a request')
  check(await ev(visibleJs('req')) === false, 'the form is put away')
  check(await ev(`(document.activeElement || {}).id`) === 'req-ok', 'the message has the focus')
  await sleep(1200)                             // the smooth scroll to the message
  const inView = await ev(`(() => { const r = document.getElementById('req-ok').getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight })()`)
  check(inView === true, 'and it is on screen')
  await shot('7-get-sent')
  const listed = await (await fetch(`${BASE}/api/licence-requests?status=pending`,
    { headers: { Authorization: `Bearer ${seed.token}` } })).json()
  const kavya = (listed.requests || []).find((r) => r.email === 'kavya@example.com')
  check(!!kavya && kavya.name === 'Kavya Reddy' && kavya.message === 'For my family.',
    'the request reached the publisher', kavya ? `${kavya.name} · ${kavya.platform || 'no platform'}` : 'not found')

  // 8. The same page at phone width: the steps and the form.
  await send('Page.navigate', { url: 'about:blank' }); await sleep(300)
  await size(390, 844)
  await send('Page.navigate', { url: `${BASE}/get` })
  await waitFor(`!!document.getElementById('req')`); await sleep(1500)
  const wideGet = await ev(`document.documentElement.scrollWidth - window.innerWidth`)
  check(wideGet <= 0, 'the download page does not scroll sideways at phone width', `${wideGet}px over`)
  await ev(`document.getElementById('how').scrollIntoView(); 'ok'`); await sleep(900)
  await shot('8-get-steps-phone')
  await ev(`document.getElementById('licence').scrollIntoView(); 'ok'`); await sleep(900)
  await shot('9-get-form-phone')

  // "Send again" asks first, and the copy refuses to send: both are expected.
  const expected = (p) => /^HTTP 409 \/api\/licences\/\d+\/send-link$/.test(p)
  const real = problems.filter((p) => !expected(p))
  check(real.length === 0, 'the browser saw no errors', real.join(' || ').slice(0, 400))
  console.log('--- questions the page asked:', dialogs.length ? dialogs.join(' || ') : 'none')

  // 9. The emails the server wrote, as an inbox about 640 px wide would show them.
  const mails = readdirSync(WORK).filter((f) => /^mail-.*\.html$/.test(f)).sort()
  for (const f of mails) {
    await size(640, 600)
    await send('Page.navigate', { url: pathToFileURL(join(WORK, f)).href })
    await sleep(900)
    const h = await ev('Math.ceil(document.documentElement.scrollHeight)')
    const w = await ev('Math.ceil(document.documentElement.scrollWidth)')
    await shot(f.replace(/\.html$/, ''), { width: 640, height: h })
    check(w <= 640, `${f} fits a 640 px inbox`, `${w}x${h}`)
  }
  check(mails.length === 5, 'five emails pictured', `${mails.length}`)
  ws.close()
} finally {
  proc.kill()
}
console.log(failed ? `${failed} check(s) FAILED` : 'all checks passed')
console.log(`pictures are in ${WORK}`)
process.exit(failed ? 1 : 0)
