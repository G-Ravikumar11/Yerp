import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'
import type { Vendor } from '@/api/vendors'

const asked: string[] = []
let type = 'owner'
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => { asked.push(url); return { jobs: [{ id: 1, number: 'YIP-ICONICA-001', name: 'Iconica Capitol' }, { id: 2, number: 'APT-002', name: 'Nuzividu' }] } }),
}))
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: () => true, user: { type } }) }))

import { VendorFormModal } from './VendorFormModal'

const mount = (vendor: Partial<Vendor> | null = null) =>
  render(<QueryClientProvider client={new QueryClient()}><VendorFormModal open onOpenChange={() => {}} vendor={vendor as Vendor | null} /></QueryClientProvider>)
const box = () => screen.getByLabelText('Project (optional)') as HTMLSelectElement
beforeEach(() => { asked.length = 0; type = 'owner' })

it('offers the projects to choose from, and keeps the number of the one chosen', async () => {
  mount()
  await screen.findByRole('option', { name: 'YIP-ICONICA-001 - Iconica Capitol' })
  expect(box().value).toBe('')
  await userEvent.selectOptions(box(), 'APT-002 - Nuzividu')
  expect(box().value).toBe('APT-002')
})

it('keeps a project typed on an older form', async () => {
  mount({ id: 7, vendor_code: 'IV0007', company_name: 'M/s Rao', registered_project: 'ICONICA' })
  await screen.findByRole('option', { name: 'APT-002 - Nuzividu' })
  expect(box().value).toBe('ICONICA')
})

it('asks a member of staff for the projects they work on', async () => {
  type = 'employee'
  mount()
  await screen.findByRole('option', { name: 'APT-002 - Nuzividu' })
  expect(asked).toEqual(['/api/employee/jobs'])
})
