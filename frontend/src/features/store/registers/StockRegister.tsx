import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { FileSpreadsheet } from 'lucide-react'
import { Button, Card, Select } from '@/components/ui'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { formatDate } from '@/lib/format'
import { useStoreMeta } from '@/api/store'
import { qs, qty } from '../enquiry/api'
import { isLow, matching, useStock, type StockRow } from './api'
import { RegisterFilters } from './RegisterParts'

/** What every store this person works in holds, on the Store page while no one store is chosen. A row opens the item's stock card. */
export function StockRegister() {
  const nav = useNavigate()
  const meta = useStoreMeta()
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const stock = useStock({ store_id: 0, category })
  const fromDesk = '&from=desk'
  const all = stock.data?.items ?? []
  const rows = matching(all, q, (r) => [r.item_name, r.item_code, r.category, r.store_name, r.store_code])

  const columns: TableColumn<StockRow>[] = [
    { id: 'code', header: 'ID', width: '6rem', sort: (r) => r.item_code, cell: (r) => <span className="font-mono text-[13px]">{r.item_code}</span> },
    { id: 'name', header: 'Material name', sort: (r) => r.item_name, cell: (r) => <span className="font-medium">{r.item_name}</span> },
    { id: 'cat', header: 'Category', width: '7.5rem', hideBelow: 'lg', sort: (r) => r.category ?? '', cell: (r) => r.category ?? '-' },
    { id: 'uom', header: 'Unit', width: '4rem', cell: (r) => r.base_uom },
    { id: 'qty', header: 'In stock', align: 'right', width: '6rem', sort: (r) => Number(r.qty), cell: (r) => <span className={isLow(r) ? 'font-semibold text-danger' : ''}>{qty(r.qty)}</span> },
    { id: 'min', header: 'Min stock', align: 'right', width: '6rem', hideBelow: 'md', sort: (r) => Number(r.min_qty), cell: (r) => (Number(r.min_qty) ? qty(r.min_qty) : '-') },
    { id: 'max', header: 'Max stock', align: 'right', width: '6rem', hideBelow: 'xl', sort: (r) => Number(r.max_qty), cell: (r) => (Number(r.max_qty) ? qty(r.max_qty) : '-') },
    { id: 'last', header: 'Last received', width: '7.5rem', hideBelow: 'lg', sort: (r) => r.last_received ?? '', cell: (r) => (r.last_received ? formatDate(r.last_received) : '-') },
    { id: 'loc', header: 'Location', width: '8rem', hideBelow: 'sm', sort: (r) => r.store_name, cell: (r) => r.store_name },
  ]
  return (
    <div>
      <div className="mb-4 flex justify-end gap-2">
        <Button variant="outline" asChild><Link to="/store/hub/enquiry/batches?from=desk">Batches & quality holds</Link></Button>
        <Button variant="outline" asChild><a href={`/api/store/enquiry/balances/export${qs({ category })}`}><FileSpreadsheet /> Excel</a></Button>
      </div>
      <Card className="p-4">
        <RegisterFilters q={q} onQ={setQ} storeId={0}>
          <div className="w-full sm:w-44"><Select aria-label="Category" value={category} placeholder="Any category" onChange={(e) => setCategory(e.target.value)} options={(meta.data?.item_categories ?? []).map((c) => ({ value: c, label: c }))} /></div>
        </RegisterFilters>
        {stock.isError ? <p role="alert" className="text-sm text-danger">Could not load the stock.</p> : (
          <DataTable label="Stock register" rows={rows} loading={stock.isPending} columns={columns} rowKey={(r) => `${r.store_id}-${r.item_id}`}
            onRowClick={(r) => nav(`/store/hub/enquiry/card?store=${r.store_id}&item=${r.item_id}${fromDesk}`)} empty="No stock matches. Stock appears here once it has been received." />
        )}
      </Card>
    </div>
  )
}
