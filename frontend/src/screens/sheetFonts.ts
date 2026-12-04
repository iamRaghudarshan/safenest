// Load the fonts a workbook names before the editor first draws it.
//
// The editor paints cells on a canvas, and a canvas does not repaint when a
// font finishes loading: a cell drawn before its face was ready stays in the
// fallback until something else redraws it. sheet-fonts.css maps Excel's fonts
// onto whatever the device has; this asks the browser to resolve every family
// the workbook uses (regular and bold) first. Bounded, so a font that never
// resolves costs a moment, not the sheet.
import './sheet-fonts.css'

export async function loadSheetFonts(book: Record<string, unknown>, timeoutMs = 800): Promise<void> {
  const fams = new Set<string>()
  const add = (st: unknown) => {
    const ff = (st as { ff?: unknown } | null)?.ff
    if (typeof ff === 'string' && ff) fams.add(ff)
  }
  add(book.defaultStyle)
  Object.values((book.styles as Record<string, unknown>) || {}).forEach(add)
  if (!fams.size || !document.fonts?.load) return
  const jobs: Promise<unknown>[] = []
  fams.forEach((f) => {
    const q = f.replace(/"/g, '')
    jobs.push(document.fonts.load(`400 11pt "${q}"`).catch(() => null))
    jobs.push(document.fonts.load(`700 11pt "${q}"`).catch(() => null))
  })
  await Promise.race([Promise.all(jobs), new Promise((r) => setTimeout(r, timeoutMs))])
}
