import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, errorMessage } from '../api'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { appName } from '../branding'
import { Sheet } from '../ui'
import { Globe, House, Qr, nameProblem, type FreeInfo } from './FreeAddress'

/** "Connect my phone" (canvas e274beec, approved 22 Dec 2026).
 *
 *  One window from "nothing set up" to "the phone is signed in", with nothing
 *  typed on the phone:
 *    1. A web address, the two kinds on equal footing: the free
 *       <name>.<domain> one, or the customer's own domain. Or skip it and use
 *       home Wi-Fi only.
 *    2. A QR code holding the Wi-Fi address, the web address and a one-time
 *       sign-in code (routers/auth.py /api/auth/pair). The phone app scans it.
 *
 *  It opens straight on the QR code when a web address already exists, and
 *  when this account is not the one that may change it.
 *
 *  Every step on the "Setting it up" list is a real signal, not a timer: the
 *  claim returning, the connector reporting itself running, and the address
 *  answering from outside (/api/hosting/check compares a build marker, so a
 *  stranger's site on the same name does not pass). */

type Addresses = { lan: string; wifi: string; public: string }
type Step = 'loading' | 'choose' | 'free' | 'own' | 'setup' | 'qr' | 'done'
type Mark = 'wait' | 'work' | 'done' | 'fail'
type Setup = { host: string; own: boolean; marks: Mark[]; problem: string }
type AlwaysOnLite = {
  startup?: { enabled?: boolean }
  tunnel?: { running?: boolean }
  awake?: { supported?: boolean; enabled?: boolean }
}
type LanState = { platform: string; rule: boolean; private_network: boolean; allowed: boolean; networks?: { name: string }[] }

const NO_ADDR: Addresses = { lan: '', wifi: '', public: '' }
const HOST = /^([a-z0-9-]+\.)+[a-z]{2,}$/
/** A new code is made by itself this many times (two minutes each) before the
 *  window stops and offers a button: nobody is scanning after twenty minutes. */
const AUTO_RENEW = 10

const bare = (u: string) => u.replace(/^https?:\/\//, '').replace(/\/+$/, '')
const cleanHost = (v: string) => v.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '').toLowerCase()
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))

const Tick = ({ s = 14 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
)
const Cross = () => (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>
)
const Lock = () => (
  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>
)
export const PhoneIcon = ({ s = 20 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="7" y="2.5" width="10" height="19" rx="2.5" /><path d="M11 18.5h2" /></svg>
)
const Tip = ({ children }: { children: ReactNode }) => (
  <div className="fa-tip"><b aria-hidden="true">i</b><span>{children}</span></div>
)

export default function ConnectPhone({ onClose, onKeepRunning, ownHost, toCode }: {
  onClose: () => void
  /** Close this and show Profile's "Keep it running" switches. */
  onKeepRunning?: () => void
  /** Open on the "my own domain" step with this address already typed. The
   *  welcome screen asks for the domain in its own card and hands it over. */
  ownHost?: string
  /** Open straight on the QR code step, past the address chooser. The welcome
   *  screen has already asked about the address by the time it opens this. */
  toCode?: boolean
}) {
  const { user } = useAuth()
  const [step, setStep] = useState<Step>('loading')
  const [addr, setAddr] = useState<Addresses>(NO_ADDR)
  const [manage, setManage] = useState(false)
  const [free, setFree] = useState<FreeInfo | null>(null)
  const [setup, setSetup] = useState<Setup | null>(null)
  const [freeError, setFreeError] = useState('')
  // Held in this window only. The Cloudflare token can edit a whole zone; the
  // server uses it for a handful of calls and keeps nothing, and so does this.
  const [own, setOwn] = useState({ host: ownHost || '', token: '', error: '' })
  const [device, setDevice] = useState('')
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  const loadAddresses = useCallback(async (): Promise<Addresses> => {
    try {
      const r = await api<Partial<Addresses>>('/api/hosting/addresses')
      const a = { lan: r.lan || '', wifi: r.wifi || '', public: r.public || '' }
      if (alive.current) setAddr(a)
      return a
    } catch { return NO_ADDR }
  }, [])

  useEffect(() => {
    Promise.all([
      loadAddresses(),
      api<{ can_manage?: boolean }>('/api/hosting').catch(() => ({ can_manage: false })),
      // Managers only; anyone else simply never sees the address step.
      api<FreeInfo>('/api/hosting/free').catch(() => null),
    ]).then(([a, h, f]) => {
      if (!alive.current) return
      setManage(!!h.can_manage)
      setFree(f)
      setStep(ownHost !== undefined && h.can_manage ? 'own' : toCode || a.public || !h.can_manage ? 'qr' : 'choose')
    })
    // Where to open is decided once, when the window opens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadAddresses])

  /** Step 4 of the list: does the address answer from outside, and is it us? */
  async function checkOutside(base: Setup) {
    setSetup({ ...base, marks: ['done', 'done', base.marks[2], 'work'], problem: '' })
    let reason = ''
    for (let i = 0; i < 12 && alive.current; i++) {
      try {
        const r = await api<{ ok: boolean; reason: string }>('/api/hosting/check', { method: 'POST' })
        if (r.ok) {
          if (!alive.current) return
          setSetup({ ...base, marks: ['done', 'done', 'done', 'done'], problem: '' })
          await loadAddresses()
          await sleep(700)
          if (alive.current) setStep('qr')
          return
        }
        reason = r.reason
      } catch (e) { reason = errorMessage(e, 'Could not test it') }
      await sleep(5000)
    }
    if (alive.current) {
      setSetup({ ...base, marks: ['done', 'done', base.marks[2], 'fail'],
        problem: reason || 'It does not answer from outside yet.' })
    }
  }

  async function runSetup(host: string, isOwn: boolean, call: () => Promise<unknown>) {
    const base: Setup = { host, own: isOwn, marks: ['work', 'wait', 'wait', 'wait'], problem: '' }
    setSetup(base)
    setStep('setup')
    try { await call() }
    catch (e) {
      if (!alive.current) return
      const msg = errorMessage(e, 'Could not set that address up')
      if (isOwn) { setOwn((o) => ({ ...o, error: msg })); setStep('own') }
      else { setFreeError(msg); setStep('free') }
      return
    }
    if (!alive.current) return
    if (isOwn) setOwn((o) => ({ ...o, token: '', error: '' }))   // used once
    const next: Setup = { ...base, marks: ['done', 'done', 'work', 'wait'] }
    setSetup(next)
    // The server starts the connector itself; this waits to hear it is up.
    let up = false
    for (let i = 0; i < 20 && alive.current && !up; i++) {
      try { up = !!(await api<AlwaysOnLite>('/api/hosting/always-on')).tunnel?.running } catch { /* ask again */ }
      if (!up) await sleep(2000)
    }
    if (!alive.current) return
    await checkOutside({ ...next, marks: ['done', 'done', up ? 'done' : 'fail', 'wait'] })
  }

  const startFree = (name: string) => {
    if (!free) return
    setFreeError('')
    runSetup(`${name}.${free.domain}`, false,
      () => api('/api/hosting/free', { method: 'POST', body: { name } }))
  }
  const startOwn = () => {
    const host = cleanHost(own.host)
    const token = own.token.trim()
    setOwn((o) => ({ ...o, error: '' }))
    runSetup(host, true,
      () => api('/api/hosting/auto', { method: 'POST', body: { public_url: host, cf_api_token: token } }))
  }

  const onConnected = useCallback((d: string) => {
    if (!alive.current) return
    setDevice(d)
    setStep('done')
  }, [])

  return (
    <Sheet title="Connect your phone" onClose={onClose} bare>
      <div className="cp">
        {step === 'done' ? (
          <div className="cp-head ok">
            <span className="cp-ok-ic"><Tick s={26} /></span>
            <div className="cp-ok-t">
              <h2>Your phone is connected</h2>
              <span>Signed in as {user?.email || 'you'}, just now</span>
            </div>
            <button type="button" className="cp-x" onClick={onClose} aria-label="Close"><Cross /></button>
          </div>
        ) : (
          <Head step={step} hasPublic={!!addr.public} onClose={onClose} />
        )}

        {step === 'loading' && <div className="cp-body"><p className="cp-loading">Getting ready…</p></div>}

        {step === 'choose' && (
          <Choose free={free} onFree={() => setStep('free')} onOwn={() => setStep('own')}
            onSkip={() => setStep('qr')} />
        )}

        {step === 'free' && free && (
          <FreeStep info={free} error={freeError} onBack={() => setStep('choose')} onGo={startFree} />
        )}

        {step === 'own' && (
          <OwnStep host={own.host} token={own.token} error={own.error}
            onChange={(p) => setOwn((o) => ({ ...o, ...p }))}
            onBack={() => setStep('choose')} onGo={startOwn} />
        )}

        {step === 'setup' && setup && (
          <SetupStep s={setup} onRetry={() => checkOutside(setup)}
            onContinue={() => { loadAddresses().then(() => alive.current && setStep('qr')) }} />
        )}

        {step === 'qr' && (
          <PairStep addr={addr} manage={manage} onConnected={onConnected}
            onAddress={() => setStep('choose')} />
        )}

        {step === 'done' && (
          <Connected device={device} publicHost={bare(addr.public)} manage={manage}
            onAnother={() => setStep('qr')} onClose={onClose} onKeepRunning={onKeepRunning} />
        )}
      </div>
    </Sheet>
  )
}

/* ------------------------------------------------------------------ header */
function Head({ step, hasPublic, onClose }: { step: Step; hasPublic: boolean; onClose: () => void }) {
  const scanning = step === 'qr'
  const first = !scanning ? 'on' : hasPublic ? 'done' : 'skip'
  return (
    <div className="cp-head">
      <div className="cp-top">
        <h2>Connect your phone</h2>
        <button type="button" className="cp-x" onClick={onClose} aria-label="Close"><Cross /></button>
      </div>
      <div className="cp-steps">
        <span className={first} aria-current={first === 'on' ? 'step' : undefined}>
          <i>{first === 'done' ? <Tick s={11} /> : first === 'skip' ? '–' : '1'}</i>
          {first === 'skip' ? 'Home Wi-Fi only' : 'Web address'}
        </span>
        <span className={`cp-line${scanning ? ' done' : ''}`} aria-hidden="true" />
        <span className={scanning ? 'on' : ''} aria-current={scanning ? 'step' : undefined}>
          <i>2</i>Scan with your phone
        </span>
      </div>
    </div>
  )
}

/* ------------------------------------------------------- 1 · pick an address */
function Choose({ free, onFree, onOwn, onSkip }: {
  free: FreeInfo | null; onFree: () => void; onOwn: () => void; onSkip: () => void
}) {
  const offered = !!free?.available
  return (
    <div className="cp-body">
      <div className="cp-intro">
        <h3>{offered ? 'Pick your web address' : 'Add a web address'}</h3>
        <p>{offered
          ? 'Your phone uses it when you’re away from home. Both work the same way, so choose the one you like.'
          : 'Your phone uses it when you’re away from home. Use a domain you own, or skip this and use it on your home Wi-Fi.'}</p>
      </div>

      <div className={`cp-pick${offered ? '' : ' one'}`}>
        {offered && (
          <div className="cp-opt">
            <div className="cp-opt-top">
              <div className="cp-opt-row"><span className="cp-tile"><Globe s={20} /></span><span className="cp-tag">Quickest</span></div>
              <b>Free {appName()} address</b>
              <span className="cp-eg">yourname.{free!.domain}</span>
            </div>
            <ul>
              <li><Tick />Ready in about a minute</li>
              <li><Tick />₹0, nothing to buy</li>
              <li><Tick />Always https</li>
            </ul>
            <button type="button" className="cp-btn" onClick={onFree}>Choose this</button>
          </div>
        )}
        <div className="cp-opt violet">
          <div className="cp-opt-top">
            <div className="cp-opt-row"><span className="cp-tile"><House s={20} /></span><span className="cp-tag">Your own name</span></div>
            <b>My own domain</b>
            <span className="cp-eg">photos.yourname.com</span>
          </div>
          <ul>
            <li><Tick />A domain you already own</li>
            <li><Tick />Free Cloudflare account</li>
            <li><Tick />About 15 minutes to set up</li>
          </ul>
          <button type="button" className="cp-btn violet" onClick={onOwn}>Choose this</button>
        </div>
      </div>

      <div className="cp-skip">
        <span>Only need it at home?</span>
        <button type="button" className="cp-link" onClick={onSkip}>Skip, use home Wi-Fi only ›</button>
      </div>

      <Tip>Either way, your photos and files stay on this computer. The address only helps your phone find it. You can switch later.</Tip>
    </div>
  )
}

/* ---------------------------------------------------------- 2a · free name */
function FreeStep({ info, error, onBack, onGo }: {
  info: FreeInfo; error: string; onBack: () => void; onGo: (name: string) => void
}) {
  const [name, setName] = useState('')
  const [check, setCheck] = useState<{ ok: boolean; reason: string; for: string } | null>(null)
  const v = name.trim().toLowerCase()
  const local = nameProblem(v)

  useEffect(() => {
    setCheck(null)
    if (!v || local) return
    const t = setTimeout(() => {
      api<{ ok: boolean; reason: string }>(`/api/hosting/free/check?name=${encodeURIComponent(v)}`)
        .then((r) => setCheck({ ok: r.ok, reason: r.reason, for: v }))
        .catch((e) => setCheck({ ok: false, reason: errorMessage(e, 'Could not check that name'), for: v }))
    }, 450)
    return () => clearTimeout(t)
  }, [v, local])

  const ok = check?.for === v && check.ok
  return (
    <div className="cp-body">
      <button type="button" className="cp-back" onClick={onBack}>‹ Both choices</button>
      <div className="fa-card on">
        <div className="fa-head">
          <span className="fa-tile blue"><Globe /></span>
          <div className="fa-ttl"><b>Free {appName()} address</b><span>Ready in about a minute. Nothing to buy.</span></div>
        </div>
        <label htmlFor="cp-name" className="fa-lbl">Pick a name</label>
        <div className="fa-input">
          <input id="cp-name" value={name} placeholder="yourname" maxLength={30} autoFocus
            autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
            onChange={(e) => setName(e.target.value.toLowerCase().replace(/\s+/g, '-'))}
            onKeyDown={(e) => { if (e.key === 'Enter' && ok) onGo(v) }} />
          <span>.{info.domain}</span>
        </div>
        <div className="fa-status" aria-live="polite">
          {local ? <span className="fa-pill bad">{local}</span>
            : !v ? null
            : check?.for !== v ? <span className="fa-pill">Checking…</span>
            : check.ok ? <span className="fa-pill ok">✓ {v}.{info.domain} is free</span>
            : <span className="fa-pill bad">{check.reason}</span>}
        </div>
        <button type="button" className="fa-go" disabled={!ok} onClick={() => onGo(v)}>Get this address</button>
        <div className="fa-chips">
          <span className="green">₹0 · Free</span>
          <span className="violet">Files stay home</span>
          <span className="sky">Always https</span>
        </div>
      </div>
      {error && <p className="cp-error" role="alert">{error}</p>}
      <Tip>Letters, numbers and hyphens. You can change the name later.</Tip>
    </div>
  )
}

/* -------------------------------------------------------- 2b · own domain */
/** Cloudflare's own "Register domains" page; `:account` is filled in by
 *  Cloudflare for whoever is signed in. Checked in their guide, 23 Dec 2026. */
const CF_BUY = 'https://dash.cloudflare.com/?to=/:account/registrar/register'

function OwnStep({ host, token, error, onChange, onBack, onGo }: {
  host: string; token: string; error: string
  onChange: (p: { host?: string; token?: string }) => void
  onBack: () => void; onGo: () => void
}) {
  const [how, setHow] = useState<'' | 'ns' | 'token'>('')
  const h = cleanHost(host)
  const valid = HOST.test(h)
  const flip = (k: 'ns' | 'token') => setHow((c) => (c === k ? '' : k))
  return (
    <div className="cp-body">
      <button type="button" className="cp-back violet" onClick={onBack}>‹ Back</button>
      <div className="fa-head">
        <span className="fa-tile violet"><House /></span>
        <div className="fa-ttl"><b>My own domain</b><span>Your photos at an address like photos.yourname.com.</span></div>
      </div>
      <div className="fa-chips">
        <span className="violet">A domain you own</span>
        <span className="sky">Free Cloudflare account</span>
        <span className="green">About 15 minutes</span>
      </div>

      {/* A domain bought inside Cloudflare always uses Cloudflare's nameservers,
          so it is already added and already pointed: steps 1 and 2 are done. */}
      <div className="cp-buy">
        <span className="cp-buy-ic" aria-hidden="true">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M3.5 12.5V5a1.5 1.5 0 0 1 1.5-1.5h7.5l8 8-9 9z" /><circle cx="8" cy="8" r="1.4" />
          </svg>
        </span>
        <div>
          <b>No domain yet? Buy one in Cloudflare</b>
          <span>Then steps 1 and 2 are already done for you.</span>
        </div>
        <a className="cp-buy-btn" href={CF_BUY} target="_blank" rel="noreferrer">Buy a domain ↗</a>
      </div>

      <ol className="cp-list">
        <li>
          <span className="cp-n">1</span>
          <div className="cp-st"><b>Add your domain to Cloudflare</b><span>Pick the free plan.</span></div>
          <a className="cp-mini" href="https://dash.cloudflare.com" target="_blank" rel="noreferrer">Open Cloudflare ↗</a>
        </li>
        <li>
          <span className="cp-n">2</span>
          <div className="cp-st">
            <b>Point your domain at Cloudflare</b>
            <span>Change its nameservers where you bought it.</span>
            {how === 'ns' && (
              <p className="cp-help">
                Sign in where you bought the domain (GoDaddy, Namecheap, BigRock and so on), find
                <b> Nameservers</b>, and replace what is there with the two Cloudflare showed you.
                It takes from five minutes to a day. Cloudflare emails you when it is ready.
              </p>
            )}
          </div>
          <button type="button" className="cp-mini" aria-expanded={how === 'ns'} onClick={() => flip('ns')}>
            {how === 'ns' ? 'Hide' : 'Show me how'}
          </button>
        </li>
        <li>
          <span className="cp-n">3</span>
          <div className="cp-st">
            <label htmlFor="cp-dom">Your address</label>
            <input id="cp-dom" className="cp-field" value={host} placeholder="photos.yourname.com"
              autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
              onChange={(e) => onChange({ host: e.target.value })} />
            {host.trim() && !valid && (
              <span className="cp-bad">Write it like photos.yourname.com, with no https and no slashes.</span>
            )}
          </div>
        </li>
        <li>
          <span className="cp-n">4</span>
          <div className="cp-st">
            <div className="cp-st-row">
              <label htmlFor="cp-tok">Cloudflare token</label>
              <button type="button" className="cp-link sm" aria-expanded={how === 'token'} onClick={() => flip('token')}>
                Where do I get it?
              </button>
            </div>
            <input id="cp-tok" className="cp-field" type="password" value={token} placeholder="Paste the token here"
              autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
              onChange={(e) => onChange({ token: e.target.value })}
              onKeyDown={(e) => { if (e.key === 'Enter' && valid && token.trim()) onGo() }} />
            {how === 'token' && (
              <div className="cp-help">
                In Cloudflare: <b>My Profile → API Tokens → Create Token → Create Custom Token</b>.
                Give it these two permissions:
                <ul><li>Zone → DNS → Edit</li><li>Account → Cloudflare Tunnel → Edit</li></ul>
                Copy the token when Cloudflare shows it. It is shown only once.
              </div>
            )}
          </div>
        </li>
      </ol>

      {error && <p className="cp-error" role="alert">{error}</p>}
      <button type="button" className="cp-btn violet big" disabled={!valid || !token.trim()} onClick={onGo}>
        Set it up for me
      </button>
      <p className="cp-note"><Lock /><span>The token is used once and never saved. {appName()} makes the connection and the address record for you.</span></p>
    </div>
  )
}

/* -------------------------------------------------------- 3 · setting up */
function SetupStep({ s, onRetry, onContinue }: { s: Setup; onRetry: () => void; onContinue: () => void }) {
  const labels = [
    s.own ? 'Address added in Cloudflare' : 'Name reserved',
    'Secure https certificate',
    'Connecting this computer',
    'Checking it opens from outside',
  ]
  const word: Record<Mark, string> = { wait: '', work: 'Working…', done: 'Done', fail: 'Not yet' }
  const pct = Math.round(s.marks.reduce((n, m) => n + (m === 'done' ? 1 : m === 'work' ? 0.5 : 0), 0) / 4 * 100)
  const retrying = s.marks[3] === 'work'
  return (
    <div className="cp-body">
      <div className="fa-head">
        <span className={`fa-tile ${s.own ? 'violet' : 'blue'}`}>{s.own ? <House /> : <Globe />}</span>
        <div className="fa-ttl">
          <b className="cp-big">Setting up {s.host}</b>
          <span>Usually about a minute. It carries on if you close this.</span>
        </div>
      </div>
      <div className="cp-bar" role="progressbar" aria-label="Setting up" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
        <div style={{ width: `${pct}%` }} />
      </div>
      <ul className="cp-checks">
        {labels.map((l, i) => (
          <li key={l} data-s={s.marks[i]}>
            <span className="cp-dot" aria-hidden="true">{s.marks[i] === 'done' ? <Tick s={13} /> : s.marks[i] === 'fail' ? '!' : null}</span>
            <span>{l}</span>
            {word[s.marks[i]] && <em>{word[s.marks[i]]}</em>}
          </li>
        ))}
      </ul>
      {s.problem && !retrying && (
        <div className="cp-problem" role="alert">
          <p><b>It does not open from outside yet.</b> {s.problem} A new address can take a few minutes to start answering.</p>
          <div className="cp-two">
            <button type="button" className="cp-btn soft" onClick={onRetry}>Try again</button>
            <button type="button" className="cp-btn" onClick={onContinue}>Continue anyway</button>
          </div>
        </div>
      )}
    </div>
  )
}

/* ------------------------------------------------------ 4 · scan the code */

/** What the QR code holds: the one-time code, and where the phone will find
 *  this computer (on home Wi-Fi, and at the web address when there is one). */
export const pairPayload = (code: string, addr: { lan: string; public: string }) => JSON.stringify({
  sn: 1, c: code,
  ...(addr.lan ? { l: addr.lan } : {}),
  ...(addr.public ? { p: addr.public } : {}),
})

/** A one-time sign-in code for the phone, kept good while a screen shows it.
 *
 *  Makes a code once `on` is true (there is somewhere for a phone to reach),
 *  asks every two seconds whether a phone has used it, and at expiry makes the
 *  next one by itself up to AUTO_RENEW times; after that `tired` is true and
 *  the screen offers a button. `onConnected` is told once, with the name the
 *  phone gave. Shared by this window and the welcome screen's phone card. */
export function usePairCode(on: boolean, onConnected: (device: string) => void) {
  const [pair, setPair] = useState<{ code: string; id: string; until: number } | null>(null)
  const [err, setErr] = useState('')
  const [now, setNow] = useState(() => Date.now())
  const [auto, setAuto] = useState(0)
  const renewing = useRef(false)
  const finished = useRef(false)

  const fresh = useCallback(async () => {
    setErr('')
    try {
      const r = await api<{ code: string; id: string; expires_in: number }>('/api/auth/pair', { method: 'POST' })
      setPair({ code: r.code, id: r.id, until: Date.now() + r.expires_in * 1000 })
      setNow(Date.now())
    } catch (e) {
      setPair(null)
      setErr(errorMessage(e, 'Could not make a code'))
    }
  }, [])

  /** Has the phone used this code? Only ever reports a connection once. */
  const used = useCallback(async (id: string) => {
    if (finished.current) return true
    try {
      const r = await api<{ state: string; device?: string }>('/api/auth/pair/status', { method: 'POST', body: { id } })
      if (r.state === 'connected' && !finished.current) {
        finished.current = true
        onConnected(r.device || '')
        return true
      }
    } catch { /* a blip: ask again on the next tick */ }
    return finished.current
  }, [onConnected])

  useEffect(() => { if (on) fresh() }, [on, fresh])
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [])

  const left = pair ? Math.max(0, Math.ceil((pair.until - now) / 1000)) : 0
  const expired = !!pair && left === 0

  // Ask every two seconds while the code is good.
  useEffect(() => {
    if (!pair || expired) return
    const t = setInterval(() => { used(pair.id) }, 2000)
    return () => clearInterval(t)
  }, [pair, expired, used])

  // At expiry: one last look (a phone may have used it in its final second),
  // then a fresh code by itself, up to AUTO_RENEW times.
  useEffect(() => {
    if (!expired || !pair || renewing.current) return
    renewing.current = true
    const old = pair.id
    ;(async () => {
      if (await used(old)) return
      if (auto < AUTO_RENEW) { setAuto((n) => n + 1); await fresh() }
    })().finally(() => { renewing.current = false })
  }, [expired, pair, auto, used, fresh])

  return {
    pair, err, left,
    /** Expired, and no more are made without being asked. */
    tired: expired && auto >= AUTO_RENEW,
    newCode: () => { setAuto(0); fresh() },
  }
}

function PairStep({ addr, manage, onConnected, onAddress }: {
  addr: Addresses; manage: boolean
  onConnected: (device: string) => void
  onAddress: () => void
}) {
  const toast = useToast()
  const [noApp, setNoApp] = useState(false)
  const [lan, setLan] = useState<LanState | null>(null)
  const [allowing, setAllowing] = useState(false)
  const reachable = !!(addr.lan || addr.public)
  const { pair, err, left, tired, newCode } = usePairCode(reachable, onConnected)

  useEffect(() => {
    if (!manage || !addr.lan) return
    api<LanState>('/api/hosting/local-network').then(setLan).catch(() => setLan(null))
  }, [manage, addr.lan])

  async function allowLan() {
    if (!lan) return
    setAllowing(true)
    try {
      if (!lan.rule) await api('/api/hosting/local-network', { method: 'POST' })
      else if (!lan.private_network) await api('/api/hosting/local-network/private', { method: 'POST' })
      const next = await api<LanState>('/api/hosting/local-network')
      setLan(next)
      toast(next.allowed ? 'Phones on your Wi-Fi can reach this computer now' : 'One more step for Wi-Fi')
    } catch (e) { toast(errorMessage(e, 'Windows would not allow it')) }
    finally { setAllowing(false) }
  }

  if (!reachable) {
    return (
      <div className="cp-body">
        <p className="cp-error">
          This computer is not on a network your phone can reach. Connect it to Wi-Fi
          {manage ? ', or set up a web address' : ''}, then open this again.
        </p>
        {manage && <button type="button" className="cp-btn big" onClick={onAddress}>Set up a web address</button>}
      </div>
    )
  }

  const payload = pair ? pairPayload(pair.code, addr) : ''
  const lanBlocked = !!lan && lan.platform === 'windows' && !lan.allowed
  const net = lan?.networks?.[0]?.name || 'This Wi-Fi'
  const mm = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`

  return (
    <div className="cp-body">
      <div className="cp-qr-wrap">
        <div className={`cp-qr${!pair || tired ? ' dim' : ''}`}>
          {payload
            ? <Qr text={payload} size={176} label="QR code that signs your phone in" />
            : <div className="cp-qr-blank" />}
        </div>
        <div className="cp-how">
          <h3>Scan this with your phone</h3>
          <ol>
            <li><i>1</i><span>Open {appName()} on your phone.<br />
              <button type="button" className="cp-link sm" aria-expanded={noApp} onClick={() => setNoApp((v) => !v)}>No app yet?</button>
              {noApp && <small className="cp-noapp">Android: the download link is in your {appName()} email. iPhone: it installs through TestFlight.</small>}
            </span></li>
            <li><i>2</i><span>Tap <b>Scan QR code</b>.</span></li>
            <li><i>3</i><span>Point the camera here.</span></li>
          </ol>
          <div className="cp-timer" aria-live="polite">
            {err ? <span className="cp-bad">{err} </span>
              : !pair ? 'Making a code… '
              : tired ? 'This code has expired · '
              : `Works once · ${mm} left · `}
            <button type="button" className="cp-link sm" onClick={newCode}>New code</button>
          </div>
        </div>
      </div>

      <div className="cp-rows">
        {addr.lan && (
          <div className="cp-rowi">
            <span className="fa-tile sm amber"><House s={18} /></span>
            <div>
              <b>At home, on Wi-Fi{addr.wifi ? ` · “${addr.wifi}”` : ''}</b>
              <span>{lanBlocked
                ? (lan!.rule ? `${net} is set to Public, so Windows hides this computer. Change it only on your own home or office Wi-Fi.`
                             : 'Windows Firewall is blocking phones on this Wi-Fi.')
                : bare(addr.lan)}</span>
            </div>
            {lanBlocked
              ? <button type="button" className="cp-pill-btn" disabled={allowing} onClick={allowLan}>
                  {allowing ? 'Asking…' : lan!.rule ? 'Home Wi-Fi' : 'Allow'}
                </button>
              : <span className="cp-pill amber">In the code</span>}
          </div>
        )}
        <div className="cp-rowi">
          <span className="fa-tile sm blue"><Globe s={18} /></span>
          <div>
            <b>Anywhere else</b>
            <span>{addr.public ? bare(addr.public) : 'No web address. Your phone works on home Wi-Fi only.'}</span>
          </div>
          {addr.public
            ? <span className="cp-pill blue">In the code</span>
            : manage && <button type="button" className="cp-pill-btn" onClick={onAddress}>Set up</button>}
        </div>
      </div>

      <div className="cp-wait">
        <i aria-hidden="true" />
        <b>Waiting for your phone…</b>
        <span>Turns green when it’s in</span>
      </div>

      <p className="cp-safe"><Lock /><span>Anyone who scans this is signed in as you. Show it only to your own phone.</span></p>
    </div>
  )
}

/* -------------------------------------------------------- 5 · connected */
function Connected({ device, publicHost, manage, onAnother, onClose, onKeepRunning }: {
  device: string; publicHost: string; manage: boolean
  onAnother: () => void; onClose: () => void; onKeepRunning?: () => void
}) {
  const [needKeep, setNeedKeep] = useState(false)
  useEffect(() => {
    if (!manage) return
    api<AlwaysOnLite>('/api/hosting/always-on')
      .then((a) => setNeedKeep(!a.startup?.enabled || (!!a.awake?.supported && !a.awake?.enabled)))
      .catch(() => setNeedKeep(false))
  }, [manage])
  return (
    <div className="cp-body">
      <div className="cp-card">
        <span className="fa-tile green"><PhoneIcon /></span>
        <div className="fa-ttl">
          <b>{device || 'Phone'}</b>
          <span>{publicHost
            ? `Uses home Wi-Fi, and ${publicHost} when you’re out.`
            : 'Uses home Wi-Fi. Add a web address to reach it when you’re out.'}</span>
        </div>
      </div>
      <div className="cp-two">
        <button type="button" className="cp-btn soft big" onClick={onAnother}>Connect another phone</button>
        <button type="button" className="cp-btn big" onClick={onClose} autoFocus>Done</button>
      </div>
      {needKeep && (
        <Tip>
          Turn on <b>Keep it running</b> so your phone can reach this computer even when {appName()} is closed.{' '}
          {onKeepRunning && <button type="button" className="cp-link amber" onClick={onKeepRunning}>Keep it running ›</button>}
        </Tip>
      )}
    </div>
  )
}
