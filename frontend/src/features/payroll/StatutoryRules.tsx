import { useState } from 'react'
import { Pencil, Plus, Trash2 } from 'lucide-react'
import { Badge, Button, ConfirmDialog, Field, NumField, Select, Skeleton, Tabs } from '@/components/ui'
import { payKeys, removeStatutoryRules, saveStatutoryRules, useStatutoryRules, type RulesOverview, type RulesVersion, type StatRules } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { formatINR } from '@/lib/utils'
import { inWords, tryRules } from './lawRules'
import { inr } from './money'
import { monthName } from './period'

/** The PF, ESI and professional tax rules, which the law changes from time to time: what they are now, what they were, and
 * the form that writes new ones from a month on. */
export function StatutoryRules({ mayChange }: { mayChange: boolean }) {
  const q = useStatutoryRules()
  const [editing, setEditing] = useState(false)
  const [removing, setRemoving] = useState<RulesVersion | null>(null)
  const remove = useAction((month: string) => removeStatutoryRules(month), { invalidate: [payKeys.all], success: (r) => r.message, onSuccess: () => setRemoving(null) })
  if (q.error) return null
  if (!q.data?.rules) return <Skeleton className="mt-6 h-32 w-full" />
  const d = q.data
  const words = inWords(d.rules)
  return (
    <section aria-label="PF, ESI and professional tax rules" className="mt-6 border-t border-border pt-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div><h3 className="text-sm font-semibold">PF, ESI and professional tax rules</h3><p className="text-[13px] text-muted-foreground">Used for the {monthName(d.month)} payroll. When the law changes, write the new rules from the month they start.</p></div>
        {mayChange && !editing && d.can_start_from.length > 0 && <Button size="sm" variant="outline" onClick={() => setEditing(true)}><Pencil /> Change the rules</Button>}
      </div>
      {editing ? <Form data={d} onClose={() => setEditing(false)} /> : (
        <>
          <dl className="mt-3 grid gap-2 text-[13px] sm:grid-cols-[9rem_1fr]">
            <dt className="font-medium">PF, employee</dt><dd>{words.pf}</dd>
            <dt className="font-medium">PF, employer</dt><dd>{d.rules.pf.employer}%, of which {d.rules.pf.eps}% is pension on a wage up to {d.rules.pf.eps_max_wage > 0 ? inr(d.rules.pf.eps_max_wage) : 'any amount'}</dd>
            <dt className="font-medium">ESI</dt><dd>{words.esi}; the employer pays {d.rules.esi.employer}%</dd>
            <dt className="font-medium">Professional tax</dt><dd>{d.states.map((s) => <span key={s.code} className="block">{s.name}: {(d.rules.pt[s.code] ?? []).map(([limit, tax], i, all) => (limit === null ? `above ${all[i - 1]?.[0] ? inr(all[i - 1]![0]!) : 'that'} ${inr(tax)}` : `up to ${inr(limit)} ${tax ? inr(tax) : 'nil'}`)).join(', ')}</span>)}</dd>
          </dl>
          <ul aria-label="Every version of the rules" className="mt-4 divide-y divide-border rounded-lg border border-border text-[13px]">
            {[...d.versions].reverse().map((v) => (
              <li key={v.from_month || 'before'} className="flex items-center gap-3 px-3 py-2">
                <span className="w-36 shrink-0 font-medium">{v.from_month ? `From ${monthName(v.from_month)}` : 'Before that'}</span>
                <span className="min-w-0 flex-1 text-muted-foreground">PF {inWords(v.rules).pf}</span>
                <Badge tone={v.own ? 'info' : 'neutral'}>{v.own ? 'Yours' : 'Government'}</Badge>
                {mayChange && v.can_remove && <Button size="sm" variant="ghost" className="text-danger" aria-label={`Remove the rules from ${monthName(v.from_month)}`} onClick={() => setRemoving(v)}><Trash2 /></Button>}
              </li>
            ))}
          </ul>
        </>
      )}
      <ConfirmDialog open={!!removing} onOpenChange={(o) => !o && setRemoving(null)} title={`Remove your rules from ${removing ? monthName(removing.from_month) : ''}?`} description="Those months go back to the rules before them. Payslips already made keep their amounts until they are worked out again." confirmLabel="Remove them" tone="danger" loading={remove.isPending} onConfirm={() => { if (removing) remove.mutate(removing.from_month) }} />
    </section>
  )
}

function Form({ data, onClose }: { data: RulesOverview; onClose: () => void }) {
  const [month, setMonth] = useState(data.suggested_from)
  // What a month's rules are now: the latest version at or before it. The form starts from them, for whichever month is chosen.
  const at = (m: string) => data.versions.filter((v) => v.from_month <= m).at(-1)?.rules ?? data.rules
  const [r, setR] = useState<StatRules>(() => structuredClone(at(data.suggested_from)))
  const choose = (m: string) => { if (JSON.stringify(r) === JSON.stringify(at(month))) setR(structuredClone(at(m))); setMonth(m) }
  const [state, setState] = useState(data.states[0]?.code ?? 'TS')
  const [salary, setSalary] = useState(72000)
  const [basic, setBasic] = useState(40)
  const pf = (patch: Partial<StatRules['pf']>) => setR((x) => ({ ...x, pf: { ...x.pf, ...patch } }))
  const esi = (patch: Partial<StatRules['esi']>) => setR((x) => ({ ...x, esi: { ...x.esi, ...patch } }))
  const slabs = r.pt[state] ?? []
  const setSlabs = (next: StatRules['pt'][string]) => setR((x) => ({ ...x, pt: { ...x.pt, [state]: next } }))
  const save = useAction(() => saveStatutoryRules(month, r), { invalidate: [payKeys.all], success: (x) => x.message, onSuccess: onClose })
  const t = tryRules(r, salary, basic, state)
  return (
    <div className="mt-4 rounded-lg border border-border p-4">
      <div className="max-w-64"><Field label="From the payroll of" htmlFor="sr-month" hint="Earlier months keep the rules they had."><Select id="sr-month" value={month} onChange={(e) => choose(e.target.value)} options={data.can_start_from.map((m) => ({ value: m, label: monthName(m) }))} /></Field></div>

      <h4 className="mb-3 mt-5 text-sm font-semibold">Provident Fund (PF)</h4>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Employee pays (%)" htmlFor="sr-pfe"><NumField id="sr-pfe" value={r.pf.employee} onValue={(n) => pf({ employee: n })} /></Field>
        <Field label="Employer pays (%)" htmlFor="sr-pfr"><NumField id="sr-pfr" value={r.pf.employer} onValue={(n) => pf({ employer: n })} /></Field>
        <Field label="Maximum wage (₹)" htmlFor="sr-max" hint="PF counts the wage up to this. 0 for no maximum."><NumField id="sr-max" value={r.pf.max_wage} onValue={(n) => pf({ max_wage: n })} /></Field>
        <Field label="Minimum (% of gross)" htmlFor="sr-min" hint="PF counts at least this much of the pay, even if basic is less. 0 for no minimum."><NumField id="sr-min" value={r.pf.min_percent} onValue={(n) => pf({ min_percent: n })} /></Field>
        <Field label="Pension share (%)" htmlFor="sr-eps" hint="Out of what the employer pays."><NumField id="sr-eps" value={r.pf.eps} onValue={(n) => pf({ eps: n })} /></Field>
        <Field label="Pension maximum wage (₹)" htmlFor="sr-epsmax"><NumField id="sr-epsmax" value={r.pf.eps_max_wage} onValue={(n) => pf({ eps_max_wage: n })} /></Field>
        <Field label="Pay above the maximum" htmlFor="sr-above" className="sm:col-span-2"><Select id="sr-above" value={r.pf.above} onChange={(e) => pf({ above: e.target.value as StatRules['pf']['above'] })} options={[{ value: 'none', label: 'No PF on it' }, { value: 'employee', label: 'Only the employee pays PF on it' }, { value: 'both', label: 'Employee and employer both pay PF on it' }]} /></Field>
      </div>
      <label className="mt-3 flex items-center gap-2 text-[13px]"><input type="checkbox" className="size-4 accent-[var(--primary)]" checked={r.pf.whole} onChange={(e) => pf({ whole: e.target.checked })} /> Round PF to the nearest rupee</label>

      <h4 className="mb-3 mt-6 text-sm font-semibold">ESI</h4>
      <div className="grid gap-4 sm:grid-cols-3">
        <Field label="Employee pays (%)" htmlFor="sr-ee"><NumField id="sr-ee" value={r.esi.employee} onValue={(n) => esi({ employee: n })} /></Field>
        <Field label="Employer pays (%)" htmlFor="sr-er"><NumField id="sr-er" value={r.esi.employer} onValue={(n) => esi({ employer: n })} /></Field>
        <Field label="Salary limit (₹ a month)" htmlFor="sr-el" hint="Nobody on a higher salary has ESI."><NumField id="sr-el" value={r.esi.salary_limit} onValue={(n) => esi({ salary_limit: n })} /></Field>
      </div>
      <label className="mt-3 flex items-center gap-2 text-[13px]"><input type="checkbox" className="size-4 accent-[var(--primary)]" checked={r.esi.whole} onChange={(e) => esi({ whole: e.target.checked })} /> Round ESI up to the next rupee</label>

      <h4 className="mb-3 mt-6 text-sm font-semibold">Professional tax, a month</h4>
      <Tabs label="State" value={state} onChange={setState} items={data.states.map((s) => ({ value: s.code, label: s.name }))} />
      <div className="mt-3 grid max-w-md gap-2">
        <div aria-hidden className="grid grid-cols-[1fr_1fr_2.25rem] gap-2 text-[12px] text-muted-foreground"><span>Gross pay up to (₹)</span><span>Tax a month (₹)</span><span /></div>
        {slabs.map(([limit, tax], i) => (
          <div key={i} className="grid grid-cols-[1fr_1fr_2.25rem] items-center gap-2">
            {limit === null && i === slabs.length - 1 ? <span className="text-[13px] text-muted-foreground">Above that</span>
              : <NumField aria-label={`Slab ${i + 1}: gross up to`} placeholder="Gross up to" className="h-8" value={limit ?? 0} onValue={(n) => setSlabs(slabs.map((s, k) => (k === i ? [n, s[1]] : s)))} />}
            <NumField aria-label={`Slab ${i + 1}: tax`} placeholder="Tax" className="h-8" value={tax} onValue={(n) => setSlabs(slabs.map((s, k) => (k === i ? [s[0], n] : s)))} />
            {i < slabs.length - 1 ? <Button size="sm" variant="ghost" className="text-danger" aria-label={`Remove slab ${i + 1}`} onClick={() => setSlabs(slabs.filter((_, k) => k !== i))}><Trash2 /></Button> : <span />}
          </div>
        ))}
        <Button size="sm" variant="outline" className="justify-self-start" onClick={() => setSlabs([...slabs.slice(0, -1), [(slabs.at(-2)?.[0] ?? 0) + 5000, 0], ...slabs.slice(-1)])}><Plus /> Add a slab</Button>
      </div>

      <div role="status" aria-label="Tried on a salary" className="mt-6 rounded-lg bg-muted/50 p-3 text-[13px]">
        <div className="mb-2 flex flex-wrap items-center gap-2"><span className="font-medium">Try it on a salary of</span><NumField aria-label="Salary to try" className="h-8 w-28" value={salary} onValue={setSalary} /><span>with basic at</span><NumField aria-label="Basic to try" className="h-8 w-16" value={basic} onValue={setBasic} /><span>%, for a full month:</span></div>
        <p>PF is worked on {formatINR(t.wage)}: the employee pays <strong>{formatINR(t.pf)}</strong>, the employer {formatINR(t.employerPf)} (pension {formatINR(t.pension)}).</p>
        <p>ESI: {t.esi ? <>the employee pays <strong>{formatINR(t.esi)}</strong>, the employer {formatINR(t.employerEsi)}</> : 'none'}. Professional tax <strong>{formatINR(t.pt)}</strong>.</p>
      </div>
      <p className="mt-3 text-[13px] text-muted-foreground">Draft payslips already made keep their amounts until you press Work out again in Review drafts. Check new rules with your accountant or PF consultant.</p>
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-border pt-3">
        {save.error && <p role="alert" className="mr-auto text-[13px] text-danger">{save.error.message}</p>}
        <Button size="sm" variant="ghost" onClick={onClose}>Cancel</Button>
        <Button size="sm" loading={save.isPending} disabled={!month} onClick={() => save.mutate()}>Save rules</Button>
      </div>
    </div>
  )
}
