import { ArrowRight, Crown } from 'lucide-react'
import type { OrgChart, RouteStep } from '@/api/orgChart'

/** A person's name that opens them on the chart. */
export function PersonLink({ chart, id, onPerson, title }: { chart: OrgChart; id: number; onPerson: (id: number) => void; title?: boolean }) {
  const p = chart.people.find((x) => x.id === id)
  if (!p) return null
  return (
    <button type="button" onClick={() => onPerson(id)} className="rounded-md border border-border bg-card px-2.5 py-1 text-left text-[13px] font-medium transition-colors hover:border-primary/60">
      {p.name}{title && p.title && <span className="font-normal text-muted-foreground"> · {p.title}</span>}
    </button>
  )
}

export const MasterChip = () => (
  <span className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary-soft px-2.5 py-1 text-[13px] font-medium"><Crown className="size-3.5 text-primary" aria-hidden />Master</span>
)

/** Who signs, first to last. When a step names several people, any one of them will do. */
export function RouteSteps({ chart, steps, onPerson }: { chart: OrgChart; steps: RouteStep[]; onPerson: (id: number) => void }) {
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-2">
      {steps.map((s, i) => (
        <li key={i} className="flex flex-wrap items-center gap-2">
          {i > 0 && <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-label="then" />}
          {s.note && <span className="text-[12.5px] text-muted-foreground">{s.note}:</span>}
          {s.people.map((id, n) => (
            <span key={id} className="flex items-center gap-2">
              {n > 0 && <span className="text-[12.5px] text-muted-foreground">or</span>}
              <PersonLink chart={chart} id={id} onPerson={onPerson} title={s.people.length === 1} />
            </span>
          ))}
          {s.master && s.people.length > 0 && <span className="text-[12.5px] text-muted-foreground">or</span>}
          {s.master && <MasterChip />}
        </li>
      ))}
    </ol>
  )
}
