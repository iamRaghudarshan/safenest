// Resilient background upload manager. Holds a queue in memory (survives in-app
// navigation), uploads with limited concurrency, auto-retries with backoff,
// pauses when offline and resumes on reconnect, and persists pending blobs to
// IndexedDB so a full page reload continues from where it left off. Dedupes by
// file signature so nothing is uploaded twice.
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react'
import { tokenStore } from './api'
import { uploadDB } from './uploadDB'

const CONCURRENCY = 4
// WebKit reclaims IndexedDB blob storage under memory pressure and leaves the
// record behind (see the restore loop below, which has to defend against it), so
// on Safari persisting costs the memory a phone backup most needs and buys back
// a resume that frequently does not work. iOS Chrome is WebKit too and its user
// agent says CriOS, not chrome, so this catches it deliberately.
const isWebKit = typeof navigator !== 'undefined'
  && /^(?:(?!chrome|android).)*safari/i.test(navigator.userAgent)
/** A failure that is the SERVER's answer (a 5xx) is retried this many times;
 *  a lost or stalled connection is retried until it works or is cancelled,
 *  because that is the network, not the file, and it comes back. */
const MAX_SERVER_TRIES = 8
/** Every file goes up in pieces of this size through /upload/chunk. One
 *  request per file could never carry anything over Cloudflare's 100 MB
 *  request limit (most phone videos), and a dropped connection restarted the
 *  whole file. Pieces resume from what the server already holds. */
const PIECE = 8 * 1024 * 1024
/** A piece that has not been answered in this long is treated as lost and
 *  sent again. Without a limit a stalled request held one of the four upload
 *  slots for ever. 8 MB at 0.5 Mbit/s is about two minutes. */
const PIECE_TIMEOUT_MS = 240_000
const CHUNK = '/api/gallery/upload/chunk'

type Status = 'pending' | 'uploading' | 'error'
interface Item {
  key: number; blob: Blob; name: string; sig: string; tries: number; status: Status
  /** Why it failed, in words. Without this the UI can only say "failed". */
  reason?: string
  /** Destination album — the server attaches the photo after storing it. */
  albumId?: number
  /** Bytes of this file the server has confirmed. */
  sent: number
  /** 5xx answers so far; see MAX_SERVER_TRIES. */
  serverFails?: number
  /** Aborts this file's request in flight, for Cancel. */
  ctrl?: AbortController
  cancelled?: boolean
}

/** A stable id for one file's chunked upload, so a retry or a page reload
 *  continues the same part file on the server. Letters and digits only,
 *  which is all the server keeps. */
function uploadIdFor(sig: string): string {
  let a = 0x811c9dc5, b = 0x01000193 ^ sig.length
  for (let i = 0; i < sig.length; i++) {
    const c = sig.charCodeAt(i)
    a = Math.imul(a ^ c, 0x01000193) >>> 0
    b = Math.imul(b ^ c, 0x5bd1e995) >>> 0
  }
  return `w${a.toString(16).padStart(8, '0')}${b.toString(16).padStart(8, '0')}`
}

class Stop extends Error {}

interface UploadState {
  total: number; done: number; failed: number; dupes: number; pending: number; active: number
  /** Bytes across the whole batch, so one big video moves the bar too. */
  bytesTotal: number; bytesSent: number
  /** How far the file going up now has got, for a large one. */
  currentSent?: number; currentSize?: number
  uploading: boolean; paused: boolean; offline: boolean
  /** The file being sent right now, so the bar can show WHICH one rather than
   *  a number. Handed over as a Blob rather than an object URL: whoever
   *  renders it also has to revoke it, and that is far easier to get right in
   *  one component's effect than spread across this provider's lifetime. */
  currentBlob?: Blob
  currentName?: string
  enqueue: (files: FileList | File[], opts?: { persist?: boolean; albumId?: number }) => Promise<number>
  /** Distinct reasons the failed uploads gave, for showing the user. */
  reasons: string[]
  pause: () => void; resume: () => void; cancelAll: () => void; retryFailed: () => void
  onBatchDone: (cb: () => void) => () => void
}

const Ctx = createContext<UploadState>(null!)
const sigOf = (f: File) => `${f.name}|${f.size}|${f.lastModified || 0}`

export function UploadProvider({ children }: { children: ReactNode }) {
  const items = useRef<Item[]>([])
  const doneSigs = useRef<Set<string>>(new Set())
  // Signatures currently in `items`, kept as a Set purely so enqueue can ask
  // "is this already queued?" in constant time. Scanning `items` per file made a
  // 500-photo selection quadratic, and that walk happens on the main thread
  // while the phone is trying to render the picker closing.
  const queuedSigs = useRef<Set<string>>(new Set())
  const active = useRef(0)
  const paused = useRef(false)
  const counts = useRef({ total: 0, done: 0, failed: 0, dupes: 0, bytesTotal: 0, bytesDone: 0 })
  const batchCbs = useRef<Set<() => void>>(new Set())
  const pumpRef = useRef<() => void>(() => {})
  const [, force] = useState(0)
  const [offline, setOffline] = useState(typeof navigator !== 'undefined' && navigator.onLine === false)
  const bump = () => force((n) => (n + 1) & 0xffff)

  type Fail = Error & { fatal?: boolean; server?: boolean }

  /** One request of the chunked upload, with a time limit and Cancel. */
  async function call(item: Item, path: string, method: 'GET' | 'POST', body?: Blob) {
    const ctrl = new AbortController()
    const timer = window.setTimeout(() => ctrl.abort(), PIECE_TIMEOUT_MS)
    const cancel = () => ctrl.abort()
    item.ctrl?.signal.addEventListener('abort', cancel)
    let res: Response
    try {
      res = await fetch(path, {
        method, body, signal: ctrl.signal,
        headers: { Authorization: `Bearer ${tokenStore.get()}` },
      })
    } catch {
      if (item.cancelled) throw new Stop()
      throw new Error(ctrl.signal.aborted
        ? 'The connection stalled — trying again'
        : 'Connection lost — trying again')
    } finally {
      window.clearTimeout(timer)
      item.ctrl?.signal.removeEventListener('abort', cancel)
    }
    if (res.status === 401) {
      paused.current = true
      const err: Fail = new Error('Signed out — sign in again'); err.fatal = true; throw err
    }
    if (!res.ok) {
      const detail = (await res.json().catch(() => ({}))).detail
      // A validation error comes back as a LIST, so the old code fell through to
      // "Upload failed (422)" — a number, to somebody holding a phone. It means
      // the file part did not arrive, which is worth saying in words.
      const said = typeof detail === 'string' && detail
        ? detail
        : res.status === 422
          ? 'The photo did not reach the app — pick it again'
          : res.status >= 500 ? 'The computer could not save it just now — trying again'
            : `Upload failed (${res.status})`
      const err: Fail = new Error(said)
      // A 4xx means the server has judged this file and will judge it the same
      // way every time, so retrying only delays a certain failure. 409 is the
      // exception: the offsets disagreed, and the retry asks where to resume.
      if (res.status >= 400 && res.status < 500 && ![408, 409, 429].includes(res.status)) err.fatal = true
      if (res.status >= 500) err.server = true
      throw err
    }
    return res.json().catch(() => ({}))
  }

  async function uploadOne(item: Item) {
    try {
      // Belt to the restore-time check's braces. A File handle can also go stale
      // while the queue is running — the photo is deleted, the drive is unplugged,
      // iOS releases the picker's reference — and sending an empty part gets a
      // 422 whose message tells the owner nothing they can act on.
      if (!(item.blob instanceof Blob) || item.blob.size === 0) {
        const gone: Fail = new Error('This photo is no longer readable — pick it again')
        gone.fatal = true
        throw gone
      }
      item.ctrl = new AbortController()
      const size = item.blob.size
      const id = uploadIdFor(item.sig)
      const album = item.albumId ? `&album_id=${item.albumId}` : ''
      const name = encodeURIComponent(item.name || 'photo.jpg')
      // Where to start. A fresh file starts at 0 without asking; one that was
      // interrupted, or restored after a reload, asks the server what it holds.
      let off = 0
      if (item.tries > 0 || item.sent > 0 || item.key >= 0) {
        // The album goes along so a deleted album is a clear 404 here: a refused
        // piece can reach a browser as a dropped connection instead.
        const st = await call(item, `/api/gallery/upload/status?upload_id=${id}${album}`, 'GET')
        off = Math.min(Number(st.received) || 0, size)
      }
      item.sent = off
      let out: { complete?: boolean; received?: number; duplicate?: boolean } = {}
      for (;;) {
        // Pause and going offline stop between pieces, not only between files:
        // a 2 GB video must not carry on for ten minutes after Pause.
        if (paused.current || navigator.onLine === false) throw new Stop()
        const end = Math.min(off + PIECE, size)
        out = await call(item,
          `${CHUNK}?upload_id=${id}&offset=${off}&total=${size}&filename=${name}${album}`,
          'POST', item.blob.slice(off, end))
        off = Math.min(Number(out.received) || end, size)
        item.sent = off
        bump()
        if (out.complete) break
      }
      counts.current.done++
      counts.current.bytesDone += size
      if (out.duplicate) counts.current.dupes++ // server already had this image
      doneSigs.current.add(item.sig)
      queuedSigs.current.delete(item.sig)
      uploadDB.addSig(item.sig)
      if (item.key >= 0) uploadDB.deleteFile(item.key).catch(() => {})
      items.current = items.current.filter((i) => i !== item)
    } catch (e) {
      if (item.cancelled) return
      if (e instanceof Stop) { item.status = 'pending'; return }   // paused or offline
      const err = e as Fail
      item.reason = err.message || 'Upload failed'
      item.tries++
      if (err.server) item.serverFails = (item.serverFails || 0) + 1
      if (err.fatal || (item.serverFails || 0) >= MAX_SERVER_TRIES) {
        item.status = 'error'; counts.current.failed++
      } else {
        // Still 'uploading' through the wait, so the pump cannot start a second
        // copy of this file meanwhile; two writers on one part file would be a
        // corrupt photo.
        await new Promise((r) => setTimeout(r, Math.min(2000 * item.tries, 30_000)))
        if (!item.cancelled) item.status = 'pending'
      }
    } finally {
      active.current--
      bump()
      pumpRef.current()
    }
  }

  function pump() {
    if (paused.current || (typeof navigator !== 'undefined' && navigator.onLine === false)) { bump(); return }
    while (active.current < CONCURRENCY) {
      const next = items.current.find((i) => i.status === 'pending')
      if (!next) break
      next.status = 'uploading'
      active.current++
      uploadOne(next)
    }
    bump()
    if (active.current === 0 && !items.current.some((i) => i.status === 'pending') && counts.current.total > 0) {
      batchCbs.current.forEach((cb) => cb())
    }
  }
  pumpRef.current = pump

  async function enqueue(files: FileList | File[], opts?: { persist?: boolean; albumId?: number }) {
    let added = 0
    const albumId = opts?.albumId || 0
    // A new batch after a finished one starts its counts afresh, or the card
    // reads "Uploading 6 of 16" for six photos. Failures left over keep the
    // old counts, since they are still in the queue to be retried.
    if (items.current.length === 0) {
      counts.current = { total: 0, done: 0, failed: 0, dupes: 0, bytesTotal: 0, bytesDone: 0 }
    }
    // How many bytes this batch may copy into IndexedDB before it stops.
    //
    // Persisting every blob up front is what breaks a big selection from a phone.
    // 400 photos is well over a gigabyte, and the loop below used to read all of
    // it into IndexedDB before a single upload started -- on iOS that exhausts the
    // tab's memory and Safari discards the page, so only the handful already sent
    // arrive. Past this budget the file is queued from its File handle instead,
    // which costs nothing: the bytes are read when it is that file's turn.
    //
    // What is lost beyond the budget is only resumption after a page RELOAD. The
    // queue itself survives navigation either way, and finishing 400 photos beats
    // being able to resume 40.
    let budget = 250 * 1024 * 1024
    // A budget was not enough. Copying blobs at all is what breaks a phone
    // backup, and 250 MB of HEIC is only sixty or so photos — so a 400-photo
    // selection still spent its first, most fragile minute copying bytes nobody
    // asked for, on the one device least able to spare the memory.
    //
    // Persisting exists for ONE thing: resuming after the page is RELOADED. The
    // queue already survives navigation without it. For a big selection that
    // trade is the wrong way round — finishing 400 photos matters more than being
    // able to resume 60 — so a big batch is queued from its File handles only,
    // which costs nothing until each file's turn comes.
    //
    // `opts.persist` exists because the caller may be feeding this a big
    // selection in small chunks. Judging by `files.length` alone would then see
    // thirty files, decide the batch is small, and persist every one of them —
    // the exact behaviour the budget above was written to avoid.
    const persist = isWebKit
      ? false
      : typeof opts?.persist === 'boolean'
        ? opts.persist
        : files.length <= 30
    let seen = 0
    for (const f of Array.from(files)) {
      // Yield periodically and start sending what is already queued. A
      // synchronous pass over hundreds of files freezes the page — and on a phone
      // a frozen page is one the system may kill — while waiting for the whole
      // selection before uploading anything means a long silence and nothing to
      // show for it if the tab dies partway.
      if (++seen % 15 === 0) {
        bump()
        pumpRef.current()
        await new Promise((r) => setTimeout(r, 0))
      }
      // An album upload gets its own signature. Plain dedup would skip a photo
      // that was ever uploaded before — but "put this in the album" still has to
      // reach the server, which dedupes by content and just attaches the photo
      // it already holds. Suffixing keeps repeats into the SAME album a no-op.
      const sig = albumId ? `${sigOf(f)}|album${albumId}` : sigOf(f)
      if (doneSigs.current.has(sig)) continue
      // Picking a photo again after it failed means "try this one again", not
      // "ignore me". Skipping it because its signature is still in the queue is
      // indistinguishable, to the person holding the phone, from the app doing
      // nothing at all — which is the complaint this whole path exists to answer.
      if (queuedSigs.current.has(sig)) {
        const stuck = items.current.find((i) => i.sig === sig && i.status === 'error')
        if (stuck) {
          stuck.status = 'pending'; stuck.tries = 0; stuck.serverFails = 0; stuck.reason = undefined
          stuck.blob = f // the old handle is what failed; this one was just picked
          counts.current.failed = Math.max(0, counts.current.failed - 1)
          added++
        }
        continue
      }
      // A zero-byte read is the browser saying it could not get at the file, not
      // that the file is empty. On a Mac that is almost always iCloud Drive with
      // "Optimise Storage" on: the photo is listed, but its bytes are still in the
      // cloud. Sending nothing and letting the server reject it tells the person
      // only that it "failed".
      if (f.size === 0) {
        items.current.push({
          key: -1, blob: f, name: f.name, sig, tries: 0, sent: 0, status: 'error',
          reason: 'This file reads as empty — if it is in iCloud, open it once so it downloads',
        })
        queuedSigs.current.add(sig)
        counts.current.total++; counts.current.failed++; added++
        continue
      }
      const item: Item = { key: -1, blob: f, name: f.name, sig, tries: 0, sent: 0, status: 'pending', albumId: albumId || undefined }
      items.current.push(item)
      queuedSigs.current.add(sig)
      counts.current.total++
      counts.current.bytesTotal += f.size
      added++
      if (persist && budget - f.size >= 0) {
        budget -= f.size
        try { item.key = await uploadDB.addFile({ blob: f, name: f.name, size: f.size, sig, albumId: albumId || undefined }) }
        catch { item.key = -1 /* quota exceeded: in-memory only */ }
      }
    }
    bump()
    pumpRef.current()
    return added
  }

  function cancelAll() {
    // Files in flight are stopped too, not left to finish: with pieces, one of
    // them can be a video with minutes still to go. Their part files on the
    // server are thrown away so they do not sit on the disk.
    for (const i of items.current) {
      if (i.status !== 'uploading') continue
      i.cancelled = true
      i.ctrl?.abort()
      fetch(`/api/gallery/upload/abandon?upload_id=${uploadIdFor(i.sig)}`, {
        method: 'POST', headers: { Authorization: `Bearer ${tokenStore.get()}` },
      }).catch(() => {})
    }
    items.current = []
    queuedSigs.current = new Set()
    counts.current = { total: 0, done: 0, failed: 0, dupes: 0, bytesTotal: 0, bytesDone: 0 }
    uploadDB.clearFiles().catch(() => {})
    bump()
  }
  function retryFailed() {
    items.current.forEach((i) => { if (i.status === 'error') { i.status = 'pending'; i.tries = 0; i.serverFails = 0; counts.current.failed-- } })
    bump()
    pumpRef.current()
  }

  useEffect(() => {
    let alive = true
    ;(async () => {
      doneSigs.current = await uploadDB.allSigs()
      const persisted = await uploadDB.allFiles().catch(() => [])
      if (!alive || !persisted.length) return
      for (const p of persisted) {
        // The stored row can outlive the bytes it points at. iOS in particular
        // reclaims IndexedDB blob storage under pressure and leaves the record
        // behind, so this comes back as undefined or a zero-length Blob.
        //
        // Queuing it anyway posted a body with nothing in the file part, the
        // server answered 422, and because a 4xx is treated as final the item sat
        // there failed for ever — reappearing on every launch, with a Retry
        // button that could never do anything. Reported as "upload failed (422)".
        if (!(p.blob instanceof Blob) || p.blob.size === 0) {
          uploadDB.deleteFile(p.id!).catch(() => {})
          continue
        }
        items.current.push({ key: p.id!, blob: p.blob, name: p.name, sig: p.sig, tries: 0, sent: 0, status: 'pending', albumId: p.albumId })
        queuedSigs.current.add(p.sig)
        counts.current.total++
        counts.current.bytesTotal += p.blob.size
      }
      bump()
      pumpRef.current()
    })()
    const on = () => { setOffline(false); pumpRef.current() }
    const off = () => { setOffline(true); bump() }
    window.addEventListener('online', on)
    window.addEventListener('offline', off)
    return () => { alive = false; window.removeEventListener('online', on); window.removeEventListener('offline', off) }
  }, [])

  // The first item in flight. With four uploading at once any of them is a
  // fair answer; the first is the one that has been going longest, so it is
  // the least likely to flicker away the instant it is drawn.
  const current = items.current.find((i) => i.status === 'uploading')
    ?? items.current.find((i) => i.status === 'pending')
  const pending = items.current.filter((i) => i.status === 'pending').length
  const activeN = items.current.filter((i) => i.status === 'uploading').length
  const c = counts.current
  const inFlight = items.current.reduce((n, i) => n + (i.status === 'error' ? 0 : i.sent), 0)
  const value: UploadState = {
    total: c.total, done: c.done, failed: c.failed, dupes: c.dupes, pending, active: activeN,
    bytesTotal: c.bytesTotal, bytesSent: c.bytesDone + inFlight,
    currentSent: current?.sent, currentSize: current?.blob.size,
    uploading: pending > 0 || activeN > 0, paused: paused.current, offline,
    currentBlob: current?.blob, currentName: current?.name,
    enqueue,
    reasons: [...new Set(items.current.filter((i) => i.status === 'error' && i.reason)
      .map((i) => i.reason as string))],
    pause: () => { paused.current = true; bump() }, resume: () => { paused.current = false; bump(); pumpRef.current() },
    cancelAll, retryFailed,
    onBatchDone: (cb) => { batchCbs.current.add(cb); return () => { batchCbs.current.delete(cb) } },
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export const useUpload = () => useContext(Ctx)
