import { Link } from 'react-router-dom'
import { Modal, Skeleton } from '@/components/ui'
import type { BalanceSheet, ProfitLoss } from '@/api/dashboard'
import { useAccounts } from '@/api/ledger'
import { monthLabel } from '@/lib/cashflow'
import { formatINR } from '@/lib/utils'

function List({ label, rows, total }: { label: string; rows: { key: string; name: React.ReactNode; amount: number }[]; total: number }) {
  return (
    <table aria-label={label} className="w-full text-sm">
      <tbody>
        {rows.map((r) => <tr key={r.key} className="border-b border-border"><td className="py-2 pr-3">{r.name}</td><td className="tabular py-2 text-right">{formatINR(r.amount)}</td></tr>)}
      </tbody>
      <tfoot><tr className="font-semibold"><td className="py-2 pr-3">Total</td><td className="tabular py-2 text-right">{formatINR(total)}</td></tr></tfoot>
    </table>
  )
}

/** Total Expenses, month by month: no one screen lists every kind of expense together, so this is where the figure comes from. */
export function ExpensesByMonth({ data, onClose }: { data?: ProfitLoss; onClose: () => void }) {
  const rows = (data?.months ?? []).map((m, i) => ({ key: m, name: m ? monthLabel(m) : 'No date', amount: data?.expenses[i] ?? 0 })).filter((r) => r.amount).reverse()
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title="Total Expenses" description="Approved bills, subcontractor bills, vouchers and salaries, by the month they belong to.">
      {!data ? <Skeleton className="h-40 w-full" /> : rows.length === 0 ? <p className="text-sm text-muted-foreground">No expense is booked yet.</p> : <List label="Expenses by month" rows={rows} total={data.total_expenses} />}
    </Modal>
  )
}

/** Cash Position: every account and cash box with what is in it, each opening its own book. */
export function CashPosition({ balance, onClose }: { balance?: BalanceSheet; onClose: () => void }) {
  const accounts = useAccounts()
  const loose = balance?.assets.not_in_any_account ?? 0
  const rows = [
    ...(accounts.data ?? []).filter((a) => a.is_active || a.balance).map((a) => ({ key: String(a.id), name: <Link to={`/money/ledgers?tab=bank&account=${a.id}`} className="font-medium text-primary underline-offset-4 hover:underline">{a.name}</Link>, amount: a.balance })),
    ...(Math.abs(loose) >= 0.01 ? [{ key: 'loose', name: 'Entered without naming an account', amount: loose }] : []),
  ]
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title="Cash Position" description="What is in every bank account and cash box today. Press one to see its book.">
      {!balance || accounts.isPending ? <Skeleton className="h-40 w-full" /> : <List label="Cash by account" rows={rows} total={balance.assets.bank_and_cash ?? 0} />}
    </Modal>
  )
}
