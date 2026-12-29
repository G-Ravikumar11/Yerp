import { Plus, Trash2 } from 'lucide-react'
import { Button, Input, NumField } from '@/components/ui'
import type { PayExtra } from '@/api/payroll'

/** Rows HR left empty are not sent. */
export const filled = (rows: PayExtra[]) => rows.filter((x) => x.name.trim() || x.amount)

/** Add-ons and deductions for one payslip alone: on top of the salary, or off it, by name. */
export function Extras({ rows, onChange, who }: { rows: PayExtra[]; onChange: (rows: PayExtra[]) => void; who: string }) {
  const set = (i: number, patch: Partial<PayExtra>) => onChange(rows.map((x, n) => (n === i ? { ...x, ...patch } : x)))
  return (
    <div>
      <div className="grid gap-2">
        {rows.map((x, i) => (
          <div key={i} className="flex flex-wrap items-center gap-2">
            <span className={'w-full shrink-0 text-[12px] font-medium sm:w-20 ' + (x.kind === 'earning' ? 'text-success' : 'text-danger')}>{x.kind === 'earning' ? '+ Add-on' : '- Deduction'}</span>
            <Input aria-label={`${x.kind === 'earning' ? 'Add-on' : 'Deduction'} ${i + 1} for ${who}`} placeholder={x.kind === 'earning' ? 'What for, e.g. Site incentive' : 'What for, e.g. Uniform'} className="h-8 w-full sm:w-auto sm:min-w-0 sm:flex-1" value={x.name} onChange={(e) => set(i, { name: e.target.value })} />
            <NumField aria-label={`Amount of ${x.name || (x.kind === 'earning' ? 'the add-on' : 'the deduction')} for ${who}`} className="h-8 w-28" value={x.amount} onValue={(n) => set(i, { amount: n })} />
            <Button size="sm" variant="ghost" className="text-danger" aria-label={`Remove ${x.name || 'this row'}`} onClick={() => onChange(rows.filter((_, n) => n !== i))}><Trash2 /></Button>
          </div>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button size="sm" variant="outline" onClick={() => onChange([...rows, { name: '', kind: 'earning', amount: 0 }])}><Plus /> Add-on</Button>
        <Button size="sm" variant="outline" onClick={() => onChange([...rows, { name: '', kind: 'deduction', amount: 0 }])}><Plus /> Deduction</Button>
      </div>
    </div>
  )
}
