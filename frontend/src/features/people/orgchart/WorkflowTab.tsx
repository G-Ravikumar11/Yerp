import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Crown, Plus, Send, TriangleAlert, X } from 'lucide-react'
import { Button, Card, ConfirmDialog, Field, Modal, Select, Skeleton } from '@/components/ui'
import { orgKeys, saveFlow, useFlows, type Flows, type FlowStep, type OrgChart } from '@/api/orgChart'
import { useAction } from '@/lib/mutate'
import { cn } from '@/lib/utils'
import { BUDGET, flowFor, pull, shift, type Target } from './flow'

const same = (a: FlowStep[], b: FlowStep[]) => a.length === b.length && a.every((s, i) => s === b[i])

/** Who signs, drawn as boxes and arrows. Pull an arrow to another box and the papers go that way. */
export function WorkflowTab({ chart, canDraw, onRoutes }: { chart: OrgChart; canDraw: boolean; onRoutes: () => void }) {
  const q = useFlows()
  const [kind, setKind] = useState('')
  const [sender, setSender] = useState(0)
  if (q.isPending) return <Skeleton className="h-72 w-full" />
  if (!q.data) return <p role="alert" className="text-sm text-danger">Could not read the workflows. <Button variant="link" onClick={() => void q.refetch()}>Try again</Button></p>
  const d = q.data
  const nameOf = (id: number) => chart.people.find((p) => p.id === id)?.name ?? 'Somebody who has left'
  const label = (s: FlowStep) => (typeof s === 'number' ? nameOf(s) : d.posts.find((p) => p.code === s)?.label ?? s)
  const paper = (k: string) => d.kinds.find((x) => x.kind === k)?.label ?? 'Every paper except budgets'
  return (
    <div className="grid grid-cols-1 gap-5">
      <div className="grid gap-3 sm:grid-cols-2 lg:max-w-2xl">
        <Field label="Paper" htmlFor="oc-flow-kind"><Select id="oc-flow-kind" value={kind} onChange={(e) => setKind(e.target.value)} placeholder="Every paper except budgets" options={d.kinds.map((k) => ({ value: k.kind, label: k.label }))} /></Field>
        <Field label="Sent by" htmlFor="oc-flow-sender"><Select search id="oc-flow-sender" value={sender || ''} onChange={(e) => setSender(Number(e.target.value))} placeholder="Everybody" options={[...chart.people].sort((a, b) => a.name.localeCompare(b.name)).map((p) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name }))} /></Field>
      </div>
      <Board key={`${kind}:${sender}:${JSON.stringify(d.flows)}`} d={d} chart={chart} kind={kind} sender={sender} canDraw={canDraw} label={label} nameOf={nameOf} />
      <section>
        <h2 className="text-base font-semibold">Your workflows</h2>
        {d.flows.length ? (
          <ul className="mt-2 divide-y divide-border rounded-lg border border-border bg-card">
            {d.flows.map((f) => (
              <li key={`${f.kind}:${f.sender}`} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3 text-sm">
                <span className="min-w-0 flex-1"><span className="font-medium">{paper(f.kind)}, sent by {f.sender ? nameOf(f.sender) : 'everybody'}</span><span className="block text-[13px] text-muted-foreground">{f.steps.map(label).join(', then ')}</span></span>
                <Button variant="outline" size="sm" onClick={() => { setKind(f.kind); setSender(f.sender) }}>Open</Button>
              </li>
            ))}
          </ul>
        ) : <p className="mt-1 text-sm text-muted-foreground">None yet: every paper takes the standard order.</p>}
        <p className="mt-3 max-w-prose text-[13px] text-muted-foreground">One person's own workflow comes before everybody's, and one paper's before every paper's. Somebody who is a step sends to the steps after theirs. A project's budget is drawn on its own: choose Project budget above. <button type="button" className="underline underline-offset-2 hover:text-foreground" onClick={onRoutes}>See who signs each paper now</button></p>
      </section>
    </div>
  )
}

interface BoardProps { d: Flows; chart: OrgChart; kind: string; sender: number; canDraw: boolean; label: (s: FlowStep) => string; nameOf: (id: number) => string }

function Board({ d, chart, kind, sender, canDraw, label, nameOf }: BoardProps) {
  const { own, applies } = flowFor(d.flows, kind, sender)
  // The MD signs a budget last, after the Master: not somebody to put before.
  const md = kind === BUDGET ? d.md : null
  const start = applies?.steps ?? (kind === BUDGET ? d.budget_standard : d.standard)
  const [steps, setSteps] = useState<FlowStep[]>(start)
  const [move, setMove] = useState(true)
  const [adding, setAdding] = useState<number | null>(null)
  const [needs, setNeeds] = useState<string[]>([])
  const [reset, setReset] = useState(false)
  const save = useAction((b: { steps: FlowStep[] | null; give?: boolean }) => saveFlow({ kind, sender, steps: b.steps, move_waiting: move, give_right: !!b.give }), {
    invalidate: [orgKeys.all, ['approvals']], onSuccess: (r) => { setNeeds(r.needs); if (r.saved) setReset(false) },
  })
  const arrow = useArrow((from, to) => setSteps((was) => pull(was, from, to)))
  const changed = !same(steps, start)
  const holder = (s: FlowStep) => {
    if (typeof s === 'number') return chart.people.find((p) => p.id === s)?.title ?? ''
    if (s === 'pm') return 'Whoever runs the site'
    if (s === 'manager') return 'Whoever they report to'
    const id = d.posts.find((p) => p.code === s)?.holder
    return id ? nameOf(id) : 'Nobody holds this post'
  }
  const gone = (s: FlowStep) => (typeof s === 'number' ? !chart.people.some((p) => p.id === s) : (s === 'ho_qs' || s === 'ho_coordinator') && !d.posts.find((p) => p.code === s)?.holder)
  const spare: FlowStep[] = [...d.posts.map((p) => p.code), ...chart.people.filter((p) => p.head_office && p.id !== sender && p.id !== md && !d.posts.some((x) => x.holder === p.id)).map((p) => p.id)].filter((s) => !steps.includes(s))
  const handle = (from: number, name: string) => canDraw && (
    <button type="button" {...arrow.handle(from)} aria-label={`Arrow from ${name}. Press to choose who comes next`} title="Pull this arrow to another box" onClick={() => setAdding(from)}
      className="absolute -right-3.5 top-1/2 z-10 grid size-7 -translate-y-1/2 cursor-crosshair touch-none place-items-center rounded-full border border-primary bg-primary text-primary-foreground shadow-sm hover:scale-110"><ArrowRight className="size-4" aria-hidden /></button>
  )
  const box = (key: string) => cn('relative flex min-h-20 w-56 shrink-0 flex-col justify-center rounded-lg border bg-card px-3.5 py-2.5 transition-shadow', arrow.over === key ? 'border-primary ring-4 ring-primary/40' : 'border-border')
  return (
    <Card className="p-4 sm:p-5">
      <h2 className="text-[15px] font-semibold">{own ? 'Its own workflow' : applies ? 'Takes a wider workflow, until you change it here' : 'The standard order'}</h2>
      <p className="mt-1 max-w-prose text-[13px] text-muted-foreground">{canDraw ? 'Pull a blue arrow onto any box: that one signs next. Pulled over others, it leaves them out. Pull it to a box below to bring somebody in.' : 'Only the Master changes who signs.'}</p>
      <ol className="mt-4 flex flex-wrap items-stretch gap-x-9 gap-y-5" aria-label="Who signs, in order">
        <li className={cn(box('sender'), 'bg-muted/40')}><span className="flex items-center gap-2 text-sm font-semibold"><Send className="size-4 text-muted-foreground" aria-hidden />{sender ? nameOf(sender) : 'Whoever sends it'}</span><span className="text-xs text-muted-foreground">Sends the paper</span>{handle(-1, 'the sender')}</li>
        {steps.map((s, i) => (
          <li key={s} data-flow={s} className={box(String(s))}>
            <span className="truncate pr-6 text-sm font-semibold">{label(s)}</span>
            <span className={cn('flex items-center gap-1 truncate text-xs', gone(s) ? 'text-warning' : 'text-muted-foreground')}>{gone(s) && <TriangleAlert className="size-3.5 shrink-0" aria-hidden />}{holder(s)}</span>
            {canDraw && <>
              <span className="mt-1 flex gap-1">
                <Button variant="ghost" size="icon-sm" disabled={i === 0} aria-label={`${label(s)} earlier`} onClick={() => setSteps(shift(steps, i, -1))}><ArrowLeft /></Button>
                <Button variant="ghost" size="icon-sm" disabled={i === steps.length - 1} aria-label={`${label(s)} later`} onClick={() => setSteps(shift(steps, i, 1))}><ArrowRight /></Button>
              </span>
              <Button variant="ghost" size="icon-sm" className="absolute right-1 top-1" aria-label={`Take out ${label(s)}`} onClick={() => setSteps(steps.filter((x) => x !== s))}><X /></Button>
              {handle(i, label(s))}
            </>}
          </li>
        ))}
        <li data-flow="master" className={cn(box('master'), arrow.over !== 'master' && 'border-primary/40', 'bg-primary-soft')}><span className="flex items-center gap-2 text-sm font-semibold"><Crown className="size-4 text-primary" aria-hidden />Master</span><span className="text-xs text-muted-foreground">{kind === BUDGET ? (md ? 'Always signs, then the MD' : 'Always signs last') : 'Last, where the approval rules say so'}</span></li>
        {md && <li className="flex min-h-20 w-56 shrink-0 flex-col justify-center rounded-lg border border-primary/40 bg-primary-soft px-3.5 py-2.5"><span className="truncate text-sm font-semibold">MD</span><span className="truncate text-xs text-muted-foreground">{nameOf(md)}, always last</span></li>}
      </ol>
      {canDraw && spare.length > 0 && <div className="mt-5">
        <h3 className="text-[13px] font-medium text-muted-foreground">Not in this workflow</h3>
        <div className="mt-2 flex flex-wrap gap-2">
          {spare.map((s) => <button key={s} type="button" data-flow={s} onClick={() => setSteps([...steps, s])} title="Add at the end" className={cn('inline-flex min-h-9 items-center gap-1.5 rounded-md border border-dashed px-3 text-[13px]', arrow.over === String(s) ? 'border-primary ring-4 ring-primary/40' : 'border-border hover:border-primary/60')}><Plus className="size-3.5" aria-hidden />{label(s)}</button>)}
          <Button variant="ghost" size="sm" onClick={() => setAdding(steps.length - 1)}>Somebody else</Button>
        </div>
      </div>}
      {canDraw && <div className="mt-5 flex flex-wrap items-center gap-3 border-t border-border pt-4">
        <label className="mr-auto flex items-center gap-2 text-sm"><input type="checkbox" checked={move} onChange={(e) => setMove(e.target.checked)} />Also move the papers already waiting</label>
        {own && !changed && <Button variant="ghost" onClick={() => setReset(true)}>Remove this workflow</Button>}
        {changed && <Button variant="ghost" onClick={() => setSteps(start)}>Undo changes</Button>}
        <Button disabled={!changed || !steps.length} loading={save.isPending} onClick={() => save.mutate({ steps })}>Save workflow</Button>
      </div>}
      {canDraw && !steps.length && <p className="mt-2 text-[13px] text-warning">At least one person signs before the Master.</p>}
      {arrow.line && <svg className="pointer-events-none fixed inset-0 z-50 size-full text-primary" aria-hidden>
        <defs><marker id="oc-flow-head" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" orient="auto"><path d="M0 0L10 5L0 10z" fill="currentColor" /></marker></defs>
        <line {...arrow.line} stroke="currentColor" strokeWidth="3" markerEnd="url(#oc-flow-head)" />
      </svg>}
      {adding !== null && <Choose chart={chart} d={d} not={[sender, ...(md ? [md] : []), ...(adding >= 0 ? [steps[adding]!] : [])]} label={label} onClose={() => setAdding(null)} onPick={(s) => { setSteps(pull(steps, adding, s)); setAdding(null) }} after={adding < 0 ? 'the sender' : label(steps[adding]!)} />}
      <ConfirmDialog open={needs.length > 0} onOpenChange={(o) => !o && setNeeds([])} loading={save.isPending} confirmLabel="Give the right and save" onConfirm={() => save.mutate({ steps, give: true })}
        title="Let them approve?" description={`${needs.join(', ')} ${kind === BUDGET ? 'cannot open project budgets yet. Saving lets them see every budget on their sites, with its margins, and sign these' : `may not approve ${kind ? 'these papers' : 'every kind of paper'} yet. Saving gives them that right`}.`} />
      <ConfirmDialog open={reset} onOpenChange={setReset} loading={save.isPending} confirmLabel="Remove workflow" onConfirm={() => save.mutate({ steps: null })}
        title="Remove this workflow?" description="These papers go back to the wider workflow if there is one, or to the standard order." />
    </Card>
  )
}

function Choose({ chart, d, not, label, after, onPick, onClose }: { chart: OrgChart; d: Flows; not: (FlowStep | 0)[]; label: (s: FlowStep) => string; after: string; onPick: (s: FlowStep) => void; onClose: () => void }) {
  const [who, setWho] = useState('')
  const people = chart.people.filter((p) => !not.includes(p.id) && p.access !== 'no_access').sort((a, b) => a.name.localeCompare(b.name))
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={`Who signs after ${after}?`}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!who} onClick={() => onPick(/^\d+$/.test(who) ? Number(who) : who)}>Put them next</Button></>}>
      <Field label="Post or person" htmlFor="oc-flow-who" hint="A post goes to whoever holds it, also when that changes."><Select search id="oc-flow-who" value={who} onChange={(e) => setWho(e.target.value)} placeholder="Choose"
        options={[...d.posts.filter((p) => !not.includes(p.code)).map((p) => ({ value: p.code, label: label(p.code) })), ...people.map((p) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name }))]} /></Field>
    </Modal>
  )
}

/** Pulling an arrow with the mouse or a finger, from a box's handle to whichever box it is let go on. */
function useArrow(onDrop: (from: number, to: Target) => void) {
  const [pulling, setPulling] = useState<{ from: number; x1: number; y1: number; x2: number; y2: number; over: string } | null>(null)
  const drop = useRef(onDrop)
  const pulled = useRef(false)
  useEffect(() => { drop.current = onDrop })
  const under = (x: number, y: number) => document.elementFromPoint?.(x, y)?.closest<HTMLElement>('[data-flow]')?.dataset.flow ?? ''
  const handle = (from: number) => ({
    onPointerDown: (e: React.PointerEvent<HTMLButtonElement>) => {
      if (e.button !== 0) return
      e.currentTarget.setPointerCapture?.(e.pointerId)
      pulled.current = false
      const r = e.currentTarget.getBoundingClientRect()
      const x = r.left + r.width / 2, y = r.top + r.height / 2
      setPulling({ from, x1: x, y1: y, x2: x, y2: y, over: '' })
    },
    onPointerMove: (e: React.PointerEvent) => {
      if (!pulling) return
      if (Math.hypot(e.clientX - pulling.x1, e.clientY - pulling.y1) > 16) pulled.current = true
      setPulling({ ...pulling, x2: e.clientX, y2: e.clientY, over: under(e.clientX, e.clientY) })
    },
    onPointerUp: (e: React.PointerEvent) => {
      if (!pulling) return
      const to = under(e.clientX, e.clientY)
      setPulling(null)
      if (pulled.current && to) drop.current(from, /^\d+$/.test(to) ? Number(to) : to)
    },
    onPointerCancel: () => setPulling(null),
    // The click that ends a pull is not a press.
    onClickCapture: (e: React.MouseEvent) => { if (pulled.current) { e.preventDefault(); e.stopPropagation(); pulled.current = false } },
  })
  const line = pulling && pulling.x1 !== pulling.x2 ? { x1: pulling.x1, y1: pulling.y1, x2: pulling.x2, y2: pulling.y2 } : null
  return { handle, line, over: pulling?.over ?? '' }
}
