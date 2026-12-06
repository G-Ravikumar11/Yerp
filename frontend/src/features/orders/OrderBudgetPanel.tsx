import { Link } from 'react-router-dom'
import type { OrderBudgetCheck, OrderBudgetLine } from '@/api/budgetControl'
import { formatINR } from '@/lib/utils'

const qty = (n: number, unit: string) => `${n.toLocaleString('en-IN', { maximumFractionDigits: 3 })}${unit ? ` ${unit}` : ''}`

/**
 * The HO QS budget against this order, before it is sent - the server's own check (GET /api/wo/orders/:id/budget-check),
 * which it makes again when the order is sent and approved:
 *   - this order's own BOQ lines still to budget stop it (the rest of the project need not be budgeted);
 *   - the budget is locked in money: what all the work orders on a BOQ line come to may not pass its contractor budget,
 *     whatever unit the contractor is given it in - nobody sends or approves past it, the Master included;
 *   - lines past the BOQ quantity left (unit for unit) need the Master's override at approval.
 * Every line is shown with its budget, what other orders have, this order and what is left.
 */
export function OrderBudgetPanel({ check }: { check: OrderBudgetCheck }) {
  if (!check.applies) return null
  const { project, missing, over_quantity: overQty, over_value: overValue, lines } = check
  const where = project ? [project.code, project.name].filter(Boolean).join(' ') : 'This project'
  const over = new Set(overValue.map((x) => x.key))
  return (
    <div className="mb-5 space-y-3">
      {missing.length > 0 && (
        <div role="alert" className="rounded-xl border border-danger/30 bg-danger-soft p-3.5 text-[13.5px] text-danger">
          <p className="font-semibold">{where}: {missing.length} BOQ line{missing.length === 1 ? '' : 's'} of this order {missing.length === 1 ? 'has' : 'have'} no budget yet. The order cannot be sent until {missing.length === 1 ? 'it is' : 'they are'} budgeted - the rest of the project need not be.</p>
          <ul className="mt-1 list-disc pl-5">
            {missing.slice(0, 8).map((m) => <li key={m.key}>{m.item} - {m.status.toLowerCase()}{m.value != null && `, ${formatINR(m.value)}`}</li>)}
            {missing.length > 8 && <li>and {missing.length - 8} more</li>}
          </ul>
          {project && <Link className="mt-1 inline-block font-medium underline" to={`/projects/budgeting?job=${project.job_id}`}>Budget them on the Budgeting tab</Link>}
        </div>
      )}
      {overValue.length > 0 && (
        <div role="alert" className="rounded-xl border border-danger/30 bg-danger-soft p-3.5 text-[13.5px] text-danger">
          <p className="font-semibold">Past the budget - this order cannot be sent or approved. Lower the rate or the quantity, or raise the budget on the Budgeting tab first:</p>
          <ul className="mt-1 list-disc pl-5">{overValue.map((x) => <li key={x.key}>{x.item}: {formatINR(x.this_order_value)} on this order, {formatINR(x.available_value)} left ({formatINR(x.short_value ?? 0)} over)</li>)}</ul>
          {project && <Link className="mt-1 inline-block font-medium underline" to={`/projects/budgeting?job=${project.job_id}`}>Open the Budgeting tab</Link>}
        </div>
      )}
      {overQty.length > 0 && (
        <div role="status" className="rounded-xl border border-warning/30 bg-warning-soft p-3.5 text-[13.5px] text-warning">
          <p className="font-semibold">More than the BOQ quantity left - the Master overrides this at approval, with a reason:</p>
          <ul className="mt-1 list-disc pl-5">{overQty.map((x) => <li key={x.key}>{x.item}: {qty(x.this_order_qty ?? 0, x.unit)} on this order, {qty(x.available_qty ?? 0, x.unit)} left ({qty(x.short_qty ?? 0, x.unit)} short)</li>)}</ul>
        </div>
      )}
      {!missing.length && !overValue.length && !overQty.length && (
        <p role="status" className="rounded-xl border border-success/30 bg-success-soft p-3 text-[13.5px] text-success">HO QS budget: every line of this order is budgeted and within its budget.</p>
      )}
      {lines.length > 0 && <BudgetLines lines={lines} over={over} />}
    </div>
  )
}

/** Each BOQ line in money - the unit the contractor is given it in does not matter. */
function BudgetLines({ lines, over }: { lines: OrderBudgetLine[]; over: Set<string> }) {
  const cell = 'px-3 py-1.5 text-right tabular-nums'
  return (
    <div className="overflow-x-auto rounded-xl border bg-card">
      <table aria-label="This order against the budget" className="w-full text-[13px]">
        <thead className="bg-muted/50 text-muted-foreground">
          <tr>
            <th className="px-3 py-1.5 text-left font-medium">BOQ line</th>
            <th className={`${cell} font-medium`}>Budget for contractors</th>
            <th className={`${cell} font-medium`}>On other work orders</th>
            <th className={`${cell} font-medium`}>This order</th>
            <th className={`${cell} font-medium`}>Left after this order</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((l) => {
            const left = l.available_value - l.this_order_value
            const bad = over.has(l.key)
            return (
              <tr key={l.key} className={bad ? 'bg-danger-soft text-danger' : undefined}>
                <td className="px-3 py-1.5">
                  {l.item}
                  {!l.qty_known && <span className="ml-1.5 text-[12px] text-muted-foreground" title="Given in another unit than the BOQ's: only the money is weighed.">(another unit - money only)</span>}
                </td>
                <td className={cell}>{formatINR(l.budget_value)}</td>
                <td className={cell}>{formatINR(l.given_value)}</td>
                <td className={cell}>{formatINR(l.this_order_value)}</td>
                <td className={`${cell} font-medium`}>{bad ? `${formatINR(-left)} over` : formatINR(left)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
