import { describe, expect, it } from 'vitest'
import { layoutRights } from './portals'

const p = (key: string, area: string, section: string, label = key) => ({ key, label, group: 'g', area, section })

describe('the Access screen lays every right out by area and heading', () => {
  const perms = [p('jobs.lock', 'Projects', 'Project control', 'Job Lock'), p('money.view', 'Money', 'Portal'),
    p('projects.view', 'Projects', 'Portal'), p('site.record', 'Projects', 'Site work', 'Record site work')]
  it('in the menu order, each heading in the order its rights come', () => {
    const out = layoutRights(perms, ['Projects', 'Money'])
    expect(out.map((a) => a.area)).toEqual(['Projects', 'Money'])
    expect(out[0]!.sections.map((s) => s.section)).toEqual(['Project control', 'Portal', 'Site work'])
  })
  it('keeps only what a search names, by right, heading or area', () => {
    expect(layoutRights(perms, [], 'lock').flatMap((a) => a.sections.flatMap((s) => s.rights.map((r) => r.key)))).toEqual(['jobs.lock'])
    expect(layoutRights(perms, [], 'money').map((a) => a.area)).toEqual(['Money'])
  })
})
