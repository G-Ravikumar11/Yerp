import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const put = vi.fn(async (_url: string, body: unknown) => ({ order: { ...baseOrder(), ...(body as object) }, message: 'Saved.' }))

function baseOrder(overrides: Record<string, unknown> = {}) {
  return {
    id: 45,
    wo_number: 'WO/2026-27/GEN/002',
    status: 'DRAFT',
    amendment_no: 0,
    supersedes_id: null,
    business_unit_id: 1,
    business_unit: 'Yalavarti Infra Projects',
    contractor_id: 1,
    contractor: 'Sanjay kumar',
    vendor_code: 'IV0235',
    job_id: null,
    project: '',
    work_type: '',
    department: 'General',
    subject: '',
    scope_of_work: '',
    commencement_date: '',
    completion_date: '',
    duration_months: 0,
    defect_liability_months: 0,
    bank_guarantee_applicable: false,
    bank_guarantee_amount: 0,
    bank_guarantee_validity: '',
    bank_guarantee_number: '',
    bank_guarantee_bank: '',
    bank_guarantee_returned_at: '',
    bank_guarantee_state: '',
    ld_percent_per_week: 0,
    ld_cap_percent: 0,
    actual_completion_date: '',
    closed_at: '',
    closed_by_name: '',
    close_reason: '',
    gross_amount: 0,
    gst_rate: 18,
    gst_amount: 0,
    tds_rate: 1,
    tds_amount: 0,
    net_order_value: 0,
    retention_percent: 0,
    mobilization_advance_percent: 0,
    mobilization_advance_amount: 0,
    advance_recovery_percent: 0,
    labour_cess_percent: 0,
    labour_cess_amount: 0,
    billing_cycle: '',
    payment_days: 0,
    copied_from_id: null,
    rejection_reason: '',
    approved_at: '',
    executed_at: '',
    created_at: '2026-12-17',
    editable: true,
    actions: ['SUBMIT'],
    provisional: false,
    item_count: 0,
    items: [],
    terms: [],
    history: [],
    ...overrides,
  }
}

let currentOrder = baseOrder()

vi.mock('@/lib/session', () => ({
  useSession: () => ({
    can: () => true,
    isOwner: true,
    user: { employeeId: null },
    masterOr: () => true,
  }),
}))

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => {
    if (url.startsWith('/api/wo/orders/45/budget-check')) return { applies: false, can_send: true, missing: [], over_value: [] }
    if (url.startsWith('/api/wo/orders/45')) return { order: currentOrder }
    if (url === '/api/wo/vocabulary') return { departments: [], uoms: [], clause_categories: [], jobs: [], work_types: [], gst_rates: [18], tds_options: [], may_administer: true }
    if (url === '/api/wo/business-units') return { business_units: [{ id: 1, name: 'Yalavarti Infra Projects', code: 'YIP', gstin: '' }] }
    if (url === '/api/wo/contractors') return { contractors: [], summary: {} }
    return {}
  }),
  put: (url: string, body: unknown) => put(url, body),
}))

import OrderPage from './OrderPage'

function mount() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/subcontractors/work-orders/45']}>
        <Routes>
          <Route path="/subcontractors/work-orders/:id" element={<OrderPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('OrderPage manual work order number editing', () => {
  beforeEach(() => {
    put.mockClear()
    currentOrder = baseOrder()
  })

  it('lets a draft work order number/name be edited and saved', async () => {
    const user = userEvent.setup()
    mount()

    expect(await screen.findByRole('heading', { name: 'WO/2026-27/GEN/002' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Edit work order number' }))

    const input = screen.getByLabelText('Work order number')
    await user.clear(input)
    await user.type(input, 'Shuttering Tower C - WO-02')
    await user.click(screen.getByRole('button', { name: 'Done' }))

    expect(screen.getByRole('heading', { name: 'Shuttering Tower C - WO-02' })).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(put).toHaveBeenCalledWith(
      '/api/wo/orders/45',
      expect.objectContaining({ wo_number: 'Shuttering Tower C - WO-02' }),
    )
  })

  it('hides the edit button when the order is not editable', async () => {
    currentOrder = baseOrder({ status: 'APPROVED', editable: false, actions: [] })
    mount()

    expect(await screen.findByRole('heading', { name: 'WO/2026-27/GEN/002' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Edit work order number' })).not.toBeInTheDocument()
  })
})
