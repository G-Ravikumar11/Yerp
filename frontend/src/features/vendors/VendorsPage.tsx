import { useRef, useState } from 'react'
import { Download, FileUp, Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { Badge, Button, ConfirmDialog } from '@/components/ui'
import { decideVendor, importVendors, useVendors, vendorKeys, type Registration, type Vendor } from '@/api/vendors'
import { useAction } from '@/lib/mutate'
import { useOpenOnArrival } from '@/lib/hooks'
import { useSession } from '@/lib/session'
import { DeleteOrderDialog } from '@/features/deleteorder/DeleteOrderDialog'
import { BulkBar, BulkDeleteDialog } from '@/components/data/BulkDelete'
import { DeleteButton } from '@/features/deleteorder/DeleteButton'
import { toast } from '@/stores/toast'
import { VendorFormModal } from './VendorFormModal'
import { useCardViews } from '@/components/data/cardViews'

const REG: Record<Registration, { word: string; tone: 'success' | 'warning' | 'danger' }> = {
  APPROVED: { word: 'Registered', tone: 'success' },
  PENDING: { word: 'Awaiting approval', tone: 'warning' },
  REJECTED: { word: 'Sent back', tone: 'danger' },
}

export default function VendorsPage() {
  const { can, masterOr } = useSession()
  const canDelete = masterOr('records.delete')  // the Master, or whoever the Master gave "Delete records"
  const [deleting, setDeleting] = useState<Vendor | null>(null)
  const [picked, setPicked] = useState<Set<string | number>>(new Set())
  const [clearing, setClearing] = useState(false)
  const vendors = useVendors('', '')
  // Search, registration status and date: the same filters as the Work Orders list.
  const filters = useListFilters(vendors.data?.contractors, {
    search: (v) => [v.company_name, v.vendor_code, v.nature_of_work, v.registered_project, v.pan, v.gst_number, v.city, v.state, v.contact_person, v.phone_number, v.bank_name].join(' '),
    status: (v) => REG[v.registration_status]?.word ?? v.registration_status,
    date: (v) => v.joining_date || v.created_at || '',
    facets: { project: { label: 'Projects', get: (v) => v.registered_project }, work: { label: 'Work', get: (v) => v.nature_of_work }, city: { label: 'Cities', get: (v) => v.city } },
  })
  // Opened from the HO portal's card: the registered ones it counted.
  const cards = useCardViews({ approved: { label: 'Registered', test: (v: Vendor) => (v.registration_status || 'APPROVED') === 'APPROVED' } }, filters.clear)
  const shown = cards.of(filters.filtered)
  const [editing, setEditing] = useState<Vendor | null>(null)
  const [creating, setCreating] = useState(false)
  const [sendBack, setSendBack] = useState<Vendor | null>(null)
  const file = useRef<HTMLInputElement>(null)
  // Vendor codes are opened at head office, by HO QS (and the Master) - nobody else.
  const opens = can('vendors.create')
  // "Register subcontractors": registers one and gives its vendor code; the import of a workbook stays HO QS's.
  const registers = opens || can('contractors.register')
  useOpenOnArrival(() => setCreating(true), registers)

  const decide = useAction((a: { v: Vendor; decision: 'approve' | 'reject'; comments?: string }) => decideVendor(a.v.id, a.decision, a.comments), {
    invalidate: [vendorKeys.all, ['approvals'], ['orders']],
    onSuccess: () => setSendBack(null),
  })
  const bring = useAction((f: File) => importVendors(f), {
    invalidate: [vendorKeys.all],
    onSuccess: (r) => {
      const notes = [...(r.skipped ?? []), ...(r.warnings ?? [])]
      if (notes.length) toast.info(notes.slice(0, 3).join(' '))
    },
  })

  const columns: TableColumn<Vendor>[] = [
    { id: 'code', header: 'Vendor code', width: '7rem', sort: (v) => v.vendor_code, cell: (v) => <span className="font-mono text-[13px] font-semibold">{v.vendor_code || '-'}</span> },
    {
      id: 'name',
      header: 'Sub contractor',
      sort: (v) => v.company_name,
      cell: (v) => (
        <div className="max-w-xs">
          <div className="truncate font-medium">{v.company_name}</div>
          <div className="truncate text-xs text-muted-foreground">{[v.nature_of_work, [v.city, v.state].filter(Boolean).join(', ')].filter(Boolean).join(' · ')}</div>
        </div>
      ),
    },
    { id: 'project', header: 'Project', hideBelow: 'lg', cell: (v) => <span className="text-[13px]">{v.registered_project}</span> },
    {
      id: 'tax',
      header: 'PAN / GST',
      hideBelow: 'md',
      cell: (v) => (
        <div className="font-mono text-xs">
          <div>{v.pan || <span className="text-subtle">no PAN</span>}</div>
          {v.gst_number && <div className="text-muted-foreground">{v.gst_number}</div>}
        </div>
      ),
    },
    {
      id: 'bank',
      header: 'Bank',
      hideBelow: 'xl',
      cell: (v) => (
        <div className="text-[13px]">
          {v.bank_name}
          {v.bank_account && (
            <div className="font-mono text-xs text-muted-foreground">
              {v.bank_account} · {v.bank_ifsc}
            </div>
          )}
        </div>
      ),
    },
    {
      id: 'status',
      header: 'Registration',
      sort: (v) => v.registration_status,
      cell: (v) => (
        <div>
          <Badge tone={REG[v.registration_status]?.tone ?? 'neutral'} dot>
            {REG[v.registration_status]?.word ?? v.registration_status}
          </Badge>
          {(!v.pan || !v.bank_account || !v.bank_ifsc) && <div className="mt-1 text-xs text-warning">No {[!v.pan && 'PAN', (!v.bank_account || !v.bank_ifsc) && 'bank'].filter(Boolean).join(' or ')} on file</div>}
          {v.registration_status === 'REJECTED' && v.rejection_reason && <div className="mt-1 max-w-48 text-xs text-muted-foreground">{v.rejection_reason}</div>}
          {v.registration_status === 'PENDING' && v.registered_by_name && <div className="mt-1 text-xs text-muted-foreground">by {v.registered_by_name}</div>}
          {v.registration_status === 'PENDING' && v.waiting_on && <div className="mt-1 text-xs text-muted-foreground">with {v.waiting_on}</div>}
        </div>
      ),
    },
    {
      id: 'act',
      header: '',
      align: 'right',
      cell: (v) => (
        <div className="flex flex-wrap justify-end gap-1.5" onClick={(e) => e.stopPropagation()}>
          {v.registration_status === 'PENDING' && v.my_turn && can('subcontracts.approve') && (
            <>
              <Button size="sm" loading={decide.isPending && decide.variables?.v.id === v.id} onClick={() => decide.mutate({ v, decision: 'approve' })}>
                Approve
              </Button>
              <Button size="sm" variant="outline" onClick={() => setSendBack(v)}>
                Send back
              </Button>
            </>
          )}
          <Button size="sm" variant="outline" onClick={() => setEditing(v)}>
            Form
          </Button>
          <Button size="sm" variant="outline" asChild>
            <a href={`/api/wo/contractors/${v.id}/registration.pdf`} target="_blank" rel="noopener">
              PDF
            </a>
          </Button>
          <Button size="sm" variant="outline" asChild>
            <a href={`/api/wo/contractors/${v.id}/registration.xlsx`}>Excel</a>
          </Button>
          {canDelete && <DeleteButton label={v.company_name} onClick={() => setDeleting(v)} />}
        </div>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        eyebrow="Subcontractors"
        title="Sub Contract Registration"
        description={`Every contractor with its vendor code and its Sub Contractor Registration Form. No order is issued to a contractor whose form is not signed off.${registers ? '' : ' Vendor codes are opened by HO QS.'}`}
        actions={
          <>
            <Button variant="outline" asChild>
              <a href="/api/wo/contractors.xlsx">
                <Download /> Excel
              </a>
            </Button>
            {registers && (
              <>
                {opens && (
                  <>
                    <input ref={file} type="file" hidden accept=".xlsx" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) bring.mutate(f) }} />
                    <Button variant="outline" loading={bring.isPending} onClick={() => file.current?.click()}>
                      <FileUp /> Import forms
                    </Button>
                  </>
                )}
                <Button onClick={() => setCreating(true)}>
                  <Plus /> Register a sub contractor
                </Button>
              </>
            )}
          </>
        }
      />

      <FilterBar filters={filters} placeholder="Search by name, vendor code, work, GSTIN..." />

      {cards.note}
      {canDelete && <BulkBar count={picked.size} noun="vendor" shown={shown.length} onClear={() => setPicked(new Set())} onDelete={() => setClearing(true)} />}
      <DataTable
        label="Sub contractors"
        selection={canDelete ? { selected: picked, onChange: setPicked } : undefined}
        rows={shown}
        columns={columns}
        rowKey={(v) => v.id}
        loading={vendors.isPending}
        empty={filters.active ? 'Nobody matches those filters.' : registers ? 'No sub contractors yet. Register one, or import the registration forms workbook.' : 'No sub contractors yet. HO QS opens their vendor codes.'}
      />

      <VendorFormModal vendor={null} open={creating} onOpenChange={setCreating} />
      <BulkDeleteDialog open={clearing} onOpenChange={setClearing} kind="vendor" noun="vendor" ids={[...picked].map(Number)} onFinished={() => setPicked(new Set())} detail="Each vendor goes with every work order, bill, measurement, payment and portal login of theirs. This cannot be undone." />
      <DeleteOrderDialog open={!!deleting} onOpenChange={(o) => !o && setDeleting(null)} kind="vendor" id={deleting?.id ?? 0} number={deleting?.company_name ?? ''} onDeleted={() => setDeleting(null)} />
      <VendorFormModal vendor={editing} open={!!editing} onOpenChange={(o) => !o && setEditing(null)} />
      <ConfirmDialog
        open={!!sendBack}
        onOpenChange={(o) => !o && setSendBack(null)}
        title={`Send ${sendBack?.company_name ?? 'it'} back?`}
        description="The form returns to whoever registered it."
        confirmLabel="Send back"
        reason={{ label: 'What is wrong with the form?', required: true }}
        loading={decide.isPending}
        onConfirm={(comments) => {
          if (sendBack) decide.mutate({ v: sendBack, decision: 'reject', comments })
        }}
      />
    </>
  )
}
