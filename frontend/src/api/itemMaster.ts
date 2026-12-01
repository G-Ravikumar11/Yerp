import { useQuery } from '@tanstack/react-query'
import { get } from '@/lib/api'

export interface MasterItem {
  id: number
  kind: 'RM' | 'FG'
  item_code: string
  item_name: string
  description: string
  item_category: string
  item_subcategory: string
  item_type: string
  units_of_measure: string
  specification: string
  purchase_rate: number
  selling_rate: number
  /** What it was last bought or sold at, from before purchase rates were kept here. 0 when never. */
  last_rate: number
  /** The selling rate when one is kept, else null. A default only: a site's finalised rate never follows it. */
  default_rate: number | null
  hsn_code: string
  item_tax_type: string
  preferred_supplier: string
  /** The item's one reorder level - the Store Hub's - in `reorder_unit`, the unit the stores count it in. */
  reorder_level: number
  reorder_unit: string
  remarks: string
  is_active: boolean
  /** The brand: UltraTech, Tata Tiscon, Finolex. */
  make: string
  shelf_life_applicable?: boolean
  shelf_life_days?: number | null
  expiry_tracking?: boolean
  /** The company or division the item belongs to, as the old ERP's sheet has it. */
  segment: string
  /** Steel counted in Numbers: what one piece weighs, in kg ('10.6700'), or null when none is kept. */
  weight_per_piece_kg?: string | null
  /** Reinforcement steel (or filed under a steel category). */
  is_steel?: boolean
  /** NA unless it is steel counted in Numbers; then OK, or MISSING when its weight per piece has not been set. */
  weight_status?: 'NA' | 'OK' | 'MISSING'
  sites: number
  /** The store's running total for the item, or null when none is kept. */
  stock: number | null
  created_by: string
  updated_by: string
  created_at: string
  updated_at: string
}

export interface Category {
  id: number
  name: string
  is_active: boolean
  /** How many items are filed under it, subcategories included. */
  items: number
  subcategories: { id: number; name: string; is_active: boolean; items: number }[]
}

export const masterKeys = {
  all: ['item-master'] as const,
  categories: ['item-master', 'categories'] as const,
}

export function useCategories() {
  return useQuery({ queryKey: masterKeys.categories, queryFn: async () => (await get<{ categories: Category[] }>('/api/item-categories')).categories })
}
