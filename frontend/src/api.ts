// Thin fetch wrapper: attaches the JWT, unwraps JSON, and turns every failure —
// including a dead network or an unreachable server — into a typed ApiError with a
// message that is safe to show a user.

const TOKEN_KEY = 'finmate.token'

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

export class ApiError extends Error {
  status: number
  /** True when the request never reached the server (no network, or the PC is off). */
  offline: boolean
  constructor(status: number, message: string, offline = false) {
    super(message)
    this.status = status
    this.offline = offline
  }
}

type Options = { method?: string; body?: unknown; auth?: boolean }

// Fired when any call returns 401 so the app can drop back to the login screen.
export const onUnauthorized = { handler: null as null | (() => void) }

// Set when the 401 said this browser was removed from Profile › Connect devices
// (backend signins.REMOVED), so the sign-in screen can say why it is showing
// instead of looking like an ordinary expired session. Read once.
const REMOVED_KEY = 'finmate.removed'
export function takeRemovedNotice(): boolean {
  const had = sessionStorage.getItem(REMOVED_KEY) === '1'
  sessionStorage.removeItem(REMOVED_KEY)
  return had
}

/** What the backend sends alongside a 402 when the licence gate is closed. */
export type LicenceBlock = {
  state?: string
  reason?: string
  name?: string
  key_id?: string
  expires_on?: string
  /** 'offline' only: days since this copy last reached its supplier. */
  days_away?: number
  readOnly?: boolean
}
// Fired when any call returns 402 (the licence gate is closed) so the app can
// show the activation screen instead of a dead error toast on every request.
export const onLicenceBlocked = { handler: null as null | ((info: LicenceBlock) => void) }

/** What the backend sends alongside a 503 when the records folder cannot be read.
 *  `reason` is one of missing | unreadable | readonly — see backend runner._probe. */
export type StorageBlock = {
  /** 'fallback' = the app repaired itself and is running on this computer's own
   *  records; 'blocked' = there was nothing here to fall back to and it stopped. */
  mode?: string
  reason?: string
  volume?: string
  folder?: string
  pointer?: string
  detail?: string
}
// Fired when any call returns 503 carrying a storage fault. Separate from the
// connection banner on purpose: the server is answering perfectly well, it just
// cannot reach the disk the records are on, and telling somebody "no internet"
// when their USB drive has failed sends them to their router.
export const onStorageBlocked = { handler: null as null | ((info: StorageBlock) => void) }

/** Connection watchers — the banner subscribes so a failure anywhere surfaces once,
 *  globally, instead of each screen inventing its own error text. */
type ConnListener = (online: boolean) => void
const connListeners = new Set<ConnListener>()
export const connection = {
  /** Last known reachability of the backend, as opposed to the device's radio. */
  reachable: true,
  subscribe(fn: ConnListener) { connListeners.add(fn); return () => connListeners.delete(fn) },
  report(ok: boolean) {
    if (connection.reachable === ok) return
    connection.reachable = ok
    connListeners.forEach((fn) => fn(ok))
  },
}

const OFFLINE_MSG = 'You appear to be offline. Check your internet connection.'
const UNREACHABLE_MSG = 'Can’t reach the server. It may be switched off or restarting.'

export async function api<T = unknown>(path: string, opts: Options = {}): Promise<T> {
  const { method = 'GET', body, auth = true } = opts
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (auth) {
    const t = tokenStore.get()
    if (t) headers['Authorization'] = `Bearer ${t}`
  }

  let res: Response
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    // fetch only rejects for transport-level failures: no radio, DNS, refused
    // connection, tunnel down. Anything the server answered lands below instead.
    const isOffline = typeof navigator !== 'undefined' && navigator.onLine === false
    connection.report(false)
    throw new ApiError(0, isOffline ? OFFLINE_MSG : UNREACHABLE_MSG, true)
  }

  let data: unknown = null
  const text = await res.text()
  if (text) {
    try { data = JSON.parse(text) } catch { data = text }
  }

  if (res.status === 401 && auth) {
    const why = data && typeof data === 'object' ? String((data as { detail?: unknown }).detail || '') : ''
    if (why.includes('removed from your signed-in devices')) sessionStorage.setItem(REMOVED_KEY, '1')
    tokenStore.clear()
    onUnauthorized.handler?.()
  }

  // The service worker answers 503 {offline:true} when it has no cached copy.
  if (res.status === 503 && data && typeof data === 'object' && 'offline' in data) {
    connection.report(false)
    throw new ApiError(0, OFFLINE_MSG, true)
  }

  // A storage fault is a 503, but it is NOT a reachability problem — the server
  // answered, and it answered with the reason. This has to be claimed before the
  // gateway branch below, which would otherwise report a failed USB drive as
  // "cannot reach your computer" and send the owner to check their internet.
  if (res.status === 503 && data && typeof data === 'object' && 'storage' in data) {
    const storage = (data as { storage?: StorageBlock }).storage || {}
    const detail = (data as { detail?: string }).detail || ''
    onStorageBlocked.handler?.(storage)
    connection.report(true)
    throw new ApiError(503, detail || 'Your records cannot be reached right now.')
  }

  // A gateway error means the tunnel is up but the app behind it is not.
  if (res.status === 502 || res.status === 503 || res.status === 504) {
    connection.report(false)
    throw new ApiError(res.status, UNREACHABLE_MSG, true)
  }

  connection.report(true)

  // 402 = the licence gate is closed (missing, expired, revoked). Surface it so
  // the app can show the activation screen, then still throw so the caller
  // unwinds rather than acting on an empty body.
  if (res.status === 402) {
    const licence =
      (data && typeof data === 'object' && 'licence' in data
        ? (data as { licence?: LicenceBlock }).licence
        : undefined) || {}
    // The reason is also the answer's detail; a server before 3.52 sent only that.
    const said = data && typeof data === 'object' ? (data as { detail?: unknown }).detail : undefined
    onLicenceBlocked.handler?.({ ...licence, reason: licence.reason || (typeof said === 'string' ? said : undefined) })
  }

  if (!res.ok) {
    const detail =
      (data && typeof data === 'object' && 'detail' in data && (data as { detail: unknown }).detail) ||
      res.statusText
    throw new ApiError(res.status, readableDetail(detail, res.status))
  }
  return data as T
}

/** A request whose answer is a FILE, not JSON.
 *
 *  `api()` reads the body as text and parses it, which for a zip means
 *  decoding megabytes of binary into a string and then failing to parse it.
 *  This returns the Blob instead, and still goes through fetch with the bearer
 *  token — a plain <a href> to a download endpoint carries no Authorization
 *  header and comes back 401, which is the bug this exists to avoid.
 *
 *  Errors are still JSON, so a failure is read the way `api()` reads one.
 */
export async function apiBlob(path: string, opts: Options = {}): Promise<Blob> {
  const { method = 'GET', body, auth = true } = opts
  const headers: Record<string, string> = {}
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (auth) {
    const t = tokenStore.get()
    if (t) headers['Authorization'] = `Bearer ${t}`
  }

  let res: Response
  try {
    res = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })
  } catch {
    const isOffline = typeof navigator !== 'undefined' && navigator.onLine === false
    connection.report(false)
    throw new ApiError(0, isOffline ? OFFLINE_MSG : UNREACHABLE_MSG, true)
  }

  if (res.status === 401 && auth) {
    tokenStore.clear()
    onUnauthorized.handler?.()
  }
  connection.report(true)

  if (!res.ok) {
    let detail: unknown = res.statusText
    try {
      const text = await res.text()
      const parsed = text ? JSON.parse(text) : null
      if (parsed && typeof parsed === 'object' && 'detail' in parsed) {
        detail = (parsed as { detail: unknown }).detail
      }
    } catch { /* a non-JSON error body tells us nothing; keep the status text */ }
    throw new ApiError(res.status, readableDetail(detail, res.status))
  }
  return await res.blob()
}


/** Turn whatever came back in `detail` into a sentence a person can read.
 *
 *  A validation failure answers with a LIST of objects, not a string, and
 *  String() on that is the literal text "[object Object]" — which is what a
 *  customer was shown when a screen posted a malformed body. It says nothing,
 *  looks like a crash, and hides the one thing that would explain it.
 *
 *  upload.tsx already had to work around the same shape for photo uploads. That
 *  fix belonged here, in the one place every screen goes through.
 */
function readableDetail(detail: unknown, status: number): string {
  if (typeof detail === 'string' && detail) return detail
  const say = (v: unknown): string => {
    if (typeof v === 'string') return v
    if (v && typeof v === 'object') {
      const o = v as { msg?: unknown; loc?: unknown[] }
      if (typeof o.msg === 'string') {
        // loc is ["body", "name"] — the last part is the field that upset it,
        // and naming it is the difference between "invalid" and "which one?".
        const field = Array.isArray(o.loc) ? o.loc[o.loc.length - 1] : undefined
        return field && field !== 'body' ? `${field}: ${o.msg}` : o.msg
      }
    }
    return ''
  }
  if (Array.isArray(detail)) {
    const parts = detail.map(say).filter(Boolean)
    if (parts.length) return parts.join('; ')
  }
  const one = say(detail)
  if (one) return one
  // Never fall through to String(object). A status code is not much, but it is
  // honest, and "[object Object]" is not even that.
  return status === 422 ? 'The app sent something this screen could not accept'
                        : `Request failed (${status})`
}

/** Cheap reachability probe used by the reconnect banner. */
export async function ping(): Promise<boolean> {
  try {
    const r = await fetch('/api/health', { cache: 'no-store' })
    const ok = r.ok
    connection.report(ok)
    return ok
  } catch {
    connection.report(false)
    return false
  }
}

/** Human-readable message for any thrown value. */
export function errorMessage(e: unknown, fallback = 'Something went wrong'): string {
  if (e instanceof ApiError) return e.message
  if (e instanceof TypeError) return UNREACHABLE_MSG
  return e instanceof Error && e.message ? e.message : fallback
}
