import { useEffect, useState } from 'react'
import { api } from '../api'
import { useResource } from '../useResource'
import { useToast } from '../toast'
import { useAttention } from '../attention'
import { money, fmtDate } from '../format'
import { Sheet, Field, Money } from '../ui'
import { HistoryLink, ModuleScreen } from './Scaffold'
import type { Card, CardPayment } from '../types'
import { useOpenTarget } from '../openTarget'

const BANKS = ['HDFC', 'ICICI', 'SBI', 'Axis', 'Amex', 'Kotak', 'IDFC', 'Yes Bank']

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

function CardTable({ rows, bestId, onOpen, onPay }: { rows: Row[]; bestId?: number; onOpen: (c: Card) => void; onPay: (id: number) => void }) {
  return (
    <div className="cd-tbl">
      <table>
        <thead>
          <tr>
            <th rowSpan={2} className="sep">S.No</th>
            <th rowSpan={2} className="c sep">Card</th>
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
        <tbody>
          {rows.map(({ c, k }, i) => {
            const [, ink] = skinAt(k)
            const paid = !!c.paid
            const left = c.days_left ?? 0
            return (
              <tr key={c.id} style={{ ['--kc' as string]: ink }} onClick={() => onOpen(c)}>
                <td className="sep cd-no">{i + 1}</td>
                <td className="c sep">
                  <div className="cd-who">
                    <span className="cd-av">{initials(c.bank || '')}</span>
                    <div>
                      <b>{c.bank || 'Card'}{c.id === bestId && <span className="cd-best">BEST TODAY</span>}</b>
                      <small>{c.last4 ? `•• ${c.last4}` : 'No number'}{c.credit_limit ? ` · limit ${money(c.credit_limit)}` : ''}{c.estimated ? ' · bill day estimated' : ''}</small>
                    </div>
                  </div>
                </td>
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
      </table>
    </div>
  )
}

/** The same facts as the table, each card drawn as a card. */
function CardGrid({ rows, bestId, onOpen, onPay }: { rows: Row[]; bestId?: number; onOpen: (c: Card) => void; onPay: (id: number) => void }) {
  return (
    <div className="cd-grid">
      {rows.map(({ c, k }, i) => {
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
                <span className="num">•••• {c.last4 || '····'}</span>
                <span className="dd">Bill {c.bill_day ? ordinal(c.bill_day) : '—'}<br />Due {ordinal(c.due_day)}</span>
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

export default function Cards() {
  const [view, setViewState] = useState<CardView>(() => (localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'table'))
  const setView = (v: CardView) => { setViewState(v); localStorage.setItem(VIEW_KEY, v) }
  const [order, setOrderState] = useState<CardOrder>(() => (localStorage.getItem(ORDER_KEY) === 'free' ? 'free' : 'due'))
  const setOrder = (v: CardOrder) => { setOrderState(v); localStorage.setItem(ORDER_KEY, v) }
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
          <div className="cd-tabs" role="tablist" aria-label="Order">
            <button type="button" role="tab" className={order === 'due' ? 'on' : ''} aria-selected={order === 'due'} onClick={() => setOrder('due')}>Due soonest</button>
            <button type="button" role="tab" className={order === 'free' ? 'on' : ''} aria-selected={order === 'free'} onClick={() => setOrder('free')}>Most free days</button>
          </div>
          <div className="cd-seg" role="group" aria-label="View">
            <button type="button" className={view === 'table' ? 'on' : ''} aria-pressed={view === 'table'} onClick={() => setView('table')}>Table</button>
            <button type="button" className={view === 'cards' ? 'on' : ''} aria-pressed={view === 'cards'} onClick={() => setView('cards')}>Cards</button>
          </div>
        </div>
      )}
      {items.length > 0 && (view === 'table'
        ? <CardTable rows={orderCards(items, order)} bestId={best?.id} onOpen={setEdit} onPay={pay} />
        : <CardGrid rows={orderCards(items, order)} bestId={best?.id} onOpen={setEdit} onPay={pay} />)}
      {items.length > 0 && <p className="cd-note">Click a {view === 'table' ? 'row' : 'card'} to edit it or see its payment history.</p>}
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
  const [last4, setLast4] = useState(initial?.last4 || '')
  const [limit, setLimit] = useState<string>(initial?.credit_limit != null ? String(initial.credit_limit) : '')
  // Two different days: the statement (bill) is made on one, and must be
  // paid by the other, about twenty days later. An estimated bill day is not
  // offered as if the person had entered it.
  const [day, setDay] = useState<number | undefined>(initial?.due_day || initial?.billing_day || undefined)
  const [billDay, setBillDay] = useState<number | undefined>(initial && !initial.estimated ? initial.bill_day || undefined : undefined)
  const [billAmt, setBillAmt] = useState<string>(initial?.statement_amount ? String(initial.statement_amount) : '')
  // The latest bill's four dates: worked out automatically, and editable for
  // that bill when the bank's statement says otherwise.
  const shown = { last_bill: initial?.last_bill || '', period_from: initial?.period_from || '', period_to: initial?.period_to || '', pay_by: initial?.pay_by || '' }
  const [dates, setDates] = useState(shown)
  const [toAuto, setToAuto] = useState(false)
  const datesChanged = (Object.keys(shown) as (keyof typeof shown)[]).some((k) => dates[k] !== shown[k])
  const edited = !toAuto && (datesChanged || !!initial?.edited)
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

  const valid = bank.trim() && day && billDay
  function submit() {
    if (!day) return
    // Empty money boxes are sent as empty on an edit, so clearing a limit
    // clears it (they used to be left out, and the old value stayed).
    const amt = (v: string) => (v.trim() === '' ? (initial ? '' : undefined) : Number(v))
    onSave({
      bank: bank.trim(), last4, credit_limit: amt(limit) as number, billing_day: billDay, due_date: nextDueISO(day), statement_amount: amt(billAmt) as number,
      ...(initial ? { ...dates, cycle_auto: toAuto ? 1 : 0 } : {}),
    } as Partial<Card>)
  }
  function resetToAutomatic() {
    if (!billDay || !day) return
    const p = cyclePreview(billDay, day)
    setDates({ last_bill: p.to, period_from: p.from, period_to: p.to, pay_by: p.due })
    setToAuto(true)
  }
  const dateErr = initial && dates.period_from && dates.period_to && dates.last_bill && dates.pay_by
    && !(dates.period_from <= dates.period_to && dates.period_to <= dates.last_bill && dates.last_bill < dates.pay_by)
    ? 'Dates must run: period from, period to, statement date, then due date.' : null
  const editGrace = initial && dates.last_bill && dates.pay_by
    ? Math.round((Date.parse(dates.pay_by) - Date.parse(dates.last_bill)) / 864e5) : null

  return (
    <Sheet title={initial ? 'Edit card' : 'Add credit card'} onClose={onClose}>
      <Field label="Bank / issuer">
        <input className="input" value={bank} onChange={(e) => setBank(e.target.value)} placeholder="HDFC Millennia" />
      </Field>
      <div className="chips" style={{ marginTop: -6, marginBottom: 14 }}>
        {BANKS.map((b) => (
          <button key={b} type="button" className={`chip ${bank === b ? 'on' : ''}`} onClick={() => setBank(b)}>{b}</button>
        ))}
      </div>

      <div className="row2">
        <Field label="Last 4 digits">
          <input className="input" inputMode="numeric" maxLength={4} value={last4}
            onChange={(e) => setLast4(e.target.value.replace(/\D/g, ''))} placeholder="4321" />
        </Field>
        <Field label="Credit limit"><Money value={limit} onChange={setLimit} /></Field>
      </div>

      <Field label={billDay ? `Bill date: ${ordinal(billDay)} of every month` : 'Bill date (the statement date on your bill)'}>
        <DayGrid value={billDay} onPick={setBillDay} label="Bill date" />
      </Field>

      <Field label={day ? `Due date: ${ordinal(day)} of every month` : 'Payment due date'}>
        <DayGrid value={day} onPick={setDay} label="Due date" />
      </Field>
      {billDay && day && billDay === day && (
        <p className="form-hint warn">The bill date and the due date are usually about 20 days apart. Check your statement.</p>
      )}
      {initial && (
        <div className="cd-bill">
          <div className="cd-bill-h">
            <b>Latest bill's dates</b>
            <span className={`cd-tag ${edited ? 'ed' : ''}`}>{edited ? 'Changed for this bill' : 'Automatic'}</span>
          </div>
          <div className="row2">
            <Field label="Bill period from"><input id="cd-from" className="input" type="date" value={dates.period_from} onChange={(e) => { setDates({ ...dates, period_from: e.target.value }); setToAuto(false) }} /></Field>
            <Field label="Bill period to"><input id="cd-to" className="input" type="date" value={dates.period_to} onChange={(e) => { setDates({ ...dates, period_to: e.target.value }); setToAuto(false) }} /></Field>
          </div>
          <div className="row2">
            <Field label="Statement date"><input id="cd-stmt" className="input" type="date" value={dates.last_bill} onChange={(e) => { setDates({ ...dates, last_bill: e.target.value }); setToAuto(false) }} /></Field>
            <Field label="Payment due date"><input id="cd-due" className="input" type="date" value={dates.pay_by} onChange={(e) => { setDates({ ...dates, pay_by: e.target.value }); setToAuto(false) }} /></Field>
          </div>
          <p className="form-hint">
            {editGrace != null && editGrace > 0 ? `${plural(editGrace, 'day')} from statement to due date. ` : ''}
            Change a date only when your statement shows a different one. It applies to this bill; later bills follow the bill day and due day.
          </p>
          {dateErr && <p className="form-hint warn">{dateErr}</p>}
          {!dateErr && editGrace != null && editGrace > 0 && editGrace < 15 && <p className="form-hint warn">Only {plural(editGrace, 'day')} to pay. Banks give at least 15. Check the dates.</p>}
          {(billDay !== (initial.estimated ? undefined : initial.bill_day) || day !== initial.due_day) && !datesChanged && (
            <p className="form-hint">You changed the bill or due day, so these dates are worked out again after you save.</p>
          )}
          {edited && <button type="button" className="btn ghost sm" onClick={resetToAutomatic}>Use automatic dates</button>}
        </div>
      )}
      {!initial && billDay && day && billDay !== day && (() => {
        const p = cyclePreview(billDay, day)
        return (
          <>
            <div className="cd-preview">
              <div><small>Last statement</small><b>{dm(p.to)}</b></div>
              <div><small>Bill period</small><b>{span(p.from, p.to)}</b><span>{p.cycle} days</span></div>
              <div><small>Payment due</small><b>{dm(p.due)}</b><span>{plural(p.grace, 'day')} after statement</span></div>
              <div><small>Interest-free</small><b>{p.freeMin}–{p.freeMax} days</b><span>most if you buy the day after the statement</span></div>
            </div>
            {p.grace < 15 && (
              <p className="form-hint warn">Only {plural(p.grace, 'day')} between statement and due date. Banks give at least 15 (usually 18–25). Check both dates on your statement.</p>
            )}
            {p.grace > 30 && (
              <p className="form-hint warn">{p.grace} days between statement and due date is more than any bank gives. Check both dates.</p>
            )}
          </>
        )
      })()}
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
          {!bank.trim() ? 'Enter the bank name' : !billDay ? 'Pick the bill date' : 'Pick the payment due date'}
        </p>
      )}
      <button className="btn block" onClick={submit} disabled={!valid || !!dateErr}>{initial ? 'Save changes' : 'Add card'}</button>
      {initial && <HistoryLink entity="card" id={initial.id} label={`${initial.bank} ••${initial.last4}`} block />}
      {initial && <button className="btn danger block" style={{ marginTop: 10 }} onClick={() => { if (window.confirm('Delete this card? This cannot be undone.')) onDelete(initial.id) }}>Delete card</button>}
    </Sheet>
  )
}
