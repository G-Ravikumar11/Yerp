import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Budget, BudgetApprovalState } from '@/api/budgeting'

const draft: BudgetApprovalState = {
  id: 5, status: 'DRAFT', locked: false, lines: 35, of_lines: 188, waiting_on: '', mine: false, can_send_back: false, can_send: true, route: [],
  goes_to: [{ post: 'HO Coordinator', name: 'Asha Rao' }, { post: 'Master', name: 'Ravikumar (Master)' }, { post: 'MD', name: 'Kiran Y' }], changed_outside: false,
  sent_by: '', sent_at: '', sent_note: '', sent_back_by: '', sent_back_at: '', sent_back_reason: '', approved_by: '', approved_at: '', approved_cost: 0, approved_lines: 0, changed_by: '', changed_at: '',
}
const waiting: BudgetApprovalState = {
  ...draft, status: 'SUBMITTED', locked: true, can_send: false, goes_to: [], waiting_on: 'Asha Rao', sent_by: 'Suresh', sent_at: '2026-12-31 10:15:00',
  route: [{ post: 'HO Coordinator', name: 'Asha Rao', status: 'waiting', notes: '', decided_at: '' }, { post: 'Master', name: 'Ravikumar (Master)', status: 'pending', notes: '', decided_at: '' }],
}
const row = {
  key: 'a', under: '', item_no: '1', group_code: '', description: 'PCC M10', uom: 'cum', quantity: 10, rate: 1000, revenue: 10000, rate_only: false, item_code: '', budgeted: false, items: [],
  unit_material: 0, unit_labour: 0, unit_other: 0, unit_cost: 0, material: 0, labour: 0, other: 0, direct: 0, overheads: 0, contingency: 0, cost: 0, profit: null, margin: null,
}
let approval: BudgetApprovalState
const budget = () => ({
  job: { id: 8, number: 'P-8', name: 'Tower' }, boq: { id: 2, number: 'BOQ-2', revision: 0 }, overhead_percent: 0, contingency_percent: 0, note: '', updated_by_name: '', saved_by: 'Suresh', saved_at: '2026-12-30 17:40:00',
  rows: [row], headings: [], sections: [], approval,
  total: { boq_value: 140600000, budgeted_value: 0, unbudgeted_value: 101000000, material: 0, labour: 0, other: 0, direct: 0, overheads: 0, contingency: 0, cost: 29900000, profit: 0, margin: null, lines: 188, lines_budgeted: 35, losing: 0, projected_profit: null },
}) as unknown as Budget
const calls: [string, string, unknown][] = []
let rights: string[]

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()), get: vi.fn(async () => budget()),
  post: vi.fn(async (path: string, body: unknown) => { calls.push(['POST', path, body]); return { message: 'Done' } }),
  put: vi.fn(async (path: string, body: unknown) => { calls.push(['PUT', path, body]); return budget() }),
}))
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: (p: string) => rights.includes(p), masterOr: () => true }) }))
vi.mock('@/components/data/ProjectPicker', () => ({ ProjectPicker: () => <div>project picker</div> }))

import BudgetingPage from './BudgetingPage'

const mount = async () => {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/projects/budgeting?job=8']}><BudgetingPage /></MemoryRouter>
    </QueryClientProvider>,
  )
  return within(await screen.findByRole('region', { name: 'Budget approval' }, { timeout: 5000 }))
}

describe('Budgeting: saving, sending and approving the whole budget', () => {
  beforeEach(() => { approval = draft; calls.length = 0; rights = ['budget.edit', 'boq.prices'] })

  it('saves a draft with what is typed above the lines, and sends nothing', async () => {
    const user = userEvent.setup()
    const card = await mount()
    expect(card.getByText(/Not sent for approval yet/)).toBeInTheDocument()
    expect(card.getByText(/Last saved by Suresh on 30 Dec 2026, 17:40/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Assumptions'), 'December rates')
    await user.click(card.getByRole('button', { name: 'Save draft' }))
    await waitFor(() => expect(calls).toEqual([['PUT', '/api/jobs/8/budget', { overhead_percent: 0, contingency_percent: 0, note: 'December rates' }]]))
  })

  it('says how many lines are left and who it goes to before it is sent, once, for the whole project', async () => {
    const user = userEvent.setup()
    const card = await mount()
    await user.type(screen.getByLabelText('Assumptions'), 'x')
    await user.click(card.getByRole('button', { name: 'Send for approval' }))
    const ask = within(await screen.findByRole('dialog'))
    expect(ask.getByRole('alert')).toHaveTextContent('153 lines are not budgeted yet (₹10.10 Cr of the BOQ)')
    expect(ask.getByText('It goes to Asha Rao (HO Coordinator), then the Master, then Kiran Y (MD).')).toBeInTheDocument()
    expect(calls).toHaveLength(0)
    await user.click(ask.getByRole('button', { name: 'Send for approval' }))
    // What was typed and not saved goes along.
    await waitFor(() => expect(calls.map((c) => c.slice(0, 2))).toEqual([['PUT', '/api/jobs/8/budget'], ['POST', '/api/jobs/8/budget/send']]))
  })

  it('locks everything while it waits, and shows with whom', async () => {
    approval = waiting
    const user = userEvent.setup()
    const card = await mount()
    expect(card.getByText(/Now with/)).toHaveTextContent('Now with Asha Rao. Sent by Suresh on 31 Dec 2026, 10:15')
    for (const name of ['Save draft', 'Send for approval', 'Approve', 'Send back']) expect(card.queryByRole('button', { name })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Assumptions')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Upload Excel' })).toBeDisabled()
    await user.click(screen.getByText('PCC M10'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('lets whoever has the turn approve, or send back with a reason', async () => {
    approval = { ...waiting, mine: true, can_send_back: true }
    rights = []
    const user = userEvent.setup()
    const card = await mount()
    await user.click(card.getByRole('button', { name: 'Send back' }))
    const ask = within(await screen.findByRole('dialog'))
    await user.click(ask.getByRole('button', { name: 'Send back' }))
    expect(calls).toHaveLength(0)                                                   // a reason first
    await user.type(ask.getByRole('textbox'), 'Labour is too low')
    await user.click(ask.getByRole('button', { name: 'Send back' }))
    await waitFor(() => expect(calls).toEqual([['POST', '/api/approvals/decide', { kind: 'project_budget', id: 5, decision: 'reject', note: 'Labour is too low', override: false }]]))
  })

  it('shows why it came back, and offers to send it again', async () => {
    approval = { ...draft, status: 'SENT_BACK', sent_back_by: 'Asha Rao', sent_back_at: '2026-12-31 11:00:00', sent_back_reason: 'Labour is too low' }
    const card = await mount()
    expect(card.getByText(/Labour is too low/)).toHaveTextContent('Asha Rao sent it back on 31 Dec 2026, 11:00: Labour is too low')
    expect(card.getByRole('button', { name: 'Send again' })).toBeInTheDocument()
  })

  it('has nothing to save or send once approved', async () => {
    approval = { ...draft, status: 'APPROVED', can_send: false, approved_by: 'Kiran Y', approved_at: '2026-12-31 12:00:00' }
    const card = await mount()
    expect(card.getByText(/Approved by Kiran Y on 31 Dec 2026, 12:00/)).toBeInTheDocument()
    expect(card.queryAllByRole('button')).toHaveLength(0)
  })
})
