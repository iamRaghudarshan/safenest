import { useEffect, useState } from 'react'
import { api } from '../api'
import { useNav } from '../nav'
import { useAuth } from '../auth'
import { formatBytes } from '../maintenance'
import type { AlbumSummary, PersonSummary } from '../types'

/**
 * Media → Collections: the phone's design B laid out for a wide screen.
 *
 * Everything in the library is one click from here — the storage card and
 * six counts, People, Albums (New album first), every collection and the two
 * clean-up tools. All counts are read in ONE round of concurrent requests; a
 * count that fails is left out rather than blanking the screen.
 */
export type CollectionTarget = 'all' | 'fav' | 'albums' | 'people' | 'places' | 'memories'
  | 'archive' | 'videos' | 'shots' | 'recent' | 'smart'

type Counts = {
  used: number | null; free: number | null
  photos: number; videos: number; documents: number; people: number; albums: number; places: number
  fav: number; shots: number; archived: number; trash: number; memories: number; total: number
}

const isUnnamed = (n: string) => !n.trim() || /^person\s*\d+$/i.test(n.trim())

export function GalleryCollections({ onTab, onPerson, onAlbum, onTrash, onDuplicates, onNewAlbum, canEdit, faceStyle, rev }: {
  onTab: (t: CollectionTarget) => void
  onPerson: (p: PersonSummary) => void
  onAlbum: (a: AlbumSummary) => void
  onTrash: () => void
  onDuplicates: () => void
  onNewAlbum: () => void
  canEdit: boolean
  faceStyle: (box?: PersonSummary['box']) => React.CSSProperties | undefined
  rev: number
}) {
  const { go } = useNav()
  const { can } = useAuth()
  const [c, setC] = useState<Counts | null>(null)
  const [people, setPeople] = useState<PersonSummary[]>([])
  const [albums, setAlbums] = useState<AlbumSummary[]>([])

  useEffect(() => {
    let live = true
    const safe = <T,>(p: string) => api<T>(p).catch(() => null)
    type Tot = { total: number } | null
    Promise.all([
      safe<{ mine?: { bytes?: number }; bytes?: number; disk?: { free?: number } }>('/api/system/storage'),
      safe<{ photos: number; videos: number; documents: number; people: number; albums: number; places: number }>('/api/gallery/summary'),
      safe<{ people: PersonSummary[] }>('/api/people?min_photos=2&quality=1&limit=12'),
      safe<{ albums: AlbumSummary[] }>('/api/gallery/albums'),
      safe<Tot>('/api/gallery?fav=1&limit=1'),
      safe<Tot>('/api/gallery?kind=screenshots&limit=1'),
      safe<Tot>('/api/gallery?archived=1&limit=1'),
      safe<{ items: unknown[] }>('/api/gallery/trash'),
      safe<Tot>('/api/gallery/memories'),
      safe<Tot>('/api/gallery?limit=1'),
    ]).then(([st, sum, pp, al, fav, shots, arc, tr, mem, all]) => {
      if (!live) return
      setPeople(pp?.people ?? [])
      setAlbums(al?.albums ?? [])
      setC({
        used: st ? (st.mine?.bytes ?? st.bytes ?? 0) : null,
        free: st?.disk?.free ?? null,
        photos: sum?.photos ?? 0, videos: sum?.videos ?? 0, documents: sum?.documents ?? 0,
        people: sum?.people ?? 0, albums: sum?.albums ?? al?.albums.length ?? 0, places: sum?.places ?? 0,
        fav: fav?.total ?? 0, shots: shots?.total ?? 0, archived: arc?.total ?? 0,
        trash: tr?.items.length ?? 0, memories: mem?.total ?? 0, total: all?.total ?? 0,
      })
    })
    return () => { live = false }
  }, [rev])

  if (!c) return <div className="col-wrap"><div className="col-skel" /></div>

  const n = (v: number) => v.toLocaleString()
  const unnamed = people.filter((p) => isUnnamed(p.name)).length
  const usedPct = c.used != null && c.free != null && c.used + c.free > 0
    ? Math.max(2, Math.round((c.used / (c.used + c.free)) * 100)) : null

  const tiles: { k: string; label: string; v: number; g: string; on: () => void }[] = [
    { k: 'photos', label: 'Photos', v: c.photos, g: '#2563eb,#1e40af', on: () => onTab('all') },
    { k: 'videos', label: 'Videos', v: c.videos, g: '#fb7185,#be123c', on: () => onTab('videos') },
    ...(can('documents') ? [{ k: 'docs', label: 'Documents', v: c.documents, g: '#22c55e,#15803d', on: () => go('documents') }] : []),
    { k: 'people', label: 'People', v: c.people, g: '#fbbf24,#b45309', on: () => onTab('people') },
    { k: 'places', label: 'Places', v: c.places, g: '#34d399,#047857', on: () => onTab('places') },
    { k: 'albums', label: 'Albums', v: c.albums, g: '#a78bfa,#6d28d9', on: () => onTab('albums') },
  ]

  type Row = { k: string; icon: string; title: string; sub: string; tone: string; on: () => void }
  const coll: Row[] = [
    { k: 'fav', icon: '♥', title: 'Favourites', sub: `${n(c.fav)} photo${c.fav === 1 ? '' : 's'}`, tone: '#e5484d', on: () => onTab('fav') },
    { k: 'smart', icon: '✦', title: 'What is in them', sub: 'Search by what a photo shows: beach, cake, dog', tone: '#7c3aed', on: () => onTab('smart') },
    ...(c.total > 0 ? [{ k: 'recent', icon: '◷', title: 'Recently added', sub: 'Newest backed up first', tone: '#2563eb', on: () => onTab('recent') }] : []),
    ...(c.archived > 0 ? [{ k: 'archive', icon: '▣', title: 'Archive', sub: `${n(c.archived)} hidden from the timeline`, tone: '#64748b', on: () => onTab('archive') }] : []),
    ...(c.shots > 0 ? [{ k: 'shots', icon: '▯', title: 'Screenshots', sub: `${n(c.shots)} screenshot${c.shots === 1 ? '' : 's'}`, tone: '#8b5cf6', on: () => onTab('shots') }] : []),
    ...(c.memories > 0 ? [{ k: 'memories', icon: '✧', title: 'On this day', sub: `${n(c.memories)} from earlier years`, tone: '#f59e0b', on: () => onTab('memories') }] : []),
  ]
  const tools: Row[] = [
    ...(canEdit ? [{ k: 'dup', icon: '⧉', title: 'Free up space', sub: 'Duplicate and look-alike photos', tone: '#f97316', on: onDuplicates }] : []),
    { k: 'bin', icon: '🗑', title: 'Recently deleted', sub: c.trash ? `${n(c.trash)} waiting` : 'Empty', tone: '#64748b', on: onTrash },
  ]
  const list = (rows: Row[], cls: string) => (
    <div className={`col-list ${cls}`}>
      {rows.map((r) => (
        <button key={r.k} className="col-li" data-k={`coll-${r.k}`} onClick={r.on}>
          <i style={{ background: r.tone }} aria-hidden="true">{r.icon}</i>
          <span><b>{r.title}</b><small>{r.sub}</small></span>
          <u aria-hidden="true">›</u>
        </button>
      ))}
    </div>
  )

  return (
    <div className="col-wrap">
      <div className="col-r1">
        <div className="col-hero">
          <small>ON YOUR COMPUTER</small>
          <b>{c.used != null ? `${formatBytes(c.used)} used` : 'Storage'}</b>
          {usedPct != null && <div className="col-bar"><i style={{ width: `${usedPct}%` }} /></div>}
          <div className="col-m">
            <span>{n(c.photos)} photos · {n(c.videos)} videos{can('documents') ? ` · ${n(c.documents)} documents` : ''}</span>
            {c.free != null && <span>{formatBytes(c.free)} free</span>}
          </div>
        </div>
        <div className="col-counts">
          {tiles.map((t) => (
            <button key={t.k} className="col-cc" style={{ background: `linear-gradient(150deg,${t.g})` }} onClick={t.on}>
              <b>{t.label}</b><small>{n(t.v)}</small>
            </button>
          ))}
        </div>
      </div>

      {people.length > 0 && (
        <section>
          <div className="col-sh">
            <span><b>People</b>{unnamed > 0 && <small>{unnamed} still to name</small>}</span>
            <button className="col-link" onClick={() => onTab('people')}>See all</button>
          </div>
          <div className="col-faces">
            {people.map((p) => (
              <button key={p.id} className={`col-face${isUnnamed(p.name) ? ' new' : ''}`} onClick={() => onPerson(p)}>
                <i>{p.cover_url ? <img src={p.cover_url} loading="lazy" alt="" style={faceStyle(p.box)} /> : null}</i>
                <span>{isUnnamed(p.name) ? 'Add a name' : p.name}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      <section>
        <div className="col-sh">
          <span><b>Albums</b>{albums.length > 0 && <small>{albums.length}</small>}</span>
          <button className="col-link" onClick={() => onTab('albums')}>See all</button>
        </div>
        <div className="col-albums">
          {canEdit && (
            <button className="col-alb add" onClick={onNewAlbum}>
              <div className="col-ph">+</div><b>New album</b>
            </button>
          )}
          {albums.slice(0, canEdit ? 5 : 6).map((a) => (
            <button key={a.id} className="col-alb" onClick={() => onAlbum(a)}>
              <div className="col-ph">{a.cover_url && <img src={a.cover_url} loading="lazy" alt="" />}</div>
              <b>{a.name}</b><small>{a.count} item{a.count === 1 ? '' : 's'}</small>
            </button>
          ))}
        </div>
      </section>

      <div className="col-r3">
        <section><div className="col-sh"><b>Collections</b></div>{list(coll, '')}</section>
        <section><div className="col-sh"><b>Tools</b></div>{list(tools, 'one')}</section>
      </div>
    </div>
  )
}
