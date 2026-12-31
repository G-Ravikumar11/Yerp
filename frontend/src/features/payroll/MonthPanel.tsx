import { useEffect, useState } from 'react'
import { Download, ListChecks, Lock, LockOpen } from 'lucide-react'
import { Badge, Button, ConfirmDialog, Field, Input, Select } from '@/components/ui'
import { BANK_LAYOUTS, EXPORTS, exportUrl, monthTone, moveMonth, payKeys, redraftMonth, reopenMonth, reworkMonth, usePayrollMonths, type ExportKind, type MonthStatus, type PayrollMonth } from '@/api/payroll'
import { ledgerKeys, useAccounts } from '@/api/ledger'
import { apiUrl } from '@/lib/api'
import { fileNameFor } from '@/lib/download'
import { today } from '@/lib/format'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatINR } from '@/lib/utils'
import { toast } from '@/stores/toast'
import { dayMonthYear, monthName as label } from './period'
import { ReviewDraftsModal } from './ReviewDraftsModal'

/** The next step from each status, what its button says, and what to warn about before taking it. */
const NEXT: Partial<Record<MonthStatus, { action: 'approve' | 'pay' | 'lock'; button: string; title: string; warn: string }>> = {
  Draft: { action: 'approve', button: 'Approve month', title: 'Approve', warn: "Staff can see their payslips once the month is approved. If emailing on approval is switched on, everybody's payslip goes out now." },
  Approved: { action: 'pay', button: 'Mark month paid', title: 'Mark as paid', warn: 'Every payslip in the month is marked paid, and the salaries are entered in the bank book as one payment. Do not enter them again as a voucher.' },
  Paid: { action: 'lock', button: 'Lock month', title: 'Lock', warn: 'Nothing in a locked month can be created, changed or deleted until the Master reopens it.' },
}

/**
 * Fetches an export and saves it. Fetched rather than linked so a refusal (somebody with no IFSC, say) is read and shown
 * instead of opening as a page of JSON; saved through a link the phone app already knows how to hand to its share sheet.
 * Answers with the server's reason when it refused.
 */
async function fetchExport(url: string): Promise<{ ok: true } | { ok: false; status: number; detail: string }> {
  const res = await fetch(apiUrl(url), { credentials: 'include' })
  if (!res.ok) {
    let detail = 'That file could not be made.'
    try { detail = String(((await res.json()) as { detail?: unknown }).detail ?? detail) } catch { /* not JSON */ }
    return { ok: false, status: res.status, detail }
  }
  const href = URL.createObjectURL(await res.blob())
  const a = document.createElement('a')
  a.href = href
  a.download = fileNameFor(null, res.headers.get('content-disposition'), url)
  a.click()
  setTimeout(() => URL.revokeObjectURL(href), 10_000)
  const left = Number(res.headers.get('X-Rows-Left-Out') || 0)
  if (left > 0) toast.info(`${left} ${left === 1 ? 'person was' : 'people were'} left out of the file.`)
  return { ok: true }
}

/** Where a month's payroll stands, the button for its next step, and its bank and statutory files. */
export function MonthPanel() {
  const q = usePayrollMonths()
  const { can, masterOr } = useSession()
  const canManage = can('payroll.manage')
  const months = q.data ?? []
  const [month, setMonth] = useState('')
  useEffect(() => { if (!month && months.length) setMonth(months[0].month) }, [months, month])
  const m: PayrollMonth | undefined = months.find((x) => x.month === month)
  const [confirming, setConfirming] = useState(false)
  const [reopening, setReopening] = useState(false)
  const [redrafting, setRedrafting] = useState(false)
  const [reworking, setReworking] = useState(false)
  const [reviewing, setReviewing] = useState(false)
  const [refused, setRefused] = useState<{ kind: ExportKind; detail: string } | null>(null)
  const [busy, setBusy] = useState<ExportKind | null>(null)
  // The bank's layout for the salary file, and the account the salary goes out of (the ICICI and Axis layouts name it).
  const accounts = useAccounts()
  const [bank, setBank] = useState('csv')
  const [account, setAccount] = useState('')
  // The payment itself, asked for when the month is marked paid; the account starts as the one the bank file was made for.
  const [paidFrom, setPaidFrom] = useState<string | null>(null)
  const [paidOn, setPaidOn] = useState(today())
  const [utr, setUtr] = useState('')
  const from = paidFrom ?? account
  const banks = (accounts.data ?? []).filter((a) => a.kind !== 'Cash')

  const next = m ? NEXT[m.status] : undefined
  const move = useAction(() => moveMonth(next!.action, month, next!.action === 'pay' ? { account_id: Number(from) || null, paid_on: paidOn, reference: utr.trim() } : undefined), {
    invalidate: [payKeys.all, ledgerKeys.all, ['money'], ['dashboard']], success: (r) => r.message || 'Saved', onSuccess: (r) => { setConfirming(false); setUtr(''); if (r.emails?.skipped?.length) toast.info(`No email address for: ${r.emails.skipped.join(', ')}`) },
  })
  const reopen = useAction((reason: string) => reopenMonth(month, reason), {
    invalidate: [payKeys.all], success: (r) => r.message || 'Reopened', onSuccess: () => setReopening(false),
  })

  const redraft = useAction(() => redraftMonth(month), {
    invalidate: [payKeys.all], success: (r) => r.message,
    onSuccess: (r) => { setRedrafting(false); if (r.kept.length) toast.info(`Left as they were: ${r.kept.map((x) => `${x.name} (${x.reason})`).join(', ')}`) },
  })

  const rework = useAction(() => reworkMonth(month), {
    invalidate: [payKeys.all], success: (r) => r.message,
    onSuccess: (r) => { setReworking(false); if (r.kept.length) toast.info(`Left as they were: ${r.kept.map((x) => `${x.name} (${x.reason})`).join(', ')}`) },
  })

  const download = async (kind: ExportKind, allowIncomplete = false) => {
    setBusy(kind)
    try {
      const r = await fetchExport(exportUrl(kind, month, allowIncomplete, { bank, accountId: Number(account) || 0 }))
      if (r.ok) setRefused(null)
      // Somebody's details are missing: say who, and offer the file without them.
      else if (r.status === 400 && /cannot go in the file/.test(r.detail)) setRefused({ kind, detail: r.detail })
      else toast.error(r.detail)
    } catch {
      toast.error('That file could not be downloaded. Check the connection and try again.')
    } finally {
      setBusy(null)
    }
  }

  if (!months.length) return null
  return (
    <section aria-label="Month" className="mb-4 rounded-lg border border-border bg-card px-4 py-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="w-44"><Select aria-label="Month" value={month} onChange={(e) => setMonth(e.target.value)} options={months.map((x) => ({ value: x.month, label: label(x.month) }))} /></div>
        {m && <Badge tone={monthTone(m.status)} dot>{m.status === 'Locked' ? <><Lock className="size-3" /> Locked</> : m.status}</Badge>}
        {m && <span className="text-[13px] text-muted-foreground">{m.payslips ?? 0} payslip{m.payslips === 1 ? '' : 's'}, net {formatINR(m.net_pay ?? 0)}</span>}
        {m?.period_start && <span className="text-[13px] text-muted-foreground">{dayMonthYear(m.period_start)} to {dayMonthYear(m.period_end)}</span>}
        <div className="ml-auto flex flex-wrap gap-2">
          {m?.status === 'Draft' && canManage && (m.payslips ?? 0) > 0 && <Button size="sm" variant="outline" onClick={() => setReviewing(true)}><ListChecks /> Review drafts</Button>}
          {next && <Button size="sm" onClick={() => setConfirming(true)}>{next.button}</Button>}
          {m?.status === 'Locked' && masterOr('payroll.reopen') && <Button size="sm" variant="outline" onClick={() => setReopening(true)}><LockOpen /> Reopen month</Button>}
        </div>
      </div>
      {m && canManage && (m.off_dates ?? 0) > 0 && (
        <div role="status" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md bg-warning-soft p-3 text-[13px] text-warning">
          <p>{m.off_dates === 1 ? '1 draft payslip was' : `${m.off_dates} draft payslips were`} made for other dates than {dayMonthYear(m.period_start)} to {dayMonthYear(m.period_end)}.</p>
          <Button size="sm" variant="outline" onClick={() => setRedrafting(true)}>Make them again</Button>
        </div>
      )}
      {m && canManage && (m.off_salary ?? 0) > 0 && !(m.off_dates ?? 0) && (
        <div role="status" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md bg-warning-soft p-3 text-[13px] text-warning">
          <p>{m.off_salary === 1 ? '1 draft payslip does' : `${m.off_salary} draft payslips do`} not come to the salary on the employee's record for the days paid.</p>
          <Button size="sm" variant="outline" onClick={() => setReworking(true)}>Work them out again</Button>
        </div>
      )}
      {m && canManage && ((m.off_days ?? 0) > 0 || (m.off_rules ?? 0) > 0 || (m.off_structure ?? 0) > 0) && !(m.off_dates ?? 0) && (
        <div role="status" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-md bg-warning-soft p-3 text-[13px] text-warning">
          <p>{(m.off_days ?? 0) > 0 && `${m.off_days === 1 ? '1 payslip was' : `${m.off_days} payslips were`} counted before the weekly off or a holiday changed. `}{(m.off_rules ?? 0) > 0 && `${m.off_rules === 1 ? '1 payslip does' : `${m.off_rules} payslips do`} not follow the PF, ESI and professional tax rules as they are now. `}{(m.off_structure ?? 0) > 0 && `${m.off_structure === 1 ? '1 payslip was' : `${m.off_structure} payslips were`} made before the salary structure changed. `}Open Review drafts and press Work out again before approving.</p>
          <Button size="sm" variant="outline" onClick={() => setReviewing(true)}>Review drafts</Button>
        </div>
      )}
      {m?.status === 'Locked' && <p className="mt-2 text-[13px] text-muted-foreground">Locked{m.locked_by ? ` by ${m.locked_by}` : ''}{m.locked_at ? ` on ${m.locked_at.slice(0, 10)}` : ''}. {masterOr('payroll.reopen') ? '' : 'Only the Master, or whoever the Master allows, can reopen it.'}</p>}
      {m?.reopen_reason && m.status !== 'Locked' && <p className="mt-2 text-[13px] text-muted-foreground">Reopened by {m.reopened_by} on {m.reopened_at.slice(0, 10)}: {m.reopen_reason}</p>}
      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-border pt-3">
        <span className="mr-1 text-[13px] text-muted-foreground">Files for {month ? label(month) : 'the month'}:</span>
        {EXPORTS.map((x) => <Button key={x.kind} size="sm" variant="outline" loading={busy === x.kind} disabled={!month || !!busy} onClick={() => download(x.kind)}><Download /> {x.label}</Button>)}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <span className="mr-1 text-[13px] text-muted-foreground">NEFT bank file layout:</span>
        <div className="w-60"><Select aria-label="Bank file layout" value={bank} onChange={(e) => setBank(e.target.value)} options={BANK_LAYOUTS} /></div>
        <div className="w-52"><Select aria-label="Salary paid from" value={account} onChange={(e) => setAccount(e.target.value)} placeholder="Paid from (account)" options={banks.map((a) => ({ value: a.id, label: a.name }))} /></div>
      </div>
      {refused && (
        <div role="alert" className="mt-3 rounded-md bg-warning-soft p-3 text-[13px] text-warning">
          <p>{refused.detail}</p>
          <div className="mt-2 flex gap-2">
            <Button size="sm" variant="outline" loading={busy === refused.kind} onClick={() => download(refused.kind, true)}>Download without them</Button>
            <Button size="sm" variant="ghost" onClick={() => setRefused(null)}>Close</Button>
          </div>
        </div>
      )}
      {next && <ConfirmDialog open={confirming} onOpenChange={setConfirming} title={`${next.title} ${label(month)}?`} description={next.warn} confirmLabel={next.button} loading={move.isPending} onConfirm={() => move.mutate()}>
        {next.action === 'pay' && (
          <div className="grid gap-4">
            <Field label="Paid from" htmlFor="salary-account">
              <Select id="salary-account" value={from} onChange={(e) => setPaidFrom(e.target.value)} placeholder="Not recorded against an account" options={(accounts.data ?? []).map((a) => ({ value: a.id, label: `${a.name} (${a.kind})` }))} />
            </Field>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Paid on" htmlFor="salary-date"><Input id="salary-date" type="date" value={paidOn} onChange={(e) => setPaidOn(e.target.value)} /></Field>
              <Field label="Bank reference (UTR)" htmlFor="salary-utr"><Input id="salary-utr" value={utr} onChange={(e) => setUtr(e.target.value)} /></Field>
            </div>
          </div>
        )}
      </ConfirmDialog>}
      <ReviewDraftsModal month={reviewing ? month : null} onClose={() => setReviewing(false)} />
      <ConfirmDialog open={reworking} onOpenChange={setReworking} title={`Work out ${month ? label(month) : 'the month'}'s payslips again?`} description="Each one is brought to the employee's full salary for its paid days. The days, overtime, bonus, advance and amounts typed for a component such as HRA stay; PF, ESI and tax are worked out again, except a tax amount typed by hand." confirmLabel="Work them out again" loading={rework.isPending} onConfirm={() => rework.mutate()} />
      <ConfirmDialog open={redrafting} onOpenChange={setRedrafting} title={`Make ${month ? label(month) : 'the month'}'s payslips again?`} description={`The drafts made for other dates are replaced with new ones for ${dayMonthYear(m?.period_start)} to ${dayMonthYear(m?.period_end)}, with new numbers. Bonus, advance taken back and notes are kept; anything else typed on them is worked out again.`} confirmLabel="Make them again" loading={redraft.isPending} onConfirm={() => redraft.mutate()} />
      <ConfirmDialog open={reopening} onOpenChange={setReopening} title={`Reopen ${month ? label(month) : 'the month'}?`} description="It goes back to Paid, so its payslips can be corrected. The reason is kept in the audit log." confirmLabel="Reopen month" tone="danger"
        reason={{ label: 'Why is it being reopened?', placeholder: 'For example: wrong PF on two payslips', required: true }} loading={reopen.isPending} onConfirm={(reason) => reopen.mutate(reason)} />
    </section>
  )
}
