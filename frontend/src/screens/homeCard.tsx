// The heading every Home card shares, and the "hide" switch in it.
//
// Hiding only masks the card on this browser (a blur and a "Hidden" veil); it
// changes nothing on the server. It is for glancing at Home with someone
// looking over your shoulder, so it is remembered per card in localStorage.
import { useState, type ReactNode } from 'react'

const KEY = (id: string) => `finmate.home.hide.${id}`

export function useMask(id: string): [boolean, () => void] {
  const [on, setOn] = useState(() => {
    try { return localStorage.getItem(KEY(id)) === '1' } catch { return false }
  })
  const toggle = () => setOn((v) => {
    const next = !v
    try { localStorage.setItem(KEY(id), next ? '1' : '0') } catch { /* private mode: still hides for now */ }
    return next
  })
  return [on, toggle]
}

const Eye = ({ off }: { off: boolean }) => (
  <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {off
      ? <><path d="M3 3l18 18" /><path d="M10.6 5.1A10 10 0 0 1 12 5c6.5 0 10 7 10 7a17 17 0 0 1-3.2 4.1M6.6 6.6C3.9 8.3 2 12 2 12s3.5 7 10 7c1.7 0 3.2-.4 4.5-1.1" /><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2" /></>
      : <><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></>}
  </svg>
)

/** A coloured heading band: icon, title with a line under it, an optional
 *  count, the hide switch and the "open" pill. Colour comes from the card's --hc. */
export function HcHead({ icon, title, sub, link, onLink, count, masked, onMask }: {
  icon: ReactNode; title: string; sub?: string; link?: string; onLink?: () => void; count?: number
  masked?: boolean; onMask?: () => void
}) {
  return (
    <div className="hc-h">
      <span className="hc-ic">{icon}</span>
      <div className="hc-tt"><h2>{title}{count && !masked ? <em>{count}</em> : null}</h2>{sub && <span>{masked ? 'Hidden on this screen' : sub}</span>}</div>
      {onMask && (
        <button className="hc-eye" onClick={onMask} aria-pressed={!!masked}
          title={masked ? `Show ${title}` : `Hide ${title}`} aria-label={masked ? `Show ${title}` : `Hide ${title}`}>
          <Eye off={!!masked} />
        </button>
      )}
      {link && onLink && (
        <button className="hc-link" onClick={onLink}>{link}
          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
        </button>
      )}
    </div>
  )
}

/** The veil over a hidden card's body. */
export function HcVeil({ title, onShow }: { title: string; onShow: () => void }) {
  return (
    <button className="hc-veil" onClick={onShow} aria-label={`Show ${title}`}>
      <Eye off />
      <span>{title} is hidden</span>
      <small>Tap to show</small>
    </button>
  )
}
