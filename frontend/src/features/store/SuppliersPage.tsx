import { PageHeader } from '@/components/layout/PageHeader'
import { SuppliersTab } from '@/features/ledger/SuppliersTab'

/** Store > Suppliers: the company's one supplier list, the same one as Accounts > Ledgers & Bank, opened where the buying is done. */
export default function SuppliersPage() {
  return (
    <>
      <PageHeader eyebrow="Store" title="Suppliers" description="Everybody material is bought from. Add a supplier once, then pick them on orders, enquiries and rate contracts." />
      <SuppliersTab />
    </>
  )
}
