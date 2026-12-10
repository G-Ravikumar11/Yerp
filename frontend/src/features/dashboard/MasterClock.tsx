import { useEffect, useState } from 'react'
import { Clock, LogIn, LogOut } from 'lucide-react'
import { Button } from '@/components/ui'
import { masterClockKey, masterPunch, useMasterClock } from '@/api/masterClock'
import { useAction } from '@/lib/mutate'

const hm = (seconds: number) => {
  const m = Math.max(0, Math.floor(seconds / 60))
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, '0')}m`
}

/** The Master's own clock, beside Approvals on the Command Center: clock in and out wherever they are. */
export function MasterClock() {
  const q = useMasterClock()
  const go = useAction((which: 'in' | 'out') => masterPunch(which), { invalidate: [masterClockKey], success: (r, w) => r.message || (w === 'in' ? 'Clocked in' : 'Clocked out') })
  const [, tick] = useState(0)
  const c = q.data
  const working = !!c?.clocked_in && !c?.clock_out
  useEffect(() => {
    if (!working) return
    const t = window.setInterval(() => tick((n) => n + 1), 30_000)
    return () => window.clearInterval(t)
  }, [working])
  if (!c) return null

  if (working) {
    const worked = c.elapsed_seconds + Math.max(0, (Date.now() - q.dataUpdatedAt) / 1000)
    return (
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground" aria-label="Your clock">
          <Clock className="size-3.5" /> In since {c.clock_in.slice(0, 5)} · {hm(worked)}
        </span>
        <Button variant="outline" className="border-danger/60 text-danger hover:bg-danger/10" loading={go.isPending} onClick={() => go.mutate('out')}><LogOut /> Clock out</Button>
      </div>
    )
  }
  if (c.clock_out) {
    return <span className="inline-flex items-center gap-1.5 text-[13px] text-muted-foreground"><Clock className="size-3.5" /> {c.clock_in.slice(0, 5)} to {c.clock_out.slice(0, 5)} · {hm(c.total_hours * 3600)}</span>
  }
  return <Button variant="outline" loading={go.isPending} onClick={() => go.mutate('in')}><LogIn /> Clock in</Button>
}
