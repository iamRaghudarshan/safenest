// Profile › Connect devices › Signed-in devices.
//
// Every phone and browser signed in to this account, and a way to sign any one
// of them out without touching the rest (backend signins.py). Before this the
// only lever was changing the password, which signs out everything at once and
// cannot say what was signed in to begin with.
import { useCallback, useEffect, useState } from 'react'
import { ApiError, api, errorMessage, tokenStore } from '../api'
import { appName } from '../branding'
import { useToast } from '../toast'
import { Sheet } from '../ui'

export interface SignedInDevice {
  id: number
  name: string
  kind: 'phone' | 'tablet' | 'computer'
  /** "Android 14" for the phone app; empty for a browser, whose name says it. */
  system: string
  /** The phone app's version, or empty. */
  app: string
  via: 'password' | '2fa' | 'qr' | 'earlier'
  how: string
  since: string
  seen: string
  active: boolean
  network: string
  ip: string
  current: boolean
}

interface Listing {
  devices: SignedInDevice[]; others: number; alerts: boolean; can_email: boolean
  /** The server asks for the password before removing a device or signing the
   *  others out, unless this browser signed in with it in the last 15 minutes. */
  password_needed?: boolean
}

/** "Connected by QR code · 22 Dec 2026 · Android 14 · App 2.0.15" */
function deviceDetail(d: SignedInDevice): string {
  return [d.how, d.since, d.system, d.app ? `App ${d.app}` : ''].filter(Boolean).join(' · ')
}

const PhoneGlyph = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="6" y="2.5" width="12" height="19" rx="2.5" /><path d="M11 18.5h2" />
  </svg>
)
const ComputerGlyph = () => (
  <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
    strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    <rect x="3.5" y="4.5" width="17" height="11" rx="1.5" /><path d="M2 19.5h20" />
  </svg>
)

function Glyph({ d }: { d: SignedInDevice }) {
  const handheld = d.kind !== 'computer'
  return <span className={`sd-ic${handheld ? ' phone' : ''}`}>{handheld ? <PhoneGlyph /> : <ComputerGlyph />}</span>
}

export default function SignedInDevices({ refreshKey = 0 }: { refreshKey?: number }) {
  const toast = useToast()
  const [data, setData] = useState<Listing | null>(null)
  const [failed, setFailed] = useState('')
  const [removing, setRemoving] = useState<SignedInDevice | null>(null)
  const [allOut, setAllOut] = useState(false)
  const [busy, setBusy] = useState(false)
  const [pw, setPw] = useState('')
  const [pwErr, setPwErr] = useState('')
  // The server can start asking while the page is open (the 15 minutes run
  // out), so a refusal shows the box even when the list said it was not needed.
  const [asked, setAsked] = useState(false)
  const needPw = !!data?.password_needed || asked

  const load = useCallback(() => {
    api<Listing>('/api/signins')
      .then((r) => { setData(r); setFailed('') })
      .catch((e) => setFailed(errorMessage(e, 'Could not load your signed-in devices')))
  }, [])
  useEffect(() => { load() }, [load, refreshKey])

  function openRemove(d: SignedInDevice) { setPw(''); setPwErr(''); setRemoving(d) }
  function openAllOut() { setPw(''); setPwErr(''); setAllOut(true) }

  /** "That password is not right." or "Type your password to do this.": the
   *  sheet stays open with the box, and nothing was signed out. */
  function refused(e: unknown): boolean {
    if (!(e instanceof ApiError) || e.status !== 403) return false
    setAsked(true)
    setPwErr(e.message)
    return true
  }

  async function remove(d: SignedInDevice) {
    setBusy(true)
    try {
      await api(`/api/signins/${d.id}`, { method: 'DELETE', body: needPw ? { password: pw } : undefined })
      toast(`${d.name} is signed out`)
      setRemoving(null)
      load()
    } catch (e) { if (!refused(e)) toast(errorMessage(e, `Could not remove ${d.name}`)) }
    finally { setBusy(false) }
  }

  async function signOutOthers() {
    setBusy(true)
    try {
      const r = await api<{ signed_out: number; token: string }>('/api/signins/sign-out-others',
        { method: 'POST', body: needPw ? { password: pw } : undefined })
      // This browser's old token is retired with the others, so switch now or
      // the next request signs this tab out too.
      if (r.token) tokenStore.set(r.token)
      toast(r.signed_out === 1 ? '1 device signed out' : `${r.signed_out} devices signed out`)
      setAllOut(false)
      load()
    } catch (e) { if (!refused(e)) toast(errorMessage(e, 'Could not sign the other devices out')) }
    finally { setBusy(false) }
  }

  // Shown in both sheets, only when the server will ask for it.
  const passwordBox = needPw && (
    <div className="field sd-pw">
      <label htmlFor="sd-pw">Your password</label>
      <input id="sd-pw" className="input" type="password" autoComplete="current-password" autoFocus
        value={pw} onChange={(e) => { setPw(e.target.value); setPwErr('') }} />
      {pwErr
        ? <span className="sd-pw-err" role="alert">{pwErr}</span>
        : <span className="sd-pw-note">Asked so that nobody else at this screen can lock you out of your account.</span>}
    </div>
  )
  const waiting = busy || (needPw && !pw)

  async function setAlerts(on: boolean) {
    if (!data) return
    setData({ ...data, alerts: on })
    try {
      const r = await api<{ alerts: boolean }>('/api/signins/alerts', { method: 'PUT', body: { on } })
      setData((cur) => cur && { ...cur, alerts: r.alerts })
      toast(r.alerts ? 'You will get an email when a new device signs in' : 'New-device emails are off')
    } catch (e) {
      setData((cur) => cur && { ...cur, alerts: !on })
      toast(errorMessage(e, 'Could not change that'))
    }
  }

  const devices = data?.devices ?? []
  const others = data?.others ?? 0

  return (<>
    <section className="sd" aria-labelledby="sd-title">
      <div className="sd-head">
        <h2 id="sd-title">Signed-in devices{data && <span className="sd-count">{devices.length}</span>}</h2>
        <p>Everything signed in to your {appName()} right now. Don't recognise one? Remove it and it is signed out at once.</p>
      </div>

      {failed && <p className="sd-empty">{failed} <button type="button" className="btn ghost xs" onClick={load}>Try again</button></p>}
      {!data && !failed && <p className="sd-empty">Loading…</p>}

      {devices.map((d) => (
        <div className="sd-row" key={d.id}>
          <Glyph d={d} />
          <div className="sd-text">
            <div className="sd-name">
              <b>{d.name}</b>
              {d.current && <span className="sd-this">This device</span>}
            </div>
            <span className="sd-how">{deviceDetail(d)}</span>
            <span className={`sd-seen${d.active ? ' on' : ''}`} title={d.ip || undefined}>
              <i aria-hidden="true" />{d.seen} · {d.network}
            </span>
          </div>
          {!d.current && (
            <button type="button" className="sd-remove" aria-label={`Remove ${d.name}`}
              onClick={() => openRemove(d)}>Remove</button>
          )}
        </div>
      ))}

      {others > 0 && (
        <div className="sd-foot">
          <span>Lost a phone? Remove it here, then change your password.</span>
          <button type="button" className="sd-remove" onClick={openAllOut}>
            Sign out all other devices ({others})
          </button>
        </div>
      )}
    </section>

    {data && (
      <section className="sd sd-alert">
        <div className="sd-text">
          <b id="sd-alert-label">Email me when a new device signs in</b>
          <span>
            {data.can_email
              ? 'Sent to the email on your account. Only for a new phone or browser, not for everyday use.'
              : `Your ${appName()} cannot send email yet, so nothing is sent until email is set up.`}
          </span>
        </div>
        <button type="button" className={`switch${data.alerts ? ' on' : ''}`} role="switch"
          aria-checked={data.alerts} aria-labelledby="sd-alert-label"
          onClick={() => setAlerts(!data.alerts)}><span /></button>
      </section>
    )}

    {removing && (
      <Sheet title={`Remove ${removing.name}?`} size="sm" onClose={() => !busy && setRemoving(null)}>
        <div className="sd-confirm">
          <p>
            It is signed out right away. To use it again, {removing.kind === 'computer'
              ? 'someone has to sign in on it with your password'
              : 'it has to scan the QR code on this computer'}. Nothing stored on this computer is deleted.
          </p>
          <div className="sd-confirm-box">
            <span>{deviceDetail(removing)}</span>
            <span>Last used: {removing.seen.replace(/^Last used /, '').replace(/^Active now$/, 'active now')} · {removing.network.toLowerCase()}</span>
          </div>
          {passwordBox}
          <div className="sd-confirm-act">
            <button type="button" className="btn ghost" disabled={busy} onClick={() => setRemoving(null)}>Cancel</button>
            <button type="button" className="btn danger" disabled={waiting} onClick={() => remove(removing)}>
              {busy ? 'Removing…' : `Remove ${removing.name}`}
            </button>
          </div>
        </div>
      </Sheet>
    )}

    {allOut && (
      <Sheet title="Sign out all other devices?" size="sm" onClose={() => !busy && setAllOut(false)}>
        <div className="sd-confirm">
          <p>
            {others === 1 ? 'The other device is' : `All ${others} other devices are`} signed out right away.
            This one stays signed in. Each can come back by signing in with your password, or a phone by scanning the QR code.
          </p>
          {passwordBox}
          <div className="sd-confirm-act">
            <button type="button" className="btn ghost" disabled={busy} onClick={() => setAllOut(false)}>Cancel</button>
            <button type="button" className="btn danger" disabled={waiting} onClick={signOutOthers}>
              {busy ? 'Signing out…' : others === 1 ? 'Sign out 1 device' : `Sign out ${others} devices`}
            </button>
          </div>
        </div>
      </Sheet>
    )}
  </>)
}
