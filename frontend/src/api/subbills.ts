import { useQuery } from '@tanstack/react-query'
import { get, post, put } from '@/lib/api'

type BillStatus = 'DRAFT' | 'SUBMITTED' | 'CERTIFIED' | 'PAID' | 'CANCELLED'
type BillAction = 'SUBMIT' | 'CERTIFY' | 'REJECT' | 'PAY' | 'CANCEL'

export interface BillLine {
  id: number
  item_id: number
  activity_no: string
  description: string
  uom: string
  ordered_qty: number
  measured_to_date: number
  previously_billed_qty: number
  this_bill_qty: number
  rate: number
  amount: number
  upto_date_amount: number
}

interface BillStep {
  step: number
  name: string
  owner: boolean
  approver_id: number | null
  status: string
  notes: string
  decided_at: string
}

export interface SubBill {
  id: number
  number: string
  sequence: number
  order_id: number
  order: string
  contractor: string
  vendor_code: string
  job_id: number | null
  project: string
  status: BillStatus
  period_from: string
  period_to: string
  bill_date: string
  work_type: string
  work_name: string
  hsn_sac: string
  gross_to_date: number
  previously_billed: number
  this_bill: number
  debit_notes: number
  gross_value: number
  retention_percent: number
  retention_amount: number
  advance_recovery: number
  other_deductions: number
  deduction_notes: string
  /** Liquidated damages taken off this bill, why, and whether somebody set the figure by hand. */
  ld_amount: number
  ld_note: string
  ld_set_by_hand?: boolean
  /** Why a rule that would have stopped it was signed past, in the words of whoever did. */
  override_note?: string
  gst_percent: number
  gst_amount: number
  cgst_amount: number
  sgst_amount: number
  igst_amount: number
  place_of_supply: string
  tds_percent: number
  tds_amount: number
  labour_cess_percent: number
  labour_cess_amount: number
  net_payable: number
  certified_by_name: string
  certified_at: string
  approved_by_name: string
  submitted_by_name: string
  submitted_at: string
  accepted_by_name: string
  accepted_at: string
  paid_at: string
  paid_reference: string
  remarks: string
  editable: boolean
  actions: BillAction[]
  created_at: string
  route: BillStep[]
  waiting_on: string
  credited?: number
  credited_net?: number
  can_credit?: boolean
  credit_notes?: { id: number; number: string; note_date: string; reason: string; taxable: number; gst_amount: number; net_amount: number }[]
  // detail only
  lines?: BillLine[]
  amount_in_words?: string
  place_of_supply_name?: string
  material_recovered?: number
  site?: string
  /** 'chosen' when the bill was drawn from entries picked for it; the entries it carries (detail only). */
  entry_mode?: '' | 'chosen'
  /** The hard copy of this bill, attached before it is sent; and whether one must be. */
  scan_required?: boolean
  /** What a contractor's missing or lapsed papers say, and the back-charges on this bill and waiting for the next (detail only). */
  back_charges?: number
  compliance_warnings?: string[]
  /** The papers that stop it being certified or paid (the Master can still, with a reason). */
  compliance_blocks?: string[]
  /** Lines that take what contractors are billed for past the project BOQ. */
  boq_warnings?: string[]
  /** What the liquidated damages come to on this draft, worked out from the order's completion date. */
  ld_worked?: { amount: number; why: string }
  open_back_charges?: { id: number; number: string; kind: string; reason: string; amount: number }[]
  applied_back_charges?: { id: number; number: string; kind: string; reason: string; amount: number }[]
  hardcopy?: { name: string; type: string; size: number; amount: number | null; by: string; at: string; difference: number | null } | null
  entries?: { id: number; code: string; kind: string; quantity: number; activity_no: string; location: string; measured_on: string }[]
  order_detail?: { number: string; subject: string; value: number; retention_percent: number; commencement_date: string; completion_date: string; ld_percent_per_week?: number; ld_cap_percent?: number }
}

export interface BillSummary {
  claimed: number
  awaiting_certification: number
  certified_unpaid: number
  retention_held: number
  paid: number
}

/** The certificate's own boxes, put right on a draft. */
export interface BillEdit {
  period_from: string
  period_to: string
  bill_date: string
  work_type: string
  work_name: string
  hsn_sac: string
  debit_notes: number
  advance_recovery: number
  other_deductions: number
  deduction_notes: string
  ld_amount: number
  ld_note: string
}

export const billKeys = {
  all: ['subbills'] as const,
  list: (orderId: number, jobId = 0) => ['subbills', 'list', orderId, jobId] as const,
  one: (id: number) => ['subbills', 'one', id] as const,
}

/** The bills of one work order, of one project's work orders, or every one. */
export function useSubBills(orderId: number, jobId = 0) {
  const q = new URLSearchParams()
  if (orderId) q.set('order_id', String(orderId))
  if (jobId) q.set('job_id', String(jobId))
  const qs = q.toString()
  return useQuery({ queryKey: billKeys.list(orderId, jobId), queryFn: () => get<{ bills: SubBill[]; summary: BillSummary }>(`/api/sub-bills${qs ? `?${qs}` : ''}`) })
}

export function useSubBill(id: number) {
  return useQuery({ queryKey: billKeys.one(id), queryFn: () => get<SubBill>(`/api/sub-bills/${id}`), enabled: id > 0 })
}

/** Draw up a bill: everything measured and not yet billed, or only the entries of the measurement book given. */
export const drawBill = (orderId: number, entryIds?: number[]) => post<{ bill: SubBill; message: string }>('/api/sub-bills', { order_id: orderId, ...(entryIds ? { entry_ids: entryIds } : {}) })
export const editBill = (id: number, edit: Partial<BillEdit>) => put<{ bill: SubBill; message: string }>(`/api/sub-bills/${id}`, edit)

export interface BillMove {
  action: 'submit' | 'certify' | 'reject' | 'cancel' | 'accept'
  comments?: string
  name?: string
}

export const moveBill = (id: number, { action, comments, name }: BillMove) => post<{ bill: SubBill; message: string }>(`/api/sub-bills/${id}/${action}`, { comments: comments ?? '', name })

/** Bills climbing their signatures: previous + this bill, and the running total of what is payable. */
export function withRunningTotals(bills: SubBill[]): Map<number, number> {
  const out = new Map<number, number>()
  const perOrder = new Map<number, SubBill[]>()
  for (const b of bills) perOrder.set(b.order_id, [...(perOrder.get(b.order_id) ?? []), b])
  for (const list of perOrder.values()) {
    let running = 0
    list
      .slice()
      .sort((a, b) => a.sequence - b.sequence || a.id - b.id)
      .forEach((b) => {
        if (b.status !== 'CANCELLED') running += b.net_payable
        out.set(b.id, running)
      })
  }
  return out
}
