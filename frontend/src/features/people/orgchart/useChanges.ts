import { useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { peopleKeys, showEmployeeChange, updateEmployee, type EmployeeInput } from '@/api/people'
import type { OrgChart } from '@/api/orgChart'
import { failureMessage, useAction } from '@/lib/mutate'
import { ApiError } from '@/lib/api'
import { toast } from '@/stores/toast'

export type Patch = Partial<EmployeeInput>

/** Moves one person to another manager, and offers to put them back. */
export function useMove(chart: OrgChart, onDone?: () => void) {
  const qc = useQueryClient()
  const name = (id: number | null) => (id === null || chart.master.own_ids.includes(id) ? 'the Master' : chart.people.find((p) => p.id === id)?.name ?? 'somebody')
  const back = useAction(({ id, boss }: { id: number; boss: number | null }) => updateEmployee(id, { reports_to: boss }), {
    success: (_, v) => `Put back: ${name(v.id)} reports to ${name(v.boss)}.`, onSuccess: (r) => showEmployeeChange(qc, { saved: r }),
  })
  return useAction(({ id, boss }: { id: number; boss: number | null }) => updateEmployee(id, { reports_to: boss }), {
    success: false,
    onSuccess: (r, v) => {
      const was = chart.people.find((p) => p.id === v.id)?.reports_to ?? null
      showEmployeeChange(qc, { saved: r })
      toast.withAction(`${name(v.id)} now reports to ${name(v.boss)}.`, 'Undo', () => back.mutate({ id: v.id, boss: was }))
      onDone?.()
    },
  })
}

const AT_ONCE = 4

/** The same change to many people: saved one record at a time through the ordinary save, a few together, and it says who could not be. */
export function useBulk(chart: OrgChart) {
  const qc = useQueryClient()
  const [progress, setProgress] = useState<{ done: number; of: number } | null>(null)
  const run = async (jobs: { id: number; patch: Patch }[], said: string) => {
    if (!jobs.length || progress) return false
    const failed: string[] = []
    const left = [...jobs]
    let done = 0
    setProgress({ done, of: jobs.length })
    const worker = async () => {
      for (let job = left.shift(); job; job = left.shift()) {
        try { await updateEmployee(job.id, job.patch) } catch (e) {
          failed.push(`${chart.people.find((p) => p.id === job!.id)?.name}: ${e instanceof ApiError ? e.message : failureMessage(e)}`)
        }
        setProgress({ done: ++done, of: jobs.length })
      }
    }
    await Promise.all(Array.from({ length: AT_ONCE }, worker))
    await qc.invalidateQueries({ queryKey: peopleKeys.all })
    setProgress(null)
    const ok = jobs.length - failed.length
    if (ok) toast.success(said.replace('{n}', ok === 1 ? '1 person' : `${ok} people`))
    if (failed.length) toast.error(`${failed.length} not saved. ${failed.slice(0, 3).join(' ')}`)
    return !failed.length
  }
  return { run, progress }
}
