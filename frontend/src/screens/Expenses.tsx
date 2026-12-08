// Expenses — a month you can see at a glance.
//
// The page is a calendar: every day shows what was spent (and earned) on it,
// shaded by how heavy the day was, so the month's shape is visible without
// reading a list. Clicking a day opens one popup for that date: its entries
// (each editable or deletable) and a form to add another. The banner on top
// carries the month switcher and the month's income, spending and savings;
// beside the calendar sit "where it went" by category and the latest entries.
import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage } from '../api'
import { useResource } from '../useResource'
import { useToast } from '../toast'
import { useNav } from '../nav'
import { peekOpenTarget, useOpenTarget } from '../openTarget'
import { fmtDate, istDayISO, money, todayISO } from '../format'
import { Sheet, Field, Money, Segment, ActionIcon, ActIc } from '../ui'
import { HistoryLink } from './Scaffold'
import type { Expense } from '../types'
import { DateField } from '../DatePicker'
import { IcWallet } from '../icons'

const EXP_CATS = ['Food', 'Groceries', 'Transport', 'Shopping', 'Bills', 'Health', 'Entertainment', 'Rent', 'Education', 'Others']
const INC_CATS = ['Salary', 'Business', 'Freelance', 'Interest', 'Dividend', 'Rental', 'Gift', 'Others']
const METHODS = ['UPI', 'Card', 'Cash', 'Netbanking', 'Wallet']
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
const DOW = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

// Category → emoji + colour (matched by keyword so "Food & Dining" still maps to Food).
const CATS = [
  { k: 'food', e: '🍔', c: '#f59e0b' }, { k: 'groc', e: '🛒', c: '#10b981' },
  { k: 'transport', e: '🚗', c: '#3b82f6' }, { k: 'shop', e: '🛍️', c: '#ec4899' },
  { k: 'bill', e: '📄', c: '#8b5cf6' }, { k: 'health', e: '💊', c: '#ef4444' },
  { k: 'entertain', e: '🎬', c: '#f43f5e' }, { k: 'educat', e: '📚', c: '#14b8a6' },
  { k: 'salary', e: '💰', c: '#10b981' }, { k: 'business', e: '💼', c: '#0ea5e9' },
  { k: 'freelance', e: '💻', c: '#8b5cf6' }, { k: 'interest', e: '🏦', c: '#10b981' },
  { k: 'dividend', e: '📈', c: '#10b981' }, { k: 'rental', e: '🏢', c: '#0ea5e9' },
  { k: 'rent', e: '🏠', c: '#6366f1' }, { k: 'gift', e: '🎁', c: '#ec4899' },
]
function catMeta(cat: string) {
  const s = (cat || '').toLowerCase()
  return CATS.find((x) => s.includes(x.k)) || { e: '💸', c: '#64748b' }
}

function dayLabel(iso: string | null): string {
  if (!iso) return 'Undated'
  if (iso === todayISO()) return 'Today'
  if (iso === istDayISO(-1)) return 'Yesterday'
  return fmtDate(iso)
}
const pad = (n: number) => String(n).padStart(2, '0')
/** Short money for a calendar cell: ₹850, ₹2.4k, ₹1.2L. */
function short(n: number): string {
  if (n >= 100000) return `₹${(n / 100000).toFixed(n >= 1000000 ? 0 : 1)}L`
  if (n >= 1000) return `₹${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k`
  return `₹${Math.round(n)}`
}

export default function Expenses() {
  const today = todayISO()
  // An entry picked in search opens on its own month: this list is one month
  // at a time, so the entry is only in it when that month is the one showing.
  const [ym, setYm] = useState(() => peekOpenTarget('expenses')?.month || today.slice(0, 7))
  const { items, extra, loading, refresh, error, reload } = useResource<Expense>(`/api/expenses?month=${ym}`)
  const toast = useToast()
  const { takeIntent } = useNav()
  const [day, setDay] = useState<string | null>(null) // the day whose popup is open
  const [editId, setEditId] = useState<number | null>(null) // the entry that popup opens on
  useOpenTarget('expenses', items, loading, (e) => { setEditId(e.id); setDay(e.txn_date?.slice(0, 10) || today) })
  const totals = (extra.totals as { income: number; expense: number }) || { income: 0, expense: 0 }

  useEffect(() => { if (takeIntent() === 'add') setDay(today) }, [takeIntent, today])

  const [y, m] = ym.split('-').map(Number)
  const shift = (n: number) => { const d = new Date(y, m - 1 + n, 1); setYm(`${d.getFullYear()}-${pad(d.getMonth() + 1)}`) }
  const isThisMonth = ym === today.slice(0, 7)

  // Totals per day, for the calendar cells.
  const perDay = useMemo(() => {
    const map = new Map<string, { out: number; inc: number; n: number }>()
    for (const e of items) {
      if (!e.txn_date) continue
      const k = e.txn_date.slice(0, 10)
      const v = map.get(k) || { out: 0, inc: 0, n: 0 }
      if (e.kind === 'income') v.inc += Number(e.amount); else v.out += Number(e.amount)
      v.n++; map.set(k, v)
    }
    return map
  }, [items])
  const maxDay = Math.max(1, ...[...perDay.values()].map((v) => v.out))

  const cells = useMemo(() => {
    const first = new Date(y, m - 1, 1)
    const start = new Date(y, m - 1, 1 - first.getDay())
    const weeks = Math.ceil((first.getDay() + new Date(y, m, 0).getDate()) / 7)
    return Array.from({ length: weeks * 7 }, (_, i) => {
      const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)
      return { iso: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`, d: d.getDate(), inMonth: d.getMonth() === m - 1, dow: d.getDay() }
    })
  }, [y, m])

  // Where the money went, biggest first.
  const catTotals = new Map<string, number>()
  for (const e of items) if (e.kind === 'expense') catTotals.set(e.category, (catTotals.get(e.category) || 0) + Number(e.amount))
  const byCat = [...catTotals.entries()].sort((a, b) => b[1] - a[1])
  const catSum = byCat.reduce((a, [, v]) => a + v, 0) || 1

  const saved = Math.max(0, totals.income - totals.expense)
  const days = isThisMonth ? Number(today.slice(8, 10)) : new Date(y, m, 0).getDate()
  const perDayAvg = totals.expense / Math.max(1, days)

  return (
    <div className="screen mod-screen exp-screen" style={{ '--mod': 'var(--c-expenses)' } as React.CSSProperties}>
      {/* Banner: the month, its three numbers, and Add. */}
      <section className="files-band exp-band">
        <div className="fb-title">
          <span className="fb-ic"><IcWallet /></span>
          <div><h1>Expenses</h1><span>Tap any day to add or see entries</span></div>
        </div>
        <div className="exp-month" role="group" aria-label="Month">
          <button onClick={() => shift(-1)} aria-label="Previous month">‹</button>
          <strong>{MONTHS[m - 1]} {y}</strong>
          <button onClick={() => shift(1)} aria-label="Next month">›</button>
          {!isThisMonth && <button className="exp-now" onClick={() => setYm(today.slice(0, 7))}>This month</button>}
        </div>
        <div className="exp-stats">
          <div><span>Income</span><b>{money(totals.income)}</b></div>
          <div><span>Spent</span><b>{money(totals.expense)}</b></div>
          <div><span>Saved</span><b>{money(saved)}</b>{totals.income > 0 && <em>{Math.round((saved / totals.income) * 100)}%</em>}</div>
        </div>
        <button className="fb-new" onClick={() => setDay(isThisMonth ? today : `${ym}-01`)}>
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
          Add entry
        </button>
      </section>

      {error ? (
        <div className="empty"><p>{error}</p><button className="btn" onClick={() => reload()}>Try again</button></div>
      ) : (
        <div className="exp-layout">
          {/* The month as a calendar. */}
          <div className="card exp-cal">
            <div className="exp-cal-dow">{DOW.map((d, i) => <span key={d} className={i === 0 || i === 6 ? 'we' : ''}>{d}</span>)}</div>
            <div className={`exp-cal-grid${loading ? ' loading' : ''}`}>
              {cells.map((c) => {
                const v = perDay.get(c.iso)
                const heat = v ? Math.max(0.12, v.out / maxDay) : 0
                return (
                  <button key={c.iso} type="button"
                    className={`exp-day${c.inMonth ? '' : ' out'}${c.iso === today ? ' today' : ''}${v ? ' has' : ''}${c.dow === 0 || c.dow === 6 ? ' we' : ''}`}
                    style={v && v.out ? { '--heat': `${Math.round(heat * 38)}%` } as React.CSSProperties : undefined}
                    onClick={() => setDay(c.iso)}
                    aria-label={`${dayLabel(c.iso)}${v ? `: spent ${money(v.out)}${v.inc ? `, earned ${money(v.inc)}` : ''}` : ', nothing yet'}`}>
                    <span className="exp-dn">{c.d}</span>
                    {v && v.out > 0 && <span className="exp-out">−{short(v.out)}</span>}
                    {v && v.inc > 0 && <span className="exp-in">+{short(v.inc)}</span>}
                    {v && v.n > 1 && <span className="exp-n">{v.n}</span>}
                    <span className="exp-plus" aria-hidden="true">+</span>
                  </button>
                )
              })}
            </div>
            <div className="exp-cal-foot">
              <span><i className="sw out" /> Spent</span><span><i className="sw in" /> Earned</span>
              <span className="exp-avg">Average {money(Math.round(perDayAvg))} a day</span>
            </div>
          </div>

          {/* Beside it: where the money went, and the latest entries. */}
          <div className="exp-side">
            {isThisMonth && <Insights version={items} />}
            <div className="card exp-cats">
              <div className="exp-h">Where it went</div>
              {byCat.length === 0 ? <p className="exp-none">Nothing spent in {MONTHS[m - 1]} yet.</p> : (
                <>
                  <div className="exp-stack">{byCat.map(([c, v]) => <i key={c} style={{ flex: v, background: catMeta(c).c }} title={`${c} ${money(v)}`} />)}</div>
                  {byCat.slice(0, 6).map(([c, v]) => (
                    <div key={c} className="exp-cat-row">
                      <span className="exp-cat-ic" style={{ background: `color-mix(in srgb, ${catMeta(c).c} 16%, #fff)` }}>{catMeta(c).e}</span>
                      <span className="exp-cat-n">{c}</span>
                      <span className="exp-cat-p" style={{ color: catMeta(c).c }}>{Math.round((v / catSum) * 100)}%</span>
                      <span className="exp-cat-a tabnum">{money(v)}</span>
                    </div>
                  ))}
                </>
              )}
            </div>
            <div className="card exp-recent">
              <div className="exp-h">Latest entries</div>
              {items.length === 0 ? <p className="exp-none">No entries in {MONTHS[m - 1]}. Tap a day to add one.</p>
                : items.slice(0, 7).map((e) => (
                  <button key={e.id} className="exp-row" onClick={() => setDay(e.txn_date?.slice(0, 10) || today)}>
                    <span className="exp-cat-ic" style={{ background: `color-mix(in srgb, ${catMeta(e.category).c} 16%, #fff)` }}>{catMeta(e.category).e}</span>
                    <span className="exp-row-main"><b>{e.note || e.category}</b><small>{dayLabel(e.txn_date)} · {e.method || e.category}</small></span>
                    <span className={`exp-row-amt tabnum${e.kind === 'income' ? ' inc' : ''}`}>{e.kind === 'income' ? '+' : '−'}{money(e.amount)}</span>
                  </button>
                ))}
            </div>
          </div>
        </div>
      )}

      {day && <DayPopup date={day} items={items.filter((e) => e.txn_date?.slice(0, 10) === day)}
        editId={editId} onClose={() => { setDay(null); setEditId(null) }} onDate={setDay}
        onChanged={async (msg) => { toast(msg); await refresh() }} />}
    </div>
  )
}

type Outlook = {
  spent: number; forecast: number; usual: number; months_compared: number
  unusual: { category: string; so_far: number; usual: number }[]
}
type Repeat = { key: string; merchant: string; category: string; every: string; amount: number
  usual: number; per_month: number; next_due: string; went_up: boolean }

/** This month against the usual months, where it will end, and repeat payments.
 *  Re-asked whenever the month's entries change, so a new entry shows at once. */
function Insights({ version }: { version: unknown }) {
  const [data, setData] = useState<{ outlook: Outlook; recurring: Repeat[]; recurring_per_month: number } | null>(null)
  useEffect(() => {
    let live = true
    api<{ outlook: Outlook; recurring: Repeat[]; recurring_per_month: number }>('/api/expenses/insights')
      .then((d) => { if (live) setData(d) })
      .catch(() => { /* optional extras: the page works without them */ })
    return () => { live = false }
  }, [version])
  if (!data) return null
  const o = data.outlook
  const rec = data.recurring.slice(0, 6)
  return (
    <>
      {o.months_compared > 0 && (
        <div className="card exp-insight">
          <div className="exp-h">This month</div>
          <div className="exp-big tabnum">{money(o.spent)}
            {o.forecast > o.spent && <span className="exp-fc">≈ {money(o.forecast)} by month end</span>}</div>
          <div className="exp-usual">Usual: {money(o.usual)} · compared with {o.months_compared} month{o.months_compared === 1 ? '' : 's'}</div>
          {o.unusual.slice(0, 2).map((c) => (
            <div key={c.category} className="exp-alert">
              <b>{c.category} {money(c.so_far)}</b> · {c.usual > 0 ? `${(c.so_far / c.usual).toFixed(1)}× your usual ${money(c.usual)}` : 'more than usual'}
            </div>
          ))}
        </div>
      )}
      {rec.length > 0 && (
        <div className="card exp-repeat">
          <div className="exp-h exp-h-row"><span>Repeat payments</span><b className="tabnum">{money(data.recurring_per_month)} / month</b></div>
          {rec.map((r) => (
            <div key={r.key} className="exp-rep">
              <span className="exp-cat-ic" style={{ background: `color-mix(in srgb, ${catMeta(r.category).c} 16%, #fff)` }}>{catMeta(r.category).e}</span>
              <span className="exp-row-main">
                <b>{r.merchant}{r.went_up && <span className="exp-up">up from {money(r.usual)}</span>}</b>
                <small>{r.every[0].toUpperCase() + r.every.slice(1)}{r.every !== 'monthly' ? ` · ${money(r.per_month)} a month` : ''} · next {fmtDate(r.next_due)}</small>
              </span>
              <span className="exp-row-amt tabnum">{money(r.amount)}</span>
            </div>
          ))}
        </div>
      )}
    </>
  )
}

/** One day: its entries (edit / delete each) and a form to add or edit one. */
function DayPopup({ date, items, editId, onClose, onDate, onChanged }: {
  date: string; items: Expense[]; onClose: () => void; onDate: (d: string) => void
  /** Open with this entry already in the form (it was picked in search). */
  editId?: number | null
  onChanged: (msg: string) => Promise<void>
}) {
  const [editing, setEditing] = useState<Expense | null>(null)
  const [kind, setKind] = useState<'expense' | 'income'>('expense')
  const [amount, setAmount] = useState('')
  const [category, setCategory] = useState('Food')
  const [method, setMethod] = useState('UPI')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  // The category the note most likely belongs to, learnt from past entries.
  // Pre-selected only until the person picks one themselves.
  const [suggested, setSuggested] = useState<string | null>(null)
  const [picked, setPicked] = useState(false)
  const cats = kind === 'income' ? INC_CATS : EXP_CATS

  useEffect(() => {
    const text = note.trim()
    if (kind !== 'expense' || editing || text.length < 3) { setSuggested(null); return }
    let live = true
    const t = window.setTimeout(() => {
      api<{ suggestion: { category: string } | null }>(`/api/expenses/suggest?note=${encodeURIComponent(text)}`)
        .then((r) => {
          if (!live) return
          const c = r.suggestion?.category
          const ok = c && EXP_CATS.includes(c) ? c : null
          setSuggested(ok)
          if (ok && !picked) setCategory(ok)
        })
        .catch(() => { /* a hint only: typing goes on without it */ })
    }, 350)
    return () => { live = false; window.clearTimeout(t) }
  }, [note, kind, editing, picked])

  const reset = () => { setEditing(null); setKind('expense'); setAmount(''); setCategory('Food'); setMethod('UPI'); setNote(''); setPicked(false); setSuggested(null) }
  const edit = (e: Expense) => {
    setEditing(e); setKind(e.kind === 'income' ? 'income' : 'expense'); setAmount(String(e.amount))
    setCategory(e.category); setMethod(e.method || 'UPI'); setNote(e.note || '')
  }
  useEffect(() => {
    const e = editId ? items.find((x) => x.id === editId) : undefined
    if (e) edit(e)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editId])

  async function save() {
    setBusy(true)
    const body = { kind, amount: Number(amount), category, method, txn_date: date, note }
    try {
      if (editing) await api(`/api/expenses/${editing.id}`, { method: 'PUT', body })
      else await api('/api/expenses', { method: 'POST', body })
      await onChanged(editing ? 'Entry updated' : `${kind === 'income' ? 'Income' : 'Expense'} added`)
      reset()
    } catch (e) { await onChanged(errorMessage(e)) }
    finally { setBusy(false) }
  }
  async function del(e: Expense) {
    if (!window.confirm(`Delete ${e.category} ${money(e.amount)}?`)) return
    try { await api(`/api/expenses/${e.id}`, { method: 'DELETE' }); if (editing?.id === e.id) reset(); await onChanged('Entry deleted') }
    catch (err) { await onChanged(errorMessage(err)) }
  }

  const out = items.filter((e) => e.kind !== 'income').reduce((a, e) => a + Number(e.amount), 0)
  const inc = items.filter((e) => e.kind === 'income').reduce((a, e) => a + Number(e.amount), 0)

  return (
    <Sheet title={dayLabel(date) === fmtDate(date) ? fmtDate(date) : `${dayLabel(date)} · ${fmtDate(date)}`} onClose={onClose}>
      <div className="exp-pop-date">
        <Field label="Day"><DateField value={date} onChange={(v) => v && onDate(v)} /></Field>
        <div className="exp-pop-sum">
          <span className="o">Spent <b>{money(out)}</b></span>
          <span className="i">Earned <b>{money(inc)}</b></span>
        </div>
      </div>

      {items.length > 0 && (
        <div className="exp-pop-list">
          {items.map((e) => (
            <div key={e.id} className={`exp-pop-item${editing?.id === e.id ? ' on' : ''}`}>
              <span className="exp-cat-ic" style={{ background: `color-mix(in srgb, ${catMeta(e.category).c} 16%, #fff)` }}>{catMeta(e.category).e}</span>
              <span className="exp-row-main"><b>{e.category}</b><small>{e.method || '—'}{e.note ? ` · ${e.note}` : ''}</small></span>
              <span className={`exp-row-amt tabnum${e.kind === 'income' ? ' inc' : ''}`}>{e.kind === 'income' ? '+' : '−'}{money(e.amount)}</span>
              <ActionIcon label="Edit" onClick={() => edit(e)}>{ActIc.edit}</ActionIcon>
              <ActionIcon label="Delete" danger onClick={() => del(e)}>{ActIc.trash}</ActionIcon>
            </div>
          ))}
        </div>
      )}

      <div className="exp-pop-form">
        <div className="exp-pop-h">{editing ? `Edit ${editing.category}` : items.length ? 'Add another' : 'Add an entry'}
          {editing && <button className="linkish" onClick={reset}>Cancel edit</button>}</div>
        <Segment value={kind} onChange={(v) => { setKind(v); setCategory(v === 'income' ? 'Salary' : 'Food') }}
          options={[{ value: 'expense', label: '− Expense' }, { value: 'income', label: '+ Income' }]} />
        <div className="row2" style={{ marginTop: 12 }}>
          <Field label="Amount"><Money value={amount} onChange={setAmount} /></Field>
          <Field label="Paid by">
            <select className="select" value={method} onChange={(e) => setMethod(e.target.value)}>{METHODS.map((x) => <option key={x}>{x}</option>)}</select>
          </Field>
        </div>
        <Field label="Category">
          <div className="exp-catpick">
            {cats.map((c) => (
              <button key={c} type="button" className={`exp-catbtn${category === c ? ' on' : ''}`} style={{ '--cc': catMeta(c).c } as React.CSSProperties}
                onClick={() => { setCategory(c); setPicked(true) }}><span>{catMeta(c).e}</span>{c}</button>
            ))}
          </div>
        </Field>
        <Field label="Note (optional)"><input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Lunch with team" /></Field>
        {suggested && suggested !== category && (
          <button type="button" className="exp-suggest" onClick={() => { setCategory(suggested); setPicked(true) }}>
            {catMeta(suggested).e} Looks like {suggested} · use it
          </button>
        )}
        {suggested && suggested === category && !picked && (
          <div className="exp-usual" style={{ margin: '-4px 0 10px' }}>{catMeta(suggested).e} {suggested} picked from your note. Tap another category to change it.</div>
        )}
        <button className="btn block" onClick={save} disabled={busy || !amount || Number(amount) <= 0}>
          {busy ? 'Saving…' : editing ? 'Save changes' : `Add ${kind}`}
        </button>
        {editing && <HistoryLink entity="expense" id={editing.id} label={`${editing.category} ${editing.amount}`} block />}
      </div>
    </Sheet>
  )
}
