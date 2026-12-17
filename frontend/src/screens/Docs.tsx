// Docs — a launcher for Word documents, the twin of Sheets.tsx.
//
// Every .docx (and the older .doc/.odt/.rtf, with why they cannot be edited)
// in Files, newest edit first, plus starters and New. Opening one goes to
// DocEditor.tsx; the file stays a real Word document throughout.
import { IcWrite } from '../icons'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api, errorMessage, tokenStore } from '../api'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { MoreMenu, ActIc, NameDialog, NameIc } from '../ui'
import { formatBytes } from '../maintenance'
import type { DocumentItem } from '../types'
import { tintVar, tintAt, STARTER_GLYPH } from '../fileTint'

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

/** Why a document cannot be edited here, by extension. The server is the
 *  authority (doc_editable); this only words the common cases. */
function whyNot(ext: string): string {
  const e = (ext || '').toLowerCase()
  if (e === 'doc') return 'Old .doc format — save it as .docx in Word to edit it here'
  if (e === 'odt' || e === 'rtf') return `.${e} — save it as .docx to edit it here`
  return 'Download to open'
}

/** Starter documents; the server builds each (backend docfile.TEMPLATES). */
const STARTERS: { key: string; label: string }[] = [
  { key: 'letter', label: 'Letter' },
  { key: 'resume', label: 'Resume' },
  { key: 'meeting', label: 'Meeting notes' },
  { key: 'report', label: 'Report' },
  { key: 'leave', label: 'Leave application' },
  { key: 'todo', label: 'To-do list' },
]

type Sort = 'edited' | 'name' | 'size'
type View = 'list' | 'grid'
type Sheet = DocumentItem & { preview_url?: string | null; folder_name?: string | null; doc_editable?: boolean }

function pref<T extends string>(key: string, fallback: T, ok: readonly T[]): T {
  try { const v = localStorage.getItem(key) as T | null; return v && ok.includes(v) ? v : fallback } catch { return fallback }
}
function savePref(key: string, v: string) { try { localStorage.setItem(key, v) } catch { /* private window */ } }

/** "Today, 2:29 pm", "Yesterday, 9:10 am", "12 Nov 2026" — for the table column. */
function when(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const t = d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  const day = new Date(); day.setHours(0, 0, 0, 0)
  const diff = (day.getTime() - new Date(d).setHours(0, 0, 0, 0)) / 86400000
  if (diff === 0) return `Today, ${t}`
  if (diff === 1) return `Yesterday, ${t}`
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
}

/** The first rows of a sheet, fetched with the sign-in token once the card is
 *  near the screen. Falls back to the type badge when there is no picture. */
function Preview({ d }: { d: Sheet }) {
  const box = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(false)
  const [src, setSrc] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const el = box.current
    if (near || !el) return
    if (typeof IntersectionObserver === 'undefined') { setNear(true); return }
    const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { setNear(true); io.disconnect() } }, { rootMargin: '300px' })
    io.observe(el)
    return () => io.disconnect()
  }, [near])
  useEffect(() => {
    if (!near || !d.preview_url) return
    let alive = true, made: string | null = null
    setFailed(false)
    fetch(d.preview_url, { headers: { Authorization: `Bearer ${tokenStore.get()}` } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error('no preview'))))
      .then((b) => { if (alive) { made = URL.createObjectURL(b); setSrc(made) } })
      .catch(() => { if (alive) setFailed(true) })
    return () => { alive = false; if (made) URL.revokeObjectURL(made) }
  }, [near, d.preview_url])
  const ext = (d.ext || '').toLowerCase()
  return (
    <div ref={box} className="shc-pv">
      {src ? <img src={src} alt="" /> : (failed || !d.preview_url)
        ? <span className={`sheet-badge ${ext}`}>{ext.toUpperCase()}</span>
        : <span className="shc-load" />}
    </div>
  )
}

export default function Docs() {
  const { go } = useNav()
  const { can } = useAuth()
  const toast = useToast()
  const [items, setItems] = useState<Sheet[]>([])
  const [sort, setSort] = useState<Sort>(() => pref<Sort>('docs.sort', 'edited', ['edited', 'name', 'size']))
  const [view, setView] = useState<View>(() => pref<View>('docs.view', 'list', ['list', 'grid']))
  const [busy, setBusy] = useState('')
  const [loading, setLoading] = useState(true)
  const [err, setErr] = useState('')
  const [q, setQ] = useState('')
  const [creating, setCreating] = useState(false)
  const [title, setTitle] = useState('')
  const canCreate = can('documents')

  const load = useCallback(async () => {
    setLoading(true); setErr('')
    try {
      const d = await api<{ items: Sheet[] }>('/api/docs')
      setItems(d.items || [])
    } catch (e) {
      // A 404 here is the one case worth its own words: the server is older
      // than this app and has no /api/docs yet.
      setErr(errorMessage(e).includes('404') || (e as { status?: number })?.status === 404
        ? 'Your SafeNest on the computer needs updating before documents can be edited here.'
        : errorMessage(e))
      setItems([])
    } finally { setLoading(false) }
  }, [])
  useEffect(() => { load() }, [load])

  // Searching asks the server, which reads what is INSIDE each file and
  // forgives word order and typos (docsearch). Until it answers, the title
  // filter below stands in, so typing never shows an empty screen.
  const [found, setFound] = useState<Sheet[] | null>(null)
  useEffect(() => {
    const needle = q.trim()
    if (!needle) { setFound(null); return }
    let live = true
    const t = window.setTimeout(async () => {
      try {
        const d = await api<{ items: Sheet[] }>('/api/docs?q=' + encodeURIComponent(needle))
        if (live) setFound(d.items || [])
      } catch { /* an older server: the title filter below still answers */ }
    }, 250)
    return () => { live = false; window.clearTimeout(t) }
  }, [q, items])

  async function create(name?: string) {
    try {
      const r = await api<{ item: DocumentItem }>('/api/docs', {
        method: 'POST', body: { title: (name ?? title).trim() || 'Untitled document' } })
      setCreating(false); setTitle('')
      go(`doc:${r.item.id}`)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function fromStarter(key: string) {
    if (busy) return
    setBusy(key)
    try {
      const r = await api<{ item: DocumentItem }>('/api/docs', { method: 'POST', body: { template: key } })
      go(`doc:${r.item.id}`)
    } catch (e) { toast(errorMessage(e)) } finally { setBusy('') }
  }

  async function download(d: Sheet) {
    try {
      const r = await api<{ url: string }>(`/api/documents/${d.id}/link`, { method: 'POST' })
      const a = document.createElement('a'); a.href = r.url; a.rel = 'noopener'
      document.body.appendChild(a); a.click(); a.remove()
    } catch (e) { toast(errorMessage(e)) }
  }

  function open(d: Sheet) { if (d.doc_editable) go(`doc:${d.id}`); else toast(whyNot(d.ext)) }

  // A document is a file, so removing one sends it to the Files recycle bin,
  // where it can be restored.
  async function trash(d: DocumentItem) {
    if (!window.confirm(`Move "${d.title}" to the recycle bin?`)) return
    try {
      await api('/api/documents/' + d.id, { method: 'DELETE' })
      setItems((xs) => xs.filter((x) => x.id !== d.id))
      toast('Moved to recycle bin')
    } catch (e) { toast(errorMessage(e)) }
  }

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase()
    // The server's matches come best first; "edited" keeps that order.
    const xs = needle
      ? [...(found ?? items.filter((d) => d.title.toLowerCase().includes(needle)))]
      : [...items]
    if (sort === 'name') xs.sort((a, b) => a.title.localeCompare(b.title, undefined, { numeric: true, sensitivity: 'base' }))
    else if (sort === 'size') xs.sort((a, b) => (b.size_bytes || 0) - (a.size_bytes || 0))
    return xs   // the server already sends newest edit first
  }, [items, q, sort, found])
  // The few opened last, as cards, above everything — only when not searching
  // and there are enough sheets for a "recent" row to mean something.
  const recent = !q.trim() && items.length > 4 ? items.slice(0, 4) : []

  const menu = (d: Sheet) => canCreate ? (
    <MoreMenu label={`Actions for ${d.title}`} items={[
      d.doc_editable && { label: 'Open', icon: ActIc.edit, onClick: () => go(`doc:${d.id}`) },
      { label: 'Download', icon: ActIc.download, onClick: () => download(d) },
      { label: 'Show in Files', icon: ActIc.folder, onClick: () => go('documents') },
      { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: () => trash(d) },
    ]} />
  ) : null

  const card = (d: Sheet, small = false) => (
    <div key={d.id} className={`shc${small ? ' small' : ''}${d.doc_editable ? '' : ' off'}`} style={tintVar(d.folder_name || 'My files')}>
      <button className="shc-open" onClick={() => open(d)} title={d.doc_editable ? `Open ${d.title}` : whyNot(d.ext)}>
        <Preview d={d} />
        <span className="shc-meta">
          <span className="shc-title">{d.title}</span>
          <span className="shc-sub">
            {d.doc_editable ? ago(d.updated_at || d.created_at) : whyNot(d.ext)}
            {!small && d.size_bytes ? ` · ${formatBytes(d.size_bytes)}` : ''}
          </span>
        </span>
      </button>
      <span className="shc-more">{menu(d)}</span>
    </div>
  )

  return (
    <div className="screen mod-screen sheets-screen docs-screen" style={{ '--mod': 'var(--c-docs)' } as React.CSSProperties}>
      {/* The same banner as Files and Media, in teal. */}
      <section className="files-band docs-band">
        <div className="fb-title">
          <span className="fb-ic"><IcWrite /></span>
          <div><h1>Docs</h1><span>{loading ? 'Loading…' : `${items.length} document${items.length === 1 ? '' : 's'} · saves as you type`}</span></div>
        </div>
        <label className="fb-search">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input placeholder="Search documents" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search documents" />
          {q && <button className="fb-clear" onClick={() => setQ('')} aria-label="Clear search">✕</button>}
        </label>
        <button className="fb-btn" onClick={() => go('documents')}>{ActIc.folder} Files</button>
        {canCreate && (
          <button className="fb-new" onClick={() => setCreating(true)}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
            New document
          </button>
        )}
      </section>

      {!err && canCreate && (
        <div className="sh-starters" aria-label="Start a new document">
          <span className="sh-label">Start new</span>
          <button className="sh-chip" style={tintAt(0)} onClick={() => setCreating(true)}><i>+</i>Blank</button>
          {STARTERS.map((t, i) => (
            <button key={t.key} className="sh-chip" style={tintAt(i + 1)} disabled={!!busy} onClick={() => fromStarter(t.key)}>
              <i>{STARTER_GLYPH[t.key] || '•'}</i>{busy === t.key ? 'Creating…' : t.label}
            </button>
          ))}
        </div>
      )}

      {err ? (
        <div className="empty"><div className="big">▦</div>{err}</div>
      ) : loading ? (
        <div className="spinner" />
      ) : shown.length === 0 ? (
        <div className="empty">
          <div className="big">▦</div>
          {q ? 'Nothing matches that.' : (
            <>
              No documents yet.<br />
              <span style={{ fontSize: 13 }}>Tap <b>New</b> to start one, or upload a Word file in Files and it will appear here.</span>
            </>
          )}
          {!q && canCreate && (
            <div style={{ marginTop: 16, display: 'flex', gap: 10, justifyContent: 'center', flexWrap: 'wrap' }}>
              <button className="btn" onClick={() => setCreating(true)}>＋ New document</button>
              <button className="btn ghost" onClick={() => go('documents')}>Open Files</button>
            </div>
          )}
        </div>
      ) : (
        <div className="sheets-home">
          {recent.length > 0 && (
            <section className="sh-sec">
              <div className="sh-label">Recent</div>
              <div className="shc-recent">{recent.map((d) => card(d, true))}</div>
            </section>
          )}
          <section className="sh-sec">
            <div className="sh-tools">
              <div className="sh-label">{q.trim() ? `${shown.length} found` : 'All documents'}</div>
              <span className="sh-sp" />
              <label className="sh-sort">
                <span>Sort</span>
                <select id="sheets-sort" value={sort} onChange={(e) => { const v = e.target.value as Sort; setSort(v); savePref('docs.sort', v) }}>
                  <option value="edited">Last edited</option>
                  <option value="name">Name</option>
                  <option value="size">Size</option>
                </select>
              </label>
              <div className="sh-seg" role="group" aria-label="Layout">
                <button className={view === 'list' ? 'on' : ''} aria-pressed={view === 'list'} onClick={() => { setView('list'); savePref('docs.view', 'list') }} title="List">
                  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01" /></svg>
                  List
                </button>
                <button className={view === 'grid' ? 'on' : ''} aria-pressed={view === 'grid'} onClick={() => { setView('grid'); savePref('docs.view', 'grid') }} title="Grid">
                  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true"><rect x="4" y="4" width="7" height="7" rx="1.5" /><rect x="13" y="4" width="7" height="7" rx="1.5" /><rect x="4" y="13" width="7" height="7" rx="1.5" /><rect x="13" y="13" width="7" height="7" rx="1.5" /></svg>
                  Grid
                </button>
              </div>
            </div>
            {view === 'grid' ? (
              <div className="shc-grid">{shown.map((d) => card(d))}</div>
            ) : (
              <div className="sh-table" role="table">
                <div className="sh-tr sh-th" role="row">
                  <span className="sh-no">S.No</span>
                  <span />
                  <button className={sort === 'name' ? 'on' : ''} onClick={() => { setSort('name'); savePref('docs.sort', 'name') }}>Name</button>
                  <button className={sort === 'edited' ? 'on' : ''} onClick={() => { setSort('edited'); savePref('docs.sort', 'edited') }}>Last edited</button>
                  <span className="sh-c-folder">Folder</span>
                  <button className={`sh-c-size${sort === 'size' ? ' on' : ''}`} onClick={() => { setSort('size'); savePref('docs.sort', 'size') }}>Size</button>
                  <span />
                </div>
                {shown.map((d, i) => (
                  <div key={d.id} className={`sh-tr${d.doc_editable ? '' : ' off'}`} role="row" style={tintVar(d.folder_name || 'My files')}>
                    <span className="sh-no">{i + 1}</span>
                    <span className={`sheet-badge ${(d.ext || '').toLowerCase()}`}>{(d.ext || '').toUpperCase()}</span>
                    <button className="sh-name" onClick={() => open(d)} title={d.doc_editable ? `Open ${d.title}` : whyNot(d.ext)}>
                      <b>{d.title}</b>
                      <small>{d.folder_name || 'My files'} · {d.size_bytes ? formatBytes(d.size_bytes) : '—'}{d.doc_editable ? '' : ` · ${whyNot(d.ext)}`}</small>
                    </button>
                    <span className="sh-c-when">{when(d.updated_at || d.created_at)}</span>
                    <span className="sh-c-folder"><em>{d.folder_name || 'My files'}</em></span>
                    <span className="sh-c-size">{d.size_bytes ? formatBytes(d.size_bytes) : '—'}</span>
                    <span className="sh-acts">
                      {d.doc_editable && <button className="sh-openbtn" onClick={() => open(d)}>Open</button>}
                      {menu(d)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      {creating && (
        <NameDialog title="New document" label="Document name" cta="Create and open" placeholder="Letter to the bank"
          initial={title} allowSame icon={NameIc.text} iconBg="#dbeafe" iconFg="#2563eb"
          hint="Saved in Files as a .docx you can open in Word"
          onSave={async (v) => { setTitle(v); await create(v) }} onClose={() => setCreating(false)} />
      )}
    </div>
  )
}
