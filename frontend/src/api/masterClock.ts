import { useQuery } from '@tanstack/react-query'
import { get, post } from '@/lib/api'
import { currentPosition } from './phone'

/** The Master's own clock: in and out from wherever they are, nothing checked. */
export interface MasterClock {
  clocked_in: boolean
  clock_in: string
  clock_out: string
  total_hours: number
  /** Worked so far, to the second, when the server answered. */
  elapsed_seconds: number
}

export const masterClockKey = ['master', 'clock'] as const

export const useMasterClock = (enabled = true) =>
  useQuery({ queryKey: masterClockKey, queryFn: () => get<MasterClock>('/api/master/attendance/today'), enabled, refetchInterval: 60_000, staleTime: 0 })

/** Where the Master is, when the browser will say: written down with the punch, never asked for. */
export async function masterPunch(which: 'in' | 'out') {
  const where = await currentPosition()
  const body: Record<string, unknown> = { device_info: navigator.userAgent.slice(0, 120) }
  if (where) Object.assign(body, where)
  return post<{ message?: string }>(`/api/master/attendance/clock-${which}`, body)
}
