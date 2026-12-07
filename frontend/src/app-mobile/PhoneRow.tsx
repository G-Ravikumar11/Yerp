import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, Smartphone } from 'lucide-react'
import { WHY_AGAIN, isApplePhone, phoneKeys, registerThisAndroid, useMyPhone } from '@/api/phone'
import { deviceKeyAvailable, keyStatus } from '@/lib/deviceKey'
import { useAction } from '@/lib/mutate'
import { cn } from '@/lib/utils'
import { ChangePhoneAsk } from '@/features/staff/ChangePhoneAsk'
import { Pill, redBtn, Sheet } from './ui'

/**
 * The Menu's own line for the phone a member of staff clocks in from: which state it is in, and the one button that fixes it.
 * The app asks for approval by itself the first time the clock shows on Home; this is where a person can see how it stands and ask
 * again (after a turn-down, or to use a different phone) without finding the My Phone screen. The same state as that screen,
 * from the same answers (api/phone.ts), so the two never disagree.
 */
const CHANGED = 'I changed my phone'
const AGAIN = 'Ask again'

export function PhoneRow() {
  const me = useMyPhone()
  const can = deviceKeyAvailable()
  const key = useQuery({ queryKey: phoneKeys.key, queryFn: keyStatus, enabled: can, staleTime: 0, refetchOnMount: 'always' })
  const ask = useAction(registerThisAndroid, { invalidate: [phoneKeys.me, phoneKeys.key], success: 'Sent to the Master for approval.' })

  const m = me.data
  if (!m || (can && key.isPending)) return null

  // On Android, "this phone" is the one whose key the app holds; elsewhere the person can only be pointed at My Phone.
  const mine = !can || (m.kind === 'android_key' && !!key.data?.deviceId && m.device_id === key.data.deviceId)
  let pill: { tone: 'ok' | 'warn' | 'bad' | 'quiet'; text: string }
  let line: string
  let label = ''
  if (m.status === 'APPROVED' && mine) {
    pill = { tone: 'ok', text: 'Registered' }
    line = [m.kind_label, m.model].filter(Boolean).join(' · ') || 'This phone can clock you in.'
  } else if (m.status === 'APPROVED') {
    pill = { tone: 'warn', text: 'Another phone' }
    line = `The Master approved ${m.model || 'another phone'} for you, not this one.`
    label = CHANGED
  } else if (m.status === 'PENDING' && mine) {
    pill = { tone: 'warn', text: 'Waiting for the Master' }
    line = 'You can clock in as soon as it is approved. You will get a notice.'
  } else if (m.status === 'PENDING') {
    pill = { tone: 'warn', text: 'Another phone' }
    line = 'A different phone is waiting for approval.'
    label = CHANGED
  } else {
    pill = { tone: m.status === 'none' ? 'quiet' : 'bad', text: m.status === 'none' ? 'Not registered' : m.status === 'REJECTED' ? 'Turned down' : 'Taken off' }
    line = m.revoke_reason ? `The Master said: ${m.revoke_reason}` : 'Register this phone so the Master can approve it for clock-in.'
    label = m.status === 'none' ? 'Register this phone' : AGAIN
  }

  return (
    <Sheet className="mt-3.5">
      <div className="flex items-start gap-3">
        <span className="grid size-11 shrink-0 place-items-center rounded-[14px] bg-primary/10 text-primary"><Smartphone className="size-5" /></span>
        <div className="min-w-0 flex-1 leading-tight">
          <div className="flex flex-wrap items-center gap-2"><b className="text-[15px] font-semibold">Clock-in phone</b><Pill tone={pill.tone}>{pill.text}</Pill></div>
          <p className="mt-1 text-[13px] text-muted-foreground">{line}</p>
        </div>
      </div>
      {(label === CHANGED || label === AGAIN) && can && (
        <ChangePhoneAsk question={label === AGAIN ? WHY_AGAIN : undefined} label={label} busy={ask.isPending} onSend={(note) => ask.mutate(note)} className={cn(redBtn, 'mt-3 h-11 w-full text-sm disabled:opacity-60')} />
      )}
      {label && label !== CHANGED && label !== AGAIN && can && (
        <button type="button" disabled={ask.isPending} onClick={() => ask.mutate(undefined)} className={cn(redBtn, 'mt-3 h-11 w-full text-sm disabled:opacity-60')}>
          {ask.isPending ? 'Sending…' : label}
        </button>
      )}
      {/* An iPhone (or an app that cannot make the key) is set up on the My Phone screen. */}
      {label && !can && (
        <Link to="/me/phone" className={cn(redBtn, 'mt-3 h-11 w-full text-sm')}>{isApplePhone() ? 'Set up this iPhone' : 'Open My Phone'}<ChevronRight className="size-4" /></Link>
      )}
    </Sheet>
  )
}
