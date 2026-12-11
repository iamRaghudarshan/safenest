import { useEffect, useState } from 'react'
import { api } from '../api'
import { useResource } from '../useResource'
import { useToast } from '../toast'
import { useAttention } from '../attention'
import { money, dueLabel, fmtDate } from '../format'
import { Sheet, Field, Money } from '../ui'
import { HistoryLink, ModuleScreen } from './Scaffold'
import type { Card, CardPayment } from '../types'
import { useOpenTarget } from '../openTarget'

const BANKS = ['HDFC', 'ICICI', 'SBI', 'Axis', 'Amex', 'Kotak', 'IDFC', 'Yes Bank']

const GRADIENTS = [
  'linear-gradient(135deg,#5b3df5,#8b5cf6)',
  'linear-gradient(135deg,#0ea5e9,#2563eb)',
  'linear-gradient(135deg,#ec4899,#be185d)',
  'linear-gradient(135deg,#10b981,#0f766e)',
  'linear-gradient(135deg,#f59e0b,#b45309)',
  'linear-gradient(135deg,#334155,#0f172a)',
  'linear-gradient(135deg,#7c3aed,#4338ca)',
]
function gradientFor(bank: string): string {
  let h = 0
  for (const ch of bank || 'card') h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return GRADIENTS[h % GRADIENTS.length]
}

const ordinal = (n: number) => {
  const s = ['th', 'st', 'nd', 'rd'], v = n % 100
  return n + (s[(v - 20) % 10] || s[v] || s[0])
}

function nextDueISO(day: number): string {
  const t = new Date()
  let y = t.getFullYear(), m = t.getMonth()
  if (day < t.getDate()) { m++; if (m > 11) { m = 0; y++ } }
  const last = new Date(y, m + 1, 0).getDate()
  const d = Math.min(day, last)
  return `${y}-${String(m + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`
}

// The credit-card visual. In the list (onEdit/onPay set) it shows the monthly
// paid/unpaid status + a Mark-as-paid button; as a form preview it's compact.
function CardFace({ card, compact, onEdit, onPay }: {
  card: Partial<Card>; compact?: boolean; onEdit?: () => void; onPay?: () => void
}) {
  const dl = card.days_until != null ? dueLabel(card.days_until) : null
  const paid = !!card.paid_this_month
  return (
    <div className={`cc${compact ? ' compact' : ''}`} style={{ background: gradientFor(card.bank || '') }} onClick={onEdit}>
      <div className="cc-glow" />
      <div className="cc-top">
        <div className="cc-bank">{card.bank || 'Card issuer'}</div>
        <div className="cc-chip" />
      </div>
      <div className="cc-num">•••• •••• •••• {card.last4 || '••••'}</div>
      <div className="cc-bottom">
        <div>
          <div className="cc-label">{paid ? 'Next due' : 'Payment due'}</div>
          <div className="cc-val">{card.due_day ? (card.next_due_fmt || `${ordinal(card.due_day)} monthly`) : '—'}</div>
        </div>
        {card.bill_day ? (
          <div>
            <div className="cc-label">Bill date</div>
            <div className="cc-val">{ordinal(card.bill_day)} monthly</div>
          </div>
        ) : null}
        <div style={{ textAlign: 'right' }}>
          {card.statement_amount ? <><div className="cc-label">This bill</div><div className="cc-val">{money(card.statement_amount)}</div></>
            : card.credit_limit ? <><div className="cc-label">Limit</div><div className="cc-val">{money(card.credit_limit, true)}</div></> : null}
        </div>
      </div>
      {dl && <span className={`pill ${dl.tone} cc-pill`}>{dl.text}</span>}
      {onPay && (
        <div className="cc-pay">
          {paid ? (
            <span className="cc-status"><span className="dot" style={{ background: '#4ade80' }} /> Paid{card.paid_date ? ` · ${fmtDate(card.paid_date)}` : ''}</span>
          ) : (
            <>
              <span className="cc-status"><span className="dot" style={{ background: '#fbbf24' }} /> Unpaid this month</span>
              <button className="cc-paybtn" onClick={(e) => { e.stopPropagation(); onPay() }}>Mark as paid</button>
            </>
          )}
        </div>
      )}
    </div>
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
    if (edit === 'new') { await create(body); toast('Card added · bill reminder set') }
    else if (edit) { await update(edit.id, body); toast('Card updated') }
    refreshAttn(); setEdit(null)
  }
  async function del(id: number) { await remove(id); refreshAttn(); toast('Card removed'); setEdit(null) }
  async function pay(id: number) { await api(`/api/cards/${id}/pay`, { method: 'POST', body: {} }); reload(); toast('Marked paid ✓') }

  return (
    <ModuleScreen mod="cards" sub="Unpaid bills first" grid
      stats={[
        { label: 'Cards', value: String(items.length) },
        { label: 'Total limit', value: money(items.reduce((a, c) => a + Number(c.credit_limit || 0), 0), true) },
        { label: 'Due in 7 days', value: String(items.filter((c) => !c.paid_this_month && c.days_until != null && c.days_until <= 7).length),
          tone: items.some((c) => !c.paid_this_month && c.days_until != null && c.days_until <= 7) ? 'warn' : 'good' },
      ]} before={<Overview version={items} onPay={pay} onOpen={(id) => { const c = items.find((x) => x.id === id); if (c) setEdit(c) }} />} loading={loading} empty={items.length === 0} onAdd={() => setEdit('new')} error={error} onRetry={reload} onRefresh={refresh}>
      {items.map((c) => (
        <CardFace key={c.id} card={c} onEdit={() => setEdit(c)} onPay={() => pay(c.id)} />
      ))}
      {edit && <CardForm initial={edit === 'new' ? null : edit} onSave={save} onDelete={del} onChanged={reload} onClose={() => setEdit(null)} />}
    </ModuleScreen>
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
  // paid by the other, about twenty days later. This form used to ask for
  // one day and save it as both, so reminders chased the bill day.
  const [day, setDay] = useState<number | undefined>(initial?.due_day || initial?.billing_day || undefined)
  const [billDay, setBillDay] = useState<number | undefined>(initial?.bill_day || undefined)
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

  const valid = bank.trim() && day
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

      <Field label={billDay ? `Bill date — ${ordinal(billDay)} of every month` : 'Bill date (statement day, on your statement)'}>
        <div className="dayscroll">
          {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
            <button key={d} type="button" className={billDay === d ? 'on' : ''} onClick={() => setBillDay(d)}>{d}</button>
          ))}
        </div>
      </Field>

      <Field label={day ? `Payment due — ${ordinal(day)} of every month` : 'Payment due day'}>
        <div className="dayscroll">
          {Array.from({ length: 31 }, (_, i) => i + 1).map((d) => (
            <button key={d} type="button" className={day === d ? 'on' : ''} onClick={() => setDay(d)}>{d}</button>
          ))}
        </div>
      </Field>
      {billDay && day && billDay === day && (
        <p className="form-hint warn">The bill date and the due date are usually about 20 days apart. Check your statement.</p>
      )}

      <Field label="This month's bill (optional)"><Money value={billAmt} onChange={setBillAmt} /></Field>

      {/* payment history */}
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
                        <div style={{ fontWeight: 700, fontSize: 14 }}>{h.period_label}</div>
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
          {!bank.trim() ? 'Enter the bank name' : 'Pick the payment due day'}
        </p>
      )}
      <button className="btn block" onClick={submit} disabled={!valid}>{initial ? 'Save changes' : 'Add card'}</button>
      {initial && <HistoryLink entity="card" id={initial.id} label={`${initial.bank} ••${initial.last4}`} block />}
      {initial && <button className="btn danger block" style={{ marginTop: 10 }} onClick={() => { if (window.confirm('Delete this card? This cannot be undone.')) onDelete(initial.id) }}>Delete card</button>}
    </Sheet>
  )
}

type OvNext = { id: number; name: string; bank: string; due: string; due_fmt: string; days: number; amount: number | null; bill_fmt: string | null }
type OvBest = { id: number; name: string; bank: string; days: number; pay_by_fmt: string; best_day: string; best_day_fmt: string; best_days: number; estimated: boolean }
type OvMark = { id: number; bank: string; kind: 'bill' | 'due'; day: number; paid: boolean }
type Ov = {
  summary: { to_pay: number; to_pay_unknown: number; paid: number; total: number; total_limit: number; used_pct: number | null; month: string }
  next: OvNext[]; best: OvBest[]; tips: { tone: string; title: string; body: string }[]
  month: { days: number; today: number; label: string; marks: OvMark[] }
}

const dayPill = (d: number): [string, string] =>
  d < 0 ? [`${-d}d late`, 'danger'] : d === 0 ? ['today', 'danger'] : d === 1 ? ['tomorrow', 'danger']
    : d <= 3 ? [`in ${d} days`, 'danger'] : d <= 14 ? [`in ${d} days`, 'warn'] : [`in ${d} days`, 'ok']
const inr = (n: number) => '₹' + Math.round(n).toLocaleString('en-IN')
/** The bank's colour for dots and bars: the end colour of its card gradient. */
const bankColour = (bank: string) => (gradientFor(bank).match(/#[0-9a-f]{6}/gi) || ['#A81B62']).pop()!

/** Design v1 (11 Dec 2026): this month, the next bills, the month's bill and
 *  due days, the card to buy with today, and tips — from /api/cards/overview. */
function Overview({ version, onPay, onOpen }: { version: unknown; onPay: (id: number) => void; onOpen: (id: number) => void }) {
  const [d, setD] = useState<Ov | null>(null)
  useEffect(() => {
    let live = true
    api<Ov>('/api/cards/overview').then((r) => { if (live) setD(r) }).catch(() => { /* the list still works */ })
    return () => { live = false }
  }, [version])
  if (!d || d.summary.total === 0) return null
  const s = d.summary
  const most = Math.max(1, ...d.best.map((b) => b.days))
  const jump = d.best.find((b) => {
    const wait = Math.round((new Date(b.best_day).getTime() - new Date(new Date().toDateString()).getTime()) / 864e5)
    return wait >= 1 && wait <= 3 && b.best_days - b.days >= 10
  })
  const first = d.next[0]
  return (
    <div className="cov">
      <div className="cov-sum">
        <small>{s.month} · still to pay</small>
        <div className="cov-big">{s.to_pay > 0 ? inr(s.to_pay) : s.paid === s.total ? 'All paid ✓' : '—'}</div>
        {s.to_pay_unknown > 0 && <small>+ {s.to_pay_unknown} bill{s.to_pay_unknown === 1 ? '' : 's'} with no amount yet. Add it on the card.</small>}
        <div className="cov-prog"><i style={{ width: `${(s.paid / s.total) * 100}%` }} /></div>
        <div className="cov-stats">
          <div><b>{s.paid} of {s.total}</b><span>bills paid</span></div>
          <div><b>{s.total_limit ? money(s.total_limit, true) : '—'}</b><span>total limit</span></div>
          <div><b>{s.used_pct == null ? '—' : `${s.used_pct}%`}</b><span>limit in use</span></div>
        </div>
      </div>

      {first && (
        <>
          <div className="cov-h">Next due</div>
          {/* Design C: each bill a ticket, the due date big on its bank's colour. */}
          <div className="cov-tickets">
            {d.next.slice(0, 3).map((n) => {
              const [label, tone] = dayPill(n.days)
              const due = new Date(n.due + 'T00:00:00')
              return (
                <div key={n.id} className="cov-tk" onClick={() => onOpen(n.id)}>
                  <div className="cov-tk-l" style={{ background: gradientFor(n.bank || '') }}>
                    <small>{due.toLocaleString('en-IN', { month: 'short' })}</small>
                    <b>{due.getDate()}</b>
                    <span>{due.toLocaleString('en-IN', { weekday: 'short' })}</span>
                  </div>
                  <div className="cov-tk-r">
                    <div className="cov-tk-h"><b>{n.name}</b><span className={`pill ${tone}`}>{label}</span></div>
                    <small>{n.bill_fmt ? `Bill was ${n.bill_fmt}` : `Due ${n.due_fmt}`}</small>
                    <div className="cov-tk-act">
                      {n.amount ? <span className="cov-tk-am">{inr(n.amount)}</span> : <small>Amount not added</small>}
                      <button className="cov-tk-pay" style={{ background: bankColour(n.bank || '') }}
                        onClick={(e) => { e.stopPropagation(); onPay(n.id) }}>Mark paid</button>
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}

      <div className="card cov-box">
        <div className="cov-h in">{d.month.label} at a glance</div>
        <div className="cov-strip" style={{ gridTemplateColumns: `repeat(${d.month.days}, 1fr)` }}>
          {Array.from({ length: d.month.days }, (_, i) => i + 1).map((day) => {
            const bill = d.month.marks.find((m) => m.day === day && m.kind === 'bill')
            const due = d.month.marks.find((m) => m.day === day && m.kind === 'due')
            return (
              <div key={day} className={day === d.month.today ? 'today' : ''} title={[bill && `${bill.bank} bill`, due && `${due.bank} due${due.paid ? ' (paid)' : ''}`].filter(Boolean).join(' · ') || undefined}>
                {bill && <i className="bill" style={{ borderColor: bankColour(bill.bank || '') }} />}
                {due && <i className="due" style={{ background: bankColour(due.bank || ''), opacity: due.paid ? 0.35 : 1 }} />}
              </div>
            )
          })}
        </div>
        <div className="cov-scale"><span>1</span><span>Today {d.month.today}</span><span>{d.month.days}</span></div>
        <div className="cov-legend"><span><i className="ring" />Bill date</span><span><i />Due date</span><span><i className="faded" />Paid</span></div>
      </div>

      {d.best.length > 0 && (
        <>
          <div className="cov-h">Buy with which card today</div>
          <div className="card cov-box">
            <div className="cov-win">✦ <span><b>Use {d.best[0].bank || 'this card'} today</b>: pay by {d.best[0].pay_by_fmt}, <b>{d.best[0].days} days</b> interest-free.</span></div>
            {d.best.slice(0, 5).map((b) => (
              <div key={b.id} className="cov-fd">
                <span>{b.bank || 'Card'}</span>
                <span className="tr"><i style={{ width: `${(b.days / most) * 100}%`, background: bankColour(b.bank || '') }} /></span>
                <b>{b.days} days</b>
              </div>
            ))}
            {jump && <p className="cov-note">{jump.bank} goes up to {jump.best_days} days from {jump.best_day_fmt}. Its bill is made the day before.</p>}
            {d.best.some((b) => b.estimated) && <p className="cov-note">Cards with no bill date are worked out as if the bill comes 20 days before the due date.</p>}
          </div>
        </>
      )}

      {d.tips.length > 0 && (
        <>
          <div className="cov-h">Tips for your cards</div>
          <div className="card cov-box">
            {d.tips.map((t, i) => (
              <div key={i} className="cov-tip">
                <span className={`cov-ti ${t.tone}`}>{t.tone === 'bad' ? '!' : t.tone === 'warn' ? '%' : t.tone === 'good' ? '✓' : '⏳'}</span>
                <span><b>{t.title}</b><small>{t.body}</small></span>
              </div>
            ))}
          </div>
        </>
      )}
      <div className="cov-h">Your cards · {s.total}</div>
    </div>
  )
}
