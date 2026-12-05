// The Google Drive behaviours for Files, kept out of Documents.tsx so that file
// stays about the page itself:
//   - ContextMenu: right-click on a file or folder, the menu at the pointer
//   - DetailsPanel: the (i) side panel — what a file is, where it lives, when
//   - uploadFiles / uploadFolder: many files at once, or a whole folder tree,
//     straight in without a form per file (the server takes one file per
//     request, so they go one after another and land in the folder you are in)
//   - DropOverlay: drag files from the desktop onto the page
//   - saveBlob: hand a downloaded file to the browser
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { api, errorMessage, tokenStore } from '../api'
import type { DocFolder, DocumentItem } from '../types'

// ------------------------------------------------------------------ menu

export type MenuItem = { label: string; icon?: ReactNode; onClick: () => void; danger?: boolean; hint?: string } | 'sep' | false | null | undefined

export function ContextMenu({ x, y, items, onClose }: { x: number; y: number; items: MenuItem[]; onClose: () => void }) {
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState({ left: x, top: y, visibility: 'hidden' as 'hidden' | 'visible' })

  // Keep it on screen: open up or left when the pointer is near an edge.
  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const w = el.offsetWidth, h = el.offsetHeight
    setPos({
      left: Math.max(8, Math.min(x, window.innerWidth - w - 8)),
      top: y + h > window.innerHeight - 8 ? Math.max(8, y - h) : y,
      visibility: 'visible',
    })
  }, [x, y])

  useEffect(() => {
    const down = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) onClose() }
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); onClose() } }
    // Closes when the person scrolls (wheel or finger), not on every scroll
    // event: the page itself scrolls a little while it settles, and listening
    // to `scroll` closed the menu before anyone saw it.
    const away = () => onClose()
    document.addEventListener('mousedown', down, true)
    document.addEventListener('keydown', key, true)
    window.addEventListener('wheel', away, { passive: true })
    window.addEventListener('touchmove', away, { passive: true })
    window.addEventListener('resize', away)
    return () => {
      document.removeEventListener('mousedown', down, true)
      document.removeEventListener('keydown', key, true)
      window.removeEventListener('wheel', away)
      window.removeEventListener('touchmove', away)
      window.removeEventListener('resize', away)
    }
  }, [onClose])

  const list = items.filter(Boolean) as (Exclude<MenuItem, false | null | undefined>)[]
  return createPortal(
    <div className="ctx-menu" ref={ref} role="menu" style={pos} onContextMenu={(e) => e.preventDefault()}>
      {list.map((it, i) => it === 'sep'
        ? <div key={`s${i}`} className="ctx-sep" role="separator" />
        : (
          <button key={it.label} role="menuitem" className={`ctx-item${it.danger ? ' danger' : ''}`}
            onClick={() => { onClose(); it.onClick() }}>
            <span className="ctx-ic">{it.icon}</span><span className="ctx-l">{it.label}</span>
            {it.hint && <kbd>{it.hint}</kbd>}
          </button>
        ))}
    </div>,
    document.body,
  )
}

// ------------------------------------------------------------------ details

function fmtWhen(iso?: string | null): string {
  if (!iso) return '—'
  const t = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso.replace(' ', 'T'))
  return Number.isNaN(t.getTime()) ? '—'
    : t.toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' })
}
function fmtSize(n?: number | null): string {
  if (!n) return '—'
  if (n < 1024) return `${n} bytes`
  if (n < 1048576) return `${(n / 1024).toFixed(0)} KB (${n.toLocaleString()} bytes)`
  return `${(n / 1048576).toFixed(1)} MB (${n.toLocaleString()} bytes)`
}
const TYPE_NAMES: Record<string, string> = {
  pdf: 'PDF document', jpg: 'JPEG image', jpeg: 'JPEG image', png: 'PNG image', webp: 'WebP image', heic: 'HEIC photo',
  xlsx: 'Excel spreadsheet', xls: 'Excel spreadsheet', csv: 'CSV spreadsheet', docx: 'Word document', doc: 'Word document',
  pptx: 'PowerPoint deck', txt: 'Text file', zip: 'Zip archive',
}

export function DetailsPanel({ d, location, catLabel, onClose, onOpen, onDownload }: {
  d: DocumentItem; location: string; catLabel: string
  onClose: () => void; onOpen: () => void; onDownload: () => void
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [onClose])
  const ext = (d.ext || '').toLowerCase()
  const rows: [string, ReactNode][] = [
    ['Type', TYPE_NAMES[ext] || (ext ? `${ext.toUpperCase()} file` : 'File')],
    ['Size', fmtSize(d.size_bytes)],
    ['Location', location],
    ['Category', catLabel],
    ['Modified', fmtWhen(d.updated_at || d.created_at)],
    ['Created', fmtWhen(d.created_at)],
  ]
  if (d.doc_number) rows.push(['Number', d.doc_number])
  if (d.expiry_date) rows.push(['Expires', `${d.expiry_fmt || d.expiry_date}${d.expiry_status === 'expired' ? ' · expired' : d.expiry_status === 'soon' ? ' · soon' : ''}`])
  if (d.notes) rows.push(['Notes', d.notes])
  return createPortal(
    <aside className="drv-details" role="complementary" aria-label={`Details for ${d.title}`}>
      <div className="drv-dh">
        <strong title={d.title}>{d.title}</strong>
        <button className="act-ic" onClick={onClose} aria-label="Close details">✕</button>
      </div>
      <div className="drv-dprev">
        <span className="drv-dbadge">{(ext || 'file').toUpperCase().slice(0, 4)}</span>
        {!!d.is_favourite && <span className="drv-dstar">★ Starred</span>}
      </div>
      <div className="drv-dacts">
        <button className="btn sm" onClick={onOpen}>Open</button>
        <button className="btn ghost sm" onClick={onDownload}>Download</button>
      </div>
      <h4>File details</h4>
      <dl className="drv-dl">
        {rows.map(([k, v]) => (<div key={k}><dt>{k}</dt><dd>{v}</dd></div>))}
      </dl>
    </aside>,
    document.body,
  )
}

// ------------------------------------------------------------------ upload

async function uploadOne(file: File): Promise<DocumentItem> {
  const fd = new FormData()
  fd.append('file', file)
  const r = await fetch('/api/documents', {
    method: 'POST', body: fd, headers: { Authorization: `Bearer ${tokenStore.get()}` },
  })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || `Could not upload ${file.name}`)
  return j.item as DocumentItem
}

export type UploadProgress = { done: number; total: number; failed: number; name: string }

/** Upload files one after another into `folderId` (0 = top level). Returns the
 *  number that arrived; failures are counted, not thrown, so one bad file does
 *  not stop the other forty. */
export async function uploadFiles(files: File[], folderId: number, onProgress: (p: UploadProgress) => void,
  folderOf?: (f: File) => Promise<number>): Promise<{ ok: number; failed: string[] }> {
  const failed: string[] = []
  let ok = 0
  for (let i = 0; i < files.length; i++) {
    const f = files[i]
    onProgress({ done: i, total: files.length, failed: failed.length, name: f.name })
    try {
      const item = await uploadOne(f)
      const target = folderOf ? await folderOf(f) : folderId
      if (target) await api('/api/documents/move', { method: 'POST', body: { ids: [item.id], folder_id: target } })
      ok++
    } catch (e) {
      failed.push(`${f.name}: ${errorMessage(e)}`)
    }
  }
  onProgress({ done: files.length, total: files.length, failed: failed.length, name: '' })
  return { ok, failed }
}

/** Upload a folder picked with "Upload folder" (or dropped): its sub-folders
 *  are made under `baseFolder` first, then each file goes into its own. */
export async function uploadFolder(files: File[], baseFolder: number, onProgress: (p: UploadProgress) => void) {
  const all = await api<{ items: DocFolder[] }>('/api/documents/folders').then((r) => r.items).catch(() => [] as DocFolder[])
  const cache = new Map<string, number>()
  async function ensure(parts: string[]): Promise<number> {
    let parent = baseFolder
    let key = ''
    for (const name of parts) {
      key += '/' + name
      const hit = cache.get(key)
      if (hit) { parent = hit; continue }
      const existing = all.find((f) => f.name === name && (f.parent_id || 0) === parent)
      let id = existing?.id
      if (!id) {
        const r = await api<{ item: DocFolder }>('/api/documents/folders',
          { method: 'POST', body: { name, parent_id: parent || null } })
        id = r.item.id
        all.push(r.item)
      }
      cache.set(key, id)
      parent = id
    }
    return parent
  }
  return uploadFiles(files, baseFolder, onProgress, (f) => {
    const rel = (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name
    const parts = rel.split('/').slice(0, -1)
    return parts.length ? ensure(parts) : Promise.resolve(baseFolder)
  })
}

// ------------------------------------------------------------------ misc

export function DropOverlay({ where }: { where: string }) {
  return (
    <div className="drv-drop" aria-live="polite">
      <div>
        <svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5M4 20h16" /></svg>
        <strong>Drop files to upload</strong>
        <span>They go into {where}</span>
      </div>
    </div>
  )
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
