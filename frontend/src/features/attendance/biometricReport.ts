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
}

/** What is wrong at the office, from the program's own report, in words for whoever looks after it.
 *  `lastArrived` is the newest punch Y ERP itself has from the machines: the program's "newest in the database" looks at
 *  the raw DeviceLogs tables, which an office reading AttendanceLogs left years ago, so the newer of the two is taken. */
export function officeProblems(r: OfficeReport | null | undefined, today = new Date(), lastArrived = ''): { tone: 'danger' | 'warning'; text: string }[] {
  if (!r) return []
  const out: { tone: 'danger' | 'warning'; text: string }[] = []
  if (r.error) out.push({ tone: 'danger', text: `It could not read the attendance database: ${r.error}` })
  const newest = [r.newest_in_db ?? '', lastArrived].sort().pop() ?? ''
  if (newest) {
    // Three days, so a Sunday off does not raise it on Monday morning before the first punch.
    const days = Math.floor((today.getTime() - new Date(newest.replace(' ', 'T')).getTime()) / 86_400_000)
    if (days >= 3)
      out.push({ tone: 'warning', text: `The attendance software (eTimeTrackLite) has saved no punch since ${formatDate(newest)} - it is not downloading from the machines. Open it on the office computer and get it downloading; punches then arrive here within a minute.` })
  }
  const off = r.clock_off_minutes
  if (off !== null && off !== undefined && Math.abs(off) > 10)
    out.push({ tone: 'warning', text: `The office computer's clock is ${Math.abs(off) >= 120 ? `${Math.round(Math.abs(off) / 60)} hours` : `${Math.abs(off)} minutes`} ${off > 0 ? 'ahead' : 'behind'}. Set its date and time right (and the machines' clocks with it).` })
  if (r.ahead > 0) out.push({ tone: 'warning', text: `${r.ahead} punch${r.ahead === 1 ? ' is' : 'es are'} dated after the office computer's clock - a machine's clock is fast. Set it right on the machine.` })
  if (r.detail) out.push({ tone: 'warning', text: `It read no punches from the last two days${r.account ? ` (running as ${r.account})` : ''}. What it sees: ${r.detail}` })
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
