import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const sent: Array<[string, unknown]> = []
let phone: Record<string, unknown> = {}
let android = true

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async () => phone),
  post: vi.fn(async (url: string, body: unknown) => { sent.push([url, body]); return { status: 'PENDING' } }),
}))
vi.mock('@/lib/deviceKey', () => ({
  deviceKeyAvailable: () => android,
  keyStatus: async () => ({ deviceSecure: true, hasKey: true, invalidated: false, deviceId: 'mine', publicKey: 'AAAA' }),
  makeKey: async () => undefined,
}))

import { PhoneRow } from './PhoneRow'

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter><PhoneRow /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => { sent.length = 0; android = true })

describe('the Menu line for the clock-in phone', () => {
  it('offers to register a phone that has not asked yet, and asks the Master when pressed', async () => {
    phone = { status: 'none' }
    mount()
    expect(await screen.findByText('Not registered')).toBeTruthy()
    await userEvent.setup().click(screen.getByRole('button', { name: 'Register this phone' }))
    expect(sent.map((s) => s[0])).toEqual(['/api/employee/device/register'])
  })

  it('says registered, with no button, for this phone once approved', async () => {
    phone = { status: 'APPROVED', kind: 'android_key', kind_label: 'Android app', model: 'Pixel 8', device_id: 'mine' }
    mount()
    expect(await screen.findByText('Registered')).toBeTruthy()
    expect(screen.getByText('Android app · Pixel 8')).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('says waiting, with no button, while the Master has not decided', async () => {
    phone = { status: 'PENDING', kind: 'android_key', device_id: 'mine' }
    mount()
    expect(await screen.findByText('Waiting for the Master')).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('offers "I changed my phone" when another phone is the approved one', async () => {
    phone = { status: 'APPROVED', kind: 'android_key', model: 'Galaxy A14', device_id: 'someone-elses-phone' }
    mount()
    expect(await screen.findByText('Another phone')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'I changed my phone' })).toBeTruthy()
  })

  it('shows the Master\'s reason and offers to ask again after a turn-down', async () => {
    phone = { status: 'REJECTED', kind: 'android_key', device_id: 'mine', revoke_reason: 'Not your own phone' }
    mount()
    expect(await screen.findByText('Turned down')).toBeTruthy()
    expect(screen.getByText('The Master said: Not your own phone')).toBeTruthy()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(sent).toEqual([])
    await user.type(screen.getByLabelText('Why should the Master approve this phone?'), 'It is my own phone')
    await user.click(screen.getByRole('button', { name: 'Send to Master' }))
    expect((sent[0][1] as { note?: string }).note).toBe('It is my own phone')
  })

  it('asks why before sending, and sends the reason to the Master', async () => {
    phone = { status: 'APPROVED', kind: 'android_key', model: 'Galaxy A14', device_id: 'someone-elses-phone' }
    mount()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'I changed my phone' }))
    expect(sent).toEqual([])
    const send = screen.getByRole('button', { name: 'Send to Master' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    await user.type(screen.getByLabelText('Why is your phone changing?'), 'My old phone broke')
    await user.click(send)
    expect(sent[0][0]).toBe('/api/employee/device/register')
    expect((sent[0][1] as { note?: string }).note).toBe('My old phone broke')
  })

  it('points an app that cannot make the key at the My Phone screen', async () => {
    android = false
    phone = { status: 'none' }
    mount()
    const link = await screen.findByRole('link', { name: /Open My Phone/ })
    expect(link.getAttribute('href')).toBe('/me/phone')
  })
})
