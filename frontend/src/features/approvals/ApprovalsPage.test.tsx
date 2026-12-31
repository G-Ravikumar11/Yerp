import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const item = (id: number, number: string, mine: boolean) => ({
  key: `contractor:${id}`, kind: 'contractor', kind_label: 'Sub contractor registration', id, number, amount: 0, party: number, project: '', raised_by: 'HO QS', since: '',
  what: '', view: 'vendors-view', pdf: '', approve_label: 'Approve', reject_label: 'Send back', note_to_approve: false, mine, waiting_on: mine ? '' : 'Project Manager', warnings: [],
})
let inbox: { items: ReturnType<typeof item>[]; mine: number; count: number; owner: boolean }
vi.mock('@/lib/api', async (orig) => ({ ...(await orig<typeof import('@/lib/api')>()), get: vi.fn(async () => inbox) }))

import ApprovalsPage from './ApprovalsPage'
import ApprovalsCards from '@/app-mobile/ApprovalsCards'

const mount = (Page: () => React.ReactNode) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><Page /></MemoryRouter></QueryClientProvider>,
)

describe.each([['the website', ApprovalsPage], ['the phone', ApprovalsCards]])('Approvals on %s', (_name, Page) => {
  beforeEach(() => { inbox = { items: [item(1, 'IV0001', true), item(2, 'IV0002', false)], mine: 1, count: 2, owner: true } })

  it('opens the Master on what is theirs, with the rest one tick away', async () => {
    const user = userEvent.setup()
    mount(Page)
    expect(await screen.findAllByText('IV0001')).not.toHaveLength(0)
    expect(screen.queryAllByText('IV0002')).toHaveLength(0)
    await user.click(screen.getByRole('checkbox', { name: /Show the 1 with the team too/ }))
    expect(screen.queryAllByText('IV0002')).not.toHaveLength(0)
    expect(screen.getByText('With Project Manager')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Approve' })).toHaveLength(2)      // the Master may step in
  })

  it("lets the Master send a project's budget back early, but not approve it before their turn", async () => {
    const user = userEvent.setup()
    inbox = { items: [{ ...item(3, 'P-8', false), kind: 'project_budget', in_turn: true } as ReturnType<typeof item>], mine: 0, count: 1, owner: true }
    mount(Page)
    await user.click(await screen.findByRole('checkbox', { name: /with the team too/ }))
    expect(screen.getByRole('button', { name: 'Send back' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })

  it('offers a colleague no button on what is waiting for somebody else', async () => {
    const user = userEvent.setup()
    inbox = { items: [item(2, 'IV0002', false)], mine: 0, count: 1, owner: false }
    mount(Page)
    expect(await screen.findByText('Nothing is waiting on you')).toBeInTheDocument()
    await user.click(screen.getByRole('checkbox', { name: /with the team too/ }))
    expect(screen.queryAllByText('IV0002')).not.toHaveLength(0)
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
  })
})
