import { useState } from 'react'
import { AlertTriangle } from 'lucide-react'
import { Button, Field, Input, Modal, Select } from '@/components/ui'
import { payKeys, previewPayroll, runPayroll, type PayrollPreview, type RunResult } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { plural, today } from '@/lib/format'
import { formatINR } from '@/lib/utils'
import { monthName, usePeriodChoice } from './period'
import { usePayEdits } from './payEdits'
import { PayTable } from './PayTable'

/** Payroll for every active person in one go, worked hours included. Anyone already paid for the period is skipped. */
export function RunPayrollModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="Run payroll for everyone" size="wide" description="Preview what each person will be paid. Open a name to see every earning and deduction, change their salary structure, or add something for this month. Then create the payslips. Anyone who already has one covering the period is skipped.">
      {open && <Form onClose={onClose} />}
    </Modal>
  )
}

function Form({ onClose }: { onClose: () => void }) {
  const { months, month, start, end, pickMonth, setStart, setEnd } = usePeriodChoice()
  const [payDate, setPayDate] = useState(today())
  const [result, setResult] = useState<RunResult | null>(null)
  const period = { period_start: start, period_end: end, pay_date: payDate }
  const [preview, setPreview] = useState<PayrollPreview | null>(null)
  const pay = usePayEdits()
  const [left, setLeft] = useState<number[]>([])      // people taken out of this run
  const ids = preview?.rows.filter((r) => !left.includes(r.employee_id)).map((r) => r.employee_id)
  const look = useAction(() => previewPayroll(period, ids, pay.sent()), {
    onSuccess: (r) => {
      // Somebody left out was not asked about: they keep the row they had.
      setPreview((was) => ({ ...r, rows: was ? was.rows.map((x) => r.rows.find((y) => y.employee_id === x.employee_id) ?? x) : r.rows }))
      pay.settled()
    },
  })
  // One person worked out again, without waiting for everybody.
  const one = useAction((id: number) => previewPayroll(period, [id], pay.sent([id])), {
    onSuccess: (r, id) => {
      setPreview((was) => was && ({ ...was, rows: was.rows.map((x) => (x.employee_id === id ? r.rows[0] ?? x : x)), warnings: [...was.warnings.filter((w) => w.employee_id !== id), ...r.warnings] }))
      pay.settled([id])
    },
  })
  const first = useAction(() => previewPayroll(period), { onSuccess: (r) => { setPreview(r); pay.clear(); setLeft([]) } })
  const run = useAction(() => runPayroll(period, ids, pay.sent()), {
    invalidate: [payKeys.all],
    success: (r) => `${plural(r.created.length, 'payslip')} created, net ${formatINR(r.total_net)}${r.skipped.length ? `; ${r.skipped.length} skipped (already paid for this period)` : ''}`,
    onSuccess: (r) => { if (r.warnings?.length) setResult(r); else onClose() },
  })
  if (preview && !result && !preview.rows.length) {
    return (
      <div>
        <p className="text-sm">{preview.skipped.length ? 'Everybody already has a payslip for these dates.' : 'There is nobody to pay for these dates.'}</p>
        {preview.skipped.length > 0 && <p className="mt-1 text-[13px] text-muted-foreground">To go through them together and correct them, close this and press Review drafts beside the month.</p>}
        <div className="mt-5 flex justify-end gap-2 border-t border-border pt-4"><Button variant="ghost" onClick={() => setPreview(null)}>Back</Button><Button onClick={onClose}>Close</Button></div>
      </div>
    )
  }
  if (preview && !result) {
    const live = preview.rows.filter((r) => !left.includes(r.employee_id))
    const waiting = pay.stale.filter((id) => !left.includes(id)).length
    const error = run.error || look.error || one.error
    return (
      <PayTable month={month} rows={preview.rows} warnings={preview.warnings} pay={pay} busy={one.isPending} onRecalculate={(id) => one.mutate(id)} onStructure={(id) => one.mutate(id)}
        left={left} onLeave={(id) => setLeft((l) => (l.includes(id) ? l.filter((x) => x !== id) : [...l, id]))} help={preview.skipped.length ? ` ${preview.skipped.length} skipped (already have a payslip for this period).` : ''}>
        {error && <p role="alert" className="text-[13px] text-danger">{error.message}</p>}
        <span className="mr-auto text-sm">{plural(live.length, 'payslip')}, net <strong>{formatINR(live.reduce((t, r) => t + r.net_pay, 0))}</strong>{waiting > 0 && <span className="text-warning"> - {plural(waiting, 'change')} not worked out yet</span>}</span>
        <Button variant="ghost" onClick={() => setPreview(null)}>Back</Button>
        <Button variant="outline" loading={look.isPending} onClick={() => look.mutate()}>Recalculate</Button>
        <Button loading={run.isPending} disabled={!live.length || waiting > 0} title={waiting > 0 ? 'Press Recalculate first, so you see what will be paid' : undefined} onClick={() => run.mutate()}>Create payslips</Button>
      </PayTable>
    )
  }
  if (result) {
    return (
      <div>
        <p className="mb-2 flex items-center gap-2 text-sm font-semibold"><AlertTriangle className="size-4 text-warning" /> Check these payslips before approving</p>
        <ul className="grid gap-1.5 text-sm">{result.warnings?.map((w) => <li key={w.number}><strong>{w.name}</strong> ({w.number}): {w.reason}</li>)}</ul>
        <p className="mt-2 text-[13px] text-muted-foreground">Open each one from the list and correct it.</p>
        <div className="mt-5 flex justify-end border-t border-border pt-4"><Button onClick={onClose}>Done</Button></div>
      </div>
    )
  }
  return (
    <div>
      <div className="grid gap-4 sm:grid-cols-2">
        {months.length > 0 && <Field label="Payroll of" htmlFor="pr-month"><Select id="pr-month" value={month} onChange={(e) => pickMonth(e.target.value)} options={months.map((m) => ({ value: m.month, label: monthName(m.month) }))} /></Field>}
        <Field label="Pay date" htmlFor="pr-pay"><Input id="pr-pay" type="date" value={payDate} onChange={(e) => setPayDate(e.target.value)} /></Field>
        <Field label="Period from" htmlFor="pr-start"><Input id="pr-start" type="date" value={start} onChange={(e) => setStart(e.target.value)} /></Field>
        <Field label="Period to" htmlFor="pr-end"><Input id="pr-end" type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></Field>
      </div>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {first.error && <p role="alert" className="mr-auto text-[13px] text-danger">{first.error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={first.isPending} disabled={!start || !end || !payDate} onClick={() => first.mutate()}>Preview payroll</Button>
      </div>
    </div>
  )
}
