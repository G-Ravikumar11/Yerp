import * as React from 'react'
import { Check, ChevronDown, Search } from 'lucide-react'
import { cn } from '@/lib/utils'

interface SelectOption {
  value: string | number
  label: string
  disabled?: boolean
}

export interface SelectProps extends Omit<React.SelectHTMLAttributes<HTMLSelectElement>, 'children'> {
  options: readonly SelectOption[]
  /** The first, empty choice - "Choose a project". Omit for a select that always has an answer. */
  placeholder?: string
  /** Opens with a search bar however short the list: for choosing a person. */
  search?: boolean
}

/** Longer than this, a list opens with a search bar. */
const SEARCH_ABOVE = 7
const canFloat = () => typeof HTMLElement !== 'undefined' && typeof HTMLElement.prototype.showPopover === 'function'

/**
 * The browser's own select - so it works with every keyboard and phone - dressed to match. A long list (employees,
 * projects, suppliers) opens with a search bar instead; the select underneath still holds the value and says it changed.
 */
export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(({ options, placeholder, search, className, onKeyDown, ...props }, ref) => {
  const own = React.useRef<HTMLSelectElement>(null)
  React.useImperativeHandle(ref, () => own.current as HTMLSelectElement)
  const [typed, setTyped] = React.useState<string | null>(null)          // null: closed
  const searches = (search || options.length > SEARCH_ABOVE) && options.length > 0 && canFloat()
  const close = () => {
    setTyped(null)
    own.current?.focus()
  }
  const choose = (value: string) => {
    const el = own.current
    if (el && el.value !== value) {
      el.value = value
      el.dispatchEvent(new Event('change', { bubbles: true }))
    }
    close()
  }
  return (
    <div className="relative">
      <select
        ref={own}
        className={cn(
          'h-10 w-full appearance-none rounded-md border border-input bg-transparent pl-3 pr-9 text-sm text-foreground',
          'transition-[border-color,box-shadow] duration-150',
          'focus-visible:border-ring focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-ring/15',
          'disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-danger',
          className,
        )}
        {...props}
        onKeyDown={(e) => {
          onKeyDown?.(e)
          if (!searches || e.defaultPrevented || e.ctrlKey || e.metaKey) return
          const letter = e.key.length === 1 && e.key !== ' '
          if (!letter && ![' ', 'Enter', 'ArrowDown', 'ArrowUp'].includes(e.key)) return
          e.preventDefault()
          setTyped(letter ? e.key : '')
        }}
      >
        {/* Coloured like the rest of the list: unstyled, the browser paints it light grey on the dark theme. */}
        {placeholder !== undefined && <option value="" className="bg-popover text-muted-foreground">{placeholder}</option>}
        {options.map((o) => (
          <option key={o.value} value={o.value} disabled={o.disabled} className="bg-popover text-foreground">
            {o.label}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
      {/* Takes the click or tap before the browser's own list can open. */}
      {searches && !props.disabled && (
        <div aria-hidden data-select-open className="absolute inset-0 cursor-pointer" onClick={(e) => { e.preventDefault(); setTyped((t) => (t === null ? '' : null)) }} />
      )}
      {typed !== null && (
        <SearchList anchor={own} first={typed} value={own.current?.value ?? ''} onChoose={choose} onClose={close} onAway={() => setTyped(null)}
          options={placeholder !== undefined ? [{ value: '', label: placeholder }, ...options] : options} />
      )}
    </div>
  )
})
Select.displayName = 'Select'

/** The open list: type any part of a name, arrows move, Enter chooses, Esc closes. */
function SearchList({ anchor, first, value, options, onChoose, onClose, onAway }: {
  anchor: React.RefObject<HTMLSelectElement | null>; first: string; value: string; options: readonly SelectOption[]
  onChoose: (value: string) => void; onClose: () => void; onAway: () => void
}) {
  const box = React.useRef<HTMLDivElement>(null)
  const input = React.useRef<HTMLInputElement>(null)
  const listId = React.useId()
  const [q, setQ] = React.useState(first)
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean)
  // The empty choice is offered only until something is typed.
  const shown = words.length ? options.filter((o) => o.value !== '' && words.every((w) => o.label.toLowerCase().includes(w))) : options
  const [active, setActive] = React.useState(() => (first ? 0 : Math.max(0, options.findIndex((o) => String(o.value) === value))))

  // In the browser's top layer, so neither a dialog nor a scrolling table cuts it off; kept beside its box as things move.
  React.useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    el.showPopover()
    const place = () => {
      const at = anchor.current?.getBoundingClientRect()
      if (!at) return
      const width = Math.min(Math.max(at.width, 260), window.innerWidth - 16)
      const below = window.innerHeight - at.bottom - 12
      const up = below < 260 && at.top > below
      el.style.width = `${width}px`
      el.style.left = `${Math.max(8, Math.min(at.left, window.innerWidth - width - 8))}px`
      el.style.maxHeight = `${Math.min(360, Math.max(160, up ? at.top - 12 : below))}px`
      el.style.top = up ? 'auto' : `${at.bottom + 4}px`
      el.style.bottom = up ? `${window.innerHeight - at.top + 4}px` : 'auto'
    }
    place()
    input.current?.focus()
    window.addEventListener('scroll', place, true)
    window.addEventListener('resize', place)
    return () => {
      window.removeEventListener('scroll', place, true)
      window.removeEventListener('resize', place)
    }
  }, [anchor])

  const latest = React.useRef({ onClose, onAway })
  React.useEffect(() => { latest.current = { onClose, onAway } })
  React.useEffect(() => {
    const away = (e: PointerEvent) => {
      if (!box.current?.parentElement?.contains(e.target as Node)) latest.current.onAway()
    }
    // Heard first, so Esc closes this list and not the dialog it is in.
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      e.preventDefault()
      e.stopPropagation()
      latest.current.onClose()
    }
    document.addEventListener('pointerdown', away, true)
    window.addEventListener('keydown', esc, true)
    return () => {
      document.removeEventListener('pointerdown', away, true)
      window.removeEventListener('keydown', esc, true)
    }
  }, [])

  React.useEffect(() => {
    document.getElementById(`${listId}-${active}`)?.scrollIntoView?.({ block: 'nearest' })
  }, [active, listId])

  const pick = (o: SelectOption | undefined) => { if (o && !o.disabled) onChoose(String(o.value)) }
  return (
    <div
      ref={box}
      popover="manual"
      onClick={(e) => e.preventDefault()}
      className="fixed inset-auto m-0 flex-col overflow-hidden rounded-md border border-border bg-popover p-0 text-left text-sm font-normal normal-case whitespace-normal text-foreground shadow-lg [&:popover-open]:flex"
    >
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3">
        <Search className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        <input
          ref={input}
          value={q}
          role="combobox"
          aria-label="Search the list"
          aria-expanded
          aria-controls={listId}
          aria-activedescendant={shown.length ? `${listId}-${active}` : undefined}
          autoComplete="off"
          placeholder="Type to search"
          className="h-10 w-full bg-transparent text-base shadow-none! ring-0! outline-none! placeholder:text-muted-foreground sm:text-sm"
          onChange={(e) => { e.stopPropagation(); setQ(e.target.value); setActive(0) }}
          onKeyDown={(e) => {
            e.stopPropagation()
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
              e.preventDefault()
              setActive((n) => Math.max(0, Math.min(shown.length - 1, n + (e.key === 'ArrowDown' ? 1 : -1))))
            } else if (e.key === 'Enter') {
              e.preventDefault()
              pick(shown[active])
            } else if (e.key === 'Tab') onClose()
          }}
        />
      </div>
      <div id={listId} role="listbox" className="min-h-0 flex-1 overflow-y-auto p-1">
        {shown.map((o, i) => (
          <div
            key={o.value}
            id={`${listId}-${i}`}
            role="option"
            aria-selected={String(o.value) === value}
            aria-disabled={o.disabled || undefined}
            onPointerMove={() => setActive(i)}
            onClick={() => pick(o)}
            className={cn('flex cursor-pointer items-center gap-2 rounded px-2 py-2 sm:py-1.5', i === active && 'bg-muted', o.value === '' && 'text-muted-foreground', o.disabled && 'cursor-not-allowed opacity-50')}
          >
            <span className="min-w-0 flex-1 break-words">{o.label}</span>
            {String(o.value) === value && <Check className="size-4 shrink-0 text-primary" aria-hidden />}
          </div>
        ))}
        {!shown.length && <p className="px-2 py-3 text-muted-foreground">Nothing matches "{q.trim()}".</p>}
      </div>
    </div>
  )
}
