import { useState } from 'react'
import { AlertTriangle, ChevronDown, ChevronRight, Download } from 'lucide-react'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, Stat, StatGrid } from '@/components/ui'
import { earnedValueFileUrl, useEarnedValue, type EvHeading, type EvLine } from '@/api/earnedValue'
import { LoadError } from '@/features/equipment/plantParts'
import { formatDate } from '@/lib/format'
import { cn, compactINR, formatINR } from '@/lib/utils'
import { jump } from '@/components/data/cardViews'

type Extra = { key: string; description: string; item_no: ''; level: number; ac: number; budget?: number; pv?: number; ev?: number; planned_percent?: number; done_percent?: number; cpi?: number | null; spi?: number | null; overrun?: boolean }
type Row = (EvHeading & { row: 'heading' }) | (EvLine & { row: 'line'; level: number }) | (Extra & { row: 'other' | 'total' })
/** So far above 1 that it is the cost that is missing, not the work that is cheap. */
const UNREAL = 10
const ratio = (v: number | null | undefined) => (v == null ? '-' : v >= UNREAL ? `${UNREAL}+` : v.toFixed(2))
const tone = (v: number | null | undefined) => (v == null ? undefined : v < 0.95 ? 'danger' : v < 1 ? 'warning' : 'success') as 'danger' | 'warning' | 'success' | undefined
const TEXT = { danger: 'font-semibold text-danger', warning: 'font-semibold text-warning', success: 'text-success' } as const
const per = (v: number) => `${Math.round(v * 10) / 10}%`

/** A table figure short enough for every column to fit, the whole amount on pointing at it. Nothing is a dash, not a row of noughts. */
function Amount({ value, className }: { value?: number; className?: string }) {
  return value ? <span title={formatINR(value)} className={className}>{compactINR(value)}</span> : <span className="text-muted-foreground">-</span>
}
const Ratio = ({ value }: { value?: number | null }) => <span className={value == null ? 'text-muted-foreground' : TEXT[tone(value)!]}>{ratio(value)}</span>

/** Budget against actual by BOQ heading and line: planned value, earned value, actual cost, CPI and SPI. */
export function EarnedValueView({ job }: { job: number }) {
  const q = useEarnedValue(job)
  const v = q.data
  const t = v?.total
  const [open, setOpen] = useState<Record<string, boolean>>({})
  const heads = v?.headings ?? []
  // The main headings over budget alone (what the card counts), each still opening onto what is under it; otherwise the whole table.
  const [over, setOver] = useState(false)
  const late = new Set(heads.filter((h) => h.overrun && h.level === 0).map((h) => h.key))
  const table = { onClick: () => { setOver(false); jump('ev-table').onClick() } }
  const other = v?.not_against_a_line
  // Headings in BOQ order, each opening onto its sub-headings and lines; only a heading whose headings above are open shows.
  const shown = (path: string[]) => path.every((k) => open[k])
  const rows: Row[] = []
  const line = (l: EvLine, level: number): Row => ({ ...l, row: 'line', level })
  for (const h of heads) {
    if (!shown(h.path)) continue
    rows.push({ ...h, row: 'heading' })
    if (open[h.key]) rows.push(...(v?.lines ?? []).filter((l) => l.path[l.path.length - 1] === h.key).map((l) => line(l, h.level + 1)))
  }
  // A line above the first heading stands on its own, so the rows always add up to the total under them.
  rows.push(...(v?.lines ?? []).filter((l) => !l.path.length).map((l) => line(l, 0)))
  if (t && rows.length) {
    if (other?.total) rows.push({ row: 'other', key: 'other', item_no: '', level: 0, description: 'Cost not against a BOQ line', ac: other.total })
    rows.push({ ...t, row: 'total', key: 'total', item_no: '', level: 0, description: 'Whole project', overrun: false })
  }
  const note = (r: EvLine) => [
    !r.budgeted ? 'not budgeted' : r.progress_from === '' ? 'no activity on the programme' : r.progress_from === 'heading' ? 'progress from its heading' : '',
    r.ac > 0 ? `material ${compactINR(r.material)} · contractors ${compactINR(r.subcontract)}` : '',
  ].filter(Boolean).join(' · ')
  const cols: TableColumn<Row>[] = [
    { id: 'what', header: 'Heading / line', cell: (r) => {
      const name = [r.item_no, r.description].filter(Boolean).join(' ')
      if (r.row === 'heading') return (
        <button type="button" onClick={() => setOpen((o) => ({ ...o, [r.key]: !o[r.key] }))} aria-expanded={!!open[r.key]} style={{ paddingLeft: `${r.level * 1.25}rem` }} className={cn('flex max-w-[20rem] items-center gap-2 text-left font-bold', r.level === 0 && 'uppercase')}>
          {open[r.key] ? <ChevronDown className="size-4 shrink-0" /> : <ChevronRight className="size-4 shrink-0" />}<span>{name}</span>
        </button>)
      if (r.row === 'line') return <div className="max-w-[20rem]" style={{ paddingLeft: `${r.level * 1.25}rem` }}><p className="line-clamp-2">{name}</p><p className="text-xs text-muted-foreground">{note(r)}</p></div>
      return <div className="max-w-[20rem]"><p>{name}</p>{r.row === 'other' && <p className="text-xs font-normal text-muted-foreground">{other?.kinds.map((k) => `${k.label} ${compactINR(k.amount)}`).join(' · ')}</p>}</div>
    } },
    { id: 'bud', header: 'Budget', align: 'right', cell: (r) => <Amount value={r.budget} /> },
    { id: 'pct', header: 'Plan / done', align: 'right', hideBelow: 'md', cell: (r) => (r.row === 'other' || !(r.planned_percent || r.done_percent) ? <span className="text-muted-foreground">-</span> : <span>{per(r.planned_percent ?? 0)} / {per(r.done_percent ?? 0)}</span>) },
    { id: 'pv', header: 'Planned', align: 'right', hideBelow: 'lg', cell: (r) => <Amount value={r.pv} /> },
    { id: 'ev', header: 'Earned', align: 'right', cell: (r) => <Amount value={r.ev} /> },
    { id: 'ac', header: 'Actual', align: 'right', cell: (r) => <><Amount value={r.ac} className={r.overrun ? 'font-semibold text-danger' : ''} />{r.overrun && <Badge tone="danger" className="ml-auto mt-1 flex w-fit">Over</Badge>}</> },
    { id: 'cpi', header: <span title="Cost: earned value / actual cost. Above 1, the work costs less than budgeted.">CPI</span>, align: 'right', hideBelow: 'sm', cell: (r) => <Ratio value={r.cpi} /> },
    { id: 'spi', header: <span title="Time: earned value / planned value. Above 1, ahead of the plan.">SPI</span>, align: 'right', hideBelow: 'sm', cell: (r) => <Ratio value={r.spi} /> },
  ]
  if (q.isError) return <LoadError message={q.error.message} retry={() => q.refetch()} />
  const behind = t?.spi != null ? Math.round((1 - t.spi) * 100) : 0
  const partial = (t?.cpi ?? 0) >= UNREAL
  const cost = t?.cpi != null ? Math.round((1 - t.cpi) * 100) : 0
  return (
    <section aria-label="Budget against actual">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <p className="max-w-3xl text-[13px] text-muted-foreground">As of {v ? formatDate(v.as_of) : '-'}. Earned value is the budget times how far the work is on the programme. Actual cost is everything spent on the project: what is booked against a BOQ line shows on that line, the rest at the foot of the table.</p>
        <Button variant="outline" size="sm" disabled={!v} onClick={() => window.open(earnedValueFileUrl(job), '_blank')}><Download /> Excel</Button>
      </div>
      <StatGrid className="xl:grid-cols-4">
        <Stat {...table} label="Budget" value={compactINR(t?.budget)} loading={q.isPending} />
        <Stat {...table} label="Planned value" value={compactINR(t?.pv)} sub={t ? `${per(t.planned_percent)} planned by today` : undefined} loading={q.isPending} />
        <Stat {...table} label="Earned value" value={compactINR(t?.ev)} sub={t ? `${per(t.done_percent)} done` : undefined} loading={q.isPending} />
        <Stat {...table} label="Actual cost" value={t?.ac ? compactINR(t.ac) : '-'} sub={!t ? undefined : !t.ac ? 'No cost entered yet' : other?.total ? `${compactINR(other.total)} not against a BOQ line` : 'All against BOQ lines'} loading={q.isPending} />
        <Stat {...table} label="Cost index (CPI)" value={ratio(t?.cpi)} tone={partial ? 'warning' : tone(t?.cpi)} sub={!t ? undefined : t.cpi == null ? 'Needs work done and actual cost' : partial ? 'Most of the cost is not entered yet' : cost > 0 ? `The work is worth ${cost}% less than it cost` : 'Within the budget for the work done'} loading={q.isPending} />
        <Stat {...table} label="Time index (SPI)" value={ratio(t?.spi)} tone={tone(t?.spi)} sub={!t ? undefined : t.spi == null ? 'Nothing planned by today' : behind > 0 ? `${behind}% behind the plan` : behind < 0 ? `${-behind}% ahead of the plan` : 'On plan'} loading={q.isPending} />
        <Stat {...table} label="Cost at completion" value={t?.eac != null && !partial ? compactINR(t.eac) : '-'} sub={!t ? undefined : partial ? 'Most of the cost is not entered yet' : t.vac != null ? `${t.vac < 0 ? 'over' : 'under'} budget by ${compactINR(Math.abs(t.vac))}` : 'Needs work done and actual cost'} tone={t?.vac != null && !partial && t.vac < 0 ? 'danger' : undefined} loading={q.isPending} />
        <Stat active={over} onClick={() => { setOver(!over); jump('ev-table').onClick() }} label="Headings over budget" value={t?.overruns ?? 0} tone={(t?.overruns ?? 0) > 0 ? 'danger' : undefined} sub="Cost more than the work done is worth" loading={q.isPending} />
      </StatGrid>
      {t && t.ev > 0 && !t.ac && (
        <p role="alert" className="my-3 flex items-start gap-2 rounded-md border border-warning/40 bg-warning-soft p-3 text-[13px]"><AlertTriangle className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden />
          <span>{compactINR(t.ev)} of work is done on the programme, but no cost has been entered for this project, so cost cannot be compared with the budget. It fills in from store issues, supplier bills on the project, contractors&apos; measured work, site diaries, plant and site expenses.</span></p>
      )}
      {t && t.lines_with_progress === 0 && t.budget > 0 && <p role="status" className="my-3 rounded-md border border-border bg-card p-3 text-[13px]">No activity on the programme is drawn on this BOQ, so nothing counts as done yet. Draw the programme from the BOQ in Planning &amp; Progress and earned value follows the work.</p>}
      <div id="ev-table" className="mt-4 scroll-mt-28">
        {over && <p role="status" className="mb-3 text-[13px] text-muted-foreground">Only the headings over budget. <button type="button" className="font-medium text-primary underline underline-offset-4" onClick={() => setOver(false)}>Show the whole project</button></p>}
        <DataTable label="Budget against actual by BOQ heading" rows={over ? rows.filter((r) => r.row !== 'other' && r.row !== 'total' && late.has(r.row === 'line' ? r.path[0] : (r as EvHeading).path[0] ?? r.key)) : rows} columns={cols} rowKey={(r) => r.row + ':' + r.key} loading={q.isPending}
          rowClassName={(r) => (r.row === 'total' ? 'font-bold bg-surface border-t-2' : r.row === 'heading' ? 'font-semibold bg-surface/60' : undefined)} empty="The BOQ has no priced lines." />
      </div>
    </section>
  )
}
