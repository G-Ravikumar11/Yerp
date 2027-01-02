import { useCallback, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'
import { X } from 'lucide-react'

/** What a card at the top of a screen counts: its name, and which rows of the list below are in its figure. */
export interface CardView<T> {
  label: string
  test: (row: T) => boolean
}

/** Further things in the address a card changes with its own: the tab its list is on, say. '' takes one out. */
type Also = Record<string, string>

/**
 * The cards at the top of a screen open the records behind their figure: pressing one leaves only those rows in the list
 * below, and brings the list into view. Pressing it again, or "Show all", brings the rest back.
 *
 *   const cards = useCardViews({ awaiting: { label: 'Awaiting approval', test: (o: Order) => o.status === 'SUBMITTED' } }, filters.clear)
 *   <Stat label="Awaiting approval" value={n} {...cards.card('awaiting')} />
 *   {cards.note}
 *   <DataTable rows={cards.of(rows)} />
 *
 * The one chosen is in the address (?show=awaiting), so Back, a refresh and a link from another screen all work. A card
 * counts the whole list, so `reset` takes off the search and filters that would hide part of what it counted.
 */
export function useCardViews<T, K extends string>(views: Record<K, CardView<T>>, reset?: () => void, param = 'show') {
  const [params, setParams] = useSearchParams()
  const top = useRef<HTMLDivElement>(null)
  const asked = params.get(param) ?? ''
  const show = (Object.hasOwn(views, asked) ? asked : '') as K | ''
  const view: CardView<T> | undefined = show ? views[show] : undefined

  const set = useCallback((key: string, also?: Also) => {
    setParams((was) => {
      const p = new URLSearchParams(was)
      for (const [k, v] of Object.entries({ ...also, [param]: key })) if (v) p.set(k, v); else p.delete(k)
      return p
    })
  }, [setParams, param])

  /** Only where the list is out of sight: on a desk it is usually right under the cards already. */
  const reveal = () => setTimeout(() => {
    const y = top.current?.getBoundingClientRect().top
    if (y !== undefined && (y < 0 || y > window.innerHeight * 0.55)) top.current?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  }, 60)

  return {
    show,
    /** The rows the chosen card counts; all of them when none is chosen. */
    of: (rows: readonly T[]): T[] => (view ? rows.filter(view.test) : rows.slice()),
    /** What makes a <Stat> open its rows. */
    card: (key: K, also?: Also) => ({
      active: show === key,
      onClick: () => {
        if (show === key) return set('')
        reset?.()
        set(key, also)
        reveal()
      },
    }),
    /** A figure for the whole list: back to all of it, and to where it is. */
    all: (also?: Also) => ({ onClick: () => { reset?.(); if (show || also) set('', also); reveal() } }),
    /** Choosing one some other way than by its card (tabs that are the same filter); '' for all. */
    go: (key: K | '') => set(key),
    /** Goes just above the list: says what it is narrowed to, and is where the page moves to. */
    note: (
      <div ref={top} className="scroll-mt-28">
        {view && (
          <p role="status" className="mb-3 flex flex-wrap items-center gap-2 text-[13px]">
            <span className="text-muted-foreground">Showing</span>
            <button type="button" onClick={() => set('')} aria-label={`Show all, not only ${view.label}`} className="inline-flex items-center gap-1.5 rounded-md border border-primary/40 bg-primary-soft px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-primary/20">
              {view.label} <X className="size-3" />
            </button>
          </p>
        )}
      </div>
    ),
  }
}

/** For a card whose records are a section further down the same screen: what goes there, and what the section carries. */
export const jump = (id: string) => ({ onClick: () => document.getElementById(id)?.scrollIntoView({ block: 'start', behavior: 'smooth' }) })
export const jumpTarget = (id: string) => ({ id, className: 'scroll-mt-28' })

/**
 * The open tab, kept in the address so that Back, a refresh and a link land on it. Changing tab by hand drops what a card
 * had chosen, which was about the tab being left.
 */
export function useTabParam<V extends string>(allowed: readonly V[], first: V, param = 'tab'): [V, (v: V) => void] {
  const [params, setParams] = useSearchParams()
  const asked = params.get(param) as V
  const set = (v: V) => setParams((was) => {
    const p = new URLSearchParams(was)
    if (v === first) p.delete(param); else p.set(param, v)
    p.delete('show')
    return p
  }, { replace: true })
  return [allowed.includes(asked) ? asked : first, set]
}
