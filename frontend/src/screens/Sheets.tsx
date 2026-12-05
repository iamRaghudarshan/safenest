// Sheets — a launcher for the spreadsheets, not a second Documents.
//
// Every .xlsx and .csv in Documents, newest edit first, plus New. Uploading
// still happens in Documents (where folders, categories and expiry dates
// live); this screen exists because "where is that Excel file" should not
// mean scrolling past passports and policies to find it. Tapping one opens
// the editor; a kind the editor cannot open (the 1990s binary .xls) says why
// and offers the download instead.
import { IcSheet } from '../icons'
import { useCallback, useEffect, useState } from 'react'
import { api, errorMessage } from '../api'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { Sheet, Field, MoreMenu, ActIc } from '../ui'
import { formatBytes } from '../maintenance'
import type { DocumentItem } from '../types'

/** "2 h ago", "yesterday", "12 Nov" — the way a file list talks about time. */
function ago(iso: string | null): string {
  if (!iso) return ''
  const t = new Date(iso).getTime()
  if (Number.isNaN(t)) return ''
  const s = Math.max(0, (Date.now() - t) / 1000)
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.round(s / 60)} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  if (s < 172800) return 'yesterday'
  const d = new Date(t)
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })
}

/** Why a spreadsheet cannot be edited here, by extension. The server is the
 *  authority (sheet_editable); this only words the common cases. */
function whyNot(ext: string): string {
  const e = (ext || '').toLowerCase()
  if (e === 'xls') return 'Old .xls format — save it as .xlsx in Excel to edit it here'
  if (e === 'ods' || e === 'numbers') return `.${e} — export it as .xlsx to edit it here`
  return 'Download to open'
}

export default function Sheets() {
  const { go } = useNav()
  const { can } = useAuth()
  const toast = useToast()
  const [items, setItems] = useState<DocumentItem[]>([])
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [q, setQ] = useState('')
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const [busy, setBusy] = useState(false)
  const canCreate = can('documents')

  const load = useCallback(async () => {
    setLoading(true); setErr('')
    try {
      const d = await api<{ items: DocumentItem[] }>('/api/sheets')
      setItems(d.items || [])
    } catch (e) {
      // A 404 here is the one case worth its own words: the server is older
      // than this app and has no /api/sheets yet.
      setErr(errorMessage(e).includes('404') || (e as { status?: number })?.status === 404
        ? 'Your SafeNest on the computer needs updating before spreadsheets can be edited here.'
        : errorMessage(e))
      setItems([])
    } finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load])

  async function create() {
    setBusy(true)
    try {
      const r = await api<{ item: DocumentItem }>('/api/sheets', {
        method: 'POST', body: { title: title.trim() || 'Untitled spreadsheet' } })
      setCreating(false); setTitle('')
      go(`sheet:${r.item.id}`)
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  // A spreadsheet is a file, so removing one sends it to the Files recycle bin,
  // where it can be restored.
  async function trash(d: DocumentItem) {
    if (!window.confirm(`Move "${d.title}" to the recycle bin?`)) return
    try {
      await api('/api/documents/' + d.id, { method: 'DELETE' })
      setItems((xs) => xs.filter((x) => x.id !== d.id))
      toast('Moved to recycle bin')
    } catch (e) { toast(errorMessage(e)) }
  }

  const shown = q.trim()
    ? items.filter((d) => d.title.toLowerCase().includes(q.trim().toLowerCase()))
    : items

  return (
    <div className="screen mod-screen" style={{ '--mod': 'var(--c-sheets)' } as React.CSSProperties}>
      {/* The same banner as Files and Media, in teal. */}
      <section className="files-band sheets-band">
        <div className="fb-title">
          <span className="fb-ic"><IcSheet /></span>
          <div><h1>Sheets</h1><span>{loading ? 'Loading…' : `${items.length} spreadsheet${items.length === 1 ? '' : 's'} · saves as you type`}</span></div>
        </div>
        <label className="fb-search">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input placeholder="Search spreadsheets" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search spreadsheets" />
          {q && <button className="fb-clear" onClick={() => setQ('')} aria-label="Clear search">✕</button>}
        </label>
        <button className="fb-btn" onClick={() => go('documents')}>{ActIc.folder} Files</button>
        {canCreate && (
          <button className="fb-new" onClick={() => setCreating(true)}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
            New spreadsheet
          </button>
        )}
      </section>

      {err ? (
        <div className="empty"><div className="big">▦</div>{err}</div>
      ) : loading ? (
        <div className="spinner" />
      ) : shown.length === 0 ? (
        <div className="empty">
          <div className="big">▦</div>
          {q ? 'Nothing matches that.' : (
            <>
              No spreadsheets yet.<br />
              <span style={{ fontSize: 13 }}>Tap <b>New</b> to start one, or upload an Excel file in Files and it will appear here.</span>
            </>
          )}
          {!q && canCreate && (
            <div style={{ marginTop: 16, display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
              <button className="btn" onClick={() => setCreating(true)}>＋ New spreadsheet</button>
              <button className="btn ghost" onClick={() => go('documents')}>Open Files</button>
            </div>
          )}
        </div>
      ) : (
        <div className="list sheets-list">
          {shown.map((d) => {
            const ok = !!d.sheet_editable
            const ext = (d.ext || '').toUpperCase()
            return (
              <div key={d.id} className="sheet-row">
              <button className={`sheet-item${ok ? '' : ' off'}`}
                onClick={() => ok ? go(`sheet:${d.id}`) : go('documents')}
                title={ok ? 'Edit' : whyNot(d.ext)}>
                <span className={`sheet-badge ${(d.ext || '').toLowerCase()}`}>{ext}</span>
                <span className="sheet-txt">
                  <span className="sheet-title">{d.title}</span>
                  <span className="sheet-sub">
                    {ok ? `Edited ${ago(d.updated_at || d.created_at)}` : whyNot(d.ext)}
                    {d.size_bytes ? ` · ${formatBytes(d.size_bytes)}` : ''}
                    {(d.ext || '').toLowerCase() === 'csv' || (d.ext || '').toLowerCase() === 'tsv' ? ' · values only' : ''}
                  </span>
                </span>
                <span className="sheet-go">{ok ? 'Edit ›' : 'Files ›'}</span>
              </button>
              {canCreate && (
                <span className="sheet-more">
                  <MoreMenu label={`Actions for ${d.title}`} items={[
                    ok && { label: 'Open', icon: ActIc.edit, onClick: () => go(`sheet:${d.id}`) },
                    { label: 'Show in Files', icon: ActIc.folder, onClick: () => go('documents') },
                    { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: () => trash(d) },
                  ]} />
                </span>
              )}
              </div>
            )
          })}
        </div>
      )}

      {creating && (
        <Sheet title="New spreadsheet" onClose={() => setCreating(false)}>
          <Field label="Name">
            <input className="input" autoFocus value={title} placeholder="Household budget"
              onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !busy) create() }} />
          </Field>
          <p className="form-hint">It is filed in Documents as an .xlsx, so you can download it and open it in Excel any time.</p>
          <button className="btn" disabled={busy} onClick={create} style={{ width: '100%' }}>
            {busy ? 'Creating…' : 'Create and open'}
          </button>
        </Sheet>
      )}
    </div>
  )
}
