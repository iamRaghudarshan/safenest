// Theme: 'light' | 'dark' | 'system', persisted and applied via data-theme on <html>.
export type Theme = 'light' | 'dark' | 'system'
const KEY = 'finmate.theme'

// White is the default. Every earlier copy saved 'system' on its first load
// (applyTheme writes whatever getTheme returns), so a dark phone or PC got the
// dark look without anyone choosing it. The one-time reset below moves those
// copies to white; anyone who then picks Dark in Profile keeps it.
const RESET = 'finmate.theme.white-default'

export function getTheme(): Theme {
  if (!localStorage.getItem(RESET)) {
    localStorage.setItem(RESET, '1')
    return 'light'
  }
  return (localStorage.getItem(KEY) as Theme) || 'light'
}

export function applyTheme(t: Theme) {
  localStorage.setItem(KEY, t)
  const root = document.documentElement
  if (t === 'system') root.removeAttribute('data-theme')
  else root.setAttribute('data-theme', t)
}

// ---- Colour theme: one accent drives the top bar, page and card headers,
// table headers, the open menu item and the buttons, so they always match.
export type Accent = 'blue' | 'indigo' | 'teal' | 'green' | 'orange' | 'pink' | 'purple' | 'slate'
export type BarStyle = 'white' | 'colour'

/** [deep, main, light] for each accent — the three shades every header uses. */
export const ACCENTS: Record<Accent, { label: string; shades: [string, string, string] }> = {
  blue: { label: 'Blue', shades: ['#1e359a', '#2549e0', '#3b66f5'] },
  indigo: { label: 'Indigo', shades: ['#312e81', '#4f46e5', '#6366f1'] },
  teal: { label: 'Teal', shades: ['#134e4a', '#0d9488', '#14b8a6'] },
  green: { label: 'Green', shades: ['#14532d', '#16a34a', '#22c55e'] },
  orange: { label: 'Orange', shades: ['#9a3412', '#ea580c', '#f97316'] },
  pink: { label: 'Pink', shades: ['#831843', '#db2777', '#ec4899'] },
  purple: { label: 'Purple', shades: ['#4c1d95', '#7c3aed', '#8b5cf6'] },
  slate: { label: 'Slate', shades: ['#0f172a', '#334155', '#64748b'] },
}
const ACCENT_KEY = 'finmate.accent'
const TOPBAR_KEY = 'finmate.topbar'
const SIDEBAR_KEY = 'finmate.sidebar'

export function getAccent(): Accent {
  const a = localStorage.getItem(ACCENT_KEY) as Accent | null
  return a && a in ACCENTS ? a : 'blue'
}
export function applyAccent(a: Accent) {
  localStorage.setItem(ACCENT_KEY, a)
  const [deep, main, light] = ACCENTS[a].shades
  const s = document.documentElement.style
  s.setProperty('--poso-800', deep)
  s.setProperty('--poso-600', main)
  s.setProperty('--poso-500', light)
  s.setProperty('--brand', main)
  s.setProperty('--brand-2', light)
}

// The blue top bar is the default (owner's request, 5 Dec 2026). Applied once
// to every browser, including ones that had saved "white" as the old default;
// after that, a choice made in the gear menu is kept.
const TOPBAR_BLUE = 'finmate.topbar.blue-default'
export function getTopBar(): BarStyle {
  try {
    if (!localStorage.getItem(TOPBAR_BLUE)) {
      localStorage.setItem(TOPBAR_BLUE, '1')
      localStorage.setItem(TOPBAR_KEY, 'colour')
      localStorage.setItem(ACCENT_KEY, localStorage.getItem(ACCENT_KEY) || 'blue')
    }
  } catch { /* storage blocked: fall through to the default below */ }
  return localStorage.getItem(TOPBAR_KEY) === 'white' ? 'white' : 'colour'
}
export function getSideBar(): BarStyle { return localStorage.getItem(SIDEBAR_KEY) === 'colour' ? 'colour' : 'white' }
export function applyBars(top: BarStyle, side: BarStyle) {
  localStorage.setItem(TOPBAR_KEY, top)
  localStorage.setItem(SIDEBAR_KEY, side)
  document.documentElement.setAttribute('data-topbar', top)
  document.documentElement.setAttribute('data-sidebar', side)
}

// ---- Menu layout: the side menu (optionally collapsed to an icon rail), or a
// menu bar across the top. Applied as attributes so CSS does the switching.
export type MenuLayout = 'side' | 'top'
const MENU_KEY = 'finmate.menu'
const COLLAPSE_KEY = 'finmate.sbcollapsed'
export function getMenuLayout(): MenuLayout { return localStorage.getItem(MENU_KEY) === 'top' ? 'top' : 'side' }
export function getCollapsed(): boolean { return localStorage.getItem(COLLAPSE_KEY) === '1' }
export function applyMenu(layout: MenuLayout, collapsed: boolean) {
  localStorage.setItem(MENU_KEY, layout)
  localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0')
  document.documentElement.setAttribute('data-menu', layout)
  document.documentElement.setAttribute('data-sbcollapsed', collapsed ? '1' : '0')
}
