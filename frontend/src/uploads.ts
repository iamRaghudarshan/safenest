// Uploads belong to the app, not to the Files screen.
//
// They used to live in Documents.tsx's state: the transfer itself kept going
// when you opened another screen, but nothing showed it, coming back to Files
// lost track of it (and allowed a second one to start over it), and there was
// no way to stop it. Here each upload is a job in one queue for the whole app:
// they run one after another, any screen can show their progress, and the
// only thing that ends one early is Cancel.
import { useSyncExternalStore } from 'react'
import { Cancelled, decisionsFor, findConflicts, uploadFiles, uploadFolder,
  type Decision, type Pending, type UploadProgress, type UploadResult } from './screens/driveKit'

/** The answer to "these files are already there". */
export type ClashChoice = 'skip' | 'replace' | 'keep' | 'cancel'

export type UploadJob = {
  id: number
  /** Where it is going, for people: "MANASVI", "My files". */
  where: string
  /** What it is: a folder's name, or "12 files". */
  label: string
  /** checking: looking for files already in the folder; asking: waiting for
   *  the person to say what to do with them. */
  state: 'waiting' | 'checking' | 'asking' | 'running' | 'done' | 'cancelled'
  /** Set while asking: how many clash, how many of those are the very same
   *  file (same name and size), and a few names to show. */
  clash?: { count: number; identical: number; names: string[] }
  progress: UploadProgress
  result?: UploadResult
  startedAt: number
  finishedAt?: number
}

type Internal = { items: Pending[]; target: number; asFolder: boolean; ctl: AbortController }

let jobs: UploadJob[] = []
const internals = new Map<number, Internal>()
const listeners = new Set<() => void>()
const finishListeners = new Set<(job: UploadJob) => void>()
const answers = new Map<number, (c: ClashChoice) => void>()
let seq = 0
let running = false

function emit() { jobs = [...jobs]; listeners.forEach((l) => l()) }
function patch(id: number, p: Partial<UploadJob>) {
  jobs = jobs.map((j) => (j.id === id ? { ...j, ...p } : j))
  listeners.forEach((l) => l())
}

async function pump() {
  if (running) return
  running = true
  try {
    for (;;) {
      const job = jobs.find((j) => j.state === 'waiting')
      if (!job) return
      const inner = internals.get(job.id)!
      const onProgress = (p: UploadProgress) => patch(job.id, { progress: p })
      let result: UploadResult
      try {
        // First: which of these are already there? Asked once, for all of them.
        patch(job.id, { state: 'checking' })
        let decide: Map<Pending, Decision> | undefined
        const found = await findConflicts(inner.items, inner.target, inner.asFolder, inner.ctl.signal)
        if (found.conflicts.length) {
          patch(job.id, { state: 'asking', clash: {
            count: found.conflicts.length,
            identical: found.conflicts.filter((c) => c.identical).length,
            names: found.conflicts.slice(0, 3).map((c) => c.p.name) } })
          const choice = await new Promise<ClashChoice>((ok) => answers.set(job.id, ok))
          answers.delete(job.id)
          if (choice === 'cancel') throw new Cancelled()
          decide = decisionsFor(choice, found)
        }
        patch(job.id, { state: 'running', startedAt: Date.now(), clash: undefined })
        result = inner.asFolder
          ? await uploadFolder(inner.items, inner.target, onProgress, inner.ctl.signal, decide)
          : await uploadFiles(inner.items, inner.target, onProgress, undefined, false, inner.ctl.signal, decide)
      } catch (e) {
        const stopped = e instanceof Cancelled || inner.ctl.signal.aborted
        result = { ok: 0, failed: stopped ? [] : [String((e as Error)?.message || e)], skipped: 0, cancelled: stopped }
      }
      internals.delete(job.id)                      // let the File handles go
      patch(job.id, { state: result.cancelled ? 'cancelled' : 'done', result, finishedAt: Date.now() })
      const done = jobs.find((j) => j.id === job.id)!
      finishListeners.forEach((l) => l(done))
    }
  } finally {
    running = false
  }
}

/** Queue an upload. It starts at once if nothing else is uploading. */
export function startUpload(items: Pending[], target: number, opts: { asFolder?: boolean; where: string; label: string }): number {
  const id = ++seq
  internals.set(id, { items, target, asFolder: !!opts.asFolder, ctl: new AbortController() })
  jobs.push({ id, where: opts.where, label: opts.label, state: 'waiting', startedAt: Date.now(),
    progress: { done: 0, total: items.length, failed: 0, name: items[0]?.name || '', fraction: 0 } })
  emit()
  void pump()
  return id
}

/** Stop an upload: the file being sent is dropped from the computer too.
 *  Files that already arrived stay. */
export function cancelUpload(id: number) {
  const inner = internals.get(id)
  const job = jobs.find((j) => j.id === id)
  if (!job) return
  if (job.state === 'waiting') {
    internals.delete(id)
    patch(id, { state: 'cancelled', result: { ok: 0, failed: [], skipped: 0, cancelled: true }, finishedAt: Date.now() })
    return
  }
  inner?.ctl.abort()
  answers.get(id)?.('cancel')
}

/** The person's answer to "these files are already there". */
export function answerClash(id: number, choice: ClashChoice) { answers.get(id)?.(choice) }

/** Take a finished or cancelled upload off the list. */
export function dismissUpload(id: number) {
  jobs = jobs.filter((j) => j.id !== id || busy(j))
  emit()
}

const busy = (j: UploadJob) => j.state !== 'done' && j.state !== 'cancelled'
export function uploadsBusy() { return jobs.some(busy) }

/** Called with each upload as it finishes; returns the unsubscribe. */
export function onUploadFinished(fn: (job: UploadJob) => void) {
  finishListeners.add(fn)
  return () => { finishListeners.delete(fn) }
}

const subscribe = (l: () => void) => { listeners.add(l); return () => { listeners.delete(l) } }
export function useUploads(): UploadJob[] {
  return useSyncExternalStore(subscribe, () => jobs)
}
