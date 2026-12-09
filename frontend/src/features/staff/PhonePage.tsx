import { Capacitor } from '@capacitor/core'
import { Navigate } from 'react-router-dom'
import { useSession } from '@/lib/session'
import { useQuery } from '@tanstack/react-query'
import { Fingerprint, Smartphone } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { Badge, Button } from '@/components/ui'
import { WHY_AGAIN, isApplePhone, phoneKeys, registerPasskey, registerThisAndroid, useMyPhone, type MyPhone } from '@/api/phone'
import { deviceKeyAvailable, keyStatus } from '@/lib/deviceKey'
import { formatDate } from '@/lib/format'
import { useAction } from '@/lib/mutate'
import { ChangePhoneAsk } from './ChangePhoneAsk'

const TONE = { APPROVED: 'success', PENDING: 'warning', REJECTED: 'danger', REVOKED: 'danger', none: 'neutral' } as const
const WORDS = { APPROVED: 'Approved', PENDING: 'Waiting for the Master', REJECTED: 'Turned down', REVOKED: 'Taken off', none: 'No phone yet' } as const
const when = (t?: string) => (t ? formatDate(t.slice(0, 10)) : '-')

/** The MD keeps no attendance: this page is not theirs, and an old link to it lands on their front page. */
export default function PhonePage() {
  const { user } = useSession()
  return user?.noClock ? <Navigate to="/" replace /> : <MyPhoneScreen />
}

/**
 * My phone: the one phone the Master has approved for clocking in, and how to ask for another. An Android phone is set up by the
 * Y ERP app by itself the first time you open it; an iPhone is set up here, on the website, with a passkey (Face ID or Touch ID).
 */
function MyPhoneScreen() {
  const q = useMyPhone()
  const m: MyPhone | undefined = q.data
  const app = Capacitor.isNativePlatform()
  const refresh = { invalidate: [phoneKeys.me, phoneKeys.key] }
  const android = useAction(registerThisAndroid, { ...refresh, success: 'Sent to the Master for approval.' })
  const passkey = useAction(registerPasskey, { ...refresh, success: 'Sent to the Master for approval.' })
  const status = m?.status ?? 'none'
  const key = useQuery({ queryKey: phoneKeys.key, queryFn: keyStatus, enabled: deviceKeyAvailable(), staleTime: 0, refetchOnMount: 'always' })
  // This phone is the approved one: there is nothing to ask for.
  const mineHere = status === 'APPROVED' && m?.kind === 'android_key' && !!key.data?.deviceId && m.device_id === key.data.deviceId
  const asking = status === 'APPROVED' ? 'I changed my phone' : status === 'PENDING' || status === 'REJECTED' || status === 'REVOKED' ? 'Ask again' : 'Ask for approval'

  return (
    <>
      <PageHeader eyebrow="My work" title="My Phone" description="You clock in from one phone the Master has approved, and every clock-in needs that phone's own unlock: your fingerprint, face or PIN." />
      <section className="rounded-xl border border-border bg-card p-5 shadow-card" aria-label="Your approved phone">
        <div className="flex items-start gap-3">
          <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary"><Smartphone className="size-5" /></span>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <b className="text-base font-semibold">{m?.kind_label ?? 'No phone registered'}</b>
              <Badge tone={TONE[status]} dot>{WORDS[status]}</Badge>
            </div>
            {m && m.status !== 'none' && (
              <dl className="mt-3 grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:max-w-md">
                {m.model && <><dt className="text-muted-foreground">Phone</dt><dd>{m.model}{m.os_version ? ` (Android ${m.os_version})` : ''}</dd></>}
                <dt className="text-muted-foreground">Asked</dt><dd>{when(m.requested_at)}</dd>
                {m.approved_at && <><dt className="text-muted-foreground">Approved</dt><dd>{when(m.approved_at)}{m.approved_by_name ? ` by ${m.approved_by_name}` : ''}</dd></>}
                {m.last_used_at && <><dt className="text-muted-foreground">Last used</dt><dd>{when(m.last_used_at)}</dd></>}
                {m.revoked_at && <><dt className="text-muted-foreground">Ended</dt><dd>{when(m.revoked_at)}</dd></>}
              </dl>
            )}
            {m?.revoke_reason && <p className="mt-3 text-sm text-muted-foreground">The Master said: {m.revoke_reason}</p>}
          </div>
        </div>

        <div className="mt-5 border-t border-border pt-4 text-sm">
          {deviceKeyAvailable() ? (
            <>
              <p className="text-muted-foreground">This phone makes its own key the first time you open the app. The key stays inside the phone and signs each clock-in only after you unlock it.</p>
              {mineHere ? null : status === 'APPROVED' || status === 'REJECTED' || status === 'REVOKED'
                ? <ChangePhoneAsk question={status === 'APPROVED' ? undefined : WHY_AGAIN} label={asking} busy={android.isPending} onSend={(note) => android.mutate(note)} />
                : <Button className="mt-3" loading={android.isPending} onClick={() => android.mutate(undefined)}><Smartphone /> {asking}</Button>}
            </>
          ) : app ? (
            <p className="text-muted-foreground">{m?.signed_only === true
              ? 'The Master has switched on phone-signed clock-in, and this version of the app cannot sign. Install the latest app, then open this screen again.'
              : 'This version of the Y ERP app cannot register a phone. You can still clock in as usual for now; install the latest app, then open this screen again.'}</p>
          ) : isApplePhone() ? (
            <>
              <p className="text-muted-foreground">On an iPhone you clock in from this website. Make a passkey on this iPhone (Face ID, Touch ID or your passcode); the Master approves it once, and each clock-in then needs a selfie and your face or passcode.</p>
              {status === 'APPROVED'
                ? <ChangePhoneAsk label={asking} busy={passkey.isPending} onSend={(note) => passkey.mutate(note)} />
                : <Button className="mt-3" loading={passkey.isPending} onClick={() => passkey.mutate(undefined)}><Fingerprint /> {status === 'none' ? 'Set up this iPhone' : asking.replace('this phone', 'this iPhone')}</Button>}
            </>
          ) : (
            <p className="text-muted-foreground">Clock in from the Y ERP app on your phone. On an Android phone the app sets itself up the first time you open it; on an iPhone, open this page on the iPhone.</p>
          )}
        </div>
      </section>
    </>
  )
}
