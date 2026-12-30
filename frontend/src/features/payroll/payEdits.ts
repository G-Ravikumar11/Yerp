import { useState } from 'react'
import type { PayExtra, PreviewRow, RunOverride } from '@/api/payroll'
import { filled } from './Extras'

/** A row's own id: the payslip's in a review of drafts, the person's in a run, where there is no payslip yet. */
export const rowId = (r: PreviewRow) => r.payslip_id ?? r.employee_id

/** What HR has typed over the worked-out figures, row by row, and which rows are still to be worked out again. */
export function usePayEdits() {
  const [edits, setEdits] = useState<Record<number, RunOverride>>({})
  const [stale, setStale] = useState<number[]>([])
  const [touched, setTouched] = useState<number[]>([])
  const add = (id: number) => (all: number[]) => (all.includes(id) ? all : [...all, id])
  // Rows of add-ons left empty are not sent.
  const tidy = (e: RunOverride = {}) => (e.extras ? { ...e, extras: filled(e.extras) } : e)
  const change = (id: number, patch: RunOverride) => { setEdits((e) => ({ ...e, [id]: { ...e[id], ...patch } })); setStale(add(id)); setTouched(add(id)) }
  /** The same change to several rows at once. */
  const changeAll = (ids: number[], patch: RunOverride) => {
    const more = (all: number[]) => [...all, ...ids.filter((id) => !all.includes(id))]
    setEdits((e) => ({ ...e, ...Object.fromEntries(ids.map((id) => [id, { ...e[id], ...patch }])) }))
    setStale(more)
    setTouched(more)
  }
  return {
    edits, stale, touched, change, changeAll,
    /** An empty row just added is not a change yet. */
    setExtras: (r: PreviewRow, extras: PayExtra[]) => {
      const id = rowId(r)
      if (JSON.stringify(filled(extras)) !== JSON.stringify(filled(edits[id]?.extras ?? r.extras ?? []))) change(id, { extras })
      else setEdits((e) => ({ ...e, [id]: { ...e[id], extras } }))
    },
    sent: (ids: number[] = Object.keys(edits).map(Number)) => Object.fromEntries(ids.filter((id) => edits[id]).map((id) => [id, tidy(edits[id])])),
    settled: (ids?: number[]) => setStale((s) => (ids ? s.filter((x) => !ids.includes(x)) : [])),
    clear: () => { setEdits({}); setStale([]); setTouched([]) },
  }
}
export type PayEdits = ReturnType<typeof usePayEdits>
