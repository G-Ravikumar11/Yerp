import type { StoreItemOption } from '@/api/store'
import { useStoreItems } from '@/api/storeItems'
import { ItemModal } from './ItemModal'

/** Add a material to a store's list from an item picker, and pick it. */
export default function AddFromPicker({ storeId, name, onClose, onAdded }: { storeId: number; name: string; onClose: () => void; onAdded: (item: StoreItemOption) => void }) {
  const list = useStoreItems(storeId)
  const d = list.data
  if (!d) return null
  return (
    <ItemModal storeId={storeId} storeName={d.store.name} name={name} categories={d.categories} units={d.units} canKeep={d.can_keep} canOpen={false} onClose={onClose}
      onSaved={({ item }) => onAdded({ id: item.item_id, code: item.code, name: item.name, base_uom: item.unit, uoms: [{ code: item.unit, to_base_factor: 1 }], category: null, stock: item.stock })} />
  )
}
