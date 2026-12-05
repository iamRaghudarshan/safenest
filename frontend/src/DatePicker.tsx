// DateField — SafeNest's own calendar, used for every date in the app in place
// of the browser's <input type="date">, which looks different in every browser
// and offers no shortcuts.
//
// The field shows the date in words ("Fri, 5 Dec 2026 · in 3 days"). Clicking it
// opens a calendar in the colour of the page it sits on, with:
//   - a header showing the picked date large, plus how far away it is
//   - month and year you can tap to jump (a month grid, then a year grid)
//   - shortcuts: Today, Tomorrow, Next week, Next month, Clear
//   - full keyboard use: arrows move, PageUp/PageDown change month, Enter picks,
//     Escape closes
// The value stays the plain "YYYY-MM-DD" string every screen already stores.
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as RKE } from 'react'
import { createPortal } from 'react-dom'

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

type YMD = { y: number; m: number; d: number } // m is 0-11

function parse(v: string | null | undefined): YMD | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v || '')
  if (!m) return null
  return { y: +m[1], m: +m[2] - 1, d: +m[3] }
}
const pad = (n: number) => String(n).padStart(2, '0')
const fmt = (p: YMD) => `${p.y}-${pad(p.m + 1)}-${pad(p.d)}`
const today = (): YMD => { const t = new Date(); return { y: t.getFullYear(), m: t.getMonth(), d: t.getDate() } }
const toDate = (p: YMD) => new Date(p.y, p.m, p.d)
const fromDate = (d: Date): YMD => ({ y: d.getFullYear(), m: d.getMonth(), d: d.getDate() })
const addDays = (p: YMD, n: number) => fromDate(new Date(p.y, p.m, p.d + n))
const addMonths = (p: YMD, n: number) => {
  const last = new Date(p.y, p.m + n + 1, 0).getDate()
  return fromDate(new Date(p.y, p.m + n, Math.min(p.d, last)))
}
const same = (a: YMD | null, b: YMD | null) => !!a && !!b && a.y === b.y && a.m === b.m && a.d === b.d
const dayDiff = (a: YMD, b: YMD) => Math.round((toDate(a).getTime() - toDate(b).getTime()) / 86400000)

function relative(p: YMD): string {
  const n = dayDiff(p, today())
  if (n === 0) return 'Today'
  if (n === 1) return 'Tomorrow'
  if (n === -1) return 'Yesterday'
  const a = Math.abs(n)
  const span = a < 14 ? `${a} days` : a < 60 ? `${Math.round(a / 7)} weeks` : a < 730 ? `${Math.round(a / 30.4)} months` : `${Math.round(a / 365)} years`
  return n > 0 ? `in ${span}` : `${span} ago`
}
const pretty = (p: YMD) => `${DOW[toDate(p).getDay()]}, ${p.d} ${MONTHS[p.m].slice(0, 3)} ${p.y}`

/** The colour of the nearest form popup, else the page, else the app accent. */
function toneFor(el: HTMLElement | null): string {
  const host = el?.closest('.sheet.toned, .mod-screen') as HTMLElement | null
  const v = host ? getComputedStyle(host).getPropertyValue(host.classList.contains('sheet') ? '--sh' : '--mod').trim() : ''
  return v || getComputedStyle(document.documentElement).getPropertyValue('--poso-600').trim() || '#2549e0'
}

export function DateField({ value, onChange, placeholder = 'Pick a date', className, min, max, id }: {
  value: string | null | undefined; onChange: (v: string) => void
  placeholder?: string; className?: string; min?: string; max?: string; id?: string
}) {
  const sel = parse(value)
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const [tone, setTone] = useState('#2549e0')

  const show = () => { setTone(toneFor(btn.current)); setOpen(true) }

  return (
    <>
      <button type="button" id={id} ref={btn} className={`dp-field input${className ? ' ' + className : ''}${sel ? '' : ' empty'}`}
        aria-haspopup="dialog" aria-expanded={open} onClick={() => (open ? setOpen(false) : show())}>
        <svg className="dp-ic" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <rect x="3" y="5" width="18" height="16" rx="3" /><path d="M3 10h18M8 3v4M16 3v4" />
        </svg>
        <span className="dp-val">{sel ? pretty(sel) : placeholder}</span>
        {sel && <span className="dp-rel">{relative(sel)}</span>}
        {sel && (
          <span className="dp-x" role="button" tabIndex={-1} aria-label="Clear date"
            onClick={(e) => { e.stopPropagation(); onChange('') }}>✕</span>
        )}
      </button>
      {open && <Calendar anchor={btn} tone={tone} value={sel} min={parse(min)} max={parse(max)}
        onPick={(p) => { onChange(p ? fmt(p) : ''); setOpen(false); btn.current?.focus() }}
        onClose={() => { setOpen(false); btn.current?.focus() }} />}
    </>
  )
}

function Calendar({ anchor, tone, value, min, max, onPick, onClose }: {
  anchor: React.RefObject<HTMLButtonElement | null>; tone: string; value: YMD | null
  min: YMD | null; max: YMD | null
  onPick: (p: YMD | null) => void; onClose: () => void
}) {
  const t = today()
  const [focus, setFocus] = useState<YMD>(value || t)
  const [mode, setMode] = useState<'days' | 'months' | 'years'>('days')
  const pop = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<CSSProperties>({ visibility: 'hidden' })
  const phone = typeof window !== 'undefined' && window.innerWidth < 640

  // Place under the field, or above it when there is no room below.
  useLayoutEffect(() => {
    if (phone) { setPos({}); return }
    const place = () => {
      const a = anchor.current?.getBoundingClientRect(); const p = pop.current
      if (!a || !p) return
      const h = p.offsetHeight, w = p.offsetWidth
      const below = window.innerHeight - a.bottom
      const top = below >= h + 12 || a.top < h + 12 ? Math.min(a.bottom + 6, window.innerHeight - h - 8) : a.top - h - 6
      const left = Math.max(8, Math.min(a.left, window.innerWidth - w - 8))
      setPos({ top, left })
    }
    place()
    window.addEventListener('resize', place); window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [anchor, phone, mode])

  // Outside click and Escape close the calendar only, never the form behind it.
  useEffect(() => {
    const down = (e: MouseEvent) => {
      const n = e.target as Node
      if (pop.current?.contains(n) || anchor.current?.contains(n)) return
      onClose()
    }
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); onClose() }
    }
    document.addEventListener('mousedown', down, true)
    document.addEventListener('keydown', key, true)
    return () => { document.removeEventListener('mousedown', down, true); document.removeEventListener('keydown', key, true) }
  }, [anchor, onClose])

  useEffect(() => { pop.current?.querySelector<HTMLElement>('.dp-day.focus, .dp-cell.on')?.focus() }, [focus, mode])

  const blocked = (p: YMD) => (!!min && dayDiff(p, min) < 0) || (!!max && dayDiff(p, max) > 0)

  const cells = useMemo(() => {
    const first = new Date(focus.y, focus.m, 1)
    const start = addDays({ y: focus.y, m: focus.m, d: 1 }, -first.getDay())
    return Array.from({ length: 42 }, (_, i) => addDays(start, i))
  }, [focus.y, focus.m])

  const onKey = (e: RKE) => {
    if (mode !== 'days') return
    const moves: Record<string, () => YMD> = {
      ArrowLeft: () => addDays(focus, -1), ArrowRight: () => addDays(focus, 1),
      ArrowUp: () => addDays(focus, -7), ArrowDown: () => addDays(focus, 7),
      PageUp: () => addMonths(focus, e.shiftKey ? -12 : -1), PageDown: () => addMonths(focus, e.shiftKey ? 12 : 1),
      Home: () => addDays(focus, -toDate(focus).getDay()), End: () => addDays(focus, 6 - toDate(focus).getDay()),
    }
    if (moves[e.key]) { e.preventDefault(); setFocus(moves[e.key]()) }
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (!blocked(focus)) onPick(focus) }
  }

  const shown = value || focus
  const quick: { label: string; p: YMD }[] = [
    { label: 'Today', p: t }, { label: 'Tomorrow', p: addDays(t, 1) },
    { label: 'Next week', p: addDays(t, 7) }, { label: 'Next month', p: addMonths(t, 1) },
  ]
  const yearStart = Math.floor(focus.y / 12) * 12

  const body = (
    <div className={`dp-pop${phone ? ' phone' : ''}`} ref={pop} style={{ ...pos, '--dp': tone } as CSSProperties}
      role="dialog" aria-label="Choose a date" onKeyDown={onKey} onMouseDown={(e) => e.stopPropagation()}>
      <div className="dp-head">
        <span className="dp-year">{value ? relative(value) : 'No date yet'}</span>
        <strong className="dp-big">{value ? pretty(shown) : 'Pick a day'}</strong>
      </div>

      <div className="dp-nav">
        <button type="button" className="dp-arrow" aria-label={mode === 'years' ? 'Earlier years' : mode === 'months' ? 'Previous year' : 'Previous month'}
          onClick={() => setFocus(mode === 'days' ? addMonths(focus, -1) : addMonths(focus, mode === 'months' ? -12 : -144))}>‹</button>
        <button type="button" className="dp-title" onClick={() => setMode(mode === 'days' ? 'months' : mode === 'months' ? 'years' : 'days')}>
          {mode === 'days' ? `${MONTHS[focus.m]} ${focus.y}` : mode === 'months' ? `${focus.y}` : `${yearStart} – ${yearStart + 11}`}
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
        </button>
        <button type="button" className="dp-arrow" aria-label={mode === 'years' ? 'Later years' : mode === 'months' ? 'Next year' : 'Next month'}
          onClick={() => setFocus(mode === 'days' ? addMonths(focus, 1) : addMonths(focus, mode === 'months' ? 12 : 144))}>›</button>
      </div>

      {mode === 'days' && (
        <div className="dp-grid" role="grid">
          {DOW.map((d, i) => <span key={d} className={`dp-dow${i === 0 || i === 6 ? ' we' : ''}`}>{d.slice(0, 2)}</span>)}
          {cells.map((p) => {
            const out = p.m !== focus.m
            const cls = ['dp-day', out && 'out', same(p, t) && 'today', same(p, value) && 'on',
              same(p, focus) && 'focus', (toDate(p).getDay() % 6 === 0) && 'we', blocked(p) && 'off'].filter(Boolean).join(' ')
            return (
              <button type="button" key={fmt(p)} className={cls} tabIndex={same(p, focus) ? 0 : -1}
                disabled={blocked(p)} aria-label={pretty(p)} aria-pressed={same(p, value)}
                onClick={() => onPick(p)}>{p.d}</button>
            )
          })}
        </div>
      )}
      {mode === 'months' && (
        <div className="dp-cells">
          {MONTHS.map((m, i) => (
            <button type="button" key={m} className={`dp-cell${i === focus.m ? ' on' : ''}${i === t.m && focus.y === t.y ? ' now' : ''}`}
              onClick={() => { setFocus(addMonths({ ...focus, d: 1 }, i - focus.m)); setMode('days') }}>{m.slice(0, 3)}</button>
          ))}
        </div>
      )}
      {mode === 'years' && (
        <div className="dp-cells">
          {Array.from({ length: 12 }, (_, i) => yearStart + i).map((y) => (
            <button type="button" key={y} className={`dp-cell${y === focus.y ? ' on' : ''}${y === t.y ? ' now' : ''}`}
              onClick={() => { setFocus(addMonths({ ...focus, d: 1 }, (y - focus.y) * 12)); setMode('months') }}>{y}</button>
          ))}
        </div>
      )}

      <div className="dp-quick">
        {quick.map((q) => (
          <button type="button" key={q.label} className={`dp-chip${same(q.p, value) ? ' on' : ''}`} disabled={blocked(q.p)}
            onClick={() => onPick(q.p)}>{q.label}</button>
        ))}
        {value && <button type="button" className="dp-chip clear" onClick={() => onPick(null)}>Clear</button>}
      </div>
    </div>
  )

  return createPortal(phone ? <div className="dp-scrim" onMouseDown={onClose}>{body}</div> : body, document.body)
}

// ------------------------------------------------------------------ time

/** "18:30" -> { h: 18, m: 30 }; anything else -> null. */
function parseTime(v: string | null | undefined): { h: number; m: number } | null {
  const m = /^(\d{1,2}):(\d{2})/.exec(v || '')
  if (!m) return null
  const h = +m[1], mm = +m[2]
  return h < 24 && mm < 60 ? { h, m: mm } : null
}
const fmtTime = (t: { h: number; m: number }) => `${String(t.h).padStart(2, '0')}:${String(t.m).padStart(2, '0')}`
/** "6:30 pm" — read the way people say it. */
export function prettyTime(t: { h: number; m: number }) {
  const h12 = t.h % 12 === 0 ? 12 : t.h % 12
  return `${h12}:${String(t.m).padStart(2, '0')} ${t.h < 12 ? 'am' : 'pm'}`
}

/** SafeNest's time field: the companion to DateField, in the same style.
 *  The value stays the "HH:MM" (24-hour) string the screens already store. */
export function TimeField({ value, onChange, placeholder = 'Pick a time', className, id }: {
  value: string | null | undefined; onChange: (v: string) => void
  placeholder?: string; className?: string; id?: string
}) {
  const sel = parseTime(value)
  const [open, setOpen] = useState(false)
  const btn = useRef<HTMLButtonElement>(null)
  const [tone, setTone] = useState('#2549e0')
  return (
    <>
      <button type="button" id={id} ref={btn} className={`dp-field input${className ? ' ' + className : ''}${sel ? '' : ' empty'}`}
        aria-haspopup="dialog" aria-expanded={open}
        onClick={() => { if (open) setOpen(false); else { setTone(toneFor(btn.current)); setOpen(true) } }}>
        <svg className="dp-ic" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          <circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" />
        </svg>
        <span className="dp-val">{sel ? prettyTime(sel) : placeholder}</span>
        {sel && (
          <span className="dp-x" role="button" tabIndex={-1} aria-label="Clear time"
            onClick={(e) => { e.stopPropagation(); onChange('') }}>✕</span>
        )}
      </button>
      {open && <TimePanel anchor={btn} tone={tone} value={sel}
        onPick={(t, done) => { onChange(t ? fmtTime(t) : ''); if (done) { setOpen(false); btn.current?.focus() } }}
        onClose={() => { setOpen(false); btn.current?.focus() }} />}
    </>
  )
}

function TimePanel({ anchor, tone, value, onPick, onClose }: {
  anchor: React.RefObject<HTMLButtonElement | null>; tone: string; value: { h: number; m: number } | null
  onPick: (t: { h: number; m: number } | null, done: boolean) => void; onClose: () => void
}) {
  const pop = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState<CSSProperties>({ visibility: 'hidden' })
  const phone = typeof window !== 'undefined' && window.innerWidth < 640
  const cur = value || { h: 9, m: 0 }
  const pm = cur.h >= 12
  const h12 = cur.h % 12 === 0 ? 12 : cur.h % 12

  useLayoutEffect(() => {
    if (phone) { setPos({}); return }
    const place = () => {
      const a = anchor.current?.getBoundingClientRect(); const p = pop.current
      if (!a || !p) return
      const h = p.offsetHeight, w = p.offsetWidth
      const below = window.innerHeight - a.bottom
      const top = below >= h + 12 || a.top < h + 12 ? Math.min(a.bottom + 6, window.innerHeight - h - 8) : a.top - h - 6
      setPos({ top, left: Math.max(8, Math.min(a.left, window.innerWidth - w - 8)) })
    }
    place()
    window.addEventListener('resize', place); window.addEventListener('scroll', place, true)
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true) }
  }, [anchor, phone])

  useEffect(() => {
    const down = (e: MouseEvent) => {
      const n = e.target as Node
      if (pop.current?.contains(n) || anchor.current?.contains(n)) return
      onClose()
    }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopImmediatePropagation(); e.preventDefault(); onClose() } }
    document.addEventListener('mousedown', down, true)
    document.addEventListener('keydown', key, true)
    return () => { document.removeEventListener('mousedown', down, true); document.removeEventListener('keydown', key, true) }
  }, [anchor, onClose])

  const setH = (hh: number) => onPick({ h: (hh % 12) + (pm ? 12 : 0), m: cur.m }, false)
  const setM = (mm: number) => onPick({ h: cur.h, m: mm }, false)
  const setPm = (on: boolean) => onPick({ h: (cur.h % 12) + (on ? 12 : 0), m: cur.m }, false)
  const quick = [{ l: 'Morning', t: { h: 9, m: 0 } }, { l: 'Noon', t: { h: 12, m: 0 } }, { l: 'Evening', t: { h: 18, m: 0 } }, { l: 'Night', t: { h: 21, m: 0 } }]

  const body = (
    <div className={`dp-pop tp-pop${phone ? ' phone' : ''}`} ref={pop} style={{ ...pos, '--dp': tone } as CSSProperties}
      role="dialog" aria-label="Choose a time" onMouseDown={(e) => e.stopPropagation()}>
      <div className="dp-head tp-head">
        <span className="dp-year">{value ? 'Reminder at' : 'No time yet'}</span>
        <strong className="dp-big">{value ? prettyTime(value) : 'Pick a time'}</strong>
        <div className="tp-ampm" role="group" aria-label="AM or PM">
          <button type="button" className={!pm ? 'on' : ''} onClick={() => setPm(false)}>AM</button>
          <button type="button" className={pm ? 'on' : ''} onClick={() => setPm(true)}>PM</button>
        </div>
      </div>
      <div className="tp-lab">Hour</div>
      <div className="tp-grid h">
        {Array.from({ length: 12 }, (_, i) => i + 1).map((hh) => (
          <button type="button" key={hh} className={`dp-cell${value && hh === h12 ? ' on' : ''}`} onClick={() => setH(hh)}>{hh}</button>
        ))}
      </div>
      <div className="tp-lab">Minute</div>
      <div className="tp-grid m">
        {Array.from({ length: 12 }, (_, i) => i * 5).map((mm) => (
          <button type="button" key={mm} className={`dp-cell${value && mm === cur.m ? ' on' : ''}`} onClick={() => setM(mm)}>:{String(mm).padStart(2, '0')}</button>
        ))}
      </div>
      <div className="dp-quick">
        {quick.map((q) => (
          <button type="button" key={q.l} className={`dp-chip${value && value.h === q.t.h && value.m === q.t.m ? ' on' : ''}`}
            onClick={() => onPick(q.t, true)}>{q.l} · {prettyTime(q.t)}</button>
        ))}
        {value && <button type="button" className="dp-chip clear" onClick={() => onPick(null, true)}>Clear</button>}
      </div>
      <div className="tp-foot"><button type="button" className="btn sm" onClick={() => { if (!value) onPick(cur, true); else onClose() }}>Done</button></div>
    </div>
  )
  return createPortal(phone ? <div className="dp-scrim" onMouseDown={onClose}>{body}</div> : body, document.body)
}
