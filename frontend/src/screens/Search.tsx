// One search box for everything: records, documents, photos, screens and
// settings in one ranked page (design SA "Aurora", the same as the phone).
//
// Before this, finding "that electricity bill" meant remembering whether it was
// filed as an expense, a document or a photo, then searching that screen. The
// point of searching is not having to know where you put it.
import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { api } from '../api'
import { useAuth } from '../auth'
import { useNav } from '../nav'
import { useToast } from '../toast'
import { setOpenTarget, revealSetting } from '../openTarget'
import { matchDestinations, type Destination } from '../searchDestinations'
import { Lightbox } from './Gallery'
import type { ModuleKey, Photo, SearchGroup, SearchHit, SearchResults } from '../types'
import './search.css'

/** How each kind of result is drawn: glyph, colour, and the noun on the top card. */
const KIND: Record<string, { e: string; c: string; one: string }> = {
  expenses: { e: '💸', c: 'var(--c-expenses)', one: 'Expense' },
  documents: { e: '📄', c: 'var(--c-documents)', one: 'Document' },
  folders: { e: '📁', c: 'var(--c-documents)', one: 'Folder' },
  notes: { e: '📝', c: '#d97706', one: 'Note' },
  reminders: { e: '🔔', c: 'var(--c-reminders)', one: 'Reminder' },
  todos: { e: '✅', c: 'var(--c-todo)', one: 'Task' },
  cards: { e: '💳', c: 'var(--c-cards)', one: 'Card' },
  loans: { e: '🏦', c: 'var(--c-loans)', one: 'Loan' },
  insurance: { e: '🛡️', c: 'var(--c-insurance)', one: 'Policy' },
  investments: { e: '📈', c: 'var(--c-investments)', one: 'Investment' },
  habits: { e: '🔁', c: 'var(--c-habits)', one: 'Habit' },
  memories: { e: '🎙️', c: '#7c3aed', one: 'Memory' },
  vault: { e: '🔒', c: 'var(--c-vault)', one: 'Password' },
  albums: { e: '📚', c: 'var(--c-gallery)', one: 'Album' },
  people: { e: '🙂', c: 'var(--c-gallery)', one: 'Person' },
  photos: { e: '🖼️', c: 'var(--c-gallery)', one: 'Photo' },
}
const kindOf = (k: string) => KIND[k] ?? { e: '•', c: '#64748b', one: 'Result' }

/** The filter chips, and which result kinds each one holds. */
const CATS: { key: string; label: string; kinds: string[] }[] = [
  { key: 'photos', label: 'Photos', kinds: ['photos', 'albums', 'people'] },
  { key: 'files', label: 'Files', kinds: ['documents', 'folders'] },
  { key: 'notes', label: 'Notes', kinds: ['notes'] },
  { key: 'money', label: 'Money', kinds: ['expenses', 'cards', 'loans', 'insurance', 'investments'] },
  { key: 'plans', label: 'Reminders', kinds: ['reminders', 'todos', 'habits'] },
  { key: 'more', label: 'More', kinds: ['memories', 'vault'] },
]
const catOf = (kind: string) => CATS.find((c) => c.kinds.includes(kind))?.key ?? 'more'

const TRY = [
  { q: 'beach photos', hint: "by what's in them", bg: 'linear-gradient(135deg,#2563eb,#06b6d4)' },
  { q: 'aadhaar', hint: 'reads inside scans', bg: 'linear-gradient(135deg,#15803d,#65a30d)' },
  { q: 'bills last month', hint: 'dates understood', bg: 'linear-gradient(135deg,#c2410c,#f59e0b)' },
  { q: 'dark mode', hint: 'jumps to settings', bg: 'linear-gradient(135deg,#7c3aed,#db2777)' },
]

const DEBOUNCE_MS = 250
/** The deepest "Show more" goes, per kind (the server's own ceiling). */
const MAX_DEPTH = 200
const RECENT_KEY = 'search_recent_v1'
const MAX_RECENT = 10

function loadRecent(): string[] {
  try { const v = JSON.parse(localStorage.getItem(RECENT_KEY) || '[]'); return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : [] }
  catch { return [] }
}
function saveRecent(list: string[]) { try { localStorage.setItem(RECENT_KEY, JSON.stringify(list)) } catch { /* private mode */ } }

// Coming back from a result should return to the same results, not a blank box.
let lastQuery = ''
let lastFilter = 'all'

type Recogniser = { start(): void; stop(): void; lang: string; interimResults: boolean
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null
  onend: (() => void) | null; onerror: (() => void) | null }
function makeRecogniser(): Recogniser | null {
  const w = window as unknown as Record<string, unknown>
  const C = (w.SpeechRecognition || w.webkitSpeechRecognition) as (new () => Recogniser) | undefined
  return C ? new C() : null
}

export default function Search() {
  const { go, back, canBack } = useNav()
  const { user, can } = useAuth()
  const toast = useToast()
  const [q, setQ] = useState(lastQuery)
  const [filter, setFilterState] = useState(lastFilter)
  /** The answer across everything — where the chip counts and the page come from. */
  const [res, setRes] = useState<SearchResults | null>(null)
  /** The deeper answer for one filter, when a chip is on. */
  const [deep, setDeep] = useState<SearchResults | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [recent, setRecent] = useState<string[]>(loadRecent)
  const [photo, setPhoto] = useState<Photo | null>(null)
  const [listening, setListening] = useState(false)
  const box = useRef<HTMLInputElement>(null)
  const mic = useRef<Recogniser | null>(null)
  const canSpeak = useMemo(() => !!makeRecogniser(), [])
  // Tracks the newest request so a slow early reply can't overwrite a fast later
  // one — the classic way a search box ends up showing results for a prefix of
  // what you typed.
  const latest = useRef(0)

  useEffect(() => { box.current?.focus() }, [])
  // Ask the server to load its search models now, while the person types, so
  // the first query after a restart does not wait for them. Fire and forget.
  useEffect(() => { api('/api/search/warm', { method: 'POST' }).catch(() => {}) }, [])
  useEffect(() => { lastQuery = q; lastFilter = filter }, [q, filter])

  const run = useCallback(async (text: string, f: string) => {
    const mine = ++latest.current
    if (text.trim().length < 2) { setRes(null); setDeep(null); setBusy(false); setFailed(false); return }
    setBusy(true)
    try {
      const base = `/api/search?q=${encodeURIComponent(text)}`
      // A chip asks the same question again with room for 25 of each kind.
      const [all, more] = await Promise.all([
        api<SearchResults>(base),
        f !== 'all' && f !== 'goto' ? api<SearchResults>(`${base}&limit=25`) : Promise.resolve(null),
      ])
      if (mine !== latest.current) return
      setRes(all); setDeep(more); setFailed(false)
    } catch {
      if (mine === latest.current) { setRes(null); setDeep(null); setFailed(true) }
    } finally {
      if (mine === latest.current) setBusy(false)
    }
  }, [])

  useEffect(() => {
    setDepth(25); setEnded(new Set())
    const t = window.setTimeout(() => run(q, filter), DEBOUNCE_MS)
    return () => window.clearTimeout(t)
  }, [q, filter, run])

  /** "Show more": the same question with a larger limit. The server returns
   *  one ranking, longer, so the list only ever grows at its end. */
  const [depth, setDepth] = useState(25)
  const [moreBusy, setMoreBusy] = useState(false)
  /** Kinds a bigger request did not lengthen (an older server caps at 25). */
  const [ended, setEnded] = useState<Set<string>>(() => new Set())
  async function showMore(kind: string, had: number) {
    if (moreBusy || depth >= MAX_DEPTH) return
    const next = Math.min(MAX_DEPTH, depth * 2)
    const mine = ++latest.current
    setMoreBusy(true)
    try {
      const out = await api<SearchResults>(`/api/search?q=${encodeURIComponent(q)}&limit=${next}`)
      if (mine !== latest.current) return
      const got = out.groups.find((g) => g.kind === kind)?.items.length ?? 0
      if (got <= had) setEnded((s) => new Set(s).add(kind))
      setDeep(out); setDepth(next)
    } catch {
      if (mine === latest.current) toast('Could not load more — try again')
    } finally {
      if (mine === latest.current) setMoreBusy(false)
    }
  }

  const remember = useCallback((text: string) => {
    const t = text.trim()
    if (t.length < 2) return
    setRecent((old) => {
      const next = [t, ...old.filter((x) => x.toLowerCase() !== t.toLowerCase())].slice(0, MAX_RECENT)
      saveRecent(next)
      return next
    })
  }, [])

  const places = useMemo(
    () => matchDestinations(q, (d) => (!d.admin || !!user?.can_admin) && (!d.mod || can(d.mod))),
    [q, user, can])

  const setFilter = (f: string) => setFilterState((old) => (old === f ? 'all' : f))
  const ask = (text: string) => { setQ(text); setFilterState('all'); box.current?.focus() }

  function speak() {
    if (listening) { mic.current?.stop(); return }
    const r = makeRecogniser()
    if (!r) return
    mic.current = r
    r.lang = navigator.language || 'en-IN'
    r.interimResults = true
    r.onresult = (e) => {
      const said = Array.from(e.results).map((x) => x[0].transcript).join(' ').trim()
      if (said) setQ(said)
    }
    r.onerror = () => { setListening(false); toast("Didn't catch that — check the microphone is allowed") }
    r.onend = () => setListening(false)
    setListening(true)
    try { r.start() } catch { setListening(false) }
  }
  useEffect(() => () => mic.current?.stop(), [])

  /** Open the exact thing that was found, not just the screen it lives on. */
  function openItem(kind: string, item: SearchHit) {
    remember(q)
    // Tell the server what was chosen, so it ranks first for these words next
    // time. Fire-and-forget: a failure must never stand between a tap and the item.
    api('/api/search/opened', { method: 'POST', body: { q, kind, id: item.id } })
      .catch(() => { /* learning is a bonus */ })
    if (kind === 'photos') {
      // A server from before photo rows carried the full picture: open Photos.
      if ((item as unknown as Photo).url) setPhoto(item as unknown as Photo); else go('gallery')
      return
    }
    if (kind === 'people') { setOpenTarget('gallery-person', item.id, { q: String(item.id) }); go('gallery'); return }
    if (kind === 'albums') { setOpenTarget('gallery-album', item.id, { q: String(item.id) }); go('gallery'); return }
    // The title rides along only for a server too old to look a file up by id.
    if (kind === 'documents') { setOpenTarget('documents', item.id, { q: item.title }); go('documents'); return }
    if (kind === 'folders') { setOpenTarget('documents', 0, { folder: item.id }); go('documents'); return }
    if (kind === 'memories') { toast('Spoken memories open in the phone app'); return }
    // Expenses are listed a month at a time; `when` is dd-mm-yyyy.
    const m = kind === 'expenses' ? /^\d{2}-(\d{2})-(\d{4})$/.exec(item.when ?? '') : null
    setOpenTarget(item.route, item.id, m ? { month: `${m[2]}-${m[1]}` } : {})
    go(item.route)
  }

  function goTo(d: Destination) {
    remember(q)
    go(d.route)
    if (d.find) revealSetting(d.find, d.press, d.via)
  }

  // ---- what is on the page ------------------------------------------------
  const typed = q.trim().length >= 2
  const groups = res?.groups ?? []
  const counts: Record<string, number> = {}
  for (const g of groups) counts[catOf(g.kind)] = (counts[catOf(g.kind)] ?? 0) + (g.count || g.items.length)
  const total = Object.values(counts).reduce((a, b) => a + b, 0) + places.length

  // The chip that is on, as far as the page is concerned. A chip the current
  // answer has nothing for is not drawn, so it cannot stay "on": editing the
  // words with "Notes" lit used to leave a blank page with no chip selected
  // and no message, because the total still counted every other kind.
  const view = filter === 'goto' ? (places.length ? 'goto' : 'all')
    : filter !== 'all' && !counts[filter] ? 'all' : filter
  const cat = CATS.find((c) => c.key === view)
  const shown: SearchGroup[] = cat
    ? ((deep ?? res)?.groups ?? []).filter((g) => cat.kinds.includes(g.kind))
    : view === 'goto' ? [] : groups
  const people = shown.find((g) => g.kind === 'people')
  const lists = shown.filter((g) => g.kind !== 'people')
  // The single best answer, lifted out of its group so it is not shown twice.
  const topGroup = view === 'all' ? lists.find((g) => g.kind !== 'photos' && g.items.length > 0) : undefined
  const top = topGroup?.items[0]
  const showPlaces = (view === 'all' || view === 'goto') && places.length > 0
  const nothing = typed && !busy && res !== null && total === 0
  const terms = useMemo(() => q.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter((t) => t.length > 1), [q])
  const understood = [...(res?.understood.modules ?? []), res?.understood.year ? String(res.understood.year) : ''].filter(Boolean)

  return (
    <div className="screen sx">
      <div className="sx-hero">
        <div className="sx-bar">
          {canBack && <button className="sx-back" onClick={back} aria-label="Back">‹</button>}
          <form className="sx-field" role="search" onSubmit={(e) => { e.preventDefault(); remember(q) }}>
            <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
            <input id="sx-q" ref={box} value={q} onChange={(e) => setQ(e.target.value)}
              placeholder="Search everything, or a setting" aria-label="Search everything"
              autoComplete="off" autoCorrect="off" spellCheck={false} enterKeyHint="search" />
            {q && <button type="button" className="sx-x" onClick={() => ask('')} aria-label="Clear">×</button>}
            {canSpeak && (
              <button type="button" className={`sx-mic${listening ? ' on' : ''}`} onClick={speak}
                aria-label={listening ? 'Stop listening' : 'Search by voice'} title="Search by voice">
                <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5 11a7 7 0 0 0 14 0M12 18v3" /></svg>
              </button>
            )}
          </form>
        </div>
        <div className="sx-chips" role="toolbar" aria-label="Filter results">
          {typed ? (
            <>
              <Chip on={view === 'all'} label="All" n={total} onClick={() => setFilterState('all')} />
              {places.length > 0 && <Chip on={view === 'goto'} label="Go to" n={places.length} onClick={() => setFilter('goto')} />}
              {CATS.filter((c) => counts[c.key]).map((c) => (
                <Chip key={c.key} on={view === c.key} label={c.label} n={counts[c.key]} onClick={() => setFilter(c.key)} />
              ))}
            </>
          ) : CATS.slice(0, 5).map((c) => (
            // Nothing typed yet: a chip searches that kind of thing by name.
            <Chip key={c.key} label={c.label} onClick={() => ask(c.label.toLowerCase())} />
          ))}
        </div>
        {understood.length > 0 && (
          // Showing what was understood makes an empty result explainable: you
          // can see it narrowed to one module or one year, rather than guessing.
          <div className="sx-understood">Looking in {understood.map((u) => <span key={u}>{u}</span>)}</div>
        )}
        {busy && <div className="sx-progress" role="progressbar" aria-label="Searching"><i /></div>}
      </div>

      {!typed && (
        <>
          {recent.length > 0 && (
            <section className="sx-group">
              <div className="sx-label">Recent
                <button className="sx-link" onClick={() => { setRecent([]); saveRecent([]) }}>Clear</button>
              </div>
              <div className="sx-recent">
                {recent.map((r) => (
                  <span key={r} className="sx-rc">
                    <button onClick={() => ask(r)}>{r}</button>
                    <button className="sx-rm" aria-label={`Remove ${r}`}
                      onClick={() => setRecent((old) => { const n = old.filter((x) => x !== r); saveRecent(n); return n })}>×</button>
                  </span>
                ))}
              </div>
            </section>
          )}
          <section className="sx-group">
            <div className="sx-label">Try searching</div>
            <div className="sx-try">
              {TRY.map((t) => (
                <button key={t.q} className="sx-tc" style={{ background: t.bg }} onClick={() => ask(t.q)}>
                  <strong>{t.q}</strong><span>{t.hint}</span>
                </button>
              ))}
            </div>
          </section>
          <section className="sx-group">
            <div className="sx-label">Jump to</div>
            <div className="sx-card">
              {(['gallery', 'documents', 'notes'] as ModuleKey[]).filter((k) => can(k)).map((k) => {
                const d = matchDestinations(k === 'gallery' ? 'photos' : k === 'documents' ? 'files' : 'notes', () => true, 1)[0]
                return d && <PlaceRow key={k} d={d} onClick={() => go(d.route)} />
              })}
            </div>
          </section>
        </>
      )}

      {failed && typed && (
        <div className="sx-msg"><strong>Search could not be reached</strong>Check the connection and try again.
          <button className="sx-link" onClick={() => run(q, filter)}>Try again</button></div>
      )}

      {nothing && !failed && (
        <div className="sx-msg"><strong>Nothing found for “{res?.query}”</strong>
          Try fewer words, or another name for it.</div>
      )}

      {typed && res?.relaxed && total > 0 && (
        <p className="sx-note">Nothing matched every word, so these match most of them.</p>
      )}

      {typed && top && topGroup && (
        <button className="sx-top" style={{ '--acc': kindOf(topGroup.kind).c } as CSSProperties}
          onClick={() => openItem(topGroup.kind, top)}>
          <span className="sx-ic">{kindOf(topGroup.kind).e}</span>
          <span className="sx-tx">
            <small>Top result · {kindOf(topGroup.kind).one}</small>
            <strong>{top.title}</strong>
            <span>{[money(top), top.when, top.sub].filter(Boolean).join(' · ')}</span>
          </span>
          <span className="sx-open">Open</span>
        </button>
      )}

      {typed && people && people.items.length > 0 && (
        <section className="sx-group">
          <Head label="People" n={people.count} color="var(--c-gallery)" />
          <div className="sx-people">
            {people.items.map((p) => (
              <button key={p.id} className="sx-person" onClick={() => openItem('people', p)}>
                {p.thumb_url ? <img src={p.thumb_url} alt="" loading="lazy" /> : <i>🙂</i>}
                <span>{p.title}</span>
              </button>
            ))}
          </div>
        </section>
      )}

      {typed && showPlaces && (
        <section className="sx-group">
          <Head label="Go to" n={places.length} color="#7c3aed" />
          <div className="sx-card">{places.map((d) => <PlaceRow key={d.title} d={d} onClick={() => goTo(d)} />)}</div>
        </section>
      )}

      {typed && lists.map((g) => {
        const k = kindOf(g.kind)
        const items = g === topGroup ? g.items.slice(1) : g.items
        if (!items.length) return null
        const more = view === 'all' && g.count > g.items.length
        return (
          <section key={g.kind} className="sx-group">
            <Head label={g.label} n={g.count} color={k.c}
              action={more ? <button className="sx-link" onClick={() => setFilterState(catOf(g.kind))}>See all</button> : null} />
            {g.kind === 'photos' ? (
              <div className="sx-photos">
                {items.map((p) => (
                  <button key={p.id} className="sx-ph" onClick={() => openItem('photos', p)} aria-label={p.title}>
                    {p.thumb_url && <img src={p.thumb_url} alt="" loading="lazy" />}
                    {p.matched === 'looks' && <em>similar</em>}
                    {(p as unknown as Photo).kind === 'video' && <b aria-hidden="true">▶</b>}
                  </button>
                ))}
              </div>
            ) : (
              <div className="sx-card">
                {items.map((item) => (
                  <button key={item.id} className="sx-row" onClick={() => openItem(g.kind, item)}>
                    {item.thumb_url
                      ? <img className="sx-thumb" src={item.thumb_url} alt="" loading="lazy" />
                      : <span className="sx-ic" style={{ background: `color-mix(in srgb, ${k.c} 15%, transparent)` }}>{k.e}</span>}
                    <span className="sx-tx">
                      <span className="sx-t"><Marked text={item.title} terms={terms} /></span>
                      <span className="sx-s">
                        {item.sub}
                        {/* Says why it matched when the words were not in the title. */}
                        {item.inside ? <span className="sx-why">inside the scan</span>
                          : item.why ? <span className="sx-why">{item.why}</span> : null}
                      </span>
                    </span>
                    <span className="sx-val">{money(item) || item.when || ''}</span>
                  </button>
                ))}
              </div>
            )}
            {view !== 'all' && g.count > g.items.length && (
              depth >= MAX_DEPTH || ended.has(g.kind)
                ? <p className="sx-end">Showing the best {g.items.length} of {g.count}</p>
                : <button className="sx-more" disabled={moreBusy}
                    onClick={() => showMore(g.kind, g.items.length)}>
                    {moreBusy ? 'Loading…' : `Show more ${g.label.toLowerCase()}`}
                  </button>
            )}
          </section>
        )
      })}

      {photo && (
        <Lightbox photo={photo} canEdit={can('gallery')} onClose={() => setPhoto(null)}
          onFav={async () => {
            await api(`/api/gallery/${photo.id}/favourite`, { method: 'POST' })
            setPhoto((v) => v && { ...v, is_favourite: v.is_favourite ? 0 : 1 })
          }}
          onTrash={async () => {
            await api(`/api/gallery/${photo.id}`, { method: 'DELETE' })
            setPhoto(null); toast('Moved to trash'); run(q, filter)
          }} />
      )}
    </div>
  )
}

const money = (i: SearchHit) => (i.amount != null && i.amount > 0 ? `₹${i.amount.toLocaleString('en-IN')}` : '')

function Chip({ label, n, on, onClick }: { label: string; n?: number; on?: boolean; onClick: () => void }) {
  return (
    <button className={`sx-chip${on ? ' on' : ''}`} aria-pressed={!!on} onClick={onClick}>
      {label}{n != null && <b>{n}</b>}
    </button>
  )
}

function Head({ label, n, color, action }: { label: string; n: number; color: string; action?: ReactNode }) {
  return (
    <h2 className="sx-head" style={{ '--acc': color } as CSSProperties}>
      {label}<span className="sx-pill">{n}</span>{action}
    </h2>
  )
}

function PlaceRow({ d, onClick }: { d: Destination; onClick: () => void }) {
  return (
    <button className="sx-row" onClick={onClick}>
      <span className="sx-ic" style={{ background: `color-mix(in srgb, ${d.color} 15%, transparent)` }}>{d.emoji}</span>
      <span className="sx-tx"><span className="sx-t">{d.title}</span><span className="sx-s">{d.where}</span></span>
      <span className="sx-chev" aria-hidden="true">›</span>
    </button>
  )
}

/** The title with the typed words marked where they start a word. */
function Marked({ text, terms }: { text: string; terms: string[] }) {
  if (!terms.length) return <>{text}</>
  const esc = terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).sort((a, b) => b.length - a.length)
  let parts: string[]
  // Look-behind is missing from Safari before 16.4, where building the pattern
  // throws; the title is then shown unmarked rather than taking the page down.
  try { parts = text.split(new RegExp(`(?<![\\p{L}\\p{N}])(${esc.join('|')})`, 'iu')) } catch { return <>{text}</> }
  return <>{parts.map((p, i) => (i % 2 ? <mark key={i}>{p}</mark> : p))}</>
}
