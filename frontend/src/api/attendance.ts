import { useQuery } from '@tanstack/react-query'
import { get, post, put } from '@/lib/api'

export const attKeys = { all: ['attendance'] as const }
const k = (...p: unknown[]) => ['attendance', ...p] as const

export interface AttStats { total_employees: number; present: number; absent: number; avg_hours: number; date: string }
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
}
export interface AttRecord {
  id: number
  employee_id: number
  employee_name: string
  employee_email: string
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
  sites: { project: string; people: { employee: string; job_title: string; clock_in: string }[] }[]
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

export const attStatsQuery = () => ({ queryKey: k('stats'), queryFn: () => get<AttStats>('/api/attendance/stats') })
export const useAttStats = () => useQuery(attStatsQuery())
export const liveQuery = () => ({ queryKey: k('live'), queryFn: () => get<LivePerson[]>('/api/attendance/live') })
export const useLive = () => useQuery({ ...liveQuery(), refetchInterval: 60_000 })
export const bySiteQuery = () => ({ queryKey: k('by-site'), queryFn: () => get<BySite>('/api/attendance/by-site') })
export const useBySite = () => useQuery(bySiteQuery())
export const useAttRecords = (date: string) => useQuery({ queryKey: k('records', date), queryFn: () => get<AttRecord[]>(`/api/attendance${date ? `?date=${encodeURIComponent(date)}` : ''}`) })
export const useAnalytics = (days = 30) => useQuery({ queryKey: k('analytics', days), queryFn: () => get<Analytics>(`/api/attendance/analytics?days=${days}`) })
export const useAttSettings = () => useQuery({ queryKey: k('settings'), queryFn: () => get<AttSettings>('/api/attendance/settings') })
export const useOvertime = () => useQuery({ queryKey: k('overtime'), queryFn: () => get<OvertimeLog[]>('/api/attendance/overtime/logs') })

export const clockFor = (employee_id: number, which: 'in' | 'out') => post<{ message: string; total_hours?: number }>(`/api/attendance/clock-${which}`, { employee_id })
export const saveAttSettings = (b: AttSettings) => put<{ message?: string }>('/api/attendance/settings', b)
export const announceOvertime = (b: { employee_id: number; date: string; hours: number; reason: string }) => post<{ message: string }>('/api/attendance/overtime/announce', b)
export const exportAttendance = (date: string) => get<Record<string, unknown>[]>(`/api/attendance/export${date ? `?start_date=${date}&end_date=${date}` : ''}`)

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
