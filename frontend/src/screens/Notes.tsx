// Notes — a Google-Keep-style module. A masonry of coloured cards (notes and
// checklists), pinned ones first, with an editor sheet, colours, labels, pin,
// archive and a recycle bin, and search across titles, bodies and checklist lines.
import { useCallback, useEffect, useState } from 'react'
import { api } from '../api'
import { useToast } from '../toast'
import { Sheet, Field, Dropdown, ActionIcon, ActIc } from '../ui'
import { IcNote } from '../icons'
import type { Note, NoteItem } from '../types'

// Keep's pastels. Fixed (not theme vars) because a note's colour is its identity
// and should read the same in light and dark; text is forced dark to suit them.
const COLORS: { key: string; bg: string }[] = [
  { key: 'default', bg: '' },
  { key: 'red', bg: '#faafa8' },
  { key: 'orange', bg: '#f39f76' },
  { key: 'yellow', bg: '#fff8b8' },
  { key: 'green', bg: '#e2f6d3' },
  { key: 'teal', bg: '#b4ddd3' },
  { key: 'blue', bg: '#d4e4ed' },
  { key: 'darkblue', bg: '#aeccdc' },
  { key: 'purple', bg: '#d3bfdb' },
  { key: 'pink', bg: '#f6e2dd' },
  { key: 'brown', bg: '#e9e3d4' },
  { key: 'grey', bg: '#efeff1' },
]
const bgOf = (c: string) => COLORS.find((x) => x.key === c)?.bg || ''

type Bucket = 'active' | 'archived' | 'trashed'

export default function Notes() {
  const toast = useToast()
  const [notes, setNotes] = useState<Note[]>([])
  const [labels, setLabels] = useState<string[]>([])
  const [bucket, setBucket] = useState<Bucket>('active')
  const [label, setLabel] = useState('')
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [editing, setEditing] = useState<Note | 'new' | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const p = new URLSearchParams({ bucket })
      if (label) p.set('label', label)
      if (q.trim()) p.set('q', q.trim())
      const d = await api<{ items: Note[]; labels: string[] }>(`/api/notes?${p}`)
      setNotes(d.items || [])
      setLabels(d.labels || [])
    } catch { setNotes([]) } finally { setLoading(false) }
  }, [bucket, label, q])
  useEffect(() => { load() }, [load])

  async function act(id: number, path: string) {
    try { await api(`/api/notes/${id}/${path}`, { method: 'POST' }); load() }
    catch { toast('Could not do that') }
  }
  async function del(id: number) {
    try { await api(`/api/notes/${id}`, { method: 'DELETE' }); toast('Deleted'); load() }
    catch { toast('Could not delete') }
  }
  async function save(body: Partial<Note>, id?: number) {
    try {
      if (id) await api(`/api/notes/${id}`, { method: 'PUT', body })
      else await api('/api/notes', { method: 'POST', body })
      setEditing(null); load()
    } catch { toast('Could not save the note') }
  }

  const pinned = notes.filter((n) => n.pinned)
  const others = notes.filter((n) => !n.pinned)

  return (
    <div className="screen mod-screen notes-screen" style={{ '--mod': '#ca8a04' } as React.CSSProperties}>
      {/* The banner every module has: name and count, one search, and New. */}
      <section className="files-band notes-band">
        <div className="fb-title">
          <span className="fb-ic"><IcNote /></span>
          <div><h1>Notes</h1><span>{loading ? 'Loading…' : `${notes.length} ${bucket === 'active' ? 'note' : bucket === 'archived' ? 'archived note' : 'in the bin'}${notes.length === 1 || bucket === 'trashed' ? '' : 's'}`}</span></div>
        </div>
        <label className="fb-search">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input placeholder="Search notes and checklists" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search notes" />
          {q && <button className="fb-clear" onClick={() => setQ('')} aria-label="Clear search">✕</button>}
        </label>
        <button className="fb-new" onClick={() => { setBucket('active'); setEditing('new') }}>
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
          New note
        </button>
      </section>

      {/* Notes / Archive / Bin and the labels, as one chip row. */}
      <div className="fb-chips">
        <div className="fb-chip-row" role="tablist" aria-label="Notes">
          {(['active', 'archived', 'trashed'] as Bucket[]).map((b) => (
            <button key={b} role="tab" aria-selected={bucket === b}
              className={`fb-chip${bucket === b ? ' on' : ''}`}
              style={{ '--cc': b === 'active' ? '#ca8a04' : b === 'archived' ? '#0d9488' : '#e11d48' } as React.CSSProperties}
              onClick={() => { setBucket(b); setLabel('') }}>
              {b === 'active' ? 'Notes' : b === 'archived' ? 'Archive' : 'Bin'}
              {bucket === b && !loading && <em>{notes.length}</em>}
            </button>
          ))}
          {labels.length > 0 && <span className="nt-sep" />}
          {labels.slice(0, 8).map((l) => (
            <button key={l} className={`fb-chip${label === l ? ' on' : ''}`} style={{ '--cc': '#7c3aed' } as React.CSSProperties}
              onClick={() => setLabel(label === l ? '' : l)}>{ActIc.tag}{l}</button>
          ))}
          {labels.length > 8 && (
            <Dropdown tone="#7c3aed" active={!!label && labels.indexOf(label) >= 8} label="More labels">
              {(close) => <>{labels.slice(8).map((l) => (
                <button key={l} className={`dd-item${label === l ? ' on' : ''}`} onClick={() => { setLabel(l); close() }}>{l}</button>
              ))}</>}
            </Dropdown>
          )}
        </div>
      </div>

      {/* The "Take a note…" bar, the way Google Keep opens. */}
      {bucket === 'active' && (
        <button className="nt-take" onClick={() => setEditing('new')}>
          <span className="nt-take-ic"><IcNote /></span>
          <span className="nt-take-t">Take a note…</span>
          <span className="nt-take-k">{ActIc.edit} Note</span>
          <span className="nt-take-k">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M8 12l3 3 5-6" /></svg>
            Checklist
          </span>
        </button>
      )}

      {loading ? (
        <div className="muted" style={{ padding: 24 }}>Loading…</div>
      ) : notes.length === 0 ? (
        <div className="bin-emptystate">
          <span><IcNote /></span>
          <strong>{q ? 'No notes match that' : bucket === 'active' ? 'No notes yet' : bucket === 'archived' ? 'Nothing archived' : 'The bin is empty'}</strong>
          <small>{bucket === 'active' && !q ? 'Jot something down or start a checklist with “Take a note…”.' : bucket === 'trashed' ? 'Notes you delete wait here.' : ''}</small>
        </div>
      ) : (
        bucket === 'active' && pinned.length > 0 ? (
          <>
            <div className="nt-sec">{ActIc.pin} Pinned</div>
            <Masonry notes={pinned} onOpen={setEditing} onAct={act} onDel={del} bucket={bucket} />
            {others.length > 0 && (
              <>
                <div className="nt-sec">Others</div>
                <Masonry notes={others} onOpen={setEditing} onAct={act} onDel={del} bucket={bucket} />
              </>
            )}
          </>
        ) : (
          <Masonry notes={notes} onOpen={setEditing} onAct={act} onDel={del} bucket={bucket} />
        )
      )}

      {editing && (
        <NoteEditor note={editing === 'new' ? null : editing}
          onSave={save} onClose={() => setEditing(null)}
          onAct={act} onDel={del} />
      )}
    </div>
  )
}

function Masonry({ notes, onOpen, onAct, onDel, bucket }: {
  notes: Note[]; onOpen: (n: Note) => void; bucket: Bucket
  onAct: (id: number, path: string) => void; onDel: (id: number) => void
}) {
  if (notes.length === 0) return null
  return (
    <div className="nt-grid">
      {notes.map((n) => (
        <NoteCard key={n.id} n={n} onOpen={() => onOpen(n)} onAct={onAct} onDel={onDel} bucket={bucket} />
      ))}
    </div>
  )
}

function NoteCard({ n, onOpen, onAct, onDel, bucket }: {
  n: Note; onOpen: () => void; bucket: Bucket
  onAct: (id: number, path: string) => void; onDel: (id: number) => void
}) {
  const bg = bgOf(n.color)
  const done = n.items.filter((i) => i.checked).length
  return (
    <div className={`nt-card${bg ? ' tinted' : ''}`} style={bg ? { background: bg } : undefined} onClick={onOpen}
      role="button" tabIndex={0} onKeyDown={(e) => { if (e.key === 'Enter') onOpen() }}>
      {!!n.pinned && <span className="nt-pin" title="Pinned">{ActIc.pin}</span>}
      {n.title && <div className="nt-title">{n.title}</div>}
      {n.kind === 'checklist' ? (
        <div>
          {n.items.slice(0, 8).map((it, i) => (
            <div key={i} className={`nt-item${it.checked ? ' done' : ''}`}>
              <span className="nt-box" aria-hidden="true">{it.checked && <svg viewBox="0 0 24 24" width="11" height="11" fill="none" stroke="currentColor" strokeWidth="3.4" strokeLinecap="round"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>}</span>
              <span>{it.text}</span>
            </div>
          ))}
          {n.items.length > 8 && <div style={{ fontSize: 12, opacity: 0.7 }}>+{n.items.length - 8} more</div>}
          {n.items.length > 0 && (
            <div className="nt-prog"><i style={{ width: `${Math.round((done / n.items.length) * 100)}%` }} /><span>{done}/{n.items.length} done</span></div>
          )}
        </div>
      ) : (
        n.body && <div className="nt-body">{n.body}</div>
      )}
      {n.labels.length > 0 && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 8 }}>
          {n.labels.map((l) => <span key={l} className="nt-label">{l}</span>)}
        </div>
      )}
      <div className="row-acts note-acts" onClick={(e) => e.stopPropagation()}>
        {bucket === 'trashed' ? (
          <>
            <ActionIcon label="Restore" onClick={() => onAct(n.id, 'restore')}>{ActIc.restore}</ActionIcon>
            <ActionIcon label="Delete for good" danger onClick={() => onDel(n.id)}>{ActIc.trash}</ActionIcon>
          </>
        ) : (
          <>
            <ActionIcon label={n.pinned ? 'Unpin' : 'Pin to top'} onClick={() => onAct(n.id, 'pin')}>{ActIc.pin}</ActionIcon>
            <ActionIcon label={bucket === 'archived' ? 'Unarchive' : 'Archive'} onClick={() => onAct(n.id, 'archive')}>{ActIc.archive}</ActionIcon>
            <ActionIcon label="Move to bin" danger onClick={() => onAct(n.id, 'trash')}>{ActIc.trash}</ActionIcon>
          </>
        )}
      </div>
    </div>
  )
}


function NoteEditor({ note, onSave, onClose, onAct, onDel }: {
  note: Note | null
  onSave: (body: Partial<Note>, id?: number) => void
  onClose: () => void
  onAct: (id: number, path: string) => void
  onDel: (id: number) => void
}) {
  const [title, setTitle] = useState(note?.title || '')
  const [kind, setKind] = useState<'note' | 'checklist'>(note?.kind || 'note')
  const [body, setBody] = useState(note?.body || '')
  const [color, setColor] = useState(note?.color || 'default')
  const [labels, setLabels] = useState<string[]>(note?.labels || [])
  const [labelInput, setLabelInput] = useState('')
  const [items, setItems] = useState<NoteItem[]>(note?.items?.length ? note.items : [{ text: '', checked: false }])
  const [pinned, setPinned] = useState(!!note?.pinned)

  function setItem(i: number, patch: Partial<NoteItem>) {
    setItems((xs) => xs.map((it, j) => j === i ? { ...it, ...patch } : it))
  }
  function addItem() { setItems((xs) => [...xs, { text: '', checked: false }]) }
  function removeItem(i: number) { setItems((xs) => xs.filter((_, j) => j !== i)) }
  function addLabelFromInput() {
    const l = labelInput.trim()
    if (l && !labels.includes(l)) setLabels((xs) => [...xs, l])
    setLabelInput('')
  }

  function submit() {
    const body_: Partial<Note> = {
      title, kind, color, labels, pinned,
      body: kind === 'note' ? body : '',
      items: kind === 'checklist' ? items.filter((it) => it.text.trim()) : [],
    }
    onSave(body_, note?.id)
  }

  return (
    <Sheet title={note ? 'Edit note' : 'New note'} onClose={onClose}>
      <Field label="Title"><input className="input" value={title} autoFocus
        onChange={(e) => setTitle(e.target.value)} placeholder="Title" /></Field>

      {/* Note ⇄ Checklist */}
      <div className="doc-cats" style={{ marginBottom: 6 }}>
        <button className={`chip${kind === 'note' ? ' on' : ''}`} onClick={() => setKind('note')}>📝 Note</button>
        <button className={`chip${kind === 'checklist' ? ' on' : ''}`} onClick={() => setKind('checklist')}>☑ Checklist</button>
      </div>

      {kind === 'note' ? (
        <Field label="Note"><textarea className="input" rows={6} value={body}
          onChange={(e) => setBody(e.target.value)} placeholder="Write something…" /></Field>
      ) : (
        <Field label="Items">
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {items.map((it, i) => (
              <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <input type="checkbox" checked={it.checked} onChange={(e) => setItem(i, { checked: e.target.checked })} />
                <input className="input" value={it.text} placeholder="List item"
                  onChange={(e) => setItem(i, { text: e.target.value })}
                  onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addItem() } }}
                  style={{ flex: 1, textDecoration: it.checked ? 'line-through' : 'none' }} />
                <button className="btn ghost sm" onClick={() => removeItem(i)}>×</button>
              </div>
            ))}
            <button className="btn ghost sm" onClick={addItem} style={{ alignSelf: 'flex-start' }}>＋ Add item</button>
          </div>
        </Field>
      )}

      {/* Colour */}
      <Field label="Colour">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {COLORS.map((c) => (
            <button key={c.key} title={c.key} onClick={() => setColor(c.key)} style={{
              width: 28, height: 28, borderRadius: 999, cursor: 'pointer',
              background: c.bg || 'var(--card)',
              border: color === c.key ? '2px solid var(--brand)' : '1px solid var(--line)',
            }} />
          ))}
        </div>
      </Field>

      {/* Labels */}
      <Field label="Labels">
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 6 }}>
          {labels.map((l) => (
            <span key={l} className="pill" style={{ cursor: 'pointer' }}
              onClick={() => setLabels((xs) => xs.filter((x) => x !== l))}>{l} ×</span>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <input className="input" value={labelInput} placeholder="Add a label"
            onChange={(e) => setLabelInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addLabelFromInput() } }} style={{ flex: 1 }} />
          <button className="btn ghost sm" onClick={addLabelFromInput}>Add</button>
        </div>
      </Field>

      <label style={{ display: 'flex', gap: 8, alignItems: 'center', margin: '8px 0' }}>
        <input type="checkbox" checked={pinned} onChange={(e) => setPinned(e.target.checked)} /> Pin to top
      </label>

      <button className="btn block" onClick={submit}
        disabled={!title.trim() && !body.trim() && !items.some((i) => i.text.trim())}>
        {note ? 'Save changes' : 'Create note'}
      </button>

      {note && (
        <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
          <button className="btn ghost sm" onClick={() => { onAct(note.id, 'archive'); onClose() }}>🗄 Archive</button>
          <button className="btn ghost sm" onClick={() => { onDel(note.id); onClose() }}>🗑 Delete</button>
        </div>
      )}
    </Sheet>
  )
}
