import type { Flow, FlowStep } from '@/api/orgChart'

/** Where an arrow starts: the sender (-1) or one of the steps. Where it ends: a step, somebody new, or the Master. */
export type Target = FlowStep | 'master'

/**
 * An arrow pulled from one box to another: what comes next after `from` is `to`.
 * Forward over others, those in between are left out; back to an earlier one, it moves here; to somebody new, they come in here.
 */
export function pull(steps: FlowStep[], from: number, to: Target): FlowStep[] {
  if (to === 'master') return steps.slice(0, from + 1)
  const at = steps.indexOf(to)
  if (at === from && at >= 0) return steps
  if (at > from) return [...steps.slice(0, from + 1), ...steps.slice(at)]
  const head = steps.slice(0, from + 1).filter((s) => s !== to)
  return [...head, to, ...steps.slice(from + 1)]
}

/** One place earlier (-1) or later (1). */
export function shift(steps: FlowStep[], at: number, by: -1 | 1): FlowStep[] {
  const to = at + by
  if (to < 0 || to >= steps.length) return steps
  const out = [...steps]
  ;[out[at], out[to]] = [out[to]!, out[at]!]
  return out
}

export const BUDGET = 'project_budget'

/** The workflow saved for exactly this, and the one that applies when there is none: the same order the server asks in. */
export function flowFor(flows: Flow[], kind: string, sender: number): { own?: Flow; applies?: Flow } {
  const find = (k: string, s: number) => flows.find((f) => f.kind === k && f.sender === s)
  // A project's budget has an order of its own: what is drawn for every paper does not touch it.
  if (kind === BUDGET) return { own: find(kind, sender), applies: find(kind, sender) ?? find(kind, 0) }
  return { own: find(kind, sender), applies: find(kind, sender) ?? find('', sender) ?? find(kind, 0) ?? find('', 0) }
}
