import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

const con = (id: number, company_name: string, job_ids: number[], registration_status = 'APPROVED') => ({ id, company_name, vendor_code: `IV00${id}`, registration_status, pan: '', gst_number: '', nature_of_work: '', job_ids })
const CONTRACTORS = [con(1, 'Naba Barman', [8]), con(2, 'Alok Maiti', [8, 9]), con(3, 'Ravi Works', [9]), con(4, 'Not Yet Signed', [8], 'PENDING')]
const post = vi.fn(async (_url: string, _body: unknown) => ({ order: { id: 31 } }))
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) =>
    url === '/api/wo/vocabulary'
      ? { jobs: [{ id: 8, number: 'YIP-ICONICA-001', name: 'Iconica' }, { id: 9, number: 'YIP-KOK-002', name: 'Kokapet' }], uoms: [] }
      : url === '/api/wo/business-units'
        ? { business_units: [{ id: 1 }] }
        : url === '/api/wo/contractors'
          ? { contractors: CONTRACTORS, summary: {} }
          : { boqs: [] },
  ),
  post: (url: string, body: unknown) => post(url, body),
}))

import { NewOrderModal } from './NewOrderModal'

const mount = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <NewOrderModal open onOpenChange={() => {}} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
const names = (select: HTMLElement) => [...(select as HTMLSelectElement).options].filter((o) => o.value).map((o) => o.text)

describe('A new work order: the project first, then its sub contractors', () => {
  it('asks for the project first and lists only the contractors on it', async () => {
    const user = userEvent.setup()
    mount()
    const project = await screen.findByRole('combobox', { name: 'Project' })
    const contractor = screen.getByRole('combobox', { name: /Sub contractor/ })
    expect(project.compareDocumentPosition(contractor) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()   // project above
    expect((contractor as HTMLSelectElement).disabled).toBe(true)
    await screen.findByRole('option', { name: 'YIP-ICONICA-001 Iconica' })
    await user.selectOptions(project, '8')
    expect(names(contractor)).toEqual(['Naba Barman (IV001)', 'Alok Maiti (IV002)'])     // not Ravi (Kokapet), not the unsigned one
    await user.selectOptions(contractor, '2')
    await user.selectOptions(project, '9')
    expect((contractor as HTMLSelectElement).value).toBe('2')                              // Alok is on Kokapet too
    expect(names(contractor)).toEqual(['Alok Maiti (IV002)', 'Ravi Works (IV003)'])
    await user.click(screen.getByRole('button', { name: 'Open the draft' }))
    expect(post.mock.calls.at(-1)![1]).toMatchObject({ contractor_id: 2, job_id: 9 })
  })

  it('lets someone new to the project be chosen, and lists everybody when there is no project yet', async () => {
    const user = userEvent.setup()
    mount()
    const project = await screen.findByRole('combobox', { name: 'Project' })
    await screen.findByRole('option', { name: 'YIP-ICONICA-001 Iconica' })
    const contractor = screen.getByRole('combobox', { name: /Sub contractor/ })
    await user.selectOptions(project, '9')
    await user.click(screen.getByRole('checkbox', { name: /Show every registered sub contractor/ }))
    expect(names(contractor)).toHaveLength(3)
    await user.selectOptions(project, 'none')
    expect(names(contractor)).toEqual(['Naba Barman (IV001)', 'Alok Maiti (IV002)', 'Ravi Works (IV003)'])
    await user.selectOptions(contractor, '1')
    await user.click(screen.getByRole('button', { name: 'Open the draft' }))
    expect(post.mock.calls.at(-1)![1]).toMatchObject({ contractor_id: 1, job_id: null })
  })
})
