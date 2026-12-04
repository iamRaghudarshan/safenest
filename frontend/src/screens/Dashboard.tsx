import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { useNav } from '../nav'
import { NotificationBell } from '../NotificationBell'
import { useToast } from '../toast'
import { useAttention } from '../attention'
import { money, dueLabel } from '../format'
import { Spinner } from '../ui'
import { PullToRefresh } from '../PullToRefresh'
import { IcWallet, IcBell, IcImage, IcDoc } from '../icons'
import type { DashboardData, BriefingData, BriefingDue, ModuleKey, Habit, Photo, DocumentsData, DocumentItem } from '../types'
import { MODULES } from '../modules'

export default function Dashboard() {
  const { user, can } = useAuth()
  const { go } = useNav()
  const toast = useToast()
  const { refresh: refreshAttn } = useAttention()
  const [data, setData] = useState<DashboardData | null>(null)
  const [brief, setBrief] = useState<BriefingData | null>(null)

  const [photos, setPhotos] = useState<Photo[]>([])
  const canGallery = can('gallery')

  const load = useCallback(async () => {
    try { setData(await api<DashboardData>('/api/dashboard')) } catch { /* keep */ }
    try { setBrief(await api<BriefingData>('/api/briefing')) } catch { /* keep */ }
    // The Photos tile and Memories both draw from this one request.
    if (canGallery) {
      try { setPhotos((await api<{ items: Photo[] }>('/api/gallery')).items.slice(0, 12)) } catch { /* keep */ }
    }
  }, [canGallery])
  useEffect(() => { load() }, [load])

  async function payDue(d: BriefingDue) {
    await api(`/api/${d.payType === 'card' ? 'cards' : 'loans'}/${d.id}/pay`, { method: 'POST', body: {} })
    await load(); refreshAttn(); toast('Marked paid ✓')
  }

  const now = new Date()
  const hour = now.getHours()
  const greet = hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'
  const first = user?.name?.split(' ')[0] || ''

  if (!data) return <div className="screen"><Spinner /></div>

  const dues = brief?.dues || []
  const dueGroups: { label: string; items: BriefingDue[] }[] = [
    { label: 'Overdue', items: dues.filter((d) => d.days < 0) },
    { label: 'Today', items: dues.filter((d) => d.days === 0) },
    { label: 'This week', items: dues.filter((d) => d.days >= 1 && d.days <= 7) },
    { label: 'Later this month', items: dues.filter((d) => d.days > 7) },
  ].filter((g) => g.items.length > 0)

  const quickActions = [
    can('gallery') && { key: 'gal', label: 'Back up photos', Icon: IcImage, color: 'var(--c-gallery)', on: () => go('gallery') },
    can('documents') && { key: 'doc', label: 'Add a document', Icon: IcDoc, color: 'var(--c-documents)', on: () => go('documents') },
    can('expenses') && { key: 'exp', label: 'Add expense', Icon: IcWallet, color: 'var(--c-expenses)', on: () => go('expenses', 'add') },
    can('reminders') && { key: 'rem', label: 'Add reminder', Icon: IcBell, color: 'var(--c-reminders)', on: () => go('reminders', 'add') },
  ].filter(Boolean) as { key: string; label: string; Icon: (p: { className?: string }) => React.ReactElement; color: string; on: () => void }[]

  const totals = data.moduleTotals || {}

  return (
    <div className="screen bold-home">
     <PullToRefresh onRefresh={load}>
      {/* Bold+ header: the greeting, the one search box for everything, and the
          bell and profile — the same shape as the phone app's Home. */}
      <header className="bh">
        <span className="bh-orb a" aria-hidden="true" /><span className="bh-orb b" aria-hidden="true" />
        <div className="bh-top">
          <div>
            <h1 className="bh-h1">{greet}{first ? `, ${first}` : ''}</h1>
            {brief?.date && <p className="bh-sub">{brief.date}</p>}
          </div>
          <div className="bh-actions">
            <NotificationBell />
            <button className="bh-avatar" onClick={() => go('profile')} aria-label="Your profile">
              {user?.avatar_url ? <img src={user.avatar_url} alt="" /> : <span>{user?.initials}</span>}
            </button>
          </div>
        </div>
        <button className="bh-search" onClick={() => go('search')}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          Search photos, files, people and notes
        </button>
      </header>

      {/* Photos and Files lead: they are what SafeNest is for. */}
      {(can('gallery') || can('documents')) && (
        <div className="bh-tiles">
          {can('gallery') && <PhotosTile count={totals.gallery || 0} photos={photos} go={go} />}
          {can('documents') && <FilesTile count={totals.documents || 0} go={go} />}
        </div>
      )}

      {quickActions.length > 0 && (
        <div className="bh-quick">
          {quickActions.map((a) => (
            <button key={a.key} className="bh-q" style={{ '--qc': a.color } as React.CSSProperties} onClick={a.on}>
              <span className="bh-q-ic"><a.Icon className="ic" /></span>
              <span>{a.label}</span>
            </button>
          ))}
        </div>
      )}

      {/* Today's habits, front and centre: the tap-to-tick strip is the whole
          point of a habit tracker, so it belongs on the home page, not two taps
          away. Only shown to a copy that has the module and a habit due today. */}
      {can('habits') && <HabitsToday go={go} />}

      {/* Daily Briefing: Safe to spend */}
      {brief && brief.safeToSpend.hasIncome && <SafeToSpend s={brief.safeToSpend} />}
      {brief && !brief.streak.todayLogged && (
        <button className="card nudge" onClick={() => go('expenses', 'add')}>
          <span style={{ fontSize: 18 }}>✍️</span>
          <span style={{ fontWeight: 700, fontSize: 13.5 }}>Log today’s spending{brief.streak.current > 0 ? ` to keep your ${brief.streak.current}-day streak` : ''}</span>
          <span className="spacer" /><span className="muted" style={{ fontSize: 18 }}>›</span>
        </button>
      )}

      {/* Unified DUE feed across every module (with an all-clear empty state) */}
      {brief && (dues.length > 0 ? (
        <>
          <div className="section-title">Due · {dues.length} item{dues.length === 1 ? '' : 's'}</div>
          {dueGroups.map((g) => (
            <div key={g.label}>
              <div className="due-head">{g.label}</div>
              <div className="list" style={{ gap: 8 }}>
                {g.items.map((d) => <DueRow key={d.module + d.kind + d.id} d={d} onPay={payDue} onOpen={() => go(d.module)} />)}
              </div>
            </div>
          ))}
        </>
      ) : (
        <div className="allclear">
          <div className="ac-icon">✅</div>
          <div>
            <div className="ac-title">All clear!</div>
            <div className="ac-sub">Nothing due right now — bills paid, tasks done. Enjoy your day 🎉</div>
          </div>
        </div>
      ))}

      {/* Memories: "on this day" first, then the most recent photos. */}
      {can('gallery') && photos.length > 0 && (
        <section className="bh-mem">
          <div className="bh-sec-head">
            <h2 className="bh-h2">Memories</h2>
            <button className="bh-more" onClick={() => go('gallery')}>See all photos</button>
          </div>
          <div className="bh-recent">
            {brief?.memory && (
              <button className="bh-memcard" onClick={() => go('gallery')}>
                <img src={brief.memory.thumb_url} alt="" />
                <span className="bh-memtag">On this day</span>
                <span className="bh-memcap">{brief.memory.label}</span>
              </button>
            )}
            {photos.slice(0, brief?.memory ? 7 : 8).map((p) => (
              <button key={p.id} className="bh-ph" onClick={() => go('gallery')} aria-label={p.caption || 'Open photo'}>
                <img src={p.thumb_url || p.url} alt="" loading="lazy" />
              </button>
            ))}
          </div>
        </section>
      )}

      {/* Snapshot: portfolio / owe / spent */}
      <div className="section-title">Snapshot</div>
      <div className="card" style={{ display: 'flex', alignItems: 'center', padding: 16 }}>
        <button style={{ flex: 1, textAlign: 'left' }} onClick={() => go('investments')}>
          <div className="mcard-label">Portfolio</div>
          <div className="tabnum" style={{ fontSize: 18, fontWeight: 800 }}>{money(data.stats.investValue, true)}</div>
        </button>
        <div style={{ width: 1, alignSelf: 'stretch', background: 'var(--line)' }} />
        <button style={{ flex: 1, textAlign: 'left', paddingLeft: 14 }} onClick={() => go('loans')}>
          <div className="mcard-label">You owe</div>
          <div className="tabnum" style={{ fontSize: 18, fontWeight: 800 }}>{money(data.stats.outstanding, true)}</div>
        </button>
        <div style={{ width: 1, alignSelf: 'stretch', background: 'var(--line)' }} />
        <button style={{ flex: 1, textAlign: 'left', paddingLeft: 14 }} onClick={() => go('expenses')}>
          <div className="mcard-label">Spent</div>
          <div className="tabnum" style={{ fontSize: 18, fontWeight: 800, color: 'var(--danger)' }}>{money(data.stats.monthSpend, true)}</div>
        </button>
      </div>

      {/* The Modules NAVIGATION grid used to live here. Removed on request: the
          home page is a feed of what the modules contain (dues, safe-to-spend,
          today's habits, the snapshot), not a launcher — the Modules tab is the
          launcher. */}
     </PullToRefresh>
    </div>
  )
}

/** The tap-to-tick strip of today's habits, on the home page. */
function HabitsToday({ go }: { go: (k: string) => void }) {
  const [habits, setHabits] = useState<Habit[]>([])
  const reload = useCallback(() => {
    api<{ items: Habit[] }>('/api/habits').then((r) => setHabits(r.items)).catch(() => { })
  }, [])
  useEffect(() => { reload() }, [reload])

  const active = habits.filter((h) => h.active_today)
  if (active.length === 0) return null

  async function tick(h: Habit) {
    await api(`/api/habits/${h.id}/check`, { method: 'POST', body: h.done_today ? { count: 0 } : {} })
    reload()
  }
  const done = active.filter((h) => h.done_today).length

  return (
    <>
      <div className="section-title" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
        <span>Today’s habits · {done}/{active.length}</span>
        <button className="linklike" style={{ fontSize: 12.5, fontWeight: 700 }} onClick={() => go('habits')}>All ›</button>
      </div>
      <div className="habits-strip">
        {active.map((h) => {
          const c = h.color || 'var(--c-habits)'
          const isDone = h.done_today
          return (
            <button key={h.id} className="habit-chip" onClick={() => tick(h)}>
              <div className="hc-ring" style={{
                border: `2.5px solid ${c}`,
                background: isDone ? c : `color-mix(in srgb, ${c} 12%, transparent)`,
                color: isDone ? '#fff' : 'inherit',
              }}>{isDone ? '✓' : (h.icon || '◎')}</div>
              <div className="hc-name">{h.name}</div>
              <div className="hc-streak" style={{ color: c }}>{h.current_streak > 0 ? `🔥 ${h.current_streak}` : '·'}</div>
            </button>
          )
        })}
      </div>
    </>
  )
}

const count = (n: number) => n.toLocaleString('en-IN')

/** The big blue Photos tile: the count and the five newest pictures. */
function PhotosTile({ count: n, photos, go }: { count: number; photos: Photo[]; go: (k: string) => void }) {
  return (
    <button className="bh-tile photos" onClick={() => go('gallery')}>
      <span className="bh-tile-head">
        <span className="bh-tile-ic"><IcImage className="ic" /></span>
        <span className="bh-tile-t">Photos</span>
      </span>
      {photos.length > 0
        ? <span className="bh-thumbs">
            {photos.slice(0, 5).map((p) => <img key={p.id} src={p.thumb_url || p.url} alt="" loading="lazy" />)}
          </span>
        : <span className="bh-tile-empty">Back up your phone's photos to see them here.</span>}
      <span className="bh-tile-n">{count(n)} {n === 1 ? 'item' : 'items'}</span>
    </button>
  )
}

/** The big green Files tile: the count and the two most recent documents. */
function FilesTile({ count: n, go }: { count: number; go: (k: string) => void }) {
  const [docs, setDocs] = useState<DocumentItem[]>([])
  useEffect(() => {
    api<DocumentsData>('/api/documents').then((r) => setDocs(r.items.slice(0, 2))).catch(() => { })
  }, [])
  return (
    <button className="bh-tile files" onClick={() => go('documents')}>
      <span className="bh-tile-head">
        <span className="bh-tile-ic"><IcDoc className="ic" /></span>
        <span className="bh-tile-t">Files</span>
      </span>
      {docs.length > 0
        ? <span className="bh-docs">
            {docs.map((d) => (
              <span key={d.id} className="bh-doc">
                <span className={`bh-ext ${d.is_sheet ? 'bh-ext-xls' : d.is_pdf ? 'bh-ext-pdf' : ''}`}>
                  {(d.ext || 'file').replace('.', '').slice(0, 4).toUpperCase()}
                </span>
                <span className="bh-doc-t">{d.title}</span>
              </span>
            ))}
          </span>
        : <span className="bh-tile-empty">Scan or upload IDs, policies and statements.</span>}
      <span className="bh-tile-n">{count(n)} {n === 1 ? 'file' : 'files'}</span>
    </button>
  )
}

function SafeToSpend({ s }: { s: BriefingData['safeToSpend'] }) {
  const over = s.monthOver > 0
  return (
    <div className="hero-card" style={over ? { background: 'linear-gradient(135deg,#e5484d,#f97316)', boxShadow: '0 16px 40px rgba(229,72,77,.4)' } : undefined}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
        <div style={{ position: 'relative', flexShrink: 0 }}>
          <Ring pct={s.ringPct} />
          <div style={{ position: 'absolute', inset: 0, display: 'grid', placeItems: 'center', textAlign: 'center' }}>
            <div>
              <div style={{ fontSize: 9, opacity: 0.85, textTransform: 'uppercase', letterSpacing: '0.05em' }}>today</div>
              <div className="tabnum" style={{ fontSize: 13, fontWeight: 800, lineHeight: 1.1 }}>{money(s.spentToday, true)}</div>
            </div>
          </div>
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 13, opacity: 0.9, fontWeight: 600 }}>{over ? 'Over budget this month' : 'Safe to spend today'}</div>
          <div className="tabnum" style={{ fontSize: 30, fontWeight: 800, letterSpacing: '-0.02em', margin: '1px 0' }}>
            {over ? money(s.monthOver) : money(Math.max(0, s.remainingToday))}
          </div>
          <div style={{ fontSize: 12, opacity: 0.85 }}>
            {over
              ? `${money(s.spentMonth, true)} spent · ${money(s.monthlyBudget, true)} budget`
              : `of ${money(s.allowanceToday, true)} today · ${money(s.monthlyBudget, true)}/mo`}
          </div>
        </div>
      </div>
    </div>
  )
}

function Ring({ pct }: { pct: number }) {
  const size = 78, sw = 8, r = (size - sw) / 2, c = 2 * Math.PI * r
  const p = Math.min(1, Math.max(0, pct))
  return (
    <svg width={size} height={size} style={{ display: 'block' }}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="rgba(255,255,255,.22)" strokeWidth={sw} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="#fff" strokeWidth={sw} strokeLinecap="round"
        strokeDasharray={c} strokeDashoffset={c * (1 - p)}
        transform={`rotate(-90 ${size / 2} ${size / 2})`} style={{ transition: 'stroke-dashoffset .5s' }} />
    </svg>
  )
}

function DueRow({ d, onPay, onOpen }: { d: BriefingDue; onPay: (d: BriefingDue) => void; onOpen: () => void }) {
  const dl = dueLabel(d.days)
  const color = MODULES[d.module as ModuleKey]?.color || 'var(--brand)'
  const source = MODULES[d.module as ModuleKey]?.label || 'Reminder'
  const toneVar = dl.tone === 'muted' ? 'var(--ink-soft)' : `var(--${dl.tone})`
  return (
    <div className="card duerow">
      <span className="due-dot" style={{ background: color }} />
      <button className="due-main" onClick={onOpen}>
        <div className="due-title">{d.title}</div>
        <div className="due-sub">
          {d.amount ? `${money(d.amount)} · ` : ''}{source}{d.kind === 'renewal' ? ' renewal' : ''}
          {d.payable
            ? <> · <span style={{ color: toneVar, fontWeight: 700 }}>{dl.text}</span></>
            : ` · ${d.due_fmt}`}
        </div>
      </button>
      {d.payable
        ? <button className="btn sm due-pay" onClick={() => onPay(d)}>Pay</button>
        : <span className={`pill ${dl.tone}`}>{dl.text}</span>}
    </div>
  )
}
