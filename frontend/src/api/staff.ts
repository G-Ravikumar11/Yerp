import { useQuery } from '@tanstack/react-query'
import { api, get, post, put } from '@/lib/api'
import { reportsMockLocation } from '@/lib/mockLocation'
import { deviceKeyAvailable } from '@/lib/deviceKey'
import { currentPosition, signedAndroidPunch } from './phone'

/** A member of staff's own day: where they are clocked in, what waits for them, and the sites they work on. */
export interface Today {
  date: string
  name: string
  clock: { in: string; out: string; site: string }
  waiting?: { text: string; view: string; job_id: number }[]
  sites: { job_id: number; number: string; name: string; diary: { status: string } | null; permits_live: number; permits_overdue: number; incidents_open: number; inspections_open: number; unread: number }[]
}

export const staffKeys = { all: ['staff'] as const, clock: ['staff', 'clock'] as const, today: ['staff', 'today'] as const, dashboard: ['staff', 'dashboard'] as const }
const k = (...p: unknown[]) => ['staff', ...p] as const

export const useToday = () => useQuery({ queryKey: k('today'), queryFn: () => get<Today>('/api/employee/today') })

/** This phone, the same each day: the server notices two people clocking in from one. */
function deviceId() {
  try {
    let id = localStorage.getItem('yerp.device')
    if (!id) {
      id = crypto.randomUUID()
      localStorage.setItem('yerp.device', id)
    }
    return id
  } catch {
    return ''
  }
}

/** Clocked in where the phone is now, never where it was a minute ago: the server matches the position to the person's sites.
 *  With a clock-in the phone also says whether it reports a mock location, and may send a selfie (a small JPEG data URL). */
export async function clock(which: 'in' | 'out', selfie?: string | null, plain = false) {
  // The Android app clocks with its phone's own key: the server's one-time code is signed after the unlock (api/phone.ts).
  if (!plain && deviceKeyAvailable()) return signedAndroidPunch(which, await currentPosition(), selfie)
  const coords = await currentPosition()
  const body: Record<string, unknown> = { device_info: navigator.userAgent.slice(0, 120), device_id: deviceId() }
  if (coords) Object.assign(body, coords)
  if (which === 'in') {
    if (await reportsMockLocation()) body.mock_location = true
    if (selfie) body.selfie = selfie
  }
  return post<{ message?: string }>(`/api/employee/attendance/clock-${which}`, body)
}

export interface Attendance {
  date: string
  clock_in: string
  clock_out: string
  total_hours: number
  status: string
  check_type?: string
  break_minutes?: number
  overtime_hours?: number
  location_label?: string
}

export interface Payslip {
  id: number
  number: string
  period_start: string
  period_end: string
  pay_date: string
  net_pay: number
  status: string
}

export const useMyDashboard = () => useQuery({ queryKey: k('dashboard'), queryFn: () => get<{ attendance: Attendance[]; payslips: Payslip[]; attendance_summary: { days_present: number; total_hours: number; avg_hours: number } }>('/api/employee/dashboard') })

/* --- Leave -------------------------------------------------------------------------------- */

export interface LeaveRequest {
  id: number
  leave_type: string
  start_date: string
  end_date: string
  days: number
  status: string
  reason: string
}

export interface LeaveBalance {
  annual_total: number
  annual_taken: number
  annual_pending: number
  annual_remaining: number
  sick_total: number
  sick_taken: number
  sick_remaining: number
}

export const useMyLeave = () => useQuery({ queryKey: k('leave'), queryFn: () => get<{ requests: LeaveRequest[]; balance: LeaveBalance }>('/api/employee/leave') })
export const requestLeave = (b: { leave_type: string; start_date: string; end_date: string; reason: string }) => post<{ message?: string }>('/api/employee/leave', b)

/* --- Costs: a bill a member of staff sends up for approval ------------------------------------ */

export interface MyCost {
  id: number
  number: string
  vendor_name: string
  job_id: number | null
  job_name: string
  issue_date: string
  amount: number
  tax_amount: number
  total: number
  category: string
  reference: string
  notes: string
  status: string
  approval_status: string
  rejection_reason: string
  purchase_order_id: number | null
  purchase_order_number?: string
  over_order?: boolean
}

export const useMyCosts = () => useQuery({ queryKey: k('costs'), queryFn: async () => (await get<{ bills: MyCost[] }>('/api/employee/bills')).bills ?? [] })

export type CostInput = { vendor_name: string; amount: number; tax_amount: number; issue_date: string; reference: string; category: string; notes: string; job_id: number | null; purchase_order_id: number | null }
export const sendCost = async (id: number | null, b: CostInput) => {
  if (!id) return post<{ message?: string }>('/api/employee/bills', b)
  await put(`/api/employee/bills/${id}`, b)
  return post<{ message?: string }>(`/api/employee/bills/${id}/submit`)
}

/* --- Documents ---------------------------------------------------------------------------------- */

export interface DocRequest {
  id: number
  name: string
  description: string
  doc_type: string
  is_mandatory: boolean
  status: string
  due_date: string
  is_overdue: boolean
  requires_expiry: boolean
  expires_on: string
  review_note: string
  file_name?: string
  requirement_id?: number | null
  has_template?: boolean
  is_expired?: boolean
  expiring_soon?: boolean
}

export interface MyFile { id: number; title: string; doc_type: string; file_name: string; uploaded_by: string; created_at: string }

export const useMyDocuments = () =>
  useQuery({
    queryKey: k('documents'),
    queryFn: async () => {
      const r = await get<{ requests: DocRequest[]; limits: { max_mb: number; allowed: string[] } }>('/api/employee/document-requests')
      return { requests: r.requests ?? [], limits: r.limits, files: await get<MyFile[]>('/api/employee/documents') }
    },
  })

/** Read a chosen file as base64 and send it against one request. */
export async function uploadDocument(id: number, file: File, expires_on: string) {
  const data = await new Promise<string>((res, rej) => {
    const r = new FileReader()
    r.onerror = () => rej(new Error('Could not read that file. Try another copy of it.'))
    r.onload = () => res(String(r.result).split(',')[1] ?? '')
    r.readAsDataURL(file)
  })
  return post<{ message?: string }>(`/api/employee/document-requests/${id}/upload`, { file_name: file.name, file_type: file.type, file_data: data, expires_on })
}

/** The file comes back as base64 in JSON; hand it to the browser as a download. */
export async function downloadMyFile(id: number) {
  const f = await get<{ file_name: string; file_type: string; file_data: string }>(`/api/employee/documents/${id}/download`)
  const bytes = Uint8Array.from(atob(f.file_data), (c) => c.charCodeAt(0))
  const url = URL.createObjectURL(new Blob([bytes], { type: f.file_type || 'application/octet-stream' }))
  const a = document.createElement('a')
  a.href = url
  a.download = f.file_name
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

/* --- The clock ----------------------------------------------------------------------------------- */

export interface ClockState {
  clocked_in: boolean
  is_working_day?: boolean
  /** The name of today's holiday when the business has marked it off, otherwise empty. */
  holiday?: string
  clock_in?: string
  clock_out?: string
  total_hours?: number
  is_on_break?: boolean
  break_minutes?: number
  overtime_hours?: number
  elapsed_hours?: number
  /** Worked so far, breaks taken out, to the second: the counter on the clock starts from this. */
  elapsed_seconds?: number
  /** How long the break in progress has run. */
  break_elapsed_seconds?: number
  /** How long the working day is meant to be, in hours: what the dial on the clock fills towards. */
  target_hours?: number
  status?: string
}

// Always asked afresh when the card appears: the answer changes by the second and a kept one can be a shift that has ended.
export const useClock = () => useQuery({ queryKey: k('clock'), queryFn: () => get<ClockState>('/api/employee/attendance/today'), refetchInterval: 60_000, staleTime: 0, refetchOnMount: 'always' })
export const breakFor = (which: 'start' | 'stop') => post<{ message?: string }>(`/api/employee/attendance/break-${which}`)

export interface MyJob { id: number; number: string; name: string; customer_name: string; site_address: string }
export const useMyJobs = () => useQuery({ queryKey: k('jobs'), queryFn: async () => (await get<{ jobs: MyJob[] }>('/api/employee/jobs')).jobs ?? [] })
export const bookToJob = (job_id: number | null) => post<{ message?: string }>('/api/employee/attendance/job', { job_id })

/* --- Goals, onboarding, team, profile, notifications, the week --------------------------------------- */

export interface Goal {
  id: number
  title: string
  description: string
  target_value: number
  current_value: number
  unit: string
  category: string
  priority: string
  start_date: string
  due_date: string
  status: string
  created_by: string
}
export const useGoals = () => useQuery({ queryKey: k('goals'), queryFn: () => get<Goal[]>('/api/employee/goals') })
export const updateGoal = (id: number, current_value: number) => post<{ message?: string }>(`/api/employee/goals/${id}/update`, { current_value })

export interface OnboardingItem { id: number; title: string; is_completed: boolean; category: string; assigned_to: string }
export const useOnboarding = () => useQuery({ queryKey: k('dashboard'), queryFn: () => get<{ onboarding: OnboardingItem[] }>('/api/employee/dashboard'), select: (d) => d.onboarding ?? [] })

export interface Teammate { id: number; name: string; job_title: string; is_online: boolean; clock_in: string; is_on_break: boolean }
export const useTeam = () => useQuery({ queryKey: k('team'), queryFn: () => get<Teammate[]>('/api/employee/team-presence'), refetchInterval: 60_000 })

export interface Profile {
  full_name: string
  first_name: string
  email: string
  phone: string
  address: string
  job_title: string
  level: string
  employment_type: string
  department: string
  manager: string
  start_date: string
  work_location: string
  emergency_contact: string
  emergency_phone: string
  /** Whether both the name and the number of the emergency contact have been given. */
  emergency_complete: boolean
  /** The employee's own optional details. */
  gender: string
  date_of_birth: string
  aadhaar_no: string
  pan_no: string
  uan_no: string
  esi_no: string
  /** Still being onboarded: the emergency contact is then what stands between them and being active. */
  onboarding: boolean
  employee_id_code: string
  goals_count: number
  goal_progress: number
  team: { id: number; name: string; job_title: string; email: string }[]
}
export const useProfile = () => useQuery({ queryKey: k('profile'), queryFn: () => get<Profile>('/api/employee/profile') })

export interface MyDetails { emergency_contact: string; emergency_phone: string; gender: string; date_of_birth: string; aadhaar_no: string; pan_no: string; uan_no: string; esi_no: string }
/** The employee saves their own emergency contact, gender, Aadhaar, PAN and UAN. The server knows who they are from the session. */
export const saveMyDetails = (b: Partial<MyDetails>) => put<{ message?: string; emergency_complete: boolean }>('/api/employee/profile/details', b)

export interface Note { id: number; title: string; message: string; type: string; is_read: boolean; link: string; created_at: string }
export const useNotes = () => useQuery({ queryKey: k('notes'), queryFn: () => get<{ notifications: Note[]; unread_count: number }>('/api/employee/notifications'), refetchInterval: 60_000, refetchOnWindowFocus: true })
export const readNote = (id: number) => api(`/api/employee/notifications/${id}/read`, { method: 'PATCH', body: {} })
export const readAllNotes = () => post<{ message?: string }>('/api/employee/notifications/read-all')

export interface WeekDay { date: string; day: string; hours: number; is_today: boolean }
export const useWeek = () => useQuery({ queryKey: k('week'), queryFn: () => get<WeekDay[]>('/api/employee/weekly-chart') })

/** A blank form HR attached to a requirement, handed to the browser as a download. */
export async function downloadTemplate(requirementId: number) {
  const f = await get<{ file_name: string; file_type: string; file_data: string }>(`/api/onboarding/requirements/${requirementId}/template`)
  const bytes = Uint8Array.from(atob(f.file_data), (c) => c.charCodeAt(0))
  const url = URL.createObjectURL(new Blob([bytes], { type: f.file_type || 'application/octet-stream' }))
  const a = document.createElement('a')
  a.href = url
  a.download = f.file_name || 'form'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

/** The office's own notices - the Master's bell - marked read for whoever is looking. */
export const readOfficeNote = (id: number) => post<{ marked: number }>('/api/alerts/read', { ids: [id] })
export const readAllOfficeNotes = () => post<{ marked: number }>('/api/alerts/read', { all: true })
