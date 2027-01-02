import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui'

vi.setConfig({ testTimeout: 20_000 })

const row = { project: 'Tower C', what: 'JCB 3DX', date: '2026-12-10', paid_before: 0, invoice_no: '', note: '', blocked: '', action: 'bill' }
const rows = [
  { ...row, key: 'hire:1', id: 1, source: 'hire', kind: 'Machinery hire bill', number: 'H-1', party: 'Sri Sai Cranes', amount: 90000, waiting: 90000, invoice_no: 'H-1', paid_before: 20000 },
  { ...row, key: 'fuel:2', id: 2, source: 'fuel', kind: 'Fuel', number: 'FUEL-0002', party: 'HP Pump', amount: 9000, waiting: 9000 },
  { ...row, key: 'emd:3', id: 3, source: 'emd', kind: 'Tender deposit (EMD)', number: 'LEAD-3', party: 'GVMC', amount: 200000, waiting: 200000, action: 'pay', project: '' },
]
const sent = vi.hoisted(() => ({ bill: vi.fn(async (_: unknown) => ({ message: 'BILL-1 drawn up', bill: { id: 1, number: 'BILL-1', total: 90000 } })), mark: vi.fn(async (_k: string[], _n: string) => ({ message: 'Marked' })) }))
vi.mock('@/api/outside', () => ({
  outsideKeys: { all: ['money', 'outside'] }, unmarkOutside: vi.fn(), billOutside: sent.bill, markOutside: sent.mark,
  useOutside: () => ({ isPending: false, isError: false, data: { rows, marked: [], summary: { bill: 99000, pay: 200000, receive: 0, count: 3 } } }),
}))
let rights: string[] = []
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: (p: string) => rights.includes(p) }) }))
vi.mock('@/features/money/PayModal', () => ({ PayModal: ({ docType, docId }: { docType: string; docId: number }) => <div>{`paying ${docType} ${docId}`}</div> }))

import { OutsideTab } from './OutsideTab'

const draw = () => render(<QueryClientProvider client={new QueryClient()}><TooltipProvider><OutsideTab onSite={() => true} /></TooltipProvider></QueryClientProvider>)

describe('Not in Accounts yet', () => {
  beforeEach(() => { rights = ['bills.pay']; sent.bill.mockClear(); sent.mark.mockClear() })

  it('draws a bill from the chosen records, and says what was marked paid before', async () => {
    const user = userEvent.setup()
    draw()
    await user.click(screen.getByLabelText('Choose Machinery hire bill H-1'))
    await user.click(screen.getByRole('button', { name: 'Make supplier bill' }))
    const box = screen.getByRole('dialog')
    expect(within(box).getByLabelText('Supplier')).toHaveValue('Sri Sai Cranes')
    expect(within(box).getByText(/was marked paid on the equipment pages/)).toBeInTheDocument()
    await user.click(within(box).getByRole('button', { name: 'Make the draft bill' }))
    await waitFor(() => expect(sent.bill).toHaveBeenCalledWith({ keys: ['hire:1'], vendor_name: 'Sri Sai Cranes', invoice_no: 'H-1', bill_date: '2026-12-10' }))
  })

  it('never bills a deposit, nor two suppliers together', async () => {
    const user = userEvent.setup()
    draw()
    await user.click(screen.getByLabelText('Choose Machinery hire bill H-1'))
    await user.click(screen.getByLabelText('Choose Fuel FUEL-0002'))
    await user.click(screen.getByRole('button', { name: 'Make supplier bill' }))
    expect(screen.getByRole('button', { name: 'Choose one supplier' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByLabelText('Choose Tender deposit (EMD) LEAD-3'))
    expect(screen.getByRole('button', { name: 'Make supplier bill' })).toBeDisabled()
  })

  it('leaves out a ticked record that a filter has hidden', async () => {
    const user = userEvent.setup()
    draw()
    await user.click(screen.getByLabelText('Choose Machinery hire bill H-1'))
    await user.click(screen.getByLabelText('Choose Fuel FUEL-0002'))
    await user.type(screen.getByLabelText('Find'), 'pump')
    await user.click(screen.getByRole('button', { name: 'Make supplier bill' }))
    await user.click(screen.getByRole('button', { name: 'Make the draft bill' }))
    await waitFor(() => expect(sent.bill).toHaveBeenCalledWith(expect.objectContaining({ keys: ['fuel:2'] })))
  })

  it('pays a deposit straight from the list', async () => {
    const user = userEvent.setup()
    draw()
    await user.click(screen.getByRole('button', { name: 'Pay' }))
    expect(screen.getByText('paying emd 3')).toBeInTheDocument()
  })

  it('only shows the list to somebody who may not pay', () => {
    rights = ['bills.view_all']
    draw()
    expect(screen.getByText('FUEL-0002')).toBeInTheDocument()
    expect(screen.queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Pay' })).toBeNull()
  })
})
