import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FileSpreadsheet, FileText, Image, Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilesModal } from '@/components/data/FilesModal'
import { PromptModal } from '@/components/data/PromptModal'
import { ProjectPicker } from '@/components/data/ProjectPicker'
import { Badge, Button, Stat, StatGrid, Tabs } from '@/components/ui'
import { closeIncident, closePermit, recordTalk, safetyKeys, useManHours, useSafety, type Incident, type Permit, type Talk } from '@/api/safety'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { FollowUp } from '@/components/data/FollowUp'
import { today, formatDate } from '@/lib/format'
import { IncidentModal } from './IncidentModal'
import { PermitModal } from './PermitModal'
import { SafeDays } from './SafeDays'
import { ChecksTab } from './ChecksTab'
import { WorkersTab } from './WorkersTab'
import { HseTab } from './HseTab'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { useCardViews, useTabParam } from '@/components/data/cardViews'

type Tab = 'incidents' | 'talks' | 'permits' | 'safe' | 'checks'
type View = 'workers' | 'safety' | 'hse'

/**
 * Workers and Safety: two tabs. Workers is the screening of every worker before they start; Safety is incidents and near misses with their cause
 * and fix, the morning toolbox talk, and permits to work. The tab is in the address (?view=safety), so a link can open
 * either one.
 */
export default function SafetyPage() {
  const { can } = useSession()
  const [params, setParams] = useSearchParams()
  const view: View = params.get('view') === 'safety' ? 'safety' : params.get('view') === 'hse' ? 'hse' : 'workers'
  const setView = (v: View) => setParams((p) => { const n = new URLSearchParams(p); n.set('view', v); return n }, { replace: true })
  const [job, setJob] = useState(0)
  const [tab, setTab] = useTabParam<Tab>(['incidents', 'talks', 'permits', 'checks', 'safe'], 'incidents')
  const q = useSafety(job)
  const hours = useManHours(job)
  const d = q.data
  const s = d?.summary
  const [reporting, setReporting] = useState(false)
  const [permitting, setPermitting] = useState(false)
  const [talking, setTalking] = useState(false)
  const [closing, setClosing] = useState<Incident | null>(null)
  const [closingPermit, setClosingPermit] = useState<Permit | null>(null)
  const [photos, setPhotos] = useState<Incident | null>(null)
  const refresh = { invalidate: [safetyKeys.all, ['staff']] }
  const close = useAction((v: { i: Incident; cause: string; fix: string }) => closeIncident(v.i.id, { root_cause: v.cause, corrective_action: v.fix }), { ...refresh, success: (r) => `${r.incident.number} closed`, onSuccess: () => setClosing(null) })
  const closeP = useAction((v: { p: Permit; note: string }) => closePermit(v.p.id, v.note), { ...refresh, success: (r) => `${r.permit.number} closed`, onSuccess: () => setClosingPermit(null) })
  const talk = useAction((v: Record<string, string>) => { const n = /^\s*\d+\s*$/.test(v.who) ? parseInt(v.who) : 0; return recordTalk({ job_id: job, topic: v.topic, attendees: n, attendee_names: n ? '' : v.who }) }, { ...refresh, success: 'Talk recorded', onSuccess: () => setTalking(false) })
  const signoff = can('site.signoff|safety.signoff')
  // The server counts the month by its own day and the week as the last seven days.
  const weekAgo = () => { const d = new Date(); d.setDate(d.getDate() - 7); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }
  const seen = useCardViews({
    month: { label: 'Incidents this month', test: (i: Incident) => i.happened_on.slice(0, 7) === today().slice(0, 7) },
    nearmiss: { label: 'Near misses', test: (i: Incident) => i.kind === 'Near miss' },
  })
  const talked = useCardViews({ talkweek: { label: 'This week', test: (t: Talk) => t.held_on >= weekAgo() } })
  const live = useCardViews({ live: { label: 'Live', test: (p: Permit) => p.status === 'ACTIVE' && !p.expired } })
  const add = () => (tab === 'talks' ? setTalking(true) : tab === 'permits' ? setPermitting(true) : setReporting(true))

  const incidents: TableColumn<Incident>[] = [
    { id: 'no', header: 'No.', cell: (i) => <span className="font-mono text-[13px]">{i.number}</span> },
    { id: 'when', header: 'When', sort: (i) => i.happened_on, cell: (i) => `${formatDate(i.happened_on)} ${i.happened_at}` },
    { id: 'kind', header: 'Kind', cell: (i) => <span className={i.serious ? 'font-semibold text-danger' : ''}>{i.kind}</span> },
    { id: 'what', header: 'What happened', hideBelow: 'md', cell: (i) => <div className="max-w-80"><span className="line-clamp-2">{i.description}</span>{i.location && <div className="text-xs text-muted-foreground">{i.location}</div>}{i.root_cause && <div className="text-xs text-success">Cause: {i.root_cause} - Fix: {i.corrective_action}</div>}</div> },
    { id: 'hurt', header: 'Hurt', hideBelow: 'lg', cell: (i) => (i.injured_name ? <div>{i.injured_name}<div className="text-xs text-muted-foreground">{i.injury}{i.lost_days ? `, ${i.lost_days} days lost` : ''}</div></div> : '-') },
    { id: 'follow', header: 'Owner', hideBelow: 'md', cell: (i) => <FollowUp kind="incident" id={i.id} number={i.number} ownerId={i.owner_id} due={i.due_date} open={i.status === 'OPEN'} canEdit={signoff} invalidate={safetyKeys.all} /> },
    { id: 'status', header: 'Status', cell: (i) => <Badge tone={i.status === 'OPEN' ? (i.serious || i.overdue ? 'danger' : 'warning') : 'success'} dot>{i.status === 'OPEN' ? (i.overdue ? 'Open - late' : 'Open') : 'Closed'}</Badge> },
    {
      id: 'act',
      header: '',
      align: 'right',
      cell: (i) => (
        <div className="flex justify-end gap-1.5">
          {i.status === 'OPEN' && signoff && <Button size="sm" onClick={() => setClosing(i)}>Close</Button>}
          <Button size="sm" variant="outline" onClick={() => setPhotos(i)}><Image /> Photos</Button>
          <Button size="sm" variant="outline" asChild><a href={`/api/safety/incidents/${i.id}/document.pdf`} target="_blank" rel="noopener"><FileText /> PDF</a></Button>
        </div>
      ),
    },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="incident" id={r.id} label={String(r.number)} noun="incident" /> },
  ]
  const talks: TableColumn<Talk>[] = [
    { id: 'on', header: 'On', sort: (t) => t.held_on, cell: (t) => formatDate(t.held_on) },
    { id: 'topic', header: 'Topic', cell: (t) => <div>{t.topic}{t.notes && <div className="text-xs text-muted-foreground">{t.notes}</div>}</div> },
    { id: 'by', header: 'By', hideBelow: 'md', cell: (t) => t.conducted_by },
    { id: 'att', header: 'Attended', cell: (t) => <div>{t.attendees}{t.attendee_names && <div className="text-xs text-muted-foreground">{t.attendee_names}</div>}</div> },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="toolbox" id={r.id} label={String(r.topic)} noun="toolbox talk" /> },
  ]
  const permits: TableColumn<Permit>[] = [
    { id: 'no', header: 'Permit', cell: (p) => <span className="font-mono text-[13px]">{p.number}</span> },
    { id: 'kind', header: 'Kind', cell: (p) => p.kind },
    { id: 'where', header: 'Where', hideBelow: 'md', cell: (p) => p.location },
    { id: 'runs', header: 'Runs', hideBelow: 'lg', cell: (p) => `${p.valid_from.slice(5)} to ${p.valid_to.slice(5)}` },
    { id: 'who', header: 'Worker', hideBelow: 'md', cell: (p) => p.receiver },
    { id: 'follow', header: 'Owner', hideBelow: 'lg', cell: (p) => <FollowUp kind="permit" id={p.id} number={p.number} ownerId={p.owner_id} open={p.status === 'ACTIVE'} canEdit={signoff} invalidate={safetyKeys.all} /> },
    { id: 'status', header: 'Status', cell: (p) => <Badge tone={p.expired ? 'danger' : p.status === 'ACTIVE' ? 'success' : 'neutral'} dot>{p.expired ? 'Run out' : p.status === 'ACTIVE' ? 'Live' : 'Closed'}</Badge> },
    {
      id: 'act',
      header: '',
      align: 'right',
      cell: (p) => (
        <div className="flex justify-end gap-1.5">
          {p.status === 'ACTIVE' && signoff && <Button size="sm" onClick={() => setClosingPermit(p)}>Close</Button>}
          <Button size="sm" variant="outline" asChild><a href={`/api/safety/permits/${p.id}/document.pdf`} target="_blank" rel="noopener"><FileText /> PDF</a></Button>
        </div>
      ),
    },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="permit" id={r.id} label={String(r.number)} noun="permit" /> },
  ]
  const register = `/api/safety/${tab === 'safe' || tab === 'checks' ? 'incidents' : tab}.xlsx${job ? `?job_id=${job}` : ''}`
  const noPermit = tab === 'permits' && !signoff
  return (
    <>
      <PageHeader
        eyebrow="Projects"
        title="Workers and Safety"
        description={view === 'safety' ? 'Incidents and near misses with their cause and fix, the morning toolbox talk, permits to work, and the equipment checklists.' : view === 'hse' ? 'The company HSE plan in plain words, and each site checked against it.' : 'Every worker screened before they start: name, age, address, trade, photo and medical certificate.'}
        actions={view === 'safety' && tab !== 'checks' && <><Button variant="outline" asChild><a href={register}><FileSpreadsheet /> Register</a></Button><Button disabled={!job || noPermit} title={noPermit ? 'A permit to work is issued by a supervisor.' : undefined} onClick={add}><Plus /> New</Button></>}
      />
      <div className="mb-6"><Tabs size="lg" label="Workers and Safety" value={view} onChange={setView} items={[{ value: 'workers', label: 'Workers', info: 'Every worker screened before starting on site, on the company’s Screening Of Worker form: details, trade, photo and medical certificate. Open a worker to read the whole form.' }, { value: 'safety', label: 'Safety', info: 'Everything about keeping the site safe: incidents, toolbox talks, permits to work, safe days and the equipment checklists. Choose a project first.' }, { value: 'hse', label: 'HSE plan', info: 'The company HSE plan in plain words, and each site checked against it.' }]} /></div>      {view === 'workers' && <WorkersTab />}
      {view === 'hse' && (
        <HseTab
          job={job}
          setJob={setJob}
          onGo={(go) => { if (go === 'workers') setView('workers'); else setParams((p) => { const n = new URLSearchParams(p); n.set('tab', go); n.set('view', 'safety'); return n }, { replace: true }) }}
          onNewPermit={() => { setParams((p) => { const n = new URLSearchParams(p); n.set('tab', 'permits'); n.set('view', 'safety'); return n }, { replace: true }); if (job && signoff) setPermitting(true) }}
        />
      )}
      {view === 'safety' && (
        <>
      <div className="mb-6"><ProjectPicker value={job} onChange={setJob} id="sf-job" allowAll /></div>
      <StatGrid className="lg:grid-cols-3 xl:grid-cols-6">
        <Stat onClick={() => setTab('safe')} label="Safe man-hours" value={hours.data ? hours.data.safe_hours.toLocaleString('en-IN') : 0} sub={s ? `${s.days_without_lti === null ? 'No' : s.days_without_lti} days without a lost-time injury` : undefined} loading={hours.isPending} />
        <Stat {...seen.all({ tab: '' })} label="Incidents so far" value={d?.incidents.length ?? 0} sub="all time, every kind" loading={q.isPending} />
        <Stat {...seen.card('month', { tab: '' })} label="Incidents this month" value={s?.incidents_this_month ?? 0} loading={q.isPending} />
        <Stat {...seen.card('nearmiss', { tab: '' })} label="Near misses reported" value={s?.near_misses ?? 0} loading={q.isPending} />
        <Stat {...talked.card('talkweek', { tab: 'talks' })} label="Toolbox talks this week" value={s?.talks_this_week ?? 0} loading={q.isPending} />
        <Stat {...live.card('live', { tab: 'permits' })} label="Permits live" value={s?.active_permits ?? 0} sub={s?.expired_open ? `${s.expired_open} run out` : undefined} tone={s?.expired_open ? 'danger' : undefined} loading={q.isPending} />
      </StatGrid>
      <div className="mb-4"><Tabs label="Safety" value={tab} onChange={setTab} items={[{ value: 'incidents', label: 'Incidents', info: 'Accidents, injuries and near misses. Log what happened; an incident closes only with its root cause and what stops it happening again.' }, { value: 'talks', label: 'Toolbox talks', info: 'The short safety talk before work: the topic and who stood through it.' }, { value: 'permits', label: 'Permits to work', info: 'Written permission for risky work - at height, hot work, excavation and the like - issued only once the precautions are in place, for one shift at most, and closed when the work stops.' }, { value: 'safe', label: 'Safe man-hours', info: 'Hours worked since the last lost-time injury, the injury rates per million man-hours, and what ended each safe run.' }, { value: 'checks', label: 'Equipment checks', info: 'Inspection checklists for grinders, breaking machines, hammer drills, fire extinguishers and electrical boards. Answer every item, add photos, get it signed; a fault is flagged and the next inspection date is tracked.' }]} /></div>
      {seen.note}{talked.note}{live.note}
      {tab === 'incidents' && <DataTable label="Incidents" rows={seen.of(d?.incidents ?? [])} columns={incidents} rowKey={(i) => i.id} loading={q.isPending} empty="Nothing reported. A near miss written down is the cheapest lesson there is." />}
      {tab === 'talks' && <DataTable label="Toolbox talks" rows={talked.of(d?.talks ?? [])} columns={talks} rowKey={(t) => t.id} loading={q.isPending} empty="No talks recorded." />}
      {tab === 'permits' && <DataTable label="Permits" rows={live.of(d?.permits ?? [])} columns={permits} rowKey={(p) => p.id} loading={q.isPending} empty="No permits issued." />}
      {tab === 'safe' && <SafeDays job={job} incidents={d?.incidents ?? []} loading={q.isPending} />}
      {tab === 'checks' && <ChecksTab job={job} />}
        </>
      )}

      <IncidentModal job={job} kinds={d?.kinds ?? []} open={reporting} onClose={() => setReporting(false)} />
      <PermitModal job={job} kinds={d?.permit_kinds ?? {}} open={permitting} onClose={() => setPermitting(false)} />
      <PromptModal open={talking} title="Toolbox talk" description="Who stood through it? Names separated by commas, or just the number." fields={[{ key: 'topic', label: 'The topic', required: true }, { key: 'who', label: 'Who attended' }]} confirm="Record the talk" busy={talk.isPending} error={talk.error?.message} onSubmit={(v) => talk.mutate(v)} onClose={() => setTalking(false)} />
      <PromptModal open={!!closing} title={closing ? `Close ${closing.number}` : ''} description="What went wrong, and what stops it happening again." fields={[{ key: 'cause', label: 'Why did it happen? (the root cause)', required: true }, { key: 'fix', label: 'What stops it happening again?', required: true }]} confirm="Close it" busy={close.isPending} error={close.error?.message} onSubmit={(v) => closing && close.mutate({ i: closing, cause: v.cause, fix: v.fix })} onClose={() => setClosing(null)} />
      <PromptModal open={!!closingPermit} title={closingPermit ? `Close ${closingPermit.number}` : ''} description="Is the area safe and the work stopped?" fields={[{ key: 'note', label: 'A note', initial: 'Work complete, area cleared' }]} confirm="Close the permit" busy={closeP.isPending} error={closeP.error?.message} onSubmit={(v) => closingPermit && closeP.mutate({ p: closingPermit, note: v.note })} onClose={() => setClosingPermit(null)} />
      {photos && <FilesModal type="incident" id={photos.id} title={photos.number} onClose={() => setPhotos(null)} />}
    </>
  )
}
