import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@capacitor/core', () => ({ Capacitor: { isNativePlatform: () => true } }))
vi.mock('@/lib/mobile', () => ({ checkWebNow: vi.fn(), refreshWebStatus: vi.fn(async () => undefined) }))
const post = vi.fn()
vi.mock('@/lib/api', () => ({ post: (...a: unknown[]) => post(...a) }))

import { useOtaStatus } from '@/stores/otaStatus'
import { useToasts } from '@/stores/toast'
import { AboutApp } from './AboutApp'

describe('About this app', () => {
  beforeEach(() => {
    useOtaStatus.getState().set({ step: 'current', detail: 'You have the latest version.', appVersion: '1.0.175', build: 175, running: 198, latest: 198, bundles: ['198 success'] })
  })

  it('shows version 1.0 and no build numbers', () => {
    const { container } = render(<AboutApp />)
    expect(screen.getByRole('button', { name: '1.0' })).toBeTruthy()
    expect(container.textContent).not.toMatch(/175|198|build|Screens/)
  })

  it('shows the numbers after five taps on the version, for finding out why a phone does not update', async () => {
    const user = userEvent.setup()
    render(<AboutApp />)
    const version = screen.getByRole('button', { name: '1.0' })
    for (let i = 0; i < 4; i++) await user.click(version)
    expect(screen.queryByText('Screens in use')).toBeNull()
    await user.click(version)
    expect(screen.getByText('1.0.175 (build 175)')).toBeTruthy()
    expect(screen.getByText('Screens in use')).toBeTruthy()
    expect(screen.getByText('On this phone: 198 success')).toBeTruthy()
  })

  it('sends a test notification to this person\'s own phone and says so', async () => {
    post.mockResolvedValueOnce({ sent: 1 })
    const user = userEvent.setup()
    render(<AboutApp />)
    await user.click(screen.getByRole('button', { name: /Send a test notification/ }))
    expect(post).toHaveBeenCalledWith('/api/devices/test')
    expect(useToasts.getState().toasts.at(-1)?.message).toBe('Test notification sent to your phone.')
  })

  it('says when no phone of theirs gets notifications yet', async () => {
    post.mockResolvedValueOnce({ sent: 0 })
    const user = userEvent.setup()
    render(<AboutApp />)
    await user.click(screen.getByRole('button', { name: /Send a test notification/ }))
    expect(useToasts.getState().toasts.at(-1)?.message).toMatch(/No phone of yours gets notifications yet/)
  })
})
