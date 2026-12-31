import { Button, Modal } from '@/components/ui'
import { emailPayslip, payKeys } from '@/api/payroll'
import { useAction } from '@/lib/mutate'
import { formatDate } from '@/lib/format'
import { dayMonthYear, monthName } from './period'

export interface SendTarget {
  id: number
  number: string
  name: string
  email?: string | null
  month?: string
  period_start: string
  period_end: string
  status: string
  /** The day it was last sent; empty when it never was. */
  sent: string
  /** False when its month is not approved yet. Left out where that is not known: the server decides. */
  canSend?: boolean
}

/** Asks before one person's payslip is emailed to them: who, which month, which address. Where it cannot go it says why, and has nothing to send. */
export function SendPayslip({ target: t, onClose }: { target: SendTarget | null; onClose: () => void }) {
  const mail = useAction((id: number) => emailPayslip(id), { invalidate: [payKeys.all], onSuccess: onClose })
  if (!t) return null
  const month = t.month ? monthName(t.month) : `${dayMonthYear(t.period_start)} to ${dayMonthYear(t.period_end)}`
  const email = (t.email ?? '').trim()
  const blocked = t.status === 'Void' ? 'This payslip is void, so it cannot be sent.'
    : t.canSend === false ? `Payroll for ${month} is not approved yet. Approve the month, then send the payslip.`
    : !email ? `${t.name} has no email address, so nothing can be sent. Add one to their employee record first.`
    : ''
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="sm" title={blocked ? 'This payslip cannot be sent' : t.sent ? `Send ${t.number} again?` : `Send ${t.number}?`} description={blocked || `Only ${t.name} gets it, with the payslip attached as a PDF.`}
      footer={blocked ? <Button onClick={onClose}>Close</Button> : <>
        <Button variant="ghost" onClick={onClose}>Not now</Button>
        <Button loading={mail.isPending} onClick={() => mail.mutate(t.id)}>{t.sent ? 'Send again' : 'Send payslip'}</Button>
      </>}>
      {!blocked && (
        <div className="text-sm">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2">
            <dt className="text-muted-foreground">Employee</dt><dd className="font-medium">{t.name}</dd>
            <dt className="text-muted-foreground">Pay month</dt><dd className="font-medium">{month}</dd>
            <dt className="text-muted-foreground">Goes to</dt><dd className="break-all font-medium">{email}</dd>
          </dl>
          {t.sent && <p role="status" className="mt-4 rounded-lg bg-muted/50 p-3 text-[13px]">Already sent on {formatDate(t.sent)}. This sends it once more.</p>}
        </div>
      )}
    </Modal>
  )
}
