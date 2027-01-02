import { useState } from 'react'
import { Building2, X } from 'lucide-react'
import { Button, Select } from '@/components/ui'
import { orgKeys, setHeadOffice, type OrgChart } from '@/api/orgChart'
import { useAction } from '@/lib/mutate'
import { initials } from '@/lib/session'
import { cn } from '@/lib/utils'

/** Head office's people on their own, above the chart. They keep their place in the reporting line below. */
export function HeadOffice({ chart, canEdit, drags, waiting, onPerson }: { chart: OrgChart; canEdit: boolean; drags: boolean; waiting?: Record<string, number>; onPerson: (id: number) => void }) {
  const [over, setOver] = useState(false)
  const save = useAction(({ id, on }: { id: number; on: boolean }) => setHeadOffice(id, on), { invalidate: [orgKeys.all], success: (r) => r.message })
  const here = chart.people.filter((p) => p.head_office).sort((a, b) => b.rank - a.rank || a.name.localeCompare(b.name))
  const others = chart.people.filter((p) => !p.head_office).sort((a, b) => a.name.localeCompare(b.name))
  return (
    <section aria-label="Head office" className={cn('rounded-lg border border-border bg-card p-3 transition-shadow', over && 'ring-4 ring-primary/40')}
      onDragOver={(e) => { if (canEdit) { e.preventDefault(); setOver(true) } }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { setOver(false); const id = Number(e.dataTransfer.getData('text/plain')); if (canEdit && others.some((p) => p.id === id)) { e.preventDefault(); save.mutate({ id, on: true }) } }}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <h2 className="flex items-center gap-2 text-[15px] font-semibold"><Building2 className="size-4 text-primary" aria-hidden />Head office <span className="tabular text-[13px] font-normal text-muted-foreground">{here.length}</span></h2>
        {canEdit && <div className="w-full sm:ml-auto sm:w-64"><Select search aria-label="Add somebody to head office" value="" disabled={save.isPending} placeholder="Add a person" onChange={(e) => e.target.value && save.mutate({ id: Number(e.target.value), on: true })} options={others.map((p) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name }))} /></div>}
      </div>
      {here.length > 0 ? (
        <ul className="mt-3 flex max-h-40 flex-wrap gap-2 overflow-y-auto">
          {here.map((p) => (
            <li key={p.id} className="flex items-center rounded-md border border-border bg-background">
              <button type="button" onClick={() => onPerson(p.id)} className="flex min-h-10 items-center gap-2 px-2.5 py-1.5 text-left">
                <span className="grid size-7 shrink-0 place-items-center rounded-full bg-primary-soft text-[11px] font-semibold text-primary" aria-hidden>{initials(p.name)}</span>
                <span className="min-w-0"><span className="block max-w-44 truncate text-[13px] font-semibold leading-tight">{p.name}</span><span className="block max-w-44 truncate text-xs text-muted-foreground">{p.title || p.access_label}</span></span>
                {!!waiting?.[p.id] && <span className="tabular rounded-full bg-info-soft px-2 py-0.5 text-[11.5px] font-medium text-info">{waiting[p.id]} waiting</span>}
              </button>
              {canEdit && <Button variant="ghost" size="icon-sm" aria-label={`Take ${p.name} out of head office`} disabled={save.isPending} onClick={() => save.mutate({ id: p.id, on: false })}><X /></Button>}
            </li>
          ))}
        </ul>
      ) : <p className="mt-2 text-sm text-muted-foreground">Nobody is in head office yet.{canEdit && ` Add a person${drags ? ', or drag them here from the chart' : ''}.`}</p>}
    </section>
  )
}
