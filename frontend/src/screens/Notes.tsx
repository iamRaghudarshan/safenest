// Notes — SafeNest's Google Keep.
//
// What Keep does, and so what this does:
//   - a masonry (or list) of coloured cards, pinned ones on top
//   - tick a checklist line straight on the card, without opening it
//   - hover a card for its toolbar: remind me, colour, archive, and ⋮ for
//     label / make a copy / delete; pin at the top right; a select circle
//   - select several and act on them at once (pin, colour, label, archive, delete)
//   - Undo after archive, delete and colour, because Keep's speed depends on it
//   - Notes / Reminders / Archive / Bin, labels as filters, Edit labels
//   - an editor that is the note itself: borderless title and text in the
//     note's colour, ticked lines folded under "N checked items", and a
//     toolbar along the bottom
// The server already had every one of these (pin, archive, copy, bulk colour
// and label, reminder_at); the page simply did not offer them.
import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { api } from '../api'
import { useToast } from '../toast'
import { Sheet, Dropdown, ActIc, SelAct, NameDialog, NameIc } from '../ui'
import { IcNote } from '../icons'
import { DateField, TimeField, prettyTime } from '../DatePicker'
import type { Note, NoteItem } from '../types'

// Keep's pastels. Fixed (not theme vars) because a note's colour is its identity
// and should read the same in light and dark; text is forced dark to suit them.
const COLORS: { key: string; bg: string; name: string }[] = [
  { key: 'default', bg: '', name: 'Default' },
  { key: 'red', bg: '#faafa8', name: 'Coral' },
  { key: 'orange', bg: '#f39f76', name: 'Peach' },
  { key: 'yellow', bg: '#fff8b8', name: 'Sand' },
  { key: 'green', bg: '#e2f6d3', name: 'Mint' },
  { key: 'teal', bg: '#b4ddd3', name: 'Sage' },
  { key: 'blue', bg: '#d4e4ed', name: 'Fog' },
  { key: 'darkblue', bg: '#aeccdc', name: 'Storm' },
  { key: 'purple', bg: '#d3bfdb', name: 'Dusk' },
  { key: 'pink', bg: '#f6e2dd', name: 'Blossom' },
  { key: 'brown', bg: '#e9e3d4', name: 'Clay' },
  { key: 'grey', bg: '#efeff1', name: 'Chalk' },
]
const bgOf = (c: string) => COLORS.find((x) => x.key === c)?.bg || ''

type Bucket = 'active' | 'reminders' | 'archived' | 'trashed'
type Undo = { text: string; run: () => Promise<void> } | null

const Ico = {
  bell: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" /></svg>,
  palette: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.6-.8 1.6-1.6 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16a5 5 0 0 0 5-5C21 6.6 17 3 12 3z" /><circle cx="7.5" cy="10.5" r="1" fill="currentColor" /><circle cx="10.5" cy="7" r="1" fill="currentColor" /><circle cx="15" cy="7.5" r="1" fill="currentColor" /></svg>,
  dots: <svg viewBox="0 0 24 24" width="17" height="17" fill="currentColor" aria-hidden="true"><circle cx="12" cy="5" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="12" cy="19" r="1.8" /></svg>,
  check: <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" strokeWidth="3.4" strokeLinecap="round" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>,
  grid: <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z" /></svg>,
  list: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>,
  checklist: <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M8 12l3 3 5-6" /></svg>,
}

/** "2026-12-06T09:00" -> "Tomorrow, 9:00 am" / "Mon 8 Dec, 6:00 pm". */
function reminderLabel(raw?: string | null): string | null {
  if (!raw) return null
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(raw)
  if (!m) return null
  const d = new Date(+m[1], +m[2] - 1, +m[3])
  const t = new Date(); const t0 = new Date(t.getFullYear(), t.getMonth(), t.getDate())
  const diff = Math.round((d.getTime() - t0.getTime()) / 86400000)
  const day = diff === 0 ? 'Today' : diff === 1 ? 'Tomorrow' : diff === -1 ? 'Yesterday'
    : d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' })
  return m[4] ? `${day}, ${prettyTime({ h: +m[4], m: +m[5] })}` : day
}
const reminderPast = (raw?: string | null) => {
  if (!raw) return false
  const t = new Date(raw.length === 10 ? raw + 'T23:59' : raw.replace(' ', 'T'))
  return !Number.isNaN(t.getTime()) && t.getTime() < Date.now()
}

export default function Notes() {
  const toast = useToast()
  const [notes, setNotes] = useState<Note[]>([])
  const [labels, setLabels] = useState<string[]>([])
  const [bucket, setBucket] = useState<Bucket>('active')
  const [label, setLabel] = useState('')
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState<Note | 'new' | 'new-list' | null>(null)
  const [view, setView] = useState<'grid' | 'list'>(() => {
    try { return localStorage.getItem('notes.view') === 'list' ? 'list' : 'grid' } catch { return 'grid' }
  })
  const [sel, setSel] = useState<Set<number>>(() => new Set())
  const [undo, setUndo] = useState<Undo>(null)
  const [editLabels, setEditLabels] = useState(false)
  const undoTimer = useRef<number | undefined>(undefined)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const p = new URLSearchParams({ bucket: bucket === 'reminders' ? 'active' : bucket })
      if (label) p.set('label', label)
      if (q.trim()) p.set('q', q.trim())
      const d = await api<{ items: Note[]; labels: string[] }>(`/api/notes?${p}`)
      const items = d.items || []
      setNotes(bucket === 'reminders'
        ? items.filter((n) => n.reminder_at).sort((a, b) => String(a.reminder_at).localeCompare(String(b.reminder_at)))
        : items)
      setLabels(d.labels || [])
    } catch { setNotes([]) } finally { setLoading(false) }
  }, [bucket, label, q])
  useEffect(() => { load() }, [load])
  useEffect(() => { setSel(new Set()) }, [bucket, label, q])

  const setViewSaved = (v: 'grid' | 'list') => { setView(v); try { localStorage.setItem('notes.view', v) } catch { /* fine */ } }

  /** Show "Note archived · Undo" for a few seconds. */
  function offerUndo(text: string, run: () => Promise<void>) {
    window.clearTimeout(undoTimer.current)
    setUndo({ text, run })
    undoTimer.current = window.setTimeout(() => setUndo(null), 6000)
  }

  const patchLocal = (id: number, p: Partial<Note>) => setNotes((xs) => xs.map((n) => (n.id === id ? { ...n, ...p } : n)))

  async function act(id: number, path: 'pin' | 'archive' | 'trash' | 'restore') {
    try {
      await api(`/api/notes/${id}/${path}`, { method: 'POST' })
      if (path === 'archive') {
        const wasArchived = bucket === 'archived'
        offerUndo(wasArchived ? 'Note unarchived' : 'Note archived', async () => { await api(`/api/notes/${id}/archive`, { method: 'POST' }); load() })
      } else if (path === 'trash') {
        offerUndo('Note moved to the bin', async () => { await api(`/api/notes/${id}/restore`, { method: 'POST' }); load() })
      } else if (path === 'restore') toast('Note restored')
      load()
    } catch { toast('Could not do that') }
  }
  async function del(id: number) {
    if (!window.confirm('Delete this note for good? This can’t be undone.')) return
    try { await api(`/api/notes/${id}`, { method: 'DELETE' }); toast('Deleted for good'); load() }
    catch { toast('Could not delete') }
  }
  async function copy(id: number) {
    try { await api(`/api/notes/${id}/copy`, { method: 'POST' }); toast('Copy made'); load() }
    catch { toast('Could not copy') }
  }
  async function update(id: number, body: Partial<Note>, quiet = false) {
    try {
      const r = await api<{ item: Note }>(`/api/notes/${id}`, { method: 'PUT', body })
      patchLocal(id, r.item)
      if (!quiet) load()
    } catch { toast('Could not save that') }
  }
  async function setColour(n: Note, color: string) {
    const before = n.color
    patchLocal(n.id, { color })
    await update(n.id, { color }, true)
    offerUndo('Colour changed', async () => { await update(n.id, { color: before }, true) })
  }
  /** Tick a checklist line on the card itself. */
  async function tick(n: Note, idx: number) {
    const items = n.items.map((it, i) => (i === idx ? { ...it, checked: !it.checked } : it))
    patchLocal(n.id, { items })
    await update(n.id, { items }, true)
  }
  async function save(body: Partial<Note>, id?: number) {
    try {
      if (id) await api(`/api/notes/${id}`, { method: 'PUT', body })
      else await api('/api/notes', { method: 'POST', body })
      setEditing(null); load()
    } catch { toast('Could not save the note') }
  }

  // ---- several at once
  const toggleSel = (id: number) => setSel((o) => { const n = new Set(o); n.has(id) ? n.delete(id) : n.add(id); return n })
  async function bulk(action: string, extra: Record<string, unknown> = {}, undoText?: string, undoBody?: Record<string, unknown>) {
    const ids = [...sel]
    if (!ids.length) return
    try {
      await api('/api/notes/bulk', { method: 'POST', body: { action, ids, ...extra } })
      setSel(new Set()); load()
      if (undoText && undoBody) offerUndo(undoText, async () => { await api('/api/notes/bulk', { method: 'POST', body: { action, ids, ...undoBody } }); load() })
    } catch { toast('Could not do that') }
  }

  // ---- labels across all notes
  async function renameLabel(from: string, to: string) {
    const r = await api<{ items: Note[] }>(`/api/notes?bucket=active&label=${encodeURIComponent(from)}`)
    const a = await api<{ items: Note[] }>(`/api/notes?bucket=archived&label=${encodeURIComponent(from)}`)
    const ids = [...(r.items || []), ...(a.items || [])].map((n) => n.id)
    if (ids.length) {
      await api('/api/notes/bulk', { method: 'POST', body: { action: 'label', ids, labels: [to] } })
      await api('/api/notes/bulk', { method: 'POST', body: { action: 'unlabel', ids, labels: [from] } })
    }
    if (label === from) setLabel(to)
    load()
  }
  async function deleteLabel(name: string) {
    if (!window.confirm(`Remove the label “${name}” from every note? The notes stay.`)) return
    const r = await api<{ items: Note[] }>(`/api/notes?bucket=active&label=${encodeURIComponent(name)}`)
    const a = await api<{ items: Note[] }>(`/api/notes?bucket=archived&label=${encodeURIComponent(name)}`)
    const ids = [...(r.items || []), ...(a.items || [])].map((n) => n.id)
    if (ids.length) await api('/api/notes/bulk', { method: 'POST', body: { action: 'unlabel', ids, labels: [name] } })
    if (label === name) setLabel('')
    load()
  }

  const pinned = notes.filter((n) => n.pinned)
  const others = notes.filter((n) => !n.pinned)
  const selecting = sel.size > 0
  const selNotes = notes.filter((n) => sel.has(n.id))
  const allPinned = selNotes.length > 0 && selNotes.every((n) => n.pinned)
  const cardProps = {
    bucket, selecting, sel, onToggle: toggleSel, onOpen: setEditing, onAct: act, onDel: del,
    onCopy: copy, onColour: setColour, onTick: tick, labels,
    onLabel: (n: Note, ls: string[]) => update(n.id, { labels: ls }),
    onRemind: (n: Note, at: string | null) => update(n.id, { reminder_at: at }),
    onItems: (n: Note, items: NoteItem[]) => { patchLocal(n.id, { items }); update(n.id, { items }, true) },
  }
  // A plain function, not a component: a component declared in here would be
  // a new type on every render and remount every card (closing open menus).
  const grid = (list: Note[]) => (
    <div className={view === 'list' ? 'nt-list' : 'nt-grid'}>
      {list.map((n) => <NoteCard key={n.id} n={n} {...cardProps} />)}
    </div>
  )

  return (
    <div className="screen mod-screen notes-screen" style={{ '--mod': '#ca8a04' } as CSSProperties}>
      {/* The banner every module has: name and count, one search, and New. */}
      <section className="files-band notes-band">
        <div className="fb-title">
          <span className="fb-ic"><IcNote /></span>
          <div><h1>Notes</h1><span>{loading ? 'Loading…' : `${notes.length} ${bucket === 'trashed' ? 'in the bin' : bucket === 'archived' ? 'archived' : bucket === 'reminders' ? 'with reminders' : notes.length === 1 ? 'note' : 'notes'}`}</span></div>
        </div>
        <label className="fb-search">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input placeholder="Search notes and checklists" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search notes" />
          {q && <button className="fb-clear" onClick={() => setQ('')} aria-label="Clear search">✕</button>}
        </label>
        <NewChooser onPick={(k) => setEditing(k === 'list' ? 'new-list' : 'new')} trigger={(open, toggle) => (
          <button className="fb-new" onClick={toggle} aria-expanded={open}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
            New
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
          </button>
        )} />
      </section>

      {/* Notes / Reminders / Archive / Bin and the labels, as one chip row. */}
      <div className="fb-chips">
        <div className="fb-chip-row" role="tablist" aria-label="Notes">
          {([['active', 'Notes', '#ca8a04'], ['reminders', 'Reminders', '#2563eb'], ['archived', 'Archive', '#0d9488'], ['trashed', 'Bin', '#e11d48']] as [Bucket, string, string][]).map(([b, name, c]) => (
            <button key={b} role="tab" aria-selected={bucket === b}
              className={`fb-chip${bucket === b ? ' on' : ''}`} style={{ '--cc': c } as CSSProperties}
              onClick={() => { setBucket(b); setLabel('') }}>
              {name}{bucket === b && !loading && <em>{notes.length}</em>}
            </button>
          ))}
          {labels.length > 0 && <span className="nt-sep" />}
          {labels.slice(0, 7).map((l) => (
            <button key={l} className={`fb-chip${label === l ? ' on' : ''}`} style={{ '--cc': '#7c3aed' } as CSSProperties}
              onClick={() => setLabel(label === l ? '' : l)}>{ActIc.tag}{l}</button>
          ))}
          {labels.length > 7 && (
            <Dropdown tone="#7c3aed" align="left" active={!!label && labels.indexOf(label) >= 7} label="More labels">
              {(close) => <>{labels.slice(7).map((l) => (
                <button key={l} className={`dd-item${label === l ? ' on' : ''}`} onClick={() => { setLabel(l); close() }}>{l}</button>
              ))}</>}
            </Dropdown>
          )}
          <button className="nt-editlabels" onClick={() => setEditLabels(true)}>{ActIc.rename} Edit labels</button>
        </div>
        <div className="doc-tools">
          <div className="fb-view" role="group" aria-label="View">
            <button className={view === 'grid' ? 'on' : ''} onClick={() => setViewSaved('grid')} aria-label="Grid view" title="Grid">{Ico.grid}</button>
            <button className={view === 'list' ? 'on' : ''} onClick={() => setViewSaved('list')} aria-label="List view" title="List">{Ico.list}</button>
          </div>
        </div>
      </div>

      {/* The "Take a note…" bar, the way Keep opens. */}
      {bucket === 'active' && (
        <NewChooser align="left" onPick={(k) => setEditing(k === 'list' ? 'new-list' : 'new')} trigger={(open, toggle) => (
          <button className="nt-take" onClick={toggle} aria-expanded={open}>
            <span className="nt-take-ic"><IcNote /></span>
            <span className="nt-take-t">Take a note…</span>
            <span className="nt-take-k">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
              New
            </span>
          </button>
        )} />
      )}
      {bucket === 'trashed' && notes.length > 0 && (
        <div className="bin-note">{ActIc.info} Notes in the bin can be restored, or deleted for good from each note’s menu.</div>
      )}

      {loading ? (
        <div className="muted" style={{ padding: 24 }}>Loading…</div>
      ) : notes.length === 0 ? (
        <div className="bin-emptystate">
          <span>{bucket === 'reminders' ? Ico.bell : <IcNote />}</span>
          <strong>{q ? 'No notes match that' : bucket === 'active' ? 'Notes you add appear here' : bucket === 'reminders' ? 'Notes with upcoming reminders appear here' : bucket === 'archived' ? 'Your archived notes appear here' : 'No notes in the bin'}</strong>
          <small>{bucket === 'active' && !q ? 'Use “Take a note…” for a note, or “New list” for a checklist.' : bucket === 'reminders' ? 'Open a note and tap the bell to set one.' : ''}</small>
        </div>
      ) : bucket === 'active' && pinned.length > 0 ? (
        <>
          <div className="nt-sec">{ActIc.pin} Pinned</div>
          {grid(pinned)}
          {others.length > 0 && <><div className="nt-sec">Others</div>{grid(others)}</>}
        </>
      ) : grid(notes)}

      {selecting && (
        <div className="selbar">
          <button className="selbar-x" onClick={() => setSel(new Set())} aria-label="Clear selection" title="Clear selection">{ActIc.close}</button>
          <span className="selbar-n">{sel.size} selected</span>
          <span className="selbar-sep" />
          {bucket === 'trashed' ? (
            <SelAct icon={ActIc.restore} label="Restore" onClick={() => bulk('trash', { value: false })} />
          ) : <>
            <SelAct icon={ActIc.pin} label={allPinned ? 'Unpin' : 'Pin'} onClick={() => bulk('pin', { value: !allPinned })} />
            <Dropdown tone="#ca8a04" align="left" className="nt-seldd" trigger={(open, toggle) => (
              <button className={`selbar-act lab${open ? ' open' : ''}`} onClick={toggle}>{Ico.palette}<span>Colour</span></button>
            )}>
              {(close) => <Palette value="" onPick={(c) => { close(); bulk('color', { color: c }) }} />}
            </Dropdown>
            <Dropdown tone="#7c3aed" align="left" className="nt-seldd" trigger={(open, toggle) => (
              <button className={`selbar-act lab${open ? ' open' : ''}`} onClick={toggle}>{ActIc.tag}<span>Label</span></button>
            )}>
              {(close) => <LabelPicker all={labels} chosen={[]} onAdd={(l) => { close(); bulk('label', { labels: [l] }, `Label “${l}” added`, { action: 'unlabel', labels: [l] }) }} />}
            </Dropdown>
            <SelAct icon={ActIc.archive} label={bucket === 'archived' ? 'Unarchive' : 'Archive'}
              onClick={() => bulk('archive', { value: bucket !== 'archived' }, bucket === 'archived' ? 'Notes unarchived' : 'Notes archived', { value: bucket === 'archived' })} />
            <SelAct icon={ActIc.trash} label="Delete" danger onClick={() => bulk('trash', { value: true }, 'Notes moved to the bin', { value: false })} />
          </>}
        </div>
      )}

      {undo && !selecting && (
        <div className="nt-undo" role="status">
          <span>{undo.text}</span>
          <button onClick={async () => { const u = undo; setUndo(null); await u.run() }}>Undo</button>
          <button className="x" onClick={() => setUndo(null)} aria-label="Dismiss">{ActIc.close}</button>
        </div>
      )}

      {editing && (
        <NoteEditor note={typeof editing === 'object' ? editing : null}
          startKind={editing === 'new-list' ? 'checklist' : 'note'} allLabels={labels}
          onSave={save} onClose={() => setEditing(null)}
          onAct={(id, p) => { setEditing(null); act(id, p) }} onDel={(id) => { setEditing(null); del(id) }}
          onCopy={(id) => { setEditing(null); copy(id) }} />
      )}
      {editLabels && (
        <EditLabels labels={labels} onClose={() => setEditLabels(false)} onRename={renameLabel} onDelete={deleteLabel} />
      )}
    </div>
  )
}

// ------------------------------------------------------------------ pieces

/** One "New" that asks what to make: a note or a list. */
function NewChooser({ onPick, trigger, align = 'right' }: {
  onPick: (k: 'note' | 'list') => void
  trigger: (open: boolean, toggle: () => void) => ReactNode
  align?: 'left' | 'right'
}) {
  return (
    <Dropdown tone="#ca8a04" align={align} className="nt-newdd" trigger={trigger}>
      {(close) => <>
        <div className="nt-new-h">What would you like to make?</div>
        <button className="dd-item nt-new-opt" onClick={() => { close(); onPick('note') }}>
          <span className="nt-new-ic note"><IcNote /></span>
          <span><b>Note</b><small>Free text: ideas, details, anything</small></span>
        </button>
        <button className="dd-item nt-new-opt" onClick={() => { close(); onPick('list') }}>
          <span className="nt-new-ic list">{Ico.checklist}</span>
          <span><b>List</b><small>A checklist you tick off</small></span>
        </button>
      </>}
    </Dropdown>
  )
}

function Palette({ value, onPick }: { value: string; onPick: (c: string) => void }) {
  return (
    <div className="nt-palette" role="listbox" aria-label="Note colour">
      {COLORS.map((c) => (
        <button key={c.key} role="option" aria-selected={value === c.key} title={c.name}
          className={`nt-swatch${value === c.key ? ' on' : ''}${c.key === 'default' ? ' none' : ''}`}
          style={{ background: c.bg || '#fff' }} onClick={() => onPick(c.key)}>
          {value === c.key && Ico.check}
        </button>
      ))}
    </div>
  )
}

function LabelPicker({ all, chosen, onAdd, onToggle }: {
  all: string[]; chosen: string[]; onAdd: (l: string) => void; onToggle?: (l: string) => void
}) {
  const [v, setV] = useState('')
  const name = v.trim()
  const shown = all.filter((l) => l.toLowerCase().includes(name.toLowerCase()))
  return (
    <div className="nt-labelpick">
      <input className="input" autoFocus placeholder="Enter label name" value={v} onChange={(e) => setV(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && name) { e.preventDefault(); onAdd(name); setV('') } }} />
      <div className="nt-labelopts">
        {shown.map((l) => (
          <button key={l} className="dd-item nt-lopt" onClick={() => (onToggle ? onToggle(l) : onAdd(l))}>
            <span className={`nt-box${chosen.includes(l) ? ' on' : ''}`}>{chosen.includes(l) && Ico.check}</span>{l}
          </button>
        ))}
        {name && !all.some((l) => l.toLowerCase() === name.toLowerCase()) && (
          <button className="dd-item nt-lopt create" onClick={() => { onAdd(name); setV('') }}>＋ Create “{name}”</button>
        )}
        {!shown.length && !name && <p className="nt-lempty">No labels yet. Type a name to make one.</p>}
      </div>
    </div>
  )
}

function ReminderPicker({ value, onSave }: { value?: string | null; onSave: (v: string | null) => void }) {
  const [d, setD] = useState(value ? value.slice(0, 10) : '')
  const [t, setT] = useState(value && value.length > 10 ? value.slice(11, 16) : '09:00')
  const today = new Date()
  const iso = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`
  const tomorrow = new Date(today.getFullYear(), today.getMonth(), today.getDate() + 1)
  const nextWeek = new Date(today.getFullYear(), today.getMonth(), today.getDate() + (8 - (today.getDay() || 7)))
  return (
    <div className="nt-remind">
      <div className="nt-remind-h">Remind me</div>
      <button className="dd-item nt-ropt" onClick={() => onSave(`${iso(today)}T20:00`)}>Later today<small>8:00 pm</small></button>
      <button className="dd-item nt-ropt" onClick={() => onSave(`${iso(tomorrow)}T08:00`)}>Tomorrow<small>8:00 am</small></button>
      <button className="dd-item nt-ropt" onClick={() => onSave(`${iso(nextWeek)}T08:00`)}>Next week<small>{nextWeek.toLocaleDateString('en-IN', { weekday: 'short' })}, 8:00 am</small></button>
      <div className="nt-remind-pick">
        <DateField className="dp-small" value={d} onChange={setD} />
        <TimeField className="dp-small" value={t} onChange={setT} />
      </div>
      <div className="nt-remind-acts">
        {value && <button className="dd-item" onClick={() => onSave(null)}>Remove reminder</button>}
        <button className="btn sm" disabled={!d} onClick={() => onSave(`${d}T${t || '09:00'}`)}>Save</button>
      </div>
    </div>
  )
}

/** A small round tool button with a popover (palette, reminder, label…). */
function Tool({ icon, label, children, tone = '#475569', align = 'left' }: {
  icon: ReactNode; label: string; children: (close: () => void) => ReactNode; tone?: string; align?: 'left' | 'right'
}) {
  return (
    <Dropdown tone={tone} align={align} className="nt-tool" trigger={(open, toggle) => (
      <button type="button" className={`nt-tbtn${open ? ' open' : ''}`} title={label} aria-label={label}
        onClick={(e) => { e.stopPropagation(); toggle() }}>{icon}</button>
    )}>{children}</Dropdown>
  )
}

function NoteCard({ n, bucket, selecting, sel, onToggle, onOpen, onAct, onDel, onCopy, onColour, onTick, onLabel, onRemind, onItems, labels }: {
  n: Note; bucket: Bucket; selecting: boolean; sel: Set<number>; labels: string[]
  onToggle: (id: number) => void; onOpen: (n: Note) => void
  onAct: (id: number, p: 'pin' | 'archive' | 'trash' | 'restore') => void; onDel: (id: number) => void
  onCopy: (id: number) => void; onColour: (n: Note, c: string) => void; onTick: (n: Note, i: number) => void
  onLabel: (n: Note, ls: string[]) => void; onRemind: (n: Note, at: string | null) => void
  onItems: (n: Note, items: NoteItem[]) => void
}) {
  const bg = bgOf(n.color)
  const picked = sel.has(n.id)
  const open = n.items.filter((i) => !i.checked)
  const ticked = n.items.length - open.length
  const rem = reminderLabel(n.reminder_at)
  const trashed = bucket === 'trashed'
  return (
    <div className={`nt-card${bg ? ' tinted' : ''}${picked ? ' picked' : ''}`} style={bg ? { background: bg } : undefined}
      onClick={() => (selecting ? onToggle(n.id) : !trashed && onOpen(n))}
      role="button" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') onOpen(n) }}>
      <button className={`nt-selc${picked ? ' on' : ''}`} aria-label={picked ? 'Deselect note' : 'Select note'}
        onClick={(e) => { e.stopPropagation(); onToggle(n.id) }}>{Ico.check}</button>
      {!trashed && (
        <button className={`nt-pinb${n.pinned ? ' on' : ''}`} title={n.pinned ? 'Unpin note' : 'Pin note'} aria-label={n.pinned ? 'Unpin note' : 'Pin note'}
          onClick={(e) => { e.stopPropagation(); onAct(n.id, 'pin') }}>{ActIc.pin}</button>
      )}
      {n.title && <div className="nt-title">{n.title}</div>}
      {n.kind === 'checklist' ? (
        <div className="nt-items">
          {open.slice(0, 8).map((it) => {
            const idx = n.items.indexOf(it)
            return (
              <div key={idx} className="nt-item">
                <button className="nt-box" aria-label={`Tick ${it.text}`} onClick={(e) => { e.stopPropagation(); if (!trashed) onTick(n, idx) }} />
                <span>{it.text}</span>
              </div>
            )
          })}
          {open.length > 8 && <div className="nt-more">+ {open.length - 8} more</div>}
          {ticked > 0 && <div className="nt-more">+ {ticked} checked item{ticked === 1 ? '' : 's'}</div>}
        </div>
      ) : (
        n.body && <div className="nt-body">{n.body}</div>
      )}
      {(rem || n.labels.length > 0) && (
        <div className="nt-tags">
          {rem && <span className={`nt-rem${reminderPast(n.reminder_at) ? ' past' : ''}`}>{Ico.bell}{rem}</span>}
          {n.labels.map((l) => <span key={l} className="nt-label">{l}</span>)}
        </div>
      )}
      {/* Keep's hover toolbar. */}
      <div className="nt-bar" onClick={(e) => e.stopPropagation()}>
        {trashed ? <>
          <button className="nt-tbtn" title="Restore" aria-label="Restore" onClick={() => onAct(n.id, 'restore')}>{ActIc.restore}</button>
          <button className="nt-tbtn danger" title="Delete for good" aria-label="Delete for good" onClick={() => onDel(n.id)}>{ActIc.trash}</button>
        </> : <>
          <Tool icon={Ico.bell} label="Remind me" tone="#2563eb">{(close) => <ReminderPicker value={n.reminder_at} onSave={(v) => { close(); onRemind(n, v) }} />}</Tool>
          <Tool icon={Ico.palette} label="Background colour" tone="#ca8a04">{(close) => <Palette value={n.color} onPick={(c) => { close(); onColour(n, c) }} />}</Tool>
          <button className="nt-tbtn" title={bucket === 'archived' ? 'Unarchive' : 'Archive'} aria-label="Archive" onClick={() => onAct(n.id, 'archive')}>{ActIc.archive}</button>
          <Tool icon={Ico.dots} label="More" align="right">{(close) => <>
            <button className="dd-item mm-item" onClick={() => { close(); onAct(n.id, 'trash') }}><span className="mm-row">{ActIc.trash}<span>Delete note</span></span></button>
            <Dropdown tone="#7c3aed" align="right" className="nt-sub" trigger={(_o, t) => (
              <button className="dd-item mm-item" onClick={(e) => { e.stopPropagation(); t() }}><span className="mm-row">{ActIc.tag}<span>{n.labels.length ? 'Change labels' : 'Add label'}</span></span></button>
            )}>
              {() => <LabelPicker all={labels} chosen={n.labels}
                onAdd={(l) => onLabel(n, n.labels.includes(l) ? n.labels : [...n.labels, l])}
                onToggle={(l) => onLabel(n, n.labels.includes(l) ? n.labels.filter((x) => x !== l) : [...n.labels, l])} />}
            </Dropdown>
            <button className="dd-item mm-item" onClick={() => { close(); onCopy(n.id) }}><span className="mm-row">{ActIc.copy}<span>Make a copy</span></span></button>
            {n.kind === 'checklist' && ticked > 0 && <>
              <button className="dd-item mm-item" onClick={() => { close(); onItems(n, n.items.map((it) => ({ ...it, checked: false }))) }}><span className="mm-row">{ActIc.restore}<span>Uncheck all items</span></span></button>
              <button className="dd-item mm-item" onClick={() => { close(); onItems(n, n.items.filter((it) => !it.checked)) }}><span className="mm-row">{ActIc.trash}<span>Delete checked items</span></span></button>
            </>}
          </>}</Tool>
        </>}
      </div>
    </div>
  )
}

function EditLabels({ labels, onClose, onRename, onDelete }: {
  labels: string[]; onClose: () => void; onRename: (from: string, to: string) => Promise<void>; onDelete: (l: string) => Promise<void>
}) {
  const [renaming, setRenaming] = useState<string | null>(null)
  return (
    <Sheet title="Edit labels" onClose={onClose} size="sm">
      {!labels.length ? <p className="nt-lempty">No labels yet. Add one from a note’s ⋮ menu or the note editor.</p> : (
        <div className="nt-ledit">
          {labels.map((l) => (
            <div key={l} className="nt-lrow">
              <span className="nt-lic">{ActIc.tag}</span>
              <span className="nt-lname">{l}</span>
              <button className="act-ic" title="Rename" aria-label={`Rename ${l}`} onClick={() => setRenaming(l)}>{ActIc.rename}</button>
              <button className="act-ic danger" title="Delete label" aria-label={`Delete label ${l}`} onClick={() => onDelete(l)}>{ActIc.trash}</button>
            </div>
          ))}
        </div>
      )}
      <div className="nf-acts"><button className="btn" onClick={onClose}>Done</button></div>
      {renaming && (
        <NameDialog title="Rename label" label="Label name" cta="Rename" initial={renaming}
          icon={NameIc.text} iconBg="#ede9fe" iconFg="#7c3aed"
          onSave={async (v) => { await onRename(renaming, v); setRenaming(null) }} onClose={() => setRenaming(null)} />
      )}
    </Sheet>
  )
}

// ------------------------------------------------------------------ editor

function NoteEditor({ note, startKind, allLabels, onSave, onClose, onAct, onDel, onCopy }: {
  note: Note | null; startKind: 'note' | 'checklist'; allLabels: string[]
  onSave: (body: Partial<Note>, id?: number) => void
  onClose: () => void
  onAct: (id: number, path: 'pin' | 'archive' | 'trash' | 'restore') => void
  onDel: (id: number) => void
  onCopy: (id: number) => void
}) {
  const [title, setTitle] = useState(note?.title || '')
  const [kind, setKind] = useState<'note' | 'checklist'>(note?.kind || startKind)
  const [body, setBody] = useState(note?.body || '')
  const [color, setColor] = useState(note?.color || 'default')
  const [labels, setLabels] = useState<string[]>(note?.labels || [])
  const [items, setItems] = useState<NoteItem[]>(note?.items?.length ? note.items : [{ text: '', checked: false }])
  const [pinned, setPinned] = useState(!!note?.pinned)
  const [reminder, setReminder] = useState<string | null>(note?.reminder_at || null)
  const [showTicked, setShowTicked] = useState(false)
  const [dragFrom, setDragFrom] = useState<number | null>(null)
  const [dragOver, setDragOver] = useState<number | null>(null)
  const bg = bgOf(color)

  const empty = !title.trim() && !body.trim() && !items.some((i) => i.text.trim())
  function close() {
    // Keep saves on close; an untouched new note is simply dropped.
    if (empty && !note) { onClose(); return }
    onSave({
      title, kind, color, labels, pinned, reminder_at: reminder,
      body: kind === 'note' ? body : '',
      items: kind === 'checklist' ? items.filter((it) => it.text.trim()) : [],
    }, note?.id)
  }
  function setItem(i: number, patch: Partial<NoteItem>) { setItems((xs) => xs.map((it, j) => (j === i ? { ...it, ...patch } : it))) }
  function addItemAfter(i: number) {
    setItems((xs) => [...xs.slice(0, i + 1), { text: '', checked: false }, ...xs.slice(i + 1)])
    setTimeout(() => (document.querySelectorAll<HTMLTextAreaElement>('.ne-item textarea')[openIdxAfter(i)])?.focus(), 0)
  }
  /** Position, among the unticked rows, of the row just added after `i`. */
  const openIdxAfter = (i: number) => items.slice(0, i + 1).filter((it) => !it.checked).length
  /** Keep's list options. */
  const uncheckAll = () => setItems((xs) => xs.map((it) => ({ ...it, checked: false })))
  const deleteChecked = () => setItems((xs) => { const left = xs.filter((it) => !it.checked); return left.length ? left : [{ text: '', checked: false }] })
  function moveItem(from: number, to: number) {
    if (from === to) return
    setItems((xs) => { const a = [...xs]; const [m] = a.splice(from, 1); a.splice(to, 0, m); return a })
  }
  function toChecklist() {
    const lines = body.split('\n').map((s) => s.trim()).filter(Boolean)
    setItems(lines.length ? lines.map((text) => ({ text, checked: false })) : [{ text: '', checked: false }])
    setKind('checklist')
  }
  function toNote() {
    setBody(items.filter((i) => i.text.trim()).map((i) => i.text).join('\n'))
    setKind('note')
  }
  const openIdx = items.map((it, i) => (it.checked ? -1 : i)).filter((i) => i >= 0)
  const tickedIdx = items.map((it, i) => (it.checked ? i : -1)).filter((i) => i >= 0)
  const rem = reminderLabel(reminder)

  const row = (i: number) => {
    const it = items[i]
    return (
      <div key={i} className={`ne-item${it.checked ? ' done' : ''}${dragOver === i && dragFrom !== null && dragFrom !== i ? ' drop' : ''}`}
        onDragOver={(e) => { if (dragFrom !== null) { e.preventDefault(); setDragOver(i) } }}
        onDrop={(e) => { e.preventDefault(); if (dragFrom !== null) moveItem(dragFrom, i); setDragFrom(null); setDragOver(null) }}>
        {!it.checked && (
          <span className="ne-grip" draggable title="Drag to reorder" aria-hidden="true"
            onDragStart={(e) => { setDragFrom(i); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(i)) }}
            onDragEnd={() => { setDragFrom(null); setDragOver(null) }}>
            <svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor"><circle cx="9" cy="6" r="1.6" /><circle cx="15" cy="6" r="1.6" /><circle cx="9" cy="12" r="1.6" /><circle cx="15" cy="12" r="1.6" /><circle cx="9" cy="18" r="1.6" /><circle cx="15" cy="18" r="1.6" /></svg>
          </span>
        )}
        <button className={`nt-box${it.checked ? ' on' : ''}`} aria-label={it.checked ? 'Untick' : 'Tick'}
          onClick={() => setItem(i, { checked: !it.checked })}>{it.checked && Ico.check}</button>
        {/* A textarea that grows with its text, so a long item wraps inside the
            note instead of scrolling sideways out of sight. */}
        <textarea rows={1} value={it.text} placeholder="List item"
          ref={(el) => { if (el) { el.style.height = 'auto'; el.style.height = `${el.scrollHeight}px` } }}
          onChange={(e) => setItem(i, { text: e.target.value.replace(/\n/g, ' ') })}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); addItemAfter(i) }
            if (e.key === 'Backspace' && !it.text && items.length > 1) { e.preventDefault(); setItems((xs) => xs.filter((_, j) => j !== i)) }
          }} />
        <button className="ne-x" aria-label="Remove item" onClick={() => setItems((xs) => (xs.length > 1 ? xs.filter((_, j) => j !== i) : [{ text: '', checked: false }]))}>{ActIc.close}</button>
      </div>
    )
  }

  return (
    <Sheet title={note ? 'Edit note' : kind === 'checklist' ? 'New list' : 'New note'} onClose={close}>
      <div className="ne" style={bg ? { background: bg } : undefined}>
        <div className="ne-top">
          <input className="ne-title" value={title} autoFocus={!note} placeholder="Title" onChange={(e) => setTitle(e.target.value)} />
          <button className={`nt-pinb static${pinned ? ' on' : ''}`} title={pinned ? 'Unpin' : 'Pin'} aria-label={pinned ? 'Unpin' : 'Pin'} onClick={() => setPinned(!pinned)}>{ActIc.pin}</button>
        </div>
        {kind === 'note' ? (
          <textarea className="ne-body" rows={5} value={body} placeholder="Take a note…" onChange={(e) => setBody(e.target.value)}
            ref={(el) => { if (el) { el.style.height = 'auto'; el.style.height = `${Math.max(120, el.scrollHeight)}px` } }} />
        ) : (
          <div className="ne-items">
            {openIdx.map(row)}
            <button className="ne-add" onClick={() => addItemAfter(items.length - 1)}>＋ List item</button>
            {tickedIdx.length > 0 && <>
              <button className="ne-ticked" onClick={() => setShowTicked(!showTicked)}>
                <span className={showTicked ? 'up' : ''}>⌄</span> {tickedIdx.length} checked item{tickedIdx.length === 1 ? '' : 's'}
              </button>
              {showTicked && tickedIdx.map(row)}
            </>}
          </div>
        )}
        {(rem || labels.length > 0) && (
          <div className="nt-tags">
            {rem && <span className={`nt-rem${reminderPast(reminder) ? ' past' : ''}`}>{Ico.bell}{rem}<button aria-label="Remove reminder" onClick={() => setReminder(null)}>{ActIc.close}</button></span>}
            {labels.map((l) => <span key={l} className="nt-label">{l}<button aria-label={`Remove ${l}`} onClick={() => setLabels((x) => x.filter((y) => y !== l))}>{ActIc.close}</button></span>)}
          </div>
        )}
        {note?.updated_at && <div className="ne-edited">Edited {new Date(note.updated_at.replace(' ', 'T')).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</div>}
        <div className="ne-bar">
          <Tool icon={Ico.bell} label="Remind me" tone="#2563eb">{(c) => <ReminderPicker value={reminder} onSave={(v) => { c(); setReminder(v) }} />}</Tool>
          <Tool icon={Ico.palette} label="Background colour" tone="#ca8a04">{(c) => <Palette value={color} onPick={(k) => { c(); setColor(k) }} />}</Tool>
          <Tool icon={ActIc.tag} label="Labels" tone="#7c3aed">{() => (
            <LabelPicker all={[...new Set([...allLabels, ...labels])]} chosen={labels}
              onAdd={(l) => setLabels((x) => (x.includes(l) ? x : [...x, l]))}
              onToggle={(l) => setLabels((x) => (x.includes(l) ? x.filter((y) => y !== l) : [...x, l]))} />
          )}</Tool>
          <button className="nt-tbtn" title={kind === 'note' ? 'Show checkboxes' : 'Hide checkboxes'} aria-label="Switch note or list"
            onClick={() => (kind === 'note' ? toChecklist() : toNote())}>{kind === 'note' ? Ico.checklist : NameIc.text}</button>
          {note && <button className="nt-tbtn" title={note.archived ? 'Unarchive' : 'Archive'} aria-label="Archive" onClick={() => onAct(note.id, 'archive')}>{ActIc.archive}</button>}
          <Tool icon={Ico.dots} label="More" align="left">{(c) => <>
            {kind === 'checklist' && <>
              <button className="dd-item mm-item" disabled={!tickedIdx.length} onClick={() => { c(); uncheckAll() }}><span className="mm-row">{ActIc.restore}<span>Uncheck all items</span></span></button>
              <button className="dd-item mm-item" disabled={!tickedIdx.length} onClick={() => { c(); deleteChecked() }}><span className="mm-row">{ActIc.trash}<span>Delete checked items</span></span></button>
              <button className="dd-item mm-item" onClick={() => { c(); toNote() }}><span className="mm-row">{NameIc.text}<span>Hide checkboxes</span></span></button>
            </>}
            {kind === 'note' && <button className="dd-item mm-item" onClick={() => { c(); toChecklist() }}><span className="mm-row">{Ico.checklist}<span>Show checkboxes</span></span></button>}
            {note && <button className="dd-item mm-item" onClick={() => { c(); onCopy(note.id) }}><span className="mm-row">{ActIc.copy}<span>Make a copy</span></span></button>}
            {note && <button className="dd-item mm-item danger" onClick={() => { c(); note.is_trashed ? onDel(note.id) : onAct(note.id, 'trash') }}><span className="mm-row">{ActIc.trash}<span>{note.is_trashed ? 'Delete for good' : 'Delete note'}</span></span></button>}
            {!note && <button className="dd-item mm-item danger" onClick={() => { c(); onClose() }}><span className="mm-row">{ActIc.trash}<span>Discard</span></span></button>}
          </>}</Tool>
          <span style={{ flex: 1 }} />
          <button className="btn ghost sm ne-close" onClick={close}>Close</button>
        </div>
      </div>
    </Sheet>
  )
}
