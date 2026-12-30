import { useState } from 'react'
import { Badge, Modal, Select, Skeleton } from '@/components/ui'
import { usePersonDays, type DayKind, type PersonDay, type PersonDays as Record_ } from '@/api/attendance'
import { plural } from '@/lib/format'
import { dayMonthYear, monthName } from '@/features/payroll/period'

const KIND: Record<DayKind, { word: string; tone: 'success' | 'danger' | 'info' | 'warning' | 'neutral' }> = {
  present: { word: 'Present', tone: 'success' }, absent: { word: 'Absent', tone: 'danger' }, leave: { word: 'Leave', tone: 'info' }, holiday: { word: 'Holiday', tone: 'neutral' },
  off: { word: 'Weekly off', tone: 'neutral' }, unrecorded: { word: 'No record', tone: 'neutral' }, ahead: { word: 'To come', tone: 'neutral' }, away: { word: 'Not employed', tone: 'neutral' },
}
type Pick = 'all' | 'present' | 'absent' | 'late' | 'no_clock_out' | 'leave'
const PICK: Record<Pick, (d: PersonDay) => boolean> = {
  all: () => true, present: (d) => d.kind === 'present', absent: (d) => d.kind === 'absent', late: (d) => d.late_minutes > 0, no_clock_out: (d) => d.no_clock_out, leave: (d) => d.kind === 'leave',
}

/** 8.5 as 8h 30m. */
export const hoursMinutes = (h: number) => { const m = Math.round(h * 60); return m ? `${Math.floor(m / 60)}h${m % 60 ? ` ${m % 60}m` : ''}` : '0h' }
const weekday = (iso: string) => new Date(iso + 'T00:00:00').toLocaleDateString('en-IN', { weekday: 'short' })
const shortDay = (iso: string) => new Date(iso + 'T00:00:00').toLocaleDateString('en-IN', { day: '2-digit', month: 'short' })
const late = (m: number) => (m >= 60 ? hoursMinutes(m / 60) : `${m} min`)

/** Every day of one person's pay month: when they came and left, their hours, and what payroll counts. `month` opens on
 * another than the one being worked on. */
export function PersonDaysModal({ person, month, onClose }: { person: { id: number; name: string } | null; month?: string; onClose: () => void }) {
  return (
    <Modal open={!!person} onOpenChange={(o) => !o && onClose()} size="xl" title={person ? `Attendance of ${person.name}` : 'Attendance'} description="Every day of the pay month: in, out and hours worked, and how payroll counts it.">
      {person && <Days key={`${person.id}-${month ?? ''}`} id={person.id} start={month ?? ''} />}
    </Modal>
  )
}

function Days({ id, start }: { id: number; start: string }) {
  const [month, setMonth] = useState(start)
  const [pick, setPick] = useState<Pick>('all')
  const q = usePersonDays(id, month)
  const d = q.data
  if (q.error) return <p role="alert" className="text-sm text-danger">{q.error.message}</p>
  if (!d) return <Skeleton className="h-80 w-full" />
  const c = d.counts
  const chips: [Pick, string, number][] = [['all', 'All days', d.days.length], ['present', 'Present', c.present], ['absent', 'Absent', c.absent], ['late', 'Late', c.late], ['no_clock_out', 'No clock-out', c.no_clock_out], ['leave', 'Leave', c.leave]]
  const shown = d.days.filter(PICK[pick])
  const months = d.months.some((m) => m.month === d.month) ? d.months : [{ month: d.month, period_start: d.period_start, period_end: d.period_end }, ...d.months]
  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <div className="w-48"><Select aria-label="Pay month" value={d.month} onChange={(e) => { setMonth(e.target.value); setPick('all') }} options={months.map((m) => ({ value: m.month, label: monthName(m.month) }))} /></div>
        <span className="text-[13px] text-muted-foreground">{dayMonthYear(d.period_start)} to {dayMonthYear(d.period_end)}{d.employee.job_title && `, ${d.employee.job_title}`}</span>
      </div>
      <dl className="mb-3 grid grid-cols-3 gap-2 sm:grid-cols-6">
        {([['Present', c.present], ['Absent', c.absent], ['Leave', c.leave], ['Late', c.late], ['Hours worked', hoursMinutes(c.hours)], ['Average a day', hoursMinutes(c.average_hours)]] as const).map(([label, value]) => (
          <div key={label} className="rounded-lg border border-border px-3 py-2"><dt className="text-[12px] text-muted-foreground">{label}</dt><dd className={'text-lg font-semibold tabular-nums ' + (label === 'Absent' && c.absent ? 'text-danger' : '')}>{value}</dd></div>
        ))}
      </dl>
      <Counted d={d} />
      <div role="group" aria-label="Which days" className="my-3 flex flex-wrap gap-1.5">
        {chips.filter(([key, , n]) => n > 0 || key === 'all').map(([key, label, n]) => (
          <button key={key} type="button" aria-pressed={pick === key} onClick={() => setPick(key)} className={'rounded-full border px-3 py-1 text-[13px] ' + (pick === key ? 'border-primary bg-primary/10 font-medium text-primary' : 'border-border text-muted-foreground hover:text-foreground')}>{label} {n}</button>
        ))}
      </div>
      <div className="max-h-[calc(92dvh-27rem)] min-h-48 overflow-auto rounded-lg border border-border">
        <table className="w-full whitespace-nowrap text-sm tabular-nums [&_td]:px-3 [&_td]:py-1.5 [&_th]:px-3 [&_th]:py-2 [&_th]:font-medium">
          <thead className="sticky top-0 z-10 bg-card text-left text-[12px] text-muted-foreground"><tr className="border-b border-border"><th>Date</th><th>Status</th><th>In</th><th>Out</th><th className="text-right">Hours</th><th className="text-right">Overtime</th><th>Where</th></tr></thead>
          <tbody>{shown.map((x) => (
            <tr key={x.date} className={'border-b border-border/60 last:border-0 ' + (x.kind === 'absent' ? 'bg-danger/5' : ['off', 'holiday', 'ahead', 'away'].includes(x.kind) ? 'text-muted-foreground' : '')}>
              <td><span className="font-medium">{shortDay(x.date)}</span> <span className="text-muted-foreground">{weekday(x.date)}</span></td>
              <td><span className="flex flex-wrap items-center gap-1.5"><Badge tone={KIND[x.kind].tone} dot>{KIND[x.kind].word}</Badge>{x.label && x.label !== KIND[x.kind].word && <span className="text-[12px] text-muted-foreground">{x.label}</span>}{x.late_minutes > 0 && <Badge tone="warning">Late {late(x.late_minutes)}</Badge>}{x.no_clock_out && <Badge tone="warning">No clock-out</Badge>}</span></td>
              <td>{x.clock_in.slice(0, 5) || '-'}</td>
              <td>{x.clock_out.slice(0, 5) || '-'}</td>
              <td className="text-right">{x.hours ? hoursMinutes(x.hours) : '-'}</td>
              <td className="text-right">{x.overtime ? hoursMinutes(x.overtime) : '-'}</td>
              <td className="max-w-48 truncate" title={[x.site, x.place, x.note].filter(Boolean).join(' - ')}>{x.site || x.place || '-'}</td>
            </tr>
          ))}</tbody>
          {pick !== 'leave' && pick !== 'absent' && <tfoot className="sticky bottom-0 bg-card font-semibold"><tr className="border-t border-border"><td colSpan={4}>{pick === 'all' ? 'Total' : `Total of these ${plural(shown.length, 'day')}`}</td><td className="text-right">{hoursMinutes(shown.reduce((t, x) => t + x.hours, 0))}</td><td className="text-right">{hoursMinutes(shown.reduce((t, x) => t + x.overtime, 0))}</td><td /></tr></tfoot>}
        </table>
      </div>
    </div>
  )
}

/** What payroll makes of the month, and what the payslip pays where HR has corrected it. */
function Counted({ d }: { d: Record_ }) {
  if (!d.pay) return <p className="text-[13px] text-muted-foreground">They are not paid by the month, so payroll pays the hours rather than the days.</p>
  const p = d.pay
  if (!p.tracked) return <p className="text-[13px] text-muted-foreground">They have never clocked in, so payroll does not hold any day against them.</p>
  const lost = [p.absent && `${p.absent} absent`, p.unpaid_leave && `${p.unpaid_leave} unpaid leave`, p.excess_leave && `${p.excess_leave} leave over the entitlement`, p.late_penalty && `${p.late_penalty} for ${p.late_count} late arrivals`].filter(Boolean)
  const corrected = d.payslip && d.payslip.paid_days !== p.paid_days
  return (
    <p role="status" className="rounded-lg bg-muted/50 px-3 py-2 text-[13px]">
      Payroll counts <strong>{p.paid_days} of {p.working_days} working days</strong>{lost.length > 0 && `; days not paid: ${lost.join(', ')}`}.
      {corrected && <> Payslip {d.payslip!.number} pays <strong>{d.payslip!.paid_days}</strong>.</>}
    </p>
  )
}
