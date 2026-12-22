import { useEffect, useState } from 'react'
import { useAuth } from '../auth'
import { ApiError, api, takeRemovedNotice } from '../api'
import type { EmailCodeSent, TwoFactorChallenge, TwoFactorMethod } from '../types'
import { useBranding } from '../branding'
import { FullLogo, isStockBrand } from '../brandLogo'
import { readWifiRoute, saveWifiRoute, siteLabel } from '../wifiRoute'
import safenestLogo from '../assets/brand/safenest-logo.png'
import imgFamily from '../assets/signin/big-family.jpg'
import imgPug from '../assets/signin/sq-pug.jpg'
import imgLake from '../assets/signin/sq-lake.jpg'
import imgFood from '../assets/signin/sq-food.jpg'
import imgFriends from '../assets/signin/sq-friends.jpg'
import imgPeaks from '../assets/signin/sq-peaks.jpg'

type Addresses = { current: 'lan' | 'internet'; lan: string; wifi?: string; public: string }

const WifiIcon = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true">
    <path d="M5 12.5a10 10 0 0 1 14 0M8.5 16a5 5 0 0 1 7 0M12 19.5h.01" />
  </svg>
)
const GlobeIcon = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
    <circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18" />
  </svg>
)
const ComputerIcon = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" />
  </svg>
)

/** How this browser reaches the computer, and the other way in one tap.
 *
 *  Plain links, never fetch-and-redirect: a page served over the public https
 *  domain cannot probe an http Wi-Fi address (mixed content), so a top-level
 *  navigation is the only thing that crosses between the two. The server gives
 *  the Wi-Fi address only to a browser already on the Wi-Fi or to someone
 *  signed in; this browser remembers it from then on (wifiRoute.ts). */
function ConnectionSwitch() {
  const [addr, setAddr] = useState<Addresses | null>(null)
  useEffect(() => {
    let live = true
    api<Addresses>('/api/hosting/addresses', { auth: false })
      .then((a) => {
        if (!live) return
        setAddr(a)
        if (a.lan) saveWifiRoute({ lan: a.lan, wifi: a.wifi || '' })
      })
      .catch(() => {})            // a copy with no public address set is the norm, not an error
    return () => { live = false }
  }, [])

  if (!addr) return null
  const here = window.location.hostname
  const thisComputer = here === 'localhost' || here === '127.0.0.1' || here === '::1'
  const site = addr.public ? siteLabel(addr.public) : ''

  if (addr.current === 'lan') {
    const lanHost = thisComputer ? 'localhost' : here
    return (
      <div className="ln-connect lan" data-testid="conn-lan">
        <div className="ln-connect-row">
          <span className="ln-connect-ico">{thisComputer ? ComputerIcon : WifiIcon}</span>
          <div className="ln-connect-text">
            <strong>{thisComputer ? 'Open on this computer' : 'Connected through Wi-Fi'}</strong>
            <span>{thisComputer ? 'localhost · fastest' : `Direct to your computer · ${lanHost} · fastest`}</span>
          </div>
        </div>
        {addr.public && (
          <div className="ln-connect-alt">
            <span>Away from home? Use the internet address</span>
            <a className="ln-connect-pill" href={addr.public}>{site} ↗</a>
          </div>
        )}
      </div>
    )
  }

  if (!addr.public) return null
  const known = readWifiRoute()
  return (
    <div className="ln-connect net" data-testid="conn-net">
      <div className="ln-connect-row">
        <span className="ln-connect-ico">{GlobeIcon}</span>
        <div className="ln-connect-text">
          <strong>Connected through the internet</strong>
          <span>Using {site} · works anywhere</span>
        </div>
      </div>
      <div className="ln-connect-alt">
        {known ? (
          <>
            <span>{known.wifi ? <>On “{known.wifi}” with your computer?</> : 'On the same Wi-Fi as your computer?'}</span>
            <a className="ln-connect-pill" href={known.lan}
               title={`Opens ${known.lan.replace(/^http:\/\//, '')} — works only on that Wi-Fi`}>
              Switch to Wi-Fi
            </a>
          </>
        ) : (
          <span>At home? After you sign in, a faster Wi-Fi option appears here.</span>
        )}
      </div>
    </div>
  )
}

/** Stroke icons for the sign-in mosaic. Inline so the screen loads with no
 *  extra request before anyone has signed in. */
const Ic = {
  home: <path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6h-6v6H4a1 1 0 0 1-1-1z" />,
  photo: <><rect x="3" y="3" width="18" height="18" rx="3" /><circle cx="9" cy="9" r="2" /><path d="M21 15l-5-5L5 21" /></>,
  folder: <path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />,
  chart: <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />,
  bell: <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10 21h4" />,
  grid: <><rect x="3" y="3" width="18" height="18" rx="2" /><path d="M3 9h18M3 15h18M9 3v18" /></>,
  lock: <><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></>,
  mail: <><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 7l9 6 9-6" /></>,
  phone: <><rect x="6" y="2" width="12" height="20" rx="2" /><path d="M11 18h2" /></>,
  arrow: <path d="M5 12h14M13 6l6 6-6 6" />,
}
function Svg({ d, size = 24 }: { d: React.ReactNode; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
         strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{d}</svg>
  )
}

// Stock photographs (Unsplash licence: free to use, no attribution required).
// Never a customer's own pictures: this screen is shown before anyone signs in.
const PHOTOS: [string, string][] = [
  [imgFamily, 'Family on a beach at sunset'],
  [imgPug, 'A pug in a jumper'],
  [imgLake, 'A boat on a mountain lake'],
  [imgFood, 'Dinner on the table'],
  [imgFriends, 'Friends sitting on a wall'],
  [imgPeaks, 'Peaks above the clouds'],
]

// What the app keeps, each in its module colour (the same everywhere in the app).
const KEEPS: [string, React.ReactNode, string][] = [
  ['Media', Ic.photo, 'var(--c-gallery)'],
  ['Files', Ic.folder, 'var(--c-documents)'],
  ['Money', Ic.chart, '#F97316'],
  ['Reminders', Ic.bell, 'var(--c-cards)'],
  ['Sheets', Ic.grid, 'var(--c-sheets)'],
  ['Passwords', Ic.lock, 'var(--c-reminders)'],
]

function Mosaic({ name, logo, stock }: { name: string; logo: string; stock: boolean }) {
  return (
    <section className="ln-panel" aria-label={`What ${name} keeps`}>
      <div className="ln-brandrow">
        {stock ? <FullLogo onDark /> : (
          <>
            <img className="ln-mark" src={logo} alt="" />
            <span className="ln-name">{name}</span>
          </>
        )}
      </div>
      <div className="ln-copy">
        <h1 className="ln-h1">Your media and files, <span>kept at home.</span></h1>
        <p className="ln-lead">Everything lives on your own computer. Open it from any browser, at home or anywhere.</p>
      </div>
      <div className="ln-collage">
        {PHOTOS.map(([src, alt], i) => <img key={i} src={src} alt={alt} />)}
      </div>
      <ul className="ln-keeps">
        {KEEPS.map(([label, icon, c]) => (
          <li key={label} style={{ '--kc': c } as React.CSSProperties}>
            <span className="ln-keep-ic"><Svg d={icon} size={16} /></span>{label}
          </li>
        ))}
      </ul>
    </section>
  )
}

export default function Login() {
  const { login, completeTwoFactor } = useAuth()
  const brand = useBranding()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [show, setShow] = useState(false)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  // This browser was removed from another device's Profile › Connect devices.
  const [removed] = useState(takeRemovedNotice)
  // Set when the password was right and the account wants its second factor.
  // Holding the challenge here, rather than a "signed in but not really" flag,
  // is what keeps the half-finished state impossible to mistake for a session.
  const [challenge, setChallenge] = useState<TwoFactorChallenge | null>(null)
  const [code, setCode] = useState('')
  // Which second factor is being typed. Starts on the first one the server
  // offers (the app if it is on, else email); recovery is always available.
  const [method, setMethod] = useState<TwoFactorMethod>('totp')
  const [emailSent, setEmailSent] = useState('')     // the masked address, once sent
  const [resendIn, setResendIn] = useState(0)
  const [sending, setSending] = useState(false)

  // The resend countdown. One timer, ticking only while there is time left.
  useEffect(() => {
    if (resendIn <= 0) return
    const id = window.setTimeout(() => setResendIn((s) => s - 1), 1000)
    return () => window.clearTimeout(id)
  }, [resendIn])

  async function sendEmailCode(ch: TwoFactorChallenge) {
    setErr(''); setSending(true)
    try {
      const r = await api<EmailCodeSent>('/api/auth/login/2fa/email',
        { method: 'POST', body: { challenge: ch.challenge }, auth: false })
      setEmailSent(r.email_hint)
      setResendIn(r.resend_in || 60)
    } catch (e) {
      // 429 carries how long to wait; show the server's sentence and start the
      // countdown from it so the button is not a dead end.
      if (e instanceof ApiError && e.status === 429) {
        const m = /(\d+)\s*s\b/.exec(e.message)
        setResendIn(m ? Number(m[1]) : 60)
      }
      setErr(e instanceof ApiError ? e.message : 'Could not send the code')
      if (e instanceof ApiError && /expired/i.test(e.message)) backToPassword()
    } finally {
      setSending(false)
    }
  }

  function chooseMethod(m: TwoFactorMethod, ch = challenge) {
    setMethod(m); setCode(''); setErr('')
    // Choosing email is the request for a code — unless one was just sent.
    if (m === 'email' && ch && !emailSent && resendIn <= 0) sendEmailCode(ch)
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setErr(''); setBusy(true)
    try {
      const need2fa = await login(email.trim(), password)
      if (need2fa) {
        setChallenge(need2fa)
        setEmailSent(''); setResendIn(0)
        // The password is not needed again and should not sit in memory for the
        // length of a code-entry step.
        setPassword('')
        const first = (need2fa.methods || ['totp', 'recovery'])[0] || 'recovery'
        setMethod(first); setCode('')
        if (first === 'email') sendEmailCode(need2fa)
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  async function submitCode(e: React.FormEvent) {
    e.preventDefault()
    if (!challenge) return
    setErr(''); setBusy(true)
    try {
      await completeTwoFactor(challenge.challenge, code.trim(), method)
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : 'Something went wrong'
      setErr(msg)
      setCode('')
      // A challenge is single-use and short-lived, so once the server says it
      // expired there is nothing left to retry — send them back to the password
      // rather than letting them type codes at a dead challenge.
      if (err instanceof ApiError && (/expired/i.test(err.message) || err.status === 423)) {
        setChallenge(null)
      }
    } finally {
      setBusy(false)
    }
  }

  function backToPassword() {
    setChallenge(null); setCode(''); setErr(''); setEmailSent(''); setResendIn(0)
  }

  const offered = challenge?.methods || ['totp', 'recovery']
  const band = method === 'recovery'
    ? { t: 'Use a recovery code', s: 'One of the codes you saved. Each works once.', ic: Ic.lock }
    : method === 'email'
      ? { t: 'Check your email',
          s: emailSent ? `We sent a code to ${emailSent}` : (sending ? 'Sending a code…' : `We can send a code to ${challenge?.email_hint || 'your email'}`),
          ic: Ic.mail }
      : { t: 'Enter your code', s: 'From your authenticator app', ic: Ic.phone }

  // The icon an admin uploaded (a rebranded copy shows its own), else SafeNest's.
  const logo = brand.icon_version > 0 ? brand.icons['192'] : safenestLogo
  const stock = isStockBrand(brand)

  return (
    <div className="ln">
      <Mosaic name={brand.app_name} logo={logo} stock={stock} />

      <main className="ln-main">
        <div className="ln-inner">
          {challenge ? (
            <form onSubmit={submitCode} className="ln-card">
              <div className="ln-card-band">
                <span className="ln-band-ic"><Svg d={band.ic} size={26} /></span>
                <div>
                  <h2 className="ln-band-t">{band.t}</h2>
                  <div className="ln-band-s">{band.s}</div>
                </div>
              </div>
              <div className="ln-card-body">
                <div className="ln-field">
                  <label htmlFor="ln-code">{method === 'recovery' ? 'Recovery code' : '6-digit code'}</label>
                  <input id="ln-code" key={method} className="ln-input ln-code" value={code} autoFocus required
                    onChange={(e) => setCode(e.target.value)}
                    // A one-time code is not a password: autocomplete="one-time-code"
                    // is what lets iOS and Android offer the code from the keyboard.
                    autoComplete={method === 'recovery' ? 'off' : 'one-time-code'}
                    inputMode={method === 'recovery' ? 'text' : 'numeric'}
                    placeholder={method === 'recovery' ? 'xxxx-xxxx' : '000000'}
                    maxLength={method === 'recovery' ? 32 : 6}
                    style={{ letterSpacing: method === 'recovery' ? '0.08em' : '0.45em' }} />
                </div>
                {method === 'email' && (
                  <div className="ln-links" style={{ marginTop: -4 }}>
                    <span className="ln-note">
                      {emailSent ? 'The code expires in 10 minutes.' : ''}
                    </span>
                    <button type="button" className="ln-link" disabled={sending || resendIn > 0}
                      onClick={() => challenge && sendEmailCode(challenge)}>
                      {sending ? 'Sending…' : resendIn > 0 ? `Resend in ${resendIn}s` : (emailSent ? 'Resend code' : 'Email me a code')}
                    </button>
                  </div>
                )}
                {challenge?.email_unavailable && method === 'recovery' && (
                  <div className="ln-note">
                    Email codes are on for this account, but this server cannot send email right now.
                  </div>
                )}
                {err && <div className="ln-err" role="alert">{err}</div>}
                <button className="ln-btn" disabled={busy || !code.trim()}>
                  {busy ? 'Checking…' : 'Verify and sign in'}
                </button>
                <div className="ln-links" style={{ alignItems: 'flex-start' }}>
                  <button type="button" className="ln-link muted" onClick={backToPassword}>Back</button>
                  <span className="ln-methods">
                    {offered.includes('totp') && method !== 'totp' && (
                      <button type="button" className="ln-link" onClick={() => chooseMethod('totp')}>Use the app</button>
                    )}
                    {offered.includes('email') && method !== 'email' && (
                      <button type="button" className="ln-link" onClick={() => chooseMethod('email')}>Email me a code</button>
                    )}
                    {method !== 'recovery' && (
                      <button type="button" className="ln-link" onClick={() => chooseMethod('recovery')}>Use a recovery code</button>
                    )}
                  </span>
                </div>
              </div>
            </form>
          ) : (
            <form onSubmit={submit} className="ln-card">
              <div className="ln-stripe" aria-hidden="true"><i /><i /><i /><i /><i /><i /></div>
              <div className="ln-card-body">
                <div>
                  {stock ? <div className="ln-card-full"><FullLogo /></div>
                    : <img className="ln-card-logo" src={logo} alt={brand.app_name} />}
                  <h2 className="ln-h2">Welcome back</h2>
                  <p className="ln-sub">Sign in to your {brand.app_name}.</p>
                </div>
                <div className="ln-field">
                  <label htmlFor="ln-email">Email</label>
                  <div className="ln-iwrap">
                    <span className="ln-iic"><Svg d={Ic.mail} size={20} /></span>
                    <input id="ln-email" className="ln-input" type="email" autoComplete="username"
                      placeholder="you@example.com" value={email}
                      onChange={(e) => setEmail(e.target.value)} required autoFocus />
                  </div>
                </div>
                <div className="ln-field">
                  <label htmlFor="ln-pw">Password</label>
                  <div className="ln-iwrap">
                    <span className="ln-iic"><Svg d={Ic.lock} size={20} /></span>
                    <input id="ln-pw" className="ln-input ln-pw" type={show ? 'text' : 'password'}
                      autoComplete="current-password" placeholder="Your password"
                      value={password} onChange={(e) => setPassword(e.target.value)} required />
                    <button type="button" className="ln-show" onClick={() => setShow((s) => !s)}>
                      {show ? 'Hide' : 'Show'}
                    </button>
                  </div>
                </div>
                {removed && !err && <div className="ln-note" role="status">
                  This browser was removed from your signed-in devices, so it was signed out. Sign in again to use it here.
                </div>}
                {err && <div className="ln-err" role="alert">{err}</div>}
                <button className="ln-btn" disabled={busy}>
                  {busy ? 'Signing in…' : <>Sign in <Svg d={Ic.arrow} size={18} /></>}
                </button>
              </div>
            </form>
          )}

          <ConnectionSwitch />
          <p className="ln-foot">Stored on your own computer. Passwords locked with AES-256.</p>
        </div>
      </main>
    </div>
  )
}

