import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { UserPlus, X } from 'lucide-react'
import { Button, ConfirmDialog, Field, Select } from '@/components/ui'
import { peopleKeys, showEmployeeChange, updateEmployee } from '@/api/people'
import { setProjectManager, type OrgChart, type OrgPerson } from '@/api/orgChart'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { OrgTree } from './OrgTree'
import { PersonLink } from './parts'
import { KindList } from './RoutesTab'
import { buildTree, openTo, siteName } from './tree'

/** One site: its project manager, the people put on it and their line, who else covers it, and who approves its paper. */
export function SiteTab({ chart, site, onSite, mode, waiting, canEdit, onPerson }: { chart: OrgChart; site: number; onSite: (id: number) => void; mode: 'chart' | 'list'; waiting?: Record<string, number>; canEdit: boolean; onPerson: (id: number) => void }) {
  const { can } = useSession()
  const qc = useQueryClient()
  const live = chart.sites.filter((s) => s.live)
  const s = chart.sites.find((x) => x.id === site) ?? live[0]
  const siteId = s?.id ?? 0
  const [add, setAdd] = useState('')
  const [ask, setAsk] = useState<{ p: OrgPerson; on: boolean } | null>(null)
  const posted = chart.people.filter((p) => p.site_ids.includes(siteId))
  const nodes = buildTree(chart, new Set(posted.map((p) => p.id)))
  const [shut, setShut] = useState<Set<string>>(new Set())
  const open = new Set([...openTo(nodes, 99)].filter((x) => !shut.has(x)))
  const post = useAction(({ p, on }: { p: OrgPerson; on: boolean }) => updateEmployee(p.id, { site_ids: on ? [...p.site_ids, s!.id] : p.site_ids.filter((x) => x !== s!.id) }), {
    success: (_, v) => `${v.p.name} is ${v.on ? 'now on' : 'no longer on'} ${s!.name}.`,
    onSuccess: (r) => { showEmployeeChange(qc, { saved: r }); setAdd(''); setAsk(null) },
  })
  const lead = useAction((id: number | null) => setProjectManager(s!.id, id), { invalidate: [peopleKeys.all, ['jobs']] })
  if (!s) return <p className="text-sm text-muted-foreground">No projects yet. Add one under Projects and its people show here.</p>

  const everywhere = chart.people.filter((p) => p.works_on === null && !p.site_ids.includes(s.id))
  const byName = [...chart.people].sort((a, b) => a.name.localeCompare(b.name))
  const named = (p: OrgPerson) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name })
  // Putting on their first site somebody who had none, or taking off their last, changes what they can open: say so first.
  const move = (p: OrgPerson, on: boolean) => ((on ? !p.site_ids.length && p.works_on === null : p.site_ids.length === 1) ? setAsk({ p, on }) : post.mutate({ p, on }))
  return (
    <div className="grid grid-cols-1 gap-7">
      <div className="grid gap-4 sm:grid-cols-2 lg:max-w-3xl">
        <Field label="Site" htmlFor="oc-site"><Select id="oc-site" value={s.id} onChange={(e) => onSite(Number(e.target.value))} options={[...live, ...chart.sites.filter((x) => !x.live)].map((x) => ({ value: x.id, label: siteName(x) + (x.live ? '' : ' (closed)') }))} /></Field>
        <Field label="Project manager" htmlFor="oc-pm" hint="First at their level to approve this site's paper, and approves its store indents.">
          {canEdit && can('workorders.manage')
            ? <Select search id="oc-pm" value={s.manager_id ?? ''} disabled={lead.isPending} onChange={(e) => lead.mutate(e.target.value ? Number(e.target.value) : null)} placeholder={s.manager_left ? 'The one set has left' : 'Not set'} options={byName.map(named)} />
            : <p className="pt-1">{s.manager_id ? <PersonLink chart={chart} id={s.manager_id} onPerson={onPerson} title /> : <span className="text-sm text-warning">{s.manager_left ? 'The one set has left' : 'Not set'}</span>}</p>}
        </Field>
      </div>

      <section className="min-w-0">
        <h2 className="mb-1 text-base font-semibold">People on this site ({posted.length})</h2>
        <p className="mb-3 text-[13px] text-muted-foreground">{posted.length ? 'Those with a dashed outline are not on this site: they are the managers of those who are.' : 'Nobody has been put on this site by name.'}</p>
        {posted.length > 0 && <div data-chart-box className="overflow-x-auto rounded-lg border border-border bg-surface/40 p-3"><OrgTree nodes={nodes} master={chart.master} mode={mode} open={open} waiting={waiting} onPerson={onPerson}
          onToggle={(key) => setShut((was) => { const next = new Set(was); if (!next.delete(key)) next.add(key); return next })} /></div>}
        {canEdit && (
          <div className="mt-4 grid gap-3">
            {posted.length > 0 && <ul className="flex flex-wrap gap-1.5" aria-label="Take off this site">{posted.map((p) => (
              <li key={p.id} className="flex items-center rounded-md border border-border bg-card pl-2.5 text-[13px]">{p.name}<button type="button" aria-label={`Take ${p.name} off this site`} disabled={post.isPending} onClick={() => move(p, false)} className="grid size-8 place-items-center text-muted-foreground hover:text-danger"><X className="size-3.5" /></button></li>
            ))}</ul>}
            <div className="flex max-w-md items-end gap-2">
              <Field label="Put somebody on this site" htmlFor="oc-post" className="min-w-0 flex-1"><Select search id="oc-post" value={add} onChange={(e) => setAdd(e.target.value)} placeholder="Choose a person" options={byName.filter((p) => !p.site_ids.includes(s.id)).map(named)} /></Field>
              <Button disabled={!add} loading={post.isPending && !ask} onClick={() => move(chart.people.find((p) => p.id === Number(add))!, true)}><UserPlus />Add</Button>
            </div>
          </div>
        )}
      </section>

      {everywhere.length > 0 && (
        <section>
          <h2 className="mb-1 text-base font-semibold">Also cover this site ({everywhere.length})</h2>
          <p className="mb-3 text-[13px] text-muted-foreground">They work on every site, so on this one too.</p>
          <div className="flex flex-wrap gap-1.5">{everywhere.map((p) => <PersonLink key={p.id} chart={chart} id={p.id} onPerson={onPerson} title />)}</div>
        </section>
      )}

      <section><h2 className="mb-3 text-lg font-semibold">Who approves this site's paper</h2><KindList chart={chart} site={s.id} canEdit={canEdit} onPerson={onPerson} /></section>

      <ConfirmDialog open={!!ask} onOpenChange={(o) => !o && setAsk(null)} loading={post.isPending} confirmLabel={ask?.on ? 'Put on this site' : 'Take off'} onConfirm={() => { if (ask) post.mutate(ask) }}
        title={ask?.on ? `Put ${ask.p.name} on ${s.name}?` : `Take ${ask?.p.name} off ${s.name}?`}
        description={ask?.on ? 'They are on no site by name, so they work on every one. After this they see only this site, unless their access level covers every site.' : 'This is the only site they are on. With none, they work on every site.'} />
    </div>
  )
}
