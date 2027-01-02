import { FreeChoice, FreeLive, type FreeInfo } from './FreeAddress'
import ConnectPhone, { PhoneIcon } from './ConnectPhone'
import SignedInDevices from './SignedInDevices'
import { useCallback, useEffect, useRef, useState } from 'react'
import { TimeField } from '../DatePicker'
import { backdropPref, setBackdropPref } from '../NatureBackdrop'
import { api, ApiError, errorMessage, tokenStore } from '../api'
import { useAuth } from '../auth'
import { useNav, useOverlayBack } from '../nav'
import { useToast } from '../toast'
import { TopBar, Sheet, Field } from '../ui'
import { IcLogout, IcLock } from '../icons'
import { getTheme, applyTheme, type Theme, ACCENTS, getAccent, applyAccent, getTopBar, getSideBar, applyBars, type Accent, type BarStyle } from '../theme'
import { fmtDateTime, fmtTime } from '../format'
import { SettingsGroup, SettingsRow, SettingsBlock, SettingsDisclosure, settingsGlyph } from '../settings'
import { appName, brand as brandStore, useBranding, type Branding } from '../branding'
import { useAppVersion } from '../appVersion'
import { ConnectionRow } from '../components/ConnectionSwitch'
import {
  BUILD_ID, checkForUpdate, clearAppCache, formatBytes, storageInfo, type StorageInfo,
} from '../maintenance'
import type { AppHost, EmailCodeSent, HostReport, StorageReport, LicenceStatus, TwoFactorStatus, WelcomeState } from '../types'
import {
  blockedReason, disable as disablePush, enable as enablePush, getSettings, isStandalone,
  saveSettings, sendTest, syncSubscription, type DeviceState, type PushSettings,
} from '../notifications'

export default function Profile() {
  const { user, logout } = useAuth()
  const { go } = useNav()
  const [theme, setTheme] = useState<Theme>(getTheme())
  const [pwOpen, setPwOpen] = useState(false)
  const [delOpen, setDelOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  // The background choice lives in localStorage, so nothing in React state
  // changes when it is set. This forces the row to redraw.
  const [, bump] = useState(0)
  const [exportScope, setExportScope] = useState<ExportScope | null>(null)
  const [brandOpen, setBrandOpen] = useState(false)
  const [webOpen, setWebOpen] = useState(false)
  const [phoneOpen, setPhoneOpen] = useState(false)
  // Bumped when the Connect window closes, so the addresses and switches under
  // it are read again: the window may just have set a web address up.
  const [devKey, setDevKey] = useState(0)
  const brand = useBranding()
  const version = useAppVersion()

  function changeTheme(t: Theme) { setTheme(t); applyTheme(t) }
  const [accent, setAccent] = useState<Accent>(getAccent())
  const [topBar, setTopBar] = useState<BarStyle>(getTopBar())
  const [sideBar, setSideBar] = useState<BarStyle>(getSideBar())
  function pickAccent(a: Accent) { setAccent(a); applyAccent(a) }
  function pickBars(top: BarStyle, side: BarStyle) { setTopBar(top); setSideBar(side); applyBars(top, side) }

  // Eight groups, one shown at a time. The screen used to be eleven sections
  // stacked into one 5,000-pixel scroll, with Appearance, Media, exports and
  // licence all at the same level; nobody could find a thing on it.
  const groups = PROFILE_GROUPS.filter((g) => g.id !== 'admin' || !!user?.can_admin)
  const wide = useWide()
  const [picked, setPicked] = useState<GroupId | null>(() => {
    const s = sessionStorage.getItem('profile.group') as GroupId | null
    return s && PROFILE_GROUPS.some((g) => g.id === s) ? s : null
  })
  function pick(id: GroupId | null) {
    setPicked(id)
    if (id) sessionStorage.setItem('profile.group', id); else sessionStorage.removeItem('profile.group')
  }
  // On a wide screen something is always open; on a phone-width screen the
  // list is the home and a group is a page on top of it.
  const open = groups.find((g) => g.id === picked) ?? (wide ? groups[0] : null)

  const signOut = (
    <button className="pf-nav pf-out" onClick={logout}>
      <span className="pf-ic"><IcLogout className="ic" /></span><span className="pf-nav-t">Sign out</span>
    </button>
  )

  const menu = (
    <nav className="pf-rail" aria-label="Profile sections">
      <button className="pf-me" onClick={() => setEditOpen(true)}>
        <Avatar size={wide ? 40 : 52} />
        <span className="pf-me-t">
          <b>{user?.name}</b>
          <small>{user?.email}</small>
          <i>{user?.can_admin ? 'Admin' : 'User'}</i>
        </span>
      </button>
      <SetupEntry onOpen={() => go('welcome')} />
      <div className="pf-navs">
        {groups.map((g) => (
          <button key={g.id} className={`pf-nav${open?.id === g.id && wide ? ' on' : ''}`}
            style={{ '--k': g.colour } as React.CSSProperties} onClick={() => pick(g.id)}>
            <span className="pf-ic">{settingsGlyph(g.icon)}</span>
            <span className="pf-nav-t">{g.label}{!wide && <small>{g.sub}</small>}</span>
            {!wide && <span className="set-chev" aria-hidden="true">›</span>}
          </button>
        ))}
      </div>
      {signOut}
    </nav>
  )

  const pane = open && (
    <section className="pf-pane" style={{ '--k': open.colour } as React.CSSProperties}>
      {!wide && <PaneBack onBack={() => pick(null)} />}
      <header className="pf-head">
        {!wide && <button className="pf-back" onClick={() => pick(null)} aria-label="Back to Profile">‹</button>}
        <span className="pf-ic big">{settingsGlyph(open.icon)}</span>
        <div><h2>{open.label}</h2><p>{open.sub}</p></div>
      </header>
      <div className="pf-body">
        {open.id === 'account' && (
          <SettingsGroup title="Sign-in">
            <SettingsRow icon="👤" tint="var(--c-loans)" label="Edit profile"
              sub="Name, photo and email" onClick={() => setEditOpen(true)} />
            <SettingsRow icon={<IcLock className="ic" />} tint="var(--c-vault)" label="Change password"
              sub="Update your account password" onClick={() => setPwOpen(true)} />
            <TwoFactorRow />
            <HouseholdRow />
            <SettingsRow icon="📋" tint="var(--c-insurance)" label="Activity log"
              sub="Everything added, edited or deleted" onClick={() => go('activity')} />
            <SettingsRow icon="🗑️" tint="#dc2626" label="Delete account"
              sub="Remove your sign-in and everything you stored" onClick={() => setDelOpen(true)} />
          </SettingsGroup>
        )}

        {open.id === 'security' && <SecurityStatus onTwoStep={() => pick('account')} />}

        {open.id === 'look' && (
          <div className="pf-looks">
            <div className="pf-opt">
              <p className="pf-ol">Mode</p>
              <div className="pf-pick three" role="radiogroup" aria-label="Mode">
                {([['light', 'Light', ''], ['dark', 'Dark', ' dark'], ['system', 'Auto', ' auto']] as const).map(([v, l, c]) => (
                  <button key={v} role="radio" aria-checked={theme === v}
                    className={`pf-pc${theme === v ? ' on' : ''}`} onClick={() => changeTheme(v)}>
                    <span className={`pf-mini${c}`}><i className="tb" /><i className="sm" /></span>{l}
                  </button>
                ))}
              </div>
            </div>
            <div className="pf-opt">
              <p className="pf-ol">Theme colour <small>{ACCENTS[accent].label}</small></p>
              <div className="pf-dots" role="radiogroup" aria-label="Theme colour">
                {(Object.keys(ACCENTS) as Accent[]).map((k) => (
                  <button key={k} role="radio" aria-checked={accent === k} title={ACCENTS[k].label}
                    className={accent === k ? 'on' : ''} onClick={() => pickAccent(k)}
                    style={{ background: ACCENTS[k].shades[1], color: ACCENTS[k].shades[1] }}>
                    {accent === k && <span>✓</span>}
                  </button>
                ))}
              </div>
            </div>
            <div className="pf-opt-row" style={{ '--acc': ACCENTS[accent].shades[1] } as React.CSSProperties}>
              <div className="pf-opt">
                <p className="pf-ol">Top bar</p>
                <div className="pf-pick">
                  <button className={`pf-pc${topBar === 'white' ? ' on' : ''}`} onClick={() => pickBars('white', sideBar)}>
                    <span className="pf-mini"><i className="tb" /><i className="sm" /></span>White</button>
                  <button className={`pf-pc${topBar === 'colour' ? ' on' : ''}`} onClick={() => pickBars('colour', sideBar)}>
                    <span className="pf-mini ctb"><i className="tb" /><i className="sm" /></span>Colour</button>
                </div>
              </div>
              <div className="pf-opt">
                <p className="pf-ol">Side menu</p>
                <div className="pf-pick">
                  <button className={`pf-pc${sideBar === 'white' ? ' on' : ''}`} onClick={() => pickBars(topBar, 'white')}>
                    <span className="pf-mini"><i className="tb" /><i className="sm" /></span>White</button>
                  <button className={`pf-pc${sideBar === 'colour' ? ' on' : ''}`} onClick={() => pickBars(topBar, 'colour')}>
                    <span className="pf-mini csm"><i className="tb" /><i className="sm" /></span>Colour</button>
                </div>
              </div>
              {/* Plain by default: photos and paperwork read best against
                  nothing. The scene stays because somebody chose it. */}
              <div className="pf-opt">
                <p className="pf-ol">Background</p>
                <div className="pf-pick">
                  <button className={`pf-pc${backdropPref() === 'plain' ? ' on' : ''}`}
                    onClick={() => { setBackdropPref('plain'); bump((n) => n + 1) }}>
                    <span className="pf-mini"><i className="tb" /><i className="sm" /></span>Plain</button>
                  <button className={`pf-pc${backdropPref() === 'scene' ? ' on' : ''}`}
                    onClick={() => { setBackdropPref('scene'); bump((n) => n + 1) }}>
                    <span className="pf-mini scene"><i className="tb" /><i className="sm" /></span>Scene</button>
                </div>
              </div>
            </div>
          </div>
        )}

        {open.id === 'notify' && <NotificationSettings onOpenHistory={() => go('notifications')} />}

        {open.id === 'devices' && <>
          {/* What is signed in, first: it is the part a person comes here to
              check after losing a phone. devKey reloads it once a phone connects. */}
          <SignedInDevices refreshKey={devKey} />
          <AccessSection key={devKey} onOpenWeb={() => setWebOpen(true)} onConnectPhone={() => setPhoneOpen(true)} />
          {/* Photos are uploaded from the Photos screen and the phone app backs
              itself up; this is the one route for an iPhone WITHOUT the app. */}
        </>}

        {open.id === 'storage' && <>
          <StorageUse />
          <SettingsGroup title="Lists">
            <SettingsRow icon="🗂️" tint="var(--c-expenses)" label="Manage lists"
              sub="Custom categories, banks and more" onClick={() => go('masters')} />
          </SettingsGroup>
          {/* One ladder: each rung carries everything the rung above it does. */}
          <SettingsGroup title="Move to another computer"
            footer="Each one includes everything above it. All of them write a folder you can copy to a USB drive - nothing is uploaded anywhere.">
            <SettingsRow icon="💾" tint="var(--c-investments)" label="My records"
              sub="Yours alone, with a copy of the app to read them"
              onClick={() => setExportScope('mine')} />
            {user?.can_admin && <>
              <SettingsRow icon="🗄️" tint="var(--c-cards)" label="Everyone's records"
                sub="Every account on this computer, and all their files"
                onClick={() => setExportScope('all')} />
              <SettingsRow icon="📦" tint="var(--c-expenses)" label="The whole installation"
                sub="Adds the source code and the licence signing keys"
                onClick={() => setExportScope('full')} />
            </>}
          </SettingsGroup>
        </>}

        {open.id === 'licence' && <>
          <MyLicence />
          <ThisApp />
          <p className="muted" style={{ textAlign: 'center', fontSize: 12, margin: '4px 0 2px' }}>
            {/* The real version, the same one the small label on every page
                shows. This line said "2.0" on every copy, whatever ran. */}
            {brand.app_name}{version ? ` ${version}` : ''} · build {BUILD_ID} · {isStandalone() ? 'installed app' : 'browser tab'}
          </p>
          {/* Name and year both read from live values: a renamed app must not
              keep asserting copyright under its old name. */}
          <p className="muted" style={{ textAlign: 'center', fontSize: 11.5, margin: 0 }}>
            © {new Date().getFullYear()} {brand.app_name}. All rights reserved.
          </p>
        </>}

        {open.id === 'admin' && (
          <SettingsGroup title="Administration" footer="Only administrators see this section.">
            <SettingsRow icon="👥" tint="var(--c-loans)" label="User management"
              sub="Create users, set permissions" onClick={() => go('admin')} />
            <SettingsRow icon="🎫" tint="var(--c-vault)" label="Licences"
              sub={`Give someone a licensed copy of ${brand.app_name}`} onClick={() => go('licences')} />
            <SettingsRow icon="🌱" tint="#C2410C" label="Growth"
              sub="New users, emails, videos and payment, with their switches" onClick={() => go('growth')} />
            <SettingsRow icon="🎨" tint="var(--c-investments)" label="App name and icon"
              sub={`Currently “${brand.app_name}”`} onClick={() => setBrandOpen(true)} />
          </SettingsGroup>
        )}
      </div>
    </section>
  )

  return (
    <div className="screen pf-screen">
      {(wide || !open) && <TopBar title="Profile" />}
      <div className={`pf${wide ? ' wide' : ''}`}>
        {(wide || !open) && menu}
        {pane}
      </div>

      {pwOpen && <ChangePassword onClose={() => setPwOpen(false)} />}
      {delOpen && <DeleteAccount onClose={() => setDelOpen(false)} />}
      {editOpen && <EditProfile onClose={() => setEditOpen(false)} />}
      {exportScope && <ExportBundle scope={exportScope} onClose={() => setExportScope(null)} />}
      {brandOpen && <BrandingSheet onClose={() => setBrandOpen(false)} />}
      {webOpen && <WebAddress onClose={() => setWebOpen(false)} />}
      {phoneOpen && <ConnectPhone
        onClose={() => { setPhoneOpen(false); setDevKey((k) => k + 1) }}
        onKeepRunning={() => {
          setPhoneOpen(false); setDevKey((k) => k + 1)
          setTimeout(() => document.getElementById('keep-running')
            ?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 150)
        }} />}
    </div>
  )
}

/** "Finish setting up": the way back to the welcome screen (screens/Welcome.tsx).
 *  The server decides who sees it: the owner of a copy, until a phone is
 *  connected and a spare copy is made. Anyone else gets nothing here. */
function SetupEntry({ onOpen }: { onOpen: () => void }) {
  const [s, setS] = useState<WelcomeState | null>(null)
  useEffect(() => {
    api<WelcomeState>('/api/welcome').then(setS).catch(() => setS(null))
  }, [])
  if (!s?.show) return null
  // The same rule the server uses for "all done": a connected phone settles
  // the address either way, so the address is only owed while no phone is in.
  const left = [
    !s.address.done && !s.phone.done && 'web address',
    !s.phone.done && 'phone',
    !s.spare.done && 'spare copy',
  ].filter(Boolean) as string[]
  return (
    <button type="button" className="wl-entry" onClick={onOpen}>
      <span className="wl-entry-ic" aria-hidden="true">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M4 11l8-7 8 7v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z" /></svg>
      </span>
      <span className="wl-entry-t">
        <b>Finish setting up</b>
        <small>{left.length === 1 ? '1 step left' : `${left.length} steps left`}: {left.join(', ')}</small>
      </span>
      <span className="wl-entry-go" aria-hidden="true">›</span>
    </button>
  )
}

type GroupId = 'account' | 'security' | 'look' | 'notify' | 'devices' | 'storage' | 'licence' | 'admin'

const PROFILE_GROUPS: { id: GroupId; label: string; sub: string; icon: string; colour: string }[] = [
  { id: 'account', label: 'Account & security', sub: 'Password, two-step, who can sign in', icon: '🔐', colour: '#2457e6' },
  { id: 'security', label: 'Security', sub: 'Your protections, and how SafeNest was checked', icon: '🛡️', colour: '#14a04a' },
  { id: 'look', label: 'Look & feel', sub: 'Theme, colour and bars', icon: '🎨', colour: '#7c4ddb' },
  { id: 'notify', label: 'Notifications', sub: 'Daily reminder and history', icon: '🔔', colour: '#e08a1e' },
  { id: 'devices', label: 'Connect devices', sub: 'Connect my phone, web address, keep it running', icon: '📶', colour: '#1d8fc4' },
  { id: 'storage', label: 'Storage & data', sub: 'Space used, lists, move to another computer', icon: '💾', colour: '#5a6478' },
  { id: 'licence', label: 'Licence & updates', sub: 'Licence, version and updates', icon: '🎫', colour: '#c2417a' },
  { id: 'admin', label: 'Administration', sub: 'Users, licences, app name', icon: '🛡️', colour: '#0f8a8a' },
]

/** Wide enough for the menu and a group side by side. */
function useWide() {
  const q = '(min-width: 900px)'
  const [wide, setWide] = useState(() => window.matchMedia(q).matches)
  useEffect(() => {
    const m = window.matchMedia(q)
    const on = () => setWide(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return wide
}

/** On a narrow screen an open group is a page: the back gesture closes it. */
function PaneBack({ onBack }: { onBack: () => void }) {
  useOverlayBack(onBack)
  return null
}

/** Avatar with initials fallback, used on the profile card and in the edit sheet. */
function Avatar({ size }: { size: number }) {
  const { user } = useAuth()
  return user?.avatar_url
    ? <img src={user.avatar_url} className="avatar-img" alt=""
        style={{ width: size, height: size }} />
    : <div className="avatar" style={{ width: size, height: size, fontSize: size * 0.34 }}>
        {user?.initials}
      </div>
}

function EditProfile({ onClose }: { onClose: () => void }) {
  const { user, refreshUser } = useAuth()
  const toast = useToast()
  const pick = useRef<HTMLInputElement>(null)
  const [name, setName] = useState(user?.name || '')
  const [busy, setBusy] = useState<'' | 'save' | 'photo' | 'remove'>('')

  const nameProblem = name.trim().length < 2 ? 'Enter at least 2 characters' : ''
  const nameChanged = name.trim() !== (user?.name || '')

  async function save() {
    // The photo uploads the moment it is picked, so changing only the photo
    // leaves nothing to send. The button used to be disabled in that case, which
    // read as the app ignoring the click: the person had just changed their
    // picture, pressed Save changes, and nothing happened at all. Closing is the
    // honest response — the work is already done.
    if (!nameChanged) { onClose(); return }
    setBusy('save')
    try {
      await api('/api/auth/profile', { method: 'PUT', body: { name: name.trim() } })
      await refreshUser()
      toast('Profile updated'); onClose()
    } catch (e) { toast(errorMessage(e, 'Could not save')) }
    finally { setBusy('') }
  }

  async function upload(files: FileList | null) {
    if (!files?.length) return
    setBusy('photo')
    try {
      const fd = new FormData()
      fd.append('file', files[0])
      const res = await fetch('/api/auth/avatar', {
        method: 'POST', headers: { Authorization: `Bearer ${tokenStore.get()}` }, body: fd,
      })
      if (!res.ok) throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail || 'Upload failed')
      await refreshUser()
      toast('Photo updated')
    } catch (e) { toast(errorMessage(e, 'Could not upload that photo')) }
    finally { setBusy('') }
  }

  async function removePhoto() {
    setBusy('remove')
    try {
      await api('/api/auth/avatar', { method: 'DELETE' })
      await refreshUser()
      toast('Photo removed')
    } catch (e) { toast(errorMessage(e, 'Could not remove the photo')) }
    finally { setBusy('') }
  }

  return (
    <Sheet title="Edit profile" onClose={onClose}>
      <input ref={pick} type="file" accept="image/*" hidden
        onChange={(e) => { upload(e.target.files); e.currentTarget.value = '' }} />

      <div className="pf-photo">
        <button className="pf-photo-btn" onClick={() => pick.current?.click()} disabled={!!busy}>
          <Avatar size={92} />
          <span className="pf-photo-edit">{busy === 'photo' ? '…' : '📷'}</span>
        </button>
        <div className="pf-photo-acts">
          <button className="btn ghost sm" onClick={() => pick.current?.click()} disabled={!!busy}>
            {user?.avatar_url ? 'Change photo' : 'Upload photo'}
          </button>
          {user?.avatar_url && (
            <button className="btn ghost sm" onClick={removePhoto} disabled={!!busy}>
              {busy === 'remove' ? '…' : 'Remove'}
            </button>
          )}
        </div>
      </div>

      <Field label="Name">
        <input className="input" value={name} onChange={(e) => setName(e.target.value)}
          placeholder="Your full name" autoFocus maxLength={120} />
      </Field>

      <Field label="Email">
        <input className="input" value={user?.email || ''} disabled readOnly />
      </Field>
      <p className="form-hint">
        Your email is your sign-in address and can only be changed by an administrator.
      </p>

      {nameChanged && nameProblem && <p className="form-hint warn">{nameProblem}</p>}
      {/* Only blocked by the name rule when the name was actually edited —
          otherwise someone whose stored name is short could never close this. */}
      <button className="btn block" disabled={(nameChanged && !!nameProblem) || !!busy}
        onClick={save}>
        {busy === 'save' ? 'Saving…' : nameChanged ? 'Save changes' : 'Done'}
      </button>
    </Sheet>
  )
}

/** Daily digest of what's due — opt-in, per device, plus the log of what was
 *  already sent.
 *
 *  The log used to be a row called "Notifications" under a heading called "My
 *  data", one section above a heading called "Notifications". Two identical
 *  labels on one screen is a coin toss, and the person who guesses wrong lands on
 *  a settings panel when they wanted a list, or the reverse.
 */
function NotificationSettings({ onOpenHistory }: { onOpenHistory: () => void }) {
  const toast = useToast()
  const [s, setS] = useState<PushSettings | null>(null)
  const [busy, setBusy] = useState<'' | 'toggle' | 'test' | 'save' | 'fix'>('')
  const blocked = blockedReason()
  // What THIS phone is really registered for. The server-side count says how many
  // devices exist, not whether this one is among them — the difference is exactly
  // where "it says on but nothing arrives" comes from.
  const [device, setDevice] = useState<DeviceState | null>(null)

  useEffect(() => { getSettings().then(setS).catch(() => setS(null)) }, [])

  const checkDevice = useCallback(async (key: string | null) => {
    setDevice(await syncSubscription(key))
  }, [])
  useEffect(() => { if (s?.enabled) checkDevice(s.publicKey) }, [s?.enabled, s?.publicKey, checkDevice])

  async function repair() {
    if (!s) return
    setBusy('fix')
    try {
      // force: tear down whatever subscription exists and build a fresh one.
      const next = await syncSubscription(s.publicKey, { force: true })
      setDevice(next)
      setS(await getSettings())
      // Show the actual reason, not a generic failure — the reason is the whole
      // point of the button.
      toast(next.subscribed ? 'This device is registered — send a test to confirm'
                            : next.problem || 'Could not register this device')
    } finally { setBusy('') }
  }

  async function toggle() {
    if (!s) return
    setBusy('toggle')
    try {
      setS(s.enabled || s.devices > 0
        ? await disablePush()
        : await enablePush(s.publicKey || ''))
      toast(s.enabled ? 'Notifications turned off' : 'Notifications on for this device')
    } catch (e) { toast(errorMessage(e, 'Could not change notifications')) }
    finally { setBusy('') }
  }

  async function patch(next: Partial<PushSettings>) {
    setBusy('save')
    try { setS(await saveSettings(next)) }
    catch (e) { toast(errorMessage(e, 'Could not save')) }
    finally { setBusy('') }
  }

  async function test() {
    setBusy('test')
    try {
      const r = await sendTest()
      toast(r.sent ? `Sent to ${r.sent} device${r.sent === 1 ? '' : 's'}` : 'Could not deliver')
    } catch (e) { toast(errorMessage(e, 'Could not send a test')) }
    finally { setBusy('') }
  }

  if (!s || !s.available) {
    return (
      <SettingsGroup title="Notifications">
        <SettingsRow icon="🔕" tint="var(--ink-faint)" label="Daily reminder unavailable"
          sub={s ? 'Push notifications aren’t configured on the server.'
                 : 'Could not read your notification settings.'} />
      <SettingsRow icon="📜" tint="var(--c-insurance)" label="Notification history"
        sub={`Everything ${appName()} has told you`} onClick={onOpenHistory} />
      </SettingsGroup>
    )
  }

  // THE DAILY SUMMARY IS ON WHENEVER THE PREF IS ON. Device count decides only
  // whether a PUSH can reach this phone; the summary still lands in the bell
  // and, where mail is set up, in the user's inbox. scheduler.py says so
  // outright — it deliberately stopped skipping users with no push device,
  // "which is every iPhone here".
  //
  // ANDing the two was reported as "daily i am getting mail ... from where it
  // is coming". With the pref on and no device registered, this switch read
  // OFF and the entire panel below it — send time, which sections, the test
  // button — was hidden, so the screen showed no sign that a daily summary
  // existed at all while one arrived every morning. The only way to stop it
  // was to press a switch that already looked off, which nobody would do.
  //
  // Keep these two separate. `on` is the state of the thing being sent;
  // `pushReaches` is whether this particular phone will hear about it.
  const on = !!s.enabled
  const pushReaches = s.enabled && s.devices > 0
  // <input type="time"> only accepts 24-hour HH:MM as its value; the label people
  // read is the 12-hour one.
  const time = `${String(s.sendHour).padStart(2, '0')}:${String(s.sendMinute).padStart(2, '0')}`
  const timeLabel = fmtTime(`2000-01-01T${time}:00`)

  return (
    <SettingsGroup title="Notifications"
      footer={on && !blocked
        ? `Sent from your own server, so it only goes out while the ${appName()} PC is on.`
        : undefined}>
      <SettingsRow icon="🔔" tint="var(--c-reminders)" label="Daily reminder"
        sub={on
          // Say where it actually goes. "One summary each day" was true and
          // unhelpful to somebody wondering why an email keeps arriving.
          ? `One summary each day at ${timeLabel} IST` +
            (pushReaches ? '' : ' — by email and in the app, no device registered')
          : 'Get told what’s due, once a day'}
        right={
          <button className={`switch${on ? ' on' : ''}`} onClick={toggle}
            disabled={!!busy || !!blocked} role="switch" aria-checked={on} aria-label="Daily reminder">
            <span />
          </button>
        } />

      {blocked && <SettingsBlock><p className="form-hint warn" style={{ margin: 0 }}>{blocked}</p></SettingsBlock>}

      {on && !blocked && device && (
        device.subscribed
          ? <SettingsRow icon="✓" tint="var(--ok)" label="This device is registered"
              sub={`${s.devices} device${s.devices === 1 ? '' : 's'} will receive alerts`} />
          : <SettingsRow icon="!" tint="var(--danger)" label="This device is NOT registered"
              sub={device.problem || 'Alerts are being sent but cannot reach this phone.'}
              right={<button className="btn ghost sm" disabled={!!busy} onClick={repair}>
                {busy === 'fix' ? 'Fixing…' : 'Fix'}</button>} />
      )}

      {on && !blocked && (
        <>
          <SettingsRow icon="🕗" tint="var(--c-todo)" label="Send at" right={
            <TimeField className="notif-time" value={time}
              onChange={(v) => {
                const [h, m] = v.split(':').map(Number)
                if (!Number.isNaN(h)) patch({ sendHour: h, sendMinute: m || 0 })
              }} />
          } />

          <SettingsBlock>
            <div className="notif-checks">
              {([
                ['includeBills', 'Card bills & loan EMIs'],
                ['includeReminders', 'Reminders & tasks'],
                ['includeExpiry', 'Policy renewals & document expiry'],
              ] as const).map(([key, label]) => (
                <button key={key} className={`notif-check${s[key] ? ' on' : ''}`}
                  disabled={!!busy} onClick={() => patch({ [key]: !s[key] })}>
                  <span className="tick">{s[key] ? '✓' : ''}</span>{label}
                </button>
              ))}
            </div>
          </SettingsBlock>

          <SettingsRow icon="✉️" tint="var(--c-insurance)"
            label={busy === 'test' ? 'Sending…' : 'Send a test notification'}
            sub={s.devices > 1 ? `${s.devices} devices enrolled` : undefined}
            onClick={busy ? undefined : test} />
        </>
      )}

      <SettingsRow icon="📧" tint="var(--c-cards)" label="Email me about card bills"
        sub="When a bill is ready, 3 days before, and on the due day"
        right={<button className={`notif-check${s.emailBills !== false ? ' on' : ''}`} style={{ border: 0 }}
          aria-pressed={s.emailBills !== false} aria-label="Email me about card bills" disabled={!!busy}
          onClick={() => patch({ emailBills: s.emailBills === false })}>
          <span className="tick">{s.emailBills !== false ? '✓' : ''}</span></button>} />

      <SettingsRow icon="📜" tint="var(--c-insurance)" label="Notification history"
        sub={`Everything ${appName()} has told you`} onClick={onOpenHistory} />
    </SettingsGroup>
  )
}

interface SysStatus {
  version: string
  cdnPurge: { available: boolean; isAdmin: boolean; targets: number }
}

/* ---------- Move to another computer ---------- */

export type ExportPlatform = 'windows' | 'mac'
export type ExportScope = 'mine' | 'all' | 'full'

interface ExportJob {
  state: 'idle' | 'running' | 'done' | 'error' | 'busy'
  step: string
  percent: number
  error: string | null
  default_path: string
  by?: string | null
  scope?: ExportScope | null
  result: {
    folder: string
    bytes: number
    with_data: boolean
    database: boolean
    media_files: number
    platform: ExportPlatform
    scope: ExportScope
    rows?: number
    unreadable_vault_fields?: number
    zip?: string
    zip_bytes?: number
    /** The exact launcher filename the build produced. It carries the app's
     *  current name, so it must come from the server rather than be guessed
     *  here — a guess would name a file the customer does not have. */
    launcher?: string
    app_name?: string
  } | null
}

interface ExportLogRow {
  id: number
  at: string | null
  by: string
  mine: boolean
  platform: ExportPlatform | null
  scope: ExportScope
  state: string
  error: string | null
  with_data: boolean
  path: string | null
  name: string | null
  exists: boolean
  bytes: number | null
  media_files: number | null
}

/** Last path segment, for either separator — the server may be Windows or Unix. */
const baseName = (p?: string | null) => (p || '').split(/[\\/]/).pop() || (p || '')

/**
 * Copies text to the clipboard. The modern API needs a secure context, which a
 * plain http:// LAN address is not — so there's a fallback, and if both fail the
 * text is selected instead so a long-press can copy it by hand.
 */
function CopyButton({ value, label = 'Copy' }: { value: string; label?: string }) {
  const toast = useToast()
  const [copied, setCopied] = useState(false)

  async function copy() {
    let done = false
    try {
      await navigator.clipboard.writeText(value)
      done = true
    } catch {
      const ta = document.createElement('textarea')
      ta.value = value
      ta.setAttribute('readonly', '')
      ta.style.cssText = 'position:fixed;top:0;left:0;opacity:0'
      document.body.appendChild(ta)
      ta.select()
      try { done = document.execCommand('copy') } catch { done = false }
      ta.remove()
    }
    if (done) {
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2000)
    } else {
      toast('Could not copy — press and hold the path to select it')
    }
  }

  return (
    <button className={`btn ghost sm exp-copy${copied ? ' ok' : ''}`} onClick={copy}>
      {copied ? '✓ Copied' : `⧉ ${label}`}
    </button>
  )
}

/** Past exports, so you can find a folder you made earlier without redoing it. */
function ExportLog({ refreshKey }: { refreshKey: number }) {
  const [rows, setRows] = useState<ExportLogRow[] | null>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    api<{ items: ExportLogRow[] }>('/api/system/export/history')
      .then((d) => setRows(d.items)).catch(() => setRows([]))
  }, [refreshKey])

  if (!rows || rows.length === 0) return null
  const shown = open ? rows : rows.slice(0, 3)

  return (
    <div style={{ marginTop: 18 }}>
      <div className="section-title" style={{ marginTop: 0 }}>Previous exports</div>
      <div className="list">
        {shown.map((r) => (
          <div key={r.id} className="card exp-log">
            <div className="exp-log-top">
              <span className="exp-log-ic">{r.platform === 'mac' ? '🍎' : '🪟'}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div className="exp-log-name">{r.name || (r.state === 'error' ? 'Failed' : '—')}</div>
                <div className="exp-log-sub">
                  {fmtDateTime(r.at)}
                  {!r.mine && ` · ${r.by}`}
                  {r.scope === 'mine' ? ' · own data' : ' · everything'}
                </div>
              </div>
              {r.state === 'error'
                ? <span className="pill danger">Failed</span>
                : !r.exists
                  ? <span className="pill muted" style={{ whiteSpace: 'nowrap' }}>Removed</span>
                  : <span className="muted" style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                      {r.bytes ? formatBytes(r.bytes) : ''}
                    </span>}
            </div>
            {r.state === 'error' && r.error && (
              <div className="exp-log-err">{r.error}</div>
            )}
            {r.path && r.exists && (
              <>
                <div className="exp-path">{r.path}</div>
                <CopyButton value={r.path} label="Copy path" />
              </>
            )}
            {r.path && !r.exists && r.state !== 'error' && (
              <div className="exp-log-gone">
                No longer on this computer — it was moved or deleted. Create a new copy
                if you need it again.
              </div>
            )}
          </div>
        ))}
      </div>
      {rows.length > 3 && (
        <button className="btn ghost sm block" style={{ marginTop: 10 }}
          onClick={() => setOpen((o) => !o)}>
          {open ? 'Show fewer' : `Show all ${rows.length}`}
        </button>
      )}
      <p className="muted" style={{ fontSize: 11.5, marginTop: 10, lineHeight: 1.5 }}>
        These folders stay on the {appName()} computer until you delete them. Each one holds
        real data — remove the ones you no longer need.
      </p>
    </div>
  )
}

/**
 * Builds a USB-ready copy of the app on the machine that runs it. The work happens
 * on the server (thousands of files, minutes long), so this starts the job and then
 * polls — closing the sheet, or the phone sleeping, doesn't interrupt it.
 *
 * `spare` is the same tool under the name the welcome screen gives it: "Make a
 * spare copy". The copy is identical; only the words change, from moving house
 * to keeping a copy safe, and the kind of computer is filled in (this one)
 * because a spare copy is most often opened on a computer like the one it
 * came from.
 */
export function ExportBundle({ scope, onClose, spare }: {
  scope: ExportScope; onClose: () => void
  spare?: { platform: ExportPlatform | '' }
}) {
  const toast = useToast()
  const [platform, setPlatform] = useState<ExportPlatform | ''>(spare?.platform || '')
  const [withData, setWithData] = useState(true)
  const [job, setJob] = useState<ExportJob | null>(null)
  const [starting, setStarting] = useState(false)
  // Whether this device can actually receive a "your copy is ready" push. Offering
  // the choice without checking would promise an alert that never arrives.
  const [push, setPush] = useState<PushSettings | null>(null)
  const [notify, setNotify] = useState(true)
  // Only asked for on a publisher move, and never stored. It protects the licence
  // signing key, which is the one thing in the bundle that is the business rather
  // than the data.
  const [passphrase, setPassphrase] = useState('')
  useEffect(() => { getSettings().then(setPush).catch(() => setPush(null)) }, [])
  const canNotify = !!push?.available && !!push?.enabled && (push?.devices ?? 0) > 0

  const mine = scope === 'mine'
  const full = scope === 'full'
  const running = job?.state === 'running'

  // Which screen the sheet is on. The job state lives on the SERVER and outlives
  // the sheet, so without this the completion screen came back every time you
  // reopened — showing a folder you may since have deleted, with no route back to
  // the form. Opening the sheet always starts on the form; the result is only
  // shown for a build watched from here, or one already running on arrival.
  const [phase, setPhase] = useState<'form' | 'watch'>('form')

  // Bumped when a job finishes, so the history below reloads with the new entry.
  const [logKey, setLogKey] = useState(0)

  // Poll while a build is in flight. Picks up a job already running from another
  // device, too — the state lives on the server, not in this sheet.
  useEffect(() => {
    let alive = true
    let wasRunning = false
    let first = true
    const tick = () => api<ExportJob>('/api/system/export')
      .then((j) => {
        if (!alive) return
        setJob(j)
        // A build already under way when the sheet opens is worth showing.
        if (first && (j.state === 'running' || j.state === 'busy')) setPhase('watch')
        first = false
        if (wasRunning && j.state !== 'running') setLogKey((k) => k + 1)
        wasRunning = j.state === 'running'
      })
      .catch(() => {})
    tick()
    const id = window.setInterval(() => { if (alive) tick() }, 2000)
    return () => { alive = false; window.clearInterval(id) }
  }, [])

  async function start() {
    if (!platform) return
    setStarting(true)
    try {
      const j = await api<ExportJob>('/api/system/export', {
        method: 'POST',
        body: {
          platform, include_data: withData, scope, notify: notify && canNotify,
          ...(scope === 'full' ? { passphrase } : {}),
        },
      })
      setJob(j)
      setPhase('watch')
    } catch (e) { toast(errorMessage(e, 'Could not start the export')) }
    finally { setStarting(false) }
  }

  const done = phase === 'watch' && job?.state === 'done' && job.result
  const built = job?.result
  // A Mac bundle is delivered as a zip: it's the only container that carries the
  // launcher's executable bit across Windows and a USB stick, so Finder will run it.
  const isMac = built?.platform === 'mac'
  const carry = isMac && built?.zip ? built.zip : built?.folder
  const carrySize = isMac && built?.zip_bytes ? built.zip_bytes : built?.bytes
  const launcher = built?.launcher
    || (isMac ? `Start ${appName()} (Mac).command` : `Start ${appName()} (Windows).bat`)
  const title = spare ? 'Make a spare copy'
    : mine ? 'Copy my records'
      : full ? 'Copy the whole installation' : "Copy everyone's records"

  // Another person's export is reported as "busy" with no detail — their folder
  // path and row counts aren't ours to display.
  if (phase === 'watch' && job?.state === 'busy') {
    return (
      <Sheet title={title} onClose={onClose}>
        <div style={{ textAlign: 'center', fontSize: 36, marginBottom: 8 }}>⏳</div>
        <p style={{ fontSize: 14, textAlign: 'center' }}>
          {job.by ? `${job.by} is` : 'Someone else is'} exporting right now.
        </p>
        <p className="muted" style={{ fontSize: 13, textAlign: 'center', marginTop: 8 }}>
          Only one export can run at a time. Try again in a few minutes.
        </p>
        <button className="btn ghost block" style={{ marginTop: 16 }} onClick={onClose}>Close</button>
      </Sheet>
    )
  }

  return (
    <Sheet title={title} onClose={onClose}>
      {done ? (
        <>
          <div style={{ textAlign: 'center', fontSize: 40, marginBottom: 6 }}>✅</div>
          <p style={{ fontSize: 14, textAlign: 'center', marginBottom: 14 }}>
            Your {spare ? 'spare copy' : 'copy'} is ready on the {appName()} computer.
          </p>
          <div className="card" style={{ padding: 12, marginBottom: 14 }}>
            <div className="muted" style={{ fontSize: 12 }}>Name</div>
            <div style={{ fontWeight: 800, fontSize: 14, overflowWrap: 'anywhere' }}>
              {baseName(carry)}
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
              Full path on the {appName()} computer
            </div>
            <div className="exp-path">{carry}</div>
            <CopyButton value={carry || ''} label="Copy full path" />
            <div className="muted" style={{ fontSize: 12, marginTop: 10 }}>
              {formatBytes(carrySize || 0)}
              {built!.with_data
                ? ` · ${built!.media_files.toLocaleString()} photos & documents`
                : ' · no data included'}
            </div>
          </div>
          {spare ? (
            <ol className="exp-steps">
              <li>On the {appName()} computer, copy that {isMac ? 'zip file' : 'folder'} onto
                  a USB drive.</li>
              <li>Keep the drive somewhere safe, away from this computer.</li>
              <li>If this computer ever breaks: copy it from the drive to another
                  computer{isMac ? ', double-click the zip to unpack it,' : ','} open the
                  folder and double-click <b>{launcher}</b>. Everything comes back.
                  {isMac && <> If macOS says it's from an unidentified developer,
                  right-click it → <b>Open</b> → <b>Open</b>.</>}</li>
            </ol>
          ) : (
            <ol className="exp-steps">
              <li>On the {appName()} computer, copy that {isMac ? 'zip file' : 'folder'} onto
                  a USB drive.</li>
              <li>Plug the drive into the other computer and copy it across.</li>
              {isMac && <li>Double-click the zip to unpack it.</li>}
              <li>Open the folder and double-click <b>{launcher}</b>.
                  {isMac && <> If macOS says it's from an unidentified developer,
                  right-click it → <b>Open</b> → <b>Open</b>.</>}</li>
              <li>It asks a few questions — including your web address if you want to
                  reach it from outside the house — then starts on its own.</li>
            </ol>
          )}
          {isMac && (
            <p className="form-hint" style={{ marginTop: 12 }}>
              Use the zip rather than the folder. macOS needs the launcher marked as
              runnable, and only the zip carries that across from Windows.
            </p>
          )}
          {built!.with_data && (
            <p className="form-hint warn" style={{ marginTop: 12 }}>
              This holds {built!.scope === 'mine' ? 'your files' : "every account's files"} and
              the key the vault is encrypted with. {spare
                ? 'Keep the drive where only you can reach it, and never send the copy by email or put it in a shared cloud folder.'
                : 'Move it on a USB drive, not by email or a shared cloud folder, and delete the copy from the drive once it\'s in place.'}
            </p>
          )}
          {!!built!.unreadable_vault_fields && (
            <p className="form-hint" style={{ marginTop: 10 }}>
              {built!.unreadable_vault_fields} vault entr
              {built!.unreadable_vault_fields === 1 ? 'y' : 'ies'} could not be re-locked
              because {built!.unreadable_vault_fields === 1 ? 'it is' : 'they are'} already
              unreadable on this server. Everything else came across.
            </p>
          )}
          <div style={{ display: 'flex', gap: 10, marginTop: 14 }}>
            <button className="btn ghost block" onClick={() => { setPlatform(''); setPhase('form') }}>
              Create another
            </button>
            <button className="btn block" onClick={onClose}>Done</button>
          </div>
          <ExportLog refreshKey={logKey} />
        </>
      ) : (phase === 'watch' && running) ? (
        <>
          <p style={{ fontSize: 14, marginBottom: 12 }}>{job!.step || 'Working…'}</p>
          <div className="exp-bar"><span style={{ width: `${Math.max(3, job!.percent)}%` }} /></div>
          <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
            {job!.percent}% · this takes a few minutes with a large gallery. It runs on the
            {appName()} computer, so you can close this — or the whole app — and it keeps going.
          </p>
          <p className="form-hint" style={{ marginTop: 10 }}>
            {notify && canNotify
              ? '🔔 You’ll get a notification when it’s ready.'
              : 'No notification was requested — reopen this screen to check on it.'}
          </p>
          <button className="btn ghost block" style={{ marginTop: 14 }} onClick={onClose}>
            Close and let it run
          </button>
        </>
      ) : (
        <>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 14 }}>
            {spare
              ? `Makes a folder on the ${appName()} computer that holds ${mine ? 'your' : "every account's"} photos, files and records, with a copy of ${appName()} to open them. Copy that folder to a USB drive and keep it somewhere safe.`
              : mine
              ? `Makes a complete copy of ${appName()} containing only your own data, ready to run on your own computer.`
              : full
                ? `Everything needed to BE ${appName()} on another machine: the source code, the data, and the keys that issue licences.`
                : `Makes a complete copy of ${appName()} — every account and all their data — ready to run on another computer.`}
          </p>
          {full && (
            <>
              <div className="card" style={{ padding: 12, marginBottom: 14 }}>
                <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 6 }}>
                  What this adds over “Move everything”
                </div>
                <div className="muted" style={{ fontSize: 12.5, lineHeight: 1.6 }}>
                  The web app’s source (so the screens can be changed), the packaging
                  tools (so customer copies can be built), the install scripts and the
                  tunnel config — and the licence <b>signing key</b>. Without that key the
                  other machine runs {appName()} perfectly and cannot issue a single
                  licence, or serve the customers you already have.
                </div>
              </div>
              <div className="section-title" style={{ marginTop: 0 }}>Passphrase</div>
              <input className="input" type="password" value={passphrase} autoComplete="new-password"
                placeholder="At least 12 characters"
                onChange={(e) => setPassphrase(e.target.value)} />
              <p className="form-hint warn" style={{ marginTop: 8, marginBottom: 14 }}>
                The signing key is encrypted with this and it is stored nowhere else —
                not here, not in the bundle. Lose it and that half of the move is gone.
                Anyone who has both the bundle and this passphrase can issue licences
                for {appName()}.
              </p>
            </>
          )}
          {mine && (
            <div className="card" style={{ padding: 12, marginBottom: 14 }}>
              <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 6 }}>{spare ? 'What is in it' : 'What comes with you'}</div>
              <div className="muted" style={{ fontSize: 12.5, lineHeight: 1.6 }}>
                Your photos, documents, expenses, loans, cards, policies, investments,
                reminders, tasks and vault — and nothing belonging to anyone else.
                Your vault is re-locked with a new key made just for your copy, and you
                sign in with the same email and password.
              </div>
            </div>
          )}

          <div className="section-title" style={{ marginTop: 0 }}>
            {spare ? 'Which kind of computer would open it?' : 'Which computer is it for?'}
          </div>
          <div className="exp-picker">
            {(['windows', 'mac'] as ExportPlatform[]).map((p) => (
              <button key={p} className={`exp-choice${platform === p ? ' on' : ''}`}
                onClick={() => setPlatform(p)}>
                <span className="exp-ic">{p === 'windows' ? '🪟' : '🍎'}</span>
                <span>{p === 'windows' ? 'Windows' : 'Mac'}</span>
              </button>
            ))}
          </div>

          {/* A spare copy with nothing in it is not one, so the switch is not offered. */}
          {!spare && (
            <label className="exp-toggle">
              <input type="checkbox" checked={withData} onChange={(e) => setWithData(e.target.checked)} />
              <span>
                <b>{mine ? 'Include my data' : "Include everyone's data"}</b>
                <span className="muted" style={{ display: 'block', fontSize: 12 }}>
                  Photos, documents, records and vault. Turn off for a clean, empty copy.
                </span>
              </span>
            </label>
          )}

          <label className={`exp-toggle${canNotify ? '' : ' off'}`} style={{ marginTop: 10 }}>
            <input type="checkbox" checked={notify && canNotify} disabled={!canNotify}
              onChange={(e) => setNotify(e.target.checked)} />
            <span>
              <b>Tell me when it's ready</b>
              <span className="muted" style={{ display: 'block', fontSize: 12 }}>
                {canNotify
                  ? 'Sends a notification to your phone so you don’t have to keep this open.'
                  : 'Turn on Notifications above to use this. Without it, reopen this screen to check.'}
              </span>
            </span>
          </label>

          {job?.state === 'error' && (
            <p className="form-hint err" style={{ marginTop: 12 }}>{job.error}</p>
          )}

          <button className="btn block" style={{ marginTop: 14 }}
            disabled={!platform || starting || (full && passphrase.length < 12)}
            onClick={start}>
            {starting ? 'Starting…'
              : !platform ? 'Choose Windows or Mac'
              : full && passphrase.length < 12 ? 'Enter a passphrase of 12+ characters'
              : spare ? 'Make the spare copy' : 'Create the copy'}
          </button>
          <p className="muted" style={{ fontSize: 12, marginTop: 10 }}>
            It will be saved on the {appName()} computer at<br />
            <b style={{ overflowWrap: 'anywhere' }}>{job?.default_path || '…'}</b>
          </p>
          <ExportLog refreshKey={logKey} />
        </>
      )}
    </Sheet>
  )
}

/** What is running, where, and whether it is current.
 *
 *  Merged from two adjacent sections. "This computer" listed the machine, its
 *  Wi-Fi address, its web address, the records path and a first-seen timestamp;
 *  "App & updates" listed the build, the cache and the update button. Three of
 *  those five rows were printed elsewhere on the same screen — the Wi-Fi and web
 *  addresses in the access section above, the records path now in Storage — so
 *  what is left is the part only this section says.
 *
 *  Also the commonest PWA failure lives here: a stale cached build, and the
 *  self-service fix for it.
 */
function ThisApp() {
  const toast = useToast()
  const [info, setInfo] = useState<StorageInfo | null>(null)
  const [sys, setSys] = useState<SysStatus | null>(null)
  const [busy, setBusy] = useState<'' | 'check' | 'clear' | 'purge'>('')
  const [confirmClear, setConfirmClear] = useState(false)

  const refresh = useCallback(() => { storageInfo().then(setInfo) }, [])
  useEffect(() => {
    refresh()
    api<SysStatus>('/api/system/status').then(setSys).catch(() => setSys(null))
  }, [refresh])

  async function update() {
    setBusy('check')
    try {
      const found = await checkForUpdate()
      if (found) { toast('New version found · reloading'); return } // reload is imminent
      toast("You're on the latest version")
    } catch { toast('Could not check for updates') }
    finally { setBusy('') }
  }

  async function clear() {
    setBusy('clear')
    try {
      await clearAppCache()
      toast('Cache cleared · reloading')
      setTimeout(() => location.reload(), 600)
    } catch { toast('Could not clear the cache'); setBusy('') }
  }

  async function purge() {
    setBusy('purge')
    try {
      const r = await api<{ count: number }>('/api/system/purge-cdn', { method: 'POST' })
      toast(`Purged ${r.count} file${r.count === 1 ? '' : 's'} from the CDN`)
    } catch (e) { toast(e instanceof ApiError ? e.message : 'Purge failed') }
    finally { setBusy('') }
  }

  const showPurge = sys?.cdnPurge.isAdmin && sys.cdnPurge.available

  return (
    <>
      <SettingsGroup title="This app"
        footer="If the app looks out of date or a new feature is missing, clear the cached data — it reloads the latest version without signing you out.">
        {/* The installed program's own version, and the update for it. First,
            because it is the only row here anyone comes looking for. */}
        <AppUpdateRow />
        <HostRows />
        <SettingsRow icon="⟳" tint="var(--c-insurance)"
          label={busy === 'check' ? 'Checking…' : 'Refresh the web app'}
          sub="Reloads this page's files; does not change the installed program"
          onClick={busy ? undefined : update} />

        {/* The browser-cache internals. Three rows and two destructive buttons
            that matter once, on the day the app is showing yesterday's build. The
            build id itself is in the footer at the bottom of the screen, which is
            where a version number belongs and where it already was — this section
            was printing it a second time. */}
        <SettingsDisclosure icon="▤" tint="var(--ink-faint)" label="Offline &amp; cached data"
          value={info ? (info.usedBytes === null ? '—' : formatBytes(info.usedBytes)) : '…'}>
          <SettingsRow icon="☁" tint={info?.hasWorker ? 'var(--ok)' : 'var(--ink-faint)'}
            label="Offline mode"
            sub={info?.hasWorker ? 'Saved pages open without a connection' : 'Not registered on this device'}
            value={info?.hasWorker ? 'Active' : 'Off'} />
          {info?.usedBytes === null && (
            <SettingsRow icon="?" tint="var(--ink-faint)" label="Cache size"
              sub="This browser does not report it" />
          )}
          <SettingsRow icon="🧹" tint="var(--warn)" label="Clear cached data"
            sub="Reloads the newest version; nothing on the server is deleted"
            onClick={busy ? undefined : () => setConfirmClear(true)} />
          {showPurge && (
            <SettingsRow icon="☁" tint="var(--c-documents)"
              label={busy === 'purge' ? 'Purging…' : 'Purge CDN cache'}
              sub="Force every device to fetch the newest build"
              onClick={busy ? undefined : purge} />
          )}
        </SettingsDisclosure>
      </SettingsGroup>

      {confirmClear && (
        <Sheet title="Clear cached data?" onClose={() => setConfirmClear(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 14 }}>
            Removes the offline copy of the app and its saved pages, then reloads the newest
            version. You’ll stay signed in and <b>nothing on the server is deleted</b>.
          </p>
          <p className="muted" style={{ fontSize: 12.5, marginBottom: 16 }}>
            Any photo uploads still waiting in the queue will be cleared — re-pick those photos
            afterwards. Offline access rebuilds itself as you use the app.
          </p>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn ghost block" onClick={() => setConfirmClear(false)}>Cancel</button>
            <button className="btn danger block" disabled={busy === 'clear'} onClick={clear}>
              {busy === 'clear' ? 'Clearing…' : 'Clear & reload'}
            </button>
          </div>
        </Sheet>
      )}
    </>
  )
}

function ChangePassword({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const [cur, setCur] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  const MIN_LEN = 12 // must match backend security.MIN_PASSWORD_LEN
  const mismatch = confirm.length > 0 && next !== confirm
  const valid = cur && next.length >= MIN_LEN && next === confirm

  async function submit() {
    setErr(''); setBusy(true)
    try {
      // Changing the password revokes every existing token, so adopt the fresh one
      // the server hands back — otherwise this tab logs itself out.
      const r = await api<{ token?: string }>('/api/auth/change-password', {
        method: 'POST', body: { current_password: cur, new_password: next },
      })
      if (r?.token) tokenStore.set(r.token)
      toast('Password changed · other devices signed out'); onClose()
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Could not change password')
    } finally { setBusy(false) }
  }

  return (
    <Sheet title="Change password" onClose={onClose}>
      <Field label="Current password">
        <input className="input" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} placeholder="••••••••" />
      </Field>
      <Field label="New password">
        <input className="input" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} placeholder={`At least ${MIN_LEN} characters`} />
      </Field>
      <Field label="Confirm new password">
        <input className="input" type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="Re-enter new password" />
      </Field>
      {next.length > 0 && next.length < MIN_LEN && <p className="pill warn" style={{ width: '100%', justifyContent: 'center', padding: 9, marginBottom: 10 }}>New password needs at least {MIN_LEN} characters</p>}
      {mismatch && <p className="pill danger" style={{ width: '100%', justifyContent: 'center', padding: 9, marginBottom: 10 }}>Passwords don’t match</p>}
      {err && <p className="pill danger" style={{ width: '100%', justifyContent: 'center', padding: 10, marginBottom: 10 }}>{err}</p>}
      <button className="btn block" disabled={!valid || busy} onClick={submit}>{busy ? 'Saving…' : 'Update password'}</button>
    </Sheet>
  )
}

type SecurityReport = {
  account: { two_factor: boolean; recovery_left: number | null }
  audit: {
    checked: string; passed: number; waiting: number; accepted: number; failing: number; total: number
    categories: { key: string; label: string; passed: number; total: number; note: string }[]
    disclaimer: string
  }
}

/** Profile › Security: this account's protections first (the part the person
 *  can act on), then the result of the last audit of SafeNest itself. */
function SecurityStatus({ onTwoStep }: { onTwoStep: () => void }) {
  const [r, setR] = useState<SecurityReport | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    api<SecurityReport>('/api/auth/security').then(setR)
      .catch((e) => setErr(errorMessage(e, 'Could not load the security status')))
  }, [])
  if (err) return <p className="form-hint warn">{err}</p>
  if (!r) return <p className="muted">Loading…</p>

  const host = location.hostname
  const local = host === 'localhost' || host === '127.0.0.1' || /^(10|192\.168|172\.(1[6-9]|2\d|3[01]))\./.test(host)
  const https = location.protocol === 'https:'
  const two = r.account.two_factor
  const on = [true, two, https || local].filter(Boolean).length
  const a = r.audit
  const pct = (n: number) => `${(100 * n / a.total).toFixed(1)}%`
  const checked = new Date(a.checked + 'T00:00:00').toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })

  return <>
    <SettingsGroup title={`Your account · ${on} of 3 protections on`}>
      <SettingsRow icon={<IcLock className="ic" />} tint="var(--c-vault)" label="Password"
        sub="At least 12 characters. Changing it signs out every other device."
        right={<span className="pill ok">On</span>} />
      <SettingsRow icon="📱" tint="#2457e6" label="Two-step sign-in"
        sub={two ? `A code as well as your password${r.account.recovery_left != null ? ` · ${r.account.recovery_left} recovery codes left` : ''}`
          : 'Off. Anyone with your password can sign in.'}
        onClick={two ? undefined : onTwoStep}
        right={two ? <span className="pill ok">On</span> : <span className="pill warn">Turn on</span>} />
      <SettingsRow icon="🔒" tint="#0e9f9a" label="Secure connection"
        sub={https ? 'This page is using HTTPS' : local ? 'On your home network' : 'Not encrypted. Use your https:// address.'}
        right={https || local ? <span className="pill ok">On</span> : <span className="pill danger">Off</span>} />
    </SettingsGroup>

    <SettingsGroup title="SafeNest itself" footer={`Last checked ${checked}. ${a.disclaimer}`}>
      <SettingsBlock>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, flexWrap: 'wrap' }}>
            <b style={{ fontSize: 34, lineHeight: 1, fontVariantNumeric: 'tabular-nums' }}>{a.passed}</b>
            <span className="muted">of {a.total} checks passed · {a.failing} failing</span>
          </div>
          <div aria-hidden="true" style={{ display: 'flex', height: 10, borderRadius: 5, overflow: 'hidden', background: 'var(--line)' }}>
            <i style={{ width: pct(a.passed), background: 'var(--ok)' }} />
            <i style={{ width: pct(a.waiting), background: 'var(--warn)' }} />
            <i style={{ width: pct(a.accepted), background: 'var(--ink-soft)', opacity: .5 }} />
          </div>
          <p className="muted" style={{ margin: 0, fontSize: 13 }}>
            {a.waiting} waiting on a store or account setting · {a.accepted} accepted with a reason
          </p>
        </div>
      </SettingsBlock>
      {a.categories.map((c) => (
        <SettingsRow key={c.key} icon="✓" tint={c.passed === c.total ? 'var(--ok)' : 'var(--warn)'}
          label={c.label} sub={c.note}
          right={<span className={`pill ${c.passed === c.total ? 'ok' : 'warn'}`}>{c.passed} of {c.total}</span>} />
      ))}
    </SettingsGroup>
  </>
}

/** Deleting your own account — required by both app stores. The server says
 *  first whether this account may go (the owner and the last administrator
 *  may not), and what goes with it, so nobody types a password to be refused. */
function DeleteAccount({ onClose }: { onClose: () => void }) {
  const { logout } = useAuth()
  const [info, setInfo] = useState<{ allowed: boolean; reason: string | null
    summary: { totalRows: number; files: number; bytes: number } } | null>(null)
  const [loadErr, setLoadErr] = useState('')
  const [password, setPassword] = useState('')
  const [word, setWord] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api<typeof info>('/api/auth/delete-account').then(setInfo)
      .catch((e) => setLoadErr(errorMessage(e, 'Could not check this account')))
  }, [])

  const ready = !!info?.allowed && !!password && word.trim().toUpperCase() === 'DELETE'

  async function submit() {
    if (!ready || busy) return
    setErr(''); setBusy(true)
    try {
      await api('/api/auth/delete-account', { method: 'POST', body: { password, confirm: word } })
      logout()
    } catch (e) {
      setErr(errorMessage(e, 'Could not delete the account')); setBusy(false)
    }
  }

  return (
    <Sheet title="Delete account" onClose={onClose} size="sm">
      {!info && !loadErr && <p className="muted">Checking…</p>}
      {loadErr && <p className="form-hint warn">{loadErr}</p>}
      {info && !info.allowed && (
        <p className="nf-where flush" style={{ whiteSpace: 'normal' }}>
          {info.reason} To remove everything, uninstall the app from the computer it runs on, or contact support.
        </p>
      )}
      {info?.allowed && (
        <form className="nf-form" onSubmit={(e) => { e.preventDefault(); submit() }}>
          <p className="nf-where flush" style={{ whiteSpace: 'normal' }}>
            This permanently deletes your sign-in and everything you stored
            {info.summary.totalRows || info.summary.files
              ? ` — ${info.summary.totalRows} records and ${info.summary.files} files (${formatBytes(info.summary.bytes)})`
              : ''}. It cannot be undone. Download a copy first from Storage › My records if you want one.
          </p>
          <label className="nf-field">
            <span>Your password</span>
            <input id="del-pw" className="input" type="password" autoComplete="current-password"
              value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" />
          </label>
          <label className="nf-field">
            <span>Type DELETE to confirm</span>
            <input id="del-word" className="input" autoCapitalize="characters" value={word}
              onChange={(e) => setWord(e.target.value)} placeholder="DELETE" />
          </label>
          {err && <p className="form-hint warn" style={{ margin: 0 }}>{err}</p>}
          <div className="nf-acts">
            <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
            <button type="submit" className="btn danger" disabled={!ready || busy}>
              {busy ? 'Deleting…' : 'Delete my account'}
            </button>
          </div>
        </form>
      )}
    </Sheet>
  )
}

// ---------------------------------------------------------------- this computer
const PLATFORM: Record<string, { icon: string; name: string; tint: string }> = {
  windows: { icon: '🪟', name: 'Windows', tint: 'var(--c-expenses)' },
  mac: { icon: '🍎', name: 'Mac', tint: 'var(--ink-faint)' },
  linux: { icon: '🐧', name: 'Linux', tint: 'var(--c-reminders)' },
}

function hostLabel(h: AppHost) {
  return `${PLATFORM[h.platform]?.name ?? h.platform} · ${h.hostname}`
}

/** Which machine is answering, and every machine that has answered before.
 *
 *  the app travels — to a Mac, to an external drive, to a replacement laptop —
 *  and from a phone all of those look the same. When two copies end up serving
 *  the same address, records seem to appear and vanish at random, and this is
 *  the only place that makes the cause visible.
 *
 *  Rows now, not a section: it renders inside "This app". Its Wi-Fi address, web
 *  address and records path are all printed elsewhere on this screen and are
 *  dropped here rather than repeated — what is left is the machine's identity and
 *  the has-it-moved warning, which nothing else says.
 */
function HostRows() {
  const [report, setReport] = useState<HostReport | null>(null)
  const [openHistory, setOpenHistory] = useState(false)

  useEffect(() => {
    api<HostReport>('/api/system/host').then(setReport).catch(() => { })
  }, [])

  if (!report) return null
  const now = report.current
  const look = PLATFORM[now.platform] ?? { icon: '💻', name: now.platform, tint: 'var(--ink-faint)' }
  const others = report.history.filter(h => !h.is_current)

  return (
    <>
      <SettingsRow icon={look.icon} tint={look.tint} label={hostLabel(now)}
        sub={now.first_seen ? `${now.os_name} · serving since ${now.first_seen}` : now.os_name} />
      {/* Two copies answering one address is the failure this whole component was
          written for, so it stays a visible row and is not folded away. */}
      {others.length > 0 && (
        <SettingsRow icon="📍" tint="var(--c-loans)" label={`Where ${appName()} has run`}
          sub={`${report.moves} previous computer${report.moves === 1 ? '' : 's'} — only one should serve your address`}
          onClick={() => setOpenHistory(true)} />
      )}

      {openHistory && (
        <Sheet title={`Where ${appName()} has run`} onClose={() => setOpenHistory(false)}>
          <p className="muted" style={{ fontSize: 13, marginBottom: 14 }}>
            Every computer this copy of {appName()} has started on, most recent first.
          </p>
          <div className="host-list">
            {report.history.map(h => (
              <div key={h.id ?? h.hostname} className={`host-item${h.is_current ? ' now' : ''}`}>
                <span className="host-ic">{PLATFORM[h.platform]?.icon ?? '💻'}</span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div className="host-name">
                    {hostLabel(h)}
                    {h.is_current && <span className="host-tag">running now</span>}
                  </div>
                  <div className="host-meta">{h.os_name}</div>
                  <div className="host-meta">
                    {h.local_ip && <>Wi-Fi address {h.local_ip}<br /></>}
                    {h.data_dir && <>Records in {h.data_dir}<br /></>}
                    First seen {h.first_seen ?? '—'}
                    {!h.is_current && h.last_seen && <> · last seen {h.last_seen}</>}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Sheet>
      )}
    </>
  )
}

// -------------------------------------------------------------------- storage
const SLICES = [
  { key: 'gallery', label: 'Media', icon: '🖼️', tint: '#2457e6' },
  { key: 'documents', label: 'Files', icon: '📄', tint: '#1f9d74' },
  { key: 'avatars', label: 'Profile photo', icon: '👤', tint: '#7c4ddb' },
  // Uploads that were interrupted and have not been resumed yet. Shown because
  // it is real space on the drive; it clears itself after 48 hours.
  { key: 'partial', label: 'Uploads in progress', icon: '⏳', tint: '#c2417a' },
] as const

/** How much room the app is taking on the computer that runs it.
 *
 *  Measured from the disk on every request rather than from stored sizes, so
 *  uploading ten photos today and thirty tomorrow needs nothing to be
 *  recalculated or kept in step — the number is whatever is actually there.
 *  Re-fetched whenever the screen is opened or the app comes back to the
 *  foreground, so it can't sit showing yesterday's figure. */
/** "Does the database still agree with the disk?"
 *
 *  Nothing in the app had ever asked, so a photo could vanish from disk while
 *  its row, its thumbnail entry and its search text all carried on as though
 *  it were fine. This is the only place that question gets asked, and it is
 *  read-only: the repair clears derived rows for photos that no longer exist,
 *  and never touches a file.
 */
function ReconcileRow() {
  type Rep = {
    clean: boolean
    scope?: 'mine' | 'everyone'
    gallery: { rows: number; files: number; missing_file: number
               missing_thumb: number; stray_file: number }
    documents: { rows: number; files: number; missing_file: number; stray_file: number }
    derived: { orphan_vectors: number; orphan_faces: number }
  }
  const toast = useToast()
  const [rep, setRep] = useState<Rep | null>(null)
  const [busy, setBusy] = useState(false)

  const run = useCallback(async () => {
    setBusy(true)
    try { setRep(await api<Rep>('/api/system/reconcile')) }
    catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }, [toast])

  async function repair() {
    setBusy(true)
    try {
      const r = await api<{ vectors_removed: number; faces_removed: number }>(
        '/api/system/reconcile/repair', { method: 'POST', body: {} })
      toast(`Cleared ${r.vectors_removed + r.faces_removed} leftover rows`)
      await run()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  const derived = rep ? rep.derived.orphan_vectors + rep.derived.orphan_faces : 0

  return (
    <>
      <SettingsRow icon="🔍" tint="#c2417a" label="Find missing files"
        sub={rep
          ? (rep.clean
              ? `All ${rep.scope === 'mine' ? 'your ' : ''}${(rep.gallery.rows + rep.documents.rows).toLocaleString()} photos and files are on this computer.`
              : `${rep.gallery.missing_file} photo(s) and ${rep.documents.missing_file} file(s) missing`
                + (rep.gallery.missing_thumb ? `, ${rep.gallery.missing_thumb} preview picture(s) missing` : '')
                + (rep.gallery.stray_file ?`, ${rep.gallery.stray_file} unknown file(s) on the drive` : ''))
          : 'Checks every photo and file in the app is still on this computer.'}
        value={<button className="btn sm" disabled={busy} onClick={run}>
          {busy ? '...' : rep ? 'Check again' : 'Check'}
        </button>} />

      {rep && !rep.clean && derived > 0 && (
        <SettingsRow icon="🧹" tint="#e08a1e" label="Leftover search data"
          sub={`${derived} row(s) belong to photos that no longer exist. `
               + 'Clearing them cannot lose anything - they are rebuilt from the photo.'}
          value={<button className="btn sm" disabled={busy} onClick={repair}>Clear</button>} />
      )}

      {rep && !rep.clean && (rep.gallery.missing_file > 0 || rep.documents.missing_file > 0) && (
        <SettingsRow icon="⚠️" tint="var(--warn)" label="Files that are not there"
          sub={'Nothing has been deleted. A missing file is often a drive that is '
               + 'not plugged in rather than data that is gone, so this only reports it.'} />
      )}
    </>
  )
}


function StorageUse() {
  const [r, setR] = useState<StorageReport | null>(null)

  const load = useCallback(() => {
    api<StorageReport>('/api/system/storage').then(setR).catch(() => { })
  }, [])

  useEffect(() => {
    load()
    // Coming back from the Gallery after an upload must not show a stale total.
    const onWake = () => { if (document.visibilityState === 'visible') load() }
    document.addEventListener('visibilitychange', onWake)
    window.addEventListener('focus', load)
    return () => {
      document.removeEventListener('visibilitychange', onWake)
      window.removeEventListener('focus', load)
    }
  }, [load])

  if (!r) return null
  const admin = r.server != null
  const files = admin ? r.server! : r.mine
  const dbBytes = r.database ?? 0
  const total = files.bytes + dbBytes

  // Proportional bar. Segments under a pixel still get one, so a small category
  // reads as "present but tiny" rather than vanishing.
  const parts = [
    // Optional-chained: a slice the running server does not report yet must
    // render as zero, not crash the whole settings screen.
    ...SLICES.map(s => ({ ...s, bytes: files.modules[s.key]?.bytes ?? 0 })),
    ...(admin ? [{ key: 'db', label: 'Records', icon: '🗄️', tint: '#e08a1e', bytes: dbBytes }] : []),
  ].filter(p => p.bytes > 0)

  const mine = r.mine
  const diskUsed = r.disk ? r.disk.total - r.disk.free : 0

  const kinds = [
    ...SLICES.map(s => ({ key: s.key, label: s.label, icon: s.icon as string, tint: s.tint as string,
      bytes: files.modules[s.key]?.bytes ?? 0, count: files.modules[s.key]?.files ?? 0 })),
    ...(admin ? [{ key: 'db', label: 'Records', icon: '🗄️', tint: '#e08a1e', bytes: dbBytes, count: -1 }] : []),
  ].filter(k => k.bytes > 0 || k.key === 'gallery' || k.key === 'documents')
  const pct = (b: number) => total <= 0 || b <= 0 ? '' : b / total < 0.01 ? '<1%' : b < total && b / total > 0.99 ? '>99%' : `${Math.round((b / total) * 100)}%`
  const usedPct = r.disk ? Math.round((diskUsed / r.disk.total) * 100) : 0
  const low = !!r.disk && r.disk.free < 5e9

  return (
    <>
      <SettingsGroup title="Storage used"
        footer={admin
          ? 'Everything stored by every account on this computer. Counted from the files themselves each time you open this screen.'
          : 'Everything you have stored. Counted each time you open this screen, so it is always current.'}>
        <SettingsBlock>
          <div className="stg-total">{formatBytes(total)}</div>
          <div className="stg-sub">
            {files.files.toLocaleString()} file{files.files === 1 ? '' : 's'}
            {admin && <> · yours {formatBytes(mine.bytes)}</>}
          </div>
          {total > 0 && (
            <div className="stg-bar2" role="img" aria-label="Share of storage by kind">
              {parts.map(p => (
                <span key={p.key} title={`${p.label} — ${formatBytes(p.bytes)}`}
                  style={{ flexGrow: Math.max(0.8, (p.bytes / total) * 100), background: p.tint }} />
              ))}
            </div>
          )}
          <div className="stg-tiles">
            {kinds.map(k => (
              <div key={k.key} className="stg-tile" style={{ '--c': k.tint } as React.CSSProperties}>
                <span className="stg-tile-ic">{settingsGlyph(k.icon)}</span>
                <span className="stg-tile-l">{k.label}</span>
                <b>{formatBytes(k.bytes)}</b>
                <small>
                  {k.count >= 0 ? `${k.count.toLocaleString()} file${k.count === 1 ? '' : 's'}` : 'Expenses and the rest'}
                  {pct(k.bytes) && <> · {pct(k.bytes)}</>}
                </small>
              </div>
            ))}
          </div>
        </SettingsBlock>
      </SettingsGroup>

      <SettingsGroup title={r.disk ? "This computer's drive" : 'Where it is kept'}>
        {r.disk && (
          <SettingsBlock>
            <div className="stg-drive">
              <div className="stg-ring" style={{ background: `conic-gradient(${low ? 'var(--warn)' : '#2457e6'} 0 ${usedPct}%, var(--line) ${usedPct}% 100%)` }}>
                <span>{usedPct}%<small>used</small></span>
              </div>
              <div className="stg-drive-t">
                <div className="stg-drive-free" style={low ? { color: 'var(--warn)' } : undefined}>{formatBytes(r.disk.free)} free</div>
                <div className="stg-sub">{formatBytes(diskUsed)} used of {formatBytes(r.disk.total)}</div>
                {low && <div className="stg-sub" style={{ color: 'var(--warn)' }}>
                  Less than 5 GB left. New photos and files stop saving when the drive is full.</div>}
              </div>
            </div>
          </SettingsBlock>
        )}
        <RecordsLocationRow />
        <ReconcileRow />
      </SettingsGroup>
    </>
  )
}

// -------------------------------------------------------------------- licence
/** This copy's own licence, shown only when it is running under one.
 *
 *  The publisher's own installation is unlicensed and renders nothing here. A
 *  customer's copy shows the expiry every time they visit Profile, because the
 *  worst version of this feature is one where the app simply stops one morning
 *  with no warning anyone could have acted on. */
function MyLicence() {
  const [lic, setLic] = useState<LicenceStatus | null>(null)
  // Replacing the key from here, at any time — not only when the gate is blocked.
  // Activation.tsx covers the blocked case (a lapsed or never-activated copy). But
  // a copy running a still-valid OLD key (e.g. one issued before a domain change,
  // or a perpetual key being swapped for a dated one) never blocks, so the
  // activation screen never appears — and the customer had no way in the app to
  // move to the licence they were sent. This is that way in.
  const [open, setOpen] = useState(false)
  const [key, setKey] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const { user } = useAuth()

  const [failed, setFailed] = useState(false)
  const { go } = useNav()
  const load = useCallback(() => {
    setFailed(false)
    api<LicenceStatus>('/api/licence/status').then(setLic).catch(() => setFailed(true))
  }, [])
  useEffect(() => { load() }, [load])

  // It used to render NOTHING unless the copy was licensed, so the publisher's
  // own installation showed a "Licence & updates" page with no licence on it,
  // which reads as broken. Every state now says what it is.
  if (failed) return (
    <SettingsGroup title="Licence">
      <SettingsRow icon="⚠️" tint="var(--warn)" label="Could not read the licence"
        sub="The server did not answer. Tap to try again." onClick={load} />
    </SettingsGroup>
  )
  if (!lic) return (
    <SettingsGroup title="Licence">
      <SettingsRow icon="🎫" tint="var(--ink-faint)" label="Reading the licence…" />
    </SettingsGroup>
  )
  if (!lic.licensed) return (
    <SettingsGroup title="Licence"
      footer={`This is the publisher's copy of ${appName()}: it issues licences to customers, so it does not need one itself and never expires.`}>
      <SettingsRow icon="🎫" tint="var(--ok)" label="Publisher copy"
        sub="Full version, every feature" value="No licence needed" />
      <SettingsRow icon="📅" tint="var(--ink-faint)" label="Valid until" value="Never expires" />
      {user?.can_admin && (
        <SettingsRow icon="🔑" tint="var(--c-vault)" label="Licences you have issued"
          sub="Customers, renewals and new keys" onClick={() => go('licences')} />
      )}
    </SettingsGroup>
  )
  // Only the licence holder — the account whose email is inside the licence — may
  // change the key. A licensed copy has no admin to gate on, so we tie it to the
  // holder's email; the server enforces the same rule (licences.py::activate).
  const isHolder = !!user?.email && !!lic.email
    && user.email.trim().toLowerCase() === lic.email.trim().toLowerCase()
  const warn = lic.state === 'expiring' || lic.state === 'grace'
  const bad = lic.state === 'expired' || lic.state === 'revoked' || lic.state === 'invalid'
    || lic.state === 'offline'
  const tint = bad ? 'var(--danger)' : warn ? 'var(--warn)' : 'var(--ok)'

  async function update() {
    setErr(''); setBusy(true)
    try {
      // The server verifies the signature and refuses a blocked/foreign token
      // before writing anything (see licences.py::activate), so a bad paste
      // cannot wedge a working copy.
      await api('/api/licence/activate', { method: 'POST', body: { token: key.trim() } })
      // Reload so the status row, the gate and every screen re-read the new key.
      window.location.reload()
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  return (
    <SettingsGroup title="Licence"
      footer={lic.reason || (lic.perpetual
        ? `This copy of ${appName()} is licensed permanently — it never expires.`
        : `This copy of ${appName()} is licensed. It keeps working until the date shown.`)}>
      <SettingsRow icon="🎫" tint={tint} label={lic.name || 'Licensed copy'}
        sub={lic.email} />
      <SettingsRow icon="📅" tint="var(--ink-faint)" label="Valid until"
        value={lic.perpetual ? 'Never expires' : (lic.expires_on || '—')} />
      {!lic.perpetual && lic.days_left != null && lic.days_left >= 0 && (
        <SettingsRow icon="⏳" tint={tint} label="Days remaining"
          value={String(lic.days_left)} />
      )}
      <SettingsRow icon="#" tint="var(--ink-faint)" label="Licence number"
        value={lic.key_id || '—'} />
      {/* The machine details this copy sends when it validates its licence used to
          be listed here, under "What this copy reports". It was meant as candour
          and landed as a warning: customers read "sent to <the supplier> once a
          day" as the app phoning home about them, on their own computer. The facts
          belong in the licence terms, not as an alarming line in Settings. */}
      {isHolder && (
      <SettingsRow icon="🔑" tint="var(--c-vault)" label="Update licence key"
        sub="Enter a new key you were sent" onClick={() => setOpen((o) => !o)} />
      )}
      {isHolder && open && (
        <SettingsBlock>
          <textarea className="input" rows={4}
            placeholder="Paste the licence key you were sent"
            value={key} onChange={(e) => setKey(e.target.value)}
            style={{ resize: 'vertical', fontFamily: 'monospace', wordBreak: 'break-all' }} />
          {err && <p className="form-hint warn" style={{ marginTop: 8, marginBottom: 0 }}>{err}</p>}
          <button className="btn block" style={{ marginTop: 8 }}
            disabled={busy || !key.trim()} onClick={update}>
            {busy ? 'Updating…' : 'Update licence'}
          </button>
        </SettingsBlock>
      )}
    </SettingsGroup>
  )
}

/** Set what this app is called and what it looks like.
 *
 *  Admin only. The name reaches the browser tab, the login screen, the home-screen
 *  shortcut and every place the interface refers to the app by name; the icon is
 *  rendered server-side into each size the platforms want, so one upload covers
 *  the favicon, Android and iOS rather than looking right on only one of them.
 */
function BrandingSheet({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const live = useBranding()
  const pick = useRef<HTMLInputElement>(null)
  const [name, setName] = useState(live.app_name)
  const [short, setShort] = useState(live.short_name)
  const [tagline, setTagline] = useState(live.tagline)
  const [busy, setBusy] = useState<'' | 'save' | 'icon' | 'clear'>('')

  const problem = name.trim().length < 2 ? 'Give the app a name of at least 2 characters'
    : short.trim().length < 2 ? 'The short name is used on phone home screens — at least 2 characters'
      : ''

  async function save() {
    setBusy('save')
    try {
      const b = await api<Branding>('/api/branding', {
        method: 'PUT',
        body: { app_name: name.trim(), short_name: short.trim(), tagline: tagline.trim(),
                theme_color: live.theme_color },
      })
      brandStore.set(b)
      toast(`Now called ${b.app_name}`)
      onClose()
    } catch (e) { toast(errorMessage(e, 'Could not save that')) }
    finally { setBusy('') }
  }

  async function upload(files: FileList | null) {
    if (!files?.length) return
    setBusy('icon')
    try {
      const fd = new FormData()
      fd.append('file', files[0])
      const res = await fetch('/api/branding/icon', {
        method: 'POST', headers: { Authorization: `Bearer ${tokenStore.get()}` }, body: fd,
      })
      if (!res.ok) {
        throw new ApiError(res.status, (await res.json().catch(() => ({}))).detail || 'Upload failed')
      }
      brandStore.set(await res.json())
      toast('Icon updated everywhere')
    } catch (e) { toast(errorMessage(e, 'Could not use that image')) }
    finally { setBusy(''); if (pick.current) pick.current.value = '' }
  }

  async function clearIcon() {
    setBusy('clear')
    try {
      brandStore.set(await api<Branding>('/api/branding/icon', { method: 'DELETE' }))
      toast('Back to the original icon')
    } catch (e) { toast(errorMessage(e, 'Could not reset the icon')) }
    finally { setBusy('') }
  }

  return (
    <Sheet title="App name and icon" onClose={onClose}>
      <div className="brand-preview">
        <div className="brand-preview-ic">
          {live.icon_version > 0
            ? <img src={live.icons['192']} alt="" />
            : <span>₹</span>}
        </div>
        <div className="brand-preview-t">
          <b>{name.trim() || 'Your app'}</b>
          <span>{tagline.trim() || 'No tagline set'}</span>
        </div>
      </div>

      <input ref={pick} type="file" accept="image/*" hidden
        onChange={(e) => upload(e.target.files)} />
      <div className="brand-actions">
        <button className="btn" disabled={!!busy} onClick={() => pick.current?.click()}>
          {busy === 'icon' ? 'Uploading…' : live.icon_version > 0 ? 'Change icon' : 'Upload an icon'}
        </button>
        {live.icon_version > 0 && (
          <button className="btn ghost" disabled={!!busy} onClick={clearIcon}>
            {busy === 'clear' ? 'Resetting…' : 'Use the original'}
          </button>
        )}
      </div>
      <p className="form-hint">
        A square PNG works best. Anything else is padded to a square rather than
        cropped, so a wide logo keeps both its ends. One upload covers the browser
        tab, Android and iPhone.
      </p>

      <Field label="App name">
        <input className="input" value={name} maxLength={60}
          onChange={(e) => setName(e.target.value)} placeholder="SafeNest" />
      </Field>
      <Field label="Short name (phone home screen)">
        <input className="input" value={short} maxLength={20}
          onChange={(e) => setShort(e.target.value)} placeholder="SafeNest" />
      </Field>
      <Field label="Tagline (optional)">
        <input className="input" value={tagline} maxLength={120}
          onChange={(e) => setTagline(e.target.value)}
          placeholder="Everything you own, kept safe at home" />
      </Field>

      {problem && <p className="form-hint warn">{problem}</p>}
      <p className="form-hint">
        The name appears on the sign-in screen, the browser tab and throughout the
        app. An icon already added to a phone's home screen keeps its old name and
        picture until it is removed and added again — that is the phone's doing,
        not a fault here.
      </p>

      <button className="btn block" disabled={!!busy || !!problem} onClick={save}>
        {busy === 'save' ? 'Saving…' : 'Save'}
      </button>
    </Sheet>
  )
}

/* ===========================================================================
   Web address - a guided walkthrough, not a form.
   ===========================================================================
   Whoever does this may never have used Cloudflare. The first version assumed
   they already had a tunnel id to paste, which is the LAST step of a process
   nothing on screen explained. So this walks the whole way through, and builds
   every command with their own domain already in it - there is nothing left to
   work out and nothing to substitute by hand.
*/
interface HostingState {
  public_url: string
  hostname: string
  from_env: boolean
  env_url: string
  tunnel_hostname: string
  tunnel_id: string
  has_token: boolean
  token_hint: string
  config_path: string
  config_written: boolean
  updated_at: string | null
}

/** A command with a copy button. People mistype these; copying is the point. */
function Cmd({ text }: { text: string }) {
  const toast = useToast()
  const [done, setDone] = useState(false)
  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setDone(true); setTimeout(() => setDone(false), 1600)
    } catch { toast('Could not copy - select the text and copy it by hand') }
  }
  return (
    <div className="cmd">
      <code>{text}</code>
      <button type="button" className="cmd-copy" onClick={copy}
        aria-label="Copy this command">{done ? 'Copied' : 'Copy'}</button>
    </div>
  )
}

function Step({ n, title, children, done }: {
  n: number; title: string; children: React.ReactNode; done?: boolean
}) {
  return (
    <section className={`wstep${done ? ' done' : ''}`}>
      <span className="wstep-n">{done ? '✓' : n}</span>
      <div className="wstep-body">
        <h4>{title}</h4>
        {children}
      </div>
    </section>
  )
}

function WebAddress({ onClose }: { onClose: () => void }) {
  const toast = useToast()
  const [state, setState] = useState<HostingState | null>(null)
  const [url, setUrl] = useState('')
  const [tunnelId, setTunnelId] = useState('')
  const [busy, setBusy] = useState<'' | 'save' | 'config' | 'check' | 'auto' | 'precheck'>('')
  const [check, setCheck] = useState<{ ok: boolean; reason: string } | null>(null)
  const [warn, setWarn] = useState('')
  // Held in component state only, never persisted anywhere: this token can edit
  // DNS and create tunnels across the whole zone. The server uses it for a handful
  // of calls and drops it too.
  const [cfToken, setCfToken] = useState('')
  const [autoNote, setAutoNote] = useState('')
  const [autoOk, setAutoOk] = useState(false)
  const [autoStep, setAutoStep] = useState('')
  const [installed, setInstalled] = useState(true)
  // The free <name>.<supplier domain> address, on licensed copies (design A).
  const [free, setFree] = useState<FreeInfo | null>(null)
  const [view, setView] = useState<'free' | 'own' | 'rename'>('free')

  const load = useCallback(async () => {
    api<FreeInfo>('/api/hosting/free').then(setFree).catch(() => setFree(null))
    try {
      const s = await api<HostingState>('/api/hosting')
      setState(s)
      setUrl(s.from_env ? '' : s.public_url.replace(/^https?:\/\//, ''))
      setTunnelId(s.tunnel_id)
      // Whether cloudflared is present decides if the automatic path can finish
      // by itself or has to hand the person one command first.
      api<{ tunnel: { installed: boolean } }>('/api/hosting/always-on')
        .then((a) => setInstalled(a.tunnel?.installed !== false))
        .catch(() => { })
    } catch (e) { toast(errorMessage(e, 'Could not load the web address')) }
  }, [toast])
  useEffect(() => { load() }, [load])

  // Every command below is built from what has been typed, so the person is never
  // left holding a <placeholder> they have to replace themselves.
  const host = url.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, '').toLowerCase()
  const tunnelName = (appName() || 'safenest').toLowerCase().replace(/[^a-z0-9-]/g, '') || 'safenest'
  const idOrPlaceholder = tunnelId.trim() || 'PASTE-THE-ID-FROM-STEP-6'
  const hostOrPlaceholder = /^([a-z0-9-]+\.)+[a-z]{2,}$/.test(host)
    ? host
    // Built from the app's own name, like the tunnel name above it. Hard-coding
    // an example address put a product name the branding screen cannot reach in
    // front of a customer, on their own machine.
    : `${tunnelName}.yourdomain.com`
  const hasHost = /^([a-z0-9-]+\.)+[a-z]{2,}$/.test(host)
  const live = !!(state?.public_url && !state.from_env)

  /** Confirm the token and the domain fit together before creating anything. */
  async function autoCheck() {
    setBusy('precheck'); setAutoNote(''); setAutoOk(false)
    try {
      const r = await api<{ zone: string; hostname: string; status: string }>(
        '/api/hosting/auto/check',
        { method: 'POST', body: { public_url: host, cf_api_token: cfToken.trim() } })
      setAutoOk(true)
      setAutoNote(`✓ Ready — ${r.hostname} sits under ${r.zone}, which is active in Cloudflare.`)
    } catch (e) {
      setAutoOk(false)
      setAutoNote(errorMessage(e, 'Could not check that'))
    } finally { setBusy('') }
  }

  async function autoSetup() {
    if (!hasHost) { toast(`Enter your address first, like ${tunnelName}.yourdomain.com`); return }
    setBusy('auto'); setAutoNote(''); setAutoOk(false); setWarn('')
    setAutoStep('Talking to Cloudflare…')
    try {
      const r = await api<HostingState & {
        created: boolean; zone: string; licences_on_old_url: number
        connector: { running: boolean; installed: boolean }
      }>('/api/hosting/auto',
        { method: 'POST', body: { public_url: host, cf_api_token: cfToken.trim() } })
      setState(r)
      setTunnelId(r.tunnel_id)
      setCfToken('')          // used once; nothing keeps it afterwards
      setInstalled(r.connector?.installed !== false)
      setAutoOk(true)
      api<FreeInfo>('/api/hosting/free').then(setFree).catch(() => { })
      setAutoNote(r.connector?.running
        ? `✓ Done. ${r.hostname} is set up and the connector is running. Give DNS a minute, then test below.`
        : `✓ Set up at ${r.hostname}. The connector is not running yet — install it (step 5) and it will start on its own.`)
      if (r.licences_on_old_url > 0) {
        setWarn(`${r.licences_on_old_url} licence(s) were issued against the old address and still call it. Keep the old address working, or issue them again.`)
      }
      toast('Web address set up')
    } catch (e) {
      setAutoOk(false)
      setAutoNote(errorMessage(e, 'Could not set that up'))
    } finally { setBusy(''); setAutoStep('') }
  }

  async function saveAll() {
    if (!hasHost) { toast(`Enter your address first, like ${tunnelName}.yourdomain.com`); return }
    setBusy('save'); setWarn('')
    try {
      const r = await api<HostingState & { previous_url: string; licences_on_old_url: number }>(
        '/api/hosting', { method: 'PUT', body: { public_url: host } })
      if (tunnelId.trim()) {
        await api('/api/hosting/tunnel', {
          method: 'PUT', body: { tunnel_id: tunnelId.trim(), hostname: host },
        })
      }
      setState(r)
      if (r.licences_on_old_url > 0) {
        const many = r.licences_on_old_url === 1
        setWarn(`${r.licences_on_old_url} licensed ${many ? 'copy is' : 'copies are'} still `
          + `pointed at ${r.previous_url}. Keep that address working, or issue those `
          + `licences again - it is written inside each signed licence and cannot be `
          + `changed from here.`)
      }
      toast(`Saved - your address is ${host}`)
      load()
    } catch (e) { toast(errorMessage(e, 'Could not save that address')) }
    finally { setBusy('') }
  }

  async function writeConfig() {
    setBusy('config')
    try {
      const r = await api<HostingState & { note: string }>('/api/hosting/config', { method: 'POST' })
      setState(r)
      toast(r.note || 'Written. Now restart the connector.')
    } catch (e) { toast(errorMessage(e, 'Could not write the config file')) }
    finally { setBusy('') }
  }

  async function turnOffFree() {
    try {
      await api('/api/hosting/free', { method: 'DELETE' })
      toast('Outside access turned off')
      setView('free')
      load()
    } catch (e) { toast(errorMessage(e, 'Could not turn it off')) }
  }

  const freeOn = !!free?.available && view !== 'own'

  async function runCheck() {
    setBusy('check'); setCheck(null)
    try {
      setCheck(await api<{ ok: boolean; reason: string }>('/api/hosting/check', { method: 'POST' }))
    } catch (e) { toast(errorMessage(e, 'Could not test the address')) }
    finally { setBusy('') }
  }

  return (
    <Sheet title="Your web address" onClose={onClose}>
      {freeOn && free && (free.active && view !== 'rename'
        ? <FreeLive info={free} onRename={() => setView('rename')}
            onOwnDomain={() => setView('own')} onOff={turnOffFree} />
        : <FreeChoice info={free}
            current={view === 'rename' ? free.hostname.split('.')[0] : undefined}
            onDone={(i) => { setFree(i); setView('free'); load() }}
            onOwnDomain={() => setView('own')} onCancel={() => setView('free')} />)}
      {!freeOn && (<>
      {free?.available && (
        <button type="button" className="fa-back" onClick={() => setView('free')}>
          ← Back to the free {appName()} address
        </button>
      )}
      {/* Where things stand right now, before any instructions. */}
      <div className={`wnow${live ? ' on' : ''}`}>
        <span className="wnow-dot" aria-hidden="true" />
        <div className="wnow-t">
          <b>{live ? state!.hostname : 'Not published yet'}</b>
          <span>{live
            ? 'Reachable from outside your home network.'
            : `${appName()} works on this computer and on your home Wi-Fi. Follow the steps below to reach it from anywhere.`}</span>
        </div>
      </div>

      <div className="wneed">
        <b>What you need</b>
        <ul>
          {/* No price and no particular extension: a figure quoted here goes out
              of date, and every domain works the same for this. The only useful
              guidance is "you do not need an expensive one". */}
          <li>A domain name — pick whichever is cheapest, they all work the same</li>
          <li>A free Cloudflare account — the free plan is all this needs</li>
          <li>About 15 minutes, plus waiting for the domain to switch over</li>
        </ul>
      </div>

      <Step n={1} title="Add your domain to Cloudflare">
        <p>
          Sign in at <b>dash.cloudflare.com</b>, choose <b>Add a site</b>, type your
          domain and pick the <b>Free</b> plan. Cloudflare then shows you two
          nameserver addresses - keep that page open.
        </p>
      </Step>

      <Step n={2} title="Point the domain at Cloudflare">
        <p>
          Sign in wherever you bought the domain (GoDaddy, Namecheap, BigRock and so
          on), find the <b>Nameservers</b> setting, and replace what is there with
          the two Cloudflare just gave you. This takes anywhere from five minutes to
          a day; Cloudflare emails you when it is ready.
        </p>
      </Step>

      <Step n={3} title="Choose your address" done={hasHost}>
        <p>What would you like to type into a browser to reach {appName()}?</p>
        <Field label="Your address">
          <input className="input" value={url} placeholder={`${tunnelName}.yourdomain.com`}
            autoCapitalize="off" autoCorrect="off" spellCheck={false}
            onChange={(e) => setUrl(e.target.value)} />
        </Field>
        {url.trim() && !hasHost && (
          <p className="form-hint warn">
            That does not look like a domain yet. It should read like
            <b> {tunnelName}.yourdomain.com</b> - no https, no slashes.
          </p>
        )}
        {state?.from_env && (
          <p className="form-hint">
            This copy currently uses <b>{state.env_url}</b> from its configuration
            file. Saving here replaces it.
          </p>
        )}
      </Step>

      {/* Steps 1–3 need a person: nobody but the owner can add a domain to their
          Cloudflare account or change nameservers at the registrar. Everything
          after that is Cloudflare's API, so it is done here rather than typed into
          a terminal — which is what this product exists to spare people. The
          manual steps stay below for anyone who would rather do it themselves, or
          whose token cannot be created. */}
      <Step n={4} title="Let it set the rest up for you" done={!!state?.tunnel_id}>
        <p>
          One token, and {appName()} creates the tunnel, points your address at it
          and starts the connector. The token is used once and not saved.
        </p>
        <details className="wauto-help">
          <summary>Where do I get the token?</summary>
          <p>
            In Cloudflare: <b>My Profile → API Tokens → Create Token → Create
            Custom Token</b>. Give it exactly these two permissions:
          </p>
          <ul>
            <li>Zone → DNS → Edit</li>
            <li>Account → Cloudflare Tunnel → Edit</li>
          </ul>
          <p>
            Copy it when it is shown — Cloudflare will not show it again. Paste the
            long token itself, not the short id beside it.
          </p>
        </details>
        <Field label="Cloudflare API token">
          <input className="input" type="password" value={cfToken}
            placeholder="Paste the token here" autoCapitalize="off"
            autoCorrect="off" spellCheck={false}
            onChange={(e) => setCfToken(e.target.value)} />
        </Field>
        <div className="brand-actions">
          <button className="btn" disabled={busy !== '' || !hasHost || !cfToken.trim()}
            onClick={autoSetup}>
            {busy === 'auto' ? (autoStep || 'Setting up…') : 'Set up my address'}
          </button>
          <button className="btn ghost" disabled={busy !== '' || !hasHost || !cfToken.trim()}
            onClick={autoCheck}>
            {busy === 'precheck' ? 'Checking…' : 'Just check it first'}
          </button>
        </div>
        {autoNote && (
          <p className={`form-hint ${autoOk ? 'ok' : 'warn'}`} style={{ marginTop: 10 }}>
            {autoNote}
          </p>
        )}
        {!installed && (
          <p className="form-hint warn" style={{ marginTop: 10 }}>
            The Cloudflare connector is not on this computer yet. Install it first —
            it is a single command, in step 5 below.
          </p>
        )}
      </Step>

      <details className="wmanual">
        <summary>Or do it yourself, step by step</summary>

        <Step n={5} title="Install the Cloudflare connector">
          <p>
            Open <b>PowerShell</b> on this computer and run this. It is a small
            program that lets your address reach this machine without opening
            anything on your router.
          </p>
          <Cmd text="winget install --id Cloudflare.cloudflared" />
        </Step>

        <Step n={6} title="Sign the connector in">
          <p>This opens your browser. Pick the domain you added in step 1 and approve it.</p>
          <Cmd text="cloudflared tunnel login" />
        </Step>

        <Step n={7} title="Create the tunnel" done={!!tunnelId.trim()}>
          <p>It prints a line ending in an id. Copy that id into the box below.</p>
          <Cmd text={`cloudflared tunnel create ${tunnelName}`} />
          <Field label="Tunnel id">
            <input className="input" value={tunnelId}
              placeholder="b6ea7271-4d37-414e-9899-55be7f3903c5"
              autoCapitalize="off" autoCorrect="off" spellCheck={false}
              onChange={(e) => setTunnelId(e.target.value)} />
          </Field>
        </Step>

        <Step n={8} title="Point your address at the tunnel">
          <p>This creates the DNS record inside Cloudflare for you.</p>
          <Cmd text={`cloudflared tunnel route dns ${idOrPlaceholder} ${hostOrPlaceholder}`} />
        </Step>

        <Step n={9} title="Save it here, then restart the connector">
          <div className="brand-actions">
            <button className="btn" disabled={busy !== '' || !hasHost} onClick={saveAll}>
              {busy === 'save' ? 'Saving…' : 'Save address'}
            </button>
            <button className="btn ghost" disabled={busy !== '' || !state?.tunnel_id}
              onClick={writeConfig}>
              {busy === 'config' ? 'Writing…' : 'Write config file'}
            </button>
          </div>
          {warn && <p className="form-hint warn" style={{ marginTop: 10 }}>{warn}</p>}
          {state?.config_written && (
            <>
              <p className="form-hint">Written to <code>{state.config_path}</code>. Now run:</p>
              <Cmd text="net stop cloudflared" />
              <Cmd text="net start cloudflared" />
            </>
          )}
        </Step>
      </details>

      <Step n={10} title="Check it works">
        <button className="btn ghost block" disabled={busy !== '' || !state?.public_url}
          onClick={runCheck}>
          {busy === 'check' ? 'Testing…' : 'Test my address'}
        </button>
        {check && (
          <p className={`form-hint ${check.ok ? 'ok' : 'warn'}`} style={{ marginTop: 8 }}>
            {check.ok ? '✓ ' : '• '}{check.reason}
          </p>
        )}
        <p className="form-hint">
          If it does not answer straight away, give the domain a few more minutes
          and try again. DNS is usually the slow part.
        </p>
      </Step>

      <p className="form-hint" style={{ marginTop: 18 }}>
        You can change this address later. Anything already installed elsewhere
        keeps using the address it was given, so leave the old one working if other
        people rely on it.
      </p>
      </>)}
    </Sheet>
  )
}

/** Everything about opening this copy from somewhere that is not this computer.
 *
 *  This was four separate top-level sections — "Reaching this app", "Use it on
 *  your phone", "Act as my server" and "On my Wi-Fi" — stacked one after another,
 *  and between them they printed the Wi-Fi address three times and the web
 *  address four. Worse, they answered one question in four places: a person who
 *  wants the app on their phone had to read all four to learn that they need an
 *  address, a firewall rule, and the computer left switched on.
 *
 *  So: the two addresses first, because that is what someone is actually here to
 *  copy, and the machinery behind them collapsed into rows that open. The two
 *  diagnostic sections stay collapsed until something is wrong, at which point
 *  they open themselves — see SettingsDisclosure's `attention`. Hiding a warning
 *  would have been the one unacceptable way to shorten this screen.
 *
 *  `/api/hosting/addresses` is public and returns only addresses.
 */
function AccessSection({ onOpenWeb, onConnectPhone }: { onOpenWeb: () => void; onConnectPhone: () => void }) {
  const toast = useToast()
  const [a, setA] = useState<{ lan: string; wifi: string; public: string } | null>(null)
  useEffect(() => {
    api<{ lan: string; wifi?: string; public: string }>('/api/hosting/addresses')
      .then((r) => setA({ lan: r.lan || '', wifi: r.wifi || '', public: r.public || '' })).catch(() => setA(null))
  }, [])

  const copy = (t: string) => {
    navigator.clipboard?.writeText(t).then(() => toast('Copied')).catch(() => { })
  }
  const Addr = ({ url }: { url: string }) => (
    <button type="button" onClick={() => copy(url)}
      style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8,
        width: '100%', border: '1px solid var(--line)', borderRadius: 10,
        background: 'var(--bg)', padding: '10px 12px', cursor: 'pointer', marginTop: 4,
      }}>
      <code style={{ fontSize: 13.5, color: 'var(--brand)', overflow: 'hidden', textOverflow: 'ellipsis' }}>{url}</code>
      <span style={{ fontSize: 12, color: 'var(--ink-soft)', flex: '0 0 auto' }}>Copy</span>
    </button>
  )

  return (<>
    <SettingsGroup title="Use it on another device"
      footer="Install the app on your phone, then use Connect my phone above: one QR code signs it in. You can also type one of these addresses into the app and sign in with your email and password. This computer has to be switched on, because your records live on it, not on any server.">
      {/* The way most people should take: one QR code, nothing typed on the
          phone. The addresses below stay for typing them by hand. */}
      <SettingsBlock>
        <div className="cp-entry">
          <span className="cp-entry-ic"><PhoneIcon s={22} /></span>
          <div className="cp-entry-t">
            <b>Use {appName()} on your phone</b>
            <span>Scan one QR code with the phone app. No address or password to type.</span>
          </div>
          <button type="button" className="cp-entry-go" onClick={onConnectPhone}>Connect my phone</button>
        </div>
      </SettingsBlock>
      <SettingsBlock>
        <div style={{ fontWeight: 700, fontSize: 13.5, marginBottom: 8 }}>This browser</div>
        <ConnectionRow />
      </SettingsBlock>
      <SettingsBlock>
        <div style={{ fontWeight: 700, fontSize: 13.5 }}>
          {a?.wifi ? <>On the same Wi-Fi · “{a.wifi}”</> : 'On the same Wi-Fi (at home)'}
        </div>
        {a?.lan
          ? <Addr url={a.lan} />
          : <p className="muted" style={{ fontSize: 13, margin: '4px 0 0' }}>
              Open this app on the computer itself to see its Wi-Fi address here.
            </p>}
        <div style={{ fontWeight: 700, fontSize: 13.5, marginTop: 14 }}>From anywhere (outside home)</div>
        {a?.public
          ? <Addr url={a.public} />
          : <p className="muted" style={{ fontSize: 13, margin: '4px 0 8px' }}>
              Not set up yet.{' '}
              <button type="button" className="btn ghost xs" onClick={onOpenWeb}>Set up a web address</button>
            </p>}
      </SettingsBlock>

      <WebAddressRow onOpen={onOpenWeb} />
      <LocalNetworkRow />
    </SettingsGroup>
    {/* The anchor the Connect window's "Keep it running ›" scrolls to. */}
    <div id="keep-running"><KeepRunning onSetUp={onConnectPhone} publicUrl={a?.public || ''} /></div>
  </>)
}

/** The "Web address" row.
 *
 *  Deliberately NOT inside the Administration group. A licensed customer is given
 *  the `user` role on purpose — they administer nothing of the publisher's — but
 *  the address their own copy answers on is theirs to set. Gating this on the
 *  admin role would hide it from exactly the people it is for, since a customer's
 *  copy has no administrator at all.
 *
 *  The server decides; this asks and renders nothing if the answer is no.
 */
function WebAddressRow({ onOpen }: { onOpen: () => void }) {
  const [state, setState] = useState<{ can_manage?: boolean; hostname?: string } | null>(null)

  useEffect(() => {
    api<{ can_manage?: boolean; hostname?: string }>('/api/hosting')
      .then(setState)
      .catch(() => setState(null))
  }, [])

  if (!state?.can_manage) return null

  return (
    <SettingsRow icon="🌐" tint="var(--c-insurance)" label="Web address"
      sub={state.hostname || 'Reach it from outside your home'}
      onClick={onOpen} />
  )
}

/** "Keep it running" — start with the computer, and keep the tunnel up.
 *
 *  This is the setting that makes the product's central promise true: your
 *  records are reachable from anywhere while your computer is on. Without it the
 *  app only runs when somebody double-clicks it, so a reboot silently takes the
 *  address down and there is no obvious reason why.
 *
 *  Two states are reported separately on purpose. "Starts at login" and "tunnel
 *  running" are different things, and a combined on/off would hide the
 *  half-configured case — which is the one that actually causes trouble.
 */
interface AlwaysOn {
  startup: {
    supported: boolean; enabled: boolean; platform: string; path?: string; reason?: string
    /** Started by a service or scheduled task this app cannot switch off. */
    managed?: boolean
  }
  tunnel: {
    installed: boolean; configured: boolean; running: boolean; reason: string
    /** The connector is alive but belongs to a service, not to this process. */
    external?: boolean
  }
  /** "Don't sleep while plugged in" (keepawake.py). Absent on an older server. */
  awake?: KeepAwake
}

interface KeepAwake {
  supported: boolean; enabled: boolean
  /** True on mains, false on battery, null when the computer cannot say. */
  on_mains: boolean | null
  awake_now: boolean
  reason?: string
}

interface UpdateState {
  running: string
  available: boolean
  installable: boolean
  version?: string
  notes?: string
  size_mb?: number
  reason?: string
}

/** A new version of the installed program, offered by whoever supplied it.
 *
 * Distinct from "Refresh the web app" above, which only reloads this page's files.
 * This replaces the executable, so it is never automatic: an app that swaps itself
 * unasked, on a machine holding somebody's financial records, is the behaviour
 * people are rightly taught to refuse. Nothing is downloaded until it is pressed.
 */
interface InstallProgress {
  state: 'idle' | 'downloading' | 'checking' | 'unpacking' | 'restarting' | 'failed'
  percent: number
  note: string
  version?: string
}

/** Remembered across the restart, because the page it was shown on is gone.
 *
 *  The app replaces itself and reopens, so nothing in memory survives to say the
 *  update worked. Without this the new version simply appears, which is
 *  indistinguishable from having pressed the button and nothing happening.
 */
const INSTALLED_KEY = 'app.updated.to'

/** Is the app that just answered actually the version we installed?
 *
 *  Straight equality is too strict — a manifest saying "2.1" against a build that
 *  stamps "2.1.0" would never match and the bar would sit there until it gave up.
 *  Being too loose is the worse failure though: announcing success while the old
 *  program is still the one answering. Hence a numeric compare, where reaching the
 *  target or passing it counts and falling short does not.
 */
function updatedTo(running: string, target?: string): boolean {
  if (!target) return false
  const parts = (v: string) => String(v || '0').split('.')
    .map((c) => parseInt(c.replace(/\D/g, ''), 10) || 0)
  const a = parts(running), b = parts(target)
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const x = a[i] || 0, y = b[i] || 0
    if (x !== y) return x > y
  }
  return true
}

function AppUpdateRow() {
  const toast = useToast()
  const [st, setSt] = useState<UpdateState | null>(null)
  const [busy, setBusy] = useState<'' | 'check' | 'install'>('')
  const [prog, setProg] = useState<InstallProgress | null>(null)

  /** Check for a newer version. `announce` when a person asked, not on load.
   *
   *  Tapping this used to re-check and say nothing: the request is fast, the row
   *  redraws identically, and the only sign anything happened was a "Checking…"
   *  that flashed past. Reported as "I clicked it and there was no action" —
   *  which was exactly right.
   */
  const look = useCallback(async (announce = false) => {
    setBusy('check')
    try {
      const next = await api<UpdateState>('/api/update')
      setSt(next)
      if (announce) {
        toast(next.available
          ? `Version ${next.version} is ready — tap to install`
          : next.reason || `You are on the latest version (${next.running})`)
      }
    } catch (e) {
      setSt(null)
      if (announce) toast(errorMessage(e, 'Could not check for updates'))
    } finally { setBusy('') }
  }, [toast])
  useEffect(() => { look() }, [look])

  // The install survived a restart, so say so on the page that came back.
  useEffect(() => {
    const done = localStorage.getItem(INSTALLED_KEY)
    if (done) {
      localStorage.removeItem(INSTALLED_KEY)
      toastRef.current(`Updated to version ${done} — you are on the newest version`)
    }
    // Once, on mount. Depending on `toast` re-ran this on every render.
  }, [])

  /** Follow an install through to the app reopening.
   *
   *  WHY THIS IS KEYED ON A STRING AND NOT ON `prog`
   *  It used to depend on the `prog` OBJECT and on `toast`. Both get a new
   *  identity on every render, so every render tore the effect down — setting
   *  `alive = false` and clearing the pending timer — and scheduled a fresh first
   *  tick 1.5s later. Anything re-rendering this screen faster than that meant
   *  the first tick never fired at all.
   *
   *  So the bar sat at 0% saying "Starting the download…" while the download was
   *  running perfectly well underneath it, and pressing the button again
   *  correctly answered "an update is already being installed". Reported exactly
   *  that way, and it reads as a hung update rather than a screen that stopped
   *  looking.
   *
   *  `phase` is a string. It changes when the install genuinely moves on, and not
   *  when React happens to re-render.
   *
   *  Two halves, and the join between them is the awkward part: while the server
   *  is alive it reports its own progress, but the last act of an install is to
   *  kill that server, so from "restarting" onwards a failed request is the
   *  expected thing rather than an error. The poll keeps going until the app
   *  answers again on the new version.
   */
  const progRef = useRef<InstallProgress | null>(null)
  progRef.current = prog
  const toastRef = useRef(toast)
  toastRef.current = toast
  const phase = prog && prog.state !== 'idle' && prog.state !== 'failed'
    ? `${prog.state}:${prog.version || ''}`
    : ''

  useEffect(() => {
    if (!phase) return
    let alive = true
    let waited = 0

    const tick = async () => {
      if (!alive) return
      const cur = progRef.current
      if (!cur) return
      if (cur.state === 'restarting') {
        waited += 2
        try {
          const back = await api<UpdateState>('/api/update')
          // Answering on the version we installed means the swap completed and
          // this is the new program talking. Anything else is the old one not yet
          // gone, so keep waiting.
          if (!updatedTo(back.running, cur.version)) throw new Error('not yet')
          localStorage.setItem(INSTALLED_KEY, back.running)
          location.reload()
          return
        } catch {
          if (waited > 180) {
            setProg({ ...cur, state: 'failed', percent: 0,
                      note: `${appName()} is taking longer than expected to reopen. `
                          + 'If it does not come back, open it yourself — your '
                          + 'records are safe either way.' })
            return
          }
        }
      } else {
        try {
          const p = await api<InstallProgress>('/api/update/progress')
          if (alive) setProg(p)
        } catch { /* a blip mid-download; the next tick asks again */ }
      }
      if (alive) timer = setTimeout(tick, 2000)
    }
    // Held in one variable so the cleanup cancels whichever tick is pending,
    // not only the first. Leaking a timer here would leave two polls running.
    let timer = setTimeout(tick, 1200)
    return () => { alive = false; clearTimeout(timer) }
  }, [phase])

  // Only hide before the first check answers. When it does — up to date OR an
  // update that can't self-install — still show a row so the customer can always
  // see the version and check/get the latest from Profile.
  if (!st) return null

  async function install() {
    if (!confirm(`Install version ${st!.version}?

${appName()} will download it, then close and reopen. Your records are not touched.`)) return
    setBusy('install')
    setProg({ state: 'downloading', percent: 0, note: 'Starting the download…',
              version: st!.version })
    try {
      await api('/api/update', { method: 'POST' })
    } catch (e) {
      toast(errorMessage(e, 'Could not install the update'))
      setBusy(''); setProg(null)
    }
  }

  if (prog && prog.state !== 'idle') {
    const failed = prog.state === 'failed'
    return (
      <div className="card" style={{ padding: '14px 16px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          {!failed && <div className="upbar-spin" />}
          <div style={{ fontWeight: 700, fontSize: 14 }}>
            {failed ? 'Update stopped' : `Installing version ${prog.version || st.version}`}
          </div>
          {!failed && (
            <div style={{ marginLeft: 'auto', fontWeight: 700, fontSize: 13,
                          color: 'var(--brand)' }}>{prog.percent}%</div>
          )}
        </div>
        {!failed && (
          <div className="upbar-track"><i style={{ width: `${prog.percent}%` }} /></div>
        )}
        <div className="upbar-sub" style={failed ? { color: 'var(--danger)' } : undefined}>
          {prog.note}
        </div>
        {failed
          ? <button className="btn ghost" style={{ marginTop: 10 }}
              onClick={() => { setProg(null); setBusy(''); look() }}>Close</button>
          // A way out of an install that is going nowhere. Without it a stalled
          // download answers "already being installed" to every later press and
          // the only escape is quitting the app, which reads as the update having
          // broken the program.
          : prog.state !== 'restarting' && (
            <button className="btn ghost" style={{ marginTop: 10 }}
              onClick={async () => {
                try { await api('/api/update/cancel', { method: 'POST' }) } catch { /* already gone */ }
                setProg(null); setBusy(''); look()
              }}>Stop</button>
          )}
      </div>
    )
  }

  if (st.available && st.installable) {
    return (
      <SettingsRow icon="⬆" tint="var(--ok)"
        label={busy === 'install' ? 'Starting…' : `Version ${st.version} is ready`}
        sub={st.notes || `${st.size_mb} MB — your records are not affected`}
        onClick={busy ? undefined : install} />
    )
  }
  // Up to date, or an update exists but this copy can't install it in place — in
  // which case point them at the website download. Always tappable to re-check.
  return (
    <SettingsRow icon={st.available ? '⬆' : '✓'}
      tint={st.available ? 'var(--warn)' : 'var(--ink-faint)'}
      label={busy === 'check' ? 'Checking…'
        : st.available ? `Version ${st.version} available`
        : `App version ${st.running}`}
      sub={st.available
        ? 'Download the newest version from your website to update.'
        : (st.reason || 'Tap to check for a new version')}
      onClick={busy ? undefined : () => look(true)} />
  )
}

interface RecordsLocation {
  path: string
  can_change: boolean
  size_bytes: number
  free_bytes: number
  reason: string
}

/** Where this copy keeps its records, and moving them somewhere else.
 *
 *  The launcher asks once, on the very first run. That is right for the common
 *  case and wrong for every other one — someone who kept the default and later
 *  bought an external disk, someone whose photos have outgrown a laptop drive,
 *  and the case that prompted this: someone who never saw the question, because
 *  the first-run window did not open and the launcher used its default rather
 *  than blocking the launch on a window that would never appear.
 */
function RecordsLocationRow() {
  const [st, setSt] = useState<RecordsLocation | null>(null)
  const [open, setOpen] = useState(false)
  // Where this row used to live — inside "This computer" — it was handed the host
  // report's `data_dir` as a fallback. It now sits under Storage, which does not
  // fetch that report, so it fetches its own.
  //
  // The fallback is NOT only for a failed request. An installation run from its
  // own folder answers 200 with `path: ""` and "This installation is run from its
  // own folder" — which is the case on the publisher's own machine — so keying
  // the fallback off the error path alone silently dropped the row on exactly the
  // installation most likely to be inspected. Fetch it whenever the path is
  // empty, however that emptiness arrived.
  const [fallback, setFallback] = useState('')

  const load = useCallback(() => {
    const host = () => api<HostReport>('/api/system/host')
      .then((r) => setFallback(r.current.data_dir || ''))
      .catch(() => { })
    api<RecordsLocation>('/api/system/records-location')
      .then((r) => { setSt(r); if (!r.path) host() })
      .catch(() => { setSt(null); host() })
  }, [])
  useEffect(() => { load() }, [load])

  const raw = st?.path || fallback
  // A database address is not something a person reads; say what it is.
  const where = /^mysql/i.test(raw) ? (/127\.0\.0\.1|localhost/.test(raw) ? 'MySQL database on this computer' : 'MySQL database server')
    : /^postgres/i.test(raw) ? 'PostgreSQL database'
    : raw
  // Nothing to say and no fallback to fall back on: better absent than a row
  // whose value is an empty string.
  if (!where) return null
  return (
    <>
      <SettingsRow icon="🗄️" tint="#0f8a8a" label="Records kept in"
        sub={st && st.size_bytes
          ? `${where} — ${formatBytes(st.size_bytes)}`
          : where}
        onClick={st?.can_change ? () => setOpen(true) : undefined} />
      {open && st && (
        <MoveRecordsSheet st={st} onClose={() => setOpen(false)}
          onMoved={() => { setOpen(false); load() }} />
      )}
    </>
  )
}

function MoveRecordsSheet({ st, onClose, onMoved }: {
  st: RecordsLocation; onClose: () => void; onMoved: () => void
}) {
  const toast = useToast()
  const [path, setPath] = useState('')
  const [busy, setBusy] = useState<'' | 'check' | 'move'>('')
  const [checked, setChecked] = useState<{ need_bytes: number; free_bytes: number
                                           not_empty: boolean } | null>(null)
  const [done, setDone] = useState('')

  async function check() {
    setBusy('check'); setChecked(null)
    try {
      setChecked(await api('/api/system/records-location/check',
        { method: 'POST', body: { path } }))
    } catch (e) { toast(errorMessage(e, 'That folder will not work')) }
    finally { setBusy('') }
  }

  async function move() {
    setBusy('move')
    try {
      const r = await api<{ message: string }>('/api/system/records-location',
        { method: 'POST', body: { path } })
      setDone(r.message)
    } catch (e) { toast(errorMessage(e, 'Could not move the records')); setBusy('') }
  }

  if (done) {
    return (
      <Sheet title="Records copied" onClose={onMoved}>
        <p style={{ color: 'var(--ink-soft)', fontSize: 14, lineHeight: 1.6 }}>{done}</p>
        <button className="btn block" style={{ marginTop: 14 }} onClick={onMoved}>Done</button>
      </Sheet>
    )
  }

  return (
    <Sheet title="Move my records" onClose={onClose}>
      <p style={{ color: 'var(--ink-soft)', fontSize: 13.5, lineHeight: 1.6 }}>
        They are in <b style={{ wordBreak: 'break-all' }}>{st.path}</b>
        {st.size_bytes ? <> — {formatBytes(st.size_bytes)}</> : null}.
      </p>
      <Field label="New folder">
        <input className="input" value={path} placeholder="/Volumes/MyDrive/SafeNest/data"
          autoCapitalize="off" autoCorrect="off" spellCheck={false}
          onChange={(e) => { setPath(e.target.value); setChecked(null) }} />
      </Field>
      <p style={{ color: 'var(--ink-faint)', fontSize: 12.5, lineHeight: 1.55 }}>
        The full path to a folder on this computer or a drive plugged into it.
        It is created if it does not exist.
      </p>

      {checked && (
        <div className="card" style={{ padding: '12px 14px', marginTop: 10 }}>
          <div style={{ fontSize: 13.5, fontWeight: 700 }}>That folder will work</div>
          <div className="upbar-sub">
            Needs {formatBytes(checked.need_bytes)}, {formatBytes(checked.free_bytes)} free.
            {checked.not_empty && ' There are already other files in it; they are left alone.'}
          </div>
        </div>
      )}

      {/* Said before the button, not after. Copying is the safe half; the part
          worth knowing is that nothing changes until the app is restarted, and
          that the old folder is deliberately not deleted. */}
      <ul style={{ color: 'var(--ink-soft)', fontSize: 13, lineHeight: 1.7,
                   paddingLeft: 18, margin: '12px 0 4px' }}>
        <li>Everything is <b>copied</b>. Your current folder is left exactly as it is.</li>
        <li>Close the app and open it again to start using the new folder.</li>
        <li>Delete the old folder yourself, once you have checked it all arrived.</li>
      </ul>

      {!checked
        ? <button className="btn block" style={{ marginTop: 14 }}
            disabled={!path.trim() || busy === 'check'} onClick={check}>
            {busy === 'check' ? 'Checking…' : 'Check this folder'}
          </button>
        : <button className="btn block" style={{ marginTop: 14 }}
            disabled={busy === 'move'} onClick={move}>
            {busy === 'move' ? 'Copying — this can take a while…' : 'Copy my records there'}
          </button>}
      <button className="btn ghost block" style={{ marginTop: 8 }} onClick={onClose}>
        Not now
      </button>
    </Sheet>
  )
}

interface Household {
  people: { id: number; name: string; email: string; role: string; status: string
            initials: string; is_you: boolean; created_at: string | null }[]
  allowed: number
  used: number
  unlimited: boolean
  can_add: boolean
  can_manage: boolean
}

/** The people who can sign in to this copy — the owner and their family.
 *
 * A licensed copy has no administrator by design, so the ordinary user-management
 * screen is unreachable there and the licence holder could not add their own
 * spouse or child. Same arrangement as the web address: allowed in a licensed
 * copy, admin-only on the publisher's own installation. How many is set by the
 * licence, not by anything on this machine.
 *
 * A row inside Account rather than a section of its own. It had a heading, a card
 * and a two-line footer to say one thing — how many sign-ins are left — and it
 * sat between the firewall and the licence, which is not where anyone looks for
 * "who else can get in".
 */
function HouseholdRow() {
  const toast = useToast()
  const [st, setSt] = useState<Household | null>(null)
  const [open, setOpen] = useState(false)

  const load = useCallback(() => {
    api<Household>('/api/household').then(setSt).catch(() => setSt(null))
  }, [])
  useEffect(() => { load() }, [load])

  if (!st) return null

  const limit = st.unlimited ? 'No limit' : `${st.used} of ${st.allowed}`
  return (
    <>
      <SettingsRow icon="👪" tint="var(--c-people)" label="Who can sign in"
        sub={st.unlimited
          ? 'Everyone keeps their own records — nobody sees anyone else\'s'
          : `Your licence covers ${st.allowed} sign-in${st.allowed === 1 ? '' : 's'}`}
        value={limit} onClick={() => setOpen(true)} />
      {open && <HouseholdSheet state={st} onClose={() => setOpen(false)}
        onChanged={load} toast={toast} />}
    </>
  )
}

function HouseholdSheet({ state, onClose, onChanged, toast }: {
  state: Household; onClose: () => void; onChanged: () => void
  toast: (m: string) => void
}) {
  const [st, setSt] = useState(state)
  const [adding, setAdding] = useState(false)
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [pw, setPw] = useState('')
  const [busy, setBusy] = useState(false)

  const reload = useCallback(async () => {
    const next = await api<Household>('/api/household')
    setSt(next)
    onChanged()
  }, [onChanged])

  async function add() {
    setBusy(true)
    try {
      await api('/api/household', {
        method: 'POST',
        body: { name: name.trim(), email: email.trim(), password: pw },
      })
      setName(''); setEmail(''); setPw(''); setAdding(false)
      await reload()
      toast('They can sign in now')
    } catch (e) { toast(errorMessage(e, 'Could not add them')) }
    finally { setBusy(false) }
  }

  async function remove(id: number, who: string) {
    if (!confirm(`Remove ${who}? Their records stay on this computer but they can no longer sign in.`)) return
    setBusy(true)
    try {
      await api(`/api/household/${id}`, { method: 'DELETE' })
      await reload()
      toast('Removed')
    } catch (e) { toast(errorMessage(e, 'Could not remove them')) }
    finally { setBusy(false) }
  }

  const pwBad = pw.length > 0 && pw.length < 12 ? 'At least 12 characters' : ''

  return (
    <Sheet title="Family members" onClose={onClose}>
      <SettingsGroup footer={st.unlimited
        ? 'Your licence has no limit on sign-ins.'
        : `${st.used} of ${st.allowed} used. Ask your supplier if you need more.`}>
        {st.people.map(p => (
          <SettingsRow key={p.id} icon={p.initials} tint="var(--brand)"
            label={p.name + (p.is_you ? ' (you)' : '')} sub={p.email}
            right={p.is_you ? undefined : (
              <button className="btn ghost sm" disabled={busy}
                onClick={() => remove(p.id, p.name)}>Remove</button>
            )} />
        ))}
      </SettingsGroup>

      {!adding && (
        <button className="btn block" disabled={!st.can_add || busy}
          onClick={() => setAdding(true)}>
          {st.can_add ? 'Add someone' : 'No sign-ins left on this licence'}
        </button>
      )}

      {adding && (
        <SettingsBlock>
          <Field label="Their name">
            <input className="input" value={name} autoFocus maxLength={120}
              onChange={(e) => setName(e.target.value)} placeholder="Full name" />
          </Field>
          <Field label="Their email">
            <input className="input" type="email" value={email} autoComplete="off"
              autoCapitalize="off" spellCheck={false}
              onChange={(e) => setEmail(e.target.value)} placeholder="name@example.com" />
          </Field>
          <Field label="A password for them">
            <input className="input" type="password" value={pw} autoComplete="new-password"
              onChange={(e) => setPw(e.target.value)} placeholder="At least 12 characters" />
          </Field>
          {pwBad && <p className="form-hint warn">{pwBad}</p>}
          <p className="form-hint">
            They can change this once they sign in. Their records are their own —
            you will not see them, and they will not see yours.
          </p>
          <div className="brand-actions">
            <button className="btn" disabled={busy || !name.trim() || !email.trim() || !!pwBad || pw.length < 12}
              onClick={add}>{busy ? 'Adding…' : 'Add them'}</button>
            <button className="btn ghost" disabled={busy}
              onClick={() => setAdding(false)}>Cancel</button>
          </div>
        </SettingsBlock>
      )}
    </Sheet>
  )
}

interface LocalNetwork {
  platform: string
  /** "This computer only" was chosen. */
  lan_off?: boolean
  rule: boolean
  private_network: boolean
  networks: { name: string; category: string }[]
  allowed: boolean
  address: string
  advice: string
}

/** Whether a phone on the same Wi-Fi can actually reach this computer.
 *
 * Its own block because it fails invisibly: the launcher prints a phone address,
 * the server really is listening on it, and Windows Firewall drops the connection
 * in between. From the phone that is an ordinary timeout, so nothing anywhere
 * tells the person what is wrong — which is exactly what happened.
 */
function LocalNetworkRow() {
  const toast = useToast()
  const [st, setSt] = useState<LocalNetwork | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    api<LocalNetwork>('/api/hosting/local-network').then(setSt).catch(() => setSt(null))
  }, [])
  useEffect(() => { load() }, [load])

  if (!st) return null
  // A Mac has no firewall rule or Public network to fix. Its rule is the app's
  // own: phones are let in on the Wi-Fi it was set up on and on any the owner
  // allowed, and kept out everywhere else (lanaccess). Without this row a Mac
  // owner on a new Wi-Fi had no button at all.
  if (st.platform === 'mac') return <MacWifiRow st={st} onChange={setSt} />
  if (st.platform !== 'windows') return null

  async function run(path: string, done: string) {
    setBusy(true)
    try {
      await api(path, { method: 'POST' })
      const next = await api<LocalNetwork>('/api/hosting/local-network')
      setSt(next)
      toast(next.allowed ? 'Phones on your Wi-Fi can reach this computer now' : done)
    } catch (e) { toast(errorMessage(e, 'Windows would not allow it')) }
    finally { setBusy(false) }
  }

  const netName = st.networks[0]?.name || 'this network'

  return (
    <SettingsDisclosure icon="📶" tint={st.allowed ? 'var(--ok)' : 'var(--warn)'}
      label="Phones on this Wi-Fi"
      sub={st.allowed
        ? 'Windows is letting your other devices through'
        : 'Windows is blocking your other devices'}
      // Collapsed, but never collapsed silently over a problem: the whole reason
      // this block exists is that it fails invisibly, so a blocked state badges.
      attention={!st.allowed}>
      <SettingsBlock>
        <p className="form-hint" style={{ marginTop: 0 }}>
          Two things have to be true before a phone on the same Wi-Fi can open this
          app, and they fail in exactly the same way — the address simply never
          answers. They are shown separately so you can see which one is missing.
        </p>
        <div className="ao">
          {/* Windows Firewall */}
          <div className={`ao-state${st.rule ? ' on' : ''}`}>
            <span className="ao-dot" aria-hidden="true" />
            <div>
              <b>{st.rule ? 'Windows Firewall allows it' : 'Blocked by Windows Firewall'}</b>
              <span>{st.rule
                ? 'Other devices here may connect.'
                : 'Windows is dropping connections from your other devices.'}</span>
            </div>
          </div>
          {!st.rule && (
            <button className="btn block" disabled={busy}
              onClick={() => run('/api/hosting/local-network', 'Firewall rule added')}>
              {busy ? 'Asking Windows…' : 'Allow through the firewall'}
            </button>
          )}

          {/* Network category. A Public network ignores the rule above entirely,
              so a copy can look correctly configured and still be unreachable. */}
          <div className={`ao-state${st.private_network ? ' on' : ''}`} style={{ marginTop: 12 }}>
            <span className="ao-dot" aria-hidden="true" />
            <div>
              <b>{st.private_network
                ? 'This Wi-Fi is treated as a home network'
                : `“${netName}” is set to Public`}</b>
              <span>{st.private_network
                ? 'Devices here are allowed to find this computer.'
                : 'On a Public network Windows hides this computer from your own devices, even with the firewall rule above.'}</span>
            </div>
          </div>
          {!st.private_network && (
            <button className="btn ghost block" style={{ marginTop: 8 }} disabled={busy}
              onClick={() => run('/api/hosting/local-network/private', 'Network changed')}>
              {busy ? 'Asking Windows…' : 'Treat this Wi-Fi as my home network'}
            </button>
          )}

          {st.allowed && st.address && (
            <p className="form-hint" style={{ marginTop: 12, marginBottom: 0 }}>
              Open <code>{st.address}</code> on your phone, while it is on the same Wi-Fi.
            </p>
          )}
          {!st.allowed && (
            <p className="form-hint" style={{ marginTop: 12, marginBottom: 0 }}>
              Windows will ask for permission. Only do this on a network you trust —
              your own home or office, not public Wi-Fi.
            </p>
          )}
        </div>
      </SettingsBlock>
    </SettingsDisclosure>
  )
}

/** The Mac's "Phones on this Wi-Fi": one of three states, whichever is true now.
 *  Not badged when phones are kept out: on a Mac that is the safe answer in a
 *  café, and a refused phone is told to come to this row, so nothing fails
 *  invisibly the way the Windows firewall does. */
function MacWifiRow({ st, onChange }: { st: LocalNetwork; onChange: (s: LocalNetwork) => void }) {
  const toast = useToast()
  const [busy, setBusy] = useState(false)
  const off = !!st.lan_off
  const here = !off && st.allowed

  async function change(method: 'POST' | 'DELETE', done: string) {
    setBusy(true)
    try {
      // POST allows this Wi-Fi (and clears "this Mac only"); DELETE keeps it to this Mac.
      await api('/api/hosting/local-network', { method })
      onChange(await api<LocalNetwork>('/api/hosting/local-network'))
      toast(done)
    } catch (e) { toast(errorMessage(e, 'Could not change it')) }
    finally { setBusy(false) }
  }

  const title = here ? 'Your phone can use this Mac here'
    : off ? 'This Mac only'
    : 'A different Wi-Fi: phones here are kept out'
  const text = here ? 'Phones on this Wi-Fi can use this Mac. On other Wi-Fi they are kept out.'
    : off ? 'No phone can connect on any Wi-Fi. The internet address still works, if you set one up.'
    : 'Good in a café or an office. At a second home you trust, allow it.'

  return (
    <SettingsDisclosure icon="📶" tint={here ? 'var(--ok)' : off ? 'var(--ink-faint)' : 'var(--warn)'}
      label="Phones on this Wi-Fi" sub={title}>
      <SettingsBlock>
        <div className="ao">
          <div className={`ao-state${here ? ' on' : off ? '' : ' warn'}`}>
            <span className="ao-dot" aria-hidden="true" />
            <div>
              <b>{title}</b>
              <span>{text}</span>
            </div>
          </div>
          {here ? (
            <button className="btn ghost block" disabled={busy}
              onClick={() => change('DELETE', 'Only this Mac can open it now')}>
              {busy ? 'Changing…' : 'Keep it to this Mac only'}
            </button>
          ) : (
            <button className="btn block" disabled={busy}
              onClick={() => change('POST', 'Phones on this Wi-Fi can use this Mac now')}>
              {busy ? 'Changing…' : off ? 'Allow phones on this Wi-Fi' : 'Allow on this Wi-Fi'}
            </button>
          )}
          {here && st.address && (
            <p className="form-hint" style={{ marginTop: 12, marginBottom: 0 }}>
              Open <code>{st.address}</code> on your phone, while it is on the same Wi-Fi.
            </p>
          )}
        </div>
      </SettingsBlock>
    </SettingsDisclosure>
  )
}

/** "Keep it running" (canvas e274beec, the no-sleep board): three things a
 *  phone needs from this computer at nine in the evening, each shown on its own
 *  because each fails on its own.
 *
 *    Start with this computer      autostart.py: a restart no longer takes it down.
 *    Don't sleep while plugged in  keepawake.py: nor does the idle timer.
 *    Reachable from anywhere       the connector; a state, not a switch.
 *
 *  Open rather than a collapsed disclosure: these are the switches the Connect
 *  window points people at, and a half-configured state (serving, but asleep
 *  or unreachable) should be visible without a tap. */
function KeepRunning({ onSetUp, publicUrl }: { onSetUp: () => void; publicUrl: string }) {
  const toast = useToast()
  const [st, setSt] = useState<AlwaysOn | null>(null)
  const [busy, setBusy] = useState<'' | 'start' | 'awake'>('')

  useEffect(() => {
    api<AlwaysOn>('/api/hosting/always-on').then(setSt).catch(() => setSt(null))
  }, [])

  // Managers only (the server says no to anyone else), and nothing to show
  // until it has answered.
  if (!st) return null

  const on = st.startup.enabled
  // Installed by install-services.ps1 as a SYSTEM task, or by whoever set this
  // machine up. Either way it is not ours to switch off: a switch here would
  // report success and change nothing.
  const managed = !!st.startup.managed
  const tunnelOk = st.tunnel.running
  const aw = st.awake

  async function toggleStart() {
    setBusy('start')
    try {
      const next = await api<AlwaysOn>('/api/hosting/always-on', { method: on ? 'DELETE' : 'POST' })
      setSt((s) => ({ ...next, awake: next.awake ?? s?.awake }))
      toast(next.startup.enabled
        ? `${appName()} will start when this computer starts`
        : 'It will no longer start on its own')
    } catch (e) { toast(errorMessage(e, 'Could not change that')) }
    finally { setBusy('') }
  }

  async function toggleAwake() {
    if (!aw) return
    setBusy('awake')
    try {
      const r = await api<{ awake: KeepAwake }>('/api/hosting/keep-awake', { method: aw.enabled ? 'DELETE' : 'POST' })
      setSt((s) => (s ? { ...s, awake: r.awake } : s))
      toast(r.awake.enabled
        ? 'This computer stays awake while it is plugged in'
        : 'This computer sleeps as usual again')
    } catch (e) { toast(errorMessage(e, 'Could not change that')) }
    finally { setBusy('') }
  }

  return (
    <SettingsGroup title="Keep it running">
      <div className="kr">
        <div className="set-row">
          <span className="fa-tile sm green"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M12 3v8" /><path d="M6.4 6.6a8 8 0 1 0 11.2 0" /></svg></span>
          <span className="set-text">
            <span className="set-label">Start with this computer</span>
            <span className="set-sub">{!st.startup.supported
              ? st.startup.reason
              : managed
                ? 'Runs as a background service, even when nobody is signed in. To change it, use the script that installed it.'
                : 'Opens by itself when you switch the computer on.'}</span>
            {on && !managed && st.startup.path && (
              <span className="set-sub">Saved as <code>{st.startup.path}</code>. Deleting that file turns it off too.</span>
            )}
          </span>
          {managed
            ? <span className="cp-pill green">Service</span>
            : <Toggle checked={on} label="Start with this computer" disabled={busy !== '' || !st.startup.supported}
                onClick={toggleStart} />}
        </div>

        {aw && (
          <div className={`set-row top${aw.supported ? ' new' : ''}`}>
            <span className="fa-tile sm amber"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M13 2 4 14h7l-1 8 9-12h-7z" /></svg></span>
            <span className="set-text">
              <span className="kr-l"><span className="set-label">Don’t sleep while plugged in</span>{aw.supported && <span className="kr-new">NEW</span>}</span>
              <span className="set-sub">{aw.supported
                ? 'Your phone can reach your photos and files at any hour. The screen still turns off. On battery, or with a laptop’s lid closed, it sleeps as usual.'
                : aw.reason}</span>
              {aw.enabled && (aw.awake_now
                ? <span className="kr-state ok">Plugged in, staying awake now</span>
                : <span className="kr-state warn">On battery now, so it can sleep</span>)}
            </span>
            <Toggle checked={aw.enabled} label="Don’t sleep while plugged in" disabled={busy !== '' || !aw.supported}
              onClick={toggleAwake} />
          </div>
        )}

        <div className="set-row">
          <span className="fa-tile sm blue"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18" /></svg></span>
          <span className="set-text">
            <span className="set-label">Reachable from anywhere</span>
            <span className="set-sub">{tunnelOk
              ? (publicUrl ? `${publicUrl.replace(/^https?:\/\//, '')} is up.` : 'Your web address is up.')
              : st.tunnel.installed
                ? 'No web address yet. Your phone works on home Wi-Fi only.'
                : 'The Cloudflare connector is not on this computer yet.'}</span>
          </span>
          {tunnelOk
            ? <span className="cp-pill green">Live</span>
            : <button type="button" className="cp-pill-btn" onClick={onSetUp}>Set up</button>}
        </div>

        <SettingsBlock>
          <div className="fa-tip"><b aria-hidden="true">i</b>
            <span>{managed
              ? 'The background service was installed outside the app. The other switch needs no administrator rights.'
              : 'No administrator rights needed. Turning these off puts the computer back to how it was.'}</span>
          </div>
        </SettingsBlock>
      </div>
    </SettingsGroup>
  )
}

function Toggle({ checked, label, disabled, onClick }: {
  checked: boolean; label: string; disabled?: boolean; onClick: () => void
}) {
  return (
    <button type="button" className={`switch${checked ? ' on' : ''}`} role="switch" aria-checked={checked}
      aria-label={label} disabled={disabled} onClick={onClick}><span /></button>
  )
}


// ------------------------------------------------------------ two-step sign-in
/** Turn a second factor on and off — an authenticator app, email codes, or both.
 *
 *  The server has had a complete, careful implementation of this for a long
 *  time — a single-use challenge, recovery codes hashed at rest, the disable
 *  path gated on the password rather than the session — and for a long while
 *  NOTHING in the app called any of it.
 *
 *  Rules the screen has to respect, all of them decided by the server:
 *
 *   - Setup does not enable. /2fa/setup stores a secret and stops; the code has
 *     to verify before the app is switched on, and email codes only switch on
 *     once a code sent to the inbox comes back — a mistyped setup that switched
 *     it on would lock somebody out of their own records.
 *   - The recovery codes are shown exactly once. They are stored hashed, so the
 *     response that carries them is the only time they are readable. One set
 *     covers both methods, and turning either on issues a fresh set.
 *   - EVERY change asks for the password, not just the session — turning a
 *     method off, but also turning one ON: a stolen session that could switch
 *     on a second factor the owner does not hold would lock the owner out.
 *   - Every change retires the account's other sessions and hands back a fresh
 *     token. This screen sends adopt_token and stores what comes back
 *     (adoptToken below), or the very next call — the status refresh — would
 *     come back 401 and sign this tab out with the codes still on screen.
 */
function adoptToken(r: { token?: string } | null | undefined) {
  if (r?.token) tokenStore.set(r.token)
}

function TwoFactorRow() {
  const toast = useToast()
  const [st, setSt] = useState<TwoFactorStatus | null>(null)
  const [open, setOpen] = useState(false)

  const load = useCallback(() => {
    api<TwoFactorStatus>('/api/auth/2fa').then(setSt).catch(() => setSt(null))
  }, [])
  useEffect(() => { load() }, [load])

  // Renders nothing rather than a dead row if the endpoint is not there — an
  // older server, or a build without it.
  if (!st) return null

  const totpOn = st.totp ?? st.enabled
  const emailOn = !!st.email
  const on = totpOn || emailOn
  const which = totpOn && emailOn ? 'App and email' : totpOn ? 'Authenticator app' : 'Email codes'
  const low = on && st.recovery_left > 0 && st.recovery_left <= 2
  return (
    <>
      <SettingsRow icon="🔐" tint={on ? 'var(--ok)' : 'var(--ink-faint)'}
        label="Two-step sign-in"
        sub={on
          ? (st.recovery_left === 0
              ? `${which} — no recovery codes left`
              : `${which} — ${st.recovery_left} recovery code${st.recovery_left === 1 ? '' : 's'} left`)
          : 'Ask for a code as well as your password'}
        value={on ? (low ? '⚠️ On' : 'On') : 'Off'}
        onClick={() => setOpen(true)} />
      {open && <TwoFactorSheet st={st} onClose={() => setOpen(false)}
        onChanged={load} toast={toast} />}
    </>
  )
}

type TwoFactorDialog = null | 'totp-on' | 'totp-off' | 'email-on' | 'email-off' | 'regen'

function TwoFactorSheet({ st, onClose, onChanged, toast }: {
  st: TwoFactorStatus
  onClose: () => void
  onChanged: () => void
  toast: (m: string) => void
}) {
  const [dialog, setDialog] = useState<TwoFactorDialog>(null)
  const [codes, setCodes] = useState<string[]>([])
  const back = useCallback(() => setDialog(null), [])

  const totpOn = st.totp ?? st.enabled
  const emailOn = !!st.email
  const any = totpOn || emailOn
  const hint = st.email_hint || 'your email'

  // New recovery codes replace whatever was on screen — shown once, no way back.
  const showCodes = (c: string[]) => { setCodes(c); setDialog(null); onChanged() }

  if (codes.length) return <RecoveryCodesSheet codes={codes} onClose={onClose} toast={toast} />

  if (dialog === 'totp-on') return <TotpSetupSheet onClose={back} onCodes={showCodes} toast={toast} />
  if (dialog === 'email-on') return <EmailEnableDialog hint={hint} onClose={back} onCodes={showCodes} />
  if (dialog === 'totp-off') {
    return (
      <PasswordDialog title="Turn off the authenticator app" cta="Turn off" danger icon="📱"
        hint={emailOn ? 'Email codes stay on.' : 'Signing in will need only your password.'}
        onClose={back}
        onConfirm={async (password) => {
          adoptToken(await api<{ token?: string }>('/api/auth/2fa/disable',
            { method: 'POST', body: { password, adopt_token: true } }))
          toast('Authenticator app is off'); onChanged(); back()
        }} />
    )
  }
  if (dialog === 'email-off') {
    return (
      <PasswordDialog title="Turn off email codes" cta="Turn off" danger icon="✉️"
        hint={totpOn ? 'The authenticator app stays on.' : 'Signing in will need only your password.'}
        onClose={back}
        onConfirm={async (password) => {
          adoptToken(await api<{ token?: string }>('/api/auth/2fa/email/disable',
            { method: 'POST', body: { password, adopt_token: true } }))
          toast('Email codes are off'); onChanged(); back()
        }} />
    )
  }
  if (dialog === 'regen') {
    return (
      <PasswordDialog title="Make new recovery codes" cta="Make new codes" icon="🔑"
        hint="The old codes stop working."
        onClose={back}
        onConfirm={async (password) => {
          const r = await api<{ recovery_codes: string[]; token?: string }>('/api/auth/2fa/recovery/new',
            { method: 'POST', body: { password, adopt_token: true } })
          adoptToken(r); showCodes(r.recovery_codes)
        }} />
    )
  }

  const emailBlocked = !emailOn && st.email_available === false
  return (
    <Sheet title="Two-step sign-in" onClose={onClose}>
      <p className="muted" style={{ fontSize: 13.5, marginTop: 0 }}>
        Signing in asks for a code as well as your password, so a stolen password
        is not enough on its own. Use either method, or both.
      </p>
      <div className="card" style={{ padding: '4px 14px', marginBottom: 14 }}>
        <MfaMethodRow icon="📱" label="Authenticator app" on={totpOn}
          sub={totpOn ? 'Codes from the app on your phone'
                      : 'Google Authenticator, Authy, 1Password or your phone’s built-in one'}
          action={totpOn ? 'Turn off' : 'Set up'} danger={totpOn}
          onClick={() => setDialog(totpOn ? 'totp-off' : 'totp-on')} />
        <div style={{ borderTop: '1px solid var(--line)' }} />
        <MfaMethodRow icon="✉️" label="Email" on={emailOn}
          sub={emailOn ? `Codes sent to ${hint}`
               : emailBlocked ? 'This server is not set up to send email'
               : `A code sent to ${hint} each time you sign in`}
          action={emailOn ? 'Turn off' : 'Turn on'} danger={emailOn} disabled={emailBlocked}
          onClick={() => setDialog(emailOn ? 'email-off' : 'email-on')} />
      </div>
      {any && (
        <>
          <p className="muted" style={{ fontSize: 13.5 }}>
            On since {st.since ? fmtDateTime(st.since) : 'recently'}.{' '}
            {st.recovery_left === 0
              ? 'You have no recovery codes left — make new ones now, or losing your phone or inbox means losing the account.'
              : `${st.recovery_left} recovery code${st.recovery_left === 1 ? '' : 's'} left.`}
          </p>
          <button className="btn ghost block" onClick={() => setDialog('regen')}>
            Make new recovery codes
          </button>
        </>
      )}
      <p className="form-hint" style={{ marginBottom: 0 }}>
        Every change here asks for your password: a session alone should not be
        able to change how the account it is signed in to is protected.
      </p>
    </Sheet>
  )
}

function MfaMethodRow({ icon, label, sub, on, action, danger, disabled, onClick }: {
  icon: string; label: string; sub: string; on: boolean
  action: string; danger?: boolean; disabled?: boolean; onClick: () => void
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 12, padding: '12px 0' }}>
      <span aria-hidden="true" style={{
        width: 38, height: 38, borderRadius: 11, display: 'grid', placeItems: 'center', flex: 'none',
        background: on ? 'color-mix(in srgb, var(--ok) 16%, transparent)' : 'var(--line)', fontSize: 18,
        color: on ? 'var(--ok)' : 'var(--ink-soft)',
      }}>{settingsGlyph(icon)}</span>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 700, fontSize: 14.5 }}>
          {label}{' '}
          <span style={{ fontSize: 12, fontWeight: 700, color: on ? 'var(--ok)' : 'var(--ink-faint)' }}>
            {on ? 'On' : 'Off'}
          </span>
        </div>
        <div className="muted" style={{ fontSize: 12.5 }}>{sub}</div>
      </div>
      <button className={`btn sm${danger ? ' ghost' : ''}`} disabled={disabled} onClick={onClick}
        style={danger ? { color: '#dc2626' } : undefined}>{action}</button>
    </div>
  )
}

/** The one small "confirm with your password" dialog every 2FA change uses. */
function PasswordDialog({ title, cta, hint, icon, danger, onConfirm, onClose }: {
  title: string; cta: string; hint?: string; icon: string; danger?: boolean
  onConfirm: (password: string) => Promise<void>
  onClose: () => void
}) {
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  async function submit() {
    if (!password || busy) return
    setErr(''); setBusy(true)
    try { await onConfirm(password) } catch (e) { setErr(errorMessage(e, 'That did not work')); setBusy(false) }
  }
  return (
    <Sheet title={title} onClose={onClose} size="sm">
      <form className="nf-form" onSubmit={(e) => { e.preventDefault(); submit() }}>
        <div className="nf-row">
          <span className="nf-ic" style={{ background: danger ? '#fee2e2' : '#e0e7ff', color: danger ? '#dc2626' : '#4338ca', fontSize: 20 }} aria-hidden="true">{settingsGlyph(icon)}</span>
          <label className="nf-field">
            <span>Your password</span>
            <input className="input" type="password" autoFocus value={password}
              autoComplete="current-password" placeholder="••••••••"
              onChange={(e) => setPassword(e.target.value)} />
          </label>
        </div>
        {hint && <p className="nf-where flush" style={{ whiteSpace: 'normal' }}>{hint}</p>}
        {err && <p className="form-hint warn" style={{ margin: 0 }}>{err}</p>}
        <div className="nf-acts">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className={`btn${danger ? ' danger' : ''}`} disabled={!password || busy}>
            {busy ? 'Checking…' : cta}
          </button>
        </div>
      </form>
    </Sheet>
  )
}

/** Turning email codes on: password → a code sent to the inbox → that code. */
function EmailEnableDialog({ hint, onClose, onCodes }: {
  hint: string
  onClose: () => void
  onCodes: (codes: string[]) => void
}) {
  const [step, setStep] = useState<'password' | 'code'>('password')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [sentTo, setSentTo] = useState(hint)
  const [resendIn, setResendIn] = useState(0)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (resendIn <= 0) return
    const id = window.setTimeout(() => setResendIn((s) => s - 1), 1000)
    return () => window.clearTimeout(id)
  }, [resendIn])

  async function send() {
    setErr(''); setBusy(true)
    try {
      const r = await api<EmailCodeSent>('/api/auth/2fa/email/start',
        { method: 'POST', body: { password } })
      setSentTo(r.email_hint); setResendIn(r.resend_in || 60); setStep('code'); setCode('')
    } catch (e) {
      if (e instanceof ApiError && e.status === 429) {
        const m = /(\d+)\s*s\b/.exec(e.message)
        setResendIn(m ? Number(m[1]) : 60)
      }
      setErr(errorMessage(e, 'Could not send the code'))
    } finally { setBusy(false) }
  }

  async function verify() {
    setErr(''); setBusy(true)
    try {
      const r = await api<{ recovery_codes: string[]; token?: string }>('/api/auth/2fa/email/enable',
        { method: 'POST', body: { code: code.trim(), adopt_token: true } })
      adoptToken(r); onCodes(r.recovery_codes)
    } catch (e) { setErr(errorMessage(e, 'That code was not accepted')); setBusy(false) }
  }

  return (
    <Sheet title="Turn on email codes" onClose={onClose} size="sm">
      <form className="nf-form" onSubmit={(e) => { e.preventDefault(); if (step === 'password') send(); else verify() }}>
        <div className="nf-row">
          <span className="nf-ic" style={{ background: '#e0e7ff', fontSize: 20 }} aria-hidden="true">✉️</span>
          {step === 'password' ? (
            <label className="nf-field">
              <span>Your password</span>
              <input className="input" type="password" autoFocus value={password}
                autoComplete="current-password" placeholder="••••••••"
                onChange={(e) => setPassword(e.target.value)} />
            </label>
          ) : (
            <label className="nf-field">
              <span>Code sent to {sentTo}</span>
              <input className="input" autoFocus value={code} inputMode="numeric" maxLength={6}
                autoComplete="one-time-code" placeholder="000000"
                onChange={(e) => setCode(e.target.value)}
                style={{ letterSpacing: '0.35em', textAlign: 'center' }} />
            </label>
          )}
        </div>
        <p className="nf-where flush" style={{ whiteSpace: 'normal' }}>
          {step === 'password'
            ? `We will email a code to ${sentTo} to check it reaches you. Nothing changes until it comes back.`
            : <>The code expires in 10 minutes.{' '}
                <button type="button" className="btn ghost sm" style={{ marginLeft: 4 }}
                  disabled={busy || resendIn > 0} onClick={send}>
                  {resendIn > 0 ? `Resend in ${resendIn}s` : 'Resend'}
                </button></>}
        </p>
        {err && <p className="form-hint warn" style={{ margin: 0 }}>{err}</p>}
        <div className="nf-acts">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          {step === 'password'
            ? <button type="submit" className="btn" disabled={!password || busy}>{busy ? 'Sending…' : 'Send code'}</button>
            : <button type="submit" className="btn" disabled={code.trim().length < 6 || busy}>{busy ? 'Checking…' : 'Turn on'}</button>}
        </div>
      </form>
    </Sheet>
  )
}

/** Turning the authenticator app on: a key to add, then its code AND the password. */
function TotpSetupSheet({ onClose, onCodes, toast }: {
  onClose: () => void
  onCodes: (codes: string[]) => void
  toast: (m: string) => void
}) {
  const [secret, setSecret] = useState('')
  const [uri, setUri] = useState('')
  const [code, setCode] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    let live = true
    api<{ secret: string; uri: string }>('/api/auth/2fa/setup', { method: 'POST' })
      .then((r) => { if (live) { setSecret(r.secret); setUri(r.uri) } })
      .catch((e) => { if (live) setErr(errorMessage(e, 'Could not start the setup')) })
    return () => { live = false }
  }, [])

  async function enable() {
    setErr(''); setBusy(true)
    try {
      const r = await api<{ recovery_codes: string[]; token?: string }>('/api/auth/2fa/enable',
        { method: 'POST', body: { code: code.trim(), password, adopt_token: true } })
      adoptToken(r); onCodes(r.recovery_codes)
    } catch (e) { setErr(errorMessage(e, 'That code was not accepted')); setBusy(false) }
  }

  return (
    <Sheet title="Set up the authenticator app" onClose={onClose}>
      <p className="muted" style={{ fontSize: 13.5, marginTop: 0 }}>
        In an authenticator app — Google Authenticator, Authy, 1Password, or your
        phone&rsquo;s built-in one — add an account and paste this key.
      </p>
      <Field label="Setup key">
        <input className="input" value={secret} readOnly placeholder={err ? '' : 'Making a key…'}
          onFocus={(e) => e.currentTarget.select()}
          style={{ fontFamily: 'monospace', letterSpacing: '0.08em' }} />
      </Field>
      <button className="btn ghost sm" style={{ marginBottom: 14 }} disabled={!secret}
        onClick={() => {
          navigator.clipboard?.writeText(secret).then(() => toast('Key copied')).catch(() => { })
        }}>Copy the key</button>
      {/* On a phone the authenticator can take the whole thing in one tap, which
          removes the commonest setup error: a mistyped key that produces codes
          that never work and gives no clue why. */}
      {uri && (
        <p style={{ fontSize: 13, margin: '0 0 16px' }}>
          <a href={uri} style={{ color: 'var(--brand)', fontWeight: 700 }}>
            Open it in my authenticator app →
          </a>
        </p>
      )}
      <form onSubmit={(e) => { e.preventDefault(); if (!busy && code.trim().length >= 6 && password) enable() }}>
        <Field label="Now type the 6-digit code it shows">
          <input className="input" value={code} onChange={(e) => setCode(e.target.value)}
            inputMode="numeric" maxLength={6} placeholder="000000" autoComplete="one-time-code"
            style={{ letterSpacing: '0.35em', textAlign: 'center', fontSize: '1.15rem' }} />
        </Field>
        <Field label="Your password">
          <input className="input" type="password" value={password} autoComplete="current-password"
            onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" />
        </Field>
        {err && <p className="form-hint warn">{err}</p>}
        <button className="btn block" disabled={busy || !secret || code.trim().length < 6 || !password}>
          {busy ? 'Checking…' : 'Turn it on'}
        </button>
      </form>
      <p className="form-hint" style={{ marginBottom: 0 }}>
        It is not on yet. Nothing changes until that code and your password are accepted.
      </p>
    </Sheet>
  )
}

/** The codes screen has no cancel, and closing it is the only way out. That is
 *  deliberate: these are readable exactly once, and an X in the corner beside
 *  them invites exactly the mistake the warning is about. */
function RecoveryCodesSheet({ codes, onClose, toast }: {
  codes: string[]; onClose: () => void; toast: (m: string) => void
}) {
  const copyCodes = () => {
    navigator.clipboard?.writeText(codes.join('\n'))
      .then(() => toast('Copied — paste them somewhere safe')).catch(() => { })
  }
  return (
    <Sheet title="Save these recovery codes" onClose={onClose}>
      <p className="form-hint warn" style={{ marginTop: 0 }}>
        This is the only time these are shown. They are stored scrambled, so
        nobody — including you — can read them back from this app. Each one
        signs you in once if you lose your phone or cannot get to your email.
        Any older codes no longer work.
      </p>
      <div className="card" style={{ padding: 14, margin: '12px 0' }}>
        <div style={{
          display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8,
          fontFamily: 'monospace', fontSize: 14, letterSpacing: '0.04em',
        }}>
          {codes.map((c) => <div key={c}>{c}</div>)}
        </div>
      </div>
      <div style={{ display: 'flex', gap: 10 }}>
        <button className="btn ghost block" onClick={copyCodes}>Copy all</button>
        <button className="btn block" onClick={onClose}>I have saved them</button>
      </div>
    </Sheet>
  )
}
