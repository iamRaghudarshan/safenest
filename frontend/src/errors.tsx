// What happens when something goes wrong that no screen planned for.
//
// Before this there was no error boundary anywhere: one screen throwing while
// it drew took the WHOLE app down to a blank page, and an error that was not a
// server reply (a bug, a bad value) was swallowed, so the button just looked
// dead. Now:
//
//   - ScreenBoundary keeps a failure inside its screen, says so in words, and
//     offers Try again / Go to Home. The menu and the rest of the app stay up.
//   - reportError() writes the failure to the computer's errors.log
//     (/api/system/client-error), so it can be fixed from the log instead of
//     from a description of the screen.
//   - A screen that fails to LOAD after an update (its file was replaced by
//     the new build) reloads the page once, which fetches the new version.
import { Component, type ErrorInfo, type ReactNode } from 'react'
import { ApiError } from './api'

const sent = new Map<string, number>()
let budget = 15

/** Send one error to the computer's error log. Never throws, never loops:
 *  the same message is sent at most once a minute and 15 a page load. */
export function reportError(where: string, err: unknown, extra?: string) {
  try {
    const e = err instanceof Error ? err : new Error(String(err))
    const key = `${where}|${e.message}`
    const now = Date.now()
    if (budget <= 0 || now - (sent.get(key) || 0) < 60_000) return
    sent.set(key, now); budget--
    void fetch('/api/system/client-error', {
      method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify([{ source: 'web', where, message: `${e.name}: ${e.message}`,
        stack: [e.stack, extra].filter(Boolean).join('\n').slice(0, 3000),
        agent: navigator.userAgent, version: location.host }]),
    }).catch(() => { /* the log is best-effort */ })
  } catch { /* reporting must never become the error */ }
}

/** A screen file that no longer exists on the server: a new build replaced it
 *  while this tab was open. */
export function isStaleChunk(err: unknown): boolean {
  const m = err instanceof Error ? `${err.name} ${err.message}` : String(err)
  return /dynamically imported module|Importing a module script failed|ChunkLoadError|Loading chunk \S+ failed/i.test(m)
}

function reloadOnceForUpdate(): boolean {
  try {
    if (sessionStorage.getItem('sn.reloadedForUpdate')) return false
    sessionStorage.setItem('sn.reloadedForUpdate', '1')
  } catch { return false }
  location.reload()
  return true
}

type Props = { name: string; children: ReactNode; onHome?: () => void }
type State = { error: Error | null }

export class ScreenBoundary extends Component<Props, State> {
  state: State = { error: null }

  static getDerivedStateFromError(error: Error): State {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    if (isStaleChunk(error) && reloadOnceForUpdate()) return
    reportError(`screen ${this.props.name}`, error, info.componentStack || undefined)
  }

  componentDidUpdate(prev: Props) {
    // Moving to another screen clears the failure.
    if (prev.name !== this.props.name && this.state.error) this.setState({ error: null })
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    const stale = isStaleChunk(error)
    return (
      <div className="screen">
        <div className="err-panel" role="alert">
          <div className="err-ic" aria-hidden="true">!</div>
          <h2>{stale ? 'A newer version is ready' : 'This screen ran into a problem'}</h2>
          <p>
            {stale
              ? 'The app was updated while this page was open. Reload to continue.'
              : 'Nothing you saved is lost. Try again, or go back to Home. The problem has been noted on the computer running the app.'}
          </p>
          <div className="err-acts">
            {stale
              ? <button className="btn" onClick={() => location.reload()}>Reload</button>
              : <button className="btn" onClick={() => this.setState({ error: null })}>Try again</button>}
            {this.props.onHome && <button className="btn ghost" onClick={() => { this.setState({ error: null }); this.props.onHome?.() }}>Go to Home</button>}
          </div>
          {!stale && <small className="err-detail">{error.message.slice(0, 160)}</small>}
        </div>
      </div>
    )
  }
}

/** Page-wide nets for what nothing else caught. Server replies keep their own
 *  handling (the toast shows their sentence); everything else is reported and,
 *  for a failed action, answered with a plain sentence instead of silence. */
export function installGlobalErrorHandlers(toast: (m: string) => void): () => void {
  const onError = (e: ErrorEvent) => {
    // Ignore the harmless browser chatter that arrives with no error object.
    if (!e.error) return
    if (isStaleChunk(e.error) && reloadOnceForUpdate()) return
    reportError('page', e.error)
  }
  const onRejection = (e: PromiseRejectionEvent) => {
    const err = e.reason
    if (err instanceof ApiError) return              // the toast provider shows these
    if (err && (err as { name?: string }).name === 'AbortError') return  // a cancelled request
    if (isStaleChunk(err)) { if (!reloadOnceForUpdate()) toast('The app was updated. Reload the page to continue.'); return }
    reportError('action', err)
    toast('Something went wrong. Please try again.')
  }
  window.addEventListener('error', onError)
  window.addEventListener('unhandledrejection', onRejection)
  // A load that got this far is a good one: allow a future update reload.
  const ok = window.setTimeout(() => { try { sessionStorage.removeItem('sn.reloadedForUpdate') } catch { /* */ } }, 10_000)
  return () => {
    window.removeEventListener('error', onError)
    window.removeEventListener('unhandledrejection', onRejection)
    window.clearTimeout(ok)
  }
}
