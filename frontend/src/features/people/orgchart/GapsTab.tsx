import { useQueryClient } from '@tanstack/react-query'
import { Button, Card } from '@/components/ui'
import { showEmployeeChange, updateEmployee } from '@/api/people'
import type { OrgChart } from '@/api/orgChart'
import { useAction } from '@/lib/mutate'
import { PersonLink } from './parts'
import { siteName } from './tree'

const BOSS_GAPS = ['no_manager', 'manager_left', 'loop']

/** What is not set up, what it means for the work, and the way to put it right. */
export function GapsTab({ chart, canEdit, onPerson, onSite }: { chart: OrgChart; canEdit: boolean; onPerson: (id: number) => void; onSite: (id: number) => void }) {
  const qc = useQueryClient()
  const name = (id: number) => chart.people.find((p) => p.id === id)?.name ?? ''
  const save = useAction(({ id, boss }: { id: number; boss: number }) => updateEmployee(id, { reports_to: boss }), {
    success: (_, v) => `${name(v.id)} now reports to ${name(v.boss)}.`, onSuccess: (r) => showEmployeeChange(qc, { saved: r }),
  })
  if (!chart.gaps.length && !chart.vacant.length) return <p className="text-sm text-muted-foreground">Nothing is missing: everybody has a manager, a designation and a department, and every site has a project manager.</p>
  return (
    <div className="grid grid-cols-1 gap-3">
      {chart.vacant.length > 0 && (
        <Card className="p-4 sm:p-5">
          <h2 className="text-[15px] font-semibold">Vacant posts ({chart.vacant.length})</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">Nobody holds these, though people are in place who would report to them.{canEdit && ' To fill one, open the person and choose it as their designation.'}</p>
          <ul className="mt-3 divide-y divide-border">
            {chart.vacant.map((v) => <li key={v.code} className="grid gap-1.5 py-2.5 sm:grid-cols-[14rem_1fr]"><span className="text-sm"><span className="font-medium">{v.label}</span> <span className="text-muted-foreground">{v.level}, under {v.above}</span></span>
              <span className="flex flex-wrap gap-1.5">{v.people.map((id) => <PersonLink key={id} chart={chart} id={id} onPerson={onPerson} title />)}</span></li>)}
          </ul>
        </Card>
      )}
      {chart.gaps.map((g) => (
        <Card key={g.key} className="p-4 sm:p-5">
          <h2 className="text-[15px] font-semibold">{g.title}{g.people.length + g.sites.length > 0 && ` (${g.people.length + g.sites.length})`}</h2>
          <p className="mt-1 text-[13px] text-muted-foreground">{g.detail}</p>
          <ul className="mt-3 flex flex-wrap gap-x-3 gap-y-2">
            {g.people.map((id) => {
              const to = BOSS_GAPS.includes(g.key) ? chart.people.find((p) => p.id === id)?.suggested : null
              return (
                <li key={id} className="flex flex-wrap items-center gap-1.5"><PersonLink chart={chart} id={id} onPerson={onPerson} title />
                  {canEdit && to && <Button variant="soft" size="sm" disabled={save.isPending} onClick={() => save.mutate({ id, boss: to })}>Report to {name(to)}</Button>}</li>
              )
            })}
            {g.sites.map((id) => { const s = chart.sites.find((x) => x.id === id); return s && <li key={id}><Button variant="outline" size="sm" onClick={() => onSite(id)}>{siteName(s)}</Button></li> })}
          </ul>
        </Card>
      ))}
    </div>
  )
}
