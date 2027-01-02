import { useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Download, Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { Button, Stat, StatGrid, StatusBadge } from '@/components/ui'
import { useOrders, type Order } from '@/api/orders'
import { useOpenOnArrival } from '@/lib/hooks'
import { useSession } from '@/lib/session'
import { compactINR, formatINR } from '@/lib/utils'
import { formatDate } from '@/lib/format'
import { DeleteOrderDialog } from '@/features/deleteorder/DeleteOrderDialog'
import { DeleteButton } from '@/features/deleteorder/DeleteButton'
import { BulkBar, BulkDeleteDialog } from '@/components/data/BulkDelete'
import { ProjectPicker } from '@/components/data/ProjectPicker'
import { NewOrderModal } from './NewOrderModal'
import { useCardViews } from '@/components/data/cardViews'

export default function OrdersPage() {
  const nav = useNavigate()
  const { can, masterOr } = useSession()
  const canDelete = masterOr('records.delete')  // the Master, or whoever the Master gave "Delete records"
  // The project chosen at the top: its orders and its figures alone; none chosen, every project.
  const [params, setParams] = useSearchParams()
  const jobId = Number(params.get('project')) || 0
  const orders = useOrders(jobId)
  const [creating, setCreating] = useState(false)
  // Work orders are opened at head office, by HO QS (and the Master).
  const opens = can('workorders.create')
  useOpenOnArrival(() => setCreating(true), opens)
  const [deleting, setDeleting] = useState<Order | null>(null)
  const [picked, setPicked] = useState<Set<string | number>>(new Set())
  const [clearing, setClearing] = useState(false)

  const filters = useListFilters(orders.data?.orders, {
    search: (o) => [o.wo_number, o.contractor, o.vendor_code, o.project, o.subject, o.work_type, o.department, o.status, o.net_order_value].join(' '),
    status: (o) => o.status,
    date: (o) => o.created_at,
    facets: { contractor: { label: 'Contractors', get: (o) => o.contractor }, trade: { label: 'Departments', get: (o) => o.department } },
  })

  const s = orders.data?.summary
  const cards = useCardViews({
    live: { label: 'Not cancelled or replaced', test: (o: Order) => !['CANCELLED', 'AMENDED'].includes(o.status) },
    awaiting: { label: 'Awaiting approval', test: (o: Order) => o.status === 'PROVISIONAL' },
    approved: { label: 'Approved', test: (o: Order) => o.status === 'APPROVED' || o.status === 'EXECUTED' },
    draft: { label: 'In draft', test: (o: Order) => o.status === 'DRAFT' },
  }, filters.clear)
  const shown = cards.of(filters.filtered)
  const columns: TableColumn<Order>[] = [
    {
      id: 'no',
      header: 'Order',
      sort: (o) => o.wo_number,
      cell: (o) => (
        <div>
          <div className="font-mono text-[13px] font-medium">{o.wo_number}</div>
          {o.amendment_no > 0 && <div className="text-xs text-muted-foreground">revision {o.amendment_no}</div>}
        </div>
      ),
    },
    {
      id: 'who',
      header: 'Sub contractor',
      sort: (o) => o.contractor,
      cell: (o) => (
        <div className="max-w-xs">
          <div className="truncate font-medium">
            {o.contractor || <span className="text-subtle">Not chosen</span>}
            {o.vendor_code && <span className="ml-2 font-mono text-xs font-normal text-muted-foreground">{o.vendor_code}</span>}
          </div>
          <div className="truncate text-xs text-muted-foreground">{o.project}</div>
        </div>
      ),
    },
    { id: 'subject', header: 'Work', cell: (o) => <span className="line-clamp-2 max-w-sm text-muted-foreground">{o.subject || '-'}</span>, hideBelow: 'lg' },
    { id: 'dept', header: 'Department', sort: (o) => o.department, cell: (o) => o.department || '-', hideBelow: 'md' },
    { id: 'items', header: 'Lines', align: 'right', sort: (o) => o.item_count, cell: (o) => o.item_count, hideBelow: 'md' },
    { id: 'value', header: 'Net value', align: 'right', sort: (o) => o.net_order_value, cell: (o) => formatINR(o.net_order_value) },
    { id: 'start', header: 'Starts', sort: (o) => o.commencement_date, cell: (o) => formatDate(o.commencement_date) || '-', hideBelow: 'xl' },
    { id: 'status', header: 'Status', sort: (o) => o.status, cell: (o) => <StatusBadge status={o.status} /> },
    { id: 'del', header: '', align: 'right', width: '3.5rem', cell: (o) => (canDelete ? <DeleteButton label={o.wo_number} onClick={() => setDeleting(o)} /> : null) },
  ]

  return (
    <>
      <PageHeader
        eyebrow="Subcontractors"
        title="Work Orders"
        description="What each contractor has been asked to build, at what rate, and who has signed for it."
        actions={
          <>
            <Button variant="outline" asChild>
              <a href={`/api/wo/orders.xlsx${jobId ? `?job_id=${jobId}` : ''}`}>
                <Download /> Excel
              </a>
            </Button>
            {opens && (
              <Button onClick={() => setCreating(true)}>
                <Plus /> New work order
              </Button>
            )}
          </>
        }
      />

      <div className="mb-6 max-w-md">
        <span className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">Project</span>
        <ProjectPicker id="wo-project" value={jobId} onChange={(j) => { setPicked(new Set()); setParams(j ? { project: String(j) } : {}) }} allowAll className="w-full" />
      </div>

      <StatGrid>
        <Stat {...cards.all()} label="Orders" value={s?.total ?? 0} loading={orders.isPending} />
        <Stat {...cards.card('awaiting')} label="Awaiting approval" value={s?.awaiting ?? 0} tone={s?.awaiting ? 'warning' : undefined} loading={orders.isPending} />
        <Stat {...cards.card('approved')} label="Approved" value={(s?.approved ?? 0) + (s?.executed ?? 0)} loading={orders.isPending} />
        <Stat {...cards.card('draft')} label="In draft" value={s?.draft ?? 0} loading={orders.isPending} />
        <Stat {...cards.card('live')} label="Committed value" value={compactINR(s?.value)} loading={orders.isPending} />
      </StatGrid>

      <FilterBar filters={filters} placeholder="Search by number, contractor, project, work..." />

      {cards.note}
      {canDelete && <BulkBar count={picked.size} noun="work order" shown={shown.length} onClear={() => setPicked(new Set())} onDelete={() => setClearing(true)} />}
      <DataTable
        label="Work orders"
        selection={canDelete ? { selected: picked, onChange: setPicked } : undefined}
        rows={shown}
        columns={columns}
        rowKey={(o) => o.id}
        loading={orders.isPending}
        onRowClick={(o) => nav(`/subcontractors/work-orders/${o.id}`)}
        empty={filters.active ? 'Nothing matches those filters.' : jobId ? 'No work orders on this project yet.' : opens ? 'No work orders yet. Start one with New work order.' : 'No work orders yet. HO QS opens them.'}
      />

      <NewOrderModal open={creating} onOpenChange={setCreating} />
      <BulkDeleteDialog open={clearing} onOpenChange={setClearing} kind="subcontract" noun="work order" ids={[...picked].map(Number)} onFinished={() => setPicked(new Set())} detail="Each goes with its revisions, schedule, measurements, RA bills and payments, from every screen. This cannot be undone." />
      <DeleteOrderDialog open={!!deleting} onOpenChange={(o) => !o && setDeleting(null)} kind="subcontract" id={deleting?.id ?? 0} number={deleting?.wo_number ?? ''} onDeleted={() => setDeleting(null)} />
    </>
  )
}
