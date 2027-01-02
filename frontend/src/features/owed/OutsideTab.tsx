import { useMemo, useState } from 'react'
import { Badge, Button, ConfirmDialog, Field, Input, Modal, Select, Skeleton, Stat, StatGrid } from '@/components/ui'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { billOutside, markOutside, outsideKeys, unmarkOutside, useOutside, type Marked, type Outside } from '@/api/outside'
import { owedKeys } from '@/api/owed'
import { billKeys } from '@/api/bills'
import { plantKeys } from '@/api/plant'
import { advanceKeys } from '@/api/advances'
import { leadKeys } from '@/api/leads'
import { PayModal } from '@/features/money/PayModal'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatDate, today } from '@/lib/format'
import { compactINR, formatINR } from '@/lib/utils'

const CHANGED = [outsideKeys.all, owedKeys.all, ['money'], ['dashboard'], billKeys.all, plantKeys.all, advanceKeys.all, leadKeys.all]

/**
 * What was raised with the machines, the hires and the tenders and is not in the bank book or the ledgers yet. Costs of one
 * supplier are ticked and drawn into one draft bill; deposits and mobilisation advances are paid straight from here.
 */
export function OutsideTab({ onSite }: { onSite: (r: { project: string }) => boolean }) {
  const { can } = useSession()
  const act = can('bills.pay') || can('accounts.manage')
  const q = useOutside()
  const [kind, setKind] = useState('')
  const [find, setFind] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const [billing, setBilling] = useState(false)
  const [marking, setMarking] = useState(false)
  const [settle, setSettle] = useState<Outside | null>(null)
  const all = useMemo(() => q.data?.rows ?? [], [q.data])
  const kinds = useMemo(() => [...new Set(all.map((r) => r.kind))], [all])
  const words = find.toLowerCase().split(/\s+/).filter(Boolean)
  const rows = all.filter((r) => onSite(r) && (!kind || r.kind === kind) && words.every((w) => `${r.party} ${r.number} ${r.what} ${r.project}`.toLowerCase().includes(w)))
  // Only what is on screen is acted on: a tick left behind by a filter never goes onto a bill unseen.
  const chosen = rows.filter((r) => picked.includes(r.key))
  const toBill = chosen.length > 0 && chosen.every((r) => r.action === 'bill' && !r.blocked)
  const total = chosen.reduce((n, r) => n + r.waiting, 0)
  const toggle = (k: string) => setPicked((p) => (p.includes(k) ? p.filter((x) => x !== k) : [...p, k]))
  const mark = useAction((note: string) => markOutside(chosen.map((r) => r.key), note), { invalidate: CHANGED, onSuccess: () => { setMarking(false); setPicked([]) } })
  const unmark = useAction((id: number) => unmarkOutside(id), { invalidate: CHANGED })
  const s = q.data?.summary

  const cols: TableColumn<Outside>[] = [
    ...(act ? [{ id: 'pick', header: '', width: '2.5rem', cell: (r: Outside) => <input type="checkbox" className="size-4 accent-[var(--primary)]" aria-label={`Choose ${r.kind} ${r.number}`} checked={picked.includes(r.key)} onChange={() => toggle(r.key)} /> }] : []),
    { id: 'no', header: 'Record', cell: (r) => <div className="max-w-sm"><span className="font-mono text-[13px] font-semibold">{r.number || '-'}</span><div className="text-xs text-muted-foreground">{r.kind}</div><div className="truncate text-xs text-muted-foreground" title={r.what}>{r.what}</div></div> },
    { id: 'party', header: 'Party', cell: (r) => <div className="max-w-xs"><div className="truncate">{r.party || <span className="text-muted-foreground">Nobody named</span>}</div>{r.project && <div className="truncate text-xs text-muted-foreground">{r.project}</div>}</div> },
    { id: 'date', header: 'Date', hideBelow: 'md', sort: (r) => r.date, cell: (r) => formatDate(r.date) || '-' },
    {
      id: 'amt', header: 'To bring in', align: 'right', sort: (r) => r.waiting,
      cell: (r) => <div className="tabular whitespace-nowrap font-bold">{formatINR(r.waiting)}{r.paid_before > 0 && <div className="text-xs font-normal text-warning">{formatINR(r.paid_before)} marked paid there</div>}</div>,
    },
    {
      id: 'act', header: '', align: 'right',
      cell: (r) => (
        <div className="flex flex-col items-end gap-1">
          {r.blocked ? <Badge tone="danger">{r.blocked}</Badge> : r.note && <span className="max-w-[16rem] text-right text-xs text-muted-foreground">{r.note}</span>}
          {can('bills.pay') && r.action !== 'bill' && <Button size="sm" variant="outline" onClick={() => setSettle(r)}>{r.action === 'pay' ? 'Pay' : 'Receive'}</Button>}
        </div>
      ),
    },
  ]
  const markCols: TableColumn<Marked>[] = [
    { id: 'k', header: 'Record', cell: (m) => <div><span className="font-mono text-[13px]">{m.number || '-'}</span><div className="text-xs text-muted-foreground">{m.kind}</div></div> },
    { id: 'n', header: 'Where it is', cell: (m) => <div>{m.note}<div className="text-xs text-muted-foreground">{m.by}, {formatDate(m.at)}</div></div> },
    { id: 'a', header: 'Amount', align: 'right', cell: (m) => formatINR(m.amount) },
    { id: 'u', header: '', align: 'right', cell: (m) => act && <Button size="sm" variant="ghost" loading={unmark.isPending && unmark.variables === m.id} onClick={() => unmark.mutate(m.id)}>Put back</Button> },
  ]

  return (
    <>
      <StatGrid className="xl:grid-cols-3">
        <Stat label="Costs to bring in" value={compactINR(s?.bill)} sub="Hire, plant, fuel, repairs, formwork" loading={q.isPending} />
        <Stat label="Deposits and advances to pay" value={compactINR(s?.pay)} sub="Tender EMD, contractors' mobilisation" loading={q.isPending} />
        <Stat label="Deposits to get back" value={compactINR(s?.receive)} loading={q.isPending} />
      </StatGrid>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <div className="w-56"><Select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value)} placeholder="Every kind" options={kinds.map((k) => ({ value: k, label: k }))} /></div>
        <div className="w-64"><Input aria-label="Find" value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search party, number, machine" /></div>
        {act && rows.length > 0 && <Button size="sm" variant="ghost" onClick={() => setPicked(chosen.length === rows.length ? [] : rows.map((r) => r.key))}>{chosen.length === rows.length ? 'Choose none' : `Choose all ${rows.length}`}</Button>}
      </div>
      {chosen.length > 0 && (
        <div role="group" aria-label="Chosen" className="mb-3 flex flex-wrap items-center gap-3 rounded-lg border border-primary/30 bg-primary-soft px-3 py-2 text-sm">
          <span><strong>{chosen.length}</strong> chosen, <strong className="tabular">{formatINR(total)}</strong></span>
          <Button size="sm" disabled={!toBill} title={toBill ? undefined : 'Deposits and advances are paid with their own button; a disputed bill is settled first.'} onClick={() => setBilling(true)}>Make supplier bill</Button>
          <Button size="sm" variant="outline" onClick={() => setMarking(true)}>Already in the books</Button>
        </div>
      )}
      {q.isError ? <p role="alert" className="text-sm text-danger">Could not read the list. Try again.</p> : q.isPending ? <Skeleton className="h-48 w-full" />
        : <DataTable label="Not in Accounts yet" rows={rows} columns={cols} rowKey={(r) => r.key} empty="Everything raised is in Accounts." />}
      {!!q.data?.marked.length && (
        <div className="mt-8">
          <h2 className="mb-1 text-lg font-semibold">Marked as already in the books</h2>
          <p className="mb-3 text-sm text-muted-foreground">Somebody in accounts said these were entered by hand. Put one back if it was not.</p>
          <DataTable label="Marked as already in the books" rows={q.data.marked} columns={markCols} rowKey={(m) => m.id} />
        </div>
      )}
      {billing && <BillModal rows={chosen} onClose={() => setBilling(false)} onDone={() => { setBilling(false); setPicked([]) }} />}
      {settle && <PayModal docType={settle.source} docId={settle.id} title={`${settle.number} ${settle.kind}`} verb={settle.action === 'pay' ? 'Pay' : 'Receive'} open onOpenChange={(o) => !o && setSettle(null)} invalidate={CHANGED} />}
      <ConfirmDialog open={marking} onOpenChange={(o) => !o && setMarking(false)} title={`${chosen.length} already in the books?`}
        description="They leave this list and no bill is made. Use it only for what accounts entered by hand before, or what will never be paid."
        confirmLabel="Mark them" reason={{ label: 'Where are they? The bill or voucher number', required: true }} loading={mark.isPending} onConfirm={(note) => mark.mutate(note)} />
    </>
  )
}

/** One draft supplier bill from the chosen records: the supplier, their invoice number and its date. */
function BillModal({ rows, onClose, onDone }: { rows: Outside[]; onClose: () => void; onDone: () => void }) {
  const names = [...new Set(rows.map((r) => r.party).filter(Boolean))]
  const [vendor, setVendor] = useState(names[0] ?? '')
  const [invoice, setInvoice] = useState(rows.length === 1 ? rows[0].invoice_no : '')
  const [on, setOn] = useState(rows.reduce((d, r) => (r.date > d ? r.date : d), '') || today())
  const total = rows.reduce((n, r) => n + r.waiting, 0)
  const before = rows.reduce((n, r) => n + r.paid_before, 0)
  const save = useAction(() => billOutside({ keys: rows.map((r) => r.key), vendor_name: vendor.trim(), invoice_no: invoice.trim(), bill_date: on }), { invalidate: CHANGED, success: (r) => r.message, onSuccess: onDone })
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title="Make a supplier bill" description={`${rows.length} record${rows.length === 1 ? '' : 's'}, ${formatINR(total)}. It is saved as a draft: add the GST and accept it under Supplier Bills, then pay it.`}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Supplier" htmlFor="ob-v" className="sm:col-span-2" hint={names.length ? undefined : 'None is written on these records.'}><Input id="ob-v" value={vendor} readOnly={names.length > 0} onChange={(e) => setVendor(e.target.value)} /></Field>
        <Field label="Their invoice no." htmlFor="ob-i"><Input id="ob-i" value={invoice} onChange={(e) => setInvoice(e.target.value)} /></Field>
        <Field label="Bill date" htmlFor="ob-d"><Input id="ob-d" type="date" max={today()} value={on} onChange={(e) => setOn(e.target.value)} /></Field>
      </div>
      {before > 0 && <p className="mt-3 rounded-lg bg-warning-soft p-3 text-[13px]">{formatINR(before)} of this was marked paid on the equipment pages, and never reached the bank book. Record that payment on the bill too, with its real date.</p>}
      <p className="mt-3 text-[13px] text-muted-foreground">The project already carries this cost from the equipment pages, so the bill does not add it again.</p>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {save.error && <p role="alert" className="mr-auto text-[13px] text-danger">{save.error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!vendor.trim() || names.length > 1 || !on} onClick={() => save.mutate()}>{names.length > 1 ? 'Choose one supplier' : 'Make the draft bill'}</Button>
      </div>
    </Modal>
  )
}
