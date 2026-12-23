// Admin email settings: the mail account SafeNest sends from (licence keys,
// sign-in codes, broadcasts) and who receives the website alerts, with CC and
// BCC. The password is stored encrypted server-side and never sent back.
import { useCallback, useEffect, useState, type KeyboardEvent } from 'react'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { useAuth } from '../auth'
import { ADM, AdmIc, AdminBand } from '../adminKit'

interface Mail {
  enabled: boolean; host: string; port: number; username: string
  from_addr: string; from_name: string; security: string; has_password: boolean
  alert_to: string; alert_cc: string; alert_bcc: string
  address_alerts?: boolean
}
interface LogItem { id: number; to: string; cc?: string; bcc?: string; subject: string; kind: string; status: string; error: string | null; at: string; sent_at: string | null }

// Picking a provider fills in the server details; "Other" shows them.
const PROVIDERS = {
  gmail: { label: 'Gmail', host: 'smtp.gmail.com', port: 587, security: 'tls', help: 'Use a Gmail app password (Google Account → Security → App passwords), not your normal password.' },
  outlook: { label: 'Outlook', host: 'smtp.office365.com', port: 587, security: 'tls', help: 'Use your Outlook or Microsoft 365 address. Some accounts need an app password.' },
  zoho: { label: 'Zoho', host: 'smtp.zoho.com', port: 587, security: 'tls', help: 'Use your Zoho Mail address. Accounts in India may need smtp.zoho.in under Other.' },
} as const
type Prov = keyof typeof PROVIDERS | 'other'
const providerOf = (host: string): Prov =>
  (Object.keys(PROVIDERS) as (keyof typeof PROVIDERS)[]).find((k) => PROVIDERS[k].host === host.trim().toLowerCase()) || (host ? 'other' : 'gmail')

const looksLikeEmail = (s: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(s)
const split = (s: string) => (s || '').split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean)

/** Addresses as removable tags. Stored as one comma-separated string. */
function AddressTags({ id, value, onChange, placeholder }: { id: string; value: string; onChange: (v: string) => void; placeholder: string }) {
  const [draft, setDraft] = useState('')
  const [bad, setBad] = useState(false)
  const list = split(value)
  const commit = () => {
    const parts = split(draft)
    if (!parts.length) return
    const wrong = parts.find((p) => !looksLikeEmail(p))
    if (wrong) { setBad(true); return }
    const merged = [...list]
    parts.forEach((p) => { if (!merged.some((m) => m.toLowerCase() === p.toLowerCase())) merged.push(p) })
    onChange(merged.join(', ')); setDraft(''); setBad(false)
  }
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' || e.key === ',' || e.key === ';') { e.preventDefault(); commit() }
    else if (e.key === 'Backspace' && !draft && list.length) onChange(list.slice(0, -1).join(', '))
  }
  return (
    <>
      <div className="adm-tags" style={bad ? { borderColor: '#dc2626' } : undefined}>
        {list.map((a) => (
          <span className="adm-tagchip" key={a}>{a}
            <button type="button" aria-label={`Remove ${a}`} onClick={() => onChange(list.filter((x) => x !== a).join(', '))}>✕</button>
          </span>
        ))}
        <input id={id} value={draft} placeholder={list.length ? 'Add another' : placeholder} autoCapitalize="off" autoComplete="off"
          onChange={(e) => { setDraft(e.target.value); setBad(false) }} onKeyDown={onKey} onBlur={commit} />
      </div>
      {bad && <span style={{ fontSize: 12, color: '#dc2626', fontWeight: 600 }}>That doesn’t look like an email address.</span>}
    </>
  )
}

export default function MailSettings() {
  const toast = useToast()
  const { user } = useAuth()
  const [f, setF] = useState<Mail | null>(null)
  const [prov, setProv] = useState<Prov>('gmail')
  const [pw, setPw] = useState('')
  const [testTo, setTestTo] = useState('')
  const [busy, setBusy] = useState('')
  const [log, setLog] = useState<{ queued: number; items: LogItem[] } | null>(null)

  const load = useCallback(async () => {
    try { const m = await api<Mail>('/api/admin/mail'); setF(m); setProv(providerOf(m.host)) }
    catch (e) { toast(errorMessage(e, 'Could not load email settings')) }
    try { setLog(await api<{ queued: number; items: LogItem[] }>('/api/admin/mail/log')) } catch { /* not critical */ }
  }, [toast])
  useEffect(() => { load() }, [load])

  const set = (k: keyof Mail, v: unknown) => setF((p) => (p ? { ...p, [k]: v } : p))
  const pick = (p: Prov) => {
    setProv(p)
    if (p !== 'other') setF((x) => x ? { ...x, host: PROVIDERS[p].host, port: PROVIDERS[p].port, security: PROVIDERS[p].security } : x)
  }

  async function save() {
    if (!f) return
    setBusy('save')
    try {
      const body: Record<string, unknown> = { ...f, from_addr: f.from_addr || f.username }
      if (pw) body.password = pw.replace(/\s+/g, '')
      const next = await api<Mail>('/api/admin/mail', { method: 'PUT', body })
      setF(next); setPw(''); toast('Email settings saved'); load()
    } catch (e) { toast(errorMessage(e, 'Could not save')) } finally { setBusy('') }
  }
  async function test() {
    setBusy('test')
    try {
      const r = await api<{ sent_to: string }>('/api/admin/mail/test', { method: 'POST', body: { to: testTo.trim() } })
      toast(`Test email sent to ${r.sent_to}`); load()
    } catch (e) { toast(errorMessage(e, 'The test failed. Check the address and app password.')) } finally { setBusy('') }
  }

  if (!f) return <div className="screen"><div className="spinner" /></div>

  const last = log?.items.find((i) => i.status !== 'queued')
  const ok = f.enabled && f.host && f.from_addr && last?.status !== 'failed'
  const pill = !f.enabled ? 'Sending is off' : !f.host ? 'Not set up' : last?.status === 'failed' ? 'Last send failed' : `Connected${last ? ` · last sent ${last.sent_at || last.at}` : ''}`

  return (
    <div className="screen adm" style={{ ['--ac' as string]: ADM.mail }}>
      <AdminBand color={ADM.mail} icon={AdmIc.mail} title="Email / SMTP" sub="The mail account SafeNest sends from, and who gets alerts.">
        <span className={`adm-pill${ok ? '' : ' off'}`}><i />{pill}</span>
      </AdminBand>

      <div className="adm-row">
        <div className="adm-main">
          <section className="adm-card" aria-label="Mail account" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div className="adm-card-head" style={{ marginBottom: 0 }}>
              <h2>Mail account</h2>
              <label className="adm-toggle" style={{ color: f.enabled ? '#15803d' : 'var(--ink-faint)' }}>
                <input type="checkbox" checked={f.enabled} onChange={(e) => set('enabled', e.target.checked)} />
                {f.enabled ? 'Sending is on' : 'Sending is off'}
              </label>
            </div>
            <div>
              <span className="adm-label">Provider</span>
              <div className="adm-seg" role="radiogroup" aria-label="Provider">
                {([...Object.keys(PROVIDERS), 'other'] as Prov[]).map((p) => (
                  <button key={p} type="button" role="radio" aria-checked={prov === p} className={prov === p ? 'on' : ''} onClick={() => pick(p)}>
                    {p === 'other' ? 'Other' : PROVIDERS[p].label}
                  </button>
                ))}
              </div>
              <p className="adm-hint" style={{ marginTop: 6 }}>{prov === 'other' ? 'Enter your mail server details below.' : PROVIDERS[prov].help}</p>
            </div>
            <div className="adm-fields">
              <label className="adm-f">Email address
                <input type="email" value={f.username} autoCapitalize="off" autoComplete="off" placeholder="you@gmail.com"
                  onChange={(e) => { const v = e.target.value; setF((x) => x ? { ...x, username: v, from_addr: !x.from_addr || x.from_addr === x.username ? v : x.from_addr } : x) }} />
              </label>
              <label className="adm-f">{prov === 'gmail' ? 'App password' : 'Password'}
                <input type="password" value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password"
                  placeholder={f.has_password ? '•••••••• saved' : 'Paste it here'} />
                <em>{f.has_password ? 'Saved and encrypted. Type a new one only to replace it.' : 'Stored encrypted on this computer.'}</em>
              </label>
              <label className="adm-f">Sender name<input value={f.from_name} onChange={(e) => set('from_name', e.target.value)} placeholder="SafeNest" /></label>
              <label className="adm-f">Send from<input type="email" value={f.from_addr} onChange={(e) => set('from_addr', e.target.value)} autoCapitalize="off" placeholder="Usually the same as the email address" /></label>
            </div>
            <details className="adm-details" open={prov === 'other'}>
              <summary>Server details: {f.host || 'not set'} · {f.port} · {f.security === 'ssl' ? 'SSL' : f.security === 'none' ? 'no encryption' : 'STARTTLS'}</summary>
              <div className="adm-fields" style={{ marginTop: 12 }}>
                <label className="adm-f">Server<input value={f.host} onChange={(e) => { set('host', e.target.value); setProv(providerOf(e.target.value)) }} autoCapitalize="off" placeholder="smtp.example.com" /></label>
                <label className="adm-f">Port<input type="number" value={f.port} onChange={(e) => set('port', Number(e.target.value) || 0)} /></label>
                <label className="adm-f">Security
                  <select value={f.security} onChange={(e) => set('security', e.target.value)}>
                    <option value="tls">STARTTLS (587)</option><option value="ssl">SSL/TLS (465)</option><option value="none">None</option>
                  </select>
                </label>
              </div>
            </details>
          </section>

          <section className="adm-card" aria-label="Website alerts" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <div><h2 className="adm-h2" style={{ margin: 0 }}>Website alerts</h2>
              <p className="adm-hint">Who is emailed when someone uses the contact form or asks for a licence. Press Enter after each address.</p></div>
            <div>
              <label className="adm-label" htmlFor="al-to">Send to <em>· empty means {f.from_addr || 'the Send from address'}</em></label>
              <AddressTags id="al-to" value={f.alert_to ?? ''} onChange={(v) => set('alert_to', v)} placeholder={f.from_addr || 'Add an address'} />
            </div>
            <div className="adm-fields">
              <div><label className="adm-label" htmlFor="al-cc">CC <em>· everyone sees</em></label>
                <AddressTags id="al-cc" value={f.alert_cc ?? ''} onChange={(v) => set('alert_cc', v)} placeholder="Add an address" /></div>
              <div><label className="adm-label" htmlFor="al-bcc">BCC <em>· hidden</em></label>
                <AddressTags id="al-bcc" value={f.alert_bcc ?? ''} onChange={(v) => set('alert_bcc', v)} placeholder="Add an address" /></div>
            </div>
            <label className="adm-toggle">
              <input type="checkbox" checked={f.address_alerts !== false} onChange={(e) => set('address_alerts', e.target.checked)} />
              Email a customer when their web address has been off for 2 days
            </label>
            <p className="adm-hint" style={{ margin: 0 }}>Sent once, only to customers who have their own address, so they know to switch their computer back on.</p>
          </section>

          <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
            <button className="adm-solid" disabled={busy === 'save'} onClick={save}>{busy === 'save' ? 'Saving…' : 'Save settings'}</button>
            <span style={{ flex: 1 }} />
            <input className="adm-f" style={{ height: 38, border: '1.5px solid var(--line)', borderRadius: 10, padding: '0 12px', font: 'inherit', fontSize: 14, minWidth: 200, background: 'var(--card)', color: 'var(--ink)' }}
              aria-label="Send the test to" type="email" value={testTo} onChange={(e) => setTestTo(e.target.value)} placeholder={user?.email || 'you@example.com'} autoCapitalize="off" />
            <button className="adm-outline" disabled={busy === 'test'} onClick={test}>{busy === 'test' ? 'Sending…' : 'Send a test email'}</button>
          </div>
        </div>

        <aside className="adm-side adm-card" aria-label="Recently sent">
          <div className="adm-card-head"><h2>Recently sent</h2>
            <button className="adm-link" onClick={load}>{log?.queued ? `${log.queued} waiting · refresh` : 'Refresh'}</button></div>
          {!log || log.items.length === 0 ? <p className="adm-hint">Nothing sent yet.</p> : (
            <div className="adm-feed">
              {log.items.slice(0, 12).map((m) => (
                <div className="adm-feed-i" key={m.id}>
                  <span className="adm-feed-ok" style={m.status === 'sent' ? { background: '#dcfce7', color: '#15803d' } : m.status === 'failed' ? { background: '#fee2e2', color: '#b91c1c' } : { background: '#fef3c7', color: '#b45309' }}>
                    {m.status === 'sent' ? '✓' : m.status === 'failed' ? '!' : '…'}
                  </span>
                  <div style={{ minWidth: 0 }}>
                    <b style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{m.subject}</b>
                    <small>to {m.to}{m.cc ? ` · cc ${m.cc}` : ''}{m.bcc ? ` · bcc ${m.bcc}` : ''} · {m.sent_at || m.at}</small>
                    {m.error && <small style={{ color: '#b91c1c' }}>{m.error}</small>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </aside>
      </div>
    </div>
  )
}
