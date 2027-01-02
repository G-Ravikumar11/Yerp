import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Check, TriangleAlert, Wand2 } from 'lucide-react'
import { Button, Card, ConfirmDialog, Field, Input, Select } from '@/components/ui'
import { showEmployeeChange, updateEmployee, useDepartments } from '@/api/people'
import type { OrgChart, OrgPerson } from '@/api/orgChart'
import { useAction } from '@/lib/mutate'
import { plural } from '@/lib/format'
import { cn } from '@/lib/utils'
import { PersonLink } from './parts'
import { below, FLAG_TEXT, missing, siteName } from './tree'
import { useBulk, type Patch } from './useChanges'

const PAGE = 25
/** The gaps about a person are put right in the table; the rest are listed under it. */
const IN_TABLE = ['loop', 'manager_left', 'no_manager', 'no_designation', 'no_department']

/** Everything still to be set, in one table: choose, and it is saved. Several people at once for what they share. */
export function SetupTab({ chart, canEdit, onPerson, onSite, onPost }: { chart: OrgChart; canEdit: boolean; onPerson: (id: number) => void; onSite: (id: number) => void; onPost: (code: string) => void }) {
  const todo = chart.people.filter(missing)
  const ready = chart.people.length - todo.length
  const others = chart.gaps.filter((g) => !IN_TABLE.includes(g.key))
  return (
    <div className="grid grid-cols-1 gap-6">
      <section>
        <p className="text-sm"><span className="text-base font-semibold">{ready} of {chart.people.length}</span> people have a manager, a designation and a department.</p>
        <div className="mt-2 h-2 max-w-xl rounded-full bg-muted" role="progressbar" aria-label="People set up" aria-valuemin={0} aria-valuemax={chart.people.length} aria-valuenow={ready}><div className={cn('h-full rounded-full', todo.length ? 'bg-primary' : 'bg-success')} style={{ width: `${chart.people.length ? (ready / chart.people.length) * 100 : 0}%` }} /></div>
      </section>
      <People chart={chart} canEdit={canEdit} onPerson={onPerson} todo={todo.length} />
      {chart.vacant.length > 0 && (
        <section>
          <h2 className="text-base font-semibold">Vacant posts</h2>
          <p className="mb-3 mt-1 text-[13px] text-muted-foreground">Nobody holds these, though people are in place who would report to them.</p>
          <Card className="divide-y divide-border">
            {chart.vacant.map((v) => (
              <div key={v.code} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
                <span className="w-52 text-sm"><span className="font-medium">{v.label}</span> <span className="text-muted-foreground">{v.level}, under {v.above}</span></span>
                <span className="flex min-w-0 flex-1 flex-wrap gap-1.5">{v.people.slice(0, 6).map((id) => <PersonLink key={id} chart={chart} id={id} onPerson={onPerson} />)}{v.people.length > 6 && <span className="self-center text-[13px] text-muted-foreground">and {v.people.length - 6} more</span>}</span>
                {canEdit && <Button size="sm" variant="soft" onClick={() => onPost(v.code)}>Fill it</Button>}
              </div>
            ))}
          </Card>
        </section>
      )}
      {others.length > 0 && (
        <section className="grid gap-3">
          <h2 className="text-base font-semibold">Sites and approvals</h2>
          {others.map((g) => (
            <Card key={g.key} className="p-4">
              <h3 className="text-[15px] font-semibold">{g.title}{g.sites.length > 0 && ` (${g.sites.length})`}</h3>
              <p className="mt-1 text-[13px] text-muted-foreground">{g.detail}</p>
              {g.sites.length > 0 && <div className="mt-3 flex flex-wrap gap-2">{g.sites.map((id) => { const s = chart.sites.find((x) => x.id === id); return s && <Button key={id} variant="outline" size="sm" onClick={() => onSite(id)}>{siteName(s)}</Button> })}</div>}
            </Card>
          ))}
        </section>
      )}
    </div>
  )
}

function People({ chart, canEdit, onPerson, todo }: { chart: OrgChart; canEdit: boolean; onPerson: (id: number) => void; todo: number }) {
  const [all, setAll] = useState(todo === 0)
  const [text, setText] = useState('')
  const [shown, setShown] = useState(PAGE)
  const [picked, setPicked] = useState<Set<number>>(new Set())
  // Somebody just put right stays where they are until the list is asked for again, so the row does not vanish under the pointer.
  const [kept, setKept] = useState<Set<number>>(() => new Set(chart.people.filter(missing).map((p) => p.id)))
  const [auto, setAuto] = useState(false)
  const bulk = useBulk(chart)
  const departments = useDepartments()
  const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean)
  const rows = chart.people.filter((p) => (all || kept.has(p.id) || missing(p)) && words.every((w) => `${p.name} ${p.code} ${p.title} ${p.level} ${p.department}`.toLowerCase().includes(w))).sort((a, b) => a.name.localeCompare(b.name))
  const managers = useMemo(() => [...chart.people].sort((a, b) => b.rank - a.rank || a.name.localeCompare(b.name)).map((m) => ({ id: m.id, label: m.title ? `${m.name} · ${m.title}` : m.name })), [chart.people])
  const depts = (departments.data ?? []).map((d) => ({ value: d.id, label: d.name }))
  const suggest = chart.people.filter((p) => p.suggested)
  const chosen = rows.filter((p) => picked.has(p.id))
  const toggle = (id: number) => setPicked((was) => { const s = new Set(was); if (!s.delete(id)) s.add(id); return s })
  const apply = async (patch: (p: OrgPerson) => Patch, said: string) => { if (await bulk.run(chosen.map((p) => ({ id: p.id, patch: patch(p) })), said)) setPicked(new Set()) }
  return (
    <section>
      <div className="flex flex-wrap items-end gap-3">
        <div className="mr-auto"><h2 className="text-base font-semibold">People</h2><p className="mt-1 text-[13px] text-muted-foreground">{canEdit ? 'Each choice is saved as you make it. Tick several people to set the same for all of them.' : 'What is still to be set for each person.'}</p></div>
        {canEdit && suggest.length > 0 && <Button variant="soft" loading={!!bulk.progress && !chosen.length} onClick={() => setAuto(true)}><Wand2 />Set {plural(suggest.length, 'suggested manager')}</Button>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <div className="w-full sm:w-72"><Input type="search" aria-label="Find in the table" placeholder="Name, title, level or department" value={text} onChange={(e) => setText(e.target.value)} /></div>
        <label className="flex min-h-9 items-center gap-2 text-sm"><input type="checkbox" checked={all} onChange={(e) => { setAll(e.target.checked); setKept(new Set(chart.people.filter(missing).map((p) => p.id))) }} />Show everybody, not only those with something missing</label>
      </div>
      {canEdit && chosen.length > 0 && <BulkBar chart={chart} n={chosen.length} managers={managers.filter((m) => !chosen.some((p) => p.id === m.id || below(chart.people, p.id).has(m.id)))} depts={depts} progress={bulk.progress} onClear={() => setPicked(new Set())} apply={apply} />}
      {rows.length === 0 ? <p className="mt-4 text-sm text-muted-foreground">{words.length ? 'Nobody found.' : 'Nothing is missing for anybody.'}</p> : (
        <Card className="mt-3 overflow-hidden">
          {canEdit && <label className="hidden items-center gap-3 border-b border-border px-4 py-2 text-[12.5px] text-muted-foreground lg:flex"><input type="checkbox" aria-label="Tick everybody shown" checked={rows.slice(0, shown).every((p) => picked.has(p.id))} onChange={(e) => setPicked(e.target.checked ? new Set(rows.slice(0, shown).map((p) => p.id)) : new Set())} />
            <span className="grid flex-1 grid-cols-[1.1fr_1fr_1.2fr_1fr] gap-3"><span>Person</span><span>Designation</span><span>Reports to</span><span>Department</span></span></label>}
          <ul className="divide-y divide-border">{rows.slice(0, shown).map((p) => <Row key={p.id} chart={chart} p={p} canEdit={canEdit} managers={managers} depts={depts} picked={picked.has(p.id)} onPick={() => toggle(p.id)} onPerson={onPerson} />)}</ul>
        </Card>
      )}
      {rows.length > shown && <Button variant="ghost" className="mt-2" onClick={() => setShown((n) => n + PAGE)}>Show {Math.min(PAGE, rows.length - shown)} more of {rows.length - shown}</Button>}
      <ConfirmDialog open={auto} onOpenChange={setAuto} title={`Set ${plural(suggest.length, 'suggested manager')}?`} description="Each is the person who holds the post above theirs. You can change any of them afterwards." confirmLabel="Set them" loading={!!bulk.progress}
        onConfirm={async () => { await bulk.run(suggest.map((p) => ({ id: p.id, patch: { reports_to: p.suggested } })), '{n} now have a manager.'); setAuto(false) }}>
        <ul className="grid max-h-64 gap-1 overflow-y-auto text-sm">{suggest.map((p) => <li key={p.id}><span className="font-medium">{p.name}</span> <span className="text-muted-foreground">to {chart.people.find((x) => x.id === p.suggested)?.name}</span></li>)}</ul>
      </ConfirmDialog>
    </section>
  )
}

function Row({ chart, p, canEdit, managers, depts, picked, onPick, onPerson }: { chart: OrgChart; p: OrgPerson; canEdit: boolean; managers: { id: number; label: string }[]; depts: { value: number; label: string }[]; picked: boolean; onPick: () => void; onPerson: (id: number) => void }) {
  const qc = useQueryClient()
  const save = useAction((patch: Patch) => updateEmployee(p.id, patch), {
    success: (r, v) => ('role' in v && r.reports_to !== p.reports_to ? `${p.name}: saved. They now report to ${r.manager_name || 'the Master'}.` : `${p.name}: saved.`),
    onSuccess: (r) => showEmployeeChange(qc, { saved: r }),
  })
  const under = below(chart.people, p.id)
  const own = chart.master.own_ids[0]
  const warn = (on: boolean) => (on ? 'border-warning/70' : undefined)
  // The posts at their own level first: most people already have a level.
  const posts = [...chart.designations].sort((a, b) => Number(b.level === p.level) - Number(a.level === p.level))
  const gone = p.reports_to && p.reports_to !== own && !managers.some((m) => m.id === p.reports_to)
  return (
    <li className={cn('flex gap-3 px-4 py-3', picked && 'bg-primary-soft/40')} aria-busy={save.isPending}>
      {canEdit && <input type="checkbox" className="mt-1 self-start lg:mt-0 lg:self-center" aria-label={`Tick ${p.name}`} checked={picked} onChange={onPick} />}
      <div className="grid min-w-0 flex-1 grid-cols-1 gap-2 sm:grid-cols-3 lg:grid-cols-[1.1fr_1fr_1.2fr_1fr] lg:items-center lg:gap-3">
        <div className="min-w-0 sm:col-span-3 lg:col-span-1">
          <button type="button" className="max-w-full truncate text-left text-sm font-semibold hover:underline" onClick={() => onPerson(p.id)}>{p.name}</button>
          <p className="truncate text-[12.5px] text-muted-foreground">{[p.level, p.title || p.access_label].filter(Boolean).join(' · ')}</p>
          {missing(p) ? <p className="flex items-center gap-1 text-[12.5px] text-warning"><TriangleAlert className="size-3.5 shrink-0" aria-hidden />{p.flags.map((f) => FLAG_TEXT[f]).join(', ')}</p> : <p className="flex items-center gap-1 text-[12.5px] text-success"><Check className="size-3.5" aria-hidden />All set</p>}
        </div>
        {canEdit && <>
          <Select aria-label={`Designation of ${p.name}`} disabled={save.isPending} className={warn(p.flags.includes('no_designation'))} value={p.role} placeholder="Designation" onChange={(e) => { const d = posts.find((x) => x.code === e.target.value); save.mutate({ role: e.target.value, ...(d ? { level: d.level } : {}) }) }} options={posts.map((d) => ({ value: d.code, label: `${d.label} (${d.level})` }))} />
          <Select search aria-label={`Manager of ${p.name}`} disabled={save.isPending} className={warn(p.flags.some((f) => f === 'no_manager' || f === 'manager_left' || f === 'loop'))} value={p.reports_to ?? ''} placeholder={own ? 'Reports to' : 'Nobody: the Master'} onChange={(e) => save.mutate({ reports_to: e.target.value ? Number(e.target.value) : null })}
            options={[...(own ? [{ value: own, label: 'The Master' }] : []), ...(gone ? [{ value: p.reports_to!, label: 'Somebody who has left' }] : []), ...managers.filter((m) => m.id !== p.id && !under.has(m.id)).map((m) => ({ value: m.id, label: m.label }))]} />
          <Select aria-label={`Department of ${p.name}`} disabled={save.isPending} className={warn(p.flags.includes('no_department'))} value={p.department_id ?? ''} placeholder="Department" onChange={(e) => save.mutate({ department_id: e.target.value ? Number(e.target.value) : null })} options={depts} />
        </>}
      </div>
    </li>
  )
}

/** One choice for everybody ticked. */
function BulkBar({ chart, n, managers, depts, progress, onClear, apply }: { chart: OrgChart; n: number; managers: { id: number; label: string }[]; depts: { value: number; label: string }[]; progress: { done: number; of: number } | null; onClear: () => void; apply: (patch: (p: OrgPerson) => Patch, said: string) => Promise<void> }) {
  const [v, setV] = useState({ boss: '', role: '', dept: '', site: '' })
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLSelectElement>) => setV((s) => ({ ...s, [k]: e.target.value }))
  const post = chart.designations.find((d) => d.code === v.role)
  const go = () => apply((p) => ({
    ...(v.boss ? { reports_to: Number(v.boss) } : {}), ...(post ? { role: post.code, level: post.level } : {}), ...(v.dept ? { department_id: Number(v.dept) } : {}),
    ...(v.site ? { site_ids: [...new Set([...p.site_ids, Number(v.site)])] } : {}),
  }), '{n} saved.')
  return (
    <div role="group" aria-label="Set for everybody ticked" className="sticky top-16 z-20 mt-3 rounded-lg border border-primary/50 bg-popover p-3 shadow-pop">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Field label="Reports to" htmlFor="ob-boss"><Select search id="ob-boss" value={v.boss} onChange={set('boss')} placeholder="Leave as it is" options={managers.map((m) => ({ value: m.id, label: m.label }))} /></Field>
        <Field label="Designation" htmlFor="ob-role"><Select id="ob-role" value={v.role} onChange={set('role')} placeholder="Leave as it is" options={chart.designations.map((d) => ({ value: d.code, label: `${d.label} (${d.level})` }))} /></Field>
        <Field label="Department" htmlFor="ob-dept"><Select id="ob-dept" value={v.dept} onChange={set('dept')} placeholder="Leave as it is" options={depts} /></Field>
        <Field label="Also put on a site" htmlFor="ob-site" hint={v.site ? 'Anybody on no site now works on every one. After this, only on this one.' : undefined}><Select id="ob-site" value={v.site} onChange={set('site')} placeholder="Leave as it is" options={chart.sites.filter((s) => s.live).map((s) => ({ value: s.id, label: siteName(s) }))} /></Field>
      </div>
      <div className="mt-3 flex items-center justify-end gap-2"><Button variant="ghost" size="sm" onClick={onClear}>Untick all</Button>
        <Button size="sm" loading={!!progress} disabled={!v.boss && !v.role && !v.dept && !v.site} onClick={() => void go()}>{progress ? `${progress.done} of ${progress.of}` : `Save for ${plural(n, 'person', 'people')}`}</Button></div>
    </div>
  )
}
