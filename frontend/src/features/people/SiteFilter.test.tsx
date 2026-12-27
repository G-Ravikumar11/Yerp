import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const asked: string[] = []
const person = (id: number, full_name: string, site_ids: number[], status = 'active') => ({ id, full_name, email: '', employee_id: '', job_title: '', department_id: id, department_name: '', reports_to: 1, manager_name: '', level: '', start_date: '', status, site_ids })
vi.mock('@/lib/session', async (real) => ({ ...(await real<typeof import('@/lib/session')>()), useSession: () => ({ user: { type: 'owner' }, can: () => true, masterOr: () => true, isOwner: true }) }))
vi.mock('@/lib/api', async (real) => ({
  ...(await real<typeof import('@/lib/api')>()),
  get: async (path: string) => {
    asked.push(path)
    if (path === '/api/attendance/sites') return { sites: [{ id: 7, name: 'J1 Tower', live: true }, { id: 8, name: 'J2 Bridge', live: false }] }
    if (path === '/api/employees') return [person(2, 'Ben Das', [7]), person(3, 'Chitra Nair', [], 'onboarding'), person(4, 'Dev Rao', [8, 7], 'onboarding')]
    if (path === '/api/hr/stats') return { total_employees: 3, active: 1, onboarding: 2, offboarding: 0, departments: 5 }
    if (path.startsWith('/api/attendance/stats')) return { total_employees: 4, present: 2, absent: 1, elsewhere: 1, avg_hours: 6, date: '' }
    if (path.startsWith('/api/attendance/live')) return [{ id: 4, full_name: 'Dev Rao', clock_in: '08:00:00', clock_out: '', total_hours: 0, site: 'J2 Bridge', elsewhere: true }]
    if (path.startsWith('/api/attendance/by-site')) return { fenced_sites: 2, sites: [{ job_id: 7, project: 'J1 Tower', people: [] }, { job_id: 8, project: 'J2 Bridge', people: [] }], elsewhere: [{ employee: 'Eve', clock_in: '09:00:00' }], summary: {} }
    return []
  },
}))

import AttendancePage from '@/features/attendance/AttendancePage'
import EmployeesPage from './EmployeesPage'

const mount = (page: React.ReactNode, url: string) => render(<MemoryRouter initialEntries={[url]}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{page}</QueryClientProvider></MemoryRouter>)
beforeEach(() => { asked.length = 0 })

describe('The site filter on the People pages', () => {
  it('keeps the employees put on the site, and the cards count them', async () => {
    const user = userEvent.setup()
    mount(<EmployeesPage />, '/people/employees')
    expect(await screen.findByText('Chitra Nair')).toBeTruthy()
    await screen.findByRole('option', { name: 'J2 Bridge (closed)' })
    await user.selectOptions(screen.getByLabelText('Site'), '7')
    await waitFor(() => expect(screen.queryByText('Chitra Nair')).toBeNull())
    expect(screen.getByText('Ben Das')).toBeTruthy()
    expect(screen.getByText('Dev Rao')).toBeTruthy()
    const card = screen.getAllByText('Employees').map((e) => e.closest('.card-lit')).find(Boolean) as HTMLElement
    expect(within(card).getByText('2')).toBeTruthy()
    await user.selectOptions(screen.getByLabelText('Site'), 'none')
    expect(await screen.findByText('Chitra Nair')).toBeTruthy()
    expect(screen.queryByText('Ben Das')).toBeNull()
  })

  it('narrows today to the site, says who is in elsewhere, and stays while the tab changes', async () => {
    const user = userEvent.setup()
    mount(<AttendancePage />, '/people/attendance?site=7')
    expect(await screen.findByText(/1 person on this site clocked in somewhere else today/)).toBeTruthy()
    expect(await screen.findByText('Clocked in at J2 Bridge')).toBeTruthy()
    const today = within(screen.getByRole('region', { name: 'Today by site' }))
    expect(today.getByText('J1 Tower')).toBeTruthy()
    expect(today.queryByText('J2 Bridge')).toBeNull()
    expect(today.queryByText(/Eve/)).toBeNull()
    await user.click(screen.getByRole('tab', { name: 'History' }))
    await waitFor(() => expect(asked).toContain('/api/attendance?site=7'))
    await user.click(screen.getByRole('tab', { name: 'Overtime' }))
    await waitFor(() => expect(asked).toContain('/api/attendance/overtime/logs?site=7'))
    await waitFor(() => expect([...screen.getByLabelText('Employee').querySelectorAll('option')].map((o) => o.textContent)).toEqual(['Choose an employee', 'Ben Das', 'Dev Rao']))
  })

  it('asks for everybody when no site is chosen', async () => {
    mount(<AttendancePage />, '/people/attendance')
    await waitFor(() => expect(asked).toEqual(expect.arrayContaining(['/api/attendance/stats', '/api/attendance/live'])))
  })
})
