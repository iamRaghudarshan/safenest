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
import { ApiError, api, errorMessage, onUnauthorized, tokenStore } from '../api'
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

/** Put text on the clipboard. navigator.clipboard exists only on https and
 *  localhost; on the home network (plain http to the computer's address) the
 *  old select-and-copy is the only way, so it is the fallback. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); return true }
  } catch { /* fall through to the old way */ }
  const ta = document.createElement('textarea')
  ta.value = text; ta.setAttribute('readonly', ''); ta.style.position = 'fixed'; ta.style.opacity = '0'
  document.body.appendChild(ta); ta.select()
  let ok = false
  try { ok = document.execCommand('copy') } catch { ok = false }
  ta.remove()
  return ok
}

/** Where one file is on the computer, with Copy. Asked for when shown, never
 *  in the list, so a grid of 500 files costs nothing extra. */
export function DiskPath({ url }: { url: string }) {
  const [path, setPath] = useState<string | null>(null)
  const [msg, setMsg] = useState('')
  useEffect(() => {
    let live = true
    setPath(null); setMsg('')
    api<{ path: string; exists: boolean }>(url)
      .then((r) => { if (live) { setPath(r.path); if (!r.exists) setMsg('Not on the disk') } })
      .catch((e) => { if (live) setMsg(errorMessage(e)) })
    return () => { live = false }
  }, [url])
  if (path == null) return <span style={{ color: 'var(--ink-3, #64748b)' }}>{msg || '…'}</span>
  return (
    <span style={{ display: 'grid', gap: 2 }}>
      <code style={PATH_STYLE}>{path}</code>
      <span>
        <button type="button" style={COPY_STYLE} onClick={async () => setMsg(await copyText(path) ? 'Copied' : 'Select the path and copy it')}>Copy path</button>
        {msg && <small style={{ marginLeft: 6 }}>{msg}</small>}
      </span>
    </span>
  )
}

const PATH_STYLE = { fontSize: 11, lineHeight: 1.35, wordBreak: 'break-all', userSelect: 'all' } as const
// A text-sized link, not a button block: it sits under a path, inside a menu.
const COPY_STYLE = {
  border: 0, background: 'none', padding: 0, cursor: 'pointer', font: 'inherit',
  fontSize: 12, fontWeight: 600, color: 'var(--poso-600, #2563eb)',
} as const

/** The two folders that hold every file and every photo, with Copy, and the
 *  honest caveat: on disk the names are codes, so copying the folder gives
 *  the bytes, while Download all gives the real names and folders. */
export function WhereOnComputer() {
  const [p, setP] = useState<{ files: string; photos: string } | null>(null)
  const [err, setErr] = useState('')
  const [copied, setCopied] = useState('')
  useEffect(() => {
    api<{ files: string; photos: string }>('/api/documents/disk-path').then(setP).catch((e) => setErr(errorMessage(e)))
  }, [])
  if (err) return <div style={{ padding: 12, fontSize: 13 }}>{err}</div>
  if (!p) return <div style={{ padding: 12, fontSize: 13 }}>…</div>
  const row = (label: string, path: string) => (
    <div style={{ display: 'grid', gap: 2 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 8 }}>
        <strong style={{ fontSize: 12 }}>{label}</strong>
        <button type="button" style={COPY_STYLE} onClick={async () => setCopied(await copyText(path) ? label : '')}>
          {copied === label ? 'Copied' : 'Copy path'}
        </button>
      </div>
      <code style={PATH_STYLE}>{path}</code>
    </div>
  )
  return (
    <div style={{ padding: '8px 12px 10px', display: 'grid', gap: 9, maxWidth: 340 }}>
      <strong style={{ fontSize: 11, letterSpacing: '.05em', textTransform: 'uppercase', color: 'var(--ink-3, #64748b)' }}>On this computer</strong>
      {row('Files', p.files)}
      {row('Photos and videos', p.photos)}
      <small style={{ fontSize: 11.5, color: 'var(--ink-3, #64748b)', lineHeight: 1.4 }}>
        Names there are codes, with no folders. For real names, use Download all.
      </small>
    </div>
  )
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
    ['On this computer', <DiskPath url={`/api/documents/${d.id}/disk-path`} />],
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
const PARALLEL = 3
// An upload never gives up on its own: a dropped line, a restarting computer,
// a full disk or an expired sign-in all wait and carry on. Only Cancel (or a
// file the computer refuses outright, such as a blocked type) stops it.

type Reply = { status: number; body: Record<string, unknown> & { detail?: string } }

/** Thrown when the person cancels; never counted as a failed file. */
export class Cancelled extends Error { constructor() { super('Cancelled') } }

async function call(url: string, init: RequestInit = {}, timeoutMs = 30_000, signal?: AbortSignal): Promise<Reply> {
  if (signal?.aborted) throw new Cancelled()
  const ctl = new AbortController()
  const t = setTimeout(() => ctl.abort(), timeoutMs)
  const stop = () => ctl.abort()
  signal?.addEventListener('abort', stop)
  try {
    const r = await fetch(url, { ...init, signal: ctl.signal,
      headers: { Authorization: `Bearer ${tokenStore.get()}` } })
    return { status: r.status, body: await r.json().catch(() => ({})) }
  } catch {
    if (signal?.aborted) throw new Cancelled()
    return { status: 0, body: {} }      // no answer: network down or timed out
  } finally {
    clearTimeout(t)
    signal?.removeEventListener('abort', stop)
  }
}

const sleep = (ms: number, signal?: AbortSignal) => new Promise<void>((ok, bad) => {
  if (signal?.aborted) { bad(new Cancelled()); return }
  const t = setTimeout(() => { signal?.removeEventListener('abort', stop); ok() }, ms)
  const stop = () => { clearTimeout(t); bad(new Cancelled()) }
  signal?.addEventListener('abort', stop, { once: true })
})

/** Back-off for the n-th failure in a row: 1 s doubling to a minute. */
const backoff = (n: number) => Math.min(60_000, 1000 * 2 ** Math.min(n - 1, 6))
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
async function legacyUpload(file: File, folderId: number, hooks: OneHooks, signal?: AbortSignal): Promise<DocumentItem> {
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
    const r = await call('/api/documents', { method: 'POST', body: fd }, limit, signal)
    if (r.status === 200) { hooks.onNote(null); hooks.onBytes(file.size); return r.body.item as DocumentItem }
    if (r.status === 413) throw new Error('Too large to send in one go over the internet. Restart SafeNest on your computer to enable large uploads.')
    if (!transient(r.status) || attempt >= 5) throw new Error(r.body.detail || `Could not upload ${file.name} (${r.status || 'no answer'})`)
    hooks.onNote(`Connection slow — retrying (${attempt})`)
    await sleep(2000 * attempt, signal)
  }
}

/** Wait until somebody signs in again (the token changes), however long. */
async function waitForSignIn(hooks: OneHooks, signal?: AbortSignal) {
  const before = tokenStore.get()
  hooks.onNote('Signed out. Sign in again and the upload carries on.')
  while (tokenStore.get() === before || !tokenStore.get()) await sleep(3000, signal)
  hooks.onNote(null)
}

async function uploadOne(file: File, path: string, folderId: number, hooks: OneHooks,
  signal?: AbortSignal, how?: { replaceId?: number; asName?: string }): Promise<DocumentItem> {
  const replaceId = how?.replaceId || 0
  const sendName = how?.asName || file.name
  // A replace or a renamed copy is a different upload from a plain one of the
  // same file, so it must not resume (or finish as) that one.
  const id = uploadIdOf(file.size, file.lastModified,
    path + (replaceId ? `#r${replaceId}` : '') + (how?.asName ? `#n${how.asName}` : ''), folderId)
  const base = '/api/documents/upload'
  const statusUrl = `${base}/status?upload_id=${id}`
  const pieceUrl = (off: number) => `${base}/chunk?upload_id=${id}&offset=${off}&total=${file.size}`
    + `&filename=${encodeURIComponent(sendName)}${folderId ? `&folder_id=${folderId}` : ''}`
    + (replaceId ? `&replace_id=${replaceId}` : '')
  // Forget the server's marker: after success so the same file can be uploaded
  // again later; after Cancel so the half-sent copy stops taking disk space.
  const abandon = () => { call(`${base}/abandon?upload_id=${id}`, { method: 'POST' }).catch(() => undefined) }
  const done = (item: unknown) => { abandon(); return item as DocumentItem }
  // After Cancel the computer may still be writing the last piece, and Windows
  // will not delete a file that is open: ask again once it has finished.
  const abandonSoon = () => { abandon(); setTimeout(abandon, 3000); setTimeout(abandon, 15_000) }

  /** What the computer holds now. Waits while it is still filing the file, and
   *  through any outage; null only for an answer that is not about this file. */
  async function resync(): Promise<{ item?: unknown; received: number } | null> {
    for (let n = 1; ; n++) {
      const s = await call(statusUrl, {}, 30_000, signal)
      if (s.status === 401) { onUnauthorized.handler?.(); await waitForSignIn(hooks, signal); continue }
      if (transient(s.status)) { hooks.onNote('No answer from your computer — trying again'); await sleep(backoff(n), signal); continue }
      if (s.status !== 200) return null
      if (s.body.complete) return { item: s.body.item, received: file.size }
      if (!s.body.filing) return { received: Number(s.body.received) || 0 }
      hooks.onNote('Saving on your computer…')
      await sleep(3000, signal)
    }
  }

  try {
    // A computer still running a server from before pieces existed answers the
    // status call without an upload_id (or 404). Send the file whole instead,
    // with a time limit and retries, rather than failing every upload.
    const probe = await call(statusUrl, {}, 30_000, signal)
    if (probe.status === 404 || probe.status === 405 || (probe.status === 200 && !('upload_id' in probe.body))) {
      if (replaceId || how?.asName) throw new Error('Restart SafeNest on your computer to replace files or keep both copies.')
      return await legacyUpload(file, folderId, hooks, signal)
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
      // A piece with no answer after 15 s says so, rather than a bar that
      // simply stops moving for the rest of the minute.
      const slow = setTimeout(() => hooks.onNote('Waiting for your computer to answer…'), 15_000)
      const r = await call(pieceUrl(off), { method: 'POST', body: file.slice(off, Math.min(off + piece, file.size)) },
        PIECE_TIMEOUT_MS, signal).finally(() => clearTimeout(slow))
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
      if (r.status === 401) {
        onUnauthorized.handler?.()
        await waitForSignIn(hooks, signal)
      } else if (r.status === 507) {
        // The computer's disk is full. Freeing space there lets it carry on.
        hooks.onNote(r.body.detail || "Your computer's disk is full. Free some space there and it carries on.")
        await sleep(30_000, signal)
      } else if (r.status !== 409 && !transient(r.status)) {
        throw new Error(r.body.detail || `The computer refused it (${r.status})`)
      } else if (!navigator.onLine) {
        hooks.onNote('Waiting for the internet…')
        while (!navigator.onLine) await sleep(2000, signal)
      } else if (r.status !== 409) {
        failures++
        const wait = backoff(failures)
        hooks.onNote(`No answer from your computer — trying again in ${Math.round(wait / 1000)} s (attempt ${failures})`)
        await sleep(wait, signal)
      }
      const s = await resync()
      if (s?.item) return done(s.item)
      if (s) { off = Math.min(s.received, file.size); hooks.onBytes(off) }
    }
  } catch (e) {
    if (e instanceof Cancelled) abandonSoon()
    throw e
  }
}

/** One file through the piece routes, for the "Add document" form. That form
 *  used to post the file whole, which Cloudflare refuses over 100 MB, so a
 *  150 MB zip sat on "Saving…" for ever (15 Dec 2026). */
export function uploadSingle(file: File, folderId: number, onBytes: (sent: number) => void,
  onNote: (note: string | null) => void, signal?: AbortSignal): Promise<DocumentItem> {
  return uploadOne(file, file.name, folderId, { onBytes, onNote }, signal)
}

export type UploadProgress = {
  done: number; total: number; failed: number; name: string; reading?: boolean
  /** Empty files met so far, which are passed over rather than uploaded. */
  skipped?: number
  /** Bytes the computer has confirmed, across every file so far. */
  sent?: number
  /** A passing state worth showing: retrying, waiting for the internet. */
  note?: string | null
  /** 0..1 across the whole upload, moving within large files too. */
  fraction?: number
  /** Bytes in every file of this upload, once they have all been measured. */
  totalBytes?: number | null
  /** Recent speed in bytes per second, and the file now going (largest first). */
  speed?: number
  current?: { name: string; sent: number; size: number } | null
}
export type UploadResult = { ok: number; failed: string[]; skipped: number; cancelled?: boolean
  /** Already in the folder, and left alone (the person chose Skip, or identical). */
  existing?: number
  /** Put in place of a file of the same name; the old one is kept as a version. */
  replaced?: number }

/** What to do with one file that is already in its folder. No entry: upload
 *  it as usual. */
export type Decision = { kind: 'skip' } | { kind: 'replace'; id: number } | { kind: 'rename'; name: string }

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

/** Upload files three at a time into `folderId` (0 = top level). Failures are
 *  counted, not thrown, so one bad file does not stop the other forty; Cancel
 *  (the signal) stops everything and is reported as `cancelled`. */
export async function uploadFiles(items: Pending[], folderId: number, onProgress: (p: UploadProgress) => void,
  folderOf?: (p: Pending) => Promise<number>, asFolder = false, signal?: AbortSignal,
  decide?: Map<Pending, Decision>): Promise<UploadResult> {
  const failed: string[] = []
  let existing = 0
  let replaced = 0
  const real = items.filter((p) => !isJunkName(p.name))
  let skipped = items.length - real.length
  let empty = 0                                     // empty files among `real`
  let ok = 0
  let cancelled = false
  const at = Date.now()
  // Closing the tab stops it; say so before the tab closes.
  const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
  window.addEventListener('beforeunload', guard)
  let next = 0
  let finished = 0
  let sentDone = 0                                  // bytes of finished files
  const inFlight = new Map<number, { name: string; sent: number; size: number }>()
  let name = ''
  const notes = new Map<number, string>()          // per file: retrying, waiting…
  let totalBytes: number | null = null
  // Speed over the last ~15 seconds, from (time, bytes) samples.
  const samples: [number, number][] = []
  let lastEmit = 0
  let pending: ReturnType<typeof setTimeout> | null = null

  const snapshot = (): UploadProgress => {
    let sent = sentDone
    let partial = 0
    let current: UploadProgress['current'] = null
    inFlight.forEach((f) => {
      sent += f.sent
      partial += f.size ? f.sent / f.size : 0
      if (!current || f.size > current.size) current = f
    })
    const now = Date.now()
    samples.push([now, sent])
    while (samples.length > 2 && now - samples[0][0] > 15_000) samples.shift()
    const [t0, b0] = samples[0]
    const speed = now - t0 > 1000 ? ((sent - b0) * 1000) / (now - t0) : 0
    const fraction = totalBytes
      ? Math.min(1, sent / totalBytes)
      : Math.min(1, (finished + partial) / Math.max(1, real.length))
    return { done: finished, total: real.length, failed: failed.length, skipped: empty, name, sent, note: notes.values().next().value ?? null,
      fraction, totalBytes, speed, current }
  }
  // At most four updates a second: a folder of tiny files would otherwise
  // redraw the screen hundreds of times a second.
  const report = () => {
    const now = Date.now()
    if (now - lastEmit >= 250) { lastEmit = now; onProgress(snapshot()); return }
    if (!pending) pending = setTimeout(() => { pending = null; lastEmit = Date.now(); onProgress(snapshot()) }, 250)
  }

  // Measure the whole upload in the background, so the bar and the time left
  // can be in bytes. Each file is asked for its size without blocking the page
  // (the folder picker's handles answer asynchronously), a batch at a time.
  ;(async () => {
    let sum = 0
    for (let i = 0; i < real.length; i++) {
      if (signal?.aborted) return
      try { sum += (await real[i].file()).size } catch { /* counted as it fails */ }
      if (i % 200 === 199) await breathe()
    }
    totalBytes = sum
    report()
  })()

  async function worker() {
    while (next < real.length && !signal?.aborted) {
      const i = next++
      const p = real[i]
      name = p.name
      mark({ total: real.length, done: finished, name: p.path, bytes: 0, folder: asFolder, at, ua: navigator.userAgent })
      report()
      try {
        const f = await p.file()
        // An empty file is refused by the server; it is not a failure.
        if (!f.size) { skipped++; empty++; continue }
        const d = decide?.get(p)
        if (d?.kind === 'skip') { existing++; continue }
        const target = folderOf ? await folderOf(p) : folderId
        inFlight.set(i, { name: p.name, sent: 0, size: f.size })
        await uploadOne(f, p.path, target, {
          onBytes: (b) => { inFlight.set(i, { name: p.name, sent: b, size: f.size }); report() },
          onNote: (n) => { if ((notes.get(i) ?? null) !== n) { if (n) notes.set(i, n); else notes.delete(i); report() } },
        }, signal, d?.kind === 'replace' ? { replaceId: d.id } : d?.kind === 'rename' ? { asName: d.name } : undefined)
        sentDone += f.size
        if (d?.kind === 'replace') replaced++
        ok++
      } catch (e) {
        if (e instanceof Cancelled || signal?.aborted) cancelled = true
        else failed.push(`${p.name}: ${errorMessage(e)}`)
      } finally {
        inFlight.delete(i)
        notes.delete(i)
        finished++
        report()
      }
    }
  }
  try {
    await Promise.all(Array.from({ length: Math.min(PARALLEL, real.length) }, worker))
  } finally {
    window.removeEventListener('beforeunload', guard)
    if (pending) clearTimeout(pending)
    mark(null)
  }
  cancelled = cancelled || !!signal?.aborted
  onProgress({ ...snapshot(), done: cancelled ? finished : real.length, name: '', note: null, current: null,
    fraction: cancelled ? snapshot().fraction : 1 })
  return { ok, failed, skipped, cancelled, existing, replaced }
}

// ---- files that are already there
//
// Uploading the same folder twice used to put a second copy of every file in
// it (14 Dec 2026: ID PROOF ended up with three of each). Before an upload
// starts, every file is matched by name against what is already in the folder
// it is going to, and the person is asked once, as a file manager does:
// skip them, replace them, or keep both.

/** One file whose name is already taken in its folder. */
export type Conflict = { p: Pending; folderId: number; existingId: number; existingSize: number
  size: number; identical: boolean }

const nameKey = (folderId: number, name: string) => `${folderId}|${name.toLowerCase()}`

/** Files in `items` whose name is already used in the folder each is going
 *  to (`baseFolder`, or its sub-folder for a folder upload), plus every name
 *  taken in those folders so "keep both" can pick a free one. Sizes are read
 *  only for the matches, so a large folder is not read through to find out. */
export async function findConflicts(items: Pending[], baseFolder: number, asFolder: boolean,
  signal?: AbortSignal): Promise<{ conflicts: Conflict[]; taken: Set<string> }> {
  const real = items.filter((p) => !isJunkName(p.name))
  const ask = async <T,>(fn: () => Promise<T>): Promise<T> => {
    for (let n = 1; ; n++) {
      if (signal?.aborted) throw new Cancelled()
      try { return await fn() } catch (e) {
        if (e instanceof ApiError && !e.offline && !transient(e.status)) throw e
        await sleep(backoff(n), signal)
      }
    }
  }
  // Where each file is going, among folders that exist already. A sub-folder
  // that does not exist yet holds nothing, so nothing in it can clash.
  const where = new Map<Pending, number>()
  if (asFolder) {
    const all = await ask(() => api<{ items: DocFolder[] }>('/api/documents/folders').then((r) => r.items))
    const kids = new Map<string, number>()
    for (const f of all) kids.set(`${f.parent_id || 0}|${f.name}`, f.id)
    for (const p of real) {
      let at: number | undefined = baseFolder
      for (const part of p.path.split('/').slice(0, -1)) {
        at = kids.get(`${at}|${part}`)
        if (at === undefined) break
      }
      if (at !== undefined) where.set(p, at)
    }
  } else {
    for (const p of real) where.set(p, baseFolder)
  }
  const folders = [...new Set(where.values())]
  const taken = new Set<string>()
  if (!folders.length) return { conflicts: [], taken }
  const have = await ask(() => api<{ items: { id: number; folder_id: number; name: string; size: number }[] }>(
    '/api/documents/upload/check', { method: 'POST', body: { folders } }).then((r) => r.items))
  const byName = new Map<string, { id: number; size: number }>()
  for (const h of have) { byName.set(nameKey(h.folder_id, h.name), h); taken.add(nameKey(h.folder_id, h.name)) }
  const conflicts: Conflict[] = []
  let n = 0
  for (const [p, fid] of where) {
    const hit = byName.get(nameKey(fid, p.name))
    if (!hit) continue
    let size = -1
    try { size = (await p.file()).size } catch { /* unreadable: decided when it is sent */ }
    conflicts.push({ p, folderId: fid, existingId: hit.id, existingSize: hit.size, size, identical: size === hit.size })
    if (++n % 100 === 0) await breathe()
  }
  return { conflicts, taken }
}

/** "Report.pdf" -> "Report (2).pdf", the first such name free in its folder. */
export function freeName(name: string, folderId: number, taken: Set<string>): string {
  const dot = name.lastIndexOf('.')
  const stem = dot > 0 ? name.slice(0, dot) : name
  const ext = dot > 0 ? name.slice(dot) : ''
  for (let i = 2; ; i++) {
    const n = `${stem} (${i})${ext}`
    if (!taken.has(nameKey(folderId, n))) { taken.add(nameKey(folderId, n)); return n }
  }
}

/** The one answer for every clash, as decisions per file. Identical files are
 *  never replaced (that would only stack up versions of the same bytes). */
export function decisionsFor(choice: 'skip' | 'replace' | 'keep', found: { conflicts: Conflict[]; taken: Set<string> }) {
  const out = new Map<Pending, Decision>()
  for (const c of found.conflicts) {
    if (choice === 'skip' || (choice === 'replace' && c.identical)) out.set(c.p, { kind: 'skip' })
    else if (choice === 'replace') out.set(c.p, { kind: 'replace', id: c.existingId })
    else out.set(c.p, { kind: 'rename', name: freeName(c.p.name, c.folderId, found.taken) })
  }
  return out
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
export async function uploadFolder(items: Pending[], baseFolder: number, onProgress: (p: UploadProgress) => void,
  signal?: AbortSignal, decide?: Map<Pending, Decision>) {
  /** Folder calls ride out outages like the pieces do: a folder list that
   *  failed would make every folder again as a duplicate. */
  async function persist<T>(fn: () => Promise<T>): Promise<T> {
    for (let n = 1; ; n++) {
      if (signal?.aborted) throw new Cancelled()
      try { return await fn() } catch (e) {
        const s = e instanceof ApiError ? e.status : 0
        if (e instanceof ApiError && !e.offline && !transient(s)) throw e
        await sleep(backoff(n), signal)
      }
    }
  }
  let all: DocFolder[]
  try {
    all = await persist(() => api<{ items: DocFolder[] }>('/api/documents/folders').then((r) => r.items))
  } catch (e) {
    if (e instanceof Cancelled) return { ok: 0, failed: [], skipped: 0, cancelled: true } as UploadResult
    throw e
  }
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
        const under = parent
        // Looked up again on every try: a create whose reply was lost in an
        // outage may have worked, and must not be made a second time.
        const item = await persist(async () => {
          const fresh = await api<{ items: DocFolder[] }>('/api/documents/folders').then((r) => r.items)
          const made = fresh.find((f) => f.name === name && (f.parent_id || 0) === under)
          if (made) return made
          return (await api<{ item: DocFolder }>('/api/documents/folders',
            { method: 'POST', body: { name, parent_id: under || null } })).item
        })
        id = item.id
        all.push(item)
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
  }, true, signal, decide)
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

/** Download one document (or one old version) through the browser's own
 *  download manager.
 *
 *  The server hands out a five-minute signed link, so no Authorization header
 *  is needed and nothing passes through this tab's memory. Fetching into a
 *  Blob first held the whole file in RAM with no progress shown, and failed
 *  outright on a file of a few GB. */
export async function downloadByLink(docId: number, version = 0) {
  const { url } = await api<{ url: string }>(
    `/api/documents/${docId}/link${version ? `?version=${version}` : ''}`, { method: 'POST' })
  const a = document.createElement('a')
  a.href = url
  a.download = ''   // same origin: keeps the page and takes the server's file name
  document.body.appendChild(a); a.click(); a.remove()
}

/** Download several documents, or a whole folder, as one zip that the server
 *  streams while it builds it (see /export/link). */
export async function downloadZipByLink(body: { ids: number[] } | { folder_id: number | null }) {
  const { url } = await api<{ url: string }>('/api/documents/export/link', { method: 'POST', body })
  const a = document.createElement('a')
  a.href = url
  a.download = ''
  document.body.appendChild(a); a.click(); a.remove()
}

export function saveBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
