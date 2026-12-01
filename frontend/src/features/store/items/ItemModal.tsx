import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Button, ConfirmDialog, Field, Input, Modal, Select } from '@/components/ui'
import { ApiError } from '@/lib/api'
import { formatINR } from '@/lib/utils'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { storePerm } from '@/api/store'
import { addStoreItem, editStoreItem, removeStoreItem, storeItemsInvalidate, type ItemSaved, type StoreItemInput, type StoreItemRow } from '@/api/storeItems'
import { PriceHistorySection } from '@/features/items/PriceHistory'
import { qty } from '../enquiry/api'

/** Counted one by one, so a steel item in it needs the weight of a piece. */
const PIECES = /^(nos?|numbers?|pcs?|pieces?|each|bars?|lengths?)\.?$/i
const plain = (v: string) => (Number(v) ? String(Number(v)) : '')

/** Add a material to a store's list, or change one. With `item`, its stock and what can be done with it are shown as well. */
export function ItemModal({ storeId, storeName, item, name = '', categories, units, canKeep, canOpen, onClose, onSaved, onSettings }: {
  storeId: number
  storeName: string
  item?: StoreItemRow
  /** What was typed in a picker, to start a new one from. */
  name?: string
  categories: string[]
  units: string[]
  canKeep: boolean
  canOpen: boolean
  onClose: () => void
  onSaved?: (r: ItemSaved) => void
  /** Open its other units, quality check and batch settings. */
  onSettings?: () => void
}) {
  const { can } = useSession()
  const [f, setF] = useState<StoreItemInput>(() => ({
    name: item?.name ?? name, unit: item?.unit ?? '', category: item?.category ?? '', make: item?.make ?? '', hsn: item?.hsn ?? '',
    rate: item?.rate ? String(item.rate) : '', minimum: item ? plain(item.minimum) : '', weight: item?.weight_per_piece_kg ? String(item.weight_per_piece_kg) : '', stock: '',
  }))
  const set = (k: keyof StoreItemInput) => (e: { target: { value: string } }) => setF((x) => ({ ...x, [k]: e.target.value }))
  const [removing, setRemoving] = useState(false)
  const save = useAction(() => (item ? editStoreItem(storeId, item.item_id, f) : addStoreItem(storeId, f)), {
    invalidate: storeItemsInvalidate,
    success: (r) => (r.opening ? `${r.message} Opening stock ${r.opening.number} is a draft: check it and post it.` : r.message),
    onSuccess: (r) => { onSaved?.(r); onClose() },
  })
  const drop = useAction(() => removeStoreItem(storeId, item?.item_id ?? 0), { invalidate: storeItemsInvalidate, success: (r) => r.message, onSuccess: onClose })
  const unitOptions = units.some((u) => u === f.unit) || !f.unit ? units : [f.unit, ...units]
  const ready = !!f.name.trim() && !!f.unit && (!Number(f.stock) || f.rate !== '')
  const at = `store=${storeId}&item=${item?.item_id ?? 0}`
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="lg" title={item ? item.name : 'Add a material'}
      description={item ? `${item.code} in ${storeName}` : `It goes on the item list of ${storeName}. Receipts and issues are made from this list.`}
      footer={
        <div className="flex w-full flex-wrap items-center justify-between gap-2">
          <div>{item && canKeep && !item.moved && <Button variant="ghost" onClick={() => setRemoving(true)}>Take off the list</Button>}</div>
          <div className="flex gap-2">
            <Button variant="ghost" onClick={onClose}>{canKeep ? 'Cancel' : 'Close'}</Button>
            {canKeep && <Button loading={save.isPending} disabled={!ready} onClick={() => save.mutate()}>{item ? 'Save' : 'Add to the list'}</Button>}
          </div>
        </div>
      }>
      {item && (
        <>
          <dl className="mb-4 grid grid-cols-2 gap-3 rounded-xl border border-border p-3 text-sm sm:grid-cols-5">
            {([['Opening', qty(item.opening)], ['Received', qty(item.received)], ['Issued', qty(item.issued)], ['In stock', `${qty(item.stock)} ${item.unit}`], ['Value', formatINR(Number(item.value))]] as const).map(([k, v]) => (
              <div key={k}><dt className="text-xs uppercase tracking-wide text-muted-foreground">{k}</dt><dd className={k === 'In stock' ? `font-semibold${item.low ? ' text-danger' : ''}` : 'font-medium'}>{v}</dd></div>
            ))}
          </dl>
          <div className="mb-4 flex flex-wrap gap-2">
            {can(storePerm('inward', 'create')) && <Button size="sm" variant="outline" asChild><Link to={`/store/receive/new?store=${storeId}`}>Receive</Link></Button>}
            {can(storePerm('outward', 'create')) && <Button size="sm" variant="outline" asChild><Link to={`/store/issue/new?store=${storeId}`}>Issue</Link></Button>}
            {can(storePerm('enquiry')) && <Button size="sm" variant="outline" asChild><Link to={`/store/hub/enquiry/card?${at}&from=desk`}>Every movement</Link></Button>}
            {onSettings && <Button size="sm" variant="outline" onClick={onSettings}>Other units, quality check, batches</Button>}
          </div>
        </>
      )}
      {/* Opened from a picker it is inside that document's form: its Enter must not save the document. */}
      <form onSubmit={(e) => { e.preventDefault(); e.stopPropagation(); if (ready && canKeep) save.mutate() }}>
        <fieldset disabled={!canKeep} className="grid gap-4 sm:grid-cols-3">
          <Field label="Material" htmlFor="si-name" className="sm:col-span-2"><Input id="si-name" autoFocus={!item} value={f.name} onChange={set('name')} placeholder="Cement OPC 53" maxLength={200} /></Field>
          <Field label="Unit" htmlFor="si-unit" hint={item?.moved ? 'Fixed: stock is counted in it.' : 'What you count it in.'}><Select id="si-unit" disabled={item?.moved} value={f.unit} placeholder="Choose" onChange={set('unit')} options={unitOptions.map((u) => ({ value: u, label: u }))} /></Field>
          <Field label="Category" htmlFor="si-cat" hint="Pick one or type a new one."><Input id="si-cat" list="si-cats" value={f.category} onChange={set('category')} maxLength={80} /><datalist id="si-cats">{categories.map((c) => <option key={c} value={c} />)}</datalist></Field>
          <Field label="Make" htmlFor="si-make"><Input id="si-make" value={f.make} onChange={set('make')} placeholder="UltraTech" maxLength={80} /></Field>
          <Field label="HSN" htmlFor="si-hsn"><Input id="si-hsn" value={f.hsn} onChange={set('hsn')} maxLength={20} /></Field>
          <Field label="Minimum" htmlFor="si-min" hint="You are told when stock falls to this."><Input id="si-min" inputMode="decimal" value={f.minimum} onChange={set('minimum')} /></Field>
          <Field label="Rate" htmlFor="si-rate" hint="What one unit usually costs."><Input id="si-rate" inputMode="decimal" value={f.rate} onChange={set('rate')} /></Field>
          {!item && canOpen && <Field label="Stock now" htmlFor="si-stock" hint="Only if some is in the store already. Needs the rate."><Input id="si-stock" inputMode="decimal" value={f.stock} onChange={set('stock')} /></Field>}
          {PIECES.test(f.unit) && <Field label="Weight of one piece (kg)" htmlFor="si-kg" hint="Only for steel bars."><Input id="si-kg" inputMode="decimal" value={f.weight} onChange={set('weight')} /></Field>}
        </fieldset>
        {save.error instanceof ApiError && <p role="alert" className="mt-3 text-sm text-danger">{save.error.message}</p>}
        <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
      </form>
      {item && can('purchase.manage') && <div className="mt-5"><PriceHistorySection itemCode={item.code} manage={canKeep} /></div>}
      <ConfirmDialog open={removing} onOpenChange={setRemoving} title="Take it off this store's list?" description={`${item?.name ?? ''} stays in the company and can be added again.`} confirmLabel="Take off" onConfirm={() => drop.mutate()} />
    </Modal>
  )
}
