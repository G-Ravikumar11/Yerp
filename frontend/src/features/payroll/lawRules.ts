import type { StatRules } from '@/api/payroll'
import { inr } from './money'

/** What each deduction set by law is, in a few words, from the rules in force. */
export function inWords(r?: StatRules) {
  if (!r) return { pf: "By the month's PF rules", esi: "By the month's ESI rules", pt: 'By the state slab' }
  const { pf, esi } = r
  const top = pf.max_wage > 0 && pf.above === 'none' ? `, up to a wage of ${inr(pf.max_wage)}` : ''
  return {
    pf: `${pf.employee}% of basic pay${pf.min_percent > 0 ? ` (at least ${pf.min_percent}% of gross)` : ''}${top}`,
    esi: `${esi.employee}% of gross, for a salary up to ${inr(esi.salary_limit)}`,
    pt: 'By the state slab',
  }
}

const paise = (n: number) => Math.round((n + Number.EPSILON) * 100) / 100

/** The rules tried on one salary, for HR to see before saving. The payslips themselves are worked out by the server
 * (services/statutory.py), which this follows. */
export function tryRules(r: StatRules, salary: number, basicPercent: number, state: string) {
  const { pf, esi } = r
  const held = (wage: number, most: number) => (most > 0 ? Math.min(wage, most) : wage)
  const round = (n: number) => (pf.whole ? Math.floor(n + 0.5) : paise(n))
  const wage = Math.max((salary * basicPercent) / 100, (salary * pf.min_percent) / 100)
  const capped = held(wage, pf.max_wage)
  const employeeOn = pf.above === 'none' ? capped : wage
  const employer = round(((pf.above === 'both' ? wage : capped) * pf.employer) / 100)
  const covered = salary > 0 && salary <= esi.salary_limit
  const share = (rate: number) => (covered ? (esi.whole ? Math.ceil(paise((salary * rate) / 100)) : paise((salary * rate) / 100)) : 0)
  return {
    wage: paise(employeeOn), pf: round((employeeOn * pf.employee) / 100), employerPf: employer, pension: Math.min(round((held(employeeOn, pf.eps_max_wage) * pf.eps) / 100), employer),
    esi: share(esi.employee), employerEsi: share(esi.employer), pt: (r.pt[state] ?? []).find(([limit]) => limit === null || salary <= limit)?.[1] ?? 0,
  }
}
