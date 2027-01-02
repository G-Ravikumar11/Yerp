import { useQuery } from '@tanstack/react-query'
import { get } from '@/lib/api'

export interface CostMix { key: string; label: string; amount: number }
export interface CostRow {
  job_id: number
  number: string
  name: string
  customer_name: string
  contract_value: number
  percent_complete: number
  incurred: number
  commitment: number
  forecast_cost: number
  over_budget: number
  margin: number
  margin_percent: number
  invoiced: number
  over_billed: number
  unpaid: number
  bills_awaiting_approval: number
  outstanding?: number
  retention_held?: number
}
export interface CostSummary { sold: number; incurred: number; commitment: number; forecast_cost: number; margin: number; retention_held: number; outstanding: number; over_budget: number; categories: CostMix[] }
export interface ProjectCosts extends CostRow {
  estimate: number
  labour: number
  labour_hours: number
  cost_to_complete: number
  earned: number
  outstanding: number
  retention_held: number
  retention_percent: number
  billed: number
  paid: number
  categories: CostMix[]
  work_order_list: { number: string; status: string; approval: string; value: number }[]
  purchase_order_list: { number: string; supplier: string; status: string; total: number }[]
  subcontract_list: { number: string; status: string; net: number }[]
  bill_list: { number: string; supplier: string; status: string; approval: string; total: number }[]
}
export interface PnlRow { job_id: number; number: string; name: string; customer_name: string; order_value: number; revenue: number; incurred: number; committed: number; margin: number; margin_percent: number; mandays: number; losing: boolean; loss?: number; no_budget?: boolean; budgeted_cost?: number; not_billed?: boolean; over_budget: boolean; outstanding?: number; status: string }
export interface Pnl { summary: { projects: number; order_value: number; revenue: number; incurred: number; margin: number; owed_to_us: number; losing_money?: number; loss?: number; no_budget?: number; cost_not_billed?: number }; projects: PnlRow[] }

export const useCosts = (enabled = true) => useQuery({ queryKey: ['costs', 'list'], enabled, queryFn: () => get<{ projects: CostRow[]; summary: CostSummary }>('/api/costs/by-project') })
export const useProjectCosts = (id: number) => useQuery({ queryKey: ['costs', 'one', id], enabled: id > 0, queryFn: () => get<ProjectCosts>(`/api/costs/by-project/${id}`) })
export const usePnl = () => useQuery({ queryKey: ['costs', 'pnl'], queryFn: () => get<Pnl>('/api/jobs-pnl') })

/** Material drawn past its limit: steel past BBS + allowance, the rest past the store norm and its wastage %. Already inside the
 * project's material cost - this is how much of it was lost. Material within the limit is cost, not loss.
 * Wastage the store recorded where no norm is set is shown too (norm NO_NORM / NOT_LINKED): expected, allowed and over are then null,
 * since no wastage % is assumed, and its value is not counted as a loss past a limit. */
export type WastageNorm = 'OVER' | 'WITHIN' | 'BBS' | 'NO_NORM' | 'NOT_LINKED'
export interface WastageRow {
  item: string
  boq_item?: string | null
  basis: string
  uom: string
  norm: WastageNorm
  expected: number | null
  limit: number | null
  used: number
  wasted: number
  allowed: number | null
  over: number | null
  rate: number
  value: number
  wasted_value: number
}
export interface WastageByJob { loss: number; wasted: number; unchecked: number }
export const useWastageByJob = () =>
  useQuery({ queryKey: ['costs', 'wastage'], queryFn: async () => (await get<{ by_job: Record<string, number>; detail?: Record<string, WastageByJob> }>('/api/projects/wastage-loss')).detail ?? {} })
export const useWastage = (jobId: number) =>
  useQuery({ queryKey: ['costs', 'wastage', jobId], enabled: jobId > 0, queryFn: () => get<{ total: number; wasted_value: number; unchecked_value: number; unchecked: number; rows: WastageRow[] }>(`/api/jobs/${jobId}/wastage-loss`) })
