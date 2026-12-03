import { useRef, useState } from 'react'
import { Camera, Paperclip, X } from 'lucide-react'
import { fileSize, uploadFiles } from '@/api/files'
import { takePhoto } from '@/lib/mobile'
import { toast } from '@/stores/toast'
import { Button, Field, Input, Modal, NumField, Select } from '@/components/ui'
import { ledgerKeys, recordVoucher, transferMoney, useAccounts, useMoneyHeads, voucherUrl, type Entry } from '@/api/ledger'
import { PAY_MODES } from '@/api/money'
import { mustAsk, paymentKeys, raisePaymentRequest, usePaymentRules } from '@/api/payments'
import { projectLabel, useProjects } from '@/api/projects'
import { useAction } from '@/lib/mutate'
import { today } from '@/lib/format'
import { PayeeBankFields, TaxSelection } from './TaxFields'
import { bankPayload, bankReady, NO_BANK, NO_TAX, taxPayload, taxReady, type BankValue, type TaxValue } from './taxValues'

/** After saving, the voucher opens to print or hand over. */
const openVoucher = (e?: Entry) => { if (e) window.open(voucherUrl(e.id), '_blank', 'noopener') }

/**
 * Money out with no bill behind it - diesel at the pump, the lorry, the site's sundries - booked under a head and
 * charged to the project it was for; or money in the same way (scrap sold, interest). A bill with GST on it goes in as
 * a supplier bill instead, so its input credit is claimed.
 */
export function ExpenseModal({ kind, onClose }: { kind: 'expense' | 'income' | null; onClose: () => void }) {
  return (
    <Modal open={!!kind} onOpenChange={(o) => !o && onClose()} title={kind === 'income' ? 'Other receipt' : 'Expense voucher'}
      description={kind === 'income' ? 'Money in with no bill of ours behind it: scrap sold, interest, a deposit back.'
        : 'Money paid with no supplier bill behind it: diesel, transport, site sundries. A bill with GST goes in as a supplier bill, so the GST is claimed.'}>
      {kind && <ExpenseForm kind={kind} onClose={onClose} />}
    </Modal>
  )
}

function ExpenseForm({ kind, onClose }: { kind: 'expense' | 'income'; onClose: () => void }) {
  const heads = useMoneyHeads()
  const accounts = useAccounts()
  const projects = useProjects()
  const list = (kind === 'expense' ? heads.data?.expense : heads.data?.income) ?? []
  const [head, setHead] = useState('')
  // An expense is taxable or not; a taxable one is local or non local, from a state, at a GST rate. Chosen on the voucher, before the project.
  const [taxv, setTaxv] = useState<TaxValue>(NO_TAX)
  const [party, setParty] = useState('')
  const [job, setJob] = useState('')
  const [amount, setAmount] = useState(0)
  const [on, setOn] = useState(today())
  const [mode, setMode] = useState('Cash')
  const [ref, setRef] = useState('')
  const [note, setNote] = useState('')
  const [account, setAccount] = useState('')
  // A bank transfer out: where it went. Kept with the voucher, and so in the ledgers and the books.
  const [bankv, setBankv] = useState<BankValue>(NO_BANK)
  const only = accounts.data?.length === 1 ? String(accounts.data[0].id) : ''
  const rules = usePaymentRules()
  // An expense, where the company approves payments first: sent for approval, paid once approved.
  const ask = kind === 'expense' && mustAsk(rules.data, amount)
  const isExpense = kind === 'expense'
  const bankTransfer = kind === 'expense' && mode === 'Bank transfer'
  const bankOk = !bankTransfer || (!!(account || only) && !!ref.trim() && bankReady(bankv))
  const taxOk = !isExpense || taxReady(taxv)
  const fields = { head: head || list[0] || '', ...(isExpense ? { ...(bankTransfer ? bankPayload(bankv) : {}), ...taxPayload(taxv) } : {}), party_name: party.trim(), amount, mode, note, account_id: Number(account || only) || null, job_id: Number(job) || null }
  // The bill, receipt or photo behind the money: required on an expense, kept against the voucher (or the request).
  const [docs, setDocs] = useState<File[]>([])
  const docsOk = !isExpense || docs.length > 0
  const save = useAction(async () => {
    const r = ask
      ? { ...(await raisePaymentRequest({ doc_type: 'expense', ...fields })), entry: undefined }
      : await recordVoucher({ doc_type: kind, ...fields, paid_on: on, reference: ref })
    const target = r.entry ? { type: 'money_entry', id: r.entry.id } : 'request' in r ? { type: 'payment_request', id: r.request.id } : null
    if (target && docs.length) {
      const { failed } = await uploadFiles(docs, target.type, target.id)
      if (failed.length) toast.error(`Saved, but not every file went up: ${failed.join(' - ')}`)
    }
    return r
  }, {
    invalidate: [ledgerKeys.all, ['owed'], ['projects'], ['costs'], paymentKeys.all],
    onSuccess: (r) => { onClose(); openVoucher(r.entry) },
  })
  return (
    <div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={kind === 'expense' ? 'Expense head' : 'Receipt head'} htmlFor="ev-head"><Select id="ev-head" value={head || list[0] || ''} onChange={(e) => setHead(e.target.value)} options={list.map((h) => ({ value: h, label: h }))} /></Field>
        <Field label={kind === 'expense' ? 'Paid to' : 'Received from'} htmlFor="ev-party"><Input id="ev-party" value={party} onChange={(e) => setParty(e.target.value)} placeholder={kind === 'expense' ? 'HP pump, Gajuwaka' : 'Sri Sai Scrap'} autoFocus /></Field>
        {isExpense && <div className="sm:col-span-2"><TaxSelection value={taxv} onChange={setTaxv} amount={amount} /></div>}
        <Field label="Project" htmlFor="ev-job" hint={kind === 'expense' ? 'Charged to its cost' : undefined} className="sm:col-span-2"><Select id="ev-job" value={job} onChange={(e) => setJob(e.target.value)} placeholder="Head office (no project)" options={(projects.data ?? []).map((p) => ({ value: p.id, label: projectLabel(p) }))} /></Field>
        <Field label="Amount" htmlFor="ev-amount"><NumField id="ev-amount" value={amount} onValue={setAmount} /></Field>
        <Field label="Date" htmlFor="ev-date"><Input id="ev-date" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></Field>
        <Field label="Mode" htmlFor="ev-mode"><Select id="ev-mode" value={mode} onChange={(e) => setMode(e.target.value)} options={PAY_MODES.map((m) => ({ value: m, label: m }))} /></Field>
        <Field label={bankTransfer ? 'UTR / reference number' : 'Reference'} htmlFor="ev-ref"><Input id="ev-ref" value={ref} onChange={(e) => setRef(e.target.value)} placeholder={bankTransfer ? 'The bank transaction number' : 'Bill no., UTR or cheque no.'} /></Field>
        <Field label={kind === 'expense' ? 'Paid from' : 'Received into'} htmlFor="ev-account" className="sm:col-span-2"><Select id="ev-account" value={account || only} onChange={(e) => setAccount(e.target.value)} placeholder={bankTransfer ? 'Choose our bank account' : 'Not recorded against an account'} options={(accounts.data ?? []).map((a) => ({ value: a.id, label: `${a.name} (${a.kind})` }))} /></Field>
        {bankTransfer && <div className="sm:col-span-2"><PayeeBankFields value={bankv} onChange={setBankv} /></div>}
        <Field label="Details" htmlFor="ev-note" className="sm:col-span-2"><Input id="ev-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder={kind === 'expense' ? 'JCB 3DX, 50 litres' : ''} /></Field>
        {isExpense && <div className="sm:col-span-2"><DocsPicker files={docs} onChange={setDocs} /></div>}
      </div>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {save.error && <p role="alert" className="mr-auto text-[13px] text-danger">{save.error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!party.trim() || amount <= 0 || !list.length || !taxOk || !bankOk || !docsOk} onClick={() => save.mutate()}>{ask ? 'Send for approval' : 'Save and print the voucher'}</Button>
      </div>
    </div>
  )
}

/** The papers behind a voucher: any file (bill, PDF, sheet) or, on a phone, a photo straight from the camera. */
function DocsPicker({ files, onChange }: { files: File[]; onChange: (f: File[]) => void }) {
  const pick = useRef<HTMLInputElement>(null)
  const camera = useRef<HTMLInputElement>(null)
  const add = (list: ArrayLike<File> | null) => { if (list?.length) onChange([...files, ...Array.from(list)]) }
  return (
    <div>
      <p className="mb-1.5 text-sm font-medium">Bill or proof <span className="text-danger">*</span></p>
      <input ref={pick} type="file" multiple className="sr-only" aria-label="Choose files" onChange={(e) => { add(e.target.files); e.target.value = '' }} />
      <input ref={camera} type="file" accept="image/*" capture="environment" className="sr-only" aria-label="Take a photo" onChange={(e) => { add(e.target.files); e.target.value = '' }} />
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => pick.current?.click()}><Paperclip /> Add files</Button>
        <Button type="button" variant="outline" size="sm" onClick={() => void takePhoto(camera.current, add)}><Camera /> Take a photo</Button>
      </div>
      {files.length ? (
        <ul className="mt-2 space-y-1">
          {files.map((f, i) => (
            <li key={`${f.name}-${i}`} className="flex items-center gap-2 rounded-md border border-border px-2 py-1 text-[13px]">
              <span className="min-w-0 flex-1 truncate">{f.name}</span>
              <span className="text-xs text-muted-foreground">{fileSize(f.size)}</span>
              <button type="button" aria-label={`Remove ${f.name}`} className="text-muted-foreground hover:text-danger" onClick={() => onChange(files.filter((_, j) => j !== i))}><X className="size-4" /></button>
            </li>
          ))}
        </ul>
      ) : <p className="mt-1.5 text-xs text-muted-foreground">Required. Attach the bill or receipt in any format, or take a photo of it.</p>}
    </div>
  )
}

/** What a transfer opens with: a site's cash box topped up shows the box and the amount already filled in. */
export interface TransferDefaults { to?: number; amount?: number; note?: string }

/** A contra: cash drawn from the bank for a site's cash box, paid back in, or moved between two banks. */
export function TransferModal({ open, onClose, defaults, invalidate = [] }: { open: boolean; onClose: () => void; defaults?: TransferDefaults; invalidate?: readonly (readonly unknown[])[] }) {
  return (
    <Modal open={open} onOpenChange={(o) => !o && onClose()} title="Transfer between accounts" description="Cash drawn from the bank for a site, a cash box paid back in, or money moved between two banks. It is neither received nor paid: one contra voucher, in both books.">
      {open && <TransferForm onClose={onClose} defaults={defaults} invalidate={invalidate} />}
    </Modal>
  )
}

function TransferForm({ onClose, defaults, invalidate }: { onClose: () => void; defaults?: TransferDefaults; invalidate: readonly (readonly unknown[])[] }) {
  const accounts = useAccounts()
  const list = accounts.data ?? []
  const [from, setFrom] = useState('')
  const [to, setTo] = useState(defaults?.to ? String(defaults.to) : '')
  const [amount, setAmount] = useState(defaults?.amount ?? 0)
  const [on, setOn] = useState(today())
  const [mode, setMode] = useState('Cheque')
  const [ref, setRef] = useState('')
  const [note, setNote] = useState(defaults?.note ?? '')
  const options = list.map((a) => ({ value: a.id, label: `${a.name} (${a.kind})` }))
  const save = useAction(() => transferMoney({ from_account_id: Number(from), to_account_id: Number(to), amount, paid_on: on, mode, reference: ref, note }), {
    invalidate: [ledgerKeys.all, ...invalidate.map((k) => [...k])],
    onSuccess: (r) => { onClose(); openVoucher(r.entry) },
  })
  if (accounts.data && list.length < 2) return <p className="rounded-lg border border-border bg-muted/40 p-4 text-sm">A transfer needs two accounts. Add the bank account and a cash box for the site on the Bank book tab first.</p>
  return (
    <div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="From" htmlFor="tr-from"><Select id="tr-from" value={from} onChange={(e) => setFrom(e.target.value)} placeholder="Choose the account" options={options} /></Field>
        <Field label="To" htmlFor="tr-to"><Select id="tr-to" value={to} onChange={(e) => setTo(e.target.value)} placeholder="Choose the account" options={options.map((o) => ({ ...o, disabled: String(o.value) === from }))} /></Field>
        <Field label="Amount" htmlFor="tr-amount"><NumField id="tr-amount" value={amount} onValue={setAmount} /></Field>
        <Field label="Date" htmlFor="tr-date"><Input id="tr-date" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></Field>
        <Field label="Mode" htmlFor="tr-mode"><Select id="tr-mode" value={mode} onChange={(e) => setMode(e.target.value)} options={PAY_MODES.filter((m) => m !== 'Adjustment').map((m) => ({ value: m, label: m }))} /></Field>
        <Field label="Cheque or UTR no." htmlFor="tr-ref"><Input id="tr-ref" value={ref} onChange={(e) => setRef(e.target.value)} /></Field>
        <Field label="Note" htmlFor="tr-note" className="sm:col-span-2"><Input id="tr-note" value={note} onChange={(e) => setNote(e.target.value)} placeholder="Imprest for Vizag site, week 43" /></Field>
      </div>
      <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
        {save.error && <p role="alert" className="mr-auto text-[13px] text-danger">{save.error.message}</p>}
        <Button variant="ghost" onClick={onClose}>Cancel</Button>
        <Button loading={save.isPending} disabled={!from || !to || from === to || amount <= 0} onClick={() => save.mutate()}>Save and print the voucher</Button>
      </div>
    </div>
  )
}
