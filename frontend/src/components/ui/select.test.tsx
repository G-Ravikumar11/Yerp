import { useState } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Select } from './select'

const PEOPLE = ['Ravi Kumar', 'Sita Devi', 'Ravi Teja', 'Anil Rao', 'Kiran Babu', 'Latha Reddy', 'Mohan Das', 'Naveen Goud'].map((label, i) => ({ value: i + 1, label }))

function Form({ people = PEOPLE, chosen }: { people?: typeof PEOPLE; chosen?: (v: string) => void }) {
  const [v, setV] = useState('')
  return <Select aria-label="Employee" placeholder="Choose" value={v} options={people} onChange={(e) => { setV(e.target.value); chosen?.(e.target.value) }} />
}

beforeEach(() => { HTMLElement.prototype.showPopover = vi.fn() })
afterEach(() => { delete (HTMLElement.prototype as Partial<HTMLElement>).showPopover })
const openIt = (c: HTMLElement) => fireEvent.click(c.querySelector('[data-select-open]')!)
const names = () => screen.getAllByRole('option', { hidden: true }).filter((o) => o.tagName === 'DIV').map((o) => o.textContent)

it('a long list is searched by any part of a name, and the choice reaches the form', () => {
  const chosen = vi.fn()
  const { container } = render(<Form chosen={chosen} />)
  openIt(container)
  const search = container.querySelector('input')!
  fireEvent.change(search, { target: { value: 'ravi' } })
  expect(names()).toEqual(['Ravi Kumar', 'Ravi Teja'])
  fireEvent.change(search, { target: { value: 'teja ravi' } })
  fireEvent.keyDown(search, { key: 'Enter' })
  expect(chosen).toHaveBeenCalledExactlyOnceWith('3')
  expect(container.querySelector('select')!.value).toBe('3')
  expect(container.querySelector('input')).toBeNull()
})

it('typing on the closed box starts the search; Esc leaves the choice as it was', () => {
  const chosen = vi.fn()
  const { container } = render(<Form chosen={chosen} />)
  fireEvent.keyDown(container.querySelector('select')!, { key: 's' })
  expect(container.querySelector('input')!.value).toBe('s')
  fireEvent.keyDown(container.querySelector('input')!, { key: 'Escape' })
  expect(container.querySelector('input')).toBeNull()
  expect(chosen).not.toHaveBeenCalled()
})

it('a short list stays the plain one', () => {
  const { container } = render(<Form people={PEOPLE.slice(0, 3)} />)
  expect(container.querySelector('[data-select-open]')).toBeNull()
})
