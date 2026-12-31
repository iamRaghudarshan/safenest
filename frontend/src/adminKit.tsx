// Shared pieces for the Administration screens, in the same grammar as the
// Files and Media banners: a coloured band with an icon tile, title and one
// line of context; a white search; actions on the right; and count chips
// underneath. Each admin screen has its own colour (ADM below), matching the
// sidebar, so the band tells you where you are at a glance.
import type { ReactNode } from 'react'

export const ADM = {
  overview: '#2549E0', users: '#7C3AED', licences: '#0D9488', support: '#DB2777',
  mail: '#0284C7', lists: '#CA8A04', activity: '#16A34A', broadcast: '#EA580C', release: '#4F46E5',
  growth: '#C2410C',
} as const

/** Each band fades from its own colour into a partner hue, so no two read alike. */
const PARTNER: Record<string, string> = {
  [ADM.overview]: '#7C3AED', [ADM.users]: '#DB2777', [ADM.licences]: '#0EA5E9', [ADM.support]: '#F97316',
  [ADM.mail]: '#6366F1', [ADM.lists]: '#EA580C', [ADM.activity]: '#0D9488', [ADM.broadcast]: '#E11D48', [ADM.release]: '#0EA5E9',
  [ADM.growth]: '#9333EA',
}

const S = { fill: 'none', stroke: 'currentColor', strokeWidth: 2.2, strokeLinecap: 'round' as const, strokeLinejoin: 'round' as const }
export const AdmIc = {
  overview: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" rx="1.5" /><rect x="13.5" y="3.5" width="7" height="7" rx="1.5" /><rect x="3.5" y="13.5" width="7" height="7" rx="1.5" /><rect x="13.5" y="13.5" width="7" height="7" rx="1.5" /></svg>,
  users: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><circle cx="9" cy="8.5" r="3" /><path d="M3.5 19c.6-3 2.8-4.6 5.5-4.6s4.9 1.6 5.5 4.6M16 11.5a2.5 2.5 0 1 0 0-5M17.5 14.6c1.8.4 3 1.8 3.4 4.4" /></svg>,
  licences: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><circle cx="8" cy="15" r="4" /><path d="m11 12 8.5-8.5M16.5 6.5 19 9M14 9l2 2" /></svg>,
  support: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M4 5.5h16v10H9l-5 4Z" /></svg>,
  mail: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><rect x="3" y="5.5" width="18" height="13" rx="2.5" /><path d="m3.8 7 8.2 6 8.2-6" /></svg>,
  lists: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M5 7h14M5 12h14M5 17h9" /></svg>,
  activity: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></svg>,
  chart: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M3.5 19.5h17M4.5 15.5l4.5-5 3.5 3 6.5-7.5" /></svg>,
  broadcast: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M4 10v4h3l6 4V6l-6 4Z" /><path d="M17 9a4 4 0 0 1 0 6" /></svg>,
  release: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 20h14" /></svg>,
  growth: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><path d="M12 21v-9" /><path d="M12 14.5c0-3.2-2.4-5.5-5.6-5.5H4.5v1.2c0 3 2.3 5.3 5.3 5.3H12" /><path d="M12 11.5c0-3.2 2.4-5.5 5.6-5.5h1.9v1.2c0 3-2.3 5.3-5.3 5.3H12" /></svg>,
  check: <svg viewBox="0 0 24 24" {...S} strokeWidth={2.6} aria-hidden="true"><path d="m5.5 12.5 4 4 9-9.5" /></svg>,
  search: <svg viewBox="0 0 24 24" {...S} aria-hidden="true"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>,
}

/** The coloured band at the top of every admin screen. */
export function AdminBand({ color, icon, title, sub, search, children }: {
  color: string; icon: ReactNode; title: string; sub?: ReactNode
  search?: { value: string; onChange: (v: string) => void; placeholder: string; label: string }
  children?: ReactNode
}) {
  return (
    <section className="adm-band"
      style={{ background: `linear-gradient(120deg, ${color} 0%, ${color} 35%, ${PARTNER[color] || color} 100%)` }}>
      <span className="adm-band-ic">{icon}</span>
      <div className="adm-band-t">
        <h1>{title}</h1>
        {sub && <span>{sub}</span>}
      </div>
      {search && (
        <label className="adm-search">
          {AdmIc.search}
          <input value={search.value} onChange={(e) => search.onChange(e.target.value)}
            placeholder={search.placeholder} aria-label={search.label} />
          {search.value && <button className="adm-search-x" onClick={() => search.onChange('')} aria-label="Clear search">✕</button>}
        </label>
      )}
      {children && <div className="adm-band-acts">{children}</div>}
    </section>
  )
}

/** Filter chips with counts. `value` is the selected key. */
export function AdmChips<K extends string>({ color, items, value, onChange, label }: {
  color: string; label: string; value: K; onChange: (k: K) => void
  items: { key: K; label: string; n?: number | null }[]
}) {
  return (
    <div className="adm-chips" role="group" aria-label={label} style={{ ['--ac' as string]: color }}>
      {items.map((it) => (
        <button key={it.key} className={`adm-chip${it.key === value ? ' on' : ''}`} aria-pressed={it.key === value}
          onClick={() => onChange(it.key)}>
          {it.label}{it.n != null && <span className="adm-chip-n">{it.n}</span>}
        </button>
      ))}
    </div>
  )
}
