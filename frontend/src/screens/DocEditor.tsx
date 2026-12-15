// The document editor: one Word file, edited in place, saved as you type.
//
// THE ENGINE IS TIPTAP (MIT, ProseMirror underneath), loaded only on this
// screen — App.tsx imports this file lazily.
//
// THE FILE IS THE SOURCE OF TRUTH. The server turns the .docx into TipTap's
// JSON tree on open and back into a real .docx on save (backend
// app/docfile.py). Download it at any moment and Word opens what is here.
// Page size, margins, header, footer and comment threads travel beside the
// tree as `meta`.
//
// AUTOSAVE, TWO COPIES OPEN and THE PHONE'S WAY OUT work exactly as in
// SheetEditor.tsx: a quiet SAVE_DELAY_MS after the last edit, a save quoting
// the hash it was based on (409 → "Load theirs / Keep mine"), and
// window.__docFlush / __docStatus for the phone's web view.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useEditor, EditorContent } from '@tiptap/react'
import type { Editor, JSONContent } from '@tiptap/react'
import StarterKit from '@tiptap/starter-kit'
import { TextStyle, Color, FontFamily, FontSize } from '@tiptap/extension-text-style'
import Highlight from '@tiptap/extension-highlight'
import TextAlign from '@tiptap/extension-text-align'
import { TableKit } from '@tiptap/extension-table'
import { TaskList, TaskItem } from '@tiptap/extension-list'
import Subscript from '@tiptap/extension-subscript'
import Superscript from '@tiptap/extension-superscript'
import { CharacterCount, Placeholder } from '@tiptap/extensions'
import { BlockFormat, Comment, PageBreak, Search, SizedImage, imageToDataUrl, searchKey } from './docExtensions'
import { ActIc } from '../ui'
import { api, apiBlob, errorMessage, ApiError } from '../api'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { embedded } from '../handoff'
import { VersionsSheet } from './Documents'
import type { DocumentItem } from '../types'

const SAVE_DELAY_MS = 1500
const MM = 96 / 25.4                     // CSS pixels in a millimetre
const PHONE = 760                         // below this: reflowed page, bottom toolbar

type Margins = { top: number; bottom: number; left: number; right: number }
type PageSetup = { size: string; orientation: 'portrait' | 'landscape'; width_mm?: number; height_mm?: number; margins_mm: Margins }
type Reply = { author: string; text: string }
type Thread = { id: string; author: string; text: string; created?: string | null; replies: Reply[]; resolved?: boolean }
type Meta = { page?: PageSetup; header?: string; footer?: string; font?: string; size?: number; comments?: Thread[] }
type OpenResp = { item: DocumentItem; doc: JSONContent; meta: Meta; hash: string }
type SaveResp = { item: DocumentItem; hash: string; saved: boolean; kept_as_version: number | null }
type Status = 'loading' | 'saved' | 'dirty' | 'saving' | 'offline' | 'conflict' | 'error'

const SIZES: Record<string, [number, number]> = { A4: [210, 297], Letter: [215.9, 279.4], Legal: [215.9, 355.6] }
const FONTS = ['Arial', 'Calibri', 'Cambria', 'Georgia', 'Times New Roman', 'Verdana', 'Tahoma', 'Trebuchet MS', 'Garamond', 'Courier New']
const FONT_SIZES = [8, 9, 10, 10.5, 11, 12, 14, 16, 18, 20, 24, 28, 32, 36, 48, 60, 72]
const COLORS = ['#000000', '#434343', '#666666', '#999999', '#C00000', '#E53935', '#F57C00', '#F9A825',
  '#2E7D32', '#00897B', '#1565C0', '#2563EB', '#6A1B9A', '#AD1457', '#5D4037', '#FFFFFF']
const MARKS = ['#FFF176', '#C5E1A5', '#80DEEA', '#90CAF9', '#F8BBD0', '#FFCC80', '#E0E0E0']
const SPACING = ['1', '1.15', '1.5', '2']
const DEFAULT_PAGE: PageSetup = { size: 'A4', orientation: 'portrait', margins_mm: { top: 25.4, bottom: 25.4, left: 25.4, right: 25.4 } }

function pageMm(p: PageSetup): [number, number] {
  let [w, h] = SIZES[p.size] || [p.width_mm || 210, p.height_mm || 297]
  if (w > h) [w, h] = [h, w]
  return p.orientation === 'landscape' ? [h, w] : [w, h]
}

const newId = () => `n${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`

export default function DocEditor({ id }: { id: number }) {
  const { back, go, canBack } = useNav()
  const { can, user } = useAuth()
  const toast = useToast()
  const canEdit = can('documents')

  const baseHash = useRef('')
  const lastSent = useRef('')
  const timer = useRef<number | null>(null)
  const inFlight = useRef<Promise<void> | null>(null)
  const statusRef = useRef<Status>('loading')
  const metaRef = useRef<Meta>({})
  const fileIn = useRef<HTMLInputElement>(null)
  const pageEl = useRef<HTMLDivElement>(null)

  const [doc, setDoc] = useState<DocumentItem | null>(null)
  const [meta, setMetaState] = useState<Meta>({})
  const [status, setStatusState] = useState<Status>('loading')
  const [savedAt, setSavedAt] = useState<Date | null>(null)
  const [error, setError] = useState('')
  const [renaming, setRenaming] = useState(false)
  const [title, setTitle] = useState('')
  const [versions, setVersions] = useState(false)
  const [reloadKey, setReloadKey] = useState(0)
  const [narrow, setNarrow] = useState(() => window.innerWidth < PHONE)
  const [zoom, setZoom] = useState(1)
  const [panel, setPanel] = useState<'' | 'outline' | 'comments'>(() => window.innerWidth >= 1200 ? 'outline' : '')
  const [menu, setMenu] = useState('')
  const [find, setFind] = useState<null | { term: string; repl: string; cs: boolean; replace: boolean }>(null)
  const [dialog, setDialog] = useState<'' | 'page' | 'count' | 'link'>('')
  const [linkUrl, setLinkUrl] = useState('')
  const [draftFor, setDraftFor] = useState<string | null>(null)   // thread awaiting its first text
  const [pages, setPages] = useState(1)
  const [sheet, setSheet] = useState<'' | 'text' | 'insert'>('')  // phone panels

  const setStatus = (s: Status) => {
    statusRef.current = s; setStatusState(s)
    ;(window as unknown as { __docStatus?: string }).__docStatus = s
  }

  const editor = useEditor({
    editable: false,
    shouldRerenderOnTransaction: true,
    extensions: [
      StarterKit.configure({ link: { openOnClick: false, autolink: true } }),
      TextStyle, Color, FontFamily, FontSize,
      Highlight.configure({ multicolor: true }),
      TextAlign.configure({ types: ['heading', 'paragraph'] }),
      SizedImage.configure({ allowBase64: true }),
      TableKit.configure({ table: { resizable: false } }),
      TaskList, TaskItem.configure({ nested: true }),
      Subscript, Superscript, CharacterCount,
      Placeholder.configure({ placeholder: 'Start typing…' }),
      BlockFormat, Comment, PageBreak, Search,
    ],
    editorProps: {
      attributes: { class: 'de-prose', spellcheck: 'true' },
      handlePaste: (_v, ev) => insertImageFiles(ev.clipboardData?.files),
      handleDrop: (_v, ev) => insertImageFiles((ev as DragEvent).dataTransfer?.files),
    },
    onUpdate: () => schedule(),
  })
  const ed = editor as Editor | null

  function insertImageFiles(files?: FileList | null): boolean {
    const imgs = Array.from(files || []).filter((f) => f.type.startsWith('image/'))
    if (!imgs.length || !canEdit) return false
    ;(async () => {
      for (const f of imgs) {
        try { ed?.chain().focus().setImage({ src: await imageToDataUrl(f) }).run() }
        catch (e) { toast(errorMessage(e)) }
      }
    })()
    return true
  }

  const snapshot = useCallback(() => {
    if (!ed) return null
    const m = { ...metaRef.current, comments: (metaRef.current.comments || []).filter((c) => c.text.trim() || c.replies.length) }
    return { doc: ed.getJSON(), meta: m }
  }, [ed])

  const saveNow = useCallback(async (force = false): Promise<void> => {
    if (timer.current) { window.clearTimeout(timer.current); timer.current = null }
    if (!canEdit) return
    if (inFlight.current) await inFlight.current
    const body = snapshot()
    if (!body) return
    const json = JSON.stringify(body)
    if (!force && json === lastSent.current) {
      if (statusRef.current === 'dirty') setStatus('saved')
      return
    }
    setStatus('saving')
    const run = (async () => {
      try {
        const r = await api<SaveResp>(`/api/docs/${id}`, { method: 'PUT', body: { ...body, base_hash: baseHash.current, force } })
        baseHash.current = r.hash
        lastSent.current = json
        setDoc(r.item); setSavedAt(new Date())
        setStatus(timer.current ? 'dirty' : 'saved')
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) { setStatus('conflict'); return }
        if (e instanceof ApiError && e.offline) {
          setStatus('offline')
          timer.current = window.setTimeout(() => { timer.current = null; saveNow() }, 8000)
          return
        }
        setError(errorMessage(e)); setStatus('error')
      }
    })()
    inFlight.current = run
    try { await run } finally { inFlight.current = null }
  }, [id, canEdit, snapshot])

  const saveRef = useRef(saveNow)
  saveRef.current = saveNow
  function schedule() {
    if (!canEdit) return
    const s = statusRef.current
    if (s === 'loading' || s === 'conflict') return
    if (s !== 'saving') setStatus('dirty')
    if (timer.current) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => { timer.current = null; saveRef.current() }, SAVE_DELAY_MS)
  }

  const setMeta = (fn: (m: Meta) => Meta) => {
    const next = fn(metaRef.current)
    metaRef.current = next; setMetaState(next); schedule()
  }

  // Open.
  useEffect(() => {
    if (!ed) return
    let live = true
    setStatus('loading'); setError('')
    api<OpenResp>(`/api/docs/${id}`)
      .then((r) => {
        if (!live) return
        setDoc(r.item); setTitle(r.item.title)
        baseHash.current = r.hash
        const m: Meta = { ...r.meta, page: r.meta.page || DEFAULT_PAGE, comments: r.meta.comments || [] }
        metaRef.current = m; setMetaState(m)
        ed.commands.setContent(r.doc, { emitUpdate: false })
        ed.setEditable(canEdit)
        lastSent.current = JSON.stringify(snapshot())
        setStatus('saved')
        if (!canEdit) toast('You can read this document but not change it')
        else if (!window.matchMedia('(pointer: coarse)').matches) ed.commands.focus('start')
      })
      .catch((e) => { if (live) { setError(errorMessage(e)); setStatus('error') } })
    return () => {
      live = false
      if (timer.current && canEdit) {
        window.clearTimeout(timer.current); timer.current = null
        const body = snapshot()
        if (body && JSON.stringify(body) !== lastSent.current) {
          api(`/api/docs/${id}`, { method: 'PUT', body: { ...body, base_hash: baseHash.current } })
            .catch(() => toast('Your last change to that document could not be saved'))
        }
      }
    }
  }, [id, reloadKey, ed]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const w = window as unknown as { __docFlush?: () => void }
    w.__docFlush = () => { saveNow() }
    return () => { delete w.__docFlush }
  }, [saveNow])

  useEffect(() => {
    const onHide = () => { if (document.visibilityState === 'hidden' && timer.current) saveNow() }
    const onBefore = (e: BeforeUnloadEvent) => {
      const s = statusRef.current
      if (s === 'dirty' || s === 'saving' || s === 'offline') { e.preventDefault(); e.returnValue = '' }
    }
    const onResize = () => setNarrow(window.innerWidth < PHONE)
    document.addEventListener('visibilitychange', onHide)
    window.addEventListener('beforeunload', onBefore)
    window.addEventListener('resize', onResize)
    return () => {
      document.removeEventListener('visibilitychange', onHide)
      window.removeEventListener('beforeunload', onBefore)
      window.removeEventListener('resize', onResize)
    }
  }, [saveNow])

  // Ctrl+S saves now, Ctrl+F / Ctrl+H find, Ctrl+P prints, Ctrl+Alt+M comments.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.ctrlKey || e.metaKey
      if (!mod) { if (e.key === 'Escape') { setMenu(''); setSheet('') } return }
      const k = e.key.toLowerCase()
      if (k === 's') { e.preventDefault(); saveNow() }
      else if (k === 'f' && !e.shiftKey) { e.preventDefault(); openFind(false) }
      else if (k === 'h') { e.preventDefault(); openFind(true) }
      else if (k === 'p' && !embedded) { e.preventDefault(); printDoc() }
      else if (k === 'm' && e.altKey) { e.preventDefault(); addComment() }
      else if (k === 'k') { e.preventDefault(); openLink() }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  // Page count, from the height the text actually takes.
  const page = meta.page || DEFAULT_PAGE
  const [wMm, hMm] = pageMm(page)
  const pageW = wMm * MM, pageH = hMm * MM
  useEffect(() => {
    const el = pageEl.current
    if (!el || narrow) return
    const ro = new ResizeObserver(() => setPages(Math.max(1, Math.ceil((el.scrollHeight - 4) / pageH))))
    ro.observe(el)
    return () => ro.disconnect()
  }, [pageH, narrow, status])

  // ------------------------------------------------------------ actions

  async function close() {
    if (timer.current || statusRef.current === 'dirty') { try { await saveNow() } catch { /* status says */ } }
    const s = statusRef.current
    if (s === 'offline' || s === 'error' || s === 'conflict') {
      toast(s === 'conflict' ? 'Choose which copy to keep first' : 'Not saved yet — stay until it says Saved')
      return
    }
    if (canBack) back(); else go('docs')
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
      a.href = url; a.download = `${doc.title}.docx`
      document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 30_000)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function newDoc() {
    await saveNow()
    try {
      const r = await api<{ item: DocumentItem }>('/api/docs', { method: 'POST', body: {} })
      go(`doc:${r.item.id}`)
    } catch (e) { toast(errorMessage(e)) }
  }

  function printDoc() {
    const m = page.margins_mm
    const st = document.createElement('style')
    st.textContent = `@page { size: ${wMm}mm ${hMm}mm; margin: ${m.top}mm ${m.right}mm ${m.bottom}mm ${m.left}mm; }`
    document.head.appendChild(st)
    document.body.classList.add('de-printing')
    const done = () => { st.remove(); document.body.classList.remove('de-printing'); window.removeEventListener('afterprint', done) }
    window.addEventListener('afterprint', done)
    window.print()
    setTimeout(done, 1500)
  }

  function openFind(replace: boolean) {
    const sel = ed ? ed.state.doc.textBetween(ed.state.selection.from, ed.state.selection.to, ' ') : ''
    const term = sel && sel.length < 80 ? sel : (find?.term || '')
    setFind({ term, repl: find?.repl || '', cs: find?.cs || false, replace: replace && canEdit })
    ed?.commands.setSearch(term, find?.cs || false)
  }
  function closeFind() { setFind(null); ed?.commands.setSearch('') }

  function openLink() {
    if (!ed || !canEdit) return
    setLinkUrl(ed.getAttributes('link').href || 'https://')
    setDialog('link')
  }
  function applyLink() {
    if (!ed) return
    const url = linkUrl.trim()
    setDialog('')
    if (!url || url === 'https://') { ed.chain().focus().extendMarkRange('link').unsetLink().run(); return }
    const href = /^[a-z]+:/i.test(url) ? url : `https://${url}`
    if (ed.state.selection.empty && !ed.isActive('link')) {
      ed.chain().focus().insertContent({ type: 'text', text: url, marks: [{ type: 'link', attrs: { href } }] }).run()
    } else ed.chain().focus().extendMarkRange('link').setLink({ href }).run()
  }

  function addComment() {
    if (!ed || !canEdit) return
    if (ed.state.selection.empty) { toast('Select some text to comment on'); return }
    const cid = newId()
    ed.chain().focus().setComment(cid).run()
    setMeta((m) => ({ ...m, comments: [...(m.comments || []), { id: cid, author: user?.name || 'Me', text: '', created: new Date().toISOString(), replies: [] }] }))
    setDraftFor(cid); setPanel('comments')
  }
  function dropThread(cid: string) {
    ed?.commands.unsetCommentById(cid)
    setMeta((m) => ({ ...m, comments: (m.comments || []).filter((c) => c.id !== cid) }))
    if (draftFor === cid) setDraftFor(null)
  }
  function jumpToComment(cid: string) {
    if (!ed) return
    let at = -1
    ed.state.doc.descendants((n, pos) => {
      if (at >= 0) return false
      if (n.isText && n.marks.some((mk) => mk.type.name === 'comment' && mk.attrs.commentId === cid)) at = pos
      return true
    })
    if (at >= 0) ed.chain().focus().setTextSelection(at).scrollIntoView().run()
  }

  // The thread under the cursor, for highlighting its card.
  const activeComment = ed?.getAttributes('comment').commentId as string | undefined

  const outline = useMemo(() => {
    const out: { level: number; text: string; pos: number }[] = []
    ed?.state.doc.forEach((n, pos) => {
      if (n.type.name === 'heading' && n.textContent.trim()) out.push({ level: n.attrs.level, text: n.textContent.trim(), pos })
    })
    return out
  }, [ed, ed?.state.doc]) // eslint-disable-line react-hooks/exhaustive-deps

  const search = ed ? searchKey.getState(ed.state) : undefined
  const words = ed ? (ed.storage as { characterCount?: { words: () => number; characters: () => number } }).characterCount : undefined

  // ------------------------------------------------------------ toolbar bits

  const styleValue = !ed ? 'p'
    : ed.isActive('heading', { level: 1 }) ? 'h1' : ed.isActive('heading', { level: 2 }) ? 'h2'
    : ed.isActive('heading', { level: 3 }) ? 'h3' : ed.isActive('heading', { level: 4 }) ? 'h4' : 'p'
  function setStyle(v: string) {
    if (!ed) return
    if (v === 'p') ed.chain().focus().setParagraph().run()
    else ed.chain().focus().setHeading({ level: Number(v[1]) as 1 | 2 | 3 | 4 }).run()
  }
  const curFont = (ed?.getAttributes('textStyle').fontFamily as string | undefined)?.replace(/["']/g, '') || meta.font || 'Arial'
  const curSize = parseFloat(ed?.getAttributes('textStyle').fontSize || '') || meta.size || 11
  const stepSize = (d: number) => {
    const i = FONT_SIZES.findIndex((s) => s >= curSize)
    const next = FONT_SIZES[Math.max(0, Math.min(FONT_SIZES.length - 1, (i < 0 ? FONT_SIZES.length - 1 : i) + d))]
    ed?.chain().focus().setFontSize(`${next}pt`).run()
  }
  const run = (fn: (c: ReturnType<Editor['chain']>) => ReturnType<Editor['chain']>) => () => { if (ed) fn(ed.chain().focus()).run() }
  const on = (name: string, attrs?: Record<string, unknown>) => !!ed?.isActive(name, attrs)
  const inTable = on('table')
  const onImage = on('image')

  function imageWidth(pct: number) {
    if (!ed) return
    const content = pageW - (page.margins_mm.left + page.margins_mm.right) * MM
    ed.chain().focus().updateAttributes('image', { width: Math.round(content * pct) }).run()
  }

  const ro = !canEdit

  const B = ({ t, label, act, active, dis, children }: { t: string; label?: string; act: () => void; active?: boolean; dis?: boolean; children: React.ReactNode }) => (
    <button type="button" className={`de-tb${active ? ' on' : ''}`} title={t} aria-label={t} aria-pressed={active}
      disabled={dis || ro} onMouseDown={(e) => e.preventDefault()} onClick={act}>{children}{label && <span className="de-tbl">{label}</span>}</button>
  )

  const Swatches = ({ list, onPick, none }: { list: string[]; onPick: (c: string | null) => void; none: string }) => (
    <div className="de-sw">
      {list.map((c) => <button key={c} type="button" style={{ background: c }} title={c} aria-label={c}
        onMouseDown={(e) => e.preventDefault()} onClick={() => { onPick(c); setMenu('') }} />)}
      <button type="button" className="none" onMouseDown={(e) => e.preventDefault()} onClick={() => { onPick(null); setMenu('') }}>{none}</button>
    </div>
  )

  const colorPick = (c: string | null) => { if (!ed) return; if (c) ed.chain().focus().setColor(c).run(); else ed.chain().focus().unsetColor().run() }
  const markPick = (c: string | null) => { if (!ed) return; if (c) ed.chain().focus().setHighlight({ color: c }).run(); else ed.chain().focus().unsetHighlight().run() }

  // ------------------------------------------------------------ menus

  type Item = { label: string; act: () => void; key?: string; dis?: boolean; on?: boolean } | '-'
  const menus: Record<string, Item[]> = {
    File: [
      { label: 'New document', act: newDoc, dis: ro },
      { label: 'Rename', act: () => setRenaming(true), dis: ro },
      '-',
      { label: 'Download as Word (.docx)', act: download, dis: embedded },
      { label: 'Print or save as PDF', act: printDoc, key: 'Ctrl+P', dis: embedded },
      '-',
      { label: 'Page setup', act: () => setDialog('page'), dis: ro },
      { label: 'Version history', act: () => setVersions(true), dis: ro },
    ],
    Edit: [
      { label: 'Undo', act: run((c) => c.undo()), key: 'Ctrl+Z', dis: !ed?.can().undo() },
      { label: 'Redo', act: run((c) => c.redo()), key: 'Ctrl+Y', dis: !ed?.can().redo() },
      '-',
      { label: 'Select all', act: run((c) => c.selectAll()), key: 'Ctrl+A' },
      { label: 'Find', act: () => openFind(false), key: 'Ctrl+F' },
      { label: 'Find and replace', act: () => openFind(true), key: 'Ctrl+H', dis: ro },
    ],
    View: [
      { label: 'Document outline', act: () => setPanel((p) => p === 'outline' ? '' : 'outline'), on: panel === 'outline' },
      { label: 'Comments', act: () => setPanel((p) => p === 'comments' ? '' : 'comments'), on: panel === 'comments' },
      '-',
      { label: 'Zoom 75%', act: () => setZoom(0.75), on: zoom === 0.75 },
      { label: 'Zoom 100%', act: () => setZoom(1), on: zoom === 1 },
      { label: 'Zoom 125%', act: () => setZoom(1.25), on: zoom === 1.25 },
      { label: 'Zoom 150%', act: () => setZoom(1.5), on: zoom === 1.5 },
    ],
    Insert: ([
      { label: 'Picture…', act: () => fileIn.current?.click() },
      { label: 'Table (3 × 3)', act: run((c) => c.insertTable({ rows: 3, cols: 3, withHeaderRow: true })) },
      { label: 'Link', act: openLink, key: 'Ctrl+K' },
      { label: 'Comment', act: addComment, key: 'Ctrl+Alt+M' },
      '-',
      { label: 'Checklist', act: run((c) => c.toggleTaskList()) },
      { label: 'Horizontal line', act: run((c) => c.setHorizontalRule()) },
      { label: 'Page break', act: run((c) => c.setPageBreak()), key: 'Ctrl+Enter' },
      { label: "Today's date", act: run((c) => c.insertContent(new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' }))) },
    ] as Item[]).map((i): Item => i === '-' ? i : { ...i, dis: ro }),
    Format: ([
      { label: 'Bold', act: run((c) => c.toggleBold()), key: 'Ctrl+B', on: on('bold') },
      { label: 'Italic', act: run((c) => c.toggleItalic()), key: 'Ctrl+I', on: on('italic') },
      { label: 'Underline', act: run((c) => c.toggleUnderline()), key: 'Ctrl+U', on: on('underline') },
      { label: 'Strikethrough', act: run((c) => c.toggleStrike()), on: on('strike') },
      { label: 'Superscript', act: run((c) => c.toggleSuperscript()), key: 'Ctrl+.', on: on('superscript') },
      { label: 'Subscript', act: run((c) => c.toggleSubscript()), key: 'Ctrl+,', on: on('subscript') },
      '-',
      { label: 'Quote', act: run((c) => c.toggleBlockquote()), on: on('blockquote') },
      { label: 'Code block', act: run((c) => c.toggleCodeBlock()), on: on('codeBlock') },
      { label: 'Increase indent', act: run((c) => c.indent()) },
      { label: 'Decrease indent', act: run((c) => c.outdent()) },
      '-',
      { label: 'Clear formatting', act: run((c) => c.unsetAllMarks().clearNodes()), key: 'Ctrl+\\' },
    ] as Item[]).map((i): Item => i === '-' ? i : { ...i, dis: ro }),
    Tools: [
      { label: 'Word count', act: () => setDialog('count'), key: 'Ctrl+Shift+C' },
      { label: 'Find and replace', act: () => openFind(true), dis: ro },
    ],
  }

  const label =
    status === 'loading' ? 'Opening…'
    : status === 'saving' ? 'Saving…'
    : status === 'dirty' ? 'Editing…'
    : status === 'offline' ? 'Offline — will save when the computer is back'
    : status === 'conflict' ? 'Changed elsewhere'
    : status === 'error' ? 'Not saved'
    : ro ? 'View only'
    : savedAt ? `Saved · ${savedAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
    : 'All changes saved'

  const comments = (meta.comments || []).filter((c) => !c.resolved)
  const fontStack = `"${meta.font || 'Arial'}", Arial, sans-serif`

  // ------------------------------------------------------------ toolbar

  const toolbar = (
    <>
      <B t="Undo (Ctrl+Z)" act={run((c) => c.undo())} dis={!ed?.can().undo()}>↶</B>
      <B t="Redo (Ctrl+Y)" act={run((c) => c.redo())} dis={!ed?.can().redo()}>↷</B>
      {!narrow && <>
        <B t="Print (Ctrl+P)" act={printDoc} dis={embedded}>⎙</B>
        <select className="de-sel zoom" value={zoom} onChange={(e) => setZoom(Number(e.target.value))} title="Zoom" aria-label="Zoom">
          {[0.5, 0.75, 0.9, 1, 1.25, 1.5, 2].map((z) => <option key={z} value={z}>{Math.round(z * 100)}%</option>)}
        </select>
        <i className="de-div" />
      </>}
      <select className="de-sel style" value={styleValue} disabled={ro} onChange={(e) => setStyle(e.target.value)} title="Style" aria-label="Paragraph style">
        <option value="p">Normal text</option><option value="h1">Heading 1</option><option value="h2">Heading 2</option>
        <option value="h3">Heading 3</option><option value="h4">Heading 4</option>
      </select>
      <select className="de-sel font" value={FONTS.includes(curFont) ? curFont : ''} disabled={ro} title="Font" aria-label="Font"
        onChange={(e) => ed?.chain().focus().setFontFamily(e.target.value).run()}>
        {!FONTS.includes(curFont) && <option value="">{curFont}</option>}
        {FONTS.map((f) => <option key={f} value={f} style={{ fontFamily: f }}>{f}</option>)}
      </select>
      <span className="de-size">
        <B t="Smaller text" act={() => stepSize(-1)}>−</B>
        <span className="de-size-v" aria-label="Font size">{curSize}</span>
        <B t="Larger text" act={() => stepSize(1)}>+</B>
      </span>
      <i className="de-div" />
      <B t="Bold (Ctrl+B)" act={run((c) => c.toggleBold())} active={on('bold')}><b>B</b></B>
      <B t="Italic (Ctrl+I)" act={run((c) => c.toggleItalic())} active={on('italic')}><i className="de-i">I</i></B>
      <B t="Underline (Ctrl+U)" act={run((c) => c.toggleUnderline())} active={on('underline')}><u>U</u></B>
      <B t="Strikethrough" act={run((c) => c.toggleStrike())} active={on('strike')}><s>S</s></B>
      <span className="de-pop">
        <B t="Text colour" act={() => setMenu(menu === 'color' ? '' : 'color')}>
          <span className="de-a">A<i style={{ background: ed?.getAttributes('textStyle').color || '#000' }} /></span></B>
        {menu === 'color' && <div className="de-menu sw"><Swatches list={COLORS} onPick={colorPick} none="Automatic" /></div>}
      </span>
      <span className="de-pop">
        <B t="Highlight colour" act={() => setMenu(menu === 'mark' ? '' : 'mark')} active={on('highlight')}>
          <span className="de-a hl">✎<i style={{ background: ed?.getAttributes('highlight').color || '#FFF176' }} /></span></B>
        {menu === 'mark' && <div className="de-menu sw"><Swatches list={MARKS} onPick={markPick} none="None" /></div>}
      </span>
      <i className="de-div" />
      <B t="Link (Ctrl+K)" act={openLink} active={on('link')}>🔗</B>
      <B t="Comment (Ctrl+Alt+M)" act={addComment}>💬</B>
      <B t="Picture" act={() => fileIn.current?.click()}>🖼</B>
      <B t="Table" act={run((c) => c.insertTable({ rows: 3, cols: 3, withHeaderRow: true }))}>▦</B>
      <i className="de-div" />
      <B t="Align left" act={run((c) => c.setTextAlign('left'))} active={!!ed?.isActive({ textAlign: 'left' })}><span className="de-al l" /></B>
      <B t="Centre" act={run((c) => c.setTextAlign('center'))} active={!!ed?.isActive({ textAlign: 'center' })}><span className="de-al c" /></B>
      <B t="Align right" act={run((c) => c.setTextAlign('right'))} active={!!ed?.isActive({ textAlign: 'right' })}><span className="de-al r" /></B>
      <B t="Justify" act={run((c) => c.setTextAlign('justify'))} active={!!ed?.isActive({ textAlign: 'justify' })}><span className="de-al j" /></B>
      <span className="de-pop">
        <B t="Line spacing" act={() => setMenu(menu === 'lh' ? '' : 'lh')}>↕</B>
        {menu === 'lh' && <div className="de-menu">
          {SPACING.map((s) => <button key={s} type="button" className="de-mi" onMouseDown={(e) => e.preventDefault()}
            onClick={() => { ed?.chain().focus().setLineHeight(s === '1.15' ? null : s).run(); setMenu('') }}>
            <span>{s === '1.15' ? '1.15 (default)' : s === '1' ? 'Single' : s === '2' ? 'Double' : s}</span></button>)}
        </div>}
      </span>
      <i className="de-div" />
      <B t="Checklist" act={run((c) => c.toggleTaskList())} active={on('taskList')}>☑</B>
      <B t="Bulleted list" act={run((c) => c.toggleBulletList())} active={on('bulletList')}>•≡</B>
      <B t="Numbered list" act={run((c) => c.toggleOrderedList())} active={on('orderedList')}>1≡</B>
      <B t="Decrease indent (Shift+Tab)" act={() => { if (!ed) return; if (on('listItem')) ed.chain().focus().liftListItem('listItem').run(); else if (on('taskItem')) ed.chain().focus().liftListItem('taskItem').run(); else ed.chain().focus().outdent().run() }}>⇤</B>
      <B t="Increase indent (Tab)" act={() => { if (!ed) return; if (on('listItem')) ed.chain().focus().sinkListItem('listItem').run(); else if (on('taskItem')) ed.chain().focus().sinkListItem('taskItem').run(); else ed.chain().focus().indent().run() }}>⇥</B>
      <B t="Clear formatting (Ctrl+\)" act={run((c) => c.unsetAllMarks().clearNodes())}>T̸</B>
    </>
  )

  const contextBar = (inTable || onImage) && !ro && (
    <div className="de-ctx">
      {inTable && <>
        <span className="de-ctx-l">Table</span>
        <button type="button" onClick={run((c) => c.addRowBefore())}>Row above</button>
        <button type="button" onClick={run((c) => c.addRowAfter())}>Row below</button>
        <button type="button" onClick={run((c) => c.addColumnBefore())}>Column left</button>
        <button type="button" onClick={run((c) => c.addColumnAfter())}>Column right</button>
        <button type="button" onClick={run((c) => c.deleteRow())}>Delete row</button>
        <button type="button" onClick={run((c) => c.deleteColumn())}>Delete column</button>
        <button type="button" onClick={run((c) => c.mergeOrSplit())} disabled={!ed?.can().mergeOrSplit()}>Merge / split</button>
        <button type="button" onClick={run((c) => c.toggleHeaderRow())}>Header row</button>
        <button type="button" className="danger" onClick={run((c) => c.deleteTable())}>Delete table</button>
      </>}
      {onImage && <>
        <span className="de-ctx-l">Picture</span>
        {[0.25, 0.5, 0.75, 1].map((p) => <button key={p} type="button" onClick={() => imageWidth(p)}>{p * 100}%</button>)}
        <button type="button" onClick={run((c) => c.updateAttributes('image', { width: null }))}>Original</button>
        <button type="button" className="danger" onClick={run((c) => c.deleteSelection())}>Remove</button>
      </>}
    </div>
  )

  // ------------------------------------------------------------ render

  const m = page.margins_mm
  const pageStyle: React.CSSProperties = narrow
    ? { fontFamily: fontStack, fontSize: `${meta.size || 11}pt` }
    : {
        width: pageW, minHeight: pageH * pages, padding: `${m.top * MM}px ${m.right * MM}px ${m.bottom * MM}px ${m.left * MM}px`,
        fontFamily: fontStack, fontSize: `${meta.size || 11}pt`,
        ['--pg' as string]: `${pageH}px`, ['--mt' as string]: `${m.top * MM}px`, ['--mb' as string]: `${m.bottom * MM}px`,
      }

  return (
    <div className={`doc-editor${narrow ? ' narrow' : ''}`} onClick={() => menu && setMenu('')}>
      <div className="se-strip">
        {!embedded && <button className="se-btn" onClick={close} aria-label="Back" title="Back">←</button>}
        <span className="se-ic de-ic" aria-hidden>¶</span>
        <div className="se-name">
          {renaming ? (
            <input className="se-title-input" autoFocus value={title}
              onChange={(e) => setTitle(e.target.value)} onBlur={rename}
              onKeyDown={(e) => { if (e.key === 'Enter') rename(); if (e.key === 'Escape') { setTitle(doc?.title || ''); setRenaming(false) } }} />
          ) : (
            <button className="se-title" disabled={ro || !doc} onClick={() => setRenaming(true)} title={ro ? undefined : 'Rename'}>{doc?.title || 'Document'}</button>
          )}
          <span className={`se-status ${status}`}><i />{label}</span>
        </div>
        {!narrow && doc && <button className={`se-btn${panel === 'comments' ? ' on' : ''}`} onClick={() => setPanel(panel === 'comments' ? '' : 'comments')} title="Comments">
          💬{comments.length > 0 && <span className="de-count">{comments.length}</span>}</button>}
        {canEdit && doc && <button className="se-btn" onClick={() => setVersions(true)} title="Version history">↺<span className="se-lbl">Versions</span></button>}
        {doc && !embedded && <button className="se-btn" onClick={download} title="Download as Word (.docx)" aria-label="Download as Word">{ActIc.download}</button>}
        {!embedded && <button className="se-btn primary de-done" onClick={close}>Done</button>}
      </div>

      {!narrow && (
        <div className="de-menubar" onClick={(e) => e.stopPropagation()}>
          {Object.keys(menus).map((name) => (
            <span key={name} className="de-pop">
              <button type="button" className={`de-mb${menu === name ? ' on' : ''}`}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => setMenu(menu === name ? '' : name)}
                onMouseEnter={() => { if (menu && menus[menu]) setMenu(name) }}>{name}</button>
              {menu === name && (
                <div className="de-menu" role="menu">
                  {menus[name].map((it, i) => it === '-' ? <hr key={i} /> : (
                    <button key={it.label} type="button" role="menuitem" className={`de-mi${it.on ? ' on' : ''}`} disabled={it.dis}
                      onMouseDown={(e) => e.preventDefault()} onClick={() => { setMenu(''); it.act() }}>
                      <span>{it.on ? '✓ ' : ''}{it.label}</span>{it.key && <kbd>{it.key}</kbd>}
                    </button>
                  ))}
                </div>
              )}
            </span>
          ))}
        </div>
      )}

      {!narrow && <div className="de-toolbar" onClick={(e) => e.stopPropagation()}>{toolbar}</div>}
      {contextBar}

      {find && (
        <div className="de-find-bar">
          <input autoFocus value={find.term} placeholder="Find in document" aria-label="Find"
            onChange={(e) => { setFind({ ...find, term: e.target.value }); ed?.commands.setSearch(e.target.value, find.cs) }}
            onKeyDown={(e) => { if (e.key === 'Enter') ed?.commands.gotoMatch(e.shiftKey ? -1 : 1); if (e.key === 'Escape') closeFind() }} />
          <span className="de-find-n">{search?.results.length ? `${search.index + 1} of ${search.results.length}` : find.term ? 'No results' : ''}</span>
          <button type="button" title="Previous" onClick={() => ed?.commands.gotoMatch(-1)}>↑</button>
          <button type="button" title="Next" onClick={() => ed?.commands.gotoMatch(1)}>↓</button>
          <label className="de-find-cs"><input type="checkbox" checked={find.cs}
            onChange={(e) => { setFind({ ...find, cs: e.target.checked }); ed?.commands.setSearch(find.term, e.target.checked) }} />Match case</label>
          {canEdit && !find.replace && <button type="button" onClick={() => setFind({ ...find, replace: true })}>Replace…</button>}
          {find.replace && <>
            <input value={find.repl} placeholder="Replace with" aria-label="Replace with" onChange={(e) => setFind({ ...find, repl: e.target.value })} />
            <button type="button" disabled={!search?.results.length} onClick={() => ed?.commands.replaceMatch(find.repl)}>Replace</button>
            <button type="button" disabled={!search?.results.length} onClick={() => { const n = search?.results.length || 0; ed?.commands.replaceAll(find.repl); toast(`Replaced ${n}`) }}>Replace all</button>
          </>}
          <button type="button" className="x" title="Close" onClick={closeFind}>✕</button>
        </div>
      )}

      {status === 'conflict' && (
        <div className="se-note warn">
          <span>Someone saved this document on another device or tab after you opened it.</span>
          <button className="btn sm ghost" onClick={() => { setStatus('loading'); setReloadKey((k) => k + 1) }}>Load theirs</button>
          <button className="btn sm" onClick={() => saveNow(true)}>Keep mine</button>
        </div>
      )}
      {status === 'error' && doc && <div className="se-note warn"><span>{error}</span><button className="btn sm" onClick={() => saveNow()}>Try again</button></div>}

      {status === 'error' && !doc ? (
        <div className="se-fail">
          <div className="big de-big">¶</div>
          <p>{error || 'That document could not be opened.'}</p>
          <button className="btn" onClick={() => go('docs')}>Open Docs</button>
        </div>
      ) : (
        <div className="de-body">
          {panel === 'outline' && !narrow && (
            <aside className="de-side de-outline">
              <div className="de-side-h">Outline<button type="button" onClick={() => setPanel('')} aria-label="Close outline">✕</button></div>
              {outline.length === 0 ? <p className="de-side-empty">Headings you add appear here, so you can jump between sections.</p>
                : outline.map((h, i) => (
                  <button key={i} type="button" className={`de-ol l${h.level}`}
                    onClick={() => ed?.chain().focus().setTextSelection(h.pos + 1).scrollIntoView().run()}>{h.text}</button>
                ))}
            </aside>
          )}

          <div className="de-scroll">
            <div className="de-zoom" style={narrow ? undefined : { zoom }}>
              <div className="de-page" ref={pageEl} style={pageStyle}>
                {!narrow && (canEdit || meta.header) && (
                  <textarea className="de-hf head" rows={1} value={meta.header || ''} readOnly={ro} placeholder="Header"
                    style={{ top: Math.max(8, m.top * MM * 0.4), left: m.left * MM, right: m.right * MM }}
                    onChange={(e) => setMeta((x) => ({ ...x, header: e.target.value }))} aria-label="Header" />
                )}
                {!narrow && Array.from({ length: pages - 1 }, (_, i) => (
                  <div key={i} className="de-gap" style={{ top: pageH * (i + 1) }}><span>Page {i + 2}</span></div>
                ))}
                <EditorContent editor={ed} />
                {!narrow && (canEdit || meta.footer) && (
                  <textarea className="de-hf foot" rows={1} value={meta.footer || ''} readOnly={ro} placeholder="Footer"
                    style={{ bottom: Math.max(8, m.bottom * MM * 0.4), left: m.left * MM, right: m.right * MM }}
                    onChange={(e) => setMeta((x) => ({ ...x, footer: e.target.value }))} aria-label="Footer" />
                )}
              </div>
            </div>
            {status === 'loading' && <div className="se-loading"><span className="spinner" /></div>}
          </div>

          {(panel === 'comments' || (narrow && draftFor)) && (
            <aside className={`de-side de-comments${narrow ? ' sheet' : ''}`}>
              <div className="de-side-h">Comments<button type="button" onClick={() => { setPanel(''); setDraftFor(null) }} aria-label="Close comments">✕</button></div>
              {comments.length === 0 && <p className="de-side-empty">Select text and choose 💬 to leave a comment. Comments are saved into the Word file.</p>}
              {comments.map((c) => (
                <CommentCard key={c.id} c={c} active={activeComment === c.id} draft={draftFor === c.id} canEdit={canEdit}
                  me={user?.name || 'Me'}
                  onJump={() => jumpToComment(c.id)}
                  onSave={(text) => { setMeta((x) => ({ ...x, comments: (x.comments || []).map((t) => t.id === c.id ? { ...t, text } : t) })); setDraftFor(null) }}
                  onCancel={() => { if (!c.text) dropThread(c.id); else setDraftFor(null) }}
                  onReply={(text) => setMeta((x) => ({ ...x, comments: (x.comments || []).map((t) => t.id === c.id ? { ...t, replies: [...t.replies, { author: user?.name || 'Me', text }] } : t) }))}
                  onResolve={() => { dropThread(c.id); toast('Comment resolved') }} />
              ))}
            </aside>
          )}
        </div>
      )}

      {!narrow && status !== 'error' && (
        <div className="de-foot">
          <span>{pages} {pages === 1 ? 'page' : 'pages'}</span>
          <span>{words?.words() ?? 0} words</span>
          <span>{page.size === 'custom' ? `${Math.round(wMm)} × ${Math.round(hMm)} mm` : page.size} · {page.orientation}</span>
          {meta.font && <span>{meta.font} {meta.size}pt</span>}
        </div>
      )}

      {narrow && canEdit && status !== 'error' && (
        <div className="de-phonebar" onClick={(e) => e.stopPropagation()}>
          {sheet === 'text' && (
            <div className="de-psheet">
              <div className="de-prow">
                {(['p', 'h1', 'h2', 'h3'] as const).map((s) => (
                  <button key={s} type="button" className={styleValue === s ? 'on' : ''} onMouseDown={(e) => e.preventDefault()} onClick={() => setStyle(s)}>
                    {s === 'p' ? 'Normal' : `Heading ${s[1]}`}</button>))}
              </div>
              <div className="de-prow">
                <B t="Strikethrough" act={run((c) => c.toggleStrike())} active={on('strike')}><s>S</s></B>
                <B t="Superscript" act={run((c) => c.toggleSuperscript())} active={on('superscript')}>x²</B>
                <B t="Subscript" act={run((c) => c.toggleSubscript())} active={on('subscript')}>x₂</B>
                <B t="Smaller text" act={() => stepSize(-1)}>A−</B>
                <span className="de-size-v">{curSize}</span>
                <B t="Larger text" act={() => stepSize(1)}>A+</B>
                <B t="Clear formatting" act={run((c) => c.unsetAllMarks().clearNodes())}>T̸</B>
              </div>
              <div className="de-prow">
                <B t="Align left" act={run((c) => c.setTextAlign('left'))}><span className="de-al l" /></B>
                <B t="Centre" act={run((c) => c.setTextAlign('center'))}><span className="de-al c" /></B>
                <B t="Align right" act={run((c) => c.setTextAlign('right'))}><span className="de-al r" /></B>
                <B t="Justify" act={run((c) => c.setTextAlign('justify'))}><span className="de-al j" /></B>
                <B t="Numbered list" act={run((c) => c.toggleOrderedList())} active={on('orderedList')}>1≡</B>
                <B t="Decrease indent" act={run((c) => c.outdent())}>⇤</B>
                <B t="Increase indent" act={run((c) => c.indent())}>⇥</B>
              </div>
              <Swatches list={COLORS.slice(0, 12)} onPick={colorPick} none="Auto colour" />
              <Swatches list={MARKS} onPick={markPick} none="No highlight" />
            </div>
          )}
          {sheet === 'insert' && (
            <div className="de-psheet de-plist">
              <button type="button" onClick={() => { setSheet(''); fileIn.current?.click() }}>🖼 Picture</button>
              <button type="button" onClick={() => { setSheet(''); ed?.chain().focus().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run() }}>▦ Table</button>
              <button type="button" onClick={() => { setSheet(''); openLink() }}>🔗 Link</button>
              <button type="button" onClick={() => { setSheet(''); ed?.chain().focus().setHorizontalRule().run() }}>― Line</button>
              <button type="button" onClick={() => { setSheet(''); ed?.chain().focus().setPageBreak().run() }}>⤓ Page break</button>
              <button type="button" onClick={() => { setSheet(''); openFind(true) }}>⌕ Find & replace</button>
              <button type="button" onClick={() => { setSheet(''); setDialog('page') }}>▭ Page setup</button>
              <button type="button" onClick={() => { setSheet(''); setDialog('count') }}>№ Word count</button>
            </div>
          )}
          <div className="de-pbar">
            <B t="Text format" act={() => setSheet(sheet === 'text' ? '' : 'text')} active={sheet === 'text'}>Aa</B>
            <B t="Bold" act={run((c) => c.toggleBold())} active={on('bold')}><b>B</b></B>
            <B t="Italic" act={run((c) => c.toggleItalic())} active={on('italic')}><i className="de-i">I</i></B>
            <B t="Underline" act={run((c) => c.toggleUnderline())} active={on('underline')}><u>U</u></B>
            <B t="Bulleted list" act={run((c) => c.toggleBulletList())} active={on('bulletList')}>•≡</B>
            <B t="Checklist" act={run((c) => c.toggleTaskList())} active={on('taskList')}>☑</B>
            <B t="Comment" act={addComment}>💬</B>
            <B t="Insert" act={() => setSheet(sheet === 'insert' ? '' : 'insert')} active={sheet === 'insert'}>＋</B>
            <B t="Undo" act={run((c) => c.undo())} dis={!ed?.can().undo()}>↶</B>
          </div>
        </div>
      )}

      <input ref={fileIn} type="file" accept="image/*" hidden onChange={(e) => { insertImageFiles(e.target.files); e.target.value = '' }} />

      {dialog === 'link' && (
        <Modal title="Link" onClose={() => setDialog('')}>
          <input className="de-in" autoFocus value={linkUrl} onChange={(e) => setLinkUrl(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') applyLink() }} placeholder="https://example.com" aria-label="Link address" />
          <div className="de-mfoot">
            {on('link') && <button className="btn sm ghost" onClick={() => { setLinkUrl(''); setDialog(''); ed?.chain().focus().extendMarkRange('link').unsetLink().run() }}>Remove link</button>}
            <button className="btn sm ghost" onClick={() => setDialog('')}>Cancel</button>
            <button className="btn sm" onClick={applyLink}>Apply</button>
          </div>
        </Modal>
      )}
      {dialog === 'count' && (
        <Modal title="Word count" onClose={() => setDialog('')}>
          <table className="de-count-t"><tbody>
            <tr><td>Pages</td><td>{pages}</td></tr>
            <tr><td>Words</td><td>{words?.words() ?? 0}</td></tr>
            <tr><td>Characters</td><td>{words?.characters() ?? 0}</td></tr>
            <tr><td>Characters without spaces</td><td>{ed ? ed.state.doc.textContent.replace(/\s/g, '').length : 0}</td></tr>
            <tr><td>Comments</td><td>{comments.length}</td></tr>
          </tbody></table>
          <div className="de-mfoot"><button className="btn sm" onClick={() => setDialog('')}>Close</button></div>
        </Modal>
      )}
      {dialog === 'page' && (
        <PageSetupDialog value={page} font={meta.font || 'Arial'} size={meta.size || 11} ro={ro}
          onClose={() => setDialog('')}
          onApply={(p, font, size) => { setMeta((x) => ({ ...x, page: p, font, size })); setDialog('') }} />
      )}
      {versions && doc && (
        <VersionsSheet doc={doc} onClose={() => setVersions(false)}
          onChanged={() => { setVersions(false); setStatus('loading'); setReloadKey((k) => k + 1) }} />
      )}
    </div>
  )
}

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="de-modal-bg" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="de-modal" role="dialog" aria-label={title}>
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  )
}

function PageSetupDialog({ value, font, size, ro, onClose, onApply }: {
  value: PageSetup; font: string; size: number; ro: boolean
  onClose: () => void; onApply: (p: PageSetup, font: string, size: number) => void
}) {
  const [p, setP] = useState<PageSetup>(value)
  const [f, setF] = useState(font)
  const [s, setS] = useState(size)
  const mm = (k: keyof Margins) => (
    <label className="de-fld"><span>{k[0].toUpperCase() + k.slice(1)}</span>
      <input type="number" min={0} max={100} step={0.5} value={Math.round(p.margins_mm[k] / 10 * 100) / 100} disabled={ro}
        onChange={(e) => setP({ ...p, margins_mm: { ...p.margins_mm, [k]: Math.max(0, Math.min(10, Number(e.target.value) || 0)) * 10 } })} />
      <em>cm</em></label>
  )
  return (
    <Modal title="Page setup" onClose={onClose}>
      <div className="de-fgrid">
        <label className="de-fld"><span>Paper size</span>
          <select value={p.size in SIZES ? p.size : 'custom'} disabled={ro} onChange={(e) => setP({ ...p, size: e.target.value })}>
            <option value="A4">A4 (21 × 29.7 cm)</option><option value="Letter">Letter (8.5 × 11 in)</option>
            <option value="Legal">Legal (8.5 × 14 in)</option>
            {!(p.size in SIZES) && <option value="custom">Custom ({Math.round(p.width_mm || 0)} × {Math.round(p.height_mm || 0)} mm)</option>}
          </select></label>
        <div className="de-fld"><span>Orientation</span>
          <div className="de-seg">
            {(['portrait', 'landscape'] as const).map((o) => (
              <button key={o} type="button" className={p.orientation === o ? 'on' : ''} disabled={ro} onClick={() => setP({ ...p, orientation: o })}>
                {o === 'portrait' ? 'Portrait' : 'Landscape'}</button>))}
          </div></div>
      </div>
      <div className="de-sub">Margins</div>
      <div className="de-fgrid four">{mm('top')}{mm('bottom')}{mm('left')}{mm('right')}</div>
      <div className="de-sub">Default text</div>
      <div className="de-fgrid">
        <label className="de-fld"><span>Font</span>
          <select value={f} disabled={ro} onChange={(e) => setF(e.target.value)}>
            {!FONTS.includes(f) && <option value={f}>{f}</option>}
            {FONTS.map((x) => <option key={x} value={x}>{x}</option>)}
          </select></label>
        <label className="de-fld"><span>Size</span>
          <select value={s} disabled={ro} onChange={(e) => setS(Number(e.target.value))}>
            {!FONT_SIZES.includes(s) && <option value={s}>{s}</option>}
            {FONT_SIZES.map((x) => <option key={x} value={x}>{x} pt</option>)}
          </select></label>
      </div>
      <div className="de-mfoot">
        <button className="btn sm ghost" onClick={onClose}>Cancel</button>
        {!ro && <button className="btn sm" onClick={() => onApply(p, f, s)}>Apply</button>}
      </div>
    </Modal>
  )
}

function CommentCard({ c, active, draft, canEdit, me, onJump, onSave, onCancel, onReply, onResolve }: {
  c: Thread; active: boolean; draft: boolean; canEdit: boolean; me: string
  onJump: () => void; onSave: (t: string) => void; onCancel: () => void; onReply: (t: string) => void; onResolve: () => void
}) {
  const [text, setText] = useState(c.text)
  const [reply, setReply] = useState('')
  const when = c.created ? new Date(c.created) : null
  return (
    <div className={`de-cc${active ? ' on' : ''}`} onClick={onJump}>
      <div className="de-cc-h">
        <span className="de-av">{(c.author || me).slice(0, 1).toUpperCase()}</span>
        <div><b>{c.author || me}</b>{when && !isNaN(+when) && <small>{when.toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</small>}</div>
        {canEdit && !draft && <button type="button" className="de-cc-r" title="Resolve" onClick={(e) => { e.stopPropagation(); onResolve() }}>✓</button>}
      </div>
      {draft ? (
        <div onClick={(e) => e.stopPropagation()}>
          <textarea className="de-in" autoFocus rows={3} value={text} onChange={(e) => setText(e.target.value)} placeholder="Comment" />
          <div className="de-mfoot">
            <button className="btn sm ghost" onClick={onCancel}>Cancel</button>
            <button className="btn sm" disabled={!text.trim()} onClick={() => onSave(text.trim())}>Comment</button>
          </div>
        </div>
      ) : <p>{c.text}</p>}
      {c.replies.map((r, i) => <div key={i} className="de-cc-rep"><b>{r.author}</b> {r.text}</div>)}
      {!draft && canEdit && (active || c.replies.length > 0) && (
        <div className="de-cc-reply" onClick={(e) => e.stopPropagation()}>
          <input className="de-in" value={reply} placeholder="Reply" aria-label="Reply" onChange={(e) => setReply(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && reply.trim()) { onReply(reply.trim()); setReply('') } }} />
        </div>
      )}
    </div>
  )
}
