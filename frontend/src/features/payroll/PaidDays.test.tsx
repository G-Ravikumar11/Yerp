import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'

const calls: { url: string; body: any }[] = [] // eslint-disable-line @typescript-eslint/no-explicit-any
const row = { monthly_salary: 72000, hours_worked: 0, overtime_hours: 0, bonus: 0, tax_amount: 0, basic_salary: 2000, allowances: 0, gross_pay: 2000, total_deductions: 0, net_pay: 2000, advance_balance: 0, advance_recovery: 0, reimbursement: 0 }
let status = 'Draft'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => url.startsWith('/api/payslips/')
    ? { id: 4, number: 'PS-0004', status, sent: false, period_start: '2026-11-26', period_end: '2026-12-25', pay_date: '2026-12-25', working_days: 22, paid_days: 2, lop_days: 20, lines: [{ id: 1, name: 'Basic', kind: 'earning', basis: 'percent', percent: 40, counts_as: 'basic', amount: 28800 }, { id: 2, name: 'HRA', kind: 'earning', basis: 'manual', percent: 0, counts_as: 'allowance', amount: 0 }, { id: 3, name: 'Spcl allowance', kind: 'earning', basis: 'balance', percent: 0, counts_as: 'allowance', amount: 43200 }], notes: '', days: { total: 30, work: 22, balance_leaves: 0 }, employee: { full_name: 'Uday vardhan' }, company: { name: 'Y' } }
    : { start_day: 26, upcoming: [], months: [{ month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25', days: 30 }], working_month: '2026-12', can_start_from: [], suggested_from: '' }),
  post: vi.fn(async (url: string, body: unknown) => {
    calls.push({ url, body })
    return { rows: [{ ...row, employee_id: 1, name: 'Uday vardhan', working_days: 22, paid_days: 2, lop_days: 20 }, { ...row, employee_id: 2, name: 'Hourly hand', working_days: null, paid_days: null, lop_days: null }], skipped: [], warnings: [], created: [], total_gross: 0, total_net: 0 }
  }),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ url, body }); return { net_pay: 22000 } }),
}))

import { PayslipModal } from './PayslipModal'
import { RunPayrollModal } from './RunPayrollModal'

const mount = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
beforeEach(() => { calls.length = 0; status = 'Draft' })

it('corrects the paid days of a missed clock-in before the payslips are made', async () => {
  const user = userEvent.setup()
  mount(<RunPayrollModal open onClose={() => {}} />)
  await screen.findByRole('option', { name: 'December 2026' })
  await user.click(screen.getByRole('button', { name: 'Preview payroll' }))
  const days = await screen.findByLabelText('paid_days for Uday vardhan')
  expect(screen.getByText('of 22, 20 LOP')).toBeTruthy()
  expect(screen.getAllByText(/72,000.* a month/).length).toBeGreaterThan(0)
  expect(screen.getByLabelText('hours_worked for Hourly hand')).toBeTruthy()
  await user.clear(days)
  expect((days as HTMLInputElement).value).toBe('')
  await user.type(days, '22')
  await user.click(screen.getByRole('button', { name: 'Recalculate' }))
  await waitFor(() => expect(calls.at(-1)?.body.overrides).toEqual({ 1: { paid_days: 22 } }))
  await user.click(screen.getByRole('button', { name: 'Create payslips' }))
  await waitFor(() => expect(calls.at(-1)?.url).toBe('/api/payroll/run'))
  expect(calls.at(-1)?.body.overrides).toEqual({ 1: { paid_days: 22 } })
})

it('corrects the paid days of a payslip already made', async () => {
  const user = userEvent.setup()
  mount(<PayslipModal id={4} onClose={() => {}} />)
  const days = await screen.findByLabelText('Days to pay')
  await user.clear(days)
  await user.type(days, '22')
  await user.click(screen.getByRole('button', { name: 'Save days' }))
  await waitFor(() => expect(calls).toEqual([{ url: '/api/payslips/4', body: { paid_days: 22 } }]))
})

it('takes an amount typed for HRA out of the balance, so the pay still comes to the salary', async () => {
  const user = userEvent.setup()
  mount(<PayslipModal id={4} onClose={() => {}} />)
  await user.type(await screen.findByLabelText('HRA'), '14400')
  expect((screen.getByLabelText('Spcl allowance') as HTMLInputElement).value).toBe('28800')
  await user.click(screen.getByRole('button', { name: 'Save amounts' }))
  await waitFor(() => expect(calls[0]?.body).toEqual({ lines: [{ id: 1, amount: 28800 }, { id: 2, amount: 14400 }, { id: 3, amount: 28800 }] }))
})

it('leaves a paid payslip alone', async () => {
  status = 'Paid'
  mount(<PayslipModal id={4} onClose={() => {}} />)
  await screen.findByRole('button', { name: 'Reopen' })
  expect(screen.queryByLabelText('Days to pay')).toBeNull()
})
