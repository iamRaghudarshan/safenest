import { Suspense, useEffect, useRef, useState } from 'react'
import { AlertCard, AlertSummary, useAlerts } from './screens/AlertCards'
import { ScreenBoundary } from './errors'
import { createPortal } from 'react-dom'
import { useAuth } from './auth'
import { NavLink, useNav } from './nav'
import { useAttention } from './attention'
import { ConnectionBanner } from './Connection'
import { api } from './api'
import { useAppVersion } from './appVersion'
import { getSettings, syncSubscription } from './notifications'
import Login from './screens/Login'
import Activation from './screens/Activation'
import RecordsUnavailable from './screens/RecordsUnavailable'
import { StorageBanner } from './StorageBanner'
import Dashboard from './screens/Dashboard'
import Modules from './screens/Modules'
import { UploadBar } from './screens/UploadBar'
import { lazyScreen, prefetchScreens } from './lazyScreen'
import { IcHome, IcModules, IcBell, IcUser, IcWallet, IcImage, IcShield, IcLock, IcDoc, IcTrend, IcSprout, IcCheck, IcLogout } from './icons'
import { MODULES, TOOLS } from './modules'

// Lazy: the spreadsheet engine is megabytes, and only this screen needs it.
// Not prefetched (warm: false) — it stays a download only for whoever opens one.
const SheetEditor = lazyScreen(() => import('./screens/SheetEditor'), { warm: false })
const DocEditor = lazyScreen(() => import('./screens/DocEditor'), { warm: false })
import { Dropdown } from './ui'
import { ACCENTS, getAccent, applyAccent, getTopBar, getSideBar, applyBars, getTheme, applyTheme, getMenuLayout, getCollapsed, applyMenu, type Accent, type BarStyle, type Theme, type MenuLayout } from './theme'
import { useBranding } from './branding'
import safenestLogo from './assets/brand/safenest-logo.png'
import { FullLogo, isStockBrand } from './brandLogo'
import { ConnectionMenu } from './components/ConnectionSwitch'
import type { ModuleKey, InboxItem } from './types'

// Home and Modules stay in the entry chunk (they are the first paint after
// sign-in); every other screen is its own chunk — see lazyScreen.tsx.
const Loans = lazyScreen(() => import('./screens/Loans'))
const Cards = lazyScreen(() => import('./screens/Cards'))
const Insurance = lazyScreen(() => import('./screens/Insurance'))
const Investments = lazyScreen(() => import('./screens/Investments'))
const Expenses = lazyScreen(() => import('./screens/Expenses'))
const Reminders = lazyScreen(() => import('./screens/Reminders'))
const Todos = lazyScreen(() => import('./screens/Todos'))
const Habits = lazyScreen(() => import('./screens/Habits'))
const Vault = lazyScreen(() => import('./screens/Vault'))
const Gallery = lazyScreen(() => import('./screens/Gallery'))
const Documents = lazyScreen(() => import('./screens/Documents'))
const Notes = lazyScreen(() => import('./screens/Notes'))
const Masters = lazyScreen(() => import('./screens/Masters'))
const Profile = lazyScreen(() => import('./screens/Profile'))
const Activity = lazyScreen(() => import('./screens/Activity'))
const Notifications = lazyScreen(() => import('./screens/Notifications'))
const Admin = lazyScreen(() => import('./screens/Admin'))
const AdminDashboard = lazyScreen(() => import('./screens/AdminDashboard'))
const Growth = lazyScreen(() => import('./screens/Growth'))
const MailSettings = lazyScreen(() => import('./screens/MailSettings'))
const Tickets = lazyScreen(() => import('./screens/Tickets'))
const Licences = lazyScreen(() => import('./screens/Licences'))
const Search = lazyScreen(() => import('./screens/Search'))
const Sheets = lazyScreen(() => import('./screens/Sheets'))
const Docs = lazyScreen(() => import('./screens/Docs'))
const Welcome = lazyScreen(() => import('./screens/Welcome'))

const SCREENS: Record<string, React.ComponentType> = {
  home: Dashboard, modules: Modules, reminders: Reminders, profile: Profile,
  loans: Loans, cards: Cards, insurance: Insurance, investments: Investments,
  expenses: Expenses, todo: Todos, habits: Habits, vault: Vault, gallery: Gallery, documents: Documents, notes: Notes,
  masters: Masters, admin: Admin, activity: Activity, notifications: Notifications,
  licences: Licences, search: Search, analytics: AdminDashboard, growth: Growth, mail: MailSettings, tickets: Tickets,
  sheets: Sheets,
  docs: Docs,
}

// Bottom nav. `mod` (when set) gates the tab behind that module's permission.
const TABS: { key: string; label: string; Icon: (p: { className?: string }) => React.ReactElement; mod?: ModuleKey }[] = [
  { key: 'home', label: 'Home', Icon: IcHome },
  { key: 'modules', label: 'Modules', Icon: IcModules },
  { key: 'expenses', label: 'Expenses', Icon: IcWallet, mod: 'expenses' },
  { key: 'reminders', label: 'Reminders', Icon: IcBell, mod: 'reminders' },
  { key: 'gallery', label: 'Media', Icon: IcImage, mod: 'gallery' },
  { key: 'profile', label: 'Profile', Icon: IcUser },
]

// Sidebar-only search glyph (icons.tsx has no magnifier).
const IcSearch = (p: { className?: string }) => (
  <svg className={p.className} width="20" height="20" viewBox="0 0 24 24" fill="none"
       stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <circle cx="11" cy="11" r="7" /><path d="M21 21l-4.3-4.3" />
  </svg>
)
const IcMail = (p: { className?: string }) => (
  <svg className={p.className} width="20" height="20" viewBox="0 0 24 24" fill="none"
       stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 7l9 6 9-6" />
  </svg>
)
const IcTicket = (p: { className?: string }) => (
  <svg className={p.className} width="20" height="20" viewBox="0 0 24 24" fill="none"
       stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
  </svg>
)

// The desktop sidebar's groups, most-used first within each.
const MONEY: ModuleKey[] = ['expenses', 'loans', 'cards', 'insurance', 'investments']
const DAILY: ModuleKey[] = ['reminders', 'todo', 'habits', 'notes', 'vault']

/** The desktop web-app sidebar. Hidden on phones by CSS (the bottom tab bar wins
 *  there); shown at >=1024px. Reuses the same nav store and permission checks as
 *  the tab bar, so it exposes EVERY section — including the admin ones that the
 *  phone can only reach by drilling through Modules/Profile. */
function Sidebar() {
  const { user, can } = useAuth()
  const { route } = useNav()
  const brand = useBranding()
  const version = useAppVersion()

  // Every row carries its module's colour: a filled chip at rest, and the whole
  // row filled in that colour when it is the open page (Bold+, as on the phone).
  const Item = (key: string, label: string,
                Icon: (p: { className?: string }) => React.ReactElement, color = 'var(--brand)') => (
    // POSO's menu: every item is its own row with a hairline under it, and
    // the item inside the row is the pill that fills when it is open.
    <div key={key} className="snav-row">
      <NavLink to={key} className={`snav ${route === key ? 'on' : ''}`} title={label} aria-current={route === key ? 'page' : undefined}
              style={{ '--nc': color } as React.CSSProperties}>
        <span className="snav-ic"><Icon /></span><span className="snav-tx">{label}</span>
      </NavLink>
    </div>
  )
  // Photos and Files lead (they are what SafeNest is for); the rest follow.
  const LEAD: string[] = ['gallery', 'documents']
  const leadLabel: Record<string, string> = { gallery: 'Media', documents: 'Files' }
  // A plain heading per group with a hairline after it; each row's icon sits
  // in a tile tinted with its module's colour (design B, 22 Dec 2026).
  const group = (label: string, tone: string, items: React.ReactNode[]) => items.length === 0 ? null : (
    <div key={label} className="sb-sec" style={{ '--sbt': tone } as React.CSSProperties}>
      <div className="sb-label"><span className="sb-name">{label}</span></div>
      <div className="sb-group">{items}</div>
    </div>
  )

  return (
    <aside className="sidebar">
      <div className="sb-brand">
        {isStockBrand(brand) ? (
          <>
            <FullLogo />
            {/* A collapsed sidebar has room for the icon only. */}
            <img className="sb-brand-icon" src={brand.icon_version > 0 ? brand.icons['192'] : safenestLogo} alt="" />
          </>
        ) : (
          <>
            <img src={brand.icon_version > 0 ? brand.icons['192'] : safenestLogo} alt="" />
            <span>{brand.app_name}</span>
          </>
        )}
      </div>
      <nav className="sb-nav">
        {/* Grouped the way people think about their things, each group under a
            small heading with a rule — POSO's layout. Admin sits last. */}
        {group('Keep', '#2549E0', [
          Item('home', 'Home', IcHome, '#2549E0'),
          ...LEAD.filter((k) => can(k as ModuleKey)).map((k) =>
            Item(k, leadLabel[k], MODULES[k as ModuleKey].Icon, MODULES[k as ModuleKey].color)),
          ...Object.entries(TOOLS).filter(([, t]) => can(t.gate)).map(([k, t]) => Item(k, t.label, t.Icon, t.color)),
        ])}
        {group('Money', '#EA580C', MONEY.filter((k) => can(k)).map((k) => Item(k, MODULES[k].label, MODULES[k].Icon, MODULES[k].color)))}
        {group('Day to day', '#7C3AED', DAILY.filter((k) => can(k)).map((k) => Item(k, MODULES[k].label, MODULES[k].Icon, MODULES[k].color)))}
        {user?.can_admin && group('Administration', '#0D9488', [
          Item('analytics', 'Overview', IcTrend, '#2549E0'),
          Item('growth', 'Growth', IcSprout, '#C2410C'),
          Item('admin', 'Users & access', IcShield, '#7C3AED'),
          Item('licences', 'Licences', IcLock, '#0D9488'),
          Item('tickets', 'Support', IcTicket, '#DB2777'),
          Item('masters', 'Lists', IcDoc, '#CA8A04'),
          Item('mail', 'Email / SMTP', IcMail, '#0284C7'),
          Item('activity', 'Activity', IcCheck, '#16A34A'),
        ])}
      </nav>
      {/* The version, small and light, at the bottom of the menu: the menu is
          on every page, so the label is too. It stays in view when the menu
          is long enough to scroll. The collapsed rail has room for the number
          only. */}
      {version && (
        <div className="sb-ver" title={`Version ${version}`}>
          <span className="sb-ver-w">Version </span>{version}
        </div>
      )}
    </aside>
  )
}

/** The version as one thin line just above the phone's bottom bar. Its own
 *  component so the version is only asked for inside the signed-in shell. */
function TabVersion() {
  const version = useAppVersion()
  return version ? <span className="tab-ver">Version {version}</span> : null
}

/** "5 min ago", "3 h ago", "2 Dec". */
function ago(iso: string | null): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const m = Math.round((Date.now() - t) / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m} min ago`
  if (m < 24 * 60) return `${Math.round(m / 60)} h ago`
  return new Date(t).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })
}

/** The bell, standard way: a badge, and a panel of the latest notifications
 *  with "Mark all read" and "See all". Polls the cheap unread count. */
function NotifMenu() {
  const { go } = useNav()
  const [unread, setUnread] = useState(0)
  const [items, setItems] = useState<InboxItem[] | null>(null)
  // Bills and reminders that need doing now, with their buttons, above the
  // history (design 2A). Fetched when the panel opens, not polled.
  const alerts = useAlerts()
  const refresh = () => {
    api<{ unread: number }>('/api/notifications/unread').then((d) => setUnread(d.unread)).catch(() => { })
  }
  useEffect(() => {
    refresh()
    const id = window.setInterval(refresh, 60_000)
    const onShow = () => { if (document.visibilityState === 'visible') refresh() }
    document.addEventListener('visibilitychange', onShow)
    return () => { window.clearInterval(id); document.removeEventListener('visibilitychange', onShow) }
  }, [])
  const loadList = () => {
    api<{ items: InboxItem[]; unread: number }>('/api/notifications/inbox?limit=8')
      .then((d) => { setItems(d.items); setUnread(d.unread) }).catch(() => setItems([]))
  }
  function open(n: InboxItem, close: () => void) {
    if (!n.read) {
      setItems((xs) => xs?.map((x) => x.id === n.id ? { ...x, read: true } : x) ?? null)
      setUnread((u) => Math.max(0, u - 1))
      api(`/api/notifications/inbox/${n.id}/read`, { method: 'POST' }).catch(() => { })
    }
    close()
    // Only follow in-app routes; a stored url is data, not a place to send someone.
    const route = (n.url || '/').replace(/^\//, '')
    if (route && !route.includes(':')) go(route)
  }
  function readAll() {
    api('/api/notifications/inbox/read-all', { method: 'POST' })
      .then(() => { setItems((xs) => xs?.map((x) => ({ ...x, read: true })) ?? null); setUnread(0) }).catch(() => { })
  }
  return (
    <Dropdown tone="#db2777" className="tb-menu" onOpen={() => { loadList(); alerts.load() }}
      trigger={(isOpen, toggle) => (
        <button className={`bell${isOpen ? ' open' : ''}`} onClick={toggle} aria-expanded={isOpen}
          aria-label={unread ? `Notifications, ${unread} unread` : 'Notifications'}>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" /><path d="M13.7 21a2 2 0 0 1-3.4 0" />
          </svg>
          {unread > 0 && <span className="bell-badge">{unread > 9 ? '9+' : unread}</span>}
        </button>
      )}>
      {(close) => (
        <div className="nm">
          <div className="nm-head">
            <b>Notifications</b>
            {unread > 0 && <span className="nm-new">{unread} new</span>}
            {unread > 0 && <button className="nm-link" onClick={readAll}>Mark all read</button>}
          </div>
          <div className="nm-list">
            {alerts.data && alerts.data.needs.length > 0 && (
              <div className="nm-alerts">
                <AlertSummary d={alerts.data} />
                {alerts.data.needs.slice(0, 4).map((a) => (
                  <AlertCard key={a.type + a.id} a={a} act={alerts.act} busy={alerts.busy} compact onOpen={close} />
                ))}
                {items && items.length > 0 && <div className="nm-sep">Earlier</div>}
              </div>
            )}
            {items === null ? <div className="nm-empty">Loading…</div>
              : items.length === 0 ? (alerts.data?.needs.length ? null : <div className="nm-empty">You're all caught up.</div>)
              : items.map((n) => (
                <button key={n.id} className={`nm-item${n.read ? '' : ' unread'}`} onClick={() => open(n, close)}>
                  <span className="nm-dot" aria-hidden="true" />
                  <span className="nm-body"><span className="nm-title">{n.title}</span><span className="nm-text">{n.body}</span></span>
                  <span className="nm-time">{ago(n.at)}</span>
                </button>
              ))}
          </div>
          <NavLink to="notifications" onNavigate={close} className="nm-all">See all alerts</NavLink>
        </div>
      )}
    </Dropdown>
  )
}

/** The gear: look and colours, changed from any page and applied at once.
 *  The same settings live in Profile > Appearance; both read the same store. */
function AppearanceMenu() {
  const [accent, setAccent] = useState<Accent>(getAccent())
  const [top, setTop] = useState<BarStyle>(getTopBar())
  const [side, setSide] = useState<BarStyle>(getSideBar())
  const [mode, setMode] = useState<Theme>(getTheme())
  const [menu, setMenu] = useState<MenuLayout>(getMenuLayout())
  const sync = () => { setAccent(getAccent()); setTop(getTopBar()); setSide(getSideBar()); setMode(getTheme()); setMenu(getMenuLayout()) }
  const bars = (t: BarStyle, sd: BarStyle) => { setTop(t); setSide(sd); applyBars(t, sd) }
  const seg = (value: string, opts: [string, string][], on: (v: string) => void) => (
    <div className="am-seg">
      {opts.map(([v, label]) => (
        <button key={v} className={value === v ? 'on' : ''} onClick={() => on(v)}>{label}</button>
      ))}
    </div>
  )
  return (
    <Dropdown tone="var(--poso-600)" className="tb-menu" onOpen={sync}
      trigger={(isOpen, toggle) => (
        <button className={`tb-gear${isOpen ? ' open' : ''}`} onClick={toggle} aria-expanded={isOpen} aria-label="Appearance" title="Appearance">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="3" />
            <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z" />
          </svg>
        </button>
      )}>
      {() => (
        <div className="am">
          <div className="am-head"><b>Appearance</b><span>Applies on this device</span></div>
          <div className="am-sec">
            <div className="am-lbl">Theme colour</div>
            <div className="am-sw">
              {(Object.keys(ACCENTS) as Accent[]).map((k) => (
                <button key={k} title={ACCENTS[k].label} aria-label={ACCENTS[k].label} aria-pressed={accent === k}
                  className={`am-dot${accent === k ? ' on' : ''}`}
                  style={{ background: `linear-gradient(135deg, ${ACCENTS[k].shades[0]}, ${ACCENTS[k].shades[2]})` }}
                  onClick={() => { setAccent(k); applyAccent(k) }} />
              ))}
            </div>
          </div>
          <div className="am-sec"><div className="am-lbl">Menu</div>
            {seg(menu, [['side', 'Side menu'], ['top', 'Top menu']], (v) => { setMenu(v as MenuLayout); applyMenu(v as MenuLayout, getCollapsed()) })}</div>
          <div className="am-sec"><div className="am-lbl">Top bar</div>
            {seg(top, [['white', 'White'], ['colour', 'Colour']], (v) => bars(v as BarStyle, side))}</div>
          <div className="am-sec"><div className="am-lbl">Side menu</div>
            {seg(side, [['white', 'White'], ['colour', 'Colour']], (v) => bars(top, v as BarStyle))}</div>
          <div className="am-sec"><div className="am-lbl">Mode</div>
            {seg(mode, [['light', 'Light'], ['dark', 'Dark'], ['system', 'Auto']], (v) => { setMode(v as Theme); applyTheme(v as Theme) })}</div>
        </div>
      )}
    </Dropdown>
  )
}

/** The account chip, standard way: picture, name, and a menu with Profile,
 *  settings shortcuts and Sign out. */
function UserMenu() {
  const { user, logout } = useAuth()
  const initials = (user?.name || user?.email || '?').trim().charAt(0).toUpperCase()
  const av = user?.avatar_url
    ? <img src={user.avatar_url} alt="" className="ab-av" />
    : <span className="ab-av">{initials}</span>
  return (
    <Dropdown tone="#2549e0" className="tb-menu"
      trigger={(isOpen, toggle) => (
        <button className={`ab-user${isOpen ? ' open' : ''}`} onClick={toggle} aria-expanded={isOpen} aria-label="Your account">
          {av}<span className="ab-name">{user?.name || user?.email}</span>
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
        </button>
      )}>
      {(close) => (
        <div className="um">
          <div className="um-head">{av}<div><b>{user?.name || 'You'}</b><span>{user?.email}</span></div></div>
          <NavLink to="profile" onNavigate={close} className="um-item"><IcUser />Profile &amp; settings</NavLink>
          <NavLink to="notifications" onNavigate={close} className="um-item"><IcBell />Notifications</NavLink>
          <NavLink to="activity" onNavigate={close} className="um-item"><IcCheck />Activity</NavLink>
          <div className="um-sep" />
          <button className="um-item out" onClick={() => { close(); logout() }}><IcLogout />Sign out</button>
        </div>
      )}
    </Dropdown>
  )
}

/** The menu as a bar across the top (Appearance > Menu > Top menu): the four
 *  things you keep as buttons, every other group as a dropdown. */
function TopNav() {
  const { user, can } = useAuth()
  const { route } = useNav()
  const version = useAppVersion()
  const btn = (key: string, label: string, Icon: (p: { className?: string }) => React.ReactElement, color: string) => (
    <NavLink key={key} to={key} className={`tn-item${route === key ? ' on' : ''}`} aria-current={route === key ? 'page' : undefined}
      style={{ '--nc': color } as React.CSSProperties}><span className="tn-ic"><Icon /></span>{label}</NavLink>
  )
  const group = (label: string, tone: string, keys: { key: string; label: string; Icon: (p: { className?: string }) => React.ReactElement; color: string }[]) =>
    keys.length === 0 ? null : (
      <Dropdown key={label} tone={tone} align="left" active={keys.some((k) => k.key === route)}
        label={keys.find((k) => k.key === route)?.label || label}>
        {(close) => <>{keys.map((k) => (
          <NavLink key={k.key} to={k.key} onNavigate={close} className={`dd-item tn-dd${route === k.key ? ' on' : ''}`}
            aria-current={route === k.key ? 'page' : undefined} style={{ '--nc': k.color } as React.CSSProperties}>
            <span className="tn-ic"><k.Icon /></span>{k.label}
          </NavLink>
        ))}</>}
      </Dropdown>
    )
  const mods = (list: ModuleKey[]) => list.filter((k) => can(k)).map((k) => ({ key: k, label: MODULES[k].label, Icon: MODULES[k].Icon, color: MODULES[k].color }))
  return (
    <nav className="topnav" aria-label="Main">
      {btn('home', 'Home', IcHome, 'var(--poso-600)')}
      {can('gallery') && btn('gallery', 'Media', MODULES.gallery.Icon, MODULES.gallery.color)}
      {can('documents') && btn('documents', 'Files', MODULES.documents.Icon, MODULES.documents.color)}
      {Object.entries(TOOLS).filter(([, t]) => can(t.gate)).map(([k, t]) => btn(k, t.label, t.Icon, t.color))}
      <span className="tn-sep" aria-hidden="true" />
      {group('Money', '#ea580c', mods(MONEY))}
      {group('Day to day', '#7c3aed', mods(DAILY))}
      {user?.can_admin && group('Administration', '#334155', [
        { key: 'analytics', label: 'Overview', Icon: IcTrend, color: '#2549E0' },
        { key: 'growth', label: 'Growth', Icon: IcSprout, color: '#C2410C' },
        { key: 'admin', label: 'Users & access', Icon: IcShield, color: '#7C3AED' },
        { key: 'licences', label: 'Licences', Icon: IcLock, color: '#0D9488' },
        { key: 'tickets', label: 'Support', Icon: IcTicket, color: '#DB2777' },
        { key: 'masters', label: 'Lists', Icon: IcDoc, color: '#CA8A04' },
        { key: 'mail', label: 'Email / SMTP', Icon: IcMail, color: '#0284C7' },
        { key: 'activity', label: 'Activity', Icon: IcCheck, color: '#16A34A' },
      ])}
      {/* With the menu across the top there is no side menu to carry the
          version, so it sits at the right end of this bar. */}
      {version && <span className="tn-ver">Version {version}</span>}
    </nav>
  )
}

/** The desktop top bar: one search box for everything, the notifications
 *  menu and the account menu — the same on every screen. Hidden on phones by
 *  CSS, where the bottom tab bar and Profile carry these. */
function AppBar() {
  const { go } = useNav()
  const brand = useBranding()
  return (
    <header className="appbar">
      {/* Collapse the side menu to an icon rail and back. */}
      <button className="ab-ham" aria-label="Collapse or expand the menu" title="Collapse or expand the menu"
        onClick={() => applyMenu(getMenuLayout(), !getCollapsed())}>
        <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
      </button>
      {/* With the menu across the top, the logo moves up here. */}
      <div className="ab-brand">
        {isStockBrand(brand) ? <FullLogo /> : (
          <>
            <img src={brand.icon_version > 0 ? brand.icons['192'] : safenestLogo} alt="" />
            <span>{brand.app_name}</span>
          </>
        )}
      </div>
      <button className="ab-search" onClick={() => go('search')}>
        <IcSearch /><span>Search media, files, people and notes</span>
      </button>
      <div className="ab-right">
        <ConnectionMenu />
        <NotifMenu />
        <AppearanceMenu />
        <UserMenu />
      </div>
    </header>
  )
}

export default function App() {
  const { user, ready, can, licenceBlock, storageBlock } = useAuth()
  const { route, go, back, canBack, hasOverlay } = useNav()
  const { total: attnTotal } = useAttention()
  // A newer version on offer (customer copies only). Shown as a banner the moment
  // the app opens online, so nobody has to visit Profile to discover an update.
  const [upd, setUpd] = useState<{ version: string } | null>(null)

  // The bar stays on every screen, including drill-downs like Loans or Vault, so
  // switching sections is always one tap away. (iOS often hides it on a pushed
  // detail view; here the modules are destinations in their own right, not leaf
  // details, so keeping it is the more useful behaviour.)

  // iOS-style left-edge swipe-back. iPhones have no back button, so a swipe from
  // the screen's left edge dismisses the top sheet/lightbox if one is open, else
  // pops the nav stack.
  const swipe = useRef({ back, canBack, hasOverlay })
  swipe.current = { back, canBack, hasOverlay }
  useEffect(() => {
    let sx = 0, sy = 0, tracking = false
    const onStart = (e: TouchEvent) => {
      const t = e.touches[0]
      tracking = t.clientX <= 30
      sx = t.clientX; sy = t.clientY
    }
    const onEnd = (e: TouchEvent) => {
      if (!tracking) return
      tracking = false
      const t = e.changedTouches[0]
      const s = swipe.current
      if (t.clientX - sx > 70 && Math.abs(t.clientY - sy) < 45 && (s.hasOverlay() || s.canBack)) {
        s.back()
      }
    }
    document.addEventListener('touchstart', onStart, { passive: true })
    document.addEventListener('touchend', onEnd, { passive: true })
    return () => {
      document.removeEventListener('touchstart', onStart)
      document.removeEventListener('touchend', onEnd)
    }
  }, [])

  // The root background paints the whole window — including any strip the layout
  // viewport doesn't cover on a letterboxed iOS install. Match it to the screen in
  // front of it (dark on the sign-in screen, the tab bar's colour in the app) so
  // that strip reads as part of the design instead of a white band.
  useEffect(() => {
    document.documentElement.classList.toggle('on-auth', !user)
    return () => document.documentElement.classList.remove('on-auth')
  }, [user])

  // Publish the tab bar's real height so screens can reserve exactly that much
  // space. It changes with the size/orientation breakpoints (icon-only in
  // landscape, compact on short screens), so it's measured rather than assumed.
  const tabbar = useRef<HTMLElement>(null)
  useEffect(() => {
    const el = tabbar.current
    // No bar on a drill-down screen: report 0 so content padding and the FAB
    // reclaim that space instead of leaving a mystery gap at the bottom.
    const root = document.documentElement.style
    if (!el) {
      root.setProperty('--tabbar-h', '0px')
      root.setProperty('--ver-h', '0px')
      return
    }
    // The version line sits just above the bar, outside its box, so its height
    // is added here: everything that keeps clear of the bar keeps clear of the
    // line too. --ver-h is the line alone, for the few bars placed by a fixed
    // number instead of --tabbar-h. It is 0 while the version is not known and
    // where the line is hidden (a phone held sideways, a computer).
    const publish = () => {
      const line = el.querySelector<HTMLElement>('.tab-ver')?.offsetHeight || 0
      root.setProperty('--tabbar-h', `${Math.round(el.getBoundingClientRect().height) + line}px`)
      root.setProperty('--ver-h', `${line}px`)
    }
    publish()
    const ro = new ResizeObserver(publish)
    ro.observe(el)
    // The line arrives a moment after the bar, when the version has been read.
    const mo = new MutationObserver(publish)
    mo.observe(el, { childList: true })
    window.addEventListener('orientationchange', publish)
    return () => { ro.disconnect(); mo.disconnect(); window.removeEventListener('orientationchange', publish) }
  }, [user, route])

  // Park the bar on the bottom of whatever is actually VISIBLE, re-measured live.
  // visualViewport describes the region not covered by browser chrome, so this
  // follows a toolbar appearing or collapsing instead of assuming a fixed offset.
  // Anything CSS units get wrong (iOS mis-reports 100dvh in an installed PWA) is
  // bypassed, because this is a measurement rather than a calculation.
  useEffect(() => {
    const vv = window.visualViewport
    if (!vv) return
    const place = () => {
      const layout = document.documentElement.clientHeight
      const hidden = Math.max(0, Math.round(layout - (vv.offsetTop + vv.height)))
      document.documentElement.style.setProperty('--chrome-bottom', `${hidden}px`)
    }
    place()
    vv.addEventListener('resize', place)
    vv.addEventListener('scroll', place)
    window.addEventListener('orientationchange', place)
    return () => {
      vv.removeEventListener('resize', place)
      vv.removeEventListener('scroll', place)
      window.removeEventListener('orientationchange', place)
    }
  }, [user])

  // Repair a push subscription that has gone stale (cache cleared, app reinstalled,
  // iOS dropped it). Silent when nothing is wrong, and needs no permission prompt
  // because it only acts when permission was already granted.
  useEffect(() => {
    if (!user) return
    let cancelled = false
    const t = window.setTimeout(async () => {
      try {
        const s = await getSettings()
        if (cancelled || !s.available || !s.enabled) return
        await syncSubscription(s.publicKey)
      } catch { /* offline, or push not set up — nothing to repair */ }
    }, 2500) // let the first screen paint before touching the service worker
    return () => { cancelled = true; window.clearTimeout(t) }
  }, [user])

  // Once signed in, warm the other screens' chunks in the background so they
  // open instantly and are cached for offline use (lazyScreen.tsx).
  useEffect(() => { if (user) prefetchScreens() }, [user])

  // Check for a newer version on open. Silent on the publisher (it updates from
  // source → available:false) and offline; only surfaces the banner on a customer
  // copy that has an update they have not already dismissed.
  useEffect(() => {
    if (!user) return
    let live = true
    api<{ available: boolean; version?: string }>('/api/update')
      .then((r) => {
        if (!live || !r.available || !r.version) return
        if (localStorage.getItem('update.dismissed') !== r.version) setUpd({ version: r.version })
      })
      .catch(() => { /* offline / not applicable — never a red screen */ })
    return () => { live = false }
  }, [user])

  // Bring a focused field into view once the keyboard has finished animating.
  // Applies app-wide, so full-screen forms (login, scan details) behave the same
  // as sheets; without it a field low on a long form sits under the keyboard.
  useEffect(() => {
    const onFocus = (e: FocusEvent) => {
      const t = e.target as HTMLElement | null
      if (!t?.matches?.('input, select, textarea')) return
      window.setTimeout(() => t.scrollIntoView({ block: 'center', behavior: 'smooth' }), 280)
    }
    document.addEventListener('focusin', onFocus)
    return () => document.removeEventListener('focusin', onFocus)
  }, [])

  if (!ready) return <div className="app"><div className="spinner" /></div>
  if (!user) return <div className="app auth-mode"><ConnectionBanner /><Login /></div>
  // A closed licence gate (402) takes over the whole app: every guarded screen
  // would only 402 anyway. The customer is signed in by now — activation needs
  // an account — so this sits after the login check, not before it.
  // BEFORE the licence check, deliberately. A folder that will not read cannot
  // yield a licence either, so both gates fire at once — and showing the licence
  // one sends the owner looking for a file that is fine, on the disk that isn't.
  // ONLY when there was nothing to fall back to. If the launcher found a used
  // records folder on this machine it already opened on it, and taking a
  // working app away to explain a drive would help nobody -- that case gets
  // the banner below instead.
  if (storageBlock?.mode === 'blocked')
    return <div className="app auth-mode"><RecordsUnavailable /></div>
  if (licenceBlock) return <div className="app auth-mode"><ConnectionBanner /><Activation /></div>

  // `welcome` is the three steps that finish a new copy (screens/Welcome.tsx).
  // Whole-window: there is nothing else to look at until "Do this later".
  if (route === 'welcome') {
    return (
      <ScreenBoundary name="welcome" onHome={() => go('home')}>
        <Suspense fallback={<main className="wl"><div className="wl-in"><p className="wl-loading">Getting ready…</p></div></main>}>
          <ConnectionBanner />
          <Welcome />
        </Suspense>
      </ScreenBoundary>
    )
  }

  // `sheet:<id>` is one open spreadsheet. It takes the whole window — no tab
  // bar, no sidebar — the way a spreadsheet app does, and is gated by the
  // Documents permission because a spreadsheet IS a document.
  const sheetId = /^sheet:(\d+)$/.exec(route)?.[1]
  if (sheetId && can('documents')) {
    return (
      <ScreenBoundary name={`sheet ${sheetId}`} onHome={() => go('dashboard')}>
        <Suspense fallback={<div className="sheet-editor"><div className="se-loading"><span className="spinner" /></div></div>}>
          <ConnectionBanner />
          <SheetEditor key={sheetId} id={Number(sheetId)} />
        </Suspense>
      </ScreenBoundary>
    )
  }

  // `doc:<id>` is one open Word document, whole-window like a spreadsheet.
  const docId = /^doc:(\d+)$/.exec(route)?.[1]
  if (docId && can('documents')) {
    return (
      <ScreenBoundary name={`doc ${docId}`} onHome={() => go('dashboard')}>
        <Suspense fallback={<div className="doc-editor"><div className="se-loading"><span className="spinner" /></div></div>}>
          <ConnectionBanner />
          <DocEditor key={docId} id={Number(docId)} />
        </Suspense>
      </ScreenBoundary>
    )
  }

  // `licences:req-12` and `licences:pending` are links from the "new licence
  // request" email. They are the Licences screen, which reads the rest itself.
  const screenKey = route.startsWith('licences:') ? 'licences' : route
  const Screen = ((route === 'sheets' || route === 'docs') && !can('documents')) ? Dashboard : (SCREENS[screenKey] || Dashboard)
  const tabs = TABS.filter((t) => !t.mod || can(t.mod))
  const activeTab = tabs.find((t) => t.key === route)?.key || ''

  return (
    <div className="app">
      <Sidebar />
      <div className="content">
      <AppBar />
      <TopNav />
      <ConnectionBanner />
      <StorageBanner />
      {upd && (
        <div className="update-banner">
          <span className="ub-txt">🎉 Version {upd.version} is available</span>
          <button className="btn sm" onClick={() => { go('profile'); setUpd(null) }}>Update now</button>
          <button className="ub-x" aria-label="Dismiss"
            onClick={() => { localStorage.setItem('update.dismissed', upd.version); setUpd(null) }}>×</button>
        </div>
      )}
      {/* Above the screen, not inside the Gallery. Backing up a phone's library
          takes many minutes and nobody sits on one screen for that long -- moving
          to Expenses used to hide the progress entirely while the upload carried
          on, which reads as the upload having stopped. It renders nothing when
          there is nothing to upload. */}
      <UploadBar />
      {/* One screen failing stays inside that screen: the menu and the rest
          of the app keep working, and the failure is reported. */}
      <ScreenBoundary name={route} onHome={() => go('dashboard')}>
        <Suspense fallback={<div className="screen"><div className="spinner" /></div>}>
          <Screen />
        </Suspense>
      </ScreenBoundary>
      </div>
      {/* Portalled to <body>. As a child of .app it was clipped by that element's
          overflow:hidden and height — WebKit clips position:fixed descendants in
          that case — which left the bar short of the screen bottom. Outside .app
          nothing can constrain it, so bottom:0 really is the bottom. */}
      {createPortal(
        <nav className="tabbar" ref={tabbar}>
        <TabVersion />
        {tabs.map((t) => (
          <NavLink key={t.key} to={t.key} className={`tab ${activeTab === t.key ? 'on' : ''}`} aria-current={activeTab === t.key ? 'page' : undefined}>
            <span className="tab-ic">
              <t.Icon />
              {t.key === 'modules' && attnTotal > 0 && <span className={`tab-badge${attnTotal >= 5 ? ' pulse' : ''}`}>{attnTotal > 9 ? '9+' : attnTotal}</span>}
            </span>
            <span className="tab-label">{t.label}</span>
          </NavLink>
        ))}
        </nav>,
        document.body,
      )}
    </div>
  )
}
