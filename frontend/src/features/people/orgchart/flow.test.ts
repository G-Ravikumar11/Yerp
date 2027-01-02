import { describe, expect, it } from 'vitest'
import { flowFor, pull, shift } from './flow'

describe('pulling an arrow', () => {
  const s = ['pm', 'ho_qs', 'ho_coordinator']
  it('leaves out those it passes over', () => {
    expect(pull(s, 0, 'ho_coordinator')).toEqual(['pm', 'ho_coordinator'])
    expect(pull(s, -1, 'ho_qs')).toEqual(['ho_qs', 'ho_coordinator'])
  })
  it('brings somebody new, or from earlier, in after it', () => {
    expect(pull(s, 0, 9)).toEqual(['pm', 9, 'ho_qs', 'ho_coordinator'])
    expect(pull(s, 2, 'pm')).toEqual(['ho_qs', 'ho_coordinator', 'pm'])
    expect(pull(s, 1, 'pm')).toEqual(['ho_qs', 'pm', 'ho_coordinator'])
  })
  it('ends at the Master, and to itself does nothing', () => {
    expect(pull(s, 0, 'master')).toEqual(['pm'])
    expect(pull(s, 1, 'ho_qs')).toEqual(s)
  })
  it('moves one place, and not past the ends', () => {
    expect(shift(s, 1, -1)).toEqual(['ho_qs', 'pm', 'ho_coordinator'])
    expect(shift(s, 0, -1)).toEqual(s)
  })
  it('finds the closest workflow', () => {
    const all = { kind: '', sender: 0, steps: ['pm'] }, his = { kind: '', sender: 4, steps: [5] }
    expect(flowFor([all, his], 'bill', 4)).toEqual({ own: undefined, applies: his })
    expect(flowFor([all, his], '', 0)).toEqual({ own: all, applies: all })
    expect(flowFor([all, his], 'project_budget', 4)).toEqual({ own: undefined, applies: undefined })
    expect(flowFor([], 'bill', 4).applies).toBeUndefined()
  })
})
