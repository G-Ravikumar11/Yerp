import { formatDate } from '@/lib/format'

/** How the office biometric program's last run went, as it reported it (Y ERP keeps the last one). */
export interface OfficeReport {
  at: string
  /** It could not read the attendance database: why. */
  error: string
  source: string
  /** The newest punch in the attendance database: long ago means the attendance software is not downloading. */
  newest_in_db: string
  read: number
  /** Punches dated ahead of the office computer's clock (a machine's clock runs fast). */
  ahead: number
  /** Punches refused here (no number, or dated outside the window). */
  refused: number
  /** The office computer's clock against the server's, in minutes (+ ahead). */
  clock_off_minutes: number | null
  /** The Windows account the program ran as. */
  account?: string
  /** What it saw in the database when it read nothing: sign-in, language, column types, rows. */
  detail?: string
  /** From version 6: how many of the punches it read are today's. */
  today?: number | null
  /** From version 6: the attendance software's programs and services on that computer, or "none running". */
  software?: string
  /** From version 7, when it reads nothing recent: every attendance database the office SQL Servers show, with its newest
   *  punch - and "SWITCHED to ..." when the program moved to the live one by itself. */
  found?: string
  /** From version 8: what the sync signs in to the attendance database as, and whether a password like sa's is still kept. */
  login?: string
  /** From version 10: the machines read directly (when eTimeTrackLite is closed or behind), " | " between machines -
   *  "Office (82) 192.168.0.201: read 1520, newest 08 Dec 17:01, 3 not yet in eTimeTrackLite", or "...: could not read - why". */
  machines?: string
  /** How many machines answered when last read directly, and how many punches this run took from them that the database lacked. */
  machines_reached?: number
  direct?: number
}

/** The machines the sync could not read directly, from its report. */
export function unreadMachines(r: OfficeReport | null | undefined): string[] {
  return (r?.machines ?? '').split(' | ').filter((m) => /: (could not read|did not answer)/.test(m))
}

/** One thing wrong at the office; `stalled` when it means punches are not reaching Y ERP. */
export interface OfficeProblem { tone: 'danger' | 'warning'; text: string; stalled?: boolean }

/** From this hour on a working day, no punch yet today is something wrong, not people still on their way. */
export const WORKDAY_CHECK_HOUR = 11
/** In working hours, this long with no punch from any machine while eTimeTrackLite is closed is something wrong. */
export const QUIET_MINUTES = 60
const isoDay = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

/** What is wrong at the office, from the program's own report, in words for whoever looks after it.
 *  `lastArrived` is the newest punch Y ERP itself has from the machines: the program's "newest in the database" looks at
 *  the raw DeviceLogs tables, which an office reading AttendanceLogs left years ago, so the newer of the two is taken. */
export function officeProblems(r: OfficeReport | null | undefined, today = new Date(), lastArrived = ''): OfficeProblem[] {
  if (!r) return []
  const out: OfficeProblem[] = []
  // Version 10 reads the machines itself when eTimeTrackLite is closed: with every networked machine answering, a closed
  // eTimeTrackLite no longer stops punches, so it is not raised.
  const unread = unreadMachines(r)
  const selfRead = (r.machines_reached ?? 0) > 0 && unread.length === 0
  if (r.error) out.push({ tone: 'danger', text: `It could not read the attendance database: ${r.error}` })
  const newest = [r.newest_in_db ?? '', lastArrived].sort().pop() ?? ''
  if (newest) {
    // Three days, so a Sunday off does not raise it on Monday morning before the first punch.
    const days = Math.floor((today.getTime() - new Date(newest.replace(' ', 'T')).getTime()) / 86_400_000)
    if (days >= 3)
      out.push({ tone: 'warning', stalled: true, text: `The attendance software (eTimeTrackLite) has saved no punch since ${formatDate(newest)} - it is not downloading from the machines. Open it on the office computer and get it downloading; punches then arrive here within a minute.` })
    // A working day (Monday to Saturday) past 11:00 with not one punch: the office has been in for hours, so the
    // attendance software has stopped collecting - no need to wait three days to say so.
    else if (today.getDay() !== 0 && today.getHours() >= WORKDAY_CHECK_HOUR && newest.slice(0, 10) < isoDay(today))
      out.push({ tone: 'warning', stalled: true, text: `No punch has come in today - the newest is from ${formatDate(newest)} ${newest.slice(11, 16)}. ${
        r.software === 'none running'
          ? 'Nothing of the attendance software (eTimeTrackLite) is open on the computer the sync runs on, and none of its services runs there. Open eTimeTrackLite where the office uses it, check the machines show as connected and download the logs; punches arrive here within a minute.'
          : `Unless the office is closed today, the attendance software (eTimeTrackLite) on the office server has stopped collecting from the machines. Open it there, check the machines show as connected and download the logs; punches then arrive here within a minute.${r.software ? ` On the server now: ${r.software}.` : ''}`}` })
    // Punches came today, then stopped for an hour of the working day while eTimeTrackLite is closed on the server: the
    // machines keep the punches and nothing collects them (8 Dec 2026: none after 15:45, the office still punching at 17:00).
    else if (r.software === 'none running' && !selfRead && lastArrived && today.getDay() !== 0 && today.getHours() >= 9 && today.getHours() < 20) {
      const quiet = Math.floor((today.getTime() - new Date(lastArrived.replace(' ', 'T')).getTime()) / 60_000)
      if (quiet >= QUIET_MINUTES)
        out.push({ tone: 'warning', stalled: true, text: `No punch has come in since ${lastArrived.slice(11, 16)} (${quiet >= 120 ? `${Math.floor(quiet / 60)} hours` : `${quiet} minutes`}), and eTimeTrackLite is closed on the office server - the machines keep their punches until it collects them. On the server, open eTimeTrackLite, download the logs, and leave it running with its automatic download on. When leaving Remote Desktop, close its window (disconnect) instead of signing out: signing out closes eTimeTrackLite too.` })
    }
  }
  if (unread.length > 0)
    out.push({ tone: 'warning', text: `The sync could not read ${unread.length === 1 ? 'this machine' : 'these machines'} directly: ${unread.join('; ')}. Check ${unread.length === 1 ? 'it is' : 'they are'} switched on and reachable from the office server, and that the address and comm key eTimeTrackLite has for ${unread.length === 1 ? 'it' : 'them'} are right. Until then ${unread.length === 1 ? 'its' : 'their'} punches arrive only when eTimeTrackLite downloads them.` })
  const off = r.clock_off_minutes
  if (off !== null && off !== undefined && Math.abs(off) > 10)
    out.push({ tone: 'warning', text: `The office computer's clock is ${Math.abs(off) >= 120 ? `${Math.round(Math.abs(off) / 60)} hours` : `${Math.abs(off)} minutes`} ${off > 0 ? 'ahead' : 'behind'}. Set its date and time right (and the machines' clocks with it).` })
  if (r.ahead > 0) out.push({ tone: 'warning', text: `${r.ahead} punch${r.ahead === 1 ? ' is' : 'es are'} dated after the office computer's clock - a machine's clock is fast. Set it right on the machine.` })
  if (r.login && /still kept/.test(r.login))
    out.push({ tone: 'warning', text: `The sync still signs in with ${r.login.split(' - ')[0]}, and that password is kept on the office server in config.ini: ${r.login.split(' - ').slice(1).join(' - ')}. Run SETUP.bat as administrator there to give the sync read-only access of its own.` })
  if (r.found)
    out.push({ tone: 'warning', stalled: !r.found.startsWith('SWITCHED'), text: r.found.startsWith('SWITCHED')
      ? `The sync found the database eTimeTrackLite writes to now and moved to it by itself: ${r.found.slice(12)}`
      : `Attendance databases the sync can see on the office server, with each one's newest punch: ${r.found}${
        /no access\): [^|]*etime/i.test(r.found)
          ? ' - an eTimeTrackLite database is there that the sync is not allowed to read. On the server, right-click SETUP.bat and Run as administrator: it finds the database with the newest punches and gives the sync access to it.'
          : ''}` })
  if (r.detail) out.push({ tone: 'warning', stalled: true, text: `It read no punches from the last two days${r.account ? ` (running as ${r.account})` : ''}. What it sees: ${r.detail}` })
  if (r.refused > 0) out.push({ tone: 'warning', text: `${r.refused} punch${r.refused === 1 ? ' was' : 'es were'} refused: no number on it, or dated more than 10 minutes ahead or 120 days back.` })
  return out
}

/** True when the name the attendance system gave a punch shares no word with the person it was counted for - most likely
 *  somebody else's punch (a shared number, or "0"). Either name missing: no doubt raised. */
export function namesDiffer(machineName: string | null | undefined, person: string | null | undefined): boolean {
  const words = (s: string | null | undefined) => new Set((s ?? '').toLowerCase().replace(/[^a-z ]/g, ' ').split(' ').filter((w) => w.length > 1))
  const a = words(machineName), b = words(person)
  if (a.size === 0 || b.size === 0) return false
  for (const w of a) if (b.has(w)) return false
  return true
}

/** An unmatched number found by a search over its number or the machine's name for the person: "sati" finds SATISH and
 *  SATHISH (the h is ignored), "800043" or "0800043" finds that number. */
export function unmatchedFound(u: { biometric_id: string; name: string }, search: string): boolean {
  const s = search.trim().toLowerCase()
  if (!s) return true
  const loose = (t: string) => t.toLowerCase().replace(/h/g, '').replace(/\s+/g, ' ')
  const digits = s.replace(/^0+/, '')
  if (/^\d+$/.test(s)) return u.biometric_id.replace(/^0+/, '').includes(digits || '0')
  return loose(u.name).includes(loose(s)) || u.biometric_id.toLowerCase().includes(s)
}

/* --- Filters on the Biometric tab ---------------------------------------- */

export type When = '' | 'today' | 'yesterday' | 'week' | 'older'
export type PeopleShow = '' | 'punched' | 'none' | 'differs' | 'nonumber'
export type NumbersShow = '' | 'named' | 'unnamed' | 'suggested'
export interface BioFilters {
  /** A number, a name or an employee code. */
  text: string
  /** A machine's number, or '' for any. */
  machine: string
  /** A site's id, 'office' for machines with no site, or '' for any. */
  site: string
  /** When the last punch was. */
  when: When
  people: PeopleShow
  numbers: NumbersShow
}
export const NO_FILTERS: BioFilters = { text: '', machine: '', site: '', when: '', people: '', numbers: '' }
export const filtering = (f: BioFilters) => Object.values(f).some(Boolean)

interface MachineAt { device_code: string; job_id: number | null }
const dayOf = (at: string) => at.slice(0, 10)
const before = (day: string, n: number) => {
  const d = new Date(day + 'T12:00:00')
  d.setDate(d.getDate() - n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

/** A punch at `at` (or none) against the "Last punch" choice, `today` being YYYY-MM-DD. */
export function inWhen(at: string | null | undefined, when: When, today: string): boolean {
  if (!when) return true
  const d = at ? dayOf(at) : ''
  if (when === 'older') return !d || d < before(today, 6)
  if (!d) return false
  if (when === 'today') return d === today
  if (when === 'yesterday') return d === before(today, 1)
  return d >= before(today, 6)
}

/** Machines at the chosen site: 'office' is those with no site. */
function atSite(code: string, site: string, machines: MachineAt[]) {
  if (!site) return true
  const m = machines.find((x) => x.device_code === code)
  const job = m?.job_id ?? null
  return site === 'office' ? job === null : String(job) === site
}

export function machineShown(d: MachineAt & { last_punch_at: string }, f: BioFilters, today: string, machines: MachineAt[]) {
  if (f.machine && d.device_code !== f.machine) return false
  if (!atSite(d.device_code, f.site, machines)) return false
  return inWhen(d.last_punch_at, f.when, today)
}

export function numberShown(u: { biometric_id: string; name: string; last: string; devices?: string[]; suggestion: unknown }, f: BioFilters, today: string, machines: MachineAt[]) {
  const used = u.devices ?? []
  if (f.machine && !used.includes(f.machine)) return false
  if (f.site && !used.some((c) => atSite(c, f.site, machines))) return false
  if (!inWhen(u.last, f.when, today)) return false
  if (f.numbers === 'named' && !u.name.trim()) return false
  if (f.numbers === 'unnamed' && u.name.trim()) return false
  if (f.numbers === 'suggested' && !u.suggestion) return false
  return unmatchedFound(u, f.text)
}

export function personShown(p: { name: string; employee_code: string; biometric_id: string; last_punch?: { at: string; name: string; device: string } | null }, f: BioFilters, today: string, machines: MachineAt[]) {
  const lp = p.last_punch ?? null
  if (f.machine && lp?.device !== f.machine) return false
  if (f.site && !(lp && atSite(lp.device, f.site, machines))) return false
  if (!inWhen(lp?.at, f.when, today)) return false
  if (f.people === 'punched' && !lp) return false
  if (f.people === 'none' && lp) return false
  if (f.people === 'differs' && !(lp && namesDiffer(lp.name, p.name))) return false
  if (f.people === 'nonumber' && p.biometric_id.trim()) return false
  const t = f.text.trim().toLowerCase()
  if (!t) return true
  const digits = t.replace(/^0+/, '')
  return p.name.toLowerCase().includes(t) || p.employee_code.toLowerCase().includes(t)
    || (!!digits && p.biometric_id.replace(/^0+/, '').includes(digits)) || (!!lp && lp.name.toLowerCase().includes(t))
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
/** A punch time as people say it: "Today 09:08", "Yesterday 17:43", "5 Dec 17:43"; '' for none. */
export function spoken(at: string | null | undefined, today: string): string {
  if (!at) return ''
  const day = at.slice(0, 10)
  const time = at.slice(11, 16)
  if (day === today) return `Today ${time}`
  if (day === before(today, 1)) return `Yesterday ${time}`
  const [y, m, d] = day.split('-').map(Number)
  return `${d} ${MONTHS[m - 1] ?? ''}${y !== Number(today.slice(0, 4)) ? ` ${y}` : ''} ${time}`.trim()
}
