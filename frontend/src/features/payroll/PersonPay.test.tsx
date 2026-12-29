import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'

const calls: { method: string; url: string; body: any }[] = [] // eslint-disable-line @typescript-eslint/no-explicit-any
const person = (id: number, name: string, extra = {}) => ({
  employee_id: id, name, monthly_salary: 72000, hours_worked: 0, overtime_hours: 0, bonus: 0, tax_amount: 0, basic_salary: 28800, allowances: 43200, gross_pay: 72000, total_deductions: 2000, net_pay: 70000,
  working_days: 22, paid_days: 22, lop_days: 0, advance_balance: 0, advance_recovery: 0, reimbursement: 0,
  earnings: [{ name: 'Basic', amount: 28800, basis: 'percent', percent: 40 }, { name: 'Spcl allowance', amount: 43200, basis: 'balance', percent: 0 }],
  deductions: [{ name: 'PF', amount: 1800, basis: 'law', percent: 0 }, { name: 'Professional tax', amount: 200, basis: 'law', percent: 0 }], ...extra,
})
const structure = {
  employee_id: 1, name: 'Prasanth Kumar', own: false, salary: 72000, monthly: true, pf_enabled: true, esi_enabled: true, pt_enabled: true,
  parts: [{ name: 'Basic', kind: 'earning', basis: 'percent', percent: 40, amount: 0, counts_as: 'basic' }, { name: 'Spcl allowance', kind: 'earning', basis: 'balance', percent: 0, amount: 0, counts_as: 'allowance' }],
}

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => url === '/api/employees/1/salary-structure' ? structure
    : url === '/api/employees/3/salary-structure' ? { ...structure, employee_id: 3, name: 'Manasa', salary: 0 }
    : url.startsWith('/api/payslips/') ? { id: 4, employee_id: 1, number: 'PS-0004', status: 'Draft', sent: false, period_start: '2026-11-26', period_end: '2026-12-25', pay_date: '2026-12-25', working_days: 22, paid_days: 22, lop_days: 0, notes: '', days: { total: 30, work: 22, balance_leaves: 0 }, employee: { full_name: 'Prasanth Kumar' }, company: { name: 'Y' },
      lines: [{ id: 1, name: 'Basic', kind: 'earning', basis: 'percent', percent: 40, counts_as: 'basic', amount: 28800 }, { id: 2, name: 'Uniform', kind: 'deduction', basis: 'once', percent: 0, counts_as: 'other', amount: 300 }] }
    : { start_day: 26, upcoming: [], months: [{ month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25', days: 30 }], working_month: '2026-12', can_start_from: [], suggested_from: '' }),
  post: vi.fn(async (url: string, body: any) => { // eslint-disable-line @typescript-eslint/no-explicit-any
    calls.push({ method: 'POST', url, body })
    const all = [person(1, 'Prasanth Kumar'), person(2, 'Satyajit'), person(3, 'Manasa', { monthly_salary: null, paid_days: null, working_days: null, gross_pay: 0, net_pay: 0, total_deductions: 0, earnings: [], deductions: [] })]
    const added = body.overrides?.[1]?.extras?.reduce((t: number, x: { kind: string; amount: number }) => t + (x.kind === 'earning' ? x.amount : -x.amount), 0) ?? 0
    const rows = all.filter((r) => !body.employee_ids || body.employee_ids.includes(r.employee_id)).map((r) => (r.employee_id === 1 ? { ...r, net_pay: r.net_pay + added } : r))
    return { rows, skipped: [], warnings: rows.some((r) => r.employee_id === 3) ? [{ employee_id: 3, name: 'Manasa', reason: 'no salary on their record, so the payslip is zero' }] : [], created: [], total_gross: 0, total_net: 0 }
  }),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'PUT', url, body }); return { message: 'Saved', net_pay: 1 } }),
}))

import { PayslipModal } from './PayslipModal'
import { RunPayrollModal } from './RunPayrollModal'
import { monthlyAmounts } from './SalaryEditor'

const mount = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
beforeEach(() => { calls.length = 0 })

async function openPerson(name: string) {
  const user = userEvent.setup()
  mount(<RunPayrollModal open onClose={() => {}} />)
  await screen.findByRole('option', { name: 'December 2026' })
  await user.click(screen.getByRole('button', { name: 'Preview payroll' }))
  await user.click(await screen.findByRole('button', { name: `Pay of ${name}` }))
  return user
}

it('shows every earning and deduction of a person, and how each is worked out', async () => {
  const user = await openPerson('Prasanth Kumar')
  const earnings = within(screen.getByRole('region', { name: 'Earnings' }))
  expect(earnings.getByText('(40% of the salary)')).toBeTruthy()
  expect(earnings.getByText('(the rest of the salary)')).toBeTruthy()
  expect(within(screen.getByRole('region', { name: 'Deductions' })).getByText('Professional tax')).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Pay of Prasanth Kumar' }))
  expect(screen.getByText('Manasa: no salary on their record, so the payslip is zero.')).toBeTruthy()
})

it('adds something for this month alone, and will not create payslips until it is worked out', async () => {
  const user = await openPerson('Prasanth Kumar')
  await user.click(screen.getByRole('button', { name: 'Add-on' }))
  expect(screen.getByRole('button', { name: 'Create payslips' })).toHaveProperty('disabled', false)
  await user.type(screen.getByLabelText('Add-on 1 for Prasanth Kumar'), 'Site incentive')
  await user.type(screen.getByLabelText('Amount of Site incentive for Prasanth Kumar'), '1500')
  expect(screen.getByRole('button', { name: 'Create payslips' })).toHaveProperty('disabled', true)
  await user.click(screen.getByRole('button', { name: 'Recalculate Prasanth Kumar' }))
  await waitFor(() => expect(calls.at(-1)?.body.employee_ids).toEqual([1]))
  const extras = [{ name: 'Site incentive', kind: 'earning', amount: 1500 }]
  expect(calls.at(-1)?.body.overrides).toEqual({ 1: { extras } })
  await waitFor(() => expect(screen.getByRole('button', { name: 'Create payslips' })).toHaveProperty('disabled', false))
  expect(screen.getByRole('button', { name: 'Pay of Satyajit' })).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Create payslips' }))
  await waitFor(() => expect(calls.at(-1)?.url).toBe('/api/payroll/run'))
  expect(calls.at(-1)?.body.overrides).toEqual({ 1: { extras } })
})

it("changes a person's own structure and works their pay out again", async () => {
  const user = await openPerson('Prasanth Kumar')
  await user.click(screen.getByRole('button', { name: 'Change salary structure' }))
  const basic = await screen.findByLabelText('Percentage of Basic')
  await user.clear(basic)
  await user.type(basic, '50')
  await user.click(screen.getByRole('button', { name: 'Add an earning' }))
  await user.type(screen.getByLabelText('Name of earning 3'), 'HRA')
  await user.type(screen.getByLabelText('Monthly amount of HRA'), '10000')
  expect(screen.getByText(/The earnings come to the whole salary/)).toBeTruthy()
  await user.click(screen.getByLabelText(/^ESI/))
  await user.click(screen.getByRole('button', { name: 'Save structure' }))
  await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true))
  const put = calls.find((c) => c.method === 'PUT')!
  expect(put.url).toBe('/api/employees/1/salary-structure')
  expect(put.body).toMatchObject({ esi_enabled: false, pf_enabled: true, parts: [{ name: 'Basic', percent: 50 }, { name: 'Spcl allowance', basis: 'balance' }, { name: 'HRA', basis: 'fixed', amount: 10000 }] })
  await waitFor(() => expect(calls.at(-1)).toMatchObject({ url: '/api/payroll/preview', body: { employee_ids: [1] } }))
})

it('will not save earnings that come to more than the salary', async () => {
  const user = await openPerson('Prasanth Kumar')
  await user.click(screen.getByRole('button', { name: 'Change salary structure' }))
  await user.click(await screen.findByRole('button', { name: 'Add an earning' }))
  await user.type(screen.getByLabelText('Name of earning 3'), 'Car')
  await user.type(screen.getByLabelText('Monthly amount of Car'), '50000')
  expect(screen.getByText(/more than the salary/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Save structure' })).toHaveProperty('disabled', true)
})

it('gives a first salary to somebody who has none', async () => {
  const user = await openPerson('Manasa')
  await user.click(screen.getByRole('button', { name: 'Change salary structure' }))
  await user.type(await screen.findByLabelText('Monthly salary'), '30000')
  await user.click(screen.getByRole('button', { name: 'Save structure' }))
  await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({ salary: 30000 }))
})

it('works out what each part comes to in a month', () => {
  const p = (basis: 'percent' | 'fixed' | 'balance', n = 0) => ({ name: basis, kind: 'earning' as const, basis, percent: basis === 'percent' ? n : 0, amount: basis === 'fixed' ? n : 0, counts_as: 'allowance' })
  expect(monthlyAmounts([p('percent', 40), p('fixed', 2000), p('balance')], 26884)).toEqual({ amounts: [10753.6, 2000, 14130.4], named: 12753.6, rest: 14130.4, hasBalance: true })
})

it('offers both on a draft payslip already made', async () => {
  const user = userEvent.setup()
  mount(<PayslipModal id={4} onClose={() => {}} />)
  const amount = await screen.findByLabelText('Amount of Uniform for Prasanth Kumar')
  expect(screen.queryByLabelText('Uniform')).toBeNull()
  await user.clear(amount)
  await user.type(amount, '450')
  await user.click(screen.getByRole('button', { name: 'Save add-ons' }))
  await waitFor(() => expect(calls.at(-1)).toEqual({ method: 'PUT', url: '/api/payslips/4', body: { extras: [{ name: 'Uniform', kind: 'deduction', amount: 450 }] } }))
  await user.click(screen.getByRole('button', { name: 'Change salary structure' }))
  await user.click(await screen.findByRole('button', { name: 'Save structure' }))
  await waitFor(() => expect(calls.at(-1)).toEqual({ method: 'PUT', url: '/api/payslips/4', body: { refill: true } }))
})
