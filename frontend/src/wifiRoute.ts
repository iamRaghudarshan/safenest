import { api } from './api'

/** The computer's Wi-Fi address, remembered by this browser.
 *
 *  A page opened at the public domain cannot discover the Wi-Fi address itself:
 *  the server will not tell a stranger, and a secure page is not allowed to
 *  probe a plain-http LAN address. So once someone signs in, the server hands
 *  it over (it is their computer) and it is kept here. The next sign-in page
 *  opened at the domain can then offer "Switch to Wi-Fi". */
export type WifiRoute = { lan: string; wifi: string }

const KEY = 'sn.wifiRoute'

export function readWifiRoute(): WifiRoute | null {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return null
    const v = JSON.parse(raw) as Partial<WifiRoute>
    if (typeof v.lan !== 'string' || !/^http:\/\//.test(v.lan)) return null
    return { lan: v.lan, wifi: typeof v.wifi === 'string' ? v.wifi : '' }
  } catch {
    return null
  }
}

export function saveWifiRoute(r: WifiRoute) {
  try { localStorage.setItem(KEY, JSON.stringify(r)) } catch { /* private window: just not remembered */ }
}

/** Ask the server, as the signed-in user, and remember the answer. Never throws. */
export async function rememberWifiRoute() {
  try {
    const a = await api<{ lan?: string; wifi?: string }>('/api/hosting/addresses')
    if (a.lan) saveWifiRoute({ lan: a.lan, wifi: a.wifi || '' })
  } catch { /* an older server or offline: keep what we had */ }
}

/** "app.safenesthub.in" -> "safenesthub.in": the name people know. */
export function siteLabel(url: string): string {
  try {
    const h = new URL(url).hostname
    return h.startsWith('app.') ? h.slice(4) : h
  } catch {
    return url
  }
}
