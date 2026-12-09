import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/session', async (orig) => ({
  ...(await orig<typeof import('@/lib/session')>()),
  useSession: () => ({ isLoading: false, isAnonymous: false, error: null, user: { type: 'employee', name: 'Ramu K', attendanceOnly: true } }),
}))
vi.mock('@/api/approvals', () => ({ useInbox: () => { throw new Error('the approvals inbox is not theirs') } }))
vi.mock('@/lib/mobile', () => ({ markScreensGood: vi.fn(), registerPush: vi.fn(), forgetPush: vi.fn(async () => undefined) }))
vi.mock('./ClockPanel', () => ({ ClockPanel: () => <p>Clock in</p> }))
vi.mock('./PhoneRow', () => ({ PhoneRow: () => <p>This phone</p> }))
vi.mock('./TabBar', () => ({ TabBar: () => <nav>Tabs</nav> }))

import MobileShell from './MobileShell'

function mount(at: string) {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter initialEntries={[at]}>
        <Routes>
          <Route element={<MobileShell />}>
            <Route index element={<p>Home of the full app</p>} />
            <Route path="projects" element={<p>Projects</p>} />
            <Route path="me/phone" element={<p>Phone set-up</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('somebody kept for attendance only, in the phone app', () => {
  it('sees the clock and their phone, and none of the rest', () => {
    mount('/')
    expect(screen.getByText('Ramu K')).toBeTruthy()
    expect(screen.getByText('Clock in')).toBeTruthy()
    expect(screen.getByText('This phone')).toBeTruthy()
    expect(screen.getByRole('button', { name: /sign out/i })).toBeTruthy()
    expect(screen.queryByText('Home of the full app')).toBeNull()
    expect(screen.queryByText('Tabs')).toBeNull()
  })

  it('is taken back to the clock from any other screen', async () => {
    mount('/projects')
    expect(await screen.findByText('Clock in')).toBeTruthy()
    expect(screen.queryByText('Projects')).toBeNull()
  })

  it('can open My Phone to set the phone up', () => {
    mount('/me/phone')
    expect(screen.getByText('Phone set-up')).toBeTruthy()
    expect(screen.getByRole('button', { name: /back/i })).toBeTruthy()
  })
})
