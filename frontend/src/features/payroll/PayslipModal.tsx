import { useEffect, useState } from 'react'
import { Download, Mail, Printer, SlidersHorizontal } from 'lucide-react'
import { Badge, Button, ConfirmDialog, Modal, NumField, Skeleton } from '@/components/ui'
import { deletePayslip, markPaid, payKeys, payslipFile, payslipTone, reapplyStructure, reopenPayslip, savePaidDays, refillPayslip, savePayslipExtras, savePayslipLines, usePayslip, type PayExtra, type PayLine } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { formatDate } from '@/lib/format'
import { formatINR } from '@/lib/utils'
import { Extras, filled } from './Extras'
import { payslipHtml, printPayslip } from './print'
import { SalaryEditor } from './SalaryEditor'
import { SendPayslip } from './SendPayslip'

export function PayslipModal({ id, canSend, onClose }: { id: number | null; canSend?: boolean; onClose: () => void }) {
  const q = usePayslip(id)
  const p = q.data
  const [deleting, setDeleting] = useState(false)
  const [sending, setSending] = useState(false)
  // The amounts on the payslip's own lines, as they are being typed.
  const [amounts, setAmounts] = useState<Record<number, number>>({})
  useEffect(() => { setAmounts(Object.fromEntries((p?.lines ?? []).map((l) => [l.id, l.amount]))) }, [p])
  const [days, setDays] = useState<number | null>(null)      // paid days being typed; null is the payslip's own
  const [extras, setExtras] = useState<PayExtra[] | null>(null)      // the month's add-ons being typed; null is the payslip's own
  const [structure, setStructure] = useState(false)
  useEffect(() => { setDays(null); setExtras(null) }, [p])
  const own = (p?.lines ?? []).filter((l) => l.basis === 'once').map(({ name, kind, amount }) => ({ name, kind, amount }))
  // Changing one earning moves the balance the other way, so the earnings still come to what they did.
  const balance = p?.lines?.find((l) => l.kind === 'earning' && l.basis === 'balance')
  const type = (line: PayLine, n: number) => setAmounts((a) => {
    const next = { ...a, [line.id]: n }
    if (balance && line.kind === 'earning' && line.id !== balance.id) {
      const earned = (p?.lines ?? []).filter((l) => l.kind === 'earning')
      const others = earned.filter((l) => l.id !== balance.id).reduce((t, l) => t + (next[l.id] ?? l.amount), 0)
      next[balance.id] = Math.max(0, Math.round((earned.reduce((t, l) => t + l.amount, 0) - others) * 100) / 100)
    }
    return next
  })
  const refresh = { invalidate: [payKeys.all] }
  const pay = useAction(() => markPaid(id as number), { ...refresh, success: 'Marked as paid' })
  const reopen = useAction(() => reopenPayslip(id as number), { ...refresh, success: 'Payslip reopened' })
  const saveLines = useAction(() => savePayslipLines(id as number, (p?.lines ?? []).map((l) => ({ id: l.id, amount: amounts[l.id] ?? l.amount }))), { ...refresh, success: 'Amounts saved' })
  const saveDays = useAction(() => savePaidDays(id as number, days as number), { ...refresh, success: (r) => `Paid days saved, net ${formatINR(r.net_pay)}` })
  const net = (r: { net_pay: number }) => `Saved, net ${formatINR(r.net_pay)}`
  const saveExtras = useAction(() => savePayslipExtras(id as number, filled(extras ?? [])), { ...refresh, success: net })
  const rework = useAction(() => refillPayslip(id as number), { ...refresh, success: net })
  const refill = useAction(() => reapplyStructure(id as number), { ...refresh, success: 'Brought up to date with the salary structure' })
  const remove = useAction((force: boolean) => deletePayslip(id as number, force), { invalidate: [['payroll', 'list']], success: 'Payslip deleted', onSuccess: () => { setDeleting(false); onClose() } })
  return (
    <Modal open={id !== null} onOpenChange={(o) => !o && onClose()} title={p ? `Payslip ${p.number}` : 'Payslip'} description={p ? `${p.employee.full_name} - ${formatDate(p.period_start)} to ${formatDate(p.period_end)}` : undefined} size="xl">
      {!p ? <Skeleton className="h-64 w-full" /> : (
        <div>
          <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
            <Badge tone={payslipTone(p.status)} dot>{p.status}</Badge>
            {p.sent && <Badge tone="info">Emailed {formatDate(p.sent)}</Badge>}
            <span className="text-muted-foreground">{p.employee.job_title}{p.employee.department_name && ` - ${p.employee.department_name}`} - pay date {formatDate(p.pay_date) || 'not set'}</span>
          </div>
          {!!p.reimbursement && (
            <p role="status" className="mb-3 rounded-lg bg-muted/50 p-3 text-[13px]">
              Expense claims paid with this salary: <strong>{formatINR(p.reimbursement)}</strong>, added to the net pay and not taxed
              {p.reimbursed_claims?.length ? ` (${p.reimbursed_claims.map((c) => c.number).join(', ')})` : ''}. {p.status === 'Paid' ? 'The claims were settled when this payslip was marked paid.' : 'They are marked settled when this payslip is marked paid.'}
            </p>
          )}
          {!!p.advance_recovery && (
            <p role="status" className="mb-3 rounded-lg bg-muted/50 p-3 text-[13px]">
              Salary advance taken back: <strong>{formatINR(p.advance_recovery)}</strong>. {p.advance_entry_id ? 'The adjustment receipt that reduces their advance was written when this payslip was marked paid.' : 'The adjustment receipt that reduces their advance is written when this payslip is marked paid.'}
            </p>
          )}
          <iframe title={`Payslip ${p.number}`} srcDoc={payslipHtml(p)} className="h-[620px] w-full rounded-lg border border-border bg-white" />
          {!!p.working_days && p.status !== 'Paid' && (
            <section aria-label="Paid days" className="mt-5 flex flex-wrap items-end gap-3 rounded-lg border border-border p-4">
              <div className="mr-auto max-w-md">
                <h3 className="text-sm font-semibold">Paid days</h3>
                <p className="mt-1 text-[13px] text-muted-foreground">Out of {p.working_days} working days{p.lop_days ? `, with ${p.lop_days} days of loss of pay` : ''}. Correct them if a clock-in was missed: the salary, PF, ESI and tax are worked out again.</p>
              </div>
              <label className="text-[13px]"><span className="mb-1 block text-muted-foreground">Days to pay</span><NumField aria-label="Days to pay" className="w-28" value={days ?? p.paid_days ?? 0} onValue={setDays} /></label>
              <Button loading={saveDays.isPending} disabled={days === null || days === p.paid_days} onClick={() => saveDays.mutate()}>Save days</Button>
            </section>
          )}
          {!p.lines?.length && p.status !== 'Paid' && p.employee_id && (
            <section aria-label="Salary structure" className="mt-5 rounded-lg border border-border p-4">
              {structure ? <SalaryEditor employeeId={p.employee_id} onCancel={() => setStructure(false)} onSaved={() => { setStructure(false); rework.mutate() }} /> : (
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="max-w-md text-[13px] text-muted-foreground">This payslip was not made from a monthly salary. Give them one, and it is worked out for the days they came.</p>
                  <Button variant="outline" onClick={() => setStructure(true)}><SlidersHorizontal /> Change salary structure</Button>
                </div>
              )}
            </section>
          )}
          {!!p.lines?.length && p.status !== 'Paid' && (
            <section aria-label="Only for this month" className="mt-5 rounded-lg border border-border p-4">
              <h3 className="text-sm font-semibold">Add-ons and deductions, only for this month</h3>
              <p className="mb-3 mt-1 text-[13px] text-muted-foreground">On top of the salary, or off it. PF, ESI and tax are worked out again.</p>
              <Extras rows={extras ?? own} onChange={setExtras} who={p.employee.full_name} />
              <div className="mt-3 flex flex-wrap justify-end gap-2">
                {!structure && <Button variant="outline" onClick={() => setStructure(true)}><SlidersHorizontal /> Change salary structure</Button>}
                <Button loading={saveExtras.isPending} disabled={extras === null} onClick={() => saveExtras.mutate()}>Save add-ons</Button>
              </div>
              {structure && p.employee_id && <div className="mt-4"><SalaryEditor employeeId={p.employee_id} onCancel={() => setStructure(false)} onSaved={() => { setStructure(false); rework.mutate() }} /></div>}
            </section>
          )}
          {!!p.lines?.length && p.status !== 'Paid' && (
            <section aria-label="Pay components" className="mt-5 rounded-lg border border-border p-4">
              <h3 className="text-sm font-semibold">Pay components</h3>
              <p className="mb-3 mt-1 text-[13px] text-muted-foreground">Worked out from the salary structure when this payslip was made. {balance ? `An amount typed on another earning comes out of ${balance.name}, so the pay still comes to the salary. To pay more, raise ${balance.name} itself.` : 'Type the ones that have no formula, or change any amount, then save.'}</p>
              <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
                {p.lines.filter((l) => l.basis !== 'once').map((l) => (
                  <label key={l.id} className="block text-[13px]">
                    <span className="mb-1 block text-muted-foreground">{l.name} <span className="text-[11px]">({l.kind === 'earning' ? 'earning' : 'deduction'}{l.basis === 'percent' ? `, ${l.percent}%` : l.basis === 'balance' ? ', the rest' : l.basis === 'fixed' ? ', fixed' : l.basis === 'once' ? ', this month' : ', typed'})</span></span>
                    <NumField aria-label={l.name} value={amounts[l.id] ?? l.amount} onValue={(n) => type(l, n)} />
                  </label>
                ))}
              </div>
              <div className="mt-4 flex flex-wrap justify-end gap-2">
                <Button variant="ghost" loading={refill.isPending} onClick={() => refill.mutate()}>Fill again from the structure</Button>
                <Button loading={saveLines.isPending} onClick={() => saveLines.mutate()}>Save amounts</Button>
              </div>
            </section>
          )}
          <div className="mt-5 flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">
            <Button variant="ghost" className="mr-auto text-danger" onClick={() => setDeleting(true)}>Delete</Button>
            <Button variant="outline" onClick={() => printPayslip(p)}><Printer /> Print</Button>
            <Button variant="outline" asChild><a href={payslipFile(p.id, 'pdf')}><Download /> PDF</a></Button>
            <Button variant="outline" asChild><a href={payslipFile(p.id, 'xlsx')}><Download /> Excel</a></Button>
            {p.status !== 'Void' && <Button variant="outline" onClick={() => setSending(true)}><Mail /> {p.sent ? 'Send again' : 'Send to employee'}</Button>}
            {p.status === 'Paid' ? <Button variant="outline" loading={reopen.isPending} onClick={() => reopen.mutate()}>Reopen</Button> : <Button loading={pay.isPending} onClick={() => pay.mutate()}>Mark as paid</Button>}
          </div>
          <SendPayslip target={sending ? { ...p, name: p.employee.full_name, email: p.employee.email, canSend } : null} onClose={() => setSending(false)} />
          <ConfirmDialog open={deleting} onOpenChange={setDeleting} title={`Delete ${p.number}?`} description={p.status === 'Paid' ? 'This payslip is marked as paid. Deleting it anyway removes the record of that payment.' : 'The payslip is removed.'} confirmLabel="Delete it" tone="danger" loading={remove.isPending} onConfirm={() => remove.mutate(p.status === 'Paid')} />
        </div>
      )}
    </Modal>
  )
}
