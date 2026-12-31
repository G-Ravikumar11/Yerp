import { useState } from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { Button, Field, Input, NumField, Select, Skeleton } from '@/components/ui'
import { payKeys, resetPersonStructure, savePersonStructure, usePersonStructure, useStatutoryRules, type PersonStructure, type SalaryPart } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { formatINR } from '@/lib/utils'
import { inWords } from './lawRules'

const round = (n: number) => Math.round(n * 100) / 100

// One part to a row: name, how, the figure, what it comes to, basic pay, remove. On a phone they wrap instead.
const ROW = 'items-center gap-2 sm:grid-cols-[minmax(0,1fr)_10rem_6.5rem_7rem_5rem_2.25rem]'

/** What each part comes to in a full month: the balance takes what the other earnings leave of the salary. */
export function monthlyAmounts(parts: SalaryPart[], salary: number) {
  const own = parts.map((p) => (p.basis === 'percent' ? round((salary * p.percent) / 100) : p.basis === 'fixed' ? p.amount : 0))
  const named = parts.reduce((t, p, i) => t + (p.kind === 'earning' ? own[i]! : 0), 0)
  const rest = round(Math.max(0, salary - named))
  const balance = parts.findIndex((p) => p.kind === 'earning' && p.basis === 'balance')
  return { amounts: own.map((n, i) => (i === balance ? rest : n)), named: round(named), rest, hasBalance: balance >= 0 }
}

/** One person's own salary structure, kept from now on: the earnings the salary is split into and what is taken off each month. */
export function SalaryEditor({ employeeId, onSaved, onCancel }: { employeeId: number; onSaved: () => void; onCancel: () => void }) {
  const q = usePersonStructure(employeeId)
  if (q.error) return <p role="alert" className="text-[13px] text-danger">{q.error.message}</p>
  if (!q.data) return <Skeleton className="h-40 w-full" />
  if (!q.data.monthly) return <p className="text-[13px] text-muted-foreground">{q.data.name} is not paid by the month, so there is no salary to split up. Change how they are paid on their employee record.</p>
  return <Editor key={employeeId} data={q.data} onSaved={onSaved} onCancel={onCancel} />
}

function Editor({ data, onSaved, onCancel }: { data: PersonStructure; onSaved: () => void; onCancel: () => void }) {
  const [parts, setParts] = useState<SalaryPart[]>(data.parts)
  const [law, setLaw] = useState({ pf_enabled: data.pf_enabled, esi_enabled: data.esi_enabled, pt_enabled: data.pt_enabled })
  const [first, setFirst] = useState(0)               // a first salary, for somebody who has none
  const salary = data.salary || first
  const { amounts, named, rest, hasBalance } = monthlyAmounts(parts, salary)
  const words = inWords(useStatutoryRules().data?.rules)
  const over = salary > 0 && named > salary + 1
  const set = (i: number, patch: Partial<SalaryPart>) => setParts((all) => all.map((p, n) => (n === i ? { ...p, ...patch } : p)))
  const add = (kind: SalaryPart['kind']) => setParts((all) => [...all, { name: '', kind, basis: 'fixed', percent: 0, amount: 0, counts_as: kind === 'earning' ? 'allowance' : 'other' }])
  const done = { invalidate: [payKeys.all, ['people']], success: (r: { message: string }) => r.message, onSuccess: onSaved }
  const save = useAction(() => savePersonStructure(data.employee_id, { parts, ...law, ...(data.salary ? {} : { salary: first }) }), done)
  const reset = useAction(() => resetPersonStructure(data.employee_id), done)
  const error = save.error || reset.error

  const table = (kind: SalaryPart['kind'], title: string, addLabel: string) => (
    <section aria-label={title}>
      <h4 className="mb-2 text-[13px] font-semibold">{title}</h4>
      <div className="grid gap-1.5">
        {parts.some((p) => p.kind === kind) && (
          <div aria-hidden className={ROW + ' hidden text-[12px] text-muted-foreground sm:grid'}><span>Name</span><span>Worked out as</span><span /><span className="text-right">A month</span><span className="text-center" title="PF is worked on the parts ticked as basic pay">{kind === 'earning' ? 'Basic pay' : ''}</span><span /></div>
        )}
        {parts.map((p, i) => p.kind !== kind ? null : (
          <div key={i} className={ROW + ' flex flex-wrap sm:grid'}>
            <Input aria-label={`Name of ${kind} ${i + 1}`} placeholder="Name" className="h-8 min-w-32 flex-1 sm:min-w-0" value={p.name} onChange={(e) => set(i, { name: e.target.value })} />
            <div className="w-40 sm:w-auto"><Select aria-label={`How ${p.name || 'it'} is worked out`} value={p.basis} onChange={(e) => set(i, { basis: e.target.value as SalaryPart['basis'] })}
              options={[{ value: 'percent', label: '% of the salary' }, { value: 'fixed', label: 'Fixed amount' }, ...(kind === 'earning' ? [{ value: 'balance', label: 'The rest' }] : [])]} /></div>
            {p.basis === 'percent' && <NumField aria-label={`Percentage of ${p.name || 'it'}`} className="h-8 w-24 sm:w-full" value={p.percent} onValue={(n) => set(i, { percent: n })} />}
            {p.basis === 'fixed' && <NumField aria-label={`Monthly amount of ${p.name || 'it'}`} className="h-8 w-24 sm:w-full" value={p.amount} onValue={(n) => set(i, { amount: n })} />}
            {p.basis === 'balance' && <span className="hidden sm:block" />}
            <span className="ml-auto text-right text-[13px] tabular-nums sm:ml-0">{formatINR(amounts[i] ?? 0)}</span>
            {kind === 'earning'
              ? <label className="flex items-center justify-center gap-1 text-[12px] text-muted-foreground" title="PF is worked on the parts ticked as basic pay"><input type="checkbox" aria-label={`${p.name || 'It'} is basic pay`} className="size-4 accent-[var(--primary)]" checked={p.counts_as === 'basic'} onChange={(e) => set(i, { counts_as: e.target.checked ? 'basic' : 'allowance' })} /><span className="sm:hidden">Basic pay</span></label>
              : <span className="hidden sm:block" />}
            <Button size="sm" variant="ghost" className="text-danger" aria-label={`Remove ${p.name || 'this part'}`} onClick={() => setParts((all) => all.filter((_, n) => n !== i))}><Trash2 /></Button>
          </div>
        ))}
        {!parts.some((p) => p.kind === kind) && <p className="text-[13px] text-muted-foreground">None.</p>}
      </div>
      <Button size="sm" variant="outline" className="mt-2" onClick={() => add(kind)}><Plus /> {addLabel}</Button>
    </section>
  )
  const byLaw = (key: keyof typeof law, label: string, hint: string) => (
    <label className="flex items-start gap-2 text-[13px]">
      <input type="checkbox" className="mt-0.5 size-4 accent-[var(--primary)]" checked={law[key]} onChange={(e) => setLaw((x) => ({ ...x, [key]: e.target.checked }))} />
      <span>{label}<span className="block text-xs text-muted-foreground">{hint}</span></span>
    </label>
  )
  return (
    <div className="rounded-lg border border-border bg-card p-4">
      <p className="text-sm font-semibold">Salary structure of {data.name}{salary > 0 && `: ${formatINR(salary)} a month`}</p>
      <p className="mb-4 mt-0.5 text-[13px] text-muted-foreground">{data.own ? 'Their own structure.' : "They are on the company's structure. What you save here is their own from now on."} The amounts are for a full month.</p>
      {!data.salary && <div className="mb-4 max-w-56"><Field label="Monthly salary" htmlFor="se-salary" hint="They have none on their record yet."><NumField id="se-salary" value={first} onValue={setFirst} /></Field></div>}
      <div className="grid max-w-3xl gap-5">
        {table('earning', 'Earnings', 'Add an earning')}
        {table('deduction', 'Deductions every month', 'Add a deduction')}
        <section aria-label="Deductions set by law">
            <h4 className="mb-2 text-[13px] font-semibold">Deductions set by law</h4>
            <div className="grid gap-2 sm:grid-cols-3">
              {byLaw('pf_enabled', 'PF', words.pf)}
              {byLaw('esi_enabled', 'ESI', words.esi)}
              {byLaw('pt_enabled', 'Professional tax', 'By the state slab')}
            </div>
        </section>
      </div>
      {salary > 0 && (
        <p role="status" className={'mt-4 text-[13px] ' + (over ? 'text-danger' : 'text-muted-foreground')}>
          {over ? `The earnings come to ${formatINR(named)}, more than the salary. Lower one of them. For something on top of the salary, add it for the month instead.`
            : hasBalance || rest < 1 ? `The earnings come to the whole salary, ${formatINR(salary)}.`
            : `The earnings come to ${formatINR(named)}; the other ${formatINR(rest)} is paid as a Special allowance.`}
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-border pt-3">
        {error && <p role="alert" className="mr-auto text-[13px] text-danger">{error.message}</p>}
        {data.own && <Button size="sm" variant="ghost" loading={reset.isPending} onClick={() => reset.mutate()}>Use the company's structure</Button>}
        <Button size="sm" variant="ghost" onClick={onCancel}>Cancel</Button>
        <Button size="sm" loading={save.isPending} disabled={over || !salary} onClick={() => save.mutate()}>Save structure</Button>
      </div>
    </div>
  )
}
