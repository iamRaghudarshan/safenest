// Admin support inbox: the ticket list on the left, the open conversation on the
// right (stacked on a phone). Replying emails the customer and moves the ticket
// to "Waiting on customer"; customers raise tickets from the website.
import { useCallback, useEffect, useState } from 'react'
import { fmtDateTime } from '../format'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { ADM, AdmIc, AdminBand, AdmChips } from '../adminKit'

interface Msg { id: number; author: string; author_name: string; body: string; at: string }
interface Tkt {
  id: number; subject: string; status: string; priority: string
  name: string; email: string; source: string; created_at: string; updated_at: string
  licence_key?: string | null; messages?: Msg[]
}

type Tab = 'open' | 'pending' | 'closed' | 'all'
const ST_LABEL: Record<string, string> = { open: 'Open', pending: 'Waiting on customer', closed: 'Solved' }
const ST_COLOR: Record<string, string> = { open: ADM.support, pending: '#B45309', closed: '#475569' }

export default function Tickets() {
  const toast = useToast()
  const [all, setAll] = useState<Tkt[] | null>(null)
  const [tab, setTab] = useState<Tab>('open')
  const [q, setQ] = useState('')
  const [openId, setOpenId] = useState<number | null>(null)

  const load = useCallback(async () => {
    try { setAll((await api<{ tickets: Tkt[] }>('/api/admin/tickets')).tickets) }
    catch (e) { toast(errorMessage(e, 'Could not load tickets')) }
  }, [toast])
  useEffect(() => { load() }, [load])

  const count = (s: string) => (all || []).filter((t) => t.status === s).length
  const needle = q.trim().toLowerCase()
  const shown = (all || []).filter((t) => (tab === 'all' || t.status === tab)
    && (!needle || `${t.subject} ${t.name} ${t.email}`.toLowerCase().includes(needle)))

  // Keep a ticket open when it is in view; otherwise open the first one, so the
  // right-hand side is never an empty box on a wide screen.
  const current = shown.find((t) => t.id === openId) ? openId : (shown[0]?.id ?? null)

  return (
    <div className="screen adm" style={{ ['--ac' as string]: ADM.support }}>
      <AdminBand color={ADM.support} icon={AdmIc.support} title="Support"
        sub={all ? `${count('open')} open. Replies go to the customer by email.` : 'Loading…'}
        search={{ value: q, onChange: setQ, placeholder: 'Search subject, name or email', label: 'Search tickets' }} />

      <AdmChips color={ADM.support} label="Filter tickets" value={tab} onChange={setTab} items={[
        { key: 'open', label: 'Open', n: all ? count('open') : null },
        { key: 'pending', label: 'Waiting on customer', n: all ? count('pending') : null },
        { key: 'closed', label: 'Solved', n: all ? count('closed') : null },
        { key: 'all', label: 'All', n: all ? all.length : null },
      ]} />

      {!all ? <div className="spinner" /> : (
        <div className="adm-inbox">
          <section className="adm-card adm-tlist" aria-label="Tickets">
            {shown.length === 0 ? (
              <div className="adm-empty">{needle ? `Nothing matches “${q}”.` : tab === 'open' ? 'No open tickets. All caught up.' : 'Nothing here.'}</div>
            ) : shown.map((t) => (
              <button key={t.id} className={`adm-ti${t.id === current ? ' on' : ''}`} onClick={() => setOpenId(t.id)}>
                <div className="adm-ti-top"><b>{t.subject}</b><small>{fmtDateTime(t.updated_at)}</small></div>
                <div className="adm-ti-who">{t.name} · {t.email}</div>
                <div className="adm-ti-tags">
                  <span className="adm-tag" style={{ ['--tg' as string]: '#1D4ED8' }}>{t.source === 'web' ? 'Website' : 'In the app'}</span>
                  <span className="adm-tag" style={{ ['--tg' as string]: ST_COLOR[t.status] || '#475569' }}>{ST_LABEL[t.status] || t.status}</span>
                  {t.priority === 'high' && <span className="adm-tag" style={{ ['--tg' as string]: '#DC2626' }}>Urgent</span>}
                </div>
              </button>
            ))}
          </section>
          {current != null
            ? <Conversation key={current} id={current} onChanged={load} />
            : <section className="adm-card adm-convo"><div className="adm-empty">Pick a ticket to read it.</div></section>}
        </div>
      )}
    </div>
  )
}

function Conversation({ id, onChanged }: { id: number; onChanged: () => void }) {
  const toast = useToast()
  const [t, setT] = useState<Tkt | null>(null)
  const [reply, setReply] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try { setT(await api<Tkt>(`/api/admin/tickets/${id}`)) }
    catch (e) { toast(errorMessage(e, 'Could not load the ticket')) }
  }, [id, toast])
  useEffect(() => { load() }, [load])

  async function sendReply() {
    if (!reply.trim()) return
    setBusy(true)
    try {
      await api(`/api/admin/tickets/${id}/reply`, { method: 'POST', body: { body: reply.trim(), status: 'pending' } })
      setReply(''); toast('Reply sent. The customer has been emailed.'); await load(); onChanged()
    } catch (e) { toast(errorMessage(e, 'Could not send')) } finally { setBusy(false) }
  }
  async function setStatus(status: string, msg: string) {
    setBusy(true)
    try { await api(`/api/admin/tickets/${id}/status`, { method: 'POST', body: { status } }); toast(msg); await load(); onChanged() }
    catch (e) { toast(errorMessage(e, 'Could not update')) } finally { setBusy(false) }
  }

  if (!t) return <section className="adm-card adm-convo"><div className="spinner" /></section>
  return (
    <section className="adm-card adm-convo" aria-label="Conversation">
      <header className="adm-convo-h">
        <div>
          <h2>{t.subject}</h2>
          <small>From {t.name} &lt;{t.email}&gt; · Ticket #{t.id}{t.licence_key ? ` · key ${t.licence_key}` : ''}</small>
        </div>
        {t.status !== 'pending' && t.status !== 'closed' && (
          <button className="adm-mini-btn" style={{ ['--ac' as string]: '#B45309' }} disabled={busy} onClick={() => setStatus('pending', 'Marked as waiting on customer')}>Waiting on customer</button>
        )}
        {t.status !== 'closed'
          ? <button className="adm-mini-btn" style={{ ['--ac' as string]: '#15803D' }} disabled={busy} onClick={() => setStatus('closed', 'Marked as solved')}>Mark as solved</button>
          : <button className="adm-mini-btn" disabled={busy} onClick={() => setStatus('open', 'Ticket reopened')}>Reopen</button>}
      </header>
      <div className="adm-msgs">
        {(t.messages || []).map((m) => {
          const mine = m.author !== 'customer'
          return (
            <div key={m.id} className={`adm-msg${mine ? ' me' : ''}`}>
              <span className="adm-avatar" style={{ background: mine ? ADM.support : '#F472B6', width: 32, height: 32, fontSize: 12 }}>
                {(m.author_name || '?').trim().charAt(0).toUpperCase()}
              </span>
              <div className="adm-bub"><small>{m.author_name} · {m.at}</small><p>{m.body}</p></div>
            </div>
          )
        })}
      </div>
      <footer className="adm-compose">
        <label htmlFor={`reply-${id}`}>Reply · emailed to {t.email}</label>
        <textarea id={`reply-${id}`} value={reply} onChange={(e) => setReply(e.target.value)} placeholder="Write your reply…" />
        <div className="adm-compose-foot">
          <small>Sending moves the ticket to “Waiting on customer”.</small>
          <button className="adm-solid" disabled={busy || !reply.trim()} onClick={sendReply}>{busy ? 'Sending…' : 'Send reply'}</button>
        </div>
      </footer>
    </section>
  )
}
