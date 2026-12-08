import { useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { useResource } from '../useResource'
import { useToast } from '../toast'
import { Sheet, Field } from '../ui'
import { HistoryLink, ModuleScreen } from './Scaffold'
import type { VaultItem } from '../types'
import { useOpenTarget } from '../openTarget'

const CATS = ['Login', 'Banking', 'Card', 'Email', 'Social', 'Work', 'Wifi', 'Other']
// Per-category tile colour (password-manager style).
const CAT_COLOR: Record<string, string> = {
  Login: '#6366f1', Banking: '#10b981', Card: '#ec4899', Email: '#0ea5e9',
  Social: '#8b5cf6', Work: '#64748b', Wifi: '#14b8a6', Other: '#f59e0b',
}
const colorFor = (c?: string | null) => CAT_COLOR[c || ''] || '#64748b'

export default function Vault() {
  const { items, loading, refresh, create, update, remove, error, reload} = useResource<VaultItem>('/api/vault')
  const toast = useToast()
  const [edit, setEdit] = useState<VaultItem | null | 'new'>(null)
  useOpenTarget('vault', items, loading, setEdit)
  const [revealed, setRevealed] = useState<Record<number, string>>({})
  // Bumped after a save or delete: the health check is rate limited, so it is
  // asked on open and after changes, not on every refresh.
  const [checked, setChecked] = useState(0)

  async function reveal(id: number) {
    if (revealed[id]) { setRevealed((r) => { const n = { ...r }; delete n[id]; return n }); return }
    try {
      const { password } = await api<{ password: string }>(`/api/vault/${id}/reveal`, { method: 'POST' })
      setRevealed((r) => ({ ...r, [id]: password }))
      // A revealed password does not stay on screen (and in memory) for as long
      // as the tab is open; it hides itself after a minute.
      window.setTimeout(() => setRevealed((r) => {
        if (r[id] !== password) return r
        const n = { ...r }; delete n[id]; return n
      }), 60_000)
    } catch (e) { toast(errorMessage(e, 'Cannot reveal')) }
  }

  // Failures used to be unhandled rejections: nothing was said and the sheet
  // just sat there, so a refused save looked like a button that did nothing.
  async function save(body: Partial<VaultItem> & { password?: string }) {
    try {
      if (edit === 'new') { await create(body); toast('Saved to vault') }
      else if (edit) { await update(edit.id, body); toast('Updated') }
      setEdit(null); setChecked((n) => n + 1)
    } catch (e) { toast(errorMessage(e, 'Could not save')) }
  }
  async function del(id: number) {
    try { await remove(id); toast('Deleted'); setEdit(null); setChecked((n) => n + 1) }
    catch (e) { toast(errorMessage(e, 'Could not delete')) }
  }

  return (
    <ModuleScreen mod="vault" sub="AES-256 encrypted" grid
      stats={[
        { label: 'Items', value: String(items.length) },
        { label: 'With password', value: String(items.filter((v) => v.has_password).length) },
      ]} before={items.some((v) => v.has_password) ? <PasswordHealth version={checked} onOpen={(id) => { const v = items.find((x) => x.id === id); if (v) setEdit(v) }} /> : null}
      loading={loading} empty={items.length === 0} onAdd={() => setEdit('new')} error={error} onRetry={reload} onRefresh={refresh}>
      {items.map((v) => {
        const col = colorFor(v.category)
        const letter = (v.title || '?').trim().charAt(0).toUpperCase()
        const shown = revealed[v.id]
        return (
          <div key={v.id}>
            <div className="vcard">
              <button className="vcard-hit" onClick={() => setEdit(v)}>
                <div className="vault-avatar" style={{ background: `linear-gradient(135deg, ${col}, color-mix(in srgb, ${col} 62%, #000))` }}>{letter}</div>
                <div className="vcard-main">
                  <div className="vcard-title">{v.title}</div>
                  <div className="vcard-sub">{v.username || 'No username'}</div>
                </div>
              </button>
              {v.category && <span className="pill muted vcard-cat">{v.category}</span>}
              {v.has_password && <button className="btn ghost sm" onClick={() => reveal(v.id)}>{shown ? 'Hide' : 'Reveal'}</button>}
            </div>
            {shown && (
              <div className="reveal-box">
                <span className="mono">{shown}</span>
                <button className="reveal-copy" onClick={() => { navigator.clipboard?.writeText(shown); toast('Password copied') }}>Copy</button>
              </div>
            )}
          </div>
        )
      })}
      {edit && <VaultForm initial={edit === 'new' ? null : edit} onSave={save} onDelete={del} onClose={() => setEdit(null)} />}
    </ModuleScreen>
  )
}

function VaultForm({ initial, onSave, onDelete, onClose }: {
  initial: VaultItem | null; onSave: (b: Partial<VaultItem> & { password?: string }) => void; onDelete: (id: number) => void; onClose: () => void
}) {
  const [f, setF] = useState<Partial<VaultItem> & { password?: string }>(initial || { category: 'Login' })
  const [showPw, setShowPw] = useState(false)
  const set = (k: string, v: unknown) => setF((p) => ({ ...p, [k]: v }))
  return (
    <Sheet title={initial ? 'Edit item' : 'Add to vault'} onClose={onClose}>
      <Field label="Title"><input className="input" value={f.title || ''} onChange={(e) => set('title', e.target.value)} placeholder="Gmail" /></Field>
      <div className="row2">
        <Field label="Username / email"><input className="input" value={f.username || ''} onChange={(e) => set('username', e.target.value)} /></Field>
        <Field label="Category"><select className="select" value={f.category || 'Login'} onChange={(e) => set('category', e.target.value)}>{CATS.map((c) => <option key={c}>{c}</option>)}</select></Field>
      </div>
      <Field label="URL (optional)"><input className="input" value={f.url || ''} onChange={(e) => set('url', e.target.value)} placeholder="https://" /></Field>
      <Field label={initial ? 'Password (leave blank to keep)' : 'Password'}>
        <div className="pw-wrap">
          <input className="input" type={showPw ? 'text' : 'password'} autoComplete="new-password"
            value={f.password || ''} onChange={(e) => set('password', e.target.value)} placeholder="••••••••" />
          <button type="button" className="pw-toggle" onClick={() => setShowPw((s) => !s)}>{showPw ? 'Hide' : 'Show'}</button>
        </div>
        <button type="button" className="linkish" style={{ marginTop: 6 }}
          onClick={() => { set('password', strongPassword()); setShowPw(true) }}>Make a strong password</button>
      </Field>
      <button className="btn block" onClick={() => onSave(f)} disabled={!f.title}>{initial ? 'Save changes' : 'Save to vault'}</button>
      {initial && <HistoryLink entity="vault" id={initial.id} label={initial.title} block />}
      {initial && <button className="btn danger block" style={{ marginTop: 10 }} onClick={() => { if (window.confirm('Delete this item? This cannot be undone.')) onDelete(initial.id) }}>Delete item</button>}
    </Sheet>
  )
}

/** 16 characters from a crypto-random source, skipping look-alikes (0/O, 1/l). */
function strongPassword(len = 16): string {
  const chars = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%&*?-_'
  const out: string[] = []
  const buf = new Uint32Array(1)
  while (out.length < len) {
    crypto.getRandomValues(buf)
    // Reject the top sliver so every character is equally likely.
    if (buf[0] >= Math.floor(0x100000000 / chars.length) * chars.length) continue
    out.push(chars[buf[0] % chars.length])
  }
  return out.join('')
}

type Health = {
  score: number | null; checked: number; weak: number; reused: number
  items: { id: number; title: string; score: number; label: string; reasons: string[]; reused_with: number[] }[]
}

/** Weak and reused passwords. Measured on the server that holds them; only
 *  names and reasons come back, never a password. */
function PasswordHealth({ version, onOpen }: { version: number; onOpen: (id: number) => void }) {
  const [h, setH] = useState<Health | null>(null)
  const [all, setAll] = useState(false)
  useEffect(() => {
    let live = true
    api<Health>('/api/vault/health').then((d) => { if (live) setH(d) }).catch(() => { /* rate limited or offline: hide */ })
    return () => { live = false }
  }, [version])
  if (!h || !h.checked) return null
  const names = new Map(h.items.map((i) => [i.id, i.title]))
  const bad = h.items.filter((i) => i.score < 3 || i.reused_with.length)
    .sort((a, b) => a.score - b.score || b.reused_with.length - a.reused_with.length)
  const fine = h.checked - bad.length
  const shown = all ? bad : bad.slice(0, 5)
  return (
    <div className="card plan-card">
      <div className="plan-h">Password health</div>
      <div className="vh-top">
        <span className={`vh-score${(h.score ?? 0) >= 80 ? ' ok' : (h.score ?? 0) >= 50 ? ' mid' : ''}`}>{h.score ?? 0}</span>
        <span className="plan-main">
          <b>{fine} of {h.checked} passwords are fine</b>
          <small>{h.weak} weak · {h.reused} used on more than one site</small>
        </span>
      </div>
      {shown.map((i) => {
        const tag = i.score <= 1 ? i.label : i.reused_with.length ? 'Reused' : 'Could be stronger'
        const why = i.reused_with.length
          ? `Same as ${i.reused_with.map((j) => names.get(j) || 'another item').slice(0, 3).join(', ')}`
          : i.reasons[0] || ''
        return (
          <button key={i.id} type="button" className="plan-row" onClick={() => onOpen(i.id)}>
            <span className={`vh-tag${i.score <= 1 ? ' bad' : ''}`}>{tag}</span>
            <span className="plan-main"><b>{i.title}</b>{why && <small>{why}</small>}</span>
            <span className="vh-change">Change</span>
          </button>
        )
      })}
      {bad.length > 5 && <button className="linkish" onClick={() => setAll((a) => !a)}>{all ? 'Show fewer' : `Show all ${bad.length}`}</button>}
      <p className="plan-sub" style={{ margin: '6px 0 0' }}>Checked on your SafeNest server. Nothing is sent anywhere else.</p>
    </div>
  )
}
