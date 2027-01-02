import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ChevronDown, ChevronRight, Crown, TriangleAlert, UserRoundX } from 'lucide-react'
import type { OrgPerson } from '@/api/orgChart'
import { initials } from '@/lib/session'
import { cn } from '@/lib/utils'
import { columns, FLAG_TEXT, type OrgNode } from './tree'

/** What matters for the line itself; a missing department is listed under Gaps rather than on every card. */
const ON_CARD = ['loop', 'manager_left', 'no_manager'] as const

const TODAY = { in: ['bg-success', 'At work now'], done: ['bg-info', 'Worked today, gone home'], leave: ['bg-warning', 'On leave today'] } as const

export interface TreeProps {
  nodes: OrgNode[]
  /** The head of the chart: the Master, by name. */
  master: { name: string; company: string }
  mode: 'chart' | 'list'
  open: Set<string>
  onToggle: (key: string) => void
  onPerson: (id: number) => void
  waiting?: Record<string, number>
  /** Each department's colour, for the edge of a card. */
  colors?: Map<number, string>
  /** Somebody's team on its own: the Master is not drawn above it. */
  team?: boolean
  /** Given when an empty post can be filled from here. */
  onPost?: (code: string) => void
  /** People a search found, and the one it is on now. */
  found?: Set<number>
  at?: number
  /** Given when people may be dragged onto a new manager (null: the Master). `may` says whether this drop makes sense. */
  drag?: { may: (person: number, onto: number | null) => boolean; drop: (person: number, onto: number | null) => void }
}
type Ctx = TreeProps & { held: number | null; setHeld: (id: number | null) => void }

const count = (n: OrgNode): number => n.children.reduce((sum, c) => sum + (c.person ? 1 : 0) + count(c), 0)

/** The chart itself: boxes joined by lines on a wide screen, an indented list on a phone. The same people, the same order. */
export function OrgTree(props: TreeProps) {
  const [held, setHeld] = useState<number | null>(null)
  const root = useRef<HTMLDivElement>(null)
  // A chart wider than its box starts with the Master in the middle, not at its left edge.
  useLayoutEffect(() => {
    const box = root.current?.closest('[data-chart-box]')
    if (box) box.scrollLeft = (box.scrollWidth - box.clientWidth) / 2
  }, [props.mode])
  const c: Ctx = { ...props, held, setHeld }
  const list = props.mode === 'list'
  const head = (
    <DropZone c={c} onto={null} className={list ? 'w-full' : 'w-60'}>
      <div className="flex items-center gap-3 rounded-lg border border-primary/40 bg-primary-soft px-3.5 py-3 text-left">
        <span className="grid size-10 shrink-0 place-items-center rounded-full bg-primary text-primary-foreground"><Crown className="size-5" aria-hidden /></span>
        <span className="min-w-0">
          <span className="block truncate font-semibold">{props.master.name}</span>
          <span className="block text-[12.5px] text-muted-foreground">Master</span>
        </span>
        <Waiting n={props.waiting?.['0']} />
      </div>
    </DropZone>
  )
  if (list) return <div>{!props.team && head}<ul className="oc-list" aria-label="Reporting line">{props.nodes.map((n) => <Item key={n.key} n={n} c={c} />)}</ul></div>
  return (
    <div ref={root} className={cn('oc-root', props.team && 'oc-team')}>
      {!props.team && head}
      <Kids nodes={props.nodes} c={c} label="Reporting line" />
    </div>
  )
}

function Kids({ nodes, c, label }: { nodes: OrgNode[]; c: Ctx; label?: string }) {
  if (!nodes.length) return null
  const branches = nodes.filter((n) => n.children.length)
  const ends = nodes.filter((n) => !n.children.length)
  return (
    <ul className="oc-kids" aria-label={label}>
      {branches.map((n) => <Item key={n.key} n={n} c={c} />)}
      {ends.length === 1 ? <Item n={ends[0]!} c={c} />
        : columns(ends).map((col) => <li key={col[0]!.key} className="oc-col"><ul className="oc-stack">{col.map((n) => <Item key={n.key} n={n} c={c} />)}</ul></li>)}
    </ul>
  )
}

function Item({ n, c }: { n: OrgNode; c: Ctx }) {
  const isOpen = c.open.has(n.key)
  const list = c.mode === 'list'
  const toggle = n.children.length > 0 && (
    <button type="button" aria-expanded={isOpen} onClick={() => c.onToggle(n.key)}
      aria-label={`${isOpen ? 'Hide' : 'Show'} the ${count(n)} under ${n.person?.name ?? n.post!.label}`}
      className={cn('grid place-items-center text-muted-foreground transition-colors hover:text-foreground',
        list ? 'size-10 shrink-0 rounded-md hover:bg-accent' : 'absolute -bottom-3 left-1/2 z-10 h-6 min-w-11 -translate-x-1/2 grid-flow-col gap-0.5 rounded-full border border-border bg-popover px-2 text-xs shadow-xs')}>
      {list ? (isOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />)
        : <><span className="tabular">{count(n)}</span>{isOpen ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}</>}
    </button>
  )
  return (
    <li className="oc-li">
      <div className={list ? 'flex items-center gap-1' : 'relative w-52'}>
        {list && (toggle || <span className="w-10 shrink-0" />)}
        {n.person ? <Card p={n.person} faint={n.faint} c={c} /> : <EmptyPost n={n} onPost={c.onPost} />}
        {!list && toggle}
      </div>
      {isOpen && (list ? <ul>{n.children.map((k) => <Item key={k.key} n={k} c={c} />)}</ul> : <Kids nodes={n.children} c={c} />)}
    </li>
  )
}

function EmptyPost({ n, onPost }: { n: OrgNode; onPost?: (code: string) => void }) {
  const Box = onPost ? 'button' : 'div'
  return (
    <Box {...(onPost ? { type: 'button' as const, onClick: () => onPost(n.post!.code) } : {})} className={cn('flex w-full min-w-0 items-center gap-2.5 rounded-lg border border-dashed border-warning/60 bg-warning-soft/40 px-3 py-2.5 text-left', onPost && 'transition-colors hover:border-warning')}>
      <UserRoundX className="size-5 shrink-0 text-warning" aria-hidden />
      <span className="min-w-0">
        <span className="block text-sm font-medium leading-snug">{n.post!.label}</span>
        <span className="block text-[12px] text-muted-foreground">{onPost ? 'Vacant. Choose somebody for it' : 'Vacant: nobody holds this post'}</span>
      </span>
    </Box>
  )
}

function Waiting({ n }: { n?: number }) {
  return n ? <span className="tabular ml-auto shrink-0 rounded-full bg-info-soft px-2 py-0.5 text-[11.5px] font-medium text-info" title={`${n} waiting for their approval`}>{n} waiting</span> : null
}

function DropZone({ c, onto, className, children }: { c: Ctx; onto: number | null; className?: string; children: React.ReactNode }) {
  const [over, setOver] = useState(false)
  const may = c.held !== null && !!c.drag?.may(c.held, onto)
  return (
    <div className={cn('rounded-lg transition-shadow', className, may && over && 'ring-4 ring-primary/40')}
      onDragOver={(e) => { if (may) { e.preventDefault(); setOver(true) } }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { setOver(false); if (may) { e.preventDefault(); c.drag!.drop(c.held!, onto); c.setHeld(null) } }}>
      {children}
    </div>
  )
}

function Card({ p, faint, c }: { p: OrgPerson; faint?: boolean; c: Ctx }) {
  const ref = useRef<HTMLButtonElement>(null)
  const here = c.at === p.id
  const hit = c.found?.has(p.id)
  useEffect(() => { if (here) ref.current?.scrollIntoView?.({ block: 'center', inline: 'center', behavior: 'smooth' }) }, [here])
  const flag = ON_CARD.find((f) => p.flags.includes(f))
  const drags = !!c.drag && c.mode === 'chart'
  return (
    <DropZone c={c} onto={p.id} className="w-full min-w-0">
      <button ref={ref} type="button" onClick={() => c.onPerson(p.id)} aria-label={`${p.name}, ${p.title || 'no designation'}. Open details`}
        draggable={drags} onDragStart={drags ? (e) => { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', String(p.id)); c.setHeld(p.id) } : undefined} onDragEnd={drags ? () => c.setHeld(null) : undefined}
        style={p.department_id && c.colors?.get(p.department_id) ? { borderLeft: `4px solid ${c.colors.get(p.department_id)}` } : undefined}
        className={cn('w-full rounded-lg border bg-card px-3 py-2.5 text-left shadow-xs transition-[border-color,opacity] hover:border-primary/60',
          flag ? 'border-warning/60' : 'border-border', c.found && !hit && 'opacity-40', faint && 'border-dashed border-muted-foreground/60 bg-transparent shadow-none', hit && 'border-primary', here && 'ring-4 ring-primary/30', c.held === p.id && 'opacity-50')}>
        <span className="flex items-center gap-2.5">
          <span className={cn('relative grid size-9 shrink-0 place-items-center rounded-full text-[13px] font-semibold', faint ? 'bg-muted text-muted-foreground' : 'bg-primary-soft text-primary')}>
            <span aria-hidden>{initials(p.name)}</span>
            {p.today && <span role="img" aria-label={TODAY[p.today][1]} title={TODAY[p.today][1]} className={cn('absolute -bottom-0.5 -right-0.5 size-3 rounded-full border-2 border-card', TODAY[p.today][0])} />}
          </span>
          <span className="min-w-0 flex-1">
            <span className="flex items-center gap-1.5"><span className="truncate text-sm font-semibold leading-snug">{p.name}</span>{p.head_office && <span className="shrink-0 rounded bg-primary-soft px-1 text-[10.5px] font-semibold text-primary" title="Head office">HO</span>}</span>
            <span className={cn('block truncate text-[12.5px]', p.title ? 'text-foreground/80' : 'text-warning')}>{p.title || 'No designation'}</span>
          </span>
          {c.mode === 'list' && <Waiting n={c.waiting?.[p.id]} />}
        </span>
        {(p.department || flag || (c.mode === 'chart' && c.waiting?.[p.id])) && (
          <span className="mt-1.5 flex min-h-5 items-center gap-1.5 text-[12px] text-muted-foreground">
            {flag ? <span className="inline-flex items-center gap-1 text-warning"><TriangleAlert className="size-3.5" aria-hidden />{FLAG_TEXT[flag]}</span> : <span className="truncate">{p.department}</span>}
            {c.mode === 'chart' && <Waiting n={c.waiting?.[p.id]} />}
          </span>
        )}
      </button>
    </DropZone>
  )
}
