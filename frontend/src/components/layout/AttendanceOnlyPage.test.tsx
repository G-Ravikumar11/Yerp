import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/session', async (orig) => ({
  ...(await orig<typeof import('@/lib/session')>()),
  useSession: () => ({ isLoading: false, isAnonymous: false, error: null, user: { type: 'employee', name: 'Ramu K', attendanceOnly: true } }),
}))
vi.mock('@/lib/mobile', () => ({ markScreensGood: vi.fn(), registerPush: vi.fn(async () => undefined), forgetPush: vi.fn(async () => undefined) }))
vi.mock('@/features/staff/ClockCard', () => ({ ClockCard: () => <p>Clock in</p> }))
vi.mock('@/features/staff/PhonePage', () => ({ default: () => <p>Set up this iPhone</p> }))
vi.mock('./Sidebar', () => ({ Sidebar: () => <nav>Sidebar</nav>, SIDEBAR_COLLAPSED: 64, SIDEBAR_WIDTH: 240 }))
vi.mock('./Topbar', () => ({ Topbar: () => <div>Topbar</div> }))

import { AppShell } from './AppShell'

describe('somebody kept for attendance only, on the website', () => {
  it('sees the clock and their phone set-up, and none of the rest', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter initialEntries={['/projects']}>
          <Routes><Route element={<AppShell />}><Route path="projects" element={<p>Projects</p>} /></Route></Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect(screen.getByText('Ramu K')).toBeTruthy()
    expect(screen.getByText('Clock in')).toBeTruthy()
    expect(screen.getByText('Set up this iPhone')).toBeTruthy()
    expect(screen.getByRole('button', { name: /sign out/i })).toBeTruthy()
    expect(screen.queryByText('Projects')).toBeNull()
    expect(screen.queryByText('Sidebar')).toBeNull()
  })
})
