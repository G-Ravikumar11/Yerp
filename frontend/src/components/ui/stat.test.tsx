import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

let rights: string[] = []
vi.mock('@/lib/session', () => ({ useSession: () => ({ can: (p: string) => p.split('|').some((x) => rights.includes(x)) }) }))

import { Stat } from './stat'

const mount = (ui: React.ReactNode) => render(<MemoryRouter>{ui}</MemoryRouter>)
beforeEach(() => { rights = [] })

describe('a card at the top of a screen', () => {
  it('is a link to the records behind it, for somebody who may open them', async () => {
    rights = ['money.view', 'bills.view_all']
    mount(<Stat label="Past due" value="5" to="/money/owed?tab=owed&show=overdue" />)
    expect(screen.getByRole('link', { name: /Past due/ })).toHaveAttribute('href', '/money/owed?tab=owed&show=overdue')
    await userEvent.tab()
    expect(screen.getByRole('link')).toHaveFocus()
  })

  it('is left plain for somebody who may not', () => {
    rights = ['money.view']
    mount(<Stat label="Past due" value="5" to="/money/owed" />)
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText('Past due')).toBeInTheDocument()
  })

  it('is a button that says when it is the one chosen, pressed with the keyboard too', async () => {
    const press = vi.fn()
    mount(<Stat label="Absent" value="18" onClick={press} active />)
    const card = screen.getByRole('button', { name: /Absent/, pressed: true })
    card.focus()
    await userEvent.keyboard('{Enter}')
    expect(press).toHaveBeenCalledTimes(1)
  })

  it('is neither when nothing is behind it', () => {
    mount(<Stat label="Attendance rate" value="90%" />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
  })
})
