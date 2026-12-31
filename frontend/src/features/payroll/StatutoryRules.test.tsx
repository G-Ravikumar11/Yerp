import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import type { RulesOverview, StatRules } from '@/api/payroll'

const calls: { method: string; url: string; body?: any }[] = [] // eslint-disable-line @typescript-eslint/no-explicit-any
const slabs: [number | null, number][] = [[15000, 0], [20000, 150], [null, 200]]
const now: StatRules = {
  pf: { employee: 12, employer: 12, max_wage: 25000, min_percent: 50, above: 'none', eps: 8.33, eps_max_wage: 25000, whole: false },
  esi: { employee: 0.75, employer: 3.25, salary_limit: 21000, whole: false }, pt: { TS: slabs, AP: slabs },
}
const before: StatRules = { ...now, pf: { ...now.pf, max_wage: 15000, min_percent: 0, eps_max_wage: 15000 } }
const overview: RulesOverview = {
  month: '2026-12', rules: now, can_start_from: ['2026-12', '2027-01'], suggested_from: '2026-12', states: [{ code: 'TS', name: 'Telangana' }, { code: 'AP', name: 'Andhra Pradesh' }],
  versions: [{ from_month: '', rules: before, own: false, can_remove: false }, { from_month: '2026-10', rules: now, own: false, can_remove: false }, { from_month: '2027-01', rules: { ...now, pf: { ...now.pf, employee: 10 } }, own: true, can_remove: true }],
}

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async () => overview),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'PUT', url, body }); return { ...overview, message: 'Rules saved from January 2027' } }),
  del: vi.fn(async (url: string) => { calls.push({ method: 'DELETE', url }); return { ...overview, message: 'gone' } }),
}))

import { inWords, tryRules } from './lawRules'
import { StatutoryRules } from './StatutoryRules'

const mount = (mayChange = true) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><StatutoryRules mayChange={mayChange} /></QueryClientProvider>)
beforeEach(() => { calls.length = 0 })

it('works a salary out the way the server does', () => {
  const at = (r: StatRules, salary: number, basic: number) => { const t = tryRules(r, salary, basic, 'TS'); return [t.pf, t.employerPf, t.pension] }
  expect(at(now, 69230.77, 40)).toEqual([3000, 3000, 2082.5])
  expect(at(now, 30000, 40)).toEqual([1800, 1800, 1249.5])
  expect(at(before, 30000, 40)).toEqual([1440, 1440, 999.6])
  expect(at({ ...now, pf: { ...now.pf, above: 'employee' } }, 80000, 50)).toEqual([4800, 3000, 2082.5])
  expect(at({ ...now, pf: { ...now.pf, above: 'both' } }, 80000, 50)).toEqual([4800, 4800, 2082.5])
  expect([tryRules(now, 21000, 40, 'TS').esi, tryRules(now, 21001, 40, 'TS').esi]).toEqual([157.5, 0])
  expect([15000, 15001, 20001].map((n) => tryRules(now, n, 40, 'TS').pt)).toEqual([0, 150, 200])
})

it('says the rules in plain words', () => {
  expect(inWords(now).pf).toBe('12% of basic pay (at least 50% of gross), up to a wage of ₹25,000')
  expect(inWords(before).pf).toBe('12% of basic pay, up to a wage of ₹15,000')
  expect(inWords(now).esi).toBe('0.75% of gross, for a salary up to ₹21,000')
})

it('lists every version, the government\'s and the company\'s own', async () => {
  mount()
  const list = within(await screen.findByRole('list', { name: 'Every version of the rules' }))
  expect(list.getAllByRole('listitem').map((x) => x.textContent!.replace(/PF.*(Yours|Government)/, ' $1'))).toEqual(['From January 2027 Yours', 'From October 2026 Government', 'Before that Government'])
  expect(screen.getByText(/Telangana: up to ₹15,000 nil, up to ₹20,000 ₹150, above ₹20,000 ₹200/)).toBeTruthy()
})

it('writes new rules from a month, trying them on a salary first', async () => {
  const user = userEvent.setup()
  mount()
  await user.click(await screen.findByRole('button', { name: 'Change the rules' }))
  const tried = screen.getByRole('status', { name: 'Tried on a salary' })
  expect(tried.textContent).toContain('the employee pays ₹3,000.00')
  await user.selectOptions(screen.getByLabelText('From the payroll of'), '2027-01')
  expect((screen.getAllByLabelText('Employee pays (%)')[0] as HTMLInputElement).value).toBe('10')      // January's own rules, not December's
  expect(tried.textContent).toContain('the employee pays ₹2,500.00')
  const max = screen.getByLabelText('Maximum wage (₹)')
  await user.clear(max)
  await user.type(max, '30000')
  expect(tried.textContent).toContain('the employee pays ₹3,000.00')
  await user.click(screen.getByRole('button', { name: 'Add a slab' }))
  await user.type(screen.getByLabelText('Slab 3: tax'), '175')
  await user.click(screen.getByRole('button', { name: 'Save rules' }))
  await waitFor(() => expect(calls.length).toBe(1))
  expect(calls[0]).toMatchObject({ method: 'PUT', url: '/api/payroll/rules', body: { from_month: '2027-01', rules: { pf: { employee: 10, max_wage: 30000 }, pt: { TS: [[15000, 0], [20000, 150], [25000, 175], [null, 200]], AP: slabs } } } })
})

it("takes the company's own rules away after asking", async () => {
  const user = userEvent.setup()
  mount()
  await user.click(await screen.findByRole('button', { name: 'Remove the rules from January 2027' }))
  expect(calls).toEqual([])
  await user.click(screen.getByRole('button', { name: 'Remove them' }))
  await waitFor(() => expect(calls).toEqual([{ method: 'DELETE', url: '/api/payroll/rules/2027-01' }]))
})

it('is only read by somebody who does not run payroll', async () => {
  mount(false)
  await screen.findByRole('list', { name: 'Every version of the rules' })
  expect(screen.queryByRole('button', { name: 'Change the rules' })).toBeNull()
  expect(screen.queryByRole('button', { name: /Remove the rules/ })).toBeNull()
})
