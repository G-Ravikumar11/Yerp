import { parseNumber, parseTSV } from '@/components/grid/values'
import type { BudgetItem, CostKind } from '@/api/budgeting'

/** The boxes of one budget item, left to right as the screen shows them. */
export const PASTE_FIELDS = ['kind', 'description', 'uom', 'coefficient', 'rate', 'wastage_percent'] as const
export type PasteField = (typeof PASTE_FIELDS)[number]

/** "Material", "mat", "Labour", "labor", "Plant & other", "machine hire"... as a cost type; anything else is not one. */
export function kindOf(raw: string): CostKind | null {
  const w = raw.trim().toLowerCase()
  if (!w) return null
  if (/^(mat|material|materials|m)$/.test(w) || w.startsWith('material')) return 'MATERIAL'
  if (/^(lab|l)$/.test(w) || w.startsWith('labour') || w.startsWith('labor')) return 'LABOUR'
  if (/^(other|others|o|p|plant|equipment|machine|machinery|hire|sub[- ]?contract)/.test(w)) return 'OTHER'
  return null
}

const num = (raw: string) => {
  const p = parseNumber(raw.replace(/%$/, ''))
  return p.ok ? p.value : null
}
const isNum = (raw: string) => raw.trim() !== '' && num(raw) !== null
/** A serial number in front of a line: 1, 2.1, 10, (a), a), i. */
const serial = (raw: string) => /^\(?([0-9]+(\.[0-9]+)*|[a-z]|[ivx]+)[.)]?$/i.test(raw.trim())

/**
 * Text pasted into one box of the budget lines, spread the way Excel spreads it: the copied row fills this box and the
 * ones to its right, each further row of the copy the next line down, with new lines added where there are none.
 *
 * A row copied straight from a rate analysis usually carries more than the boxes: a serial number in front, the amount
 * (quantity x rate) at the end. The serial is dropped, and a last figure that is that amount, or over 100, is not taken as
 * a wastage %. The column headings, copied with the lines, are skipped.
 *
 * Returns nothing when the text is a single cell - that is an ordinary paste into the box.
 */
export function pasteBudget(items: BudgetItem[], row: number, field: PasteField, text: string, blank: (k: CostKind) => BudgetItem): { items: BudgetItem[]; lines: number } | null {
  if (!/[\t\n]/.test(text.replace(/\r?\n$/, ''))) return null
  let block = parseTSV(text).filter((r) => r.some((c) => c.trim() !== ''))
  if (!block.length) return null
  let start = PASTE_FIELDS.indexOf(field)
  // The column headings copied with the lines: a first row with no figure in it, over rows that have figures.
  const figures = (r: string[]) => r.some(isNum)
  if (block.length > 1 && !figures(block[0]) && block.slice(1).some(figures)) block = block.slice(1)

  // A serial number in the first column of every row, words after it: not something to put in a box.
  if (start <= 1 && block.every((r) => r.length > 1 && (r[0].trim() === '' || serial(r[0])) && !isNum(r[1] ?? '')) && block.some((r) => r[0].trim() !== '')) {
    block = block.map((r) => r.slice(1))
  }
  // Pasted into What with the type in front ("Material  Cement  bag ..."): the type goes in Type.
  if (start === 1 && block.every((r) => kindOf(r[0] ?? '') !== null && r.length > 1)) start = 0

  const at = (r: string[], f: PasteField) => {
    const i = PASTE_FIELDS.indexOf(f) - start
    return i >= 0 && i < r.length ? r[i] : undefined
  }
  // Headings copied with the lines: quantity and rate both words.
  block = block.filter((r) => {
    const q = at(r, 'coefficient'), rt = at(r, 'rate')
    return !(q !== undefined && rt !== undefined && q.trim() && rt.trim() && !isNum(q) && !isNum(rt))
  })
  if (!block.length) return null

  const next = items.map((i) => ({ ...i }))
  const kindHere = items[row]?.kind ?? 'MATERIAL'
  block.forEach((cells, k) => {
    const n = row + k
    if (n >= next.length) next.push(blank(kindHere))
    const it = next[n]
    const kind = at(cells, 'kind')
    if (kind !== undefined) it.kind = kindOf(kind) ?? it.kind
    const what = at(cells, 'description')
    if (what !== undefined) { it.description = what.trim(); it.item_code = '' }
    const uom = at(cells, 'uom')
    if (uom !== undefined) it.uom = uom.trim()
    const q = at(cells, 'coefficient')
    if (q !== undefined && isNum(q)) it.coefficient = num(q)!
    const rt = at(cells, 'rate')
    if (rt !== undefined && isNum(rt)) it.rate = num(rt)!
    const w = at(cells, 'wastage_percent')
    if (w !== undefined && isNum(w) && it.kind === 'MATERIAL') {
      const v = num(w)!
      const amount = it.coefficient * it.rate
      // The amount column of the copy, not a wastage figure.
      const isAmount = Math.abs(v - amount) <= Math.max(0.01, Math.abs(amount) * 0.005) && amount !== 0
      if (!isAmount && v >= 0 && v <= 100) it.wastage_percent = v
    }
    if (it.kind !== 'MATERIAL') it.wastage_percent = 0
  })
  return { items: next, lines: block.length }
}
