import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FileText, Mail, Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { Badge, Button, ConfirmDialog } from '@/components/ui'
import { poKeys, resendPo, savePo, usePurchaseOrders, type PurchaseOrder } from '@/api/purchaseOrders'
import { useSuppliers } from '@/api/ledger'
import { SupplierModal } from '@/features/ledger/SupplierModal'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatDate } from '@/lib/format'
import { formatINR } from '@/lib/utils'
import { OrderFormModal } from './OrderFormModal'
import { SendEmailDialog } from '@/components/data/SendEmailDialog'
import { PurchaseSettingsButton } from './PurchaseSettings'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { MsmeBadge } from '@/components/data/MsmeBadge'

const RECEIPT_TONE = { 'Not received': 'neutral', 'Partially received': 'warning', 'Fully received': 'success', 'Short-closed': 'info' } as const
/** What is still to come on an approved order, line by line, for the receipt badge's tooltip. */
const pendingTip = (o: PurchaseOrder) => o.line_items.filter((l) => (l.pending_qty ?? 0) > 0).map((l) => `${l.description || l.item_code}: ${l.pending_qty} ${l.uom} pending`).join(' · ')

const tone = (o: PurchaseOrder) => (o.approval_status === 'pending' ? 'warning' : o.status === 'Approved' || o.status === 'Received' ? 'success' : o.status === 'Rejected' ? 'danger' : 'neutral') as 'warning' | 'success' | 'danger' | 'neutral'

/** Purchase orders: spend agreed before it is committed. Staff raise them for approval; the owner's are agreed by approving here. */
export default function PurchaseOrdersPage() {
  const { can, user } = useSession()
  const staff = user?.type === 'employee'
  const q = usePurchaseOrders(staff)
  const [searchParams] = useSearchParams()
  const [editing, setEditing] = useState<PurchaseOrder | null>(null)
  const [creating, setCreating] = useState(false)
  const [approving, setApproving] = useState<PurchaseOrder | null>(null)
  const [emailing, setEmailing] = useState<PurchaseOrder | null>(null)
  const [supplierOf, setSupplierOf] = useState<string | null>(null)
  const suppliers = useSuppliers()
  const approve = useAction((o: PurchaseOrder) => savePo(o.id, { supplier_name: o.supplier_name, amount: o.amount, tax_amount: o.tax_amount, total: o.total, issue_date: o.issue_date, needed_by: o.needed_by, notes: o.notes, job_id: o.job_id, status: 'Approved', line_items: o.line_items.map(({ id: _id, received_qty: _r, pending_qty: _p, ...l }) => l) }, false), { invalidate: [poKeys.all, ['approvals'], ['stock']], success: (_r, o) => `${o.number} approved. Receive the goods under Store, Goods Receipt.`, onSuccess: () => setApproving(null) })
  const resend = useAction((o: PurchaseOrder) => resendPo(o.id), { invalidate: [poKeys.all], success: 'Sent for approval' })

  const rows = q.data ?? []
  const filters = useListFilters(rows, { search: (o) => [o.number, o.supplier_name, o.job_name, o.status, o.reference].join(' '), status: (o) => o.status, date: (o) => o.issue_date, initialQ: searchParams.get('q') ?? '' })
  const master = suppliers.data?.suppliers.find((s) => s.name === supplierOf) ?? null

  const columns: TableColumn<PurchaseOrder>[] = [
    { id: 'no', header: 'Order', sort: (o) => o.number, cell: (o) => <span className="font-mono text-[13px] font-semibold">{o.number}</span> },
    { id: 'sup', header: 'Supplier', sort: (o) => o.supplier_name, cell: (o) => <span className="inline-flex flex-wrap items-center gap-1.5">{o.supplier_name}<MsmeBadge msme={o.msme} /></span> },
    { id: 'job', header: 'Job', hideBelow: 'lg', cell: (o) => o.job_name || '-' },
    { id: 'date', header: 'Date', hideBelow: 'xl', sort: (o) => o.issue_date, cell: (o) => formatDate(o.issue_date) },
    { id: 'total', header: 'Total', align: 'right', sort: (o) => o.total, cell: (o) => formatINR(o.total) },
    { id: 'billed', header: 'Billed', hideBelow: 'md', align: 'right', cell: (o) => (o.billed_count ? <>{formatINR(o.billed_total)} <span className="text-xs text-muted-foreground">({o.billed_count})</span></> : '-') },
    { id: 'status', header: 'Status', cell: (o) => <div><Badge tone={tone(o)}>{o.status}</Badge>{o.receipt_status && o.status === 'Approved' && <Badge tone={RECEIPT_TONE[o.receipt_status]} className="ml-1.5" title={pendingTip(o) || undefined}>{o.receipt_status}</Badge>}{!!o.rate_flags?.length && <Badge tone="warning" className="ml-1.5" title={o.rate_flags.map((f) => `${f.description || f.item_code}: ${f.rate} is ${f.why}`).join(' · ')}>{o.rate_flags.some((f) => f.contract_rate != null && f.rate > f.contract_rate) ? 'Above contract' : 'Rate alert'}</Badge>}{o.rejection_reason && <div className="mt-1 max-w-56 text-xs text-muted-foreground">{o.rejection_reason}</div>}</div> },
    {
      id: 'act',
      header: '',
      align: 'right',
      cell: (o) => (
        <div className="flex flex-wrap justify-end gap-1.5">
          {!staff && (o.status === 'Draft' || o.status === 'Rejected') && o.approval_status !== 'pending' && can('purchase.manage|bills.view_all') && <Button size="sm" onClick={() => setApproving(o)}>Approve</Button>}
          {!staff && o.approval_status !== 'pending' && <Button size="sm" variant="outline" onClick={() => setEditing(o)}>Edit</Button>}
          {staff && (o.approval_status === 'rejected' || o.approval_status === 'none') && <Button size="sm" loading={resend.isPending && resend.variables?.id === o.id} onClick={() => resend.mutate(o)}>Send again</Button>}
          {!staff && ['Approved', 'Received', 'Partially Received', 'Closed'].includes(o.status) && can('purchase.manage') && <Button size="sm" variant="outline" onClick={() => setEmailing(o)}><Mail /> Send email</Button>}
          {!staff && <Button size="sm" variant="outline" asChild><a href={`/api/purchase-orders/${o.id}/document.pdf`} target="_blank" rel="noopener" title="The order in the ruled form it is signed on"><FileText /> PDF</a></Button>}
          {!staff && <a className="text-xs text-primary underline-offset-2 hover:underline" href={`/api/purchase-orders/${o.id}/export.xlsx`}>Excel</a>}
          {!staff && can('purchase.manage') && <button type="button" className="text-xs text-primary underline-offset-2 hover:underline" onClick={() => setSupplierOf(o.supplier_name)} title="The supplier's PAN, GSTIN, address and contact, as they print on the order">Supplier</button>}
        </div>
      ),
    },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="purchase_order" id={r.id} label={String(r.number)} noun="purchase order" /> },
  ]

  return (
    <>
      <PageHeader
        eyebrow={staff ? 'Me' : 'Store'}
        title={staff ? 'My Orders' : 'Purchase Orders'}
        description={staff ? 'Get the spend agreed before you commit it.' : 'Spend agreed before it is committed. Goods can be received against an order once it is approved.'}
        actions={<div className="flex flex-wrap gap-2">{!staff && <PurchaseSettingsButton />}{can('purchase.manage') && <Button variant="outline" onClick={() => setSupplierOf('')}><Plus /> New supplier</Button>}<Button onClick={() => setCreating(true)}><Plus /> {staff ? 'Raise an order' : 'New order'}</Button></div>}
      />
      <FilterBar filters={filters} placeholder="Search by order, supplier, job or reference..." />
      <DataTable label="Purchase orders" rows={filters.filtered} columns={columns} rowKey={(o) => o.id} loading={q.isPending} empty={filters.active ? 'Nothing matches those filters.' : 'No orders yet. Raising one gets the spend agreed before it is committed.'} />

      <OrderFormModal open={creating || !!editing} order={editing} staff={staff} onClose={() => { setCreating(false); setEditing(null) }} />
      <SupplierModal open={supplierOf !== null} supplier={master} presetName={supplierOf ?? undefined} onClose={() => setSupplierOf(null)} />
      {emailing && <SendEmailDialog open onOpenChange={(o) => !o && setEmailing(null)} title={`Email ${emailing.number} to the supplier`} draftUrl={`/api/purchase-orders/${emailing.id}/email-draft`} sendUrl={`/api/purchase-orders/${emailing.id}/send-email`} />}
      <ConfirmDialog open={!!approving} onOpenChange={(o) => !o && setApproving(null)} title={`Approve ${approving?.number ?? 'this order'}?`} description={approving ? `${approving.number} for ${formatINR(approving.total)} with ${approving.supplier_name}. Goods can then be received against it.` : undefined} confirmLabel="Approve" loading={approve.isPending} onConfirm={() => { if (approving) approve.mutate(approving) }} />
    </>
  )
}
