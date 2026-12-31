import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, expect, it, vi } from 'vitest'

const posts: string[] = []
vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  post: vi.fn(async (url: string) => { posts.push(url); return { message: 'Payslip PS-0055 sent to gowri@example.com' } }),
}))

import { SendPayslip, type SendTarget } from './SendPayslip'

const target: SendTarget = { id: 55, number: 'PS-0055', name: 'Gowri Rao', email: 'gowri@example.com', month: '2026-12', period_start: '2026-11-26', period_end: '2026-12-25', status: 'Draft', sent: '', canSend: true }
const onClose = vi.fn()
const mount = (over: Partial<SendTarget> = {}) => render(<QueryClientProvider client={new QueryClient()}><SendPayslip target={{ ...target, ...over }} onClose={onClose} /></QueryClientProvider>)
beforeEach(() => { posts.length = 0; onClose.mockClear() })

it('names the person, the pay month and the address, and sends only once told to', async () => {
  mount()
  const box = within(screen.getByRole('dialog'))
  for (const words of ['Gowri Rao', 'December 2026', 'gowri@example.com']) expect(box.getByText(words)).toBeTruthy()
  expect(box.queryByText(/Already sent/)).toBeNull()
  expect(posts).toEqual([])
  await userEvent.click(box.getByRole('button', { name: 'Send payslip' }))
  await waitFor(() => expect(onClose).toHaveBeenCalled())
  expect(posts).toEqual(['/api/payslips/55/send'])
})

it('says when it was already sent, and sends it again', async () => {
  mount({ sent: '2026-12-30', status: 'Sent' })
  expect(screen.getByText(/Already sent on 30 Dec 2026/)).toBeTruthy()
  await userEvent.click(screen.getByRole('button', { name: 'Send again' }))
  await waitFor(() => expect(posts).toEqual(['/api/payslips/55/send']))
})

it.each([
  [{ email: '' }, /Gowri Rao has no email address/],
  [{ email: null }, /Gowri Rao has no email address/],
  [{ canSend: false }, /Payroll for December 2026 is not approved yet/],
  [{ status: 'Void', canSend: false }, /void/],
])('says why it cannot go, with nothing to send', (over, words) => {
  mount(over)
  expect(screen.getByText(words)).toBeTruthy()
  expect(screen.queryByRole('button', { name: /^Send/ })).toBeNull()
})
