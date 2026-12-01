import { useQuery } from '@tanstack/react-query'
import { api, del, get, post, put } from '@/lib/api'

/** One material on a store's item list. Quantities are the server's, as text: opening + received - issued = in stock. */
export interface StoreItemRow {
  item_id: number
  code: string
  name: string
  unit: string
  category: string
  make: string
  hsn: string
  rate: number
  weight_per_piece_kg: number | null
  minimum: string
  opening: string
  received: string
  issued: string
  stock: string
  avg_rate: string
  value: string
  low: boolean
  /** It has come into or gone out of this store: its unit and its place on the list are fixed. */
  moved: boolean
}

export interface StoreItemList {
  store: { id: number; code: string; name: string }
  items: StoreItemRow[]
  /** Opening stock sheets made and not posted yet: what is on them is not counted. */
  waiting: { id: number; number: string; lines: number }[]
  low: number
  total_value: string
  categories: string[]
  units: string[]
  /** May add, change and upload. */
  can_keep: boolean
  /** May put in the stock that is in the store now. */
  can_open: boolean
}

export interface StoreItemInput {
  name: string
  unit: string
  category: string
  make: string
  hsn: string
  rate: string
  minimum: string
  weight: string
  stock?: string
}

export interface OpeningMade { id: number; number: string; lines: number }
export interface ItemSaved { item: StoreItemRow; message: string; opening?: OpeningMade | null }
export interface ItemsUploaded { added: number; already: number; created: number; repeated: number; weigh: string[]; opening: OpeningMade | null; message: string }

const BASE = '/api/store/items'
export const storeItemKeys = { all: ['store', 'items'] as const, list: (storeId: number) => ['store', 'items', storeId] as const }
/** Everything that shows a store's items or their stock: refreshed whenever the list changes. */
export const storeItemsInvalidate = [['store', 'items'], ['store', 'lookup'], ['store', 'enquiry'], ['store', 'masters'], ['store', 'low-stock'], ['items']]

export const useStoreItems = (storeId: number) =>
  useQuery({ queryKey: storeItemKeys.list(storeId), enabled: storeId > 0, refetchOnMount: 'always', refetchOnWindowFocus: true,
    queryFn: () => get<StoreItemList>(`${BASE}/${storeId}`) })

export const addStoreItem = (storeId: number, body: StoreItemInput) => post<ItemSaved>(`${BASE}/${storeId}`, body)
export const editStoreItem = (storeId: number, itemId: number, body: StoreItemInput) => put<ItemSaved>(`${BASE}/${storeId}/${itemId}`, body)
export const removeStoreItem = (storeId: number, itemId: number) => del<{ message: string }>(`${BASE}/${storeId}/${itemId}`)
export function uploadStoreItems(storeId: number, file: File) {
  const form = new FormData()
  form.append('file', file)
  return api<ItemsUploaded>(`${BASE}/${storeId}/upload`, { method: 'POST', body: form })
}
export const storeItemsTemplate = (storeId: number) => `${BASE}/${storeId}/template.xlsx`
export const storeItemsExcel = (storeId: number) => `${BASE}/${storeId}/list.xlsx`
