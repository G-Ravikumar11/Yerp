import { describe, expect, it } from 'vitest'
import type { ApprovalKind, OrgChart, OrgPerson } from '@/api/orgChart'
import { below, buildTree, columns, daysSince, findNode, keep, lineAbove, openTo, papersOf, pathsTo, search, sitesText, waNumber, walk } from './tree'

const person = (id: number, name: string, parent: number | null, more: Partial<OrgPerson> = {}): OrgPerson => ({
  id, code: `EMP-${id}`, name, title: 'Engineer', role: '', role_label: '', level: '', level_label: '', department_id: null, department: '', access: 'staff', access_label: 'Staff', rank: 1,
  status: 'active', can_sign_in: true, reports_to: parent, parent, site_ids: [], works_on: null, flags: [], suggested: null, vacant_boss: '', phone: '', email: '', today: '', ...more,
})
const chart: OrgChart = {
  master: { name: 'The Master', company: 'Co', own_ids: [] }, gaps: [], departments: [{ id: 1, name: 'Stores', color: '' }], designations: [], total_employees: 6,
  people: [
    person(1, 'Head', null, { rank: 5 }), person(2, 'Manager', 1, { rank: 3, site_ids: [7], works_on: [7] }), person(3, 'Zed', 2, { site_ids: [7], works_on: [7] }),
    person(4, 'Amy', 2, { department: 'Stores', department_id: 1 }), person(5, 'Loose', null, { flags: ['no_manager'], vacant_boss: 'lead' }), person(6, 'Under loose', 5),
  ],
  sites: [{ id: 7, number: 'J1', name: 'Tower', status: 'in_progress', live: true, manager_id: null, manager_left: false }],
  vacant: [{ code: 'lead', label: 'Lead', level: 'L6', department: '', above: 'Head', people: [5] }],
}
const drawn = (nodes: ReturnType<typeof buildTree>) => { const out: string[] = []; walk(nodes, (n, d) => out.push(`${'-'.repeat(d)}${n.person?.name ?? `(${n.post!.label})`}${n.faint ? '*' : ''}`)); return out }

describe('the tree', () => {
  it('hangs everybody once, by standing then name, and those with no manager from the empty post above them', () => {
    expect(drawn(buildTree(chart))).toEqual(['Head', '-Manager', '--Amy', '--Zed', '(Lead)', '-Loose', '--Under loose'])
  })
  it('draws one site with the managers above it faintly', () => {
    expect(drawn(buildTree(chart, new Set([2, 3])))).toEqual(['Head*', '-Manager', '--Zed'])
  })
  it('knows who is under and above somebody', () => {
    expect([...below(chart.people, 1)].sort()).toEqual([2, 3, 4])
    expect(lineAbove(chart.people, 3).map((p) => p.name)).toEqual(['Manager', 'Head'])
  })
  it('does not go round for ever if the records do', () => {
    const round = [person(1, 'A', 2), person(2, 'B', 1)]
    expect(below(round, 1).size).toBe(2)
    expect(lineAbove(round, 1)).toHaveLength(2)
  })
  it('opens to a depth, and opens the way to what a search finds', () => {
    const nodes = buildTree(chart)
    expect([...openTo(nodes, 1)]).toEqual(['p1', 'v:lead'])
    expect([...pathsTo(nodes, new Set([3]))].sort()).toEqual(['p1', 'p2'])
  })
  it('finds people by any of their words, a site too', () => {
    const nodes = buildTree(chart)
    expect(search(chart, nodes, 'amy stores')).toEqual([4])
    expect(search(chart, nodes, 'tower')).toEqual([2, 3])
    expect(search(chart, nodes, '  ')).toEqual([])
  })
  it('says which sites somebody works on', () => {
    expect(sitesText(chart.people[0]!, chart)).toBe('Every site')
    expect(sitesText(chart.people[1]!, chart)).toBe('J1 Tower')
  })
  it('keeps a department, those in none, and a site', () => {
    expect([...keep(chart, '1', '')!]).toEqual([4])
    expect(keep(chart, 'none', '')!.size).toBe(5)
    expect([...keep(chart, '', '7')!]).toEqual([2, 3])
    expect(keep(chart, '', '')).toBeUndefined()
  })
  it('finds one person with their team', () => expect(drawn([findNode(buildTree(chart), 2)!])).toEqual(['Manager', '-Amy', '-Zed']))
  it('counts days by the calendar, and writes a number as WhatsApp wants it', () => {
    expect(daysSince('2026-12-30 23:59:00', new Date(2027, 0, 2, 0, 5))).toBe(3)
    expect([waNumber('98480 12345'), waNumber('+91 98480-12345'), waNumber('098480 12345'), waNumber('1234')]).toEqual(['919848012345', '919848012345', '919848012345', ''])
  })
  it('stands people in columns of six', () => expect(columns([1, 2, 3, 4, 5, 6, 7]).map((c) => c.length)).toEqual([6, 1]))
  it('reads what a person sends and signs off the routes', () => {
    const kind = { kind: 'po', label: 'Purchase order', routes: [{ raised_by: [3], steps: [{ people: [2], master: false, note: '' }, { people: [], master: true, note: '' }] }] } as unknown as ApprovalKind
    expect(papersOf([kind], 3).sends[0]!.steps).toHaveLength(2)
    expect(papersOf([kind], 2)).toMatchObject({ sends: [], signs: [{ kind: 'po' }] })
  })
})
