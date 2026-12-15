// Screens and settings that search can jump to — the "Go to" rows. Pure, so
// the matching can be reasoned about without a browser: every word typed must
// match a word of the title or its keywords (prefix, or a small typo).
import type { ModuleKey } from './types'

export interface Destination {
  title: string
  /** Where it lives, shown under the title. */
  where: string
  keywords: string
  route: string
  /** Module permission needed to offer it. */
  mod?: ModuleKey
  admin?: boolean
  /** On arrival, scroll to the settings row or group with this exact text… */
  find?: string
  /** …and press it, when the row opens a sheet of its own. */
  press?: boolean
  /** A collapsed row to open first, when the one wanted sits inside it. */
  via?: string
  emoji: string
  color: string
}

const M = (title: string, route: ModuleKey, keywords: string, emoji: string, color: string): Destination =>
  ({ title, where: 'Open ' + title, keywords, route, mod: route, emoji, color })
const S = (title: string, where: string, keywords: string, find: string, press = false, emoji = '⚙️',
  more: Partial<Destination> = {}): Destination =>
  ({ title, where, keywords, route: 'profile', find, press, emoji, color: '#64748b', ...more })

export const DESTINATIONS: Destination[] = [
  M('Photos', 'gallery', 'media gallery pictures images videos albums people faces camera', '🖼️', 'var(--c-gallery)'),
  M('Files', 'documents', 'documents drive folders pdf scans papers upload', '📄', 'var(--c-documents)'),
  M('Notes', 'notes', 'memo checklist list write jot', '📝', '#d97706'),
  { title: 'Sheets', where: 'Open Sheets', keywords: 'excel spreadsheet xlsx table workbook', route: 'sheets', mod: 'documents', emoji: '📊', color: 'var(--c-sheets)' },
  { title: 'Docs', where: 'Open Docs', keywords: 'word document docx letter write resume', route: 'docs', mod: 'documents', emoji: '📝', color: 'var(--c-docs)' },
  M('Expenses', 'expenses', 'money spending income budget bills spend', '💸', 'var(--c-expenses)'),
  M('Credit Cards', 'cards', 'card credit debit due statement payment', '💳', 'var(--c-cards)'),
  M('Loans', 'loans', 'emi loan borrow mortgage outstanding interest', '🏦', 'var(--c-loans)'),
  M('Insurance', 'insurance', 'policy policies premium health life cover', '🛡️', 'var(--c-insurance)'),
  M('Investments', 'investments', 'stocks shares mutual funds sip fd portfolio', '📈', 'var(--c-investments)'),
  M('Reminders', 'reminders', 'remind due alerts alarms dates', '🔔', 'var(--c-reminders)'),
  M('Tasks', 'todo', 'todo todos to-do task checklist pending', '✅', 'var(--c-todo)'),
  M('Habits', 'habits', 'habit streak daily routine tracker', '🔁', 'var(--c-habits)'),
  M('Passwords', 'vault', 'vault password secrets logins credentials pin', '🔒', 'var(--c-vault)'),
  { title: 'Home', where: 'Open Home', keywords: 'dashboard start overview', route: 'home', emoji: '🏠', color: '#4f46e5' },
  { title: 'Notifications', where: 'Open Notifications', keywords: 'alerts bell messages inbox', route: 'notifications', emoji: '🔔', color: '#7c3aed' },
  { title: 'Profile & settings', where: 'Open Profile', keywords: 'account settings preferences options me', route: 'profile', emoji: '👤', color: '#0ea5e9' },

  S('Change password', 'Profile · Account', 'password passcode reset security login', 'Change password', true, '🔑'),
  S('Two-step sign-in', 'Profile · Account', '2fa otp authenticator two factor verification codes security', 'Two-step sign-in', true, '🛡️'),
  S('Activity log', 'Profile · Account', 'history audit who changed', 'Activity log', true, '🧾'),
  S('Theme', 'Profile · Appearance', 'dark mode light colour color background appearance look night', 'Appearance', false, '🎨'),
  S('Notification settings', 'Profile · Notifications', 'daily reminder push alerts send time', 'Notifications', false, '🔔'),
  // Profile draws the Media group only for an account that may open Photos.
  S('Find duplicate photos', 'Profile · Media', 'duplicates same copies clean', 'Find duplicate photos', true, '🧹', { mod: 'gallery' }),
  S('Find similar photos', 'Profile · Media', 'similar lookalike burst clean', 'Find similar photos', true, '🧹', { mod: 'gallery' }),
  S('Storage used', 'Profile · Storage', 'space disk size full quota', 'Storage used', false, '💾'),
  S('Clear cached data', 'Profile · This app', 'cache clear offline reset', 'Clear cached data', true, '🧽', { via: 'Offline & cached data' }),
  S('Use it on another device', 'Profile', 'phone app install mobile web address link qr iphone android backup', 'Use it on another device', false, '📱'),
  S('Move to another computer', 'Profile', 'export backup transfer migrate copy records', 'Move to another computer', false, '📦'),
  S('Licence', 'Profile · Licence', 'license key valid until renew expiry', 'Licence', false, '🪪'),
  S('Sign out', 'Profile', 'logout log out exit leave', 'Sign out', false, '🚪'),
  // Open to every account (Profile offers it to everyone), so not under Administration.
  { title: 'Manage lists', where: 'Profile · Appearance', keywords: 'masters categories banks custom options dropdowns', route: 'masters', emoji: '📋', color: '#ca8a04' },

  { title: 'Users & access', where: 'Administration', keywords: 'users family members permissions admin accounts people', route: 'admin', admin: true, emoji: '👥', color: '#7c3aed' },
  { title: 'Licences', where: 'Administration', keywords: 'license customers keys admin', route: 'licences', admin: true, emoji: '🪪', color: '#0d9488' },
  { title: 'Support', where: 'Administration', keywords: 'tickets help requests admin', route: 'tickets', admin: true, emoji: '🎫', color: '#db2777' },
  { title: 'Email / SMTP', where: 'Administration', keywords: 'mail smtp email server admin', route: 'mail', admin: true, emoji: '✉️', color: '#0284c7' },
]

const STOP = new Set(['the', 'my', 'a', 'an', 'to', 'of', 'in', 'on', 'for', 'show', 'open', 'go', 'me', 'and'])

/** Optimal-string-alignment distance (a swap of neighbours counts as one),
 *  cut off once it exceeds `max`. */
export function editDistance(a: string, b: string, max: number): number {
  if (Math.abs(a.length - b.length) > max) return max + 1
  let prev2: number[] = [], prev = Array.from({ length: b.length + 1 }, (_, i) => i)
  for (let i = 1; i <= a.length; i++) {
    const cur = [i]
    let best = i
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1
      let v = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) v = Math.min(v, prev2[j - 2] + 1)
      cur.push(v)
      if (v < best) best = v
    }
    if (best > max) return max + 1
    prev2 = prev; prev = cur
  }
  return prev[b.length]
}

function wordScore(term: string, word: string): number {
  if (word === term) return 1
  if (word.startsWith(term)) return 0.85
  const cap = term.length < 4 ? 0 : term.length < 8 ? 1 : 2
  if (cap && editDistance(term, word, cap) <= cap) return 0.5
  return 0
}

export function matchDestinations(query: string, allow: (d: Destination) => boolean, max = 5): Destination[] {
  const terms = query.toLowerCase().split(/[^a-z0-9]+/).filter((t) => t && !STOP.has(t))
  if (!terms.length) return []
  const scored: [number, Destination][] = []
  for (const d of DESTINATIONS) {
    if (!allow(d)) continue
    const titleWords = d.title.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)
    const keyWords = d.keywords.split(/\s+/)
    let total = 0, ok = true
    for (const t of terms) {
      const inTitle = Math.max(0, ...titleWords.map((w) => wordScore(t, w)))
      const inKeys = Math.max(0, ...keyWords.map((w) => wordScore(t, w))) * 0.8
      const s = Math.max(inTitle, inKeys)
      if (s === 0) { ok = false; break }
      total += s
    }
    if (ok) scored.push([total / terms.length, d])
  }
  scored.sort((a, b) => b[0] - a[0])
  return scored.slice(0, max).map((x) => x[1])
}
