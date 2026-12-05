// "Your SafeNest" — the bottom section of Home: the licence, how much room is
// left, and which computer the app is running on. Three cards, each its own
// colour, fed by endpoints the server already has:
//   /api/licence/status  — state, expiry, holder
//   /api/system/storage  — media, files, database and the drive (admin sees the drive)
//   /api/system/host     — computer name, system, web address
//   /api/system/status   — the running version
// Every request is allowed to fail on its own: a card with no answer shows a
// quiet placeholder rather than taking the rest of Home down with it.
import { useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { formatBytes } from '../maintenance'
import type { HostReport, LicenceStatus, StorageReport } from '../types'

export function YourSafeNest({ go }: { go: (k: string) => void }) {
  const { user } = useAuth()
  const [lic, setLic] = useState<LicenceStatus | null | undefined>(undefined)
  const [sto, setSto] = useState<StorageReport | null | undefined>(undefined)
  const [host, setHost] = useState<HostReport | null | undefined>(undefined)
  const [version, setVersion] = useState('')

  useEffect(() => {
    api<LicenceStatus>('/api/licence/status').then(setLic).catch(() => setLic(null))
    api<StorageReport>('/api/system/storage').then(setSto).catch(() => setSto(null))
    api<HostReport>('/api/system/host').then(setHost).catch(() => setHost(null))
    api<{ version: string }>('/api/system/status').then((s) => setVersion(s.version)).catch(() => { })
  }, [])

  return (
    <section className="hc ysn" style={{ '--hc': '#7c3aed' } as React.CSSProperties}>
      {/* Same coloured heading band as the other Home cards. */}
      <div className="hc-h">
        <span className="hc-ic"><svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" /></svg></span>
        <div className="hc-tt"><h2>Your SafeNest</h2><span>Licence, storage and the computer it runs on</span></div>
        <button className="hc-link" onClick={() => go('profile')}>Settings
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
        </button>
      </div>
      <div className="ysn-grid">
        <LicenceCard lic={lic} onOpen={() => go('profile')} />
        <StorageCard sto={sto} admin={user?.role === 'admin'} />
        <HostCard host={host} version={version} onOpen={() => go('profile')} />
      </div>
    </section>
  )
}

/** "2027-10-15" -> "15 Oct 2027"; anything else is shown as it came. */
function nice(d?: string | null): string {
  if (!d) return '—'
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d)
  if (!m) return d
  return new Date(+m[1], +m[2] - 1, +m[3]).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}

function Ring({ pct, size, children, track, fill }: { pct: number; size: number; children: React.ReactNode; track: string; fill: string }) {
  const p = Math.max(0, Math.min(100, pct))
  return (
    <div className="ysn-ring" style={{ width: size, height: size, background: `conic-gradient(${fill} 0 ${p}%, ${track} ${p}% 100%)` }}>
      <div className="ysn-ring-in">{children}</div>
    </div>
  )
}

function LicenceCard({ lic, onOpen }: { lic: LicenceStatus | null | undefined; onOpen: () => void }) {
  if (lic === undefined) return <article className="ysn-card ysn-lic skel" />
  // Not licensed means this is the owner's own installation (a customer copy
  // without a licence is stopped at the door and never reaches Home).
  const own = !lic || !lic.licensed
  const state = own ? 'own' : lic.state
  const tone = own || lic.perpetual ? 'violet'
    : state === 'ok' ? 'green'
      : state === 'expiring' || state === 'grace' ? 'amber' : 'red'
  const label = own ? 'Your own copy'
    : lic.perpetual ? 'Lifetime licence'
      : state === 'ok' ? 'Active' : state === 'expiring' ? 'Renew soon' : state === 'grace' ? 'In grace period'
        : state === 'suspended' ? 'Suspended' : state === 'revoked' ? 'Withdrawn' : 'Expired'
  const days = lic?.days_left ?? null
  const pct = own || lic?.perpetual ? 100 : days != null ? Math.round(Math.min(365, Math.max(0, days)) / 365 * 100) : 0

  return (
    <article className={`ysn-card ysn-lic t-${tone}`}>
      <div className="ysn-top">
        <span className="ysn-ic"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" /><path d="M9 12l2 2 4-4" /></svg></span>
        <div className="ysn-tt"><span>Licence</span><strong>{label}</strong></div>
        <span className="ysn-badge">{own || lic?.perpetual ? 'No expiry' : state === 'ok' ? 'Valid' : state === 'expiring' || state === 'grace' ? 'Action needed' : 'Not valid'}</span>
      </div>
      <div className="ysn-mid">
        <Ring pct={pct} size={78} fill="#fff" track="rgba(255,255,255,.25)">
          {own || lic?.perpetual ? <strong className="inf">∞</strong>
            : <><strong>{days != null ? Math.max(0, days) : '—'}</strong><small>days left</small></>}
        </Ring>
        <div className="ysn-facts">
          {own ? <><span>Runs on this computer</span><strong>Never expires</strong><span>No licence needed</span></>
            : <>
              <span>{lic!.perpetual ? 'Valid' : days != null && days < 0 ? 'Expired on' : 'Valid until'}</span>
              <strong>{lic!.perpetual ? 'For ever' : nice(lic!.expires_on)}</strong>
              {lic!.name && <span>Licensed to {lic!.name}</span>}
            </>}
        </div>
      </div>
      <div className="ysn-foot">
        <span>{!own && lic?.key_id ? `Key ${lic.key_id}` : lic?.reason || 'Licence and renewals'}</span>
        <button onClick={onOpen}>Details ›</button>
      </div>
    </article>
  )
}

const PARTS = [
  { k: 'gallery', label: 'Media', c: '#2563eb', unit: 'items' },
  { k: 'documents', label: 'Files', c: '#16a34a', unit: 'files' },
  { k: 'avatars', label: 'Profile pictures', c: '#db2777', unit: '' },
] as const

function StorageCard({ sto, admin }: { sto: StorageReport | null | undefined; admin: boolean }) {
  if (sto === undefined) return <article className="ysn-card ysn-sto skel" />
  if (!sto) return <article className="ysn-card ysn-sto"><p className="ysn-none">Storage details are not available right now.</p></article>
  const use = (admin && sto.server) || sto.mine
  const db = admin ? sto.database || 0 : 0
  const disk = admin ? sto.disk : null
  const appBytes = (use?.bytes || 0) + db
  const total = disk?.total || 0
  const free = disk?.free || 0
  const other = total ? Math.max(0, total - free - appBytes) : 0
  const usedPct = total ? Math.round(((total - free) / total) * 100) : 0
  // Slices of the ring, as shares of the whole drive (or of the app's own total).
  const whole = total || appBytes || 1
  const slices = [
    ...PARTS.map((p) => ({ c: p.c, v: use?.modules?.[p.k]?.bytes || 0 })),
    { c: '#7c3aed', v: db }, { c: '#94a3b8', v: other },
  ]
  let at = 0
  const stops = slices.map((s) => { const a = at; at += (s.v / whole) * 100; return `${s.c} ${a}% ${at}%` })
  const ring = `conic-gradient(${stops.join(', ')}, #e2e8f0 ${at}% 100%)`
  const avgPhoto = (use?.modules?.gallery?.files || 0) > 0 ? (use!.modules.gallery.bytes / use!.modules.gallery.files) : 4 * 1048576
  const room = free ? Math.floor(free / avgPhoto) : 0
  const health = !total ? null : usedPct >= 90 ? { t: 'Almost full', c: 'bad' } : usedPct >= 75 ? { t: 'Getting full', c: 'warn' } : { t: 'Plenty of room', c: 'ok' }

  return (
    <article className="ysn-card ysn-sto">
      <div className="ysn-sto-ring">
        <div className="ysn-ring big" style={{ background: ring }}>
          <div className="ysn-ring-in">
            <strong>{total ? `${usedPct}%` : formatBytes(appBytes)}</strong>
            <small>{total ? 'of disk used' : 'in SafeNest'}</small>
          </div>
        </div>
        {health && <span className={`ysn-health ${health.c}`}>{health.t}</span>}
      </div>
      <div className="ysn-sto-list">
        <div className="ysn-sto-h"><strong>Storage</strong><span>{total ? `${formatBytes(total)} drive` : admin ? 'This computer' : 'Your files'}</span></div>
        {PARTS.map((p) => {
          const s = use?.modules?.[p.k]
          if (!s || (p.k === 'avatars' && !s.bytes)) return null
          return (
            <div key={p.k} className="ysn-row"><i style={{ background: p.c }} /><span className="n">{p.label}</span>
              {p.unit && <span className="m">{s.files.toLocaleString()} {p.unit}</span>}<b>{formatBytes(s.bytes)}</b></div>
          )
        })}
        {admin && db > 0 && <div className="ysn-row"><i style={{ background: '#7c3aed' }} /><span className="n">Records</span><span className="m">database</span><b>{formatBytes(db)}</b></div>}
        {total > 0 && <div className="ysn-row"><i style={{ background: '#94a3b8' }} /><span className="n">Other on this drive</span><b>{formatBytes(other)}</b></div>}
        {total > 0 && <div className="ysn-row"><i className="free" /><span className="n">Free</span><b className="ok">{formatBytes(free)}</b></div>}
        {room > 0 && <span className="ysn-note">Room for about {room.toLocaleString()} more photos at your usual size.</span>}
      </div>
    </article>
  )
}

function HostCard({ host, version, onOpen }: { host: HostReport | null | undefined; version: string; onOpen: () => void }) {
  if (host === undefined) return <article className="ysn-card ysn-host skel" />
  const h = host?.current
  const since = h?.first_seen ? new Date(h.first_seen).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : null
  const web = h?.public_url ? h.public_url.replace(/^https?:\/\//, '').replace(/\/$/, '') : ''
  return (
    <article className="ysn-card ysn-host">
      <div className="ysn-top">
        <span className="ysn-ic"><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></svg></span>
        <div className="ysn-tt"><span>This computer</span><strong>{h?.hostname || 'Not known'}</strong></div>
        <span className="ysn-online"><i />Online</span>
      </div>
      <div className="ysn-tiles">
        <div><span>System</span><strong>{h?.os_name || (h?.platform ? h.platform[0].toUpperCase() + h.platform.slice(1) : '—')}</strong></div>
        <div><span>SafeNest</span><strong>{version || h?.app_version ? `Version ${version || h?.app_version}` : '—'}</strong></div>
        <div><span>Web address</span><strong>{web || '—'}</strong></div>
        <div><span>On home network</span><strong>{h?.local_ip || '—'}</strong></div>
      </div>
      <div className="ysn-foot">
        <span>{since ? `Running here since ${since}` : host?.moves ? `Moved computers ${host.moves} time${host.moves === 1 ? '' : 's'}` : 'Running on your own computer'}</span>
        <button onClick={onOpen}>Settings ›</button>
      </div>
    </article>
  )
}
