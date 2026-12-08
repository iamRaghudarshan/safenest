// "Pay rent every 5th", "call bank tomorrow 4pm": the date, time and repeat
// read out of what was typed (whenparse.py on the server), for the To-do and
// Reminders forms. Only a hint: every field stays editable, and nothing is
// read when editing an existing item.
import { useEffect, useState } from 'react'
import { api } from './api'
import { fmtDate } from './format'

export type Parsed = {
  title: string; due_date: string | null; due_time: string | null
  recurrence: 'none' | 'daily' | 'weekly' | 'monthly' | 'yearly'; priority: 'high' | null; found: string[]
}

/** What `text` says, once typing pauses; null when nothing was recognised. */
export function usePlainWords(text: string, kind: 'todo' | 'reminder', enabled: boolean): Parsed | null {
  const [p, setP] = useState<Parsed | null>(null)
  useEffect(() => {
    const t = text.trim()
    if (!enabled || t.length < 4) { setP(null); return }
    let live = true
    const h = window.setTimeout(() => {
      api<Parsed>(`/api/reminders/parse?kind=${kind}&text=${encodeURIComponent(t)}`)
        .then((r) => { if (live) setP(r.found.length && r.title ? r : null) })
        .catch(() => { if (live) setP(null) })
    }, 300)
    return () => { live = false; window.clearTimeout(h) }
  }, [text, kind, enabled])
  return p
}

function clock(t: string) {
  const [h, m] = t.split(':').map(Number)
  return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'am' : 'pm'}`
}

/** The chips under the title: what will be saved, read from the words. */
export function PlainWordChips({ p, showTime = true }: { p: Parsed; showTime?: boolean }) {
  return (
    <div className="pw-chips">
      <div className="pw-chip-row">
        {p.due_date && <span className="pw-chip">📅 {fmtDate(p.due_date)}</span>}
        {showTime && p.due_time && <span className="pw-chip">⏰ {clock(p.due_time)}</span>}
        {p.recurrence !== 'none' && <span className="pw-chip">↻ Repeats {p.recurrence}</span>}
        {p.priority === 'high' && <span className="pw-chip hi">! High priority</span>}
      </div>
      <small>Saves as “{p.title}”. Change anything in the fields below.</small>
    </div>
  )
}
