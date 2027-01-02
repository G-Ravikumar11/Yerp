import { useQuery } from '@tanstack/react-query'
import { api, get, post } from '@/lib/api'

/** Something raised outside Accounts - a hire bill, fuel, a tender deposit - that is not in the books yet. */
export interface Outside {
  key: string
  id: number
  source: 'hire' | 'expense' | 'fuel' | 'repair' | 'formwork' | 'emd' | 'emd_return' | 'sub_advance'
  kind: string
  number: string
  what: string
  date: string
  party: string
  project: string
  amount: number
  /** What is still to come into the books. */
  waiting: number
  /** What its own register already showed as paid, before payments moved to Accounts. */
  paid_before: number
  invoice_no: string
  note: string
  /** Why it cannot be billed yet. */
  blocked: string
  /** bill: becomes a supplier bill. pay / receive: money, straight from the list. */
  action: 'bill' | 'pay' | 'receive'
}

export interface Marked { id: number; kind: string; number: string; amount: number; note: string; by: string; at: string }

export interface OutsideList { rows: Outside[]; marked: Marked[]; summary: { bill: number; pay: number; receive: number; count: number } }

export const outsideKeys = { all: ['money', 'outside'] as const }

export const useOutside = (enabled = true) => useQuery({ queryKey: outsideKeys.all, enabled, queryFn: () => get<OutsideList>('/api/money/not-in-books') })

export const billOutside = (b: { keys: string[]; vendor_name: string; invoice_no: string; bill_date: string }) =>
  post<{ message: string; bill: { id: number; number: string; total: number } }>('/api/money/not-in-books/bill', b)
export const markOutside = (keys: string[], note: string) => post<{ message: string }>('/api/money/not-in-books/mark', { keys, note })
export const unmarkOutside = (id: number) => api<{ message: string }>(`/api/money/not-in-books/mark/${id}`, { method: 'DELETE' })
