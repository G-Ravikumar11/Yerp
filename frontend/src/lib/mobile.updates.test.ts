import { beforeEach, describe, expect, it, vi } from 'vitest'

// Stand-ins for what is native: the app, the updater, and the server's answer about the newest screens.
const h = vi.hoisted(() => {
  const state = {
    info: { version: '1.0.176', build: '176' },
    now: { bundle: { id: 'builtin', version: 'builtin', status: 'success' } } as { bundle: { id: string; version: string; status: string } },
    bundles: [] as Array<{ id: string; version: string; status: string }>,
    latest: { version: 189, zip_url: 'https://github.com/o/r/releases/download/web-v189/web-189.zip', checksum: 'abc', min_native: 0 } as Record<string, unknown>,
    apiFails: null as null | Error,
    downloadFails: null as null | Error,
  }
  const updater = {
    current: vi.fn(async () => state.now),
    list: vi.fn(async () => ({ bundles: state.bundles })),
    download: vi.fn(async ({ version }: { version: string }) => {
      if (state.downloadFails) throw state.downloadFails
      return { id: `id-${version}`, version, status: 'pending' }
    }),
    next: vi.fn(async () => undefined),
    set: vi.fn(async () => undefined),
    delete: vi.fn(async () => undefined),
    notifyAppReady: vi.fn(async () => undefined),
  }
  const shown: Array<{ title: string }> = []
  return { state, updater, shown }
})

vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => true, getPlatform: () => 'android' },
  registerPlugin: () => ({}),
}))
vi.mock('@capacitor/app', () => ({ App: { getInfo: async () => h.state.info, addListener: vi.fn(), exitApp: vi.fn() } }))
vi.mock('@capgo/capacitor-updater', () => ({ CapacitorUpdater: h.updater }))
vi.mock('@capacitor/browser', () => ({ Browser: {} }))
vi.mock('@capacitor/camera', () => ({ Camera: {}, CameraResultType: {}, CameraSource: {} }))
vi.mock('@capacitor/status-bar', () => ({ StatusBar: {}, Style: {} }))
vi.mock('@capacitor/splash-screen', () => ({ SplashScreen: {} }))
vi.mock('@capacitor/push-notifications', () => ({ PushNotifications: {} }))
vi.mock('@/lib/api', () => ({
  api: vi.fn(async () => {
    if (h.state.apiFails) throw h.state.apiFails
    return h.state.latest
  }),
  get: vi.fn(),
  post: vi.fn(),
}))
vi.mock('@/lib/download', () => ({ installDownloads: vi.fn() }))
vi.mock('@/lib/query', () => ({ queryClient: { invalidateQueries: vi.fn() } }))
vi.mock('@/lib/deepLink', () => ({ linkTarget: vi.fn(), openLink: vi.fn() }))
vi.mock('@/stores/toast', () => ({ toast: { info: vi.fn(), error: vi.fn(), withAction: vi.fn() } }))
vi.mock('@/stores/fileSheet', () => ({ useFileSheet: { getState: () => ({}) } }))

import { checkWebNow, refreshWebStatus } from './mobile'
import { useOtaStatus } from '@/stores/otaStatus'
import { useUpdatePrompt } from '@/stores/updatePrompt'

beforeEach(() => {
  h.state.now = { bundle: { id: 'builtin', version: 'builtin', status: 'success' } }
  h.state.bundles = []
  h.state.latest = { version: 189, zip_url: 'https://github.com/o/r/releases/download/web-v189/web-189.zip', checksum: 'abc', min_native: 0 }
  h.state.apiFails = null
  h.state.downloadFails = null
  vi.clearAllMocks()
  useUpdatePrompt.getState().close()
  useOtaStatus.setState({ step: 'idle', detail: '', at: 0, running: 0, latest: 0, bundles: [] })
})

describe('what the check for new screens says', () => {
  it('downloads newer screens, offers them, and says so', async () => {
    await checkWebNow()
    const s = useOtaStatus.getState()
    expect(h.updater.download).toHaveBeenCalledTimes(1)
    expect(h.updater.next).toHaveBeenCalledWith({ id: 'id-189' })
    expect(s.step).toBe('ready')
    expect(s.appVersion).toBe('1.0.176')
    expect(s.latest).toBe(189)
    expect(useUpdatePrompt.getState().offer?.title).toBe('Update ready')
  })

  it('says you are up to date when the screens in use are the newest', async () => {
    h.state.now = { bundle: { id: 'id-189', version: '189', status: 'success' } }
    await checkWebNow()
    const s = useOtaStatus.getState()
    expect(s.step).toBe('current')
    expect(s.running).toBe(189)
    expect(h.updater.download).not.toHaveBeenCalled()
  })

  it('says why when the download fails, and does not claim an update', async () => {
    h.state.downloadFails = new Error('Unable to resolve host github.com')
    await checkWebNow()
    const s = useOtaStatus.getState()
    expect(s.step).toBe('failed')
    expect(s.detail).toContain('Unable to resolve host github.com')
    expect(useUpdatePrompt.getState().offer).toBeNull()
  })

  it('says so when the server cannot be asked', async () => {
    h.state.apiFails = new Error('Failed to fetch')
    await checkWebNow()
    expect(useOtaStatus.getState().step).toBe('failed')
    expect(useOtaStatus.getState().detail).toContain('Failed to fetch')
  })

  it('says when screens need a newer app than this one', async () => {
    h.state.latest = { ...h.state.latest, min_native: 300 }
    await checkWebNow()
    expect(useOtaStatus.getState().step).toBe('blocked')
    expect(h.updater.download).not.toHaveBeenCalled()
  })

  it('says when the phone marked the downloaded screens as unusable', async () => {
    h.state.bundles = [{ id: 'id-189', version: '189', status: 'error' }]
    await checkWebNow()
    const s = useOtaStatus.getState()
    expect(s.step).toBe('failed')
    expect(s.bundles).toEqual(['189 error'])
    expect(h.updater.download).not.toHaveBeenCalled()
  })

  it('opening the Menu refreshes the lines but does not offer again what was put off with Later', async () => {
    await checkWebNow()
    useUpdatePrompt.getState().close()
    await refreshWebStatus()
    expect(useUpdatePrompt.getState().offer).toBeNull()
    expect(useOtaStatus.getState().step).toBe('ready')
    // the button does ask again
    await checkWebNow()
    expect(useUpdatePrompt.getState().offer?.title).toBe('Update ready')
  })
})
