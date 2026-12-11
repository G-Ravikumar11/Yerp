import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const sent: { url: string; body: unknown }[] = []
let signed = false

const kinds = {
  kinds: [
    { key: 'offer', label: 'Offer Letter', addressed: true, acceptance: true, signatory: 'HR Manager',
      fields: [{ key: 'designation', label: 'Designation', type: 'text' }, { key: 'ctc', label: 'Annual CTC (Rs.)', type: 'money' }] },
    { key: 'experience', label: 'Experience Certificate', addressed: false, acceptance: false, signatory: 'HR Manager', fields: [] },
  ],
  salutations: ['', 'Mr.', 'Ms.'],
  company: { name: 'Yalavarti Infra', address: 'Hyderabad', phone: '', email: '', gstin: '' },
  mail_ready: true,
}
const letter = {
  id: 4, number: 'YI/HR/OL/2026/001', kind: 'offer', kind_label: 'Offer Letter', employee_id: null, name: 'Ravi Kumar', email: 'ravi@example.com',
  letter_date: '2026-12-11', fields: { name: 'Ravi Kumar', mobile: '+91 98765 43210' }, subject: 'Offer of Employment', body: 'Words', signatory_title: 'HR Manager',
  signatory_name: '', status: 'draft', sent_at: '', sent_to: '', signed_name: '', has_signed: false, created_by: '', created_at: '',
}

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  get: vi.fn(async (url: string) => (url === '/api/hr-letters/kinds' ? kinds : url === '/api/hr-letters' ? [{ ...letter, has_signed: signed }] : url.startsWith('/api/hr-letters/') ? { ...letter, has_signed: signed, signed_name: signed ? 'signed.pdf' : '' } : [])),
  post: vi.fn(async (url: string, body: unknown) => {
    sent.push({ url, body })
    if (url === '/api/hr-letters/draft') return { subject: 'Offer of Employment - Site Engineer', body: `Dear ${(body as { fields: { name?: string } }).fields.name ?? ''}`, signatory_title: 'HR Manager' }
    if (url === '/api/hr-letters') return { ...letter, id: 5 }
    return { message: 'Sent to ravi@example.com' }
  }),
  put: vi.fn(async () => letter),
  del: vi.fn(async () => ({ message: 'ok' })),
}))

let rights = ['letters.view', 'letters.manage']
vi.mock('@/lib/session', async (orig) => ({
  ...(await orig<typeof import('@/lib/session')>()),
  useSession: () => ({ user: { type: 'employee' }, can: (p: string) => p.split('|').some((r) => rights.includes(r)) }),
}))

import OfferLettersPage from './OfferLettersPage'

function show() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}><MemoryRouter><OfferLettersPage /></MemoryRouter></QueryClientProvider>)
}

beforeEach(() => { sent.length = 0; signed = false; rights = ['letters.view', 'letters.manage'] })

describe('Offer Letters', () => {
  it('lists the kinds of letter and the letters made', async () => {
    show()
    expect(await screen.findByRole('button', { name: /Experience Certificate/ })).toBeInTheDocument()
    expect(screen.getByText('Ravi Kumar')).toBeInTheDocument()
    expect(screen.queryByText('YI/HR/OL/2026/001')).not.toBeInTheDocument()
    expect(screen.getByText('Not sent')).toBeInTheDocument()
  })

  it('writes the wording from the name typed and saves the letter', async () => {
    show()
    await userEvent.click(await screen.findByRole('button', { name: /New letter/ }))
    const dialog = await screen.findByRole('dialog')
    await userEvent.type(within(dialog).getByLabelText('Name of the employee'), 'Asha Rao')
    await userEvent.type(within(dialog).getByLabelText('Designation'), 'Site Engineer')
    await userEvent.type(within(dialog).getByLabelText('Mobile number'), '+91 8877442279')
    expect(within(dialog).queryByLabelText('Address')).not.toBeInTheDocument()
    await waitFor(() => expect((within(dialog).getByLabelText('Wording') as HTMLTextAreaElement).value).toBe('Dear Asha Rao'), { timeout: 3000 })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Save letter' }))
    await waitFor(() => expect(sent.find((s) => s.url === '/api/hr-letters')?.body).toMatchObject({
      kind: 'offer', fields: { name: 'Asha Rao', designation: 'Site Engineer', mobile: '+91 8877442279' }, body: 'Dear Asha Rao', signatory_title: 'HR Manager',
    }))
  })

  it('will not send a letter without the signature', async () => {
    show()
    await userEvent.click(await screen.findByRole('button', { name: /Email/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Upload the signed letter to send it.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: /Send email/ })).toBeDisabled()
    expect(sent.find((s) => s.url.endsWith('/send'))).toBeUndefined()
  })

  it('emails a signed letter to the address on it', async () => {
    signed = true
    show()
    await userEvent.click(await screen.findByRole('button', { name: /Email/ }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByLabelText('Send to')).toHaveValue('ravi@example.com')
    await userEvent.click(within(dialog).getByRole('button', { name: /Send email/ }))
    await waitFor(() => expect(sent).toContainEqual({ url: '/api/hr-letters/4/send', body: { email: 'ravi@example.com', message: '' } }))
  })

  it('opens the letters read only without the right to change or send them', async () => {
    rights = ['letters.view']
    signed = true
    show()
    expect(await screen.findByText('Ravi Kumar')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /PDF of the letter for Ravi Kumar/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /signed letter for Ravi Kumar/ })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /New letter/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Email/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Delete the letter/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /Experience Certificate/ })).toBeDisabled()
  })
})
