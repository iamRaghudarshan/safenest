// The recycle bin, shared by Files and Media.
//
// A coloured banner (count, Restore all, Empty bin), a note on what the bin is
// for, then the items: a compact list for files, a photo grid for media. Each
// item carries two small actions — Restore and Delete forever — instead of two
// full-width buttons per row. Deleting forever, or emptying the bin, asks first
// in a small dialog that says exactly what will go.
import { useState, type CSSProperties, type ReactNode } from 'react'
import { Sheet, Spinner, ActIc } from '../ui'
import { useOverlayBack } from '../nav'

export type BinItem = { id: number; title: string; sub?: string; thumb?: ReactNode; size?: string; deleted?: string }

export function BinView({ title, noun, tone, layout, items, canEdit, onBack, onRestore, onDestroy, onRestoreAll, onEmpty }: {
  title: string
  /** 'file' / 'photo' — for "3 files", "Delete 3 photos forever". */
  noun: string
  tone: string
  layout: 'list' | 'grid'
  items: BinItem[] | null
  canEdit: boolean
  onBack: () => void
  onRestore: (id: number) => Promise<void>
  onDestroy: (id: number) => Promise<void>
  onRestoreAll: () => Promise<void>
  onEmpty: () => Promise<void>
}) {
  useOverlayBack(onBack)
  const [confirm, setConfirm] = useState<BinItem | null>(null)
  const [emptyOpen, setEmptyOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const count = items?.length ?? 0
  const plural = (n: number) => `${n.toLocaleString()} ${noun}${n === 1 ? '' : 's'}`

  async function run(fn: () => Promise<void>) {
    setBusy(true)
    try { await fn() } finally { setBusy(false) }
  }

  return (
    <div className="screen bin-screen" style={{ '--bin': tone } as CSSProperties}>
      <section className="files-band bin-band">
        <button className="fb-back" onClick={onBack} aria-label="Back">‹</button>
        <div className="fb-title">
          <span className="fb-ic">{ActIc.bin}</span>
          <div><h1>{title}</h1><span>{items ? (count ? plural(count) : 'Empty') : 'Loading…'}</span></div>
        </div>
        <span style={{ flex: 1 }} />
        {canEdit && count > 0 && (
          <>
            <button className="fb-btn" disabled={busy} onClick={() => run(onRestoreAll)}>{ActIc.restore} Restore all</button>
            <button className="fb-new bin-empty" disabled={busy} onClick={() => setEmptyOpen(true)}>{ActIc.trash} Empty bin</button>
          </>
        )}
      </section>

      <p className="bin-note">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 8v5M12 16h.01" /></svg>
        Items here are removed for good after 30 days. Restore puts them back where they were.
      </p>

      {!items ? <Spinner />
        : count === 0 ? (
          <div className="bin-emptystate">
            <span>{ActIc.bin}</span>
            <strong>The bin is empty</strong>
            <small>Anything you delete waits here for 30 days before it is gone.</small>
          </div>
        ) : layout === 'list' ? (
          <div className="bin-list">
            <div className="bin-lh"><span /><span>Name</span><span>Deleted</span><span>Size</span><span /></div>
            {items.map((it) => (
              <div key={it.id} className="bin-row">
                <span className="bin-thumb">{it.thumb}</span>
                <span className="bin-name"><b>{it.title}</b>{it.sub && <small>{it.sub}</small>}</span>
                <span className="bin-col">{it.deleted || '—'}</span>
                <span className="bin-col">{it.size || '—'}</span>
                <span className="bin-acts">
                  {canEdit && <>
                    <button className="bin-restore" disabled={busy} onClick={() => run(() => onRestore(it.id))}>{ActIc.restore} Restore</button>
                    <button className="act-ic danger" title="Delete forever" aria-label={`Delete ${it.title} forever`} onClick={() => setConfirm(it)}>{ActIc.trash}</button>
                  </>}
                </span>
              </div>
            ))}
          </div>
        ) : (
          <div className="bin-grid">
            {items.map((it) => (
              <div key={it.id} className="bin-tile">
                <span className="bin-tile-img">{it.thumb}</span>
                <span className="bin-tile-cap">{it.deleted ? `Deleted ${it.deleted}` : it.title}</span>
                {canEdit && (
                  <span className="bin-tile-acts">
                    <button className="bin-restore" disabled={busy} onClick={() => run(() => onRestore(it.id))}>{ActIc.restore} Restore</button>
                    <button className="act-ic danger" title="Delete forever" aria-label="Delete forever" onClick={() => setConfirm(it)}>{ActIc.trash}</button>
                  </span>
                )}
              </div>
            ))}
          </div>
        )}

      {confirm && (
        <Sheet title="Delete forever?" onClose={() => setConfirm(null)} size="sm">
          <div className="bin-confirm">
            <span className="bin-thumb lg">{confirm.thumb}</span>
            <div><b>{confirm.title}</b>{confirm.sub && <small>{confirm.sub}</small>}</div>
          </div>
          <p className="bin-warn">This {noun} and its file are removed for good. This can’t be undone.</p>
          <div className="nf-acts">
            <button className="btn ghost" onClick={() => setConfirm(null)}>Cancel</button>
            <button className="btn danger" disabled={busy}
              onClick={() => run(async () => { await onDestroy(confirm.id); setConfirm(null) })}>Delete forever</button>
          </div>
        </Sheet>
      )}
      {emptyOpen && (
        <Sheet title="Empty the bin?" onClose={() => setEmptyOpen(false)} size="sm">
          <p className="bin-warn">All <b>{plural(count)}</b> in the bin, and their files, are removed for good. This can’t be undone.</p>
          <div className="nf-acts">
            <button className="btn ghost" onClick={() => setEmptyOpen(false)}>Cancel</button>
            <button className="btn danger" disabled={busy}
              onClick={() => run(async () => { await onEmpty(); setEmptyOpen(false) })}>{busy ? 'Deleting…' : `Delete all ${count}`}</button>
          </div>
        </Sheet>
      )}
    </div>
  )
}
