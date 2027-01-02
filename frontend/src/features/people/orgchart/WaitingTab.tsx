import { Link } from 'react-router-dom'
import { Button, Card, Skeleton } from '@/components/ui'
import type { OrgChart, Waiting } from '@/api/orgChart'
import { initials } from '@/lib/session'
import { plural } from '@/lib/format'
import { cn } from '@/lib/utils'
import { daysSince } from './tree'

/** Longer than this on one desk is late. */
const LATE = 3

/** Where the approvals stand: whose desk holds how many, and for how long, the longest wait first. */
export function WaitingTab({ chart, waiting, failed, onPerson }: { chart: OrgChart; waiting?: Waiting; failed: boolean; onPerson: (id: number) => void }) {
  if (failed) return <p role="alert" className="text-sm text-danger">Could not read what is waiting.</p>
  if (!waiting) return <Skeleton className="h-64 w-full" />
  const rows = Object.entries(waiting.counts).map(([id, n]) => ({ id: Number(id), n, days: waiting.oldest[id] ? daysSince(waiting.oldest[id]) : 0, p: chart.people.find((x) => x.id === Number(id)) }))
    .filter((r) => r.id === 0 || r.p).sort((a, b) => b.days - a.days || b.n - a.n)
  if (!rows.length) return <p className="text-sm text-muted-foreground">Nothing is waiting on anybody.</p>
  const most = Math.max(...rows.map((r) => r.n))
  const late = rows.filter((r) => r.days > LATE).length
  return (
    <div className="grid grid-cols-1 gap-3">
      <p className="text-sm text-muted-foreground">{late ? `${plural(late, 'desk has', 'desks have')} had something for more than ${LATE} days.` : `Nothing has waited more than ${LATE} days.`} A paper any one of several people may decide is counted for each of them.</p>
      <Card className="overflow-hidden">
        <ul className="divide-y divide-border">
          {rows.map((r) => (
            <li key={r.id} className="grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-2 px-4 py-3">
              <span className="grid size-9 place-items-center rounded-full bg-primary-soft text-[13px] font-semibold text-primary" aria-hidden>{initials(r.p?.name ?? chart.master.name)}</span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold">{r.p?.name ?? chart.master.name} <span className="font-normal text-muted-foreground">{r.p ? r.p.title : 'Master'}</span></p>
                <p className={cn('text-[12.5px]', r.days > LATE ? 'text-warning' : 'text-muted-foreground')}>{r.n} waiting, the oldest {r.days ? `for ${plural(r.days, 'day')}` : 'since today'}{r.p?.today === 'leave' && ' · on leave today'}</p>
                <div className="mt-1.5 h-1.5 max-w-md rounded-full bg-muted"><div className={cn('h-full rounded-full', r.days > LATE ? 'bg-warning' : 'bg-primary')} style={{ width: `${(r.n / most) * 100}%` }} /></div>
              </div>
              {r.p ? <Button variant="outline" size="sm" onClick={() => onPerson(r.id)}>See them</Button> : <Button variant="outline" size="sm" asChild><Link to="/approvals">Approvals</Link></Button>}
            </li>
          ))}
        </ul>
      </Card>
    </div>
  )
}
