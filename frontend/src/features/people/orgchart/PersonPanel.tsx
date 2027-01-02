import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRightLeft, Mail, MessageCircle, Network, Phone, TriangleAlert, UserPlus } from 'lucide-react'
import { Badge, Button, Field, Modal, Select, Skeleton } from '@/components/ui'
import { peopleKeys, setAccess, showEmployeeChange, updateEmployee, useDepartments, useEmployee, useHrCatalogue, type EmployeeInput } from '@/api/people'
import { useOrgRoutes, useWaitingOn, type OrgChart, type OrgPerson } from '@/api/orgChart'
import { levelOf } from '@/features/people/portals'
import { useAction } from '@/lib/mutate'
import { formatDate } from '@/lib/format'
import { formatINR } from '@/lib/utils'
import { PersonLink, RouteSteps } from './parts'
import { below, FLAG_TEXT, lineAbove, papersOf, siteName, sitesText, waNumber } from './tree'

const Block = ({ title, children }: { title: string; children: React.ReactNode }) => <section><h3 className="mb-2 text-[13px] font-semibold text-muted-foreground">{title}</h3>{children}</section>

/** One person: their line, what they do, what they send and sign, what waits on them - and all of it changed from here. */
/** What can be started from a person: their team on its own, somebody new under them, their team given to another. */
export interface PersonActs { team: (id: number) => void; addUnder: (id: number) => void; handOver: (id: number) => void }

export function PersonPanel({ chart, id, canEdit, seesWaiting, onPerson, onClose, acts }: { acts: PersonActs; chart: OrgChart; id: number; canEdit: boolean; seesWaiting: boolean; onPerson: (id: number) => void; onClose: () => void }) {
  const [editing, setEditing] = useState(false)
  const p = chart.people.find((x) => x.id === id)
  if (!p) return null
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="lg" title={p.name} description={[p.title || 'No designation', p.department].filter(Boolean).join(' · ')}
      footer={editing ? undefined : <>
        <Button variant="ghost" asChild><Link to={`/people/employees/${id}`}>Full record</Link></Button>
        {canEdit && <Button onClick={() => setEditing(true)}>Change</Button>}
      </>}>
      {editing ? <PersonForm key={id} chart={chart} p={p} onDone={() => setEditing(false)} /> : <Details chart={chart} p={p} seesWaiting={seesWaiting} onPerson={onPerson} acts={acts} canEdit={canEdit} />}
    </Modal>
  )
}

function Details({ chart, p, seesWaiting, onPerson, acts, canEdit }: { acts: PersonActs; canEdit: boolean; chart: OrgChart; p: OrgPerson; seesWaiting: boolean; onPerson: (id: number) => void }) {
  const cat = useHrCatalogue()
  const record = useEmployee(p.id)
  const routes = useOrgRoutes(0)
  const waiting = useWaitingOn(p.id, seesWaiting)
  const above = lineAbove(chart.people, p.id)
  const team = chart.people.filter((x) => x.parent === p.id)
  const papers = useMemo(() => papersOf(routes.data?.kinds ?? [], p.id), [routes.data, p.id])
  const access = cat.data?.permission_roles.find((r) => r.code === p.access)
  const held = new Set(record.data?.permissions ?? [])
  const label = (key: string) => cat.data?.permissions.find((x) => x.key === key)?.label ?? key
  const loaded = record.data && !record.isPlaceholderData
  const wa = waNumber(p.phone)
  return (
    <div className="grid grid-cols-1 gap-6">
      <div className="flex flex-wrap gap-2">
        {p.phone && <Button variant="outline" size="sm" asChild><a href={`tel:${p.phone.replace(/[^\d+]/g, '')}`}><Phone />Call</a></Button>}
        {wa && <Button variant="outline" size="sm" asChild><a href={`https://wa.me/${wa}`} target="_blank" rel="noopener noreferrer"><MessageCircle />WhatsApp</a></Button>}
        {p.email && <Button variant="outline" size="sm" asChild><a href={`mailto:${p.email}`}><Mail />Email</a></Button>}
        {team.length > 0 && <Button variant="outline" size="sm" onClick={() => acts.team(p.id)}><Network />Show only their team</Button>}
        {canEdit && <Button variant="outline" size="sm" onClick={() => acts.addUnder(p.id)}><UserPlus />Add somebody under them</Button>}
        {canEdit && team.length > 0 && <Button variant="outline" size="sm" onClick={() => acts.handOver(p.id)}><ArrowRightLeft />Hand over their team</Button>}
      </div>
      {p.today === 'leave' && <p className="rounded-md bg-warning-soft px-3 py-2 text-sm">On leave today. Papers sent to them wait until they are back; the Master can sign any of them.</p>}
      {p.flags.length > 0 && <p className="flex items-center gap-2 rounded-md bg-warning-soft px-3 py-2 text-sm"><TriangleAlert className="size-4 shrink-0 text-warning" aria-hidden />{p.flags.map((f) => FLAG_TEXT[f]).join(' · ')}</p>}
      <div className="grid gap-6 sm:grid-cols-2">
        <Block title="Reports to">
          <div className="flex flex-wrap items-center gap-1.5">{above.map((x) => <PersonLink key={x.id} chart={chart} id={x.id} onPerson={onPerson} title />)}
            <span className="text-sm text-muted-foreground">{above.length ? 'then the Master' : 'The Master'}</span></div>
        </Block>
        <Block title={team.length ? `Reporting to them (${team.length})` : 'Reporting to them'}>
          {team.length ? <div className="flex flex-wrap gap-1.5">{team.map((x) => <PersonLink key={x.id} chart={chart} id={x.id} onPerson={onPerson} />)}</div> : <p className="text-sm text-muted-foreground">Nobody.</p>}
        </Block>
      </div>

      <Block title="What they do">
        <p className="text-sm"><span className="font-medium">{p.access_label || p.access}</span>{p.level && <span className="text-muted-foreground"> · {p.level_label || p.level}</span>}</p>
        {/* The level written into some descriptions is the preset's; theirs is the one above. */}
        {access?.description && <p className="mt-1 max-w-prose text-sm text-muted-foreground">{access.description.replace(/^L\d+ - /, '')}</p>}
        {!loaded ? <Skeleton className="mt-3 h-8 w-full" /> : (
          <div className="mt-3 flex flex-wrap gap-1.5">
            {(cat.data?.portals ?? []).map((pt) => ({ pt, level: levelOf(pt, held) })).filter((x) => x.level !== 'none').map(({ pt, level }) => <Badge key={pt.code} tone={level === 'write' ? 'success' : 'neutral'}>{pt.label}: {level === 'write' ? 'works in it' : 'reads'}</Badge>)}
          </div>
        )}
        {loaded && record.data!.extra_permissions.length > 0 && <p className="mt-2 text-[13px]"><span className="text-muted-foreground">Also given:</span> {record.data!.extra_permissions.map(label).join(', ')}</p>}
        {loaded && record.data!.denied_permissions.length > 0 && <p className="mt-1 text-[13px]"><span className="text-muted-foreground">Taken away:</span> {record.data!.denied_permissions.map(label).join(', ')}</p>}
        <p className="mt-2 text-[13px]"><span className="text-muted-foreground">Works on:</span> {sitesText(p, chart)}{!p.can_sign_in && <span className="text-warning"> · No password yet, so they cannot sign in</span>}</p>
        {chart.sites.some((s) => s.manager_id === p.id) && <p className="mt-1 text-[13px]"><span className="text-muted-foreground">Project manager of:</span> {chart.sites.filter((s) => s.manager_id === p.id).map(siteName).join(', ')}</p>}
      </Block>

      {seesWaiting && (
        <Block title={waiting.data?.length ? `Waiting for their approval (${waiting.data.length})` : 'Waiting for their approval'}>
          {waiting.isPending ? <Skeleton className="h-10 w-full" /> : waiting.data?.length ? (
            <ul className="divide-y divide-border rounded-md border border-border">
              {waiting.data.map((w) => (
                <li key={w.key} className="flex flex-wrap items-baseline justify-between gap-x-4 px-3 py-2 text-sm">
                  <span className="min-w-0"><span className="font-medium">{w.kind_label} {w.number !== w.kind_label && w.number}</span> <span className="text-muted-foreground">{[w.party, w.project].filter(Boolean).join(' · ')}</span></span>
                  <span className="tabular text-[13px] text-muted-foreground">{[w.amount ? formatINR(w.amount) : '', w.since && `since ${formatDate(w.since)}`].filter(Boolean).join(' · ')}</span>
                </li>
              ))}
            </ul>
          ) : <p className="text-sm text-muted-foreground">{waiting.isError ? 'Could not read what is waiting.' : 'Nothing.'}</p>}
        </Block>
      )}

      <Block title="What they approve">
        {routes.isPending ? <Skeleton className="h-8 w-full" /> : papers.signs.length ? <div className="flex flex-wrap gap-1.5">{papers.signs.map((s) => <Badge key={s.kind} tone="info">{s.label}</Badge>)}</div> : <p className="text-sm text-muted-foreground">Nothing comes to them to approve.</p>}
      </Block>
      <Block title="Who approves what they send">
        {routes.isPending ? <Skeleton className="h-16 w-full" /> : papers.sends.length ? (
          <ul className="grid gap-3">{papers.sends.map(({ kind, steps }) => <li key={kind.kind} className="grid gap-1.5 sm:grid-cols-[12rem_1fr] sm:items-start"><span className="pt-1 text-sm">{kind.label}</span><RouteSteps chart={chart} steps={steps} onPerson={onPerson} /></li>)}</ul>
        ) : <p className="text-sm text-muted-foreground">They send nothing for approval.</p>}
      </Block>
    </div>
  )
}

/** Their place and their access, saved to the same record as the Employees page. Only what was changed is sent. */
function PersonForm({ chart, p, onDone }: { chart: OrgChart; p: OrgPerson; onDone: () => void }) {
  const qc = useQueryClient()
  const cat = useHrCatalogue()
  const departments = useDepartments()
  const master = chart.master.own_ids[0]
  const [f, setF] = useState({ boss: p.reports_to ? String(p.reports_to) : '', role: p.role, dept: p.department_id ? String(p.department_id) : '', access: p.access, sites: p.site_ids })
  const [bossChosen, setBossChosen] = useState(false)
  const set = (patch: Partial<typeof f>) => setF((was) => ({ ...was, ...patch }))
  const under = below(chart.people, p.id)
  const roles = chart.designations
  const role = roles.find((r) => r.code === f.role)
  const newAccess = f.access !== p.access
  const newSites = [...f.sites].sort().join() !== [...p.site_ids].sort().join()
  const place: Partial<EmployeeInput> = {
    ...(f.boss !== (p.reports_to ? String(p.reports_to) : '') ? { reports_to: f.boss ? Number(f.boss) : null } : {}),
    ...(f.role !== p.role ? { role: f.role, ...(role?.level ? { level: role.level } : {}) } : {}),
    ...(f.dept !== (p.department_id ? String(p.department_id) : '') ? { department_id: f.dept ? Number(f.dept) : null } : {}),
    ...(newSites ? { site_ids: f.sites } : {}),
  }
  const changed = newAccess || Object.keys(place).length > 0
  const save = useAction(async () => {
    let saved = Object.keys(place).length ? await updateEmployee(p.id, place) : null
    // A new designation moves the line to the post above it. A manager picked here by hand stands.
    const want = f.boss ? Number(f.boss) : null
    if (saved && bossChosen && saved.reports_to !== want) saved = await updateEmployee(p.id, { reports_to: want })
    if (newAccess) saved = await setAccess(p.id, { permission_role: f.access, permissions: cat.data!.permission_roles.find((r) => r.code === f.access)?.permissions ?? [] })
    return saved!
  }, {
    success: (r) => (r.reports_to !== p.reports_to ? `${p.name} now reports to ${r.manager_name || 'nobody but the Master'}.` : `${p.name}: saved.`),
    onSuccess: (r) => { showEmployeeChange(qc, { saved: r }); onDone() },
    // The first of two saves may have gone through: show what is so.
    onError: () => void qc.invalidateQueries({ queryKey: peopleKeys.all }),
  })
  const managers = chart.people.filter((x) => x.id !== p.id && !under.has(x.id)).sort((a, b) => a.name.localeCompare(b.name))
  const gone = p.reports_to && !managers.some((m) => m.id === p.reports_to) && p.reports_to !== master
  if (cat.isPending || departments.isPending) return <Skeleton className="h-60 w-full" />
  return (
    <form className="grid gap-5" onSubmit={(e) => { e.preventDefault(); if (changed) save.mutate() }}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Reports to" htmlFor="oc-boss" hint={under.size ? 'Those who report to them are left out: it would go in a circle.' : undefined}>
          <Select search id="oc-boss" value={f.boss} onChange={(e) => { setBossChosen(true); set({ boss: e.target.value }) }} placeholder={master ? 'No manager set' : 'Nobody: straight to the Master'}
            options={[...(master ? [{ value: master, label: 'The Master' }] : []), ...(gone ? [{ value: p.reports_to!, label: 'Somebody who has left' }] : []), ...managers.map((m) => ({ value: m.id, label: m.title ? `${m.name} · ${m.title}` : m.name }))]} />
        </Field>
        <Field label="Designation" htmlFor="oc-role" hint={f.role !== p.role ? (bossChosen ? 'Their level follows the designation.' : 'Their level follows it, and their manager becomes whoever holds the post above.') : undefined}>
          <Select id="oc-role" value={f.role} onChange={(e) => set({ role: e.target.value })} placeholder="Not set" options={roles.map((r) => ({ value: r.code, label: `${r.label} (${r.level})` }))} />
        </Field>
        <Field label="Department" htmlFor="oc-dept"><Select id="oc-dept" value={f.dept} onChange={(e) => set({ dept: e.target.value })} placeholder="No department" options={(departments.data ?? []).map((d) => ({ value: d.id, label: d.name }))} /></Field>
        <Field label="Access level" htmlFor="oc-access" hint={newAccess ? 'They get the rights that come with it. Rights given or taken one by one are cleared.' : 'What they can open, record and approve.'}>
          <Select id="oc-access" value={f.access} onChange={(e) => set({ access: e.target.value })} options={(cat.data?.permission_roles ?? []).filter((r) => !r.retired || r.code === p.access).map((r) => ({ value: r.code, label: r.label }))} />
        </Field>
      </div>
      <fieldset>
        <legend className="mb-1.5 text-sm font-medium">Sites</legend>
        <p className={'mb-2 text-xs ' + (newSites && !f.sites.length ? 'text-warning' : 'text-muted-foreground')}>{f.sites.length ? 'They work on the sites ticked, unless their access level covers every site.' : 'None ticked: they work on every site.'}</p>
        <div className="grid max-h-52 gap-x-4 overflow-y-auto rounded-md border border-border p-2 sm:grid-cols-2">
          {chart.sites.filter((s) => s.live || f.sites.includes(s.id)).map((s) => (
            <label key={s.id} className="flex min-h-9 items-center gap-2 px-1 text-sm"><input type="checkbox" checked={f.sites.includes(s.id)} onChange={(e) => set({ sites: e.target.checked ? [...f.sites, s.id] : f.sites.filter((x) => x !== s.id) })} />{siteName(s)}</label>
          ))}
          {!chart.sites.length && <p className="px-1 text-sm text-muted-foreground">No projects yet.</p>}
        </div>
      </fieldset>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
        <Button type="submit" disabled={!changed} loading={save.isPending}>Save</Button>
      </div>
    </form>
  )
}

