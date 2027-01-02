import { useState } from 'react'
import { Link } from 'react-router-dom'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, ConfirmDialog, Stat, StatGrid } from '@/components/ui'
import { useGuarantees, type Guarantee } from '@/api/registers'
import { formatDate } from '@/lib/format'
import { returnGuarantee } from '@/api/orders'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { compactINR, formatINR } from '@/lib/utils'
import { useCardViews } from '@/components/data/cardViews'

const STATE: Record<string, 'success' | 'warning' | 'danger' | 'neutral'> = { 'in force': 'success', 'lapses within 30 days': 'warning', 'expires before defects period ends': 'warning', lapsed: 'danger', 'no expiry recorded': 'neutral' }
const order = (id: number, no: string) => <Link className="font-mono text-[13px] text-primary underline-offset-2 hover:underline" to={`/subcontractors/work-orders/${id}`}>{no}</Link>

/** Bank guarantees held against live orders, and when they lapse. */
export function GuaranteesTab() {
  const q = useGuarantees()
  const s = q.data?.summary
  const { can } = useSession()
  const cards = useCardViews({
    held: { label: 'Guarantees held', test: (g: Guarantee) => g.state !== 'lapsed' },
    soon: { label: 'Lapsing within 30 days', test: (g: Guarantee) => g.state === 'lapses within 30 days' },
    lapsed: { label: 'Lapsed', test: (g: Guarantee) => g.state === 'lapsed' },
    noexpiry: { label: 'No expiry recorded', test: (g: Guarantee) => g.days_left === null },
  })
  const [returning, setReturning] = useState<Guarantee | null>(null)
  const back = useAction((a: { g: Guarantee; comments: string }) => returnGuarantee(a.g.order_id, a.comments), { invalidate: [['registers'], ['orders']], onSuccess: () => setReturning(null) })
  const columns: TableColumn<Guarantee>[] = [
    { id: 'c', header: 'Contractor', cell: (r) => r.contractor },
    { id: 'n', header: 'Guarantee', hideBelow: 'md', cell: (r) => (r.number || r.bank ? <div>{r.number || '-'}<div className="text-xs text-muted-foreground">{r.bank}</div></div> : '-') },
    { id: 'o', header: 'Order', cell: (r) => order(r.order_id, r.order) },
    { id: 'a', header: 'Amount', align: 'right', cell: (r) => formatINR(r.amount) },
    { id: 'v', header: 'Valid until', hideBelow: 'md', cell: (r) => formatDate(r.valid_until) || '-' },
    { id: 'd', header: 'Days left', hideBelow: 'md', align: 'right', cell: (r) => (r.days_left === null ? '-' : r.days_left) },
    { id: 'w', header: 'Work ends', hideBelow: 'lg', cell: (r) => <div>{`${formatDate(r.completion_date) || '-'}${r.defect_liability_months ? ` + ${r.defect_liability_months} mo DLP` : ''}`}{r.short_of_defects_period && <div className="text-[11px] text-danger">expires before defects period ends ({formatDate(r.defects_period_ends ?? '')})</div>}</div> },
    { id: 's', header: 'State', cell: (r) => <Badge tone={STATE[r.state] ?? 'neutral'}>{r.state}</Badge> },
    // Handed back to the contractor: it stops being watched.
    { id: 'act', header: '', align: 'right', cell: (r) => (can('subcontracts.approve') ? <Button size="sm" variant="outline" onClick={() => setReturning(r)}>Returned</Button> : null) },
  ]
  return (
    <>
      <StatGrid className="xl:grid-cols-4">
        <Stat {...cards.card('held')} label="Guarantees held" value={compactINR(s?.held)} loading={q.isPending} />
        <Stat {...cards.card('soon')} label="Lapsing within 30 days" value={s?.lapsing_soon ?? 0} tone={s?.lapsing_soon ? 'warning' : undefined} loading={q.isPending} />
        <Stat {...cards.card('lapsed')} label="Lapsed" value={s?.lapsed ?? 0} tone={s?.lapsed ? 'danger' : undefined} loading={q.isPending} />
        <Stat {...cards.card('noexpiry')} label="No expiry recorded" value={s?.no_expiry ?? 0} loading={q.isPending} />
      </StatGrid>
      {cards.note}
      <DataTable label="Bank guarantees" rows={cards.of(q.data?.guarantees ?? [])} columns={columns} rowKey={(r) => r.order_id} loading={q.isPending} empty="No bank guarantees on any live order." />
      <ConfirmDialog
        open={!!returning}
        onOpenChange={(o) => !o && setReturning(null)}
        title={`Guarantee on ${returning?.order ?? 'this order'} returned?`}
        description="Handed back to the contractor, it stops being watched for expiry."
        confirmLabel="Mark as returned"
        reason={{ label: returning && returning.order_status !== 'CLOSED' ? 'The order is still open - why is it going back now?' : 'Note (optional)', required: !!returning && returning.order_status !== 'CLOSED' }}
        loading={back.isPending}
        onConfirm={(comments) => {
          if (returning) back.mutate({ g: returning, comments })
        }}
      />
    </>
  )
}

// Unused: Advances has its own page (Accounts > Advances, features/money/AdvancesPage.tsx) since 2026-11-04.
// /** Advances given to contractors, and how much has come back through their bills. */
// export function AdvancesTab() {
//   const q = useAdvances()
//   const s = q.data?.summary
//   const columns: TableColumn<Advance>[] = [
//     { id: 'c', header: 'Contractor', cell: (r) => r.contractor },
//     { id: 'o', header: 'Order', cell: (r) => <div>{order(r.order_id, r.order)}{r.order_status === 'CLOSED' && <div className="text-[11px] text-muted-foreground">closed</div>}</div> },
//     { id: 'a', header: 'Advance', align: 'right', cell: (r) => formatINR(r.advance) },
//     { id: 'p', header: 'Recovery', hideBelow: 'md', align: 'right', cell: (r) => `${r.recovery_percent}%` },
//     { id: 'r', header: 'Recovered', align: 'right', cell: (r) => <div className="flex flex-col items-end">{formatINR(r.recovered)}<div className="mt-1 h-1.5 w-24 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuenow={Math.round(r.percent_recovered)} aria-valuemin={0} aria-valuemax={100}><div className="h-full rounded-full bg-primary" style={{ width: `${Math.max(0, Math.min(100, r.percent_recovered))}%` }} /></div></div> },
//     { id: 'out', header: 'Still out', align: 'right', cell: (r) => <span className="font-semibold">{formatINR(r.outstanding)}</span> },
//     { id: 's', header: 'Security', cell: (r) => { const sec = r.security ?? (r.secured_by_bg ? 'secured' : 'unsecured'); return <Badge tone={sec === 'secured' || sec === 'nothing out' ? 'success' : sec === 'partly secured' ? 'warning' : 'danger'}>{sec === 'secured' ? 'BG held' : sec}</Badge> } },
//   ]
//   return (
//     <>
//       <StatGrid className="xl:grid-cols-4">
//         <Stat label="Advances given" value={compactINR(s?.given)} loading={q.isPending} />
//         <Stat label="Recovered so far" value={compactINR(s?.recovered)} loading={q.isPending} />
//         <Stat label="Still out" value={compactINR(s?.outstanding)} loading={q.isPending} />
//         <Stat label="Out with no guarantee" value={compactINR(s?.unsecured)} tone={s?.unsecured ? 'warning' : undefined} loading={q.isPending} />
//       </StatGrid>
//       <DataTable label="Advances" rows={q.data?.advances ?? []} columns={columns} rowKey={(r) => r.order_id} loading={q.isPending} empty="No advances on any live order." />
//     </>
//   )
// }
