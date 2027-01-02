import type { ApprovalKind, OrgChart, OrgPerson, VacantPost } from '@/api/orgChart'

/** One place on the chart: a person, or a post nobody holds with the people who would answer to it. */
export type OrgNode =
  | { key: string; person: OrgPerson; post?: undefined; children: OrgNode[]; faint?: boolean }
  | { key: string; post: VacantPost; person?: undefined; children: OrgNode[]; faint?: boolean }

export const FLAG_TEXT: Record<string, string> = {
  no_manager: 'No manager set', manager_left: 'Manager has left', loop: 'Reports in a circle', no_designation: 'No designation', no_department: 'No department',
}

export const personKey = (id: number) => `p${id}`
export const postKey = (code: string) => `v:${code}`

const byStanding = (a: OrgPerson, b: OrgPerson) => b.rank - a.rank || a.name.localeCompare(b.name)

/**
 * The tree under the Master. Somebody with no manager whose post above is empty hangs from that empty post, so the
 * gap is seen where it is. `only` draws one site: its people, with whoever is above them shown faintly to join them up.
 */
export function buildTree(chart: OrgChart, only?: Set<number>): OrgNode[] {
  const byId = new Map(chart.people.map((p) => [p.id, p]))
  const shown = new Set<number>()
  for (const p of chart.people) {
    if (only && !only.has(p.id)) continue
    for (let at: OrgPerson | undefined = p; at && !shown.has(at.id); at = at.parent === null ? undefined : byId.get(at.parent)) shown.add(at.id)
  }
  const under = new Map<number | null, OrgPerson[]>()
  for (const p of chart.people) if (shown.has(p.id)) under.set(p.parent, [...(under.get(p.parent) ?? []), p])
  const node = (p: OrgPerson): OrgNode => ({ key: personKey(p.id), person: p, faint: !!only && !only.has(p.id), children: (under.get(p.id) ?? []).sort(byStanding).map(node) })
  const top = (under.get(null) ?? []).sort(byStanding)
  const posts = chart.vacant.map((v) => ({ v, people: top.filter((p) => p.vacant_boss === v.code) })).filter((x) => x.people.length)
  const placed = new Set(posts.flatMap((x) => x.people.map((p) => p.id)))
  return [
    ...top.filter((p) => !placed.has(p.id)).map(node),
    ...posts.map(({ v, people }): OrgNode => ({ key: postKey(v.code), post: v, children: people.map(node) })),
  ]
}

export function walk(nodes: OrgNode[], visit: (n: OrgNode, depth: number) => void, depth = 0) {
  for (const n of nodes) {
    visit(n, depth)
    walk(n.children, visit, depth + 1)
  }
}

/** The places that have somebody under them, down to `depth` levels - what is open when the chart is first shown. */
export function openTo(nodes: OrgNode[], depth: number): Set<string> {
  const out = new Set<string>()
  walk(nodes, (n, d) => { if (n.children.length && d < depth) out.add(n.key) })
  return out
}

/** Everybody under this person, however far down. */
export function below(people: OrgPerson[], id: number): Set<number> {
  const out = new Set<number>()
  const next = [id]
  while (next.length) {
    const at = next.pop()!
    for (const p of people) if (p.parent === at && !out.has(p.id)) { out.add(p.id); next.push(p.id) }
  }
  return out
}

/** Their manager, and the manager above, up to whoever answers to the Master. */
export function lineAbove(people: OrgPerson[], id: number): OrgPerson[] {
  const byId = new Map(people.map((p) => [p.id, p]))
  const out: OrgPerson[] = []
  for (let at = byId.get(byId.get(id)?.parent ?? 0); at && !out.includes(at); at = byId.get(at.parent ?? 0)) out.push(at)
  return out
}

/** The people a search finds, by name, code, designation, department, access level or site, in the order the chart draws them. */
export function search(chart: OrgChart, nodes: OrgNode[], query: string): number[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (!words.length) return []
  const site = new Map(chart.sites.map((s) => [s.id, `${s.number} ${s.name}`]))
  const out: number[] = []
  walk(nodes, ({ person: p }) => {
    if (!p) return
    const text = [p.name, p.code, p.title, p.role_label, p.level_label, p.department, p.access_label, ...p.site_ids.map((s) => site.get(s) ?? '')].join(' ').toLowerCase()
    if (words.every((w) => text.includes(w))) out.push(p.id)
  })
  return out
}

/** The places to open so that these people are on screen. */
export function pathsTo(nodes: OrgNode[], ids: Set<number>): Set<string> {
  const out = new Set<string>()
  const look = (n: OrgNode): boolean => {
    const inside = n.children.map(look).some(Boolean)
    if (inside) out.add(n.key)
    return inside || (!!n.person && ids.has(n.person.id))
  }
  nodes.forEach(look)
  return out
}

/** People with nobody shown under them stand in short columns rather than one very wide row. */
export const COLUMN = 6
export function columns<T>(list: T[], size = COLUMN): T[][] {
  const out: T[][] = []
  for (let i = 0; i < list.length; i += size) out.push(list.slice(i, i + size))
  return out
}

export interface PersonPapers { sends: { kind: ApprovalKind; steps: ApprovalKind['routes'][number]['steps'] }[]; signs: ApprovalKind[] }
/** What this person sends for approval and to whom, and what comes to them to approve. */
export function papersOf(kinds: ApprovalKind[], id: number): PersonPapers {
  const sends: PersonPapers['sends'] = []
  const signs: ApprovalKind[] = []
  for (const kind of kinds) {
    const route = kind.routes.find((r) => r.raised_by.includes(id))
    if (route) sends.push({ kind, steps: route.steps })
    if (kind.routes.some((r) => r.steps.some((s) => s.people.includes(id)))) signs.push(kind)
  }
  return { sends, signs }
}

/** What is still to be set for somebody: the chart needs a manager, a designation and a department. */
export const missing = (p: OrgPerson) => p.flags.length > 0

/** The people a filter keeps: a department ('none' for those in none, 'ho' and 'site' for head office and the rest) and a site they are put on. */
export function keep(chart: OrgChart, dept: string, site: string): Set<number> | undefined {
  if (!dept && !site) return undefined
  return new Set(chart.people.filter((p) => (!dept || (dept === 'none' ? !p.department_id : dept === 'ho' ? !!p.head_office : dept === 'site' ? !p.head_office : String(p.department_id) === dept)) && (!site || p.site_ids.includes(Number(site)))).map((p) => p.id))
}

/** One person's place in the tree with everybody under them. */
export function findNode(nodes: OrgNode[], id: number): OrgNode | undefined {
  for (const n of nodes) {
    const hit = n.person?.id === id ? n : findNode(n.children, id)
    if (hit) return hit
  }
  return undefined
}

/** Whole days from a date (YYYY-MM-DD) to today. */
export const daysSince = (day: string, now = new Date()) => Math.max(0, Math.round((Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.parse(day.slice(0, 10) + 'T00:00:00Z')) / 86_400_000))

/** A phone number as WhatsApp wants it: digits, with India's code when none was typed. */
export const waNumber = (phone: string) => { const d = phone.replace(/\D/g, '').replace(/^0+/, ''); return d.length === 10 ? `91${d}` : d.length > 10 ? d : '' }

export const siteName = (s: { number: string; name: string }) => [s.number, s.name].filter(Boolean).join(' ')
/** "Posted" is HR's; "every site" is somebody put on none, or whose access covers all of them. */
export const sitesText = (p: OrgPerson, chart: OrgChart): string => {
  if (p.works_on === null) return 'Every site'
  const names = chart.sites.filter((s) => p.works_on!.includes(s.id)).map(siteName)
  return names.length > 2 ? `${names.length} sites` : names.join(', ') || 'No site'
}
