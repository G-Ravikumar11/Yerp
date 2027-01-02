import { useEffect, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { ChevronDown, ChevronUp, Download, FileUp, GitBranch, ListRestart, Plus, Save, Search, ShoppingCart } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataGrid, GridHelp, type Column, type GridHandle } from '@/components/grid'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, ConfirmDialog, Field, Input, Modal, Stat, StatGrid, Tabs, Textarea } from '@/components/ui'
import { FillQuantities } from './FillQuantities'
import {
  boqKeys,
  importBoq,
  makeClientOrder,
  newRevision,
  useBoqVariations,
  saveBoqLines,
  useBoq,
  useBoqChanges,
  useBoqMaterials,
  useBoqSummary,
  useTracker,
  type BoqFlag,
  type BoqVariation,
  type BoqKind,
  type BoqLine,
  type BoqSummary,
  type BoqSummarySection,
  type TrackerRow,
} from '@/api/boq'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { formatQty } from '@/lib/format'
import { cn, compactINR, formatINR, formatRate, roundTo } from '@/lib/utils'
import { toast } from '@/stores/toast'
import { VariationDialog } from './VariationDialog'
import { useCardViews, useTabParam } from '@/components/data/cardViews'

/** A line as the grid holds it: figures may be blank. */
interface Row {
  key: string
  kind: BoqKind
  item_no: string
  group_code: string
  description: string
  uom: string
  quantity: number | null
  rate: number | null
  item_code: string
  remarks: string
  material: string
  /** Rate agreed, quantity not known yet (R/o): no amount, and in no total. */
  rate_only: boolean
}

const blank = (): Row => ({ key: '', kind: 'item', item_no: '', group_code: '', description: '', uom: '', quantity: null, rate: null, item_code: '', remarks: '', material: '', rate_only: false })
const fromLines = (lines: BoqLine[]): Row[] => lines.map((l) => ({ key: l.key, kind: l.kind, item_no: l.item_no ?? '', group_code: l.group_code ?? '', description: l.description, uom: l.uom, quantity: l.kind === 'section' || l.kind === 'note' ? null : l.rate_only ? (l.ro_quantity || null) : l.quantity, rate: l.kind === 'section' || l.kind === 'note' ? null : l.rate, item_code: l.item_code, remarks: l.remarks, material: l.material ?? '', rate_only: !!l.rate_only }))
/**
 * What a row is, from what is in it - there is no Kind column to set. A row with a quantity, a rate or R/o is an item;
 * with only words it is a heading. A note, which can only come from an older BOQ, stays one.
 */
const kindOf = (r: Row): BoqKind => (r.kind === 'note' ? 'note' : r.quantity || r.rate || r.rate_only ? (r.kind === 'sub' ? 'sub' : 'item') : 'section')
/** The rows whose words have the text in them, by place in the sheet. */
const matchRows = (rows: Row[], text: string) => {
  const q = text.trim().toLowerCase()
  if (!q) return []
  return rows.flatMap((r, i) => (`${r.item_no} ${r.group_code} ${r.item_code} ${r.description} ${r.material} ${r.uom} ${r.remarks}`.toLowerCase().includes(q) ? [i] : []))
}
const priced = (r: Row) => kindOf(r) === 'item' || kindOf(r) === 'sub'
const locked = (r: Row) => r.kind === 'note'
const amountOf = (r: Row) => (priced(r) && !r.rate_only && r.quantity && r.rate ? roundTo(r.quantity * r.rate) : null)

/**
 * What the server is sent. A row with words but no quantity and no rate is a heading, not an item at nought -
 * which is what a pasted section title would otherwise become.
 */
const payload = (rows: Row[]) =>
  rows
    .filter((r) => r.description.trim())
    // A rate-only line still sends its quantity: the server keeps it aside, counted nowhere, so taking R/o off brings it back.
    .map((r) => ({ ...r, kind: kindOf(r), quantity: r.quantity ?? 0, rate: r.rate ?? 0 }))

const FLAG_TEXT: Record<BoqFlag, string> = { no_contractor: 'No contractor yet', over_allotted: 'Given past the BOQ', loss: 'Contractor rate above ours', over_executed: 'Executed past the BOQ' }

type Tab = 'boq' | 'summary' | 'tracker' | 'variations' | 'revisions'

/**
 * The group codes on offer. "Customize" at the end of the list takes any other; the codes already on this BOQ
 * are added to the list so a typed one comes back next time.
 */
const GROUP_CODES = ['SUB STRUCTURE WORKS', 'SUPER STRUCTURE WORKS', 'FINISHING WORKS', 'ELECTRICAL WORKS', 'PLUMBING WORKS', 'FIRE FIGHTING', 'HVAC']

const MATERIALS = ['M10', 'M20', 'M25', 'M30', 'M40', 'M60', 'Fe500', 'Fe550/550D', 'Ply wood', 'Steel', 'Cement']

export default function BoqPage() {
  const id = Number(useParams().id)
  const { can } = useSession()
  // The client's prices (rate, amount, the BOQ's value) only to whom the Master shows them: the server sends them empty
  // to anybody else, and their columns are left off here rather than shown as noughts.
  const prices = can('boq.prices')
  const [tab, setTab] = useTabParam<Tab>(['boq', ...(prices ? ['summary' as const] : []), 'tracker', 'variations', 'revisions'], 'boq')
  const [varying, setVarying] = useState<{ id: number | null } | null>(null)
  const [viewing, setViewing] = useState<number | undefined>(undefined)
  const [gst, setGst] = useState(18)
  const book = useBoq(id, viewing)
  const tracker = useTracker(id, tab === 'tracker')
  const summary = useBoqSummary(id, gst, tab === 'summary', viewing)
  const variations = useBoqVariations(id)
  const [rows, setRows] = useState<Row[]>([])
  const [dirty, setDirty] = useState(false)
  const [issue, setIssue] = useState(true)
  const [revising, setRevising] = useState(false)
  const [ordering, setOrdering] = useState(false)
  const [label, setLabel] = useState('')
  const [note, setNote] = useState('')
  const [reference, setReference] = useState('')
  const [compare, setCompare] = useState(0)
  const file = useRef<HTMLInputElement>(null)
  const grid = useRef<GridHandle>(null)
  // Find in the BOQ: the lines whose words match, gone through one by one in the sheet itself (nothing is hidden, so the
  // sheet can still be edited as it is).
  const [find, setFind] = useState('')
  const [hit, setHit] = useState(0)
  const changes = useBoqChanges(id, compare, tab === 'revisions')

  // What is on screen follows the server until the person starts changing it.
  useEffect(() => {
    if (book.data && !dirty) setRows(fromLines(book.data.lines))
  }, [book.data, dirty])

  const editable = !!book.data?.editable && can('boq.create')
  const edit = (next: Row[]) => {
    setRows(next)
    setDirty(true)
  }

  // Lines that came to something when last saved and would come to nothing now: asked about before they are saved.
  const [losing, setLosing] = useState<{ description: string; quantity: number; uom: string; amount: number }[]>([])
  const [filling, setFilling] = useState(false)
  const lostQuantities = () => {
    const saved = new Map((book.data?.lines ?? []).filter((l) => (l.kind === 'item' || l.kind === 'sub') && !l.rate_only && l.quantity > 0).map((l) => [l.key, l]))
    return rows.flatMap((r) => {
      const was = r.key ? saved.get(r.key) : undefined
      if (!was || !r.description.trim() || (priced(r) && !r.rate_only && (r.quantity ?? 0) > 0)) return []
      return [{ description: was.description.split('\n')[0].slice(0, 80), quantity: was.quantity, uom: was.uom, amount: was.amount }]
    }).sort((a, b) => b.amount - a.amount)
  }
  const trySave = () => {
    const lost = lostQuantities()
    if (lost.length) setLosing(lost)
    else save.mutate(false)
  }
  const save = useAction((drop: boolean) => saveBoqLines(id, payload(rows), issue, drop), {
    invalidate: [boqKeys.all],
    success: (r) => r.message,
    onSuccess: (r) => {
      setDirty(false)
      setLosing([])
      setRows(fromLines(r.lines))
    },
  })
  const read = useAction((f: File) => importBoq(id, f), {
    onSuccess: (r) => {
      edit(fromLines(r.lines))
      toast.success(r.message)
      r.warnings.forEach((w) => toast.info(w))
    },
  })
  const revise = useAction(() => newRevision(id, label.trim(), note.trim()), {
    invalidate: [boqKeys.all],
    success: (r) => r.message,
    onSuccess: () => {
      setRevising(false)
      setViewing(undefined)
      setDirty(false)
    },
  })
  const order = useAction(() => makeClientOrder(id, reference.trim()), { invalidate: [boqKeys.all, ['clientorders']], success: (r) => r.message, onSuccess: () => setOrdering(false) })

  // The listed codes, then any others this BOQ already uses, so a code typed once is on the list from then on.
  const groupOptions = useMemo(() => {
    const used = rows.map((r) => r.group_code.trim()).filter(Boolean)
    return Array.from(new Set([...GROUP_CODES, ...used]))
  }, [rows])

  // The standard list, then every material added on any BOQ before, then this sheet's own - so one added once is there next time.
  const known = useBoqMaterials()
  const materialOptions = useMemo(() => {
    const used = rows.map((r) => r.material.trim()).filter(Boolean)
    return Array.from(new Set([...MATERIALS, ...(known.data?.materials ?? []), ...used]))
  }, [rows, known.data])

  const columns = useMemo<Column<Row>[]>(
    () => ([
      { id: 'item_no', header: 'Item No.', hint: 'The client’s numbering: I, 2, 2.1, 2.1.1. The programme is drawn from the BOQ in this tree.', width: 84, mono: true, pin: true, placeholder: '2.1' },
      { id: 'group_code', header: 'Group code', hint: 'Pick one, or type your own', type: 'select', freeText: true, customLabel: 'Customize...', width: 190, pin: true, options: groupOptions },
      { id: 'item_code', header: 'Item code', hint: 'Type this work\u2019s item code (any pattern, e.g. CIV-RCC-25). It is kept everywhere. Blank: one is given on save.', width: 150, mono: true, placeholder: 'Type the code' },
      { id: 'description', header: 'Description', hint: 'Paste the client’s lines here', width: 420, required: true, placeholder: 'What is the work?' },
      { id: 'material', header: 'Material', hint: 'Grade or material: M40, Fe550/550D', type: 'select', freeText: true, customLabel: 'Add an item...', width: 130, options: materialOptions, readOnly: locked },
      { id: 'uom', header: 'Unit', type: 'select', freeText: true, width: 84, options: ['cum', 'sqm', 'rmt', 'nos', 'kg', 'MT', 'ltr', 'LS'], readOnly: locked },
      { id: 'quantity', header: 'Quantity', type: 'number', decimals: 3, width: 112, readOnly: (r) => locked(r) || r.rate_only, validate: (v) => ((v as number) < 0 ? 'Cannot be negative' : null) },
      { id: 'rate', header: 'Rate', hint: '₹ per unit', type: 'number', decimals: 2, width: 112, readOnly: locked, validate: (v) => ((v as number) < 0 ? 'Cannot be negative' : null) },
      { id: 'rate_only', header: 'R/o', hint: 'Rate only: the rate is agreed, the quantity is not. The line comes to nothing and is in no total; any quantity on it is kept, and comes back when R/o is taken off.', type: 'checkbox', width: 64, readOnly: locked, countsAsData: false },
      { id: 'amount', header: 'Amount', type: 'number', width: 140, readOnly: true, get: (r) => amountOf(r), format: (v) => (typeof v === 'number' ? formatINR(v) : ''), summary: 'sum' },
      { id: 'remarks', header: 'Remarks', hint: 'Any note about the line', width: 260, placeholder: 'Remarks' },
    ] as Column<Row>[]).filter((c) => prices || (c.id !== 'rate' && c.id !== 'amount')),
    [groupOptions, materialOptions, prices],
  )
  const matches = (text: string) => matchRows(rows, text)
  const hits = useMemo(() => matchRows(rows, find), [find, rows])
  const hitSet = useMemo(() => new Set(hits), [hits])
  const goTo = (list: number[], n: number) => {
    if (list.length) grid.current?.selectCell(list[n], Math.max(0, columns.findIndex((c) => c.id === 'description')))
  }
  const step = (by: number) => {
    if (!hits.length) return
    const n = (((hit + by) % hits.length) + hits.length) % hits.length
    setHit(n)
    goTo(hits, n)
  }

  // The cards above the sheet. Lines with no code are gone through in the sheet itself: each press goes to the next one.
  const uncoded = useMemo(() => rows.flatMap((r, i) => (priced(r) && r.description.trim() && !r.item_code ? [i] : [])), [rows])
  const [lastUncoded, setLastUncoded] = useState(-1)
  const nextUncoded = () => {
    const next = uncoded.find((i) => i > lastUncoded) ?? uncoded[0]
    if (next === undefined) return
    setLastUncoded(next)
    setTab('boq')
    setTimeout(() => goTo([next], 0), 60)
  }
  const extra = useCardViews({
    awaiting: { label: 'Awaiting approval', test: (x: BoqVariation) => x.status === 'SUBMITTED' },
    approved: { label: 'Approved, added to the BOQ', test: (x: BoqVariation) => x.status === 'APPROVED' },
    raised: { label: 'Raised, not yet approved', test: (x: BoqVariation) => x.status === 'DRAFT' || x.status === 'SUBMITTED' },
  })

  const head = book.data?.boq
  // The files are made from the saved BOQ: a download with changes still on screen would leave them out.
  const savedFirst = (e: React.MouseEvent) => {
    if (!dirty) return
    e.preventDefault()
    toast.error('Save the BOQ first, so the download has your changes in it.')
  }
  const noCode = uncoded.length

  return (
    <>
      <PageHeader
        eyebrow="BOQ"
        title={head ? `${head.number} - ${head.project}` : 'BOQ'}
        description={head ? `${head.revision}${head.status === 'ISSUED' ? ' (issued, read only)' : ''} · ${head.customer || head.title}` : undefined}
        actions={
          head && (
            <>
              <Button variant="outline" asChild>
                <a href={`/api/boqs/${id}/export.xlsx${viewing === undefined ? '' : `?rev=${viewing}`}`} onClick={savedFirst}>
                  <Download /> Excel
                </a>
              </Button>
              <Button variant="outline" asChild>
                <a href={`/api/boqs/${id}/export.pdf${viewing === undefined ? '' : `?rev=${viewing}`}`} target="_blank" rel="noopener" onClick={savedFirst}>
                  PDF
                </a>
              </Button>
              {can('boq.create') && viewing === undefined && (
                <Button variant="outline" onClick={() => setRevising(true)}>
                  <GitBranch /> New revision
                </Button>
              )}
              {can('workorders.create') && viewing === undefined && (
                <Button variant="outline" onClick={() => setOrdering(true)}>
                  <ShoppingCart /> Client work order
                </Button>
              )}
            </>
          )
        }
      />

      <StatGrid className="mb-5">
        {prices && <Stat onClick={() => setTab('summary')} label="BOQ value" value={compactINR(book.data?.total)} loading={book.isPending} />}
        <Stat onClick={() => setTab('boq')} label="Priced lines" value={head?.items ?? 0} loading={book.isPending} />
        <Stat onClick={() => setTab('revisions')} label="Revision" value={head?.revision ?? '-'} loading={book.isPending} />
        <Stat onClick={noCode ? nextUncoded : undefined} label="Without an item code" value={noCode} tone={noCode ? 'warning' : undefined} sub={noCode ? 'Press to go to the next one' : undefined} loading={book.isPending} />
      </StatGrid>

      <div className="mb-4 max-w-md">
        <Tabs
          label="BOQ views"
          value={tab}
          onChange={setTab}
          items={[
            { value: 'boq', label: 'BOQ' },
            ...(prices ? [{ value: 'summary' as const, label: 'Summary' }] : []),
            { value: 'tracker', label: 'Tracker' },
            { value: 'variations', label: 'Extra items & changes', count: variations.data?.summary.raised },
            { value: 'revisions', label: 'Revisions', count: book.data?.revisions.length },
          ]}
        />
      </div>

      {tab === 'boq' && (
        <div>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Input
              aria-label="Find in the BOQ"
              leading={<Search />}
              className="max-w-md"
              placeholder="Find in the BOQ: description, item no., code, grade..."
              value={find}
              onChange={(e) => {
                setFind(e.target.value)
                setHit(0)
                goTo(matches(e.target.value), 0)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  step(e.shiftKey ? -1 : 1)
                }
              }}
            />
            {find.trim() && <span className="text-[13px] text-muted-foreground">{hits.length ? `${hit + 1} of ${hits.length}` : 'No line matches'}</span>}
            {hits.length > 1 && (
              <>
                <Button variant="ghost" size="sm" aria-label="Previous match" onClick={() => step(-1)}>
                  <ChevronUp />
                </Button>
                <Button variant="ghost" size="sm" aria-label="Next match" onClick={() => step(1)}>
                  <ChevronDown />
                </Button>
              </>
            )}
          </div>
          {editable && viewing === undefined && (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <input
                ref={file}
                type="file"
                hidden
                accept=".xlsx,.csv"
                onChange={(e) => {
                  const f = e.target.files?.[0]
                  e.target.value = ''
                  if (f) read.mutate(f)
                }}
              />
              <Button variant="outline" size="sm" loading={read.isPending} onClick={() => file.current?.click()}>
                <FileUp /> Import the client&apos;s sheet
              </Button>
              <Button variant="ghost" size="sm" asChild>
                <a href="/api/boqs/sample.xlsx">
                  <Download /> Sample sheet
                </a>
              </Button>
              <label className="flex items-center gap-2 text-[13px]">
                <input type="checkbox" checked={issue} onChange={(e) => setIssue(e.target.checked)} className="size-4 accent-[var(--primary)]" />
                Give new lines item codes
              </label>
              <Button variant="outline" size="sm" disabled={dirty} title={dirty ? 'Save the BOQ first' : 'Put back the quantities of lines that have none, from a sheet that has them'} onClick={() => setFilling(true)}>
                <ListRestart /> Fill missing quantities
              </Button>
              <Button size="sm" loading={save.isPending} disabled={!dirty} onClick={trySave}>
                <Save /> Save the BOQ
              </Button>
              {dirty && <Badge tone="warning">Unsaved changes</Badge>}
              <GridHelp />
              <span className="text-xs text-muted-foreground">Paste lines straight from Excel (Item No., Group code, Description, Unit, Qty, Rate). A line with no quantity or rate is saved as a heading.</span>
            </div>
          )}
          {!editable && viewing !== undefined && (
            <p className="mb-3 rounded-lg border border-border bg-muted/40 px-3 py-2 text-[13px]">
              You are looking at {head?.revision}, as it was issued. <button type="button" className="font-medium text-primary underline underline-offset-4" onClick={() => setViewing(undefined)}>Back to the current revision</button>
            </p>
          )}
          <DataGrid
            aria-label="Bill of quantities"
            columns={columns}
            rows={rows}
            onRowsChange={edit}
            newRow={blank}
            readOnly={!editable}
            autoGrow={editable}
            minRows={editable ? 12 : 0}
            maxHeight={620}
            rowClassName={(r, i) =>
              cn(kindOf(r) === 'section' ? 'font-semibold bg-surface/60' : r.kind === 'note' ? 'italic text-muted-foreground' : undefined, hitSet.has(i) && 'bg-warning-soft')
            }
            emptyText="Nothing in the BOQ yet."
            ref={grid}
          />
        </div>
      )}

      <ConfirmDialog
        open={losing.length > 0}
        onOpenChange={(o) => !o && setLosing([])}
        title={`${losing.length} ${losing.length === 1 ? 'line loses its' : 'lines lose their'} quantity`}
        description={`Saving now takes ${prices ? `${formatINR(losing.reduce((n, l) => n + (l.amount ?? 0), 0))} off the BOQ value` : 'their quantity off the BOQ'}: ${losing.slice(0, 6).map((l) => `${l.description} (${formatQty(l.quantity)} ${l.uom})`).join('; ')}${losing.length > 6 ? ` and ${losing.length - 6} more` : ''}. A line made R/o keeps its quantity and gets it back when R/o is taken off. Save anyway?`}
        confirmLabel="Save anyway"
        onConfirm={() => save.mutate(true)}
      />
      {filling && <FillQuantities boqId={id} onClose={() => setFilling(false)} />}

      {tab === 'summary' && prices && <SummaryView summary={summary.data} loading={summary.isPending} gst={gst} onGst={setGst} />}

      {tab === 'tracker' && <TrackerView rows={tracker.data?.rows ?? []} flags={tracker.data?.flags} totals={tracker.data?.totals} loading={tracker.isPending} denied={tracker.isError} prices={prices} />}

      {tab === 'variations' && (
        <div className="grid gap-4">
          <StatGrid>
            <Stat {...extra.card('awaiting')} label="Awaiting approval" value={variations.data?.summary.awaiting_approval ?? 0} tone={variations.data?.summary.awaiting_approval ? 'warning' : undefined} loading={variations.isPending} />
            {prices && <Stat {...extra.card('approved')} label="Approved, added to the BOQ" value={compactINR(variations.data?.summary.approved_value)} loading={variations.isPending} />}
            {prices && <Stat {...extra.card('raised')} label="Raised, not yet approved" value={compactINR(variations.data?.summary.pending_value)} loading={variations.isPending} />}
          </StatGrid>
          <div>
            {can('workorders.manage') && viewing === undefined && (
              <Button onClick={() => setVarying({ id: null })}>
                <Plus /> New extra item or change
              </Button>
            )}
          </div>
          {extra.note}
          <DataTable
            label="Extra items and changes"
            rows={extra.of(variations.data?.variations ?? [])}
            rowKey={(x) => x.id}
            loading={variations.isPending}
            onRowClick={(x) => setVarying({ id: x.id })}
            empty="Nothing raised yet. Raise one when work runs past the BOQ or an item the BOQ never had is asked for."
            columns={[
              { id: 'no', header: 'No.', width: '9rem', cell: (x) => <span className="font-mono text-[13px] font-semibold">{x.number.slice(x.number.lastIndexOf('/') + 1)}</span> },
              { id: 'why', header: 'Why', cell: (x) => <div className="max-w-sm truncate" title={x.reason}>{x.reason || '-'}</div> },
              { id: 'basis', header: 'Against', hideBelow: 'md', cell: (x) => x.basis_rev },
              ...(prices ? [{ id: 'val', header: 'Adds', align: 'right' as const, cell: (x: (typeof variations.data & {})['variations'][number]) => <span className={cn('font-semibold', x.value < 0 && 'text-danger')}>{formatINR(x.value)}</span> }] : []),
              { id: 'st', header: 'Status', cell: (x) => <div><Badge tone={x.status === 'APPROVED' ? 'success' : x.status === 'SUBMITTED' ? 'warning' : x.status === 'CANCELLED' ? 'danger' : 'neutral'}>{x.status.toLowerCase()}</Badge>{x.status === 'SUBMITTED' && x.waiting_on && <div className="mt-1 text-xs text-muted-foreground">with {x.waiting_on}</div>}{x.applied_rev && <div className="mt-1 text-xs text-muted-foreground">made {x.applied_rev}</div>}</div> },
            ]}
          />
          <VariationDialog boqId={id} id={varying?.id ?? null} lines={book.data?.lines ?? []} open={!!varying} onOpenChange={(o) => !o && setVarying(null)} />
        </div>
      )}

      {tab === 'revisions' && (
        <div className="grid gap-5">
          <DataTable
            label="Revisions"
            rows={book.data?.revisions ?? []}
            rowKey={(r) => r.rev_no}
            columns={[
              { id: 'rev', header: 'Revision', cell: (r) => <span className="font-semibold">{r.label}</span> },
              { id: 'status', header: 'Status', cell: (r) => <Badge tone={r.status === 'OPEN' ? 'warning' : 'success'}>{r.status === 'OPEN' ? 'Being edited' : 'Issued'}</Badge> },
              { id: 'note', header: 'Note', hideBelow: 'md', cell: (r) => r.note || '-' },
              { id: 'by', header: 'By', hideBelow: 'lg', cell: (r) => r.created_by_name },
              {
                id: 'act',
                header: '',
                align: 'right',
                cell: (r) => (
                  <div className="flex justify-end gap-2">
                    <Button size="sm" variant="outline" onClick={() => { setViewing(r.rev_no === book.data?.boq.current_rev ? undefined : r.rev_no); setTab('boq'); setDirty(false) }}>
                      View
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setCompare(r.rev_no)}>
                      Changes since
                    </Button>
                  </div>
                ),
              },
            ]}
          />
          <div>
            <h2 className="mb-2 text-lg font-semibold">
              What changed since {changes.data?.from ?? 'that revision'}
              {changes.data && <span className="ml-2 text-sm font-normal text-muted-foreground">to {changes.data.to}: {formatINR(changes.data.difference)}</span>}
            </h2>
            <DataTable
              label="Changes between revisions"
              rows={changes.data?.changes ?? []}
              rowKey={(c) => c.change + c.line}
              loading={changes.isPending}
              empty="Nothing has changed."
              columns={[
                { id: 'what', header: 'Change', width: '7rem', cell: (c) => <Badge tone={c.change === 'added' ? 'success' : c.change === 'removed' ? 'danger' : 'warning'}>{c.change}</Badge> },
                { id: 'line', header: 'Line', cell: (c) => c.line },
                { id: 'detail', header: 'Detail', hideBelow: 'md', cell: (c) => c.detail ?? '' },
                ...(prices ? [{ id: 'amt', header: 'Value', align: 'right' as const, cell: (c: (typeof changes.data & {})['changes'][number]) => formatINR(c.amount) }] : []),
              ]}
            />
          </div>
        </div>
      )}

      <Modal
        open={revising}
        onOpenChange={setRevising}
        title="Start a new revision"
        description={`${head?.revision ?? 'This revision'} is issued and locked as it stands; the next one opens as a copy to change.`}
        footer={
          <>
            <Button variant="ghost" onClick={() => setRevising(false)}>Cancel</Button>
            <Button loading={revise.isPending} onClick={() => dirty ? toast.error('Save the BOQ first.') : revise.mutate()}>Issue and start the next</Button>
          </>
        }
      >
        <div className="grid gap-4">
          <Field label="Name of the next revision" htmlFor="rev-label"><Input id="rev-label" value={label} onChange={(e) => setLabel(e.target.value)} placeholder={`R${(head?.current_rev ?? 0) + 1} - After extra items and changes`} /></Field>
          <Field label="Why" htmlFor="rev-note"><Textarea id="rev-note" value={note} onChange={(e) => setNote(e.target.value)} rows={2} /></Field>
        </div>
      </Modal>

      <Modal
        open={ordering}
        onOpenChange={setOrdering}
        title="Make the client's work order"
        description="One order for the project, drawn from this BOQ: its priced lines in their item codes, at the client's rates. Lines need item codes first."
        footer={
          <>
            <Button variant="ghost" onClick={() => setOrdering(false)}>Cancel</Button>
            <Button loading={order.isPending} onClick={() => (dirty ? toast.error('Save the BOQ first.') : order.mutate())}>Create the order</Button>
          </>
        }
      >
        <Field label="The client's order number" htmlFor="co-ref" hint="Optional. Printed on every bill raised against the order."><Input id="co-ref" value={reference} onChange={(e) => setReference(e.target.value)} /></Field>
      </Modal>
    </>
  )
}

/** The BOQ's front page: each section with what it comes to, then the total, the GST on it, and the total with GST. */
function SummaryView({ summary, loading, gst, onGst }: { summary?: BoqSummary; loading: boolean; gst: number; onGst: (v: number) => void }) {
  const sections: TableColumn<BoqSummarySection>[] = [
    { id: 'group', header: 'Group', width: '7rem', cell: (s) => <span className="font-mono text-xs font-semibold">{s.group_code}</span> },
    { id: 'title', header: 'Description', cell: (s) => <span className="font-medium">{s.title}</span> },
    { id: 'items', header: 'Items', align: 'right', hideBelow: 'md', cell: (s) => s.items },
    { id: 'ro', header: 'Rate only', align: 'right', hideBelow: 'md', cell: (s) => (s.rate_only ? <Badge tone="neutral">{s.rate_only} R/o</Badge> : '') },
    { id: 'amount', header: 'Amount', align: 'right', cell: (s) => <span className="font-semibold tabular">{formatINR(s.amount)}</span> },
  ]
  const money = (v?: number) => formatINR(v ?? 0)
  const cards = useCardViews({ rateonly: { label: 'Sections with rate-only items', test: (s: BoqSummarySection) => !!s.rate_only } })
  const left = summary?.rate_only_items ?? 0
  return (
    // grid-cols-1 (not a bare grid): the one column may be no wider than the screen, so the table inside scrolls sideways
    // by itself. A bare grid column grows to its widest content, which pushed the tiles and the table off the phone's edge.
    <div className="grid grid-cols-1 gap-5">
      <StatGrid>
        <Stat {...cards.all()} label="Total" value={compactINR(summary?.total)} loading={loading} />
        <Stat {...cards.all()} label={`GST @${summary?.gst_percent ?? gst}%`} value={compactINR(summary?.gst)} loading={loading} />
        <Stat {...cards.all()} label="Total incl. GST" value={compactINR(summary?.total_with_gst)} tone="success" loading={loading} />
        <Stat {...cards.card('rateonly')} label="Rate-only items" value={left} tone={left ? 'warning' : undefined} loading={loading} />
      </StatGrid>
      <div className="flex items-center gap-2 text-[13px]">
        <label htmlFor="boq-gst" className="text-muted-foreground">GST rate</label>
        <Input id="boq-gst" type="number" min={0} max={100} step="0.5" value={gst} onChange={(e) => onGst(Math.min(100, Math.max(0, Number(e.target.value) || 0)))} className="w-24" />
        <span className="text-muted-foreground">%</span>
      </div>
      <div>
        {cards.note}
        <DataTable label="BOQ summary by section" rows={cards.of(summary?.sections ?? [])} columns={sections} rowKey={(s) => s.key + s.title} loading={loading} empty="Nothing in the BOQ yet. Add sections and items on the BOQ tab." />
        <dl className="mt-2 overflow-hidden rounded-lg border border-border text-sm">
          <div className="flex justify-between bg-success-soft px-4 py-2.5 font-semibold"><dt>TOTAL</dt><dd className="tabular">{money(summary?.total)}</dd></div>
          <div className="flex justify-between px-4 py-2.5"><dt>GST @{summary?.gst_percent ?? gst}%</dt><dd className="tabular">{money(summary?.gst)}</dd></div>
          <div className="flex justify-between bg-warning-soft px-4 py-2.5 font-bold"><dt>TOTAL incl. GST</dt><dd className="tabular">{money(summary?.total_with_gst)}</dd></div>
        </dl>
        {left > 0 && <p className="mt-2 text-xs text-muted-foreground">{left} rate-only item{left === 1 ? '' : 's'} (R/o) {left === 1 ? 'is' : 'are'} priced but not yet quantified, so {left === 1 ? 'it is' : 'they are'} in none of these figures.</p>}
      </div>
      {!!summary?.by_material.length && (
        <div>
          <h2 className="mb-2 text-sm font-semibold">By material or grade</h2>
          <DataTable
            label="BOQ by material"
            rows={summary.by_material}
            rowKey={(m) => m.material}
            columns={[
              { id: 'm', header: 'Material', cell: (m) => <span className="font-medium">{m.material}</span> },
              { id: 'n', header: 'Items', align: 'right', cell: (m) => m.items },
              { id: 'a', header: 'Amount', align: 'right', cell: (m) => <span className="tabular">{formatINR(m.amount)}</span> },
            ]}
          />
        </div>
      )}
    </div>
  )
}

function TrackerView({ rows, flags, totals, loading, denied, prices }: { rows: TrackerRow[]; flags?: Record<BoqFlag, number>; totals?: { value: number; given_cost: number; client_billed: number; contractor_billed: number }; loading: boolean; denied: boolean; prices: boolean }) {
  const flagged = (f: BoqFlag) => (r: TrackerRow) => !!r.flags?.includes(f)
  const cards = useCardViews({
    nocontractor: { label: 'No contractor yet', test: flagged('no_contractor') },
    overgiven: { label: 'Given past the BOQ', test: flagged('over_allotted') },
    loss: { label: 'Contractor rate above ours', test: flagged('loss') },
    overdone: { label: 'Executed past the BOQ', test: flagged('over_executed') },
    given: { label: 'Given to contractors', test: (r: TrackerRow) => (r.contractor_cost ?? 0) > 0 },
  })
  if (denied) return <p className="rounded-lg border border-border px-4 py-8 text-center text-sm text-muted-foreground">The tracker shows the contractor rates against ours, so it is for those who see the reports.</p>
  const columns: TableColumn<TrackerRow>[] = ([
    { id: 'group', header: 'Group', width: '6rem', cell: (r) => <span className={cn('font-mono text-xs', r.kind === 'section' && 'font-semibold')}>{r.group_code}</span> },
    { id: 'code', header: 'Item code', width: '7rem', cell: (r) => <span className="whitespace-nowrap font-mono text-xs">{r.item_code ?? ''}</span> },
    { id: 'd', header: 'Description', cell: (r) => (r.kind === 'section' ? <span className="font-semibold">{r.description}</span> : <div className="max-w-sm truncate" title={r.description}>{r.description}</div>) },
    { id: 'qty', header: 'BOQ qty', align: 'right', cell: (r) => (r.kind === 'section' ? '' : `${formatQty(r.quantity ?? 0)} ${r.uom ?? ''}`) },
    { id: 'rate', header: 'Our rate', align: 'right', hideBelow: 'md', cell: (r) => (r.kind === 'section' ? '' : formatRate(r.rate ?? 0)) },
    { id: 'given', header: 'Given to contractors', align: 'right', cell: (r) => (r.kind === 'section' ? '' : <span title={(r.orders ?? []).join(', ')}>{formatQty(r.given ?? 0)}</span>) },
    { id: 'left', header: 'Left to give', align: 'right', cell: (r) => (r.kind === 'section' ? '' : <span className={r.left_to_give ? 'font-medium' : 'text-muted-foreground'}>{formatQty(r.left_to_give ?? 0)}</span>) },
    { id: 'grate', header: 'Contractor rate', align: 'right', hideBelow: 'lg', cell: (r) => (r.kind === 'section' || !r.given ? '' : formatRate(r.contractor_rate ?? 0)) },
    { id: 'margin', header: 'Margin', align: 'right', hideBelow: 'lg', cell: (r) => (r.margin_percent == null ? '' : <span className={r.margin_percent < 0 ? 'font-medium text-danger' : ''}>{r.margin_percent}%</span>) },
    { id: 'done', header: 'Executed', align: 'right', hideBelow: 'md', cell: (r) => (r.kind === 'section' ? '' : `${formatQty(Math.max(r.executed ?? 0, r.client_executed ?? 0))} (${r.percent_done ?? 0}%)`) },
    { id: 'bal', header: 'Balance to do', hideBelow: 'md', align: 'right', cell: (r) => (r.kind === 'section' ? '' : formatQty(r.left_to_execute ?? 0)) },
    { id: 'gb', header: 'Contractors billed', align: 'right', hideBelow: 'xl', cell: (r) => (r.kind === 'section' ? '' : formatQty(r.contractor_billed ?? 0)) },
    { id: 'cb', header: 'Client billed', align: 'right', hideBelow: 'xl', cell: (r) => (r.kind === 'section' ? '' : formatQty(r.client_billed ?? 0)) },
    { id: 'flags', header: 'Look at', cell: (r) => <div className="flex flex-wrap gap-1">{(r.flags ?? []).map((f) => <Badge key={f} tone={f === 'no_contractor' ? 'neutral' : 'danger'}>{FLAG_TEXT[f]}</Badge>)}</div> },
  ] as TableColumn<TrackerRow>[]).filter((c) => prices || (c.id !== 'rate' && c.id !== 'margin'))
  return (
    <div className="grid gap-4">
      <StatGrid>
        <Stat {...cards.card('nocontractor')} label="No contractor yet" value={flags?.no_contractor ?? 0} tone={flags?.no_contractor ? 'warning' : undefined} loading={loading} />
        <Stat {...cards.card('overgiven')} label="Given past the BOQ" value={flags?.over_allotted ?? 0} tone={flags?.over_allotted ? 'danger' : undefined} loading={loading} />
        <Stat {...cards.card('loss')} label="Contractor rate above ours" value={flags?.loss ?? 0} tone={flags?.loss ? 'danger' : undefined} loading={loading} />
        <Stat {...cards.card('overdone')} label="Executed past the BOQ" value={flags?.over_executed ?? 0} tone={flags?.over_executed ? 'danger' : undefined} loading={loading} />
        <Stat {...cards.card('given')} label="Cost of what contractors have" value={compactINR(totals?.given_cost)} loading={loading} />
      </StatGrid>
      {cards.note}
      <DataTable label="BOQ tracker" rows={cards.of(rows)} columns={columns} rowKey={(r) => (r.key ?? r.kind) + r.group_code + r.description} loading={loading} empty="Nothing to track yet. Save the BOQ, then give its lines to contractors." rowClassName={(r) => (r.kind === 'section' ? 'bg-surface/60' : undefined)} />
    </div>
  )
}
