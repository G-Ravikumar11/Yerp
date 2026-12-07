import { describe, expect, it } from 'vitest'
import type { BudgetItem, CostKind } from '@/api/budgeting'
import { kindOf, pasteBudget } from './budgetPaste'

const blank = (kind: CostKind): BudgetItem => ({ kind, description: '', uom: '', coefficient: 1, rate: 0, item_code: '', wastage_percent: 0 })
const start = () => [blank('MATERIAL'), blank('LABOUR')]

describe('pasting rows from Excel into a budget line', () => {
  it('spreads one copied row across the boxes from the one pasted into', () => {
    const r = pasteBudget(start(), 0, 'description', 'Cement\tbag\t0.4\t380\t2\r\n', blank)!
    expect(r.lines).toBe(1)
    expect(r.items[0]).toMatchObject({ kind: 'MATERIAL', description: 'Cement', uom: 'bag', coefficient: 0.4, rate: 380, wastage_percent: 2 })
    expect(r.items[1]).toEqual(blank('LABOUR'))
  })

  it('fills the lines below and adds lines where there are none', () => {
    const r = pasteBudget(start(), 0, 'kind', 'Material\tSand\tcum\t0.45\t1,800\nLabour\tMason\tday\t0.1\t900\nPlant\tMixer hire\thr\t0.2\t₹ 350\n', blank)!
    expect(r.lines).toBe(3)
    expect(r.items).toHaveLength(3)
    expect(r.items.map((i) => [i.kind, i.description, i.rate])).toEqual([['MATERIAL', 'Sand', 1800], ['LABOUR', 'Mason', 900], ['OTHER', 'Mixer hire', 350]])
  })

  it('drops the serial number in front and does not take the amount at the end as wastage', () => {
    const r = pasteBudget(start(), 0, 'description', '1\tCement\tbag\t0.4\t380\t152\n2\tSteel\tkg\t1.05\t62\t65.1\n', blank)!
    expect(r.items[0]).toMatchObject({ description: 'Cement', uom: 'bag', coefficient: 0.4, rate: 380, wastage_percent: 0 })
    expect(r.items[1]).toMatchObject({ kind: 'LABOUR', description: 'Steel', coefficient: 1.05, rate: 62, wastage_percent: 0 })
  })

  it('puts a type pasted into What in Type, and skips a heading row', () => {
    const r = pasteBudget(start(), 0, 'description', 'Type\tDescription\tUnit\tQty\tRate\nLabour\tHelper\tday\t0.2\t650\n', blank)!
    expect(r.lines).toBe(1)
    expect(r.items[0]).toMatchObject({ kind: 'LABOUR', description: 'Helper', uom: 'day', coefficient: 0.2, rate: 650 })
  })

  it('pasted into Qty, fills Qty, Rate and Wastage', () => {
    const r = pasteBudget(start(), 0, 'coefficient', '0.5\t400\t3%', blank)!
    expect(r.items[0]).toMatchObject({ coefficient: 0.5, rate: 400, wastage_percent: 3 })
  })

  it('leaves a single cell to the box itself', () => {
    expect(pasteBudget(start(), 0, 'description', 'Cement', blank)).toBeNull()
    expect(pasteBudget(start(), 0, 'rate', '380\r\n', blank)).toBeNull()
  })

  it('reads the cost types people write', () => {
    expect([kindOf('Material'), kindOf('labor'), kindOf('Plant & other'), kindOf('Machine'), kindOf('Cement')]).toEqual(['MATERIAL', 'LABOUR', 'OTHER', 'OTHER', null])
  })
})
