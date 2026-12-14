import { afterEach, describe, expect, it, vi } from 'vitest'
import { appUi, isAppleDevice } from './gate'

const agent = (ua: string, platform = 'Win32', touch = 0) => {
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(ua)
  vi.spyOn(navigator, 'platform', 'get').mockReturnValue(platform)
  Object.defineProperty(navigator, 'maxTouchPoints', { value: touch, configurable: true })
}

describe('the phone layout on the website', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    localStorage.clear()
    history.replaceState(null, '', '/')
  })

  it('is on for an iPhone and an iPad, and off for a computer', () => {
    agent('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X)')
    expect(isAppleDevice()).toBe(true)
    expect(appUi()).toBe(true)
    agent('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)', 'MacIntel', 5)   // iPadOS
    expect(appUi()).toBe(true)
    agent('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
    expect(isAppleDevice()).toBe(false)
    expect(appUi()).toBe(false)
  })

  it('keeps the choice of the full website on an iPhone, and the way back', () => {
    agent('Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X)')
    history.replaceState(null, '', '/?appui=0')
    expect(appUi()).toBe(false)
    history.replaceState(null, '', '/')
    expect(appUi()).toBe(false)
    history.replaceState(null, '', '/?appui=1')
    expect(appUi()).toBe(true)
  })
})
