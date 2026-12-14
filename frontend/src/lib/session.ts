import { useQuery } from '@tanstack/react-query'
import { ApiError, api } from './api'
import { queryClient } from './query'

type SessionUser = {
  type: 'owner' | 'employee'
  name: string
  email: string
  company: string
  permissions: string[]
  employeeId: number | null
  roleLabel: string
  /** owner, admin or viewer for the company login; empty for staff. Only the owner is the Master. */
  teamRole: string
  /** The access level's code - 'ho_qs', 'planning_billing' and so on. 'owner' for the company login. */
  roleCode: string
  /** HO QS or HO Coordinator: they land on the HO portal rather than a site's day. */
  headOffice: boolean
  /** The MD: a staff login shown the Master's own menu and front page - the Command Center, no HO Portal, no "My work". */
  masterView?: boolean
  /** True for a role that keeps no attendance (the MD): no clock on their pages. */
  noClock?: boolean
  /** The department the owner has put this person in; staff see it on their own sign-in. */
  department: string
  /** Where this sign-in came from: the website, or the phone app (which changes less - see AppRight). */
  channel: 'web' | 'app'
  /** True in the app for everybody but the Master and the account's admins. */
  appLimited: boolean
  /** In the app, which of the four "Phone app" rights this person holds. Everything is true on the website. */
  appRights: Record<AppRight, boolean>
  /** Kept for attendance only: in the phone app they see the clock and their phone, nothing else. */
  attendanceOnly?: boolean
}

export type AppRight = 'app.site_edit' | 'app.approve' | 'app.download_pdf' | 'app.download_excel'
type AppFields = { channel?: string; app_limited?: boolean; app_rights?: Partial<Record<AppRight, boolean>> }
const ALL_RIGHTS: Record<AppRight, boolean> = { 'app.site_edit': true, 'app.approve': true, 'app.download_pdf': true, 'app.download_excel': true }

/** Who is signed in, as a key that tells two people on one phone apart. '' when nobody is, or it is not known yet. */
export function personKey(): string {
  const u = queryClient.getQueryData<SessionUser | null>(['session'])
  return u ? `${u.type}:${(u.email || '').toLowerCase()}` : ''
}

export function personName(): string {
  return queryClient.getQueryData<SessionUser | null>(['session'])?.name ?? ''
}

/** What the server said about the channel, as the screens use it. An older server says nothing: it is the website. */
function appFields(me: AppFields): Pick<SessionUser, 'channel' | 'appLimited' | 'appRights'> {
  return { channel: me.channel === 'app' ? 'app' : 'web', appLimited: !!me.app_limited, appRights: { ...ALL_RIGHTS, ...(me.app_rights ?? {}) } }
}

type OwnerMe = AppFields & { email: string; contact_name?: string; company_name?: string; role?: string }
type StaffMe = AppFields & {
  id: number
  email: string
  full_name?: string
  permissions?: string[]
  permission_role?: string
  permission_role_label?: string
  head_office?: boolean
  clocks_in?: boolean
  department?: string
  attendance_only?: boolean
}

/**
 * Who is signed in - the account holder, or a member of staff. The owner
 * answers first; a 401 there means try the staff session. Either failing is
 * simply "nobody", never an exception the screens have to handle.
 */
async function loadSession(): Promise<SessionUser | null> {
  const next = await resolveSession()
  // A different person than the one this device was holding data for: what was kept for the last one is not theirs to see.
  const before = queryClient.getQueryData<SessionUser | null>(['session'])
  if (before && (!next || before.type !== next.type || before.email !== next.email)) queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'session' })
  return next
}

// Staff are most of the people who sign in, and the owner's door answers them with a refusal first - a whole request
// before the app even starts. The door that worked last time is tried first; the other is still tried if it fails.
const DOOR_KEY = 'yerp-door'
const lastDoor = (): string => { try { return localStorage.getItem(DOOR_KEY) ?? '' } catch { return '' } }
const rememberDoor = (type: string) => { try { localStorage.setItem(DOOR_KEY, type) } catch { /* private window: nothing to remember */ } }

const asOwner = async (): Promise<SessionUser | null> => {
  try {
    const owner = await api<OwnerMe>('/api/client/me', { quiet: true })
    if (owner?.email) {
      return {
        type: 'owner',
        name: owner.contact_name || owner.email,
        email: owner.email,
        company: owner.company_name || '',
        permissions: [],
        employeeId: null,
        roleLabel: owner.role && owner.role !== 'owner' ? (owner.role === 'viewer' ? 'Viewer' : 'Admin') : 'Master',
        teamRole: owner.role || 'owner',
        roleCode: 'owner',
        headOffice: false,
        department: '',
        ...appFields(owner),
      }
    }
  } catch (e) {
    if (!(e instanceof ApiError) || e.status >= 500) throw e
  }
  return null
}

const asStaff = async (): Promise<SessionUser | null> => {
  try {
    const staff = await api<StaffMe>('/api/employee/auth/me', { quiet: true })
    if (staff?.email) {
      return {
        type: 'employee',
        name: staff.full_name || staff.email,
        email: staff.email,
        company: '',
        permissions: staff.permissions ?? [],
        employeeId: staff.id,
        roleLabel: staff.permission_role_label || 'Staff',
        teamRole: '',
        roleCode: staff.permission_role || 'staff',
        headOffice: !!staff.head_office,
        noClock: staff.clocks_in === false,
        masterView: (staff.permission_role || '') === MD_ROLE,
        department: staff.department ?? '',
        attendanceOnly: !!staff.attendance_only,
        ...appFields(staff),
      }
    }
  } catch (e) {
    if (!(e instanceof ApiError) || e.status >= 500) throw e
  }
  return null
}

/** The MD's access level. They see what the Master sees, laid out as the Master has it. */
export const MD_ROLE = 'md'

/** Whether this person gets a member of staff's menu (their own work, the HO portal) rather than the Master's. */
export function staffMenu(user: Pick<SessionUser, 'type' | 'masterView'> | null | undefined): boolean {
  return user?.type === 'employee' && !user.masterView
}

/** Rights a team member never gets, however much they otherwise can do. */
// Offer letters too: the server lets in the Master and staff given the Offer Letters card, never an invited team member.
const HR_AND_MASTER_ONLY = new Set(['payroll.manage', 'letters.view', 'letters.manage'])

async function resolveSession(): Promise<SessionUser | null> {
  const order = lastDoor() === 'employee' ? [asStaff, asOwner] : [asOwner, asStaff]
  for (const door of order) {
    const found = await door()
    if (found) { rememberDoor(found.type); return found }
  }
  return null
}

export function useSession() {
  const q = useQuery({ queryKey: ['session'], queryFn: loadSession, staleTime: 5 * 60_000, retry: false })
  const user = q.data ?? null

  /** "a|b" means either will do. The owner holds everything, including rights added later. The payroll right is the exception
   *  for a team member the Master has invited: payroll is HR's and the Master's alone, whatever role they were given. */
  const can = (permission: string) => {
    if (!user) return false
    if (user.type === 'owner') return user.teamRole === 'owner' || permission.split('|').some((p) => !HR_AND_MASTER_ONLY.has(p))
    return permission.split('|').some((p) => user.permissions.includes(p))
  }

  /**
   * In the phone app, whether this person may do what one of the four "Phone app" rights covers. Always true on the website,
   * and for the Master and admins in the app. The server enforces the same rules: this only keeps the buttons honest.
   */
  const appCan = (right: AppRight) => !user || user.channel !== 'app' || !user.appLimited || user.appRights[right]

  return {
    user,
    can,
    appCan,
    /** Signed in from the phone app. */
    isApp: user?.channel === 'app',
    isLoading: q.isPending,
    // Only an answer of "nobody" is signed out. No answer at all (no signal) is not.
    isAnonymous: q.isSuccess && !user,
    isOwner: user?.type === 'owner' && user.teamRole === 'owner',
    /** The Master, or a member of staff the Master gave this right: what used to be the Master's alone (Job Lock, deleting,
     *  the settings...). Never a colleague signed in as the company, as the server says. */
    masterOr: (permission: string) => (user?.type === 'owner' ? user.teamRole === 'owner' : !!user && permission.split('|').some((p) => user.permissions.includes(p))),
    /** The Master, or a staff login that holds HR's right: the people's ID numbers, their documents, payroll and the salary structure. */
    isHrOrMaster: user?.type === 'owner' ? user.teamRole === 'owner' : !!user?.permissions.includes('people.manage'),
    /** HO QS or HO Coordinator. */
    isHeadOffice: !!user?.headOffice,
    // A failed refresh with a person already known (offline, or the server restarting) is not
    // "could not reach the server" - the person is still there, and so is their data.
    error: user ? null : q.error,
  }
}

export function initials(name: string | undefined) {
  const parts = (name ?? '').trim().split(/\s+/).filter(Boolean)
  if (!parts.length) return '?'
  return ((parts[0][0] ?? '') + (parts.length > 1 ? (parts[parts.length - 1][0] ?? '') : '')).toUpperCase()
}
