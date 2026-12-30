import { useQuery } from '@tanstack/react-query'
import { del, get, post } from '@/lib/api'

/** `custom` ones are days this business has off; the rest are India's public holidays, which are working days until one is
 * marked off (a `custom` holiday on the same date). */
export interface Holiday { date: string; name: string; custom: boolean; id?: number }
export const holidayKeys = { all: ['calendar'] as const }
export const useHolidays = (year: number) => useQuery({ queryKey: ['calendar', 'holidays', year], queryFn: () => get<Holiday[]>(`/api/calendar/holidays?year=${year}`), staleTime: 60_000 })
export const markHoliday = (b: { date: string; end_date?: string; name: string }) => post<{ added: number; skipped: number }>('/api/calendar/holidays', b)
export const unmarkHoliday = (id: number) => del<{ message: string }>(`/api/calendar/holidays/${id}`)
