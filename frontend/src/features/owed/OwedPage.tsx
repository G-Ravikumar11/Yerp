import { useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, ConfirmDialog, Select, Stat, StatGrid, Tabs } from '@/components/ui'
import { cancelRelease, certifyRelease, owedKeys, useOwedPayables, useOwedReceivables, useRetentionPage, type CreditBalance, type Payable, type PartyPosition, type Position, type Receivable, type Release } from '@/api/owed'
import { PayModal } from '@/features/money/PayModal'
import { usePaymentRules } from '@/api/payments'
import { EInvoiceModal } from '@/features/einvoice/EInvoiceModal'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatDate } from '@/lib/format'
import { compactINR, formatINR } from '@/lib/utils'
import { AgeingStrip } from './AgeingStrip'
import { ReleaseModal } from './ReleaseModal'
import { OutsideTab } from './OutsideTab'
import { useOutside } from '@/api/outside'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { useCardViews } from '@/components/data/cardViews'

type Tab = 'owed' | 'owe' | 'retention' | 'outside'

function Age({ r }: { r: { bucket: string; days_overdue: number } }) {
  if (r.bucket === 'Not due') return <Badge tone="neutral">not due</Badge>
  return <Badge tone={r.days_overdue > 60 ? 'danger' : 'warning'}>{r.days_overdue} days late</Badge>
}

const money = 'tabular whitespace-nowrap'

/** Money on the other side of the ledger: credit notes past what was owed, and money paid on account, per party. */
function InTheirFavour({ parties, credits, who, favour }: { parties: PartyPosition[]; credits: CreditBalance[]; who: string; favour: 'theirs' | 'ours' }) {
  if (!parties.length) return null
  const cols: TableColumn<PartyPosition>[] = [
    { id: 'party', header: who, cell: (p) => <div>{p.party || '-'}{credits.filter((c) => c.party === p.party).map((c) => <div key={`${c.doc_type}-${c.id}`} className="text-xs text-muted-foreground">credit note on {c.number}: {formatINR(c.amount)}</div>)}</div> },
    { id: 'owed', header: 'On open documents', align: 'right', cell: (p) => <span className={money}>{formatINR(p.owed)}</span> },
    { id: 'credit', header: 'Credit balance', align: 'right', cell: (p) => <span className={money}>{formatINR(p.credit)}</span> },
    { id: 'acc', header: 'On account', align: 'right', cell: (p) => <span className={`${money} ${p.on_account < 0 ? 'text-danger' : ''}`}>{formatINR(p.on_account)}</span> },
    { id: 'net', header: 'Net', align: 'right', cell: (p) => <span className={`${money} font-bold`}>{formatINR(p.net)}</span> },
  ]
  return (
    <div className="mt-8">
      <h2 className="mb-1 text-lg font-semibold">Credit balances and money on account</h2>
      <p className="mb-3 text-sm text-muted-foreground">{favour === 'theirs' ? 'In the client’s favour: a credit note past what they owed, or money they paid on account. A negative on-account figure is advance recovered on bills that the ledger never shows coming in.' : 'In our favour: a credit note past what we owed them, or an advance we paid on account.'}</p>
      <DataTable label="Credit balances and on account" rows={parties} columns={cols} rowKey={(p) => p.party} />
    </div>
  )
}

export default function OwedPage() {
  const { can } = useSession()
  // The tab is in the address, so the deep links, Back and a refresh all land on it. What is past due stays chosen from
  // one side to the other: the Finance Dashboard's overdue figure is both.
  const [params, setParams] = useSearchParams()
  const asked = params.get('tab')
  const tab: Tab = asked === 'owed' || asked === 'retention' || asked === 'outside' ? asked : 'owe'
  const setTab = (t: Tab) => setParams((was) => { const p = new URLSearchParams(was); p.set('tab', t); if (p.get('show') !== 'overdue') p.delete('show'); return p }, { replace: true })
  const recv = useOwedReceivables()
  const pay = useOwedPayables()
  const ret = useRetentionPage()
  const outside = useOutside()
  const [settle, setSettle] = useState<{ type: string; id: number; title: string; verb: 'Receive' | 'Pay' } | null>(null)
  const [releasing, setReleasing] = useState<Position | null>(null)
  const [cancelling, setCancelling] = useState<Release | null>(null)
  const [einvoice, setEinvoice] = useState<number | null>(null)
  const cancel = useAction((a: { r: Release; reason: string }) => cancelRelease(a.r.id, a.reason), { invalidate: [owedKeys.all], onSuccess: () => setCancelling(null) })
  const [certifying, setCertifying] = useState<Release | null>(null)
  const certify = useAction((a: { r: Release; comments: string }) => certifyRelease(a.r.id, a.comments), { invalidate: [owedKeys.all], onSuccess: () => setCertifying(null) })
  const canPay = can('bills.pay')
  const rules = usePaymentRules()

  const recvCols: TableColumn<Receivable>[] = [
    { id: 'no', header: 'Invoice', sort: (r) => r.number, cell: (r) => <div><span className="font-mono text-[13px] font-semibold">{r.number}</span><div className="text-xs text-muted-foreground">{r.kind}</div></div> },
    { id: 'cust', header: 'Customer', cell: (r) => <div className="max-w-xs"><div className="truncate">{r.customer || '-'}</div>{r.project && <div className="truncate text-xs text-muted-foreground">{r.project}</div>}</div> },
    { id: 'due', header: 'Due', hideBelow: 'md', sort: (r) => r.due_date, cell: (r) => formatDate(r.due_date) || '-' },
    { id: 'total', header: 'Total', hideBelow: 'lg', align: 'right', cell: (r) => <span className={money}>{formatINR(r.total)}</span> },
    { id: 'paid', header: 'Received', hideBelow: 'lg', align: 'right', cell: (r) => <span className={money}>{formatINR(r.paid)}</span> },
    { id: 'out', header: 'Outstanding', align: 'right', sort: (r) => r.outstanding, cell: (r) => <span className={`${money} font-bold`}>{formatINR(r.outstanding)}</span> },
    { id: 'age', header: 'Age', cell: (r) => <div className="flex items-center gap-2"><Age r={r} />{r.doc_type && canPay && <Button size="sm" variant="outline" onClick={() => setSettle({ type: r.doc_type!, id: r.id, title: r.number, verb: 'Receive' })}>Receive</Button>}</div> },
  ]

  const payCols: TableColumn<Payable>[] = [
    { id: 'no', header: 'Bill', cell: (r) => <div><span className="font-mono text-[13px] font-semibold">{r.number}</span><div className="text-xs text-muted-foreground">{r.kind}</div></div> },
    { id: 'party', header: 'Party', cell: (r) => <div className="max-w-xs"><div className="truncate">{r.party || '-'}</div>{r.project && <div className="truncate text-xs text-muted-foreground">{r.project}</div>}</div> },
    {
      id: 'due', header: 'Due', hideBelow: 'md',
      cell: (r) => (
        <div>
          {formatDate(r.due_date) || '-'}
          {r.msme && (
            <div className="mt-0.5">
              <Badge tone={r.msme.days_left < 0 ? 'danger' : r.msme.days_left <= 7 ? 'warning' : 'info'}
                title={`${r.msme.kind === 'micro' ? 'Micro' : 'Small'} enterprise ${r.msme.udyam}: pay by ${formatDate(r.msme.due)} (45 days at most). Unpaid past it, the expense is disallowed for tax (43B(h)) and interest is owed.`}>
                MSME {r.msme.days_left < 0 ? `${-r.msme.days_left} days past 45` : `pay by ${formatDate(r.msme.due)}`}
              </Badge>
            </div>
          )}
        </div>
      ),
    },
    { id: 'out', header: 'Outstanding', align: 'right', sort: (r) => r.outstanding, cell: (r) => <span className={`${money} font-bold`}>{formatINR(r.outstanding)}</span> },
    { id: 'ap', header: 'Approval', hideBelow: 'md', cell: (r) => <ApprovalBadge r={r} on={!!rules.data?.on} /> },
    { id: 'age', header: 'Age', cell: (r) => <div className="flex items-center gap-2"><Age r={r} />{r.doc_type && r.approved !== false && canPay && <Button size="sm" variant="outline" onClick={() => setSettle({ type: r.doc_type!, id: r.id, title: r.number, verb: 'Pay' })}>Pay</Button>}</div> },
  ]

  const posCols = (contractor: boolean): TableColumn<Position>[] => [
    { id: 'order', header: 'Order', cell: (p) => <div><span className="font-mono text-[13px] font-semibold">{p.order_number || '-'}</span><div className="text-xs text-muted-foreground">{p.project}</div></div> },
    { id: 'party', header: contractor ? 'Contractor' : 'Client', cell: (p) => p.party || '-' },
    { id: 'held', header: 'Held', hideBelow: 'md', align: 'right', cell: (p) => <span className={money}>{formatINR(p.held)}</span> },
    { id: 'rel', header: 'Released', hideBelow: 'md', align: 'right', cell: (p) => <span className={money}>{formatINR(p.released)}</span> },
    { id: 'bal', header: 'Still held', align: 'right', cell: (p) => <span className={`${money} font-bold`}>{formatINR(p.balance)}</span> },
    {
      id: 'st',
      header: contractor ? 'Defects period' : 'Job',
      cell: (p) =>
        contractor ? (p.dlp_ends ? (p.dlp_over && p.balance > 0 ? <Badge tone="warning">ended {p.dlp_ends} - pay it</Badge> : `ends ${p.dlp_ends}`) : <span className="text-muted-foreground">not set on the order</span>) : p.dlp_ends && p.balance > 0 && !p.dlp_over ? `defects period ends ${p.dlp_ends}` : p.balance <= 0 ? <Badge tone="success">all released</Badge> : p.finished ? <Badge tone="danger">job finished - claim it</Badge> : <Badge>{p.job_status || 'running'}</Badge>,
    },
    // Owing a contractor money is a decision, as certifying their bill is.
    // The same rights the server asks for: a contractor's needs subcontracts.approve, a claim on the client billing or accounts.
    { id: 'act', header: '', align: 'right', cell: (p) => (p.over_released ? <Badge tone="danger">{formatINR(p.over_released)} over-released</Badge> : p.balance > 0 && (contractor ? can('retention.prepare') : can('billing.manage') || can('accounts.manage')) ? <Button size="sm" variant="outline" onClick={() => setReleasing(p)}>Release</Button> : null) },
  ]

  const relCols: TableColumn<Release>[] = [
    { id: 'no', header: 'Release', cell: (r) => <div><span className="font-mono text-[13px] font-semibold">{r.number}</span><div className="text-xs text-muted-foreground">{formatDate(r.release_on)} · {r.stage}</div></div> },
    { id: 'party', header: 'Party', cell: (r) => <div>{r.party || '-'}<div className="text-xs text-muted-foreground">{r.side === 'client' ? 'client' : 'contractor'} · {r.order_number}</div></div> },
    { id: 'amt', header: 'Amount', hideBelow: 'md', align: 'right', cell: (r) => <span className={money}>{formatINR(r.amount)}</span> },
    { id: 'net', header: 'With GST', align: 'right', cell: (r) => <div className={`${money} font-bold`}>{formatINR(r.net_amount)}<div className="text-xs font-normal text-muted-foreground">GST {formatINR(r.gst_amount)}</div></div> },
    { id: 'out', header: 'Outstanding', hideBelow: 'lg', align: 'right', cell: (r) => <span className={money}>{formatINR(r.outstanding)}</span> },
    {
      id: 'st',
      header: 'Status',
      cell: (r) => (
        <div>
          <Badge tone={r.status === 'PAID' ? 'success' : r.status === 'CANCELLED' ? 'neutral' : 'warning'}>{r.status === 'CERTIFIED' ? (r.side === 'client' ? 'to receive' : 'to pay') : r.status === 'SUBMITTED' ? 'to certify' : r.status.toLowerCase()}</Badge>
          {r.override_note && <div className="mt-1 max-w-xs text-xs text-muted-foreground">{r.override_note}</div>}
        </div>
      ),
    },
    {
      id: 'act',
      header: '',
      align: 'right',
      cell: (r) => (
        <div className="flex flex-wrap items-center justify-end gap-1.5">
          {r.status === 'CERTIFIED' && r.outstanding > 0 && canPay && <Button size="sm" variant="outline" onClick={() => setSettle({ type: 'retention_release', id: r.id, title: r.number, verb: r.side === 'client' ? 'Receive' : 'Pay' })}>{r.side === 'client' ? 'Receive' : 'Pay'}</Button>}
          <Button size="sm" variant="outline" asChild><a href={`/api/retention/releases/${r.id}/export.xlsx`}>Sheet</a></Button>
          {r.side === 'client' && r.status !== 'CANCELLED' && can('accounts.manage') && <Button size="sm" variant="outline" onClick={() => setEinvoice(r.id)}>e-Invoice</Button>}
          {r.status === 'SUBMITTED' && can('retention.certify') && <Button size="sm" onClick={() => setCertifying(r)}>Certify</Button>}
          {((r.status === 'CERTIFIED' && !r.settled && canPay) || (r.status === 'SUBMITTED' && (can('retention.prepare') || can('billing.manage') || can('accounts.manage')))) && <Button size="sm" variant="outline" onClick={() => setCancelling(r)}>Cancel</Button>}
        </div>
      ),
    },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="retention_release" id={r.id} label={r.number} noun="retention release" /> },
  ]

  // Site-wise: one project's bills and retention, out of everybody's.
  const [site, setSite] = useState(() => params.get('site') ?? '')
  // Some lists name a project with its number in front ("JOB-0002 VIZAG SITE"), some by its name alone: one entry each.
  const siteOf = (p: string) => (p || '').replace(/^[A-Z0-9][A-Z0-9/-]*\d\s+/, '').trim()
  const sites = useMemo(() => [...new Set([...(recv.data?.rows ?? []), ...(pay.data?.rows ?? []), ...(ret.data?.positions ?? []), ...(outside.data?.rows ?? [])].map((r) => siteOf(r.project)).filter(Boolean))].sort(), [recv.data, pay.data, ret.data, outside.data])
  const onSite = <T extends { project: string }>(rows: T[] | undefined) => (rows ?? []).filter((r) => !site || siteOf(r.project) === site)
  const recvRows = onSite(recv.data?.rows)
  const payRows = onSite(pay.data?.rows)
  const positions = onSite(ret.data?.positions)
  // With a project chosen the cards are that project's, as the lists under them are.
  const sum = <T extends { outstanding: number }>(rows: T[], test: (r: T) => boolean = () => true) => rows.filter(test).reduce((n, r) => n + r.outstanding, 0)
  const late = (r: { bucket: string }) => r.bucket !== 'Not due'
  const old = (r: { bucket: string }) => r.bucket === '90+'
  const rs: Record<string, number> = site ? { owed: sum(recvRows), overdue: sum(recvRows, late), over_90: sum(recvRows, old), worst_days: Math.max(0, ...recvRows.map((r) => r.days_overdue)) } : recv.data?.summary ?? {}
  const ps: Record<string, number> = site ? { owed: sum(payRows), overdue: sum(payRows, late), over_90: sum(payRows, old), awaiting_approval: sum(payRows, (r) => !r.approved) } : pay.data?.summary ?? {}
  const bal = (test: (p: Position) => boolean) => positions.filter(test).reduce((n, p) => n + p.balance, 0)
  const orders = new Set(positions.map((p) => `${p.side} ${p.order_number}`))
  const releases = (ret.data?.releases ?? []).filter((r) => !site || orders.has(`${r.side} ${r.order_number}`))
  const t = site ? {
    client_held: bal((p) => p.side === 'client'), client_on_finished: bal((p) => p.side === 'client' && p.finished), client_to_receive: sum(releases, (r) => r.side === 'client' && r.status !== 'CANCELLED'),
    contractor_held: bal((p) => p.side === 'contractor'), contractor_dlp_over: bal((p) => p.side === 'contractor' && p.dlp_over),
  } : ret.data?.summary
  const owedCards = useCardViews({
    overdue: { label: 'Past due', test: late },
    old: { label: 'Over 90 days', test: old },
    worst: { label: 'Worst debt', test: (r: Receivable) => r.days_overdue > 0 && r.days_overdue === rs.worst_days },
  })
  const oweCards = useCardViews({
    overdue: { label: 'Past due', test: late },
    approval: { label: 'Waiting on approval', test: (r: Payable) => !r.approved },
    old: { label: 'Over 90 days', test: old },
  })
  const heldCards = useCardViews({
    clients: { label: 'Client is holding', test: (p: Position) => p.side === 'client' && p.balance !== 0 },
    contractors: { label: 'We hold from contractors', test: (p: Position) => p.side === 'contractor' && p.balance !== 0 },
    finished: { label: 'On finished jobs', test: (p: Position) => p.side === 'client' && p.finished },
    dueback: { label: 'Contractors due back', test: (p: Position) => p.side === 'contractor' && p.dlp_over },
  })
  const releaseCards = useCardViews({ toreceive: { label: 'Released, still to receive', test: (r: Release) => r.side === 'client' && r.status !== 'CANCELLED' && r.outstanding > 0 } })
  const siteTotal = tab === 'owed' ? recvRows.reduce((n, r) => n + r.outstanding, 0) : tab === 'owe' ? payRows.reduce((n, r) => n + r.outstanding, 0) : 0
  return (
    <>
      <PageHeader eyebrow="Accounts" title={tab === 'owe' ? 'Money to Pay' : tab === 'owed' ? 'Money to Receive' : tab === 'outside' ? 'Not in Accounts Yet' : 'Retention Money'}
        description={tab === 'owe' ? 'Every approved supplier and contractor bill still to be paid. Accounts pay them - through Payment Approvals when that is switched on.' : tab === 'outside' ? 'Costs and deposits recorded with the machines, hires, tenders and work orders that the bank book and ledgers do not have. Bring each one in here.' : 'Who owes what today, and the retention nobody chases. Money that is not late yet is kept apart from money that is.'} />
      <div className="mb-5 flex flex-wrap items-center gap-3">
        <Tabs label="View" value={tab} onChange={setTab} items={[{ value: 'owe', label: 'Money to pay' }, { value: 'owed', label: 'Money to receive' }, { value: 'retention', label: 'Retention money' }, { value: 'outside', label: `Not in Accounts yet${outside.data?.summary.count ? ` (${outside.data.summary.count})` : ''}` }]} />
        <div className="w-64"><Select aria-label="Project" value={site} onChange={(e) => setSite(e.target.value)} placeholder="All projects" options={sites.map((p) => ({ value: p, label: p }))} /></div>
        {site && (tab === 'owe' || tab === 'owed') && <span className="text-sm text-muted-foreground">{site}: <strong className="tabular text-foreground">{formatINR(siteTotal)}</strong> {tab === 'owe' ? 'to pay' : 'to receive'}</span>}
      </div>

      {tab === 'owed' && (
        <>
          <StatGrid className="xl:grid-cols-4">
            <Stat {...owedCards.all()} label="Owed to us" value={compactINR(rs.owed)} loading={recv.isPending} />
            <Stat {...owedCards.card('overdue')} label="Past due" value={compactINR(rs.overdue)} tone={rs.overdue ? 'warning' : undefined} loading={recv.isPending} />
            <Stat {...owedCards.card('old')} label="Over 90 days" value={compactINR(rs.over_90)} tone={rs.over_90 ? 'danger' : undefined} loading={recv.isPending} />
            <Stat {...owedCards.card('worst')} label="Worst debt" value={`${rs.worst_days ?? 0} days`} loading={recv.isPending} />
          </StatGrid>
          <AgeingStrip buckets={recv.data?.buckets} total={rs.owed ?? 0} />
          {owedCards.note}
          <DataTable label="Owed to us" rows={owedCards.of(recvRows)} columns={recvCols} rowKey={(r) => `${r.doc_type ?? 'inv'}-${r.id}`} loading={recv.isPending} empty="Nobody owes anything. Nothing to chase." />
          <InTheirFavour parties={recv.data?.parties ?? []} credits={recv.data?.credits ?? []} who="Client" favour="theirs" />
        </>
      )}
      {tab === 'owe' && (
        <>
          <StatGrid className="xl:grid-cols-4">
            <Stat {...oweCards.all()} label="We owe" value={compactINR(ps.owed)} loading={pay.isPending} />
            <Stat {...oweCards.card('overdue')} label="Past due" value={compactINR(ps.overdue)} tone={ps.overdue ? 'danger' : undefined} loading={pay.isPending} />
            <Stat {...oweCards.card('approval')} label="Waiting on approval" value={compactINR(ps.awaiting_approval)} loading={pay.isPending} />
            <Stat {...oweCards.card('old')} label="Over 90 days" value={compactINR(ps.over_90)} loading={pay.isPending} />
          </StatGrid>
          {(ps.msme_overdue > 0 || ps.msme_due_soon > 0) && (
            <p role="alert" className="mb-4 rounded-lg border border-danger/30 bg-danger-soft/40 px-3 py-2 text-sm">
              <span className="font-semibold">MSME suppliers: </span>
              {ps.msme_overdue > 0 && `${formatINR(ps.msme_overdue)} is past the 45 days - unpaid, it is disallowed as an expense this year (43B(h)) and interest is owed. `}
              {ps.msme_due_soon > 0 && `${formatINR(ps.msme_due_soon)} falls due within a week.`}
            </p>
          )}
          <AgeingStrip buckets={pay.data?.buckets} total={ps.owed ?? 0} />
          {oweCards.note}
          <DataTable label="We owe" rows={oweCards.of(payRows)} columns={payCols} rowKey={(r) => `${r.doc_type ?? 'b'}-${r.id}`} loading={pay.isPending} empty="Nothing outstanding." />
          <InTheirFavour parties={pay.data?.parties ?? []} credits={pay.data?.credits ?? []} who="Party" favour="ours" />
        </>
      )}
      {tab === 'outside' && <OutsideTab onSite={(r) => !site || siteOf(r.project) === site} />}
      {tab === 'retention' && (
        <>
          <StatGrid>
            <Stat {...heldCards.card('clients')} label="Client is holding" value={compactINR(t?.client_held)} loading={ret.isPending} />
            <Stat {...heldCards.card('finished')} label="On finished jobs" value={compactINR(t?.client_on_finished)} loading={ret.isPending} />
            <Stat {...releaseCards.card('toreceive')} label="Released, still to receive" value={compactINR(t?.client_to_receive)} loading={ret.isPending} />
            <Stat {...heldCards.card('contractors')} label="We hold from contractors" value={compactINR(t?.contractor_held)} loading={ret.isPending} />
            <Stat {...heldCards.card('dueback')} label="Contractors due back" value={compactINR(t?.contractor_dlp_over)} tone={t?.contractor_dlp_over ? 'warning' : undefined} loading={ret.isPending} />
          </StatGrid>
          {heldCards.note}
          <h2 className="mb-3 text-lg font-semibold">Held by clients</h2>
          <DataTable label="Retention held by clients" rows={heldCards.of(positions).filter((p) => p.side === 'client')} columns={posCols(false)} rowKey={(p) => `c-${p.order_id}`} loading={ret.isPending} empty="Nothing held back yet. Retention appears once a bill is certified." className="mb-8" />
          <h2 className="mb-3 text-lg font-semibold">Held by us, from contractors</h2>
          <DataTable label="Retention held from contractors" rows={heldCards.of(positions).filter((p) => p.side === 'contractor')} columns={posCols(true)} rowKey={(p) => `g-${p.order_id}`} loading={ret.isPending} empty="No contractor has retention with us." className="mb-8" />
          {releaseCards.note}
          <h2 className="mb-3 text-lg font-semibold">Releases</h2>
          <DataTable label="Retention releases" rows={releaseCards.of(releases)} columns={relCols} rowKey={(r) => r.id} loading={ret.isPending} empty="No retention released yet." />
        </>
      )}

      <ReleaseModal position={releasing} stages={ret.data?.stages ?? []} onClose={() => setReleasing(null)} />
      <EInvoiceModal docType="retention_release" docId={einvoice} onClose={() => setEinvoice(null)} />
      {settle && <PayModal docType={settle.type} docId={settle.id} title={settle.title} verb={settle.verb} open onOpenChange={(o) => !o && setSettle(null)} invalidate={[owedKeys.all, ['dashboard']]} />}
      <ConfirmDialog
        open={!!certifying}
        onOpenChange={(o) => !o && setCertifying(null)}
        title={`Certify ${certifying?.number ?? 'this release'}?`}
        description={certifying ? `${formatINR(certifying.net_amount)} becomes owed to ${certifying.party || 'the contractor'}. Raised by ${certifying.created_by_name || 'staff'}; somebody else certifies it.` : undefined}
        confirmLabel="Certify"
        reason={{ label: 'Note (the Master gives the reason here when a check still holds it)' }}
        loading={certify.isPending}
        onConfirm={(comments) => {
          if (certifying) certify.mutate({ r: certifying, comments })
        }}
      />
      <ConfirmDialog open={!!cancelling} onOpenChange={(o) => !o && setCancelling(null)} title={`Cancel ${cancelling?.number ?? 'this release'}?`} description="The retention goes back to being held." confirmLabel="Cancel the release" tone="danger" reason={{ label: 'Why is this release being cancelled?', required: true }} loading={cancel.isPending} onConfirm={(reason) => { if (cancelling) cancel.mutate({ r: cancelling, reason }) }} />
    </>
  )
}

/** The bill's approval, then its payment's: what the accounts head or the MD decided in Payment Approvals shows here. */
function ApprovalBadge({ r, on }: { r: Payable; on: boolean }) {
  const q = r.payment_request
  if (q) {
    const tone = q.status === 'APPROVED' ? 'success' : q.status === 'REJECTED' || q.status === 'EXPIRED' ? 'danger' : 'warning'
    const text = q.status === 'APPROVED' ? 'approved - to pay' : q.label.toLowerCase()
    return <Badge tone={tone} title={`${q.number}${q.by ? `, ${q.by}` : ''}: ${formatINR(q.amount)}. Decided in Payment Approvals.`}>{text}</Badge>
  }
  if (!r.approved) return <Badge tone="warning">bill not approved</Badge>
  return on ? <Badge tone="neutral" title="Pay it to send it for approval; the accounts head decides in Payment Approvals.">not sent</Badge> : <Badge tone="success">approved</Badge>
}
