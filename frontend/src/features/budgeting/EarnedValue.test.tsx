import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EarnedValue, EvHeading, EvLine } from '@/api/earnedValue'

const fig = { budget: 30558073.4, pv: 0, ev: 0, ac: 0, variance: 0, cpi: null, spi: null, planned_percent: 0, done_percent: 0 }
const head = (key: string, description: string, over: Partial<EvHeading> = {}): EvHeading => ({ ...fig, key, description, item_no: '', level: 0, path: [], lines: 1, overrun: false, over_by: 0, ...over })
const line: EvLine = { ...fig, key: 'l1', description: 'Shear wall M30', item_no: '', uom: 'cum', budgeted: true, path: ['rcc', 'shr'], progress_from: '', material: 0, subcontract: 0, overrun: false }
let data: EarnedValue
vi.mock('@/api/earnedValue', async (orig) => ({ ...(await orig<typeof import('@/api/earnedValue')>()), useEarnedValue: () => ({ data, isPending: false, isError: false }) }))

import { EarnedValueView } from './EarnedValue'

const total = { ...fig, budget: 34556372.6, pv: 1712053.68, ev: 1435479.6, planned_percent: 5, done_percent: 4.2, spi: 0.84, ac_on_lines: 0, eac: null, vac: null, lines_with_progress: 3, lines: 9, overruns: 0 }
const row = (name: RegExp) => screen.getByText(name).closest('tr') as HTMLElement

describe('Budgeting: against actual', () => {
  beforeEach(() => {
    data = {
      job: { id: 1, number: 'P', name: 'Club house' }, boq: null, as_of: '2027-01-02', lines: [line], not_against_a_line: { total: 0, kinds: [] }, total,
      headings: [head('pcc', 'PLAIN CEMENT CONCRETE', { budget: 3998299.2, pv: 1712053.68, ev: 1435479.6, planned_percent: 42.8, done_percent: 35.9, spi: 0.84 }), head('rcc', 'REINFORCED CEMENT CONCRETE'), head('shr', 'SHR-01', { level: 1, path: ['rcc'] })],
    }
  })

  it('says plainly that no cost is entered, and shows nothing as a dash rather than noughts', () => {
    render(<EarnedValueView job={1} />)
    expect(screen.getByRole('alert')).toHaveTextContent('₹14.35 L of work is done on the programme, but no cost has been entered')
    expect(screen.getByText('No cost entered yet')).toBeInTheDocument()
    expect(screen.getByText('16% behind the plan')).toBeInTheDocument()
    expect(screen.queryByText(/₹0/)).not.toBeInTheDocument()
    expect(within(row(/^PLAIN CEMENT/)).getByText('0.84')).toBeInTheDocument()
    expect(within(row(/^Whole project/)).getByText('₹3.46 Cr')).toBeInTheDocument()
  })

  it('keeps a part of the building folded under its kind of work', async () => {
    const user = userEvent.setup()
    render(<EarnedValueView job={1} />)
    expect(screen.queryByText('SHR-01')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'REINFORCED CEMENT CONCRETE' }))
    await user.click(screen.getByRole('button', { name: 'SHR-01' }))
    expect(screen.getByText('Shear wall M30')).toBeInTheDocument()
  })

  it('shows the cost on no BOQ line apart, by kind, and counts it in the whole', () => {
    data = { ...data, total: { ...total, ac: 2000000, cpi: 0.72, eac: 48000000, vac: -13443627 }, not_against_a_line: { total: 2000000, kinds: [{ key: 'supplier_bills', label: 'Supplier bills', amount: 1500000 }, { key: 'labour', label: 'Site labour and staff time', amount: 500000 }] } }
    render(<EarnedValueView job={1} />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(row(/^Cost not against a BOQ line/)).toHaveTextContent('Supplier bills ₹15.00 L · Site labour and staff time ₹5.00 L')
    expect(within(row(/^Whole project/)).getByText('0.72')).toBeInTheDocument()
    expect(screen.getByText('over budget by ₹1.34 Cr')).toBeInTheDocument()
  })

  it('opens only the main headings over budget from their card, each with what is under it', async () => {
    const user = userEvent.setup()
    data = { ...data, total: { ...total, ac: 900, overruns: 1 }, headings: data.headings.map((h) => (h.key === 'rcc' || h.key === 'shr' ? { ...h, overrun: true } : h)) }
    render(<EarnedValueView job={1} />)
    await user.click(screen.getByRole('button', { name: /^Headings over budget/ }))
    expect(screen.queryByText('PLAIN CEMENT CONCRETE')).not.toBeInTheDocument()
    expect(screen.queryByText('Whole project')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'REINFORCED CEMENT CONCRETE' }))
    expect(screen.getByText('SHR-01')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Show the whole project' }))
    expect(screen.getByText('PLAIN CEMENT CONCRETE')).toBeInTheDocument()
  })

  it('does not call a project cheap when hardly any cost is entered', () => {
    data = { ...data, total: { ...total, ac: 1000, cpi: 1435.48, eac: 24073, vac: 34532299 }, not_against_a_line: { total: 1000, kinds: [{ key: 'site_expenses', label: 'Site expenses', amount: 1000 }] } }
    render(<EarnedValueView job={1} />)
    expect(screen.getAllByText('10+').length).toBeGreaterThan(0)
    expect(screen.getAllByText('Most of the cost is not entered yet')).toHaveLength(2)
  })
})
