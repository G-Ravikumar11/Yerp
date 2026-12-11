import { useQuery } from '@tanstack/react-query'
import { api, del, get, post, put } from '@/lib/api'

/** One particular a kind of letter asks for: a date, an amount, a line of text. */
export interface LetterField { key: string; label: string; type: 'text' | 'date' | 'money' | 'number' }
export interface LetterKind { key: string; label: string; addressed: boolean; acceptance: boolean; signatory: string; fields: LetterField[] }
export interface LetterKinds {
  kinds: LetterKind[]
  salutations: string[]
  company: { name: string; address: string; phone: string; email: string; gstin: string }
  mail_ready: boolean
}

/** What was typed: the four every letter has (salutation, name, email, address) and the kind's own. */
export type LetterFields = Record<string, string>

export interface HrLetter {
  id: number
  number: string
  kind: string
  kind_label: string
  employee_id: number | null
  name: string
  email: string
  letter_date: string
  fields: LetterFields
  subject: string
  body?: string
  signatory_title: string
  signatory_name: string
  status: 'draft' | 'sent'
  sent_at: string
  sent_to: string
  signed_name: string
  has_signed: boolean
  created_by: string
  created_at: string
}

export interface LetterIn {
  kind: string
  employee_id?: number | null
  letter_date?: string
  fields: LetterFields
  subject?: string
  body?: string
  signatory_title?: string
  signatory_name?: string
}

export const letterKeys = { all: ['hr-letters'] as const, kinds: ['hr-letters', 'kinds'] as const, one: (id: number) => ['hr-letters', id] as const }

export const useLetterKinds = () => useQuery({ queryKey: letterKeys.kinds, queryFn: () => get<LetterKinds>('/api/hr-letters/kinds'), staleTime: 5 * 60_000 })
export const useLetters = () => useQuery({ queryKey: letterKeys.all, queryFn: () => get<HrLetter[]>('/api/hr-letters') })
export const useLetter = (id: number) => useQuery({ queryKey: letterKeys.one(id), queryFn: () => get<HrLetter>(`/api/hr-letters/${id}`), enabled: id > 0 })

export const draftLetter = (kind: string, fields: LetterFields) =>
  post<{ subject: string; body: string; signatory_title: string }>('/api/hr-letters/draft', { kind, fields })
export const createLetter = (b: LetterIn) => post<HrLetter>('/api/hr-letters', b)
export const updateLetter = (id: number, b: LetterIn) => put<HrLetter>(`/api/hr-letters/${id}`, b)
export const deleteLetter = (id: number) => del<{ message: string }>(`/api/hr-letters/${id}`)
export const sendLetter = (id: number, email: string, message: string) =>
  post<{ message: string; sent_at: string; signed: boolean }>(`/api/hr-letters/${id}/send`, { email, message })
export function uploadSigned(id: number, file: File) {
  const form = new FormData()
  form.append('file', file)
  return api<{ message: string; signed_name: string }>(`/api/hr-letters/${id}/signed`, { method: 'POST', body: form })
}
export const removeSigned = (id: number) => del<{ message: string }>(`/api/hr-letters/${id}/signed`)

export const letterPdfUrl = (id: number) => `/api/hr-letters/${id}/pdf`
export const signedPdfUrl = (id: number) => `/api/hr-letters/${id}/signed.pdf`
