import { useState } from 'react'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui'
import type { Order } from '@/api/orders'
import { numberAfter, renumber, ScheduleTab, type LineRow } from './ScheduleTab'

const row = (activity_no: string, item_description: string, over: Partial<LineRow> = {}): LineRow => ({
  activity_no, item_code: '', item_description, technical_spec: '', uom: 'sft', quantity: 10, unit_rate: 5, tolerance_percent: null, budget_id: '',
  is_header: false, boq_key: 'k-' + item_description, boq_parts: [], material: '', heading_level: 0, ...over,
})
const head = (activity_no: string, item_description: string, heading_level: number) =>
  row(activity_no, item_description, { is_header: true, heading_level, quantity: null, unit_rate: null, uom: '' })

// The order in the photo of 2 Dec 2026, before WING - B4 was taken out.
const ICONICA = [
  head('1', 'Description', 1), head('1.1', 'Super Structure', 2),
  head('1.1.1', 'WING - B4', 3), row('1.1.1.1', 'B4 28th Floor'), row('1.1.1.2', 'B4 29th Floor'),
  head('1.1.2', 'WING - B5', 3), row('1.1.2.1', 'B5 28th Floor'), row('1.1.2.2', 'B5 29th Floor'),
  row('2', 'Skilled - CARPENTER'), row('3', 'UNSkilled - CARPENTER'),
]
const numbers = (rows: LineRow[]) => rows.map((r) => `${r.activity_no} ${r.item_description}`)
const without = (rows: LineRow[], ...names: string[]) => rows.filter((r) => !names.includes(r.item_description))

describe('numbered again after a delete', () => {
  it('a heading out: what was under it moves up into its place, and nothing after it is out of step', () => {
    expect(numbers(renumber(without(ICONICA, 'WING - B4')))).toEqual([
      '1 Description', '1.1 Super Structure', '1.1.1 B4 28th Floor', '1.1.2 B4 29th Floor', '1.1.3 WING - B5', '1.1.3.1 B5 28th Floor', '1.1.3.2 B5 29th Floor',
      '2 Skilled - CARPENTER', '3 UNSkilled - CARPENTER'])
  })
  it('a line out: the lines after it close up under their own heading', () => {
    expect(numbers(renumber(without(ICONICA, 'B4 28th Floor')))).toEqual([
      '1 Description', '1.1 Super Structure', '1.1.1 WING - B4', '1.1.1.1 B4 29th Floor', '1.1.2 WING - B5', '1.1.2.1 B5 28th Floor', '1.1.2.2 B5 29th Floor',
      '2 Skilled - CARPENTER', '3 UNSkilled - CARPENTER'])
  })
  it('a main heading out: its sub-headings take its level, so what each adds up to stays right', () => {
    const got = renumber(without(ICONICA, 'Description'))
    expect(numbers(got).slice(0, 3)).toEqual(['1 Super Structure', '1.1 WING - B4', '1.1.1 B4 28th Floor'])
    expect(got.filter((r) => r.is_header).map((r) => r.heading_level)).toEqual([1, 2, 2])
  })
  it('lines standing beside the headings stay beside them, and the first line out closes up the rest', () => {
    expect(numbers(renumber(without(ICONICA, 'Skilled - CARPENTER'))).slice(-1)).toEqual(['2 UNSkilled - CARPENTER'])
  })
  it('a line typed with no number, or a number that is not one, goes under the heading over it', () => {
    expect(numbers(renumber([head('1', 'H', 1), row('', 'typed'), row('A-1', 'odd'), row('9.9.9.9', 'stale')]))).toEqual(['1 H', '1.1 typed', '1.2 odd', '1.3 stale'])
  })
  it('leaves an empty row alone and every other field as it was', () => {
    const blank = row('', '', { boq_key: '' })
    const got = renumber([head('4', 'H', 1), blank, row('7.3', 'x', { quantity: 12, unit_rate: 40, item_code: 'C1' })])
    expect(got[1]).toBe(blank)
    expect(got[2]).toMatchObject({ activity_no: '1.1', quantity: 12, unit_rate: 40, item_code: 'C1', boq_key: 'k-x' })
  })
})

describe('a new line gets its number', () => {
  const typed = (rows: LineRow[]) => numberAfter(rows, { kind: 'edit' })
  it('when it is given words and has no number, and the lines after it move on one', () => {
    const rows = [...ICONICA.slice(0, 4), row('', 'B4 28th Floor - part A'), ...ICONICA.slice(4)]
    expect(numbers(typed(rows)).slice(3, 7)).toEqual(['1.1.1.1 B4 28th Floor', '1.1.1.2 B4 28th Floor - part A', '1.1.1.3 B4 29th Floor', '1.1.2 WING - B5'])
  })
  it('not while it is still empty, nor when a number is typed by hand', () => {
    const empty = [...ICONICA.slice(0, 4), row('', '', { boq_key: '' }), ...ICONICA.slice(4)]
    expect(typed(empty)).toBe(empty)
    const own = ICONICA.map((r) => (r.item_description === 'Skilled - CARPENTER' ? { ...r, activity_no: '7' } : r))
    expect(typed(own)).toBe(own)
  })
})

const ORDER = { id: 5, job_id: 8, on_boq: true, budgets: [], status: 'DRAFT' } as unknown as Order

function Screen({ disabled = false, status = 'DRAFT' }: { disabled?: boolean; status?: string }) {
  const [rows, setRows] = useState(ICONICA)
  return (
    <QueryClientProvider client={new QueryClient()}><TooltipProvider><MemoryRouter>
      <ScheduleTab order={{ ...ORDER, status } as Order} rows={rows} onRows={setRows} disabled={disabled} vocab={undefined} onCostCentre={() => {}} dirty onCharged={() => {}} />
      <output aria-label="numbers">{rows.map((r) => r.activity_no).join(' ')}</output>
    </MemoryRouter></TooltipProvider></QueryClientProvider>
  )
}

describe('the schedule tab', () => {
  it('numbers itself again when a row is deleted, and one Ctrl+Z puts back the row and the numbers it had', async () => {
    const user = userEvent.setup()
    render(<Screen />)
    const out = screen.getByRole('status', { name: 'numbers' })
    const before = out.textContent
    await user.click(within(screen.getByRole('grid')).getByRole('button', { name: 'Delete row 3' }))
    expect(out.textContent).toBe('1 1.1 1.1.1 1.1.2 1.1.3 1.1.3.1 1.1.3.2 2 3')
    await user.keyboard('{Control>}z{/Control}')
    expect(out.textContent).toBe(before)
  })
  it('puts a sub-item under a line, numbers it when its words are typed, and says how in the (i)', async () => {
    const user = userEvent.setup()
    render(<Screen />)
    const out = screen.getByRole('status', { name: 'numbers' })
    await user.click(within(screen.getByRole('grid')).getByRole('button', { name: 'Add a row under row 4' }))
    expect(out.textContent).toBe('1 1.1 1.1.1 1.1.1.1  1.1.1.2 1.1.2 1.1.2.1 1.1.2.2 2 3')
    await user.keyboard('Part A{Enter}')
    expect(out.textContent).toBe('1 1.1 1.1.1 1.1.1.1 1.1.1.2 1.1.1.3 1.1.2 1.1.2.1 1.1.2.2 2 3')
    await user.click(screen.getByRole('button', { name: 'About Adding and removing lines' }))
    expect(screen.getByRole('note').textContent).toMatch(/Ctrl\+Enter/)
  })
  it('on an approved order says the lines are locked and how to add one: Amend', () => {
    render(<Screen disabled status="APPROVED" />)
    expect(screen.getByRole('note').textContent).toMatch(/press Amend/)
    expect(screen.queryByRole('button', { name: /Add a row under/ })).toBeNull()
  })
  it('does the same when rows are taken out from the keyboard (Ctrl+-)', async () => {
    const user = userEvent.setup()
    render(<Screen />)
    const out = screen.getByRole('status', { name: 'numbers' })
    await user.click(within(screen.getByRole('grid')).getAllByRole('rowheader')[2])
    await user.keyboard('{Control>}-{/Control}')
    expect(out.textContent).toBe('1 1.1 1.1.1 1.1.2 1.1.3 1.1.3.1 1.1.3.2 2 3')
  })
})
