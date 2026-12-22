// Auth context: holds the session, restores it on load, exposes login/logout + RBAC helper.
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { rememberWifiRoute } from './wifiRoute'
import { api, tokenStore, onUnauthorized, onLicenceBlocked, onStorageBlocked,
         type LicenceBlock, type StorageBlock } from './api'
import { uploadDB } from './uploadDB'
import type { ModuleKey, Session, TwoFactorChallenge, TwoFactorMethod, User } from './types'

// Signing out has to remove the DATA too, not just the token. The service worker
// caches every /api response and IndexedDB holds queued photo blobs — both survive
// a token wipe and are readable from devtools by whoever picks up the device next.
async function purgeLocalData() {
  try {
    if ('caches' in window) {
      const keys = await caches.keys()
      await Promise.all(keys.map((k) => caches.delete(k)))
    }
  } catch { /* best effort */ }
  try { await uploadDB.clearAll() } catch { /* best effort */ }
}

interface AuthState {
  user: User | null
  modules: ModuleKey[]
  ready: boolean
  /** Set when the server answers 402: this copy's licence needs activating. */
  licenceBlock: LicenceBlock | null
  clearLicenceBlock: () => void
  /** Set when the server answers 503: the folder the records live in cannot be
   *  read. Held separately from licenceBlock because it must WIN over it — an
   *  unreadable folder cannot yield a licence either, and reporting the licence
   *  sends the owner hunting for a file that is fine, on the failed disk. */
  storageBlock: StorageBlock | null
  /** Resolves to a challenge when the account has a second factor, and to null
   *  when the password alone was enough and the session is already live. */
  login: (email: string, password: string) => Promise<TwoFactorChallenge | null>
  /** Exchange a challenge plus a code (authenticator, emailed or recovery) for a session. */
  completeTwoFactor: (challenge: string, code: string, method?: TwoFactorMethod) => Promise<void>
  logout: () => void
  /** Re-pull the signed-in user after a profile change (name, avatar). */
  refreshUser: () => Promise<void>
  can: (m: ModuleKey) => boolean
}

const Ctx = createContext<AuthState>(null!)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null)
  const [modules, setModules] = useState<ModuleKey[]>([])
  const [ready, setReady] = useState(false)
  const [licenceBlock, setLicenceBlock] = useState<LicenceBlock | null>(null)
  const [storageBlock, setStorageBlock] = useState<StorageBlock | null>(null)

  useEffect(() => {
    // A 401 means the session died (expired, revoked, password changed elsewhere) —
    // treat it exactly like a sign-out and drop the cached data with it.
    onUnauthorized.handler = () => { setUser(null); setModules([]); purgeLocalData() }
    // A 402 means the licence gate is closed — show the activation screen. Fires
    // from anywhere a guarded request lands, so one closed gate surfaces once.
    onLicenceBlocked.handler = (info) => setLicenceBlock(info)
    // A 503 carrying a storage fault means the records folder is unreachable.
    onStorageBlocked.handler = (info) => setStorageBlock(info)
    const t = tokenStore.get()
    if (!t) { setReady(true); return }
    api<{ user: User; modules: ModuleKey[] }>('/api/auth/me')
      .then(({ user, modules }) => { setUser(user); setModules(modules) })
      .catch(() => tokenStore.clear())
      .finally(() => setReady(true))
  }, [])

  // Sliding renewal. Sessions last 30 days (backend security.MAX_SESSION_MINUTES),
  // so a tab renews its token when the app loads and once a day while it stays
  // open, and somebody who uses the app never meets a sign-in screen. Errors
  // are ignored: a dropped connection just means trying again tomorrow, and a
  // genuinely dead token is already handled by api()'s 401 path.
  const userId = user?.id
  useEffect(() => {
    if (userId == null) return
    const renew = () => {
      const sent = tokenStore.get()
      if (!sent) return
      api<{ token?: string }>('/api/auth/refresh', { method: 'POST' })
        .then((r) => {
          // Only if nothing replaced the token meanwhile (a 2FA change hands
          // back a newer one; a renewal answered late must not overwrite it).
          if (r?.token && tokenStore.get() === sent) tokenStore.set(r.token)
        })
        .catch(() => { })
    }
    renew()
    const id = window.setInterval(renew, 24 * 60 * 60 * 1000)
    return () => window.clearInterval(id)
  }, [userId])

  // Signed in: learn this computer's Wi-Fi address, so the sign-in page can
  // offer "Switch to Wi-Fi" next time it is opened at the domain.
  useEffect(() => {
    if (userId) void rememberWifiRoute()
  }, [userId])

  function begin(s: Session) {
    tokenStore.set(s.token)
    setUser(s.user)
    setModules(s.modules)
  }

  async function login(email: string, password: string) {
    const s = await api<Session | TwoFactorChallenge>(
      '/api/auth/login', { method: 'POST', body: { email, password }, auth: false })

    // An account with a second factor gets no token here, and this branch is
    // what makes that safe. Without it the old code ran tokenStore.set(
    // undefined) — storing the literal string "undefined" — and then set a user
    // that did not exist, so turning 2FA on locked the account out of a login
    // screen that looked like it had simply failed.
    if ('two_factor' in s) return s as TwoFactorChallenge

    begin(s as Session)
    return null
  }

  async function completeTwoFactor(challenge: string, code: string, method?: TwoFactorMethod) {
    const s = await api<Session>('/api/auth/login/2fa',
      { method: 'POST', body: { challenge, code, method }, auth: false })
    begin(s)
  }

  function logout() {
    // End this browser's session on the computer too, so it leaves Profile ›
    // Connect devices at once (backend signins.py). Fire and forget: signing out
    // has to work with the computer off, so the token is dropped regardless.
    const t = tokenStore.get()
    if (t) fetch('/api/auth/logout', { method: 'POST', headers: { Authorization: `Bearer ${t}` } }).catch(() => { })
    tokenStore.clear()
    setUser(null)
    setModules([])
    purgeLocalData()
  }

  async function refreshUser() {
    const { user, modules } = await api<{ user: User; modules: ModuleKey[] }>('/api/auth/me')
    setUser(user)
    setModules(modules)
  }

  const can = (m: ModuleKey) => user?.role === 'admin' || modules.includes(m)
  const clearLicenceBlock = () => setLicenceBlock(null)

  return (
    <Ctx.Provider value={{ user, modules, ready, licenceBlock, clearLicenceBlock, storageBlock, login, completeTwoFactor, logout, refreshUser, can }}>
      {children}
    </Ctx.Provider>
  )
}

export const useAuth = () => useContext(Ctx)
