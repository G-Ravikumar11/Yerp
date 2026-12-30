import { useState } from 'react'
import { Link } from 'react-router-dom'
import { CalendarOff } from 'lucide-react'
import { Badge, Button, Select, Skeleton } from '@/components/ui'
import { attKeys, saveAttSettings, useAttSettings, type AttSettings } from '@/api/attendance'
import { holidayKeys, markHoliday, unmarkHoliday, useHolidays } from '@/api/holidays'
import { payKeys } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'

const WEEK = [['1', 'Monday'], ['2', 'Tuesday'], ['3', 'Wednesday'], ['4', 'Thursday'], ['5', 'Friday'], ['6', 'Saturday'], ['7', 'Sunday']] as const
const nameOf = (d: string) => WEEK.find(([v]) => v === d)![1]
const weekdayOf = (iso: string) => String(((new Date(iso + 'T00:00:00').getDay() + 6) % 7) + 1)
const list = (names: string[]) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`)

/** The days nobody is expected at work, which payroll, attendance and leave all count by: the weekly off, and whichever
 * public holidays the Master gives. A public holiday is a working day until it is switched off here. */
export function DaysOff() {
  const q = useAttSettings()
  const mayChange = useSession().masterOr('settings.holidays')
  return (
    <section aria-label="Days off" className="max-w-2xl rounded-xl border border-border bg-card p-5 shadow-card">
      <h2 className="flex items-center gap-2 text-sm font-semibold"><CalendarOff className="size-4 text-primary" /> Days off</h2>
      <p className="mt-1 text-[13px] text-muted-foreground">Payroll, attendance and leave count by these.{!mayChange && ' Only the Master, or whoever the Master allows, changes them.'}</p>
      {q.data ? <WeeklyOff key={q.data.working_days} working={q.data.working_days} mayChange={mayChange} /> : <Skeleton className="mt-4 h-20 w-full" />}
      <PublicHolidays working={q.data?.working_days ?? ''} mayChange={mayChange} />
      <p className="mt-4 rounded-lg bg-muted/50 px-3 py-2 text-[13px] text-muted-foreground">Draft payslips already made keep the days they were counted on. To bring them up to date, open Payroll, press Review drafts, then Count days again. Approved months do not change.</p>
    </section>
  )
}

function WeeklyOff({ working, mayChange }: { working: string; mayChange: boolean }) {
  const [on, setOn] = useState(() => working.split(',').filter(Boolean))
  const next = [...on].sort().join(',')
  const off = WEEK.filter(([v]) => !on.includes(v)).map(([, n]) => n)
  const save = useAction(() => saveAttSettings({ working_days: next } as AttSettings), { invalidate: [attKeys.all, payKeys.all], success: off.length ? `Weekly off saved: ${list(off)}` : 'Saved: no weekly off' })
  return (
    <div className="mt-4 border-t border-border pt-4">
      <p className="text-sm font-medium">Weekly off</p>
      <p className="mb-2 text-[13px] text-muted-foreground">Press a day to make it the weekly off, or a working day again.</p>
      <div role="group" aria-label="Weekly off" className="flex flex-wrap gap-1.5">
        {WEEK.map(([v, name]) => {
          const isOff = !on.includes(v)
          return (
            <button key={v} type="button" aria-pressed={isOff} disabled={!mayChange || (!isOff && on.length === 1)} onClick={() => setOn((d) => (isOff ? [...d, v] : d.filter((x) => x !== v)))}
              className={'rounded-lg border px-3 py-1.5 text-[13px] disabled:cursor-not-allowed ' + (isOff ? 'border-primary bg-primary/10 font-semibold text-primary' : 'border-border text-foreground hover:bg-muted/60')}>
              {name}<span className="block text-[11px] font-normal text-muted-foreground">{isOff ? 'Off' : 'Working'}</span>
            </button>
          )
        })}
      </div>
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <p role="status" className="text-[13px] text-muted-foreground">{on.length} working days a week{off.length ? `; ${list(off)} off` : ', no weekly off'}.</p>
        {mayChange && <Button size="sm" loading={save.isPending} disabled={next === working} onClick={() => save.mutate()}>Save weekly off</Button>}
      </div>
    </div>
  )
}

function PublicHolidays({ working, mayChange }: { working: string; mayChange: boolean }) {
  const now = new Date().getFullYear()
  const [year, setYear] = useState(now)
  const q = useHolidays(year)
  // One row a date: the public holidays, and the business's own days off among them.
  const rows = new Map<string, { date: string; names: string[]; id?: number }>()
  for (const h of q.data ?? []) {
    const row = rows.get(h.date) ?? { date: h.date, names: [] }
    if (h.custom) row.id = h.id
    if (!row.names.some((n) => n.toLowerCase() === h.name.toLowerCase())) row.names.push(h.name)
    rows.set(h.date, row)
  }
  const set = useAction(async (r: { date: string; name: string; id?: number }) => {
    if (r.id) await unmarkHoliday(r.id)
    else await markHoliday({ date: r.date, name: r.name.slice(0, 100) })
  }, {
    invalidate: [holidayKeys.all, attKeys.all, payKeys.all], success: (_r, v) => `${v.name} is now a ${v.id ? 'working day' : 'day off'}`,
  })
  return (
    <div className="mt-5 border-t border-border pt-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div><p className="text-sm font-medium">Public holidays</p><p className="text-[13px] text-muted-foreground">Each one is a working day unless you switch it to a day off.</p></div>
        <div className="w-28"><Select aria-label="Year" value={String(year)} onChange={(e) => setYear(Number(e.target.value))} options={[now - 1, now, now + 1].map((y) => ({ value: String(y), label: String(y) }))} /></div>
      </div>
      {q.isPending ? <Skeleton className="mt-3 h-40 w-full" /> : q.error ? <p role="alert" className="mt-3 text-[13px] text-danger">{q.error.message}</p> : (
        <ul className="mt-3 max-h-80 divide-y divide-border overflow-auto rounded-lg border border-border">
          {[...rows.values()].map((r) => {
            const name = r.names.join(', ')
            const weekly = !!working && !working.split(',').includes(weekdayOf(r.date))
            const off = !!r.id
            return (
              <li key={r.date} className="flex items-center gap-3 px-3 py-2 text-sm">
                <span className="w-24 shrink-0 tabular-nums"><span className="font-medium">{new Date(r.date + 'T00:00:00').toLocaleDateString('en-IN', { day: '2-digit', month: 'short' })}</span> <span className="text-muted-foreground">{nameOf(weekdayOf(r.date)).slice(0, 3)}</span></span>
                <span className="min-w-0 flex-1">{name}</span>
                {weekly && !off ? <Badge>Weekly off</Badge> : <span className={'text-[12px] ' + (off ? 'font-medium text-primary' : 'text-muted-foreground')}>{off ? 'Day off' : 'Working day'}</span>}
                <button type="button" role="switch" aria-checked={off} aria-label={`${name} is a day off`} disabled={!mayChange || set.isPending || (weekly && !off)} onClick={() => set.mutate({ date: r.date, name, id: r.id })}
                  className={'relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-50 ' + (off ? 'bg-[var(--primary)]' : 'bg-muted-foreground/30')}>
                  <span className={'absolute top-0.5 size-4 rounded-full bg-white transition-all ' + (off ? 'left-[18px]' : 'left-0.5')} />
                </button>
              </li>
            )
          })}
        </ul>
      )}
      {mayChange && <p className="mt-2 text-[13px] text-muted-foreground">For another day off, such as a site shutdown, add it on the <Link to="/calendar" className="font-medium text-primary underline underline-offset-2">Calendar</Link>.</p>}
    </div>
  )
}
