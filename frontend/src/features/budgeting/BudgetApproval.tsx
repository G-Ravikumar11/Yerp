import { useState } from 'react'
import { AlertTriangle, Check, CornerUpLeft, Lock, Save, Send } from 'lucide-react'
import { Badge, Button, Card, ConfirmDialog } from '@/components/ui'
import { approvalKeys, decide } from '@/api/approvals'
import { budgetKey, saveBudgetSettings, sendBudget, type Budget, type BudgetApprovalState, type BudgetSettings } from '@/api/budgeting'
import { useAction } from '@/lib/mutate'
import { formatDate, plural } from '@/lib/format'
import { cn, compactINR, formatINR } from '@/lib/utils'

const when = (at: string) => (at ? `${formatDate(at)}${at.length >= 16 ? `, ${at.slice(11, 16)}` : ''}` : '')

function badge(a: BudgetApprovalState): { tone: 'neutral' | 'warning' | 'danger' | 'success'; label: string } {
  if (a.status === 'SUBMITTED') return { tone: 'warning', label: 'Waiting for approval' }
  if (a.status === 'SENT_BACK') return { tone: 'danger', label: 'Sent back' }
  if (a.status === 'APPROVED') return { tone: 'success', label: 'Approved' }
  return { tone: 'neutral', label: a.approved_at ? 'Draft - changed since approval' : 'Draft' }
}
const STEP: Record<string, { tone: 'neutral' | 'warning' | 'danger' | 'success'; label: string }> = {
  approved: { tone: 'success', label: 'Approved' }, waiting: { tone: 'warning', label: 'Waiting' }, rejected: { tone: 'danger', label: 'Sent back' },
  skipped: { tone: 'neutral', label: 'Passed over' }, cancelled: { tone: 'neutral', label: 'Not reached' }, pending: { tone: 'neutral', label: 'Next' },
}

/**
 * Where the project's whole budget stands: a draft being prepared, waiting with whom, sent back and why, or approved - with
 * who and when. HO QS saves and sends it here; whoever's turn it is approves it or sends it back here, or in Approvals.
 */
export function BudgetApproval({ job, b, edit, prices, settings, dirty, onSaved }: {
  job: number; b: Budget; edit: boolean; prices: boolean
  /** Overheads, contingency and assumptions as they stand on the screen, and whether they are not saved yet. */
  settings: BudgetSettings; dirty: boolean; onSaved: () => void
}) {
  const a = b.approval!
  const [asking, setAsking] = useState<'send' | 'approve' | 'reject' | null>(null)
  const refresh = [budgetKey(job), approvalKeys.inbox]
  const save = useAction(() => saveBudgetSettings(job, settings), { invalidate: [budgetKey(job)], success: 'Saved. It is not sent to anybody yet.', onSuccess: onSaved })
  const send = useAction(async (note: string) => {
    if (dirty) { await saveBudgetSettings(job, settings); onSaved() }
    return sendBudget(job, note)
  }, { invalidate: refresh, onSuccess: () => setAsking(null) })
  const act = useAction((d: { decision: 'approve' | 'reject'; note: string }) => decide({ kind: 'project_budget', id: a.id!, ...d }), { invalidate: refresh, onSuccess: () => setAsking(null) })

  const left = a.of_lines - a.lines
  const name = [b.job.number, b.job.name].filter(Boolean).join(' ')
  const covered = `${a.lines} of ${plural(a.of_lines, 'BOQ line')} budgeted`
  const look = badge(a)
  // An approved budget has nothing to save or send until something in it changes.
  const canSave = edit && !a.locked && (a.status !== 'APPROVED' || dirty)
  const canSend = a.can_send || (edit && a.status === 'APPROVED' && dirty)

  return (
    <Card className="mb-4 p-4" role="region" aria-label="Budget approval">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1 basis-72 space-y-1.5 text-sm">
          <p className="flex flex-wrap items-center gap-2"><span className="font-semibold">Budget approval</span><Badge tone={look.tone} dot>{look.label}</Badge></p>
          {a.status === 'DRAFT' && !a.approved_at && <p className="text-muted-foreground">{covered}. Not sent for approval yet.</p>}
          {a.status === 'DRAFT' && a.approved_at && (
            <p>Changed by {a.changed_by} on {when(a.changed_at)}, after it was approved. Send it again for approval.</p>
          )}
          {a.status === 'SUBMITTED' && <>
            <p>Now with <strong>{a.mine ? 'you' : a.waiting_on}</strong>. Sent by {a.sent_by} on {when(a.sent_at)}. {covered}.</p>
            {a.sent_note && <p className="text-muted-foreground">Note: {a.sent_note}</p>}
            <p className="flex items-center gap-1.5 text-muted-foreground"><Lock className="size-3.5 shrink-0" aria-hidden /> It cannot be changed until it is approved or sent back.</p>
          </>}
          {a.status === 'SENT_BACK' && (
            <p className="rounded-md bg-danger-soft px-3 py-2"><strong>{a.sent_back_by}</strong> sent it back on {when(a.sent_back_at)}: {a.sent_back_reason}</p>
          )}
          {a.status === 'APPROVED' && <p>Approved by {a.approved_by} on {when(a.approved_at)}. {covered}.</p>}
          {a.status !== 'APPROVED' && a.approved_at && (
            <p className="text-muted-foreground">Last approved on {when(a.approved_at)} by {a.approved_by}: {formatINR(a.approved_cost)}, {plural(a.approved_lines, 'line')}.</p>
          )}
          {a.changed_outside && (
            <p className="flex items-start gap-1.5 text-warning"><AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden />
              The BOQ or a store norm has changed since it was {a.status === 'APPROVED' ? 'approved' : 'sent'}, so the figures are not the same.</p>
          )}
          {edit && !a.locked && b.saved_at && <p className="text-xs text-muted-foreground">Last saved by {b.saved_by} on {when(b.saved_at)}. Each line is kept when you press Save in it.</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {canSave && <Button variant="outline" loading={save.isPending} onClick={() => save.mutate()}><Save /> Save draft</Button>}
          {canSend && <Button onClick={() => setAsking('send')}><Send /> {a.status === 'SENT_BACK' || a.approved_at ? 'Send again' : 'Send for approval'}</Button>}
          {a.can_send_back && <Button variant="outline" onClick={() => setAsking('reject')}><CornerUpLeft /> Send back</Button>}
          {a.mine && <Button onClick={() => setAsking('approve')}><Check /> Approve</Button>}
        </div>
      </div>
      {a.route.length > 0 && (
        <ol aria-label="Who approves it" className="mt-3 grid gap-2 border-t border-border pt-3 sm:grid-cols-3">
          {a.route.map((r, n) => {
            const s = STEP[r.status] ?? STEP.pending
            return (
              <li key={n} className={cn('rounded-md border border-border px-3 py-2 text-sm', r.status === 'waiting' && 'border-warning/40 bg-warning-soft')}>
                <p className="flex flex-wrap items-center justify-between gap-2"><span className="font-medium">{n + 1}. {r.post}</span><Badge tone={s.tone}>{s.label}</Badge></p>
                {r.post !== 'Master' && <p>{r.name}</p>}
                {r.decided_at && <p className="text-xs text-muted-foreground">{when(r.decided_at)}</p>}
                {r.notes && <p className="text-xs text-muted-foreground">{r.notes}</p>}
              </li>
            )
          })}
        </ol>
      )}

      <ConfirmDialog open={asking === 'send'} onOpenChange={(o) => !o && setAsking(null)} title="Send the whole budget for approval" confirmLabel="Send for approval" loading={send.isPending}
        description={`${name}: ${covered}.`} reason={{ label: 'Note (optional)', required: false }} onConfirm={(note) => send.mutate(note)}>
        <div className="space-y-3 text-sm">
          {left > 0 && (
            <p role="alert" className="flex items-start gap-1.5 rounded-md bg-warning-soft p-3 text-warning"><AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>{plural(left, 'line')} {left === 1 ? 'is' : 'are'} not budgeted yet{prices && b.total.unbudgeted_value > 0 ? ` (${compactINR(b.total.unbudgeted_value)} of the BOQ)` : ''}. You can send it like this. When you budget {left === 1 ? 'it' : 'them'} later, the budget has to be sent and approved again.</span></p>
          )}
          {a.goes_to.length > 0
            ? <p>It goes to {a.goes_to.map((g) => (g.post === 'Master' ? 'the Master' : `${g.name} (${g.post})`)).join(', then ')}.</p>
            : <p>Nobody has to approve it after you, so it is approved at once.</p>}
          <p className="text-muted-foreground">It cannot be changed while it waits.</p>
        </div>
      </ConfirmDialog>
      <ConfirmDialog open={asking === 'approve' || asking === 'reject'} onOpenChange={(o) => !o && setAsking(null)} loading={act.isPending}
        title={asking === 'reject' ? 'Send the budget back' : 'Approve the budget'} confirmLabel={asking === 'reject' ? 'Send back' : 'Approve'}
        description={`${name}: ${formatINR(b.total.cost)}, ${covered}.`}
        reason={asking === 'reject' ? { label: 'What needs putting right?', required: true } : { label: 'Note (optional)', required: false }}
        onConfirm={(note) => act.mutate({ decision: asking === 'reject' ? 'reject' : 'approve', note })} />
    </Card>
  )
}
