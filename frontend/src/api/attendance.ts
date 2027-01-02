import { useQuery } from '@tanstack/react-query'
import { get, post, put } from '@/lib/api'

export const attKeys = { all: ['attendance'] as const }
const k = (...p: unknown[]) => ['attendance', ...p] as const

export interface AttStats { total_employees: number; present: number; absent: number; avg_hours: number; date: string
  /** With a site chosen: put on it, but clocked in somewhere else today. */
  elsewhere?: number
  /** The name of today's holiday, and whether today is the weekly day off: nobody is absent on either. */
  holiday?: string
  weekly_off?: boolean }
export interface LivePerson {
  id: number
  employee_id: string
  full_name: string
  job_title: string
  department: string
  clock_in: string
  clock_out: string
  total_hours: number
  attendance_status: string
  location_label: string
  check_type: string
  /** The site they clocked in at, and whether it is another than the one asked for. */
  site?: string
  elsewhere?: boolean
  /** The card they are counted under; off is a holiday or day off, exempt a role that keeps no attendance. */
  counted?: 'present' | 'absent' | 'elsewhere' | 'off' | 'exempt'
  /** The approved leave somebody absent is on. */
  leave?: string
  /** Hours today: a finished day's, or since they clocked in. */
  hours_so_far?: number
}
export interface AttRecord {
  id: number
  employee_id: number
  employee_name: string
  employee_email: string
  site?: string
  date: string
  clock_in: string
  clock_out: string
  total_hours: number
  status: string
  check_type?: string
  location_label?: string
}
export interface BySite {
  fenced_sites: number
  sites: { job_id: number; project: string; people: { employee: string; job_title: string; clock_in: string }[] }[]
  elsewhere: { employee: string; job_title: string; clock_in: string }[]
  summary: { on_site: number; elsewhere: number }
}
export interface Analytics { avg_daily_hours: number; late_arrivals: number; overtime_sessions: number; remote_sessions: number; avg_attendance_rate: number; daily: Record<string, { present: number; absent: number; hours: number }> }
export interface AttSettings {
  office_name: string
  office_lat: number
  office_lng: number
  geofence_radius: number
  /** The head office has a place to clock in at. */
  office_set?: boolean
  /** Where it is, on Google Maps, to check it. */
  office_map?: string
  /** Sent instead of the two numbers: "17.4239, 78.3413" or a Google Maps link; empty takes the place away. */
  office_position?: string
  work_start: string
  work_end: string
  grace_minutes: number
  auto_clockout_hours: number
  max_overtime_hours: number
  allow_remote: boolean
  require_location: boolean
  /** Job Lock: staff clock in only at the office or a site they are assigned to. */
  job_lock?: boolean
  /** The weakest GPS accepted, in metres. */
  max_gps_accuracy?: number
  working_days: string
  /** Lates in a month that cost late_penalty_lop days of pay, and how many days each such group costs. */
  late_threshold?: number
  late_penalty_lop?: number
  auto_email_on_approval?: boolean
}
export interface OvertimeLog { id?: number; employee_id: number; employee_name: string; date: string; hours: number; reason: string; announced_by: string; status: string }

/** What a day was: 'unrecorded' for somebody who never clocks in, 'ahead' for days to come, 'away' before joining or after leaving. */
export type DayKind = 'present' | 'absent' | 'leave' | 'holiday' | 'off' | 'unrecorded' | 'ahead' | 'away'
export interface PersonDay {
  date: string; working: boolean; kind: DayKind; label: string; clock_in: string; clock_out: string; hours: number; overtime: number
  late_minutes: number; no_clock_out: boolean; site: string; place: string; note: string
}
export interface PersonDays {
  employee: { id: number; name: string; job_title: string; employee_id: string }
  month: string; period_start: string; period_end: string
  months: { month: string; period_start: string; period_end: string }[]
  days: PersonDay[]
  counts: { present: number; absent: number; leave: number; holiday: number; off: number; unrecorded: number; late: number; no_clock_out: number; on_days_off: number; hours: number; overtime: number; average_hours: number }
  /** Payroll's own count of the month so far; null for somebody not paid by the month. */
  pay: { working_days: number; paid_days: number; lop_days: number; unpaid_leave: number; excess_leave: number; absent: number; late_count: number; late_penalty: number; tracked: boolean } | null
  payslip: { number: string; status: string; paid_days: number; working_days: number } | null
}

// `site`: '' for everybody, 'none' for no site, otherwise a project's id.
const at = (path: string, params: Record<string, string | number>) => {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== '').map(([key, v]) => [key, String(v)])).toString()
  return q ? `${path}?${q}` : path
}
/** The sites to choose from, those still running first. */
export const useSiteChoices = () => useQuery({ queryKey: ['jobs', 'site-choices'], staleTime: 5 * 60_000, queryFn: async () => (await get<{ sites: { id: number; name: string; live: boolean }[] }>('/api/attendance/sites')).sites })
export const attStatsQuery = (site = '') => ({ queryKey: k('stats', site), queryFn: () => get<AttStats>(at('/api/attendance/stats', { site })) })
export const useAttStats = (site = '') => useQuery(attStatsQuery(site))
export const liveQuery = (site = '') => ({ queryKey: k('live', site), queryFn: () => get<LivePerson[]>(at('/api/attendance/live', { site })) })
export const useLive = (site = '') => useQuery({ ...liveQuery(site), refetchInterval: 60_000 })
export const bySiteQuery = () => ({ queryKey: k('by-site'), queryFn: () => get<BySite>('/api/attendance/by-site') })
export const useBySite = () => useQuery(bySiteQuery())
export const useAttRecords = (date: string, site = '') => useQuery({ queryKey: k('records', date, site), queryFn: () => get<AttRecord[]>(at('/api/attendance', { date, site })) })
/** One person's days over a pay month; the one being worked on when none is named. */
export const usePersonDays = (id: number, month = '') => useQuery({ queryKey: k('person', id, month), queryFn: () => get<PersonDays>(at(`/api/attendance/person/${id}`, { month })), placeholderData: (was) => was })
export const useAnalytics = (days = 30, site = '') => useQuery({ queryKey: k('analytics', days, site), queryFn: () => get<Analytics>(at('/api/attendance/analytics', { days, site })) })
export interface AnalyticsRecord { id: number; employee_id: number; employee_name: string; site: string; date: string; clock_in: string; clock_out: string; total_hours: number; late_minutes: number; overtime_hours: number }
/** The clock-ins behind Late arrivals or Overtime sessions. */
export const useAnalyticsRecords = (kind: 'late' | 'overtime', days = 30, site = '') => useQuery({ queryKey: k('analytics-records', kind, days, site), queryFn: async () => (await get<{ records: AnalyticsRecord[] }>(at('/api/attendance/analytics/records', { kind, days, site }))).records })
export const useAttSettings = () => useQuery({ queryKey: k('settings'), queryFn: () => get<AttSettings>('/api/attendance/settings') })
export const useOvertime = (site = '') => useQuery({ queryKey: k('overtime', site), queryFn: () => get<OvertimeLog[]>(at('/api/attendance/overtime/logs', { site })) })

export const clockFor = (employee_id: number, which: 'in' | 'out') => post<{ message: string; total_hours?: number }>(`/api/attendance/clock-${which}`, { employee_id })
export const saveAttSettings = (b: AttSettings) => put<{ message?: string }>('/api/attendance/settings', b)
export const announceOvertime = (b: { employee_id: number; date: string; hours: number; reason: string }) => post<{ message: string }>('/api/attendance/overtime/announce', b)
export const exportAttendance = (date: string, site = '') => get<Record<string, unknown>[]>(at('/api/attendance/export', { start_date: date, end_date: date, site }))

export interface JobLock {
  on: boolean
  office_set: boolean
  sites_without_location: { id: number; name: string }[]
  staff: { id: number; name: string; job_title: string; exempt: boolean; sites: string[] }[]
  refused: { id: number; at: string; employee_id: number; employee: string; exempt: boolean; reason: string; lat: number; lng: number; accuracy: number; distance_m: number | null; nearest: string }[]
  flagged: { id: number; date: string; clock_in: string; employee: string; flag: string; lat: number; lng: number }[]
}
export const useJobLock = () => useQuery({ queryKey: [...attKeys.all, 'job-lock'], queryFn: () => get<JobLock>('/api/attendance/job-lock') })
/** The seven days of Site Lock refusals ending on a day (today by default), set against the seven before. */
export interface JobLockWeek {
  from: string
  to: string
  refused: number
  people: number
  previous_refused: number
  change: number
  flagged_punches: number
  repeat_people: number
  by_day: { date: string; count: number }[]
  by_person: { employee_id: number; name: string; job_title: string; refused: number; days: number; last_at: string; reason: string; nearest: string; farthest_m: number | null; repeat: boolean; exempt: boolean }[]
  by_place: { place: string; refused: number }[]
}
export const useJobLockWeek = (weekEnding = '') =>
  useQuery({ queryKey: [...attKeys.all, 'job-lock-week', weekEnding], queryFn: () => get<JobLockWeek>(`/api/attendance/job-lock/weekly${weekEnding ? `?week_ending=${weekEnding}` : ''}`) })
export const setJobLockExempt = (id: number, exempt: boolean) => put<{ message: string }>(`/api/attendance/job-lock/exempt/${id}`, { exempt })
