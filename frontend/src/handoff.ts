// A session handed to this page by the phone app, before React renders.
//
// The phone opens the spreadsheet editor — which is this web app — inside a web
// view, and a web view is a fresh browser with no token. It arrives with
// `?handoff=<code>&open=<route>` where the code is one-time and ninety seconds
// old at most (see backend auth.handoff). We swap it for a session, write the
// route the way nav.tsx restores one, strip the query so a reload cannot try
// to spend the code twice, and only then let the app mount. Done here rather
// than in a provider because the providers read localStorage at mount and
// would otherwise have to be taught to change their minds.
import { tokenStore } from './api'

const ROUTE_KEY = 'finmate.route'    // nav.tsx's key; kept in step by name

/** True when this page was opened from inside the phone app's web view. The
 *  editor then hides its own Back and Done — the phone's back gesture is the
 *  way out, and a Done that drops to the web app's home inside a web view
 *  is a dead end. */
export let embedded = false

export async function consumeHandoff(): Promise<void> {
  let url: URL
  try { url = new URL(location.href) } catch { return }
  const code = url.searchParams.get('handoff')
  const open = url.searchParams.get('open')
  if (url.searchParams.get('embed') === '1') embedded = true
  if (!code && !open) return

  // Strip FIRST. Whatever happens below, the code must not sit in the address
  // bar to be retried by a reload, and the route must not be re-applied.
  url.searchParams.delete('handoff')
  url.searchParams.delete('open')
  url.searchParams.delete('embed')
  try { history.replaceState(null, '', url.pathname + (url.search || '') + url.hash) } catch { /* fine */ }

  if (code) {
    try {
      const r = await fetch('/api/auth/handoff/redeem', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }),
      })
      if (r.ok) {
        const s = await r.json() as { token?: string }
        if (s.token) tokenStore.set(s.token)
      }
      // A refused code falls through to the sign-in screen, which is the right
      // outcome: the link was old, or already used.
    } catch { /* offline: the sign-in screen will say so */ }
  }
  if (open && /^[a-z]+(:[0-9]+)?$/.test(open)) {
    try { localStorage.setItem(ROUTE_KEY, open) } catch { /* fine */ }
  }
}
