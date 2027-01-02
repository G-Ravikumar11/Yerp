import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { AlertTriangle, ChevronDown, ChevronRight, Download, Pencil, Upload } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { ProjectPicker } from '@/components/data/ProjectPicker'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, Card, Field, NumField, Stat, StatGrid, Tabs, Textarea } from '@/components/ui'
import { budgetFileUrl, budgetKey, pct, saveBudgetSettings, useBudget, type Budget, type BudgetRow, type BudgetSettings } from '@/api/budgeting'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { cn, compactINR, formatINR, formatRate } from '@/lib/utils'
import { plural } from '@/lib/format'
import { BudgetApproval } from './BudgetApproval'
import { BudgetLineModal } from './BudgetLineModal'
import { EarnedValueView } from './EarnedValue'
import { BudgetControlView } from './BudgetControlView'
import { BudgetUploadModal } from './BudgetUploadModal'
import { jump } from '@/components/data/cardViews'

/** A table row: a priced BOQ line, or one of the BOQ's section headings standing above the lines of its section. */
type Row = BudgetRow & { heading?: boolean }
const headingRow = (h: Budget['headings'][number], lines: number): Row => ({ key: 'h:' + h.key, under: h.key, item_no: h.item_no, description: h.description, heading: true, quantity: lines, level: h.level ?? 0 } as unknown as Row)

type Show = 'all' | 'todo' | 'loss' | 'material' | 'labour' | 'other' | 'budgeted'
const PICK: Record<Show, (r: BudgetRow) => boolean> = {
  all: () => true, todo: (r) => !r.budgeted, loss: (r) => (r.profit ?? 0) < 0 && r.budgeted,
  material: (r) => r.budgeted && r.material > 0, labour: (r) => r.budgeted && r.labour > 0, other: (r) => r.budgeted && r.other > 0, budgeted: (r) => r.budgeted,
}
const PICKED: Partial<Record<Show, string>> = { material: 'With material', labour: 'With labour', other: 'With plant & other', budgeted: 'Budgeted' }

/** Our own cost for every line of the client's BOQ - material, labour and the rest - against what the BOQ pays, and the profit between them. */
export default function BudgetingPage() {
  const { can, masterOr } = useSession()
  // The BOQ's rate is the client's price, and beside our cost it is the profit: the rate, the BOQ amount, the profit and the
  // margin are shown only to whom the Master shows the BOQ's prices. The cost columns are everybody's who budgets.
  const prices = can('boq.prices')
  const [params, setParams] = useSearchParams()
  // The budget filled in Excel, uploaded back: the Master only.
  const [uploading, setUploading] = useState(false)
  const job = Number(params.get('job')) || 0
  const setJob = (id: number) => setParams((p) => { const q = new URLSearchParams(p); if (id) q.set('job', String(id)); else q.delete('job'); return q }, { replace: true })
  const [show, setShow] = useState<Show>('all')
  const [lit, setLit] = useState('')  // which card opened the lines: three of them open the budgeted ones
  // The budget as priced, or the budget against what has been spent and done (earned value).
  const [view, setView] = useState<'budget' | 'actual' | 'control'>('budget')
  const [editing, setEditing] = useState<BudgetRow | null>(null)
  // Sections start folded; the arrow on a heading opens it and a second click folds it again. Keyed by the heading, which stays the same.
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const toggle = (heading: string) => setOpen((o) => ({ ...o, [heading]: !o[heading] }))
  const q = useBudget(job)
  const b = q.data
  const t = b?.total
  const setsBudget = can('budget.edit')
  // While the budget waits for a signature nobody changes it; the server refuses it too.
  const locked = !!b?.approval?.locked
  const edit = setsBudget && !locked
  // The percentages and assumptions as typed, kept here so that Save draft and Send for approval take them along.
  const [typed, setTyped] = useState<(BudgetSettings & { job: number }) | null>(null)
  const kept: BudgetSettings = { overhead_percent: b?.overhead_percent ?? 0, contingency_percent: b?.contingency_percent ?? 0, note: b?.note ?? '' }
  const settings: BudgetSettings = typed && typed.job === job && !locked ? { overhead_percent: typed.overhead_percent, contingency_percent: typed.contingency_percent, note: typed.note } : kept
  const dirty = settings.overhead_percent !== kept.overhead_percent || settings.contingency_percent !== kept.contingency_percent || settings.note !== kept.note

  const lines = (b?.rows ?? []).filter(PICK[show])
  // A card opens the lines its figure is made of; pressed again, every line.
  const pick = (v: Show, by: string) => { const on = v !== 'all' && show === v && lit === by; return { active: on, onClick: () => { setShow(on ? 'all' : v); setLit(by); jump('budget-lines').onClick() } } }
  // All lines are shown with the BOQ's headings in bold above their sections, each section folded or open; a filtered view shows
  // only the lines asked for.
  const headings = b?.headings ?? []
  // A main heading holds its sub-headings: it counts every line under them, and folding it folds them too.
  const above = new Map(headings.map((h) => [h.key, h.path ?? []]))
  const within = (under: string) => (under ? [...(above.get(under) ?? []), under] : [])
  const count = (heading: string) => (b?.rows ?? []).filter((r) => within(r.under).includes(heading)).length
  const showing = (under: string) => within(under).every((k) => open[k])
  const rows: Row[] = show !== 'all' ? lines : [
    ...lines.flatMap((r) => [
      ...headings.filter((h) => h.before === r.key && (h.path ?? []).every((k) => open[k])).map((h) => headingRow(h, count(h.key))),
      ...(!r.under || showing(r.under) ? [r] : []),
    ]),
    ...headings.filter((h) => h.before === '' && (h.path ?? []).every((k) => open[k])).map((h) => headingRow(h, count(h.key))),
  ]
  const allOpen = headings.length > 0 && headings.every((h) => open[h.key])
  const setAll = (value: boolean) => setOpen(Object.fromEntries(headings.map((h) => [h.key, value])))
  const none = <span aria-hidden="true" />
  const cols: TableColumn<Row>[] = ([
    { id: 'no', header: 'Item', cell: (r) => (r.heading ? <strong>{r.item_no}</strong> : r.item_no || '-'), width: '4.5rem', sort: (r) => r.item_no },
    { id: 'what', header: 'Description', cell: (r) => (r.heading
      ? (
        <button type="button" onClick={(e) => { e.stopPropagation(); toggle(r.under) }} aria-expanded={!!open[r.under]} aria-label={`${open[r.under] ? 'Hide' : 'Show'} the lines under ${r.description}`}
          style={{ paddingLeft: `${((r as unknown as { level?: number }).level ?? 0) * 1.25}rem` }}
          className={cn('flex min-w-[10rem] max-w-[22rem] items-center gap-2 text-left font-bold', ((r as unknown as { level?: number }).level ?? 0) === 0 && 'uppercase')}>
          {open[r.under] ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}
          <span>{r.description}</span>
          <span className="text-xs font-normal normal-case text-muted-foreground">{r.quantity} {r.quantity === 1 ? 'line' : 'lines'}</span>
        </button>
      )
      : <div className="min-w-[10rem] max-w-[22rem]"><p>{r.description}{r.grade && <Badge tone="neutral" className="ml-1.5 align-middle">{r.grade}</Badge>}</p><p className="text-xs text-muted-foreground">{r.group_code}{r.group_code && ' · '}{r.quantity} {r.uom}</p></div>), sort: (r) => r.description },
    { id: 'rate', header: 'BOQ rate', align: 'right', cell: (r) => (r.heading ? none : formatRate(r.rate)), hideBelow: 'lg', sort: (r) => r.rate },
    { id: 'rev', header: 'BOQ amount', align: 'right', cell: (r) => (r.heading ? none : r.rate_only ? 'Rate only' : formatINR(r.revenue)), sort: (r) => r.revenue },
    { id: 'cost', header: 'Our cost', align: 'right', cell: (r) => (r.heading ? none : r.budgeted ? <div><p>{formatINR(r.cost)}</p><p className="ml-auto max-w-[10rem] text-xs text-muted-foreground">Mat {compactINR(r.material)} · Lab {compactINR(r.labour)} · Other {compactINR(r.other)}</p>{(r.wastage_mismatches ?? 0) > 0 && <Badge tone="warning" className="mt-1" title={r.items.filter((i) => i.has_wastage_mismatch).map((i) => `${i.description}: ${i.mismatch_message}`).join('\n')}>Wastage % differs from store norm</Badge>}</div> : <Badge tone="warning">Not budgeted</Badge>), sort: (r) => r.cost },
    // Work orders against the budget: what contractors were given on the line, red where it is past labour + plant & other.
    { id: 'given', header: 'Given on WOs', align: 'right', hideBelow: 'md', cell: (r) => (r.heading || !r.given_out ? none : <span className={r.given_over ? 'font-semibold text-danger' : ''} title={r.given_over ? `More than the budget's labour + plant & other (${formatINR(r.labour + r.other)})` : `Budget for contractors: ${formatINR(r.labour + r.other)}`}>{formatINR(r.given_out)}</span>), sort: (r) => r.given_out ?? 0 },
    { id: 'profit', header: 'Profit', align: 'right', cell: (r) => (r.heading ? none : r.profit === null ? '-' : <span className={r.profit < 0 ? 'text-danger' : 'text-success'}>{formatINR(r.profit)}</span>), sort: (r) => r.profit ?? -Infinity },
    { id: 'margin', header: 'Margin', align: 'right', cell: (r) => (r.heading ? none : r.margin === null ? '-' : <span className={r.margin < 0 ? 'text-danger' : ''}>{pct(r.margin)}</span>), hideBelow: 'sm', sort: (r) => r.margin ?? -Infinity },
    ...(edit ? [{ id: 'edit', header: '', width: '3rem', cell: (r: Row) => (r.heading ? none : <Pencil className="size-4 text-muted-foreground" aria-label={`Budget ${r.description}`} />) }] : []),
  ] as TableColumn<Row>[]).filter((c) => prices || !['rate', 'rev', 'profit', 'margin'].includes(c.id))

  return (
    <div>
      <PageHeader eyebrow="Projects" title="Budgeting" description="Price each line of the client's BOQ with our own cost - material, labour and the rest - and see the profit before the work is bought."
        actions={<>
          <Button variant="outline" disabled={!b?.boq} onClick={() => window.open(budgetFileUrl(job), '_blank')}><Download /> Excel</Button>
          {masterOr('budget.upload') && <Button variant="outline" disabled={!b?.boq || locked} title={locked ? 'The budget is waiting for approval' : undefined} onClick={() => setUploading(true)}><Upload /> Upload Excel</Button>}
        </>} />
      {uploading && job > 0 && <BudgetUploadModal job={job} onClose={() => setUploading(false)} />}
      <div className="mb-4 flex flex-wrap items-end gap-4"><ProjectPicker value={job} onChange={setJob} id="bud-job" /></div>
      {job > 0 && b?.boq && <div className="mb-4 max-w-md"><Tabs label="Budgeting views" value={view} onChange={setView} items={[{ value: 'budget', label: 'Budget' }, { value: 'actual', label: 'Against actual' }, { value: 'control', label: 'HO QS control' }]} /></div>}
      {job > 0 && b?.boq && view === 'actual' && <EarnedValueView job={job} />}
      {job > 0 && b?.boq && view === 'control' && <BudgetControlView job={job} onEdit={edit ? (key) => setEditing(b.rows.find((r) => r.key === key) ?? null) : undefined} />}
      {job > 0 && !q.isPending && !b?.boq && (
        <Card className="p-6 text-sm text-muted-foreground">This project has no BOQ yet. Add one under Clients &gt; BOQ and its lines will appear here to be priced.</Card>
      )}
      {view === 'budget' && (job === 0 || q.isPending || b?.boq) && (<>
        {job > 0 && b?.boq && b.approval && <BudgetApproval key={job} job={job} b={b} edit={setsBudget} prices={prices} settings={settings} dirty={dirty} onSaved={() => setTyped(null)} />}
        <StatGrid>
          {prices && <Stat {...pick('all', 'BOQ value')} label="BOQ value" value={compactINR(t?.boq_value)} sub={t ? `${plural(t.lines, 'line')}, ${t.lines_budgeted} budgeted${t.lines_over_given ? `, ${t.lines_over_given} given past budget` : ''}` : undefined} loading={q.isPending && job > 0} />}
          <Stat {...pick('material', 'Material')} label="Material" value={compactINR(t?.material)} loading={q.isPending && job > 0} />
          <Stat {...pick('labour', 'Labour')} label="Labour" value={compactINR(t?.labour)} loading={q.isPending && job > 0} />
          <Stat {...pick('other', 'Plant & other')} label="Plant & other" value={compactINR(t?.other)} loading={q.isPending && job > 0} />
          <Stat {...pick('budgeted', 'Overheads and contingency')} label="Overheads and contingency" value={compactINR((t?.overheads ?? 0) + (t?.contingency ?? 0))} loading={q.isPending && job > 0} />
          <Stat {...pick('budgeted', 'Our cost')} label="Our cost" value={compactINR(t?.cost)} loading={q.isPending && job > 0} />
          {prices && <><Stat {...pick('budgeted', 'Profit')} label="Profit" value={t && t.lines_budgeted ? compactINR(t.profit) : '-'} tone={t && t.lines_budgeted ? (t.profit < 0 ? 'danger' : 'success') : undefined}
            sub={t && t.margin !== null ? `${pct(t.margin)} on the budgeted lines` : 'Budget a line to see it'} loading={q.isPending && job > 0} />
          <Stat {...pick('all', 'Whole BOQ at this margin')} label="Whole BOQ at this margin" value={t?.projected_profit != null ? compactINR(t.projected_profit) : '-'}
            sub={t && t.unbudgeted_value > 0 ? `${compactINR(t.unbudgeted_value)} of BOQ still unbudgeted` : undefined} loading={q.isPending && job > 0} /></>}
        </StatGrid>
        {b && (t?.wastage_mismatches ?? 0) > 0 && (
          <div role="alert" className="mt-4 rounded-md border border-warning/40 bg-warning-soft p-3 text-sm">
            <p className="flex items-center gap-2 font-semibold text-warning"><AlertTriangle className="size-4" aria-hidden /> Wastage Percentage Mismatch</p>
            <p className="mt-1">{plural(t!.wastage_mismatches!, 'material')} in this budget {t!.wastage_mismatches === 1 ? 'has' : 'have'} a Budgeting wastage % that differs from the Store Material Norm. The Store Norm wastage percentage is being used for Budgeting calculations; the budget's own figure is kept as it was entered.</p>
            <ul className="mt-1.5 space-y-0.5 text-xs">
              {b.rows.flatMap((r) => r.items.filter((i) => i.has_wastage_mismatch).map((i) => ({ r, i }))).slice(0, 8).map(({ r, i }, n) => (
                <li key={n}><span className="font-medium">{r.item_no ? `${r.item_no} ` : ''}{r.description.split('\n')[0].slice(0, 50)} - {i.description}</span>: Budgeting Wastage: {i.budgeting_wastage_percent}% · Store Norm Wastage: {i.store_norm_wastage_percent}% · Effective Wastage Used: {i.effective_wastage_percent}%</li>
              ))}
              {t!.wastage_mismatches! > 8 && <li>and {t!.wastage_mismatches! - 8} more - marked on their lines below.</li>}
            </ul>
          </div>
        )}
        {b && edit && <Settings job={job} value={settings} dirty={dirty} onChange={(v) => setTyped({ ...v, job })} onSaved={() => setTyped(null)} />}
        <div id="budget-lines" className="my-4 flex scroll-mt-28 flex-wrap items-center justify-between gap-3">
          <Tabs label="Show" value={show} onChange={setShow} items={[
            { value: 'all', label: `All lines (${b?.rows.length ?? 0})` },
            { value: 'todo', label: `Not budgeted (${t ? t.lines - t.lines_budgeted : 0})` },
            ...(prices ? [{ value: 'loss' as const, label: `Losing money (${t?.losing ?? 0})` }] : []),
            ...(PICKED[show] ? [{ value: show, label: `${PICKED[show]} (${lines.length})` }] : []),
          ]} />
          {show === 'all' && headings.length > 0 && <Button variant="outline" size="sm" onClick={() => setAll(!allOpen)}>{allOpen ? 'Fold all sections' : 'Open all sections'}</Button>}
          {prices && b && b.sections.length > 1 && <p className="text-xs text-muted-foreground">{b.sections.map((s) => `${s.group || 'Other'}: ${s.margin === null ? '-' : pct(s.margin)}`).join('  ·  ')}</p>}
        </div>
        <DataTable label="Budget by BOQ line" rows={rows} columns={cols} rowKey={(r) => r.key} loading={q.isPending && job > 0}
          empty={show === 'all' ? 'The BOQ has no priced lines.' : show === 'todo' ? 'Every line is budgeted.' : show === 'loss' ? 'No budgeted line is losing money.' : 'No budgeted line has any.'}
          rowClassName={(r) => (r.heading ? 'font-semibold bg-surface/60 cursor-pointer' : undefined)}
          onRowClick={(r) => { if (r.heading) toggle(r.under); else if (edit) setEditing(r) }} />
      </>)}
      {editing && b && <BudgetLineModal job={job} row={editing} overhead={b.overhead_percent} contingency={b.contingency_percent} onClose={() => setEditing(null)} />}
    </div>
  )
}

/** Overheads and contingency, as a share of the direct cost, and a note on what the budget assumes. */
function Settings({ job, value, dirty, onChange, onSaved }: { job: number; value: BudgetSettings; dirty: boolean; onChange: (v: BudgetSettings) => void; onSaved: () => void }) {
  const save = useAction(() => saveBudgetSettings(job, value), { invalidate: [budgetKey(job)], success: 'Budget settings saved', onSuccess: onSaved })
  return (
    <Card className="mt-4 p-4">
      <div className="grid grid-cols-1 items-end gap-4 sm:grid-cols-[10rem_10rem_1fr_auto]">
        <Field label="Overheads %" hint="Site and office, on direct cost" htmlFor="bud-oh"><NumField id="bud-oh" value={value.overhead_percent} onValue={(v) => onChange({ ...value, overhead_percent: v })} /></Field>
        <Field label="Contingency %" hint="Kept back for the unforeseen" htmlFor="bud-ct"><NumField id="bud-ct" value={value.contingency_percent} onValue={(v) => onChange({ ...value, contingency_percent: v })} /></Field>
        <Field label="Assumptions" htmlFor="bud-note"><Textarea id="bud-note" rows={1} value={value.note} onChange={(e) => onChange({ ...value, note: e.target.value })} placeholder="Rates as of, what is excluded..." /></Field>
        <Button disabled={!dirty} loading={save.isPending} onClick={() => save.mutate()}>Save</Button>
      </div>
    </Card>
  )
}
