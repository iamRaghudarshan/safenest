import { useCallback, useEffect, useRef, useState } from 'react'
import { SmartAlbums } from '../SmartAlbums'
import { api, errorMessage } from '../api'
import { useNav, useOverlayBack } from '../nav'
import { useAuth } from '../auth'
import { useToast } from '../toast'
import { useUpload } from '../upload'
import { TopBar, Spinner, Empty, Sheet, Field, Dropdown, MoreMenu, ActIc, NameDialog, NameIc, SelAct } from '../ui'
import { PullToRefresh } from '../PullToRefresh'
import { Zoomable, type ZoomControls } from '../Zoomable'
import { PhotoIndexCard } from '../PhotoIndex'
import { PhotoTimeline, type TimelineGroup } from './PhotoTimeline'
import { BinView } from './BinView'
import { DiskPath, WhereOnComputer } from './driveKit'
import { IcImage } from '../icons'
import { fmtDate, fmtDateTime } from '../format'
import { formatBytes } from '../maintenance'
import { shareFile, shareFiles, safeFilename, MAX_SHARE_FILES } from '../share'
import type {
  Photo, PhotoInfo, PersonSummary, MemoryGroup, DuplicatesData, DuplicateGroup, AlbumSummary,
  AlbumRule, PhotoEdit, PhotoMark, IndexStatus,
} from '../types'
import { appName } from '../branding'
import { GalleryCollections, type CollectionTarget } from './GalleryCollections'
import { SuggestionEditor, canEdit as canEditSuggestion, type Suggestion } from './SuggestionEditor'
import { clearOpenTarget, openTargetQuery } from '../openTarget'

type Tab = 'home' | 'all' | 'fav' | 'albums' | 'people' | 'places' | 'memories' | 'archive'
  // Reached from Collections only, so they carry no chip of their own.
  | 'videos' | 'shots' | 'recent'

// Both buttons are <label for> pointing here, so the tap opens the picker as the
// click's own default action rather than through a scripted .click().
const FILE_INPUT_ID = 'gallery-file-input'
const DIR_INPUT_ID = 'gallery-folder-input'
// The album view's own picker, so photos can be uploaded straight into an album.
const ALBUM_INPUT_ID = 'album-file-input'

// Stands in for the `accept` attribute the input deliberately does not have.
//
// Type first, extension second: iOS often reports an empty type for HEIC picked
// out of the photo library, so trusting `type` alone would throw away exactly the
// files a phone backup is made of.
const IMAGE_EXT = /\.(jpe?g|png|gif|webp|bmp|tiff?|heic|heif|avif|dng)$/i
// Videos too, now that uploads go up in resumable pieces: a single request
// could never carry a phone video past Cloudflare's 100 MB limit, which is
// why the web app used to turn them away. The server stores them as the
// phone's backup does; these are the containers it recognises.
const VIDEO_EXT = /\.(mp4|mov|m4v|3gp|mkv|webm|avi|wmv)$/i
const looksLikeImage = (f: File) =>
  f.type.startsWith('image/') || f.type.startsWith('video/')
  || IMAGE_EXT.test(f.name) || VIDEO_EXT.test(f.name)

// How many photos to ask an iPhone for at once.
//
// Measured on a real device: about 20 come through fine, 100+ leaves the system
// picker spinning and it never closes — identically in a Safari tab and in the
// Home-Screen app, so this is not the standalone copy's smaller memory budget.
// It is how many files iOS will prepare for a web page at all.
//
// Nothing in a web page can raise that ceiling or cap the picker's selection:
// there is no API for either. So the honest thing is to ask for a number that
// works and make repeating it painless, rather than offer a "select all" that
// hangs the phone. 50 sits well under where it failed without making a large
// library take all day.
const IOS_BATCH = 50
const isIOS = typeof navigator !== 'undefined'
  && (/iPad|iPhone|iPod/.test(navigator.userAgent)
      // iPadOS reports itself as a Mac; the touch points give it away.
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1))

export default function Gallery() {
  const { back, canBack, takeIntent } = useNav()
  const { can } = useAuth()
  const toast = useToast()
  const fileRef = useRef<HTMLInputElement>(null)
  // One picker, two intentions. There used to be a second hidden input purely so
  // the two could say different things afterwards; remembering which button was
  // pressed does the same job without a duplicate control to keep in step.
  const backupIntent = useRef(false)
  const dirRef = useRef<HTMLInputElement>(null)
  const u = useUpload()
  const PAGE = 150
  const [photos, setPhotos] = useState<Photo[]>([])
  const [total, setTotal] = useState(0)
  // How many of `total` are videos (sent with the first page), so the header
  // reads "1,822 photos · 212 videos" rather than calling everything a photo.
  const [videos, setVideos] = useState<number | null>(null)
  const dropVideos = (gone: Set<number>) => {
    const n = photos.filter((x) => gone.has(x.id) && x.kind === 'video').length
    if (n) setVideos((v) => (v == null ? v : Math.max(0, v - n)))
  }
  const [loading, setLoading] = useState(true)
  const [more, setMore] = useState(false)
  const [tab, setTab] = useState<Tab>('home')
  const [newAlbum, setNewAlbum] = useState(false)
  // Bumped when a suggested album is accepted. AlbumsGrid loads its own list, so
  // changing its key is the honest way to make it refetch without threading a
  // callback down through it.
  const [albumsRev, setAlbumsRev] = useState(0)
  const [view, setView] = useState<Photo | null>(null)
  // Multi-select. A Set because membership is tested once per rendered
  // tile on every scroll frame, and an array would make that O(n) each.
  const [sel, setSel] = useState<Set<number>>(() => new Set())
  const [albumPick, setAlbumPick] = useState<number[] | null>(null)
  const [person, setPerson] = useState<PersonSummary | null>(null) // drill-into a person
  const [album, setAlbum] = useState<AlbumSummary | null>(null)    // drill-into an album
  // A person or album picked in search opens straight into it.
  useEffect(() => {
    const p = openTargetQuery('gallery-person'), al = openTargetQuery('gallery-album')
    if (p) {
      clearOpenTarget()
      api<{ people: PersonSummary[] }>('/api/people?limit=200')
        .then((d) => { const hit = d.people.find((x) => String(x.id) === p); if (hit) setPerson(hit) }).catch(() => {})
    } else if (al) {
      clearOpenTarget()
      api<{ albums: AlbumSummary[] }>('/api/gallery/albums')
        .then((d) => { const hit = d.albums.find((x) => String(x.id) === al); if (hit) setAlbum(hit) }).catch(() => {})
    }
  }, [])
  // drill-into a place. Only the centre and the name are carried: the radius
  // is the server's, and inventing one here would show a different set from
  // the one the tile counted.
  const [place, setPlace] = useState<{ near: string; label: string } | null>(null)
  const [trashOpen, setTrashOpen] = useState(false)
  const [dupOpen, setDupOpen] = useState(false)
  // A backup in progress across several picks — see IOS_BATCH.
  const [backupRun, setBackupRun] = useState<{ rounds: number; photos: number } | null>(null)
  // What the queue is doing while it is being built. The UploadBar owns progress
  // once there is a queue to report on, but walking a 500-photo selection takes
  // seconds before the first item exists, and that silence is what people read
  // as the button having failed.
  const [queueStatus, setQueueStatus] = useState<string | null>(null)
  const [dupMode, setDupMode] = useState<'exact' | 'similar'>('exact')
  const canEdit = can('gallery')

  // Typing filters the grid, but each keystroke must not become a request. The
  // committed term lags the field by a beat and is what the loader actually uses.
  const [typed, setTyped] = useState('')
  const [query, setQuery] = useState('')
  // Two ways to search: by what a photo is CALLED, or by what is IN it.
  const [smart, setSmart] = useState(false)
  const [index, setIndex] = useState<IndexStatus | null>(null)
  useEffect(() => {
    const t = window.setTimeout(() => setQuery(typed.trim()), 300)
    return () => window.clearTimeout(t)
  }, [typed])

  // deep-link from another screen (e.g. Profile) to open the finder in a given mode
  useEffect(() => {
    const it = takeIntent()
    if (it === 'duplicates') { setDupMode('exact'); setDupOpen(true) }
    else if (it === 'similar') { setDupMode('similar'); setDupOpen(true) }
  }, [takeIntent])
  const isFav = tab === 'fav'
  const isArchive = tab === 'archive'
  // What the indexer found in these photos. Only categories that real
  // photos matched — offering "desert" to somebody with no desert
  // pictures is how a category browser becomes a list of dead ends.
  const [cats, setCats] = useState<{ label: string; count: number }[]>([])
  const [cat, setCat] = useState('')
  const offsetRef = useRef(0)   // next row to fetch
  const doneRef = useRef(false) // no more pages
  const busyRef = useRef(false) // a fetch is in flight

  // Paginated fetch. reset=true starts a fresh page 0 (used on mount, tab switch,
  // pull-to-refresh); reset=false appends the next page for infinite scroll.
  // A reset must never be skipped and a superseded reply must never land. It
  // used to be `if (busy) return` for both, so changing the tab or the search
  // while a page was still loading dropped the new request entirely, and the
  // old reply then filled the grid with photos for the PREVIOUS filter.
  const genRef = useRef(0)
  const load = useCallback(async (reset: boolean, silent = false) => {
    if (!reset && (busyRef.current || doneRef.current)) return
    const gen = reset ? ++genRef.current : genRef.current
    busyRef.current = true
    const off = reset ? 0 : offsetRef.current
    if (reset && !silent) setLoading(true)
    if (!reset) setMore(true)
    try {
      const p = new URLSearchParams({ offset: String(off), limit: String(PAGE) })
      if (isFav) p.set('fav', '1')
      // The Archive tab asks for archived photos; every other view gets the
      // default, which excludes them. Search is deliberately unaffected —
      // archiving hides a photo from the timeline, it does not hide it from
      // somebody looking for it.
      if (isArchive) p.set('archived', '1')
      if (tab === 'videos') p.set('kind', 'videos')
      if (tab === 'shots') p.set('kind', 'screenshots')
      if (tab === 'recent') p.set('sort', 'added')
      if (cat) p.set('label', cat)
      if (query) p.set('q', query)
      if (query && smart) p.set('smart', '1')
      const d = await api<{ items: Photo[]; total: number; videos?: number }>(`/api/gallery?${p}`)
      if (gen !== genRef.current) return
      setTotal(d.total)
      if (off === 0) setVideos(typeof d.videos === 'number' ? d.videos : null)
      setPhotos((prev) => (reset ? d.items : [...prev, ...d.items]))
      offsetRef.current = off + d.items.length
      doneRef.current = d.items.length < PAGE
    } catch { /* ignore */ }
    finally {
      if (gen === genRef.current) { setLoading(false); setMore(false); busyRef.current = false }
    }
  }, [isFav, isArchive, tab, cat, query, smart])

  // (re)load page 0 whenever the tab (all ↔ fav) or the search term changes
  useEffect(() => { offsetRef.current = 0; doneRef.current = false; load(true) }, [load])

  useEffect(() => {
    api<{ items: { label: string; count: number }[] }>('/api/gallery/labels')
      .then((d) => setCats(d.items || []))
      .catch(() => setCats([]))
  }, [photos.length === 0])

  // silent reload for pull-to-refresh (keeps the grid on screen)
  const refresh = useCallback(async () => {
    offsetRef.current = 0; doneRef.current = false; await load(true, true)
  }, [load])

  // refresh the grid as each upload batch completes. Through a ref: the
  // subscription is made once, and calling the FIRST render's `refresh` meant
  // an upload finishing while on Favourites or a search reloaded the grid with
  // the original filter (all photos) under the wrong tab.
  const refreshRef = useRef(refresh); refreshRef.current = refresh
  useEffect(() => u.onBatchDone(() => refreshRef.current()), []) // eslint-disable-line react-hooks/exhaustive-deps

  async function pick(files: FileList | File[] | null, backup = false) {
    const all = files ? Array.from(files) : []
    if (!all.length) return   // the picker was dismissed; nothing happened, say nothing
    // The input carries no `accept`, deliberately — see the note on it — so the
    // filtering it would have done happens here instead.
    const arr = all.filter(looksLikeImage)
    const notPhotos = all.length - arr.length
    if (!arr.length) {
      toast(notPhotos === 1 ? 'That is not a photo or video' : 'None of those are photos or videos')
      return
    }
    if (notPhotos > 0) {
      toast(`Skipped ${notPhotos} item${notPhotos === 1 ? '' : 's'} that ${notPhotos === 1 ? 'is' : 'are'} not a photo or video`)
    }
    const n = arr.length
    const plural = n === 1 ? '' : 's'
    setQueueStatus(`Reading ${n.toLocaleString()} photo${plural}…`)
    try {
      // Handed over in chunks so the upload manager starts sending — and the
      // progress bar appears — while the rest of the selection is still being
      // walked. `persist` is decided here from the WHOLE selection, because each
      // chunk on its own looks small enough to be worth persisting and the point
      // of the budget is that a big backup persists nothing.
      const CHUNK = 30
      const persist = n <= CHUNK
      let queued = 0
      for (let i = 0; i < arr.length; i += CHUNK) {
        queued += await u.enqueue(arr.slice(i, i + CHUNK), { persist })
        setQueueStatus(`${queued.toLocaleString()} of ${n.toLocaleString()} photo${plural} queued…`)
      }
      const skipped = n - queued
      if (queued === 0) {
        toast(`Already here — all ${n.toLocaleString()} photo${plural} had been uploaded before`)
        return
      }
      // One sentence, because four toasts in a row for one tap is not four times
      // the reassurance.
      const also = skipped > 0 ? `; ${skipped.toLocaleString()} already here` : ''
      toast(backup
        ? `Backing up ${queued.toLocaleString()} photo${queued === 1 ? '' : 's'}${also} — carry on, it runs in the background`
        : `Queued ${queued.toLocaleString()} photo${queued === 1 ? '' : 's'} for upload${also}`)
      // A backup is a series of picks, not one. Keeping a running total is what
      // makes doing it in batches feel like one job rather than starting over.
      if (backup) {
        setBackupRun((r) => ({ rounds: (r?.rounds ?? 0) + 1,
                               photos: (r?.photos ?? 0) + queued }))
      }
    } finally {
      setQueueStatus(null)
    }
  }

  async function toggleFav(p: Photo) {
    await api(`/api/gallery/${p.id}/favourite`, { method: 'POST' })
    setPhotos((ps) => ps.map((x) => x.id === p.id ? { ...x, is_favourite: x.is_favourite ? 0 : 1 } : x))
    setView((v) => v && v.id === p.id ? { ...v, is_favourite: v.is_favourite ? 0 : 1 } : v)
  }

  async function trash(p: Photo) {
    await api(`/api/gallery/${p.id}`, { method: 'DELETE' })
    dropVideos(new Set([p.id]))
    setPhotos((ps) => ps.filter((x) => x.id !== p.id)); setTotal((t) => Math.max(0, t - 1))
    offsetRef.current = Math.max(0, offsetRef.current - 1)
    setView(null); toast('Moved to trash')
  }

  const clearSel = () => setSel(new Set())

  function toggleSel(p: Photo) {
    setSel((cur) => {
      const next = new Set(cur)
      if (next.has(p.id)) next.delete(p.id)
      else next.add(p.id)
      return next
    })
  }

  function selectDay(ids: number[], on: boolean) {
    setSel((cur) => {
      const next = new Set(cur)
      for (const id of ids) {
        if (on) next.add(id)
        else next.delete(id)
      }
      return next
    })
  }

  /** Hand the whole selection to the device's share sheet.
   *
   *  Uses what is already on screen rather than asking the server again: the
   *  timeline holds every selected photo's signed URL, and a second fetch to
   *  rebuild a list we already have would only add a delay before the sheet
   *  opens — which on iOS is exactly what costs the gesture. */
  async function shareSelected() {
    const chosen = shown.filter((p) => sel.has(p.id)).slice(0, MAX_SHARE_FILES)
    if (!chosen.length) return
    const missed = sel.size - chosen.length
    try {
      const how = await shareFiles(chosen.map((p) => ({
        url: p.url,
        filename: safeFilename(p.caption || `photo-${p.id}`,
                               p.kind === 'video' ? 'mp4' : 'jpg'),
      })))
      if (how === 'downloaded') toast(`${chosen.length} saved to your device`)
      // Said only when it applies, and said plainly: silently sharing 20 of
      // 50 is how somebody sends half an album without noticing.
      if (missed > 0 && how !== 'cancelled') {
        toast(`Shared the first ${chosen.length} — ${missed} more were not included`)
      }
      if (how !== 'cancelled') clearSel()
    } catch { toast('Could not share those') }
  }

  // One request for the whole selection rather than one per photo — see the
  // note on POST /api/gallery/bulk. The local state is then patched to match
  // instead of refetching, so a selection of two hundred does not throw the
  // scroll position back to the top of the library.
  // Archive is its own endpoint rather than another `bulk` action: it is not
  // a kind of delete, and putting it in the same switch is how the two end up
  // sharing a confirmation nobody reads.
  async function archiveSelected(on: boolean) {
    const ids = [...sel]
    if (!ids.length) return
    try {
      await api('/api/gallery/archive/bulk', { method: 'POST', body: { ids, archived: on } })
    } catch (e) { toast(errorMessage(e)); return }
    const gone = new Set(ids)
    dropVideos(gone)
    setPhotos((ps) => ps.filter((x) => !gone.has(x.id)))
    setTotal((t) => Math.max(0, t - ids.length))
    offsetRef.current = Math.max(0, offsetRef.current - ids.length)
    toast(on
      ? (ids.length === 1 ? 'Archived' : `${ids.length} archived`)
      : (ids.length === 1 ? 'Back in your timeline' : `${ids.length} back in your timeline`))
    clearSel()
  }

  async function bulk(action: 'favourite' | 'unfavourite' | 'trash') {
    const ids = [...sel]
    if (!ids.length) return
    try {
      await api('/api/gallery/bulk', { method: 'POST', body: { ids, action } })
    } catch (e) {
      toast(errorMessage(e)); return
    }
    if (action === 'trash') {
      const gone = new Set(ids)
      dropVideos(gone)
      setPhotos((ps) => ps.filter((x) => !gone.has(x.id)))
      setTotal((t) => Math.max(0, t - ids.length))
      offsetRef.current = Math.max(0, offsetRef.current - ids.length)
      toast(ids.length === 1 ? 'Moved to trash' : `${ids.length} moved to trash`)
    } else {
      const on = action === 'favourite' ? 1 : 0
      const hit = new Set(ids)
      setPhotos((ps) => ps.map((x) => hit.has(x.id) ? { ...x, is_favourite: on } : x))
      toast(on ? `${ids.length} favourited` : `${ids.length} unfavourited`)
    }
    clearSel()
  }

  // person drill-down is its own screen
  if (person) return <PersonView person={person} onBack={() => setPerson(null)} onOpen={setView} view={view} setView={setView}
    toggleFav={toggleFav} trash={trash} canEdit={canEdit} />

  // album drill-down is its own screen
  if (album) return <AlbumView album={album} onBack={() => setAlbum(null)} canEdit={canEdit} />

  // so is a place
  if (place) return <PlaceView place={place} onBack={() => setPlace(null)} onOpen={setView}
    view={view} setView={setView} toggleFav={toggleFav} trash={trash} canEdit={canEdit} />

  // trash is its own screen; restoring reloads the main grid
  if (trashOpen) return <TrashView onBack={() => { setTrashOpen(false); refresh() }} canEdit={canEdit} />

  // duplicate finder is its own screen; resolving reloads the main grid
  if (dupOpen) return <DuplicatesView initialMode={dupMode} onBack={(changed) => { setDupOpen(false); if (changed) refresh() }} canEdit={canEdit} />

  // The whole library as one zip, streamed by the computer (gallery.py
  // /export/dl), so its size is limited only by the disk it is saved to.
  async function downloadAllPhotos() {
    try {
      const r = await api<{ url: string }>('/api/gallery/export/link', { method: 'POST', body: {} })
      const a = document.createElement('a')
      a.href = r.url; a.download = ''; document.body.appendChild(a); a.click(); a.remove()
      toast('Downloading all your photos and videos as one zip')
    } catch (e) { toast(errorMessage(e)) }
  }

  const shown = photos // server already filters favourites when the ★ tab is active
  const headerRight = (
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      {/* "Photos not read yet" lives up here, so the toolbar below stays one line. */}
      {(tab === 'all' || tab === 'fav' || tab === 'archive' || tab === 'home') && <span className="ph-idx band-idx"><PhotoIndexCard onStatus={setIndex} /></span>}
      {/* Order, as on Files: bin, ⋯, then the main action last. */}
      <Dropdown tone="#7c3aed" className="new-menu"
        trigger={(open, toggle) => (
          <button className="fb-btn" onClick={toggle} aria-expanded={open}>{ActIc.download} Download all</button>
        )}>
        {(close) => <>
          <button className="dd-item mm-item" onClick={() => { close(); void downloadAllPhotos() }}><span className="mm-row">{ActIc.download}<span>Download all as zip</span></span><small>Every photo and video, in year folders</small></button>
          <div role="separator" style={{ height: 1, background: 'var(--line, #e2e8f0)', margin: '4px 0' }} />
          <WhereOnComputer />
        </>}
      </Dropdown>
      <button className="fb-btn" onClick={() => setTrashOpen(true)}>{ActIc.bin} Bin</button>
      {canEdit && <MoreMenu label="More photo tools" items={[
        { label: 'Find duplicates', icon: <IcDuplicate className="ic" />, hint: 'Same photo saved twice', onClick: () => setDupOpen(true) },
      ]} />}
      {canEdit && (
        <label className="fb-new ph-upload" htmlFor={FILE_INPUT_ID} role="button" tabIndex={0}
          onClick={() => { backupIntent.current = false }}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); backupIntent.current = false; fileRef.current?.click() } }}>
          {ActIc.upload} Upload
        </label>
      )}
    </div>
  )

  // Keyboard fallback only. A pointer tap goes to the <label>, which hands the
  // browser the activation directly — see the note on the input.
  function openPicker(backup: boolean) {
    backupIntent.current = backup
    fileRef.current?.click()
  }

  const pickerKeys = (backup: boolean) => (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openPicker(backup) }
  }

  const countLabel = query
    ? `${total.toLocaleString()} match${total === 1 ? '' : 'es'}`
    : isFav
      ? `${total} favourite${total === 1 ? '' : 's'}`
      : mediaCount(total, videos)
  const searchable = tab === 'all' || tab === 'fav' || tab === 'archive'
    || tab === 'videos' || tab === 'shots' || tab === 'recent'
  const extraTab = HIDDEN_TABS.find((t) => t.k === tab)
  function openCollection(t: CollectionTarget) {
    if (t === 'smart') { setSmart(true); setTab('all'); return }
    setSmart(false); setTab(t)
  }

  return (
    <div className="screen mod-screen media-screen" style={{ '--mod': 'var(--c-gallery)' } as React.CSSProperties}>
      {/* The Media banner, the same shape as Files: name and count, one big
          search, then the bin, ⋯ and Upload. */}
      <section className="files-band media-band">
        {canBack && <button className="fb-back" onClick={back} aria-label="Back">‹</button>}
        <div className="fb-title">
          <span className="fb-ic"><IcImage /></span>
          <div><h1>Media</h1><span>{countLabel}</span></div>
        </div>
        {searchable ? (
          <label className="fb-search">
            <span aria-hidden="true" style={{ fontSize: 15 }}>{smart ? '✨' : <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>}</span>
            <input value={typed} onChange={(e) => setTyped(e.target.value)} type="search"
              enterKeyHint="search" autoComplete="off" autoCorrect="off" autoCapitalize="none"
              placeholder={smart ? 'Describe the photo — beach, cake, my dog'
                                 : 'Search people, places, albums, years'}
              aria-label="Search photos" />
            {!!typed && <button className="fb-clear" onClick={() => setTyped('')} aria-label="Clear search">✕</button>}
          </label>
        ) : <span style={{ flex: 1 }} />}
        {headerRight}
      </section>

      {/* Selection bar. Replaces nothing and hides nothing — it sits over the
          header only while something is selected, which is the one time the
          normal header controls are not what anybody is reaching for. */}
      {sel.size > 0 && (
        <div className="selbar">
          <button className="selbar-x" onClick={clearSel} aria-label="Clear selection" title="Clear selection">{ActIc.close}</button>
          <span className="selbar-n">{sel.size} selected</span>
          <span className="selbar-sep" />
          <SelAct icon={ActIc.share} label="Share" onClick={shareSelected} />
          <SelAct icon={ActIc.albumAdd} label="Add to album" onClick={() => setAlbumPick([...sel])} />
          <SelAct icon={ActIc.star} label="Favourite" onClick={() => bulk('favourite')} />
          <SelAct icon={isArchive ? ActIc.restore : ActIc.archive} label={isArchive ? 'Unarchive' : 'Archive'} onClick={() => archiveSelected(!isArchive)} />
          {canEdit && <SelAct icon={ActIc.trash} label="Delete" danger onClick={() => bulk('trash')} />}
        </div>
      )}
      {/* ONE primary action. There were three here — add, back up, import a
          folder — all sharing the width equally, so on a phone each got a third
          of the screen and none of them read as the thing you came to do.
          "Back up" has gone: it opened a sheet that only explained how to pick
          a lot of photos at once, which is what this button already does, and
          the phone app backs up on its own now.

          The folder import stays because it is genuinely a different mechanism
          — it sidesteps the iOS picker entirely — but it sizes to its label
          rather than competing for half the row.

          They sit here rather than in the TopBar because on a phone the header
          had to shrink them to a size that was easy to miss and hard to hit. */}
      {/* One modern round + to add photos — no wide button, no folder-import row.
          A <label> so the file picker opens without the `accept` attribute (see
          the note on the input below). */}
      {canEdit && (
        <label className="fab" htmlFor={FILE_INPUT_ID} role="button" tabIndex={0}
          aria-label="Add photos" title="Add photos"
          onClick={() => { backupIntent.current = false }}
          onKeyDown={pickerKeys(false)}>
          {u.uploading ? '…' : '＋'}
        </label>
      )}
      {queueStatus && <div className="upload-inline" aria-live="polite">{queueStatus}</div>}
      {/* The next batch is one tap away and the running total is kept, so a
          library that has to arrive in fifties still reads as one job. */}
      {backupRun && !queueStatus && (
        <div className="upload-inline backup-run" aria-live="polite">
          <div>
            <b>{backupRun.photos.toLocaleString()} photo{backupRun.photos === 1 ? '' : 's'}</b>
            {' '}sent in {backupRun.rounds} batch{backupRun.rounds === 1 ? '' : 'es'}.
            {' '}Photos you have already sent are skipped, so it is safe to overlap.
          </div>
          <div className="backup-run-actions">
            <label className="btn sm" htmlFor={FILE_INPUT_ID} role="button" tabIndex={0}
              onClick={() => { backupIntent.current = true }}
              onKeyDown={pickerKeys(true)}>
              Choose the next {IOS_BATCH}
            </label>
            <button className="btn sm ghost" onClick={() => setBackupRun(null)}>
              Finished
            </button>
          </div>
        </div>
      )}
      {/* NO `accept` ATTRIBUTE. That is the whole point of this element.

          iPhone photos are HEIC. Given accept="image/*", iOS decides it must hand
          over something the web "understands" and transcodes every selected photo
          to JPEG before the picker will close. For a handful that is a pause; for
          the 200+ of a phone backup it is minutes of work inside the system
          picker, and in a Home-Screen app — which gets a tighter memory budget
          than a Safari tab — the picker simply never closes and the app is gone
          when you force-quit it. Reported exactly that way, and no amount of
          batching in here can touch it: this happens BEFORE the page is given the
          files, so none of our code has run yet.

          With no accept, iOS hands back the original HEIC untouched and closes
          immediately. The server decodes HEIC already (pillow-heif), so the
          conversion was being paid for on the one device least able to afford it,
          to produce something the backend re-encodes anyway.

          The cost is that the picker also offers files that are not photos, so
          `pick` filters them out. That is a cheap check on names we already hold,
          not minutes of transcoding on a phone.

          Do not "tidy" accept back in. Listing .heic/.heif explicitly is worse
          again — iOS then treats the control as an extension filter rather than
          "photos" and hands back a fraction of a large selection.

          THE BUTTONS ARE <label for> — the tap reaches this input itself and the
          browser opens the picker as the click's own default action. Calling
          .click() from JavaScript asks the browser to treat a synthetic event as
          a user gesture, and Safari is the strictest about when it will; a real
          label needs no such judgement. Keyboard activation still goes through
          openPicker, where a synthetic click is all there is.

          Off-screen rather than `hidden`/display:none, because a label cannot
          forward activation to a control the browser considers non-rendered. */}
      {/* A WHOLE FOLDER AT ONCE — the way round the iPhone picker rather than
          through it.

          iOS exports every selected photo to a temporary file before it hands the
          page anything, and that cost scales with the number picked: about twenty
          is fine, a hundred or more leaves the picker never closing. Local photos,
          no iCloud, no format conversion — measured on the reporter's phone. No
          web API raises that ceiling.

          But a phone plugged into a computer is just a folder, and this input asks
          for a folder rather than files, so the iOS picker is not involved at all.
          Thousands come through in one action, which is what "back up my whole
          gallery" actually needs.

          Not offered on iOS: Safari there has no webkitdirectory, and a button
          that silently does nothing is worse than one that is absent. */}
      {!isIOS && (
        <input ref={dirRef} id={DIR_INPUT_ID} type="file" multiple
          className="file-offscreen"
          // Not in React's typings; it is a real attribute on every browser that
          // matters here, and `directory` is the standards-track spelling.
          {...({ webkitdirectory: '', directory: '' } as Record<string, string>)}
          onChange={(e) => {
            const files = Array.from(e.target.files ?? [])
            e.currentTarget.value = ''
            backupIntent.current = true
            pick(files, true).catch(() => toast('That folder could not be read'))
          }} />
      )}
      <input ref={fileRef} id={FILE_INPUT_ID} type="file" multiple
        className="file-offscreen"
        onChange={(e) => {
          // Snapshot before resetting the input: clearing `value` empties its
          // FileList, so reading it afterwards hands `pick` nothing at all.
          const files = Array.from(e.target.files ?? [])
          const backup = backupIntent.current
          e.currentTarget.value = ''   // so picking the same photo again re-fires change
          pick(files, backup).catch(() => toast('Those photos could not be queued'))
        }} />

      {/* One toolbar, as in Google Photos: what you are looking at on the left;
          search, the search mode and the layout on the right. */}
      <div className="fb-chips">
        <div className="fb-chip-row" role="tablist" aria-label="Section">
          {[...PH_TABS, ...(extraTab ? [extraTab] : [])].map((t) => (
            <button key={t.k} role="tab" aria-selected={tab === t.k}
              className={`fb-chip${tab === t.k ? ' on' : ''}`} style={{ '--cc': t.c } as React.CSSProperties}
              onClick={() => setTab(t.k)}>
              {t.label}{tab === t.k && searchable && total > 0 && <em>{total > 9999 ? `${Math.round(total / 1000)}k` : total.toLocaleString()}</em>}
            </button>
          ))}
        </div>
        {searchable && (
          <div className="doc-tools ph-tools">
            {index?.models.clip && (
              <Dropdown tone="#7c3aed" label={smart ? 'What’s in it' : 'Names & tags'}>
                {(close) => <>
                  <button className={`dd-item${smart ? '' : ' on'}`} onClick={() => { setSmart(false); close() }}>
                    Names &amp; tags<small>People, albums, places and years</small>
                  </button>
                  <button className={`dd-item${smart ? ' on' : ''}`} onClick={() => { setSmart(true); close() }}>
                    ✨ What&rsquo;s in it<small>Describe the photo: beach, cake, my dog</small>
                  </button>
                </>}
              </Dropdown>
            )}
            {cats.length > 0 && (
              <Dropdown tone="#ea580c" active={!!cat} label={cat ? cat.replace(/\b\w/g, (c) => c.toUpperCase()) : 'Labels'}
                icon={<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 12l-8 8-9-9V3h8zM7.5 7.5h.01" /></svg>}>
                {(close) => (
                  <div className="dd-chips">
                    <button className={`chip${cat === '' ? ' on' : ''}`} onClick={() => { setCat(''); close() }}>All</button>
                    {cats.map((c) => (
                      <button key={c.label} className={`chip${cat === c.label ? ' on' : ''}`}
                        onClick={() => { setCat(cat === c.label ? '' : c.label); close() }}>
                        {c.label} <span className="chip-n">{c.count}</span>
                      </button>
                    ))}
                  </div>
                )}
              </Dropdown>
            )}
            {shown.length > 0 && <GroupSwitch />}
            {shown.length > 0 && <SizeMenu />}
          </div>
        )}
      </div>

      {/* Faces matching what's typed, the way Google Photos offers them. Tapping
          one opens that person rather than filtering the grid, because "photos of
          Amma" is a place you go, not a filter you sit in. */}
      {searchable && !smart && !!query && <PeopleSuggestions query={query} onOpen={setPerson} />}

      {tab === 'home' ? <>
          {canEdit && <Suggestions limit={1} onMore={() => setTab('albums')} onMade={() => { refresh(); setAlbumsRev(n => n + 1) }} />}
          <GalleryCollections rev={albumsRev} canEdit={canEdit} faceStyle={faceCrop}
            onTab={openCollection} onPerson={setPerson} onAlbum={setAlbum}
            onTrash={() => setTrashOpen(true)} onDuplicates={() => { setDupMode('exact'); setDupOpen(true) }}
            onNewAlbum={() => setNewAlbum(true)} />
          {newAlbum && <NameSheet title="New album" label="Album name" cta="Create"
            placeholder="Goa 2025, Receipts, Family…" onClose={() => setNewAlbum(false)}
            onSave={async (name) => {
              try {
                await api('/api/gallery/albums', { method: 'POST', body: { name } })
                setNewAlbum(false); setAlbumsRev((n) => n + 1); toast(`Album “${name}” created`)
              } catch (e) { toast(errorMessage(e, 'Could not create the album')) }
            }} />}
        </>
        : tab === 'albums' ? <><Suggestions onMade={() => { refresh(); setAlbumsRev(n => n + 1) }} /><SmartAlbums onCreated={() => setAlbumsRev(n => n + 1)} /><AlbumsGrid key={albumsRev} onOpen={setAlbum} canEdit={canEdit} /></>
        : tab === 'people' ? <PeopleGrid onOpen={setPerson} />
        : tab === 'places' ? <PlacesGrid onOpen={(near, label) => setPlace({ near, label })} />
        : tab === 'memories' ? <Memories onOpen={setView} />
        : (
          <>
          <PullToRefresh onRefresh={refresh}>
            {loading ? <Spinner />
              : shown.length === 0 ? (
                query
                  ? smart
                    ? <Empty icon="✨" title="Nothing matched that description"
                        hint={index && index.pending.clip >= index.photos
                          ? 'Your photos haven’t been read yet — that runs in the background and can take a few minutes.'
                          : `No photo looks like “${query}”. Try plainer words: cake, beach, car, document, dog.`} />
                    : <Empty icon="🔍" title="No matches" hint={`Nothing found for “${query}”. Try a person's name, an album, a year like 2024, or a month.`} />
                  : isFav
                    ? <Empty icon="★" title="No favourites yet" hint="Tap ☆ on a photo to save it here" />
                    : (
                      <Empty icon="🖼️" title="No photos yet"
                        hint={canEdit
                          ? (isIOS
                              ? 'Tap Add photos and choose as many as you like.'
                              : 'Tap Add photos, or use 🗂 Import a folder to bring a whole folder in at once.')
                          : undefined}
                        action={canEdit ? { label: '＋ Add photos', onClick: () => openPicker(false) } : undefined} />
                    )
              )
              : <>
                  <PhotoGrid photos={shown} onOpen={setView}
                    selected={sel} onToggle={toggleSel} onSelectDay={selectDay} />
                  <InfiniteSentinel onHit={() => load(false)} done={doneRef.current} loading={more}
                    shown={shown.length} total={total} />
                </>}
          </PullToRefresh>
          </>
        )}

      {view && <Lightbox photo={view} onClose={() => setView(null)} onFav={() => toggleFav(view)}
        onTrash={() => trash(view)} canEdit={canEdit} list={shown} onNavigate={setView} />}

      {albumPick && (
        <AlbumPickSheet photoIds={albumPick} inAlbums={[]}
          onClose={() => setAlbumPick(null)}
          onDone={() => { setAlbumPick(null); clearSel() }} />
      )}
    </div>
  )
}

/* ---------- Photo grid + lightbox ---------- */

// Watches a sentinel near the end of the grid; when it scrolls into view it asks
// for the next page. Shows a spinner while loading and a footer once every photo
// is loaded.
/**
 * A collection that pages, for the drill-downs.
 *
 * Both of them used to ask once and render whatever came back. AlbumView sent
 * `limit=300` and PersonView sent no limit at all, so each showed a prefix of a
 * larger collection and presented it as the whole thing — the header even read
 * "150 photos" off the array it had, which is the count of what was fetched and
 * not the count of what exists. A truncation nobody is told about is worse than
 * an error: there is nothing to notice.
 *
 * `total` comes from the server rather than from `items.length`, so the header
 * is right from the first page.
 */
const COLLECTION_PAGE = 150

/** "1,822 photos · 212 videos"; just the total when the split is unknown. */
export function mediaCount(total: number, videos: number | null): string {
  const n = (v: number, one: string) => `${v.toLocaleString()} ${one}${v === 1 ? '' : 's'}`
  if (videos == null) return n(total, 'photo')
  const photos = Math.max(0, total - videos)
  if (!videos) return n(photos, 'photo')
  if (!photos) return n(videos, 'video')
  return `${n(photos, 'photo')} · ${n(videos, 'video')}`
}

function usePagedPhotos(path: string) {
  const [items, setItems] = useState<Photo[] | null>(null)
  const [total, setTotal] = useState(0)
  const [videos, setVideos] = useState<number | null>(null)
  const [more, setMore] = useState(false)
  const offsetRef = useRef(0)
  const doneRef = useRef(false)
  const busyRef = useRef(false)

  // Same rule as the main grid: a reload is never skipped because a page is in
  // flight, and a superseded reply is discarded rather than appended.
  const genRef = useRef(0)
  const load = useCallback(async (reset: boolean) => {
    if (!reset && (busyRef.current || doneRef.current)) return
    const gen = reset ? ++genRef.current : genRef.current
    busyRef.current = true
    const off = reset ? 0 : offsetRef.current
    if (!reset) setMore(true)
    try {
      // These paths carry a query string as often as not (`?album=3`), so the
      // separator is worked out rather than assumed.
      const sep = path.includes('?') ? '&' : '?'
      const d = await api<{ items: Photo[]; total?: number; videos?: number }>(
        `${path}${sep}offset=${off}&limit=${COLLECTION_PAGE}`)
      if (gen !== genRef.current) return
      setTotal(typeof d.total === 'number' ? d.total : (off + d.items.length))
      if (off === 0) setVideos(typeof d.videos === 'number' ? d.videos : null)
      setItems((prev) => (reset || !prev ? d.items : [...prev, ...d.items]))
      offsetRef.current = off + d.items.length
      doneRef.current = d.items.length < COLLECTION_PAGE
    } catch {
      if (gen !== genRef.current) return
      if (reset) setItems([])
      doneRef.current = true
    } finally {
      if (gen === genRef.current) { setMore(false); busyRef.current = false }
    }
  }, [path])

  const reload = useCallback(() => {
    offsetRef.current = 0; doneRef.current = false; load(true)
  }, [load])
  useEffect(() => { reload() }, [reload])

  return {
    items, total, videos, more, reload,
    done: doneRef.current,
    loadMore: () => load(false),
    // Removing one from the album should not cost a round trip, but the total
    // has to come down with it or the footer keeps promising a photo that is
    // no longer there.
    drop: (id: number) => {
      if (items?.some((x) => x.id === id && x.kind === 'video')) {
        setVideos((v) => (v == null ? v : Math.max(0, v - 1)))
      }
      setItems((xs) => xs?.filter((x) => x.id !== id) ?? null)
      setTotal((t) => Math.max(0, t - 1))
      offsetRef.current = Math.max(0, offsetRef.current - 1)
    },
    // For changes that do not alter the count — favouriting, mostly.
    patch: (id: number, f: (p: Photo) => Photo) =>
      setItems((xs) => xs?.map((x) => (x.id === id ? f(x) : x)) ?? null),
  }
}

function InfiniteSentinel({ onHit, done, loading, shown, total }: {
  onHit: () => void; done: boolean; loading: boolean; shown: number; total: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const cb = useRef(onHit); cb.current = onHit
  useEffect(() => {
    if (done) return
    const el = ref.current
    if (!el) return
    const io = new IntersectionObserver((es) => { if (es[0].isIntersecting) cb.current() }, { rootMargin: '800px' })
    io.observe(el)
    return () => io.disconnect()
  }, [done, shown])
  if (done) return <div className="grid-foot">All {total.toLocaleString()} loaded</div>
  return (
    <div ref={ref} className="grid-foot">
      <span className="spinner sm" style={{ margin: '14px auto' }} />
      {loading ? `Loading… ${shown.toLocaleString()} of ${total.toLocaleString()}` : ''}
    </div>
  )
}

// How densely the grid is laid out — remembered across visits and shared by every
// grid on the screen (a change in the header re-lays the album and person views too).
type GView = 'list' | 'small' | 'grid' | 'large'
function useGView(): [GView, (m: GView) => void] {
  const read = (): GView => { const v = localStorage.getItem('gallery.view') as GView | null; return v && v !== 'list' ? v : 'grid' }
  const [m, setM] = useState<GView>(read)
  useEffect(() => {
    const h = () => setM(read())
    window.addEventListener('gview', h)
    return () => window.removeEventListener('gview', h)
  }, [])
  return [m, (v: GView) => { localStorage.setItem('gallery.view', v); window.dispatchEvent(new Event('gview')) }]
}

// How the timeline is grouped — by day, month or year — remembered like the size.
function useGroup(): [TimelineGroup, (g: TimelineGroup) => void] {
  const read = (): TimelineGroup => {
    try { const v = localStorage.getItem('gallery.group'); return v === 'month' || v === 'year' ? v : 'day' } catch { return 'day' }
  }
  const [g, setG] = useState<TimelineGroup>(read)
  useEffect(() => {
    const h = () => setG(read())
    window.addEventListener('ggroup', h)
    return () => window.removeEventListener('ggroup', h)
  }, [])
  return [g, (v: TimelineGroup) => {
    try { localStorage.setItem('gallery.group', v) } catch { /* private mode: just this visit */ }
    window.dispatchEvent(new Event('ggroup'))
  }]
}

/** Day / Month / Year, as one segmented switch. */
function GroupSwitch() {
  const [g, set] = useGroup()
  const opts: { k: TimelineGroup; label: string }[] = [{ k: 'day', label: 'Days' }, { k: 'month', label: 'Months' }, { k: 'year', label: 'Years' }]
  return (
    <div className="ph-group" role="group" aria-label="Group photos by">
      {opts.map((o) => (
        <button key={o.k} className={g === o.k ? 'on' : ''} aria-pressed={g === o.k} onClick={() => set(o.k)}>{o.label}</button>
      ))}
    </div>
  )
}

/** Media's sections, each in its own colour. */
const PH_TABS: { k: Tab; label: string; c: string }[] = [
  { k: 'home', label: 'Collections', c: '#0d9488' },
  { k: 'all', label: 'All', c: '#2563eb' }, { k: 'fav', label: 'Favourites', c: '#d97706' },
  { k: 'albums', label: 'Albums', c: '#7c3aed' }, { k: 'people', label: 'People', c: '#db2777' },
  { k: 'places', label: 'Places', c: '#0d9488' }, { k: 'memories', label: 'Memories', c: '#ea580c' },
  { k: 'archive', label: 'Archive', c: '#475569' },
]

/** Opened from Collections; a chip appears for them only while open. */
const HIDDEN_TABS: { k: Tab; label: string; c: string }[] = [
  { k: 'videos', label: 'Videos', c: '#be123c' }, { k: 'shots', label: 'Screenshots', c: '#8b5cf6' },
  { k: 'recent', label: 'Recently added', c: '#2563eb' },
]

/** Photo size as a compact menu rather than a row of icon buttons. */
function SizeMenu() {
  const [mode, set] = useGView()
  const opts: { k: GView; label: string }[] = [{ k: 'small', label: 'Small' }, { k: 'grid', label: 'Medium' }, { k: 'large', label: 'Large' }]
  const now = opts.find((o) => o.k === mode)?.label || 'Medium'
  return (
    <Dropdown tone="#0d9488" label={now}
      icon={<svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor" aria-hidden="true"><path d="M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z" /></svg>}>
      {(close) => <>{opts.map((o) => (
        <button key={o.k} className={`dd-item${mode === o.k ? ' on' : ''}`} onClick={() => { set(o.k); close() }}>{o.label}</button>
      ))}</>}
    </Dropdown>
  )
}

/** Small / medium / large density toggle (kept for the album and person views). */
export function ViewSwitcher() {
  const [mode, set] = useGView()
  const opts: { k: GView; ic: React.ReactNode; label: string }[] = [
    { k: 'small', label: 'Small', ic: <svg viewBox="0 0 24 24" className="ic"><path d="M3 3h6v6H3zM10 3h6v6h-6zM17 3h4v6h-4zM3 10h6v6H3zM10 10h6v6h-6zM17 10h4v6h-4zM3 17h6v4H3zM10 17h6v4h-6z" fill="currentColor" /></svg> },
    { k: 'grid', label: 'Medium', ic: <svg viewBox="0 0 24 24" className="ic"><path d="M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z" fill="currentColor" /></svg> },
    { k: 'large', label: 'Large', ic: <svg viewBox="0 0 24 24" className="ic"><path d="M3 3h18v18H3z" fill="none" stroke="currentColor" strokeWidth="2.4" /></svg> },
  ]
  return (
    <div className="view-switch">
      {opts.map((o) => (
        <button key={o.k} className={`vs-btn${mode === o.k ? ' on' : ''}`} onClick={() => set(o.k)}
          aria-label={o.label} title={o.label}>{o.ic}</button>
      ))}
    </div>
  )
}

function PhotoGrid({ photos, onOpen, selected, onToggle, onSelectDay }: {
  photos: Photo[]; onOpen: (p: Photo) => void
  /** Selection is optional so the album, person and memories walls stay a
   *  plain read-only grid. Only the main library offers it. */
  selected?: Set<number>
  onToggle?: (p: Photo) => void
  onSelectDay?: (ids: number[], on: boolean) => void
}) {
  const [mode] = useGView()
  const [group] = useGroup()
  if (mode === 'list') {
    return (
      <div className="photo-list">
        {photos.map((p) => (
          <button key={p.id} onClick={() => onOpen(p)} className="photo-row">
            <img src={p.thumb_url || p.url} loading="lazy" alt="" />
            <div className="pr-main">
              <div className="pr-title">{p.caption || p.taken_fmt || 'Photo'}</div>
              {p.taken_fmt && <div className="pr-sub">{p.taken_fmt}</div>}
            </div>
            {!!p.is_favourite && <span className="pr-star">★</span>}
          </button>
        ))}
      </div>
    )
  }
  // Everything that is not the list view is now the timeline: date-grouped,
  // justified and virtualised. The old grid centre-cropped every photo to an
  // identical square and mounted an <img> for all of them at once.
  return (
    <PhotoTimeline photos={photos} onOpen={onOpen} density={mode} group={group}
      selected={selected} onToggle={onToggle} onSelectDay={onSelectDay} />
  )
}

const FILTER_NAMES: [string, string][] = [
  ['none', 'Original'], ['vivid', 'Vivid'], ['warm', 'Warm'], ['cool', 'Cool'],
  ['fade', 'Fade'], ['mono', 'Mono'], ['noir', 'Noir'], ['sepia', 'Sepia'],
]

const MARKUP_TOOLS: [PhotoMark['t'], string][] = [
  ['pen', '✏️'], ['highlight', '🖍'], ['arrow', '↗'],
  ['rect', '▭'], ['ellipse', '◯'], ['text', 'T'], ['redact', '█'],
]

/** Names, not hex. The server takes the same eight and refuses anything else,
 *  so a colour picker offering millions would mostly offer errors. */
const MARKUP_COLOURS: [string, string][] = [
  ['red', '#e53935'], ['orange', '#f57c00'], ['yellow', '#fdd835'],
  ['green', '#43a047'], ['blue', '#1e88e5'], ['purple', '#8e44ad'],
  ['black', '#18181b'], ['white', '#ffffff'],
]

const ADJUSTMENTS: [keyof PhotoEdit, string][] = [
  ['brightness', 'Brightness'], ['contrast', 'Contrast'],
  ['saturation', 'Saturation'], ['sharpness', 'Sharpness'],
]

/** Crop, rotate, adjust and filter — with the original always recoverable.
 *
 *  The preview is CSS, not a round trip. Rotating and dragging a slider have
 *  to feel immediate or nobody explores them, and re-rendering a 12-megapixel
 *  JPEG on a home PC for every pixel of slider travel is a screen that
 *  stutters and a fan that spins. What the browser shows is an approximation;
 *  Save asks the server for the real thing, which is the only version that
 *  ever touches the file.
 *
 *  Crop is a drag on an overlay in FRACTIONS of the picture, because the
 *  browser knows the photo's displayed size and nothing else — sending pixels
 *  would mean the two sides disagreeing about which size that was.
 */
function PhotoEditor({ photo, onClose, onSaved }: {
  photo: Photo; onClose: () => void; onSaved: (p: Photo) => void
}) {
  useOverlayBack(onClose)
  const toast = useToast()
  const [edit, setEdit] = useState<PhotoEdit>(photo.edit || {})
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<'crop' | 'adjust' | 'filter' | 'markup'>('crop')
  const [drag, setDrag] = useState<null | { x: number; y: number }>(null)
  const frame = useRef<HTMLDivElement>(null)
  const [tool, setTool] = useState<PhotoMark['t']>('pen')
  const [colour, setColour] = useState('red')
  // The mark being drawn right now. Kept out of `edit` until the pointer
  // lifts: every move would otherwise push a new object into the saved edit,
  // and undo would step back one PIXEL at a time.
  const [wip, setWip] = useState<PhotoMark | null>(null)
  const [typing, setTyping] = useState<null | { x: number; y: number }>(null)

  const set = (k: keyof PhotoEdit, v: unknown) =>
    setEdit((e) => {
      const next: Record<string, unknown> = { ...e }
      if (v === undefined || v === null || v === '' || v === 1) delete next[k]
      else next[k] = v
      return next as PhotoEdit
    })

  // The live preview. Filters are approximated with the CSS equivalents of
  // what the server does — close enough to choose by, never what is saved.
  const cssFilter = (() => {
    const bits: string[] = []
    if (edit.brightness) bits.push(`brightness(${edit.brightness})`)
    if (edit.contrast) bits.push(`contrast(${edit.contrast})`)
    if (edit.saturation) bits.push(`saturate(${edit.saturation})`)
    switch (edit.filter) {
      case 'mono': bits.push('grayscale(1)'); break
      case 'noir': bits.push('grayscale(1) contrast(1.35)'); break
      case 'sepia': bits.push('sepia(0.85)'); break
      case 'vivid': bits.push('saturate(1.45)'); break
      case 'fade': bits.push('contrast(0.75) opacity(0.92)'); break
      case 'warm': bits.push('sepia(0.25) saturate(1.1)'); break
      case 'cool': bits.push('hue-rotate(-10deg) saturate(1.05)'); break
    }
    return bits.join(' ') || 'none'
  })()

  const transform = [
    edit.rotate ? `rotate(${edit.rotate}deg)` : '',
    edit.flip ? 'scaleX(-1)' : '',
  ].filter(Boolean).join(' ') || 'none'

  const marks = edit.markup || []
  const setMarks = (next: PhotoMark[]) =>
    setEdit((e) => {
      const out = { ...e }
      if (next.length) out.markup = next
      else delete out.markup
      return out
    })

  function markDown(p: { x: number; y: number }) {
    if (tool === 'text') { setTyping(p); return }
    setWip({ t: tool, c: colour, w: tool === 'highlight' ? 0.022 : 0.007,
             p: [[p.x, p.y]] })
  }

  function markMove(p: { x: number; y: number }) {
    setWip((m) => {
      if (!m) return m
      // Freehand keeps every point; a shape has only two corners, so the
      // second one is REPLACED as the pointer moves rather than appended —
      // otherwise a dragged rectangle stores a thousand corners and the one
      // it is drawn from is whichever happened to be last.
      const pts = (m.t === 'pen' || m.t === 'highlight')
        ? [...m.p, [p.x, p.y] as [number, number]]
        : [m.p[0], [p.x, p.y] as [number, number]]
      return { ...m, p: pts }
    })
  }

  function markUp() {
    setWip((m) => {
      if (m && m.p.length >= 2) setMarks([...marks, m])
      return null
    })
  }

  function pointAt(e: React.PointerEvent) {
    const r = frame.current?.getBoundingClientRect()
    if (!r) return { x: 0, y: 0 }
    return {
      x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)),
      y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)),
    }
  }

  async function save() {
    setBusy(true)
    try {
      const r = await api<{ item: Photo; edit_text: string }>(
        `/api/gallery/${photo.id}/edit`, { method: 'POST', body: { edit } })
      toast(r.edit_text === 'no change' ? 'Back to the original' : 'Saved')
      onSaved(r.item); onClose()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  async function revert() {
    setBusy(true)
    try {
      const r = await api<{ item: Photo }>(
        `/api/gallery/${photo.id}/edit/revert`, { method: 'POST', body: {} })
      toast('Back to the original')
      onSaved(r.item); onClose()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  const c = edit.crop
  return (
    <div className="editor">
      <div className="editor-stage">
        <div className="editor-frame" ref={frame}
          onPointerDown={(e) => {
            if (tab === 'markup') {
              e.currentTarget.setPointerCapture(e.pointerId)
              markDown(pointAt(e))
              return
            }
            if (tab !== 'crop') return
            e.currentTarget.setPointerCapture(e.pointerId)
            const p = pointAt(e)
            setDrag(p); set('crop', undefined)
          }}
          onPointerMove={(e) => {
            if (tab === 'markup') { if (wip) markMove(pointAt(e)); return }
            if (!drag) return
            const p = pointAt(e)
            set('crop', {
              x: Math.min(drag.x, p.x), y: Math.min(drag.y, p.y),
              w: Math.abs(p.x - drag.x), h: Math.abs(p.y - drag.y),
            })
          }}
          onPointerUp={() => {
            if (tab === 'markup') { markUp(); return }
            // A tap, not a drag. Clearing rather than saving a sliver is the
            // forgiving reading: nobody means to crop a photo to four pixels.
            if (c && (c.w < 0.05 || c.h < 0.05)) set('crop', undefined)
            setDrag(null)
          }}>
          <img className="editor-img" src={photo.url} alt=""
            style={{ filter: cssFilter, transform }} draggable={false} />
          {/* The marks, drawn over the photo in the SAME fractional space the
              server renders them in — so what is on screen is what gets
              saved, rather than an impression of it. */}
          {(marks.length > 0 || wip) && (
            <svg className="mk-layer" viewBox="0 0 1000 1000"
              preserveAspectRatio="none">
              {[...marks, ...(wip ? [wip] : [])].map((m, i) => (
                <MarkShape key={i} m={m} />
              ))}
            </svg>
          )}
          {tab === 'crop' && c && (
            <>
              <div className="crop-shade" style={{ inset: 0 }} />
              <div className="crop-box" style={{
                left: `${c.x * 100}%`, top: `${c.y * 100}%`,
                width: `${c.w * 100}%`, height: `${c.h * 100}%`,
              }} />
            </>
          )}
        </div>
        {tab === 'crop' && !c && (
          <div className="editor-hint">Drag across the photo to crop it</div>
        )}
      </div>

      <div className="editor-panel">
        <div className="editor-tabs">
          {(['crop', 'adjust', 'filter', 'markup'] as const).map((t) => (
            <button key={t} className={`chip${tab === t ? ' on' : ''}`}
              onClick={() => setTab(t)}>
              {t === 'crop' ? 'Crop & rotate' : t === 'adjust' ? 'Adjust'
                : t === 'filter' ? 'Filters' : 'Markup'}
            </button>
          ))}
        </div>

        {tab === 'crop' && (
          <div className="editor-row">
            <button className="btn ghost sm"
              onClick={() => set('rotate', ((edit.rotate || 0) + 270) % 360 || undefined)}>
              ↺ Left
            </button>
            <button className="btn ghost sm"
              onClick={() => set('rotate', ((edit.rotate || 0) + 90) % 360 || undefined)}>
              ↻ Right
            </button>
            <button className={`btn ghost sm${edit.flip ? ' on' : ''}`}
              onClick={() => set('flip', edit.flip ? undefined : true)}>
              ⇋ Flip
            </button>
            {c && (
              <button className="btn ghost sm" onClick={() => set('crop', undefined)}>
                Clear crop
              </button>
            )}
          </div>
        )}

        {tab === 'adjust' && (
          <div className="editor-sliders">
            {ADJUSTMENTS.map(([key, label]) => (
              <label key={key} className="editor-slider">
                <span>{label}</span>
                <input type="range" min={0.5} max={2} step={0.05}
                  value={(edit[key] as number) ?? 1}
                  onChange={(e) => set(key, Number(e.target.value))} />
                {/* The number, because a slider with no reading cannot be put
                    back exactly where it was. */}
                <b>{(((edit[key] as number) ?? 1)).toFixed(2)}×</b>
              </label>
            ))}
          </div>
        )}

        {tab === 'filter' && (
          <div className="editor-filters">
            {FILTER_NAMES.map(([key, label]) => (
              <button key={key}
                className={`filter-chip${(edit.filter || 'none') === key ? ' on' : ''}`}
                onClick={() => set('filter', key === 'none' ? undefined : key)}>
                {/* Each swatch is the real photo under that filter, so the
                    choice is made by looking rather than by reading a word. */}
                <span className="filter-thumb"
                  style={{ backgroundImage: `url(${photo.thumb_url || photo.url})`,
                           filter: key === 'none' ? 'none'
                             : key === 'mono' ? 'grayscale(1)'
                             : key === 'noir' ? 'grayscale(1) contrast(1.35)'
                             : key === 'sepia' ? 'sepia(0.85)'
                             : key === 'vivid' ? 'saturate(1.45)'
                             : key === 'fade' ? 'contrast(0.75) opacity(0.92)'
                             : key === 'warm' ? 'sepia(0.25) saturate(1.1)'
                             : 'hue-rotate(-10deg) saturate(1.05)' }} />
                {label}
              </button>
            ))}
          </div>
        )}

        {tab === 'markup' && (
          <div className="mk-panel">
            <div className="rule-chips">
              {MARKUP_TOOLS.map(([t, icon]) => (
                <button key={t} className={`chip${tool === t ? ' on' : ''}`}
                  title={t === 'redact' ? 'Cover something for good' : t}
                  onClick={() => setTool(t)}>{icon}</button>
              ))}
            </div>
            <div className="mk-colours">
              {MARKUP_COLOURS.map(([name, hex]) => (
                <button key={name}
                  className={`mk-dot${colour === name ? ' on' : ''}`}
                  style={{ background: hex }} aria-label={name}
                  onClick={() => setColour(name)} />
              ))}
              {/* Undo removes the LAST mark, not the last pixel — which is
                  why a stroke is only committed when the pointer lifts. */}
              <button className="btn ghost sm" disabled={!marks.length}
                onClick={() => setMarks(marks.slice(0, -1))}>Undo</button>
              <button className="btn ghost sm" disabled={!marks.length}
                onClick={() => setMarks([])}>Clear</button>
            </div>
            {tool === 'redact' && (
              <p className="mk-warn">
                Redaction removes what is underneath. It cannot be undone once
                this is saved — the original photo can still be restored with
                “Use original”.
              </p>
            )}
          </div>
        )}

        <div className="editor-actions">
          <button className="btn ghost" onClick={onClose} disabled={busy}>Cancel</button>
          {/* Revert is offered only when there is something to revert TO —
              otherwise it is a button that does nothing, which reads as a
              broken one. */}
          {photo.edit && Object.keys(photo.edit).length > 0 && (
            <button className="btn ghost" onClick={revert} disabled={busy}>
              Use original
            </button>
          )}
          <button className="btn primary" onClick={save} disabled={busy}>
            {busy ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>

      {typing && (
        <TextMarkSheet onClose={() => setTyping(null)}
          onAdd={(text) => {
            setMarks([...marks, { t: 'text', c: colour, w: 0.02,
                                  text, p: [[typing.x, typing.y]] }])
            setTyping(null)
          }} />
      )}
    </div>
  )
}


/** One mark, as SVG. The viewBox is 1000x1000 and the marks are fractions, so
 *  the same numbers drive this preview and the server's render — the screen
 *  cannot drift from the file. */
function MarkShape({ m }: { m: PhotoMark }) {
  const hex = MARKUP_COLOURS.find(([n]) => n === m.c)?.[1] || '#e53935'
  const pts = m.p.map(([x, y]) => [x * 1000, y * 1000] as [number, number])
  const w = Math.max(2, (m.w || 0.007) * 1000)
  if (!pts.length) return null

  if (m.t === 'text') {
    return (
      <text x={pts[0][0]} y={pts[0][1] + w * 3} fill={hex}
        stroke="rgba(0,0,0,.65)" strokeWidth={w / 2} paintOrder="stroke"
        fontSize={w * 6} fontWeight={700}>{m.text}</text>
    )
  }
  if (m.t === 'redact' || m.t === 'rect' || m.t === 'ellipse') {
    const x = Math.min(pts[0][0], pts[pts.length - 1][0])
    const y = Math.min(pts[0][1], pts[pts.length - 1][1])
    const ww = Math.abs(pts[pts.length - 1][0] - pts[0][0])
    const hh = Math.abs(pts[pts.length - 1][1] - pts[0][1])
    if (m.t === 'ellipse') {
      return <ellipse cx={x + ww / 2} cy={y + hh / 2} rx={ww / 2} ry={hh / 2}
        fill="none" stroke={hex} strokeWidth={w} />
    }
    return <rect x={x} y={y} width={ww} height={hh}
      fill={m.t === 'redact' ? '#18181b' : 'none'}
      stroke={m.t === 'redact' ? 'none' : hex} strokeWidth={w} />
  }
  let d = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0]} ${p[1]}`).join(' ')
  if (m.t === 'arrow' && pts.length >= 2) {
    // The head is drawn into the same path rather than with a <marker>: a
    // marker inherits the stroke width through a scale that differs between
    // browsers, and the preview has to match what the server renders, which
    // sizes the head from the stroke.
    const [x0, y0] = pts[0]
    const [x1, y1] = pts[pts.length - 1]
    const ang = Math.atan2(y1 - y0, x1 - x0)
    const head = Math.max(10, w * 5)
    for (const spread of [2.6, -2.6]) {
      d += ` M${x1} ${y1} L${x1 + head * Math.cos(ang + spread)}` +
           ` ${y1 + head * Math.sin(ang + spread)}`
    }
  }
  return (
    <path d={d} fill="none" stroke={hex} strokeWidth={m.t === 'highlight' ? w * 3 : w}
      strokeOpacity={m.t === 'highlight' ? 0.38 : 1}
      strokeLinecap="round" strokeLinejoin="round" />
  )
}


function TextMarkSheet({ onClose, onAdd }: {
  onClose: () => void; onAdd: (text: string) => void
}) {
  return (
    <NameDialog title="Add text" label="Text on the photo" cta="Add" placeholder="Rent receipt" maxLength={120}
      icon={NameIc.text} iconBg="#ede9fe" iconFg="#7c3aed" onSave={onAdd} onClose={onClose} />
  )
}


/** Cut a video down to part of itself.
 *
 *  Two handles over the clip and a preview that plays only between them, so
 *  the decision is made by watching rather than by reading two numbers. The
 *  cut itself is lossless and happens on the server; nothing is re-encoded.
 */
function VideoTrimmer({ photo, onClose, onSaved }: {
  photo: Photo; onClose: () => void; onSaved: (p: Photo) => void
}) {
  useOverlayBack(onClose)
  const toast = useToast()
  const vid = useRef<HTMLVideoElement>(null)
  const [len, setLen] = useState((photo.duration_ms || 0) / 1000)
  const [a, setA] = useState(0)
  const [bEnd, setBEnd] = useState(0)
  const [busy, setBusy] = useState(false)
  const [tab, setTab] = useState<'trim' | 'effects'>('trim')
  // Whether this BUILD can re-encode. Asked once, and the tab is not drawn at
  // all when it cannot: a control that is always present and sometimes
  // answers 503 is worse than one that is only there when it works.
  const [canFx, setCanFx] = useState(false)
  const [speedF, setSpeedF] = useState(2)
  const [look, setLook] = useState('mono')

  useEffect(() => {
    api<{ available: boolean }>('/api/gallery/effects/available')
      .then((r) => setCanFx(!!r.available)).catch(() => setCanFx(false))
  }, [])

  async function effect(body: Record<string, unknown>) {
    setBusy(true)
    try {
      // These re-encode, so they are genuinely slow — the button says so
      // rather than looking hung.
      const r = await api<{ item: Photo }>(`/api/gallery/${photo.id}/effect`,
                                           { method: 'POST', body })
      toast('Done')
      onSaved(r.item); onClose()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  // The duration the FILE reports, not the one the row stores: a clip whose
  // duration was never read comes through as 0, and two handles over a
  // zero-length track cannot be dragged anywhere.
  function onMeta() {
    const d = vid.current?.duration
    if (d && isFinite(d) && d > 0) { setLen(d); setBEnd((x) => x || d) }
  }
  useEffect(() => { if (len > 0 && !bEnd) setBEnd(len) }, [len, bEnd])

  // Playback is clamped to the selection, so what plays is what would be
  // kept. Without this the preview runs past the out point and the handles
  // stop meaning anything.
  function onTime() {
    const v = vid.current
    if (!v) return
    if (v.currentTime < a - 0.15 || v.currentTime > bEnd) {
      v.currentTime = a
      if (v.currentTime >= bEnd) v.pause()
    }
  }

  async function save() {
    setBusy(true)
    try {
      const r = await api<{ item: Photo; start_ms: number; snapped: boolean }>(
        `/api/gallery/${photo.id}/trim`,
        { method: 'POST',
          body: { start_ms: Math.round(a * 1000), end_ms: Math.round(bEnd * 1000) } })
      // Said out loud. The clip will begin earlier than the handle was left,
      // and nothing about the result explains why — a cut can only start on a
      // keyframe, and silently doing something other than what was asked is
      // how a tool loses trust.
      toast(r.snapped
        ? `Trimmed — the cut moved back to ${fmtClock(r.start_ms / 1000)} `
          + 'to land on a keyframe'
        : 'Trimmed')
      onSaved(r.item); onClose()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  const pct = (t: number) => (len > 0 ? (t / len) * 100 : 0)
  return (
    <div className="editor">
      <div className="editor-stage">
        <video ref={vid} className="editor-img" src={photo.url} controls
          playsInline preload="metadata"
          onLoadedMetadata={onMeta} onTimeUpdate={onTime} />
      </div>
      <div className="editor-panel">
        {canFx && (
          <div className="editor-tabs">
            {(['trim', 'effects'] as const).map((t) => (
              <button key={t} className={`chip${tab === t ? ' on' : ''}`}
                onClick={() => setTab(t)}>
                {t === 'trim' ? 'Trim' : 'Effects'}
              </button>
            ))}
          </div>
        )}

        {tab === 'effects' && canFx && (
          <div className="mk-panel">
            <div className="editor-slider">
              <span>Speed</span>
              <input type="range" min={0.25} max={4} step={0.25} value={speedF}
                onChange={(e) => setSpeedF(Number(e.target.value))} />
              <b>{speedF}×</b>
            </div>
            <div className="rule-chips">
              <button className="btn ghost sm" disabled={busy}
                onClick={() => effect({ kind: 'speed', factor: speedF })}>
                Apply speed
              </button>
              <button className="btn ghost sm" disabled={busy}
                onClick={() => effect({ kind: 'stabilise' })}>
                Stabilise
              </button>
            </div>
            <div className="rule-chips">
              {FILTER_NAMES.filter(([k]) => k !== 'none').map(([k, label]) => (
                <button key={k} className={`chip${look === k ? ' on' : ''}`}
                  onClick={() => setLook(k)}>{label}</button>
              ))}
              <button className="btn ghost sm" disabled={busy}
                onClick={() => effect({ kind: 'colour', filter: look })}>
                Apply look
              </button>
            </div>
            <p className="mk-warn">
              These re-encode the video, so they take a while and lose a little
              quality — unlike trimming, which is lossless. “Use original”
              still puts the clip back exactly as it arrived.
            </p>
          </div>
        )}

        {tab === 'trim' && <><div className="trim-track">
          <div className="trim-keep"
            style={{ left: `${pct(a)}%`, width: `${pct(bEnd - a)}%` }} />
        </div>
        <label className="editor-slider">
          <span>Start</span>
          <input type="range" min={0} max={Math.max(0.1, len)} step={0.05}
            value={a}
            onChange={(e) => {
              const v = Math.min(Number(e.target.value), bEnd - 0.2)
              setA(Math.max(0, v))
              if (vid.current) vid.current.currentTime = Math.max(0, v)
            }} />
          <b>{fmtClock(a)}</b>
        </label>
        <label className="editor-slider">
          <span>End</span>
          <input type="range" min={0} max={Math.max(0.1, len)} step={0.05}
            value={bEnd}
            onChange={(e) => setBEnd(Math.max(Number(e.target.value), a + 0.2))} />
          <b>{fmtClock(bEnd)}</b>
        </label>
        <p className="mk-warn">
          Keeping {fmtClock(Math.max(0, bEnd - a))} of {fmtClock(len)}. The cut
          is lossless, so it can only start on a keyframe — the beginning may
          move back slightly. “Use original” restores the whole clip.
        </p></>}
        <div className="editor-actions">
          <button className="btn ghost" onClick={onClose} disabled={busy}>Cancel</button>
          {(photo.edit?.trim || photo.edit?.effect) && (
            <button className="btn ghost" disabled={busy}
              onClick={async () => {
                setBusy(true)
                try {
                  const r = await api<{ item: Photo }>(
                    `/api/gallery/${photo.id}/edit/revert`,
                    { method: 'POST', body: {} })
                  toast('The whole clip is back')
                  onSaved(r.item); onClose()
                } catch (e) { toast(errorMessage(e)) }
                finally { setBusy(false) }
              }}>Use original</button>
          )}
          {tab === 'trim' && (
            <button className="btn primary" onClick={save}
              disabled={busy || bEnd - a < 0.2}>
              {busy ? 'Trimming…' : 'Trim'}
            </button>
          )}
          {tab === 'effects' && busy && (
            <span className="mk-busy">Working… this re-encodes the video</span>
          )}
        </div>
      </div>
    </div>
  )
}


/** m:ss, which is how anybody reads a clip's length. */
function fmtClock(sec: number) {
  if (!isFinite(sec) || sec < 0) sec = 0
  const m = Math.floor(sec / 60)
  const s = Math.floor(sec % 60)
  return `${m}:${String(s).padStart(2, '0')}`
}


export function Lightbox({ photo, onClose, onFav, onTrash, canEdit, albumId, onRemoveFromAlbum, list, onNavigate }: {
  photo: Photo; onClose: () => void; onFav: () => void; onTrash: () => void; canEdit: boolean
  albumId?: number                    // set when viewing from inside an album
  onRemoveFromAlbum?: () => void
  /** The photos around this one, in the order on screen, for next/previous. */
  list?: Photo[]
  onNavigate?: (p: Photo) => void
}) {
  const toast = useToast()
  useOverlayBack(onClose) // back gesture / button closes the lightbox
  const [info, setInfo] = useState<PhotoInfo | null>(null)
  const [tagging, setTagging] = useState(false)
  const [detailsOpen, setDetailsOpen] = useState(false)
  const [albumPick, setAlbumPick] = useState(false)
  const [zoomed, setZoomed] = useState(false)
  const [saving, setSaving] = useState(false)
  const [chrome, setChrome] = useState(true)
  const [editing, setEditing] = useState(false)
  const zoom = useRef<ZoomControls | null>(null)
  const [scale, setScale] = useState(1)
  const at = list ? list.findIndex((p) => p.id === photo.id) : -1
  const prev = at > 0 ? list![at - 1] : null
  const next = at >= 0 && at < list!.length - 1 ? list![at + 1] : null
  const go = useCallback((dir: 'next' | 'prev') => {
    const to = dir === 'next' ? next : prev
    if (to && onNavigate) onNavigate(to)
  }, [next, prev, onNavigate])
  // Arrow keys page through the photos, + and - zoom, 0 resets. Not while a
  // sheet (details, tagging, editing) is open and taking the keyboard.
  const sheetOpen = tagging || detailsOpen || albumPick || editing
  useEffect(() => {
    if (sheetOpen) return
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null
      if (el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.isContentEditable)) return
      if (e.key === 'ArrowRight') go('next')
      else if (e.key === 'ArrowLeft') go('prev')
      else if (e.key === '+' || e.key === '=') zoom.current?.zoomIn()
      else if (e.key === '-') zoom.current?.zoomOut()
      else if (e.key === '0') zoom.current?.reset()
      else return
      e.preventDefault()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [go, sheetOpen])
  // The photo as it stands NOW. Saving an edit changes its dimensions and its
  // bytes, and the lightbox must show the new one without waiting for the
  // grid behind it to reload — otherwise Save appears to do nothing.
  const [shown, setShown] = useState(photo)
  useEffect(() => { setShown(photo) }, [photo])
  const people = info?.people ?? []

  /** Hand the photo to the device's own share sheet — WhatsApp, Mail, Save
   *  to Photos, whatever is installed. Nothing is uploaded and no link is
   *  created; the file goes to the sheet and no further. */
  async function share() {
    setSaving(true)
    try {
      const name = safeFilename(shown.caption || `photo-${shown.id}`,
                                isVideo ? 'mp4' : 'jpg')
      const how = await shareFile(shown.url, name, { title: shown.caption || undefined })
      // Nothing is said when the sheet opened: the sheet IS the feedback, and
      // a toast over it is noise. Only the fallback needs explaining, because
      // "I pressed share and a file downloaded" otherwise looks like a fault.
      if (how === 'downloaded') toast('Saved to your device — share it from there')
    } catch { toast('Could not share that') }
    finally { setSaving(false) }
  }

  // Download the full-resolution original. The URL is already signed, so no
  // Authorization header is needed — but we still fetch it as a blob so the file
  // saves under a friendly name instead of the opaque stored uuid.
  async function download() {
    setSaving(true)
    try {
      const res = await fetch(photo.url)
      if (!res.ok) throw new Error('fetch')
      const url = URL.createObjectURL(await res.blob())
      const a = document.createElement('a')
      const base = (photo.caption || `photo-${photo.id}`).replace(/[\\/:*?"<>|]+/g, '_')
      a.href = url; a.download = /\.jpe?g$/i.test(base) ? base : `${base}.jpg`
      document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(url), 60000)
      toast('Saved to your device')
    } catch { toast('Could not download this photo') }
    finally { setSaving(false) }
  }

  // One request covers the metadata, the people tagged and the albums it's in —
  // the details sheet and the tag row are two views of the same record.
  const loadInfo = useCallback(() => {
    api<PhotoInfo>(`/api/gallery/${photo.id}/info`).then(setInfo).catch(() => setInfo(null))
  }, [photo.id])
  useEffect(() => { loadInfo() }, [loadInfo])

  async function addTag(name: string) {
    await api(`/api/gallery/${photo.id}/tag`, { method: 'POST', body: { name } })
    setTagging(false); loadInfo(); toast(`Tagged ${name}`)
  }
  async function removeTag(pid: number) {
    await api(`/api/gallery/${photo.id}/untag`, { method: 'POST', body: { person_id: pid } })
    loadInfo()
  }

  const isVideo = photo.kind === 'video'

  // Chrome hides on a tap so the photo owns the screen. It used to hide on
  // zoom too, which on a laptop meant one touchpad scroll zoomed the photo AND
  // took away every button, including Close — the viewer looked frozen. A
  // video hides it on play, since its own controls are what you reach for.
  const showChrome = chrome

  return (
    <div className="viewer">
      <div className="viewer-stage">
        {isVideo ? (
          // A video cannot go through Zoomable: that renders an <img>, so every
          // video in this library opened as a broken image. They uploaded, got
          // a poster frame, were counted and were completely unwatchable.
          //
          // Not autoplayed. The viewer is also reached by paging through a day,
          // and a video that starts shouting because it scrolled past is the
          // behaviour people turn autoplay off to escape. The poster is the
          // frame the indexer already pulled, so the first paint matches the
          // tile that was tapped rather than going black and then filling in.
          <video className="viewer-video" src={photo.url} poster={photo.thumb_url}
            controls playsInline preload="metadata"
            onPlay={() => setChrome(false)} onPause={() => setChrome(true)} />
        ) : (
          <Zoomable fill src={shown.url} alt={shown.caption || ''} controls={zoom} onScale={setScale}
            onSwipe={onNavigate ? go : undefined}
            onZoomChange={setZoomed} onSingleTap={() => setChrome((c) => !c)} />
        )}
      </div>

      {prev && !zoomed && (
        <button className={`viewer-nav prev${showChrome ? '' : ' hidden'}`} onClick={() => go('prev')}
          aria-label="Previous photo" title="Previous (←)">‹</button>
      )}
      {next && !zoomed && (
        <button className={`viewer-nav next${showChrome ? '' : ' hidden'}`} onClick={() => go('next')}
          aria-label="Next photo" title="Next (→)">›</button>
      )}
      {!isVideo && (
        <div className={`viewer-zoom${showChrome || zoomed ? '' : ' hidden'}`}>
          <button onClick={() => zoom.current?.zoomOut()} disabled={scale <= 1.01} aria-label="Zoom out" title="Zoom out (−)">−</button>
          <button className="pct" onClick={() => zoom.current?.reset()} title="Fit to screen (0)">{Math.round(scale * 100)}%</button>
          <button onClick={() => zoom.current?.zoomIn()} disabled={scale >= 5.99} aria-label="Zoom in" title="Zoom in (+)">+</button>
        </div>
      )}
      {at >= 0 && list!.length > 1 && !zoomed && (
        <div className={`viewer-count${showChrome ? '' : ' hidden'}`}>{at + 1} / {list!.length}</div>
      )}

      <div className={`viewer-top${showChrome ? '' : ' hidden'}`}>
        <button className="viewer-btn" onClick={onClose} aria-label="Close" title="Close">{ActIc.close}</button>
        <div className="viewer-title">
          <div className="vt-main">{photo.caption || (isVideo ? 'Video' : 'Photo')}</div>
          <div className="vt-sub">{fmtDate(photo.taken_at)}</div>
        </div>
        <button className={`viewer-btn${photo.is_favourite ? ' on' : ''}`} onClick={onFav} aria-label="Favourite" title={photo.is_favourite ? 'Remove from favourites' : 'Favourite'}>
          {photo.is_favourite ? ActIc.star : ActIc.starLine}
        </button>
        {canEdit && (
          <button className="viewer-btn" onClick={() => setEditing(true)}
            aria-label={isVideo ? 'Trim video' : 'Edit photo'}
            title={isVideo ? 'Trim' : 'Edit'}>{isVideo ? ActIc.scissors : ActIc.edit}</button>
        )}
        <button className="viewer-btn" onClick={() => setDetailsOpen(true)} aria-label="Photo details" title="Details">{ActIc.info}</button>
        <button className="viewer-btn" onClick={share} disabled={saving}
          aria-label="Share" title="Share">
          {saving ? '…' : ActIc.share}
        </button>
        <button className="viewer-btn" onClick={download} disabled={saving} aria-label="Download" title="Download">
          {saving ? '…' : ActIc.download}
        </button>
        {canEdit && (
          <button className="viewer-btn danger" onClick={onTrash} aria-label="Move to trash" title="Move to trash">{ActIc.trash}</button>
        )}
      </div>

      <div className={`viewer-bottom${showChrome ? '' : ' hidden'}`}>
        <div className="tag-row">
          {people.map((p) => (
            <span key={p.id} className="viewer-tag">
              {p.name}
              {canEdit && <button onClick={() => removeTag(p.id)} aria-label={`Remove ${p.name}`}>×</button>}
            </span>
          ))}
          {(info?.albums ?? []).map((a) => (
            <span key={`a${a.id}`} className="viewer-tag album">🗂 {a.name}</span>
          ))}
          {canEdit && <>
            <button className="viewer-tag add" onClick={() => setTagging(true)}>＋ Tag person</button>
            <button className="viewer-tag add" onClick={() => setAlbumPick(true)}>＋ Album</button>
          </>}
          {albumId && canEdit && onRemoveFromAlbum && (
            <button className="viewer-tag remove" onClick={onRemoveFromAlbum}>Remove from album</button>
          )}
        </div>
      </div>

      {tagging && <TagSheet onClose={() => setTagging(false)} onPick={addTag} />}
      {detailsOpen && <DetailsSheet info={info} onClose={() => setDetailsOpen(false)} />}
      {editing && isVideo && (
        <VideoTrimmer photo={shown} onClose={() => setEditing(false)}
          onSaved={(p) => setShown({ ...p, url: `${p.url}&v=${Date.now()}` })} />
      )}
      {editing && !isVideo && (
        <PhotoEditor photo={shown} onClose={() => setEditing(false)}
          onSaved={(p) => {
            // The signed media URL keeps the same filename, so the browser
            // would serve the OLD bytes from cache and the edit would look
            // like it had not happened. A cache-buster on the version we
            // hold is enough; the URL's signature covers the path, not the
            // query.
            setShown({ ...p, url: `${p.url}&v=${Date.now()}` })
          }} />
      )}
      {albumPick && (
        <AlbumPickSheet photoIds={[photo.id]} inAlbums={(info?.albums ?? []).map((a) => a.id)}
          onClose={() => setAlbumPick(false)} onDone={loadInfo} />
      )}
    </div>
  )
}

/* ---------- Photo details (EXIF) ---------- */

function InfoRow({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="info-row">
      <span className="info-k">{label}</span>
      <span className="info-v">{value}</span>
    </div>
  )
}

function DetailsSheet({ info, onClose }: { info: PhotoInfo | null; onClose: () => void }) {
  if (!info) {
    return <Sheet title="Photo details" onClose={onClose}><Spinner /></Sheet>
  }
  const p = info.photo
  // shot_at is what the camera wrote; taken_at falls back to the upload date when
  // the file arrived without EXIF, so say which one the user is looking at.
  const hasExifDate = !!p.shot_at
  const coords = p.lat != null && p.lon != null
    ? `${p.lat.toFixed(6)}°, ${p.lon.toFixed(6)}°`
    : null
  const noCapture = !p.camera && !p.lens && !coords && !hasExifDate

  return (
    <Sheet title="Photo details" onClose={onClose}>
      <div className="info-list">
        <InfoRow label="Name" value={p.caption || p.orig_name || `Photo ${p.id}`} />
        {!!p.orig_name && p.orig_name !== p.caption && <InfoRow label="File" value={p.orig_name} />}
        <InfoRow label={hasExifDate ? 'Taken' : 'Date'}
          value={hasExifDate ? fmtDateTime(p.shot_at) : `${fmtDate(p.taken_at)} (upload date)`} />
        <InfoRow label={`Added to ${appName()}`} value={fmtDateTime(p.uploaded_at)} />
        <InfoRow label="Size" value={p.size_bytes ? formatBytes(p.size_bytes) : '—'} />
        <InfoRow label="Dimensions" value={p.width && p.height
          ? <>{p.width.toLocaleString()} × {p.height.toLocaleString()}{p.megapixels ? ` · ${p.megapixels} MP` : ''}</>
          : '—'} />
        {!!p.camera && <InfoRow label="Camera" value={p.camera} />}
        {!!p.lens && <InfoRow label="Exposure" value={p.lens} />}
        {coords && <InfoRow label="Location" value={
          <a className="info-link" href={`https://www.google.com/maps/search/?api=1&query=${p.lat},${p.lon}`}
            target="_blank" rel="noreferrer noopener">{coords} ↗</a>
        } />}
        <InfoRow label="Favourite" value={p.is_favourite ? 'Yes ★' : 'No'} />
        <InfoRow label="People" value={info.people.length
          ? info.people.map((x) => x.name).join(', ') : 'None tagged'} />
        <InfoRow label="Albums" value={info.albums.length
          ? info.albums.map((x) => x.name).join(', ') : 'Not in any album'} />
        <InfoRow label="On this computer" value={<DiskPath url={`/api/gallery/${p.id}/disk-path`} />} />
      </div>

      {noCapture && (
        <p className="form-hint" style={{ marginTop: 12 }}>
          No camera or location details were stored with this photo. Phones and chat apps
          usually strip that information when a picture is shared, and screenshots never
          had any — so {appName()} has nothing to show beyond the file itself.
        </p>
      )}
      {coords && (
        <p className="form-hint" style={{ marginTop: 12 }}>
          The location stays on your own server. Nothing is sent anywhere unless you tap
          the coordinates to open a map.
        </p>
      )}
    </Sheet>
  )
}

function TagSheet({ onClose, onPick }: { onClose: () => void; onPick: (name: string) => void }) {
  const [name, setName] = useState('')
  const [people, setPeople] = useState<PersonSummary[]>([])
  useEffect(() => { api<{ people: PersonSummary[] }>('/api/people').then((d) => setPeople(d.people)).catch(() => {}) }, [])
  return (
    <div onClick={(e) => e.stopPropagation()}>
      <Sheet title="Tag a person" onClose={onClose}>
        <Field label="Name">
          <input className="input" value={name} onChange={(e) => setName(e.target.value)} placeholder="Type a name" autoFocus />
        </Field>
        {people.length > 0 && <>
          <div className="section-title" style={{ marginTop: 4 }}>Existing people</div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
            {people.map((p) => <button key={p.id} className="pill muted" style={{ padding: '9px 12px' }} onClick={() => onPick(p.name)}>{p.name}</button>)}
          </div>
        </>}
        <button className="btn block" disabled={!name.trim()} onClick={() => onPick(name.trim())}>Tag</button>
      </Sheet>
    </div>
  )
}

/* ---------- People ---------- */

/** Face chips for people whose name matches the search term. */
function PeopleSuggestions({ query, onOpen }: {
  query: string; onOpen: (p: PersonSummary) => void
}) {
  const [hits, setHits] = useState<PersonSummary[]>([])

  useEffect(() => {
    let alive = true
    const p = new URLSearchParams({ q: query, limit: '12', min_photos: '1' })
    api<{ people: PersonSummary[] }>(`/api/people?${p}`)
      .then((d) => { if (alive) setHits(d.people) })
      .catch(() => { if (alive) setHits([]) })
    return () => { alive = false }
  }, [query])

  if (!hits.length) return null
  return (
    <div className="ppl-sugg">
      <div className="ppl-sugg-head">People</div>
      <div className="ppl-sugg-row">
        {hits.map((p) => (
          <button key={p.id} className="ppl-chip" onClick={() => onOpen(p)}>
            <span className="ppl-chip-face">
              {p.cover_url
                ? <img src={p.cover_url} loading="lazy" alt="" style={faceCrop(p.box)} />
                : <span>🙂</span>}
            </span>
            <span className="ppl-chip-name">{p.name}</span>
            <span className="ppl-chip-n">{p.count}</span>
          </button>
        ))}
      </div>
    </div>
  )
}

const PEOPLE_PAGE = 60

/** Group every face again, using the current rule.
 *
 * WHY THIS EXISTS. Grouping happens once, as each photo is indexed, and never
 * revisits its own decisions — so a library grouped by an older, worse rule
 * stays that way for ever, and improving the rule does nothing for the
 * photographs already in. This applies the current rule to everything.
 *
 * It asks FIRST, with the numbers. A dry run costs almost nothing, because
 * every face's embedding is already stored and this is arithmetic rather than
 * decoding images again — and seeing "from 36 people to 29" before agreeing is
 * the difference between a decision and a surprise.
 *
 * Names survive: people who have been named are kept as anchors and only faces
 * matching nobody named are clustered afresh. The sheet says so, because
 * "group everything again" otherwise reads as "throw away the names I typed",
 * which is the one piece of real work anybody does on this tab.
 *
 * The phone has had this since 1.64. The web had the endpoint and no way to
 * reach it.
 */
function Regroup({ onDone }: { onDone: () => void }) {
  const toast = useToast()
  const [preview, setPreview] = useState<
    { people_before: number; people_after: number; moved: number; faces: number } | null>(null)
  const [busy, setBusy] = useState(false)

  async function ask() {
    setBusy(true)
    try {
      const r = await api<{
        people_before: number; people_after: number; moved: number; faces: number
      }>('/api/people/regroup', { method: 'POST', body: { dry_run: true } })
      if (!r.faces) { toast('No faces have been found yet'); return }
      setPreview(r)
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  async function run() {
    setBusy(true)
    try {
      const r = await api<{ people_after: number }>(
        '/api/people/regroup', { method: 'POST', body: {} })
      setPreview(null)
      toast(`Done \u2014 ${r.people_after} ${r.people_after === 1 ? 'person' : 'people'}`)
      onDone()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  return (
    <>
      <button className="btn ghost" disabled={busy} onClick={ask}>
        {busy && !preview ? 'Checking\u2026' : 'Group again'}
      </button>
      {preview && (
        <Sheet title="Group every face again?" onClose={() => setPreview(null)}>
          <p>
            This would go from {preview.people_before}{' '}
            {preview.people_before === 1 ? 'person' : 'people'} to{' '}
            <strong>{preview.people_after}</strong>
            {preview.moved > 0 && <>, moving {preview.moved.toLocaleString()}{' '}
              {preview.moved === 1 ? 'face' : 'faces'}</>}.
          </p>
          <p className="muted">
            Names are kept. People you have named are used as anchors, and only faces
            that match nobody named are grouped afresh. No photo is changed or deleted.
          </p>
          <button className="btn primary block" disabled={busy} onClick={run}>
            {busy ? 'Grouping\u2026' : 'Group again'}
          </button>
        </Sheet>
      )}
    </>
  )
}

type PlaceGroup = {
  label: string; region?: string | null; count: number
  lat: number; lon: number; cover_url: string | null
}

/** Where this library's photos were taken.
 *
 * NO MAP, and that is a decision rather than a shortcut. Every map widget
 * worth using fetches its tiles from somebody else's server, and the request
 * for a tile IS the coordinate — so drawing this library on a map would send a
 * record of everywhere its owner has been to a third party, in a product whose
 * whole argument is that nothing leaves the machine. The server names the
 * clusters from a table compiled into it (`backend/app/places.py`) and this
 * shows covers, which answers "where are my photos from" without asking
 * anybody.
 *
 * The empty state names the CAUSE. "No places" reads as a fault; it is almost
 * always that the camera had location switched off, which is the owner's
 * setting and not something this can fix for them.
 *
 * The phone has had this screen for several releases. The server had the
 * endpoint and the web had no way to reach it.
 */
function PlacesGrid({ onOpen }: { onOpen: (near: string, label: string) => void }) {
  const [items, setItems] = useState<PlaceGroup[] | null>(null)
  const [located, setLocated] = useState(0)
  const [failed, setFailed] = useState<string | null>(null)

  const load = useCallback(async () => {
    setFailed(null)
    try {
      const d = await api<{ items: PlaceGroup[]; located: number }>('/api/gallery/places')
      setItems(d.items || [])
      setLocated(d.located || 0)
    } catch (e) { setFailed(errorMessage(e)); setItems([]) }
  }, [])
  useEffect(() => { load() }, [load])

  if (!items) return <Spinner />
  if (failed) return <Empty icon="📍" title="Could not load places" hint={failed} />
  if (!items.length) {
    return <Empty icon="📍" title="No photos with a location"
      hint={'A photo only knows where it was taken if the camera recorded it. '
        + 'Turn on location for your camera app and photos from then on will appear here.'} />
  }

  return (
    <div>
      <p className="muted" style={{ fontSize: 12, margin: '0 0 10px' }}>
        {located.toLocaleString()} photo{located === 1 ? '' : 's'} know where they were taken
      </p>
      <div className="album-grid">
        {items.map((p) => (
          <button key={`${p.lat},${p.lon}`} className="album"
            onClick={() => onOpen(`${p.lat},${p.lon}`, p.label)}>
            <div className="album-cover">
              {p.cover_url ? <img src={p.cover_url} loading="lazy" alt="" />
                : <span>📍</span>}
              <span className="place-pin" aria-hidden="true">📍</span>
            </div>
            <div className="album-name">{p.label}</div>
            <div className="album-count">
              {p.region ? `${p.region} \u00b7 ` : ''}{p.count} photo{p.count === 1 ? '' : 's'}
            </div>
          </button>
        ))}
      </div>
    </div>
  )
}

/** One place's photos.
 *
 * `near` is passed through exactly as the tile gave it — the server's own
 * cluster centre, with no radius of ours appended. Adding one would show a
 * different set from the one the tile counted, and the count would then be a
 * lie only somebody counting by hand would ever catch.
 *
 * Shaped like PersonView on purpose, down to taking `toggleFav` and `trash`
 * from the parent: opening a place and opening a person are the same act with
 * a different source, and two implementations of that would drift.
 */
function PlaceView({ place, onBack, onOpen, view, setView, toggleFav, trash, canEdit }: {
  place: { near: string; label: string }; onBack: () => void
  onOpen: (p: Photo) => void
  view: Photo | null; setView: (p: Photo | null) => void
  toggleFav: (p: Photo) => void; trash: (p: Photo) => void; canEdit: boolean
}) {
  const { items, total, videos, more, done, loadMore, reload } =
    usePagedPhotos(`/api/gallery?near=${encodeURIComponent(place.near)}`)

  return (
    <div className="screen">
      <TopBar title={place.label} onBack={onBack}
        sub={mediaCount(total, videos)} />
      {!items ? <Spinner />
        : items.length === 0
          ? <Empty icon="\U0001F4CD" title="Nothing here now"
              hint="These photos may have been deleted or archived since." />
          : (
            <>
              <PhotoGrid photos={items} onOpen={onOpen} />
              <InfiniteSentinel onHit={loadMore} done={done} loading={more}
                shown={items.length} total={total} />
            </>
          )}
      {view && <Lightbox photo={view} onClose={() => setView(null)}
        onFav={() => toggleFav(view)} onTrash={() => { trash(view); reload() }}
        canEdit={canEdit} list={items ?? undefined} onNavigate={setView} />}
    </div>
  )
}

function PeopleGrid({ onOpen }: { onOpen: (p: PersonSummary) => void }) {
  const [people, setPeople] = useState<PersonSummary[] | null>(null)
  const [total, setTotal] = useState(0)
  const [allPeople, setAllPeople] = useState(0)
  // Faces seen in a single photo are usually passers-by, not people you know.
  // Hiding them by default keeps the tab useful on a big library; the toggle
  // below brings them back.
  const [onlyRepeat, setOnlyRepeat] = useState(true)
  const [busy, setBusy] = useState(false)
  const [typed, setTyped] = useState('')
  const [find, setFind] = useState('')
  useEffect(() => {
    const t = window.setTimeout(() => setFind(typed.trim()), 300)
    return () => window.clearTimeout(t)
  }, [typed])

  const load = useCallback(async (offset: number, minPhotos: number, q = '') => {
    setBusy(true)
    try {
      const p = new URLSearchParams({
        offset: String(offset), limit: String(PEOPLE_PAGE), min_photos: String(minPhotos),
      })
      if (q) p.set('q', q)
      const d = await api<{ people: PersonSummary[]; total: number; all_people: number }>(
        `/api/people?${p}`)
      setPeople((prev) => (offset ? [...(prev ?? []), ...d.people] : d.people))
      setTotal(d.total)
      setAllPeople(d.all_people)
    } catch { setPeople([]) }
    finally { setBusy(false) }
  }, [])

  // Searching a name should look through everyone, not just repeat faces.
  useEffect(() => { load(0, find ? 0 : (onlyRepeat ? 2 : 1), find) }, [load, onlyRepeat, find])

  if (!people) return <Spinner />

  const hiddenSingles = allPeople - total
  if (!people.length) {
    if (find) {
      return <Empty icon="🙂" title="No one by that name"
        hint={`Nobody is named “${find}”. Open a face and tap Rename to give it a name.`} />
    }
    return onlyRepeat && allPeople > 0
      ? <Empty icon="🙂" title="Nobody appears twice yet"
          hint={`${allPeople.toLocaleString()} faces were found, each in a single photo. Tap “Show everyone” to see them.`} />
      : <Empty icon="🙂" title="No people yet"
          hint="Faces are grouped automatically as photos are read — see the progress above." />
  }

  return (
    <div>
      {allPeople > 0 && (
        <div className="searchbar">
          <span className="searchbar-ic" aria-hidden="true">🔍</span>
          <input value={typed} onChange={(e) => setTyped(e.target.value)} type="search"
            autoComplete="off" placeholder="Search people by name" aria-label="Search people" />
          {!!typed && <button className="searchbar-x" onClick={() => setTyped('')} aria-label="Clear">✕</button>}
        </div>
      )}

      {allPeople > 0 && !find && (
        <div className="smart-row">
          <button className={`chip${onlyRepeat ? ' on' : ''}`} onClick={() => setOnlyRepeat(true)}>
            Seen more than once
          </button>
          <button className={`chip${onlyRepeat ? '' : ' on'}`} onClick={() => setOnlyRepeat(false)}>
            Show everyone ({allPeople.toLocaleString()})
          </button>
          {/* Only once there is more than one person to rearrange. Offered over
              a single face it is a button that cannot change anything, and those
              teach people to ignore the ones that can. */}
          {allPeople > 1 && <Regroup onDone={() => load(0, onlyRepeat ? 2 : 1)} />}
        </div>
      )}

      <div className="people-grid">
        {people.map((p) => (
          <button key={p.id} className="person" onClick={() => onOpen(p)}>
            <div className="person-cover">
              {/* lazy: a page of 60 covers must not fire 60 requests at once */}
              {p.cover_url
                ? <img src={p.cover_url} loading="lazy" alt="" style={faceCrop(p.box)} />
                : <span>🙂</span>}
            </div>
            <div className="person-name">{p.name}</div>
            <div className="person-count">{p.count} photo{p.count === 1 ? '' : 's'}</div>
          </button>
        ))}
      </div>

      {people.length < total && (
        <button className="btn ghost block" style={{ marginTop: 14 }} disabled={busy}
          onClick={() => load(people.length, find ? 0 : (onlyRepeat ? 2 : 1), find)}>
          {busy ? 'Loading…' : `Show more (${(total - people.length).toLocaleString()} left)`}
        </button>
      )}
      {onlyRepeat && hiddenSingles > 0 && people.length >= total && (
        <p className="muted" style={{ fontSize: 11.5, textAlign: 'center', marginTop: 10 }}>
          {hiddenSingles.toLocaleString()} more face{hiddenSingles === 1 ? '' : 's'} seen in only one photo.
        </p>
      )}
    </div>
  )
}

function PersonView({ person, onBack, onOpen, view, setView, toggleFav, trash, canEdit }: {
  person: PersonSummary; onBack: () => void; onOpen: (p: Photo) => void
  view: Photo | null; setView: (p: Photo | null) => void
  toggleFav: (p: Photo) => void; trash: (p: Photo) => void; canEdit: boolean
}) {
  const toast = useToast()
  const [name, setName] = useState(person.name)
  const [renaming, setRenaming] = useState(false)
  const [merging, setMerging] = useState(false)
  const [fixing, setFixing] = useState(false)
  const [isMe, setIsMe] = useState(!!person.is_me)
  const { items, total, videos, more, done, loadMore, reload } =
    usePagedPhotos(`/api/people/${person.id}/photos`)
  const load = reload

  async function rename(v: string) {
    await api(`/api/people/${person.id}`, { method: 'PUT', body: { name: v } })
    setName(v); setRenaming(false); toast('Renamed')
  }

  async function markMe() {
    try {
      await api(`/api/people/${person.id}/me`, { method: 'POST' })
      setIsMe(true); toast(`${name} is you`)
    } catch (e) { toast(errorMessage(e)) }
  }

  async function hide() {
    // Hiding, not deleting. Deleting would throw away the clustering and the
    // next indexing pass would simply rebuild the same group.
    if (!window.confirm(`Hide ${name} from People? Their photos are not affected.`)) return
    try {
      await api(`/api/people/${person.id}/hide`, { method: 'POST', body: { hidden: true } })
      toast('Hidden'); onBack()
    } catch (e) { toast(errorMessage(e)) }
  }

  async function mergeInto(ids: number[]) {
    try {
      const r = await api<{ merged: number }>(`/api/people/${person.id}/merge`,
        { method: 'POST', body: { ids } })
      setMerging(false); load()
      toast(r.merged === 1 ? 'Merged' : `${r.merged} groups merged`)
    } catch (e) { toast(errorMessage(e)) }
  }

  return (
    <div className="screen">
      {/* The server's total, not items.length — that was the length of the page
          that happened to be fetched, so a person with more photos than one
          page had their count quietly understated on their own screen. */}
      <TopBar title={name} sub={`${total ? mediaCount(total, videos) : mediaCount(person.count, null)}${isMe ? ' \u00b7 you' : ''}`}
        onBack={onBack}
        right={canEdit ? <button className="btn ghost sm" onClick={() => setRenaming(true)}>Rename</button> : undefined} />

      {/* The corrections. Clustering that cannot be corrected is clustering
          somebody has to live with, and these are the four things people
          actually reach for. */}
      {canEdit && (
        <div className="person-acts">
          <button className="btn sm" onClick={() => setMerging(true)}>Merge…</button>
          <button className="btn sm" onClick={() => setFixing(true)}>Fix faces…</button>
          {!isMe && <button className="btn sm" onClick={markMe}>This is me</button>}
          <button className="btn sm ghost" onClick={hide}>Hide</button>
        </div>
      )}
      {!items ? <Spinner /> : items.length === 0 ? <Empty icon="🙂" title="No photos" /> : (
        <>
          <PhotoGrid photos={items} onOpen={onOpen} />
          <InfiniteSentinel onHit={loadMore} done={done} loading={more}
            shown={items.length} total={total} />
        </>
      )}
      {renaming && <RenameSheet initial={name} onClose={() => setRenaming(false)} onSave={rename} />}
      {merging && <MergeSheet personId={person.id} onClose={() => setMerging(false)} onMerge={mergeInto} />}
      {fixing && <FacesSheet personId={person.id} name={name}
        onClose={() => setFixing(false)} onChanged={load} />}
      {view && <Lightbox photo={view} onClose={() => setView(null)} onFav={() => toggleFav(view)} onTrash={() => { trash(view); load() }} canEdit={canEdit} list={items ?? undefined} onNavigate={setView} />}
    </div>
  )
}

function MergeSheet({ personId, onClose, onMerge }: {
  personId: number; onClose: () => void; onMerge: (ids: number[]) => void
}) {
  const [people, setPeople] = useState<PersonSummary[] | null>(null)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  useEffect(() => {
    api<{ people: PersonSummary[] }>('/api/people?limit=200')
      .then((d) => setPeople((d.people || []).filter((p) => p.id !== personId)))
      .catch(() => setPeople([]))
  }, [personId])

  return (
    <Sheet title="Merge other groups into this one" onClose={onClose}>
      {!people ? <Spinner /> : !people.length ? <p className="muted">Nobody else to merge.</p> : (
        <div className="merge-list">
          {people.map((p) => (
            <button key={p.id}
              className={`merge-row${picked.has(p.id) ? ' on' : ''}`}
              onClick={() => setPicked((cur) => {
                const n = new Set(cur)
                if (n.has(p.id)) n.delete(p.id); else n.add(p.id)
                return n
              })}>
              {p.cover_url ? <img src={p.cover_url} className="merge-face" alt="" />
                : <span className="merge-face empty">\u1F642</span>}
              <span className="merge-name">{p.name}</span>
              <span className="muted">{p.count}</span>
            </button>
          ))}
        </div>
      )}
      <button className="btn primary block" disabled={!picked.size}
        onClick={() => onMerge([...picked])}>
        {picked.size ? `Merge ${picked.size} into this person` : 'Choose who to merge'}
      </button>
    </Sheet>
  )
}


function FacesSheet({ personId, name, onClose, onChanged }: {
  personId: number; name: string; onClose: () => void; onChanged: () => void
}) {
  const toast = useToast()
  type Box = { x: number; y: number; w: number; h: number }
  type Face = {
    face_id: number; photo_id: number; thumb_url: string; score: number | null
    /** Where the face sits, as fractions of the image. Null when the photo has
     *  no stored dimensions, in which case the whole picture is shown. */
    box: Box | null
  }
  const [faces, setFaces] = useState<Face[] | null>(null)
  const [picked, setPicked] = useState<Set<number>>(new Set())

  const load = useCallback(() => {
    api<{ items: Face[] }>(`/api/people/${personId}/faces`)
      .then((d) => setFaces(d.items || [])).catch(() => setFaces([]))
  }, [personId])
  useEffect(() => { load() }, [load])

  // Splitting takes FACE ids, not photo ids: a group shot holds several faces
  // and only one of them is the mistake.
  async function split() {
    try {
      await api(`/api/people/${personId}/split`,
        { method: 'POST', body: { face_ids: [...picked] } })
      setPicked(new Set()); load(); onChanged()
      toast('Moved to a new person')
    } catch (e) { toast(errorMessage(e)) }
  }

  async function detach() {
    try {
      for (const id of picked) {
        await api(`/api/people/faces/${id}/assign`, { method: 'POST', body: { person_id: null } })
      }
      setPicked(new Set()); load(); onChanged()
      toast('Removed from this person')
    } catch (e) { toast(errorMessage(e)) }
  }

  return (
    <Sheet title={`Faces grouped as ${name}`} onClose={onClose}>
      <p className="muted">Pick the ones that are not {name}.</p>
      {!faces ? <Spinner /> : !faces.length ? <p className="muted">No faces here.</p> : (
        <div className="faces-grid">
          {faces.map((f) => (
            <button key={f.face_id}
              className={`face-cell${picked.has(f.face_id) ? ' on' : ''}`}
              onClick={() => setPicked((cur) => {
                const n = new Set(cur)
                if (n.has(f.face_id)) n.delete(f.face_id); else n.add(f.face_id)
                return n
              })}>
              {/* Cropped to the face, not the photo. Choosing between four
                  copies of the same wide shot is impossible; choosing between
                  four faces is the whole task. Done with background-size and
                  -position so the browser crops a thumbnail it already has,
                  rather than this needing a second request per face. */}
              <span className="face-crop" style={f.box ? {
                backgroundImage: `url(${f.thumb_url})`,
                backgroundSize: `${100 / f.box.w}% ${100 / f.box.h}%`,
                backgroundPosition:
                  `${f.box.w < 1 ? (f.box.x / (1 - f.box.w)) * 100 : 50}% ` +
                  `${f.box.h < 1 ? (f.box.y / (1 - f.box.h)) * 100 : 50}%`,
              } : {
                backgroundImage: `url(${f.thumb_url})`,
                backgroundSize: 'cover',
                backgroundPosition: 'center',
              }} />
            </button>
          ))}
        </div>
      )}
      {!!picked.size && (
        <div className="faces-acts">
          <button className="btn primary" onClick={split}>
            These are someone else ({picked.size})
          </button>
          <button className="btn ghost" onClick={detach}>Not a person</button>
        </div>
      )}
    </Sheet>
  )
}


function RenameSheet({ initial, onClose, onSave }: { initial: string; onClose: () => void; onSave: (v: string) => void }) {
  return (
    <NameDialog title="Rename person" label="Name" cta="Save" initial={initial} maxLength={120}
      icon={NameIc.person} iconBg="#fce7f3" iconFg="#db2777" onSave={onSave} onClose={onClose} />
  )
}

/* ---------- Albums ---------- */


/** Things the library implies, offered rather than done.
 *
 *  Every card has both answers on it. A panel with only "make it" leaves
 *  dismissing to a corner ✕ that reads as "hide for now", and a suggestion
 *  that comes back tomorrow is how people learn to ignore the whole panel —
 *  so "No thanks" is a real button and it means never again.
 */
function Suggestions({ onMade, limit, onMore }: {
  onMade: () => void
  /** Show only the first few, with a link to the rest (Collections shows one). */
  limit?: number; onMore?: () => void
}) {
  const toast = useToast()
  const [items, setItems] = useState<Suggestion[] | null>(null)
  const [busy, setBusy] = useState('')
  // The suggestion open in the editor. Nothing is made until it says Save.
  const [editing, setEditing] = useState<Suggestion | null>(null)

  const load = useCallback(() => {
    api<{ items: Suggestion[] }>('/api/gallery/suggestions')
      .then((d) => setItems(d.items || [])).catch(() => setItems([]))
  }, [])
  useEffect(() => { load() }, [load])

  // Removed from the list here rather than by reloading: the answer is
  // already known, and a panel that blinks through a spinner to show one
  // fewer card draws the eye to exactly the thing that just went away.
  const drop = (key: string) => setItems((x) => (x || []).filter((s) => s.key !== key))

  async function make(s: Suggestion) {
    setBusy(s.key)
    try {
      await api('/api/gallery/creations', {
        method: 'POST',
        body: { kind: s.kind, photo_ids: s.photo_ids, title: s.title, key: s.key },
      })
      toast(s.kind === 'reel' ? 'Highlight saved to your gallery'
                              : 'Collage saved to your gallery')
      drop(s.key); onMade()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy('') }
  }

  async function no(s: Suggestion) {
    drop(s.key)
    try {
      await api('/api/gallery/suggestions/dismiss',
                { method: 'POST', body: { key: s.key } })
    } catch { /* it is already off the screen; re-showing it would be worse */ }
  }

  if (!items || !items.length) return null
  return (
    <div className={`sugg${limit != null ? ' compact' : ''}`}>
      {limit == null && <div className="sugg-head">Suggestions</div>}
      {(limit != null ? items.slice(0, limit) : items).map((s) => (
        <div key={s.key} className={`sugg-card${canEditSuggestion(s) ? ' tap' : ''}`}
          // The card itself opens the preview; the buttons inside stop the
          // click so "No thanks" does not open what it is dismissing.
          onClick={canEditSuggestion(s) ? () => setEditing(s) : undefined}>
          {s.covers && s.covers.length > 0 ? (
            <div className={`sugg-prev n${Math.min(3, s.covers.length)}`}>
              {s.covers.slice(0, 3).map((u) => <img key={u} src={u} loading="lazy" alt="" />)}
              <span className="sugg-kind" aria-hidden="true">{s.kind === 'reel' ? '▶' : '▦'}</span>
            </div>
          ) : (
            <div className="sugg-ic">
              {s.kind === 'reel' ? '🎞' : s.kind === 'collage' ? '🖼' : '🗂'}
            </div>
          )}
          <div className="sugg-main">
            <div className="sugg-title">{s.title}</div>
            <div className="sugg-detail">{s.detail}</div>
          </div>
          <div className="sugg-acts" onClick={(e) => e.stopPropagation()}>
            {limit != null && items.length > limit && onMore && (
              <button className="sugg-more" onClick={onMore}>{items.length - limit} more ideas</button>
            )}
            <button className="btn ghost sm" onClick={() => no(s)}>No thanks</button>
            {s.kind === 'file_documents' ? (
              // Filing lives in the documents screen; offering it here and
              // doing it there would be two places to keep in step.
              <button className="btn sm" onClick={() => no(s)}>Not here</button>
            ) : (
              canEditSuggestion(s) ? (
                <button className="btn sm" onClick={() => setEditing(s)}>Preview</button>
              ) : (
                // An older server sends no thumbnails to preview with.
                <button className="btn sm" disabled={busy === s.key}
                  onClick={() => make(s)}>
                  {busy === s.key ? 'Making…' : 'Make it'}
                </button>
              )
            )}
          </div>
        </div>
      ))}
      {editing && (
        <SuggestionEditor s={editing} onClose={() => setEditing(null)}
          onSaved={() => { drop(editing.key); setEditing(null); onMade() }}
          onNo={() => { void no(editing); setEditing(null) }} />
      )}
    </div>
  )
}


/** A person's face, cropped out of the photo it was found in.
 *
 *  The circle used to hold the MIDDLE of a whole photograph — a shoulder on
 *  any group shot, scenery on a landscape. The server sends where the face is
 *  as fractions of the cover photo, and the picture is scaled up by the
 *  inverse of that fraction and shifted so the face lands in the middle.
 *
 *  No box means an older server, or a face whose position was never recorded.
 *  It then shows the whole picture, because guessing a crop is worse. */
function faceCrop(box?: { x: number; y: number; w: number; h: number } | null)
    : React.CSSProperties {
  if (!box || !(box.w > 0) || !(box.h > 0)) return { objectFit: 'cover' }
  const scale = 1 / Math.min(box.w, box.h)
  const cx = (box.x + box.w / 2) * 100
  const cy = (box.y + box.h / 2) * 100
  return {
    objectFit: 'cover',
    // transform-origin puts the face at the pivot, so scaling grows AROUND
    // it rather than around the middle of the picture.
    transformOrigin: `${cx}% ${cy}%`,
    transform: `scale(${scale.toFixed(3)})`,
  }
}


function AlbumsGrid({ onOpen, canEdit }: {
  onOpen: (a: AlbumSummary) => void; canEdit: boolean
}) {
  const toast = useToast()
  const [albums, setAlbums] = useState<AlbumSummary[] | null>(null)
  const [creating, setCreating] = useState(false)
  const [ruling, setRuling] = useState(false)

  const load = useCallback(() => {
    api<{ albums: AlbumSummary[] }>('/api/gallery/albums')
      .then((d) => setAlbums(d.albums)).catch(() => setAlbums([]))
  }, [])
  useEffect(() => { load() }, [load])

  async function create(name: string) {
    try {
      await api('/api/gallery/albums', { method: 'POST', body: { name } })
      setCreating(false); load(); toast(`Album “${name}” created`)
    } catch (e) { toast(errorMessage(e, 'Could not create the album')) }
  }

  async function createRule(name: string, rule: AlbumRule) {
    try {
      await api('/api/gallery/albums', { method: 'POST', body: { name, rule } })
      setRuling(false); load(); toast(`Saved search “${name}” created`)
    } catch (e) { toast(errorMessage(e, 'Could not save that search')) }
  }

  if (!albums) return <Spinner />
  return (
    <div>
      {canEdit && (
        <div className="album-new">
          <button className="btn ghost" onClick={() => setCreating(true)}>＋ New album</button>
          <button className="btn ghost" onClick={() => setRuling(true)}>⌕ Saved search</button>
        </div>
      )}
      {albums.length === 0
        ? <Empty icon="🗂️" title="No albums yet"
            hint={canEdit ? 'Group photos into albums — a holiday, a project, receipts for the year.' : undefined} />
        : (
          <div className="album-grid">
            {albums.map((a) => (
              <button key={a.id} className="album" onClick={() => onOpen(a)}>
                <div className="album-cover">
                  {a.cover_url ? <img src={a.cover_url} loading="lazy" alt="" /> : <span>🗂️</span>}
                  {a.smart && <span className="album-rule-badge" title="A saved search">⌕</span>}
                </div>
                <div className="album-name">{a.name}</div>
                {/* The rule, in words. An album that fills itself for reasons
                    nobody can see is a folder people stop trusting — when it
                    shows the wrong photos, this line is the only way to tell
                    why. */}
                <div className="album-count">
                  {a.smart && a.rule_text ? a.rule_text
                    : `${a.count} photo${a.count === 1 ? '' : 's'}`}
                </div>
              </button>
            ))}
          </div>
        )}
      {creating && <NameSheet title="New album" label="Album name" cta="Create"
        placeholder="Goa 2025, Receipts, Family…" onClose={() => setCreating(false)} onSave={create} />}
      {ruling && <RuleSheet onClose={() => setRuling(false)} onSave={createRule} />}
    </div>
  )
}

/** Build the rule behind a saved search.
 *
 *  Called a SAVED SEARCH and not a "smart album" on purpose: this screen
 *  already has a thing called Smart albums, and that one is a suggestion made
 *  by clustering which becomes an ordinary album the moment it is accepted.
 *  Two features one tap apart, both called smart, would be indistinguishable
 *  in a support conversation.
 *
 *  The fields are the ones the gallery can already filter by, offered as
 *  choices rather than typed: a rule somebody types is a rule they can spell
 *  wrong, and a saved search that silently matches nothing because of a typo
 *  is the worst version of this feature. */
function RuleSheet({ initial, initialName, onClose, onSave }: {
  initial?: AlbumRule; initialName?: string
  onClose: () => void
  onSave: (name: string, rule: AlbumRule) => void | Promise<void>
}) {
  const [name, setName] = useState(initialName || '')
  const [rule, setRule] = useState<AlbumRule>(initial || {})
  const [labels, setLabels] = useState<{ label: string; count: number }[]>([])
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    // Only the categories this library actually contains. Offering "desert"
    // to somebody with no desert photographs is how a picker becomes a list
    // of dead ends — the same reason /labels filters by count.
    api<{ items: { label: string; count: number }[] }>('/api/gallery/labels')
      .then((d) => setLabels(d.items || [])).catch(() => setLabels([]))
  }, [])

  const set = (k: keyof AlbumRule & string, v: string | number | undefined) =>
    setRule((r: AlbumRule) => {
      const next: Record<string, unknown> = { ...r }
      if (v === undefined || v === '') delete next[k]
      else next[k] = v
      return next as AlbumRule
    })

  const empty = Object.keys(rule).length === 0
  const problem = !name.trim() ? 'Give it a name'
    : empty ? 'Choose at least one thing to match' : ''

  const YEARS: number[] = []
  for (let y = new Date().getFullYear(); y >= new Date().getFullYear() - 12; y--) YEARS.push(y)

  return (
    <Sheet title="Saved search" onClose={onClose}>
      <p className="muted">
        A saved search is a question, not a list. Photos that match it later
        show up on their own — nothing has to be filed.
      </p>
      <Field label="Name">
        <input className="inp" autoFocus value={name} maxLength={120}
          placeholder="Beach days, Videos from 2024…"
          onChange={(e) => setName(e.target.value)} />
      </Field>

      {!!labels.length && (
        <Field label="What is in the photo">
          <div className="rule-chips">
            {labels.slice(0, 24).map((l) => (
              <button key={l.label}
                className={`chip${rule.label === l.label ? ' on' : ''}`}
                onClick={() => set('label', rule.label === l.label ? undefined : l.label)}>
                {l.label} {l.count}
              </button>
            ))}
          </div>
        </Field>
      )}

      <Field label="Kind">
        <div className="rule-chips">
          {[['photo', 'Photos'], ['video', 'Videos']].map(([k, lbl]) => (
            <button key={k} className={`chip${rule.kind === k ? ' on' : ''}`}
              onClick={() => set('kind', rule.kind === k ? undefined : k)}>{lbl}</button>
          ))}
          <button className={`chip${rule.favourite ? ' on' : ''}`}
            onClick={() => set('favourite', rule.favourite ? undefined : 1)}>★ Favourites</button>
        </div>
      </Field>

      <Field label="When">
        <div className="rule-chips">
          <select className="inp rule-sel" value={rule.year ?? ''}
            onChange={(e) => set('year', e.target.value ? Number(e.target.value) : undefined)}>
            <option value="">Any year</option>
            {YEARS.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
          <select className="inp rule-sel" value={rule.month ?? ''}
            onChange={(e) => set('month', e.target.value ? Number(e.target.value) : undefined)}>
            <option value="">Any month</option>
            {['January', 'February', 'March', 'April', 'May', 'June', 'July',
              'August', 'September', 'October', 'November', 'December']
              .map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
          </select>
        </div>
      </Field>

      {problem && <p className="muted">{problem}</p>}
      <button className="btn primary block" disabled={!!problem || busy}
        onClick={async () => {
          if (problem || busy) return
          setBusy(true)
          try { await onSave(name.trim(), rule) } finally { setBusy(false) }
        }}>
        {busy ? 'Saving…' : 'Save'}
      </button>
    </Sheet>
  )
}


/** Shared create/rename sheet — an album name is the only field either one needs. */
function NameSheet({ title, label, cta, initial = '', placeholder, onClose, onSave }: {
  title: string; label: string; cta: string; initial?: string; placeholder?: string
  onClose: () => void; onSave: (v: string) => void | Promise<void>
}) {
  return (
    <NameDialog title={title} label={label} cta={cta} initial={initial} placeholder={placeholder || 'e.g. Goa trip 2026'}
      maxLength={120} icon={NameIc.album} iconBg="#dbeafe" iconFg="#2563eb" onSave={onSave} onClose={onClose} />
  )
}

function AlbumView({ album, onBack, canEdit }: {
  album: AlbumSummary; onBack: () => void; canEdit: boolean
}) {
  const toast = useToast()
  const u = useUpload()
  const [name, setName] = useState(album.name)
  const [view, setView] = useState<Photo | null>(null)
  const [renaming, setRenaming] = useState(false)
  const [adding, setAdding] = useState(false)
  const [addChoice, setAddChoice] = useState(false)
  const [confirmDel, setConfirmDel] = useState(false)

  // Was a single `limit=300`. An album past 300 photos showed 300 of them and
  // said nothing, which is the same silent truncation the person view had.
  const { items, total, videos, more, done, loadMore, reload, drop, patch } =
    usePagedPhotos(`/api/gallery?album=${album.id}`)
  const load = reload

  // Uploads aimed at this album land here as each batch completes.
  useEffect(() => u.onBatchDone(() => reload()), []) // eslint-disable-line react-hooks/exhaustive-deps

  async function uploadInto(all: File[]) {
    if (!all.length) return   // the picker was dismissed; nothing happened, say nothing
    const arr = all.filter(looksLikeImage)
    const notPhotos = all.length - arr.length
    if (!arr.length) {
      toast(notPhotos === 1 ? 'That is not a photo or video' : 'None of those are photos or videos')
      return
    }
    if (notPhotos > 0) {
      toast(`Skipped ${notPhotos} item${notPhotos === 1 ? '' : 's'} that ${notPhotos === 1 ? 'is' : 'are'} not a photo or video`)
    }
    const CHUNK = 30
    const persist = arr.length <= CHUNK
    let queued = 0
    for (let i = 0; i < arr.length; i += CHUNK) {
      queued += await u.enqueue(arr.slice(i, i + CHUNK), { persist, albumId: album.id })
    }
    if (queued > 0) {
      toast(`Uploading ${queued.toLocaleString()} photo${queued === 1 ? '' : 's'} into “${name}”`)
    } else {
      toast('Those photos are already in this album')
    }
  }

  async function rename(v: string) {
    try {
      await api(`/api/gallery/albums/${album.id}`, { method: 'PUT', body: { name: v } })
      setName(v); setRenaming(false); toast('Album renamed')
    } catch (e) { toast(errorMessage(e, 'Could not rename the album')) }
  }

  async function destroy() {
    try {
      await api(`/api/gallery/albums/${album.id}`, { method: 'DELETE' })
      toast('Album deleted — the photos are still in your gallery')
      onBack()
    } catch (e) { toast(errorMessage(e, 'Could not delete the album')); setConfirmDel(false) }
  }

  async function addPhotos(ids: number[]) {
    if (!ids.length) { setAdding(false); return }
    try {
      const r = await api<{ added: number }>(`/api/gallery/albums/${album.id}/photos`,
        { method: 'POST', body: { photo_ids: ids } })
      setAdding(false); load()
      toast(`Added ${r.added} photo${r.added === 1 ? '' : 's'}`)
    } catch (e) { toast(errorMessage(e, 'Could not add those photos')) }
  }

  async function removeFromAlbum(p: Photo) {
    try {
      await api(`/api/gallery/albums/${album.id}/remove`, { method: 'POST', body: { photo_ids: [p.id] } })
      drop(p.id)
      setView(null); toast('Removed from album')
    } catch (e) { toast(errorMessage(e, 'Could not remove it')) }
  }

  async function toggleFav(p: Photo) {
    await api(`/api/gallery/${p.id}/favourite`, { method: 'POST' })
    patch(p.id, (x) => ({ ...x, is_favourite: x.is_favourite ? 0 : 1 }))
    setView((v) => v && v.id === p.id ? { ...v, is_favourite: v.is_favourite ? 0 : 1 } : v)
  }

  async function trash(p: Photo) {
    await api(`/api/gallery/${p.id}`, { method: 'DELETE' })
    drop(p.id)
    setView(null); toast('Moved to trash')
  }

  const count = total || album.count
  // A SAVED SEARCH has no membership to edit. "Add" would file a photo into a
  // list this view never reads, and "Remove" would look broken — the rule
  // simply puts it back on the next load. The rule itself is the subtitle, so
  // the screen still says why these photos are here.
  const isRule = !!album.smart
  return (
    <div className="screen">
      <TopBar title={name}
        sub={isRule && album.rule_text
          ? `${album.rule_text} · ${mediaCount(count, total ? videos : null)}`
          : mediaCount(count, total ? videos : null)}
        onBack={onBack}
        right={canEdit ? (
          <div style={{ display: 'flex', gap: 8 }}>
            <button className="btn ghost sm" onClick={() => setRenaming(true)}>Rename</button>
            {!isRule && <button className="btn sm" onClick={() => setAddChoice(true)}>＋ Add</button>}
          </div>
        ) : undefined} />

      {!items ? <Spinner />
        : items.length === 0
          ? <Empty icon="🗂️" title="This album is empty"
              hint={canEdit ? 'Tap ＋ Add to put photos in it.' : undefined} />
          : (
            <>
              <PhotoGrid photos={items} onOpen={setView} />
              <InfiniteSentinel onHit={loadMore} done={done} loading={more}
                shown={items.length} total={total} />
            </>
          )}

      {canEdit && (
        <button className="btn danger block" style={{ marginTop: 24 }} onClick={() => setConfirmDel(true)}>
          Delete album
        </button>
      )}

      {/* NO `accept` here either — same iOS HEIC transcode trap as the main
          input; see the long note above the gallery picker. */}
      <input id={ALBUM_INPUT_ID} type="file" multiple className="file-offscreen"
        onChange={(e) => {
          const files = e.target.files
          const snapshot = files ? Array.from(files) : []
          e.currentTarget.value = ''   // so picking the same photo again re-fires change
          setAddChoice(false)
          uploadInto(snapshot).catch(() => toast('Those photos could not be queued'))
        }} />

      {renaming && <NameSheet title="Rename album" label="Album name" cta="Save" initial={name}
        onClose={() => setRenaming(false)} onSave={rename} />}
      {addChoice && (
        <Sheet title="Add photos" onClose={() => setAddChoice(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 16 }}>
            Add photos already in your gallery, or upload new ones from this
            {isIOS ? ' device' : ' computer'} straight into “{name}”.
          </p>
          <div style={{ display: 'grid', gap: 10 }}>
            <button className="btn block" onClick={() => { setAddChoice(false); setAdding(true) }}>
              Choose from your gallery
            </button>
            {/* A <label for>, like every other picker trigger here, so the tap
                opens the file dialog as its own default action. */}
            <label className="btn ghost block" htmlFor={ALBUM_INPUT_ID} role="button" tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  document.getElementById(ALBUM_INPUT_ID)?.click()
                }
              }}>
              Upload from this {isIOS ? 'device' : 'computer'}
            </label>
          </div>
        </Sheet>
      )}
      {adding && <PhotoPicker exclude={new Set((items ?? []).map((p) => p.id))}
        onClose={() => setAdding(false)} onAdd={addPhotos} />}
      {confirmDel && (
        <Sheet title="Delete this album?" onClose={() => setConfirmDel(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 16 }}>
            “{name}” will be removed. The <b>{count} photo{count === 1 ? '' : 's'} stay in your
            gallery</b> — only the album disappears.
          </p>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn ghost block" onClick={() => setConfirmDel(false)}>Cancel</button>
            <button className="btn danger block" onClick={destroy}>Delete album</button>
          </div>
        </Sheet>
      )}
      {view && <Lightbox photo={view} onClose={() => setView(null)} onFav={() => toggleFav(view)}
        onTrash={() => trash(view)} canEdit={canEdit} list={items ?? undefined} onNavigate={setView}
        {...(isRule ? {} : { albumId: album.id,
                             onRemoveFromAlbum: () => removeFromAlbum(view) })} />}
    </div>
  )
}

/** Multi-select grid for choosing photos to add to an album. */
function PhotoPicker({ exclude, onClose, onAdd }: {
  exclude: Set<number>; onClose: () => void; onAdd: (ids: number[]) => void
}) {
  const [items, setItems] = useState<Photo[] | null>(null)
  const [sel, setSel] = useState<Set<number>>(new Set())
  const [typed, setTyped] = useState('')
  const [query, setQuery] = useState('')
  useEffect(() => {
    const t = window.setTimeout(() => setQuery(typed.trim()), 300)
    return () => window.clearTimeout(t)
  }, [typed])

  useEffect(() => {
    setItems(null)
    const p = new URLSearchParams({ limit: '300' })
    if (query) p.set('q', query)
    api<{ items: Photo[] }>(`/api/gallery?${p}`)
      .then((d) => setItems(d.items.filter((x) => !exclude.has(x.id))))
      .catch(() => setItems([]))
  }, [query]) // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (id: number) => setSel((s) => {
    const n = new Set(s)
    n.has(id) ? n.delete(id) : n.add(id)
    return n
  })

  return (
    <Sheet title="Add photos" onClose={onClose}>
      <div className="searchbar" style={{ marginBottom: 12 }}>
        <span className="searchbar-ic" aria-hidden="true">🔍</span>
        <input value={typed} onChange={(e) => setTyped(e.target.value)} type="search"
          autoComplete="off" placeholder="Search your photos" aria-label="Search photos" />
        {!!typed && <button className="searchbar-x" onClick={() => setTyped('')} aria-label="Clear search">✕</button>}
      </div>

      <div className="pick-scroll">
        {!items ? <Spinner />
          : items.length === 0
            ? <Empty icon="🖼️" title={query ? 'No matches' : 'Nothing left to add'}
                hint={query ? undefined : 'Every photo is already in this album.'} />
            : (
              <div className="photo-grid">
                {items.map((p) => (
                  <button key={p.id} className={`thumb pick${sel.has(p.id) ? ' on' : ''}`} onClick={() => toggle(p.id)}>
                    <img src={p.thumb_url || p.url} loading="lazy" alt="" />
                    <span className="pick-tick">{sel.has(p.id) ? '✓' : ''}</span>
                  </button>
                ))}
              </div>
            )}
      </div>

      <button className="btn block" style={{ marginTop: 14 }} disabled={!sel.size}
        onClick={() => onAdd([...sel])}>
        {sel.size ? `Add ${sel.size} photo${sel.size === 1 ? '' : 's'}` : 'Select photos to add'}
      </button>
    </Sheet>
  )
}

/** Put the given photo(s) into an album — or into a brand-new one. */
function AlbumPickSheet({ photoIds, inAlbums, onClose, onDone }: {
  photoIds: number[]; inAlbums: number[]; onClose: () => void; onDone: () => void
}) {
  const toast = useToast()
  const [albums, setAlbums] = useState<AlbumSummary[] | null>(null)
  const [creating, setCreating] = useState(false)
  const [busy, setBusy] = useState(0)
  const member = new Set(inAlbums)

  const load = useCallback(() => {
    api<{ albums: AlbumSummary[] }>('/api/gallery/albums')
      .then((d) => setAlbums(d.albums)).catch(() => setAlbums([]))
  }, [])
  useEffect(() => { load() }, [load])

  async function toggle(a: AlbumSummary) {
    setBusy(a.id)
    const path = member.has(a.id) ? `/api/gallery/albums/${a.id}/remove` : `/api/gallery/albums/${a.id}/photos`
    try {
      await api(path, { method: 'POST', body: { photo_ids: photoIds } })
      onDone(); load()
      toast(member.has(a.id) ? `Removed from ${a.name}` : `Added to ${a.name}`)
    } catch (e) { toast(errorMessage(e, 'Could not update the album')) }
    finally { setBusy(0) }
  }

  async function create(name: string) {
    try {
      await api('/api/gallery/albums', { method: 'POST', body: { name, photo_ids: photoIds } })
      setCreating(false); onDone(); load(); toast(`Added to new album “${name}”`)
    } catch (e) { toast(errorMessage(e, 'Could not create the album')) }
  }

  return (
    <div onClick={(e) => e.stopPropagation()}>
      <Sheet title="Add to album" onClose={onClose}>
        <button className="btn ghost block" style={{ marginBottom: 12 }} onClick={() => setCreating(true)}>
          ＋ New album
        </button>
        {!albums ? <Spinner />
          : albums.length === 0
            ? <p className="muted" style={{ fontSize: 13.5 }}>You don’t have any albums yet — create your first one above.</p>
            : (
              <div className="list">
                {albums.map((a) => (
                  <button key={a.id} className="card album-row" disabled={busy === a.id} onClick={() => toggle(a)}>
                    <div className="album-row-cover">
                      {a.cover_url ? <img src={a.cover_url} alt="" loading="lazy" /> : <span>🗂️</span>}
                    </div>
                    <div style={{ flex: 1, minWidth: 0, textAlign: 'left' }}>
                      <div style={{ fontWeight: 700 }}>{a.name}</div>
                      <div className="sub" style={{ fontSize: 12 }}>{a.count} photo{a.count === 1 ? '' : 's'}</div>
                    </div>
                    <span className={`album-check${member.has(a.id) ? ' on' : ''}`}>
                      {busy === a.id ? '…' : member.has(a.id) ? '✓' : '＋'}
                    </span>
                  </button>
                ))}
              </div>
            )}
        {creating && <NameSheet title="New album" label="Album name" cta="Create"
          placeholder="Goa 2025, Receipts, Family…" onClose={() => setCreating(false)} onSave={create} />}
      </Sheet>
    </div>
  )
}

/* ---------- Trash ---------- */

function TrashView({ onBack, canEdit }: { onBack: () => void; canEdit: boolean }) {
  const toast = useToast()
  const [items, setItems] = useState<Photo[] | null>(null)

  const load = useCallback(() => {
    api<{ items: Photo[] }>('/api/gallery/trash').then((d) => setItems(d.items)).catch(() => setItems([]))
  }, [])
  useEffect(() => { load() }, [load])
  const drop = (id: number) => setItems((xs) => xs?.filter((x) => x.id !== id) ?? null)

  return (
    <BinView title="Trash" noun="photo" tone="#475569" layout="grid" canEdit={canEdit} onBack={onBack}
      items={items && items.map((p) => ({
        id: p.id, title: p.caption || (p.kind === 'video' ? 'Video' : 'Photo'),
        sub: p.taken_at ? fmtDate(p.taken_at) : undefined,
        thumb: <img src={p.thumb_url || p.url} alt="" loading="lazy" />,
      }))}
      onRestore={async (id) => { await api(`/api/gallery/${id}/restore`, { method: 'POST' }); drop(id); toast('Restored') }}
      onDestroy={async (id) => { await api(`/api/gallery/${id}/permanent`, { method: 'DELETE' }); drop(id); toast('Deleted forever') }}
      onRestoreAll={async () => {
        const all = items || []
        let n = 0
        for (const p of all) { try { await api(`/api/gallery/${p.id}/restore`, { method: 'POST' }); n++ } catch { /* keep going */ } }
        load(); toast(`${n} restored`)
      }}
      onEmpty={async () => {
        try {
          const r = await api<{ deleted: number }>('/api/gallery/trash/empty', { method: 'POST' })
          setItems([]); toast(`Deleted ${r.deleted} photo${r.deleted === 1 ? '' : 's'} forever`)
        } catch { toast('Could not empty trash') }
      }} />
  )
}

/* ---------- Duplicates ---------- */

function IcDuplicate({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
      strokeLinecap="round" strokeLinejoin="round">
      <rect x="8" y="8" width="12" height="12" rx="2" />
      <path d="M4 16V6a2 2 0 0 1 2-2h10" />
    </svg>
  )
}

type DupMode = 'exact' | 'similar'
const STRICTNESS = [
  { key: 0, label: 'Identical look' },
  { key: 2, label: 'Very similar' },
  { key: 4, label: 'Similar' },
]

function DuplicatesView({ onBack, canEdit, initialMode = 'exact' }: {
  onBack: (changed: boolean) => void; canEdit: boolean; initialMode?: DupMode
}) {
  const toast = useToast()
  useOverlayBack(() => onBack(false))
  const [mode, setMode] = useState<DupMode>(initialMode)
  const [dist, setDist] = useState(2) // perceptual strictness for 'similar'
  const [data, setData] = useState<DuplicatesData | null>(null)
  const [keep, setKeep] = useState<Record<string, number>>({}) // hash -> id to keep
  const [skip, setSkip] = useState<Set<string>>(new Set())     // hashes to leave untouched
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const changed = useRef(false)
  const isSimilar = mode === 'similar'
  const noun = isSimilar ? 'similar' : 'duplicate'

  const load = useCallback(() => {
    setData(null)
    const url = mode === 'similar' ? `/api/gallery/similar?distance=${dist}` : '/api/gallery/duplicates'
    api<DuplicatesData>(url)
      .then((d) => { setData(d); setKeep(Object.fromEntries(d.groups.map((g) => [g.hash, g.keep_id]))); setSkip(new Set()) })
      .catch(() => setData({ groups: [], group_count: 0, extra: 0 }))
  }, [mode, dist])
  useEffect(() => { load() }, [load])

  const deleteIds = (): number[] => {
    if (!data) return []
    const ids: number[] = []
    for (const g of data.groups) {
      if (skip.has(g.hash)) continue
      const keepId = keep[g.hash] ?? g.keep_id
      for (const it of g.items) if (it.id !== keepId) ids.push(it.id)
    }
    return ids
  }
  const delCount = deleteIds().length

  async function resolve() {
    const ids = deleteIds()
    if (!ids.length) return
    setBusy(true)
    try {
      const r = await api<{ trashed: number }>('/api/gallery/duplicates/resolve', { method: 'POST', body: { delete_ids: ids } })
      changed.current = true
      toast(`Moved ${r.trashed} photo${r.trashed === 1 ? '' : 's'} to trash`)
      setConfirm(false)
      load() // re-scan; should now be clean
    } catch { toast('Could not remove photos') }
    finally { setBusy(false) }
  }

  return (
    <div className="screen">
      <TopBar title="Find duplicates" onBack={() => onBack(changed.current)}
        sub={data ? `${data.group_count} set${data.group_count === 1 ? '' : 's'}` : undefined} />

      {/* mode switch: exact byte-copies vs perceptual look-alikes */}
      <div className="seg4 dup-modes">
        <button className={mode === 'exact' ? 'on' : ''} onClick={() => setMode('exact')}>Exact copies</button>
        <button className={mode === 'similar' ? 'on' : ''} onClick={() => setMode('similar')}>Similar photos</button>
      </div>
      {isSimilar && (
        <div className="dup-strict">
          {STRICTNESS.map((s) => (
            <button key={s.key} className={`chip${dist === s.key ? ' on' : ''}`} onClick={() => setDist(s.key)}>{s.label}</button>
          ))}
        </div>
      )}

      {!data ? <div><Spinner />{isSimilar && <p className="muted" style={{ textAlign: 'center', fontSize: 12.5 }}>Analysing photos…</p>}</div>
        : data.groups.length === 0
          ? <Empty icon="🎉" title={isSimilar ? 'No similar photos' : 'No duplicates'}
              hint={isSimilar ? 'No near-duplicate look-alikes at this strictness.' : 'Every photo in your gallery is unique.'} />
          : (
            <>
              <div className="dup-hero card">
                <div className="dup-hero-n">{data.extra}</div>
                <div className="dup-hero-txt">
                  <b>{data.extra} {noun} photo{data.extra === 1 ? '' : 's'}</b> across {data.group_count} set{data.group_count === 1 ? '' : 's'}.
                  <span className="muted"> {isSimilar
                    ? 'Look-alikes — resized, re-saved or lightly edited copies. Review each before removing.'
                    : 'One copy from each set is kept — tap a photo to choose which.'}</span>
                  {isSimilar && !!data.skipped && <span className="muted"> ({data.skipped} large group{data.skipped === 1 ? '' : 's'} skipped for safety.)</span>}
                </div>
              </div>

              <div className="dup-list">
                {data.groups.map((g) => (
                  <DupGroup key={g.hash} g={g} noun={noun} keepId={keep[g.hash] ?? g.keep_id} skipped={skip.has(g.hash)}
                    onKeep={(id) => setKeep((m) => ({ ...m, [g.hash]: id }))}
                    onToggleSkip={() => setSkip((s) => { const n = new Set(s); n.has(g.hash) ? n.delete(g.hash) : n.add(g.hash); return n })} />
                ))}
              </div>
              {canEdit && (
                <div className="dup-actionbar">
                  <div className="dup-count">{delCount ? `${delCount} to remove` : 'Nothing selected'}</div>
                  <button className="btn danger" disabled={!delCount || busy} onClick={() => setConfirm(true)}>
                    Move {delCount || ''} to Trash
                  </button>
                </div>
              )}
            </>
          )}

      {confirm && (
        <Sheet title="Move to trash?" onClose={() => setConfirm(false)}>
          <p className="muted" style={{ fontSize: 13.5, marginBottom: 16 }}>
            {delCount} {noun} photo{delCount === 1 ? '' : 's'} will be moved to Trash, keeping one copy of each set.
            You can restore them from Trash anytime.
          </p>
          <div style={{ display: 'flex', gap: 10 }}>
            <button className="btn ghost block" onClick={() => setConfirm(false)}>Cancel</button>
            <button className="btn danger block" disabled={busy} onClick={resolve}>{busy ? 'Removing…' : `Move ${delCount} to Trash`}</button>
          </div>
        </Sheet>
      )}
    </div>
  )
}

function DupGroup({ g, noun, keepId, skipped, onKeep, onToggleSkip }: {
  g: DuplicateGroup; noun: string; keepId: number; skipped: boolean
  onKeep: (id: number) => void; onToggleSkip: () => void
}) {
  return (
    <div className={`dup-group card${skipped ? ' skipped' : ''}`}>
      <div className="dup-group-head">
        <span>{g.count} {noun === 'similar' ? 'similar' : 'copies'}</span>
        <button className="dup-skip" onClick={onToggleSkip}>{skipped ? 'Include' : 'Skip set'}</button>
      </div>
      <div className="dup-thumbs">
        {g.items.map((p) => {
          const isKeep = p.id === keepId
          return (
            <button key={p.id} className={`dup-thumb${!skipped && isKeep ? ' keep' : ''}${!skipped && !isKeep ? ' del' : ''}`}
              onClick={() => onKeep(p.id)} title={isKeep ? 'Kept' : 'Tap to keep this one'}>
              <img src={p.thumb_url || p.url} loading="lazy" />
              {!skipped && (isKeep
                ? <span className="dup-badge keep">✓ Keep</span>
                : <span className="dup-badge del">Remove</span>)}
            </button>
          )
        })}
      </div>
    </div>
  )
}

/* ---------- Memories ---------- */

function Memories({ onOpen }: { onOpen: (p: Photo) => void }) {
  const [data, setData] = useState<{ groups: MemoryGroup[]; date: string } | null>(null)
  useEffect(() => { api<{ groups: MemoryGroup[]; date: string }>('/api/gallery/memories').then(setData).catch(() => setData({ groups: [], date: '' })) }, [])
  if (!data) return <Spinner />
  if (!data.groups.length) return <Empty icon="🕰️" title="No memories today" hint="Photos from this day in past years will appear here" />
  return (
    <div>
      <div className="card" style={{ background: 'linear-gradient(135deg,#f43f5e,#f59e0b)', color: '#fff', marginBottom: 14 }}>
        <div style={{ fontSize: 13, opacity: 0.9 }}>On this day · {data.date}</div>
        <div style={{ fontSize: 20, fontWeight: 800 }}>Your memories 🎞️</div>
      </div>
      {data.groups.map((g) => (
        <div key={g.years}>
          <div className="section-title">{g.label}</div>
          <PhotoGrid photos={g.items} onOpen={onOpen} />
        </div>
      ))}
    </div>
  )
}
