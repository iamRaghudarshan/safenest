import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { useNav } from '../nav'
import { useToast } from '../toast'
import { money } from '../format'

/** One live alert, as /api/alerts sends it. */
export type Alert = {
  type: 'card' | 'reminder'; id: number
  tone: 'late' | 'today' | 'soon' | 'remind'
  status: string; title: string; body: string
  amount?: number | null; pay_by?: string; url: string
  can_snooze?: boolean
}
export type AlertsData = { needs: Alert[]; upcoming: Alert[]; week_total: number; late: number; due: number }

const CARD = 'M2 5h20v14H2zM2 10h20'
const BELL = 'M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8M10 21h4'

/** Loads /api/alerts and runs the card and reminder buttons. Shared by the
 *  Alerts page and the bell panel so both act the same way. */
export function useAlerts() {
  const toast = useToast()
  const [data, setData] = useState<AlertsData | null>(null)
  const [busy, setBusy] = useState('')
  const load = useCallback(() => {
    api<AlertsData>('/api/alerts').then(setData).catch(() => setData({ needs: [], upcoming: [], week_total: 0, late: 0, due: 0 }))
  }, [])
  useEffect(() => { load() }, [load])

  async function act(a: Alert, what: 'paid' | 'done' | 'snooze') {
    const key = `${a.type}${a.id}`
    setBusy(key)
    try {
      if (what === 'paid') await api(`/api/cards/${a.id}/pay`, { method: 'POST', body: {} })
      else if (what === 'done') await api(`/api/reminders/${a.id}/toggle`, { method: 'POST' })
      else await api(`/api/reminders/${a.id}/snooze`, { method: 'POST', body: { minutes: 60 } })
      toast(what === 'paid' ? `${a.title} marked paid` : what === 'done' ? 'Marked done' : 'Snoozed for an hour')
      load()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy('') }
  }
  return { data, load, act, busy }
}

/** One alert as an action card: tinted icon tile, title and detail, a status
 *  chip, and the buttons that settle it (design 2A, 22 Dec 2026). */
export function AlertCard({ a, act, busy, compact, onOpen }: {
  a: Alert; act: (a: Alert, w: 'paid' | 'done' | 'snooze') => void; busy: string
  compact?: boolean; onOpen?: () => void
}) {
  const { go } = useNav()
  const key = `${a.type}${a.id}`
  const open = () => { onOpen?.(); go(a.url.replace(/^\//, '')) }
  const urgent = a.tone !== 'soon'
  return (
    <div className={`al-card t-${a.tone}${compact ? ' compact' : ''}`}>
      <div className="al-top">
        <span className="al-tile" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d={a.type === 'card' ? CARD : BELL} />
          </svg>
        </span>
        <button className="al-text" onClick={open}>
          <b>{a.title}</b>
          <span>{a.body}</span>
        </button>
        <span className="al-chip">{a.status}</span>
      </div>
      {urgent && (
        <div className="al-acts">
          {a.type === 'card' ? (
            <>
              <button className="al-btn main" disabled={busy === key} onClick={() => act(a, 'paid')}>
                {busy === key ? 'Saving…' : 'Mark paid'}</button>
              <button className="al-btn" onClick={open}>Open card</button>
            </>
          ) : (
            <>
              <button className="al-btn main" disabled={busy === key} onClick={() => act(a, 'done')}>
                {busy === key ? 'Saving…' : 'Done'}</button>
              {a.can_snooze && <button className="al-btn" disabled={busy === key} onClick={() => act(a, 'snooze')}>Snooze 1 h</button>}
            </>
          )}
        </div>
      )}
    </div>
  )
}

/** "₹34,460 to pay this week" with the late and due counts beside it. */
export function AlertSummary({ d }: { d: AlertsData }) {
  if (!d.week_total && !d.late && !d.due) return null
  return (
    <div className="al-sum">
      <div className="al-sum-n">
        <span>To pay this week</span>
        <b>{d.week_total ? money(d.week_total) : '—'}</b>
      </div>
      {d.late > 0 && <span className="al-pill late">{d.late} late</span>}
      {d.due > 0 && <span className="al-pill today">{d.due} due</span>}
    </div>
  )
}
