import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { onDocumentPaste, onExcelPaste } from './excelPaste'

beforeAll(() => document.addEventListener('paste', onDocumentPaste))
afterAll(() => document.removeEventListener('paste', onDocumentPaste))

interface Line { item: string; qty: string; unit: string; rate: string; date: string }
const blank = (): Line => ({ item: '', qty: '', unit: 'kg', rate: '', date: '' })

/** A stand-in for an item picker: takes a pasted code and shows it as chosen. */
function Picker({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const latest = useRef(onChange)
  useLayoutEffect(() => { latest.current = onChange })
  useEffect(() => onExcelPaste(box.current, async (t) => { await Promise.resolve(); latest.current(t.toUpperCase()) }), [])
  return <div ref={box} data-paste-field="item"><input aria-label="Item search" defaultValue="" /><span>{value || 'none'}</span></div>
}

/** A line form written the usual way: each change sets the line from the line as it was (a closure, not a function). */
function Form({ withTable }: { withTable?: boolean }) {
  const [lines, setLines] = useState<Line[]>([blank()])
  const set = (i: number, patch: Partial<Line>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)))
  const boxes = (l: Line, i: number) => (
    <>
      <Picker value={l.item} onChange={(v) => set(i, { item: v })} />
      <input aria-label={`Qty ${i}`} inputMode="decimal" value={l.qty} onChange={(e) => set(i, { qty: e.target.value })} />
      <select aria-label={`Unit ${i}`} value={l.unit} onChange={(e) => set(i, { unit: e.target.value })}>
        <option value="kg">Kilogram</option><option value="bag">Bag</option><option value="cum">Cubic metre</option>
      </select>
      <input aria-label={`Rate ${i}`} inputMode="decimal" value={l.rate} onChange={(e) => set(i, { rate: e.target.value })} />
      <input aria-label={`Date ${i}`} type="date" value={l.date} onChange={(e) => set(i, { date: e.target.value })} />
      <input aria-label={`Hidden ${i}`} hidden value="" readOnly />
    </>
  )
  return (
    <form>
      {withTable
        ? <table><tbody>{lines.map((l, i) => <tr key={i}><td>{boxes(l, i)}</td></tr>)}</tbody></table>
        : <div>{lines.map((l, i) => <div key={i} data-paste-row>{boxes(l, i)}</div>)}</div>}
      <button type="button" onClick={() => setLines((ls) => [...ls, blank()])}>+ Add item</button>
      <output data-testid="state">{JSON.stringify(lines)}</output>
    </form>
  )
}

const paste = (el: Element, text: string) => fireEvent.paste(el, { clipboardData: { getData: () => text } })
const state = () => JSON.parse(screen.getByTestId('state').textContent!) as Line[]

describe('pasting rows copied from Excel into a line form', () => {
  it('fills across and down, adds lines, reads numbers, units and dates, and hands the item to its picker', async () => {
    render(<Form />)
    paste(screen.getByLabelText('Item search'), 'rm-1\t1,250.5\tBag\t₹ 380\t05-12-2026\r\nrm-2\t40\tcum\t1800\t2026-12-06\r\n')
    await waitFor(() => expect(state()).toHaveLength(2))
    await waitFor(() => expect(state()[1].date).toBe('2026-12-06'))
    expect(state()).toEqual([
      { item: 'RM-1', qty: '1250.5', unit: 'bag', rate: '380', date: '2026-12-05' },
      { item: 'RM-2', qty: '40', unit: 'cum', rate: '1800', date: '2026-12-06' },
    ])
  })

  it('starts from the box pasted into, and leaves a cell that is not a number alone', async () => {
    render(<Form />)
    paste(screen.getByLabelText('Qty 0'), '12\tkg\tabout 300\n')
    await waitFor(() => expect(state()[0].qty).toBe('12'))
    expect(state()[0]).toMatchObject({ item: '', unit: 'kg', rate: '' })
  })

  it('works in table rows as they are', async () => {
    render(<Form withTable />)
    paste(screen.getByLabelText('Qty 0'), '5\n6\n7\n')
    await waitFor(() => expect(state().map((l) => l.qty)).toEqual(['5', '6', '7']))
  })

  it('leaves a single cell to the box', () => {
    render(<Form />)
    const ev = paste(screen.getByLabelText('Qty 0'), '42')
    expect(ev).toBe(true)
    expect(state()).toHaveLength(1)
  })
})
