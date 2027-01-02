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
const base = { code: '', role: '', role_label: '', level: '', level_label: '', department_id: null, department: 'Projects', access: 'staff', access_label: 'Staff', status: 'active', can_sign_in: true, flags: [], suggested: null, vacant_boss: '', phone: '', email: '', today: '' }
const PEOPLE = [
  { ...base, id: 1, name: 'Asha Rao', title: 'Head', rank: 5, head_office: true, reports_to: null, parent: null, site_ids: [], works_on: null },
  { ...base, id: 2, name: 'Ben Das', title: 'Manager', rank: 3, reports_to: 1, parent: 1, site_ids: [7], works_on: [7], phone: '98480 12345', today: 'leave', department_id: 5 },
  { ...base, id: 3, name: 'Chitra Nair', title: '', rank: 1, reports_to: null, parent: null, site_ids: [], works_on: null, flags: ['no_manager'], suggested: 2, vacant_boss: 'lead' },
]
const answer = (path: string): unknown => {
  if (path === '/api/org-chart') return {
    master: { name: 'Owner', company: 'Co', own_ids: [] }, people: PEOPLE, departments: [{ id: 5, name: 'Projects', color: '#123456' }], vacant: [{ code: 'lead', label: 'Site Lead', level: 'L8', department: '', above: 'Head', people: [3] }], total_employees: 3, designations: [{ code: 'eng', label: 'Engineer', level: 'L9' }],
    sites: [{ id: 7, number: 'J1', name: 'Tower', status: 'in_progress', live: true, manager_id: null, manager_left: false }],
    gaps: [{ key: 'no_manager', title: 'No manager set', detail: 'By access level.', people: [3], sites: [] }],
  }
  if (path.startsWith('/api/org-chart/approvals')) return { job_id: null, kinds: [{ kind: 'purchase_order', label: 'Purchase order', climbs: true, right: 'bills.approve', right_label: 'Approve costs', holders: [2], notes: [],
    routes: [{ raised_by: [3], steps: [{ people: [2], master: false, note: '' }, { people: [], master: true, note: '' }] }] }] }
  if (path === '/api/org-chart/waiting') return { counts: { 2: 4, 0: 1 }, oldest: { 2: '2020-01-01' } }
  if (path === '/api/org-chart/flows') return { flows: [], standard: ['pm', 'ho_qs', 'ho_coordinator'], budget_standard: ['ho_coordinator'], md: 1, kinds: [{ kind: 'bill', label: 'Bill' }, { kind: 'project_budget', label: 'Project budget' }], posts: [{ code: 'pm', label: 'Site project manager', holder: null }, { code: 'ho_qs', label: 'HO QS', holder: 1 }, { code: 'ho_coordinator', label: 'HO Coordinator', holder: 2 }], saved: true, needs: [], message: 'Workflow saved.' }
  if (path === '/api/org-chart/changes') return { changes: [{ id: 1, at: '2027-01-02 10:30:00', by: 'Master', who: 'Ben Das', what: '', detail: 'Reports to Asha Rao, was nobody', person: 2 }] }
  if (path.startsWith('/api/org-chart/waiting')) return { items: [{ key: 'a', kind: 'step', kind_label: 'Purchase order', number: 'PO-9', party: 'Steel Co', project: '', amount: 500, raised_by: '', since: '' }] }
  if (path === '/api/hr/levels') return { portals: [], levels: [], areas: [], permissions: [{ key: 'bills.approve', group: '', label: 'Approve costs' }], permission_roles: [{ code: 'staff', label: 'Staff', rank: 1, description: 'L4 - Site work.', permissions: ['self.service'] }],
    roles: [{ code: 'eng', label: 'Engineer', level: 'L9', reports_to: null, department: '' }] }
  if (path === '/api/departments') return [{ id: 5, name: 'Projects', employees: [], site_ids: [] }]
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
    expect(screen.getByRole('img', { name: 'On leave today' })).toBeTruthy()
  })

  it('shows head office on its own, and puts somebody in it', async () => {
    const user = userEvent.setup()
    mount()
    const ho = within(await screen.findByRole('region', { name: 'Head office' }))
    expect(ho.getByRole('button', { name: /^AR.*Asha Rao|Asha Rao.*Head$/ })).toBeTruthy()
    await user.selectOptions(ho.getByLabelText('Add somebody to head office'), '2')
    await waitFor(() => expect(calls).toContainEqual({ method: 'put', path: '/api/org-chart/head-office', body: { employee_id: 2, on: true } }))
  })

  it('changes who signs by the boxes of the workflow, and saves the order drawn', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=workflow')
    await user.click(await screen.findByRole('button', { name: 'Take out Site project manager' }))
    await user.click(screen.getByRole('button', { name: 'HO Coordinator earlier' }))
    await user.click(screen.getByRole('button', { name: /Arrow from HO Coordinator/ }))
    await user.selectOptions(await screen.findByLabelText('Post or person'), '3')
    await user.click(screen.getByRole('button', { name: 'Put them next' }))
    await user.click(screen.getByRole('button', { name: 'Save workflow' }))
    await waitFor(() => expect(calls.at(-1)).toEqual({ method: 'put', path: '/api/org-chart/flows', body: { kind: '', sender: 0, steps: ['ho_coordinator', 3, 'ho_qs'], move_waiting: true, give_right: false } }))
  })

  it('draws the budget on its own, with the MD after the Master', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=workflow')
    await user.selectOptions(await screen.findByLabelText('Paper'), 'project_budget')
    expect(screen.queryByRole('button', { name: 'Take out HO QS' })).toBeNull()
    expect(screen.getByText('Asha Rao, always last')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Site project manager' }))
    await user.click(screen.getByRole('button', { name: 'Save workflow' }))
    await waitFor(() => expect(calls.at(-1)?.body).toMatchObject({ kind: 'project_budget', steps: ['ho_coordinator', 'pm'] }))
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

  it('sets every manager the system would choose at once, after saying who', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=gaps')
    await user.click(await screen.findByRole('button', { name: 'Set 1 suggested manager' }))
    await user.click(await screen.findByRole('button', { name: 'Set them' }))
    await waitFor(() => expect(calls[0]).toMatchObject({ path: '/api/employees/3', body: { reports_to: 2 } }))
  })

  it('saves each choice in the set-up table, and the same one for everybody ticked', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=gaps')
    expect(await screen.findByRole('progressbar')).toHaveAttribute('aria-valuenow', '2')
    await user.selectOptions(screen.getByLabelText('Designation of Chitra Nair'), 'eng')
    await waitFor(() => expect(calls[0]).toMatchObject({ path: '/api/employees/3', body: { role: 'eng', level: 'L9' } }))
    await user.click(screen.getByRole('checkbox', { name: /Show everybody/ }))
    for (const n of ['Ben Das', 'Chitra Nair']) await user.click(screen.getByRole('checkbox', { name: `Tick ${n}` }))
    const bar = within(screen.getByRole('group', { name: 'Set for everybody ticked' }))
    await user.selectOptions(bar.getByLabelText('Department'), '5')
    await user.selectOptions(bar.getByLabelText('Also put on a site'), '7')
    await user.click(bar.getByRole('button', { name: 'Save for 2 people' }))
    await waitFor(() => expect(calls.slice(1).map((c) => [c.path, c.body])).toEqual([['/api/employees/2', { department_id: 5, site_ids: [7] }], ['/api/employees/3', { department_id: 5, site_ids: [7] }]]))
  })

  it('fills an empty post and gives its people to whoever takes it', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: /^Site Lead/ }))
    await user.selectOptions(await screen.findByLabelText('Who'), '2')
    await user.click(screen.getByRole('button', { name: 'Give them the post' }))
    await waitFor(() => expect(calls.map((c) => [c.path, c.body])).toEqual([['/api/employees/2', { role: 'lead', level: 'L8' }], ['/api/employees/3', { reports_to: 2 }]]))
  })

  it('hands a team over, lifting the new manager when they were in it', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?person=1')
    await user.click(await screen.findByRole('button', { name: 'Hand over their team' }))
    await user.selectOptions(await screen.findByLabelText('New manager'), '2')
    expect(screen.getByText(/Ben Das is in this team/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Hand over' }))
    await waitFor(() => expect(calls.map((c) => [c.path, c.body])).toEqual([['/api/employees/2', { reports_to: null }]]))
  })

  it('shows one department, one team, and how to reach somebody', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?person=2')
    expect((await screen.findByRole('link', { name: 'WhatsApp' })).getAttribute('href')).toBe('https://wa.me/919848012345')
    expect(screen.getByText(/On leave today. Papers/)).toBeTruthy()
    await user.keyboard('{Escape}')
    await user.click(await screen.findByRole('button', { name: /^Projects/ }))
    await waitFor(() => expect(screen.queryByRole('button', { name: /Chitra Nair/ })).toBeNull())
    expect(screen.getByRole('button', { name: /Asha Rao, Head/ })).toBeTruthy()
  })

  it('answers who signs one paper for one person', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=approvals')
    await screen.findByRole('option', { name: 'Purchase order' })
    await user.selectOptions(screen.getByLabelText('Sent by'), '3')
    await user.selectOptions(screen.getByLabelText('Paper'), 'purchase_order')
    expect(within(screen.getByRole('status')).getByRole('button', { name: /^Ben Das/ })).toBeTruthy()
    await user.selectOptions(screen.getByLabelText('Sent by'), '1')
    expect(screen.getByRole('status').textContent).toMatch(/Asha Rao does not send these/)
  })

  it('puts the longest wait first and lists what was changed', async () => {
    const user = userEvent.setup()
    mount('/people/org-chart?tab=waiting')
    expect((await screen.findAllByRole('listitem')).filter((l) => l.textContent?.includes('waiting, the oldest')).map((l) => l.textContent?.includes('Ben Das'))).toEqual([true, false])
    await user.click(screen.getByRole('button', { name: 'Recent changes' }))
    expect(await screen.findByText('Reports to Asha Rao, was nobody')).toBeTruthy()
  })

  it('only shows it to the MD: nothing to change', async () => {
    me = { type: 'employee', edits: false }
    mount('/people/org-chart?person=2')
    expect(await screen.findByText('What they approve')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Change' })).toBeNull()
  })
})
