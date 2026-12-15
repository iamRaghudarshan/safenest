import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { IcDoc } from '../icons'
import { peekOpenTarget, takeOpenTarget } from '../openTarget'
import { DocText } from '../DocText'
import { api, apiBlob, errorMessage, tokenStore } from '../api'
import { useNav, useOverlayBack } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { Spinner, Empty, Sheet, Field, Dropdown, MoreMenu, ActIc, NameDialog, NameIc, SelAct } from '../ui'
import { PullToRefresh } from '../PullToRefresh'
import { formatBytes } from '../maintenance'
import { shareFile, safeFilename, canShareFiles } from '../share'
import { fmtDate } from '../format'
import { Zoomable } from '../Zoomable'
import { ScanFlow } from './Scan'
import type { DocFolder, DocumentItem, DocumentsData, MasterItem } from '../types'
import { DateField } from '../DatePicker'
import { BinView } from './BinView'
import { isIOS } from '../notifications'
import { ContextMenu, DetailsPanel, DropOverlay, canPickFolder, filesFromDrop, pendingOf, pickFolder, downloadByLink, downloadZipByLink, takeUnfinishedUpload, WhereOnComputer, uploadSingle, type MenuItem, type Pending } from './driveKit'
import { onUploadFinished, startUpload, uploadsBusy, useUploads } from '../uploads'

type Cat = { key: string; label: string; emoji: string }

// Built-in fallback — used until the user's master list loads (or if it fails).
const BUILTIN_CATS: Cat[] = [
  { key: 'id', label: 'ID Cards', emoji: '🪪' },
  { key: 'financial', label: 'Financial', emoji: '💳' },
  { key: 'insurance', label: 'Insurance', emoji: '🛡️' },
  { key: 'vehicle', label: 'Vehicle', emoji: '🚗' },
  { key: 'property', label: 'Property', emoji: '🏠' },
  { key: 'medical', label: 'Medical', emoji: '🏥' },
  { key: 'education', label: 'Education', emoji: '🎓' },
  { key: 'other', label: 'Other', emoji: '📄' },
]

// One colour per category chip, in order; a custom category takes the next one.
const CHIP_TONES = ['#2563eb', '#d97706', '#7c3aed', '#0891b2', '#16a34a', '#e11d48', '#4f46e5', '#64748b', '#c026d3', '#0d9488']

// Categories come from the user's editable master list (Profile → Manage lists).
const CatsCtx = createContext<Cat[]>(BUILTIN_CATS)
const useCats = () => useContext(CatsCtx)

/** The type filter, worded the way people look for a file rather than by
    extension — "was it .xls or .xlsx" is the question this exists to avoid.
    Keys match TYPE_GROUPS in the backend; `other` is everything else. */
/** The orders the server already understood and nothing offered.
 *
 *  "Starred first" is the empty string because it is the DEFAULT, not an
 *  option added later — naming it in the list is the only way somebody can
 *  get back to it after picking another. */
/** Folder colours, like Drive's folder colours. Picked by folder id, so a
 *  folder keeps its colour when others are added or the list is re-sorted. */
const FOLDER_TONES = ['#2563eb', '#16a34a', '#ea580c', '#7c3aed', '#db2777', '#0d9488', '#d97706', '#4f46e5']

function folderSub(f: DocFolder): string {
  const parts = []
  if (f.folders) parts.push(`${f.folders} folder${f.folders === 1 ? '' : 's'}`)
  if (f.documents) parts.push(`${f.documents} item${f.documents === 1 ? '' : 's'}`)
  return parts.length ? parts.join(' · ') : 'Empty'
}

/** A Drive-style folder in a flat, soft light colour: a slightly deeper tab
 *  behind a pale front. The colour comes from --fc on the tile, so one glyph
 *  serves every folder colour and both themes. */
function FolderGlyph() {
  return (
    <svg className="fd-glyph" viewBox="0 0 64 52" aria-hidden="true">
      <path className="fd-back" d="M5 2h18.5a4 4 0 0 1 3 1.4L31 8h28a5 5 0 0 1 5 5v4H0V7a5 5 0 0 1 5-5z" />
      <rect className="fd-front" y="12" width="64" height="40" rx="6" />
    </svg>
  )
}

const SORTS = [
  { key: '', label: 'Starred first' },
  { key: 'name', label: 'Name' },
  { key: 'oldest', label: 'Oldest first' },
  { key: 'largest', label: 'Largest' },
  { key: 'smallest', label: 'Smallest' },
]

const FILE_TYPES = [
  { key: 'pdf', label: 'PDFs', emoji: '📕' },
  { key: 'image', label: 'Images', emoji: '🖼️' },
  { key: 'doc', label: 'Documents', emoji: '📝' },
  { key: 'sheet', label: 'Spreadsheets', emoji: '📊' },
  { key: 'slides', label: 'Slides', emoji: '📽️' },
  { key: 'archive', label: 'Archives', emoji: '🗜️' },
  { key: 'other', label: 'Other', emoji: '📎' },
]
const catMeta = (cats: Cat[], k: string): Cat =>
  cats.find((c) => c.key === k) || { key: k, label: k || 'Other', emoji: '📄' }

const mask = (n?: string | null) => {
  const s = (n || '').trim()
  return s.length <= 4 ? s : s.slice(0, -4).replace(/\S/g, '•') + s.slice(-4)
}

// Fetch a private, auth-protected file as an object URL (JWT in the header, never the URL).
function useAuthedBlob(url?: string | null) {
  const [obj, setObj] = useState<string | null>(null)
  useEffect(() => {
    if (!url) { setObj(null); return }
    let alive = true
    let made: string | null = null
    fetch(url, { headers: { Authorization: `Bearer ${tokenStore.get()}` } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error('load'))))
      .then((b) => { if (alive) { made = URL.createObjectURL(b); setObj(made) } })
      .catch(() => { if (alive) setObj(null) })
    return () => { alive = false; if (made) URL.revokeObjectURL(made) }
  }, [url])
  return obj
}

function AuthImg({ src, className }: { src?: string | null; className?: string }) {
  // Fetched only once the tile is near the screen. These are JS fetches, not
  // <img loading="lazy">, so a folder of 500 documents used to fire 500 thumbnail
  // requests (and hold 500 blobs) the moment it opened.
  const box = useRef<HTMLDivElement>(null)
  const [near, setNear] = useState(false)
  useEffect(() => {
    if (near) return
    const el = box.current
    if (!el || typeof IntersectionObserver === 'undefined') { setNear(true); return }
    const io = new IntersectionObserver((es) => {
      if (es.some((e) => e.isIntersecting)) { setNear(true); io.disconnect() }
    }, { rootMargin: '400px' })
    io.observe(el)
    return () => io.disconnect()
  }, [near])
  const obj = useAuthedBlob(near ? src : null)
  if (!obj) return <div ref={box} className={`${className || ''} doc-imgload`}><span className="spinner sm" /></div>
  return <img src={obj} className={className} />
}

/** One icon rule for every place a document is listed. */
function docIcon(d: { is_pdf: boolean; is_image: boolean; ext: string }) {
  if (d.is_pdf) return '📄'
  if (d.is_image) return '🖼️'
  const e = (d.ext || '').toLowerCase()
  if (/^(xls|xlsx|csv|ods)$/.test(e)) return '📊'
  if (/^(doc|docx|odt|rtf|txt)$/.test(e)) return '📝'
  if (/^(zip|rar|7z)$/.test(e)) return '🗜️'
  if (/^(mp3|wav|m4a)$/.test(e)) return '🎵'
  if (/^(mp4|mov|avi|mkv)$/.test(e)) return '🎬'
  return '📎'
}

export default function Documents() {
  const { back, canBack, registerOverlay, unregisterOverlay } = useNav()
  const { can } = useAuth()
  const toast = useToast()
  const canEdit = can('documents')
  const fileRef = useRef<HTMLInputElement>(null)
  // List by default, as in Google Drive; the choice is remembered.
  const [layout, setLayout] = useState<'list' | 'grid'>(() =>
    (localStorage.getItem('docs.layout') as 'list' | 'grid') || 'list')
  const setLayoutSaved = (v: 'list' | 'grid') => { localStorage.setItem('docs.layout', v); setLayout(v) }

  const [data, setData] = useState<DocumentsData | null>(null)
  const [cats, setCats] = useState<Cat[]>(BUILTIN_CATS)
  const [cat, setCat] = useState('')     // '' = all
  const [q, setQ] = useState('')
  const [addFile, setAddFile] = useState<File | null>(null)
  const [view, setView] = useState<DocumentItem | null>(null)
  const [edit, setEdit] = useState<DocumentItem | null>(null)
  const [scanning, setScanning] = useState(false)
  const [trashOpen, setTrashOpen] = useState(false)
  // Which folder is open. 0 is the top level, which is a real place — not
  // "no filter". Searching leaves the tree entirely (see `load`).
  const [folderId, setFolderId] = useState(() => peekOpenTarget('documents')?.folder ?? 0)

  // A file or folder picked in search. A folder is simply where the tree
  // starts (above). A file is fetched by its id and opened, because no list
  // can be relied on to hold it: browsing shows one folder, and this screen's
  // own search does not look at the original file name an untitled file is
  // found by. A server from before that lookup existed answers 404/405, and
  // then the old way still works for a titled file: search for the title and
  // open the row once the list has it.
  const openAfterLoad = useRef(0)
  useEffect(() => {
    const t = takeOpenTarget('documents')
    if (!t || t.folder || t.id <= 0) return
    api<{ item: DocumentItem }>(`/api/documents/${t.id}`)
      .then((r) => setView(r.item))
      .catch(() => { if (t.q) { openAfterLoad.current = t.id; setQ(t.q) } })
  }, [])
  useEffect(() => {
    if (!openAfterLoad.current || !data) return
    const hit = data.items.find((d) => d.id === openAfterLoad.current)
    openAfterLoad.current = 0
    if (hit) setView(hit)
  }, [data])
  const [newFolder, setNewFolder] = useState(false)
  const [recent, setRecent] = useState(false)
  const [moving, setMoving] = useState<DocumentItem | null>(null)
  // Multi-select. A Set rather than an array because every render asks "is
  // this one selected?" once per card, and a 500-document folder would turn
  // that into a linear scan per tile.
  const [sel, setSel] = useState<Set<number>>(() => new Set())
  const [bulkMove, setBulkMove] = useState(false)
  const [renaming, setRenaming] = useState<DocFolder | null>(null)
  // Which folder tile a drag is currently over, so it can light up. Null is
  // "none" — the top-level crumb uses -1, since 0 is a real folder id here.
  const [dropTarget, setDropTarget] = useState<number | null>(null)
  // Type and date. Kept out of `q` deliberately: these narrow a listing and a
  // search replaces it, and mixing them gave "search inside the filter" or
  // "filter inside the search" depending on which ran last.
  const [ftype, setFtype] = useState('')
  const [since, setSince] = useState('')
  const [until, setUntil] = useState('')
  // '' is the default order the server calls "smart": favourites first, then
  // newest. Choosing an explicit order turns the favourites float OFF, because
  // somebody who asked for "by name" means by name.
  const [sort, setSort] = useState('')
  // Drive's extras: the Starred view, the right-click menu, the details panel,
  // a running upload, a drag from the desktop, rename / move for files and folders.
  const [starred, setStarred] = useState(false)
  const [menu, setMenu] = useState<{ x: number; y: number; items: MenuItem[] } | null>(null)
  const [details, setDetails] = useState<DocumentItem | null>(null)
  const [readingCount, setReadingCount] = useState<number | null>(null)   // "Reading folder… n files"
  const [dragFiles, setDragFiles] = useState(false)
  const [renamingDoc, setRenamingDoc] = useState<DocumentItem | null>(null)
  const [movingFolder, setMovingFolder] = useState<DocFolder | null>(null)
  const folderRef = useRef<HTMLInputElement>(null)
  const lastPick = useRef<number | null>(null)

  // Pull the (user-editable) category list from masters; keep built-ins as fallback.
  useEffect(() => {
    api<{ items: MasterItem[] }>('/api/masters?type=document_category&active=1')
      .then((d) => { if (d.items.length) setCats(d.items.map((m) => ({ key: m.key, label: m.label, emoji: m.emoji || '📄' }))) })
      .catch(() => {})
  }, [])

  // Only the newest request may write: opening folders quickly or typing a
  // search otherwise let a slower earlier reply land last and show the wrong
  // folder's contents under the new folder's name.
  const loadSeq = useRef(0)
  const load = useCallback(async (silent = false) => {
    const mine = ++loadSeq.current
    const put = (v: DocumentsData | null) => { if (mine === loadSeq.current) setData(v) }
    if (!silent) put(null)
    try {
      const params = new URLSearchParams()
      if (cat) params.set('category', cat)
      if (q.trim()) params.set('q', q.trim())
      if (sort) params.set('sort', sort)
      if (ftype) params.set('ftype', ftype)
      if (since) params.set('since', since)
      if (until) params.set('until', until)
      // Searching or filtering by category looks through the WHOLE tree, and
      // browsing shows one folder. They are different questions: a search
      // limited to the folder you happen to be standing in is the complaint
      // every file manager that did it has had, and a browse that flattened
      // the tree would make folders pointless.
      const searching = !!q.trim() || !!cat || starred
      if (starred) params.set('fav', '1')
      if (recent) {
        // Three lists from one call, flattened newest-first with duplicates
        // removed: a file that was both just added and just changed should
        // appear once, not twice.
        const r = await api<{ added: DocumentItem[]; changed: DocumentItem[]
                              starred: DocumentItem[] }>('/api/documents/recent')
        const seen = new Set<number>()
        const items = [...(r.changed || []), ...(r.added || [])]
          .filter((x) => (seen.has(x.id) ? false : (seen.add(x.id), true)))
        put({ items, folders: [], path: [], total: items.length,
              counts: {}, trashed: 0 })
        return
      }
      if (!searching) params.set('folder', String(folderId))
      const d = await api<DocumentsData>(`/api/documents?${params}`)
      put(d)
    } catch { put({ items: [], total: 0, counts: {}, trashed: 0 }) }
  }, [cat, q, folderId, recent, starred, ftype, since, until, sort])
  useEffect(() => { load() }, [load])

  /** Where an upload lands: the folder you are looking at, or the top level
   *  when you are in a view that is not a folder (search, Recent, Starred). */
  const uploadTarget = () => (q.trim() || cat || recent || starred ? 0 : folderId)
  const hereName = () => (uploadTarget() ? (data?.path || []).slice(-1)[0]?.name || 'this folder' : 'My files')

  // An upload the last visit never finished (the tab closed or the browser
  // died mid-way): say where it stopped. The same line goes to the computer's
  // upload log, so a crash can be traced without anyone reading it back.
  useEffect(() => {
    const m = takeUnfinishedUpload()
    if (m) toast(`The last upload stopped at file ${m.done + 1} of ${m.total} (${m.name}). `
      + 'Files before it were saved; upload the rest again.')
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Uploads run in the app-wide queue (uploads.ts), so they carry on while you
  // use other screens. This screen shows them and refreshes when one lands.
  const jobs = useUploads()
  const live = jobs.find((j) => j.state === 'running' || j.state === 'checking' || j.state === 'asking')
  // Where Back goes: out of a search or filter to all files, else up a folder.
  const filtered = !!(q || cat || recent || starred)
  const crumbPath = data?.path || []
  const goHome = () => { setQ(''); setCat(''); setRecent(false); setStarred(false); setFolderId(0) }
  const goBack = () => {
    if (filtered) { setQ(''); setCat(''); setRecent(false); setStarred(false); return }
    setFolderId(crumbPath.length > 1 ? crumbPath[crumbPath.length - 2].id : 0)
  }
  // The browser's Back button and a phone's back gesture do the same as the
  // Back button while inside a folder or a search: registered with nav.tsx's
  // back handling (as sheets are, so an open sheet still closes first), which
  // otherwise would take the person out of Files altogether.
  const backRef = useRef(goBack)
  backRef.current = goBack
  const deep = folderId !== 0 || filtered
  useEffect(() => {
    if (!deep) return
    const id = registerOverlay(() => backRef.current())
    return () => unregisterOverlay(id)
  }, [deep, registerOverlay, unregisterOverlay])
  const waiting = jobs.filter((j) => j.state === 'waiting').length
  // Its result is announced by UploadDock, on whatever screen is open.
  useEffect(() => onUploadFinished(() => { load(true) }), [load])

  function runUpload(items: Pending[], asFolder = false, label = '') {
    if (!items.length) return
    if (uploadsBusy()) toast('Queued. It starts when the upload before it finishes.')
    startUpload(items, uploadTarget(), { asFolder, where: hereName(),
      label: label || (items.length === 1 ? items[0].name : `${items.length.toLocaleString()} files`) })
  }

  /** One file opens the details form, as before; several go straight in, the
   *  way Drive takes a drop of forty files without forty forms. */
  function pickFile(f: FileList | null) {
    if (!f || !f.length) return
    if (f.length === 1) setAddFile(f[0])
    else runUpload([...f].map((x) => pendingOf(x, x.name)))
  }

  /** "Folder upload". Chrome and Edge read the folder in the page, a batch at
   *  a time, with a count on screen; other browsers use the folder input. */
  async function chooseFolder() {
    if (!canPickFolder) { folderRef.current?.click(); return }
    try {
      const picked = await pickFolder((n) => setReadingCount(n))
      setReadingCount(null)
      if (!picked) return
      if (!picked.items.length) { toast(`"${picked.name}" has no files to upload`); return }
      runUpload(picked.items, true, picked.name)
    } catch (e) {
      setReadingCount(null)
      // Chrome refuses some folders outright (the drive root, Windows, your
      // whole user folder) and says so in its own dialog; this is the rest.
      toast(`That folder could not be read: ${errorMessage(e)}`)
    }
  }

  async function createFolder(name: string) {
    try {
      await api('/api/documents/folders', {
        method: 'POST',
        body: { name, parent_id: folderId || null },
      })
      setNewFolder(false); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  const toggleSel = (id: number) =>
    setSel((old) => {
      const next = new Set(old)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  const clearSel = () => setSel(new Set())

  // Leaving the folder, searching or filtering clears the selection. Keeping
  // it would mean a bulk action firing on documents that are no longer on
  // screen — which is exactly the case where nobody can check what they are
  // about to do.
  useEffect(() => { clearSel() }, [folderId, q, cat, recent, starred, ftype, since, until, sort])

  async function bulk(action: string, label: string) {
    const ids = [...sel]
    if (!ids.length) return
    try {
      const r = await api<{ changed: number }>('/api/documents/bulk',
        { method: 'POST', body: { ids, action } })
      // Reports what CHANGED, not what was asked for. They differ when a
      // document was already starred, or was trashed in another tab, and
      // saying "4 starred" over 2 real changes is the kind of small lie that
      // makes somebody stop trusting the counts.
      toast(`${r.changed} ${label}`)
      clearSel(); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function exportSelected() {
    const ids = [...sel]
    if (!ids.length) return
    try {
      // The share sheet needs the zip in hand, so it is offered only for a
      // modest selection. Anything bigger downloads as a zip streamed by the
      // server, which never sits in this tab's memory.
      const bytes = (data?.items ?? []).filter((d) => sel.has(d.id))
        .reduce((n, d) => n + (d.size_bytes || 0), 0)
      if (!canShareFiles() || bytes > 100 * 1024 * 1024) {
        await downloadZipByLink({ ids })
        toast(`Downloading ${ids.length} file${ids.length === 1 ? '' : 's'} as a zip`)
        clearSel()
        return
      }
      const blob = await apiBlob('/api/documents/export', { method: 'POST', body: { ids } })
      const name = `documents-${new Date().toISOString().slice(0, 10)}.zip`
      // Offer the zip to the share sheet where there is one, so several
      // documents can go to WhatsApp in one go rather than being downloaded
      // and then attached by hand.
      const file = new File([blob], name, { type: 'application/zip' })
      let shared = false
      if (canShareFiles() && navigator.canShare({ files: [file] })) {
        try {
          await navigator.share({ files: [file], title: name })
          shared = true
        } catch (err) {
          if ((err as { name?: string })?.name === 'AbortError') { clearSel(); return }
        }
      }
      if (!shared) {
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = name
        document.body.appendChild(a); a.click(); a.remove()
        // Revoked on a delay, not immediately: Safari has not started the
        // download yet when click() returns, and revoking first cancels it.
        setTimeout(() => URL.revokeObjectURL(url), 10_000)
        toast(`${ids.length} file${ids.length === 1 ? '' : 's'} downloaded`)
      }
      clearSel()
    } catch (e) { toast(errorMessage(e)) }
  }

  async function moveMany(target: number | null) {
    const ids = [...sel]
    try {
      await api('/api/documents/move', { method: 'POST', body: { ids, folder_id: target } })
      setBulkMove(false); clearSel(); toast(`${ids.length} moved`); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  /** Dropping onto a folder tile. Moves the whole selection when the dragged
      document is part of it, and just that one when it is not — which is what
      dragging one of several selected files does in every file manager. */
  async function dropOnto(id: number, target: number | null) {
    const ids = sel.has(id) ? [...sel] : [id]
    setDropTarget(null)
    try {
      await api('/api/documents/move', { method: 'POST', body: { ids, folder_id: target } })
      clearSel(); toast(`${ids.length} moved`); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function renameFolder(f: DocFolder, name: string) {
    try {
      await api(`/api/documents/folders/${f.id}`, { method: 'PUT', body: { name } })
      setRenaming(null); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function moveTo(d: DocumentItem, target: number | null) {
    try {
      await api('/api/documents/move', { method: 'POST', body: { ids: [d.id], folder_id: target } })
      setMoving(null); setView(null); toast('Moved'); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function trashFolder(f: DocFolder) {
    // Says what it will take with it. A folder delete that quietly binned
    // forty documents would be a nasty surprise, and the count is the only
    // thing that makes the confirmation worth reading.
    const extra = f.documents || f.folders
      ? ` and ${[f.documents && `${f.documents} document${f.documents === 1 ? '' : 's'}`,
                 f.folders && `${f.folders} folder${f.folders === 1 ? '' : 's'}`]
                 .filter(Boolean).join(' and ')} inside it`
      : ''
    if (!window.confirm(`Move “${f.name}”${extra} to the recycle bin?`)) return
    try {
      await api(`/api/documents/folders/${f.id}`, { method: 'DELETE' })
      toast('Moved to recycle bin'); load(true)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function downloadDoc(d: DocumentItem) {
    try { await downloadByLink(d.id) }
    catch (e) { toast(errorMessage(e)) }
  }
  async function copyDoc(d: DocumentItem) {
    try { await api(`/api/documents/${d.id}/copy`, { method: 'POST', body: {} }); toast(`Copy of “${d.title}” made`); load(true) }
    catch (e) { toast(errorMessage(e)) }
  }
  async function renameDoc(d: DocumentItem, title: string) {
    try { await api(`/api/documents/${d.id}`, { method: 'PUT', body: { title } }); setRenamingDoc(null); load(true) }
    catch (e) { toast(errorMessage(e)) }
  }
  async function moveFolder(f: DocFolder, target: number | null) {
    try { await api(`/api/documents/folders/${f.id}`, { method: 'PUT', body: { parent_id: target } }); setMovingFolder(null); toast('Folder moved'); load(true) }
    catch (e) { toast(errorMessage(e)) }
  }
  async function downloadAll() {
    try {
      await downloadZipByLink({ folder_id: 0 })
      toast('Downloading all your files as one zip')
    } catch (e) { toast(errorMessage(e)) }
  }
  async function downloadFolder(f: DocFolder) {
    try {
      await downloadZipByLink({ folder_id: f.id })
      toast(`Downloading “${f.name}” as a zip`)
    } catch (e) { toast(errorMessage(e)) }
  }

  /** The right-click menu (and the ⋯ menu) for a file — Drive's set. */
  const docMenuItems = (d: DocumentItem): MenuItem[] => [
    { label: 'Open', icon: ActIc.eye, onClick: () => setView(d), hint: 'Enter' },
    { label: 'Download', icon: ActIc.upload, onClick: () => downloadDoc(d) },
    'sep',
    canEdit && { label: 'Rename', icon: ActIc.rename, onClick: () => setRenamingDoc(d), hint: 'F2' },
    canEdit && { label: 'Make a copy', icon: ActIc.copy, onClick: () => copyDoc(d) },
    canEdit && { label: 'Move to…', icon: ActIc.move, onClick: () => setMoving(d) },
    { label: d.is_favourite ? 'Remove from Starred' : 'Add to Starred', icon: <span style={{ fontSize: 15 }}>{d.is_favourite ? '☆' : '★'}</span>, onClick: () => toggleFav(d) },
    'sep',
    { label: 'File details', icon: ActIc.tag, onClick: () => setDetails(d) },
    canEdit && 'sep',
    canEdit && { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: () => remove(d), hint: 'Del' },
  ]
  const folderMenuItems = (f: DocFolder): MenuItem[] => [
    { label: 'Open', icon: ActIc.folder, onClick: () => { setStarred(false); setFolderId(f.id) } },
    { label: 'Download as zip', icon: ActIc.upload, onClick: () => downloadFolder(f) },
    canEdit && 'sep',
    canEdit && { label: 'Rename', icon: ActIc.rename, onClick: () => setRenaming(f) },
    canEdit && { label: 'Move to…', icon: ActIc.move, onClick: () => setMovingFolder(f) },
    canEdit && { label: f.is_favourite ? 'Remove from Starred' : 'Add to Starred', icon: f.is_favourite ? ActIc.unstar : ActIc.starLine, onClick: () => toggleFolderFav(f) },
    canEdit && 'sep',
    canEdit && { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: () => trashFolder(f) },
  ]
  async function toggleFolderFav(f: DocFolder) {
    try {
      const r = await api<{ is_favourite: number }>(`/api/documents/folders/${f.id}/favourite`, { method: 'POST' })
      toast(r.is_favourite ? `“${f.name}” added to Starred` : `“${f.name}” removed from Starred`)
      load(true)
    } catch (e) { toast(e instanceof Error ? e.message : 'Could not star this folder') }
  }
  const openMenu = (e: React.MouseEvent, items: MenuItem[]) => { e.preventDefault(); setMenu({ x: e.clientX, y: e.clientY, items }) }

  async function remove(d: DocumentItem) {
    await api(`/api/documents/${d.id}`, { method: 'DELETE' })
    setView(null); toast('Moved to recycle bin'); load(true)
  }
  async function toggleFav(d: DocumentItem) {
    const r = await api<{ is_favourite: number }>(`/api/documents/${d.id}/favourite`, { method: 'POST' })
    setView((v) => v && v.id === d.id ? { ...v, is_favourite: r.is_favourite } : v)
    load(true)
  }

  const items = data?.items ?? []

  /** Shift-click selects every file between the last one picked and this one. */
  function pickWith(d: DocumentItem, shift: boolean) {
    const idx = items.findIndex((x) => x.id === d.id)
    if (shift && lastPick.current != null && lastPick.current !== idx) {
      const [a, b] = lastPick.current < idx ? [lastPick.current, idx] : [idx, lastPick.current]
      setSel((old) => { const n = new Set(old); items.slice(a, b + 1).forEach((x) => n.add(x.id)); return n })
    } else toggleSel(d.id)
    lastPick.current = idx
  }

  // Drive's keyboard: Ctrl/Cmd+A select all, Delete to the bin, Enter open,
  // F2 rename, Esc clear. Ignored while typing in a box or a form is open.
  const itemsRef = useRef(items); itemsRef.current = items
  const selRef = useRef(sel); selRef.current = sel
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement
      if (t.closest('input, textarea, select, [contenteditable="true"], .sheet, .scrim')) return
      const list = itemsRef.current, chosen = selRef.current
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
        e.preventDefault(); setSel(new Set(list.map((x) => x.id)))
      } else if ((e.key === 'Delete' || e.key === 'Backspace') && chosen.size && canEdit) {
        e.preventDefault()
        if (window.confirm(`Move ${chosen.size} file${chosen.size === 1 ? '' : 's'} to the recycle bin?`)) bulk('trash', 'moved to the recycle bin')
      } else if (e.key === 'Escape' && chosen.size) {
        clearSel()
      } else if (chosen.size === 1) {
        const d = list.find((x) => chosen.has(x.id))
        if (!d) return
        if (e.key === 'Enter') { e.preventDefault(); setView(d) }
        else if (e.key === 'F2' && canEdit) { e.preventDefault(); setRenamingDoc(d) }
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [canEdit]) // eslint-disable-line react-hooks/exhaustive-deps
  // The Recent view answers without counts; keep the last real ones so the
  // chips do not flash to zero while it is open.
  const lastCounts = useRef<Record<string, number>>({})
  if (data?.counts && Object.keys(data.counts).length) lastCounts.current = data.counts
  const counts = lastCounts.current
  const allCount = Object.values(counts).reduce((a, b) => a + (b || 0), 0)
  // Page actions, the Drive way: one "+ New" menu for everything that adds
  // something, and the recycle bin as a named button beside it.
  const headerRight = (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      {/* Every file, every folder, as one zip streamed while it is built, so
          its size is limited only by the disk it is saved to. */}
      <Dropdown tone="var(--poso-600)" className="new-menu"
        trigger={(open, toggle) => (
          <button className="fb-btn" onClick={toggle} aria-expanded={open}>{ActIc.upload} Download all</button>
        )}>
        {(close) => <>
          <button className="dd-item mm-item" onClick={() => { close(); void downloadAll() }}><span className="mm-row">{ActIc.upload}<span>Download all as zip</span></span><small>Every file and folder, real names kept</small></button>
          <div role="separator" style={{ height: 1, background: 'var(--line, #e2e8f0)', margin: '4px 0' }} />
          <WhereOnComputer />
        </>}
      </Dropdown>
      <button className="fb-btn" onClick={() => setTrashOpen(true)}>
        {ActIc.bin} Bin
        {!!data?.trashed && <span className="cnt-pill">{data.trashed > 99 ? '99+' : data.trashed}</span>}
      </button>
      {canEdit && (
        <Dropdown tone="var(--poso-600)" className="new-menu"
          trigger={(open, toggle) => (
            <button className="fb-new" onClick={toggle} aria-expanded={open}>
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>
              New
              <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
            </button>
          )}>
          {(close) => <>
            <button className="dd-item mm-item" onClick={() => { close(); fileRef.current?.click() }}><span className="mm-row">{ActIc.upload}<span>File upload</span></span><small>One or many files</small></button>
            {/* Not on iPhone or iPad, as on the Media page: the folder picker
                there copies every file before the page sees any of them, and a
                big folder takes the browser down with it. File upload is the
                way in on those. */}
            {!isIOS() && <button className="dd-item mm-item" onClick={() => { close(); void chooseFolder() }}><span className="mm-row">{ActIc.folder}<span>Folder upload</span></span><small>A whole folder, sub-folders kept</small></button>}
            <button className="dd-item mm-item" onClick={() => { close(); setScanning(true) }}><span className="mm-row">{ActIc.scan}<span>Scan a document</span></span><small>With the camera</small></button>
            <button className="dd-item mm-item" onClick={() => { close(); setNewFolder(true) }}><span className="mm-row">{ActIc.folder}<span>New folder</span></span><small>Inside the folder you are in</small></button>
          </>}
        </Dropdown>
      )}
    </div>
  )

  if (scanning) return (
    <CatsCtx.Provider value={cats}>
      <ScanFlow cats={cats} onClose={() => setScanning(false)}
        onSaved={(d) => { setScanning(false); load(true); setView(d) }} />
    </CatsCtx.Provider>
  )

  if (trashOpen) return (
    <CatsCtx.Provider value={cats}>
      <DocTrash canEdit={canEdit} onBack={() => { setTrashOpen(false); load(true) }} />
    </CatsCtx.Provider>
  )

  return (
   <CatsCtx.Provider value={cats}>
    <div className="screen mod-screen docs-screen" style={{ '--mod': 'var(--c-documents)' } as React.CSSProperties}
      onDragOver={(e) => { if (canEdit && e.dataTransfer.types.includes('Files')) { e.preventDefault(); setDragFiles(true) } }}
      onDragLeave={(e) => { if (!(e.currentTarget as Node).contains(e.relatedTarget as Node)) setDragFiles(false) }}
      onDrop={(e) => {
        if (!e.dataTransfer.types.includes('Files')) return
        e.preventDefault(); setDragFiles(false)
        if (!canEdit) return
        // A dropped folder is walked and keeps its sub-folders, as the
        // folder picker does; plain files go in as before.
        filesFromDrop(e.dataTransfer).then(({ items, hasFolder }) => runUpload(items, hasFolder))
          .catch((err) => toast(`Those files could not be read: ${errorMessage(err)}`))
      }}>
      {/* The Files banner: name and size on the left, one big search in the
          middle, the bin and "+ New" on the right. */}
      <section className="files-band">
        {canBack && <button className="fb-back" onClick={back} aria-label="Back">‹</button>}
        <div className="fb-title">
          <span className="fb-ic"><IcDoc /></span>
          <div><h1>Files</h1><span>{data ? `${data.total} file${data.total === 1 ? '' : 's'} · encrypted` : 'Loading…'}</span></div>
        </div>
        <label className="fb-search">
          <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
          <input placeholder="Search your files and folders" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search files" />
          {q && <button className="fb-clear" onClick={() => setQ('')} aria-label="Clear search">✕</button>}
        </label>
        {headerRight}
      </section>
      <input ref={fileRef} type="file" accept="*/*" multiple hidden
        onChange={(e) => { pickFile(e.target.files); e.currentTarget.value = '' }} />
      <input ref={folderRef} type="file" hidden multiple
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
        onChange={(e) => { const f = e.target.files; if (f) runUpload([...f].map((x) => pendingOf(x)), true); e.currentTarget.value = '' }} />

      {sel.size > 0 && (
        <div className="selbar">
          <button className="selbar-x" onClick={clearSel} aria-label="Clear selection" title="Clear selection">{ActIc.close}</button>
          <span className="selbar-n">{sel.size} selected</span>
          {sel.size < items.length && <button className="selbar-all" onClick={() => setSel(new Set(items.map((x) => x.id)))}>Select all {items.length}</button>}
          <span className="selbar-sep" />
          <SelAct icon={ActIc.download} label="Download" onClick={exportSelected} />
          {canEdit && <SelAct icon={ActIc.move} label="Move" onClick={() => setBulkMove(true)} />}
          <SelAct icon={ActIc.star} label="Star" onClick={() => bulk('star', 'starred')} />
          <SelAct icon={ActIc.unstar} label="Unstar" onClick={() => bulk('unstar', 'unstarred')} />
          {canEdit && <SelAct icon={ActIc.trash} label="Delete" danger onClick={() => bulk('trash', 'moved to the recycle bin')} />}
        </div>
      )}

      {/* Category chips with counts on the left, the finer filters and the
          list/grid switch on the right. */}
      <div className="fb-chips">
        <div className="fb-chip-row" role="tablist" aria-label="Category">
          <button role="tab" aria-selected={!cat && !recent} className={`fb-chip${!cat && !recent ? ' on' : ''}`} style={{ '--cc': '#0f172a' } as React.CSSProperties}
            onClick={() => { setCat(''); setRecent(false); setStarred(false) }}>All<em>{allCount}</em></button>
          <button role="tab" aria-selected={recent} className={`fb-chip${recent ? ' on' : ''}`} style={{ '--cc': '#0284c7' } as React.CSSProperties}
            onClick={() => { setRecent(true); setStarred(false); setCat('') }}>Recent</button>
          <button role="tab" aria-selected={starred} className={`fb-chip${starred ? ' on' : ''}`} style={{ '--cc': '#d97706' } as React.CSSProperties}
            onClick={() => { setStarred(!starred); setRecent(false); setCat('') }}>★ Starred</button>
          {cats.map((c, i) => ({ c, i, n: counts[c.key] || 0 }))
            .filter(({ c, n }) => n > 0 || cat === c.key)
            .map(({ c, i, n }) => (
              <button key={c.key} role="tab" aria-selected={cat === c.key}
                className={`fb-chip${cat === c.key ? ' on' : ''}`}
                style={{ '--cc': CHIP_TONES[i % CHIP_TONES.length] } as React.CSSProperties}
                onClick={() => { setCat(cat === c.key ? '' : c.key); setRecent(false) }}>
                {c.label}<em>{n}</em>
              </button>
            ))}
          {/* Categories with nothing in them yet wait under "More", so the row
              shows what you actually have. */}
          {cats.some((c) => !(counts[c.key] || 0) && cat !== c.key) && (
            <Dropdown tone="#64748b" align="left" label="More">
              {(close) => <>{cats.map((c, i) => ({ c, i, n: counts[c.key] || 0 }))
                .filter(({ c, n }) => !n && cat !== c.key)
                .map(({ c, i }) => (
                  <button key={c.key} className="dd-item row" onClick={() => { setCat(c.key); setRecent(false); close() }}>
                    <span className="mm-row"><i className="fb-dot" style={{ background: CHIP_TONES[i % CHIP_TONES.length] }} />{c.label}</span><em>0</em>
                  </button>
                ))}</>}
            </Dropdown>
          )}
        </div>
        <div className="doc-tools">
          {/* Type, order and dates live in one panel: they are used far less
              than the category chips, so they do not each need a button. */}
          <Dropdown tone="#7c3aed" className="fb-filters" active={!!(ftype || sort || since || until)}
            label={`Filters${[ftype, sort, since || until].filter(Boolean).length ? ` · ${[ftype, sort, since || until].filter(Boolean).length}` : ''}`}
            icon={<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round" aria-hidden="true"><path d="M4 5h16l-6 8v6l-4-2v-4z" /></svg>}>
            {(close) => (
              <div className="fb-fpanel">
                <div className="fb-fsec">
                  <b>File type</b>
                  <div className="fb-fchips">
                    <button className={`chip${!ftype ? ' on' : ''}`} onClick={() => setFtype('')}>Any</button>
                    {FILE_TYPES.map((t) => (
                      <button key={t.key} className={`chip${ftype === t.key ? ' on' : ''}`} onClick={() => setFtype(t.key)}>{t.label}</button>
                    ))}
                  </div>
                </div>
                <div className="fb-fsec">
                  <b>Order</b>
                  <div className="fb-fchips">
                    {SORTS.map((o) => (
                      <button key={o.key} className={`chip${sort === o.key ? ' on' : ''}`} onClick={() => setSort(o.key)}>{o.label}</button>
                    ))}
                  </div>
                </div>
                <div className="fb-fsec">
                  <b>Date added</b>
                  <div className="fb-fdates">
                    <label>From<DateField className="dp-small" value={since} onChange={(v) => setSince(v)} /></label>
                    <label>To<DateField className="dp-small" value={until} onChange={(v) => setUntil(v)} /></label>
                  </div>
                </div>
                <div className="fb-facts">
                  <button className="dd-item" onClick={() => { setFtype(''); setSort(''); setSince(''); setUntil('') }}>Reset</button>
                  <button className="btn sm" onClick={close}>Done</button>
                </div>
              </div>
            )}
          </Dropdown>
          {(ftype || since || until || sort) && (
            <button className="doc-tool" onClick={() => { setFtype(''); setSince(''); setUntil(''); setSort('') }}>Clear</button>
          )}
          <div className="fb-view" role="group" aria-label="View">
            <button className={layout === 'list' ? 'on' : ''} onClick={() => setLayoutSaved('list')} aria-label="List view" title="List">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01" /></svg>
            </button>
            <button className={layout === 'grid' ? 'on' : ''} onClick={() => setLayoutSaved('grid')} aria-label="Grid view" title="Grid">
              <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z" /></svg>
            </button>
          </div>
        </div>
      </div>

      {(filtered || crumbPath.length > 0) && (
        // A Back button people recognise, then the path with every step that
        // can be clicked looking like a link. It used to be grey text only, so
        // nobody could tell "My files" and the parent folders were a way back.
        <nav className="fb-nav" aria-label="Where you are">
          <button type="button" className="fb-up" onClick={goBack}
            title={filtered ? 'Back to all files' : `Back to ${crumbPath.length > 1 ? crumbPath[crumbPath.length - 2].name : 'My files'}`}>
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M15 18l-6-6 6-6" /></svg>
            Back
          </button>
          <ol className="fb-path">
            <li>
              <button type="button" className="fb-link" onClick={goHome}>
                <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 11l9-7 9 7v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" /></svg>
                My files
              </button>
            </li>
            {filtered
              ? <li><span className="fb-sep" aria-hidden="true">›</span><span className="fb-here" aria-current="page">{q ? `Results for “${q}”` : recent ? 'Recent' : starred ? 'Starred' : (cats.find((c) => c.key === cat)?.label || 'Files')}</span></li>
              : crumbPath.map((c, i, all) => (
                  <li key={c.id}>
                    <span className="fb-sep" aria-hidden="true">›</span>
                    {i === all.length - 1
                      ? <span className="fb-here" aria-current="page">{c.name}</span>
                      : <button type="button" className="fb-link" onClick={() => setFolderId(c.id)}>{c.name}</button>}
                  </li>
                ))}
          </ol>
        </nav>
      )}

      <PullToRefresh onRefresh={() => load(true)}>
        {!data ? <Spinner />
          : items.length === 0 && !(data.folders || []).length
            ? <Empty icon="🗂️" title={q || cat ? 'No matches' : 'Nothing here yet'}
                hint={canEdit && !q && !cat
                  ? 'Add a document, or make a folder to put things in'
                  : undefined} />
            : <>
                {!!(data.folders || []).length && (
                  <div className="doc-sec"><span>Folders</span></div>
                )}
                {/* Folders, as Google Drive draws them: big folder icons in
                    Grid, rows above the files in List. Each folder keeps one
                    colour (from its id, so it does not change as others are
                    added), and a star marks the starred ones. */}
                {!!(data.folders || []).length && (
                  <div className={layout === 'list' ? 'fd-list' : 'fd-grid'}>
                    {(data.folders || []).map((f) => (
                      <div key={f.id}
                        className={`fd${dropTarget === f.id ? ' drop-on' : ''}`}
                        style={{ '--fc': FOLDER_TONES[f.id % FOLDER_TONES.length] } as React.CSSProperties}
                        onContextMenu={(e) => openMenu(e, folderMenuItems(f))}
                        onDragOver={(e) => { e.preventDefault(); setDropTarget(f.id) }}
                        onDragLeave={() => setDropTarget((t) => (t === f.id ? null : t))}
                        onDrop={(e) => {
                          e.preventDefault()
                          const id = Number(e.dataTransfer.getData('text/document-id'))
                          if (id) dropOnto(id, f.id)
                        }}>
                        <button className="fd-hit" onClick={() => { setStarred(false); setFolderId(f.id) }} title={f.name}>
                          <span className="fd-ic"><FolderGlyph />
                            {!!f.is_favourite && <span className="fd-star" aria-label="Starred">{ActIc.star}</span>}
                          </span>
                          <span className="fd-name">{f.name}</span>
                          <span className="fd-sub">{folderSub(f)}</span>
                          <span className="fd-col">{f.updated_at ? shortDate(f.updated_at) : '—'}</span>
                          <span className="fd-col">{f.documents + f.folders ? `${f.documents + f.folders} item${f.documents + f.folders === 1 ? '' : 's'}` : 'Empty'}</span>
                        </button>
                        <span className="fd-more">
                          <MoreMenu label={`Actions for ${f.name}`} items={[
                            { label: 'Open', icon: ActIc.folder, onClick: () => { setStarred(false); setFolderId(f.id) } },
                            { label: 'Download as zip', icon: ActIc.upload, onClick: () => downloadFolder(f) },
                            canEdit && { label: f.is_favourite ? 'Remove from Starred' : 'Add to Starred', icon: f.is_favourite ? ActIc.unstar : ActIc.starLine, onClick: () => toggleFolderFav(f) },
                            canEdit && { label: 'Rename', icon: ActIc.rename, onClick: () => setRenaming(f) },
                            canEdit && { label: 'Move to…', icon: ActIc.move, onClick: () => setMovingFolder(f) },
                            canEdit && { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: () => trashFolder(f) },
                          ]} />
                        </span>
                      </div>
                    ))}
                  </div>
                )}
                {items.length > 0 && (
                  <div className="doc-sec"><span>Files</span></div>
                )}
                {layout === 'list' && items.length > 0 && (
                  <div className="doc-listhead">
                    <span />
                    <button className={`lh-sort${sort === 'name' ? ' on' : ''}`} onClick={() => setSort(sort === 'name' ? '' : 'name')}>Name{sort === 'name' ? ' ↑' : ''}</button>
                    <button className={`lh-sort${sort === '' || sort === 'oldest' ? ' on' : ''}`} onClick={() => setSort(sort === 'oldest' ? '' : 'oldest')}>Modified {sort === 'oldest' ? '↑' : sort === '' ? '↓' : ''}</button>
                    <button className={`lh-sort${sort === 'largest' || sort === 'smallest' ? ' on' : ''}`} onClick={() => setSort(sort === 'largest' ? 'smallest' : 'largest')}>Size {sort === 'largest' ? '↓' : sort === 'smallest' ? '↑' : ''}</button>
                  </div>
                )}
                <div className={`doc-grid${layout === 'list' ? ' as-list' : ''}`}>
                  {items.map((d) => (
                    <DocCard key={d.id} d={d}
                      selected={sel.has(d.id)}
                      selecting={sel.size > 0}
                      onToggle={(shift) => pickWith(d, !!shift)}
                      menu={docMenuItems(d)}
                      onContext={(e) => openMenu(e, docMenuItems(d))}
                      draggable={canEdit}
                      onOpen={() => setView(d)}
                      onMove={canEdit ? () => setMoving(d) : undefined}
                      onTrash={canEdit ? () => remove(d) : undefined} />
                  ))}
                </div>
              </>}
      </PullToRefresh>

      {newFolder && (
        <NameFolderSheet onClose={() => setNewFolder(false)} onSave={createFolder}
          where={`In ${['My files', ...(data?.path || []).map((c) => c.name)].join(' › ')}`} />
      )}
      {menu && <ContextMenu x={menu.x} y={menu.y} items={menu.items} onClose={() => setMenu(null)} />}
      {details && (
        <DetailsPanel d={details} catLabel={catMeta(cats, details.category).label}
          location={['My files', ...(data?.path || []).map((c) => c.name)].join(' › ')}
          onClose={() => setDetails(null)} onOpen={() => setView(details)} onDownload={() => downloadDoc(details)} />
      )}
      {dragFiles && <DropOverlay where={hereName()} />}
      {/* The upload itself is shown by UploadDock on every screen. This is only
          the folder being read before it joins the queue; it sits above the
          dock when another upload is already running. */}
      {readingCount !== null && (
        <div className="drv-up" role="status" style={live ? { bottom: 230 } : undefined}>
          <div className="drv-up-h"><strong>Reading folder… {readingCount.toLocaleString()} files</strong></div>
          {waiting > 0 && <small>{waiting} upload{waiting === 1 ? '' : 's'} waiting</small>}
        </div>
      )}
      {renamingDoc && (
        <NameFolderSheet title="Rename file" kind="file" initial={renamingDoc.title} action="Rename"
          onClose={() => setRenamingDoc(null)} onSave={(name) => renameDoc(renamingDoc, name)} />
      )}
      {movingFolder && (
        <MoveSheet what={`“${movingFolder.name}”`} onClose={() => setMovingFolder(null)}
          onPick={(target) => moveFolder(movingFolder, target)} />
      )}
      {moving && (
        <MoveSheet what={`“${moving.title}”`} onClose={() => setMoving(null)}
          onPick={(target) => moveTo(moving, target)} />
      )}
      {bulkMove && (
        <MoveSheet what={`${sel.size} document${sel.size === 1 ? '' : 's'}`}
          onClose={() => setBulkMove(false)} onPick={moveMany} />
      )}
      {renaming && (
        <NameFolderSheet title="Rename folder" initial={renaming.name} action="Rename"
          onClose={() => setRenaming(null)}
          onSave={(name) => renameFolder(renaming, name)} />
      )}

      {addFile && <AddDoc file={addFile} folderId={uploadTarget()} onClose={() => setAddFile(null)}
        onSaved={() => { setAddFile(null); load(true) }} />}
      {view && <DocViewer d={view} canEdit={canEdit} onClose={() => setView(null)}
        onFav={() => toggleFav(view)} onDelete={() => remove(view)}
        onEdit={() => { setEdit(view); }} onChanged={() => load(true)} />}
      {edit && <EditDoc d={edit} onClose={() => setEdit(null)}
        onSaved={(u) => { setEdit(null); setView(u); load(true) }} />}
    </div>
   </CatsCtx.Provider>
  )
}

/* ---------- Recycle bin ---------- */

function DocTrash({ onBack, canEdit }: { onBack: () => void; canEdit: boolean }) {
  const toast = useToast()
  const cats = useCats()
  const [items, setItems] = useState<DocumentItem[] | null>(null)

  const load = useCallback(() => {
    api<{ items: DocumentItem[] }>('/api/documents/trash')
      .then((d) => setItems(d.items)).catch(() => setItems([]))
  }, [])
  useEffect(() => { load() }, [load])
  const drop = (id: number) => setItems((x) => x?.filter((i) => i.id !== id) ?? null)

  return (
    <BinView title="Recycle bin" noun="file" tone="#475569" layout="list" canEdit={canEdit} onBack={onBack}
      items={items && items.map((d) => ({
        id: d.id, title: d.title,
        sub: catMeta(cats, d.category).label,
        deleted: d.trashed_fmt || undefined,
        size: fileSize(d.size_bytes),
        thumb: d.thumb_url ? <AuthImg src={d.thumb_url} className="bin-img" /> : <span className="bin-fileic">{docIcon(d)}</span>,
      }))}
      onRestore={async (id) => { await api(`/api/documents/${id}/restore`, { method: 'POST' }); drop(id); toast('Restored') }}
      onDestroy={async (id) => { await api(`/api/documents/${id}/permanent`, { method: 'DELETE' }); drop(id); toast('Deleted forever') }}
      onRestoreAll={async () => {
        const ids = (items || []).map((d) => d.id)
        const r = await api<{ changed: number }>('/api/documents/bulk', { method: 'POST', body: { ids, action: 'restore' } })
        setItems([]); toast(`${r.changed} restored`)
      }}
      onEmpty={async () => {
        try {
          const r = await api<{ deleted: number }>('/api/documents/trash/empty', { method: 'POST' })
          setItems([]); toast(`Deleted ${r.deleted} file${r.deleted === 1 ? '' : 's'} forever`)
        } catch { toast('Could not empty the bin') }
      }} />
  )
}

function ExpiryBadge({ d }: { d: DocumentItem }) {
  if (!d.expiry_date || d.days_until_expiry == null) return null
  const s = d.expiry_status
  const txt = s === 'expired' ? 'Expired'
    : s === 'soon' ? `${d.days_until_expiry}d left`
      : `Valid · ${d.expiry_fmt}`
  return <span className={`doc-exp ${s}`}>{txt}</span>
}

/** "4 Dec 2026", or a dash. */
function shortDate(iso?: string | null): string {
  if (!iso) return '—'
  const t = new Date(iso.length === 10 ? iso + 'T00:00:00' : iso)
  return Number.isNaN(t.getTime()) ? '—'
    : t.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })
}

/** "412 KB", "1.2 MB". */
function fileSize(n?: number | null): string {
  if (!n) return '—'
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`
  if (n < 1024 ** 3) return `${(n / 1024 / 1024).toFixed(n < 10 * 1024 * 1024 ? 1 : 0)} MB`
  if (n < 1024 ** 4) return `${(n / 1024 ** 3).toFixed(n < 10 * 1024 ** 3 ? 2 : 1)} GB`
  return `${(n / 1024 ** 4).toFixed(2)} TB`
}

function DocCard({ d, onOpen, onMove, onTrash, selected, selecting, onToggle, draggable, menu, onContext }: {
  d: DocumentItem; onOpen: () => void; onMove?: () => void; onTrash?: () => void
  selected?: boolean; selecting?: boolean; onToggle?: (shift?: boolean) => void; draggable?: boolean
  /** The full Drive menu, shared by right-click and the ⋯ button. */
  menu?: MenuItem[]; onContext?: (e: React.MouseEvent) => void
}) {
  const meta = catMeta(useCats(), d.category)
  // A div wrapping a button, not a button wrapping everything: the move
  // affordance is itself a button, and nesting one inside another is invalid
  // HTML that browsers resolve by silently un-nesting, which breaks both.
  // Once ANYTHING is selected, a tap selects rather than opens. Mixing the
  // two — tap opens, tap-on-checkbox selects — is how people select four
  // files and then lose the lot by tapping the fifth.
  return (
    <div className={`doc-card${selected ? ' picked' : ''}`}
      draggable={!!draggable}
      onContextMenu={onContext}
      onDragStart={(e) => {
        e.dataTransfer.setData('text/document-id', String(d.id))
        e.dataTransfer.effectAllowed = 'move'
      }}>
      {onToggle && (
        <button className={`doc-pick${selected ? ' on' : ''}`}
          aria-label={selected ? 'Deselect' : 'Select'}
          aria-pressed={!!selected}
          onClick={(e) => { e.stopPropagation(); onToggle(e.shiftKey) }}>
          {selected ? '✓' : ''}
        </button>
      )}
      <button className="doc-hit" onClick={(e) => (onToggle && (selecting || e.ctrlKey || e.metaKey || e.shiftKey) ? onToggle(e.shiftKey) : onOpen())}>
        <div className="doc-thumb">
          {d.thumb_url ? <AuthImg src={d.thumb_url} className="doc-thumb-img" />
            : <div className="doc-fileicon"><span>{docIcon(d)}</span><b>{(d.ext || 'file').toUpperCase()}</b></div>}
          {!!d.is_favourite && <span className="doc-star">★</span>}
          <ExpiryBadge d={d} />
        </div>
        <div className="doc-meta">
          <div className="doc-title">{d.title}</div>
          <div className="doc-sub">{meta.emoji} {meta.label}{d.doc_number ? ` · ${mask(d.doc_number)}` : ''}<span className="doc-sub-exp"><ExpiryBadge d={d} /></span></div>
        </div>
        {/* Only shown in the list layout: Drive's Modified and Size columns. */}
        <span className="doc-col">{shortDate(d.updated_at || d.created_at)}</span>
        <span className="doc-col">{fileSize(d.size_bytes)}</span>
      </button>
      {/* One menu per file instead of loose icons on the thumbnail. */}
      <span className="doc-more">
        <MoreMenu label={`Actions for ${d.title}`} items={menu
          ? menu.filter((m): m is Exclude<MenuItem, 'sep' | false | null | undefined> => !!m && m !== 'sep').map((m) => ({ ...m, hint: undefined }))
          : [
            { label: 'Open', icon: ActIc.copy, onClick: onOpen },
            onMove && { label: 'Move to folder', icon: ActIc.move, onClick: onMove },
            onTrash && { label: 'Move to recycle bin', icon: ActIc.trash, danger: true, onClick: onTrash },
          ]} />
      </span>
    </div>
  )
}


function NameFolderSheet({ onClose, onSave, title = 'New folder', initial = '',
                          action = 'Create', where, kind = 'folder' }: {
  onClose: () => void; onSave: (name: string) => void
  title?: string; initial?: string; action?: string; where?: string
  kind?: 'folder' | 'file'
}) {
  return (
    <NameDialog title={title} cta={action} initial={initial} where={where}
      label={kind === 'folder' ? 'Folder name' : 'File name'}
      placeholder={kind === 'folder' ? 'e.g. Bank statements' : 'Name'}
      icon={kind === 'folder' ? NameIc.folder : NameIc.file}
      iconBg={kind === 'folder' ? '#fef3c7' : '#dcfce7'} iconFg={kind === 'folder' ? '#d97706' : '#16a34a'}
      onSave={onSave} onClose={onClose} />
  )
}


function MoveSheet({ what, onClose, onPick }: {
  /** What is being moved, already worded — one title, or "4 documents". */
  what: string; onClose: () => void; onPick: (folderId: number | null) => void
}) {
  const [folders, setFolders] = useState<DocFolder[] | null>(null)
  useEffect(() => {
    api<{ items: DocFolder[] }>('/api/documents/folders')
      .then((d) => setFolders(d.items)).catch(() => setFolders([]))
  }, [])

  // Indented by depth, so a flat list still reads as a tree. Depth is walked
  // from parent_id rather than stored, and bounded, because a cycle here would
  // otherwise hang the render rather than the request.
  const depthOf = (f: DocFolder, all: DocFolder[]): number => {
    let n = 0
    let cur = f.parent_id
    const seen = new Set<number>()
    while (cur && n < 32 && !seen.has(cur)) {
      seen.add(cur); n++
      cur = all.find((x) => x.id === cur)?.parent_id ?? null
    }
    return n
  }

  return (
    <Sheet title={`Move ${what}`} onClose={onClose}>
      {!folders ? <Spinner /> : (
        <div className="move-list">
          <button className="move-row" onClick={() => onPick(null)}>
            <span className="folder-ic">🗂️</span> Documents (top level)
          </button>
          {folders.map((f) => (
            <button key={f.id} className="move-row"
              style={{ paddingLeft: 12 + depthOf(f, folders) * 18 }}
              onClick={() => onPick(f.id)}>
              <span className="folder-ic">📁</span> {f.name}
            </button>
          ))}
          {!folders.length && (
            <p className="muted">No folders yet. Make one first.</p>
          )}
        </div>
      )}
    </Sheet>
  )
}

/** A text or CSV file shown in place, rather than offered as a download.
 *
 *  The server sends the first part and says whether it cut anything, so a
 *  40MB log does not cross the wire for a glance at the top of it. A CSV
 *  arrives already split into rows: the browser would otherwise need its own
 *  parser for quoting rules Python already has. */
function TextPreview({ d, onEdit }: { d: DocumentItem; onEdit?: () => void }) {
  type P = {
    kind: 'text' | 'csv' | 'doc' | 'sheet' | 'slides'
    text?: string
    rows?: string[][]
    paragraphs?: string[]
    slides?: string[][]
    /** Office files are read as content, never rendered — so the screen has
     *  to say that layout, images and formatting are missing rather than let
     *  somebody conclude the document is broken. */
    text_only?: boolean
    truncated: boolean
    size_bytes: number
  }
  const [p, setP] = useState<P | null>(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    let live = true
    api<P>(`/api/documents/${d.id}/preview`)
      .then((r) => { if (live) setP(r) })
      .catch((e) => { if (live) setErr(errorMessage(e)) })
    return () => { live = false }
  }, [d.id])

  if (err) return <div className="viewer-pdf"><div className="viewer-pdf-s">{err}</div></div>
  if (!p) return <div className="viewer-loading"><span className="spinner" /></div>

  return (
    <div className="txtprev">
      {p.kind === 'doc' && p.paragraphs ? (
        <div className="txtprev-scroll">
          <div className="docprev">
            {p.paragraphs.map((line, i) => (
              line ? <p key={i}>{line}</p> : <div key={i} className="docprev-gap" />
            ))}
          </div>
        </div>
      ) : p.kind === 'slides' && p.slides ? (
        <div className="txtprev-scroll">
          {p.slides.map((lines, i) => (
            <div key={i} className="slideprev">
              <div className="slideprev-n">{i + 1}</div>
              {lines.map((t, j) => (
                // The first line of a slide is its title far more often than
                // not, and weighting it is what makes a deck scannable.
                <div key={j} className={j === 0 ? 'slideprev-t' : 'slideprev-b'}>{t}</div>
              ))}
              {!lines.length && <div className="slideprev-b muted">No text on this slide</div>}
            </div>
          ))}
        </div>
      ) : (p.kind === 'csv' || p.kind === 'sheet') && p.rows ? (
        <div className="txtprev-scroll">
          <table className="csvprev">
            <tbody>
              {p.rows.map((row, i) => (
                <tr key={i} className={i === 0 ? 'head' : undefined}>
                  {/* The first row is treated as a header for LOOKS only —
                      nothing downstream depends on it, because plenty of
                      exports have no header and styling the first data row
                      bold is a much smaller wrong than dropping it. */}
                  {row.map((cell, j) => <td key={j}>{cell}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <pre className="txtprev-scroll txtprev-pre">{p.text}</pre>
      )}
      {(p.truncated || p.text_only || onEdit) && (
        <div className="txtprev-more">
          {p.text_only
            /* Said plainly. A Word file shown as plain paragraphs, with no
               warning, reads as a document that has lost its formatting —
               and somebody would go looking for the version that still had
               it. */
            ? <>Text only — layout, images and formatting are not shown.
                {p.truncated ? ' Only the first part is here. ' : ' '}
                {onEdit
                  ? <button className="linkish" onClick={onEdit}>Edit in Sheets ›</button>
                  : 'Download it to see the document itself.'}</>
            : !p.truncated && onEdit
            ? <button className="linkish" onClick={onEdit}>Edit in Sheets ›</button>
            : <>Showing the start of this file ({formatBytes(p.size_bytes)} in
                total). {onEdit
                  ? <button className="linkish" onClick={onEdit}>Edit in Sheets ›</button>
                  : 'Download it to see the rest.'}</>}
        </div>
      )}
    </div>
  )
}

/** A video or audio file played where it sits.
 *
 *  The media URL needs the bearer token, which a <video src> cannot send — so
 *  the file is fetched once as a blob and played from an object URL. That
 *  means no range requests and no seeking ahead of the download, which is the
 *  honest trade for a household file that is already on the same machine. */
function MediaPreview({ d }: { d: DocumentItem }) {
  const src = useAuthedBlob(d.file_url)
  if (!src) return <div className="viewer-loading"><span className="spinner" /></div>
  return (
    <div className="mediaprev">
      {d.is_video
        ? <video className="mediaprev-v" src={src} controls playsInline preload="metadata" />
        : (
          <div className="mediaprev-a">
            <div className="mediaprev-ic">♪</div>
            <div className="mediaprev-t">{d.title}</div>
            <audio src={src} controls preload="metadata" />
          </div>
        )}
    </div>
  )
}

/* ---------- Viewer ---------- */

function DocViewer({ d, canEdit, onClose, onFav, onDelete, onEdit, onChanged }: {
  d: DocumentItem; canEdit: boolean; onClose: () => void
  onFav: () => void; onDelete: () => void; onEdit: () => void
  /** Applying a read-out value edits the record, so the list behind must refresh. */
  onChanged: () => void
}) {
  useOverlayBack(onClose)
  const toast = useToast()
  const { go } = useNav()
  const full = useAuthedBlob(d.is_image ? d.file_url : null)
  /** Into the spreadsheet editor. The viewer closes first so the back
   *  gesture from the editor lands on the folder, not on a stale viewer. */
  const editSheet = () => { onClose(); go(`sheet:${d.id}`) }
  const [reveal, setReveal] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const [chrome, setChrome] = useState(true)
  const [zoomed, setZoomed] = useState(false)
  const [details, setDetails] = useState(false)
  const [saving, setSaving] = useState(false)
  const [versions, setVersions] = useState(false)
  const [typing, setTyping] = useState(false)
  const meta = catMeta(useCats(), d.category)

  async function copy() {
    setSaving(true)
    try {
      await api(`/api/documents/${d.id}/copy`, { method: 'POST', body: {} })
      toast('Copied'); onChanged()
    } catch (e) { toast(errorMessage(e)) }
    finally { setSaving(false) }
  }

  /** The same share sheet the gallery uses. A document is more likely to be
   *  sent to a person than posted, but that is the sheet's decision to offer
   *  and theirs to make, not ours to guess. */
  async function share() {
    setSaving(true)
    try {
      const how = await shareFile(d.file_url, safeFilename(d.title, d.ext, 'document'),
        { headers: { Authorization: `Bearer ${tokenStore.get()}` }, title: d.title })
      if (how === 'downloaded') toast('Saved to your device — share it from there')
    } catch { toast('Could not share that') }
    finally { setSaving(false) }
  }

  async function openOrDownload(download: boolean) {
    setSaving(true)
    try {
      const r = await fetch(d.file_url, { headers: { Authorization: `Bearer ${tokenStore.get()}` } })
      if (!r.ok) throw new Error()
      const raw = await r.blob()
      // A blob: URL opened in a tab runs as THIS origin. The server only serves
      // images and PDFs inline today, but the tab must not depend on that: any
      // type outside the inert list is re-labelled so an uploaded .html/.svg
      // can never execute here with the signed-in user's token in reach.
      const inert = /^(image\/(jpeg|png|webp|gif|bmp|heic|heif)|application\/pdf|text\/plain|audio\/|video\/)/i
      const blob = download || inert.test(raw.type) ? raw
        : new Blob([raw], { type: 'application/octet-stream' })
      const url = URL.createObjectURL(blob)
      if (download) {
        const a = document.createElement('a')
        a.href = url; a.download = `${d.title}.${d.ext}`
        document.body.appendChild(a); a.click(); a.remove()
        toast('Saved to your device')
      } else {
        window.open(url, '_blank', 'noopener')
      }
      setTimeout(() => URL.revokeObjectURL(url), 60000)
    } catch { toast('Could not open file') }
    finally { setSaving(false) }
  }

  const hasDetails = !!(d.doc_number || d.issue_fmt || d.expiry_fmt || d.notes)
  const showChrome = chrome && !zoomed

  return (
    <div className="viewer">
      <div className="viewer-stage">
        {d.is_video || d.is_audio ? (
          /* Streamed from /file by the browser itself — nothing is read into
             a preview first, because sending a 300MB recording through JSON
             to play it would be absurd. Not autoplayed: a viewer reached by
             paging through a folder must not start making noise. */
          <MediaPreview d={d} />
        ) : d.is_text ? (
          <TextPreview d={d} onEdit={canEdit && d.sheet_editable ? editSheet : undefined} />
        ) : d.is_sheet ? (
          /* A spreadsheet the preview cannot read (.xls, .ods). Said plainly,
             with the way forward, rather than a bare Download card. */
          <div className="viewer-pdf">
            <div className="viewer-pdf-ic">▦</div>
            <div className="viewer-pdf-t">{d.title}</div>
            <div className="viewer-pdf-s">
              {(d.ext || '').toUpperCase()} · this older format cannot be edited here.
              Open it in Excel, save it as .xlsx, and upload that to edit it in SafeNest.
            </div>
            <button className="btn" style={{ marginTop: 14 }} onClick={() => openOrDownload(true)}>Download</button>
          </div>
        ) : !d.is_image ? (
          <div className="viewer-pdf">
            <div className="viewer-pdf-ic">📄</div>
            <div className="viewer-pdf-t">{d.title}</div>
            <div className="viewer-pdf-s">
              {(d.ext || 'file').toUpperCase()}{d.pages > 1 ? ` · ${d.pages} pages` : ''} · {Math.max(1, Math.round(d.size_bytes / 1024))} KB
            </div>
            <button className="btn" style={{ marginTop: 14 }} onClick={() => openOrDownload(false)}>
              {d.is_pdf ? 'Open PDF' : 'Download'}
            </button>
          </div>
        ) : full ? (
          <Zoomable fill src={full} alt={d.title}
            onZoomChange={setZoomed} onSingleTap={() => setChrome((c) => !c)} />
        ) : (
          <div className="viewer-loading"><span className="spinner" /></div>
        )}
      </div>

      <div className={`viewer-top${showChrome ? '' : ' hidden'}`}>
        <button className="viewer-btn" onClick={onClose} aria-label="Close" title="Close">{ActIc.close}</button>
        <div className="viewer-title">
          <div className="vt-main">{d.title}</div>
          <div className="vt-sub">{meta.emoji} {meta.label}</div>
        </div>
        {canEdit && d.sheet_editable && (
          <button className="viewer-btn sheet-edit" onClick={editSheet} title="Edit in Sheets">{ActIc.edit} Edit</button>
        )}
        <button className={`viewer-btn${d.is_favourite ? ' on' : ''}`} onClick={onFav} aria-label={d.is_favourite ? 'Remove star' : 'Star'} title={d.is_favourite ? 'Remove star' : 'Star'}>{d.is_favourite ? ActIc.star : ActIc.starLine}</button>
        <button className="viewer-btn" onClick={() => openOrDownload(true)} disabled={saving} aria-label="Download" title="Download">
          {saving ? '…' : ActIc.download}
        </button>
        <button className="viewer-btn" onClick={share} disabled={saving} aria-label="Share" title="Share">{ActIc.share}</button>
        {canEdit && <button className="viewer-btn" onClick={() => setVersions(true)} aria-label="Versions" title="Versions">{ActIc.history}</button>}
        {canEdit && <button className="viewer-btn" onClick={() => setTyping(true)} aria-label="What kind of document" title="What kind of document">{ActIc.tag}</button>}
        {canEdit && <button className="viewer-btn" onClick={copy} disabled={saving} aria-label="Make a copy" title="Make a copy">{ActIc.copy}</button>}
        {canEdit && <button className="viewer-btn" onClick={onEdit} aria-label="Edit details" title="Edit details">{ActIc.edit}</button>}
        {canEdit && <button className="viewer-btn danger" onClick={() => setConfirm(true)} aria-label="Move to recycle bin" title="Move to recycle bin">{ActIc.trash}</button>}
      </div>

      <div className={`viewer-bottom col${showChrome ? '' : ' hidden'}`}>
        <div className="vdoc-summary">
          {d.expiry_fmt && <ExpiryBadge d={d} />}
          <button className="vdoc-toggle" onClick={() => setDetails((v) => !v)}>
            {details ? 'Hide details' : 'Details'} <span className={details ? 'up' : ''}>⌃</span>
          </button>
        </div>

        {details && hasDetails && (
          <div className="vdoc-details">
            {d.doc_number && (
              <div className="vdoc-row">
                <span className="k">Number</span>
                <span className="v mono">{reveal ? d.doc_number : mask(d.doc_number)}</span>
                <button className="vdoc-reveal" onClick={() => setReveal((r) => !r)}>{reveal ? 'Hide' : 'Show'}</button>
              </div>
            )}
            {d.issue_fmt && <div className="vdoc-row"><span className="k">Issued</span><span className="v">{d.issue_fmt}</span></div>}
            {d.expiry_fmt && <div className="vdoc-row"><span className="k">Expires</span><span className="v">{d.expiry_fmt}</span></div>}
            {d.notes && <div className="vdoc-notes">{d.notes}</div>}
          </div>
        )}

        {details && <DocText id={d.id} onApplied={onChanged} />}
      </div>

      {versions && <VersionsSheet doc={d} onClose={() => setVersions(false)}
        onChanged={onChanged} />}
      {typing && <KindSheet doc={d} onClose={() => setTyping(false)}
        onChanged={onChanged} />}

      {confirm && (
        <Sheet title="Move to recycle bin?" onClose={() => setConfirm(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 16 }}>
            <b>{d.title}</b> goes to the recycle bin. You can restore it from there, or delete
            it permanently once it’s in the bin.
          </p>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn ghost block" onClick={() => setConfirm(false)}>Cancel</button>
            <button className="btn danger block" onClick={onDelete}>Move to bin</button>
          </div>
        </Sheet>
      )}
    </div>
  )
}

/* ---------- Add / Edit ---------- */

export function VersionsSheet({ doc, onClose, onChanged }: {
  doc: DocumentItem; onClose: () => void; onChanged: () => void
}) {
  const toast = useToast()
  type V = { id: number; version: number; orig_name: string | null; ext: string | null
             size_bytes: number; note: string | null; created_at: string | null }
  const [items, setItems] = useState<V[] | null>(null)
  const [busy, setBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement>(null)

  const load = useCallback(() => {
    api<{ items: V[] }>(`/api/documents/${doc.id}/versions`)
      .then((r) => setItems(r.items || [])).catch(() => setItems([]))
  }, [doc.id])
  useEffect(() => { load() }, [load])

  async function replace(f: File) {
    setBusy(true)
    try {
      const fd = new FormData()
      fd.append('file', f)
      fd.append('note', f.name)
      const r = await fetch(`/api/documents/${doc.id}/replace`, {
        method: 'POST', body: fd,
        headers: { Authorization: `Bearer ${tokenStore.get()}` },
      })
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || 'Failed')
      load(); onChanged(); toast('Replaced \u2014 the old file is kept as a version')
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  /** Look at an old copy WITHOUT making it current.
   *
   *  The usual reason for opening this sheet is working out which version you
   *  want — and a Restore you have to perform first, to find out, is a Restore
   *  somebody then has to undo. */
  async function download(v: V) {
    setBusy(true)
    try { await downloadByLink(doc.id, v.version) }
    catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  async function restore(v: number) {
    setBusy(true)
    try {
      await api(`/api/documents/${doc.id}/versions/${v}/restore`, { method: 'POST', body: {} })
      load(); onChanged(); toast(`Version ${v} is now the current file`)
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  return (
    <Sheet title="Versions" onClose={onClose}>
      <p className="muted">
        Replacing a file keeps the old one, so nothing is lost by uploading the
        wrong scan. The last ten are kept.
      </p>
      <input ref={fileRef} type="file" className="file-offscreen"
        onChange={(e) => {
          const f = e.target.files?.[0]
          e.currentTarget.value = ''
          if (f) replace(f)
        }} />
      <button className="btn block" disabled={busy}
        onClick={() => fileRef.current?.click()}>
        {busy ? 'Working\u2026' : 'Replace with a new file'}
      </button>

      {!items ? <Spinner /> : !items.length ? (
        <p className="muted" style={{ marginTop: 12 }}>No earlier versions yet.</p>
      ) : (
        <div className="ver-list">
          {items.map((v) => (
            <div key={v.id} className="ver-row">
              <div className="ver-main">
                <div className="ver-name">Version {v.version}</div>
                <div className="ver-sub">
                  {v.note || v.orig_name || ''}
                  {v.size_bytes ? ` \u00b7 ${formatBytes(v.size_bytes)}` : ''}
                  {v.created_at ? ` \u00b7 ${fmtDate(v.created_at)}` : ''}
                </div>
              </div>
              <button className="btn ghost sm" disabled={busy}
                title="Download this version without restoring it"
                onClick={() => download(v)}>↓</button>
              <button className="btn sm" disabled={busy}
                onClick={() => restore(v.version)}>Restore</button>
            </div>
          ))}
        </div>
      )}
    </Sheet>
  )
}


function KindSheet({ doc, onClose, onChanged }: {
  doc: DocumentItem; onClose: () => void; onChanged: () => void
}) {
  const toast = useToast()
  const [kinds, setKinds] = useState<string[] | null>(null)
  useEffect(() => {
    api<{ items: string[] }>('/api/documents/kinds')
      .then((d) => setKinds(d.items || [])).catch(() => setKinds([]))
  }, [])

  async function set(kind: string | null) {
    try {
      await api(`/api/documents/${doc.id}/kind`, { method: 'POST', body: { kind } })
      onChanged(); onClose()
      toast(kind ? `Filed as ${kind.replace(/_/g, ' ')}` : 'Type cleared')
    } catch (e) { toast(errorMessage(e)) }
  }

  return (
    <Sheet title="What kind of document is this?" onClose={onClose}>
      <p className="muted">
        {doc.kind
          ? `Read as ${String(doc.kind).replace(/_/g, ' ')}${
              doc.kind_source === 'user' ? ', by you' : ' automatically'}.`
          : 'Not recognised automatically.'}
      </p>
      {!kinds ? <Spinner /> : (
        <div className="kind-grid">
          {kinds.map((k) => (
            <button key={k} className={`chip${doc.kind === k ? ' on' : ''}`}
              onClick={() => set(k)}>{k.replace(/_/g, ' ')}</button>
          ))}
        </div>
      )}
      <button className="btn ghost block" onClick={() => set(null)}
        style={{ marginTop: 12 }}>None of these</button>
    </Sheet>
  )
}


function CatPicker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const cats = useCats()
  return (
    <div className="doc-catpick">
      {cats.map((c) => (
        <button key={c.key} type="button" className={`doc-catopt${value === c.key ? ' on' : ''}`} onClick={() => onChange(c.key)}>
          <span>{c.emoji}</span>{c.label}
        </button>
      ))}
    </div>
  )
}

function fmtBytes(n: number) {
  return n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(1)} GB`
    : n >= 1024 ** 2 ? `${Math.round(n / 1024 ** 2)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

function AddDoc({ file, folderId, onClose, onSaved }: { file: File; folderId: number; onClose: () => void; onSaved: () => void }) {
  const toast = useToast()
  const [sent, setSent] = useState(0)
  const [note, setNote] = useState<string | null>(null)
  const abort = useRef<AbortController | null>(null)
  const [title, setTitle] = useState(file.name.replace(/\.[^.]+$/, ''))
  const [cat, setCat] = useState('id')
  const [number, setNumber] = useState('')
  const [issue, setIssue] = useState('')
  const [expiry, setExpiry] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const isPdf = /pdf$/i.test(file.type) || /\.pdf$/i.test(file.name)
  const isImage = /^image\//i.test(file.type)
  const ext = (file.name.split('.').pop() || '').toLowerCase()
  const icon = isPdf ? '📄' : isImage ? '🖼️'
    : /^(xls|xlsx|csv|ods)$/.test(ext) ? '📊'
      : /^(doc|docx|odt|rtf|txt)$/.test(ext) ? '📝'
        : /^(zip|rar|7z)$/.test(ext) ? '🗜️' : '📎'
  // A zero-byte read is the browser saying it could not get the file, not that the
  // file is empty. On a Mac the usual cause is iCloud Drive: with "Optimise Storage"
  // on, the file shows in the picker but its contents live in the cloud until macOS
  // fetches them. Uploading would send nothing and fail server-side with a message
  // that explains none of this.
  const unreadable = file.size === 0

  async function submit() {
    if (unreadable) {
      toast('That file came back empty — open it once in Finder first, then try again')
      return
    }
    setBusy(true); setSent(0); setNote(null)
    const ctl = new AbortController()
    abort.current = ctl
    try {
      // In resumable 8 MB pieces, then the form's details on top: any size
      // gets through, and a dropped connection carries on where it stopped.
      const item = await uploadSingle(file, folderId, setSent, setNote, ctl.signal)
      await api(`/api/documents/${item.id}`, { method: 'PUT', body: {
        title, category: cat, doc_number: number, issue_date: issue, expiry_date: expiry, notes } })
      toast('Document saved'); onSaved()
    } catch (e) {
      if (!ctl.signal.aborted) toast(errorMessage(e))
    } finally { abort.current = null; if (!ctl.signal.aborted) setBusy(false) }
  }
  // Closing the sheet mid-upload stops it and throws the half-sent copy away.
  function close() { abort.current?.abort(); onClose() }
  const pct = file.size ? Math.min(100, Math.floor((sent / file.size) * 100)) : 0

  return (
    <Sheet title="Add document" onClose={close}>
      <div className="doc-filechip">{icon} <span>{file.name}</span>
        <em>{unreadable ? '0 KB' : fmtBytes(file.size)}</em></div>
      {unreadable && (
        <p className="form-hint warn">
          This file reads as empty, so there is nothing to upload. If it lives in
          iCloud Drive, open it once in Finder so macOS downloads it, then pick it again.
        </p>
      )}
      <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="e.g. Aadhaar Card" autoFocus /></Field>
      <Field label="Category"><CatPicker value={cat} onChange={setCat} /></Field>
      <Field label="Document number (optional)"><input className="input" value={number} onChange={(e) => setNumber(e.target.value)} placeholder="e.g. 1234 5678 9012" /></Field>
      <div className="row2">
        <Field label="Issue date"><DateField value={issue} onChange={(v) => setIssue(v)} /></Field>
        <Field label="Expiry date"><DateField value={expiry} onChange={(v) => setExpiry(v)} /></Field>
      </div>
      <Field label="Notes (optional)"><textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      {busy && note && <p className="form-hint warn">{note}</p>}
      <button className="btn block" disabled={busy || !title.trim()} onClick={submit}>
        {busy ? (pct < 100 ? `Uploading… ${pct}% · ${fmtBytes(sent)} of ${fmtBytes(file.size)}` : 'Saving…') : 'Save document'}
      </button>
    </Sheet>
  )
}

function EditDoc({ d, onClose, onSaved }: { d: DocumentItem; onClose: () => void; onSaved: (u: DocumentItem) => void }) {
  const toast = useToast()
  const [title, setTitle] = useState(d.title)
  const [cat, setCat] = useState(d.category)
  const [number, setNumber] = useState(d.doc_number || '')
  const [issue, setIssue] = useState(d.issue_date || '')
  const [expiry, setExpiry] = useState(d.expiry_date || '')
  const [notes, setNotes] = useState(d.notes || '')
  const [busy, setBusy] = useState(false)

  async function save() {
    setBusy(true)
    try {
      const r = await api<{ item: DocumentItem }>(`/api/documents/${d.id}`, {
        method: 'PUT',
        body: { title, category: cat, doc_number: number, issue_date: issue, expiry_date: expiry, notes },
      })
      toast('Saved'); onSaved(r.item)
    } catch { toast('Could not save') }
    finally { setBusy(false) }
  }

  return (
    <Sheet title="Edit document" onClose={onClose}>
      <Field label="Title"><input className="input" value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Category"><CatPicker value={cat} onChange={setCat} /></Field>
      <Field label="Document number"><input className="input" value={number} onChange={(e) => setNumber(e.target.value)} /></Field>
      <div className="row2">
        <Field label="Issue date"><DateField value={issue} onChange={(v) => setIssue(v)} /></Field>
        <Field label="Expiry date"><DateField value={expiry} onChange={(v) => setExpiry(v)} /></Field>
      </div>
      <Field label="Notes"><textarea className="input" rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} /></Field>
      <button className="btn block" disabled={busy || !title.trim()} onClick={save}>{busy ? 'Saving…' : 'Save changes'}</button>
    </Sheet>
  )
}
