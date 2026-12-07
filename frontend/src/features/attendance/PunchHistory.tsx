import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Download, Fingerprint } from 'lucide-react'
import { Badge, Button, Input, Modal, Skeleton } from '@/components/ui'
import { apiUrl, get } from '@/lib/api'
import { spoken } from './biometricReport'

interface Punch { at: string; device: string; machine: string; site: string; direction: string; name_on_machine: string }
interface Day { date: string; first: string; last: string; punches: number; clock_in: string; clock_out: string; hours: number; status: string; auto_out?: boolean }
interface History { from: string; to: string; punches: Punch[]; days: Day[] }

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
const back = (today: string, n: number) => { const d = new Date(today + 'T12:00:00'); d.setDate(d.getDate() - n); return iso(d) }

/** Every punch one person made (or, with no person, everybody's as a workbook) between two days, each day with its
 *  first and last punch, the hours it came to, and each punch with its machine. */
export function PunchHistory({ person, onClose }: { person: { id: number; name: string } | null; onClose: () => void }) {
  const [today] = useState(() => iso(new Date()))
  const [start, setStart] = useState(() => back(iso(new Date()), 29))
  const [end, setEnd] = useState(today)
  const ok = !!start && !!end && start <= end
  const q = useQuery({
    queryKey: ['attendance', 'biometric', 'history', person?.id, start, end],
    queryFn: () => get<History>(`/api/biometric/employees/${person!.id}/punches?start=${start}&end=${end}`),
    enabled: !!person && ok,
  })
  const sheet = apiUrl(`/api/biometric/punches.xlsx?${person ? `employee_id=${person.id}&` : ''}start=${start}&end=${end}`)
  const byDay = new Map<string, Punch[]>()
  for (const p of q.data?.punches ?? []) byDay.set(p.at.slice(0, 10), [...(byDay.get(p.at.slice(0, 10)) ?? []), p])
  const days = [...(q.data?.days ?? [])].sort((a, b) => b.date.localeCompare(a.date))
  const hours = days.reduce((t, d) => t + d.hours, 0)
  const range = (n: number) => { setStart(back(today, n - 1)); setEnd(today) }
  const month = () => { setStart(today.slice(0, 8) + '01'); setEnd(today) }

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="lg" title={person ? `Punches - ${person.name}` : "Everybody's punches"}
      description={person ? 'Every punch on the machines, day by day.' : 'Every punch of every person, as an Excel workbook: each punch, then each day with its first and last punch.'}
      footer={<><Button variant="outline" onClick={onClose}>Close</Button><Button disabled={!ok} onClick={() => window.open(sheet, '_blank')}><Download /> Excel</Button></>}>
      <div className="mb-4 flex flex-wrap items-end gap-2">
        <label className="grid gap-1 text-xs text-muted-foreground">From<Input type="date" aria-label="From" className="h-9 w-40" max={end} value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label className="grid gap-1 text-xs text-muted-foreground">To<Input type="date" aria-label="To" className="h-9 w-40" min={start} max={today} value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <div className="flex flex-wrap gap-1">
          <Button size="sm" variant="ghost" onClick={() => range(7)}>7 days</Button>
          <Button size="sm" variant="ghost" onClick={() => range(30)}>30 days</Button>
          <Button size="sm" variant="ghost" onClick={month}>This month</Button>
          <Button size="sm" variant="ghost" onClick={() => range(90)}>90 days</Button>
        </div>
      </div>
      {!ok && <p className="text-sm text-danger">The start is after the end.</p>}
      {person && ok && (q.isPending ? <Skeleton className="h-40 w-full" /> : q.error ? <p className="text-sm text-danger">{q.error.message}</p> : days.length === 0 ? (
        <div className="grid place-items-center gap-2 py-10 text-center text-sm text-muted-foreground">
          <span className="grid size-10 place-items-center rounded-full bg-muted" aria-hidden><Fingerprint className="size-5" /></span>
          No punch from {spoken(start + ' 00:00', today).replace(' 00:00', '')} to {spoken(end + ' 00:00', today).replace(' 00:00', '')}.
        </div>
      ) : (
        <>
          <p className="mb-2 text-xs text-muted-foreground tabular">{days.length} day{days.length === 1 ? '' : 's'} · {q.data!.punches.length} punch{q.data!.punches.length === 1 ? '' : 'es'} · {hours.toFixed(1)} hours</p>
          <ul className="divide-y divide-border rounded-xl border border-border">
            {days.map((d) => (
              <li key={d.date} className="px-3 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-sm font-medium">{spoken(d.date + ' 00:00', today).replace(' 00:00', '')} <span className="ml-1 text-xs font-normal text-muted-foreground tabular">{d.punches === 1 ? `${d.first.slice(0, 5)} in · no punch out` : `${d.first.slice(0, 5)} - ${d.last.slice(0, 5)}`}</span></p>
                  <span className="flex items-center gap-2 text-xs text-muted-foreground tabular">
                    {d.hours > 0 && <span>{d.hours.toFixed(1)} h</span>}
                    {d.auto_out ? <Badge tone="warning" title={`No punch out came, so the day was closed ${d.clock_out.slice(0, 5)} by the auto clock-out. A punch out that arrives later puts the real time in.`}>Auto clock-out {d.clock_out.slice(0, 5)}</Badge> : d.status && <Badge tone={d.status === 'late' ? 'warning' : d.status === 'absent' ? 'danger' : 'success'}>{d.status === 'completed' ? 'Done' : d.status[0].toUpperCase() + d.status.slice(1)}</Badge>}
                  </span>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {(byDay.get(d.date) ?? []).map((p) => (
                    <span key={p.at + p.device} title={`${p.site}${p.name_on_machine ? ` - the machine says "${p.name_on_machine}"` : ''}`}
                      className="inline-flex items-center gap-1 rounded-md bg-muted px-2 py-0.5 text-xs tabular">
                      <strong className="font-semibold">{p.at.slice(11, 16)}</strong>
                      {p.direction && <span className={p.direction === 'out' ? 'text-info' : 'text-success'}>{p.direction}</span>}
                      <span className="text-muted-foreground">{p.machine}</span>
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        </>
      ))}
    </Modal>
  )
}
