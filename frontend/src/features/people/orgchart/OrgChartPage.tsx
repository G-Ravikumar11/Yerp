import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ChevronsDownUp, ChevronsUpDown, Maximize, Printer, Search, ZoomIn, ZoomOut } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { Button, ConfirmDialog, Input, Skeleton, Tabs } from '@/components/ui'
import { showEmployeeChange, updateEmployee } from '@/api/people'
import { useOrgChart, useOrgRoutes, useWaitingCounts, type OrgChart } from '@/api/orgChart'
import { useMinWidth } from '@/lib/hooks'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { GapsTab } from './GapsTab'
import { OrgTree } from './OrgTree'
import { PersonPanel } from './PersonPanel'
import { PrintChart } from './PrintChart'
import { RoutesTab } from './RoutesTab'
import { SiteTab } from './SiteTab'
import { below, buildTree, openTo, pathsTo, search, siteName } from './tree'

type Tab = 'company' | 'sites' | 'approvals' | 'gaps'
const TABS: Tab[] = ['company', 'sites', 'approvals', 'gaps']

/** The organization chart: who reports to whom, who does what, who approves what, and each site - and the place to change it. */
export default function OrgChartPage() {
  const { user, can, isHrOrMaster, isApp } = useSession()
  const [params, setParams] = useSearchParams()
  const q = useOrgChart()
  const wide = useMinWidth(900)
  const seesWaiting = user?.type === 'owner' || can('ho.view_all|settings.approvals')
  const waiting = useWaitingCounts(seesWaiting)
  const [printing, setPrinting] = useState(false)
  const tab = TABS.find((t) => t === params.get('tab')) ?? 'company'
  const site = Number(params.get('site')) || 0
  const person = Number(params.get('person')) || 0
  const view = params.get('view')
  const mode = view === 'chart' || view === 'list' ? view : wide ? 'chart' : 'list'
  const go = (next: Record<string, string | number | null>) => setParams((was) => {
    const p = new URLSearchParams(was)
    for (const [key, v] of Object.entries(next)) if (v) p.set(key, String(v)); else p.delete(key)
    return p
  }, { replace: true })
  const onPerson = (id: number) => go({ person: id })
  const donePrinting = useCallback(() => setPrinting(false), [])
  const chart = q.data
  const printSite = tab === 'sites' ? (chart?.sites.find((s) => s.id === site) ?? chart?.sites.find((s) => s.live)) : undefined
  const routes = useOrgRoutes(printSite?.id ?? (tab === 'approvals' ? site : 0), printing)
  const gaps = (chart?.gaps.length ?? 0) + (chart?.vacant.length ? 1 : 0)
  return (
    <>
      <PageHeader title="Organization Chart" eyebrow="People" description="Who reports to whom, what each person does, and who approves what."
        // The installed app cannot print.
        actions={chart && !isApp && <Button variant="outline" loading={printing && routes.isPending} onClick={() => setPrinting(true)}><Printer />Print or PDF</Button>} />
      <div className="mb-5">
        <Tabs<Tab> label="Organization chart" value={tab} onChange={(t) => go({ tab: t === 'company' ? null : t })}
          items={[{ value: 'company', label: 'Company' }, { value: 'sites', label: 'By site' }, { value: 'approvals', label: 'Who approves what' }, { value: 'gaps', label: 'Gaps', count: chart ? gaps : undefined }]} />
      </div>
      {q.isPending ? <Skeleton className="h-96 w-full" /> : !chart ? (
        <p role="alert" className="text-sm text-danger">Could not read the organization chart. <Button variant="link" onClick={() => void q.refetch()}>Try again</Button></p>
      ) : (
        <>
          {tab === 'company' && <CompanyTab chart={chart} mode={mode} wide={wide} onMode={(m) => go({ view: m })} waiting={waiting.data} canEdit={isHrOrMaster} onPerson={onPerson} />}
          {tab === 'sites' && <SiteTab chart={chart} site={site} onSite={(id) => go({ site: id })} mode={mode} waiting={waiting.data} canEdit={isHrOrMaster} onPerson={onPerson} />}
          {tab === 'approvals' && <RoutesTab chart={chart} site={site} onSite={(id) => go({ site: id })} canEdit={isHrOrMaster} onPerson={onPerson} />}
          {tab === 'gaps' && <GapsTab chart={chart} canEdit={isHrOrMaster} onPerson={onPerson} onSite={(id) => go({ tab: 'sites', site: id })} />}
          {person > 0 && <PersonPanel key={person} chart={chart} id={person} canEdit={isHrOrMaster} seesWaiting={seesWaiting} onPerson={onPerson} onClose={() => go({ person: null })} />}
          {printing && routes.data && <PrintChart chart={chart} kinds={routes.data.kinds} title={printSite ? `Organization chart: ${siteName(printSite)}` : 'Organization chart'}
            nodes={buildTree(chart, printSite && new Set(chart.people.filter((p) => p.site_ids.includes(printSite.id)).map((p) => p.id)))} onDone={donePrinting} />}
        </>
      )}
    </>
  )
}

function CompanyTab({ chart, mode, wide, onMode, waiting, canEdit, onPerson }: { chart: OrgChart; mode: 'chart' | 'list'; wide: boolean; onMode: (m: 'chart' | 'list') => void; waiting?: Record<string, number>; canEdit: boolean; onPerson: (id: number) => void }) {
  const qc = useQueryClient()
  const nodes = useMemo(() => buildTree(chart), [chart])
  // A small company is shown whole. A large one opens at its top two levels, and a phone at the first.
  const [open, setOpen] = useState(() => openTo(nodes, chart.people.length <= 25 ? 99 : wide ? 2 : 1))
  const [query, setQuery] = useState('')
  const [turn, setTurn] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [ask, setAsk] = useState<{ person: number; onto: number | null } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const found = useMemo(() => search(chart, nodes, query), [chart, nodes, query])
  const searching = query.trim() !== ''
  const find = (text: string) => {
    setQuery(text)
    setTurn(0)
    const hits = search(chart, nodes, text)
    if (hits.length) setOpen((was) => new Set([...was, ...pathsTo(nodes, new Set(hits))]))
  }
  const fit = () => {
    const el = box.current
    if (!el) return
    const full = el.scrollWidth / zoom
    setZoom(Math.max(0.35, Math.min(1, Math.floor((el.clientWidth / full) * 100) / 100)))
  }
  // It opens as small as it needs to be to fit, but never too small to read.
  useLayoutEffect(() => {
    const el = box.current
    if (el && mode === 'chart' && el.scrollWidth > el.clientWidth) setZoom(Math.max(0.7, el.clientWidth / el.scrollWidth))
  }, [mode])
  // Whatever the size, the middle of the chart stays in the middle.
  useLayoutEffect(() => {
    const el = box.current
    if (el) el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2
  }, [zoom])
  const step = (by: number) => setZoom((z) => Math.max(0.35, Math.min(1.5, Math.round((z + by) * 20) / 20)))
  const by = (id: number | null) => chart.people.find((p) => p.id === id)
  const own = chart.master.own_ids[0] ?? null
  const move = useAction(({ person, onto }: { person: number; onto: number | null }) => updateEmployee(person, { reports_to: onto ?? own }), {
    success: (r, v) => `${by(v.person)?.name} now reports to ${v.onto === null ? 'the Master' : r.manager_name}.`,
    onSuccess: (r) => { showEmployeeChange(qc, { saved: r }); setAsk(null) },
  })
  const drag = canEdit && wide ? {
    may: (person: number, onto: number | null) => onto !== person && by(person)?.parent !== onto && (onto === null || !below(chart.people, person).has(onto)),
    drop: (person: number, onto: number | null) => setAsk({ person, onto }),
  } : undefined
  if (!chart.people.length) return <p className="text-sm text-muted-foreground">Nobody has been added yet. Add people under People, Employees, and they show here.</p>
  const next = () => found.length && setTurn((t) => (t + 1) % found.length)
  return (
    <div className="grid grid-cols-1 gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <form role="search" className="relative w-full sm:w-80" onSubmit={(e) => { e.preventDefault(); next() }}>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input type="search" className="pl-9" aria-label="Find a person" placeholder="Name, designation, department or site" value={query} onChange={(e) => find(e.target.value)} />
        </form>
        {searching && <span role="status" className="text-[13px] text-muted-foreground">{found.length ? `${turn + 1} of ${found.length}` : 'Nobody found'}</span>}
        {found.length > 1 && <Button variant="ghost" size="sm" onClick={next}>Next</Button>}
        <div className="flex flex-wrap items-center gap-1 sm:ml-auto">
          <Button variant="ghost" size="sm" onClick={() => setOpen(openTo(nodes, 99))}><ChevronsUpDown />Open all</Button>
          <Button variant="ghost" size="sm" onClick={() => setOpen(new Set())}><ChevronsDownUp />Close all</Button>
          {wide && <Button variant="ghost" size="sm" onClick={() => onMode(mode === 'chart' ? 'list' : 'chart')}>{mode === 'chart' ? 'Show as a list' : 'Show as a chart'}</Button>}
          {mode === 'chart' && <>
            <Button variant="ghost" size="icon-sm" aria-label="Smaller" onClick={() => step(-0.1)}><ZoomOut /></Button>
            <Button variant="ghost" size="icon-sm" aria-label="Larger" onClick={() => step(0.1)}><ZoomIn /></Button>
            <Button variant="ghost" size="icon-sm" aria-label="Fit to the screen" onClick={fit}><Maximize /></Button>
          </>}
        </div>
      </div>
      <div ref={box} data-chart-box className={mode === 'chart' ? 'max-h-[75dvh] min-h-80 overflow-auto rounded-lg border border-border bg-surface/40 p-4' : ''}>
        <div style={mode === 'chart' ? { zoom } : undefined}>
          <OrgTree nodes={nodes} master={chart.master} mode={mode} open={open} waiting={waiting} onPerson={onPerson} drag={drag} found={searching ? new Set(found) : undefined} at={searching ? found[turn] : undefined}
            onToggle={(key) => setOpen((was) => { const set = new Set(was); if (!set.delete(key)) set.add(key); return set })} />
        </div>
      </div>
      <p className="text-[13px] text-muted-foreground">{chart.total_employees} people. Open a person for what they do, what they approve and what waits on them{canEdit && ', or to change it'}.{drag && mode === 'chart' && ' Drag a person onto another to change who they report to.'}</p>
      <ConfirmDialog open={!!ask} onOpenChange={(o) => !o && setAsk(null)} loading={move.isPending} confirmLabel="Change manager" onConfirm={() => { if (ask) move.mutate(ask) }}
        title={ask ? `${by(ask.person)?.name} to report to ${ask.onto === null ? 'the Master' : by(ask.onto)?.name}?` : ''}
        description={ask ? `Now they report to ${by(by(ask.person)?.parent ?? null)?.name ?? 'the Master'}. What they send for approval from now on follows the new line${below(chart.people, ask.person).size ? ', and those under them move with them' : ''}.` : ''} />
    </div>
  )
}
