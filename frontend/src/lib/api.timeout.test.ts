import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from './api'

/** A read the server never answers is given up on, so a screen can retry it and then say so; a save is never cut off. */
describe('api read timeout', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  /** A fetch that never answers on its own, but ends when it is aborted, as a real one does. */
  const hanging = () =>
    vi.fn((_url: string, init?: RequestInit) => new Promise<Response>((_resolve, reject) => {
      init?.signal?.addEventListener('abort', () => reject(new DOMException('The operation was aborted.', 'AbortError')))
    }))

  it('gives up on a read that is not answered in 45 seconds', async () => {
    const fetchMock = hanging()
    vi.stubGlobal('fetch', fetchMock)
    const result = api('/api/work-orders').then(() => 'answered', (e: Error) => e.name)
    await vi.advanceTimersByTimeAsync(44_000)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(await result).toBe('AbortError')
  })

  it('answers a read that arrives in time, and clears its timer', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ ok: 1 }), { status: 200 })))
    await expect(api<{ ok: number }>('/api/work-orders')).resolves.toEqual({ ok: 1 })
    expect(vi.getTimerCount()).toBe(0)
  })

  it('does not put a time limit on a save', async () => {
    const fetchMock = hanging()
    vi.stubGlobal('fetch', fetchMock)
    void api('/api/work-orders', { method: 'POST', body: { a: 1 } }).catch(() => undefined)
    await vi.advanceTimersByTimeAsync(120_000)
    expect(fetchMock.mock.calls[0][1]?.signal).toBeUndefined()
  })
})
