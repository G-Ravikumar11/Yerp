import { expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import userEvent from '@testing-library/user-event'
import { Anomalies } from './Anomalies'

// The names the server uses (routers/wallet_ai.py, detect_payroll_anomalies).
vi.mock('@/lib/api', async (original) => ({
  ...(await original<object>()),
  get: async () => ({ total_checked: 2, anomalies: [{ employee_id: 1, employee_name: 'Asha Rao', latest_net: 1500, previous_net: 13500, change_pct: 88.9, direction: 'decreased', latest_period: '2026-11-26' }] }),
}))

it('shows what the pay was and what it is now, and which way it went', async () => {
  render(<QueryClientProvider client={new QueryClient()}><Anomalies /></QueryClientProvider>)
  await userEvent.click(screen.getByRole('button', { name: 'Check now' }))
  expect(await screen.findByText('₹13,500.00 to ₹1,500.00')).toBeInTheDocument()
  expect(screen.getByText('-88.9%')).toBeInTheDocument()
})
