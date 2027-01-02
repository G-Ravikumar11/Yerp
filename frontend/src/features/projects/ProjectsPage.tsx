import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { Badge, Button, Stat, StatGrid } from '@/components/ui'
import { JOB_STATUS, useBoard, type BoardProject } from '@/api/projects'
import { useSession } from '@/lib/session'
import { formatINR } from '@/lib/utils'
import { ProjectFormModal } from './ProjectFormModal'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { useCardViews } from '@/components/data/cardViews'
const tone = (s: string) => (s === 'complete' ? 'success' : s === 'cancelled' ? 'danger' : s === 'on_hold' ? 'warning' : 'neutral') as 'success' | 'danger' | 'warning' | 'neutral'

/** Each site's budget, how much of it is used, and what is left. */
export default function ProjectsPage() {
  const nav = useNavigate()
  const { can } = useSession()
  const q = useBoard()
  const [editing, setEditing] = useState<BoardProject | 'new' | null>(null)
  const rows = q.data?.jobs ?? []
  const filters = useListFilters(rows, { search: (j) => [j.number, j.name, j.customer_name].join(' '), status: (j) => JOB_STATUS[j.status] ?? j.status })
  const t = q.data?.totals
  const cards = useCardViews({
    budget: { label: 'With a budget', test: (j: BoardProject) => !!j.costing.budget },
    remaining: { label: 'With a budget to spend from', test: (j: BoardProject) => !!j.costing.budget },
    used: { label: 'With budget used', test: (j: BoardProject) => j.costing.used !== 0 },
  }, filters.clear)
  const columns: TableColumn<BoardProject>[] = [
    { id: 'no', header: 'Project', sort: (j) => j.number, cell: (j) => <div><span className="font-semibold">{j.number}</span><div className="text-xs text-muted-foreground">{j.name}</div></div> },
    { id: 'cust', header: 'Customer', hideBelow: 'md', cell: (j) => j.customer_name || '-' },
    { id: 'status', header: 'Status', cell: (j) => <div className="flex items-center gap-1.5"><Badge tone={tone(j.status)} dot>{JOB_STATUS[j.status] ?? j.status}</Badge>{j.locked && <Badge tone="danger" title={j.lock_reason}>Locked</Badge>}{j.costing.over_budget && <span className="text-xs font-bold text-danger">over budget</span>}</div> },

    { id: 'budget', header: 'Budget', hideBelow: 'lg', align: 'right', sort: (j) => j.costing.budget, cell: (j) => (j.costing.budget ? formatINR(j.costing.budget) : '-') },
    { id: 'used', header: 'Used budget', hideBelow: 'md', align: 'right', sort: (j) => j.costing.used, cell: (j) => formatINR(j.costing.used) },
    { id: 'remaining', header: 'Remaining budget', align: 'right', sort: (j) => j.costing.remaining, cell: (j) => (j.costing.budget ? <span className={`font-semibold ${j.costing.over_budget ? 'text-danger' : 'text-success'}`}>{formatINR(j.costing.remaining)}</span> : '-') },
    { id: 'act', header: '', align: 'right', cell: (j) => can('workorders.manage|reports.view') && <Button size="sm" variant="ghost" onClick={(e) => { e.stopPropagation(); setEditing(j) }}>Edit</Button> },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (j) => <MasterDelete kind="project" id={j.id} label={`${j.number} ${j.name}`} noun="project" /> },
  ]
  return (
    <>
      <PageHeader eyebrow="Projects" title="Projects" description="What each site is making." actions={<Button onClick={() => setEditing('new')}><Plus /> New project</Button>} />
      <StatGrid className="lg:grid-cols-3 xl:grid-cols-3">
        <Stat {...cards.card('budget')} label="Budget" value={formatINR(t?.budget ?? 0)} loading={q.isPending} />
        <Stat {...cards.card('used')} label="Used budget" value={formatINR(t?.used ?? 0)} loading={q.isPending} />
        <Stat {...cards.card('remaining')} label="Remaining budget" value={formatINR(t?.remaining ?? 0)} tone={(t?.remaining ?? 0) >= 0 ? 'success' : 'danger'} loading={q.isPending} />
      </StatGrid>
      <FilterBar filters={filters} placeholder="Search by number, name or customer..." />
      {cards.note}
      <DataTable label="Projects" rows={cards.of(filters.filtered)} columns={columns} rowKey={(j) => j.id} onRowClick={(j) => nav(`/projects/${j.id}`)} loading={q.isPending} empty={filters.active ? 'Nothing matches those filters.' : 'No live jobs. Add one and every quote, bill and order can be filed against it.'} />
      <ProjectFormModal project={editing && editing !== 'new' ? editing : null} open={!!editing} onClose={() => setEditing(null)} />
    </>
  )
}
