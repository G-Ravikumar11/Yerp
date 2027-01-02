import { useState } from 'react'
import { Button, Field, Input, Modal, NumField, Select } from '@/components/ui'
import { ledgerKeys, recordVoucher, useAccounts, useMoneyHeads } from '@/api/ledger'
import { PAY_MODES } from '@/api/money'
import { mustAsk, paymentKeys, raisePaymentRequest, usePaymentRules } from '@/api/payments'
import { useAction } from '@/lib/mutate'
import { today } from '@/lib/format'

const lastMonth = () => { const d = new Date(); d.setDate(0); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}` }
const monthName = (m: string) => (m ? new Date(`${m}-01T00:00:00`).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' }) : '')

/** TDS, GST, PF, ESI, professional tax or labour cess paid over to the government. It clears what is owed and is no expense. */
export function TaxPaymentModal({ onClose }: { onClose: () => void }) {
  const heads = useMoneyHeads()
  const accounts = useAccounts()
  const list = heads.data?.statutory ?? []
  const [head, setHead] = useState('')
  const [month, setMonth] = useState(lastMonth())
  const [amount, setAmount] = useState(0)
  const [on, setOn] = useState(today())
  const [mode, setMode] = useState('Bank transfer')
  const [challan, setChallan] = useState('')
  const [account, setAccount] = useState('')
  const only = accounts.data?.length === 1 ? String(accounts.data[0].id) : ''
  const rules = usePaymentRules()
  const ask = mustAsk(rules.data, amount)
  const fields = { doc_type: 'statutory' as const, party_name: '', job_id: null, head: head || list[0] || '', amount, mode, note: month ? `For ${monthName(month)}` : '', account_id: Number(account || only) || null }
  const save = useAction(() => (ask ? raisePaymentRequest(fields) : recordVoucher({ ...fields, paid_on: on, reference: challan.trim() })) as Promise<{ message: string }>, {
    invalidate: [ledgerKeys.all, ['money'], paymentKeys.all], onSuccess: onClose,
  })
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title="Tax payment" description="TDS, GST, PF or ESI paid to the government. It was deducted or charged already, so it is not counted as an expense again.">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Which tax" htmlFor="tx-head"><Select id="tx-head" value={head || list[0] || ''} onChange={(e) => setHead(e.target.value)} options={list.map((h) => ({ value: h, label: h }))} /></Field>
        <Field label="For the month" htmlFor="tx-month"><Input id="tx-month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} /></Field>
        <Field label="Amount" htmlFor="tx-amount"><NumField id="tx-amount" value={amount} onValue={setAmount} /></Field>
        {!ask && <Field label="Paid on" htmlFor="tx-on"><Input id="tx-on" type="date" max={today()} value={on} onChange={(e) => setOn(e.target.value)} /></Field>}
        <Field label="Mode" htmlFor="tx-mode"><Select id="tx-mode" value={mode} onChange={(e) => setMode(e.target.value)} options={PAY_MODES.map((m) => ({ value: m, label: m }))} /></Field>
        {!ask && <Field label="Challan number" htmlFor="tx-ch" hint="Or the bank's reference."><Input id="tx-ch" value={challan} onChange={(e) => setChallan(e.target.value)} /></Field>}
        <Field label="Paid from" htmlFor="tx-acc" className="sm:col-span-2"><Select id="tx-acc" value={account || only} onChange={(e) => setAccount(e.target.value)} placeholder="Choose our bank account" options={(accounts.data ?? []).map((a) => ({ value: a.id, label: `${a.name} (${a.kind})` }))} /></Field>
      </div>
      <p className="mt-3 text-[13px] text-muted-foreground">Interest or a late fee is an expense: enter that part as an expense under Taxes &amp; govt fees.</p>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {save.error && <p role="alert" className="mr-auto text-[13px] text-danger">{save.error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!list.length || amount <= 0 || (!ask && !challan.trim()) || !(account || only)} onClick={() => save.mutate()}>{ask ? 'Send for approval' : 'Record the payment'}</Button>
      </div>
    </Modal>
  )
}
