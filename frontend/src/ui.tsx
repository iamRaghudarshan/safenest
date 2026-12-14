// Reusable UI primitives: TopBar, Sheet (bottom modal), form fields, toast, confirm.
import { useEffect, useRef, useState, type ReactNode, type CSSProperties } from 'react'
import { createPortal } from 'react-dom'
import { useOverlayBack } from './nav'
import { settingsGlyph } from './settings'

export function TopBar({ title, sub, onBack, right, icon }: {
  title: string; sub?: string; onBack?: () => void; right?: ReactNode
  /** A module's colour chip, shown before the title. */
  icon?: ReactNode
}) {
  return (
    <div className="topbar">
      {onBack && <button className="back" onClick={onBack} aria-label="Back">‹</button>}
      {icon && <span className="tb-chip">{icon}</span>}
      {/* min-width:0 lives on this wrapper: without it a long title refuses to
          shrink and shoves the trailing controls out of the bar. */}
      <div className="topbar-text">
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      {right && <div className="topbar-actions">{right}</div>}
    </div>
  )
}

/**
 * Keep an element matched to the VISUAL viewport.
 *
 * When the on-screen keyboard opens, the layout viewport is unchanged but the
 * visual viewport shrinks to the space above the keyboard. A bottom-anchored
 * sheet therefore stays pinned to a bottom edge that is now behind the keyboard,
 * hiding its inputs and Save button. Sizing to visualViewport (and shifting by
 * its offsetTop, which iOS uses when it scrolls the page under the keyboard)
 * keeps the whole sheet in the area the user can actually see.
 */
function useVisualViewport(ref: React.RefObject<HTMLDivElement | null>) {
  useEffect(() => {
    const vv = window.visualViewport
    const el = ref.current
    if (!vv || !el) return
    const apply = () => {
      el.style.height = `${vv.height}px`
      el.style.transform = `translateY(${vv.offsetTop}px)`
    }
    apply()
    vv.addEventListener('resize', apply)
    vv.addEventListener('scroll', apply)
    return () => {
      vv.removeEventListener('resize', apply)
      vv.removeEventListener('scroll', apply)
    }
  }, [ref])
}

export function Sheet({ title, onClose, children, size, bare, tone: toneProp, icon, sub }: {
  title: string; onClose: () => void; children: ReactNode
  /** A colour for this popup's header and accents, overriding the page's. */
  tone?: string
  /** A small symbol in the header, beside the title. */
  icon?: ReactNode
  /** One short line under the title. */
  sub?: string
  /** 'sm' for a short form (a name, a yes/no): a compact dialog, not a wide one.
   *  'wide' for a two-pane window (the licence window). */
  size?: 'sm' | 'wide'
  /** The content draws its own header and close button (title is still the
   *  dialog's accessible name). */
  bare?: boolean
}) {
  useOverlayBack(onClose) // back gesture / button dismisses the sheet
  const scrim = useRef<HTMLDivElement>(null)
  useVisualViewport(scrim)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    document.body.style.overflow = 'hidden'
    return () => { document.removeEventListener('keydown', onKey); document.body.style.overflow = '' }
  }, [onClose])

  // The popup takes the colour of the page that opened it (Loans indigo,
  // Cards pink…), read once from the page's --mod, since a portal to <body>
  // does not inherit it.
  const [tone] = useState(() => {
    if (toneProp) return toneProp
    if (typeof document === 'undefined') return ''
    const el = document.querySelector('.mod-screen') as HTMLElement | null
    return el ? getComputedStyle(el).getPropertyValue('--mod').trim() : ''
  })

  // Portal to <body> so no ancestor transform (e.g. the pull-to-refresh wrapper)
  // or overflow can clip/mis-position the fixed sheet or break its scroll.
  return createPortal(
    <div className="scrim" ref={scrim} onClick={onClose}>
      <div className={`sheet${tone ? ' toned' : ''}${icon || sub ? ' pop' : ''}${size ? ` ${size}` : ''}${bare ? ' bare' : ''}`} style={tone ? { '--sh': tone } as CSSProperties : undefined}
        role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        {bare ? children : <>
          <div className="grab" />
          {/* An explicit close button: the drag handle and tap-outside are not
              discoverable, and on a phone the sheet often covers the whole screen
              so there is no visible "outside" left to tap. */}
          <div className="sheet-head">
            {icon && <span className="sheet-ic" aria-hidden>{settingsGlyph(icon)}</span>}
            {sub ? <div className="sheet-tt"><h2>{title}</h2><span>{sub}</span></div> : <h2>{title}</h2>}
            <button className="sheet-x" onClick={onClose} aria-label="Close">✕</button>
          </div>
          {children}
        </>}
      </div>
    </div>,
    document.body,
  )
}

/** The one small "give it a name" dialog: New folder, Rename, New album, New
 *  spreadsheet… A compact box with an icon, one field, a line saying where it
 *  goes, and Cancel / action side by side. Enter submits, Esc cancels. */
export function NameDialog({ title, label, initial = '', placeholder, cta, icon, iconBg = '#fef3c7', iconFg = '#d97706',
                             where, hint, maxLength = 160, allowSame = false, onSave, onClose }: {
  title: string; label: string; initial?: string; placeholder?: string; cta: string
  icon?: ReactNode; iconBg?: string; iconFg?: string
  /** "In My files › Tax" — where the thing will be made. */
  where?: string
  /** One extra sentence under the field, when it helps. */
  hint?: string
  maxLength?: number
  /** Allow saving the unchanged initial value (e.g. a prefilled default name). */
  allowSame?: boolean
  onSave: (v: string) => void | Promise<void>; onClose: () => void
}) {
  const [v, setV] = useState(initial)
  const [busy, setBusy] = useState(false)
  const name = v.trim()
  const ok = !!name && (allowSame || name !== initial.trim()) && !busy
  async function submit() {
    if (!ok) return
    setBusy(true)
    try { await onSave(name) } finally { setBusy(false) }
  }
  return (
    <Sheet title={title} onClose={onClose} size="sm">
      <form className="nf-form" onSubmit={(e) => { e.preventDefault(); submit() }}>
        <div className="nf-row">
          {icon && <span className="nf-ic" style={{ background: iconBg, color: iconFg }} aria-hidden="true">{icon}</span>}
          <label className="nf-field">
            <span>{label}</span>
            <input className="input" autoFocus value={v} maxLength={maxLength} placeholder={placeholder}
              onFocus={(e) => e.currentTarget.select()} onChange={(e) => setV(e.target.value)} />
          </label>
        </div>
        {(where || hint) && <p className={`nf-where${icon ? '' : ' flush'}`}>{where}{where && hint ? ' · ' : ''}{hint}</p>}
        <div className="nf-acts">
          <button type="button" className="btn ghost" onClick={onClose}>Cancel</button>
          <button type="submit" className="btn" disabled={!ok}>{busy ? 'Saving…' : cta}</button>
        </div>
      </form>
    </Sheet>
  )
}

/** Icons for NameDialog, one per kind of thing being named. */
export const NameIc = {
  folder: <svg viewBox="0 0 24 24" width="22" height="22" fill="currentColor" aria-hidden="true"><path d="M3 6.5A2.5 2.5 0 0 1 5.5 4h4l2 2.5h7A2.5 2.5 0 0 1 21 9v8.5a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z" /></svg>,
  file: <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5" /></svg>,
  album: <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="M3 15l5-5 5 5 3-3 5 5" /></svg>,
  person: <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4 21c1-4 4-6 8-6s7 2 8 6" /></svg>,
  text: <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true"><path d="M5 6h14M12 6v13M9 19h6" /></svg>,
  sheet: <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M3 10h18M3 15h18M9 4v16" /></svg>,
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return <div className="field"><label>{label}</label>{children}</div>
}

export function Money({ value, onChange, placeholder }: {
  value: string | number; onChange: (v: string) => void; placeholder?: string
}) {
  return (
    <div className="money">
      <input className="input" inputMode="decimal" placeholder={placeholder || '0'}
        value={value} onChange={(e) => onChange(e.target.value.replace(/[^\d.]/g, ''))} />
    </div>
  )
}

export function Segment<T extends string>({ value, options, onChange }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void
}) {
  return (
    <div className="segment">
      {options.map((o) => (
        <button key={o.value} type="button" className={value === o.value ? 'on' : ''} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

/** An empty state, optionally with the one thing to do about it.
 *
 *  The action matters where the screen is empty precisely because nothing has been
 *  added yet: describing the button someone should find ("Tap Upload") asks them to
 *  go looking, when the button could simply be here.
 */
export function Empty({ icon, title, hint, action }: {
  icon: string; title: string; hint?: string
  action?: { label: string; onClick: () => void }
}) {
  return (
    <div className="empty">
      <div className="big">{icon}</div>
      <div style={{ fontWeight: 700, color: 'var(--ink-soft)' }}>{title}</div>
      {hint && <div style={{ marginTop: 4, fontSize: 13 }}>{hint}</div>}
      {action && (
        <button className="btn" style={{ marginTop: 14 }} onClick={action.onClick}>
          {action.label}
        </button>
      )}
    </div>
  )
}

export function Spinner() { return <div className="spinner" /> }

/** A small icon action for a row or card (Edit, Move, Delete…). Always has a
 *  name — shown as a tooltip and read by screen readers — so an icon is never
 *  a guess. Clicks never fall through to the row underneath. */
export function ActionIcon({ label, onClick, danger, children }: {
  label: string; onClick: () => void; danger?: boolean; children: ReactNode
}) {
  return (
    <button type="button" className={`act-ic${danger ? ' danger' : ''}`} title={label} aria-label={label}
      onClick={(e) => { e.stopPropagation(); onClick() }}>{children}</button>
  )
}

/** A labelled action in the floating selection bar: an icon with its word,
 *  so nobody has to guess what a symbol means. */
export function SelAct({ icon, label, onClick, danger }: { icon: ReactNode; label: string; onClick: () => void; danger?: boolean }) {
  return (
    <button type="button" className={`selbar-act lab${danger ? ' danger' : ''}`} onClick={onClick} title={label}>
      {icon}<span>{label}</span>
    </button>
  )
}

/** "⋯" — the place for the less common actions, so a row or header shows one
 *  quiet button instead of a strip of icons. Destructive items sit last, in red. */
export function MoreMenu({ items, label = 'More actions', align = 'right' }: {
  items: ({ label: string; icon?: ReactNode; onClick: () => void; danger?: boolean; hint?: string } | false | null | undefined)[]
  label?: string; align?: 'left' | 'right'
}) {
  const list = items.filter(Boolean) as { label: string; icon?: ReactNode; onClick: () => void; danger?: boolean; hint?: string }[]
  if (!list.length) return null
  return (
    <Dropdown tone="#475569" align={align} className="more-menu"
      trigger={(open, toggle) => (
        <button type="button" className={`act-ic more${open ? ' open' : ''}`} title={label} aria-label={label} aria-expanded={open}
          onClick={(e) => { e.stopPropagation(); toggle() }}>
          <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8" /><circle cx="12" cy="12" r="1.8" /><circle cx="19" cy="12" r="1.8" /></svg>
        </button>
      )}>
      {(close) => <>{list.map((it) => (
        <button key={it.label} type="button" className={`dd-item mm-item${it.danger ? ' danger' : ''}`}
          onClick={(e) => { e.stopPropagation(); close(); it.onClick() }}>
          <span className="mm-row">{it.icon}<span>{it.label}</span></span>{it.hint && <small>{it.hint}</small>}
        </button>
      ))}</>}
    </Dropdown>
  )
}

/** Common action icons, drawn the same everywhere. */
export const ActIc = {
  edit: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" /></svg>,
  trash: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14M10 11v6M14 11v6" /></svg>,
  move: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM12 10v6M9 13l3-3 3 3" /></svg>,
  rename: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 20h4L18.5 9.5a2.1 2.1 0 0 0-3-3L5 17zM13.5 6.5l3 3" /></svg>,
  folder: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM12 11v5M9.5 13.5h5" /></svg>,
  upload: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5M4 20h16" /></svg>,
  scan: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 8V5h3M17 5h3v3M20 16v3h-3M7 19H4v-3M4 12h16" /></svg>,
  bin: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M4 7h16l-1.5 13h-13zM9 7V4h6v3M10 11v6M14 11v6" /></svg>,
  copy: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3" /></svg>,
  pin: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 4h6l-1 6 3 3v2H7v-2l3-3zM12 15v6" /></svg>,
  archive: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="5" rx="1" /><path d="M5 9v10h14V9M10 13h4" /></svg>,
  restore: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5" /></svg>,
  eye: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" /><circle cx="12" cy="12" r="3" /></svg>,
  tag: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 12V4h8l10 10-8 8zM7.5 7.5h.01" /></svg>,
  star: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z" fill="currentColor" /></svg>,
  unstar: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z" /><path d="M4 4l16 16" /></svg>,
  download: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 4v11M7 10l5 5 5-5M4 20h16" /></svg>,
  share: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="2.5" /><circle cx="6" cy="12" r="2.5" /><circle cx="18" cy="19" r="2.5" /><path d="M8.2 10.8l7.6-4.4M8.2 13.2l7.6 4.4" /></svg>,
  albumAdd: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><rect x="3" y="5" width="14" height="14" rx="2" /><path d="M3 15l4-4 4 4M17 8h4M19 6v4" /></svg>,
  starLine: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z" /></svg>,
  info: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7.5h.01" /></svg>,
  scissors: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><circle cx="6" cy="6" r="3" /><circle cx="6" cy="18" r="3" /><path d="M8.1 8.1L20 20M8.1 15.9L20 4" /></svg>,
  close: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg>,
  history: <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 3" /></svg>,
}

/** A compact menu button: shows its current value, opens a small panel.
 *  Used where a row of options would take a whole line of the page. Closes on
 *  an outside click, on Escape, and when an option calls `close`. */
export function Dropdown({ label, icon, tone = '#2549e0', active, align = 'right', children, trigger, onOpen, className }: {
  label?: ReactNode; icon?: ReactNode; tone?: string; active?: boolean
  align?: 'left' | 'right'; children: (close: () => void) => ReactNode
  /** A custom button (the bell, the account chip) in place of the standard one. */
  trigger?: (open: boolean, toggle: () => void) => ReactNode
  onOpen?: () => void
  className?: string
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    // A calendar opened from inside the panel lives in a portal; picking a day
    // there is not a click outside.
    const out = (e: MouseEvent) => {
      if ((e.target as Element)?.closest?.('.dp-pop')) return
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', out)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc) }
  }, [open])
  const toggle = () => setOpen((o) => { if (!o) onOpen?.(); return !o })
  return (
    <div className={`dd${className ? ' ' + className : ''}`} ref={ref} style={{ '--dc': tone } as React.CSSProperties}>
      {trigger ? trigger(open, toggle) : (
        <button type="button" className={`dd-btn${open ? ' open' : ''}${active ? ' active' : ''}`}
          aria-expanded={open} onClick={toggle}>
          {icon}<span className="dd-label">{label}</span>
          <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" aria-hidden="true"><path d="M6 9l6 6 6-6" /></svg>
        </button>
      )}
      {open && <div className={`dd-pop ${align}`}>{children(() => setOpen(false))}</div>}
    </div>
  )
}
