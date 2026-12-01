import { useState } from 'react'
import { Button, Field, Input, Modal, Select } from '@/components/ui'
import { useAction } from '@/lib/mutate'
import { storeDelete, storePut, useScanning, useStoreMeta } from '@/api/store'
import { ScanButton } from '../shared'
import { mastersInvalidate, type ItemRow, type ItemSettings } from './api'

/** How the stores treat one item: the unit it is counted in, its limits, the other units it comes in, quality check and batches. */
export function ItemSettingsModal({ item, canEdit, onClose }: { item: ItemRow; canEdit: boolean; onClose: () => void }) {
  const meta = useStoreMeta()
  const [s, setS] = useState<ItemSettings>(item.settings)
  const [conv, setConv] = useState(item.conversions)
  const [add, setAdd] = useState({ uom: '', factor: '' })
  const set = <K extends keyof ItemSettings>(k: K, v: ItemSettings[K]) => setS((x) => ({ ...x, [k]: v }))
  const scanning = useScanning()
  const save = useAction(() => storePut<ItemRow>('masters', `/items/${item.id}/settings`, s), {
    invalidate: [...mastersInvalidate],
    success: 'Settings saved',
    onSuccess: (r) => setConv(r.conversions),
  })
  const addConv = useAction(() => storePut<{ uom: string; to_base_factor: string }>('masters', `/items/${item.id}/conversions/${encodeURIComponent(add.uom.trim())}`, { to_base_factor: add.factor }), {
    invalidate: [...mastersInvalidate],
    success: 'Unit saved',
    onSuccess: (r) => {
      setConv((c) => [...c.filter((x) => x.uom.toLowerCase() !== r.uom.toLowerCase()), { uom: r.uom, to_base_factor: r.to_base_factor }])
      setAdd({ uom: '', factor: '' })
    },
  })
  const dropConv = useAction((uom: string) => storeDelete<{ message: string }>('masters', `/items/${item.id}/conversions/${encodeURIComponent(uom)}`), {
    invalidate: [...mastersInvalidate],
    onSuccess: (_r, uom) => setConv((c) => c.filter((x) => x.uom !== uom)),
  })
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="lg" title={item.name} description={`${item.code}. Counted in ${item.item_uom || 'no unit'}. ${Number(item.on_hand).toLocaleString('en-IN')} on hand in the stores you can see.`}>
      <form onSubmit={(e) => { e.preventDefault(); if (canEdit) save.mutate() }}>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Category" htmlFor="im-cat">
            <Select id="im-cat" disabled={!canEdit} value={s.category} onChange={(e) => set('category', e.target.value)} options={(meta.data?.item_categories ?? [s.category]).map((c) => ({ value: c, label: c }))} />
          </Field>
          <Field label="Base unit" htmlFor="im-base" hint="Stock is counted and valued in this. It cannot change once stock has moved."><Input id="im-base" disabled={!canEdit} value={s.base_uom} onChange={(e) => set('base_uom', e.target.value)} maxLength={20} /></Field>
          <Field label="Over-receipt tolerance %" htmlFor="im-tol" hint="How far over the order a delivery may be."><Input id="im-tol" inputMode="decimal" disabled={!canEdit} value={s.over_receipt_tolerance_pct} onChange={(e) => set('over_receipt_tolerance_pct', e.target.value)} /></Field>
          <Field label="Reorder level" htmlFor="im-reorder" hint="For every store that has no minimum of its own on its list."><Input id="im-reorder" inputMode="decimal" disabled={!canEdit} value={s.reorder_level} onChange={(e) => set('reorder_level', e.target.value)} /></Field>
          <Field label="Minimum" htmlFor="im-min"><Input id="im-min" inputMode="decimal" disabled={!canEdit} value={s.min_qty} onChange={(e) => set('min_qty', e.target.value)} /></Field>
          <Field label="Maximum" htmlFor="im-max" hint="Zero means no maximum."><Input id="im-max" inputMode="decimal" disabled={!canEdit} value={s.max_qty} onChange={(e) => set('max_qty', e.target.value)} /></Field>
          {scanning && <Field label="Maker's barcode" htmlFor="im-barcode" className="sm:col-span-3" hint="The barcode printed on the bag, can or box - admixture, adhesive, paint, fittings. Scanning it then finds this item. Leave empty for loose material.">
            <div className="flex gap-2">
              <Input id="im-barcode" disabled={!canEdit} value={s.barcode ?? ''} onChange={(e) => set('barcode', e.target.value)} maxLength={64} />
              {canEdit && <ScanButton title="Scan the maker's barcode" onCode={(c) => set('barcode', c)} />}
            </div>
          </Field>}
        </div>
        <div className="mt-3 flex flex-wrap gap-5 text-sm">
          <label className="flex items-center gap-2"><input type="checkbox" disabled={!canEdit} checked={s.qc_required} onChange={(e) => set('qc_required', e.target.checked)} /> Quality check needed on receipt</label>
          <label className="flex items-center gap-2"><input type="checkbox" disabled={!canEdit} checked={s.is_batch_tracked} onChange={(e) => set('is_batch_tracked', e.target.checked)} /> Tracked by batch</label>
        </div>
        {canEdit && <div className="mt-4 flex justify-end"><Button type="submit" loading={save.isPending} disabled={!s.base_uom.trim()}>Save settings</Button></div>}
      </form>
      <section aria-labelledby="im-conv" className="mt-6">
        <h3 id="im-conv" className="mb-2 border-b pb-1 text-sm font-semibold">Other units</h3>
        <p className="mb-2 text-xs text-muted-foreground">One of these units equals this many {s.base_uom || 'base units'}: for example 1 bag = 50 kg. Documents are entered in any of them and stored in {s.base_uom || 'the base unit'}.</p>
        {conv.length === 0 ? <p className="text-sm text-muted-foreground">No other units.</p> : (
          <ul className="divide-y rounded-lg border">
            {conv.map((c) => (
              <li key={c.uom} className="flex items-center justify-between gap-2 px-3 py-2 text-sm">
                <span>1 <span className="font-medium">{c.uom}</span> = {Number(c.to_base_factor)} {s.base_uom}</span>
                {canEdit && <Button size="sm" variant="ghost" aria-label={`Remove ${c.uom}`} onClick={() => dropConv.mutate(c.uom)}>Remove</Button>}
              </li>
            ))}
          </ul>
        )}
        {canEdit && (
          <form className="mt-2 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); if (add.uom.trim() && add.factor) addConv.mutate() }}>
            <Field label="Unit" htmlFor="im-cu" className="w-32"><Input id="im-cu" value={add.uom} onChange={(e) => setAdd({ ...add, uom: e.target.value })} placeholder="bag" maxLength={20} /></Field>
            <Field label={`Equals (${s.base_uom || 'base'})`} htmlFor="im-cf" className="w-40"><Input id="im-cf" inputMode="decimal" value={add.factor} onChange={(e) => setAdd({ ...add, factor: e.target.value })} placeholder="50" /></Field>
            <Button type="submit" variant="outline" loading={addConv.isPending} disabled={!add.uom.trim() || !add.factor}>Add unit</Button>
          </form>
        )}
      </section>
    </Modal>
  )
}
