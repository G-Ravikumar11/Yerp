import { lazy, Suspense, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Plus, Search, X } from 'lucide-react'
import { Input } from '@/components/ui'
import { scanCode, scanWhat, useItemSearch, useScanning, type StoreItemOption } from '@/api/store'
import { ApiError, get } from '@/lib/api'
import { onExcelPaste } from '@/lib/excelPaste'
import { toast } from '@/stores/toast'
import { ScanButton } from './Scanner'

// Loaded when somebody adds a material from here: most picking never does.
const AddFromPicker = lazy(() => import('../items/AddFromPicker'))

export interface ItemPickerProps {
  /** The chosen item, or null. Hold the whole option so the box can show its name without looking it up again. */
  value: StoreItemOption | null
  onChange: (item: StoreItemOption | null) => void
  placeholder?: string
  disabled?: boolean
  id?: string
  'aria-invalid'?: boolean
  /** The store being worked in: only what is on its item list is offered, and somebody who may can add to it from here. */
  storeId?: number | null
}

/** Type to find a stock item by code or name and pick it from the list - or scan its rack label or the maker's barcode with the
    camera. A handheld scanner types the code and presses Enter, which takes the item that has it. */
export function ItemPicker({ value, onChange, placeholder = 'Search item code or name', disabled, id, storeId, ...rest }: ItemPickerProps) {
  const [text, setText] = useState('')
  const [typed, setTyped] = useState('')
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const t = setTimeout(() => setTyped(text.trim()), 200)
    return () => clearTimeout(t)
  }, [text])
  useEffect(() => {
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', away)
    return () => document.removeEventListener('mousedown', away)
  }, [])
  const q = useItemSearch(typed, storeId ?? 0)
  const [adding, setAdding] = useState<string | null>(null)
  const scanning = useScanning()
  // A scanned code, or one typed and Entered: the item it belongs to, if any.
  const take = async (code: string, quiet = false) => {
    try {
      const found = await scanCode(code)
      if (found.kind === 'item') {
        onChange(found.item)
        setOpen(false)
        setText('')
      } else toast.error(`That is ${scanWhat(found)}, not an item.`)
    } catch (e) {
      if (!quiet) toast.error(e instanceof ApiError ? e.message : 'The code could not be looked up.')
    }
  }

  // A cell pasted from Excel (lib/excelPaste): the item whose code or name it is, or the only one it finds; else it is left
  // typed in the search for somebody to pick.
  const pasteBox = useRef<HTMLDivElement>(null)
  const latest = useRef({ onChange, storeId })
  useLayoutEffect(() => { latest.current = { onChange, storeId } })
  useEffect(() => onExcelPaste(pasteBox.current, async (cell) => {
    const w = cell.trim()
    if (!w) return
    const sid = latest.current.storeId ?? 0
    const r = await get<{ items: StoreItemOption[] }>(`/api/store/lookup/items?q=${encodeURIComponent(w)}${sid ? `&store_id=${sid}` : ''}`).catch(() => ({ items: [] as StoreItemOption[] }))
    const lw = w.toLowerCase()
    const hit = r.items.find((i) => i.code.toLowerCase() === lw) ?? r.items.find((i) => i.name.trim().toLowerCase() === lw)
      ?? r.items.find((i) => `${i.code} ${i.name}`.toLowerCase() === lw) ?? (r.items.length === 1 ? r.items[0] : undefined)
    if (hit) latest.current.onChange(hit)
    else { latest.current.onChange(null); setText(w); setOpen(true) }
  }), [])

  if (value) {
    return (
      <div ref={pasteBox} data-paste-field="item" className="contents">
      <div className="flex h-10 items-center justify-between gap-2 rounded-md border border-input px-3 text-sm">
        <span className="min-w-0 truncate">
          <span className="font-mono text-xs text-muted-foreground">{value.code}</span> {value.name}
        </span>
        {!disabled && (
          <button
            type="button"
            aria-label="Clear item"
            className="text-muted-foreground hover:text-foreground"
            onClick={() => {
              onChange(null)
              setText('')
            }}
          >
            <X className="size-4" />
          </button>
        )}
      </div>
      </div>
    )
  }
  return (
    <div ref={pasteBox} data-paste-field="item" className="contents">
    <div ref={box} className="relative flex gap-2">
      <div className="min-w-0 flex-1">
      <Input
        id={id}
        aria-invalid={rest['aria-invalid']}
        leading={<Search />}
        value={text}
        disabled={disabled}
        placeholder={placeholder}
        autoComplete="off"
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setText(e.target.value)
          setOpen(true)
        }}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || !text.trim()) return
          e.preventDefault()
          void take(text.trim(), true)
        }}
      />
      </div>
      {scanning && !disabled && <ScanButton title="Scan the item" hint="The QR on its rack label, or the maker's barcode on the bag, can or box." onCode={(c) => void take(c)} />}
      {open && (
        <ul role="listbox" className="absolute top-full z-30 mt-1 max-h-64 w-full min-w-72 overflow-auto rounded-md border border-input bg-popover py-1 text-sm shadow-md">
          {(q.data?.items ?? []).map((it) => (
            <li key={it.id} role="option" aria-selected={false}>
              <button
                type="button"
                className="flex w-full items-baseline justify-between gap-3 px-3 py-2 text-left hover:bg-accent"
                onClick={() => {
                  onChange(it)
                  setOpen(false)
                  setText('')
                }}
              >
                <span className="min-w-0 truncate">
                  <span className="font-mono text-xs text-muted-foreground">{it.code}</span> {it.name}
                </span>
                <span className="shrink-0 text-xs text-muted-foreground">{it.stock === undefined ? it.base_uom : `${Number(it.stock).toLocaleString('en-IN')} ${it.base_uom} in stock`}</span>
              </button>
            </li>
          ))}
          {!q.isFetching && !(q.data?.items ?? []).length && <li className="px-3 py-2 text-muted-foreground">{storeId ? "Not on this store's item list" : 'No item found'}</li>}
          {q.data?.can_add && (
            <li role="option" aria-selected={false} className="border-t border-border">
              <button
                type="button"
                className="flex w-full items-center gap-2 px-3 py-2 text-left font-medium text-primary hover:bg-accent"
                onClick={() => {
                  setAdding(text.trim())
                  setOpen(false)
                  setText('')
                }}
              >
                <Plus className="size-4 shrink-0" />
                {text.trim() ? `Add "${text.trim()}" to this store's list` : "Add a material to this store's list"}
              </button>
            </li>
          )}
        </ul>
      )}
      {adding !== null && storeId ? <Suspense fallback={null}><AddFromPicker storeId={storeId} name={adding} onClose={() => setAdding(null)} onAdded={onChange} /></Suspense> : null}
    </div>
    </div>
  )
}
