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
import type { DashboardData, BriefingData, BriefingDue, ModuleKey, Habit, Photo, DocumentsData, DocumentItem } from '../types'
import { MODULES } from '../modules'
import { IcImage, IcDoc, IcWallet, IcBell } from '../icons'
import { YourSafeNest } from './YourSafeNest'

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
          <section className="hc" style={{ '--hc': '#2563eb' } as React.CSSProperties}>
            <HcHead icon={<IcImage />} title="Recent media" sub={photos.length ? 'Latest photos and videos' : 'Nothing backed up yet'}
              link="Open Media" onLink={() => go('gallery')} />
            {photos.length > 0
              ? <div className="hc-photos">
                  {photos.slice(0, 16).map((p) => (
                    <button key={p.id} onClick={() => go('gallery')} aria-label={p.caption || 'Open photo'}>
                      <img src={p.thumb_url || p.url} alt="" loading="lazy" />
                    </button>
                  ))}
                </div>
              : <p className="hc-empty">Back up your phone's photos and they appear here.</p>}
          </section>
        )}
        <section className="hc" style={{ '--hc': '#db2777' } as React.CSSProperties}>
          <HcHead icon={<IcBell />} title="Coming up" sub={dues.length ? `${dues.length} due soon` : 'All clear'}
            link="All reminders" onLink={() => go('reminders')} count={dues.length || undefined} />
          {dues.length > 0
            ? dues.slice(0, 6).map((d) => <DueRow key={d.module + d.kind + d.id} d={d} onPay={payDue} onOpen={() => go(d.module)} />)
            : <p className="hc-empty">Nothing due. Bills paid, tasks done.</p>}
        </section>
      </div>

      <div className="hg">
        {can('documents') && <RecentFiles go={go} />}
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
      </div>

      {/* Snapshot: portfolio / owe / spent */}
      <div className="card hsnap">
        <button onClick={() => go('investments')}>
          <div className="mcard-label">Portfolio</div>
          <div className="tabnum">{money(data.stats.investValue, true)}</div>
        </button>
        <button onClick={() => go('loans')}>
          <div className="mcard-label">You owe</div>
          <div className="tabnum">{money(data.stats.outstanding, true)}</div>
        </button>
        <button onClick={() => go('expenses')}>
          <div className="mcard-label">Income this month</div>
          <div className="tabnum" style={{ color: 'var(--ok)' }}>{money(data.stats.monthIncome, true)}</div>
        </button>
      </div>

      {/* Licence, storage and the computer it runs on: its own section, below
          everything else on Home. */}
      <YourSafeNest go={go} />

      {/* The Modules NAVIGATION grid used to live here. Removed on request: the
          home page is a feed of what the modules contain (dues, safe-to-spend,
          today's habits, the snapshot), not a launcher — the Modules tab is the
          launcher. */}
     </PullToRefresh>
    </div>
  )
}

/** A Home card's heading: a coloured icon, the title with a short line under
 *  it, an optional count, and the "open" link as a pill. The colour comes from
 *  the card's --hc. */
function HcHead({ icon, title, sub, link, onLink, count }: {
  icon: React.ReactNode; title: string; sub?: string; link: string; onLink: () => void; count?: number
}) {
  return (
    <div className="hc-h">
      <span className="hc-ic">{icon}</span>
      <div className="hc-tt"><h2>{title}{count ? <em>{count}</em> : null}</h2>{sub && <span>{sub}</span>}</div>
      <button className="hc-link" onClick={onLink}>{link}
        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
      </button>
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

/** The newest documents, as compact rows. */
function RecentFiles({ go }: { go: (k: string) => void }) {
  const [docs, setDocs] = useState<DocumentItem[]>([])
  useEffect(() => {
    api<DocumentsData>('/api/documents').then((r) => setDocs(r.items.slice(0, 5))).catch(() => { })
  }, [])
  return (
    <section className="hc" style={{ '--hc': '#16a34a' } as React.CSSProperties}>
      <HcHead icon={<IcDoc />} title="Recent files" sub="Added or changed lately" link="Open Files" onLink={() => go('documents')} />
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
