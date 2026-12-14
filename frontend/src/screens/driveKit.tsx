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
  if (n < 1024 ** 3) return `${(n / 1048576).toFixed(1)} MB (${n.toLocaleString()} bytes)`
  return `${(n / 1024 ** 3).toFixed(2)} GB (${n.toLocaleString()} bytes)`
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

// Every file goes up in 8 MB pieces (/api/documents/upload/chunk).
//
// One request per file is what left an upload frozen on "51 of 67" on 14 Dec
// 2026: over the internet the app is behind Cloudflare, a request that
// stalls there never answers, and the page waited for it for ever. Cloudflare
// also refuses any request over 100 MB, so a large file could never arrive.
// In pieces, nothing is ever bigger than 8 MB, every piece has a time limit
// and is retried, the computer says how much it already holds so a retry
// carries on from there, and a file's id is derived from the file itself so
// choosing it again after a closed tab resumes rather than restarts. Size is
// limited only by the free space on the computer.
const PIECE = 8 * 1024 * 1024
const MIN_PIECE = 1024 * 1024
const PIECE_TIMEOUT_MS = 60_000
const MAX_FAILURES = 20          // in a row, ~8 minutes of backing off
const PARALLEL = 3

type Reply = { status: number; body: Record<string, unknown> & { detail?: string } }

async function call(url: string, init: RequestInit = {}, timeoutMs = 30_000): Promise<Reply> {
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), timeoutMs)
  try {
    const r = await fetch(url, { ...init, signal: ctl.signal,
      headers: { Authorization: `Bearer ${tokenStore.get()}` } })
    return { status: r.status, body: await r.json().catch(() => ({})) }
  } catch {
    return { status: 0, body: {} }      // no answer: network down or timed out
  } finally {
    clearTimeout(t)
  }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
/** Worth trying again: no answer, a proxy or tunnel failure, rate limiting. */
const transient = (s: number) => s === 0 || s === 408 || s === 425 || s === 429 || (s >= 500 && s !== 507)

/** The same file into the same folder gets the same id, so it can resume. */
export function uploadIdOf(size: number, modified: number, path: string, folderId: number): string {
  let h = 0
  const s = `${path}|${size}|${modified}|${folderId}`
  for (let i = 0; i < s.length; i++) h = (Math.imul(31, h) + s.charCodeAt(i)) | 0
  return `w${size.toString(36)}-${modified.toString(36)}-${(h >>> 0).toString(36)}-${folderId}`
}

type OneHooks = { onBytes: (confirmed: number) => void; onNote: (note: string | null) => void }

/** The whole file in one request, for a server without the piece routes. */
async function legacyUpload(file: File, folderId: number, hooks: OneHooks): Promise<DocumentItem> {
  // Over the internet Cloudflare never answers a request this big: measured
  // 14 Dec 2026, a 110 MB file sat 13 minutes with no reply. Say so at once.
  if (file.size > 95 * 1024 * 1024 && !/^(localhost|127\.|192\.168\.|10\.)/.test(location.hostname)) {
    throw new Error('Too large to send over the internet until SafeNest is restarted on your computer (it then sends large files in pieces).')
  }
  // At least 2 minutes, and long enough for 200 KB/s.
  const limit = Math.max(120_000, (file.size / 200_000) * 1000)
  for (let attempt = 1; ; attempt++) {
    const fd = new FormData()
    // The name given explicitly: from the folder picker the browser otherwise
    // sends the whole path ("Trip/Day 1/IMG_1.jpg"), and that became the title.
    fd.append('file', file, file.name)
    if (folderId) fd.append('folder_id', String(folderId))
    const r = await call('/api/documents', { method: 'POST', body: fd }, limit)
    if (r.status === 200) { hooks.onNote(null); hooks.onBytes(file.size); return r.body.item as DocumentItem }
    if (r.status === 413) throw new Error('Too large to send in one go over the internet. Restart SafeNest on your computer to enable large uploads.')
    if (!transient(r.status) || attempt >= 3) throw new Error(r.body.detail || `Could not upload ${file.name} (${r.status || 'no answer'})`)
    hooks.onNote(`Connection slow — retrying (${attempt})`)
    await sleep(2000 * attempt)
  }
}

async function uploadOne(file: File, path: string, folderId: number, hooks: OneHooks): Promise<DocumentItem> {
  const id = uploadIdOf(file.size, file.lastModified, path, folderId)
  const base = '/api/documents/upload'
  const statusUrl = `${base}/status?upload_id=${id}`
  const pieceUrl = (off: number) => `${base}/chunk?upload_id=${id}&offset=${off}&total=${file.size}`
    + `&filename=${encodeURIComponent(file.name)}${folderId ? `&folder_id=${folderId}` : ''}`
  const done = (item: unknown) => {
    // Forget the finished marker, so the same file can be uploaded again later.
    call(`${base}/abandon?upload_id=${id}`, { method: 'POST' }).catch(() => undefined)
    return item as DocumentItem
  }

  /** What the computer holds now; waits while it is still filing the file. */
  async function resync(): Promise<{ item?: unknown; received: number } | null> {
    for (let i = 0; i < 600; i++) {                 // up to 30 minutes of filing
      const s = await call(statusUrl)
      if (s.status !== 200) return null
      if (s.body.complete) return { item: s.body.item, received: file.size }
      if (!s.body.filing) return { received: Number(s.body.received) || 0 }
      hooks.onNote('Saving on your computer…')
      await sleep(3000)
    }
    return null
  }

  // A computer still running a server from before pieces existed answers the
  // status call without an upload_id (or 404). Send the file whole instead,
  // with a time limit and retries, rather than failing every upload.
  const probe = await call(statusUrl)
  if (probe.status === 404 || probe.status === 405 || (probe.status === 200 && !('upload_id' in probe.body))) {
    return legacyUpload(file, folderId, hooks)
  }

  let off = 0
  const first = await resync()
  if (first?.item) return done(first.item)
  if (first) off = Math.min(first.received, file.size)
  hooks.onBytes(off)

  let failures = 0
  let piece = PIECE
  for (;;) {
    const t0 = Date.now()
    const r = await call(pieceUrl(off), { method: 'POST', body: file.slice(off, Math.min(off + piece, file.size)) },
      PIECE_TIMEOUT_MS)
    // A piece that ran out of time may just be too big for this line: halve
    // it (down to 1 MB) so a very slow upload still gets through.
    if (r.status === 0 && Date.now() - t0 >= PIECE_TIMEOUT_MS - 1000) piece = Math.max(MIN_PIECE, piece / 2)
    if (r.status === 200) {
      failures = 0
      hooks.onNote(null)
      if (r.body.complete) return done(r.body.item)
      off = Number(r.body.received) || off
      hooks.onBytes(off)
      continue
    }
    if (r.status === 401) throw new Error('You were signed out. Sign in again and upload the rest.')
    if (r.status !== 409 && !transient(r.status)) {
      throw new Error(r.body.detail || `The computer refused it (${r.status})`)
    }
    // No answer or a hiccup. Waiting for the internet costs no attempts.
    if (!navigator.onLine) {
      hooks.onNote('Waiting for the internet…')
      while (!navigator.onLine) await sleep(2000)
    } else {
      failures++
      if (failures > MAX_FAILURES) throw new Error('The connection to your computer kept dropping')
      hooks.onNote(`Connection slow — retrying (${failures})`)
      await sleep(Math.min(30_000, 1000 * 2 ** Math.min(failures - 1, 5)))
    }
    const s = await resync()
    if (s?.item) return done(s.item)
    if (s) { off = Math.min(s.received, file.size); hooks.onBytes(off) }
  }
}

export type UploadProgress = {
  done: number; total: number; failed: number; name: string; reading?: boolean
  /** Empty files met so far, which are passed over rather than uploaded. */
  skipped?: number
  /** Bytes the computer has confirmed, across every file so far. */
  sent?: number
  /** A passing state worth showing: retrying, waiting for the internet. */
  note?: string | null
}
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
  let empty = 0                                     // empty files among `real`
  let ok = 0
  const at = Date.now()
  // Leaving mid-upload stops it; say so before the tab closes.
  const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
  window.addEventListener('beforeunload', guard)
  // Three files at a time: small files are mostly waiting on the round trip,
  // and a slow one no longer holds up the rest.
  let next = 0
  let finished = 0
  let sentDone = 0                                  // bytes of finished files
  const inFlight = new Map<number, number>()        // file index -> confirmed bytes
  let name = ''
  let note: string | null = null
  const report = () => {
    let sent = sentDone
    inFlight.forEach((b) => { sent += b })
    onProgress({ done: finished, total: real.length, failed: failed.length, skipped: empty, name, sent, note })
  }
  async function worker() {
    while (next < real.length) {
      const i = next++
      const p = real[i]
      name = p.name
      mark({ total: real.length, done: finished, name: p.path, bytes: 0, folder: asFolder, at, ua: navigator.userAgent })
      report()
      try {
        const f = await p.file()
        // An empty file is refused by the server; it is not a failure.
        if (!f.size) { skipped++; empty++; continue }
        const target = folderOf ? await folderOf(p) : folderId
        inFlight.set(i, 0)
        await uploadOne(f, p.path, target, {
          onBytes: (b) => { inFlight.set(i, b); report() },
          onNote: (n) => { if (n !== note) { note = n; report() } },
        })
        sentDone += f.size
        ok++
      } catch (e) {
        failed.push(`${p.name}: ${errorMessage(e)}`)
      } finally {
        inFlight.delete(i)
        finished++
        report()
      }
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(PARALLEL, real.length) }, worker))
  } finally {
    window.removeEventListener('beforeunload', guard)
    mark(null)
  }
  onProgress({ done: real.length, total: real.length, failed: failed.length, skipped: empty, name: '', sent: sentDone })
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
  // Files go up three at a time, so folder creation is one at a time: two
  // files from "Trip/" arriving together must not both create "Trip".
  let lock: Promise<unknown> = Promise.resolve()
  return uploadFiles(items, baseFolder, onProgress, (p) => {
    const parts = p.path.split('/').slice(0, -1)
    if (!parts.length) return Promise.resolve(baseFolder)
    const r = lock.then(() => ensure(parts))
    lock = r.catch(() => undefined)
    return r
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
