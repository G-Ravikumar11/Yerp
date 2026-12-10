import { beforeEach, describe, expect, it, vi } from 'vitest'

// A copy of the app from the Play Store must never offer our APK (Play's policy: an app may not update itself).
const h = vi.hoisted(() => ({
  source: { installer: 'com.android.vending', fromPlay: true } as { installer: string; fromPlay: boolean } | Error,
  latest: { version_code: 999, apk_url: 'https://example.com/y-erp.apk' },
}))

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => true, getPlatform: () => 'android' },
  registerPlugin: (name: string) => (name === 'InstallSource'
    ? { get: async () => { if (h.source instanceof Error) throw h.source; return h.source } }
    : {}),
}))
vi.mock('@capacitor/app', () => ({ App: { getInfo: async () => ({ version: '1.0.1', build: '1' }), addListener: vi.fn() } }))
vi.mock('@capgo/capacitor-updater', () => ({ CapacitorUpdater: {} }))
vi.mock('@capacitor/browser', () => ({ Browser: {} }))
vi.mock('@capacitor/camera', () => ({ Camera: {}, CameraResultType: {}, CameraSource: {} }))
vi.mock('@capacitor/status-bar', () => ({ StatusBar: {}, Style: {} }))
vi.mock('@capacitor/splash-screen', () => ({ SplashScreen: {} }))
vi.mock('@capacitor/push-notifications', () => ({ PushNotifications: {} }))
vi.mock('@/lib/api', () => ({ api: vi.fn(async () => h.latest), get: vi.fn(), post: vi.fn() }))
vi.mock('@/lib/download', () => ({ installDownloads: vi.fn() }))
vi.mock('@/lib/query', () => ({ queryClient: { invalidateQueries: vi.fn() } }))
vi.mock('@/lib/deepLink', () => ({ linkTarget: vi.fn(), openLink: vi.fn() }))
vi.mock('@/stores/toast', () => ({ toast: { info: vi.fn(), error: vi.fn(), withAction: vi.fn() } }))
vi.mock('@/stores/fileSheet', () => ({ useFileSheet: { getState: () => ({}) } }))

import { checkForUpdate, installedFromPlay } from './mobile'
import { useUpdatePrompt } from '@/stores/updatePrompt'

beforeEach(() => useUpdatePrompt.getState().close())

describe('the APK update offer', () => {
  it('is never made in a copy installed from the Play Store', async () => {
    h.source = { installer: 'com.android.vending', fromPlay: true }
    h.latest = { version_code: 1001, apk_url: 'https://example.com/y-erp.apk' }
    expect(await installedFromPlay()).toBe(true)
    await checkForUpdate()
    expect(useUpdatePrompt.getState().offer).toBeNull()
  })

  it('is still made in a copy installed from our own APK', async () => {
    h.source = { installer: 'com.google.android.packageinstaller', fromPlay: false }
    h.latest = { version_code: 1002, apk_url: 'https://example.com/y-erp.apk' }
    await checkForUpdate()
    expect(useUpdatePrompt.getState().offer?.title).toBe('New version available')
  })

  it('is still made in an older APK that cannot say where it came from', async () => {
    h.source = new Error('"InstallSource" plugin is not implemented on android')
    h.latest = { version_code: 1003, apk_url: 'https://example.com/y-erp.apk' }
    expect(await installedFromPlay()).toBe(false)
    await checkForUpdate()
    expect(useUpdatePrompt.getState().offer?.title).toBe('New version available')
  })
})
