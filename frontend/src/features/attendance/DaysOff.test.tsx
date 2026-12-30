import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, it, vi } from 'vitest'

const calls: { method: string; url: string; body?: unknown }[] = []
let working = '1,2,3,4,5'
let master = true
const year = new Date().getFullYear()
const holidays = [
  { date: `${year}-01-26`, name: 'Republic Day', custom: false }, { date: `${year}-12-25`, name: 'Christmas', custom: false }, { date: `${year}-12-25`, name: 'Christmas', custom: true, id: 9 },
]

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url.startsWith('/api/calendar/holidays') ? holidays : { working_days: working, work_start: '09:00' })),
  put: vi.fn(async (url: string, body: { working_days: string }) => { calls.push({ method: 'PUT', url, body }); working = body.working_days; return { message: 'Settings saved' } }),
  post: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'POST', url, body }); return { added: 1, skipped: 0 } }),
  del: vi.fn(async (url: string) => { calls.push({ method: 'DELETE', url }); return { message: 'Holiday removed' } }),
}))
vi.mock('@/lib/session', () => ({ useSession: () => ({ masterOr: () => master }) }))

import { DaysOff } from './DaysOff'

const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter><DaysOff /></MemoryRouter></QueryClientProvider>)
beforeEach(() => { calls.length = 0; working = '1,2,3,4,5'; master = true })

it('makes Sunday the only weekly off', async () => {
  const user = userEvent.setup()
  mount()
  expect((await screen.findByText(/5 working days a week/)).textContent).toBe('5 working days a week; Saturday and Sunday off.')
  await user.click(screen.getByRole('button', { name: /^Saturday/ }))
  expect(screen.getByText(/6 working days a week; Sunday off/)).toBeTruthy()
  await user.click(screen.getByRole('button', { name: 'Save weekly off' }))
  await waitFor(() => expect(calls).toEqual([{ method: 'PUT', url: '/api/attendance/settings', body: { working_days: '1,2,3,4,5,6' } }]))
})

it('shows each public holiday once, a working day until it is switched off', async () => {
  mount()
  const row = (await screen.findByText('Republic Day')).closest('li')!
  const christmas = screen.getAllByText('Christmas')
  expect(christmas.length).toBe(1)
  expect(within(christmas[0]!.closest('li')!).getByText('Day off')).toBeTruthy()
  expect(row.textContent).toMatch(/Working day|Weekly off/)
})

it('switches a holiday off and on again', async () => {
  working = '1,2,3,4,5,6,7'
  const user = userEvent.setup()
  mount()
  await user.click(await screen.findByRole('switch', { name: 'Republic Day is a day off' }))
  await waitFor(() => expect(calls[0]).toEqual({ method: 'POST', url: '/api/calendar/holidays', body: { date: `${year}-01-26`, name: 'Republic Day' } }))
  await user.click(screen.getByRole('switch', { name: 'Christmas is a day off' }))
  await waitFor(() => expect(calls[1]).toEqual({ method: 'DELETE', url: '/api/calendar/holidays/9' }))
})

it('is only read by somebody the Master has not allowed', async () => {
  master = false
  mount()
  expect(await screen.findByText(/Only the Master, or whoever the Master allows/)).toBeTruthy()
  expect(await screen.findByRole('button', { name: /^Saturday/ })).toHaveProperty('disabled', true)
  expect(screen.queryByRole('button', { name: 'Save weekly off' })).toBeNull()
  expect(await screen.findByRole('switch', { name: 'Christmas is a day off' })).toHaveProperty('disabled', true)
})
