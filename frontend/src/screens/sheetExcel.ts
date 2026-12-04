// Behaviours that make the editor act like Excel on rows and columns.
//
// INSERTED ROWS TAKE THE STORED FORMAT FROM ABOVE. Univer fills a new row with
// the formatting of its neighbour as DRAWN — conditional-formatting colours
// and the Excel table's banding included — and as a plain style, which the
// save then wrote into the file as real cell colours: a colour-scale green
// copied into an empty row stayed green for ever. Excel copies the
// neighbour's OWN format and lets the table style and the rules draw the
// rest. So the copied styles are swapped, before the command runs, for the
// neighbour's stored style (which carries the marker telling the server which
// parts a table drew — see backend app/excel_look.py).
//
// STRUCTURE IS REPORTED. Each insert or delete is recorded, so the save can
// move what the editor does not send back (table ranges, validation lists,
// named ranges) the way Excel does — backend app/xlsx_structure.py.
import type { FUniver } from '@univerjs/presets'

export type StructureOp = { sheet: string; kind: string; start: number; end: number }

const STRUCTURE_MUTATIONS: Record<string, string> = {
  'sheet.mutation.insert-row': 'insert-row',
  'sheet.mutation.remove-rows': 'remove-rows',
  'sheet.mutation.insert-col': 'insert-col',
  'sheet.mutation.remove-col': 'remove-col',
}

type Range = { startRow: number; endRow: number; startColumn: number; endColumn: number }

/** The structure change a mutation makes, or null for any other mutation. */
export function structureOp(id: string, params: unknown): StructureOp | null {
  const kind = STRUCTURE_MUTATIONS[id]
  const p = params as { subUnitId?: string; range?: Range } | undefined
  if (!kind || !p?.subUnitId || !p.range) return null
  const rows = kind.includes('row')
  return {
    sheet: p.subUnitId, kind,
    start: rows ? p.range.startRow : p.range.startColumn,
    end: rows ? p.range.endRow : p.range.endColumn,
  }
}

type RawSheet = { getCellRaw(r: number, c: number): { s?: unknown } | null | undefined }

/** Install the "copy the stored format, not the drawn one" rule. */
export function installExcelInsertStyles(univerAPI: FUniver): void {
  univerAPI.addEvent(univerAPI.Event.BeforeCommandExecute, (ev) => {
    const isRow = ev.id === 'sheet.command.insert-row'
    const isCol = ev.id === 'sheet.command.insert-col'
    if (!isRow && !isCol) return
    const p = ev.params as { subUnitId?: string; range?: Range; cellValue?: Record<string, Record<string, unknown>> } | undefined
    if (!p?.range || !p.cellValue) return
    try {
      const wb = univerAPI.getActiveWorkbook()
      const fws = p.subUnitId ? wb?.getSheetBySheetId(p.subUnitId) : wb?.getActiveSheet()
      const sheet = (fws as unknown as { getSheet(): RawSheet } | null)?.getSheet()
      if (!sheet) return
      const src = isRow ? p.range.startRow - 1 : p.range.startColumn - 1
      const out: Record<string, Record<string, unknown>> = {}
      if (src >= 0) {
        for (let r = p.range.startRow; r <= p.range.endRow; r++) {
          for (let c = p.range.startColumn; c <= p.range.endColumn; c++) {
            const raw = isRow ? sheet.getCellRaw(src, c) : sheet.getCellRaw(r, src)
            if (raw?.s) (out[r] ||= {})[c] = { s: raw.s }
          }
        }
      }
      p.cellValue = out
    } catch { /* leave Univer's own copy rather than block the insert */ }
  })
}
