import { useEffect, useRef, useState } from 'react'
import { useAuth } from '../auth'
import { ApiError, api } from '../api'
import { useBranding } from '../branding'

/** A key handed over in the address, as `#licence=<key>`. The customer's own
 *  download page links here ("Activate" in step 3) so a signed Mac copy, which
 *  cannot carry a licence inside, needs one press instead of a copy and paste.
 *  Read once when the app loads and taken out of the address bar at once: a
 *  fragment is never sent to a server, and it should not stay in the history.
 *
 *  It only FILLS the box. Until 2 January 2027 it was put in by itself, so
 *  anyone who got a person to open a link could install their own licence on
 *  that person's copy (S-12). Now the screen shows whose licence it is and
 *  nothing happens until Activate is pressed. */
const handedKey = (() => {
  try {
    const m = /^#licence=([^&]+)/.exec(window.location.hash)
    if (!m) return ''
    window.history.replaceState(null, '', window.location.pathname + window.location.search)
    return decodeURIComponent(m[1]).trim()
  } catch {
    return ''
  }
})()

/** What /api/licence/preview says about a key, before it is put in. The
 *  server checks the signature first, so a name here is one the supplier
 *  really signed. */
type Preview = {
  name?: string | null
  email?: string | null
  key_id?: string | null
  expires_on?: string | null
  perpetual?: boolean
  state?: string
  usable: boolean
  reason?: string | null
}

/** A key is worth asking about once it could be whole: a prefix, the details
 *  and the signature, with a dot between each. Asking about half a paste would only
 *  flash "not a valid key" while the person is still pasting. */
function looksWhole(key: string): boolean {
  const parts = key.trim().split('.')
  return key.trim().length > 60 && parts.length === 3 && parts.every(Boolean)
}

/** "30-06-2027" (the app's format) or "2027-06-30" -> "30 Jun 2027". */
function niceDate(d?: string | null): string {
  if (!d) return ''
  let m = /^(\d{2})-(\d{2})-(\d{4})$/.exec(d)
  if (m) return new Date(+m[3], +m[2] - 1, +m[1]).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
  m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d)
  if (m) return new Date(+m[1], +m[2] - 1, +m[3]).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
  return d
}

function WifiOff() {
  return (
    <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M2 2l20 20" /><path d="M8.5 16.5a5 5 0 0 1 7 0" /><path d="M5 12.9a10 10 0 0 1 5.2-2.8" />
      <path d="M19 12.9a10 10 0 0 0-2.3-1.6" /><path d="M12 20h.01" />
    </svg>
  )
}

function Tick() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>
      <path d="M20 6L9 17l-5-5" />
    </svg>
  )
}

/** Shown when the licence gate is closed (a generic download awaiting its key,
 *  a copy whose licence lapsed, or one that has not reached its supplier for
 *  too long). The customer pastes the signed key they were sent; the server
 *  verifies its signature before installing it. This is the customer-facing
 *  counterpart to the admin Licences screen — do not merge them.
 *
 *  A copy can be blocked while the person is signed in (login stays reachable
 *  through the gate), so this renders over the app, not only before sign-in. */
export default function Activation() {
  const { licenceBlock, clearLicenceBlock, logout } = useAuth()
  const brand = useBranding()

  const state = licenceBlock?.state || ''
  // A lapsed copy (expired/revoked) means something different to the customer
  // than a fresh download that has never been activated (missing).
  const lapsed = state === 'expired' || state === 'revoked'
  // An offline copy needs the internet, not a new key. The key box is one press
  // away, and open at once when a key came in a link.
  const offline = state === 'offline'
  // Grace: the licence ended but the records can still be read. Only a change
  // was refused, so the person can go back to reading.
  const readOnly = !!licenceBlock?.readOnly
  const [showKey, setShowKey] = useState(!offline || !!handedKey)

  const [key, setKey] = useState(handedKey)
  const [look, setLook] = useState<Preview | null>(null)
  const [looking, setLooking] = useState(false)
  const [lookErr, setLookErr] = useState('')
  const [retry, setRetry] = useState(0)
  // The key the newest question was about: an answer for an older paste is dropped.
  const asked = useRef('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const [checking, setChecking] = useState(false)
  const [checkMsg, setCheckMsg] = useState('')

  useEffect(() => {
    const k = key.trim()
    asked.current = k
    setLook(null); setLookErr(''); setErr('')
    if (!showKey || !looksWhole(k)) { setLooking(false); return }
    setLooking(true)
    const t = window.setTimeout(async () => {
      try {
        const p = await api<Preview>('/api/licence/preview', { method: 'POST', body: { token: k } })
        if (asked.current === k) setLook(p)
      } catch (e) {
        if (asked.current === k) setLookErr(e instanceof ApiError ? e.message : 'Could not read this key. Try again.')
      } finally {
        if (asked.current === k) setLooking(false)
      }
    }, 300)
    return () => window.clearTimeout(t)
  }, [key, retry, showKey])

  function submit(e: React.FormEvent) {
    e.preventDefault()
    if (look?.usable) void activate(key)
  }

  async function activate(token: string) {
    setErr(''); setBusy(true)
    try {
      await api('/api/licence/activate', { method: 'POST', body: { token: token.trim() } })
      clearLicenceBlock()
      // Reload so auth/me and every screen re-fetch against the now-open gate,
      // rather than trying to unwind the requests that were mid-flight when it
      // was closed.
      window.location.reload()
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  async function checkAgain() {
    setCheckMsg(''); setChecking(true)
    try {
      const r = await api<{ blocked?: boolean; state?: string }>('/api/licence/check-now', { method: 'POST' })
      if (!r.blocked) {
        clearLicenceBlock()
        window.location.reload()
        return
      }
      // Reached, with a different answer (ended, withdrawn): the reload brings
      // the screen for that answer.
      if (r.state && r.state !== 'offline') { window.location.reload(); return }
      setCheckMsg('Still could not reach SafeNest. Check that this computer is on the internet, then press Check again.')
    } catch (e) {
      setCheckMsg(e instanceof ApiError ? e.message : 'Something went wrong')
    } finally {
      setChecking(false)
    }
  }

  const trimmed = key.trim()
  const tag = offline && !showKey ? 'This copy needs to check its licence.'
    : look?.usable ? 'Check this licence, then press Activate.'
    : lapsed ? 'This copy needs a current licence to continue.'
    : readOnly ? 'This licence has ended. You can still read your records.'
    : 'Activate this copy to get started.'
  // A new copy with no licence yet is not an error, and an offline copy has its
  // own card: the red reason is for a licence that was refused or ran out.
  const showReason = !!licenceBlock?.reason && state !== 'missing' && !offline
  const days = licenceBlock?.days_away

  return (
    <div className="auth">
      <div className="auth-bg" aria-hidden="true">
        <span className="orb o1" /><span className="orb o2" /><span className="orb o3" />
      </div>

      <div className="auth-inner">
        <div className="auth-brand">
          <div className="auth-logo">
            {brand.icon_version > 0
              ? <img src={brand.icons['192']} alt="" className="auth-logo-img" />
              : '₹'}
          </div>
          <h1 className="auth-title">{brand.app_name}</h1>
          <p className="auth-tag">{tag}</p>
        </div>

        {offline && !showKey ? (
          <div className="auth-card">
            <div className="act-off">
              <span className="act-off-icon"><WifiOff /></span>
              <div>
                <b>{days ? `Not online for ${days} days` : 'Not online for a long time'}</b>
                <p>
                  This copy could not reach SafeNest for {days ? `${days} days` : 'a long time'}, so it
                  cannot tell if its licence still stands.
                </p>
              </div>
            </div>
            <ol className="act-steps">
              <li>Connect this computer to the internet.</li>
              <li>Press Check again. It opens in a minute.</li>
            </ol>
            {checkMsg && <div className="auth-err" role="alert">{checkMsg}</div>}
            <button type="button" className="btn block auth-btn" onClick={checkAgain} disabled={checking}>
              {checking ? 'Checking…' : 'Check again'}
            </button>
            <div className="act-safe"><Tick /><span>Your records are safe on this computer. Nothing is deleted.</span></div>
            <button type="button" className="act-more" onClick={() => setShowKey(true)}>
              Have a new licence key? Paste it here
            </button>
          </div>
        ) : (
          <form onSubmit={submit} className="auth-card">
            {showReason && <div className="auth-err">{licenceBlock!.reason}</div>}

            {look && (
              <div className={look.usable ? 'act-who' : 'act-who bad'}>
                <span className="act-who-k">This licence is for</span>
                <b className="act-who-name">{look.name || 'No name on this licence'}</b>
                <div className="act-who-grid">
                  {look.email && <span className="wide">{look.email}</span>}
                  <span>{look.perpetual || !look.expires_on ? 'No end date' : `Ends on ${niceDate(look.expires_on)}`}</span>
                  {look.key_id && <span>Licence {look.key_id}</span>}
                </div>
                {!look.usable && <span className="act-who-bad">{look.reason || 'This licence cannot be used.'}</span>}
              </div>
            )}

            <div className="field">
              <label htmlFor="act-key">Licence key</label>
              <textarea id="act-key" className="input act-key" rows={look ? 3 : 4}
                placeholder="Paste the licence key you were sent"
                value={key} onChange={(e) => setKey(e.target.value)} required autoFocus={!handedKey}
                spellCheck={false} autoComplete="off" />
            </div>

            {trimmed && !looksWhole(trimmed) && (
              <p className="act-looking">Paste the whole key. It is one long line.</p>
            )}
            {looking && <p className="act-looking" aria-live="polite">Checking whose licence this is…</p>}
            {lookErr && (
              <div className="auth-err" role="alert">
                {lookErr}{' '}
                <button type="button" className="linklike act-retry" onClick={() => setRetry((n) => n + 1)}>Try again</button>
              </div>
            )}
            {err && <div className="auth-err" role="alert">{err}</div>}

            <button className="btn block auth-btn" disabled={busy || looking || !look?.usable}>
              {busy ? 'Activating…' : 'Activate →'}
            </button>
            {look?.usable && (
              <p className="act-note">Not your name? Don't press Activate. Ask whoever sent you the link.</p>
            )}
            {offline && (
              <button type="button" className="act-more" onClick={() => { setShowKey(false); setKey('') }}>
                Back to Check again
              </button>
            )}
          </form>
        )}

        <div className="auth-foot">
          {readOnly && (
            <>
              <button type="button" className="linklike" onClick={clearLicenceBlock}>Back to my records</button>
              {' · '}
            </>
          )}
          Signed out?{' '}
          <button type="button" className="linklike" onClick={logout}>Use another account</button>
        </div>
      </div>
    </div>
  )
}
