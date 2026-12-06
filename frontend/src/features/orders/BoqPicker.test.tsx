import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it, vi } from 'vitest'
import type { AvailableLine } from '@/api/boq'
import { headingTotals, type LineRow } from './ScheduleTab'

const head = (key: string, description: string, level: number, path: string[], notes = ''): AvailableLine => ({ kind: 'section', key, group_code: '', description, level, path, notes })
const item = (key: string, description: string, path: string[], material: string, left: number, uom: string, suggested = 0, from: AvailableLine['rate_from'] = ''): AvailableLine => ({
  kind: 'item', key, group_code: '', description, path, material, uom, quantity: left, rate: 7800, given: 0, left, suggested_rate: suggested, rate_from: from,
})
const lines: AvailableLine[] = [
  head('pcc', 'PLAIN CEMENT CONCRETE', 0, [], 'Plain Cement Concrete corresponding to Mix (1:3:6)'),
  item('f', 'Footings', ['pcc'], '', 277, 'Cum.', 650, 'budget'),
  head('rcc', 'REINFORCED CEMENT CONCRETE', 0, [], 'Vibrated Reinforced Cement Concrete'),
  head('b02', 'Basement-02(Grade Slab Lvl)', 1, ['rcc']),
  item('t', 'Tower Columns(Found to Plinth)', ['rcc', 'b02'], 'M60', 61, 'Cum', 1000, 'budget'),
  item('p', 'Podium Columns(Found to Plinth)', ['rcc', 'b02'], 'M60', 4, 'Cum', 2000, 'budget'),
  item('m', 'Podium beams', ['rcc', 'b02'], 'M40', 10, 'Cum'),
]

const served = { lines }
const post = vi.fn(async (_url: string, _body: unknown) => ({ lines: [], headings: [], rows: [], warnings: [] }))
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url === '/api/boqs' ? { boqs: [{ id: 2, job_id: 8, number: 'BOQ-0001', revision: 'R0' }] } : { boq: {}, lines: served.lines })),
  post: (url: string, body: unknown) => post(url, body),
}))

import { BoqPicker } from './BoqPicker'

const client = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })
const picker = (qc: QueryClient, startMode: 'lines' | 'headings' = 'lines', open = true, current: { is_header: boolean; boq_key: string }[] = []) => (
  <QueryClientProvider client={qc}>
    <BoqPicker orderId={5} jobId={8} open={open} onOpenChange={() => {}} onAdd={() => {}} current={current} startMode={startMode} />
  </QueryClientProvider>
)
const mount = (startMode: 'lines' | 'headings' = 'lines') => render(picker(client(), startMode))

describe('Building a work order from the BOQ, as the sheet reads', () => {
  it('shows every heading - main and sub - with its text, each line with its grade, and fills the rate in', async () => {
    const user = userEvent.setup()
    mount()
    const table = await screen.findByRole('table', { name: 'Lines of the project BOQ' })
    expect(within(table).getByText('REINFORCED CEMENT CONCRETE')).toBeTruthy()          // the main heading is not lost under its sub-heading
    expect(within(table).getByText('Basement-02(Grade Slab Lvl)')).toBeTruthy()
    expect(within(table).getByText('Vibrated Reinforced Cement Concrete')).toBeTruthy()  // the heading's own text
    expect(within(table).getAllByText('M60')).toHaveLength(2)
    await user.click(screen.getByRole('checkbox', { name: 'Take Footings' }))
    expect((screen.getByRole('textbox', { name: 'Contractor rate of Footings' }) as HTMLInputElement).value).toBe('650')
    expect(screen.getByText('from the budget')).toBeTruthy()
    // A heading ticks everything under it.
    await user.click(screen.getByRole('checkbox', { name: 'Take everything under REINFORCED CEMENT CONCRETE' }))
    expect((screen.getByRole('checkbox', { name: 'Take Podium beams' }) as HTMLInputElement).checked).toBe(true)
  })

  it('adds up under a heading with the grades apart, and sends the heading it stands for', async () => {
    const user = userEvent.setup()
    mount('headings')
    await screen.findByRole('table', { name: 'Headings of the project BOQ' })
    expect(screen.getByRole('checkbox', { name: 'Take REINFORCED CEMENT CONCRETE - M60' })).toBeTruthy()
    expect(screen.getByRole('checkbox', { name: 'Take REINFORCED CEMENT CONCRETE - M40' })).toBeTruthy()
    await user.selectOptions(screen.getByRole('combobox', { name: 'Add up under' }), '1')               // down to the sub-headings
    await user.click(screen.getByRole('checkbox', { name: 'Take Basement-02(Grade Slab Lvl) - M60' }))
    // 61 at 1000 and 4 at 2000: weighted by quantity
    expect((screen.getByRole('textbox', { name: 'Contractor rate of Basement-02(Grade Slab Lvl) - M60' }) as HTMLInputElement).value).toBe('1061.5385')      // kept to four decimals, so 65 x the rate comes back to 69,000.00
    await user.click(screen.getByRole('button', { name: /Add 1 line to the work order/ }))
    const body = post.mock.calls.at(-1)![1] as { groups: { heading_key: string; description: string; parts: { key: string }[] }[]; current: unknown[] }
    expect(body.groups[0].heading_key).toBe('b02')
    expect(body.groups[0].parts.map((p) => p.key)).toEqual(['t', 'p'])
    expect(body.current).toEqual([])
  })
})

describe('Only what is ticked comes down', () => {
  const bring = (name: string) => screen.queryByRole('checkbox', { name: `Bring the heading ${name}` }) as HTMLInputElement | null
  it('shows the headings that come with the lines, and leaves out one that is unticked', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('checkbox', { name: 'Take Tower Columns(Found to Plinth)' }))
    expect(bring('REINFORCED CEMENT CONCRETE')!.checked).toBe(true)
    expect(bring('Basement-02(Grade Slab Lvl)')!.checked).toBe(true)
    expect(bring('PLAIN CEMENT CONCRETE')).toBeNull()                                     // nothing under it is ticked
    await user.click(bring('REINFORCED CEMENT CONCRETE')!)
    await user.click(screen.getByRole('button', { name: /Add 1 line to the work order/ }))
    const body = post.mock.calls.at(-1)![1] as { lines: { key: string }[]; leave_out?: string[] }
    expect(body.lines.map((l) => l.key)).toEqual(['t'])
    expect(body.leave_out).toEqual(['rcc'])
  })
  it('does not ask again about a heading that is already on the schedule', async () => {
    const user = userEvent.setup()
    render(picker(client(), 'lines', true, [{ is_header: true, boq_key: 'rcc' }]))
    await user.click(await screen.findByRole('checkbox', { name: 'Take Tower Columns(Found to Plinth)' }))
    expect(bring('REINFORCED CEMENT CONCRETE')).toBeNull()
    expect(bring('Basement-02(Grade Slab Lvl)')).toBeTruthy()
  })
  it('has nothing ticked when it is opened again after being cancelled', async () => {
    const user = userEvent.setup()
    const qc = client()
    const { rerender } = render(picker(qc))
    await user.click(await screen.findByRole('checkbox', { name: 'Take Footings' }))
    rerender(picker(qc, 'lines', false))
    rerender(picker(qc, 'lines', true))
    expect(((await screen.findByRole('checkbox', { name: 'Take Footings' })) as HTMLInputElement).checked).toBe(false)
    expect((screen.getByRole('button', { name: /to the work order/ }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('A heading shows what the lines under it add up to', () => {
  const row = (over: Partial<LineRow>): LineRow => ({
    activity_no: '', item_code: '', item_description: 'x', technical_spec: '', uom: 'cum', quantity: null, unit_rate: null, tolerance_percent: null,
    budget_id: '', is_header: false, boq_key: '', boq_parts: [], material: '', heading_level: 0, ...over,
  })
  it('down to the next heading as high as it', () => {
    const rows = [
      row({ is_header: true, heading_level: 1 }),
      row({ is_header: true, heading_level: 2 }),
      row({ quantity: 10, unit_rate: 100 }),
      row({ is_header: true, heading_level: 2 }),
      row({ quantity: 2, unit_rate: 50 }),
      row({ is_header: true, heading_level: 1 }),
      row({ quantity: 1, unit_rate: 7 }),
    ]
    expect(headingTotals(rows)).toEqual([1100, 1000, null, 100, null, 7, null])
  })
  it('and down to a BOQ line that stands beside it, its own heading left out', () => {
    const rows = [
      row({ is_header: true, heading_level: 1, activity_no: '2' }),
      row({ quantity: 10, unit_rate: 100, activity_no: '2.1', boq_key: 'a' }),
      row({ quantity: 1, unit_rate: 5, activity_no: '2' }),                                // typed in by hand: whatever its number, it is under the heading
      row({ quantity: 3, unit_rate: 600, activity_no: '3', boq_key: 'c' }),
    ]
    expect(headingTotals(rows)).toEqual([1005, null, null, null])
  })
})

describe('The budget is shown in rupees', () => {
  // Basement 02: 1,048.718 Sqm in the BOQ, budgeted at 280 a Sqm, so 2,93,641.04 for contractors in all.
  const b02: AvailableLine = {
    kind: 'item', key: 'b02', group_code: '', description: 'Basement 02', path: [], material: '', uom: 'Sqm', quantity: 1048.718, rate: 690,
    budget_rate: 280, budgeted: true, budget_value: 293641.04, given_value: 0, qty_known: true, given: 0, left: 1048.718, suggested_rate: 280, rate_from: 'budget',
  }
  it("counts this order's own lines in any unit, shows what is left, and stops a line past it", async () => {
    served.lines = [b02]
    const user = userEvent.setup()
    // Already on this order: Basement 02 in running metres, 100 at 616.22 = 61,622.
    const current = [{ is_header: false, boq_key: 'b02', boq_parts: [], uom: 'Rmt', quantity: 100, unit_rate: 616.22 }]
    render(
      <QueryClientProvider client={client()}>
        <BoqPicker orderId={27} jobId={8} open onOpenChange={() => {}} onAdd={() => {}} current={current} />
      </QueryClientProvider>,
    )
    const table = await screen.findByRole('table', { name: 'Lines of the project BOQ' })
    const row = within(table).getByRole('checkbox', { name: 'Take Basement 02' }).closest('tr')!
    expect(within(row).getByText('₹2,93,641.04')).toBeTruthy()           // the budget in all, not 280 a unit
    expect(within(row).getByText('₹61,622.00')).toBeTruthy()             // given: this order's line in Rmt
    expect(within(row).getByText('₹2,32,019.04')).toBeTruthy()           // left
    await user.click(within(row).getByRole('checkbox', { name: 'Take Basement 02' }))
    // What is left buys 828.639 Sqm at the budget rate.
    expect((screen.getByRole('textbox', { name: 'Quantity of Basement 02' }) as HTMLInputElement).value).toBe('828.639')
    expect(screen.getByRole('button', { name: /Add 1 line/ }).hasAttribute('disabled')).toBe(false)
    const rate = screen.getByRole('textbox', { name: 'Contractor rate of Basement 02' })
    await user.clear(rate)
    await user.type(rate, '300')
    expect(screen.getByText(/past the budget left/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /Add 1 line/ }).hasAttribute('disabled')).toBe(true)
    served.lines = lines
  })

  it('lets the unit be chosen per line, says when it differs from the BOQ unit, and sends it', async () => {
    served.lines = [b02]
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={client()}>
        <BoqPicker orderId={27} jobId={8} open onOpenChange={() => {}} onAdd={() => {}} current={[]} />
      </QueryClientProvider>,
    )
    await user.click(await screen.findByRole('checkbox', { name: 'Take Basement 02' }))
    const unit = screen.getByRole('combobox', { name: 'Unit of Basement 02' }) as HTMLSelectElement
    expect(unit.value).toBe('Sqm')                                // the BOQ's to start with
    expect(screen.queryByText(/weighed in money/)).toBeNull()
    // Every unit is offered, not only the one in the box; the BOQ's once, marked.
    const offered = [...unit.options].map((o) => o.text)
    expect(offered[0]).toBe('Sqm (BOQ)')
    expect(offered).toEqual(expect.arrayContaining(['cum', 'rmt', 'rft', 'nos', 'kg', 'LS', 'Other unit...']))
    expect(offered.filter((t) => t.toLowerCase().startsWith('sqm'))).toHaveLength(1)
    await user.selectOptions(unit, 'rmt')
    expect(screen.getByText('BOQ in Sqm - weighed in money')).toBeTruthy()
    // A unit not in the list is typed.
    await user.selectOptions(unit, 'Other unit...')
    const typed = screen.getByRole('textbox', { name: 'Unit of Basement 02' })
    await user.type(typed, 'Rmt')
    const qty = screen.getByRole('textbox', { name: 'Quantity of Basement 02' })
    await user.clear(qty)
    await user.type(qty, '400')
    await user.click(screen.getByRole('button', { name: /Add 1 line/ }))
    const body = post.mock.calls.at(-1)![1] as { lines: { key: string; quantity: number; rate: number; uom: string }[] }
    expect(body.lines).toEqual([{ key: 'b02', quantity: 400, rate: 280, uom: 'Rmt' }])
    served.lines = lines
  })
})
