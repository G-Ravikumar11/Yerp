import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
vi.mock('@/lib/api', () => ({ get: (u: string) => get(u), post: vi.fn(), put: vi.fn(), ApiError: class extends Error {} }))

import { useClockGate } from './phone'

const gate = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderHook(() => useClockGate(), { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> })
}

const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'
const LAPTOP = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
const asBrowser = (agent: string) => vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(agent)

describe('which clock a person gets', () => {
  beforeEach(() => {
    get.mockReset()
    vi.restoreAllMocks()
    asBrowser(IPHONE)
  })

  it('keeps the ordinary clock while the switch is off', async () => {
    get.mockResolvedValue({ status: 'none', signed_only: false })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('plain'))
  })

  it('holds back a person with no approved phone once the switch is on', async () => {
    get.mockResolvedValue({ status: 'none', signed_only: true })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('blocked'))
  })

  it('still lets an iPhone be set up while the switch is off', async () => {
    get.mockResolvedValue({ status: 'none', signed_only: false })
    const { result } = gate()
    await waitFor(() => expect(result.current).toMatchObject({ state: 'plain', offer: { setup: true } }))
  })

  it('uses an approved passkey either way', async () => {
    get.mockResolvedValue({ status: 'APPROVED', kind: 'passkey', signed_only: false })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('passkey'))
  })

  it('shows no clock on the website on a computer or an Android browser', async () => {
    asBrowser(LAPTOP)
    get.mockResolvedValue({ status: 'APPROVED', kind: 'passkey', signed_only: false })
    const { result } = gate()
    await waitFor(() => expect(result.current).toMatchObject({ state: 'blocked', title: 'Clock in from your phone' }))
  })

  it('keeps the plain clock on any website for somebody who clocks in anywhere', async () => {
    asBrowser(LAPTOP)
    get.mockResolvedValue({ status: 'none', signed_only: true, anywhere: true })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('plain'))
  })
})
