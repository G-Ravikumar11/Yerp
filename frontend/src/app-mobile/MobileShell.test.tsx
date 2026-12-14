import { render, screen, act } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/session', async (orig) => ({
  ...(await orig<typeof import('@/lib/session')>()),
  useSession: () => ({ isLoading: false, isAnonymous: false, error: null, user: { type: 'employee', name: 'Dk' }, can: () => false, masterOr: () => false }),
}))
vi.mock('@/api/approvals', () => ({ useInbox: () => ({ data: { mine: 0 } }) }))
vi.mock('@/lib/glassTabBar', () => ({ useNativeTabBar: () => ({ webBar: false, height: 0 }) }))
vi.mock('@/lib/mobile', () => ({ markScreensGood: vi.fn(), registerPush: vi.fn(async () => undefined) }))
vi.mock('@/lib/blocked', () => ({ REFUSED_TEXT: '', useRefusedNotOffline: () => false }))
vi.mock('@/lib/deepLink', () => ({ attachNavigator: () => () => undefined }))
vi.mock('./AddSheet', () => ({ AddSheet: () => null }))
vi.mock('./TabBar', () => ({ TabBar: () => null }))

import { ApiError } from '@/lib/api'
import { pageFor, useErrorPage } from '@/stores/errorPage'
import MobileShell from './MobileShell'

function Elsewhere() {
  const go = useNavigate()
  return <button onClick={() => go('/more')}>Elsewhere</button>
}

function mount() {
  const qc = new QueryClient()
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/']}>
        <Routes><Route element={<MobileShell />}><Route index element={<Elsewhere />} /><Route path="more" element={<p>Menu</p>} /></Route></Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const fail = (err: unknown) => act(() => { useErrorPage.getState().show(pageFor(err)!) })

beforeEach(() => useErrorPage.getState().clear())

describe('a press that fails in the phone app', () => {
  it('says so, with the server\'s own words, when the server turns it away', async () => {
    mount()
    await fail(new ApiError(403, 'You are 222.2 km from JOB-0004 Device Key Test Site. You can only clock in at your own site.', 'YE-ACCESS-01'))
    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText(/222\.2 km from JOB-0004/)).toBeTruthy()
  })

  it.each([
    ['a server fault', new ApiError(500, 'x', 'YE-SRV-01'), 'Something broke'],
    ['a busy server', new ApiError(503, 'x', 'YE-BUSY-01'), 'Server busy'],
    ['no connection', new TypeError('Failed to fetch'), 'No connection'],
  ])('says so for %s', async (_what, err, title) => {
    mount()
    await fail(err)
    expect(await screen.findByText(title)).toBeTruthy()
  })

  it('closes with Go back, and when the person goes to another screen', async () => {
    const user = userEvent.setup()
    mount()
    await fail(new ApiError(503, 'x', 'YE-BUSY-01'))
    await user.click(await screen.findByRole('button', { name: /Go back/ }))
    expect(screen.queryByRole('alert')).toBeNull()
    await fail(new ApiError(503, 'x', 'YE-BUSY-01'))
    await user.click(screen.getByRole('button', { name: 'Elsewhere' }))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.getByText('Menu')).toBeTruthy()
  })
})
