import { useState } from 'react'
import { Button, Field, Input, NumField, Skeleton } from '@/components/ui'
import { attKeys, saveAttSettings, useAttSettings, type AttSettings } from '@/api/attendance'
import { useAction } from '@/lib/mutate'
import { masterPhoneKeys, setSignedClock, useSignedClock } from '@/api/phone'
import { approvalKeys } from '@/api/approvals'

const DAYS = [['1', 'Mon'], ['2', 'Tue'], ['3', 'Wed'], ['4', 'Thu'], ['5', 'Fri'], ['6', 'Sat'], ['7', 'Sun']] as const

export function SettingsTab() {
  const q = useAttSettings()
  if (q.isPending || !q.data) return <Skeleton className="h-64 w-full max-w-2xl" />
  return (
    <div className="space-y-5">
      <SignedClockSwitch />
      <Form initial={q.data} />
    </div>
  )
}

/**
 * Whether a clock-in counts only when the person's approved phone signed it with its own unlock. It is the Master's alone, and it
 * cannot be switched on while somebody who is paid still has no approved phone (they would be locked out), unless the Master
 * says to go ahead anyway. The server refuses anybody else, so for them nothing is drawn.
 */
function SignedClockSwitch() {
  const q = useSignedClock()
  const refresh = { invalidate: [masterPhoneKeys.signed, masterPhoneKeys.list(0), approvalKeys.inbox] }
  const flip = useAction((a: { on: boolean; anyway?: boolean }) => setSignedClock(a.on, a.anyway), refresh)
  if (q.isPending || q.isError || !q.data) return null
  const { on, without_phone: n, people } = q.data
  return (
    <section aria-label="Phone-signed clock-in" className="max-w-2xl rounded-xl border border-border bg-card p-5 shadow-card">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold">Only phone-signed clock-ins count</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">When this is on, a clock-in or clock-out counts only if the person's own approved phone signed it with its unlock (fingerprint, face or PIN). Android uses the Y ERP app; an iPhone uses the website.</p>
        </div>
        <button type="button" role="switch" aria-checked={on} aria-label="Only phone-signed clock-ins count" disabled={flip.isPending}
          onClick={() => flip.mutate({ on: !on })}
          className={'relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-40 ' + (on ? 'bg-[var(--primary)]' : 'bg-muted-foreground/30')}>
          <span className={'absolute top-1 size-4 rounded-full bg-white transition-all ' + (on ? 'left-[26px]' : 'left-1')} />
        </button>
      </div>
      {n > 0 ? (
        <p role="status" className="mt-3 rounded-lg border border-warning/40 bg-warning/10 px-3 py-2 text-[13px]">
          <b>{n} paid {n === 1 ? 'person has' : 'people have'} no approved phone yet</b>{people.length ? `: ${people.slice(0, 8).join(', ')}${n > 8 ? ' and others' : ''}` : ''}.
          {!on && ' Switching this on would stop them clocking in. Approve their phones first (Approvals, or People, the person).'}
          {!on && <button type="button" className="ml-2 font-semibold text-primary underline" disabled={flip.isPending} onClick={() => window.confirm(`${n} ${n === 1 ? 'person' : 'people'} could not clock in until their phone is approved. Switch it on anyway?`) && flip.mutate({ on: true, anyway: true })}>Switch on anyway</button>}
        </p>
      ) : (
        <p className="mt-3 text-[13px] text-success">Everybody who is paid has an approved phone.</p>
      )}
    </section>
  )
}

function Form({ initial }: { initial: AttSettings }) {
  const [s, setS] = useState(initial)
  const set = <K extends keyof AttSettings>(k: K, v: AttSettings[K]) => setS((x) => ({ ...x, [k]: v }))
  const days = s.working_days.split(',').filter(Boolean)
  const toggle = (d: string) => set('working_days', (days.includes(d) ? days.filter((x) => x !== d) : [...days, d]).sort().join(',') || '1,2,3,4,5')
  const save = useAction(() => saveAttSettings(s), { invalidate: [attKeys.all], success: 'Settings saved' })
  return (
    <section aria-label="Attendance settings" className="max-w-2xl rounded-xl border border-border bg-card p-5 shadow-card">
      <h2 className="mb-4 text-sm font-semibold">Geofence and work hours</h2>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Office name" htmlFor="as-name"><Input id="as-name" value={s.office_name} onChange={(e) => set('office_name', e.target.value)} /></Field>
        <Field label="Geofence radius (metres)" htmlFor="as-radius"><NumField id="as-radius" value={s.geofence_radius} onValue={(n) => set('geofence_radius', n)} /></Field>
        <Field label="Office latitude" htmlFor="as-lat"><NumField id="as-lat" value={s.office_lat} onValue={(n) => set('office_lat', n)} /></Field>
        <Field label="Office longitude" htmlFor="as-lng"><NumField id="as-lng" value={s.office_lng} onValue={(n) => set('office_lng', n)} /></Field>
        <Field label="Work starts" htmlFor="as-start"><Input id="as-start" type="time" value={s.work_start} onChange={(e) => set('work_start', e.target.value)} /></Field>
        <Field label="Work ends" htmlFor="as-end"><Input id="as-end" type="time" value={s.work_end} onChange={(e) => set('work_end', e.target.value)} /></Field>
        <Field label="Grace period (minutes)" htmlFor="as-grace"><NumField id="as-grace" value={s.grace_minutes} onValue={(n) => set('grace_minutes', n)} /></Field>
        <Field label="Auto clock-out after (hours)" htmlFor="as-auto"><NumField id="as-auto" value={s.auto_clockout_hours} onValue={(n) => set('auto_clockout_hours', n)} /></Field>
        <Field label="Longest overtime (hours)" htmlFor="as-ot"><NumField id="as-ot" value={s.max_overtime_hours} onValue={(n) => set('max_overtime_hours', n)} /></Field>
        <Field label="Weakest GPS accepted (metres)" htmlFor="as-gps" hint="A position less sure than this is refused."><NumField id="as-gps" value={s.max_gps_accuracy ?? 150} onValue={(n) => set('max_gps_accuracy', n)} /></Field>
        <div className="flex flex-col justify-end gap-2 text-sm">
          <label className="flex items-center gap-2"><input type="checkbox" checked={s.job_lock !== false} onChange={(e) => set('job_lock', e.target.checked)} /> Site Lock: clock in only at the office or an assigned site</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={s.allow_remote} disabled={s.job_lock !== false} onChange={(e) => set('allow_remote', e.target.checked)} /> Allow remote clock-in{s.job_lock !== false ? ' (Site Lock is on)' : ''}</label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={s.require_location} onChange={(e) => set('require_location', e.target.checked)} /> Require location</label>
        </div>
      </div>
      <div className="mt-5 border-t border-border pt-4">
        <p className="mb-2 text-sm font-medium">Working days</p>
        <div className="flex flex-wrap gap-4 text-sm">{DAYS.map(([v, l]) => <label key={v} className="flex items-center gap-1.5"><input type="checkbox" checked={days.includes(v)} onChange={() => toggle(v)} /> {l}</label>)}</div>
        <p className="mt-1.5 text-[13px] text-muted-foreground">Leave this off and staff clock in themselves. Either way, signing in on a non-working day never records attendance, so someone opening the portal on a Sunday to read a payslip is not marked present. They can still clock in by hand if they really are working.</p>
      </div>
      <div className="mt-5 border-t border-border pt-4">
        <p className="mb-2 text-sm font-medium">Late arrivals and pay</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Lates before a penalty" htmlFor="as-late-n" hint="Every this many lates in a month cost the days below."><NumField id="as-late-n" value={s.late_threshold ?? 3} onValue={(n) => set('late_threshold', n)} /></Field>
          <Field label="Days of pay lost for each" htmlFor="as-late-d" hint="0.5 is a half day; 0 turns the penalty off."><NumField id="as-late-d" value={s.late_penalty_lop ?? 0.5} onValue={(n) => set('late_penalty_lop', n)} /></Field>
        </div>
        <p className="mt-1.5 text-[13px] text-muted-foreground">Taken as loss of pay when payslips are made, together with unpaid leave and days with neither attendance nor approved leave.</p>
        <label className="mt-3 flex items-center gap-2 text-sm"><input type="checkbox" checked={!!s.auto_email_on_approval} onChange={(e) => set('auto_email_on_approval', e.target.checked)} /> Email everybody their payslip when a month's payroll is approved</label>
      </div>
      <div className="mt-5 flex justify-end">
        <Button loading={save.isPending} onClick={() => save.mutate()}>Save settings</Button>
      </div>
    </section>
  )
}
