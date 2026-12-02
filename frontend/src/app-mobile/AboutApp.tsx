import { useEffect } from 'react'
import { Capacitor } from '@capacitor/core'
import { RefreshCw } from 'lucide-react'
import { checkWebNow, refreshWebStatus } from '@/lib/mobile'
import { cn } from '@/lib/utils'
import { useOtaStatus } from '@/stores/otaStatus'
import { ghostBtn, Label, Sheet } from './ui'

const when = (at: number) => (at ? new Date(at).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' }) : 'not yet')

/**
 * At the foot of the Menu, in the installed app only: which app and which screens are running, what the last check for new
 * screens did (and, if it failed, why), and a button to ask now. "It never updates" now has an answer on the phone itself.
 */
export function AboutApp() {
  const s = useOtaStatus()
  const native = Capacitor.isNativePlatform()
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
          <dt className="text-muted-foreground">App</dt>
          <dd className="text-right font-semibold">{s.appVersion ? `${s.appVersion} (build ${s.build})` : '...'}</dd>
          <dt className="text-muted-foreground">Screens in use</dt>
          <dd className="text-right font-semibold">{s.running ? s.running : 'the ones built in'}</dd>
          <dt className="text-muted-foreground">Newest published</dt>
          <dd className="text-right font-semibold">{s.latest || '...'}</dd>
          <dt className="text-muted-foreground">Last check</dt>
          <dd className="text-right font-semibold">{when(s.at)}</dd>
        </dl>
        <p role="status" className={cn('mt-3 rounded-xl px-3 py-2.5 leading-snug', bad ? 'bg-danger/10 text-danger' : s.step === 'ready' ? 'bg-success/10 text-success' : 'bg-muted text-muted-foreground')}>
          {s.detail}
        </p>
        {s.bundles.length > 0 && <p className="mt-2 text-xs text-muted-foreground">On this phone: {s.bundles.join(' · ')}</p>}
        <button type="button" disabled={checking} onClick={() => void checkWebNow()} className={cn(ghostBtn, 'mt-3 h-11 w-full text-sm disabled:opacity-60')}>
          <RefreshCw className={cn('size-4', checking && 'animate-spin')} />{checking ? 'Checking...' : 'Check for updates'}
        </button>
      </Sheet>
    </>
  )
}
