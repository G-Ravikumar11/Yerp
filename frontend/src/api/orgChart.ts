import { useQuery } from '@tanstack/react-query'
import { get, put } from '@/lib/api'

export type PersonFlag = 'no_manager' | 'manager_left' | 'loop' | 'no_designation' | 'no_department'

export interface OrgPerson {
  id: number
  code: string
  name: string
  /** What they are called: their job title, or their designation when none was typed. */
  title: string
  role: string
  role_label: string
  level: string
  level_label: string
  department_id: number | null
  department: string
  access: string
  access_label: string
  rank: number
  status: string
  can_sign_in: boolean
  /** The manager on their record; `parent` is where the chart hangs them (null: under the Master). */
  reports_to: number | null
  parent: number | null
  /** The sites HR put them on, and the ones they can open (null: every site). */
  site_ids: number[]
  works_on: number[] | null
  flags: PersonFlag[]
  phone: string
  email: string
  /** One of head office's people: by their post or access, or put there by hand. */
  head_office?: boolean
  /** At work now, gone home, or on leave today. '' says nothing: not everybody clocks in. */
  today: '' | 'in' | 'done' | 'leave'
  /** The manager the system would choose for somebody who has none. */
  suggested: number | null
  /** The post they would answer to, when nobody holds it. */
  vacant_boss: string
}
export interface OrgSite { id: number; number: string; name: string; status: string; live: boolean; manager_id: number | null; manager_left: boolean }
export interface VacantPost { code: string; label: string; level: string; department: string; above: string; people: number[] }
export interface OrgGap { key: string; title: string; detail: string; people: number[]; sites: number[] }
export interface OrgChart {
  master: { name: string; company: string; own_ids: number[] }
  people: OrgPerson[]
  sites: OrgSite[]
  departments: { id: number; name: string; color: string }[]
  vacant: VacantPost[]
  gaps: OrgGap[]
  /** Every post, head office's too, the most senior first. */
  designations: { code: string; label: string; level: string }[]
  total_employees: number
}

export interface RouteStep { people: number[]; master: boolean; note: string }
export interface ApprovalKind {
  kind: string
  label: string
  /** Signed in turn. False: any one of the people named decides it. */
  climbs: boolean
  right: string
  right_label: string
  holders: number[]
  notes: string[]
  routes: { raised_by: number[]; steps: RouteStep[] }[]
}
export interface WaitingItem { key: string; kind: string; kind_label: string; number: string; party: string; project: string; amount: number; raised_by: string; since: string }

/** How many papers wait on each person, and since when the oldest of them has. 0 is the Master. */
export interface Waiting { counts: Record<string, number>; oldest: Record<string, string> }

// Under the People keys: any change to somebody (here or on their own page) reads the chart again.
const k = (...p: (string | number)[]) => ['people', 'org-chart', ...p]
export const orgKeys = { all: k(), routes: k('routes'), waiting: k('waiting') }

export const orgChartQuery = () => ({ queryKey: k('tree'), queryFn: () => get<OrgChart>('/api/org-chart') })
export const useOrgChart = () => useQuery(orgChartQuery())
/** Who signs each kind of paper: across the company, or on one site. */
export const useOrgRoutes = (jobId: number, enabled = true) =>
  useQuery({ queryKey: k('routes', jobId), enabled, queryFn: () => get<{ job_id: number | null; kinds: ApprovalKind[] }>(`/api/org-chart/approvals${jobId ? `?job_id=${jobId}` : ''}`) })
/** Papers waiting on each person, 0 being the Master. Only for those who see the whole business. */
export const useWaitingCounts = (enabled: boolean) => useQuery({ queryKey: k('waiting', 'counts'), enabled, queryFn: () => get<Waiting>('/api/org-chart/waiting') })
export const useWaitingOn = (id: number, enabled: boolean) => useQuery({ queryKey: k('waiting', id), enabled, queryFn: async () => (await get<{ items: WaitingItem[] }>(`/api/org-chart/waiting?employee_id=${id}`)).items })

/** A post (whoever holds it) or one person's id. */
export type FlowStep = string | number
/** Who signs `kind` ('' for every paper) when `sender` (0 for everybody) sends it. */
export interface Flow { kind: string; sender: number; steps: FlowStep[] }
export interface Flows { flows: Flow[]; standard: FlowStep[]; /** Who signs a project's budget before the Master; `md` signs it last. */ budget_standard: FlowStep[]; md: number | null; posts: { code: string; label: string; holder: number | null }[]; kinds: { kind: string; label: string }[] }
export const useFlows = () => useQuery({ queryKey: k('flows'), queryFn: () => get<Flows>('/api/org-chart/flows') })
/** `needs`: who may not approve these yet. Nothing is saved until `give_right` says to let them. */
export const saveFlow = (b: { kind: string; sender: number; steps: FlowStep[] | null; move_waiting: boolean; give_right: boolean }) => put<{ saved: boolean; needs: string[]; message: string }>('/api/org-chart/flows', b)
export const setHeadOffice = (employee_id: number, on: boolean) => put<{ message: string }>('/api/org-chart/head-office', { employee_id, on })

export interface OrgChange { id: number; at: string; by: string; who: string; what: string; detail: string; person: number | null }
export const useOrgChanges = () => useQuery({ queryKey: k('changes'), queryFn: async () => (await get<{ changes: OrgChange[] }>('/api/org-chart/changes')).changes })

export const setProjectManager = (jobId: number, manager_id: number | null) => put<{ message: string }>(`/api/jobs/${jobId}/manager`, { manager_id })
