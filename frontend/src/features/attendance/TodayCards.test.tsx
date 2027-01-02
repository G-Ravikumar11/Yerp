import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 30_000 })
const asked: string[] = []
const person = (id: number, full_name: string, more: object) => ({ id, full_name, job_title: '', department: '', clock_in: '', clock_out: '', total_hours: 0, hours_so_far: 0, leave: '', elsewhere: false, ...more })
const people = [
  person(1, 'Asha Rao', { counted: 'present', clock_in: '08:00:00', hours_so_far: 2.5 }),
  person(2, 'Ben Das', { counted: 'present', clock_in: '06:00:00', clock_out: '10:00:00', total_hours: 4, hours_so_far: 4 }),
  person(3, 'Chitra Nair', { counted: 'absent' }),
  person(4, 'Dev Rao', { counted: 'absent', leave: 'Sick leave' }),
  person(5, 'The MD', { counted: 'exempt' }),
  person(6, 'Esha Roy', { counted: 'elsewhere', elsewhere: true, clock_in: '08:10:00', hours_so_far: 2, site: 'J2 Bridge' }),
]
vi.mock('@/lib/session', async (real) => ({ ...(await real<typeof import('@/lib/session')>()), useSession: () => ({ user: { type: 'owner' }, can: () => true, masterOr: () => true, isOwner: true }) }))
vi.mock('@/lib/api', async (real) => ({
  ...(await real<typeof import('@/lib/api')>()),
  get: async (path: string) => {
    asked.push(path)
    if (path === '/api/attendance/sites') return { sites: [{ id: 7, name: 'J1 Tower', live: true }] }
    if (path.startsWith('/api/attendance/stats')) return { total_employees: 6, present: 2, absent: 2, elsewhere: 1, avg_hours: 3.3, date: '' }
    if (path.startsWith('/api/attendance/live')) return people
    if (path.startsWith('/api/attendance/by-site')) return { fenced_sites: 1, sites: [], elsewhere: [], summary: {} }
    if (path.startsWith('/api/attendance/analytics/records')) return { records: [{ id: 9, employee_id: 1, employee_name: 'Asha Rao', site: 'J1 Tower', date: '2026-12-30', clock_in: '09:45:00', clock_out: '18:00:00', total_hours: 8, late_minutes: 30, overtime_hours: 0 }] }
    if (path.startsWith('/api/attendance/analytics')) return { avg_daily_hours: 8, late_arrivals: 1, overtime_sessions: 0, avg_attendance_rate: 90, daily: {} }
    return []
  },
}))
import AttendancePage from './AttendancePage'

const mount = (url: string) => render(<MemoryRouter initialEntries={[url]}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><AttendancePage /></QueryClientProvider></MemoryRouter>)
const board = () => screen.getAllByRole('button', { name: /^All the days of/ }).map((b) => b.getAttribute('aria-label')!.replace('All the days of ', ''))
const card = (name: string) => screen.getByRole('button', { name: new RegExp(`^${name}`) })
beforeEach(() => { asked.length = 0 })

describe('The cards on Attendance', () => {
  it('each opens the people it counts, by name', async () => {
    mount('/people/attendance')
    await screen.findByText('Chitra Nair')
    expect(board()).toHaveLength(6)
    await userEvent.click(card('Absent today'))
    expect(board()).toEqual(['Chitra Nair', 'Dev Rao'])
    expect(screen.getByText('Sick leave')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Today by site' })).toBeNull()
    await userEvent.click(card('Present today'))
    expect(board()).toEqual(['Asha Rao', 'Ben Das'])
    await userEvent.click(card('Working now'))
    expect(board()).toEqual(['Asha Rao'])
    await userEvent.click(card('Average hours so far'))
    expect(board()).toEqual(['Ben Das', 'Asha Rao'])
    expect(screen.getByText('2.5h so far')).toBeInTheDocument()
    await userEvent.click(card('Employees'))
    expect(board()).toHaveLength(6)
  })

  it('keeps the site chosen, and opens straight from the address', async () => {
    mount('/people/attendance?site=7&show=absent')
    await screen.findByText('Chitra Nair')
    expect(board()).toEqual(['Chitra Nair', 'Dev Rao'])
    expect(asked).toContain('/api/attendance/live?site=7')
    await userEvent.click(card('Present today'))
    expect(screen.getByLabelText('Site')).toHaveValue('7')
  })

  it('lists the late arrivals behind the analytics card, for the same site', async () => {
    mount('/people/attendance?tab=analytics&site=7')
    await userEvent.click(await screen.findByRole('button', { name: /^Late arrivals/ }))
    const list = within(await screen.findByRole('table', { name: 'Late arrivals' }))
    expect(await list.findByText('30 min')).toBeInTheDocument()
    expect(asked).toContain('/api/attendance/analytics/records?kind=late&days=30&site=7')
  })
})
