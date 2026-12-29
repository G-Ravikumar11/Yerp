import { useState } from 'react'
import { CalendarDays, SlidersHorizontal } from 'lucide-react'
import { Button } from '@/components/ui'
import type { PayExtra, PayItem, PreviewRow } from '@/api/payroll'
import { formatINR } from '@/lib/utils'
import { PersonDaysModal } from '@/features/attendance/PersonDays'
import { Extras } from './Extras'
import { SalaryEditor } from './SalaryEditor'

const HOW: Record<string, (x: PayItem) => string> = {
  percent: (x) => `${x.percent}% of the salary`, fixed: () => 'fixed amount', balance: () => 'the rest of the salary', manual: () => 'typed on the payslip', once: () => 'this month only', law: () => 'set by law',
}

function List({ title, items, total }: { title: string; items: PayItem[]; total: number }) {
  return (
    <section aria-label={title}>
      <h4 className="mb-1.5 text-[13px] font-semibold">{title}</h4>
      <dl className="grid gap-1 text-[13px]">
        {items.map((x) => (
          <div key={x.name} className="flex justify-between gap-3">
            <dt>{x.name} {HOW[x.basis] && <span className="text-[12px] text-muted-foreground">({HOW[x.basis]!(x)})</span>}</dt>
            <dd className="tabular-nums">{formatINR(x.amount)}</dd>
          </div>
        ))}
        {!items.length && <p className="text-muted-foreground">None.</p>}
        <div className="mt-1 flex justify-between gap-3 border-t border-border pt-1.5 font-semibold"><dt>Total</dt><dd className="tabular-nums">{formatINR(total)}</dd></div>
      </dl>
    </section>
  )
}

/** Everything one person's pay is made of in a run, and where HR changes it: their structure for good, or this month alone. */
export function PersonPay({ row, month, extras, stale, busy, onExtras, onRecalculate, onStructure }: {
  row: PreviewRow; month: string; extras: PayExtra[]; stale: boolean; busy: boolean; onExtras: (rows: PayExtra[]) => void; onRecalculate: () => void
  /** Their own structure was saved, so their pay is to be worked out on it. */
  onStructure: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [days, setDays] = useState(false)
  if (editing) return <div className="whitespace-normal text-left font-normal"><SalaryEditor employeeId={row.employee_id} onCancel={() => setEditing(false)} onSaved={() => { setEditing(false); onStructure() }} /></div>
  return (
    <div className="grid gap-4 whitespace-normal rounded-lg border border-border bg-muted/30 p-4 text-left font-normal">
      <div className="grid gap-6 md:grid-cols-2">
        <List title="Earnings" items={row.earnings ?? []} total={row.gross_pay} />
        <List title="Deductions" items={row.deductions ?? []} total={row.total_deductions} />
      </div>
      <p className="text-sm">{row.reimbursement > 0 && <>Expense claims paid with it: {formatINR(row.reimbursement)}. </>}Net pay <strong>{formatINR(row.net_pay)}</strong>{stale && <span className="text-warning"> before the change you just made: press Recalculate</span>}</p>
      <section aria-label="Only for this month" className="border-t border-border pt-3">
        <h4 className="text-[13px] font-semibold">Only for this month</h4>
        {row.has_lines === false
          ? <p className="text-[13px] text-muted-foreground">They have no monthly salary to add to or take from. Give them one with Change salary structure.</p>
          : <><p className="mb-2 text-[13px] text-muted-foreground">On top of the salary, or off it. Not reduced for days lost.</p><Extras rows={extras} onChange={onExtras} who={row.name} /></>}
      </section>
      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <Button size="sm" variant="outline" onClick={() => setDays(true)}><CalendarDays /> See their days</Button>
        <Button size="sm" variant="outline" onClick={() => setEditing(true)}><SlidersHorizontal /> Change salary structure</Button>
        <Button size="sm" className="ml-auto" loading={busy} disabled={!stale} onClick={onRecalculate}>Recalculate {row.name}</Button>
      </div>
      <PersonDaysModal person={days ? { id: row.employee_id, name: row.name } : null} month={month} onClose={() => setDays(false)} />
    </div>
  )
}
