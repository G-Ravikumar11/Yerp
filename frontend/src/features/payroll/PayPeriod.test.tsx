import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'

const saved: unknown[] = []
const asked: string[] = []
let manage = true
const dates = (month: string, period_start: string, period_end: string, days = 30) => ({ month, period_start, period_end, days })

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => {
    asked.push(url)
    if (url.includes('/preview')) return { first: dates('2026-12', '2026-12-01', '2026-12-25', 25), next: dates('2027-01', '2026-12-26', '2027-01-25', 31), earliest: '2026-11-26', latest: '2026-12-01', overlaps: false }
    return { start_day: 1, upcoming: [], months: [dates('2026-12', '2026-12-01', '2026-12-31', 31)], working_month: '2026-12', can_start_from: ['2026-12', '2027-01'], suggested_from: '2026-12' }
  }),
  put: vi.fn(async (_url: string, body: unknown) => { saved.push(body); return { message: 'Pay period saved' } }),
}))
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: () => manage }) }))

import { PayPeriod } from './PayPeriod'
import { cycleName } from './period'

const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><PayPeriod /></QueryClientProvider>)
beforeEach(() => { saved.length = 0; asked.length = 0; manage = true })

it('names a cycle by its days', () => {
  expect([1, 2, 12, 22, 24, 26].map(cycleName)).toEqual(['1st to month end', '2nd to 1st', '12th to 11th', '22nd to 21st', '24th to 23rd', '26th to 25th'])
})

it('shows what a new start day gives, then saves it', async () => {
  const user = userEvent.setup()
  mount()
  expect(await screen.findByText(/December 2026 payroll covers 01-12-2026 to 31-12-2026/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Change' }))
  await user.selectOptions(screen.getByLabelText('Pay month starts on'), '26')
  await waitFor(() => expect(asked.some((u) => u.includes('start_day=26&from_month=2026-12'))).toBe(true))
  expect(await screen.findByText(/01-12-2026 to 25-12-2026 \(25 days\)/)).toBeTruthy()
  expect(screen.getByText(/one full month's pay/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Save pay period' }))
  await waitFor(() => expect(saved).toEqual([{ start_day: 26, from_month: '2026-12', first_start: '' }]))
})

it('is only looked at by somebody who cannot manage people', async () => {
  manage = false
  mount()
  await screen.findByText(/Pay period/)
  expect(screen.queryByRole('button', { name: 'Change' })).toBeNull()
})
