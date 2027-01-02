import { useState } from 'react'
import { Skeleton, Stat, StatGrid, Badge, Button, Input } from '@/components/ui'
import { attKeys, clockFor, useAttStats, useBySite, useLive, type LivePerson } from '@/api/attendance'
import { useAction } from '@/lib/mutate'
import { plural } from '@/lib/format'
import { PersonDaysModal } from './PersonDays'
import { useCardViews } from '@/components/data/cardViews'

const state = (p: LivePerson) => (p.clock_in && !p.clock_out ? 'working' : p.clock_out ? 'done' : 'absent')

/** Who is in today: the figures, where they are, and a board of everybody. */
export function TodayTab({ site: chosen = '' }: { site?: string }) {
  const stats = useAttStats(chosen)
  const live = useLive(chosen)
  const site = useBySite()
  const clock = useAction((v: { id: number; which: 'in' | 'out' }) => clockFor(v.id, v.which), { invalidate: [attKeys.all], success: (r) => r.message })
  const [person, setPerson] = useState<{ id: number; name: string } | null>(null)
  const rows = live.data ?? []
  // What the server says each person is counted under, so the people a card opens are exactly the people in its figure.
  const isWorking = (p: LivePerson) => p.counted === 'present' && state(p) === 'working'
  const cards = useCardViews({
    employees: { label: 'Employees', test: () => true },
    present: { label: 'Present today', test: (p: LivePerson) => p.counted === 'present' },
    absent: { label: 'Absent today', test: (p: LivePerson) => p.counted === 'absent' },
    hours: { label: 'Hours so far, longest first', test: (p: LivePerson) => p.counted === 'present' },
    working: { label: 'Working now', test: isWorking },
  })
  const working = rows.filter(isWorking).length
  const [typed, setTyped] = useState('')
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean)
  const listed = cards.show === 'hours' ? cards.of(rows).sort((a, b) => (b.hours_so_far ?? 0) - (a.hours_so_far ?? 0)) : cards.of(rows)
  const shown = listed.filter((p) => words.every((w) => `${p.full_name} ${p.job_title ?? ''} ${p.department ?? ''}`.toLowerCase().includes(w)))
  const s = stats.data
  const s2 = site.data
  const places = s2?.sites.filter((x) => !chosen || String(x.job_id) === chosen) ?? []
  const nowhere = !chosen || chosen === 'none' ? (s2?.elsewhere ?? []) : []

  return (
    <>
      <StatGrid>
        <Stat {...cards.card('employees')} label="Employees" value={s?.total_employees ?? 0} loading={stats.isPending} />
        <Stat {...cards.card('present')} label="Present today" value={s?.present ?? 0} tone="success" loading={stats.isPending} />
        <Stat {...cards.card('absent')} label="Absent today" value={s?.absent ?? 0} tone={s?.absent ? 'danger' : undefined} loading={stats.isPending} />
        <Stat {...cards.card('hours')} label="Average hours so far" value={`${s?.avg_hours ?? 0}h`} loading={stats.isPending} />
        <Stat {...cards.card('working')} label="Working now" value={working} loading={live.isPending} />
      </StatGrid>
      {!!s?.elsewhere && <p className="-mt-3 mb-6 text-[13px] text-muted-foreground">{plural(s.elsewhere, 'person', 'people')} {chosen === 'none' ? 'put on no site clocked in at one' : 'on this site clocked in somewhere else'} today, so {s.elsewhere === 1 ? 'is' : 'are'} neither present here nor absent.</p>}

      {!!s && !s.holiday && s.weekly_off && <p className="-mt-3 mb-6 text-[13px] text-muted-foreground">Today is the weekly day off, so nobody is counted absent.</p>}

      {/* With a card open, the people it counted come straight under the cards. */}
      {!cards.show && <section aria-label="Today by site" className="mb-6 rounded-xl border border-border bg-card p-4 shadow-card">
        <h2 className="text-sm font-semibold">Today by site</h2>
        <p className="mb-2 text-xs text-muted-foreground">Clock-ins inside each project's site location.</p>
        {site.isPending ? <Skeleton className="h-10 w-full" /> : !s2?.fenced_sites ? (
          <p className="text-[13px] text-muted-foreground">No project has a site location yet. Add one on the project and clock-ins there are counted on it.</p>
        ) : (
          <div className="grid gap-2">
            {places.map((x) => (
              <div key={x.job_id} className="border-b border-border pb-2 last:border-0">
                <p className="text-sm"><strong>{x.project}</strong> <span className="text-xs text-muted-foreground">{plural(x.people.length, 'person', 'people')} on site</span></p>
                <div className="mt-1 flex flex-wrap gap-1.5">{x.people.length ? x.people.map((p, i) => <Badge key={i}>{p.employee} - {p.clock_in.slice(0, 5)}</Badge>) : <span className="text-xs text-muted-foreground">nobody clocked in here</span>}</div>
              </div>
            ))}
            {chosen && !places.length && !nowhere.length && <p className="text-[13px] text-muted-foreground">Nobody clocked in {chosen === 'none' ? 'away from the sites' : 'here'} today.</p>}
            {nowhere.length > 0 && <div><p className="text-sm font-semibold text-warning">Not at any site</p><div className="mt-1 flex flex-wrap gap-1.5">{nowhere.map((p, i) => <Badge key={i} tone="warning">{p.employee} - {p.clock_in.slice(0, 5)}</Badge>)}</div></div>}
          </div>
        )}
      </section>}

      {cards.note}
      <h2 className="mb-3 text-sm font-semibold">{cards.show ? `${plural(shown.length, 'person', 'people')}` : chosen ? `People (${rows.length})` : 'Everybody'} <span className="font-normal text-muted-foreground">- press a name to see all their days</span></h2>
      {listed.length > 0 && <Input type="search" aria-label="Search people" placeholder="Search by name, job title or department" className="mb-3 max-w-sm" value={typed} onChange={(e) => setTyped(e.target.value)} />}
      {listed.length > 0 && !shown.length && <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm">Nobody matches that.</p>}
      {live.isPending ? <Skeleton className="h-32 w-full" /> : listed.length > 0 && !shown.length ? null : cards.show && !shown.length ? <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm">{cards.show === 'absent' ? 'Nobody is absent today.' : cards.show === 'employees' ? 'No employees here yet.' : 'Nobody is in yet today.'}</p> : rows.length === 0 ? <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm">{chosen ? 'Nobody is put on this site and nobody clocked in there today. Put people on it under Employees, Access.' : 'No employees yet. Add some under People, Employees.'}</p> : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((p) => {
            const st = state(p)
            return (
              <section key={p.id} aria-label={p.full_name} className={`rounded-xl border bg-card p-4 shadow-card ${st === 'working' ? 'border-success/60' : st === 'done' ? 'border-info/50' : 'border-border'}`}>
                <button type="button" aria-label={`All the days of ${p.full_name}`} className="group flex w-full items-start gap-3 rounded-lg text-left" onClick={() => setPerson({ id: p.id, name: p.full_name })}>
                  <span className={`grid size-10 shrink-0 place-items-center rounded-full text-sm font-semibold ${st === 'working' ? 'bg-success/15 text-success' : 'bg-muted text-muted-foreground'}`}>{p.full_name.charAt(0)}</span>
                  <div className="min-w-0 flex-1"><p className="truncate font-medium underline-offset-2 group-hover:text-primary group-hover:underline">{p.full_name}</p><p className="truncate text-xs text-muted-foreground">{p.job_title || p.department || 'Employee'}</p></div>
                  <Badge tone={st === 'working' ? 'success' : st === 'done' ? 'info' : 'neutral'} dot>{st === 'working' ? 'Working' : st === 'done' ? 'Done' : p.leave || (p.counted === 'off' ? 'Day off' : p.counted === 'exempt' ? 'Does not clock in' : 'Not in')}</Badge>
                </button>
                <p className="tabular mt-3 flex justify-between text-[13px] text-muted-foreground"><span>In {p.clock_in ? p.clock_in.slice(0, 5) : '--:--'}</span><span>Out {p.clock_out ? p.clock_out.slice(0, 5) : '--:--'}</span><span>{p.clock_in ? Math.round((p.hours_so_far ?? p.total_hours ?? 0) * 10) / 10 : 0}h{st === 'working' && ' so far'}</span></p>
                {p.elsewhere && <p className="mt-1 text-xs text-warning">Clocked in {p.site ? `at ${p.site}` : 'away from the sites'}</p>}
                {p.check_type && <p className="mt-1 text-xs capitalize text-muted-foreground">{p.check_type}{p.location_label && ` - ${p.location_label.slice(0, 40)}`}</p>}
                {st !== 'done' && <Button size="sm" variant="outline" className="mt-3" loading={clock.isPending && clock.variables?.id === p.id} onClick={() => clock.mutate({ id: p.id, which: st === 'working' ? 'out' : 'in' })}>{st === 'working' ? 'Clock out' : 'Clock in'}</Button>}
              </section>
            )
          })}
        </div>
      )}
      <PersonDaysModal person={person} onClose={() => setPerson(null)} />
    </>
  )
}
