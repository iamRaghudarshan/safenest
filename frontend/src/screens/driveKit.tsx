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

/** Straight into its folder in the same request. It used to upload to the top
 *  level and then move, so a failed move left the file loose in My files and
 *  every file cost two requests. */
async function uploadOne(file: File, folderId = 0): Promise<DocumentItem> {
  const fd = new FormData()
  // The name given explicitly: from the folder picker the browser otherwise
  // sends the whole path ("Trip/Day 1/IMG_1.jpg"), and that became the title.
  fd.append('file', file, file.name)
  if (folderId) fd.append('folder_id', String(folderId))
  const r = await fetch('/api/documents', {
    method: 'POST', body: fd, headers: { Authorization: `Bearer ${tokenStore.get()}` },
  })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(j.detail || `Could not upload ${file.name}`)
  return j.item as DocumentItem
}

export type UploadProgress = { done: number; total: number; failed: number; name: string; reading?: boolean }
export type UploadResult = { ok: number; failed: string[]; skipped: number }

/** One file waiting to go up. Its name and folder path are known at once; the
 *  File itself is fetched only when its turn comes.
 *
 *  That laziness is the fix for "the page freezes when I upload a folder". In
 *  Chrome a File from a folder pick is a handle onto the disk, and reading
 *  anything about it — even its size — is a synchronous trip to the disk on
 *  the page's only thread. Checking 20,000 sizes up front blocked the page for
 *  3.2 s (measured), and a real folder is bigger and its disk slower. Now
 *  nothing touches a file until it is being uploaded. */
export type Pending = { name: string; path: string; file: () => Promise<File> }

export function pendingOf(f: File, path?: string): Pending {
  const rel = path || (f as File & { webkitRelativePath?: string }).webkitRelativePath || f.name
  return { name: f.name, path: rel, file: async () => f }
}

/** The system's own bookkeeping files (desktop.ini, Thumbs.db, .DS_Store and
 *  other dot-files), which nobody means to upload. By NAME only, for the reason
 *  above; empty files are caught when each is read. */
export function isJunkName(name: string): boolean {
  const n = name.toLowerCase()
  return n.startsWith('.') || n === 'desktop.ini' || n === 'thumbs.db'
}

// ---- where an upload got to, kept across a crash
//
// "The browser crashed while uploading" left nothing behind to say which file,
// how far, or in which browser. This writes the position down before every
// file, so the next time Files opens it can say where the last upload stopped
// and send the same line to the computer's upload log.
const MARK = 'sn.docs.upload'
type Mark = { total: number; done: number; name: string; bytes: number; folder: boolean; at: number; ua: string }

function mark(m: Mark | null) {
  try { m ? localStorage.setItem(MARK, JSON.stringify(m)) : localStorage.removeItem(MARK) } catch { /* private mode */ }
}

/** An upload that never reached its end on the last visit, or null. Clears it. */
export function takeUnfinishedUpload(): Mark | null {
  try {
    const raw = localStorage.getItem(MARK)
    localStorage.removeItem(MARK)
    if (!raw) return null
    const m = JSON.parse(raw) as Mark
    api('/api/gallery/backup/report', {
      method: 'POST',
      body: [{ name: `WEB Files ${m.folder ? 'folder' : 'files'} upload`, bytes: m.bytes,
        reason: `stopped at ${m.done + 1} of ${m.total} (${m.name}), started ${new Date(m.at).toISOString()}`,
        detail: m.ua }],
    }).catch(() => { /* a diagnostic must not become an error */ })
    return m
  } catch { return null }
}

/** Upload files one after another into `folderId` (0 = top level). Returns the
 *  number that arrived; failures are counted, not thrown, so one bad file does
 *  not stop the other forty. */
export async function uploadFiles(items: Pending[], folderId: number, onProgress: (p: UploadProgress) => void,
  folderOf?: (p: Pending) => Promise<number>, asFolder = false): Promise<UploadResult> {
  const failed: string[] = []
  const real = items.filter((p) => !isJunkName(p.name))
  let skipped = items.length - real.length
  let ok = 0
  const at = Date.now()
  // Leaving mid-upload stops it; say so before the tab closes.
  const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
  window.addEventListener('beforeunload', guard)
  try {
    for (let i = 0; i < real.length; i++) {
      const p = real[i]
      mark({ total: real.length, done: i, name: p.path, bytes: 0, folder: asFolder, at, ua: navigator.userAgent })
      onProgress({ done: i, total: real.length, failed: failed.length, name: p.name })
      try {
        const f = await p.file()
        // An empty file is refused by the server; it is not a failure.
        if (!f.size) { skipped++; continue }
        const target = folderOf ? await folderOf(p) : folderId
        await uploadOne(f, target)
        ok++
      } catch (e) {
        failed.push(`${p.name}: ${errorMessage(e)}`)
      }
    }
  } finally {
    window.removeEventListener('beforeunload', guard)
    mark(null)
  }
  onProgress({ done: real.length, total: real.length, failed: failed.length, name: '' })
  return { ok, failed, skipped }
}

// ---- reading a folder without freezing the page

type DirHandle = { kind: 'directory'; name: string; values: () => AsyncIterable<DirHandle | FileHandle> }
type FileHandle = { kind: 'file'; name: string; getFile: () => Promise<File> }

/** Chrome and Edge can hand the page a folder to read at its own pace. */
export const canPickFolder = typeof window !== 'undefined' && 'showDirectoryPicker' in window

/** Let the page draw and answer clicks between batches. */
const breathe = () => new Promise<void>((r) => setTimeout(r, 0))

/** Ask for a folder and list what is in it, a batch at a time, reporting the
 *  count as it goes. Returns null when the person cancels.
 *
 *  The old folder input made the BROWSER list every file in the folder before
 *  the page saw any of them, on the page's own thread: a large folder froze
 *  the tab ("Page unresponsive") for as long as that took, with nothing on
 *  screen to say why. Here the listing is the page's, it yields between
 *  batches, and the person sees "Reading folder… 12,400 files". */
export async function pickFolder(onCount: (n: number) => void): Promise<{ name: string; items: Pending[] } | null> {
  let root: DirHandle
  try {
    root = await (window as unknown as { showDirectoryPicker: (o: object) => Promise<DirHandle> })
      .showDirectoryPicker({ mode: 'read' })
  } catch (e) {
    if ((e as { name?: string })?.name === 'AbortError') return null
    throw e
  }
  const items: Pending[] = []
  let sinceYield = 0
  async function walk(dir: DirHandle, prefix: string): Promise<void> {
    for await (const h of dir.values()) {
      if (h.kind === 'file') {
        if (isJunkName(h.name)) continue
        const fh = h
        items.push({ name: fh.name, path: `${prefix}/${fh.name}`, file: () => fh.getFile() })
      } else if (!h.name.startsWith('.')) {
        await walk(h, `${prefix}/${h.name}`)
      }
      if (++sinceYield >= 100) { sinceYield = 0; onCount(items.length); await breathe() }
    }
  }
  await walk(root, root.name)
  onCount(items.length)
  return { name: root.name, items }
}

/** Files dropped onto the page, with folders opened up. `dataTransfer.files`
 *  holds a dropped folder as one unreadable entry, so dropping a folder used to
 *  fail; this walks it the way the folder picker does, and fetches each File
 *  only when it is uploaded. */
export async function filesFromDrop(dt: DataTransfer): Promise<{ items: Pending[]; hasFolder: boolean }> {
  type Entry = { isFile: boolean; isDirectory: boolean; name: string; fullPath: string
    file?: (ok: (f: File) => void, bad: (e: unknown) => void) => void
    createReader?: () => { readEntries: (ok: (es: Entry[]) => void, bad: (e: unknown) => void) => void } }
  const entries: Entry[] = []
  for (const it of [...dt.items]) {
    const e = (it as DataTransferItem & { webkitGetAsEntry?: () => Entry | null }).webkitGetAsEntry?.()
    if (e) entries.push(e)
  }
  if (!entries.length || !entries.some((e) => e.isDirectory)) {
    return { items: [...dt.files].map((f) => pendingOf(f, f.name)), hasFolder: false }
  }
  const items: Pending[] = []
  let sinceYield = 0
  async function walk(e: Entry): Promise<void> {
    if (e.isFile && e.file) {
      const read = e.file.bind(e)
      items.push({ name: e.name, path: e.fullPath.replace(/^\//, ''),
        file: () => new Promise<File>((ok, bad) => read(ok, bad)) })
    } else if (e.isDirectory && e.createReader) {
      const reader = e.createReader()
      // readEntries answers in batches (100 in Chrome) until it returns none.
      for (;;) {
        const batch = await new Promise<Entry[]>((ok, bad) => reader.readEntries(ok, bad)).catch(() => [] as Entry[])
        if (!batch.length) break
        for (const c of batch) await walk(c)
      }
    }
    if (++sinceYield >= 250) { sinceYield = 0; await breathe() }
  }
  for (const e of entries) await walk(e)
  return { items, hasFolder: true }
}

/** Upload a folder (picked or dropped): its sub-folders are made under
 *  `baseFolder` as they are reached, and each file goes straight into its own. */
export async function uploadFolder(items: Pending[], baseFolder: number, onProgress: (p: UploadProgress) => void) {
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
  return uploadFiles(items, baseFolder, onProgress, (p) => {
    const parts = p.path.split('/').slice(0, -1)
    return parts.length ? ensure(parts) : Promise.resolve(baseFolder)
  }, true)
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
