import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const get = vi.fn()
const post = vi.fn(async () => ({ status: 'PENDING' }))
vi.mock('@/lib/api', () => ({ get: (u: string) => get(u), post: (...a: unknown[]) => (post as (...x: unknown[]) => unknown)(...a), put: vi.fn(), ApiError: class extends Error {} }))
vi.mock('@capacitor/core', () => ({ Capacitor: { isNativePlatform: () => true, getPlatform: () => 'android', isPluginAvailable: () => true }, registerPlugin: () => ({}), WebPlugin: class {} }))
vi.mock('@capacitor/app', () => ({ App: { getInfo: async () => ({ version: '1.0' }) } }))
let key = { hasKey: false, invalidated: false, deviceSecure: true, canAuthenticate: true, deviceId: 'new-phone', publicKey: 'AAAA' }
vi.mock('@/lib/deviceKey', () => ({
  deviceKeyAvailable: () => true, androidAppNeedsUpdate: () => false,
  keyStatus: async () => key, makeKey: async () => { key = { ...key, hasKey: true } },
  clockText: () => '', signText: async () => '', unlockMessage: () => '',
}))

import { useClockGate } from './phone'

const gate = () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return renderHook(() => useClockGate(), { wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider> })
}
const signedOnly = { signed_only: true }

describe('a person who signs in on a phone that is not their registered one', () => {
  beforeEach(() => { get.mockReset(); post.mockClear(); key = { hasKey: false, invalidated: false, deviceSecure: true, canAuthenticate: true, deviceId: 'new-phone', publicKey: 'AAAA' } })

  it('is told so, and is not sent to the Master behind their back', async () => {
    get.mockResolvedValue({ status: 'APPROVED', kind: 'android_key', device_id: 'old-phone', ...signedOnly })
    const { result } = gate()
    await waitFor(() => expect(result.current).toMatchObject({ state: 'blocked', title: 'This is not your registered phone', action: { label: 'I changed my phone', askWhy: 'Why is your phone changing?' } }))
    await new Promise((r) => setTimeout(r, 50))
    expect(post).not.toHaveBeenCalled()
  })

  it('sends the request, with the reason, only when they ask', async () => {
    get.mockResolvedValue({ status: 'APPROVED', kind: 'android_key', device_id: 'old-phone', ...signedOnly })
    const { result } = gate()
    await waitFor(() => expect(result.current.state).toBe('blocked'))
    if (result.current.state === 'blocked') result.current.action?.run('My old phone broke')
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/employee/device/register', expect.objectContaining({ device_id: 'new-phone', note: 'My old phone broke' })))
  })

  it('tells the server which phone it is, so an app put on again is not taken for a new phone', async () => {
    key = { ...key, hardwareId: 'abc123' } as typeof key
    get.mockResolvedValue({ status: 'none', ...signedOnly })
    gate()
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/employee/device/register', expect.objectContaining({ hardware_id: 'abc123' })))
  })

  it('still sets up by itself the very first time, when the server has no phone for them', async () => {
    get.mockResolvedValue({ status: 'none', ...signedOnly })
    gate()
    await waitFor(() => expect(post).toHaveBeenCalledWith('/api/employee/device/register', expect.not.objectContaining({ note: expect.anything() })))
  })
})
