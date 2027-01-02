import { useMemo, useState } from 'react'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { ArrowLeftRight, Download, FileText, Landmark, MinusCircle, PlusCircle } from 'lucide-react'
import { Button, ConfirmDialog, Stat, StatGrid } from '@/components/ui'
import { projectLabel, useProjects } from '@/api/projects'
import { entryAgainst, ledgerKeys, PARTY_LABEL, useEntries, voidEntry, voucherUrl, type Entry } from '@/api/ledger'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatDate } from '@/lib/format'
import { cn, compactINR, formatINR } from '@/lib/utils'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { ExpenseModal, TransferModal } from './VoucherModals'
import { TaxPaymentModal } from './TaxPaymentModal'
import { useCardViews } from '@/components/data/cardViews'
/** Every receipt, payment, expense and transfer, newest first, each with its voucher. A wrong one is voided - kept, struck
    through, and the bill goes back to owing. */
export function EntriesTab({ job = 0 }: { job?: number }) {
  const { can } = useSession()
  const q = useEntries()
  const [voiding, setVoiding] = useState<Entry | null>(null)
  const [voucher, setVoucher] = useState<'expense' | 'income' | null>(null)
  const [paidTax, setPaidTax] = useState(false)
  const [transferring, setTransferring] = useState(false)
  const act = useAction((a: { e: Entry; reason: string }) => voidEntry(a.e.id, a.reason), { invalidate: [ledgerKeys.all, ['owed']], onSuccess: () => setVoiding(null) })
  // One project's: only the entries charged to it.
  const all = useMemo(() => q.data?.entries ?? [], [q.data])
  const rows = useMemo(() => (job ? all.filter((e) => e.job_id === job) : all), [all, job])
  const projects = useProjects()
  const jobName = useMemo(() => Object.fromEntries((projects.data ?? []).map((p) => [p.id, projectLabel(p)])), [projects.data])
  const filters = useListFilters(rows, {
    search: (e) => [e.number, e.party_name, e.doc_number, e.head, e.mode, e.reference, e.account, e.note].join(' '), date: (e) => e.paid_on,
    // Site-wise: what came in and went out for one project.
    facets: { project: { label: 'Project', get: (e) => (e.job_id ? jobName[e.job_id] ?? '' : 'Head office') } },
  })
  const live = rows.filter((e) => !e.voided && e.doc_type !== 'contra')
  const s = job
    ? { received: live.filter((e) => e.direction === 'IN').reduce((n, e) => n + e.amount, 0), paid: live.filter((e) => e.direction === 'OUT').reduce((n, e) => n + e.amount, 0),
        expenses: live.filter((e) => e.doc_type === 'expense').reduce((n, e) => n + e.amount, 0), transferred: 0, entries: live.length }
    : q.data?.summary
  // Voided entries are in no figure, so they are in no card's list either.
  const cards = useCardViews({
    received: { label: 'Received', test: (e: Entry) => !e.voided && e.doc_type !== 'contra' && e.direction === 'IN' },
    paid: { label: 'Paid out', test: (e: Entry) => !e.voided && e.doc_type !== 'contra' && e.direction === 'OUT' },
    net: { label: 'Received and paid', test: (e: Entry) => !e.voided && e.doc_type !== 'contra' },
    moved: { label: 'Moved between accounts', test: (e: Entry) => !e.voided && e.doc_type === 'contra' },
    entries: { label: 'Entries not voided', test: (e: Entry) => !e.voided && (!job || e.doc_type !== 'contra') },
  }, filters.clear)
  const strike = (e: Entry) => cn(e.voided && 'line-through opacity-55')

  const columns: TableColumn<Entry>[] = [
    { id: 'date', header: 'Date', sort: (e) => e.paid_on, cell: (e) => <span className={strike(e)}>{formatDate(e.paid_on)}</span> },
    { id: 'no', header: 'No.', cell: (e) => <span className={cn('font-mono text-[13px]', strike(e))}>{e.number}</span> },
    { id: 'party', header: 'Party', cell: (e) => <div className={strike(e)}>{e.party_name}<div className="text-xs text-muted-foreground">{e.doc_type === 'contra' ? (e.direction === 'IN' ? 'From our account' : 'To our account') : e.doc_type === 'expense' ? 'Expense' : e.doc_type === 'income' ? 'Other receipt' : e.doc_type === 'payroll_month' ? 'Payroll' : PARTY_LABEL[e.party_type] ?? ''}</div></div> },
    { id: 'against', header: 'Against', hideBelow: 'md', cell: (e) => <div>{entryAgainst(e)}{e.note && (e.head || e.doc_type === 'contra') && <div className="max-w-56 truncate text-xs text-muted-foreground" title={e.note}>{e.note}</div>}</div> },
    { id: 'mode', header: 'Mode', hideBelow: 'lg', cell: (e) => <div className="text-[13px]">{e.mode}{e.reference && <div className="text-xs text-muted-foreground">{e.reference}</div>}{e.account && <div className="text-xs text-muted-foreground">{e.account}</div>}{e.payee_account && <div className="text-xs text-muted-foreground" title="The payee's bank">to {e.payee_bank || 'bank'} - {e.payee_account}{e.payee_ifsc ? ` - ${e.payee_ifsc}` : ''}</div>}</div> },
    { id: 'in', header: 'In', align: 'right', cell: (e) => (e.direction === 'IN' ? <span className={strike(e)}>{formatINR(e.amount)}</span> : '') },
    { id: 'out', header: 'Out', align: 'right', cell: (e) => (e.direction === 'OUT' ? <span className={strike(e)}>{formatINR(e.amount)}</span> : '') },
    { id: 'voucher', header: '', align: 'right', width: '3rem', cell: (e) => <Button size="icon-sm" variant="ghost" asChild><a href={voucherUrl(e.id)} target="_blank" rel="noreferrer" aria-label={`Voucher ${e.number}`} title="Print the voucher"><FileText /></a></Button> },
    { id: 'act', header: '', align: 'right', cell: (e) => (e.voided ? <span className="text-xs text-muted-foreground" title={e.void_reason}>void</span> : can('bills.pay') ? <Button size="sm" variant="outline" onClick={() => setVoiding(e)}>Void</Button> : null) },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="payment" id={r.id} label={String(r.number)} noun="payment" /> },
  ]

  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        {can('bills.pay') && (
          <>
            <Button size="sm" onClick={() => setVoucher('expense')}><MinusCircle /> Expense voucher</Button>
            <Button size="sm" variant="outline" onClick={() => setVoucher('income')}><PlusCircle /> Other receipt</Button>
            <Button size="sm" variant="outline" onClick={() => setPaidTax(true)}><Landmark /> Tax payment</Button>
            <Button size="sm" variant="outline" onClick={() => setTransferring(true)}><ArrowLeftRight /> Bank / cash transfer</Button>
          </>
        )}
        <Button size="sm" variant="outline" className="sm:ml-auto" asChild><a href={`/api/money/entries.xlsx${job ? `?job_id=${job}` : ''}`} target="_blank" rel="noreferrer"><Download /> Download (Excel)</a></Button>
      </div>
      <StatGrid className="xl:grid-cols-5">
        <Stat {...cards.card('received')} label="Received" value={compactINR(s?.received)} loading={q.isPending} />
        <Stat {...cards.card('paid')} label="Paid out" value={compactINR(s?.paid)} sub={s?.expenses ? `${compactINR(s.expenses)} of it expenses` : undefined} loading={q.isPending} />
        <Stat {...cards.card('net')} label="Net" value={compactINR((s?.received ?? 0) - (s?.paid ?? 0))} loading={q.isPending} />
        <Stat {...cards.card('moved')} label="Moved between accounts" value={compactINR(s?.transferred)} loading={q.isPending} />
        <Stat {...cards.card('entries')} label="Entries" value={s?.entries ?? 0} loading={q.isPending} />
      </StatGrid>
      <FilterBar filters={filters} placeholder="Search by number, party, bill or reference..." />
      {cards.note}
      <DataTable label="Receipts and payments" rows={cards.of(filters.filtered)} columns={columns} rowKey={(e) => e.id} loading={q.isPending} empty={filters.active ? 'Nothing matches those filters.' : 'Nothing received or paid yet. Record it from a bill, or on account from the Parties tab.'} />
      {paidTax && <TaxPaymentModal onClose={() => setPaidTax(false)} />}
      <ExpenseModal kind={voucher} onClose={() => setVoucher(null)} />
      <TransferModal open={transferring} onClose={() => setTransferring(false)} />
      <ConfirmDialog open={!!voiding} onOpenChange={(o) => !o && setVoiding(null)} title={`Void ${voiding?.number ?? ''}?`} description={voiding?.doc_type === 'contra' ? 'It is kept, struck through, and taken out of both accounts.' : voiding?.doc_type === 'payroll_month' ? 'It is kept, struck through, and the payroll month goes back to Approved, to be marked paid again.' : 'It is kept, struck through, and the bill goes back to owing.'} confirmLabel="Void it" tone="danger" reason={{ label: 'Why is this being voided?', required: true }} loading={act.isPending} onConfirm={(reason) => { if (voiding) act.mutate({ e: voiding, reason }) }} />
    </>
  )
}
