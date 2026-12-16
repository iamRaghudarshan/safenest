// Colours for the Sheets and Docs screens (design approved 16 Dec 2026).
//
// A file takes its colour from its FOLDER, so everything in "BTW DOCS" is one
// colour on every screen and every visit; starter chips take theirs by place.
// Read as a CSS custom property, --tc, which the styles tint from.
import type { CSSProperties } from 'react'

export const TINTS = ['#059669', '#2563eb', '#ea580c', '#7c3aed', '#db2777', '#0d9488'] as const

export function tintFor(key: string): string {
  let h = 0
  for (const ch of key || 'My files') h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return TINTS[h % TINTS.length]
}

export const tintVar = (key: string) => ({ ['--tc' as string]: tintFor(key) } as CSSProperties)
export const tintAt = (i: number) => ({ ['--tc' as string]: TINTS[i % TINTS.length] } as CSSProperties)

/** One glyph per starter template, shown in its coloured tile. */
export const STARTER_GLYPH: Record<string, string> = {
  budget: '₹', expenses: '≡', timesheet: '◷', portfolio: '↗', todo: '✓',
  letter: '✉', resume: '◉', meeting: '☰', report: '▤', leave: '✎',
}
