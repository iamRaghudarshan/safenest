// "How am I connected, and switch to the other way" inside the web app.
//
// Switching address changes the page's origin, and a token lives in one
// origin's localStorage, so a plain link would land on a sign-in screen. Instead
// the switch asks for a one-time handoff code (auth.handoff: random, ninety
// seconds, single use) and opens the other address with ?handoff=, which
// handoff.ts redeems before the app mounts. You stay signed in and land on the
// same screen.
import { useEffect, useState } from 'react'
import { api } from '../api'
import { Dropdown } from '../ui'
import { readWifiRoute, saveWifiRoute, siteLabel } from '../wifiRoute'

export type ConnKind = 'computer' | 'wifi' | 'internet'

export type ConnState = {
  kind: ConnKind
  here: string          // the host in the address bar
  lan: string           // the computer's Wi-Fi address, '' if unknown
  wifi: string          // its Wi-Fi name, '' if unknown
  public: string        // the internet address, '' if none set up
}

export function connKindOf(hostname: string): ConnKind {
  const h = hostname.toLowerCase().replace(/^\[|\]$/g, '')
  if (h === 'localhost' || h === '::1' || /^127\./.test(h)) return 'computer'
  if (/^10\./.test(h) || /^192\.168\./.test(h) || /^172\.(1[6-9]|2\d|3[01])\./.test(h)) return 'wifi'
  return 'internet'
}

export function useConnection(): ConnState | null {
  const [st, setSt] = useState<ConnState | null>(null)
  useEffect(() => {
    let live = true
    const here = window.location.hostname
    const known = readWifiRoute()
    const base = (a?: { lan?: string; wifi?: string; public?: string }): ConnState => ({
      kind: connKindOf(here), here,
      lan: a?.lan || known?.lan || '',
      wifi: a?.wifi || known?.wifi || '',
      public: a?.public || '',
    })
    api<{ lan?: string; wifi?: string; public?: string }>('/api/hosting/addresses')
      .then((a) => {
        if (a.lan) saveWifiRoute({ lan: a.lan, wifi: a.wifi || '' })
        if (live) setSt(base(a))
      })
      .catch(() => { if (live) setSt(base()) })
    return () => { live = false }
  }, [])
  return st
}

/** Open `target` signed in, on the screen you are on now. */
export async function switchTo(target: string) {
  let url: URL
  try { url = new URL(target) } catch { return }
  try {
    const { code } = await api<{ code: string }>('/api/auth/handoff', { method: 'POST' })
    url.searchParams.set('handoff', code)
  } catch { /* no code: the other address asks to sign in, which still works */ }
  try {
    const route = localStorage.getItem('finmate.route') || ''
    if (/^[a-z]+(:[0-9]+)?$/.test(route)) url.searchParams.set('open', route)
  } catch { /* fine */ }
  window.location.href = url.toString()
}

const hostOf = (u: string) => { try { return new URL(u).host } catch { return u } }

/** What the panel says, for each way of being connected. */
export function connCopy(s: ConnState) {
  const now = s.kind === 'computer'
    ? { title: 'On this computer', sub: 'localhost · fastest' }
    : s.kind === 'wifi'
      ? { title: 'Connected through Wi-Fi', sub: `Direct to your computer · ${s.here} · fastest` }
      : { title: 'Connected through the internet', sub: `Using ${siteLabel(`https://${s.here}`)} · works anywhere` }
  // Where the switch goes. From the computer or the Wi-Fi: the internet.
  // From the internet: the Wi-Fi address, if this browser knows it.
  const target = s.kind === 'internet'
    ? (s.lan ? {
        url: s.lan, label: 'Switch to Wi-Fi',
        sub: `${hostOf(s.lan)} · ${s.wifi ? `only on “${s.wifi}”` : 'only on the same Wi-Fi as your computer'}`,
      } : null)
    : (s.public ? { url: s.public, label: 'Switch to the internet address', sub: `${siteLabel(s.public)} · works anywhere` } : null)
  const missing = target ? '' : s.kind === 'internet'
    ? 'The Wi-Fi address shows here once SafeNest on your computer is updated.'
    : 'No internet address is set up yet. Set one up in Profile → Use it on another device.'
  return { now, target, missing }
}

const Ico = {
  wifi: <path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01" />,
  globe: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18" /></>,
  computer: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></>,
  swap: <path d="M7 7h11l-3-3M17 17H6l3 3" />,
}
const Svg = ({ d, size = 16 }: { d: React.ReactNode; size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{d}</svg>
)
const iconFor = (k: ConnKind) => k === 'computer' ? Ico.computer : k === 'wifi' ? Ico.wifi : Ico.globe

/** The panel itself: shared by the top-bar menu and the Profile row. */
export function ConnectionPanel({ s, onSwitch }: { s: ConnState; onSwitch?: () => void }) {
  const { now, target, missing } = connCopy(s)
  const [busy, setBusy] = useState(false)
  const toKind: ConnKind = s.kind === 'internet' ? 'wifi' : 'internet'
  return (
    <div className="cx">
      <div className={`cx-now ${s.kind === 'internet' ? 'net' : 'lan'}`}>
        <span className="cx-ico"><Svg d={iconFor(s.kind)} /></span>
        <span className="cx-text"><b>{now.title}</b><span>{now.sub}</span></span>
      </div>
      {target ? (
        <button className={`cx-switch ${toKind === 'internet' ? 'net' : 'lan'}`} disabled={busy}
          onClick={() => { setBusy(true); onSwitch?.(); void switchTo(target.url) }}>
          <span className="cx-ico"><Svg d={iconFor(toKind)} /></span>
          <span className="cx-text"><b>{busy ? 'Opening…' : target.label}</b><span>{target.sub}</span></span>
          <Svg d={Ico.swap} />
        </button>
      ) : (
        <p className="cx-missing">{missing}</p>
      )}
      {target && <p className="cx-note">You stay signed in, on the same screen.</p>}
    </div>
  )
}

/** Top-bar button: shows the current way in; opens the panel. */
export function ConnectionMenu() {
  const s = useConnection()
  if (!s) return null
  const short = s.kind === 'computer' ? 'This computer' : s.kind === 'wifi' ? 'Wi-Fi' : 'Internet'
  return (
    <Dropdown tone={s.kind === 'internet' ? '#2563EB' : '#16A34A'} className="tb-menu"
      trigger={(isOpen, toggle) => (
        <button className={`ab-conn ${s.kind === 'internet' ? 'net' : 'lan'}${isOpen ? ' open' : ''}`}
          onClick={toggle} aria-expanded={isOpen} aria-label={`Connection: ${short}. Change how you connect`}
          title="How you are connected">
          <Svg d={iconFor(s.kind)} size={15} /><span>{short}</span>
        </button>
      )}>
      {(close) => <div className="cx-pop"><div className="cx-head">Connection</div><ConnectionPanel s={s} onSwitch={close} /></div>}
    </Dropdown>
  )
}

/** The same panel as a settings row (Profile), so it is there on a phone-width
 *  screen too, where the top bar is hidden. */
export function ConnectionRow() {
  const s = useConnection()
  if (!s) return null
  return <ConnectionPanel s={s} />
}
