import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

let me = { type: 'owner', edits: true }
vi.mock('@/lib/session', async (real) => ({
  ...(await real<typeof import('@/lib/session')>()),
  useSession: () => ({ user: { type: me.type }, can: () => me.edits, masterOr: () => me.edits, isHrOrMaster: me.edits }),
}))
const calls: { method: string; path: string; body?: unknown }[] = []
const base = { code: '', role: '', role_label: '', level: '', level_label: '', department_id: null, department: 'Projects', access: 'staff', access_label: 'Staff', status: 'active', can_sign_in: true, flags: [], suggested: null, vacant_boss: '' }
const PEOPLE = [
  { ...base, id: 1, name: 'Asha Rao', title: 'Head', rank: 5, reports_to: null, parent: null, site_ids: [], works_on: null },
  { ...base, id: 2, name: 'Ben Das', title: 'Manager', rank: 3, reports_to: 1, parent: 1, site_ids: [7], works_on: [7] },
  { ...base, id: 3, name: 'Chitra Nair', title: '', rank: 1, reports_to: null, parent: null, site_ids: [], works_on: null, flags: ['no_manager'], suggested: 2 },
]
const answer = (path: string): unknown => {
  if (path === '/api/org-chart') return {
    master: { name: 'Owner', company: 'Co', own_ids: [] }, people: PEOPLE, vacant: [], total_employees: 3, designations: [{ code: 'eng', label: 'Engineer', level: 'L9' }],
    sites: [{ id: 7, number: 'J1', name: 'Tower', status: 'in_progress', live: true, manager_id: null, manager_left: false }],
    gaps: [{ key: 'no_manager', title: 'No manager set', detail: 'By access level.', people: [3], sites: [] }],
  }
  if (path.startsWith('/api/org-chart/approvals')) return { job_id: null, kinds: [{ kind: 'purchase_order', label: 'Purchase order', climbs: true, right: 'bills.approve', right_label: 'Approve costs', holders: [2], notes: [],
    routes: [{ raised_by: [3], steps: [{ people: [2], master: false, note: '' }, { people: [], master: true, note: '' }] }] }] }
  if (path === '/api/org-chart/waiting') return { counts: { 2: 4 } }
  if (path.startsWith('/api/org-chart/waiting')) return { items: [{ key: 'a', kind: 'step', kind_label: 'Purchase order', number: 'PO-9', party: 'Steel Co', project: '', amount: 500, raised_by: '', since: '' }] }
  if (path === '/api/hr/levels') return { portals: [], levels: [], areas: [], permissions: [{ key: 'bills.approve', group: '', label: 'Approve costs' }], permission_roles: [{ code: 'staff', label: 'Staff', rank: 1, description: 'L4 - Site work.', permissions: ['self.service'] }],
    roles: [{ code: 'eng', label: 'Engineer', level: 'L9', reports_to: null, department: '' }] }
  if (path === '/api/departments') return []
  const id = Number(path.match(/employees\/(\d+)/)?.[1])
  const p = PEOPLE.find((x) => x.id === id)
  return { ...p, full_name: p?.name, manager_name: 'Ben Das', permission_role: 'staff', permissions: ['self.service'], extra_permissions: [], denied_permissions: [], site_names: [], all_sites: true, message: 'Saved' }
}
vi.mock('@/lib/api', async (real) => ({
  ...(await real<typeof import('@/lib/api')>()),
  get: async (path: string) => answer(path),
  put: async (path: string, body: Record<string, unknown>) => { calls.push({ method: 'put', path, body }); return { ...(answer(path) as object), ...body } },
}))

import OrgChartPage from './OrgChartPage'

const mount = (url = '/people/org-chart') => render(
  <MemoryRouter initialEntries={[url]}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><OrgChartPage /></QueryClientProvider></MemoryRouter>)

beforeEach(() => {
  me = { type: 'owner', edits: true }
  calls.length = 0
  window.matchMedia = ((q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} })) as unknown as typeof window.matchMedia
})

describe('The organization chart', () => {
  it('draws the line with what is missing and what waits on each', async () => {
    mount()
    expect(await screen.findByRole('button', { name: /Asha Rao, Head/ })).toBeTruthy()
    expect(within(screen.getByRole('button', { name: /Chitra Nair, no designation/ })).getByText('No manager set')).toBeTruthy()
    expect(await screen.findByText('4 waiting')).toBeTruthy()
  })

  it('folds a team away, and a search opens the way to them again', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: 'Hide the 1 under Asha Rao' }))
    expect(screen.queryByRole('button', { name: /Ben Das/ })).toBeNull()
    await user.type(screen.getByRole('searchbox'), 'ben')
    expect(screen.getByRole('button', { name: /Ben Das/ })).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('1 of 1')
  })

  it('changes a manager on the person’s own record, leaving out what was not touched and anybody under them', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?person=1')
    await user.click(await screen.findByRole('button', { name: 'Change' }))
    const boss = await screen.findByLabelText('Reports to')
    expect([...boss.querySelectorAll('option')].map((o) => o.textContent)).not.toContain('Ben Das · Manager')
    await user.selectOptions(boss, '3')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(calls).toEqual([{ method: 'put', path: '/api/employees/1', body: { reports_to: 3 } }]))
  })

  it('says a first site narrows somebody before putting them on it', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=sites')
    await user.selectOptions(await screen.findByLabelText('Put somebody on this site'), '3')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    expect(await screen.findByText(/After this they see only this site/)).toBeTruthy()
    expect(calls).toEqual([])
    await user.click(screen.getByRole('button', { name: 'Put on this site' }))
    await waitFor(() => expect(calls[0]).toEqual({ method: 'put', path: '/api/employees/3', body: { site_ids: [7] } }))
  })

  it('shows who signs in order, and lets somebody approve by the one right behind it', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=approvals')
    const row = (await screen.findByRole('button', { name: /^Ben Das/ })).closest('ol')!
    expect([...row.querySelectorAll(':scope > li')].map((l) => l.textContent)).toEqual(['Ben Das · Manager', 'Master'])
    await user.click(screen.getByRole('button', { name: 'Who may approve: Purchase order' }))
    await user.selectOptions(await screen.findByLabelText('Let somebody else approve'), '3')
    await user.click(screen.getByRole('button', { name: 'Add' }))
    await waitFor(() => expect(calls).toEqual([{ method: 'put', path: '/api/employees/3/permissions', body: { permission_role: 'staff', permissions: ['self.service', 'bills.approve'] } }]))
  })

  it('offers the manager the system would choose for each gap', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=gaps')
    await user.click(await screen.findByRole('button', { name: 'Report to Ben Das' }))
    await waitFor(() => expect(calls[0]).toMatchObject({ path: '/api/employees/3', body: { reports_to: 2 } }))
  })

  it('only shows it to the MD: nothing to change', async () => {
    me = { type: 'employee', edits: false }
    mount('/people/org-chart?person=2')
    expect(await screen.findByText('What they approve')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Change' })).toBeNull()
  })
})
