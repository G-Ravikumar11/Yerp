import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import type { ReactNode } from 'react'
import { beforeEach, expect, it, vi } from 'vitest'

const asked: string[] = []
const day = (date: string, kind: string, extra = {}) => ({ date, kind, working: true, label: '', clock_in: '', clock_out: '', hours: 0, overtime: 0, late_minutes: 0, no_clock_out: false, site: '', place: '', note: '', ...extra })
const days = [
  day('2026-11-26', 'present', { clock_in: '09:00:00', clock_out: '18:30:00', hours: 9.5, overtime: 0.5, site: 'Sreekalpa' }), day('2026-11-27', 'present', { clock_in: '10:30:00', clock_out: '18:00:00', hours: 7.5, late_minutes: 75 }),
  day('2026-11-28', 'off', { working: false, label: 'Weekly off' }), day('2026-11-30', 'absent'), day('2026-12-01', 'present', { clock_in: '09:05:00', no_clock_out: true }), day('2026-12-25', 'holiday', { label: 'Christmas' }),
]
const record = (over = {}) => ({
  employee: { id: 7, name: 'Prasanth Kumar', job_title: 'Deputy Manager Q.S', employee_id: 'E7' }, month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25',
  months: [{ month: '2027-01', period_start: '2026-12-26', period_end: '2027-01-25' }, { month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25' }, { month: '2026-11', period_start: '2026-11-01', period_end: '2026-11-30' }],
  days, counts: { present: 3, absent: 1, leave: 0, holiday: 1, off: 1, unrecorded: 0, late: 1, no_clock_out: 1, on_days_off: 0, hours: 17, overtime: 0.5, average_hours: 8.5 },
  pay: { working_days: 22, paid_days: 18, lop_days: 4, unpaid_leave: 0, excess_leave: 0, absent: 4, late_count: 1, late_penalty: 0, tracked: true }, payslip: { number: 'PS-0020', status: 'Draft', paid_days: 20, working_days: 22 }, ...over,
})
let answer = record()

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => {
    asked.push(url)
    if (url.startsWith('/api/attendance/person/')) return url.includes('2026-11') ? { ...answer, month: '2026-11', period_start: '2026-11-01', period_end: '2026-11-30' } : answer
    if (url.startsWith('/api/attendance/live')) return [{ id: 7, employee_id: 'E7', full_name: 'Prasanth Kumar', job_title: 'Deputy Manager Q.S', department: '', clock_in: '', clock_out: '', total_hours: 0, attendance_status: 'absent', location_label: '', check_type: '' }]
    if (url.startsWith('/api/attendance/by-site')) return { fenced_sites: 0, sites: [], elsewhere: [], summary: { on_site: 0, elsewhere: 0 } }
    return { total_employees: 1, present: 0, absent: 1, avg_hours: 0, date: '' }
  }),
}))

import { hoursMinutes, PersonDaysModal } from './PersonDays'
import { TodayTab } from './TodayTab'

const mount = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>)
const show = () => mount(<PersonDaysModal person={{ id: 7, name: 'Prasanth Kumar' }} onClose={() => {}} />)
beforeEach(() => { asked.length = 0; answer = record() })

it('opens from the board by the name, and leaves Clock in alone', async () => {
  const user = userEvent.setup()
  mount(<TodayTab />)
  await user.click(await screen.findByRole('button', { name: 'All the days of Prasanth Kumar' }))
  expect(await screen.findByText('Attendance of Prasanth Kumar')).toBeTruthy()
  expect(asked).toContain('/api/attendance/person/7')
})

it('shows each day with its times and hours, and what is odd about it', async () => {
  show()
  const first = (await screen.findByText('26 Nov')).closest('tr')!
  for (const text of ['Present', '09:00', '18:30', '9h 30m', 'Sreekalpa']) expect(within(first).getByText(text)).toBeTruthy()
  expect(within(screen.getByText('27 Nov').closest('tr')!).getByText('Late 1h 15m')).toBeTruthy()
  expect(within(screen.getByText('01 Dec').closest('tr')!).getByText('No clock-out')).toBeTruthy()
  expect(within(screen.getByText('25 Dec').closest('tr')!).getByText('Christmas')).toBeTruthy()
})

it("says what payroll counts, and the payslip's own days where HR corrected them", async () => {
  show()
  expect((await screen.findByRole('status')).textContent).toBe('Payroll counts 18 of 22 working days; days not paid: 4 absent. Payslip PS-0020 pays 20.')
})

it('narrows to the days absent and back', async () => {
  const user = userEvent.setup()
  show()
  await user.click(await screen.findByRole('button', { name: 'Absent 1' }))
  expect(screen.getByText('30 Nov')).toBeTruthy()
  expect(screen.queryByText('26 Nov')).toBeNull()
  expect(screen.queryByRole('button', { name: /^Leave/ })).toBeNull()
  await user.click(screen.getByRole('button', { name: 'All days 6' }))
  expect(screen.getByText('26 Nov')).toBeTruthy()
})

it('turns to another month', async () => {
  const user = userEvent.setup()
  show()
  await user.selectOptions(await screen.findByLabelText('Pay month'), '2026-11')
  await waitFor(() => expect(asked).toContain('/api/attendance/person/7?month=2026-11'))
  expect(await screen.findByText(/01-11-2026 to 30-11-2026/)).toBeTruthy()
})

it('does not call somebody who never clocks in absent, or count days for hourly pay', async () => {
  answer = record({ pay: { ...record().pay, tracked: false } })
  const { unmount } = show()
  expect(await screen.findByText(/never clocked in/)).toBeTruthy()
  unmount()
  answer = record({ pay: null as never })
  show()
  expect(await screen.findByText(/not paid by the month/)).toBeTruthy()
})

it('writes hours the way they are said', () => {
  expect([0, 0.5, 8, 8.25, 9.999].map(hoursMinutes)).toEqual(['0h', '0h 30m', '8h', '8h 15m', '10h'])
})
