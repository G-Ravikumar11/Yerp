import { useState } from 'react'
import { usePayPeriod } from '@/api/payroll'
import { today } from '@/lib/format'

export const monthName = (month: string) => new Date(`${month}-01T00:00:00`).toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })

/** Dates as numbers, day-month-year (26-09-2026). */
export const dayMonthYear = (d?: string | null) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(d ?? ''); return m ? `${m[3]}-${m[2]}-${m[1]}` : (d || '-') }

export const ordinal = (n: number) => n + (n % 10 === 1 && n !== 11 ? 'st' : n % 10 === 2 && n !== 12 ? 'nd' : n % 10 === 3 && n !== 13 ? 'rd' : 'th')

export const cycleName = (startDay: number) => (startDay > 1 ? `${ordinal(startDay)} to ${ordinal(startDay - 1)}` : '1st to month end')

const monthEnd = () => { const d = new Date(); return today().slice(0, 8) + String(new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()).padStart(2, '0') }

/** The dates a payroll form works on: a pay month's own, until somebody types others. The calendar month where the pay
 * months cannot be read. */
export function usePeriodChoice() {
  const { data } = usePayPeriod()
  const months = data?.months ?? []
  const [picked, setPicked] = useState('')
  const [typed, setTyped] = useState<{ start?: string; end?: string }>({})
  const month = picked || data?.working_month || ''
  const m = months.find((x) => x.month === month)
  return {
    months, month,
    start: typed.start ?? m?.period_start ?? today().slice(0, 8) + '01',
    end: typed.end ?? m?.period_end ?? monthEnd(),
    pickMonth: (v: string) => { setPicked(v); setTyped({}) },
    setStart: (start: string) => setTyped((t) => ({ ...t, start })),
    setEnd: (end: string) => setTyped((t) => ({ ...t, end })),
  }
}
