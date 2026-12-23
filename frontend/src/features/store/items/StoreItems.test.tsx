import { fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui'
import type { StoreItemList, StoreItemRow } from '@/api/storeItems'

const row = (over: Partial<StoreItemRow>): StoreItemRow => ({
  item_id: 1, code: '000012', name: 'Cement OPC 53', unit: 'Bags', category: 'Cement', make: 'UltraTech', hsn: '', rate: 380, weight_per_piece_kg: null, minimum: '50.000',
  opening: '100.000', received: '40.000', issued: '30.000', stock: '110.000', avg_rate: '380.0000', value: '41800.00', low: false, moved: true, ...over,
})
let list: StoreItemList
const asked: string[] = []
let canAdd = true
let master = false
const calls: { method: string; url: string; body?: unknown }[] = []
vi.mock('@/lib/session', async (orig) => ({ ...(await orig<typeof import('@/lib/session')>()), useSession: () => ({ masterOr: () => master, can: (p: string) => p !== 'purchase.manage' }) }))
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url.startsWith('/api/store/items/') ? list : url.includes('/lookup/items') ? (asked.push(url), { items: [], can_add: canAdd }) : {})),
  post: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'post', url, body }); return { item: row({ item_id: 9, name: 'River sand', unit: 'Cum', stock: '0.000' }), message: 'River sand added as 000013.', opening: null } }),
  put: vi.fn(async (url: string, body: unknown) => { calls.push({ method: 'put', url, body }); return { item: row({}), message: 'Saved.' } }),
  del: vi.fn(async (url: string) => { calls.push({ method: 'del', url }); return { message: 'Taken off.' } }),
}))

import { StoreItems } from './StoreItems'
import { ItemPicker } from '../shared'

const mount = (path = '/store/items') =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TooltipProvider><MemoryRouter initialEntries={[path]}><StoreItems storeId={3} /></MemoryRouter></TooltipProvider></QueryClientProvider>)

beforeEach(() => {
  calls.length = 0
  asked.length = 0
  canAdd = true
  master = false
  list = { store: { id: 3, code: '001', name: 'Nizampet' }, items: [row({}), row({ item_id: 2, code: '000013', name: 'Binding wire', unit: 'Kg', make: '', category: 'Steel', minimum: '20.000', opening: '0.000', received: '0.000', issued: '0.000', stock: '0.000', value: '0.00', low: true, moved: false })],
    waiting: [], low: 1, total_value: '41800.00', categories: ['Cement', 'Steel'], units: ['Bags', 'Kg', 'Cum', 'Nos'], can_keep: true, can_open: true }
})

describe('Items & Stock: the store works from one list', () => {
  it('shows what each material opened with, received, issued and has, and the low ones on their own', async () => {
    const user = userEvent.setup()
    mount()
    const cement = (await screen.findByText('Cement OPC 53')).closest('tr')!
    const table = screen.getByRole('table', { name: 'Items and stock' })
    for (const v of ['100', '40', '30', '110']) expect(within(cement).getByText(v)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /Low stock/ }))
    expect(within(table).queryByText('Cement OPC 53')).toBeNull()
    expect(within(table).getByText('Binding wire')).toBeTruthy()
  })
  it('says what is waiting to be posted, and shows a long list a page at a time', async () => {
    const user = userEvent.setup()
    list = { ...list, waiting: [{ id: 7, number: 'OSTK/001/26-27/00001', lines: 2 }], items: Array.from({ length: 150 }, (_, i) => row({ item_id: i + 1, name: `Material ${i + 1}` })) }
    mount()
    expect((await screen.findByRole('link', { name: 'OSTK/001/26-27/00001' })).getAttribute('href')).toBe('/store/hub/inward/opening/7')
    const bodyRows = () => screen.getByRole('table', { name: 'Items and stock' }).querySelectorAll('tbody tr').length
    expect(bodyRows()).toBe(100)
    await user.click(screen.getByRole('button', { name: 'Show more' }))
    expect(bodyRows()).toBe(150)
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'Material 149' } })          // found though it is past the first page
    expect(bodyRows()).toBe(1)
  })
  it('adds a material with what is in the store now', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: /Add new item/ }))
    const dialog = await screen.findByRole('dialog')
    const add = within(dialog).getByRole('button', { name: 'Add to the list' }) as HTMLButtonElement
    expect(add.disabled).toBe(true)
    fireEvent.change(within(dialog).getByLabelText(/^Material/), { target: { value: 'River sand' } })
    await user.selectOptions(within(dialog).getByLabelText(/^Unit/), 'Cum')
    fireEvent.change(within(dialog).getByLabelText(/^Stock now/), { target: { value: '12' } })
    expect(add.disabled).toBe(true)                                               // what is in stock needs its rate
    fireEvent.change(within(dialog).getByLabelText(/^Rate/), { target: { value: '1800' } })
    await user.click(add)
    expect(calls[0]).toMatchObject({ method: 'post', url: '/api/store/items/3', body: { name: 'River sand', unit: 'Cum', stock: '12', rate: '1800' } })
  })
  it('opens the material an address names, with its unit fixed once it has moved', async () => {
    mount('/store/items?item=1')
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByLabelText(/^Unit/) as HTMLSelectElement).disabled).toBe(true)
    expect(within(dialog).queryByRole('button', { name: 'Take off the list' })).toBeNull()
    expect(within(dialog).queryByLabelText(/^Stock now/)).toBeNull()
  })
  it('takes one that never moved off the list, after asking', async () => {
    const user = userEvent.setup()
    mount('/store/items?item=2')
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Take off the list' }))
    expect(calls).toEqual([])
    await user.click(await screen.findByRole('button', { name: 'Take off' }))
    expect(calls[0]).toMatchObject({ method: 'del', url: '/api/store/items/3/2' })
  })
  it('asks the weight of a piece only where material is counted in pieces', async () => {
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: /Add new item/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByLabelText(/Weight of one piece/)).toBeNull()
    await user.selectOptions(within(dialog).getByLabelText(/^Unit/), 'Nos')
    expect(within(dialog).getByLabelText(/Weight of one piece/)).toBeTruthy()
  })
  it('lets the Master delete ticked items for good, and nobody else', async () => {
    const user = userEvent.setup()
    const { unmount } = mount()
    await screen.findByText('Cement OPC 53')
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('button', { name: /^Delete/ })).toBeNull()
    unmount()
    master = true
    mount()
    await user.click(within((await screen.findByText('Binding wire')).closest('tr')!).getByRole('checkbox'))
    await user.click(screen.getByRole('button', { name: 'Delete 1' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog.textContent).toContain('every store')
    expect(calls).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Delete 1' }))
    expect(calls[0]).toMatchObject({ method: 'post', url: '/api/master/item/bulk-delete', body: { ids: [2] } })
  })
  it('only shows the list to somebody who does not keep it', async () => {
    list = { ...list, can_keep: false, can_open: false }
    mount('/store/items?item=2')
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).queryByRole('button', { name: 'Save' })).toBeNull()
    expect((within(dialog).getByLabelText(/^Material/) as HTMLInputElement).matches(':disabled')).toBe(true)
    expect(screen.queryByRole('button', { name: /Upload Excel/, hidden: true })).toBeNull()
  })
})

describe('Picking a material for a receipt or an issue', () => {
  it('offers to add one only to somebody who keeps the list', async () => {
    canAdd = false
    const user = userEvent.setup()
    render(<QueryClientProvider client={new QueryClient()}><TooltipProvider><MemoryRouter><ItemPicker storeId={3} value={null} onChange={() => {}} /></MemoryRouter></TooltipProvider></QueryClientProvider>)
    await user.click(screen.getByPlaceholderText('Search item code or name'))
    expect(await screen.findByText("Not on this store's item list")).toBeTruthy()
    expect(screen.queryByRole('button', { name: /to this store's list/ })).toBeNull()
  })
  it("says it is not on this store's list, adds it there and picks it", async () => {
    const user = userEvent.setup()
    const picked = vi.fn()
    render(<QueryClientProvider client={new QueryClient()}><TooltipProvider><MemoryRouter><ItemPicker storeId={3} value={null} onChange={picked} /></MemoryRouter></TooltipProvider></QueryClientProvider>)
    await user.type(screen.getByPlaceholderText('Search item code or name'), 'River sand')
    expect(await screen.findByText("Not on this store's item list")).toBeTruthy()
    expect(asked.every((u) => u.endsWith('&store_id=3'))).toBe(true)
    await user.click(screen.getByRole('button', { name: /Add "River sand" to this store's list/ }))
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByLabelText(/^Material/) as HTMLInputElement).value).toBe('River sand')
    await user.selectOptions(within(dialog).getByLabelText(/^Unit/), 'Cum')
    await user.click(within(dialog).getByRole('button', { name: 'Add to the list' }))
    await vi.waitFor(() => expect(picked).toHaveBeenCalledWith(expect.objectContaining({ id: 9, name: 'River sand', base_uom: 'Cum' })))
  })
})
