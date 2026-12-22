import { useEffect, useMemo, useState } from 'react'
import { api, errorMessage } from '../api'
import { useToast } from '../toast'
import { Sheet } from '../ui'

export type Suggestion = {
  key: string; kind: 'collage' | 'reel' | 'file_documents'
  title: string; detail: string
  photo_ids?: number[]
  groups?: { kind: string; count: number }[]
  /** Up to three thumbnails of the photos it is about (server-signed). */
  covers?: string[]
  /** Every photo of the day worth offering, in the order taken. */
  pool?: number[]
  /** The same photos, best first. */
  ranked?: number[]
  /** A thumbnail for each photo in `pool`, keyed by id. */
  thumbs?: Record<string, string>
}

/** What each kind can hold, and how many "the best" means for it. The server
 *  enforces the same numbers (creations.py); these only keep Save honest. */
const LIMITS = {
  collage: { min: 2, max: 12, best: 9, word: 'collage' },
  reel: { min: 3, max: 40, best: 20, word: 'highlight' },
} as const
type Kind = keyof typeof LIMITS

const SPEEDS = [{ ms: 1500, label: 'Slow' }, { ms: 900, label: 'Normal' }, { ms: 600, label: 'Fast' }]

/** "A collage from 29 November 2026 with Prabha" → "29 November 2026 with Prabha".
 *  The kind is chosen in the editor now, so the title should not name one. */
export const shortTitle = (t: string) => t.replace(/^A (collage|moving highlight) from /i, '')

/** True when the server sent what the editor needs (an older one does not). */
export const canEdit = (s: Suggestion) =>
  (s.kind === 'collage' || s.kind === 'reel') && !!s.thumbs && Object.keys(s.thumbs).length > 0

/**
 * Preview a suggestion and change it before anything is saved.
 *
 * REPORTED: "it should give on click preview and edit option like Google
 * Photos". "Make it" used to save a collage nobody had seen, built from
 * photos nobody had chosen. Here the preview is live — a collage in the same
 * near-square grid the server draws, a highlight stepping at the chosen
 * speed — every usable photo of the day can be tapped in or out, and nothing
 * exists until Save.
 */
export function SuggestionEditor({ s, onClose, onSaved, onNo }: {
  s: Suggestion; onClose: () => void; onSaved: () => void; onNo: () => void
}) {
  const toast = useToast()
  const pool = useMemo(() => (s.pool?.length ? s.pool : (s.photo_ids ?? [])), [s])
  const thumbs = s.thumbs ?? {}
  const [kind, setKind] = useState<Kind>(s.kind === 'reel' ? 'reel' : 'collage')
  const [title, setTitle] = useState(shortTitle(s.title))
  const [ms, setMs] = useState(900)
  const [picked, setPicked] = useState<Set<number>>(() => new Set(s.photo_ids ?? []))
  const [busy, setBusy] = useState(false)

  const lim = LIMITS[kind]
  // Always in the order taken, whatever order they were tapped in.
  const chosen = useMemo(() => pool.filter((id) => picked.has(id)), [pool, picked])
  const ok = chosen.length >= lim.min && chosen.length <= lim.max && !!title.trim() && !busy

  function best(k: Kind = kind) {
    const ranked = s.ranked?.length ? s.ranked : pool
    setPicked(new Set(ranked.slice(0, LIMITS[k].best)))
  }

  function switchKind(k: Kind) {
    setKind(k)
    // Twenty photos do not fit a collage: fall back to the best nine rather
    // than leaving Save disabled over a number nobody chose.
    if (chosen.length > LIMITS[k].max) best(k)
  }

  function toggle(id: number) {
    if (!picked.has(id) && chosen.length >= lim.max) {
      toast(`A ${lim.word} holds up to ${lim.max} photos`)
      return
    }
    const next = new Set(picked)
    if (next.has(id)) next.delete(id); else next.add(id)
    setPicked(next)
  }

  async function save() {
    if (!ok) return
    setBusy(true)
    try {
      await api('/api/gallery/creations', {
        method: 'POST',
        body: { kind, photo_ids: chosen, title: title.trim(), key: s.key, ms },
      })
      toast(kind === 'reel' ? 'Highlight saved to your gallery' : 'Collage saved to your gallery')
      onSaved()
    } catch (e) { toast(errorMessage(e)) }
    finally { setBusy(false) }
  }

  const urls = chosen.map((id) => thumbs[String(id)]).filter(Boolean)
  const short = chosen.length < lim.min

  return (
    <Sheet title="Preview and edit" onClose={onClose} bare>
      <div className="sge">
        <div className="sge-hd">
          <input id="sge-title" className="sge-title" value={title} maxLength={120}
            aria-label="Title" placeholder="Give it a name"
            onChange={(e) => setTitle(e.target.value)} />
          <span className="sge-pen" aria-hidden="true">✎</span>
          <button className="sge-x" onClick={onClose} aria-label="Close">✕</button>
        </div>

        <div className="sge-bd">
          <Preview kind={kind} urls={urls} ms={ms} />
          <div className="sge-side">
            <div className="sge-row">
              <div className="sge-seg" role="group" aria-label="Type">
                <button id="sge-kind-collage" className={kind === 'collage' ? 'on' : ''}
                  aria-pressed={kind === 'collage'} onClick={() => switchKind('collage')}>Collage</button>
                <button id="sge-kind-reel" className={kind === 'reel' ? 'on' : ''}
                  aria-pressed={kind === 'reel'} onClick={() => switchKind('reel')}>Highlight</button>
              </div>
              {kind === 'reel' && (
                <div className="sge-seg" role="group" aria-label="Speed">
                  {SPEEDS.map((o) => (
                    <button key={o.ms} id={`sge-speed-${o.ms}`} className={ms === o.ms ? 'on' : ''}
                      aria-pressed={ms === o.ms} onClick={() => setMs(o.ms)}>{o.label}</button>
                  ))}
                </div>
              )}
            </div>
            <div className="sge-row">
              <small className={short ? 'warn' : ''}>
                {short ? `Pick at least ${lim.min} photos`
                  : `${chosen.length} of ${pool.length} photos`}
              </small>
              <button id="sge-best" className="sge-link" onClick={() => best()}>Best only</button>
            </div>
            <div className="sge-strip">
              {pool.map((id) => (
                <button key={id} id={`sge-photo-${id}`} className={picked.has(id) ? 'on' : ''}
                  aria-pressed={picked.has(id)} aria-label={picked.has(id) ? 'Remove this photo' : 'Add this photo'}
                  onClick={() => toggle(id)}>
                  {thumbs[String(id)] && <img src={thumbs[String(id)]} loading="lazy" alt="" />}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="sge-ft">
          <button id="sge-no" className="sge-link mute" disabled={busy} onClick={onNo}>No thanks</button>
          <button className="btn ghost sm" disabled={busy} onClick={onClose}>Cancel</button>
          <button id="sge-save" className="btn sm" disabled={!ok} onClick={save}>
            {busy ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </Sheet>
  )
}

/** The creation as it will come out, from thumbnails.
 *
 *  The collage uses the server's own rule for the grid — columns are the
 *  ceiling of the square root, and a short last row is centred — so the
 *  preview and the saved file agree about the layout. */
function Preview({ kind, urls, ms }: { kind: Kind; urls: string[]; ms: number }) {
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (kind !== 'reel' || urls.length < 2) return
    setTick(0)
    const t = window.setInterval(() => setTick((x) => x + 1), ms)
    return () => window.clearInterval(t)
  }, [kind, ms, urls.length])

  if (!urls.length) return <div className="sge-pv"><span className="sge-empty">No photos chosen</span></div>

  if (kind === 'collage') {
    const cols = Math.max(1, Math.ceil(Math.sqrt(urls.length)))
    return (
      <div className="sge-pv col">
        <div className="sge-col" style={{ '--cols': cols } as React.CSSProperties}>
          {urls.map((u) => <img key={u} src={u} alt="" />)}
        </div>
      </div>
    )
  }
  const cur = tick % urls.length
  return (
    <div className="sge-pv reel">
      <div className="sge-bar" aria-hidden="true">
        {urls.map((u, i) => <i key={u} className={i <= cur ? 'on' : ''} />)}
      </div>
      <img src={urls[cur]} alt="" />
    </div>
  )
}
