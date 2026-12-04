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
