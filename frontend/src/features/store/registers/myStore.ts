import { useEffect, useState } from 'react'
import { useStoreOptions } from '@/api/store'

const KEPT = 'store-desk-store'

/** The store this person last worked in, kept on this device. */
function remembered() {
  try { return Number(localStorage.getItem(KEPT) || 0) } catch { return 0 }
}

/**
 * The store a screen is working in: the one asked for, else the one last worked in, remembered for next time. Somebody with
 * only one store is in it without choosing. `need`: the screen shows one store, so with several and none chosen it takes the first.
 */
export function useMyStore(asked = 0, need = false): [number, (id: number) => void] {
  const stores = useStoreOptions(0)
  const [storeId, setStoreId] = useState(asked || remembered)
  useEffect(() => {
    const mine = stores.data ?? []
    if (!mine.length) return
    if (mine.length === 1 || (need && !mine.some((s) => s.id === storeId))) setStoreId(mine[0].id)
    else if (storeId && !mine.some((s) => s.id === storeId)) setStoreId(0)
  }, [stores.data, storeId, need])
  useEffect(() => { try { localStorage.setItem(KEPT, String(storeId)) } catch { /* private window */ } }, [storeId])
  return [storeId, setStoreId]
}
