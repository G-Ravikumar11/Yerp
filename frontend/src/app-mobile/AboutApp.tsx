import { useEffect, useState } from 'react'
import { Capacitor } from '@capacitor/core'
import { BellRing, RefreshCw } from 'lucide-react'
import { post } from '@/lib/api'
import { checkWebNow, refreshWebStatus } from '@/lib/mobile'
import { toast } from '@/stores/toast'
import { cn } from '@/lib/utils'
import { useOtaStatus } from '@/stores/otaStatus'
import { ghostBtn, Label, Sheet } from './ui'

const when = (at: number) => (at ? new Date(at).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' }) : 'not yet')

/** The version people are told. The build numbers underneath keep counting (updates are ordered by them) and are not for show. */
export const SHOWN_VERSION = '1.0'
/** Taps on the version that bring up the build numbers, for whoever is finding out why a phone does not update. */
const SUPPORT_TAPS = 5

/** One test notice to this person's own phones. None reached means they have not allowed notifications on the app yet. */
async function sendTestNotice() {
  try {
    const { sent } = await post<{ sent: number }>('/api/devices/test')
    if (sent) toast.success(sent === 1 ? 'Test notification sent to your phone.' : `Test notification sent to your ${sent} phones.`)
    else toast.error('No phone of yours gets notifications yet. Allow notifications for Y ERP in the phone\'s settings, then sign out and in again.')
  } catch {
    // The request's own message has been shown.
  }
}

/**
 * At the foot of the Menu, in the installed app only: the version, what the last check for updates did (and, if it failed,
 * why), and a button to ask now. "It never updates" now has an answer on the phone itself: five taps on the version show
 * which app and which screens are running.
 */
export function AboutApp() {
  const s = useOtaStatus()
  const native = Capacitor.isNativePlatform()
  const [taps, setTaps] = useState(0)
  const [testing, setTesting] = useState(false)
  const support = taps >= SUPPORT_TAPS
  // Asked once as the Menu opens, so the lines below are about now and not about when the app was started.
  useEffect(() => {
    if (native) void refreshWebStatus()
  }, [native])
  if (!native) return null
  const checking = s.step === 'checking' || s.step === 'downloading'
  const bad = s.step === 'failed' || s.step === 'blocked'
  return (
    <>
      <Label>About this app</Label>
      <Sheet className="text-[13.5px]">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5">
          <dt className="text-muted-foreground">Version</dt>
          <dd className="text-right font-semibold"><button type="button" onClick={() => setTaps((n) => n + 1)} className="font-semibold">{SHOWN_VERSION}</button></dd>
          {support && (
            <>
              <dt className="text-muted-foreground">App</dt>
              <dd className="text-right font-semibold">{s.appVersion ? `${s.appVersion} (build ${s.build})` : '...'}</dd>
              <dt className="text-muted-foreground">Screens in use</dt>
              <dd className="text-right font-semibold">{s.running ? s.running : 'the ones built in'}</dd>
              <dt className="text-muted-foreground">Newest published</dt>
              <dd className="text-right font-semibold">{s.latest || '...'}</dd>
            </>
          )}
          <dt className="text-muted-foreground">Last check</dt>
          <dd className="text-right font-semibold">{when(s.at)}</dd>
        </dl>
        <p role="status" className={cn('mt-3 rounded-xl px-3 py-2.5 leading-snug', bad ? 'bg-danger/10 text-danger' : s.step === 'ready' ? 'bg-success/10 text-success' : 'bg-muted text-muted-foreground')}>
          {s.detail}
        </p>
        {support && s.bundles.length > 0 && <p className="mt-2 text-xs text-muted-foreground">On this phone: {s.bundles.join(' · ')}</p>}
        <button type="button" disabled={checking} onClick={() => void checkWebNow()} className={cn(ghostBtn, 'mt-3 h-11 w-full text-sm disabled:opacity-60')}>
          <RefreshCw className={cn('size-4', checking && 'animate-spin')} />{checking ? 'Checking...' : 'Check for updates'}
        </button>
        <button type="button" disabled={testing} onClick={() => { setTesting(true); void sendTestNotice().finally(() => setTesting(false)) }} className={cn(ghostBtn, 'mt-2 h-11 w-full text-sm disabled:opacity-60')}>
          <BellRing className="size-4" />{testing ? 'Sending...' : 'Send a test notification'}
        </button>
      </Sheet>
    </>
  )
}
