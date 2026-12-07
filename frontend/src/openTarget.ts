// "Open that exact record" across screens. Search sets a target, navigates to
// the module, and the module opens the record once its list has loaded.
//
// Kept apart from the nav intent on purpose: several screens already consume
// that one-shot string on arrival ("add", "duplicates"), and a search result
// must not be eaten by a screen that was only checking for "add".
import { useEffect } from 'react'

export interface OpenTarget {
  route: string
  id: number
  /** Words (or an id, for people and albums) the destination may need. */
  q?: string
  /** A Files folder to open, instead of a record. */
  folder?: number
  /** "YYYY-MM": the month an expense is filed under, since that list is one month at a time. */
  month?: string
  at: number
}

/** A target is only good for the navigation that set it. Leaving before the
 *  destination finished loading used to leave it armed, and the record then
 *  popped open on some later, unrelated visit to that screen. */
const TTL_MS = 10_000

let target: OpenTarget | null = null

function live(route: string): OpenTarget | null {
  if (target && Date.now() - target.at > TTL_MS) target = null
  return target && target.route === route ? target : null
}

export function setOpenTarget(route: string, id: number, extra: { q?: string; folder?: number; month?: string } = {}) {
  target = { route, id, ...extra, at: Date.now() }
}

/** The target for this screen, left in place (safe in a state initialiser). */
export function peekOpenTarget(route: string): OpenTarget | null { return live(route) }

/** The target for this screen, removed: the caller now owns opening it. */
export function takeOpenTarget(route: string): OpenTarget | null {
  const t = live(route)
  if (t) target = null
  return t
}

export function openTargetQuery(route: string): string { return live(route)?.q ?? '' }

export function clearOpenTarget() { target = null }

/** Calls `open` with the record search pointed at, once `items` contains it.
 *
 *  When the loaded list does not contain it, `onMissing` may say "I am loading
 *  somewhere else it could be" (true) and the target is kept for that next
 *  load; otherwise it is dropped, so it can never fire on a later visit. */
export function useOpenTarget<T extends { id: number }>(
  route: string, items: T[], loading: boolean, open: (item: T) => void,
  onMissing?: (id: number) => boolean,
) {
  useEffect(() => {
    const t = live(route)
    if (!t || loading) return
    const hit = items.find((i) => i.id === t.id)
    if (!hit && onMissing?.(t.id)) return
    target = null
    if (hit) open(hit)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [route, items, loading])
}

/** After navigating to Profile: find the settings row or group with this exact
 *  text, bring it into view and flash it; `press` also opens it. `via` names a
 *  collapsed row to open first when the one wanted is inside it.
 *
 *  The page loads lazily and some sections appear only once their own request
 *  has answered, so this looks for a few seconds before giving up quietly. */
export function revealSetting(text: string, press = false, via?: string) {
  const find = (t: string) => [...document.querySelectorAll<HTMLElement>('.set-label, .set-head')]
    .find((e) => e.textContent?.trim() === t)
  const deadline = Date.now() + 6000
  let opened = false
  const tick = () => {
    const el = find(text)
    if (!el) {
      if (via && !opened) {
        const gate = find(via)?.closest<HTMLElement>('button')
        if (gate) { opened = true; if (gate.getAttribute('aria-expanded') !== 'true') gate.click() }
      }
      if (Date.now() < deadline) window.setTimeout(tick, 100)
      return
    }
    const row = el.closest<HTMLElement>('button, .set-row') ?? el
    row.scrollIntoView({ block: 'center', behavior: 'smooth' })
    row.classList.add('sx-flash')
    window.setTimeout(() => row.classList.remove('sx-flash'), 2200)
    if (press && row instanceof HTMLButtonElement) window.setTimeout(() => row.click(), 350)
    // Sections above that finish loading late push the row down after the
    // first scroll; one more look once things have settled puts it back.
    else window.setTimeout(() => { if (row.isConnected) row.scrollIntoView({ block: 'center', behavior: 'smooth' }) }, 900)
  }
  window.setTimeout(tick, 60)
}
