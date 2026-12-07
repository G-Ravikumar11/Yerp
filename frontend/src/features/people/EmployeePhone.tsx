import { useState } from 'react'
import { Smartphone } from 'lucide-react'
import { Badge, Button, Field, Modal, Textarea } from '@/components/ui'
import { decidePhone, masterPhoneKeys, usePhones, type PhoneRow } from '@/api/phone'
import { approvalKeys } from '@/api/approvals'
import { formatDate } from '@/lib/format'
import { useAction } from '@/lib/mutate'

const TONE = { APPROVED: 'success', PENDING: 'warning', REJECTED: 'danger', REVOKED: 'danger' } as const
const WORDS = { APPROVED: 'Approved', PENDING: 'Waiting for you', REJECTED: 'Turned down', REVOKED: 'Revoked' } as const
const day = (t?: string) => (t ? formatDate(t.slice(0, 10)) : '')

/**
 * The phone this person clocks in from: which one, who approved it and when, and a way to take it away (they then cannot clock
 * in until a new phone is approved). Only the Master decides about phones, so the box is not drawn for anybody else: the server
 * refuses them, and a refusal is the cue to draw nothing.
 */
export function EmployeePhone({ id }: { id: number }) {
  const q = usePhones(id)
  const [target, setTarget] = useState<{ row: PhoneRow; what: 'reject' | 'revoke' } | null>(null)
  const [reason, setReason] = useState('')
  const refresh = { invalidate: [masterPhoneKeys.list(id), masterPhoneKeys.list(0), masterPhoneKeys.signed, approvalKeys.inbox] }
  const approve = useAction((row: PhoneRow) => decidePhone(row.id, 'approve'), refresh)
  const decide = useAction((a: { row: PhoneRow; what: 'reject' | 'revoke'; reason: string }) => decidePhone(a.row.id, a.what, a.reason), { ...refresh, onSuccess: () => { setTarget(null); setReason('') } })
  if (q.isError || q.isPending) return null

  const rows = q.data ?? []
  const current = rows.find((r) => r.status === 'APPROVED')
  const waiting = rows.filter((r) => r.status === 'PENDING')
  const past = rows.filter((r) => r.status === 'REJECTED' || r.status === 'REVOKED').slice(0, 3)
  const line = (r: PhoneRow) => [r.kind_label, r.model, r.os_version && r.kind === 'android_key' ? `Android ${r.os_version}` : '', r.browser && r.kind === 'passkey' ? 'Safari' : ''].filter(Boolean).join(' · ')

  return (
    <section aria-label="Clock-in phone" className="mt-6 border-t border-border pt-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h4 className="flex items-center gap-2 text-sm font-semibold"><Smartphone className="size-4" /> Clock-in phone</h4>
          {current ? (
            <p className="mt-1 text-[13px] text-muted-foreground">{line(current)}. Approved {day(current.approved_at)}{current.approved_by_name ? ` by ${current.approved_by_name}` : ''}{current.last_used_at ? `, last used ${day(current.last_used_at)}` : ', not used yet'}.</p>
          ) : (
            <p className="mt-1 text-[13px] text-muted-foreground">No approved phone. They cannot clock in with their phone's unlock until one is approved.</p>
          )}
        </div>
        {current && <Button variant="outline" size="sm" className="border-danger/60 text-danger hover:bg-danger/10" onClick={() => { setReason(''); setTarget({ row: current, what: 'revoke' }) }}>Revoke</Button>}
      </div>

      {waiting.map((r) => (
        <div key={r.id} className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
          <div className="min-w-0"><Badge tone={TONE.PENDING} dot>{WORDS.PENDING}</Badge> <span className="ml-1">{line(r)}</span> <span className="text-muted-foreground">asked {day(r.requested_at)}</span>{r.note && <p className="mt-1 text-foreground">Reason: {r.note}</p>}</div>
          <div className="flex gap-2">
            <Button size="sm" loading={approve.isPending} onClick={() => approve.mutate(r)}>{current ? 'Approve and replace the old one' : 'Approve'}</Button>
            <Button size="sm" variant="outline" onClick={() => { setReason(''); setTarget({ row: r, what: 'reject' }) }}>Turn down</Button>
          </div>
        </div>
      ))}

      {past.length > 0 && (
        <ul className="mt-3 space-y-1 text-[13px] text-muted-foreground">
          {past.map((r) => <li key={r.id}><Badge tone={TONE[r.status as 'REJECTED' | 'REVOKED']}>{WORDS[r.status as 'REJECTED' | 'REVOKED']}</Badge> {line(r)} {day(r.revoked_at)}{r.revoke_reason ? ` - ${r.revoke_reason}` : ''}</li>)}
        </ul>
      )}

      <Modal open={!!target} onOpenChange={(o) => !o && setTarget(null)} title={target?.what === 'revoke' ? 'Revoke this phone?' : 'Turn this phone down?'} description="They are told, with your words. Say why.">
        {target && (
          <div>
            <Field label="Reason" htmlFor="ph-reason"><Textarea id="ph-reason" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder={target.what === 'revoke' ? 'For example: phone lost' : 'For example: not your own phone'} /></Field>
            <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
              <Button variant="ghost" onClick={() => setTarget(null)}>Cancel</Button>
              <Button loading={decide.isPending} disabled={!reason.trim()} onClick={() => decide.mutate({ row: target.row, what: target.what, reason })}>{target.what === 'revoke' ? 'Revoke' : 'Turn down'}</Button>
            </div>
          </div>
        )}
      </Modal>
    </section>
  )
}
