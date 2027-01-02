import { useMemo, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { FileSpreadsheet, FileUp, Plus } from 'lucide-react'
import { Badge, Button, Card, Modal, Select, Stat, StatGrid } from '@/components/ui'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { ApiError } from '@/lib/api'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { storeGet, storePerm } from '@/api/store'
import { storeItemsExcel, storeItemsInvalidate, storeItemsTemplate, uploadStoreItems, useStoreItems, type ItemsUploaded, type StoreItemRow } from '@/api/storeItems'
import { qty } from '../enquiry/api'
import type { ItemRow } from '../masters/api'
import { ItemSettingsModal } from '../masters/ItemSettingsModal'
import { inLakhs, matching } from '../registers/api'
import { RegisterFilters } from '../registers/RegisterParts'
import { BulkBar, BulkDeleteDialog } from '@/components/data/BulkDelete'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { ItemModal } from './ItemModal'

const PAGE = 100

/**
 * A store's one list: every material it keeps, with what it opened with, received, issued and has now. Material is added
 * here (typed, or from Excel), and receipts, requests and issues are made from it. A row opens the material.
 */
export function StoreItems({ storeId, stats = true }: { storeId: number; stats?: boolean }) {
  const { can, masterOr } = useSession()
  const canDelete = masterOr('records.delete')  // the Master, or whoever the Master gave "Delete records"
  const [picked, setPicked] = useState<Set<string | number>>(new Set())
  const [clearing, setClearing] = useState(false)
  const [params, setParams] = useSearchParams()
  const list = useStoreItems(storeId)
  const [q, setQ] = useState(params.get('q') ?? '')
  const [category, setCategory] = useState('')
  const [lowOnly, setLowOnly] = useState(false)
  const [adding, setAdding] = useState(false)
  const [settings, setSettings] = useState(0)
  const [uploading, setUploading] = useState(false)
  const [shown, setShown] = useState(PAGE)
  const d = list.data
  const [valued, setValued] = useState(false)
  const reset = () => { setQ(''); setCategory(''); setLowOnly(false); setValued(false); setShown(PAGE) }
  // What has moved in this store first: a long list is mostly material it does not hold yet.
  const all = useMemo(() => [...(d?.items ?? [])].sort((a, b) => Number(b.moved) - Number(a.moved)), [d])
  const rows = matching(all, q, (r) => [r.name, r.code, r.category, r.make]).filter((r) => (!lowOnly || r.low) && (!valued || Number(r.value) !== 0) && (!category || r.category === category))
  // ?item=12 opens that material, so another screen can send somebody straight to it.
  const openId = Number(params.get('item') || 0)
  const open = (id: number) => setParams((p) => { const n = new URLSearchParams(p); if (id) n.set('item', String(id)); else n.delete('item'); return n }, { replace: true })
  const opened = all.find((r) => r.item_id === openId)
  const cats = [...new Set(all.map((r) => r.category).filter(Boolean))].sort()

  const columns: TableColumn<StoreItemRow>[] = [
    { id: 'code', header: 'Code', width: '7rem', hideBelow: 'sm', sort: (r) => r.code, cell: (r) => <span className="font-mono text-[13px]">{r.code}</span> },
    { id: 'name', header: 'Material', sort: (r) => r.name, cell: (r) => <div className="min-w-24 max-w-40 whitespace-normal break-words sm:min-w-32 sm:max-w-72"><span className="font-medium">{r.name}</span>{(r.category || r.make) && <span className="block text-xs text-muted-foreground">{[r.category, r.make].filter(Boolean).join(' · ')}</span>}</div> },
    { id: 'unit', header: 'Unit', width: '4.5rem', hideBelow: 'sm', cell: (r) => r.unit },
    { id: 'open', header: 'Opening', align: 'right', width: '6.5rem', hideBelow: 'lg', sort: (r) => Number(r.opening), cell: (r) => (Number(r.opening) ? qty(r.opening) : '-') },
    { id: 'in', header: 'Received', align: 'right', width: '6.5rem', hideBelow: 'md', sort: (r) => Number(r.received), cell: (r) => (Number(r.received) ? qty(r.received) : '-') },
    { id: 'out', header: 'Issued', align: 'right', width: '6.5rem', hideBelow: 'md', sort: (r) => Number(r.issued), cell: (r) => (Number(r.issued) ? qty(r.issued) : '-') },
    { id: 'stock', header: 'In stock', align: 'right', width: '7rem', sort: (r) => Number(r.stock), cell: (r) => <span className={r.low ? 'font-semibold text-danger' : 'font-semibold'}>{qty(r.stock)}<span className="text-xs font-normal text-muted-foreground sm:hidden"> {r.unit}</span></span> },
    { id: 'min', header: 'Minimum', align: 'right', width: '6rem', hideBelow: 'lg', cell: (r) => (Number(r.minimum) ? qty(r.minimum) : '-') },
    { id: 'value', header: 'Value', align: 'right', width: '7rem', hideBelow: 'xl', sort: (r) => Number(r.value), cell: (r) => (Number(r.value) ? inLakhs(Number(r.value)) : '-') },
    ...(canDelete ? [{ id: 'master-del', header: '', align: 'right' as const, width: '3.5rem', hideBelow: 'md' as const, cell: (r: StoreItemRow) => <MasterDelete kind="item" id={r.item_id} label={`${r.code} ${r.name}`} noun="item" /> }] : []),
  ]
  if (!storeId) return <Card className="p-6 text-sm text-muted-foreground">Choose a store to see its items.</Card>
  if (list.isError) return <p role="alert" className="text-sm text-danger">{list.error instanceof ApiError ? list.error.message : 'Could not load the items.'}</p>
  return (
    <div>
      {stats && (
        <StatGrid className="lg:grid-cols-3 xl:grid-cols-3">
          <Stat onClick={reset} label="Materials on the list" value={all.length.toLocaleString('en-IN')} loading={list.isPending} />
          <Stat onClick={() => { reset(); setValued(!valued) }} active={valued} sub={valued ? 'Showing only what has value' : undefined} label="Stock value" value={inLakhs(Number(d?.total_value ?? 0))} tone="success" loading={list.isPending} />
          <Stat label="Low stock" value={d?.low ?? 0} tone={d?.low ? 'danger' : undefined} loading={list.isPending} onClick={() => { reset(); setLowOnly(!lowOnly) }} active={lowOnly} sub={lowOnly ? 'Showing only these' : 'Show only these'} />
        </StatGrid>
      )}
      <Card className="p-4">
        <RegisterFilters q={q} onQ={setQ} storeId={storeId}>
          {cats.length > 0 && <div className="w-full sm:w-44"><Select aria-label="Category" value={category} placeholder="Any category" onChange={(e) => setCategory(e.target.value)} options={cats.map((c) => ({ value: c, label: c }))} /></div>}
          <div className="flex flex-wrap gap-2 sm:ml-auto">
            {d?.can_keep && <Button onClick={() => setAdding(true)}><Plus /> Add new item</Button>}
            {d?.can_keep && <Button variant="outline" onClick={() => setUploading(true)}><FileUp /> Upload Excel</Button>}
            <Button variant="outline" asChild><a href={storeItemsExcel(storeId)}><FileSpreadsheet /> Excel</a></Button>
          </div>
        </RegisterFilters>
        {(d?.waiting ?? []).map((w) => (
          <p key={w.id} role="status" className="mb-3 rounded-lg bg-warning-soft px-3 py-2 text-sm text-warning">
            Opening stock <Link className="font-medium underline" to={`/store/hub/inward/opening/${w.id}`}>{w.number}</Link> ({w.lines} {w.lines === 1 ? 'line' : 'lines'}) is not posted yet, so it is not counted. Open it, check it and post it.
          </p>
        ))}
        <BulkBar count={picked.size} noun="item" shown={Math.min(shown, rows.length)} onClear={() => setPicked(new Set())} onDelete={canDelete ? () => setClearing(true) : undefined} />
        <DataTable selection={canDelete ? { selected: picked, onChange: setPicked } : undefined} label="Items and stock" rows={rows.slice(0, shown)} loading={list.isPending} columns={columns} rowKey={(r) => r.item_id} onRowClick={(r) => open(r.item_id)}
          empty={all.length ? 'No material matches.' : d?.can_keep ? 'No material on this list yet. Press Add new item, or Upload Excel to bring in many at once.' : 'No material on this list yet.'} />
        {rows.length > shown && (
          <div className="mt-3 flex flex-wrap items-center justify-center gap-3 text-sm text-muted-foreground">
            Showing {shown} of {rows.length.toLocaleString('en-IN')}
            <Button size="sm" variant="outline" onClick={() => setShown((n) => n + PAGE)}>Show more</Button>
          </div>
        )}
      </Card>
      <BulkDeleteDialog open={clearing} onOpenChange={setClearing} kind="item" noun="item" ids={[...picked].map(Number)} onFinished={() => setPicked(new Set())}
        detail="Each goes from every store, not only this one, with its stock and its receipts, issues and requests. This cannot be undone." />
      {d && adding && <ItemModal storeId={storeId} storeName={d.store.name} categories={d.categories} units={d.units} canKeep={d.can_keep} canOpen={d.can_open} onClose={() => setAdding(false)} />}
      {d && opened && <ItemModal key={opened.item_id} storeId={storeId} storeName={d.store.name} item={opened} categories={d.categories} units={d.units} canKeep={d.can_keep} canOpen={d.can_open} onClose={() => open(0)}
        onSettings={can(storePerm('masters')) ? () => { setSettings(opened.item_id); open(0) } : undefined} />}
      {d && openId > 0 && !opened && <p role="status" className="mt-3 text-sm text-warning">That material is not on this store&rsquo;s list. <button type="button" className="underline" onClick={() => open(0)}>Show the list</button></p>}
      {settings > 0 && <Settings itemId={settings} onClose={() => setSettings(0)} />}
      {d && uploading && <UploadModal storeId={storeId} storeName={d.store.name} onClose={() => setUploading(false)} />}
    </div>
  )
}

function Settings({ itemId, onClose }: { itemId: number; onClose: () => void }) {
  const { can } = useSession()
  const q = useQuery({ queryKey: ['store', 'masters', 'item', itemId], gcTime: 0, queryFn: () => storeGet<ItemRow>('masters', `/items/${itemId}`) })
  if (!q.data) return null
  return <ItemSettingsModal item={q.data} canEdit={can(storePerm('masters', 'create'))} onClose={onClose} />
}

function UploadModal({ storeId, storeName, onClose }: { storeId: number; storeName: string; onClose: () => void }) {
  const file = useRef<HTMLInputElement>(null)
  const [done, setDone] = useState<ItemsUploaded | null>(null)
  const send = useAction((f: File) => uploadStoreItems(storeId, f), { invalidate: storeItemsInvalidate, success: (r) => r.message, onSuccess: setDone })
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title="Upload materials from Excel" description={`They go on the item list of ${storeName}. A material already on it is not added twice.`}
      footer={<Button variant="ghost" onClick={onClose}>Close</Button>}>
      <ol className="list-decimal space-y-2 pl-5 text-sm">
        <li><a className="font-medium text-primary underline" href={storeItemsTemplate(storeId)}>Download the template</a> and fill one row for each material. Material and Unit must be filled.</li>
        <li>To put in what is in the store today, fill <b>Stock now</b> and <b>Rate</b>. They go into an opening stock sheet for you to check and post.</li>
        <li>Upload it. If any row is wrong nothing is saved, and every wrong row is listed.</li>
      </ol>
      <input ref={file} type="file" hidden accept=".xlsx" aria-label="Excel file of materials" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; setDone(null); if (f) send.mutate(f) }} />
      <Button className="mt-4" loading={send.isPending} onClick={() => file.current?.click()}><FileUp /> Choose the Excel file</Button>
      {send.error instanceof ApiError && <p role="alert" className="mt-3 max-h-60 overflow-auto whitespace-pre-line text-sm text-danger">{send.error.message}</p>}
      {done && (
        <div role="status" className="mt-4 space-y-2 rounded-lg bg-success-soft px-3 py-2 text-sm">
          <p><Badge tone="success">Saved</Badge> {done.message}</p>
          {done.weigh.length > 0 && <p className="text-warning">Steel counted in pieces: open each and give the weight of one piece, or it cannot be issued where steel is checked against the bar bending schedule. {done.weigh.join(', ')}.</p>}
          {done.opening && <p>The stock you gave is in <Link className="font-medium text-primary underline" to={`/store/hub/inward/opening/${done.opening.id}`}>{done.opening.number}</Link> ({done.opening.lines} {done.opening.lines === 1 ? 'line' : 'lines'}). Open it, check it and post it: until then it is not counted.</p>}
        </div>
      )}
    </Modal>
  )
}
