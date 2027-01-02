import { useQuery } from '@tanstack/react-query'
import { get } from '@/lib/api'
import { withLabels, type MonthFlow } from '@/lib/cashflow'

export interface AttentionItem {
  kind: string
  severity: 'money' | 'wrong' | 'action' | 'notice' | string
  value: number
  count: number
  view: string
  title: string
  detail: string
}

export interface ProjectPnl {
  job_id: number
  number: string
  name: string
  customer_name: string
  status: string
  order_value: number
  revenue: number
  incurred: number
  committed: number
  margin: number
  margin_percent: number
  over_budget: boolean
  outstanding: number
}

type Buckets = Record<string, number>

/** These are read separately, so one that is refused or slow leaves the rest of the dashboard alone. */
const opts = { retry: false, staleTime: 60_000 } as const

export const useAttention = () =>
  useQuery({
    queryKey: ['dashboard', 'attention'],
    queryFn: () => get<{ items: AttentionItem[]; summary: { items: number; money_at_stake: number; needs_a_decision: number; looks_wrong: number } }>('/api/attention'),
    ...opts,
  })

export const useReceivables = (enabled: boolean) =>
  useQuery({
    queryKey: ['dashboard', 'receivables'],
    queryFn: () => get<{ invoices: { bucket: string }[]; buckets: Buckets; summary: { owed: number; overdue: number; invoices: number; over_90: number } }>('/api/money/receivables'),
    enabled,
    ...opts,
  })

export const usePayables = (enabled: boolean) =>
  useQuery({
    queryKey: ['dashboard', 'payables'],
    queryFn: () => get<{ bills: { bucket: string }[]; buckets: Buckets; summary: { owed: number; overdue: number; bills: number; awaiting_approval: number; over_90: number } }>('/api/money/payables'),
    enabled,
    ...opts,
  })

export const useRetention = (enabled: boolean) =>
  useQuery({ queryKey: ['dashboard', 'retention'], queryFn: () => get<{ summary: { held: number; released: number; on_finished_jobs: number; projects: number } }>('/api/money/retention'), enabled, ...opts })

export const useProjectPnl = (enabled: boolean) =>
  useQuery({
    queryKey: ['dashboard', 'pnl'],
    queryFn: () => get<{ projects: ProjectPnl[]; summary: { projects: number; order_value: number; revenue: number; incurred: number; margin: number; losing_money: number; owed_to_us: number } }>('/api/jobs-pnl'),
    enabled,
    ...opts,
  })

/** The last twelve months of money in and out, totalled by the server over the whole ledger. */
export const useCashFlow = (enabled: boolean) =>
  useQuery({
    queryKey: ['dashboard', 'cashflow'],
    queryFn: async () => withLabels((await get<{ months: Omit<MonthFlow, 'label'>[] }>('/api/money/cash-flow?months=12')).months),
    enabled,
    ...opts,
  })

/** Accrual profit and loss, all time: earned when billed, spent when billed to us - not when the money moved. */
export interface ProfitLoss {
  months: string[]
  revenue: number[]
  expenses: number[]
  profit: number[]
  total_revenue: number
  total_expenses: number
  net_profit: number
  currency: string
}
export const useProfitLoss = (enabled: boolean) =>
  useQuery({ queryKey: ['dashboard', 'profit-loss'], queryFn: () => get<ProfitLoss>('/api/reports/profit-loss'), enabled, ...opts })

/** What the business holds and owes today. */
export interface BalanceSheet {
  assets: { cash_collected: number; accounts_receivable: number; bank_and_cash?: number; bank_accounts?: number; not_in_any_account?: number; retention_receivable?: number; advances_paid?: number }
  liabilities: Record<string, number>
  total_assets: number
  total_liabilities: number
  total_equity: number
  currency: string
}
export const useBalanceSheet = (enabled: boolean) =>
  useQuery({ queryKey: ['dashboard', 'balance-sheet'], queryFn: () => get<BalanceSheet>('/api/reports/balance-sheet'), enabled, ...opts })

/** Where an attention item lives now. What has not been ported still opens in the current app. */
export function attentionHref(view: string): { to: string; external: boolean } {
  const ported: Record<string, string> = {
    'subcontracts-view': '/subcontractors/work-orders',
    'purchase-orders-view': '/store/purchase-orders',
    'indents-view': '/store/hub/outward/indent',
    'drawings-view': '/projects/drawings',
    'documents-view': '/projects/documents',
    'rate-contracts-view': '/store/rate-contracts',
    'subbills-view': '/subcontractors/ra-bills',
    'vendors-view': '/subcontractors/vendors',
    'compliance-view': '/subcontractors/compliance',
    'approvals-view': '/approvals',
    'items-view': '/store/items',
    'measurement-view': '/clients/measurement',
    'workorders-view': '/projects/boq',
    'leads-view': '/clients/pipeline',
    'estimates-view': '/clients/estimates',
    'customers-view': '/clients/customers',
    'money-view': '/money/owed',
    'ledger-view': '/money/ledgers',
    'payments-view': '/money/approvals',
    'sitecash-view': '/money/expenses?tab=cash',
    'bills-view': '/money/supplier-bills',
    'owe-view': '/money/owed?tab=owe',
    'outside-view': '/money/owed?tab=outside',
    'adjustments-view': '/money/adjustments',
    'bank-payments-view': '/money/bank-payments',
    'claims-view': '/money/expenses?tab=claims',
    'store-accounts-view': '/store/hub/reports/accounts',
    'gst-view': '/money/gst',
    'fixedassets-view': '/money/assets',
    'registers-view': '/money/registers',
    'stock-view': '/store/hub/enquiry',
    'reorder-view': '/store/hub/reports/reorder',
    'stores-view': '/store/hub/inward/grn',
    'eway-view': '/store/eway',
    'diary-view': '/projects/diary',
    'schedule-view': '/projects/programme',
    'loans-view': '/money/loans',
    'budgeting-view': '/projects/budgeting',
    'chat-view': '/projects/chart',
    'attendance-view': '/people/attendance',
    'leave-view': '/people/leave',
    'payroll-view': '/people/payroll',
    'settings-view': '/settings',
  }
  return ported[view] ? { to: ported[view], external: false } : { to: '/', external: false }
}
