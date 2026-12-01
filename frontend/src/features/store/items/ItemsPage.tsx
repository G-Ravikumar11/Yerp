import { PageHeader } from '@/components/layout/PageHeader'
import { useSearchParams } from 'react-router-dom'
import { useStoreOptions } from '@/api/store'
import { StorePicker } from '../shared'
import { useMyStore } from '../registers/myStore'
import { StoreItems } from './StoreItems'

/** Store > Items & Stock: the store's one list of materials and what it has of each. Nothing here is tied to the BOQ. */
export default function ItemsPage() {
  const [params] = useSearchParams()
  const stores = useStoreOptions(0)
  const [storeId, setStoreId] = useMyStore(Number(params.get('store') || 0), true)
  const none = stores.data && stores.data.length === 0
  return (
    <div>
      <PageHeader eyebrow="Store" title="Items & Stock" description="The store's one list: every material, what was received, what was issued and what is left."
        actions={(stores.data ?? []).length > 1 ? <div className="w-60"><StorePicker id="items-store" value={storeId || null} onChange={(id) => setStoreId(id ?? 0)} /></div> : undefined} />
      {none ? <p className="text-sm text-muted-foreground">You have not been put in any store yet. The Master adds stores and the people in them in Store Settings.</p> : <StoreItems key={storeId} storeId={storeId} />}
    </div>
  )
}
