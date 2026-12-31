import { Fragment, useState, type ReactNode } from 'react'
import { ChevronDown, ChevronRight, Search } from 'lucide-react'
import { Button, Input } from '@/components/ui'
import type { PayrollPreview, PreviewRow, RunOverride } from '@/api/payroll'
import { formatINR } from '@/lib/utils'
import { rowId, type PayEdits } from './payEdits'
import { PersonPay } from './PersonPay'

type Figure = 'bonus' | 'overtime_hours' | 'hours_worked' | 'tax_amount' | 'advance_recovery' | 'paid_days'

/** Everybody's pay in one table, each figure HR may correct a box, and a name opening onto all that the net is made of.
 * Used for a run about to be made and for drafts already made. */
export function PayTable({ month, rows, warnings, pay, busy, onRecalculate, onStructure, left = [], onLeave, help, children }: {
  /** The pay month, for the days behind each person's pay. */
  month: string
  rows: PreviewRow[]; warnings: PayrollPreview['warnings']; pay: PayEdits; busy: boolean
  onRecalculate: (id: number) => void
  /** The person's own salary structure was just saved. */
  onStructure: (id: number) => void
  left?: number[]; onLeave?: (id: number) => void; help?: ReactNode; children: ReactNode
}) {
  const [opened, setOpened] = useState<number | null>(null)
  const [find, setFind] = useState('')
  const { edits, stale } = pay
  const type = (id: number, key: keyof RunOverride, v: string) => pay.change(id, { [key]: v === '' ? null : Number(v) })
  // A box left empty goes back to the worked-out figure once it is worked out again.
  const shown = (r: PreviewRow, key: Figure) => {
    const typed = edits[rowId(r)]?.[key]
    return (typed === undefined || (typed === null && !stale.includes(rowId(r))) ? r[key] : typed) ?? ''
  }
  const cell = (r: PreviewRow, key: Figure, max?: number, step?: number) => (
    <Input aria-label={`${key} for ${r.name}`} type="number" min="0" max={max} step={step} className="ml-auto h-8 w-[4.5rem] px-2 text-right" value={shown(r, key)} onChange={(e) => type(rowId(r), key, e.target.value)} />
  )
  // What is wrong, said once for everybody it is wrong with.
  const problems = new Map<string, string[]>()
  for (const w of warnings) if (!left.includes(w.payslip_id ?? w.employee_id ?? -1)) problems.set(w.reason, [...(problems.get(w.reason) ?? []), w.name])
  // The advance column is shown only when somebody here holds one.
  const anyClaims = rows.some((r) => r.reimbursement > 0)
  const anyAdvance = rows.some((r) => r.advance_balance > 0 || r.advance_recovery > 0)
  // The net stays in sight when the table is wider than the window.
  const pinned = onLeave ? '' : ' sticky right-0 bg-card'
  const wanted = find.trim().toLowerCase()
  const visible = wanted ? rows.filter((r) => `${r.name} ${r.number ?? ''}`.toLowerCase().includes(wanted)) : rows
  return (
    <div>
      {rows.length > 8 && (
        <div className="relative mb-2 max-w-xs">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label="Find a person" placeholder="Find a person" className="h-8 pl-8" value={find} onChange={(e) => setFind(e.target.value)} />
        </div>
      )}
      <div className={'overflow-auto ' + (opened === null ? 'max-h-[calc(92dvh-23rem)]' : 'max-h-[calc(92dvh-17rem)]')}>
        <table className="w-full whitespace-nowrap text-sm tabular-nums [&_td]:px-2 [&_td]:py-1.5 [&_th]:px-2 [&_th]:py-2 [&_th]:font-medium">
          <thead className="sticky top-0 z-10 bg-card text-left text-[12px] text-muted-foreground"><tr className="border-b border-border">
            <th>Person</th><th className="text-right">Paid days</th><th className="text-right">Bonus</th><th className="text-right">OT hrs</th><th className="text-right">Tax</th>{anyClaims && <th className="text-right" title="Approved expense claims paid with this salary: added to the net, not taxed">Claims</th>}{anyAdvance && <><th className="text-right" title="The salary advance they hold">Advance held</th><th className="text-right" title="Taken back from this month's pay; an adjustment receipt is written when the payslip is released">Recover</th></>}<th className="text-right">Gross</th><th className="text-right" title="Provident fund taken from their pay">PF</th><th className="text-right" title="ESI taken from their pay">ESI</th><th className="text-right" title="Professional tax">Prof. tax</th><th className={'text-right' + pinned}>Net</th>{onLeave && <th />}
          </tr></thead>
          <tbody>
            {!visible.length && <tr><td colSpan={20} className="py-6 text-center text-muted-foreground">Nobody by that name here.</td></tr>}
            {visible.map((r) => {
              const id = rowId(r)
              const out = left.includes(id)
              return (
                <Fragment key={id}>
                  <tr className={'border-b border-border/60 last:border-0 ' + (out ? 'opacity-40' : '')}>
                    <td className="font-medium">
                      <button type="button" className="flex items-start gap-1.5 text-left hover:text-primary" aria-expanded={opened === id} aria-label={`Pay of ${r.name}`} title="Every earning and deduction, and their salary structure" onClick={() => setOpened((o) => (o === id ? null : id))}>
                        {opened === id ? <ChevronDown className="mt-0.5 size-4 shrink-0" /> : <ChevronRight className="mt-0.5 size-4 shrink-0" />}
                        <span>{r.name}<span className="block text-[12px] font-normal text-muted-foreground">{[r.monthly_salary ? `${formatINR(r.monthly_salary)} a month` : 'No monthly salary', r.number, r.sent && 'emailed'].filter(Boolean).join(', ')}</span></span>
                      </button>
                    </td>
                    <td className="text-right">{r.paid_days === null
                      ? <span className="flex items-center justify-end gap-1.5">{cell(r, 'hours_worked')}<span className="w-20 text-left text-[12px] text-muted-foreground">hours</span></span>
                      : <span className="flex items-center justify-end gap-1.5">{cell(r, 'paid_days', r.working_days ?? undefined, 0.5)}<span className="w-20 text-left text-[12px] text-muted-foreground">of {r.working_days}{r.lop_days ? `, ${r.lop_days} LOP` : ''}</span></span>}</td>
                    <td>{cell(r, 'bonus')}</td><td>{cell(r, 'overtime_hours')}</td><td>{cell(r, 'tax_amount')}</td>
                    {anyClaims && <td className="text-right">{r.reimbursement > 0 ? formatINR(r.reimbursement) : '-'}</td>}
                    {anyAdvance && <><td className="text-right">{r.advance_balance > 0 ? formatINR(r.advance_balance) : '-'}</td><td className="text-right">{r.advance_balance > 0 || r.advance_recovery > 0 ? cell(r, 'advance_recovery', r.advance_balance) : '-'}</td></>}
                    <td className={'text-right ' + (stale.includes(id) ? 'text-muted-foreground' : '')}>{formatINR(r.gross_pay)}</td>
                    {[r.employee_pf, r.employee_esi, r.professional_tax].map((amount, i) => <td key={i} className="text-right text-muted-foreground">{amount ? formatINR(amount) : '-'}</td>)}
                    <td className={'text-right font-semibold' + pinned + ' ' + (stale.includes(id) ? 'text-muted-foreground' : '')}>{formatINR(r.net_pay)}</td>
                    {onLeave && <td className="text-right"><Button size="sm" variant="ghost" onClick={() => onLeave(id)}>{out ? 'Add back' : 'Leave out'}</Button></td>}
                  </tr>
                  {opened === id && !out && (
                    <tr className="border-b border-border/60"><td colSpan={20}>
                      <PersonPay row={r} month={month} extras={edits[id]?.extras ?? r.extras ?? []} stale={stale.includes(id)} busy={busy} onExtras={(extras) => pay.setExtras(r, extras)} onRecalculate={() => onRecalculate(id)} onStructure={() => onStructure(id)} />
                    </td></tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
      {opened === null && [...problems].map(([reason, who]) => <p key={reason} className="mt-2 text-[13px] text-warning">{who.join(', ')}: {reason}.</p>)}
      {opened === null && <p className="mt-2 text-[13px] text-muted-foreground">Gross is the monthly salary for the days paid, with bonus, overtime and add-ons. PF, ESI, professional tax and any other deductions come off it to leave the net. Paid days come from attendance: correct them for anybody who forgot to clock in, then press Recalculate.{anyAdvance ? ' An advance taken back comes off the net pay; the receipt that reduces the advance is written when the payslip is marked paid.' : ''}{help}</p>}
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">{children}</div>
    </div>
  )
}
