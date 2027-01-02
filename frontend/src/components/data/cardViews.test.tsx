import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Stat } from '@/components/ui'
import { useCardViews, useTabParam } from './cardViews'

interface Row { name: string; late: boolean }
const ROWS: Row[] = [{ name: 'Asha', late: true }, { name: 'Ben', late: false }, { name: 'Chitra', late: true }]
const reset = vi.fn()

function Page() {
  const cards = useCardViews({ late: { label: 'Late', test: (r: Row) => r.late } }, reset)
  const [tab, setTab] = useTabParam(['one', 'two'] as const, 'one')
  return (
    <>
      <p data-testid="at">{useLocation().search}</p>
      <p>tab {tab}</p>
      <button type="button" onClick={() => setTab('two')}>Second tab</button>
      <Stat label="Everybody" value={3} {...cards.all()} />
      <Stat label="Late" value={2} {...cards.card('late', { tab: 'two' })} />
      {cards.note}
      <ul>{cards.of(ROWS).map((r) => <li key={r.name}>{r.name}</li>)}</ul>
    </>
  )
}
const open = (url: string) => {
  const router = createMemoryRouter([{ path: '/', element: <Page /> }], { initialEntries: [url] })
  render(<RouterProvider router={router} />)
  return router
}
const names = () => screen.getAllByRole('listitem').map((x) => x.textContent)

describe('cards that open their rows', () => {
  it('shows exactly the rows counted, in the address, with the search taken off; Back brings the rest back', async () => {
    const router = open('/?site=7')
    expect(names()).toEqual(['Asha', 'Ben', 'Chitra'])
    await userEvent.click(screen.getByRole('button', { name: /^Late/ }))
    expect(names()).toEqual(['Asha', 'Chitra'])
    expect(reset).toHaveBeenCalledTimes(1)
    expect(screen.getByTestId('at')).toHaveTextContent('?site=7&tab=two&show=late')
    expect(screen.getByText('tab two')).toBeInTheDocument()
    await router.navigate(-1)
    expect(await screen.findByText('Ben')).toBeInTheDocument()
    expect(screen.getByTestId('at')).toHaveTextContent('?site=7')
  })

  it('opens from a link or a refresh, and lets go by the card again, the note or the whole-list card', async () => {
    open('/?show=late')
    expect(names()).toEqual(['Asha', 'Chitra'])
    await userEvent.click(screen.getByRole('button', { name: /^Late/, pressed: true }))
    expect(names()).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: /^Late/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Show all, not only Late' }))
    expect(names()).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: /^Late/ }))
    await userEvent.click(screen.getByRole('button', { name: /^Everybody/ }))
    expect(names()).toHaveLength(3)
  })

  it('ignores what it does not know, and a tab changed by hand drops the card', async () => {
    open('/?show=constructor')
    expect(names()).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: /^Late/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Second tab' }))
    expect(names()).toHaveLength(3)
  })
})
