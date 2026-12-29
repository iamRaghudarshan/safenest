import { Suspense, lazy, useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { useNav } from '../nav'
import { NotificationBell } from '../NotificationBell'
import { useToast } from '../toast'
import { useAttention } from '../attention'
import { money, dueLabel } from '../format'
import { Spinner } from '../ui'
import { PullToRefresh } from '../PullToRefresh'
import type { DashboardData, BriefingData, BriefingDue, ModuleKey, Habit, Photo, DocumentsData, DocumentItem } from '../types'
import { MODULES } from '../modules'
import { IcImage, IcDoc, IcWallet, IcBell } from '../icons'
import { YourSafeNest } from './YourSafeNest'
import { HcHead, HcVeil, useMask } from './homeCard'

// The photo viewer lives with Media; loaded only when a Home photo is tapped,
// so the landing page does not pay for the whole Media screen up front.
const Lightbox = lazy(() => import('./Gallery').then((m) => ({ default: m.Lightbox })))

export default function Dashboard() {
  const { user, can } = useAuth()
  const { go } = useNav()
  const toast = useToast()
  const { refresh: refreshAttn } = useAttention()
  const [data, setData] = useState<DashboardData | null>(null)
  const [brief, setBrief] = useState<BriefingData | null>(null)

  const [photos, setPhotos] = useState<Photo[]>([])
  const [hideMedia, toggleMedia] = useMask('media')
  const [hideDue, toggleDue] = useMask('due')
  const canGallery = can('gallery')
  const [view, setView] = useState<Photo | null>(null)

  const load = useCallback(async () => {
    try { setData(await api<DashboardData>('/api/dashboard')) } catch { /* keep */ }
    try { setBrief(await api<BriefingData>('/api/briefing')) } catch { /* keep */ }
    // The Photos tile and Memories both draw from this one request.
    if (canGallery) {
      try { setPhotos((await api<{ items: Photo[] }>('/api/gallery')).items.slice(0, 21)) } catch { /* keep */ }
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

  const totals = data.moduleTotals || {}
  const s = brief?.safeToSpend
  const budget = s?.monthlyBudget || 0
  const spentPct = budget > 0 ? Math.min(100, Math.round((data.stats.monthSpend / budget) * 100)) : 0
  const dueSoon = dues.filter((d) => d.days <= 7)
  const dueSoonAmt = dueSoon.reduce((t, d) => t + (d.amount || 0), 0)

  return (
    <div className="screen bold-home">
     <PullToRefresh onRefresh={load}>
      {/* The greeting banner. On a phone it also carries the bell and profile;
          on a computer those live in the top bar. */}
      <header className="hb">
        <span className="hb-orb a" aria-hidden="true" /><span className="hb-orb b" aria-hidden="true" /><span className="hb-orb c" aria-hidden="true" />
        <div className="hb-text">
          <h1 className="hb-h1">{greet}{first ? `, ${first}` : ''}</h1>
          <p className="hb-sub">{brief?.date || ''}{photos.length > 0 ? ' · your photos are backed up' : ''}</p>
        </div>
        <div className="hb-actions">
          {can('documents') && <button className="hb-btn ghost" onClick={() => go('documents')}>Add document</button>}
          {can('gallery') && <button className="hb-btn sun" onClick={() => go('gallery')}>Upload media</button>}
          <span className="hb-phone"><NotificationBell /></span>
          <button className="hb-avatar hb-phone" onClick={() => go('profile')} aria-label="Your profile">
            {user?.avatar_url ? <img src={user.avatar_url} alt="" /> : <span>{user?.initials}</span>}
          </button>
        </div>
      </header>
      <button className="hb-search hb-phone-block" onClick={() => go('search')}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
        Search media, files, people and notes
      </button>

      {/* Four solid colour cards: what you have, and what needs you. */}
      <div className="hs">
        {can('gallery') && (
          <button className="hs-card" style={{ background: 'var(--c-gallery)' }} onClick={() => go('gallery')}>
            <span className="hs-wm" aria-hidden="true"><IcImage /></span>
            <span className="hs-l">Media</span>
            <span className="hs-v">{count(totals.gallery || 0)}</span>
            <span className="hs-n">photos and videos</span>
          </button>
        )}
        {can('documents') && (
          <button className="hs-card" style={{ background: 'var(--c-documents)' }} onClick={() => go('documents')}>
            <span className="hs-wm" aria-hidden="true"><IcDoc /></span>
            <span className="hs-l">Files</span>
            <span className="hs-v">{count(totals.documents || 0)}</span>
            <span className="hs-n">{data.moduleAttention?.documents
              ? <><b className="hs-pill sun">{data.moduleAttention.documents}</b> expire in 30 days</>
              : 'documents and IDs'}</span>
          </button>
        )}
        {can('expenses') && (
          <button className="hs-card" style={{ background: 'var(--c-expenses)' }} onClick={() => go('expenses')}>
            <span className="hs-wm" aria-hidden="true"><IcWallet /></span>
            <span className="hs-l">Spent this month</span>
            <span className="hs-v">{money(data.stats.monthSpend)}</span>
            {budget > 0
              ? <span className="hs-bar"><i style={{ width: `${spentPct}%` }} /></span>
              : <span className="hs-n">income {money(data.stats.monthIncome, true)}</span>}
          </button>
        )}
        <button className="hs-card" style={{ background: 'var(--c-cards)' }} onClick={() => go('reminders')}>
          <span className="hs-wm" aria-hidden="true"><IcBell /></span>
          <span className="hs-l">Due this week</span>
          <span className="hs-v">{dueSoon.length} {dueSoon.length === 1 ? 'item' : 'items'}</span>
          <span className="hs-n">{dueSoon.length ? (dueSoonAmt ? `${money(dueSoonAmt)} to pay` : 'renewals and reminders') : 'nothing due — all clear'}</span>
        </button>
      </div>

      {can('habits') && <HabitsToday go={go} />}

      <div className="hg">
        {can('gallery') && (
          <section className={`hc${hideMedia ? ' masked' : ''}`} style={{ '--hc': '#2563eb' } as React.CSSProperties}>
            <HcHead icon={<IcImage />} title="Recent media" sub={photos.length ? 'Latest photos and videos' : 'Nothing backed up yet'}
              link="Open Media" onLink={() => go('gallery')} masked={hideMedia} onMask={toggleMedia} />
            {hideMedia && <HcVeil title="Recent media" onShow={toggleMedia} />}
            {photos.length > 0
              ? <div className="hc-photos mosaic">
                  {photos.slice(0, 21).map((p) => (
                    <button key={p.id} onClick={() => setView(p)} aria-label={p.caption || 'Open photo'}>
                      <img src={p.thumb_url || p.url} alt="" loading="lazy" />
                    </button>
                  ))}
                </div>
              : <p className="hc-empty">Back up your phone's photos and they appear here.</p>}
          </section>
        )}
        <section className={`hc${can('gallery') ? ' hc-due' : ''}${hideDue ? ' masked' : ''}`} style={{ '--hc': '#db2777' } as React.CSSProperties}>
          <HcHead icon={<IcBell />} title="Coming up" sub={dues.length ? `${dues.length} due soon` : 'All clear'}
            link="All reminders" onLink={() => go('reminders')} count={dues.length || undefined} masked={hideDue} onMask={toggleDue} />
          {hideDue && <HcVeil title="Coming up" onShow={toggleDue} />}
          {dues.length > 0
            ? <div className="hc-scroll">{dues.slice(0, 8).map((d) => <DueRow key={d.module + d.kind + d.id} d={d} onPay={payDue} onOpen={() => go(d.module)} />)}</div>
            : <p className="hc-empty">Nothing due. Bills paid, tasks done.</p>}
        </section>
      </div>

      {/* Files, money and the memory (or today's allowance) share one row. */}
      <div className="hg hg3">
        {can('documents') && <RecentFiles go={go} />}
        <MoneyCard stats={data.stats} go={go} />
        {brief?.memory
          ? (
            <button className="hm" onClick={() => go('gallery')}>
              <img src={brief.memory.thumb_url} alt="" />
              <span className="hm-tag">On this day</span>
              <span className="hm-cap"><b>{brief.memory.label}</b><small>Tap to relive it</small></span>
            </button>
          )
          : s && s.hasIncome && (
            <section className="hsafe">
              <span className="hsafe-orb" aria-hidden="true" />
              <div className="hsafe-h"><h2>Safe to spend today</h2><span>of {money(s.allowanceToday)}</span></div>
              <div className="hsafe-v">{money(Math.max(0, s.remainingToday))}</div>
              <span className="hs-bar"><i style={{ width: `${Math.round(Math.min(1, s.ringPct) * 100)}%`, background: 'var(--bold-sun)' }} /></span>
              <div className="hsafe-n">{brief.streak.current > 0 ? `${brief.streak.current}-day streak of logging your spending` : 'Log today’s spending to start a streak'}</div>
            </section>
          )}
        {!brief?.memory && !(s && s.hasIncome) && <QuickAdd go={go} />}
      </div>

      {/* (The old portfolio / owe / income strip lives in the Money card now.) */}

      {/* Licence, storage and the computer it runs on: its own section, below
          everything else on Home. */}
      <YourSafeNest go={go} />

      {/* The Modules NAVIGATION grid used to live here. Removed on request: the
          home page is a feed of what the modules contain (dues, safe-to-spend,
          today's habits, the snapshot), not a launcher — the Modules tab is the
          launcher. */}
     </PullToRefresh>
      {view && (
        <Suspense fallback={null}>
          <Lightbox photo={view} list={photos} onNavigate={setView} canEdit={canGallery}
            onClose={() => setView(null)}
            onFav={async () => {
              await api(`/api/gallery/${view.id}/favourite`, { method: 'POST' })
              const flip = (p: Photo) => p.id === view.id ? { ...p, is_favourite: p.is_favourite ? 0 : 1 } : p
              setView(flip(view)); setPhotos((ps) => ps.map(flip))
            }}
            onTrash={async () => {
              await api(`/api/gallery/${view.id}`, { method: 'DELETE' })
              setView(null); toast('Moved to trash'); load()
            }} />
        </Suspense>
      )}
    </div>
  )
}

/** This month's money at a glance: four coloured tiles, each opening its module. */
function MoneyCard({ stats, go }: { stats: DashboardData['stats']; go: (k: string) => void }) {
  const [hide, toggle] = useMask('money')
  const tiles = [
    { k: 'expenses', label: 'Spent this month', v: money(stats.monthSpend, true), c: '#ea580c' },
    { k: 'expenses', label: 'Income this month', v: money(stats.monthIncome, true), c: '#16a34a' },
    { k: 'investments', label: 'Portfolio', v: money(stats.investValue, true), c: '#0d9488',
      n: stats.investDelta ? `${stats.investDelta > 0 ? '▲' : '▼'} ${Math.abs(stats.investDelta).toFixed(1)}%` : undefined },
    { k: 'loans', label: 'You owe', v: money(stats.outstanding, true), c: '#4f46e5' },
  ]
  return (
    <section className={`hc${hide ? ' masked' : ''}`} style={{ '--hc': '#ea580c' } as React.CSSProperties}>
      <HcHead icon={<IcWallet />} title="Money" sub="This month at a glance" link="Expenses" onLink={() => go('expenses')}
        masked={hide} onMask={toggle} />
      {hide && <HcVeil title="Money" onShow={toggle} />}
      <div className="hmoney">
        {tiles.map((t) => (
          <button key={t.label} style={{ '--tc': t.c } as React.CSSProperties} onClick={() => go(t.k)}>
            <span>{t.label}</span><b className="tabnum">{t.v}</b>{t.n && <em>{t.n}</em>}
          </button>
        ))}
      </div>
    </section>
  )
}

/** One-tap ways to add something, when there is no memory to show. */
function QuickAdd({ go }: { go: (k: string) => void }) {
  const items = [
    { k: 'gallery', label: 'Upload photos', c: '#2563eb', ic: <IcImage /> },
    { k: 'documents', label: 'Add a file', c: '#16a34a', ic: <IcDoc /> },
    { k: 'expenses', label: 'Log an expense', c: '#ea580c', ic: <IcWallet /> },
    { k: 'reminders', label: 'Set a reminder', c: '#db2777', ic: <IcBell /> },
  ]
  return (
    <section className="hc" style={{ '--hc': '#0891b2' } as React.CSSProperties}>
      <HcHead icon={<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>}
        title="Quick add" sub="One tap to add something" />
      <div className="hquick">
        {items.map((it) => (
          <button key={it.k} style={{ '--tc': it.c } as React.CSSProperties} onClick={() => go(it.k)}>
            <span className="hq-ic">{it.ic}</span>{it.label}
          </button>
        ))}
      </div>
    </section>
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

/** The newest documents, as compact rows. */
function RecentFiles({ go }: { go: (k: string) => void }) {
  const [docs, setDocs] = useState<DocumentItem[]>([])
  const [hide, toggle] = useMask('files')
  useEffect(() => {
    api<DocumentsData>('/api/documents').then((r) => setDocs(r.items.slice(0, 5))).catch(() => { })
  }, [])
  return (
    <section className={`hc${hide ? ' masked' : ''}`} style={{ '--hc': '#16a34a' } as React.CSSProperties}>
      <HcHead icon={<IcDoc />} title="Recent files" sub="Added or changed lately" link="Open Files" onLink={() => go('documents')}
        masked={hide} onMask={toggle} />
      {hide && <HcVeil title="Recent files" onShow={toggle} />}
      {docs.length > 0
        ? docs.map((d) => (
            <button key={d.id} className="hf" onClick={() => go('documents')}>
              <span className={`hf-ext ${d.is_sheet ? 'xls' : d.is_pdf ? 'pdf' : d.is_image ? 'img' : ''}`}>
                {(d.ext || 'file').replace('.', '').slice(0, 4).toUpperCase()}
              </span>
              <span className="hf-name">{d.title}</span>
              <span className="hf-meta">{d.category}</span>
              {d.expiry_status === 'expired' && <span className="hf-tag gone">Expired</span>}
              {d.expiry_status === 'soon' && <span className="hf-tag soon">Expires {d.expiry_fmt}</span>}
            </button>
          ))
        : <p className="hc-empty">Scan or upload IDs, policies and statements.</p>}
    </section>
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
