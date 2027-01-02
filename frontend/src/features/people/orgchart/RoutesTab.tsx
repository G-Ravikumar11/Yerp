import { useState } from 'react'
import { SlidersHorizontal, UserPlus, X } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { Button, Card, Field, Modal, Select, Skeleton } from '@/components/ui'
import { setAccess, showEmployeeChange, useHrCatalogue, type EmployeeDetail } from '@/api/people'
import { useOrgRoutes, type ApprovalKind, type OrgChart } from '@/api/orgChart'
import { Rules } from '@/features/settings/ApprovalsTab'
import { PaymentApproval } from '@/features/settings/CompanyTab'
import { get } from '@/lib/api'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { MasterChip, RouteSteps } from './parts'
import { siteName } from './tree'

const SHOWN = 4

/** Every kind of paper and who signs it, in order, as the system would send it today. */
export function RoutesTab({ chart, site, onSite, canEdit, onPerson }: { chart: OrgChart; site: number; onSite: (id: number) => void; canEdit: boolean; onPerson: (id: number) => void }) {
  const { masterOr } = useSession()
  const [rules, setRules] = useState(false)
  return (
    <div className="grid grid-cols-1 gap-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <Field label="Site" htmlFor="oc-route-site" className="w-full sm:w-72">
          <Select id="oc-route-site" value={site || ''} onChange={(e) => onSite(Number(e.target.value))} placeholder="Whole company" options={chart.sites.filter((s) => s.live || s.id === site).map((s) => ({ value: s.id, label: siteName(s) }))} />
        </Field>
        {masterOr('settings.approvals') && <Button variant="outline" onClick={() => setRules(true)}><SlidersHorizontal />Limits and rules</Button>}
      </div>
      <p className="max-w-prose text-sm text-muted-foreground">Paper goes up to the project manager, then to HO QS, then to the HO Coordinator. What HO QS sends goes to the HO Coordinator only. With no HO QS, it goes to the sender's own manager, then to one person at each access level above. Where the Master signs last, the route says so; the Master may also sign at any point. To change the order, draw it on the Workflow tab. Otherwise, change the sender's manager, who may approve, the site's project manager, or the limits. Paper already sent keeps its route, unless a new workflow moves it.</p>
      <Finder chart={chart} site={site} onPerson={onPerson} />
      <KindList chart={chart} site={site} canEdit={canEdit} onPerson={onPerson} />
      <Modal open={rules} onOpenChange={setRules} size="lg" title="Limits and rules" description="The same settings as in Settings." footer={<Button variant="ghost" onClick={() => setRules(false)}>Close</Button>}>
        <Rules /><PaymentApproval />
      </Modal>
    </div>
  )
}

/** "If this person sends this paper, who signs it?" - one answer instead of a page to read. */
function Finder({ chart, site, onPerson }: { chart: OrgChart; site: number; onPerson: (id: number) => void }) {
  const q = useOrgRoutes(site)
  const [who, setWho] = useState('')
  const [what, setWhat] = useState('')
  const kind = q.data?.kinds.find((k) => k.kind === what)
  const person = chart.people.find((p) => p.id === Number(who))
  const route = kind?.routes.find((r) => !r.raised_by.length || r.raised_by.includes(Number(who)))
  return (
    <Card className="p-4 sm:p-5">
      <h2 className="text-[15px] font-semibold">Who signs it?</h2>
      <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:max-w-2xl">
        <Field label="Sent by" htmlFor="oc-find-who"><Select search id="oc-find-who" value={who} onChange={(e) => setWho(e.target.value)} placeholder="Choose a person" options={[...chart.people].sort((a, b) => a.name.localeCompare(b.name)).map((p) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name }))} /></Field>
        <Field label="Paper" htmlFor="oc-find-what"><Select id="oc-find-what" value={what} onChange={(e) => setWhat(e.target.value)} placeholder="Choose a paper" options={(q.data?.kinds ?? []).map((k) => ({ value: k.kind, label: k.label }))} /></Field>
      </div>
      {person && kind && <div className="mt-4" role="status">
        {route ? <RouteSteps chart={chart} steps={route.steps} onPerson={onPerson} /> : <p className="text-sm text-muted-foreground">{kind.notes[0]?.startsWith('Switched off') ? kind.notes[0] : `${person.name} does not send these${site ? ' on this site' : ''}: their access does not include it.`}</p>}
      </div>}
    </Card>
  )
}

export function KindList({ chart, site, canEdit, onPerson }: { chart: OrgChart; site: number; canEdit: boolean; onPerson: (id: number) => void }) {
  const q = useOrgRoutes(site)
  const [right, setRight] = useState<string | null>(null)
  if (q.isPending) return <div className="grid gap-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-28 w-full" />)}</div>
  if (!q.data) return <p role="alert" className="text-sm text-danger">Could not read who approves what. <Button variant="link" onClick={() => void q.refetch()}>Try again</Button></p>
  const { kinds } = q.data
  const chosen = kinds.filter((k) => k.right === right)
  const block = (k: ApprovalKind) => <Kind key={k.kind} k={k} chart={chart} onPerson={onPerson} onApprovers={canEdit ? () => setRight(k.right) : undefined} />
  return (
    <>
      <section className="grid grid-cols-1 gap-3"><h2 className="text-base font-semibold">Signed in turn</h2>{kinds.filter((k) => k.climbs).map(block)}</section>
      <section className="mt-3 grid grid-cols-1 gap-3"><h2 className="text-base font-semibold">Decided by any one of them</h2>{kinds.filter((k) => !k.climbs).map(block)}</section>
      {chosen.length > 0 && <Approvers chart={chart} kinds={chosen} onClose={() => setRight(null)} />}
    </>
  )
}

function Kind({ k, chart, onPerson, onApprovers }: { k: ApprovalKind; chart: OrgChart; onPerson: (id: number) => void; onApprovers?: () => void }) {
  const [all, setAll] = useState(false)
  const shown = all ? k.routes : k.routes.slice(0, SHOWN)
  const names = (ids: number[]) => ids.map((id) => chart.people.find((p) => p.id === id)?.name).filter(Boolean)
  return (
    <Card className="p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="text-[15px] font-semibold">{k.label}</h3>
        {onApprovers && <Button variant="ghost" size="sm" onClick={onApprovers} aria-label={`Who may approve: ${k.label}`}>Who may approve</Button>}
      </div>
      {k.notes.map((n) => <p key={n} className="mt-1 text-[13px] text-muted-foreground">{n}</p>)}
      {k.climbs && k.kind !== 'budget' && !k.routes.length && <p className="mt-2 text-sm text-muted-foreground">Only the Master sends these here: nobody on the staff may.</p>}
      <ul className="mt-3 grid gap-4">
        {shown.map((r) => (
          <li key={r.raised_by.join() || 'all'} className="grid gap-1.5">
            {r.raised_by.length > 0 && <p className="text-[13px] text-muted-foreground"><Senders names={names(r.raised_by)} verb={k.kind === 'leave' ? 'Asked by' : 'Sent by'} /></p>}
            <RouteSteps chart={chart} steps={r.steps} onPerson={onPerson} />
          </li>
        ))}
      </ul>
      {k.routes.length > SHOWN && <Button variant="link" size="sm" className="mt-3" onClick={() => setAll((v) => !v)}>{all ? 'Show fewer' : `Show all ${k.routes.length} routes`}</Button>}
    </Card>
  )
}

function Senders({ names, verb }: { names: (string | undefined)[]; verb: string }) {
  const [all, setAll] = useState(false)
  const few = all || names.length <= 5
  return <>{verb} <span className="text-foreground">{(few ? names : names.slice(0, 4)).join(', ')}</span>{!few && <> and <button type="button" className="underline underline-offset-2 hover:text-foreground" onClick={() => setAll(true)}>{names.length - 4} more</button></>}</>
}

/** Who holds the right behind a kind of paper. Giving or taking it here is the same switch as on the person's Access tab. */
function Approvers({ chart, kinds, onClose }: { chart: OrgChart; kinds: ApprovalKind[]; onClose: () => void }) {
  const qc = useQueryClient()
  const cat = useHrCatalogue()
  const [add, setAdd] = useState('')
  const { right, right_label, holders } = kinds[0]!
  const perm = cat.data?.permissions.find((p) => p.key === right)
  const fixed = !!perm?.only_role || !!perm?.master_only
  const save = useAction(async ({ id, give }: { id: number; give: boolean }) => {
    // What they hold is read now, not taken from the screen: only this one right may move.
    const e = await get<EmployeeDetail>(`/api/employees/${id}?view=profile`)
    return setAccess(id, { permission_role: e.permission_role, permissions: give ? [...new Set([...e.permissions, right])] : e.permissions.filter((x) => x !== right) })
  }, {
    success: (_, v) => `${chart.people.find((p) => p.id === v.id)?.name} ${v.give ? 'may now approve these' : 'no longer approves these'}.`,
    onSuccess: (r) => { showEmployeeChange(qc, { saved: r }); setAdd('') },
  })
  const others = chart.people.filter((p) => !holders.includes(p.id) && p.access !== 'no_access').sort((a, b) => a.name.localeCompare(b.name))
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={right_label} description={`This one right covers: ${kinds.map((k) => k.label).join(', ')}.`} footer={<Button variant="ghost" onClick={onClose}>Close</Button>}>
      <ul className="divide-y divide-border rounded-md border border-border">
        {holders.map((id) => {
          const p = chart.people.find((x) => x.id === id)
          return p && (
            <li key={id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <span className="min-w-0"><span className="font-medium">{p.name}</span> <span className="text-muted-foreground">{p.title || p.access_label}</span></span>
              {!fixed && <Button variant="ghost" size="icon-sm" aria-label={`Take it from ${p.name}`} disabled={save.isPending} onClick={() => save.mutate({ id, give: false })}><X /></Button>}
            </li>
          )
        })}
        <li className="flex items-center gap-2 px-3 py-2 text-sm"><MasterChip /><span className="text-muted-foreground">always</span></li>
      </ul>
      {fixed ? <p className="mt-4 text-sm text-muted-foreground">This right comes with an access level, or is the Master's to give, and is not switched here.</p> : (
        <div className="mt-4 flex items-end gap-2">
          <Field label="Let somebody else approve" htmlFor="oc-give" className="min-w-0 flex-1"><Select search id="oc-give" value={add} onChange={(e) => setAdd(e.target.value)} placeholder="Choose a person" options={others.map((p) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name }))} /></Field>
          <Button disabled={!add} loading={save.isPending} onClick={() => save.mutate({ id: Number(add), give: true })}><UserPlus />Add</Button>
        </div>
      )}
    </Modal>
  )
}

