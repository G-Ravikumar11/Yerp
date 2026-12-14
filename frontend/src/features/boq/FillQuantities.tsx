import { useRef, useState } from 'react'
import { FileUp } from 'lucide-react'
import { Badge, Button, Modal } from '@/components/ui'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { boqKeys, fillQuantities, type FillPlan, type QuantityFill } from '@/api/boq'
import { ApiError } from '@/lib/api'
import { useAction } from '@/lib/mutate'
import { formatQty } from '@/lib/format'
import { formatINR, formatRate } from '@/lib/utils'
import { useSession } from '@/lib/session'

/**
 * Lines that lost their quantity get it back from a sheet that has it: an earlier Excel download of this BOQ, or the client's own
 * sheet. Shown first, filled only on a second press; only lines with no quantity now, plainly the same line on the sheet (same code
 * and unit, or same words, unit and rate), and at the same rate. Nothing else on the BOQ changes.
 */
export function FillQuantities({ boqId, onClose }: { boqId: number; onClose: () => void }) {
  const file = useRef<HTMLInputElement>(null)
  const [chosen, setChosen] = useState<File | null>(null)
  const [plan, setPlan] = useState<FillPlan | null>(null)
  const look = useAction((f: File) => fillQuantities(boqId, f, false), { success: false, onSuccess: (r) => setPlan(r) })
  const fill = useAction(() => fillQuantities(boqId, chosen as File, true), { invalidate: [boqKeys.all], onSuccess: onClose })
  const prices = useSession().can('boq.prices')
  const columns: TableColumn<QuantityFill>[] = ([
    { id: 'code', header: 'Item code', width: '8rem', cell: (r) => <span className="font-mono text-[13px]">{r.item_code || '-'}</span> },
    { id: 'desc', header: 'Line', cell: (r) => r.description },
    { id: 'qty', header: 'Quantity put back', align: 'right', width: '10rem', cell: (r) => `${formatQty(r.quantity)} ${r.uom}` },
    { id: 'rate', header: 'Rate', align: 'right', width: '7rem', cell: (r) => formatRate(r.rate) },
    { id: 'amt', header: 'Amount', align: 'right', width: '9rem', cell: (r) => formatINR(r.amount) },
  ] as TableColumn<QuantityFill>[]).filter((c) => prices || (c.id !== 'rate' && c.id !== 'amt'))
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="xl" title="Fill missing quantities"
      description="Choose a sheet that has the quantities: an earlier Excel download of this BOQ, or the client's sheet. You see what it would fill before anything is saved."
      footer={
        <div className="flex w-full items-center justify-between gap-3">
          <span className="text-[13px] text-muted-foreground">{plan ? `${plan.empty} ${plan.empty === 1 ? 'line has' : 'lines have'} no quantity now` : ''}</span>
          <div className="flex gap-2">
            <Button variant="ghost" onClick={onClose}>Cancel</Button>
            <Button loading={fill.isPending} disabled={!plan?.fills.length} onClick={() => fill.mutate()}>
              {plan?.fills.length ? `Fill ${plan.fills.length} ${plan.fills.length === 1 ? 'line' : 'lines'}${prices ? ` (${formatINR(plan.value)})` : ''}` : 'Fill'}
            </Button>
          </div>
        </div>
      }>
      <input ref={file} type="file" hidden accept=".xlsx,.csv" aria-label="Sheet with the quantities"
        onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) { setChosen(f); setPlan(null); look.mutate(f) } }} />
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Button variant="outline" loading={look.isPending} onClick={() => file.current?.click()}><FileUp /> {chosen ? 'Choose another sheet' : 'Choose the sheet'}</Button>
        {chosen && <span className="text-[13px] text-muted-foreground">{chosen.name}</span>}
      </div>
      {look.error instanceof ApiError && <p role="alert" className="mb-3 text-sm text-danger">{look.error.message}</p>}
      {plan && (plan.fills.length ? (
        <DataTable label="Quantities to put back" rows={plan.fills} columns={columns} rowKey={(r) => r.key} />
      ) : (
        <p role="status" className="rounded-lg bg-muted/50 px-3 py-2 text-sm">Nothing to fill: no line with no quantity is plainly on that sheet with a quantity.</p>
      ))}
      {plan && plan.unsure.length > 0 && (
        <div className="mt-3 rounded-lg border border-warning/40 bg-warning-soft px-3 py-2 text-[13px]">
          <p className="mb-1 font-medium"><Badge tone="warning">{plan.unsure.length}</Badge> left alone - check these by hand:</p>
          <ul className="list-disc pl-5">{plan.unsure.slice(0, 20).map((u, i) => <li key={i}>{u.item_code ? `${u.item_code} ` : ''}{u.description}: {u.why}</li>)}</ul>
        </div>
      )}
    </Modal>
  )
}
