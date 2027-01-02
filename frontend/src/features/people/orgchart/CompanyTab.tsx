import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ChevronsDownUp, ChevronsUpDown, Expand, List, Maximize, Network, Search, Shrink, Waypoints, ZoomIn, ZoomOut } from 'lucide-react'
import { Button, ConfirmDialog, Input, Select } from '@/components/ui'
import type { OrgChart } from '@/api/orgChart'
import { cn } from '@/lib/utils'
import { HeadOffice } from './HeadOffice'
import { OrgTree } from './OrgTree'
import { below, buildTree, findNode, keep, openTo, pathsTo, search, siteName } from './tree'
import { useCanvas } from './useCanvas'
import { useMove } from './useChanges'
import './orgchart.css'

const clamp = (z: number) => Math.max(0.35, Math.min(1.5, Math.round(z * 20) / 20))

interface Props {
  chart: OrgChart
  mode: 'chart' | 'list'
  wide: boolean
  onMode: (m: 'chart' | 'list') => void
  waiting?: Record<string, number>
  canEdit: boolean
  onPerson: (id: number) => void
  onPost: (code: string) => void
  /** One person's team on its own; 0 for the whole company. */
  team: number
  onTeam: (id: number) => void
  /** Opens the board where who signs is drawn. */
  onWorkflow: () => void
}

/** The whole company, or one team, department or site of it: to read, to search, and to move people about. */
export function CompanyTab({ chart, mode, wide, onMode, waiting, canEdit, onPerson, onPost, team, onTeam, onWorkflow }: Props) {
  const [dept, setDept] = useState('')
  const [site, setSite] = useState('')
  const lead = team ? chart.people.find((p) => p.id === team) : undefined
  const draw = useCallback((d: string, s: string) => {
    const nodes = buildTree(chart, keep(chart, d, s))
    const one = lead && findNode(nodes, lead.id)
    return one ? [one] : lead ? [] : nodes
  }, [chart, lead])
  const nodes = useMemo(() => draw(dept, site), [draw, dept, site])
  // A small company is shown whole. A large one opens at its top two levels, and a phone at the first.
  const [open, setOpen] = useState(() => openTo(nodes, team || chart.people.length <= 25 ? 99 : wide ? 2 : 1))
  const [query, setQuery] = useState('')
  const [turn, setTurn] = useState(0)
  const [zoom, setZoom] = useState(1)
  const [full, setFull] = useState(false)
  const [ask, setAsk] = useState<{ id: number; boss: number | null } | null>(null)
  const box = useRef<HTMLDivElement>(null)
  const found = useMemo(() => search(chart, nodes, query), [chart, nodes, query])
  const searching = query.trim() !== ''
  const colors = useMemo(() => new Map(chart.departments.filter((d) => d.color).map((d) => [d.id, d.color])), [chart.departments])
  const sizes = useMemo(() => { const m = new Map<number | null, number>(); for (const p of chart.people) m.set(p.department_id, (m.get(p.department_id) ?? 0) + 1); return m }, [chart.people])

  const find = (text: string) => {
    setQuery(text)
    setTurn(0)
    const hits = search(chart, nodes, text)
    if (hits.length) setOpen((was) => new Set([...was, ...pathsTo(nodes, new Set(hits))]))
  }
  const narrow = (d: string, s: string) => { setDept(d); setSite(s); setTurn(0); setOpen(openTo(draw(d, s), d || s || team ? 99 : 2)) }
  const zoomBy = useCallback((by: number) => setZoom((z) => clamp(z + by)), [])
  useCanvas(box, mode === 'chart', zoomBy)
  // It opens as small as it needs to be to fit, but never too small to read.
  useLayoutEffect(() => {
    const el = box.current
    if (el && mode === 'chart' && el.scrollWidth > el.clientWidth) setZoom(Math.max(0.7, el.clientWidth / el.scrollWidth))
  }, [mode])
  // Whatever the size, the middle of the chart stays in the middle.
  useLayoutEffect(() => {
    const el = box.current
    if (el) el.scrollLeft = (el.scrollWidth - el.clientWidth) / 2
  }, [zoom, full, dept, site])
  useEffect(() => {
    if (!full) return
    // A window open over the chart takes Escape for itself.
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !document.querySelector('[role=dialog]')) setFull(false) }
    window.addEventListener('keydown', esc)
    return () => window.removeEventListener('keydown', esc)
  }, [full])
  const fit = () => {
    const el = box.current
    if (el) setZoom(Math.max(0.35, Math.min(1, Math.floor((el.clientWidth / (el.scrollWidth / zoom)) * 100) / 100)))
  }

  const by = (id: number | null) => chart.people.find((p) => p.id === id)
  const own = chart.master.own_ids[0] ?? null
  const move = useMove(chart, () => setAsk(null))
  const drag = canEdit && wide ? {
    may: (id: number, onto: number | null) => onto !== id && by(id)?.parent !== onto && (onto === null || !below(chart.people, id).has(onto)),
    drop: (id: number, onto: number | null) => setAsk({ id, boss: onto }),
  } : undefined
  if (!chart.people.length) return <p className="text-sm text-muted-foreground">Nobody has been added yet. Add people under People, Employees, and they show here.</p>
  const next = () => found.length && setTurn((t) => (t + 1) % found.length)
  const icon = mode === 'chart'
  return (
    <div className={cn('grid grid-cols-1 gap-3', full && 'fixed inset-0 z-40 grid-rows-[auto_auto_auto_1fr] overflow-hidden bg-background p-4')}>
      <div className="flex flex-wrap items-center gap-2">
        <form role="search" className="relative w-full sm:w-72" onSubmit={(e) => { e.preventDefault(); next() }}>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
          <Input type="search" className="pl-9" aria-label="Find a person" placeholder="Find a person or a post" value={query} onChange={(e) => find(e.target.value)} />
        </form>
        {searching && <span role="status" className="text-[13px] text-muted-foreground">{found.length ? `${turn + 1} of ${found.length}` : 'Nobody found'}</span>}
        {found.length > 1 && <Button variant="ghost" size="sm" onClick={next}>Next</Button>}
        <div className="w-full sm:w-56"><Select aria-label="Show one site" value={site} onChange={(e) => narrow(dept, e.target.value)} placeholder="All sites" options={chart.sites.filter((s) => s.live).map((s) => ({ value: s.id, label: siteName(s) }))} /></div>
        <div className="flex flex-wrap items-center gap-1 sm:ml-auto">
          <Button variant="outline" size="sm" onClick={onWorkflow}><Waypoints />Change workflow</Button>
          <Button variant="ghost" size="sm" onClick={() => setOpen(openTo(nodes, 99))}><ChevronsUpDown />Open all</Button>
          <Button variant="ghost" size="sm" onClick={() => setOpen(new Set())}><ChevronsDownUp />Close all</Button>
          {wide && <Button variant="ghost" size="sm" onClick={() => onMode(icon ? 'list' : 'chart')}>{icon ? <><List />List</> : <><Network />Chart</>}</Button>}
          {icon && <>
            <Button variant="ghost" size="icon-sm" aria-label="Smaller" title="Smaller (Ctrl and the wheel)" onClick={() => zoomBy(-0.1)}><ZoomOut /></Button>
            <Button variant="ghost" size="icon-sm" aria-label="Larger" title="Larger (Ctrl and the wheel)" onClick={() => zoomBy(0.1)}><ZoomIn /></Button>
            <Button variant="ghost" size="icon-sm" aria-label="Fit to the screen" title="Fit to the screen" onClick={fit}><Maximize /></Button>
            <Button variant="ghost" size="sm" aria-pressed={full} onClick={() => setFull((v) => !v)}>{full ? <><Shrink />Leave full screen</> : <><Expand />Full screen</>}</Button>
          </>}
        </div>
      </div>
      {lead ? <span className="hidden" /> : <HeadOffice chart={chart} canEdit={canEdit} drags={!!drag && icon} waiting={waiting} onPerson={onPerson} />}
      <div className="flex gap-1.5 overflow-x-auto pb-1 sm:flex-wrap" role="group" aria-label="Show one department">
        {[{ id: '', name: 'Everybody', color: '', n: chart.people.length }, ...chart.departments.map((d) => ({ id: String(d.id), name: d.name, color: d.color, n: sizes.get(d.id) ?? 0 })), { id: 'none', name: 'No department', color: '', n: sizes.get(null) ?? 0 }, { id: 'ho', name: 'Head office', color: '', n: chart.people.filter((p) => p.head_office).length }, { id: 'site', name: 'Sites', color: '', n: chart.people.filter((p) => !p.head_office).length }].filter((d) => d.n || d.id === dept).map((d) => (
          <button key={d.id} type="button" aria-pressed={dept === d.id} onClick={() => narrow(dept === d.id ? '' : d.id, site)}
            className={cn('inline-flex min-h-8 shrink-0 items-center gap-1.5 rounded-md border px-2.5 text-[13px] transition-colors', dept === d.id ? 'border-primary bg-primary-soft font-medium' : 'border-border text-muted-foreground hover:text-foreground')}>
            {d.color && <span className="size-2.5 rounded-full" style={{ background: d.color }} aria-hidden />}{d.name}<span className="tabular text-xs">{d.n}</span>
          </button>
        ))}
      </div>
      <div className="flex min-h-0 flex-col gap-3">
        <div className={lead || dept || site ? 'flex flex-wrap items-center gap-2 text-sm' : 'hidden'}>
          {lead ? <><span>Only <span className="font-semibold">{lead.name}</span> and their team</span><Button variant="outline" size="sm" onClick={() => onTeam(0)}>Show the whole company</Button></> : (dept || site) && <><span className="text-muted-foreground">Those with a dashed outline are not in it: they are the managers of those who are.</span><Button variant="ghost" size="sm" onClick={() => narrow('', '')}>Clear</Button></>}
        </div>
        {nodes.length === 0 ? <p className="text-sm text-muted-foreground">{site ? 'Nobody here is put on that site by name.' : 'Nobody here.'}</p> : (
          <div ref={box} data-chart-box className={icon ? cn('oc-pan min-h-80 overflow-auto rounded-lg border border-border bg-surface/40 p-4', full ? 'flex-1' : 'max-h-[75dvh]') : cn(full && 'flex-1 overflow-auto')}>
            <div style={icon ? { zoom } : undefined}>
              <OrgTree nodes={nodes} master={chart.master} team={!!lead} mode={mode} open={open} waiting={waiting} colors={colors} onPerson={onPerson} onPost={canEdit ? onPost : undefined} drag={drag}
                found={searching ? new Set(found) : undefined} at={searching ? found[turn] : undefined}
                onToggle={(key) => setOpen((was) => { const set = new Set(was); if (!set.delete(key)) set.add(key); return set })} />
            </div>
          </div>
        )}
      </div>
      {!full && <p className="text-[13px] text-muted-foreground">{chart.total_employees} people. Open one to see what they do and who approves their work{canEdit && ', or to change it'}.{drag && icon && ' Drag a person onto another to change who they report to; drag the empty space to look around.'}</p>}
      <ConfirmDialog open={!!ask} onOpenChange={(o) => !o && setAsk(null)} loading={move.isPending} confirmLabel="Change manager" onConfirm={() => { if (ask) move.mutate({ id: ask.id, boss: ask.boss ?? own }) }}
        title={ask ? `${by(ask.id)?.name} to report to ${ask.boss === null ? 'the Master' : by(ask.boss)?.name}?` : ''}
        description={ask ? `Now they report to ${by(by(ask.id)?.parent ?? null)?.name ?? 'the Master'}. What they send for approval from now on follows the new line${below(chart.people, ask.id).size ? ', and those under them move with them' : ''}.` : ''} />
    </div>
  )
}
