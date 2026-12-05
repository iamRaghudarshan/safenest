// The spreadsheet editor: one workbook, edited in place, saved as you type.
//
// THE ENGINE IS UNIVER (Apache-2.0), loaded only on this screen — it is a few
// megabytes, and everyone who never opens a spreadsheet should never download
// it. App.tsx imports this file lazily for the same reason.
//
// THE FILE IS THE SOURCE OF TRUTH. The server converts the .xlsx into Univer's
// own data model on open and back into a real .xlsx on save (backend
// app/sheetfile.py). Nothing is stored in a database column: download the
// document at any moment and Excel opens what you see here.
//
// AUTOSAVE. Every Univer MUTATION — a cell typed, a format applied, a row
// inserted — schedules a save SAVE_DELAY_MS later; a burst of typing is one
// save. A save whose workbook is identical to the last one sent is skipped
// here, and one whose resulting FILE is identical is skipped by the server,
// which is what stops the formula engine's own recalculation (a mutation too)
// from writing the file on open. Leaving the screen flushes a pending save.
//
// TWO COPIES OPEN. Each save quotes the hash of the file it was based on. If
// another tab or the phone saved in between, the server answers 409 and this
// screen asks — reload theirs, or overwrite with mine — instead of letting
// whichever saved last silently win.
import { ActIc } from '../ui'
import { useCallback, useEffect, useRef, useState } from 'react'
import { createUniver, LocaleType, mergeLocales } from '@univerjs/presets'
import type { FUniver } from '@univerjs/presets'
import { UniverSheetsCorePreset } from '@univerjs/preset-sheets-core'
import sheetsCoreEnUS from '@univerjs/preset-sheets-core/locales/en-US'
import '@univerjs/preset-sheets-core/lib/index.css'
// Excel's conditional formatting (highlight rules, colour scales, data bars,
// icon sets), drawn live from the rules the server converts out of the file.
import { UniverSheetsConditionalFormattingPreset } from '@univerjs/preset-sheets-conditional-formatting'
import sheetsCfEnUS from '@univerjs/preset-sheets-conditional-formatting/locales/en-US'
import '@univerjs/preset-sheets-conditional-formatting/lib/index.css'
import { loadSheetFonts } from './sheetFonts'
import { installExcelInsertStyles, structureOp, type StructureOp } from './sheetExcel'
import { api, apiBlob, errorMessage, ApiError } from '../api'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { embedded } from '../handoff'
import { VersionsSheet } from './Documents'
import type { DocumentItem } from '../types'

/** Quiet time after the last edit before it is written. Short enough that
 *  closing the laptop lid seconds after typing still saved it. */
const SAVE_DELAY_MS = 1500

/** Univer's CommandType.MUTATION — the only command type that changes the
 *  workbook. Operations (selection, scrolling) are type 1 and save nothing. */
const MUTATION = 2

/** 'simple' is design option A: one toolbar row. 'classic' is option B, the
 *  tools grouped under Excel's tab names. One flag, so it can change. */
const RIBBON: 'simple' | 'classic' = 'simple'

type OpenResp = {
  item: DocumentItem
  workbook: Record<string, unknown>
  hash: string
  format: 'xlsx' | 'csv'
  keeps_formatting: boolean
}
type SaveResp = { item: DocumentItem; hash: string; saved: boolean; kept_as_version: number | null }
type Status = 'loading' | 'saved' | 'dirty' | 'saving' | 'offline' | 'conflict' | 'error'

export default function SheetEditor({ id }: { id: number }) {
  const { back, go, canBack } = useNav()
  const { can } = useAuth()
  const toast = useToast()
  const canEdit = can('documents')

  const host = useRef<HTMLDivElement>(null)
  const uni = useRef<FUniver | null>(null)
  const disposeUni = useRef<(() => void) | null>(null)
  const baseHash = useRef('')
  const lastSent = useRef('')          // JSON of the last workbook the server accepted
  const timer = useRef<number | null>(null)
  const inFlight = useRef<Promise<void> | null>(null)
  const statusRef = useRef<Status>('loading')
  const structure = useRef<StructureOp[]>([])   // inserts/deletes not yet saved

  const [doc, setDoc] = useState<DocumentItem | null>(null)
  const [status, setStatusState] = useState<Status>('loading')
  const [savedAt, setSavedAt] = useState<Date | null>(null)
  const [error, setError] = useState('')
  const [fmt, setFmt] = useState<'xlsx' | 'csv'>('xlsx')
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState('')
  const [versions, setVersions] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)

  const setStatus = (s: Status) => {
    statusRef.current = s; setStatusState(s)
    // Read by the phone app before it closes its web view — see the effect
    // that installs __sheetFlush below.
    ;(window as unknown as { __sheetStatus?: string }).__sheetStatus = s
  }

  /** The workbook as it stands, or null if the editor is not up. */
  const snapshot = useCallback((): Record<string, unknown> | null => {
    const wb = uni.current?.getActiveWorkbook()
    return wb ? (wb.save() as unknown as Record<string, unknown>) : null
  }, [])

  /** Write now. `force` overwrites a copy saved elsewhere (after asking). */
  const saveNow = useCallback(async (force = false): Promise<void> => {
    if (timer.current) { window.clearTimeout(timer.current); timer.current = null }
    if (!canEdit) return
    // One save at a time: a second request racing the first would quote a
    // base hash the first is about to make stale, and refuse itself with 409.
    if (inFlight.current) { await inFlight.current; }
    const book = snapshot()
    if (!book) return
    const json = JSON.stringify(book)
    if (!force && json === lastSent.current) {
      if (statusRef.current === 'dirty') setStatus('saved')
      return
    }
    setStatus('saving')
    const ops = structure.current.slice()
    const run = (async () => {
      try {
        const r = await api<SaveResp>(`/api/sheets/${id}`, {
          method: 'PUT', body: { workbook: book, base_hash: baseHash.current, force, structure: ops },
        })
        baseHash.current = r.hash
        lastSent.current = json
        // Those moves are in the file now; later ones stay queued.
        structure.current.splice(0, ops.length)
        setDoc(r.item)
        setSavedAt(new Date())
        // Edits made WHILE this save was in flight are not in it.
        setStatus(timer.current ? 'dirty' : 'saved')
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) { setStatus('conflict'); return }
        if (e instanceof ApiError && e.offline) {
          setStatus('offline')
          // Try again on its own. The workbook is still in this tab; nothing is
          // lost while the computer is unreachable, only not yet written.
          timer.current = window.setTimeout(() => { timer.current = null; saveNow() }, 8000)
          return
        }
        setError(errorMessage(e)); setStatus('error')
      }
    })()
    inFlight.current = run
    try { await run } finally { inFlight.current = null }
  }, [id, canEdit, snapshot])

  const schedule = useCallback(() => {
    if (!canEdit) return
    if (statusRef.current === 'conflict') return      // wait for the person to choose
    if (statusRef.current !== 'saving') setStatus('dirty')
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => { timer.current = null; saveNow() }, SAVE_DELAY_MS)
  }, [canEdit, saveNow])

  // Open: fetch the workbook, start Univer on it, listen for edits.
  useEffect(() => {
    let live = true
    setStatus('loading'); setError('')
    structure.current = []
    api<OpenResp>(`/api/sheets/${id}`)
      .then(async (r) => {
        // The fonts the workbook names, resolved before the first paint —
        // a canvas cell drawn before its font is ready stays in the fallback.
        await loadSheetFonts(r.workbook)
        if (!live || !host.current) return
        setDoc(r.item); setTitle(r.item.title); setFmt(r.format)
        baseHash.current = r.hash

        // On a phone the zoom slider and the sum/average strip crowd the sheet
        // tabs down to "dget" — measured at 390px — and tabs are what matter.
        const narrow = window.innerWidth < 600
        const { univer, univerAPI } = createUniver({
          locale: LocaleType.EN_US,
          locales: { [LocaleType.EN_US]: mergeLocales(sheetsCoreEnUS, sheetsCfEnUS) },
          // ALWAYS light, whatever the app's theme. Univer's dark mode remaps
          // cell colours for contrast, so a dark-green header with white text
          // displayed as light green with black — not the colours in the file,
          // and not what Excel will show. A spreadsheet's colours are content;
          // the SafeNest strip around it still follows the theme.
          darkMode: false,
          presets: [UniverSheetsCorePreset({
            container: host.current,
            header: true,
            toolbar: true,
            ribbonType: RIBBON,
            footer: { sheetBar: true, statisticBar: !narrow, menus: true, zoomSlider: !narrow },
          } as Parameters<typeof UniverSheetsCorePreset>[0]),
          UniverSheetsConditionalFormattingPreset()],
        })
        uni.current = univerAPI
        disposeUni.current = () => { try { univer.dispose() } catch { /* already gone */ } }
        installExcelInsertStyles(univerAPI)
        univerAPI.createWorkbook(r.workbook as never)
        if (!canEdit) {
          // View-only: Univer still lets you click about, but nothing is sent.
          toast('You can view this spreadsheet but not change it')
        }
        // Baseline AFTER the engine has had a moment to recalculate formulas,
        // so its first recalculation is not mistaken for an edit.
        window.setTimeout(() => {
          if (!live) return
          const b = snapshot()
          if (b) lastSent.current = JSON.stringify(b)
          setStatus('saved')
        }, 600)

        univerAPI.addEvent(univerAPI.Event.CommandExecuted, (ev) => {
          if (ev.type !== MUTATION) return
          if (statusRef.current === 'loading') return
          // Rows and columns inserted or deleted travel with the next save.
          const op = structureOp(ev.id, ev.params)
          if (op) structure.current.push(op)
          schedule()
        })
      })
      .catch((e) => {
        if (!live) return
        setError(errorMessage(e)); setStatus('error')
      })
    return () => {
      live = false
      // LEAVING BY ANY ROUTE — Done, the back gesture, a tab tap, a reload of
      // the workbook. A pending edit is sent now, from the snapshot taken
      // before the engine is torn down; the request outlives the screen.
      if (timer.current && canEdit) {
        window.clearTimeout(timer.current); timer.current = null
        const book = snapshot()
        if (book && JSON.stringify(book) !== lastSent.current) {
          api(`/api/sheets/${id}`, { method: 'PUT', body: { workbook: book, base_hash: baseHash.current, structure: structure.current.slice() } })
            .catch(() => toast('Your last change to that spreadsheet could not be saved'))
        }
      }
      disposeUni.current?.(); disposeUni.current = null; uni.current = null
    }
    // reloadKey: "Reload theirs" after a conflict re-runs this whole effect.
  }, [id, reloadKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // THE PHONE'S WAY OUT. Inside the app's web view the back button destroys
  // the page outright — no unmount runs, no request outlives it — so a change
  // typed in the last second and a half would be lost. The app calls
  // window.__sheetFlush() and waits for window.__sheetStatus to say 'saved'
  // before it closes. Native script injection is not subject to this page's
  // CSP; the page's own scripts still are.
  useEffect(() => {
    const w = window as unknown as { __sheetFlush?: () => void }
    w.__sheetFlush = () => { saveNow() }
    return () => { delete w.__sheetFlush }
  }, [saveNow])

  // Leaving with unsaved work: flush on hide, warn on close.
  useEffect(() => {
    const onHide = () => { if (document.visibilityState === 'hidden' && timer.current) saveNow() }
    const onBefore = (e: BeforeUnloadEvent) => {
      const s = statusRef.current
      if (s === 'dirty' || s === 'saving' || s === 'offline') { e.preventDefault(); e.returnValue = '' }
    }
    document.addEventListener('visibilitychange', onHide)
    window.addEventListener('beforeunload', onBefore)
    return () => {
      document.removeEventListener('visibilitychange', onHide)
      window.removeEventListener('beforeunload', onBefore)
    }
  }, [saveNow])

  async function close() {
    if (timer.current || statusRef.current === 'dirty') {
      try { await saveNow() } catch { /* status says what happened */ }
    }
    const s = statusRef.current
    if (s === 'offline' || s === 'error' || s === 'conflict') {
      toast(s === 'conflict' ? 'Choose which copy to keep first' : 'Not saved yet — stay until it says Saved')
      return
    }
    if (canBack) back(); else go('sheets')
  }

  async function rename() {
    const t = title.trim()
    setRenaming(false)
    if (!doc || !t || t === doc.title) { setTitle(doc?.title || ''); return }
    try {
      const r = await api<{ item: DocumentItem }>(`/api/documents/${id}`, { method: 'PUT', body: { title: t } })
      setDoc(r.item); setTitle(r.item.title)
    } catch (e) { toast(errorMessage(e)); setTitle(doc.title) }
  }

  async function download() {
    if (!doc) return
    await saveNow()
    try {
      const blob = await apiBlob(doc.file_url)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url; a.download = `${doc.title}.${doc.ext}`
      document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 30_000)
    } catch (e) { toast(errorMessage(e)) }
  }

  const label =
    status === 'loading' ? 'Opening…'
    : status === 'saving' ? 'Saving…'
    : status === 'dirty' ? 'Editing…'
    : status === 'offline' ? 'Offline — will save when the computer is back'
    : status === 'conflict' ? 'Changed elsewhere'
    : status === 'error' ? 'Not saved'
    : !canEdit ? 'View only'
    : savedAt ? `Saved · ${savedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
    : 'All changes saved'

  return (
    <div className="sheet-editor">
      <div className="se-strip">
        {!embedded && <button className="se-btn" onClick={close} aria-label="Back" title="Back">←</button>}
        <span className="se-ic" aria-hidden>▦</span>
        <div className="se-name">
          {renaming ? (
            <input className="se-title-input" autoFocus value={title}
              onChange={(e) => setTitle(e.target.value)} onBlur={rename}
              onKeyDown={(e) => { if (e.key === 'Enter') rename(); if (e.key === 'Escape') { setTitle(doc?.title || ''); setRenaming(false) } }} />
          ) : (
            <button className="se-title" disabled={!canEdit || !doc} onClick={() => setRenaming(true)}
              title={canEdit ? 'Rename' : undefined}>{doc?.title || 'Spreadsheet'}</button>
          )}
          <span className={`se-status ${status}`}><i />{label}</span>
        </div>
        {canEdit && doc && <button className="se-btn" onClick={() => setVersions(true)} title="Versions">↺<span className="se-lbl">Versions</span></button>}
        {/* Not inside the phone's web view: a web view cannot save a blob
            download, and the phone app already downloads from its own list. */}
        {doc && !embedded && <button className="se-btn" onClick={download} title="Download as a file" aria-label="Download as a file">{ActIc.download}</button>}
        {!embedded && <button className="se-btn primary" onClick={close}>Done</button>}
      </div>

      {fmt === 'csv' && status !== 'error' && (
        <div className="se-note">This is a CSV file, so it keeps values only — formatting, formulas and extra sheets are not saved into it.</div>
      )}
      {status === 'conflict' && (
        <div className="se-note warn">
          <span>Someone saved this spreadsheet on another device or tab after you opened it.</span>
          <button className="btn sm ghost" onClick={() => { setStatus('loading'); setReloadKey((k) => k + 1) }}>Load theirs</button>
          <button className="btn sm" onClick={() => saveNow(true)}>Keep mine</button>
        </div>
      )}

      {status === 'error' && !uni.current ? (
        <div className="se-fail">
          <div className="big">▦</div>
          <p>{error || 'That spreadsheet could not be opened.'}</p>
          <button className="btn" onClick={() => go('documents')}>Open Documents</button>
        </div>
      ) : (
        <>
          {status === 'error' && <div className="se-note warn"><span>{error}</span><button className="btn sm" onClick={() => saveNow()}>Try again</button></div>}
          <div className="se-host" ref={host} />
          {status === 'loading' && <div className="se-loading"><span className="spinner" /></div>}
        </>
      )}

      {versions && doc && (
        <VersionsSheet doc={doc} onClose={() => setVersions(false)}
          onChanged={() => { setVersions(false); setStatus('loading'); setReloadKey((k) => k + 1) }} />
      )}
    </div>
  )
}
