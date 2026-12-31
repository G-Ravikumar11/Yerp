import { useEffect, useState } from 'react'
import { CalendarClock } from 'lucide-react'
import { Button, ConfirmDialog, Modal, Skeleton } from '@/components/ui'
import { payKeys, reviewMonth, useMonthReview, type PreviewRow } from '@/api/payroll'
import { plural } from '@/lib/format'
import { useAction } from '@/lib/mutate'
import { formatINR } from '@/lib/utils'
import { toast } from '@/stores/toast'
import { PayTable } from './PayTable'
import { rowId, usePayEdits } from './payEdits'
import { monthName } from './period'

/** What a row's pay is made of: a changed salary structure can move the parts and leave the net where it was. */
const madeOf = (r: PreviewRow) => JSON.stringify([r.earnings, r.deductions].map((l) => (l ?? []).map((x) => [x.name, x.basis, x.percent, x.amount].join()).sort()))

/** A draft month's payslips gone through together before it is approved: the same table as a run, saved back to the drafts. */
export function ReviewDraftsModal({ month, onClose }: { month: string | null; onClose: () => void }) {
  const [unsaved, setUnsaved] = useState(0)
  const [asking, setAsking] = useState(false)
  const leave = () => { setAsking(false); setUnsaved(0); onClose() }
  return (
    <Modal open={!!month} onOpenChange={(o) => { if (!o) { if (unsaved) setAsking(true); else onClose() } }} title={`Review ${month ? monthName(month) : ''} drafts`} size="wide"
      description="Every draft payslip of the month. Correct the paid days, bonus, overtime or tax, or open a name to see every earning and deduction, change their salary structure, or add something for this month. Nothing changes until you press Save.">
      {month && <Body key={month} month={month} onUnsaved={setUnsaved} />}
      <ConfirmDialog open={asking} onOpenChange={setAsking} title="Close without saving?" description={`${plural(unsaved, 'payslip')} changed here ${unsaved === 1 ? 'has' : 'have'} not been saved.`} confirmLabel="Close without saving" tone="danger" onConfirm={leave} />
    </Modal>
  )
}

function Body({ month, onUnsaved }: { month: string; onUnsaved: (n: number) => void }) {
  const q = useMonthReview(month)
  const pay = usePayEdits()
  // Rows worked out again since the drafts were read: shown in place of them, kept only once saved.
  const [worked, setWorked] = useState<Record<number, PreviewRow>>({})
  const [warned, setWarned] = useState<Record<number, string>>({})
  const shown = (r: PreviewRow) => worked[rowId(r)] ?? q.data?.rows.find((x) => rowId(x) === rowId(r))
  const take = (r: { rows: PreviewRow[]; warnings: { payslip_id?: number; reason: string }[] }) => {
    setWorked((w) => ({ ...w, ...Object.fromEntries(r.rows.map((x) => [rowId(x), x])) }))
    setWarned((w) => ({ ...w, ...Object.fromEntries(r.rows.map((x) => [rowId(x), r.warnings.find((y) => y.payslip_id === rowId(x))?.reason ?? ''])) }))
    pay.settled(r.rows.map(rowId))
  }
  const { touched } = pay
  const count = touched.length
  useEffect(() => { onUnsaved(count) }, [count, onUnsaved])
  const look = useAction((edits: ReturnType<typeof pay.sent>) => reviewMonth(month, edits, false), { onSuccess: take })
  // Everybody's days counted again; only the payslips it changes are left to save.
  const recount = useAction((edits: ReturnType<typeof pay.sent>) => reviewMonth(month, edits, false), {
    onSuccess: (r) => {
      const moved = r.rows.filter((x) => { const was = shown(x); return !was || was.working_days !== x.working_days || was.paid_days !== x.paid_days || was.net_pay !== x.net_pay || was.employer_pf !== x.employer_pf || was.employer_esi !== x.employer_esi || madeOf(was) !== madeOf(x) })
      if (!moved.length) return toast.brief('Every draft is already up to date')
      pay.changeAll(moved.map(rowId), { recount: true })
      take({ ...r, rows: moved })
      toast.success(`${plural(moved.length, 'payslip')} worked out again. Check them, then save.`)
    },
  })
  const save = useAction(() => reviewMonth(month, pay.sent(touched), true), { invalidate: [payKeys.all], success: (r) => r.message, onSuccess: (r) => { take(r); pay.clear() } })
  if (q.error) return <p role="alert" className="text-sm text-danger">{q.error.message}</p>
  if (!q.data) return <Skeleton className="h-64 w-full" />
  if (!q.data.rows.length) return <p className="text-sm text-muted-foreground">There are no draft payslips left to review in {monthName(month)}.</p>
  const rows = q.data.rows.map((r) => worked[rowId(r)] ?? r)
  const warnings = rows.flatMap((r) => {
    const reason = warned[rowId(r)] ?? q.data.warnings.find((w) => w.payslip_id === rowId(r))?.reason
    return reason ? [{ payslip_id: rowId(r), name: r.name, reason }] : []
  })
  const waiting = pay.stale.length
  const error = save.error || look.error || recount.error
  const countAgain = () => {
    const ids = rows.filter((r) => r.paid_days !== null).map(rowId)
    recount.mutate(Object.fromEntries(ids.map((id) => [id, { ...pay.sent([id])[id], recount: true }])))
  }
  const [offDays, offRules, offStructure] = [q.data.off_days ?? 0, q.data.off_rules ?? 0, q.data.off_structure ?? 0]
  const due = (offDays > 0 || offRules > 0 || offStructure > 0) && !touched.length
  return (
    <>
      {due && (
        <div role="status" className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-md bg-warning-soft p-3 text-[13px] text-warning">
          <div>
            {offDays > 0 && <p>{plural(offDays, 'payslip')} {offDays === 1 ? 'was' : 'were'} counted before the weekly off or a holiday changed.</p>}
            {offRules > 0 && <p>{plural(offRules, 'payslip')} {offRules === 1 ? 'does' : 'do'} not follow the PF, ESI and professional tax rules as they are now.</p>}
            {offStructure > 0 && <p>{plural(offStructure, 'payslip')} {offStructure === 1 ? 'was' : 'were'} made before the salary structure changed.</p>}
          </div>
          <Button size="sm" variant="outline" loading={recount.isPending} onClick={countAgain}><CalendarClock /> Work out again</Button>
        </div>
      )}
    <PayTable month={month} rows={rows} warnings={warnings} pay={pay} busy={look.isPending} onRecalculate={(id) => look.mutate(pay.sent([id]))}
      onStructure={(id) => { pay.change(id, { refill: true }); look.mutate({ [id]: { ...pay.sent([id])[id], refill: true } }) }}>
      {error && <p role="alert" className="text-[13px] text-danger">{error.message}</p>}
      <span className="mr-auto text-sm">{plural(rows.length, 'payslip')}, net <strong>{formatINR(rows.reduce((t, r) => t + r.net_pay, 0))}</strong>{count > 0 && <span className="text-warning"> - {plural(count, 'payslip')} changed, not saved{waiting > 0 ? '; press Recalculate to see the new pay' : ''}</span>}</span>
      {!due && <Button variant="ghost" loading={recount.isPending} title="On the days off, attendance, leave, salary structure and PF, ESI and tax rules as they are now" onClick={countAgain}><CalendarClock /> Work out again</Button>}
      <Button variant="outline" loading={look.isPending} disabled={!waiting} onClick={() => look.mutate(pay.sent(pay.stale))}>Recalculate</Button>
      <Button loading={save.isPending} disabled={!count || waiting > 0} title={waiting > 0 ? 'Press Recalculate first, so you see what will be paid' : undefined} onClick={() => save.mutate()}>Save changes</Button>
    </PayTable>
    </>
  )
}
