import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const SETTINGS = {
  office_name: 'Head Office', office_lat: 0, office_lng: 0, office_set: false, office_map: '', geofence_radius: 200, work_start: '09:00', work_end: '17:30',
  grace_minutes: 15, auto_clockout_hours: 10, max_overtime_hours: 4, allow_remote: true, require_location: true, working_days: '1,2,3,4,5', late_threshold: 3,
  late_penalty_lop: 0.5, auto_email_on_approval: false, job_lock: true, max_gps_accuracy: 150,
}
let settings = { ...SETTINGS }
const puts: unknown[] = []
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url === '/api/attendance/settings' ? settings : Promise.reject(new Error('no')))),
  put: vi.fn(async (_url: string, body: unknown) => { puts.push(body); return { message: 'Settings saved' } }),
}))

import { SettingsTab } from './SettingsTab'

const mount = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsTab /></QueryClientProvider>)

beforeEach(() => {
  settings = { ...SETTINGS }
  puts.length = 0
})

describe('the head office, for clock-in', () => {
  it('takes a place pasted from Google Maps, the way a site does, and saves only that', async () => {
    const user = userEvent.setup()
    mount()
    expect(await screen.findByText('Not set yet')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Where it is'), { target: { value: 'https://www.google.com/maps/@17.4401,78.3489,17z' } })
    await user.click(screen.getByRole('button', { name: 'Save head office' }))
    expect(puts).toEqual([{ office_name: 'Head Office', office_position: 'https://www.google.com/maps/@17.4401,78.3489,17z', geofence_radius: 200 }])
  })

  it('takes where the person stands when Here is pressed', async () => {
    const user = userEvent.setup()
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: { getCurrentPosition: (ok: PositionCallback) => ok({ coords: { latitude: 17.44012345, longitude: 78.3489, accuracy: 12 } } as GeolocationPosition) } })
    mount()
    await user.click(await screen.findByRole('button', { name: /Here/ }))
    expect((screen.getByLabelText('Where it is') as HTMLInputElement).value).toBe('17.440123, 78.348900')
  })

  it('shows a place already set, with a link to check it on the map', async () => {
    settings = { ...SETTINGS, office_lat: 17.4401, office_lng: 78.3489, office_set: true, office_map: 'https://www.google.com/maps?q=17.4401,78.3489' } as typeof settings
    mount()
    expect(((await screen.findByLabelText('Where it is')) as HTMLInputElement).value).toBe('17.4401, 78.3489')
    expect(screen.getByRole('link', { name: 'Check it on Google Maps' }).getAttribute('href')).toBe('https://www.google.com/maps?q=17.4401,78.3489')
  })

  it('saving the clock-in rules never moves the head office', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: 'Save settings' }))
    const sent = puts[0] as Record<string, unknown>
    for (const k of ['office_lat', 'office_lng', 'office_name', 'geofence_radius', 'office_position']) expect(sent).not.toHaveProperty(k)
    expect(sent).toHaveProperty('work_start', '09:00')
  })
})
