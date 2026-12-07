// The publisher's admin console (canvas WA3, picked 7 Dec 2026): a colour hero
// that says what needs you, four big numbers, then licence health beside the
// latest activity, then website visits, releases and the activity mix. Each
// card has its own bright title bar, like the main dashboard. The sidebar
// already lists every admin page, so the overview no longer repeats it as
// tiles. Charts are inline CSS — no library, CSP-safe (script-src 'self').
import { useCallback, useEffect, useState } from 'react'
import { fmtDateTime } from '../format'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import type { Licence, LicenceList, ActivityRow, ActivitySummary } from '../types'
import { ADM, AdmIc } from '../adminKit'

interface MailState { enabled: boolean; from_addr: string; alert_to?: string; lastSent: string | null; lastFailed: boolean }

interface Req { id: number; name: string; email: string; message: string | null; platform: string | null; status: string; created_at: string | null }
interface Usr { id: number; name: string; email: string; role: string; status: string }
interface Rel { id: number; version: string; is_current: boolean; published_at: string | null }
interface Site { total: number; today: number; days: { day: string; visits: number }[] }

const STATE_LABEL: Record<string, string> = { ok: 'Active', expiring: 'Expiring', grace: 'Grace', expired: 'Expired', revoked: 'Withdrawn', suspended: 'Suspended', invalid: 'Invalid', missing: 'No licence' }
const STATE_COLOR: Record<string, string> = { ok: '#16A34A', expiring: '#F59E0B', grace: '#F97316', expired: '#DC2626', revoked: '#94A3B8', suspended: '#A855F7', invalid: '#B91C1C', missing: '#CBD5E1' }
const TONE: Record<string, [string, string, string]> = {
  ok: ['#DCFCE7', '#16A34A', '✓'], info: ['#DBEAFE', '#2563EB', '•'], warn: ['#FEF3C7', '#D97706', '!'], danger: ['#FEE2E2', '#DC2626', '!'],
}
const BAR = {
  green: 'linear-gradient(100deg,#15803D 0%,#16A34A 55%,#4ADE80 100%)',
  blue: 'linear-gradient(100deg,#2549E0 0%,#3B6FF5 60%,#60A5FA 100%)',
  violet: 'linear-gradient(100deg,#5B21B6 0%,#7C3AED 55%,#A78BFA 100%)',
  pink: 'linear-gradient(100deg,#C2185B 0%,#DB2777 55%,#F472B6 100%)',
  orange: 'linear-gradient(100deg,#C2410C 0%,#EA580C 55%,#FB923C 100%)',
}

/** A card with a bright title bar: icon, title, one-line hint, and a pill link. */
function Card({ bar, icon, title, sub, action, onAction, children, className }: {
  bar: string; icon: React.ReactNode; title: string; sub?: string
  action?: string; onAction?: () => void; children: React.ReactNode; className?: string
}) {
  return (
    <section className={`ov-card${className ? ` ${className}` : ''}`}>
      <header className="ov-bar" style={{ ['--hb' as string]: bar }}>
        <span className="ov-bar-ic">{icon}</span>
        <span className="ov-bar-t"><b>{title}</b>{sub && <small>{sub}</small>}</span>
        {action && <button className="ov-pill" onClick={onAction}>{action} ›</button>}
      </header>
      <div className="ov-body">{children}</div>
    </section>
  )
}

function Meter({ label, value, max, colour, note }: { label: string; value: number; max: number; colour: string; note?: string }) {
  return (
    <div className="ov-meter">
      <div className="ov-meter-t"><span>{label}{note && <em>{note}</em>}</span><b>{value}</b></div>
      <div className="ov-meter-track"><span style={{ width: `${max ? (value / max) * 100 : 0}%`, background: colour }} /></div>
    </div>
  )
}

export default function AdminDashboard() {
  const toast = useToast()
  const { go } = useNav()
  const { user } = useAuth()
  const [lic, setLic] = useState<Licence[] | null>(null)
  const [reqs, setReqs] = useState<Req[]>([])
  const [users, setUsers] = useState<Usr[]>([])
  const [sum, setSum] = useState<ActivitySummary | null>(null)
  const [recent, setRecent] = useState<ActivityRow[]>([])
  const [rels, setRels] = useState<{ releases: Rel[]; running: string; customers: number } | null>(null)
  const [site, setSite] = useState<Site | null>(null)
  const [ticketsOpen, setTicketsOpen] = useState<number | null>(null)
  const [mail, setMail] = useState<MailState | null>(null)

  const load = useCallback(async () => {
    // Mail status is a nice-to-have on this screen: fetched on the side so a
    // missing route (a copy that is not the publisher) never blocks the rest.
    Promise.all([
      api<{ enabled: boolean; from_addr: string; alert_to?: string }>('/api/admin/mail'),
      api<{ items: { status: string; sent_at: string | null; at: string }[] }>('/api/admin/mail/log').catch(() => ({ items: [] })),
    ]).then(([m, lg]) => {
      const last = lg.items.find((i) => i.status !== 'queued')
      setMail({ ...m, lastSent: last ? (last.sent_at || last.at) : null, lastFailed: last?.status === 'failed' })
    }).catch(() => setMail(null))
    try {
      const [l, r, u, sm, ac, rl, st, tk] = await Promise.all([
        api<LicenceList>('/api/licences'),
        api<{ requests: Req[] }>('/api/licence-requests').catch(() => ({ requests: [] as Req[] })),
        api<{ users: Usr[] }>('/api/admin/users').catch(() => ({ users: [] as Usr[] })),
        api<ActivitySummary>('/api/activity/summary?days=30').catch(() => null),
        api<{ items: ActivityRow[] }>('/api/activity?limit=8').catch(() => ({ items: [] as ActivityRow[] })),
        api<{ releases: Rel[]; running: string; customers: number }>('/api/releases').catch(() => null),
        api<Site>('/api/admin/site-stats').catch(() => null),
        api<{ open: number }>('/api/admin/tickets?status=open').catch(() => ({ open: 0 })),
      ])
      setLic(l.licences); setReqs(r.requests); setUsers(u.users); setSum(sm); setRecent(ac.items.slice(0, 8)); setRels(rl)
      setSite(st); setTicketsOpen(tk.open)
    } catch (e) { toast(errorMessage(e, 'Could not load the console')) }
  }, [toast])
  useEffect(() => { load() }, [load])

  if (!lic) return <div className="screen"><div className="spinner" /></div>

  const pending = reqs.filter((r) => r.status === 'pending')
  const active = lic.filter((l) => l.state === 'ok' || l.state === 'expiring')
  const renewals = lic.filter((l) => l.state !== 'revoked' && l.state !== 'expired' && !l.perpetual && l.days_left != null && l.days_left <= 30)
  const lapsed = lic.filter((l) => l.state === 'expired' || l.state === 'revoked')
  const opened = lic.filter((l) => l.checkins > 0).length
  const activePct = lic.length ? Math.round((active.length / lic.length) * 100) : 0

  const stateCounts: Record<string, number> = {}
  lic.forEach((l) => { stateCounts[l.state] = (stateCounts[l.state] || 0) + 1 })
  const stateSegs = ['ok', 'expiring', 'grace', 'suspended', 'expired', 'revoked', 'invalid', 'missing']
    .map((s) => ({ key: s, label: STATE_LABEL[s], value: stateCounts[s] || 0, color: STATE_COLOR[s] }))
    .filter((s, i) => s.value > 0 || i < 4)
  let acc = 0
  const total = lic.length || 1
  const donut = stateSegs.filter((s) => s.value > 0).map((s) => {
    const a = (acc / total) * 100; acc += s.value; return `${s.color} ${a}% ${(acc / total) * 100}%`
  }).join(', ') || '#E2E8F0 0 100%'

  const plat: Record<string, number> = { windows: 0, mac: 0, linux: 0 }
  let notOpened = 0
  lic.forEach((l) => { const p = (l.last_platform || '').toLowerCase(); if (p in plat) plat[p]++; else notOpened++ })
  const platRows = [
    { label: 'Windows', value: plat.windows, color: '#0EA5E9' }, { label: 'Mac', value: plat.mac, color: '#334155' },
    { label: 'Linux', value: plat.linux, color: '#F59E0B' }, { label: 'Not opened yet', value: notOpened, color: '#CBD5E1' },
  ].filter((r) => r.value > 0)

  const current = rels?.releases.find((r) => r.is_current)?.version || rels?.running || ''
  const verCounts: Record<string, number> = {}
  lic.forEach((l) => { if (l.checkins > 0 && l.last_version) verCounts[l.last_version] = (verCounts[l.last_version] || 0) + 1 })
  const verRows = Object.entries(verCounts).sort((a, b) => b[1] - a[1]).slice(0, 4)
  const onLatest = current ? lic.filter((l) => l.last_version === current).length : 0

  const hour = new Date().getHours()
  const greet = hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'
  const mailOk = !!mail && mail.enabled && !mail.lastFailed
  const todo = (pending.length ? 1 : 0) + (ticketsOpen ? 1 : 0) + (renewals.length ? 1 : 0) + (mail && !mailOk ? 1 : 0)

  const days = (site?.days || []).slice(-10)
  const maxVisits = Math.max(1, ...days.map((d) => d.visits))
  const fmtDay = (d: string) => {
    const t = new Date(d); return isNaN(t.getTime()) ? d.slice(5) : t.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' })
  }
  const mix = sum ? [
    { k: 'Added', v: sum.buckets.added, c: '#16A34A' }, { k: 'Edited', v: sum.buckets.edited, c: '#2563EB' },
    { k: 'Deleted', v: sum.buckets.deleted, c: '#DC2626' }, { k: 'Security', v: sum.buckets.security, c: '#7C3AED' },
  ] : []
  const mixTotal = mix.reduce((a, m) => a + m.v, 0) || 1
  const firstName = (user?.name || '').split(' ')[0]

  return (
    <div className="screen adm ov" style={{ ['--ac' as string]: ADM.overview }}>
      {/* Hero: who, what needs you, the three things you do most */}
      <section className="ov-hero">
        <div className="ov-hero-top">
          <div>
            <div className="ov-hello">{greet}{firstName ? `, ${firstName}` : ''}</div>
            <h1 className="ov-title">{todo === 0 ? 'Nothing needs you right now' : todo === 1 ? '1 thing needs you today' : `${todo} things need you today`}</h1>
          </div>
          <div className="ov-hero-act">
            <button className="ov-btn solid" onClick={() => go('licences')}>+ Issue a licence</button>
            <button className="ov-btn" onClick={() => go('licences')}>Broadcast</button>
            <button className="ov-btn" onClick={() => go('licences')}>Release</button>
          </div>
        </div>
        <div className="ov-attn">
          <button className={`ov-att${pending.length ? ' hot' : ''}`} onClick={() => go('licences')}>
            <span className="ov-att-ic" style={pending.length ? { background: '#FFEDD5', color: '#EA580C' } : undefined}>{AdmIc.licences}</span>
            <span className="ov-att-t">
              <b>{pending.length ? `${pending.length} licence request${pending.length === 1 ? '' : 's'}` : 'No requests waiting'}</b>
              <small>{pending.length ? `From the website · ${pending[0].name}` : 'New ones from the website land here'}</small>
            </span>
            {pending.length > 0 && <span className="ov-att-go">Review</span>}
          </button>
          <button className={`ov-att${ticketsOpen ? ' hot' : ''}`} onClick={() => go('tickets')}>
            <span className="ov-att-ic" style={ticketsOpen ? { background: '#FCE7F3', color: '#DB2777' } : undefined}>{AdmIc.support}</span>
            <span className="ov-att-t">
              <b>{ticketsOpen ? `${ticketsOpen} support ticket${ticketsOpen === 1 ? '' : 's'} open` : '0 support tickets'}</b>
              <small>{ticketsOpen ? 'Replies go to the customer by email' : 'Inbox is clear'}</small>
            </span>
            {!!ticketsOpen && <span className="ov-att-go" style={{ background: '#DB2777' }}>Open</span>}
          </button>
          <button className={`ov-att${mail && !mailOk ? ' hot' : ''}`} onClick={() => go('mail')}>
            <span className="ov-att-ic" style={mailOk ? { background: '#4ADE80', color: '#064E3B' } : mail ? { background: '#FEE2E2', color: '#DC2626' } : undefined}>
              {mailOk ? AdmIc.check : AdmIc.mail}
            </span>
            <span className="ov-att-t">
              <b>{!mail ? 'Email status unknown' : !mail.enabled ? 'Email is switched off' : mail.lastFailed ? 'The last email failed' : 'Email alerts working'}</b>
              <small>{mail?.enabled ? (mail.lastSent ? `Last sent ${fmtDateTime(mail.lastSent) || mail.lastSent}` : `To ${mail.alert_to || mail.from_addr}`) : 'Alerts and licence keys are not being sent'}</small>
            </span>
            {mail && !mailOk && <span className="ov-att-go" style={{ background: '#DC2626' }}>Fix</span>}
          </button>
        </div>
      </section>

      <div className="ov-sect">At a glance</div>
      <section className="ov-kpis">
        <button className="ov-kpi" style={{ ['--k' as string]: 'linear-gradient(140deg,#2563EB,#06B6D4)' }} onClick={() => go('licences')}>
          <span className="ov-kpi-l">Customers</span><b>{lic.length}</b>
          <small>{users.length} user account{users.length === 1 ? '' : 's'} · {opened} cop{opened === 1 ? 'y' : 'ies'} opened</small>
        </button>
        <button className="ov-kpi ring" style={{ ['--k' as string]: 'linear-gradient(140deg,#059669,#84CC16)' }} onClick={() => go('licences')}>
          <span><span className="ov-kpi-l">Active licences</span><b>{active.length}</b><small>{activePct}% of customers</small></span>
          <span className="ov-ring" style={{ background: `conic-gradient(#fff 0 ${activePct}%, rgba(255,255,255,.3) ${activePct}% 100%)` }}><span>{activePct}%</span></span>
        </button>
        <button className="ov-kpi" style={{ ['--k' as string]: 'linear-gradient(140deg,#D97706,#FBBF24)' }} onClick={() => go('licences')}>
          <span className="ov-kpi-l">Renewals in 30 days</span><b>{renewals.length}</b>
          <small>{renewals.length ? `Next: ${renewals.sort((a, b) => (a.days_left ?? 0) - (b.days_left ?? 0))[0].name}` : 'Nothing about to lapse'}</small>
        </button>
        <button className="ov-kpi" style={{ ['--k' as string]: 'linear-gradient(140deg,#DC2626,#FB7185)' }} onClick={() => go('licences')}>
          <span className="ov-kpi-l">Lapsed / withdrawn</span><b>{lapsed.length}</b>
          <small>{lapsed.length ? 'Renew or follow up' : 'No lost customers'}</small>
        </button>
      </section>

      <div className="ov-sect">Licences &amp; activity</div>
      <div className="ov-grid two">
        <Card bar={BAR.green} icon={AdmIc.licences} title="Licence health" sub="State, version and platform of every copy"
          action="Open Licences" onAction={() => go('licences')}>
          <div className="ov-health">
            <div className="ov-donut" style={{ background: `conic-gradient(${donut})` }}>
              <div><b>{lic.length}</b><span>licence{lic.length === 1 ? '' : 's'}</span></div>
            </div>
            <div className="ov-col">
              <span className="ov-cap">By state</span>
              {stateSegs.map((s) => (
                <span className="ov-leg" key={s.key}><i style={{ background: s.color }} />{s.label}<b>{s.value}</b></span>
              ))}
            </div>
            <div className="ov-col">
              <span className="ov-cap">Version in use</span>
              {verRows.length ? verRows.map(([v, n], i) => (
                <Meter key={v} label={`v${v}`} note={v === current ? 'latest' : undefined} value={n}
                  max={Math.max(...verRows.map((r) => r[1]))} colour={i === 0 ? 'linear-gradient(90deg,#7C3AED,#C026D3)' : '#A78BFA'} />
              )) : <span className="ov-empty">No copy has checked in yet</span>}
              <span className="ov-cap" style={{ marginTop: 6 }}>Platform</span>
              {platRows.length ? platRows.map((r) => (
                <Meter key={r.label} label={r.label} value={r.value} max={lic.length} colour={r.color} />
              )) : <span className="ov-empty">No licences yet</span>}
            </div>
          </div>
        </Card>

        <Card bar={BAR.blue} icon={AdmIc.activity} title="Latest activity" sub="Who did what, newest first"
          action="All activity" onAction={() => go('activity')}>
          {recent.length === 0 ? <p className="ov-empty">Nothing recorded yet.</p> : (
            <div className="ov-feed">
              {recent.slice(0, 6).map((a) => {
                const t = TONE[a.tone] || TONE.info
                return (
                  <div className="ov-feed-i" key={a.id}>
                    <span className="ov-feed-ic" style={{ background: t[0], color: t[1] }}>{t[2]}</span>
                    <span className="ov-feed-t">
                      <b>{a.verb} {a.entity_label}{a.label ? ` · ${a.label}` : ''}</b>
                      <small>{a.by} · {fmtDateTime(a.at) || a.at}</small>
                    </span>
                  </div>
                )
              })}
            </div>
          )}
        </Card>
      </div>

      <div className="ov-sect">Website &amp; releases</div>
      <div className="ov-grid three">
        <Card bar={BAR.violet} icon={AdmIc.chart} title="Website visits" sub="Last 10 days">
          <div className="ov-visits-top">Today <b>{site?.today ?? '—'}</b> · Total <b>{site?.total ?? '—'}</b></div>
          {days.length ? <>
            <div className="ov-cols">
              {days.map((d, i) => (
                <span key={d.day} title={`${fmtDay(d.day)}: ${d.visits}`}
                  className={i === days.length - 1 ? 'now' : undefined}
                  style={{ height: `${Math.max(4, (d.visits / maxVisits) * 100)}%` }} />
              ))}
            </div>
            <div className="ov-cols-x"><span>{fmtDay(days[0].day)}</span><span>{fmtDay(days[days.length - 1].day)}</span></div>
          </> : <p className="ov-empty">No visits recorded yet.</p>}
        </Card>

        <Card bar={BAR.pink} icon={AdmIc.release} title="Releases" sub="What customers run"
          action="Release" onAction={() => go('licences')}>
          <div className="ov-kv"><span>This installation</span><b>{rels?.running || '—'}</b></div>
          <div className="ov-kv"><span>Current release</span><b>{current || '—'}</b></div>
          <div className="ov-kv"><span>On latest version</span><b>{onLatest} / {lic.length}</b></div>
          <div className="ov-kv"><span>Live customers</span><b>{rels?.customers ?? '—'}</b></div>
        </Card>

        <Card bar={BAR.orange} icon={AdmIc.activity} title="Activity mix" sub={`Last ${sum?.days ?? 30} days`}>
          {sum ? <>
            <div className="ov-stack">{mix.map((m) => m.v > 0 && <span key={m.k} style={{ width: `${(m.v / mixTotal) * 100}%`, background: m.c }} />)}</div>
            <div className="ov-mix">
              {mix.map((m) => <span key={m.k}><i style={{ background: m.c }} />{m.k}<b>{m.v}</b></span>)}
            </div>
            <div className="ov-kv" style={{ marginTop: 6 }}><span>All events</span><b>{sum.total}</b></div>
          </> : <p className="ov-empty">No activity recorded.</p>}
        </Card>
      </div>
    </div>
  )
}
