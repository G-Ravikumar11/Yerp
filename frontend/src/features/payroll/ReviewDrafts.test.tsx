import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'

const calls: { method: string; url: string; body: any }[] = [] // eslint-disable-line @typescript-eslint/no-explicit-any
const draft = (payslip_id: number, employee_id: number, name: string, extra = {}) => ({
  payslip_id, number: `PS-000${payslip_id}`, sent: false, has_lines: true, extras: [], employee_id, name, monthly_salary: 22000, hours_worked: 0, overtime_hours: 0, bonus: 0, tax_amount: 0,
  basic_salary: 800, allowances: 1200, gross_pay: 2000, total_deductions: 96, net_pay: 1904, employee_pf: 96, employee_esi: 0, professional_tax: 0, working_days: 22, paid_days: 2, lop_days: 20, advance_balance: 0, advance_recovery: 0, reimbursement: 0,
  earnings: [{ name: 'Basic', amount: 800, basis: 'percent', percent: 40 }], deductions: [], ...extra,
})
const drafts = [
  draft(1, 11, 'Ahmad', { extras: [{ name: 'Uniform', kind: 'deduction', amount: 300 }] }), draft(2, 12, 'Prasanth', { tax_amount: 900 }),
  draft(3, 13, 'Shibalabh', { monthly_salary: null, has_lines: false, working_days: null, paid_days: null, lop_days: null, gross_pay: 0, net_pay: 0 }),
]
const noSalary = { payslip_id: 3, employee_id: 13, name: 'Shibalabh', reason: 'no salary on their record, so the payslip is zero' }
let skipped: { name: string; reason: string }[] = []
let offDays = 0
let offStructure = 0

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => url.startsWith('/api/payroll/month/review') ? { month: '2026-12', rows: drafts, warnings: [noSalary], off_days: offDays, off_structure: offStructure }
    : url === '/api/employees/13/salary-structure' ? { employee_id: 13, name: 'Shibalabh', own: false, salary: 0, monthly: true, pf_enabled: true, esi_enabled: true, pt_enabled: true, parts: [{ name: 'Basic', kind: 'earning', basis: 'balance', percent: 0, amount: 0, counts_as: 'basic' }] }
    : url === '/api/payroll/months' ? [{ month: '2026-12', status: 'Draft', payslips: 3, net_pay: 3808 }]
    : url === '/api/bank-accounts' ? { accounts: [] }
    : { start_day: 26, upcoming: [], months: [{ month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25', days: 30 }], working_month: '2026-12', can_start_from: [], suggested_from: '' }),
  post: vi.fn(async (url: string, body: any) => { // eslint-disable-line @typescript-eslint/no-explicit-any
    calls.push({ method: 'POST', url, body })
    if (url === '/api/payroll/preview') return { rows: [], skipped, warnings: [], created: [], total_gross: 0, total_net: 0 }
    const rows = drafts.filter((r) => body.edits[r.payslip_id]).map((r) => {
      const e = body.edits[r.payslip_id]
      const days = e.paid_days ?? r.paid_days
      if (e.recount && offStructure) return r.payslip_id === 1 ? { ...r, earnings: [{ name: 'Basic', amount: 800, basis: 'percent', percent: 40 }, { name: 'HRA', amount: 1200, basis: 'balance', percent: 0 }] } : r
      if (e.recount) return r.payslip_id === 1 ? { ...r, working_days: 26, paid_days: 5, lop_days: 21, net_pay: 5000 } : r
      return { ...r, ...e, paid_days: e.refill ? 2 : days, has_lines: r.has_lines || !!e.refill, net_pay: e.refill ? 2000 : (days ?? 0) * 1000, tax_amount: e.tax_amount === null ? 0 : e.tax_amount ?? r.tax_amount }
    })
    return { month: body.month, rows, warnings: [], message: `${rows.length} payslips saved` }
  }),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'PUT', url, body }); return { message: 'Saved' } }),
}))
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: () => true, masterOr: () => true }) }))

import { MonthPanel } from './MonthPanel'
import { ReviewDraftsModal } from './ReviewDraftsModal'
import { RunPayrollModal } from './RunPayrollModal'

const mount = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
const button = (name: string | RegExp) => screen.getByRole('button', { name })
beforeEach(() => { calls.length = 0; skipped = []; offDays = 0; offStructure = 0 })

async function retype(user: ReturnType<typeof userEvent.setup>, label: string, value: string) {
  const box = await screen.findByLabelText(label)
  await user.clear(box)
  if (value) await user.type(box, value)
}

it('opens from the month and lists every draft with what is wrong', async () => {
  const user = userEvent.setup()
  mount(<MonthPanel />)
  await user.click(await screen.findByRole('button', { name: 'Review drafts' }))
  expect(await screen.findByRole('button', { name: 'Pay of Ahmad' })).toBeTruthy()
  expect(screen.getByText(/PS-0002/)).toBeTruthy()
  const heads = screen.getAllByRole('columnheader').map((h) => h.textContent)
  const ahmad = screen.getByRole('button', { name: 'Pay of Ahmad' }).closest('tr')!
  expect(['Gross', 'PF', 'ESI', 'Prof. tax', 'Net'].map((h) => ahmad.cells[heads.indexOf(h)]!.textContent)).toEqual(['₹2,000.00', '₹96.00', '-', '-', '₹1,904.00'])
  expect(screen.getByText('Shibalabh: no salary on their record, so the payslip is zero.')).toBeTruthy()
  expect(button('Save changes')).toHaveProperty('disabled', true)
})

it('works several corrections out together, then saves only what was changed', async () => {
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  await retype(user, 'paid_days for Ahmad', '22')
  await retype(user, 'paid_days for Prasanth', '18')
  expect(button('Save changes')).toHaveProperty('disabled', true)
  await user.click(button('Recalculate'))
  const edits = { 1: { paid_days: 22 }, 2: { paid_days: 18 } }
  await waitFor(() => expect(calls.at(-1)).toEqual({ method: 'POST', url: '/api/payroll/month/review', body: { month: '2026-12', edits, save: false } }))
  expect(await screen.findByText(/2 payslips changed, not saved/)).toBeTruthy()
  expect(screen.getByText('₹40,000.00')).toBeTruthy()
  await user.click(button('Save changes'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits, save: true }))
  await waitFor(() => expect(screen.queryByText(/not saved/)).toBeNull())
})

it('puts a tax back to being worked out when its box is emptied', async () => {
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  await retype(user, 'tax_amount for Prasanth', '')
  await user.click(button('Recalculate'))
  await waitFor(() => expect((screen.getByLabelText('tax_amount for Prasanth') as HTMLInputElement).value).toBe('0'))
  await user.click(button('Save changes'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits: { 2: { tax_amount: null } }, save: true }))
})

it("shows the draft's own add-ons and changes them", async () => {
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  await user.click(await screen.findByRole('button', { name: 'Pay of Ahmad' }))
  await retype(user, 'Amount of Uniform for Ahmad', '450')
  await user.click(button('Recalculate Ahmad'))
  await waitFor(() => expect(calls.at(-1)?.body.edits).toEqual({ 1: { extras: [{ name: 'Uniform', kind: 'deduction', amount: 450 }] } }))
})

it('gives a salary to somebody drafted without one, and works the draft out on it', async () => {
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  await user.click(await screen.findByRole('button', { name: 'Pay of Shibalabh' }))
  expect(screen.getByText(/They have no monthly salary to add to/)).toBeTruthy()
  await user.click(button('Change salary structure'))
  await user.type(await screen.findByLabelText('Monthly salary'), '22000')
  await user.click(button('Save structure'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits: { 3: { refill: true } }, save: false }))
  await waitFor(() => expect(button('Save changes')).toHaveProperty('disabled', false))
})

it('counts everybody again when the days off changed, and saves only whom it changed', async () => {
  offDays = 2
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  expect(await screen.findByText(/2 payslips were counted before the weekly off or a holiday changed/)).toBeTruthy()
  await user.click(button('Work out again'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits: { 1: { recount: true }, 2: { recount: true } }, save: false }))
  expect(await screen.findByText(/1 payslip changed, not saved/)).toBeTruthy()
  expect(screen.getByText('of 26, 21 LOP')).toBeTruthy()
  await user.click(button('Save changes'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits: { 1: { recount: true } }, save: true }))
})

it('keeps a changed salary structure even where the net stays the same', async () => {
  offStructure = 1
  const user = userEvent.setup()
  mount(<ReviewDraftsModal month="2026-12" onClose={() => {}} />)
  expect(await screen.findByText(/1 payslip was made before the salary structure changed/)).toBeTruthy()
  await user.click(button('Work out again'))
  expect(await screen.findByText(/1 payslip changed, not saved/)).toBeTruthy()
  await user.click(button('Save changes'))
  await waitFor(() => expect(calls.at(-1)?.body).toEqual({ month: '2026-12', edits: { 1: { recount: true } }, save: true }))
})

it('asks before closing with changes not saved', async () => {
  const user = userEvent.setup()
  const closed = vi.fn()
  mount(<ReviewDraftsModal month="2026-12" onClose={closed} />)
  await retype(user, 'bonus for Ahmad', '500')
  await user.click(screen.getAllByRole('button', { name: /close/i })[0]!)
  expect(await screen.findByText(/1 payslip changed here has not been saved/)).toBeTruthy()
  expect(closed).not.toHaveBeenCalled()
  await user.click(button('Close without saving'))
  expect(closed).toHaveBeenCalled()
})

it('a run with everybody already drafted points to the review', async () => {
  skipped = [{ name: 'Ahmad', reason: 'already covered by PS-0001' }]
  const user = userEvent.setup()
  mount(<RunPayrollModal open onClose={() => {}} />)
  await screen.findByRole('option', { name: 'December 2026' })
  await user.click(button('Preview payroll'))
  expect(await screen.findByText('Everybody already has a payslip for these dates.')).toBeTruthy()
  expect(screen.getByText(/press Review drafts/)).toBeTruthy()
})
