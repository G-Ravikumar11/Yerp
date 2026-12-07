import { useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { Camera, Fingerprint, LogIn, LogOut, Smartphone } from 'lucide-react'
import { prepareWebPunch, sendWebPunch, type Blocked, type Ready } from '@/api/phone'
import { staffKeys } from '@/api/staff'
import { Button } from '@/components/ui'
import { useAction } from '@/lib/mutate'
import { selfieDataUrl } from '@/lib/selfie'
import { toast } from '@/stores/toast'
import { cn } from '@/lib/utils'
import { ChangePhoneAsk } from './ChangePhoneAsk'

/** What stands where the clock buttons would be when the phone is not ready to clock in, and what the person can do about it. */
export function GateNotice({ gate, className }: { gate: Blocked; className?: string }) {
  return (
    <div className={cn('flex items-start gap-3 rounded-xl border border-warning/40 bg-warning/10 p-3.5', className)} role="status">
      <Smartphone className="mt-0.5 size-5 shrink-0 text-warning" aria-hidden />
      <div className="min-w-0 flex-1 text-sm">
        <b className="block font-semibold">{gate.title}</b>
        <span className="mt-0.5 block text-muted-foreground">{gate.text}</span>
        {gate.action?.askWhy && <ChangePhoneAsk question={gate.action.askWhy} label={gate.action.label} busy={gate.action.busy} onSend={(note) => gate.action?.run(note)} />}
        {gate.action && !gate.action.askWhy && (
          <button type="button" disabled={gate.action.busy} onClick={() => gate.action?.run()} className="mt-2 rounded-full border border-border bg-card px-3.5 py-1.5 text-[13px] font-semibold disabled:opacity-60">
            {gate.action.label}
          </button>
        )}
        {gate.setup && <Link to="/me/phone" className="mt-2 inline-block text-[13px] font-semibold text-primary underline">Set up this iPhone</Link>}
      </div>
    </div>
  )
}

/**
 * The website's clock for an iPhone whose passkey the Master approved. A clock-in needs a selfie (a picture of the person, from
 * the front camera); then the phone's unlock (Face ID, Touch ID or the passcode) confirms it. The one-time code and the
 * position are fetched first, so the passkey prompt is the very next thing after the tap that asks for it.
 */
export function PasskeyPunch({ working, variant = 'web' }: { working: boolean; variant?: 'web' | 'app' }) {
  const camera = useRef<HTMLInputElement>(null)
  const [ready, setReady] = useState<Ready | null>(null)
  const refresh = { invalidate: [staffKeys.clock, staffKeys.today, staffKeys.dashboard] }
  const prepare = useAction((a: { which: 'in' | 'out'; selfie: string | null }) => prepareWebPunch(a.which, a.selfie), { success: false, onSuccess: (r) => setReady(r) })
  const send = useAction((r: Ready) => sendWebPunch(r), { ...refresh, success: (res, r) => res.message || (r.which === 'in' ? 'Clocked in' : 'Clocked out'), onSuccess: () => setReady(null), onError: () => setReady(null) })

  const app = variant === 'app'
  const main = app ? 'h-12 flex-1 rounded-full bg-[image:var(--app-grad)] text-[15px] font-semibold text-white active:opacity-90 disabled:opacity-60' : ''
  const busy = prepare.isPending || send.isPending

  if (ready) {
    return (
      <div className="flex w-full flex-col gap-2">
        <p className="text-xs text-muted-foreground">Your position is saved. Confirm it is you to clock {ready.which}.</p>
        {app ? (
          <button type="button" disabled={busy} onClick={() => send.mutate(ready)} className={main}><Fingerprint className="mr-1.5 inline size-4" />{send.isPending ? 'Confirming…' : 'Confirm with Face ID or passcode'}</button>
        ) : (
          <Button size="lg" loading={send.isPending} onClick={() => send.mutate(ready)}><Fingerprint /> Confirm with Face ID or passcode</Button>
        )}
      </div>
    )
  }

  if (working) {
    return app ? (
      <button type="button" disabled={busy} onClick={() => prepare.mutate({ which: 'out', selfie: null })} className="h-12 flex-1 rounded-full border border-danger/60 px-4 text-[15px] font-semibold text-danger active:opacity-80 disabled:opacity-50"><LogOut className="mr-1.5 inline size-4" />{prepare.isPending ? 'Getting ready…' : 'Clock out'}</button>
    ) : (
      <Button size="lg" variant="outline" className="border-danger/60 text-danger hover:bg-danger/10" loading={prepare.isPending} onClick={() => prepare.mutate({ which: 'out', selfie: null })}><LogOut /> Clock out</Button>
    )
  }

  return (
    <>
      <input ref={camera} type="file" accept="image/*" capture="user" hidden aria-label="Selfie for the clock-in"
        onChange={async (e) => {
          const f = e.target.files?.[0]
          e.target.value = ''
          if (!f) return
          const selfie = await selfieDataUrl(f)
          if (!selfie) { toast.error('That picture could not be used. Take the selfie again.'); return }
          prepare.mutate({ which: 'in', selfie })
        }} />
      {app ? (
        <button type="button" disabled={busy} onClick={() => camera.current?.click()} className={main}><Camera className="mr-1.5 inline size-4" />{prepare.isPending ? 'Getting ready…' : 'Take a selfie to clock in'}</button>
      ) : (
        <Button size="lg" loading={prepare.isPending} onClick={() => camera.current?.click()}><LogIn /> Clock in with a selfie</Button>
      )}
    </>
  )
}
