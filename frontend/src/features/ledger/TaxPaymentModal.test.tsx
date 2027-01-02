import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'

vi.setConfig({ testTimeout: 20_000 })

const record = vi.hoisted(() => vi.fn(async (_: unknown) => ({ message: 'PMT-1 paid' })))
vi.mock('@/api/ledger', () => ({
  ledgerKeys: { all: ['ledger'] }, recordVoucher: record,
  useMoneyHeads: () => ({ data: { expense: [], income: [], statutory: ['TDS on contractors', 'GST'] } }),
  useAccounts: () => ({ data: [{ id: 4, name: 'SBI current', kind: 'Bank' }] }),
}))
vi.mock('@/api/payments', () => ({ paymentKeys: { all: ['pay'] }, usePaymentRules: () => ({ data: { on: false } }), mustAsk: () => false, raisePaymentRequest: vi.fn() }))

import { TaxPaymentModal } from './TaxPaymentModal'

it('records a tax under its own head, and only with its challan number', async () => {
  const user = userEvent.setup()
  render(<QueryClientProvider client={new QueryClient()}><TaxPaymentModal onClose={vi.fn()} /></QueryClientProvider>)
  await user.selectOptions(screen.getByLabelText('Which tax'), 'GST')
  await user.type(screen.getByLabelText('Amount'), '12000')
  const save = screen.getByRole('button', { name: 'Record the payment' })
  expect(save).toBeDisabled()
  await user.type(screen.getByLabelText('Challan number'), 'CPIN-7')
  await user.click(save)
  await waitFor(() => expect(record).toHaveBeenCalledWith(expect.objectContaining({ doc_type: 'statutory', head: 'GST', amount: 12000, reference: 'CPIN-7', account_id: 4 })))
})
