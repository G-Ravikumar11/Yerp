import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const post = vi.fn(async (_url: string, body: unknown) => ({ code: 'SUP-0002', ...(body as object) }))
let held: string[] = []

vi.mock('@/lib/session', () => {
  const can = (perm: string) => perm.split('|').some((p) => held.includes(p))
  return { useSession: () => ({ can, masterOr: can, isOwner: false, user: { type: 'employee' } }) }
})
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async () => ({ unregistered: [], suppliers: [{ id: 1, code: 'SUP-0001', name: 'Sri Sai Steel', contact_person: '', phone: '', email: '', gstin: '', pan: '',
    address: '', state: '', bank_name: '', bank_account: '', bank_ifsc: '', payment_days: 30, supplies: 'Steel', msme_type: '', udyam_no: '', is_active: true }] })),
  post: (url: string, body: unknown) => post(url, body),
}))

import SuppliersPage from './SuppliersPage'

const mount = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><SuppliersPage /></MemoryRouter></QueryClientProvider>,
)

describe('Store > Suppliers', () => {
  beforeEach(() => { post.mockClear(); held = ['purchase.manage'] })

  it('creates a supplier from the store', async () => {
    const user = userEvent.setup()
    mount()
    expect((await screen.findAllByText('Sri Sai Steel')).length).toBeGreaterThan(0)
    await user.click(screen.getByRole('button', { name: 'New supplier' }))
    await user.type(screen.getByLabelText('Supplier *'), 'Balaji Cements')
    await user.click(screen.getByRole('button', { name: 'Save supplier' }))
    expect(post).toHaveBeenCalledWith('/api/suppliers', expect.objectContaining({ name: 'Balaji Cements' }))
  })

  it('offers the statement of account only to somebody who sees the money', async () => {
    const { unmount } = mount()
    await screen.findAllByText('Sri Sai Steel')
    expect(screen.queryByRole('button', { name: 'Statement' })).not.toBeInTheDocument()
    unmount()
    held = ['purchase.manage', 'bills.view_all']
    mount()
    expect((await screen.findAllByRole('button', { name: 'Statement' })).length).toBeGreaterThan(0)
  })
})
