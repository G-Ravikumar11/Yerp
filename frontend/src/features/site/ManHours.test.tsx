import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ManHours, clock } from './ManHours'
import { ContentProvider, contentFrom } from './siteContent'

const answer = (body: Record<string, unknown>) => vi.fn(async () => ({ ok: true, json: async () => body }))
const show = (published: Record<string, unknown> = {}) => render(<ContentProvider value={contentFrom(published)}><ManHours /></ContentProvider>)
/** Lets the fetch and its .then()s settle under fake timers. */
const settle = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve() })

beforeEach(() => { vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] }) })
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('The live safe man-hours counter', () => {
  it('writes hours in Indian grouping, then minutes and seconds', () => {
    expect(clock(241600.5)).toEqual({ whole: '2,41,600', rest: '30:00' })
    expect(clock(12.0125)).toEqual({ whole: '12', rest: '00:45' })
  })

  it('counts on each second at one hour an hour for each person at work', async () => {
    vi.setSystemTime(new Date('2026-12-08T10:00:00'))
    const fetch = answer({ hours: 241600, per_hour: 4 })
    vi.stubGlobal('fetch', fetch)
    show()
    await settle()
    expect(fetch).toHaveBeenCalledWith('/api/public/safe-man-hours')
    expect(screen.getByLabelText('2,41,600 man-hours').textContent).toBe('2,41,600:00:00')
    expect(screen.getByText('Safe man-hours without a lost-time incident')).toBeTruthy()
    expect(screen.getByText('Counting live from attendance and site diaries')).toBeTruthy()
    act(() => { vi.advanceTimersByTime(15 * 60 * 1000) })                 // a quarter of an hour, four people: one hour
    expect(screen.getByLabelText('2,41,601 man-hours').textContent).toBe('2,41,601:00:00')
  })

  it('stands still with nobody at work, and never goes back', async () => {
    vi.setSystemTime(new Date('2026-12-08T10:00:00'))
    const fetch = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ hours: 150000.5, per_hour: 0 }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ hours: 150000, per_hour: 0 }) })
    vi.stubGlobal('fetch', fetch)
    show()
    await settle()
    expect(screen.getByText('From attendance and site diaries')).toBeTruthy()
    act(() => { vi.advanceTimersByTime(60 * 1000) })                       // fetched again a minute on: a little lower
    await settle()
    expect(fetch).toHaveBeenCalledTimes(2)
    expect(screen.getByLabelText('1,50,000 man-hours').textContent).toBe('1,50,000:30:00')
  })

  it('is left off until the hours pass the level set in Settings -> Website, and when the server cannot be reached', async () => {
    vi.stubGlobal('fetch', answer({ hours: 50000, per_hour: 3 }))
    const { container, unmount } = show({ options: { safeHoursFrom: 100000 } })
    await settle()
    expect(container.textContent).toBe('')
    unmount()
    vi.stubGlobal('fetch', vi.fn(async () => { throw new Error('offline') }))
    const again = show({ options: { safeHoursFrom: 0 } })
    await settle()
    expect(again.container.textContent).toBe('')
  })
})
