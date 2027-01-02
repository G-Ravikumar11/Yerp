import { useState } from 'react'
import { Printer } from 'lucide-react'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, Select, Stat, StatGrid } from '@/components/ui'
import { useConsumption, type Consumption } from '@/api/stock'
import { useBoqs } from '@/api/boq'
import { formatINR } from '@/lib/utils'
import { useCardViews } from '@/components/data/cardViews'

type Line = Consumption['lines'][number]

/** Store > Reports > Used vs budget: what the contract's budget (its BOQ, priced in Budgeting) calls for, against what the site actually drew from the stores - the Hub's
 * issues and the old store's together - so overuse and wastage show up early. The norms report compares issues with norms; this one compares them with the budget. */
export default function BudgetUsePage() {
  const boqs = useBoqs()
  const list = boqs.data?.boqs ?? []
  const [pick, setPick] = useState(0)
  const wo = pick || list[0]?.id || 0
  const q = useConsumption(wo)
  const s = q.data?.summary
  const cards = useCardViews({
    planned: { label: 'Costed in the budget', test: (l: Line) => l.planned_qty > 0 },
    drawn: { label: 'Drawn from the store', test: (l: Line) => l.issued_qty > 0 },
    over: { label: 'Over-consumed', test: (l: Line) => l.over_consumed },
    unplanned: { label: 'Never budgeted', test: (l: Line) => l.unplanned },
  })
  const columns: TableColumn<Line>[] = [
    { id: 'item', header: 'Item', cell: (l) => <div><span className="font-mono font-semibold">{l.item_code}</span><div className="text-xs text-muted-foreground">{l.item_name}</div></div> },
    { id: 'plan', header: 'Costed', align: 'right', cell: (l) => l.planned_qty },
    { id: 'drawn', header: 'Drawn', align: 'right', cell: (l) => <div>{l.issued_qty}<div className="mt-1 h-1.5 w-20 overflow-hidden rounded-full bg-muted"><div className={`h-full ${l.over_consumed ? 'bg-warning' : 'bg-primary'}`} style={{ width: `${Math.max(0, Math.min(100, l.percent_used))}%` }} /></div></div> },
    { id: 'var', header: 'Difference', align: 'right', cell: (l) => <span className={l.over_consumed ? 'font-semibold text-warning' : ''}>{l.variance_qty > 0 ? '+' : ''}{l.variance_qty}</span> },
    { id: 'val', header: 'Value', hideBelow: 'md', align: 'right', cell: (l) => formatINR(l.variance_value) },
    { id: 'st', header: '', cell: (l) => (l.unplanned ? <Badge tone="danger" dot>never budgeted</Badge> : l.over_consumed ? <Badge tone="warning" dot>over</Badge> : <Badge tone="success" dot>within</Badge>) },
  ]
  return (
    <>
      <div className="mb-6 flex flex-wrap items-center gap-3 print:hidden">
        <div className="w-full max-w-md"><Select aria-label="BOQ" value={wo || ''} disabled={boqs.isPending} placeholder={boqs.isPending ? 'Loading...' : list.length ? undefined : 'No BOQ yet'} onChange={(e) => setPick(Number(e.target.value))} options={list.map((b) => ({ value: b.id, label: `${b.number} - ${b.project}` }))} /></div>
        <Button variant="outline" className="ml-auto" onClick={() => window.print()}><Printer /> Print</Button>
      </div>
      <StatGrid>
        <Stat {...cards.card('planned')} label="Costed on" value={formatINR(s?.planned_value ?? 0)} loading={q.isPending && wo > 0} />
        <Stat {...cards.card('drawn')} label="Actually drawn" value={formatINR(s?.issued_value ?? 0)} loading={q.isPending && wo > 0} />
        <Stat {...cards.all()} label="Difference" value={formatINR(s?.variance_value ?? 0)} loading={q.isPending && wo > 0} />
        <Stat {...cards.card('over')} label="Items over-consumed" value={s?.lines_over_consumed ?? 0} tone={s?.lines_over_consumed ? 'warning' : undefined} loading={q.isPending && wo > 0} />
        <Stat {...cards.card('unplanned')} label="Never budgeted" value={s?.unplanned_items ?? 0} tone={s?.unplanned_items ? 'danger' : undefined} loading={q.isPending && wo > 0} />
      </StatGrid>
      {cards.note}
      <DataTable label="Consumption" rows={cards.of(q.data?.lines ?? [])} columns={columns} rowKey={(l) => l.item_code} loading={q.isPending && wo > 0} empty="Nothing in the BOQ's budget or drawn for its project yet." />
    </>
  )
}
