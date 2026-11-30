import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

let user: { name: string; type: string; teamRole?: string } | null = null
vi.mock('@/lib/session', () => ({ useSession: () => ({ user }) }))

import { PrintedBy } from './PrintedBy'

describe('The name at the foot of a printed screen', () => {
  it('is only on paper, and names the person', () => {
    user = { name: 'Anil Kumar', type: 'employee' }
    render(<PrintedBy />)
    const line = screen.getByText('Prepared by: Anil Kumar')
    expect(line.className).toContain('hidden')
    expect(line.className).toContain('print:block')
  })
  it('says when it is the Master, and not for a colleague signed in as the company', () => {
    user = { name: 'Ravikumar', type: 'owner', teamRole: 'owner' }
    const { unmount } = render(<PrintedBy />)
    expect(screen.getByText('Prepared by: Ravikumar (Master)')).toBeInTheDocument()
    unmount()
    user = { name: 'Asha', type: 'owner', teamRole: 'admin' }
    render(<PrintedBy />)
    expect(screen.getByText('Prepared by: Asha')).toBeInTheDocument()
  })
  it('prints nothing when nobody is signed in', () => {
    user = null
    const { container } = render(<PrintedBy />)
    expect(container).toBeEmptyDOMElement()
  })
})
