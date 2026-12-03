import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
vi.mock('@/lib/api', () => ({ get: (u: string) => get(u), post: vi.fn(), put: vi.fn(), ApiError: class extends Error {} }))
// An installed Android app from before the phone key: native, with no DeviceKey plugin in it.
vi.mock('@capacitor/core', () => ({ Capacitor: { isNativePlatform: () => true, getPlatform: () => 'android', isPluginAvailable: () => false }, registerPlugin: () => ({}), WebPlugin: class {} }))

import { useClockGate } from './phone'

const gate = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderHook(() => useClockGate(), { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> })
}

describe('an older Android app', () => {
  beforeEach(() => { get.mockReset() })

  it('does not say it must be updated before the server has answered', () => {
    get.mockReturnValue(new Promise(() => {}))
    expect(gate().result.current.state).toBe('loading')
  })

  it('keeps the ordinary clock when the phone check cannot be made: the server decides the punch', async () => {
    get.mockRejectedValue(new Error('no answer'))
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('plain'))
  })

  it('keeps the ordinary clock while the switch is off', async () => {
    get.mockResolvedValue({ status: 'none', signed_only: false })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('plain'))
  })

  it('says why, once the server says the switch is on', async () => {
    get.mockResolvedValue({ status: 'none', signed_only: true })
    const { result } = gate()
    await waitFor(() => expect(result.current).toMatchObject({ state: 'blocked', title: 'Update the Y ERP app', text: expect.stringContaining('switched on') }))
  })
})
