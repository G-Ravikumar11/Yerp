import { Link } from 'react-router-dom'
import { useSession } from '@/lib/session'

/** Where equipment pages used to take a payment: paid in Accounts now, so the bank book has it. */
export function PaidInAccounts() {
  const { can } = useSession()
  return can('bills.view_all') ? <Link to="/money/owed?tab=outside" className="text-xs text-primary underline underline-offset-2">Pay in Accounts</Link> : <span className="text-xs text-muted-foreground">Paid by Accounts</span>
}
