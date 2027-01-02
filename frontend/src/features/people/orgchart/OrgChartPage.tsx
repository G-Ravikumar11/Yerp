import { useCallback, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FileSpreadsheet, History, Printer } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { Button, Skeleton, Tabs } from '@/components/ui'
import type { EmployeeInput } from '@/api/people'
import { useOrgChart, useOrgRoutes, useWaitingCounts } from '@/api/orgChart'
import { apiUrl } from '@/lib/api'
import { useMinWidth } from '@/lib/hooks'
import { useSession } from '@/lib/session'
import { EmployeeFormModal } from '../EmployeeFormModal'
import { CompanyTab } from './CompanyTab'
import { Changes, FillPost, HandOver } from './Dialogs'
import { PersonPanel } from './PersonPanel'
import { PrintChart } from './PrintChart'
import { RoutesTab } from './RoutesTab'
import { SetupTab } from './SetupTab'
import { SiteTab } from './SiteTab'
import { WaitingTab } from './WaitingTab'
import { WorkflowTab } from './WorkflowTab'
import { buildTree, missing, siteName } from './tree'

// "gaps" is what the set-up tab was first called: links to it still open it.
type Tab = 'company' | 'sites' | 'approvals' | 'workflow' | 'waiting' | 'gaps'
const TABS: Tab[] = ['company', 'sites', 'approvals', 'workflow', 'waiting', 'gaps']
type Dialog = { kind: 'post'; code: string } | { kind: 'hand'; id: number } | { kind: 'new'; start: Partial<EmployeeInput> } | { kind: 'changes' }

/** The organization chart: who reports to whom, who does what, who approves what, and each site - and the place to change it. */
export default function OrgChartPage() {
  const { user, can, isHrOrMaster: canEdit, isApp } = useSession()
  const [params, setParams] = useSearchParams()
  const q = useOrgChart()
  const wide = useMinWidth(900)
  const seesWaiting = user?.type === 'owner' || can('ho.view_all|settings.approvals')
  const waiting = useWaitingCounts(seesWaiting)
  const [printing, setPrinting] = useState(false)
  const [dialog, setDialog] = useState<Dialog | null>(null)
  const asked = TABS.find((t) => t === params.get('tab')) ?? 'company'
  const tab = asked === 'waiting' && !seesWaiting ? 'company' : asked
  const site = Number(params.get('site')) || 0
  const person = Number(params.get('person')) || 0
  const team = Number(params.get('team')) || 0
  const view = params.get('view')
  const mode = view === 'chart' || view === 'list' ? view : wide ? 'chart' : 'list'
  const go = (next: Record<string, string | number | null>) => setParams((was) => {
    const p = new URLSearchParams(was)
    for (const [key, v] of Object.entries(next)) if (v) p.set(key, String(v)); else p.delete(key)
    return p
  }, { replace: true })
  const onPerson = (id: number) => { setDialog(null); go({ person: id }) }
  const donePrinting = useCallback(() => setPrinting(false), [])
  const chart = q.data
  const printSite = tab === 'sites' ? (chart?.sites.find((s) => s.id === site) ?? chart?.sites.find((s) => s.live)) : undefined
  const routes = useOrgRoutes(printSite?.id ?? (tab === 'approvals' ? site : 0), printing)
  const onPost = (code: string) => setDialog({ kind: 'post', code })
  const close = () => setDialog(null)
  // From a person's panel: it gives way to what was started there.
  const acts = {
    team: (id: number) => go({ tab: null, person: null, team: id }),
    addUnder: (id: number) => { go({ person: null }); setDialog({ kind: 'new', start: { reports_to: id, department_id: chart?.people.find((p) => p.id === id)?.department_id ?? null } }) },
    handOver: (id: number) => { go({ person: null }); setDialog({ kind: 'hand', id }) },
  }
  const late = Object.values(waiting.data?.counts ?? {}).length
  return (
    <>
      <PageHeader title="Organization Chart" eyebrow="People" description="Who reports to whom, what each person does, and who approves what."
        actions={chart && <>
          <Button variant="ghost" onClick={() => setDialog({ kind: 'changes' })}><History />Recent changes</Button>
          {/* The installed app cannot print, nor keep a file opened this way. */}
          {!isApp && <Button variant="outline" asChild><a href={apiUrl('/api/org-chart.xlsx')} download><FileSpreadsheet />Excel</a></Button>}
          {!isApp && <Button variant="outline" loading={printing && routes.isPending} onClick={() => setPrinting(true)}><Printer />Print or PDF</Button>}
        </>} />
      <div className="mb-5">
        <Tabs<Tab> label="Organization chart" value={tab} onChange={(t) => go({ tab: t === 'company' ? null : t })}
          items={[{ value: 'company', label: 'Company' }, { value: 'sites', label: 'By site' }, { value: 'approvals', label: 'Who approves what' }, { value: 'workflow', label: 'Workflow' },
            ...(seesWaiting ? [{ value: 'waiting' as const, label: 'Waiting', count: waiting.data ? late : undefined }] : []),
            { value: 'gaps', label: 'Set up', count: chart ? chart.people.filter(missing).length : undefined }]} />
      </div>
      {q.isPending ? <Skeleton className="h-96 w-full" /> : !chart ? (
        <p role="alert" className="text-sm text-danger">Could not read the organization chart. <Button variant="link" onClick={() => void q.refetch()}>Try again</Button></p>
      ) : (
        <>
          {tab === 'company' && <CompanyTab key={team} chart={chart} mode={mode} wide={wide} onMode={(m) => go({ view: m })} waiting={waiting.data?.counts} canEdit={canEdit} onPerson={onPerson} onPost={onPost} team={team} onTeam={(id) => go({ team: id })} onWorkflow={() => go({ tab: 'workflow' })} />}
          {tab === 'sites' && <SiteTab chart={chart} site={site} onSite={(id) => go({ site: id })} mode={mode} waiting={waiting.data?.counts} canEdit={canEdit} onPerson={onPerson} />}
          {tab === 'approvals' && <RoutesTab chart={chart} site={site} onSite={(id) => go({ site: id })} canEdit={canEdit} onPerson={onPerson} />}
          {tab === 'workflow' && <WorkflowTab chart={chart} canDraw={user?.type === 'owner'} onRoutes={() => go({ tab: 'approvals' })} />}
          {tab === 'waiting' && <WaitingTab chart={chart} waiting={waiting.data} failed={waiting.isError} onPerson={onPerson} />}
          {tab === 'gaps' && <SetupTab chart={chart} canEdit={canEdit} onPerson={onPerson} onSite={(id) => go({ tab: 'sites', site: id })} onPost={onPost} />}
          {person > 0 && <PersonPanel key={person} chart={chart} id={person} canEdit={canEdit} seesWaiting={seesWaiting} onPerson={onPerson} onClose={() => go({ person: null })} acts={acts} />}
          {dialog?.kind === 'post' && <FillPost chart={chart} code={dialog.code} onClose={close} onNew={(role, level) => setDialog({ kind: 'new', start: { role, level } })} />}
          {dialog?.kind === 'hand' && <HandOver chart={chart} id={dialog.id} onClose={close} />}
          {dialog?.kind === 'changes' && <Changes onClose={close} onPerson={onPerson} />}
          <EmployeeFormModal open={dialog?.kind === 'new'} onClose={close} start={dialog?.kind === 'new' ? dialog.start : undefined} />
          {printing && routes.data && <PrintChart chart={chart} kinds={routes.data.kinds} title={printSite ? `Organization chart: ${siteName(printSite)}` : 'Organization chart'}
            nodes={buildTree(chart, printSite && new Set(chart.people.filter((p) => p.site_ids.includes(printSite.id)).map((p) => p.id)))} onDone={donePrinting} />}
        </>
      )}
    </>
  )
}
