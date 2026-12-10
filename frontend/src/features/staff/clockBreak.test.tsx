import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

// A break needs no phone: the buttons must be there whatever the phone rule is showing in place of Clock in and out.
const sent: string[] = []
let phone: Record<string, unknown> = {}
let clock: Record<string, unknown> = {}

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => {
    if (url === '/api/employee/device') return phone
    if (url === '/api/employee/attendance/today') return clock
    if (url === '/api/employee/jobs') return { jobs: [] }
    return { clock: { in: '', out: '', site: '' } }
  }),
  post: vi.fn(async (url: string) => { sent.push(url); return { message: 'ok' } }),
}))

import { ClockPanel } from '@/app-mobile/ClockPanel'
import { ClockCard } from './ClockCard'

const passkey = { status: 'APPROVED', kind: 'passkey', signed_only: false }
const noPhone = { status: 'none', signed_only: true }

function mount(node: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter>{node}</MemoryRouter></QueryClientProvider>)
}

// These screens are an iPhone's: the website clocks staff in on an iPhone only.
beforeEach(() => {
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)')
  sent.length = 0
  clock = { clocked_in: true, clock_in: '09:00:00', elapsed_seconds: 60 }
})

describe.each([
  ['the phone layout', <ClockPanel />, 'Break'],
  ['the website', <ClockCard />, 'Take a break'],
])('breaks on %s', (_where, node, label) => {
  it.each([['an approved iPhone', passkey], ['no approved phone once the switch is on', noPhone]])('can be taken with %s', async (_who, me) => {
    phone = me
    mount(node)
    await userEvent.setup().click(await screen.findByRole('button', { name: label }))
    expect(sent).toEqual(['/api/employee/attendance/break-start'])
  })

  it('can be ended with an approved iPhone', async () => {
    phone = passkey
    clock = { ...clock, is_on_break: true }
    mount(node)
    await userEvent.setup().click(await screen.findByRole('button', { name: 'End break' }))
    expect(sent).toEqual(['/api/employee/attendance/break-stop'])
  })

  it('is not offered before clocking in', async () => {
    phone = passkey
    clock = { clocked_in: false }
    mount(node)
    await screen.findByRole('button', { name: /Clock in with Face ID/ })
    expect(screen.queryByRole('button', { name: label })).toBeNull()
  })
})
