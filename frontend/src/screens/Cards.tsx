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

/** Card colours: [gradient, ink]. The ink is the deep end, used for text on
 *  the white chips so each card's dates read in its own colour. Deep enough
 *  everywhere for white text, which is why there is no yellow. */
const SKINS: [string, string][] = [
  ['linear-gradient(135deg,#5b21b6,#a21caf)', '#6d28d9'],
  ['linear-gradient(135deg,#1e3a8a,#0369a1)', '#1e40af'],
  ['linear-gradient(135deg,#9f1239,#ea580c)', '#be123c'],
  ['linear-gradient(135deg,#115e59,#15803d)', '#0f766e'],
  ['linear-gradient(135deg,#78350f,#b45309)', '#92400e'],
  ['linear-gradient(135deg,#334155,#0f172a)', '#334155'],
  ['linear-gradient(135deg,#4338ca,#7c3aed)', '#4338ca'],
]
function skinFor(bank: string): [string, string] {
  let h = 0
  for (const ch of bank || 'card') h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return SKINS[h % SKINS.length]
}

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

/** Days till bill + days to pay = free days, for a purchase today. */
function Split({ c, big }: { c: Card; big?: boolean }) {
  return (
    <div className={`cd-eq${big ? ' big' : ''}`}>
      <div><b>{c.to_bill}</b><small>{big ? 'Days till bill' : 'Till bill'}</small>{big && <mark>Bill {dm(c.today_bill)}</mark>}</div>
      <span>+</span>
      <div><b>{c.to_pay}</b><small>{big ? 'Days to pay' : 'To pay'}</small>{big && <mark>Due {dm(c.today_due)}</mark>}</div>
      <span>=</span>
      <div className="s"><b>{c.free_days}</b><small>Free days</small>{big && <em>Interest-free</em>}</div>
    </div>
  )
}

/** One card, everything about it on its face (design approved 15 Dec 2026). */
function CardTile({ c, onEdit, onPay }: { c: Card; onEdit: () => void; onPay: () => void }) {
  const [bg, ink] = skinFor(c.bank || '')
  const paid = !!c.paid
  return (
    <div className="cd-card" style={{ background: bg, ['--kc' as string]: ink }} onClick={onEdit}>
      <div className="a">
        <span className="n">{c.bank || 'Card'}{c.last4 ? <i>•• {c.last4}</i> : null}</span>
        {c.credit_limit ? <span className="l"><small>Limit</small><b>{money(c.credit_limit)}</b></span> : null}
        <span className="m" aria-hidden>⋯</span>
      </div>
      <div className="b">
        <span>Bill <b>{c.bill_day ? ordinal(c.bill_day) : '—'}</b><mark>{dm(c.next_bill)}</mark></span>
        <span>Due <b>{ordinal(c.due_day)}</b><mark>{dm(c.next_due_date)}</mark></span>
      </div>
      <Split c={c} />
      <div className="f">
        <span className={`pill ${paid ? 'ok' : tone(c.days_left ?? 0)}`}>
          {paid ? `✓ Paid · Next bill ${dm(c.next_bill)}` : `Pay by ${dm(c.pay_by)} · ${inDays(c.days_left ?? 0)}`}
        </span>
        {!paid && <button className="mk" onClick={(e) => { e.stopPropagation(); onPay() }}>Mark paid</button>}
      </div>
      {c.estimated && <div className="est">Bill date not added, worked out as 20 days before due.</div>}
    </div>
  )
}

function Leaf({ iso, t }: { iso: string; t: string }) {
  const [, m, d] = iso.split('-').map(Number)
  return <div className={`cd-leaf ${t}`}><small>{MON[m - 1]}</small><b>{d}</b></div>
}

/** Use today + Pay next: what to spend on, and what to pay. */
function Top({ items, onPay, onOpen }: { items: Card[]; onPay: (id: number) => void; onOpen: (c: Card) => void }) {
  const [best, setBest] = useState<UseToday | null>(null)
  useEffect(() => {
    let live = true
    api<{ use_today?: UseToday | null }>('/api/cards/overview')
      .then((r) => { if (live) setBest(r.use_today || null) }).catch(() => { /* the cards still show */ })
    return () => { live = false }
  }, [items])
  if (!items.length) return null
  const win = items.find((c) => c.id === best?.id)
  const then = items.find((c) => c.id === best?.then_id)
  const due = items.filter((c) => !c.paid).sort((a, b) => (a.days_left ?? 0) - (b.days_left ?? 0))
  const paid = items.length - due.length
  const [bg] = skinFor(win?.bank || '')
  return (
    <>
      <div className="cd-top">
        {win && (
          <div>
            <div className="cd-h">Use today</div>
            <div className="card cd-use" onClick={() => onOpen(win)}>
              <span className="cd-mini" style={{ background: bg }} />
              <div className="who"><b>{win.bank}</b><span>Spend today, bill on <mark>{dm(win.today_bill)}</mark>, pay by <mark>{dm(win.today_due)}</mark></span></div>
              <Split c={win} big />
            </div>
            {then && best?.until && (
              <p className="cd-hint">↻ From <mark>{dm(best.until)}</mark>, {then.bank} gives more ({best.then_days} days).</p>
            )}
          </div>
        )}
        <div>
          <div className="cd-h">Pay next</div>
          <div className="card cd-pay">
            {due.map((c) => {
              const t = tone(c.days_left ?? 0)
              return (
                <div key={c.id} className="row" onClick={() => onOpen(c)}>
                  <Leaf iso={c.pay_by!} t={t} />
                  <div className="who"><b>{c.bank}</b><span>Bill <mark>{dm(c.last_bill)}</mark> · Due <mark>{dm(c.pay_by)}</mark></span></div>
                  <div className="acts">
                    <span className={`pill ${t}`}>{inDays(c.days_left ?? 0)}</span>
                    <button className="btn ghost sm" onClick={(e) => { e.stopPropagation(); onPay(c.id) }}>Mark paid</button>
                  </div>
                </div>
              )
            })}
            {due.length === 0 && <div className="done">✓ Every bill is paid</div>}
            {due.length > 0 && paid > 0 && <div className="done">✓ {paid} other card{paid === 1 ? '' : 's'} already paid</div>}
          </div>
        </div>
      </div>
      <div className="cd-h cd-h-cards">Your cards</div>
    </>
  )
}

export default function Cards() {
  const { items, loading, refresh, create, update, remove, error } = useResource<Card>('/api/cards')
  const toast = useToast()
  const { refresh: refreshAttn } = useAttention()
  const [edit, setEdit] = useState<Card | null | 'new'>(null)
  useOpenTarget('cards', items, loading, setEdit)
  const reload = () => { refresh(); refreshAttn() }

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
    <ModuleScreen mod="cards" sub={sub} grid
      before={<Top items={items} onPay={pay} onOpen={setEdit} />}
      loading={loading} empty={items.length === 0} onAdd={() => setEdit('new')} error={error} onRetry={reload} onRefresh={refresh}>
      {items.map((c) => (
        <CardTile key={c.id} c={c} onEdit={() => setEdit(c)} onPay={() => pay(c.id)} />
      ))}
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
    onSave({ bank: bank.trim(), last4, credit_limit: Number(limit) || undefined, billing_day: billDay, due_date: nextDueISO(day), statement_amount: Number(billAmt) || undefined })
  }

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
      <button className="btn block" onClick={submit} disabled={!valid}>{initial ? 'Save changes' : 'Add card'}</button>
      {initial && <HistoryLink entity="card" id={initial.id} label={`${initial.bank} ••${initial.last4}`} block />}
      {initial && <button className="btn danger block" style={{ marginTop: 10 }} onClick={() => { if (window.confirm('Delete this card? This cannot be undone.')) onDelete(initial.id) }}>Delete card</button>}
    </Sheet>
  )
}
