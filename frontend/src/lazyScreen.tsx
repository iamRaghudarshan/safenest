// Route-level code splitting for the screens.
//
// Every screen used to be in the one entry chunk, so the sign-in page paid for
// the gallery, the documents drive and the admin consoles before it could
// paint. Each screen is now its own chunk, loaded when first opened.
//
// Two things a split bundle can get wrong, both handled here:
//
// 1. A stale tab after a deploy. `dist/` is rebuilt in place, so the hashed
//    chunk names an already-open page knows about stop existing, and the import
//    rejects with "Failed to fetch dynamically imported module". One reload
//    picks up the new index.html; a session flag stops that becoming a loop.
// 2. Offline. The service worker caches /assets/* only once fetched, so a screen
//    never opened while online would have nothing to load. `prefetchScreens()`
//    pulls every chunk shortly after the app starts, which keeps the old
//    "everything works offline once it has loaded" behaviour. If a chunk still
//    cannot be had, the screen says so with a Retry, instead of a white page.
import { lazy, type ComponentType } from 'react'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Loader<P = any> = () => Promise<{ default: ComponentType<P> }>

const RELOAD_FLAG = 'chunk-reload-at'
const loaders: Loader[] = []

function Unavailable() {
  return (
    <div className="screen">
      <div className="empty" style={{ padding: '48px 16px', textAlign: 'center' }}>
        <p style={{ marginBottom: 14 }}>This screen could not be loaded. Check the connection and try again.</p>
        <button className="btn" onClick={() => window.location.reload()}>Retry</button>
      </div>
    </div>
  )
}

/** `warm: false` keeps a chunk out of the background prefetch — for the
 *  spreadsheet engine, which is megabytes and only wanted when a sheet opens. */
export function lazyScreen<P extends object>(load: Loader<P>, { warm = true } = {}) {
  if (warm) loaders.push(load)
  return lazy<ComponentType<P>>(async () => {
    try {
      return await load()
    } catch (e) {
      let last = 0
      try { last = Number(sessionStorage.getItem(RELOAD_FLAG) || 0) } catch { /* private mode */ }
      // Online and not reloaded in the last half-minute: almost certainly a
      // deploy replaced the chunk under us — reload onto the new build.
      if (navigator.onLine !== false && Date.now() - last > 30_000) {
        try { sessionStorage.setItem(RELOAD_FLAG, String(Date.now())) } catch { /* fine */ }
        window.location.reload()
        // Keep Suspense waiting while the page goes away.
        return await new Promise<never>(() => { })
      }
      console.warn('Screen chunk failed to load', e)
      return { default: Unavailable as ComponentType<P> }
    }
  })
}

/** Warm every screen chunk once the first screen has painted, so they are in
 *  the service worker's cache before the connection can drop. */
let warmed = false
export function prefetchScreens() {
  if (warmed) return
  warmed = true
  const run = () => { for (const l of loaders) l().catch(() => { /* retried on open */ }) }
  const ric = (window as { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }).requestIdleCallback
  window.setTimeout(() => (ric ? ric(run, { timeout: 5000 }) : run()), 2500)
}
