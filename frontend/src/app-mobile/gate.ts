import { Capacitor } from '@capacitor/core'

const KEY = 'yerp.appui'

/** An iPhone, iPod or iPad, an iPad on iPadOS included (which says "Macintosh" but has a touch screen). */
export function isAppleDevice(): boolean {
  try {
    return /iPhone|iPad|iPod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)
  } catch {
    return false
  }
}

/**
 * Whether to draw the phone app's own layout (src/app-mobile) instead of the website's.
 *
 * - In the installed app it is always on.
 * - On the website it is on for an iPhone or iPad: there is no app for them, so they get the phone app's layout from
 *   the website itself, with every action their access allows (only the installed app trims actions, by the "Phone app" rights).
 * - Anybody can choose: ?appui=1 turns it on in this browser and ?appui=0 turns it off; the phone layout's menu has
 *   "Use the full website", and the full website's address with ?appui=1 brings it back.
 */
export function appUi(): boolean {
  if (typeof __MOBILE_UI__ === 'undefined' || !__MOBILE_UI__) return false
  if (Capacitor.isNativePlatform()) return true
  try {
    const q = new URLSearchParams(location.search).get('appui')
    if (q === '1' || q === '0') localStorage.setItem(KEY, q)
    const chosen = localStorage.getItem(KEY)
    if (chosen === '1' || chosen === '0') return chosen === '1'
  } catch {
    /* private browsing: no choice kept, the device decides */
  }
  return isAppleDevice()
}

/** On the website: switch between the phone layout and the full website, and draw the page again in it. */
export function switchLayout(phone: boolean) {
  try {
    localStorage.setItem(KEY, phone ? '1' : '0')
  } catch {
    /* nothing kept: the address carries it this once */
  }
  const url = new URL(location.href)
  url.searchParams.set('appui', phone ? '1' : '0')
  location.assign(url.toString())
}
