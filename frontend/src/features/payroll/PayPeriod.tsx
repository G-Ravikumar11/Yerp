import { useState } from 'react'
import { CalendarRange } from 'lucide-react'
import { Button, Field, Input, Modal, Select } from '@/components/ui'
import { payKeys, savePayPeriod, usePayPeriod, usePayPeriodPreview, type PayPeriod as Period } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { cycleName, dayMonthYear, monthName, ordinal } from './period'

/** Which days a pay month covers, the calendar month or a cycle such as the 26th to the 25th, and the button to change it. */
export function PayPeriod() {
  const canManage = useSession().can('people.manage')
  const q = usePayPeriod()
  const [open, setOpen] = useState(false)
  const p = q.data
  if (!p?.months) return null
  const now = p.months.find((m) => m.month === p.working_month)
  const next = p.upcoming[0]
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-card px-4 py-3">
      <div className="min-w-0">
        <p className="text-sm font-medium">Pay period: {cycleName(p.start_day)}</p>
        <p className="text-[13px] text-muted-foreground">
          {now && `${monthName(now.month)} payroll covers ${dayMonthYear(now.period_start)} to ${dayMonthYear(now.period_end)}.`}
          {next && ` From ${monthName(next.from_month)} it is ${cycleName(next.start_day)}.`}
        </p>
      </div>
      {canManage && <Button size="sm" variant="outline" onClick={() => setOpen(true)}><CalendarRange /> Change</Button>}
      <Modal open={open} onOpenChange={setOpen} title="Change the pay period" size="lg" description="Choose the day each pay month starts on. A pay month is named after the month it ends in: 26 November to 25 December is December's payroll.">
        {open && <Form period={p} onClose={() => setOpen(false)} />}
      </Modal>
    </div>
  )
}

function Form({ period, onClose }: { period: Period; onClose: () => void }) {
  const [day, setDay] = useState(String(period.upcoming.at(-1)?.start_day ?? period.start_day))
  const [month, setMonth] = useState(period.suggested_from)
  const [first, setFirst] = useState('')            // the first day, once typed; else the one the server works out
  const look = usePayPeriodPreview(Number(day), month, first)
  const d = look.data
  const save = useAction(() => savePayPeriod(Number(day), month, first), { invalidate: [payKeys.all], success: (r) => r.message, onSuccess: onClose })
  const error = save.error || look.error
  if (!period.can_start_from.length) return <p className="text-sm text-muted-foreground">Every month around now is already approved, so there is no month to change yet.</p>
  return (
    <div>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Pay month starts on" htmlFor="pp-day"><Select id="pp-day" value={day} onChange={(e) => { setDay(e.target.value); setFirst('') }} options={Array.from({ length: 28 }, (_, i) => ({ value: String(i + 1), label: i ? `${ordinal(i + 1)} to ${ordinal(i)}` : '1st to month end' }))} /></Field>
        <Field label="Beginning with the payroll of" htmlFor="pp-month"><Select id="pp-month" value={month} onChange={(e) => { setMonth(e.target.value); setFirst('') }} options={period.can_start_from.map((m) => ({ value: m, label: monthName(m) }))} /></Field>
        <Field label="Its first day" htmlFor="pp-first"><Input id="pp-first" type="date" value={first || d?.first.period_start || ''} min={d?.earliest} max={d?.latest} disabled={!first && (!d || d.earliest === d.latest)} onChange={(e) => setFirst(e.target.value)} /></Field>
      </div>
      {d && !error && (
        <div role="status" className="mt-4 rounded-lg bg-muted/50 p-3 text-sm">
          <p><strong>{monthName(d.first.month)}</strong>: {dayMonthYear(d.first.period_start)} to {dayMonthYear(d.first.period_end)} ({d.first.days} days)</p>
          <p><strong>{monthName(d.next.month)}</strong>: {dayMonthYear(d.next.period_start)} to {dayMonthYear(d.next.period_end)}, and so on every month</p>
          {(d.first.days < 28 || d.first.days > 31) && <p className="mt-2 text-[13px] text-muted-foreground">{monthName(d.first.month)} is {d.first.days < 28 ? 'shorter' : 'longer'} than usual because it joins the old dates to the new ones. Monthly salaries are still one full month's pay for it, less any loss of pay.</p>}
          {d.overlaps && <p className="mt-2 text-[13px] text-warning">Some of these days are already on an earlier month's payslips. Anybody who has one will be skipped when {monthName(d.first.month)} is run.</p>}
        </div>
      )}
      <p className="mt-3 text-[13px] text-muted-foreground">Attendance, overtime, late marks and loss of pay are counted over these dates. Months before {monthName(month)} keep the dates they have.</p>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {error && <p role="alert" className="mr-auto text-[13px] text-danger">{error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!d || !!look.error} onClick={() => save.mutate()}>Save pay period</Button>
      </div>
    </div>
  )
}
