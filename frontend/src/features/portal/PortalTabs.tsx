import { useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Field, Input, Select, Stat, StatGrid } from '@/components/ui'
import { ApiError } from '@/lib/api'
import { formatDate, today } from '@/lib/format'
import { formatINR, formatRate } from '@/lib/utils'
import { portalAcceptBill, portalSaveDetails, portalSendInvoice, usePortal, type BillLineMatch, type PortalDetails, type PortalBill, type PortalOrder, type PortalOrderDetail, type PortalPayment, type PortalStatement, type PortalSummary } from '@/api/portal'

const th = 'px-2 py-2 text-left text-xs font-semibold uppercase text-muted-foreground'
const td = 'px-2 py-2 align-top'

function Table({ label, head, empty, children, right = [] }: { label: string; head: string[]; empty: string; children: ReactNode[] | ReactNode; right?: number[] }) {
  const rows = Array.isArray(children) ? children : [children]
  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-card">
      <table aria-label={label} className="w-full text-sm">
        <thead className="border-b border-border"><tr>{head.map((h, i) => <th key={h} className={th + (right.includes(i) ? ' text-right' : '')}>{h}</th>)}</tr></thead>
        <tbody className="divide-y divide-border">{rows.length ? rows : <tr><td colSpan={head.length} className="px-2 py-6 text-center text-muted-foreground">{empty}</td></tr>}</tbody>
      </table>
    </div>
  )
}

export function Overview({ onDetails, onGo }: { onDetails?: () => void; onGo?: (tab: 'orders' | 'bills' | 'payments' | 'statement') => void }) {
  const go = (tab: 'orders' | 'bills' | 'payments' | 'statement') => (onGo ? { onClick: () => onGo(tab) } : {})
  const q = usePortal<PortalSummary>('summary', '/api/portal/summary')
  const details = usePortal<PortalDetails>('details', '/api/portal/details')
  const s = q.data
  const noBank = details.data?.bank.on_file === false
  return (
    <div className="grid gap-5">
      {noBank && (
        <p role="status" className="rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm">
          We do not have your bank account yet, so we cannot pay you by bank transfer.{' '}
          {onDetails && <button type="button" className="font-medium text-primary underline underline-offset-2" onClick={onDetails}>Add it under Your details</button>}
        </p>
      )}
      <h2 className="text-lg font-semibold">Where things stand</h2>
      <StatGrid>
        <Stat {...go('statement')} label={(s?.balance ?? 0) >= 0 ? 'Due to you' : 'Due from you'} value={formatINR(Math.abs(s?.balance ?? 0))} sub="on your statement today" loading={q.isPending} />
        <Stat {...go('bills')} label="Passed, not yet paid" value={formatINR(s?.passed_unpaid)} loading={q.isPending} />
        <Stat {...go('bills')} label="Bills being checked" value={s?.bills_waiting ?? 0} loading={q.isPending} />
        <Stat {...go('payments')} label="Paid to you so far" value={formatINR(s?.paid_total)} sub={s?.last_payment ? `last ${formatINR(s.last_payment.amount)} on ${formatDate(s.last_payment.paid_on)}` : undefined} loading={q.isPending} />
        <Stat {...go('orders')} label="Live orders" value={s?.orders ?? 0} sub={formatINR(s?.order_value)} loading={q.isPending} />
        {s?.retention_held !== undefined && <Stat label="Your retention with us" value={formatINR(s.retention_held)} />}
      </StatGrid>
      {!!s?.retention?.length && (
        <>
          <h2 className="text-lg font-semibold">Retention</h2>
          <Table label="Retention" head={['Order', 'Held', 'Released', 'Still held', 'Defects period ends']} empty="" right={[1, 2, 3]}>
            {s.retention.map((r) => <tr key={r.order_number}><td className={td + ' font-mono'}>{r.order_number}</td><td className={td + ' text-right'}>{formatINR(r.held)}</td><td className={td + ' text-right'}>{formatINR(r.released)}</td><td className={td + ' text-right font-semibold'}>{formatINR(r.balance)}</td><td className={td}>{r.dlp_ends ? formatDate(r.dlp_ends) : '-'}</td></tr>)}
          </Table>
        </>
      )}
    </div>
  )
}

export function Orders() {
  const q = usePortal<{ orders: PortalOrder[] }>('orders', '/api/portal/orders')
  const [open, setOpen] = useState(0)
  const detail = usePortal<PortalOrderDetail>('order' + open, `/api/portal/orders/${open}`)
  const orders = q.data?.orders ?? []
  return (
    <div className="grid gap-5">
      <h2 className="text-lg font-semibold">Your orders</h2>
      <Table label="Orders" head={['Order', 'Project', 'Value', 'Period', '']} empty="No orders yet." right={[2]}>
        {orders.map((o) => (
          <tr key={o.id}>
            <td className={td}><span className="font-mono">{o.number}</span> {o.superseded && <Badge>replaced by an amendment</Badge>}{o.subject && <div className="text-xs text-muted-foreground">{o.subject.slice(0, 90)}</div>}</td>
            <td className={td}>{o.project}</td>
            <td className={td + ' text-right'}>{formatINR(o.value)}</td>
            <td className={td + ' whitespace-nowrap text-xs text-muted-foreground'}>{o.from ? formatDate(o.from) : ''}{o.to ? ` → ${formatDate(o.to)}` : ''}</td>
            <td className={td + ' whitespace-nowrap text-right'}>
              <Button size="sm" variant="outline" onClick={() => setOpen(o.id)}>Items</Button>{' '}
              <Button size="sm" variant="outline" asChild><a href={`/api/portal/orders/${o.id}/document.pdf`} target="_blank" rel="noopener noreferrer">PDF</a></Button>
            </td>
          </tr>
        ))}
      </Table>
      {open > 0 && detail.data && (
        <div className="grid gap-3">
          <h2 className="text-lg font-semibold">{detail.data.order.number} - items</h2>
          {detail.data.lines.some((l) => l.received !== undefined) ? (
            <Table label="Order items" head={['Item', 'Ordered', 'Received', 'Pending', 'Billed', 'Can bill', 'Rate']} empty="No items." right={[1, 2, 3, 4, 5, 6]}>
              {detail.data.lines.map((l, i) => (
                <tr key={i}>
                  <td className={td}>{l.code && <span className="font-mono">{l.code} </span>}{l.description}</td>
                  <td className={td + ' text-right'}>{l.qty} {l.uom}</td>
                  <td className={td + ' text-right'}>{l.received}</td>
                  <td className={td + ' text-right'}>{Number(l.pending) > 0 ? <span className="font-medium text-warning">{l.pending}</span> : 0}</td>
                  <td className={td + ' text-right'}>{l.billed}</td>
                  <td className={td + ' text-right font-semibold'}>{l.to_bill}</td>
                  <td className={td + ' text-right'}>{formatRate(l.rate)}</td>
                </tr>
              ))}
            </Table>
          ) : (
            <Table label="Order items" head={['Item', 'Qty', 'Rate', 'Amount']} empty="No items." right={[1, 2, 3]}>
              {detail.data.lines.map((l, i) => <tr key={i}><td className={td}>{l.code && <span className="font-mono">{l.code} </span>}{l.description}</td><td className={td + ' text-right'}>{l.qty} {l.uom}</td><td className={td + ' text-right'}>{formatRate(l.rate)}</td><td className={td + ' text-right'}>{formatINR(l.amount)}</td></tr>)}
            </Table>
          )}
        </div>
      )}
    </div>
  )
}

const tone = (where: string) => (/paid/.test(where) ? 'success' : /sent back/.test(where) ? 'danger' : /passed|accepted/.test(where) ? 'warning' : 'neutral') as 'success' | 'danger' | 'warning' | 'neutral'

export function Bills({ contractor }: { contractor: boolean }) {
  const qc = useQueryClient()
  const q = usePortal<{ bills: PortalBill[] }>('bills', '/api/portal/bills')
  const [error, setError] = useState('')
  const accept = async (id: number) => {
    if (!window.confirm('Accept this certificate of payment for your firm? It records that you agree with the measurements and the deductions.')) return
    try {
      await portalAcceptBill(id)
      await qc.invalidateQueries({ queryKey: ['portal', 'bills'] })
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not accept it.')
    }
  }
  return (
    <div className="grid gap-5">
      <h2 className="text-lg font-semibold">Your bills</h2>
      {error && <p role="alert" className="text-sm text-danger">{error}</p>}
      <Table label="Bills" head={['Bill', 'Where it is', contractor ? 'Work claimed' : 'Before tax', 'Payable', 'Paid', 'Left']} empty="No bills yet." right={[2, 3, 4, 5]}>
        {(q.data?.bills ?? []).map((b) => (
          <tr key={b.id}>
            <td className={td}><span className="font-mono">{b.number}</span><div className="text-xs text-muted-foreground">{formatDate(b.date)}</div></td>
            <td className={td}><Badge tone={tone(b.where)}>{b.where}</Badge>{b.note && <div className="text-xs text-muted-foreground">{b.note}</div>}<LineMatch lines={b.lines ?? []} /></td>
            <td className={td + ' text-right'}>{formatINR(b.claimed)}<div className="text-xs text-muted-foreground">{contractor && (b.retention || b.tds || b.deductions) ? `retention ${formatINR(b.retention)}${b.deductions ? `, recoveries ${formatINR(b.deductions)}` : ''}, TDS ${formatINR(b.tds)}, GST ${formatINR(b.gst)}` : `GST ${formatINR(b.gst)}`}</div></td>
            <td className={td + ' text-right font-semibold'}>{formatINR(b.net)}</td>
            <td className={td + ' text-right'}>{formatINR(b.paid)}{b.payment_status && <div><Badge tone={b.payment_status === 'paid in full' ? 'success' : b.payment_status === 'part paid' ? 'warning' : 'neutral'}>{b.payment_status}</Badge></div>}{(b.payments ?? []).map((p) => <div key={p.number} className="text-xs text-muted-foreground">{formatDate(p.paid_on)} · {p.number} · {formatINR(p.amount)}</div>)}</td>
            <td className={td + ' text-right'}>
              {formatINR(b.left)}
              {b.pdf && <div><Button size="sm" variant="outline" asChild><a href={b.pdf} target="_blank" rel="noopener noreferrer">PDF</a></Button></div>}
              {contractor && b.pdf && (b.can_accept ? <div><Button size="sm" variant="outline" onClick={() => accept(b.id)}>Accept</Button></div> : <div className="text-xs text-muted-foreground">Accepted by {b.accepted_by}{b.accepted_at ? `, ${b.accepted_at}` : ''}</div>)}
            </td>
          </tr>
        ))}
      </Table>
    </div>
  )
}

const VERDICT: Record<BillLineMatch['verdict'], [string, 'success' | 'danger' | 'warning' | 'neutral']> = {
  MATCHED: ['matches the order and delivery', 'success'], MORE_THAN_RECEIVED: ['more than was received', 'danger'],
  RATE_DIFFERS: ['rate differs from the order', 'warning'], NO_ORDER_LINE: ['not on the order', 'neutral'],
}

/** Each line of an invoice set against the order line it bills: rate, and what was received. */
function LineMatch({ lines }: { lines: BillLineMatch[] }) {
  if (!lines.length) return null
  return (
    <ul className="mt-1.5 space-y-0.5 text-xs">
      {lines.map((l, i) => (
        <li key={i} className="flex flex-wrap items-center gap-1.5">
          <Badge tone={VERDICT[l.verdict][1]}>{VERDICT[l.verdict][0]}</Badge>
          <span>{l.description}: {l.qty} {l.uom} at {formatRate(l.rate)}{l.received != null && ` (received ${l.received}, billed in all ${l.billed})`}</span>
        </li>
      ))}
    </ul>
  )
}

export function Payments() {
  const q = usePortal<{ payments: PortalPayment[] }>('payments', '/api/portal/payments')
  return (
    <div className="grid gap-5">
      <h2 className="text-lg font-semibold">Payments to you</h2>
      <Table label="Payments" head={['Date', 'Voucher', 'Against', 'How', 'Amount']} empty="Nothing paid yet." right={[4]}>
        {(q.data?.payments ?? []).map((p, i) => <tr key={i}><td className={td + ' whitespace-nowrap'}>{formatDate(p.paid_on)}</td><td className={td + ' font-mono'}>{p.number}</td><td className={td}>{p.against}</td><td className={td}>{p.mode}{p.reference && <div className="text-xs text-muted-foreground">{p.reference}</div>}</td><td className={td + ' text-right font-semibold'}>{formatINR(p.amount)}</td></tr>)}
      </Table>
    </div>
  )
}

export function Statement() {
  const [from, setFrom] = useState('')
  const [to, setTo] = useState('')
  const query = `?date_from=${encodeURIComponent(from)}&date_to=${encodeURIComponent(to)}`
  const q = usePortal<PortalStatement>('statement', '/api/portal/statement' + query)
  const s = q.data
  return (
    <div className="grid gap-4">
      <h2 className="text-lg font-semibold">Statement of account</h2>
      <div className="flex flex-wrap items-end gap-3">
        <Field label="From" htmlFor="ps-from"><Input id="ps-from" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></Field>
        <Field label="To" htmlFor="ps-to"><Input id="ps-to" type="date" value={to} onChange={(e) => setTo(e.target.value)} /></Field>
        <Button variant="outline" asChild><a href={'/api/portal/statement.pdf' + query} target="_blank" rel="noopener noreferrer">PDF</a></Button>
        <Button variant="outline" asChild><a href={'/api/portal/statement.xlsx' + query}>Excel</a></Button>
      </div>
      {!!s?.opening && <p className="text-sm text-muted-foreground">Brought forward: {formatINR(s.opening)}</p>}
      <Table label="Statement" head={['Date', 'Entry', 'Billed', 'Paid', 'Balance']} empty="Nothing in this period." right={[2, 3, 4]}>
        {(s?.rows ?? []).map((r, i) => (
          <tr key={i}><td className={td + ' whitespace-nowrap'}>{formatDate(r.date)}</td><td className={td}>{r.kind}<div className="text-xs text-muted-foreground">{r.number}{r.against ? ` · against ${r.against}` : ''}{r.reference ? ` · ${r.reference}` : ''}</div></td><td className={td + ' text-right'}>{r.billed ? formatINR(r.billed) : ''}</td><td className={td + ' text-right'}>{r.paid ? formatINR(r.paid) : ''}</td><td className={td + ' text-right font-semibold'}>{formatINR(r.balance)}</td></tr>
        ))}
      </Table>
      {s && <p className="font-semibold">{s.closing >= 0 ? 'Balance due to you: ' : 'Balance due from you: '}{formatINR(Math.abs(s.closing))}</p>}
    </div>
  )
}

export function SendInvoice() {
  const qc = useQueryClient()
  const orders = usePortal<{ orders: PortalOrder[] }>('orders', '/api/portal/orders').data?.orders ?? []
  const [f, setF] = useState({ number: '', issue_date: today(), amount: '', tax_amount: '0', po_number: '', note: '' })
  const [file, setFile] = useState<File | null>(null)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  // Against an order, the invoice is billed line by line: what was received and not yet billed, at the order's rates.
  const chosen = orders.find((o) => o.number === f.po_number)
  const order = usePortal<PortalOrderDetail>('order', `/api/portal/orders/${chosen?.id ?? 0}`, !!chosen)
  const lines = chosen ? (order.data?.lines ?? []).filter((l) => l.id && l.to_bill !== undefined) : []
  const [qty, setQty] = useState<Record<number, string>>({})
  const byLine = lines.length > 0
  const qtyOf = (l: (typeof lines)[number]) => qty[l.id!] ?? String(l.to_bill ?? 0)
  const lineValue = lines.reduce((t, l) => t + Number(qtyOf(l) || 0) * l.rate, 0)
  const [busy, setBusy] = useState(false)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF((x) => ({ ...x, [k]: e.target.value }))
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!file) return
    const fd = new FormData()
    Object.entries(f).forEach(([k, v]) => (k === 'amount' || k === 'tax_amount' ? null : fd.append(k, v)))
    fd.append('lines', JSON.stringify(lines.map((l) => ({ po_line_id: l.id, qty: Number(qtyOf(l) || 0) }))))
    fd.append('file', file)
    setBusy(true)
    try {
      const r = await portalSendInvoice(fd)
      setMsg({ ok: !(r.flagged ?? []).length, text: r.message })
      setF({ ...f, number: '', amount: '', tax_amount: '0', po_number: '', note: '' })
      setQty({})
      setFile(null)
      await qc.invalidateQueries({ queryKey: ['portal', 'bills'] })
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : 'Not sent.' })
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="grid max-w-xl gap-4">
      <div><h2 className="text-lg font-semibold">Send us an invoice</h2><p className="text-sm text-muted-foreground">It reaches the office as a bill to check against what was delivered. You will see it under Bills, and when it is accepted and paid.</p></div>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Your invoice number" htmlFor="si-no"><Input id="si-no" required value={f.number} onChange={set('number')} /></Field>
        <Field label="Invoice date" htmlFor="si-date"><Input id="si-date" type="date" required value={f.issue_date} onChange={set('issue_date')} /></Field>
      </div>
      <Field label="Against our order" htmlFor="si-po">
        <select id="si-po" required value={f.po_number} onChange={set('po_number')} className="h-10 w-full rounded-md border border-input bg-transparent px-3 text-sm">
          <option value="">Choose the order</option>
          {orders.filter((o) => !o.superseded).map((o) => <option key={o.id}>{o.number}</option>)}
        </select>
      </Field>
      {byLine && (
        <div className="grid gap-2">
          <p className="text-sm font-medium">What you are billing on {f.po_number}</p>
          <p className="text-xs text-muted-foreground">At the order's rates and GST. More than was received and not yet billed is flagged to the office and held from payment.</p>
          {lines.map((l) => (
            <label key={l.id} className="flex flex-wrap items-center gap-3 rounded-lg border border-border px-3 py-2 text-sm">
              <span className="min-w-0 flex-1">{l.description}<span className="block text-xs text-muted-foreground">received {l.received}, billed {l.billed} - can bill {l.to_bill} {l.uom} at {formatRate(l.rate)}</span></span>
              <Input aria-label={`Quantity of ${l.description}`} type="number" step="any" min="0" className="h-9 w-28 text-right" value={qtyOf(l)} onChange={(e) => setQty((q) => ({ ...q, [l.id!]: e.target.value }))} /> {l.uom}
              {Number(qtyOf(l) || 0) > (l.to_bill ?? 0) + 0.0005 && <span className="basis-full text-xs font-medium text-danger">More than was received and not yet billed: it will be flagged.</span>}
            </label>
          ))}
          <p className="text-right text-sm">Before GST: <strong>{formatINR(lineValue)}</strong></p>
        </div>
      )}
      <Field label="The invoice (PDF or a photo)" htmlFor="si-file"><input id="si-file" type="file" accept="application/pdf,image/*" required onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
      <Field label="Note" htmlFor="si-note"><Input id="si-note" placeholder="Delivery challan numbers, anything the office should know" value={f.note} onChange={set('note')} /></Field>
      <Button type="submit" loading={busy} disabled={!byLine || lineValue <= 0}>Send it</Button>
      {msg && <p role={msg.ok ? 'status' : 'alert'} className={msg.ok ? 'text-sm text-success' : 'text-sm text-danger'}>{msg.text}</p>}
    </form>
  )
}

const MSME_CHOICES = [
  { value: 'none', label: 'Not registered' }, { value: 'micro', label: 'Micro enterprise' },
  { value: 'small', label: 'Small enterprise' }, { value: 'medium', label: 'Medium enterprise' },
]

/** Their MSME (Udyam) status and the bank account payments go to. Bank details already on file are only shown, never
 * changed here: a changed account goes to the office in writing, with a cancelled cheque. */
export function Details() {
  const qc = useQueryClient()
  const q = usePortal<PortalDetails>('details', '/api/portal/details')
  const d = q.data
  const [msme, setMsme] = useState<string | null>(null)
  const [udyam, setUdyam] = useState<string | null>(null)
  const [bank, setBank] = useState({ bank_name: '', bank_account: '', again: '', bank_ifsc: '' })
  const [busy, setBusy] = useState(false)
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  if (!d) return null
  // '' in the master is 'not said': the question stays open until they choose, so a skipped answer is never a 'no'.
  const kind = msme ?? d.msme_type
  const number = udyam ?? d.udyam_no
  const addingBank = !d.bank.on_file && !!bank.bank_account.trim()
  const setB = (k: keyof typeof bank) => (e: React.ChangeEvent<HTMLInputElement>) => setBank((b) => ({ ...b, [k]: e.target.value }))
  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setMsg(null)
    if (addingBank && bank.bank_account.replace(/\s/g, '') !== bank.again.replace(/\s/g, ''))
      return setMsg({ ok: false, text: 'The two account numbers are not the same.' })
    setBusy(true)
    try {
      const r = await portalSaveDetails({
        ...(kind ? { msme_type: kind, udyam_no: kind === 'none' ? '' : number } : {}),
        ...(addingBank ? { bank_name: bank.bank_name, bank_account: bank.bank_account, bank_ifsc: bank.bank_ifsc } : {}),
      })
      setMsg({ ok: true, text: r.message })
      setMsme(null)
      setUdyam(null)
      setBank({ bank_name: '', bank_account: '', again: '', bank_ifsc: '' })
      await qc.invalidateQueries({ queryKey: ['portal', 'details'] })
    } catch (err) {
      setMsg({ ok: false, text: err instanceof ApiError ? err.message : 'Not saved.' })
    } finally {
      setBusy(false)
    }
  }
  return (
    <form onSubmit={submit} className="grid max-w-xl gap-6">
      <section className="grid gap-4">
        <div><h2 className="text-lg font-semibold">MSME (Udyam) registration</h2><p className="text-sm text-muted-foreground">If you are a registered micro or small enterprise, your bills are paid within 45 days. Tell us as your Udyam certificate says.</p></div>
        <Field label="Are you registered under MSME (Udyam)?" htmlFor="pd-msme">
          <Select id="pd-msme" value={kind} onChange={(e) => setMsme(e.target.value)} options={[{ value: '', label: 'Choose' }, ...MSME_CHOICES]} />
        </Field>
        {kind && kind !== 'none' && (
          <Field label="Udyam registration number" htmlFor="pd-udyam"><Input id="pd-udyam" required className="font-mono uppercase" placeholder="UDYAM-TS-02-0012345" value={number} onChange={(e) => setUdyam(e.target.value)} /></Field>
        )}
      </section>
      <section className="grid gap-4">
        <h2 className="text-lg font-semibold">Bank account for payments</h2>
        {d.bank.on_file ? (
          <div className="rounded-lg border border-border p-3 text-sm">
            <p>{d.bank.bank_name || 'Account'} ending <strong className="font-mono">{d.bank.account_ending}</strong>{d.bank.ifsc && <> · IFSC <span className="font-mono">{d.bank.ifsc}</span></>}</p>
            <p className="mt-1 text-xs text-muted-foreground">To change it, send the office a letter on your letterhead with a cancelled cheque of the new account. It is not changed here, so nobody who gets into this login can redirect your payments.</p>
          </div>
        ) : (
          <>
            <p className="text-sm text-muted-foreground">We have no bank account for you yet, so we cannot pay you by bank transfer. Add it here; the office checks it against a cancelled cheque.</p>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Bank name" htmlFor="pd-bank" className="sm:col-span-2"><Input id="pd-bank" value={bank.bank_name} onChange={setB('bank_name')} /></Field>
              <Field label="Account number" htmlFor="pd-acc"><Input id="pd-acc" inputMode="numeric" autoComplete="off" className="font-mono" value={bank.bank_account} onChange={setB('bank_account')} /></Field>
              <Field label="Account number again" htmlFor="pd-acc2"><Input id="pd-acc2" inputMode="numeric" autoComplete="off" className="font-mono" required={addingBank} value={bank.again} onChange={setB('again')} onPaste={(e) => e.preventDefault()} /></Field>
              <Field label="IFSC" htmlFor="pd-ifsc"><Input id="pd-ifsc" className="font-mono uppercase" placeholder="HDFC0001234" required={addingBank} value={bank.bank_ifsc} onChange={setB('bank_ifsc')} /></Field>
            </div>
          </>
        )}
      </section>
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" loading={busy} disabled={!kind && !addingBank}>Save my details</Button>
        {msg && <p role={msg.ok ? 'status' : 'alert'} className={msg.ok ? 'text-sm text-success' : 'text-sm text-danger'}>{msg.text}</p>}
      </div>
    </form>
  )
}
