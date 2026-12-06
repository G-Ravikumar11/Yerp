import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui'

const line = (key: string, description: string, quantity: number, rate: number, over: Record<string, unknown> = {}) => ({
  key, kind: 'item', item_no: '', group_code: '', description, uom: 'Sqm', quantity, rate, amount: quantity * rate, item_code: key.toUpperCase(), remarks: '', material: '', rate_only: false, ro_quantity: 0, ...over,
})
const BOOK = {
  boq: { id: 7, number: 'BOQ-0003', project: 'ICONICA', revision: 'R0 - Tender', status: 'OPEN', items: 3, customer: '', title: '' },
  revisions: [], total: 7146705.8, editable: true,
  lines: [
    { key: 's1', kind: 'section', item_no: '', group_code: 'FW', description: 'FORM WORK', uom: '', quantity: 0, rate: 0, amount: 0, item_code: '', remarks: '', material: '', rate_only: false },
    line('fw-01', 'Foundations for all vertical elements', 2276, 550),
    line('fw-04', 'Retaining Wall', 0, 600, { rate_only: true, ro_quantity: 9824.843, amount: 0 }),
    line('fw-02', 'Grade slab', 412.8, 550),
  ],
}
const calls: { method: string; url: string; body?: unknown }[] = []
const PLAN = { fills: [{ key: 'fw-01', item_code: 'FW-01', description: 'Foundations for all vertical elements', uom: 'Sqm', rate: 550, quantity: 2276, amount: 1251800 }], unsure: [], value: 1251800, empty: 1 }
vi.mock('@/lib/session', async (orig) => ({ ...(await orig<typeof import('@/lib/session')>()), useSession: () => ({ can: () => true }) }))
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url === '/api/boqs/7' ? BOOK : url.includes('materials') ? { materials: [] }
    : url.startsWith('/api/boq-variations') ? { variations: [], summary: { raised: 0, awaiting_approval: 0, approved_value: 0, pending_value: 0 } } : {})),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'put', url, body }); return { ...BOOK, message: 'Saved.' } }),
  api: vi.fn(async (url: string, init: { body: FormData }) => { calls.push({ method: 'post', url, body: init.body.get('apply') }); return init.body.get('apply') ? { ...PLAN, message: '1 line given back its quantity.' } : PLAN }),
}))

import BoqPage from './BoqPage'

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TooltipProvider>
      <MemoryRouter initialEntries={['/projects/boq/7']}><Routes><Route path="/projects/boq/:id" element={<BoqPage />} /></Routes></MemoryRouter>
    </TooltipProvider></QueryClientProvider>,
  )
const row = (words: string) => screen.getByText(words).closest('[role="row"]') as HTMLElement
const puts = () => calls.filter((c) => c.method === 'put').map((c) => c.body as { lines: { description: string; quantity: number; rate_only: boolean }[]; drop_quantities: boolean })

beforeEach(() => { calls.length = 0 })

describe('R/o keeps the quantity', () => {
  it('shows the quantity a rate-only line kept, counted in no amount, and sends it back to be kept', async () => {
    const user = userEvent.setup()
    mount()
    const wall = await screen.findByText('Retaining Wall')
    expect(within(wall.closest('[role="row"]') as HTMLElement).getByText('9,824.843')).toBeTruthy()
    await user.click(within(row('Grade slab')).getByRole('checkbox', { name: 'R/o' }))
    await user.click(within(row('Grade slab')).getByRole('checkbox', { name: 'R/o' }))       // ticked and unticked: nothing lost
    await user.click(screen.getByRole('button', { name: /Save the BOQ/ }))
    const sent = puts()[0]
    expect(sent.drop_quantities).toBe(false)
    expect(sent.lines.find((l) => l.description === 'Retaining Wall')).toMatchObject({ rate_only: true, quantity: 9824.843 })
    expect(sent.lines.find((l) => l.description === 'Grade slab')).toMatchObject({ rate_only: false, quantity: 412.8 })
  })

  it('asks before a save that takes a quantity off, and saves only on yes', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(within(await screen.findByText('Foundations for all vertical elements').then((t) => t.closest('[role="row"]') as HTMLElement)).getByRole('checkbox', { name: 'R/o' }))
    await user.click(screen.getByRole('button', { name: /Save the BOQ/ }))
    const ask = await screen.findByRole('dialog')
    expect(ask.textContent).toMatch(/1 line loses its quantity/)
    expect(ask.textContent).toMatch(/Foundations for all vertical elements \(2,276 Sqm\)/)
    expect(ask.textContent).toMatch(/12,51,800/)
    expect(puts()).toEqual([])
    await user.click(within(ask).getByRole('button', { name: 'Save anyway' }))
    expect(puts()[0].drop_quantities).toBe(true)
  })
})

describe('Fill missing quantities', () => {
  it('shows what a sheet would put back, and fills only on the second press', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: /Fill missing quantities/ }))
    await user.upload(screen.getByLabelText('Sheet with the quantities'), new File(['x'], 'old.xlsx'))
    const table = await screen.findByRole('table', { name: 'Quantities to put back' })
    expect(within(table).getByText('FW-01')).toBeTruthy()
    expect(calls.map((c) => c.body)).toEqual([null])
    await user.click(screen.getByRole('button', { name: /Fill 1 line/ }))
    expect(calls.map((c) => c.body)).toEqual([null, '1'])
  })
})

describe('Find in the BOQ', () => {
  it('says how many lines match, marks them, and goes through them one by one', async () => {
    const user = userEvent.setup()
    mount()
    await screen.findByText('Grade slab')
    const box = screen.getByRole('textbox', { name: 'Find in the BOQ' })
    await user.type(box, 'fw-0')                                  // the item codes FW-01, FW-04, FW-02
    expect(screen.getByText('1 of 3')).toBeTruthy()
    expect(row('Foundations for all vertical elements').className).toMatch(/bg-warning-soft/)
    expect(row('FORM WORK').className).not.toMatch(/bg-warning-soft/)
    await user.click(screen.getByRole('button', { name: 'Next match' }))
    expect(screen.getByText('2 of 3')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Previous match' }))
    await user.click(screen.getByRole('button', { name: 'Previous match' }))
    expect(screen.getByText('3 of 3')).toBeTruthy()             // round from the first to the last
    await user.clear(box)
    await user.type(box, 'nothing like it')
    expect(screen.getByText('No line matches')).toBeTruthy()
  })
})
