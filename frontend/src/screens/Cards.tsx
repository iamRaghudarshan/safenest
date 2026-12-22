import { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { useResource } from '../useResource'
import { useToast } from '../toast'
import { useAttention } from '../attention'
import { money, fmtDate } from '../format'
import { Sheet, Field, Money } from '../ui'
import { HistoryLink, ModuleScreen } from './Scaffold'
import type { Card, CardPayment, MasterItem } from '../types'
import { useOpenTarget } from '../openTarget'

/** Banks that issue credit cards in India. Same list as the server's
 *  cards.ISSUERS and the phone's kCardIssuers; any other name can be typed. */
const ISSUERS = [
  'HDFC Bank', 'ICICI Bank', 'SBI Card', 'Axis Bank', 'Kotak Mahindra Bank',
  'American Express', 'IndusInd Bank', 'IDFC FIRST Bank', 'Yes Bank', 'RBL Bank',
  'AU Small Finance Bank', 'Federal Bank', 'Standard Chartered', 'HSBC',
  'Bank of Baroda (BOBCARD)', 'Punjab National Bank', 'Canara Bank',
  'Union Bank of India', 'Bank of India', 'Indian Bank', 'Central Bank of India',
  'IDBI Bank', 'Indian Overseas Bank', 'UCO Bank', 'Bank of Maharashtra',
  'Punjab & Sind Bank', 'DBS Bank', 'South Indian Bank', 'Karur Vysya Bank',
  'City Union Bank', 'Karnataka Bank', 'Tamilnad Mercantile Bank', 'Bandhan Bank',
  'Equitas Small Finance Bank', 'Ujjivan Small Finance Bank', 'Jana Small Finance Bank',
  'Utkarsh Small Finance Bank', 'Suryoday Small Finance Bank', 'SBM Bank India',
  'Citibank', 'Dhanlaxmi Bank', 'J&K Bank', 'Saraswat Bank',
]

/** A fixed list with the person's own entries after it (A to Z): only those
 *  it lacks, nothing twice, case ignored. The fixed list keeps its order. */
export function mergeChoices(fixed: string[], own: string[]): string[] {
  const seen = new Set(fixed.map((c) => c.trim().toLowerCase()))
  const extra: string[] = []
  for (const o of own) {
    const t = o.trim()
    if (t && !seen.has(t.toLowerCase())) { seen.add(t.toLowerCase()); extra.push(t) }
  }
  return [...fixed, ...extra.sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()))]
}
const NETWORKS = ['RuPay', 'Visa', 'Mastercard', 'American Express', 'Diners Club']
const MONTHS = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12']

/** A dropdown you can type into: the list narrows as you type, arrow keys
 *  and Enter pick, and a name not in the list can still be used. */
function SearchSelect({ id, value, options, onChange, placeholder }: {
  id: string; value: string; options: string[]; onChange: (v: string) => void; placeholder?: string
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [hi, setHi] = useState(0)
  const needle = q.trim().toLowerCase()
  const list = needle ? options.filter((o) => o.toLowerCase().includes(needle)) : options
  const extra = needle && !options.some((o) => o.toLowerCase() === needle) ? q.trim() : null
  const pick = (v: string) => { onChange(v); setOpen(false); setQ('') }
  return (
    <div className="ss" onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) { setOpen(false); setQ('') } }}>
      <input id={id} className="input ss-in" role="combobox" aria-expanded={open} aria-controls={`${id}-list`} autoComplete="off"
        value={open ? q : value} placeholder={open ? (value || 'Type to search') : (placeholder || 'Select')}
        onFocus={() => { setOpen(true); setHi(0) }}
        onChange={(e) => { setQ(e.target.value); setOpen(true); setHi(0) }}
        onKeyDown={(e) => {
          const n = list.length + (extra ? 1 : 0)
          if (e.key === 'ArrowDown') { e.preventDefault(); setOpen(true); setHi((h) => Math.min(h + 1, n - 1)) }
          else if (e.key === 'ArrowUp') { e.preventDefault(); setHi((h) => Math.max(h - 1, 0)) }
          else if (e.key === 'Enter' && open && n) { e.preventDefault(); pick(hi < list.length ? list[hi] : extra!) }
          else if (e.key === 'Escape') { setOpen(false); setQ('') }
        }} />
      <span className="ss-caret" aria-hidden>▾</span>
      {open && (
        <ul id={`${id}-list`} className="ss-list" role="listbox">
          {list.map((o, i) => (
            <li key={o} role="option" aria-selected={o === value} tabIndex={-1}
              className={`${i === hi ? 'hi' : ''} ${o === value ? 'on' : ''}`}
              onMouseDown={(e) => e.preventDefault()} onClick={() => pick(o)}>{o}</li>
          ))}
          {extra && <li role="option" aria-selected={false} tabIndex={-1} className={hi === list.length ? 'hi' : ''}
            onMouseDown={(e) => e.preventDefault()} onClick={() => pick(extra)}>Use “{extra}”</li>}
          {!list.length && !extra && <li className="ss-none">No bank matches</li>}
        </ul>
      )}
    </div>
  )
}

/** Card colours by position: [gradient, ink]. Two cards never share one
 *  while there are six or fewer. Deep enough everywhere for white text. */
const SKINS: [string, string][] = [
  ['linear-gradient(135deg,#6d28d9,#c026d3)', '#7c3aed'],
  ['linear-gradient(135deg,#1e3a8a,#0284c7)', '#2563eb'],
  ['linear-gradient(135deg,#9f1239,#ea580c)', '#e11d48'],
  ['linear-gradient(135deg,#115e59,#15803d)', '#0d9488'],
  ['linear-gradient(135deg,#78350f,#d97706)', '#c2410c'],
  ['linear-gradient(135deg,#334155,#0f172a)', '#475569'],
]
const skinAt = (i: number): [string, string] => SKINS[((i % SKINS.length) + SKINS.length) % SKINS.length]

const ordinal = (n: number) => {
  const s = ['th', 'st', 'nd', 'rd'], v = n % 100
  return n + (s[(v - 20) % 10] || s[v] || s[0])
}
const MON = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** '2027-01-12' → '12 Jan'. Read as a calendar date, never through UTC. */
const dm = (iso?: string | null) => {
  if (!iso) return '—'
  const [, m, d] = iso.slice(0, 10).split('-').map(Number)
  return `${d} ${MON[m - 1]}`
}
/** '13 Nov – 12 Dec' */
const span = (a?: string | null, b?: string | null) => (a && b ? `${dm(a)} – ${dm(b)}` : '—')
const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? '' : 's'}`

/** The same cycle rules as the server's money.card_cycle, for the form's
 *  live preview before the card is saved. Dates are UTC so days divide evenly. */
function cyclePreview(billDay: number, dueDay: number, now = new Date()) {
  const on = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, Math.min(d, new Date(Date.UTC(y, m + 1, 0)).getUTCDate())))
  const addM = (t: Date, n: number, d: number) => on(t.getUTCFullYear(), t.getUTCMonth() + n, d)
  const days = (a: Date, b: Date) => Math.round((b.getTime() - a.getTime()) / 864e5)
  const plus = (t: Date, n: number) => new Date(t.getTime() + n * 864e5)
  const iso = (t: Date) => t.toISOString().slice(0, 10)
  const dueAfter = (bill: Date) => { const d = on(bill.getUTCFullYear(), bill.getUTCMonth(), dueDay); return d > bill ? d : addM(d, 1, dueDay) }
  const today = new Date(Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()))
  let last = on(today.getUTCFullYear(), today.getUTCMonth(), billDay)
  if (last > today) last = addM(last, -1, billDay)
  const from = plus(addM(last, -1, billDay), 1)
  const due = dueAfter(last)
  const next = addM(last, 1, billDay)
  const nextDue = dueAfter(next)
  return {
    from: iso(from), to: iso(last), cycle: days(from, last) + 1, due: iso(due), grace: days(last, due),
    freeMax: days(plus(last, 1), nextDue), freeMin: days(next, nextDue),
  }
}

const inDays = (n: number) => n < 0 ? `${-n} day${n === -1 ? '' : 's'} late` : n === 0 ? 'Today' : n === 1 ? 'Tomorrow' : `In ${n} days`
const tone = (n: number) => n <= 3 ? 'late' : n <= 10 ? 'warn' : 'ok'

function nextDueISO(day: number): string {
  const t = new Date()
  let y = t.getFullYear(), m = t.getMonth()
  if (day < t.getDate()) { m++; if (m > 11) { m = 0; y++ } }
  const last = new Date(y, m + 1, 0).getDate()
  const d = Math.min(day, last)
  return `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`
}

type UseToday = { id: number; free_days: number; until: string | null; then_id: number | null; then_days: number | null }

/** 'IndusInd easy dinner' → 'IN', 'HDFC Bank' → 'HD'. */
const initials = (bank: string) => (bank.replace(/[^A-Za-z0-9]/g, '').slice(0, 2) || 'CC').toUpperCase()

/** Three tiles: which card to spend on, which bill to pay next, and the month so far. */
function Summary({ items, best, onOpen }: { items: Card[]; best: UseToday | null; onOpen: (c: Card) => void }) {
  const win = items.find((c) => c.id === best?.id)
  const then = items.find((c) => c.id === best?.then_id)
  const due = items.filter((c) => !c.paid).sort((a, b) => (a.days_left ?? 0) - (b.days_left ?? 0))
  const next = due[0]
  const paid = items.length - due.length
  return (
    <div className="cd-sum">
      {win ? (
        <div onClick={() => onOpen(win)}>
          <small>Use today</small>
          <b>{win.bank}</b>
          <span><strong>{win.free_days} free days</strong> · bill {dm(win.today_bill)}, pay by {dm(win.today_due)}
            {then && best?.until ? ` · from ${dm(best.until)} ${then.bank} gives ${best.then_days}` : ''}</span>
        </div>
      ) : <div><small>Use today</small><b>—</b><span>Add a bill date to see free days</span></div>}
      {next ? (
        <div className="o" onClick={() => onOpen(next)}>
          <small>Pay next</small>
          <b>{next.bank} by {dm(next.pay_by)}</b>
          <span><strong>{inDays(next.days_left ?? 0)}</strong>{next.last_bill ? ` · for the ${dm(next.last_bill)} bill` : ''}</span>
        </div>
      ) : <div className="o"><small>Pay next</small><b>Nothing due</b><span>Every bill is paid</span></div>}
      <div className="g">
        <small>This month</small>
        <b>{paid} of {items.length} bill{items.length === 1 ? '' : 's'} paid</b>
        <span>{due[1] ? `Then ${due[1].bank} by ${dm(due[1].pay_by)}, ${inDays(due[1].days_left ?? 0).toLowerCase()}` : due.length ? 'Last one left' : 'All done'}</span>
      </div>
    </div>
  )
}

/** One row per card, every value in its own column (design approved 16 Dec 2026). */
type Row = { c: Card; k: number }

function CardTable({ groups, bestId, onOpen, onPay, grouped, onGroup }: {
  groups: Group[]; bestId?: number; onOpen: (c: Card) => void; onPay: (id: number) => void; grouped: boolean; onGroup: (v: boolean) => void
}) {
  let no = 0
  return (
    <div className="cd-tbl">
      <table>
        <thead>
          <tr>
            <th rowSpan={2} className="sep">S.No</th>
            <th rowSpan={2} className="c sep">Card</th>
            <th rowSpan={2} className="c sep cd-bank-h">
              <button type="button" aria-pressed={grouped} title={grouped ? 'Show as one list' : 'Group the cards by bank'}
                onClick={() => onGroup(!grouped)}>Bank <span>{grouped ? '✓ Grouped' : 'Group'}</span></button>
            </th>
            <th colSpan={2} className="g sep">Every month</th>
            <th colSpan={4} className="g sep">Current bill</th>
            <th colSpan={3} className="g sep">If you spend today</th>
            <th rowSpan={2}>Action</th>
          </tr>
          <tr>
            <th>Bill day</th><th className="sep">Due day</th>
            <th>Statement</th><th>Bill period</th><th>Pay by</th><th className="sep">Days left</th>
            <th>Till bill</th><th>To pay</th><th className="sep">Free days</th>
          </tr>
        </thead>
        {groups.map((g, gi) => (
        <tbody key={g.name || 'all'}>
          {g.name && (
            <tr className="cd-grp-row"><td colSpan={13}><GroupHead name={g.name} rows={g.rows} i={gi} /></td></tr>
          )}
          {g.rows.map(({ c, k }) => {
            const [, ink] = skinAt(k)
            const paid = !!c.paid
            const left = c.days_left ?? 0
            no += 1
            return (
              <tr key={c.id} style={{ ['--kc' as string]: ink }} onClick={() => onOpen(c)}>
                <td className="sep cd-no">{no}</td>
                <td className="c sep">
                  <div className="cd-who">
                    <span className="cd-av">{initials(c.bank || '')}</span>
                    <div>
                      <b>{c.bank || 'Card'}{c.id === bestId && <span className="cd-best">BEST TODAY</span>}</b>
                      <small>{[c.network, c.last4 ? `•• ${c.last4}` : 'No number'].filter(Boolean).join(' · ')}{c.credit_limit ? ` · limit ${money(c.credit_limit)}` : ''}{c.estimated ? ' · bill day estimated' : ''}</small>
                      {c.expiry && <small className={c.expired || c.expires_soon ? 'cd-exp-warn' : ''}>{c.expired ? `Expired ${c.expiry}` : `Valid thru ${c.expiry}`}{c.expires_soon ? ' · renew soon' : ''}</small>}
                    </div>
                  </div>
                </td>
                <td className="c sep cd-bank">{c.issuer_bank || <span className="cd-faint">Not set</span>}</td>
                <td>{c.bill_day ? ordinal(c.bill_day) : '—'}</td>
                <td className="sep">{ordinal(c.due_day)}</td>
                <td>{dm(c.last_bill)}{c.edited ? <small>dates changed</small> : null}</td>
                <td className="cd-per">{span(c.period_from, c.period_to)}{c.cycle_days ? <small>{c.cycle_days} days</small> : null}</td>
                <td><b>{paid ? '—' : dm(c.pay_by)}</b>{!paid && c.grace_days ? <small className="cd-sm">{c.grace_days} days after</small> : null}</td>
                <td className="sep">{paid ? <span className="cd-paid">✓ Paid</span> : <span className={`cd-dl ${tone(left)}`}>{left < 0 ? `${-left} late` : left}</span>}</td>
                <td>{c.to_bill}</td>
                <td>{c.to_pay}</td>
                <td className="sep"><span className="cd-free">{c.free_days}</span></td>
                <td>{paid
                  ? <span className="cd-note" style={{ margin: 0 }}>Next bill {dm(c.next_bill)}</span>
                  : <button className="cd-mk" onClick={(e) => { e.stopPropagation(); onPay(c.id) }}>Mark paid</button>}</td>
              </tr>
            )
          })}
        </tbody>
        ))}
      </table>
    </div>
  )
}

/** The same facts as the table, each card drawn as a card. */
function CardGrid({ groups, bestId, onOpen, onPay }: { groups: Group[]; bestId?: number; onOpen: (c: Card) => void; onPay: (id: number) => void }) {
  let no = 0
  return (
    <div className="cd-groups">
    {groups.map((g, gi) => (
    <section key={g.name || 'all'}>
    {g.name && <h3 className="cd-grp-h"><GroupHead name={g.name} rows={g.rows} i={gi} /></h3>}
    <div className="cd-grid">
      {g.rows.map(({ c, k }) => {
        const i = no++
        const [bg, ink] = skinAt(k)
        const paid = !!c.paid
        const left = c.days_left ?? 0
        return (
          <div key={c.id} className="cd-tile" style={{ ['--kc' as string]: ink }} onClick={() => onOpen(c)}>
            <div className="cd-face" style={{ background: bg }}>
              <div className="r1">
                <span className="no">{i + 1}</span>
                <b>{c.bank || 'Card'}</b>
                {c.id === bestId && <span className="bt">BEST TODAY</span>}
                <span className={`due ${paid ? 'ok' : tone(left)}`}>{paid ? '✓ Paid' : left < 0 ? `${-left} days late` : `Due in ${left} day${left === 1 ? '' : 's'}`}</span>
              </div>
              <span className="chip" />
              <div className="r3">
                <span className="num">•••• {c.last4 || '····'}
                  {(c.issuer_bank || c.expiry) && <small className="iss">{[c.issuer_bank, c.expiry ? `${c.expired ? 'Expired' : 'Thru'} ${c.expiry}` : null].filter(Boolean).join(' · ')}</small>}</span>
                <span className="dd">{c.network && <b className="net">{c.network}</b>}Bill {c.bill_day ? ordinal(c.bill_day) : '—'}<br />Due {ordinal(c.due_day)}</span>
              </div>
            </div>
            <div className="cd-period">
              <span>Statement <b>{dm(c.last_bill)}</b></span>
              <span>Period <b>{span(c.period_from, c.period_to)}</b>{c.cycle_days ? ` · ${c.cycle_days} days` : ''}</span>
              <span>Due <b>{dm(c.pay_by)}</b>{c.grace_days ? ` · ${c.grace_days} days after statement` : ''}</span>
            </div>
            <div className="cd-eq3">
              <span><b>{c.to_bill}</b> till bill</span><i>+</i>
              <span><b>{c.to_pay}</b> to pay</span><i>=</i>
              <span className="s"><b>{c.free_days}</b> free days</span>
            </div>
            <div className="cd-payrow">
              <span>{paid ? <>Next bill <b>{dm(c.next_bill)}</b></> : <>Pay by <b>{dm(c.pay_by)}</b>{c.last_bill ? ` · ${dm(c.last_bill)} bill` : ''}</>}</span>
              {!paid && <button className="cd-mk solid" onClick={(e) => { e.stopPropagation(); onPay(c.id) }}>Mark paid</button>}
            </div>
          </div>
        )
      })}
    </div>
    </section>
    ))}
    </div>
  )
}

type CardView = 'table' | 'cards'
const VIEW_KEY = 'cards.view'
type CardOrder = 'due' | 'free'
const ORDER_KEY = 'cards.order'

/** Due soonest: unpaid bills by days left, paid ones last. Most free days:
 *  the best card to spend on today first. A card keeps its colour (k, its
 *  place in the list) whichever way it is sorted. */
function orderCards(items: Card[], order: CardOrder): Row[] {
  const rows = items.map((c, k) => ({ c, k }))
  if (order === 'free') return rows.sort((a, b) => (b.c.free_days ?? -1) - (a.c.free_days ?? -1) || a.k - b.k)
  const key = (c: Card) => (c.paid ? 1e6 : 0) + (c.days_left ?? 0)
  return rows.sort((a, b) => key(a.c) - key(b.c) || a.k - b.k)
}

/** Filters (17 Dec 2026): search, the bill's state, validity, bank and card
 *  type, and a group-by-bank switch. Every filter narrows the list; none of
 *  them changes the summary above it, which is always about every card. */
type BillF = '' | 'overdue' | 'week' | 'unpaid' | 'paid'
type ExpF = '' | 'soon' | 'expired' | 'valid' | 'none'
type Filters = { q: string; bill: BillF; exp: ExpF; bank: string; net: string }
const NO_FILTERS: Filters = { q: '', bill: '', exp: '', bank: '', net: '' }
const NO_BANK = 'Bank not set'
const NO_NET = 'Type not set'
const GROUP_KEY = 'cards.group'

const bankOf = (c: Card) => c.issuer_bank || NO_BANK
const netOf = (c: Card) => c.network || NO_NET

const BILL_TESTS: Record<Exclude<BillF, ''>, (c: Card) => boolean> = {
  overdue: (c) => !c.paid && (c.days_left ?? 0) < 0,
  week: (c) => !c.paid && (c.days_left ?? 99) >= 0 && (c.days_left ?? 99) <= 7,
  unpaid: (c) => !c.paid,
  paid: (c) => !!c.paid,
}
const EXP_TESTS: Record<Exclude<ExpF, ''>, (c: Card) => boolean> = {
  soon: (c) => !!c.expires_soon && !c.expired,
  expired: (c) => !!c.expired,
  valid: (c) => !!c.expiry && !c.expired,
  none: (c) => !c.expiry,
}

/** Every word typed must appear somewhere in the card's name, bank, type,
 *  last four digits or validity, so "hdfc 7103" finds one card. */
function matchesSearch(c: Card, q: string): boolean {
  const hay = [c.bank, c.issuer_bank, c.network, c.last4, c.expiry].filter(Boolean).join(' ').toLowerCase()
  return q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => hay.includes(w))
}

function filterRows(rows: Row[], f: Filters): Row[] {
  return rows.filter(({ c }) =>
    (!f.q.trim() || matchesSearch(c, f.q))
    && (!f.bill || BILL_TESTS[f.bill](c))
    && (!f.exp || EXP_TESTS[f.exp](c))
    && (!f.bank || bankOf(c) === f.bank)
    && (!f.net || netOf(c) === f.net))
}

type Group = { name?: string; rows: Row[] }

/** Banks A to Z, cards without one last; inside a bank the chosen order. */
function groupRows(rows: Row[], byBank: boolean): Group[] {
  if (!byBank) return [{ rows }]
  const map = new Map<string, Row[]>()
  for (const r of rows) {
    const b = bankOf(r.c)
    map.set(b, [...(map.get(b) || []), r])
  }
  return [...map.entries()]
    .sort(([a], [b]) => (a === NO_BANK ? 1 : 0) - (b === NO_BANK ? 1 : 0) || a.localeCompare(b))
    .map(([name, rs]) => ({ name, rows: rs }))
}

/** Each bank heading takes the next colour in turn, so two banks side by
 *  side never share one (a colour picked from the name could). */
const GROUP_TONES = ['#2563eb', '#db2777', '#0d9488', '#7c3aed', '#ea580c', '#16a34a', '#0284c7', '#ca8a04', '#4f46e5', '#dc2626']
const groupTone = (name: string, i: number) => name === NO_BANK ? '#64748b' : GROUP_TONES[i % GROUP_TONES.length]

/** The heading over one bank's cards: its badge and name in the bank's
 *  colour, then chips for how many cards, the combined limit, and what is
 *  still to pay (amber) or "All paid" (green). */
function GroupHead({ name, rows, i }: { name: string; rows: Row[]; i: number }) {
  const limit = rows.reduce((a, { c }) => a + Number(c.credit_limit || 0), 0)
  const due = rows.filter(({ c }) => !c.paid).length
  return (
    <div className="cd-grp" style={{ ['--gc' as string]: groupTone(name, i) }}>
      <span className="cd-grp-av" aria-hidden="true">{name === NO_BANK ? '?' : initials(name)}</span>
      <b>{name}</b>
      <span className="cd-grp-chips">
        <span className="cd-chip">{rows.length} card{rows.length === 1 ? '' : 's'}</span>
        {limit > 0 && <span className="cd-chip">{money(limit, true)} limit</span>}
        <span className={`cd-chip ${due ? 'due' : 'ok'}`}>{due ? `${due} to pay` : 'All paid'}</span>
      </span>
    </div>
  )
}

function count<T>(items: Card[], key: (c: Card) => T): Map<T, number> {
  const m = new Map<T, number>()
  for (const c of items) m.set(key(c), (m.get(key(c)) || 0) + 1)
  return m
}

type Opt = { v: string; label: string; n: number; warn?: boolean }

/** One filter in the Filters panel: its label with a colour dot, and a
 *  dropdown under it (design "Filters button with dropdowns", 17 Dec 2026).
 *  A filter that is set fills with its colour. */
function Pick({ id, label, tone, opts, value, onPick, counts = true, search }: {
  id: string; label: string; tone: string; opts: Opt[]; value: string; onPick: (v: string) => void; counts?: boolean; search?: string
}) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  useEffect(() => { if (!open) setQ('') }, [open])
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const list = opts.filter((o) => !o.v || words.every((w) => o.label.toLowerCase().includes(w)))
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) } }
    document.addEventListener('mousedown', out)
    document.addEventListener('keydown', esc, true)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc, true) }
  }, [open])
  const cur = opts.find((o) => o.v === value) || opts[0]
  const on = counts && value !== ''
  return (
    <div className={`cdf-fld${on ? ' on' : ''}${open ? ' open' : ''}`} style={{ ['--tone' as string]: tone }} ref={box}>
      <span className="cdf-lab" id={`${id}-l`}><i aria-hidden="true" />{label}</span>
      <button id={id} type="button" className="cdf-sel" aria-haspopup="listbox" aria-expanded={open} aria-labelledby={`${id}-l ${id}`}
        onClick={() => setOpen(!open)}>
        <span>{cur.label}</span>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
      </button>
      {open && (
        <div className="cdf-list" role="listbox" aria-labelledby={`${id}-l`}>
          {search && (
            <label className="cdf-find">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
              <input id={`${id}-q`} type="search" autoFocus placeholder={search} aria-label={search} value={q} onChange={(e) => setQ(e.target.value)} />
            </label>
          )}
          {search && list.length === 1 && <p className="cdf-none">No bank matches “{q}”</p>}
          {list.map((o) => {
            const off = counts && !!o.v && !o.n && value !== o.v
            return (
              <button key={o.v || 'all'} id={`${id}-${o.v || 'all'}`} type="button" role="option" aria-selected={value === o.v} disabled={off}
                className={`${value === o.v ? 'on' : ''}${o.warn && o.n ? ' warn' : ''}`}
                onClick={() => { onPick(o.v); setOpen(false) }}>
                <b aria-hidden="true">{value === o.v ? '✓' : ''}</b><span>{o.label}</span>{counts && <em>{o.n}</em>}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

const FilterIcon = () => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
    <path d="M4 6h16M7 12h10M10 18h4" />
  </svg>
)

const BILL_LABEL: Record<Exclude<BillF, ''>, string> = { overdue: 'Overdue', week: 'Due in 7 days', unpaid: 'Not paid', paid: 'Paid' }
const EXP_LABEL: Record<Exclude<ExpF, ''>, string> = { soon: 'Expiring in 60 days', expired: 'Expired', valid: 'Valid', none: 'Validity not entered' }

/** Search, and ONE Filters button whose panel holds every filter, the group
 *  switch and Reset. What is set shows as removable chips under the bar. */
function FilterBar({ items, f, set, group, setGroup, shown, order, setOrder }: {
  items: Card[]; f: Filters; set: (f: Filters) => void; group: boolean; setGroup: (v: boolean) => void; shown: number
  order: CardOrder; setOrder: (v: CardOrder) => void
}) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', out)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc) }
  }, [open])

  const sorted = (m: Map<string, number>, last: string) =>
    [...m.entries()].sort(([a], [b]) => (a === last ? 1 : 0) - (b === last ? 1 : 0) || a.localeCompare(b))
  const n = (t: (c: Card) => boolean) => items.filter(t).length
  const all = (label: string): Opt => ({ v: '', label, n: items.length })
  const billOpts: Opt[] = [all('All'), ...(Object.keys(BILL_LABEL) as Exclude<BillF, ''>[]).map((k) => ({ v: k, label: BILL_LABEL[k], n: n(BILL_TESTS[k]), warn: k === 'overdue' }))]
  const bankOpts: Opt[] = [all('All banks'), ...sorted(count(items, bankOf), NO_BANK).map(([b, c]) => ({ v: b, label: b, n: c }))]
  const netOpts: Opt[] = [all('All types'), ...sorted(count(items, netOf), NO_NET).map(([b, c]) => ({ v: b, label: b, n: c }))]
  const expOpts: Opt[] = [all('Any'), ...(Object.keys(EXP_LABEL) as Exclude<ExpF, ''>[]).map((k) => ({ v: k, label: k === 'none' ? 'Not entered' : EXP_LABEL[k], n: n(EXP_TESTS[k]), warn: k === 'expired' || k === 'soon' }))]

  const tags: [string, () => void][] = [
    ...(f.bill ? [[BILL_LABEL[f.bill], () => set({ ...f, bill: '' })] as [string, () => void]] : []),
    ...(f.bank ? [[f.bank, () => set({ ...f, bank: '' })] as [string, () => void]] : []),
    ...(f.net ? [[f.net, () => set({ ...f, net: '' })] as [string, () => void]] : []),
    ...(f.exp ? [[EXP_LABEL[f.exp], () => set({ ...f, exp: '' })] as [string, () => void]] : []),
  ]
  const picked = tags.length
  const searching = f.q.trim() !== ''
  const reset = () => set({ ...NO_FILTERS, q: f.q })

  return (
    <div className="cdf">
      <div className="cdf-bar" ref={box}>
        <label className="cdf-q">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
          <input id="cd-q" type="search" placeholder="Search name, bank or last 4 digits" aria-label="Search cards"
            value={f.q} onChange={(e) => set({ ...f, q: e.target.value })} />
        </label>
        <button id="cd-filters" type="button" className={`cdf-btn${picked || group ? ' on' : ''}`} aria-expanded={open} aria-haspopup="dialog"
          onClick={() => setOpen(!open)}>
          <FilterIcon /> Filters{picked ? <b>{picked}</b> : null}
        </button>
        {open && (
          <div className="cdf-pop" role="dialog" aria-label="Filter cards">
            <div className="cdf-head">
              <strong>Filter cards</strong>
              <button id="cd-reset" type="button" disabled={!picked && !group} onClick={() => { reset(); setGroup(false) }}>Reset all</button>
            </div>
            <Pick id="cd-order" label="Sort by" tone="#2563eb" counts={false} value={order} onPick={(v) => setOrder(v as CardOrder)}
              opts={[{ v: 'due', label: 'Due soonest', n: 0 }, { v: 'free', label: 'Most free days', n: 0 }]} />
            <Pick id="cd-bill" label="Bill" tone="#dc2626" opts={billOpts} value={f.bill} onPick={(v) => set({ ...f, bill: v as BillF })} />
            <Pick id="cd-bank" label="Bank" tone="#4f46e5" search="Search bank" opts={bankOpts} value={f.bank} onPick={(v) => set({ ...f, bank: v })} />
            <Pick id="cd-net" label="Card type" tone="#0d9488" opts={netOpts} value={f.net} onPick={(v) => set({ ...f, net: v })} />
            <Pick id="cd-exp" label="Valid thru" tone="#9333ea" opts={expOpts} value={f.exp} onPick={(v) => set({ ...f, exp: v as ExpF })} />
            <label className="cdf-sw">
              <span><b>Group by bank</b><small>Each bank's cards under its own heading</small></span>
              <input id="cd-group" type="checkbox" role="switch" checked={group} onChange={(e) => setGroup(e.target.checked)} />
            </label>
            <div className="cdf-foot">
              <span>{shown} of {items.length} card{items.length === 1 ? '' : 's'}</span>
              <button type="button" className="cdf-done" onClick={() => setOpen(false)}>Show {shown} card{shown === 1 ? '' : 's'}</button>
            </div>
          </div>
        )}
      </div>
      {(picked > 0 || searching) && (
        <div className="cdf-tags">
          <span className="cdf-n">Showing {shown} of {items.length}</span>
          {tags.map(([t, off]) => (
            <button key={t} type="button" className="cdf-tag" aria-label={`Remove ${t}`} onClick={off}>{t}<span aria-hidden="true">×</span></button>
          ))}
          <button type="button" className="cdf-clear" onClick={() => set(NO_FILTERS)}>Reset all</button>
        </div>
      )}
    </div>
  )
}

export default function Cards() {
  const [view, setViewState] = useState<CardView>(() => (localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'table'))
  const setView = (v: CardView) => { setViewState(v); localStorage.setItem(VIEW_KEY, v) }
  const [order, setOrderState] = useState<CardOrder>(() => (localStorage.getItem(ORDER_KEY) === 'free' ? 'free' : 'due'))
  const setOrder = (v: CardOrder) => { setOrderState(v); localStorage.setItem(ORDER_KEY, v) }
  const [filters, setFilters] = useState<Filters>(NO_FILTERS)
  const [group, setGroupState] = useState(() => localStorage.getItem(GROUP_KEY) === '1')
  const setGroup = (v: boolean) => { setGroupState(v); localStorage.setItem(GROUP_KEY, v ? '1' : '0') }
  const { items, loading, refresh, create, update, remove, error } = useResource<Card>('/api/cards')
  const toast = useToast()
  const { refresh: refreshAttn } = useAttention()
  const [edit, setEdit] = useState<Card | null | 'new'>(null)
  const [best, setBest] = useState<UseToday | null>(null)
  useOpenTarget('cards', items, loading, setEdit)
  const reload = () => { refresh(); refreshAttn() }

  useEffect(() => {
    let live = true
    api<{ use_today?: UseToday | null }>('/api/cards/overview')
      .then((r) => { if (live) setBest(r.use_today || null) }).catch(() => { /* the table still shows */ })
    return () => { live = false }
  }, [items])

  async function save(body: Partial<Card>) {
    if (edit === 'new') { await create(body); toast('Card added · bill reminders on') }
    else if (edit) { await update(edit.id, body); toast('Card updated') }
    refreshAttn(); setEdit(null)
  }
  async function del(id: number) { await remove(id); refreshAttn(); toast('Card removed'); setEdit(null) }
  async function pay(id: number) { await api(`/api/cards/${id}/pay`, { method: 'POST', body: {} }); reload(); toast('Marked paid ✓') }

  const shown = filterRows(orderCards(items, order), filters)
  const groups = groupRows(shown, group)
  const limit = items.reduce((a, c) => a + Number(c.credit_limit || 0), 0)
  const toPay = items.filter((c) => !c.paid).length
  const sub = items.length
    ? `${items.length} card${items.length === 1 ? '' : 's'}${limit ? ` · ${money(limit, true)} total limit` : ''} · ${toPay ? `${toPay} bill${toPay === 1 ? '' : 's'} to pay` : 'All paid'}`
    : 'Bill dates, due dates and free days'

  return (
    <ModuleScreen mod="cards" sub={sub}
      before={items.length ? <Summary items={items} best={best} onOpen={setEdit} /> : null}
      loading={loading} empty={items.length === 0} onAdd={() => setEdit('new')} error={error} onRetry={reload} onRefresh={refresh}>
      {items.length > 0 && (
        <div className="cd-bar">
          <FilterBar items={items} f={filters} set={setFilters} group={group} setGroup={setGroup} shown={shown.length} order={order} setOrder={setOrder} />
          <div className="cd-seg" role="group" aria-label="View">
            <button type="button" className={view === 'table' ? 'on' : ''} aria-pressed={view === 'table'} onClick={() => setView('table')}>Table</button>
            <button type="button" className={view === 'cards' ? 'on' : ''} aria-pressed={view === 'cards'} onClick={() => setView('cards')}>Cards</button>
          </div>
        </div>
      )}
      {items.length > 0 && shown.length === 0 && (
        <div className="cd-none">No cards match. <button type="button" onClick={() => setFilters(NO_FILTERS)}>Reset all</button></div>
      )}
      {shown.length > 0 && (view === 'table'
        ? <CardTable groups={groups} bestId={best?.id} onOpen={setEdit} onPay={pay} grouped={group} onGroup={setGroup} />
        : <CardGrid groups={groups} bestId={best?.id} onOpen={setEdit} onPay={pay} />)}
      {shown.length > 0 && <p className="cd-note">Click a {view === 'table' ? 'row' : 'card'} to edit it or see its payment history.</p>}
      {edit && <CardForm initial={edit === 'new' ? null : edit} onSave={save} onDelete={del} onChanged={reload} onClose={() => setEdit(null)} />}
    </ModuleScreen>
  )
}

/** Days 1–31 as a small month grid: every day visible at once, no sideways
 *  scrolling to reach the 20s on a computer. */
function DayGrid({ value, onPick, label }: { value?: number; onPick: (d: number) => void; label: string }) {
  return (
    <div className="cd-days" role="group" aria-label={label}>
      {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
        <button key={d} type="button" className={value === d ? 'on' : ''} aria-pressed={value === d}
          onClick={() => onPick(d)}>{d}</button>
      ))}
    </div>
  )
}

function CardForm({ initial, onSave, onDelete, onChanged, onClose }: {
  initial: Card | null; onSave: (b: Partial<Card>) => void; onDelete: (id: number) => void; onChanged: () => void; onClose: () => void
}) {
  const toast = useToast()
  const [bank, setBank] = useState(initial?.bank || '')
  // Bank picked from the list (typed names allowed), card type, valid thru.
  const [issuer, setIssuer] = useState(initial?.issuer_bank || '')
  // The fixed list plus the person's own Banks list from Masters, after it
  // (18 Dec 2026: "Slice is added in master but not in the bank list").
  const [ownBanks, setOwnBanks] = useState<string[]>([])
  useEffect(() => {
    api<{ items: MasterItem[] }>('/api/masters?type=bank&active=1')
      .then((d) => setOwnBanks(d.items.map((m) => m.label)))
      .catch(() => { /* the fixed list still offers the usual banks */ })
  }, [])
  const issuers = mergeChoices(ISSUERS, ownBanks)
  const [network, setNetwork] = useState(initial?.network || '')
  const [expM, setExpM] = useState(initial?.expiry_month ? String(initial.expiry_month).padStart(2, '0') : '')
  const [expY, setExpY] = useState(initial?.expiry_year ? String(initial.expiry_year) : '')
  const thisYear = new Date().getFullYear()
  // Cards run about five years; ten ahead covers any. A year already on the
  // card stays offered even if it has passed, so an expired card still edits.
  const years = Array.from(new Set([...(initial?.expiry_year ? [initial.expiry_year] : []),
    ...Array.from({ length: 11 }, (_, i) => thisYear + i)])).sort().map(String)
  const expiryNote = (() => {
    if (!expM || !expY) return (expM || expY) ? { warn: true, text: 'Pick both the month and the year.' } : null
    const now = new Date()
    const end = new Date(Number(expY), Number(expM), 0)        // last day of that month
    const left = Math.floor((end.getTime() - new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()) / 864e5)
    if (left < 0) return { warn: true, text: 'This card has expired. Ask the bank for the renewed card.' }
    if (left <= 60) return { warn: true, text: `Expires in ${left} days. The bank usually sends a new card before then.` }
    return null
  })()
  const [last4, setLast4] = useState(initial?.last4 || '')
  const [limit, setLimit] = useState<string>(initial?.credit_limit != null ? String(initial.credit_limit) : '')
  // Two different days: the statement (bill) is made on one, and must be
  // paid by the other, about twenty days later. An estimated bill day is not
  // offered as if the person had entered it.
  const [day, setDay] = useState<number | undefined>(initial?.due_day || initial?.billing_day || undefined)
  const [billDay, setBillDay] = useState<number | undefined>(initial && !initial.estimated ? initial.bill_day || undefined : undefined)
  const [billAmt, setBillAmt] = useState<string>(initial?.statement_amount ? String(initial.statement_amount) : '')
  // The bill's four dates, on add and edit alike: worked out from the two
  // days as soon as both are picked, and following them while automatic.
  // Changing any date makes them this bill's own; "Use automatic dates"
  // puts them back.
  const autoDates = (b?: number, d?: number) => {
    if (!b || !d || b === d) return { last_bill: '', period_from: '', period_to: '', pay_by: '' }
    const p = cyclePreview(b, d)
    return { last_bill: p.to, period_from: p.from, period_to: p.to, pay_by: p.due }
  }
  const [dates, setDates] = useState(() => initial?.period_from
    ? { last_bill: initial.last_bill || '', period_from: initial.period_from || '', period_to: initial.period_to || '', pay_by: initial.pay_by || '' }
    : autoDates(initial && !initial.estimated ? initial.bill_day ?? undefined : undefined, initial?.due_day))
  const [auto, setAuto] = useState(!initial?.edited)
  function pickBill(b: number) { setBillDay(b); if (auto) setDates(autoDates(b, day)) }
  function pickDue(d: number) { setDay(d); if (auto) setDates(autoDates(billDay, d)) }
  function setDate(k: keyof typeof dates, v: string) { setDates({ ...dates, [k]: v }); setAuto(false) }
  const [history, setHistory] = useState<CardPayment[] | null>(null)

  const loadHistory = () => {
    if (!initial) return
    api<{ items: CardPayment[] }>(`/api/cards/${initial.id}/payments`).then((d) => setHistory(d.items)).catch(() => setHistory([]))
  }
  useEffect(() => { loadHistory() }, [initial?.id]) // eslint-disable-line react-hooks/exhaustive-deps

  async function unpay(period: string) {
    await api(`/api/cards/${initial!.id}/unpay`, { method: 'POST', body: { period } })
    loadHistory(); onChanged(); toast('Payment undone')
  }

  const valid = bank.trim() && day && billDay && !(expM && !expY) && !(expY && !expM)
  function submit() {
    if (!day) return
    // Empty money boxes are sent as empty on an edit, so clearing a limit
    // clears it (they used to be left out, and the old value stayed).
    const amt = (v: string) => (v.trim() === '' ? (initial ? '' : undefined) : Number(v))
    onSave({
      bank: bank.trim(), last4, credit_limit: amt(limit) as number, billing_day: billDay, due_date: nextDueISO(day), statement_amount: amt(billAmt) as number,
      issuer_bank: issuer.trim(), network, expiry_month: expM ? Number(expM) : '', expiry_year: expY ? Number(expY) : '',
      ...(showDates ? { ...dates, cycle_auto: auto ? 1 : 0 } : {}),
    } as Partial<Card>)
  }
  function resetToAutomatic() { setDates(autoDates(billDay, day)); setAuto(true) }
  const showDates = !!(billDay && day && billDay !== day)
  const days = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5)
  const allSet = !!(dates.period_from && dates.period_to && dates.last_bill && dates.pay_by)
  const dateErr = !showDates ? null
    : !allSet ? 'Fill in all four bill dates, or use automatic dates.'
      : !(dates.period_from <= dates.period_to && dates.period_to <= dates.last_bill && dates.last_bill < dates.pay_by)
        ? 'Dates must run: period from, period to, statement date, then due date.' : null
  const grace = allSet ? days(dates.last_bill, dates.pay_by) : null
  const periodDays = allSet ? days(dates.period_from, dates.period_to) + 1 : null
  const free = showDates ? cyclePreview(billDay!, day!) : null

  return (
    <Sheet title={initial ? 'Edit card' : 'Add credit card'} onClose={onClose}>
      <Field label="Card name">
        <input id="cd-name" className="input" value={bank} onChange={(e) => setBank(e.target.value)} placeholder="HDFC Swiggy" />
      </Field>
      <div className="row2">
        <Field label="Bank">
          <SearchSelect id="cd-issuer" value={issuer} options={issuers} onChange={setIssuer} placeholder="Select bank" />
        </Field>
        <Field label="Valid thru">
          <div className="cd-exp">
            <select id="cd-exp-m" className="input" value={expM} onChange={(e) => setExpM(e.target.value)} aria-label="Valid thru month">
              <option value="">MM</option>
              {MONTHS.map((m) => <option key={m} value={m}>{m}</option>)}
            </select>
            <span>/</span>
            <select id="cd-exp-y" className="input" value={expY} onChange={(e) => setExpY(e.target.value)} aria-label="Valid thru year">
              <option value="">YYYY</option>
              {years.map((y) => <option key={y} value={y}>{y}</option>)}
            </select>
          </div>
        </Field>
      </div>
      {expiryNote && <p className={`form-hint ${expiryNote.warn ? 'warn' : ''}`} style={{ marginTop: -6 }}>{expiryNote.text}</p>}
      <Field label="Card type">
        <div className="chips" role="group" aria-label="Card type">
          {NETWORKS.map((n) => (
            <button key={n} type="button" className={`chip ${network === n ? 'on' : ''}`} aria-pressed={network === n}
              onClick={() => setNetwork(network === n ? '' : n)}>{n}</button>
          ))}
        </div>
      </Field>

      <div className="row2">
        <Field label="Last 4 digits">
          <input className="input" inputMode="numeric" maxLength={4} value={last4}
            onChange={(e) => setLast4(e.target.value.replace(/\D/g, ''))} placeholder="4321" />
        </Field>
        <Field label="Credit limit"><Money value={limit} onChange={setLimit} /></Field>
      </div>

      <Field label={billDay ? `Bill date: ${ordinal(billDay)} of every month` : 'Bill date (the statement date on your bill)'}>
        <DayGrid value={billDay} onPick={pickBill} label="Bill date" />
      </Field>

      <Field label={day ? `Due date: ${ordinal(day)} of every month` : 'Payment due date'}>
        <DayGrid value={day} onPick={pickDue} label="Due date" />
      </Field>
      {billDay && day && billDay === day && (
        <p className="form-hint warn">The bill date and the due date are usually about 20 days apart. Check your statement.</p>
      )}
      {showDates && (
        <div className="cd-bill">
          <div className="cd-bill-h">
            <b>{initial ? "Latest bill's dates" : 'Bill dates'}</b>
            <span className={`cd-tag ${auto ? '' : 'ed'}`}>{auto ? 'Automatic' : 'Changed for this bill'}</span>
          </div>
          <div className="row2">
            <Field label="Bill period from"><input id="cd-from" className="input" type="date" value={dates.period_from} onChange={(e) => setDate('period_from', e.target.value)} /></Field>
            <Field label="Bill period to"><input id="cd-to" className="input" type="date" value={dates.period_to} onChange={(e) => setDate('period_to', e.target.value)} /></Field>
          </div>
          <div className="row2">
            <Field label="Statement date"><input id="cd-stmt" className="input" type="date" value={dates.last_bill} onChange={(e) => setDate('last_bill', e.target.value)} /></Field>
            <Field label="Payment due date"><input id="cd-due" className="input" type="date" value={dates.pay_by} onChange={(e) => setDate('pay_by', e.target.value)} /></Field>
          </div>
          {!dateErr && periodDays != null && grace != null && free && (
            <p className="form-hint">{plural(periodDays, 'day')} in the period · {plural(grace, 'day')} from statement to due date · interest-free {free.freeMin}–{free.freeMax} days</p>
          )}
          <p className="form-hint">Worked out from the bill day and due day. Change any date if your statement shows a different one; it applies to this bill, and later bills stay automatic.</p>
          {dateErr && <p className="form-hint warn">{dateErr}</p>}
          {!dateErr && grace != null && grace < 15 && <p className="form-hint warn">Only {plural(grace, 'day')} to pay. Banks give at least 15 (usually 18–25). Check the dates.</p>}
          {!dateErr && ((grace != null && grace > 30) || (periodDays != null && (periodDays > 35 || periodDays < 25))) && (
            <p className="form-hint warn">That is unusual for one bill. Check the dates on your statement.</p>
          )}
          {!auto && <button type="button" className="btn ghost sm" onClick={resetToAutomatic}>Use automatic dates</button>}
        </div>
      )}
      {billDay && day && billDay !== day && billDay > 28 && (
        <p className="form-hint">In shorter months the bill comes on the month's last day.</p>
      )}

      <Field label="This month's bill (optional)"><Money value={billAmt} onChange={setBillAmt} /></Field>

      {initial && (
        <>
          <div className="section-title" style={{ marginTop: 8 }}>Payment history</div>
          {history === null ? <p className="muted" style={{ fontSize: 13 }}>Loading…</p>
            : history.length === 0 ? <p className="muted" style={{ fontSize: 13, marginBottom: 14 }}>No payments recorded yet.</p>
              : (
                <div className="list" style={{ gap: 8, marginBottom: 14 }}>
                  {history.map((h) => (
                    <div key={h.period} className="card" style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '11px 13px' }}>
                      <span className="dot" style={{ width: 8, height: 8, borderRadius: 999, background: 'var(--ok)', display: 'inline-block' }} />
                      <div style={{ flex: 1 }}>
                        <div style={{ fontWeight: 700, fontSize: 14 }}>{h.period_label} bill</div>
                        <div className="sub" style={{ fontSize: 12 }}>Paid {fmtDate(h.paid_date)}{h.amount ? ` · ${money(h.amount)}` : ''}</div>
                      </div>
                      <button className="btn ghost sm" onClick={() => unpay(h.period)}>Undo</button>
                    </div>
                  ))}
                </div>
              )}
        </>
      )}

      {!valid && (
        <p className="form-hint warn">
          {!bank.trim() ? 'Enter a name for the card' : !billDay ? 'Pick the bill date' : 'Pick the payment due date'}
        </p>
      )}
      <button className="btn block" onClick={submit} disabled={!valid || !!dateErr}>{initial ? 'Save changes' : 'Add card'}</button>
      {initial && <HistoryLink entity="card" id={initial.id} label={`${initial.bank} ••${initial.last4}`} block />}
      {initial && <button className="btn danger block" style={{ marginTop: 10 }} onClick={() => { if (window.confirm('Delete this card? This cannot be undone.')) onDelete(initial.id) }}>Delete card</button>}
    </Sheet>
  )
}
