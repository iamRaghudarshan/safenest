import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { api, errorMessage } from '../api'
import { useAuth } from '../auth'
import { useNav } from '../nav'
import { useToast } from '../toast'
import { appName } from '../branding'
import { fmtDate } from '../format'
import type { WelcomeState } from '../types'
import ConnectPhone, { pairPayload, usePairCode } from './ConnectPhone'
import { Qr, useFreeName } from './FreeAddress'
import { ExportBundle } from './Profile'

/** The welcome screen (E7; canvas board "Welcome screen after first sign-in",
 *  picked 24 Dec 2026).
 *
 *  The first thing a new owner sees: three cards for the three things that
 *  finish a copy. A web address, the phone, a spare copy. The launcher opens
 *  it once, on the run that made the account (runner.first_url adds
 *  `open=welcome`); after that it is reached from Profile, which shows a
 *  "Finish setting up" entry until the steps are done.
 *
 *  It keeps no list of its own. Whether a step is done comes from the server
 *  (GET /api/welcome, read from records the app already keeps), and every
 *  card does its work with a tool the app already has:
 *    1. the free-name box (useFreeName) or the own-domain guide in ConnectPhone
 *    2. the one-time sign-in QR code (usePairCode), the same one Profile shows
 *    3. the copy tool from Profile > Storage (ExportBundle), under a plain name
 *
 *  The address comes first because the phone's QR code carries it: a phone
 *  connected before there is an address works on home Wi-Fi only. So the
 *  second card stays locked until the first is done or skipped.
 *
 *  Whole-window on purpose (App.tsx): no menu, nothing else to look at. */

type Addresses = { lan: string; wifi: string; public: string }
const NO_ADDR: Addresses = { lan: '', wifi: '', public: '' }
const HOST = /^([a-z0-9-]+\.)+[a-z]{2,}$/
const cleanHost = (v: string) => v.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '').toLowerCase()
const bare = (u: string) => u.replace(/^https?:\/\//, '').replace(/\/+$/, '')

type Sheet = null | { kind: 'own'; host: string } | { kind: 'phone' } | { kind: 'spare' }
type Tone = 'blue' | 'violet' | 'amber'

/* ------------------------------------------------------------------ icons */
const Svg = ({ s, w = 2.2, children }: { s: number; w?: number; children: ReactNode }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={w}
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{children}</svg>
)
const Tick = ({ s = 13, w = 3.2 }: { s?: number; w?: number }) => <Svg s={s} w={w}><path d="M5 12.5l4.5 4.5L19 7.5" /></Svg>
const HomeIcon = () => <Svg s={26} w={2}><path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z" /></Svg>
const GlobeIcon = () => <Svg s={20}><circle cx="12" cy="12" r="9" /><path d="M3 12h18" /><path d="M12 3c2.7 2.9 2.7 15.1 0 18" /><path d="M12 3c-2.7 2.9-2.7 15.1 0 18" /></Svg>
const PhoneIcon = () => <Svg s={20}><rect x="7" y="2.5" width="10" height="19" rx="2.5" /><path d="M11 18.5h2" /></Svg>
const CopyIcon = () => <Svg s={20}><rect x="8" y="8" width="12" height="12" rx="2.5" /><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2" /></Svg>
const LockIcon = () => <Svg s={22}><rect x="4.5" y="10.5" width="15" height="10" rx="2.2" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /></Svg>
const ShieldIcon = () => <Svg s={18}><path d="M12 3l7 3v5c0 4.6-3 8.3-7 10-4-1.7-7-5.4-7-10V6z" /></Svg>

/* ------------------------------------------------------------- the screen */
export default function Welcome() {
  const { user, can } = useAuth()
  const { go } = useNav()
  const [s, setS] = useState<WelcomeState | null>(null)
  const [addr, setAddr] = useState<Addresses>(NO_ADDR)
  const [failed, setFailed] = useState(false)
  /** "Home Wi-Fi only", for this visit. Nothing is saved: a phone that then
   *  connects settles the question for good (the server reads it that way). */
  const [skip, setSkip] = useState(false)
  const [sheet, setSheet] = useState<Sheet>(null)
  /** Bumped when a sheet closes, so the cards ask again what they asked at first. */
  const [round, setRound] = useState(0)
  const alive = useRef(true)
  useEffect(() => { alive.current = true; return () => { alive.current = false } }, [])

  const load = useCallback(async () => {
    try {
      const [w, a] = await Promise.all([
        api<WelcomeState>('/api/welcome'),
        api<Partial<Addresses>>('/api/hosting/addresses').catch(() => ({} as Partial<Addresses>)),
      ])
      if (!alive.current) return
      setS(w)
      setAddr({ lan: a.lan || '', wifi: a.wifi || '', public: a.public || '' })
      setFailed(false)
    } catch { if (alive.current) setFailed(true) }
  }, [])
  useEffect(() => { load() }, [load])
  // An address on its way (asked for on the first start): look again until
  // it has arrived or the copy has stopped waiting for it.
  const coming = !!s && !s.address.done && !!s.address.pending
  useEffect(() => {
    if (!coming) return
    const t = window.setInterval(load, 3000)
    return () => window.clearInterval(t)
  }, [coming, load])

  // The steps are the owner's to do. Anyone else has nothing to do here.
  useEffect(() => { if (s && !s.mine) go('home') }, [s, go])

  const closeSheet = () => { setSheet(null); setRound((n) => n + 1); load() }

  if (failed && !s) {
    return (
      <main className="wl">
        <div className="wl-in">
          <header className="wl-head">
            <span className="wl-logo"><HomeIcon /></span>
            <div className="wl-hello"><h1>Welcome</h1><p>This page could not be loaded.</p></div>
          </header>
          <div className="wl-fail">
            <p>Check that {appName()} is running on your computer, then try again.</p>
            <div className="wl-fail-row">
              <button type="button" className="wl-btn" onClick={load}>Try again</button>
              <button type="button" className="wl-btn line" onClick={() => go('home')}>Go to Home</button>
            </div>
          </div>
        </div>
      </main>
    )
  }
  if (!s || !s.mine) {
    return <main className="wl"><div className="wl-in"><p className="wl-loading">Getting ready…</p></div></main>
  }

  const first = s.name || (user?.name || '').trim().split(' ')[0]
  const addrDone = s.address.done
  const phoneDone = s.phone.done
  const spareDone = s.spare.done
  // A connected phone settles the address either way: it carries the address,
  // or its owner chose home Wi-Fi only.
  const addrSettled = addrDone || skip || phoneDone
  const allDone = s.all_done
  const active = !addrSettled ? 0 : !phoneDone ? 1 : !spareDone ? 2 : -1
  const left = [!addrSettled, !phoneDone, !spareDone].filter(Boolean).length
  // "This computer" only when that is where the page is open.
  const here = ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname)
  const pills = [
    { label: 'Address', done: addrDone },
    { label: 'Phone', done: phoneDone },
    { label: 'Spare copy', done: spareDone },
  ]

  return (
    <main className="wl">
      <div className="wl-in">
        <header className={`wl-head${allDone ? ' done' : ''}`}>
          <span className="wl-logo"><HomeIcon /></span>
          <div className="wl-hello">
            {allDone ? (
              <>
                <h1>{first ? `You are all set, ${first}` : 'You are all set'}</h1>
                <p>Everything is ready. Enjoy your photos and files.</p>
              </>
            ) : (
              <>
                <h1>{first ? `Welcome, ${first}` : 'Welcome'}</h1>
                <p>{appName()} is running on {here ? 'this' : 'your'} computer.{' '}
                  {left >= 3 ? 'Three small steps finish it.'
                    : left === 2 ? 'Two small steps are left.' : 'One small step is left.'}</p>
              </>
            )}
          </div>
          <ol className="wl-pills" aria-label="Steps">
            {pills.map((p, i) => (
              <li key={p.label} className={p.done ? 'done' : i === active ? 'on' : ''}
                aria-current={i === active ? 'step' : undefined}>
                <i>{p.done ? <Tick s={13} w={3.4} /> : i + 1}</i>
                <span>{p.label}{p.done && <span className="wl-sr"> (done)</span>}</span>
              </li>
            ))}
          </ol>
          {allDone
            ? <button type="button" className="wl-later" onClick={() => go(can('gallery') ? 'gallery' : 'home')}>Open my photos</button>
            : <button type="button" className="wl-later" onClick={() => go('home')}>Do this later</button>}
        </header>

        <div className="wl-cards">
          <AddressCard s={s} onChanged={load} onOwn={(host) => setSheet({ kind: 'own', host })} />
          <PhoneCard key={`p${round}`} s={s} addr={addr} settled={addrSettled}
            onSkip={() => setSkip(true)} onChanged={load}
            onGuide={() => setSheet({ kind: 'phone' })}
            onKeepRunning={() => { sessionStorage.setItem('profile.group', 'devices'); go('profile') }} />
          <SpareCard s={s} round={round} onChanged={load} onMake={() => setSheet({ kind: 'spare' })} />
        </div>

        <p className="wl-foot">
          {allDone
            ? 'All three are done, so Profile no longer shows the reminder.'
            : 'You can open this again from Profile at any time. It stops showing once all three are done.'}
        </p>
      </div>

      {sheet?.kind === 'own' && <ConnectPhone ownHost={sheet.host} onClose={closeSheet} />}
      {sheet?.kind === 'phone' && <ConnectPhone toCode onClose={closeSheet} />}
      {sheet?.kind === 'spare' && (
        <ExportBundle scope={user?.can_admin ? 'all' : 'mine'} spare={{ platform: s.platform }}
          onClose={closeSheet} />
      )}
    </main>
  )
}

/* ---------------------------------------------------------- a card's frame */
function Card({ n, title, tag, tone, done, icon, children }: {
  n: number; title: string; tag: string; tone: Tone; done: boolean
  icon: ReactNode; children: ReactNode
}) {
  return (
    <section className={`wl-card ${done ? 'done' : tone}`} aria-labelledby={`wl-t${n}`}>
      <div className="wl-band">
        <span className="wl-tile">{icon}</span>
        <div className="wl-ttl">
          <span>STEP {n}</span>
          <h2 id={`wl-t${n}`}>{title}</h2>
        </div>
        <span className="wl-tag">{done && <Tick s={12} w={3.4} />}<span>{done ? 'Done' : tag}</span></span>
      </div>
      <div className="wl-body">{children}</div>
    </section>
  )
}

const Num = ({ n, children }: { n: number; children: ReactNode }) => (
  <div className="wl-line"><i>{n}</i><span>{children}</span></div>
)

const OkBox = ({ title, main, children }: { title: string; main: ReactNode; children: ReactNode }) => (
  <div className="wl-ok">
    <span className="wl-ok-t"><Tick s={14} /><span>{title}</span></span>
    <b>{main}</b>
    <span>{children}</span>
  </div>
)

/* ------------------------------------------------------ 1 · web address */
function AddressCard({ s, onChanged, onOwn }: {
  s: WelcomeState
  onChanged: () => Promise<void>
  onOwn: (host: string) => void
}) {
  const toast = useToast()
  const [mode, setMode] = useState<'free' | 'own'>('free')
  const [domain, setDomain] = useState('')
  const [copied, setCopied] = useState(false)
  const frame = { n: 1, title: 'Your web address', tag: '1 min', tone: 'blue' as Tone, icon: <GlobeIcon /> }

  if (s.address.done) {
    const copy = () => {
      const done = () => { setCopied(true); window.setTimeout(() => setCopied(false), 1600) }
      // The clipboard needs https or this computer itself; on a plain Wi-Fi
      // address it is not there, and the address is shown to copy by hand.
      if (navigator.clipboard) navigator.clipboard.writeText(s.address.url).then(done).catch(() => toast(s.address.url))
      else toast(s.address.url)
    }
    return (
      <Card {...frame} done>
        <p className="wl-lead">Your photos and files now open from anywhere.</p>
        <OkBox title="Your address is ready" main={s.address.host}>
          {s.address.url.startsWith('https://') ? 'Always https. ' : ''}Works on any phone or computer.
        </OkBox>
        <span className="wl-grow" />
        <button type="button" className="wl-btn line" onClick={copy}>{copied ? 'Copied' : 'Copy the address'}</button>
      </Card>
    )
  }

  if (s.address.pending) {
    return (
      <Card {...frame} done={false}>
        <p className="wl-lead">{s.address.coming
          ? 'A web address was kept for you. It is being set up now.'
          : 'Checking whether a web address was kept for you…'}</p>
        {s.address.coming && (
          <div className="wl-note sky" role="status" aria-live="polite">
            Getting <b>{s.address.coming}</b> ready. The first time takes about a minute.
          </div>
        )}
      </Card>
    )
  }

  // A copy that cannot have a free address goes straight to "my own domain".
  if (mode === 'own' || !s.free.available) {
    const host = cleanHost(domain)
    const wrong = !!domain.trim() && !HOST.test(host)
    return (
      <Card {...frame} done={false}>
        <p className="wl-lead">Use a name you own, like photos.yourname.com.</p>
        <div className="wl-group">
          <label htmlFor="wl-domain" className="wl-lbl">Your domain</label>
          <div className="wl-field">
            <input id="wl-domain" value={domain} placeholder="photos.yourname.com"
              autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
              onChange={(e) => setDomain(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !wrong) onOwn(host) }} />
          </div>
          {wrong && <span className="wl-pill bad">Write it like photos.yourname.com, with no https and no slashes.</span>}
        </div>
        <div className="wl-note sky">You need a domain and a free Cloudflare account. We show you every step.</div>
        <span className="wl-grow" />
        <div className="wl-btns">
          <button type="button" className="wl-btn" disabled={wrong} onClick={() => onOwn(host)}>Set up my domain</button>
          {s.free.available && (
            <button type="button" className="wl-btn line" onClick={() => setMode('free')}>Back to the free address</button>
          )}
        </div>
      </Card>
    )
  }

  return (
    <Card {...frame} done={false}>
      <FreeForm domain={s.free.domain} onClaimed={onChanged} onOwn={() => setMode('own')} />
    </Card>
  )
}

/** The free <name>.<domain> address: a name box, whether the name is free,
 *  and one button. Its own component because it asks the supplier for names
 *  the moment it appears, and so must not exist where no free address is. */
function FreeForm({ domain, onClaimed, onOwn }: {
  domain: string; onClaimed: () => Promise<void>; onOwn: () => void
}) {
  const f = useFreeName()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function claim() {
    if (!f.free || busy) return
    setBusy(true); setError('')
    try {
      await api('/api/hosting/free', { method: 'POST', body: { name: f.v } })
      await onClaimed()
    } catch (e) {
      setError(errorMessage(e, 'Could not set that address up'))
    } finally { setBusy(false) }
  }

  const status = f.local ? <span className="wl-pill bad">{f.local}</span>
    : !f.v ? (f.finding ? <span className="wl-pill">Finding a free name for you…</span> : null)
    : f.check?.for !== f.v ? <span className="wl-pill">Checking…</span>
    : f.check.ok ? <span className="wl-pill ok"><Tick /><span>This name is free</span></span>
    : <span className="wl-pill bad">{f.likeIt
      ? f.check.reason.replace(/Try another name\.?$/, 'Try one of these.') : f.check.reason}</span>

  return (
    <>
      <p className="wl-lead">Open your photos and files from anywhere, on any phone or computer.</p>
      <div className="wl-group">
        <label htmlFor="wl-name" className="wl-lbl">Type any name you like</label>
        <div className="wl-field">
          <input id="wl-name" value={f.name} placeholder="yourname" maxLength={30} disabled={busy}
            autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
            onChange={(e) => f.type(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') claim() }} />
          <span>.{domain}</span>
        </div>
        <div className="wl-status" aria-live="polite">{status}</div>
      </div>
      {f.alts.length > 0 && (
        <div className="wl-group">
          <span className="wl-sub">{f.likeIt ? 'Free names like it:' : 'Or pick one of these:'}</span>
          <div className="wl-alts">
            {f.alts.map((n) => (
              <button key={n} type="button" disabled={busy} onClick={() => f.pick(n)}>{n}</button>
            ))}
          </div>
        </div>
      )}
      <div className="wl-chips">
        <span className="green">₹0 · Free</span>
        <span className="violet">Files stay home</span>
        <span className="sky">Always https</span>
      </div>
      <span className="wl-grow" />
      {error && <p className="wl-error" role="alert">{error}</p>}
      {busy && <p className="wl-busy" role="status">This takes about a minute. Keep this page open.</p>}
      <div className="wl-btns">
        <button type="button" className="wl-btn" disabled={!f.free || busy} onClick={claim}>
          {busy ? 'Setting up your address…' : 'Use this address'}
        </button>
        <button type="button" className="wl-btn line" disabled={busy} onClick={onOwn}>Use my own domain instead</button>
      </div>
    </>
  )
}

/* -------------------------------------------------- 2 · connect your phone */
function PhoneCard({ s, addr, settled, onSkip, onChanged, onGuide, onKeepRunning }: {
  s: WelcomeState; addr: Addresses
  /** The address is chosen or skipped, so the QR code may show. */
  settled: boolean
  onSkip: () => void
  onChanged: () => Promise<void>
  /** Open the full "Connect your phone" window. */
  onGuide: () => void
  onKeepRunning: () => void
}) {
  const [another, setAnother] = useState(false)
  const [needKeep, setNeedKeep] = useState(false)
  const done = s.phone.done && !another
  const frame = { n: 2, title: 'Connect your phone', tag: '2 min', tone: 'violet' as Tone, icon: <PhoneIcon /> }

  // A phone can only reach this computer while it is running. Say so once a
  // phone is in, if the two switches that keep it running are not both on.
  useEffect(() => {
    if (!s.phone.done) return
    let live = true
    api<{ startup?: { enabled?: boolean }; awake?: { supported?: boolean; enabled?: boolean } }>('/api/hosting/always-on')
      .then((a) => { if (live) setNeedKeep(!a.startup?.enabled || (!!a.awake?.supported && !a.awake?.enabled)) })
      .catch(() => { /* not this account's to change: say nothing */ })
    return () => { live = false }
  }, [s.phone.done])

  const onConnected = useCallback(() => { onChanged().then(() => setAnother(false)) }, [onChanged])

  if (done) {
    const more = s.phone.count - 1
    return (
      <Card {...frame} done>
        <p className="wl-lead">Your phone now saves its photos to this computer by itself.</p>
        <OkBox title="Phone connected" main={<>
          {s.phone.device || 'Your phone'}
          {more > 0 && <small> and {more} more</small>}
        </>}>
          {s.address.done
            ? 'New photos arrive here by themselves, at home and away.'
            : 'New photos arrive here by themselves, on your home Wi-Fi.'}
        </OkBox>
        {needKeep && (
          <div className="wl-note amber">
            Turn on <b>Keep it running</b>, so your phone reaches this computer even when {appName()} is closed.{' '}
            <button type="button" className="wl-link" onClick={onKeepRunning}>Keep it running ›</button>
          </div>
        )}
        <span className="wl-grow" />
        <button type="button" className="wl-btn line" onClick={() => setAnother(true)}>Connect another phone</button>
      </Card>
    )
  }

  const steps = <PhoneSteps />
  if (!settled) {
    return (
      <Card {...frame} done={false}>
        <p className="wl-lead">Your phone then saves its photos to this computer by itself.</p>
        <div className="wl-locked">
          <span className="wl-locked-ic"><LockIcon /></span>
          <b>Your QR code appears here</b>
          <span>Choose your web address first (step 1), so your phone also works away from home.</span>
        </div>
        {steps}
        <span className="wl-grow" />
        <button type="button" className="wl-btn line" onClick={onSkip}>Skip the address, use home Wi-Fi only</button>
      </Card>
    )
  }

  return (
    <Card {...frame} done={false}>
      <p className="wl-lead">Your phone then saves its photos to this computer by itself.</p>
      <PhoneCode addr={addr} steps={steps} onConnected={onConnected} onGuide={onGuide} />
      {another && <button type="button" className="wl-btn line" onClick={() => setAnother(false)}>Not now</button>}
    </Card>
  )
}

function PhoneSteps() {
  const [noApp, setNoApp] = useState(false)
  return (
    <div className="wl-lines">
      <Num n={1}>
        Install the {appName()} app on your phone.{' '}
        <button type="button" className="wl-link" aria-expanded={noApp} onClick={() => setNoApp((v) => !v)}>No app yet?</button>
        {noApp && (
          <small className="wl-help">Android: the download link is in your {appName()} email. iPhone: it installs through TestFlight.</small>
        )}
      </Num>
      <Num n={2}>Tap <b>Scan QR code</b> and point it here.</Num>
    </div>
  )
}

/** The live QR code. Mounted only while it is wanted, because a code that
 *  signs a phone in should not be made, or kept fresh, behind a locked card. */
function PhoneCode({ addr, steps, onConnected, onGuide }: {
  addr: Addresses; steps: ReactNode
  onConnected: (device: string) => void
  onGuide: () => void
}) {
  const reachable = !!(addr.lan || addr.public)
  const { pair, err, tired, newCode } = usePairCode(reachable, onConnected)
  /** Windows hides this computer from phones on the Wi-Fi until it is told not to. */
  const [blocked, setBlocked] = useState(false)
  useEffect(() => {
    if (!addr.lan) return
    let live = true
    api<{ platform: string; allowed: boolean }>('/api/hosting/local-network')
      .then((l) => { if (live) setBlocked(l.platform === 'windows' && !l.allowed) })
      .catch(() => { /* cannot tell: the full guide still can */ })
    return () => { live = false }
  }, [addr.lan])

  if (!reachable) {
    return (
      <>
        <div className="wl-locked">
          <span className="wl-locked-ic"><LockIcon /></span>
          <b>No network a phone can reach</b>
          <span>Connect this computer to your Wi-Fi, or choose a web address in step 1.</span>
        </div>
        {steps}
        <span className="wl-grow" />
      </>
    )
  }

  const caption = addr.public
    ? (addr.lan ? `Works at home and at ${bare(addr.public)}` : `Works at ${bare(addr.public)}`)
    : 'Works on your home Wi-Fi only'
  return (
    <>
      <div className="wl-qr">
        <div className={`wl-qr-code${!pair || tired ? ' dim' : ''}`}>
          {pair
            ? <Qr text={pairPayload(pair.code, addr)} size={156} label="QR code that signs your phone in" />
            : <span className="wl-qr-blank" />}
        </div>
        <span className="wl-qr-cap">{caption}</span>
        <span className="wl-qr-safe">Anyone who scans this is signed in as you. Show it only to your own phone.</span>
      </div>
      {blocked && (
        <div className="wl-note amber">
          Windows is hiding this computer from phones on your Wi-Fi.{' '}
          <button type="button" className="wl-link" onClick={onGuide}>Fix this ›</button>
        </div>
      )}
      {steps}
      <span className="wl-grow" />
      {err ? (
        <div className="wl-wait bad" role="alert">
          <span>{err}</span>
          <button type="button" className="wl-link" onClick={newCode}>Try again</button>
        </div>
      ) : tired ? (
        <button type="button" className="wl-btn line" onClick={newCode}>Show a new code</button>
      ) : (
        <div className="wl-wait" aria-live="polite">
          <i aria-hidden="true" />
          <span>{pair ? 'Waiting for your phone' : 'Making a code…'}</span>
        </div>
      )}
      <button type="button" className="wl-link center" onClick={onGuide}>Need help? Open the full guide</button>
    </>
  )
}

/* ---------------------------------------------------- 3 · keep a spare copy */
function SpareCard({ s, round, onChanged, onMake }: {
  s: WelcomeState
  /** Changes when a sheet closes: a copy may have been started in it. */
  round: number
  onChanged: () => Promise<void>
  onMake: () => void
}) {
  // The copy is made on the computer and takes minutes; the sheet can be
  // closed while it runs. So the card watches the job and says so.
  const [making, setMaking] = useState<number | null>(null)
  useEffect(() => {
    let live = true
    let timer: number | undefined
    let was = false
    const tick = () => {
      api<{ state: string; percent: number; scope?: string | null }>('/api/system/export')
        .then((j) => {
          if (!live) return
          // A licensed build for a customer is not this account's spare copy.
          const now = j.state === 'running' && j.scope !== 'licence'
          setMaking(now ? j.percent : null)
          if (was && !now) onChanged()
          was = now
          if (now) timer = window.setTimeout(tick, 3000)
        })
        .catch(() => { if (live) setMaking(null) })
    }
    tick()
    return () => { live = false; window.clearTimeout(timer) }
  }, [round, onChanged])

  const frame = { n: 3, title: 'Keep a spare copy', tag: '5 min', tone: 'amber' as Tone, icon: <CopyIcon /> }
  const lead = <p className="wl-lead">Everything is on this computer only. Nobody else has a copy, not even us.</p>
  const label = making !== null ? `Making the copy… ${making}%` : null

  if (s.spare.done) {
    const d = s.spare.days
    const when = d === 0 ? 'Today' : d === 1 ? 'Yesterday'
      : d !== null && d > 1 && d < 30 ? `${d} days ago` : fmtDate(s.spare.at)
    return (
      <Card {...frame} done>
        {lead}
        <OkBox title="Spare copy made" main={when}>
          Keep the USB drive away from this computer. Make a new copy next month.
        </OkBox>
        <span className="wl-grow" />
        <button type="button" className="wl-btn line" onClick={onMake}>{label || 'Make another copy'}</button>
      </Card>
    )
  }

  return (
    <Card {...frame} done={false}>
      {lead}
      <div className="wl-lines boxed">
        <Num n={1}>Plug in a USB drive.</Num>
        <Num n={2}>Press <b>Make a spare copy</b>.</Num>
        <Num n={3}>Copy the folder it makes to the drive.</Num>
      </div>
      <div className="wl-group">
        <span className="wl-sub">The spare copy holds your</span>
        <div className="wl-chips">
          <span className="sky">Photos</span>
          <span className="violet">Files</span>
          <span className="blue">Records</span>
        </div>
      </div>
      <div className="wl-note plain">
        <ShieldIcon />
        <span>If this computer ever breaks, the spare copy brings everything back.</span>
      </div>
      <span className="wl-grow" />
      <button type="button" className="wl-btn" onClick={onMake}>{label || 'Make a spare copy'}</button>
    </Card>
  )
}
