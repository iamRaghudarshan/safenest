import { useEffect, useMemo, useRef, useState } from 'react'
import qrcode from 'qrcode-generator'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { appName } from '../branding'

/** The free `<name>.safenesthub.in` address (design A, 22 Dec 2026).
 *
 *  The server side is routers/hosting.py `/api/hosting/free`: it proves this
 *  copy's licence to the supplier, who makes the tunnel and DNS record; this copy
 *  only runs the connector. Shown only where the server says a free address is on
 *  offer — a licensed copy. The publisher's own installation never sees it. */
export type FreeInfo = { available: boolean; domain: string; active: boolean; hostname: string }

const LABEL = /^[a-z0-9]([a-z0-9-]{0,28}[a-z0-9])?$/

/** The same rules the supplier applies, so most mistakes never cost a request. */
export function nameProblem(v: string): string {
  if (!v) return ''
  if (v.length < 3) return 'Use at least 3 letters.'
  if (v.length > 30) return 'Use at most 30 letters.'
  if (!LABEL.test(v)) return 'Letters, numbers and hyphens only, not at the start or end.'
  if (v.includes('--')) return 'No two hyphens in a row.'
  return ''
}

export const Globe = ({ s = 22 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
    <circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18" />
  </svg>
)
export const House = ({ s = 22 }: { s?: number }) => (
  <svg width={s} height={s} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <path d="M3 10.5 12 4l9 6.5V20H3z" /><path d="M9 20v-6h6v6" />
  </svg>
)

/** The name box behind a free address: what is typed, whether the supplier
 *  says it is free, and free names to offer instead. Shared by the chooser
 *  below and the welcome screen's first card, so both say the same thing about
 *  a name. `current` is the label in use now, when renaming. */
export function useFreeName(current?: string) {
  const [name, setName] = useState(current || '')
  const [check, setCheck] = useState<{ ok: boolean; reason: string; for: string } | null>(null)
  /** Free names made from the name on the licence, best first (design 23 Dec 2026).
   *  Empty until they arrive, and for good if the supplier cannot be asked. */
  const [ours, setOurs] = useState<string[]>([])
  /** Free names built on the one they typed, once that one was refused. */
  const [like, setLike] = useState<{ for: string; names: string[] } | null>(null)
  /** Asking the supplier for free names takes a second or two; say so meanwhile. */
  const [finding, setFinding] = useState(!current)
  /** Names the supplier has already said are free, so tapping one needs no new check. */
  const known = useRef(new Set<string>())
  const v = name.trim().toLowerCase()
  const local = nameProblem(v)
  const same = !!current && v === current

  // Only for choosing the first name: a rename starts from the name in use.
  useEffect(() => {
    if (current) return
    let live = true
    api<{ names: string[] }>('/api/hosting/free/suggest')
      .then((r) => {
        if (!live) return
        const names = (r.names || []).filter((n) => !nameProblem(n))
        names.forEach((n) => known.current.add(n))
        setOurs(names)
        // Only into an empty box, never over something they have started typing.
        if (names.length) setName((prev) => prev || names[0])
      })
      .catch(() => { /* no suggestions: the box starts empty, as it always did */ })
      .finally(() => { if (live) setFinding(false) })
    return () => { live = false }
  }, [current])

  useEffect(() => {
    setCheck(null)
    if (!v || local || same) return
    if (known.current.has(v)) { setCheck({ ok: true, reason: '', for: v }); return }
    const t = setTimeout(() => {
      api<{ ok: boolean; reason: string }>(`/api/hosting/free/check?name=${encodeURIComponent(v)}`)
        .then((r) => setCheck({ ok: r.ok, reason: r.reason, for: v }))
        .catch((e) => setCheck({ ok: false, reason: errorMessage(e, 'Could not check that name'), for: v }))
    }, 450)
    return () => clearTimeout(t)
  }, [v, local, same])

  const free = check?.for === v && check.ok
  const refused = check?.for === v && !check.ok

  // Their own pick was taken or reserved: offer free names built on it.
  useEffect(() => {
    if (!refused) return
    let live = true
    api<{ names: string[] }>(`/api/hosting/free/suggest?typed=${encodeURIComponent(v)}`)
      .then((r) => {
        if (!live) return
        const names = (r.names || []).filter((n) => !nameProblem(n) && n !== v).slice(0, 3)
        names.forEach((n) => known.current.add(n))
        setLike({ for: v, names })
      })
      .catch(() => { /* the refusal itself is still shown */ })
    return () => { live = false }
  }, [refused, v])

  const likeIt = like?.for === v && like.names.length ? like.names : null
  const alts = likeIt || (current ? [] : ours.filter((n) => n !== v).slice(0, 3))
  return {
    name, v, local, same, check, free, refused, finding, ours, likeIt, alts,
    /** What they typed, kept to what a name may hold: lower case, no spaces. */
    type: (raw: string) => setName(raw.toLowerCase().replace(/\s+/g, '-')),
    /** One of the names on offer. */
    pick: (n: string) => setName(n),
  }
}

/** Choosing: the free address open (recommended), "my own domain" beneath it. */
export function FreeChoice({ info, current, onDone, onOwnDomain, onCancel }: {
  info: FreeInfo
  /** Set when renaming: the label in use now. */
  current?: string
  onDone: (i: FreeInfo) => void
  onOwnDomain: () => void
  onCancel?: () => void
}) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const [step, setStep] = useState('')
  const { name, v, local, same, check, free, finding, ours, likeIt, alts, type, pick } = useFreeName(current)

  const altsLabel = likeIt ? 'Free names like it'
    : ours.includes(v) ? 'Or tap another free name' : 'Our picks for you'
  const label = current ? 'New name'
    : ours.includes(v) ? 'We picked a free name for you'
    : ours.length ? 'Your own name' : 'Pick a name'

  async function claim() {
    setBusy(true)
    setStep('Setting up your address… this can take a minute')
    try {
      const r = await api<{ dns_ready: boolean }>('/api/hosting/free', { method: 'POST', body: { name: v } })
      toast(r.dns_ready ? `${v}.${info.domain} is ready` : `${v}.${info.domain} is set up. Give it a minute.`)
      onDone({ ...info, active: true, hostname: `${v}.${info.domain}` })
    } catch (e) { toast(errorMessage(e, 'Could not set that address up')) }
    finally { setBusy(false); setStep('') }
  }

  return (
    <div className="fa">
      <div className="fa-band">
        <span className="fa-dot warn" aria-hidden="true" />
        <span>{current ? `Now: ${current}.${info.domain}` : 'Only on your home Wi-Fi right now'}</span>
      </div>

      <div className="fa-body">
        <div className="fa-card on">
          <div className="fa-head">
            <span className="fa-tile blue"><Globe /></span>
            <div className="fa-ttl">
              <div><b>{current ? 'Change the name' : `Free ${appName()} address`}</b>
                {!current && <span className="fa-rec">Recommended</span>}</div>
              <span>{current ? 'The old address stops working once the new one is ready.' : 'Ready in about a minute. Nothing to buy.'}</span>
            </div>
            <span className="fa-radio on" aria-hidden="true" />
          </div>
          <label htmlFor="fa-name" className="fa-lbl">{label}</label>
          <div className="fa-input">
            <input id="fa-name" value={name} placeholder="yourname" maxLength={30}
              autoCapitalize="off" autoCorrect="off" spellCheck={false} autoComplete="off"
              onChange={(e) => type(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && free && !busy) claim() }} />
            <span>.{info.domain}</span>
          </div>
          <div className="fa-status" aria-live="polite">
            {local ? <span className="fa-pill bad">{local}</span>
              : same ? <span className="fa-pill">That is your address now</span>
              : !v ? (finding ? <span className="fa-pill">Finding a free name for you…</span> : null)
              : check?.for !== v ? <span className="fa-pill">Checking…</span>
              : check.ok ? <span className="fa-pill ok">✓ {v}.{info.domain} is free</span>
              : <span className="fa-pill bad">{likeIt
                ? check.reason.replace(/Try another name\.?$/, 'Try one of these.') : check.reason}</span>}
          </div>
          {alts.length > 0 && (
            <div className="fa-alts">
              <span className="fa-lbl">{altsLabel}</span>
              <div className="fa-alt-row">
                {alts.map((n) => (
                  <button key={n} type="button" className="fa-alt" onClick={() => pick(n)}>{n}</button>
                ))}
              </div>
              {!current && <span className="fa-hint">Or type any name you like in the box.</span>}
            </div>
          )}
          <button className="fa-go" disabled={!free || busy} onClick={claim}>
            {busy ? step : current ? 'Change to this name' : 'Get this address'}
          </button>
          {!current && (
            <div className="fa-chips">
              <span className="green">₹0 · Free</span>
              <span className="violet">Files stay home</span>
              <span className="sky">Always https</span>
            </div>
          )}
        </div>

        {current ? (
          <button className="fa-card fa-own" onClick={onCancel}>
            <span className="fa-ttl"><b>Keep {current}.{info.domain}</b></span>
          </button>
        ) : (
          <button className="fa-card fa-own" onClick={onOwnDomain}>
            <span className="fa-tile violet"><House /></span>
            <span className="fa-ttl">
              <b>Use my own domain</b>
              <span>Like photos.yourname.com. Needs a domain and a free Cloudflare account.</span>
            </span>
            <span className="fa-radio" aria-hidden="true" />
          </button>
        )}

        <div className="fa-tip">
          <b aria-hidden="true">i</b>
          <span>{current
            ? 'Phones and bookmarks that use the old address will need the new one.'
            : 'You can switch between the two later. Home Wi-Fi keeps working either way.'}</span>
        </div>
      </div>
    </div>
  )
}

/** A QR code drawn as one SVG path from the library's module grid. `label`
 *  replaces the spoken description when the text itself must not be read out
 *  (a one-time sign-in code). */
export function Qr({ text, size = 92, label }: { text: string; size?: number; label?: string }) {
  const { d, n } = useMemo(() => {
    const q = qrcode(0, 'M')
    q.addData(text)
    q.make()
    const count = q.getModuleCount()
    let path = ''
    for (let r = 0; r < count; r++)
      for (let c = 0; c < count; c++)
        if (q.isDark(r, c)) path += `M${c} ${r}h1v1h-1z`
    return { d: path, n: count }
  }, [text])
  return (
    <svg className="fa-qr" width={size} height={size} viewBox={`-2 -2 ${n + 4} ${n + 4}`}
      role="img" aria-label={label || `QR code for ${text}`} shapeRendering="crispEdges">
      <rect x="-2" y="-2" width={n + 4} height={n + 4} fill="#fff" />
      <path d={d} fill="#1E3A8A" />
    </svg>
  )
}

/** Live: the address large, Copy / Open / Test, the phone QR, and the three
 *  things a person may want next. */
export function FreeLive({ info, onRename, onOwnDomain, onOff }: {
  info: FreeInfo
  onRename: () => void
  onOwnDomain: () => void
  onOff: () => Promise<void>
}) {
  const toast = useToast()
  const url = `https://${info.hostname}`
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; reason: string } | null>(null)
  const [offing, setOffing] = useState(false)

  async function test() {
    setTesting(true); setResult(null)
    try { setResult(await api<{ ok: boolean; reason: string }>('/api/hosting/check', { method: 'POST' })) }
    catch (e) { setResult({ ok: false, reason: errorMessage(e, 'Could not test it') }) }
    finally { setTesting(false) }
  }
  async function off() {
    if (!window.confirm(`Turn off ${info.hostname}? ${appName()} keeps working on your home Wi-Fi.`)) return
    setOffing(true)
    try { await onOff() } finally { setOffing(false) }
  }

  return (
    <div className="fa">
      <div className="fa-band live">
        <div className="fa-live-row"><span className="fa-dot ok" aria-hidden="true" />
          <span>Live · reachable from anywhere</span></div>
        <b className="fa-host">{info.hostname}</b>
        <div className="fa-acts">
          <button className="solid" onClick={() => navigator.clipboard?.writeText(url)
            .then(() => toast('Address copied')).catch(() => toast(url))}>Copy address</button>
          <a href={url} target="_blank" rel="noreferrer">Open</a>
          <button onClick={test} disabled={testing}>{testing ? 'Testing…' : 'Test it'}</button>
        </div>
        {result && <p className={`fa-result ${result.ok ? 'ok' : 'bad'}`}>{result.ok ? '✓ ' : ''}{result.reason}</p>}
      </div>

      <div className="fa-body">
        <div className="fa-card fa-phone">
          <Qr text={url} />
          <div className="fa-ttl">
            <b>Open it on your phone</b>
            <span>Scan with the phone camera, or type the address into the {appName()} app.</span>
          </div>
        </div>

        <div className="fa-list">
          <button onClick={onRename}>
            <span className="fa-tile sm amber"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z" /></svg></span>
            <span>Change the name</span><i aria-hidden="true">›</i>
          </button>
          <button onClick={onOwnDomain}>
            <span className="fa-tile sm violet"><House s={17} /></span>
            <span>Switch to my own domain</span><i aria-hidden="true">›</i>
          </button>
          <button className="danger" onClick={off} disabled={offing}>
            <span className="fa-tile sm red"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M12 3v9" /><path d="M6.3 7.5a8 8 0 1 0 11.4 0" /></svg></span>
            <span>{offing ? 'Turning off…' : 'Turn off outside access'}</span><i aria-hidden="true">›</i>
          </button>
        </div>

        <div className="fa-tip">
          <b aria-hidden="true">i</b>
          <span>Keep this computer on and awake. If it sleeps, the address stops answering until it wakes. Home Wi-Fi is unaffected.</span>
        </div>
      </div>
    </div>
  )
}
