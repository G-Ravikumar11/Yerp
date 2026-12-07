import { parseDate, parseNumber, parseTSV } from '@/components/grid/values'
import { toast } from '@/stores/toast'

/**
 * Rows copied in Excel, pasted into any line of a form, spread the way Excel spreads them: the first copied cell goes in
 * the box pasted into, the next ones in the boxes to its right, each further copied row in the line below - and where the
 * form runs out of lines, its "Add ..." button is pressed for another.
 *
 * A form takes part by marking each of its lines `data-paste-row` (a table row, `<tr>`, takes part as it is). The boxes of a
 * line are its inputs and lists, left to right. A box that is not a plain input - an item picker, say - is marked
 * `data-paste-field` and is handed its cell in an `excelpaste` event (see onExcelPaste). The button that adds a line is
 * found by its words ("Add item", "Add line"...) or marked `data-paste-add`. `data-no-excel-paste` keeps a part out.
 *
 * A single cell is an ordinary paste. Spreadsheet grids (role="grid") and screens that handle a paste themselves are left
 * alone.
 */
export const PASTE_EVENT = 'excelpaste'
export interface ExcelPasteDetail {
  text: string
  /** Set by a box that needs time (a lookup) before the next box is filled. */
  wait?: Promise<unknown>
}

const ROW = '[data-paste-row], tr'
const ADD_WORDS = /^\s*\+?\s*add\s+(an?\s+|another\s+|one\s+more\s+)?(item|line|row|material|entry|activity|task|worker|person|employee|component|head|rate|tax|term|account|party|leg|stage)s?\b/i

const nativeSet = (el: HTMLInputElement | HTMLSelectElement, value: string) => {
  const proto = el instanceof HTMLSelectElement ? HTMLSelectElement.prototype : HTMLInputElement.prototype
  Object.getOwnPropertyDescriptor(proto, 'value')?.set?.call(el, value)
}
const tick = () => new Promise((ok) => setTimeout(ok, 0))
/** Shown on the screen: neither it nor anything round it hidden. */
const seen = (el: Element) => {
  for (let e: Element | null = el; e; e = e.parentElement) {
    if ((e as HTMLElement).hidden) return false
    const cs = getComputedStyle(e)
    if (cs.display === 'none' || cs.visibility === 'hidden') return false
  }
  return true
}

/** The boxes of one line, left to right: plain inputs and lists, and the custom boxes marked data-paste-field. */
export function boxesOf(row: Element): HTMLElement[] {
  const all = Array.from(row.querySelectorAll<HTMLElement>('input, select, [data-paste-field]'))
  return all.filter((el) => {
    if (el.closest('[data-no-excel-paste]') && !row.closest('[data-no-excel-paste]')) return false
    if (el.hasAttribute('data-paste-field')) return seen(el)
    if (el.parentElement?.closest('[data-paste-field]') && row.contains(el.parentElement.closest('[data-paste-field]'))) return false
    if (el instanceof HTMLInputElement) {
      if (['hidden', 'checkbox', 'radio', 'button', 'submit', 'reset', 'file', 'image', 'range', 'color'].includes(el.type)) return false
      if (el.readOnly) return false
    }
    if ((el as HTMLInputElement).disabled) return false
    return seen(el)
  })
}

function linesBeside(row: Element): Element[] {
  const parent = row.parentElement
  if (!parent) return [row]
  const marked = row.hasAttribute('data-paste-row')
  return Array.from(parent.children).filter((c) => (marked ? c.hasAttribute('data-paste-row') : c.tagName === row.tagName && c.tagName === 'TR'))
}

/** The button that adds a line to the list `row` stands in: marked, or found by its words near the list. */
function addButtonFor(row: Element): HTMLButtonElement | null {
  let at: Element | null = row.parentElement
  for (let up = 0; at && up < 5; up++, at = at.parentElement) {
    const marked = at.querySelector<HTMLButtonElement>('[data-paste-add]')
    if (marked && !marked.disabled) return marked
    const worded = Array.from(at.querySelectorAll<HTMLButtonElement>('button')).find((b) => !b.disabled && ADD_WORDS.test(b.textContent ?? '') && !b.closest(ROW))
    if (worded) return worded
    if (at.matches('form, [role="dialog"], main')) break
  }
  return null
}

/** One cell into one box. Says whether it went in. */
async function fill(box: HTMLElement, raw: string): Promise<boolean> {
  const text = raw.trim()
  if (box.hasAttribute('data-paste-field')) {
    const detail: ExcelPasteDetail = { text }
    box.dispatchEvent(new CustomEvent(PASTE_EVENT, { detail }))
    if (detail.wait) await detail.wait.catch(() => undefined)
    return true
  }
  if (box instanceof HTMLSelectElement) {
    if (!text) return true                                  // an empty cell leaves the choice as it is
    const w = text.toLowerCase()
    const opts = Array.from(box.options).filter((o) => !o.disabled)
    const hit = opts.find((o) => o.value.toLowerCase() === w || o.text.trim().toLowerCase() === w)
      ?? (w ? opts.find((o) => o.text.trim().toLowerCase().startsWith(w) || (o.value && w.startsWith(o.value.toLowerCase()) && o.value.length > 1)) : undefined)
    if (!hit) return false
    nativeSet(box, hit.value)
    box.dispatchEvent(new Event('change', { bubbles: true }))
    return true
  }
  if (box instanceof HTMLInputElement) {
    let value = text
    const numeric = box.type === 'number' || box.inputMode === 'decimal' || box.inputMode === 'numeric'
    if (numeric) {
      const n = parseNumber(text.replace(/%$/, ''))
      if (!n.ok) return false
      value = n.value === null ? '' : String(n.value)
    } else if (box.type === 'date') {
      const d = parseDate(text)
      if (!d.ok) return false
      value = d.value
    }
    nativeSet(box, value)
    box.dispatchEvent(new Event('input', { bubbles: true }))
    return true
  }
  return false
}

/** Spread a copied block from the box `start`. Returns how many lines took cells, and how many did not fit. */
export async function spread(start: HTMLElement, block: string[][]): Promise<{ lines: number; left: number; skipped: number }> {
  const first = start.closest(ROW)!
  const col0 = boxesOf(first).findIndex((b) => b === start || b.contains(start))
  let lines = 0
  let skipped = 0
  for (let k = 0; k < block.length; k++) {
    let rows = linesBeside(first)
    let at = rows.indexOf(first) + k
    if (at >= rows.length) {
      const add = addButtonFor(first)
      if (!add) return { lines, left: block.length - k, skipped }
      add.click()
      await tick()
      rows = linesBeside(first)
      at = rows.indexOf(first) + k
      if (at >= rows.length) return { lines, left: block.length - k, skipped }
    }
    const row = rows[at]
    for (let j = 0; j < block[k].length; j++) {
      // Asked again for every cell: a box can appear or change once the one before it is filled (an item brings its units).
      const box = boxesOf(row)[col0 + j]
      if (!box) break
      if (!(await fill(box, block[k][j]))) skipped++
      await tick()
    }
    lines++
  }
  return { lines, left: 0, skipped }
}

/** The paste listener for the whole app. */
export function onDocumentPaste(e: ClipboardEvent) {
  if (e.defaultPrevented) return
  const target = e.target as HTMLElement | null
  if (!target || !(target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target.closest('[data-paste-field]'))) return
  if (target.closest('[role="grid"], [data-no-excel-paste]')) return
  const row = target.closest(ROW)
  if (!row) return
  const text = e.clipboardData?.getData('text/plain') ?? ''
  if (!/[\t\n]/.test(text.replace(/\r?\n$/, ''))) return
  const block = parseTSV(text).filter((r) => r.some((c) => c.trim() !== ''))
  if (!block.length) return
  const box = (target.closest('[data-paste-field]') as HTMLElement | null) ?? target
  if (!boxesOf(row).includes(box)) return
  e.preventDefault()
  void spread(box, block).then(({ lines, left, skipped }) => {
    const said = `${lines} line${lines === 1 ? '' : 's'} pasted`
    if (left) toast.info(`${said}; ${left} more did not fit - this form has no room for more lines.`)
    else if (skipped) toast.brief(`${said}; ${skipped} cell${skipped === 1 ? '' : 's'} left as they were (not a number, a date or one of the choices).`)
    else toast.brief(said)
  })
}

let installed = false
/** Listen once, for the whole app. */
export function installExcelPaste() {
  if (installed || typeof document === 'undefined') return
  installed = true
  document.addEventListener('paste', onDocumentPaste)
}

/** For a custom box marked data-paste-field: take the cell pasted into it. Returns the clean-up. */
export function onExcelPaste(el: HTMLElement | null, take: (text: string) => Promise<unknown> | void) {
  if (!el) return () => {}
  const listen = (e: Event) => {
    const d = (e as CustomEvent<ExcelPasteDetail>).detail
    const r = take(d.text)
    if (r) d.wait = r
  }
  el.addEventListener(PASTE_EVENT, listen)
  return () => el.removeEventListener(PASTE_EVENT, listen)
}
