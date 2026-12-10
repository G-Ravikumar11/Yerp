import { Capacitor, registerPlugin } from '@capacitor/core'
import { App } from '@capacitor/app'
import { Browser } from '@capacitor/browser'
import { Camera, CameraResultType, CameraSource } from '@capacitor/camera'
import { CapacitorUpdater } from '@capgo/capacitor-updater'
import { StatusBar, Style } from '@capacitor/status-bar'
import { SplashScreen } from '@capacitor/splash-screen'
import { PushNotifications } from '@capacitor/push-notifications'
import { linkTarget, openLink } from '@/lib/deepLink'
import { api, get, post } from '@/lib/api'
import { installDownloads } from '@/lib/download'
import { useFileSheet } from '@/stores/fileSheet'
import { queryClient } from '@/lib/query'
import { toast } from '@/stores/toast'
import { useOtaStatus } from '@/stores/otaStatus'
import { useUpdatePrompt } from '@/stores/updatePrompt'

/**
 * Initializes mobile-native behaviors when running inside a native
 * Capacitor wrapper (Android / iOS). Does nothing in standard web browsers.
 */
export async function initMobile() {
  if (!Capacitor.isNativePlatform()) return

  // Screens downloaded over the air are on trial until markScreensGood() runs, which the signed-in shell (or the sign-in
  // form, for a phone nobody is signed in on) does once it is up. One that never gets that far is dropped, and the
  // plugin goes back to the last screens that did.

  // PDF and Excel buttons: the app fetches the file itself and hands it to the phone's Open / Share choices.
  installDownloads()

  try {
    // 1. Android physical & gesture back button handling
    await App.addListener('backButton', ({ canGoBack }) => {
      // A file being held or looked at (the Save / Share box over a PDF or Excel sheet) is closed first, one layer per press.
      const held = useFileSheet.getState()
      if (held.file) return held.close()
      if (held.viewing) return held.closeView()
      // If there's an open dialog/drawer or history to pop, go back; otherwise minimize/exit
      // A site story open over Home is in the address (?story=): back closes it rather than leaving the app.
      const story = new URLSearchParams(window.location.search).has('story')
      if (canGoBack && (story || (window.location.pathname !== '/' && window.location.pathname !== ''))) {
        window.history.back()
      } else {
        void App.exitApp()
      }
    })

    // 2. The status bar follows the page: light paper with dark icons, or dark with light ones, and again whenever the
    // theme changes (the 'dark' class on <html>, set by stores/ui.ts).
    await paintStatusBar()
    new MutationObserver(() => void paintStatusBar().catch(() => undefined)).observe(document.documentElement, { attributes: true, attributeFilter: ['class'] })

    // 3. Hide native splash screen once web app has mounted
    await SplashScreen.hide({ fadeOutDuration: 300 })
  } catch (err) {
    console.warn('Native mobile initialization encountered an issue:', err)
  }

  void checkForUpdate()
  void checkForWebUpdate()
  // A phone left with the app open for days still hears about a new build when it is brought back.
  void App.addListener('resume', () => {
    void checkForUpdate()
    void checkForWebUpdate()
  })
}

const ShellColors = registerPlugin<{ paint(o: { color: string; dark: boolean }): Promise<void> }>('ShellColors')

let barDark: boolean | null = null

/** The phone's status bar in the page's colours: the app's paper in light, near-black in dark. */
async function paintStatusBar() {
  const dark = document.documentElement.classList.contains('dark')
  if (dark === barDark) return
  barDark = dark
  const paper = dark ? '#121011' : '#f1efea'
  await StatusBar.setStyle({ style: dark ? Style.Dark : Style.Light })
  if (Capacitor.getPlatform() === 'android') {
    await StatusBar.setBackgroundColor({ color: paper }).catch(() => undefined)
    // What is behind the page (under the status bar and the gesture bar) is the window itself on newer Androids; builds from
    // before this plugin existed refuse the call, which is fine.
    await ShellColors.paint({ color: paper, dark }).catch(() => undefined)
  }
}

let screensGood = false

/**
 * Tell the updater these screens work, so it keeps them. Called only once the app has loaded and shown that it can: a
 * signed-in person's shell has been on screen for a moment, or, with nobody signed in, the sign-in form has (nothing
 * more can be proved without a password). Called at start-up instead, a build that opened but broke after sign-in would
 * have been kept. Does nothing outside the native app.
 */
export function markScreensGood() {
  if (!Capacitor.isNativePlatform() || screensGood) return
  screensGood = true
  void CapacitorUpdater.notifyAppReady().catch(() => { screensGood = false })
}

/** The build number of the screens inside this APK; the workflow stamps it (VITE_WEB_VERSION). 0 for a laptop build. */
const BAKED_WEB = Number(import.meta.env.VITE_WEB_VERSION) || 0
let offeredWeb = 0
let checkingWeb = false

/**
 * Over the air: when screens newer than the ones this phone runs have been published, fetch them quietly. They are
 * used the next time the app opens; "Restart now" switches straight away. Nothing to install and the person stays
 * signed in. Only screens: anything that needs a newer APK (a new native plugin) says so in its min_native and is
 * left for the "Update available" prompt above.
 */
async function checkForWebUpdate() {
  // The app asks once when it opens and once more as it comes to the front, close together: one at a time, or the same
  // screens are downloaded twice.
  if (checkingWeb) return
  checkingWeb = true
  const note = useOtaStatus.getState().set
  note({ step: 'checking', detail: 'Checking for updates...' })
  try {
    const [info, latest, now, listed] = await Promise.all([
      App.getInfo(),
      api<{ version: number; zip_url?: string; checksum?: string; min_native?: number }>('/api/app/web/latest', { quiet: true }),
      CapacitorUpdater.current(),
      CapacitorUpdater.list(),
    ])
    const build = info.build
    const running = Math.max(BAKED_WEB, Number(now.bundle.version) || 0)
    const { zip_url: url, checksum } = latest
    note({
      appVersion: info.version,
      build: Number(build) || 0,
      running,
      latest: latest.version ?? 0,
      bundles: listed.bundles.map((x) => `${x.version} ${x.status}`),
    })
    if (!url || !checksum) return note({ step: 'failed', detail: 'No update is published (the server gave no download address).', at: Date.now() })
    // The updater will not take a download it cannot check against the fingerprint the release was published with.
    if (latest.version <= running) return note({ step: 'current', detail: 'You have the latest version.', at: Date.now() })
    // Offered already this run (and put off with Later): not offered again until the app is opened afresh.
    if (latest.version === offeredWeb) return note({ step: 'ready', detail: 'An update is downloaded and waits for your tap on Update, or the next time the app is opened.', at: Date.now() })
    if ((Number(build) || 0) < (latest.min_native ?? 0)) {
      return note({ step: 'blocked', detail: 'This update needs a newer app. Install the latest Y ERP app once.', at: Date.now() })
    }
    // Only ever our own releases, over https.
    if (!url.startsWith('https://github.com/')) return note({ step: 'failed', detail: 'The download address is not one of ours, so it was not used.', at: Date.now() })

    const version = String(latest.version)
    const have = listed.bundles.find((b) => b.version === version)
    // One that already failed on this phone is not tried again; the next build replaces it.
    if (have?.status === 'error') return note({ step: 'failed', detail: 'An update was downloaded but this phone could not use it. The next one replaces it.', at: Date.now() })
    let bundle = have
    if (!bundle) {
      note({ step: 'downloading', detail: 'Downloading an update...' })
      bundle = await CapacitorUpdater.download({ url, version, checksum })
    }
    await CapacitorUpdater.next({ id: bundle.id })
    offeredWeb = latest.version
    const bundleId = bundle.id
    note({ step: 'ready', detail: 'An update is downloaded. Tap Update to use it now, or it starts the next time the app is opened.', at: Date.now() })
    useUpdatePrompt.getState().show({
      title: 'Update ready',
      message: 'The latest improvements to Y ERP have been downloaded. Tap Update to start using them.',
      confirmLabel: 'Update',
      onConfirm: () => CapacitorUpdater.set({ id: bundleId }),
    })

    // Older downloads are no longer needed.
    for (const old of listed.bundles) {
      if (old.id !== bundleId && old.id !== now.bundle.id && (Number(old.version) || 0) < latest.version) {
        void CapacitorUpdater.delete({ id: old.id }).catch(() => undefined)
      }
    }
  } catch (err) {
    // No signal, an APK from before this existed, or the server has nothing published: try again next time, and say why.
    console.warn('Checking for new screens did not complete:', err)
    const why = err instanceof Error ? err.message : typeof err === 'string' ? err : 'unknown error'
    note({ step: 'failed', detail: `The check did not finish: ${why}`, at: Date.now() })
  } finally {
    checkingWeb = false
  }
}

/** Asks again quietly (the Menu does this as it opens): refreshes what is shown there, and does not offer again what was put off with Later. */
export async function refreshWebStatus() {
  if (!Capacitor.isNativePlatform()) return
  await checkForWebUpdate()
}

/** The Menu's "Check for updates": asks again now, and offers the screens again even if they were put off with Later. */
export async function checkWebNow() {
  if (!Capacitor.isNativePlatform()) return
  offeredWeb = 0
  await checkForWebUpdate()
}

let offered = 0

/**
 * Android only, and never in a copy from the Play Store: when a newer signed build has been published, offer it. "Update" opens the APK's download in the
 * browser; the person then taps the downloaded file and Android asks to install it over this one. (Outside the Play
 * Store, Android always asks; it cannot be done silently.) Builds are signed with one key, so it installs as an
 * update and keeps the person signed in.
 */
export async function checkForUpdate() {
  if (Capacitor.getPlatform() !== 'android') return
  // Google Play updates its own copies; offering our APK there breaks its policy (an app may not update itself).
  if (await installedFromPlay()) return
  try {
    const [{ build }, latest] = await Promise.all([
      App.getInfo(),
      api<{ version_code: number; version_name?: string; apk_url?: string }>('/api/app/android/latest', { quiet: true }),
    ])
    const current = Number(build) || 0
    if (!latest.apk_url || latest.version_code <= current || latest.version_code === offered) return
    offered = latest.version_code
    const url = latest.apk_url
    useUpdatePrompt.getState().show({
      title: 'New version available',
      message: 'A new version of Y ERP is ready. Tap Update to download it, then open the file to install.',
      confirmLabel: 'Update',
      onConfirm: () => Browser.open({ url }),
    })
  } catch {
    // No signal, or the server is older than this check: try again next time the app opens.
  }
}

/**
 * "Take a photo": the native camera inside the iOS / Android app, the capture input in a browser.
 * `fallback` is the hidden <input capture> the web version already uses.
 */
export async function takePhoto(fallback: HTMLInputElement | null, onFiles: (files: File[]) => void) {
  if (!Capacitor.isNativePlatform()) {
    fallback?.click()
    return
  }
  try {
    const shot = await Camera.getPhoto({ quality: 80, resultType: CameraResultType.Uri, source: CameraSource.Camera, correctOrientation: true })
    if (!shot.webPath) return
    const blob = await (await fetch(shot.webPath)).blob()
    const ext = shot.format === 'png' ? 'png' : 'jpg'
    onFiles([new File([blob], `photo-${Date.now()}.${ext}`, { type: blob.type || `image/${ext === 'jpg' ? 'jpeg' : ext}` })])
  } catch {
    // The person closed the camera without a photo, or refused access: nothing to attach.
  }
}

let pushStarted = false

const PushGuard = registerPlugin<{ available(): Promise<{ available: boolean }> }>('PushGuard')
const InstallSource = registerPlugin<{ get(): Promise<{ installer: string; fromPlay: boolean }> }>('InstallSource')

/** Whether this copy came from the Google Play Store, which alone may update it. An APK older than the check has no
 *  such plugin and was installed from our own server: false. */
export async function installedFromPlay(): Promise<boolean> {
  try {
    return (await InstallSource.get()).fromPlay === true
  } catch {
    return false
  }
}
/**
 * Whether this build can do push at all. A build made without Firebase's settings file makes the push plugin throw where
 * JavaScript cannot catch it, and the app closes: on sign-in (register) and on sign-out (unregister). Builds that do not
 * have the guard (older ones) are taken as able, as they always were.
 */
async function pushAvailable() {
  try { return (await PushGuard.available()).available } catch { return true }
}
let pushToken = ''
const TOKEN_KEY = 'yerp.push.token'

const keepToken = (value: string) => {
  pushToken = value
  try { localStorage.setItem(TOKEN_KEY, value) } catch { /* private storage: the token is held in memory for this run */ }
}

/**
 * Sign-out on a phone: this phone stops getting the signed-out person's notices, and what has already been delivered to
 * the notification shade is cleared, so the next person on a shared site phone does not see (or receive) the last one's
 * approvals. Called before the sign-out request, while the session can still say whose token it is. Does nothing in a browser.
 * With no signal the server keeps the token, and it moves to whoever signs in on this phone next (POST /api/devices).
 */
export async function forgetPush() {
  if (!Capacitor.isNativePlatform()) return
  let token = pushToken
  if (!token) { try { token = localStorage.getItem(TOKEN_KEY) ?? '' } catch { /* nothing kept */ } }
  if (token) await api(`/api/devices/${encodeURIComponent(token)}`, { method: 'DELETE', quiet: true }).catch(() => undefined)
  await PushNotifications.removeAllDeliveredNotifications().catch(() => undefined)
  // A new token is issued when the next person registers.
  if (await pushAvailable()) await PushNotifications.unregister().catch(() => undefined)
  pushToken = ''
  pushStarted = false
  try { localStorage.removeItem(TOKEN_KEY) } catch { /* nothing kept */ }
}

/**
 * Once someone is signed in, in the native app: ask permission for notifications and give this phone's token to the
 * server. Does nothing in a browser, or while the server has no push service set up (no permission is asked for nothing).
 */
export async function registerPush() {
  if (!Capacitor.isNativePlatform() || pushStarted) return
  try {
    if (!(await pushAvailable())) return
    const { enabled } = await get<{ enabled: boolean }>('/api/devices/status')
    if (!enabled) return
    pushStarted = true
    await PushNotifications.addListener('registration', ({ value }) => {
      keepToken(value)
      void post('/api/devices', { token: value, platform: Capacitor.getPlatform() })
    })
    // A notice that arrives while the app is open: the lists it is about are refreshed, and Android (which shows nothing of its
    // own to an open app; iPhone does, see capacitor.config.ts) puts it on screen with a way to open it.
    await PushNotifications.addListener('pushNotificationReceived', (notification) => {
      void queryClient.invalidateQueries({ predicate: (q) => q.queryKey.some((part) => part === 'approvals' || part === 'notes' || part === 'notifications') })
      if (Capacitor.getPlatform() !== 'android') return
      const text = [notification.title, notification.body].filter(Boolean).join(': ')
      const link = notification.data?.link
      if (!text) return
      if (linkTarget(link)) toast.withAction(text, 'Open', () => openLink(link))
      else toast.info(text)
    })
    // Tapped: the screen the notice is about. A tap that started the app is kept until the shell is up (lib/deepLink.ts).
    await PushNotifications.addListener('pushNotificationActionPerformed', ({ notification }) => openLink(notification.data?.link))
    let status = await PushNotifications.checkPermissions()
    if (status.receive === 'prompt') status = await PushNotifications.requestPermissions()
    if (status.receive === 'granted') await PushNotifications.register()
  } catch (err) {
    pushStarted = false
    console.warn('Push registration did not complete:', err)
  }
}
