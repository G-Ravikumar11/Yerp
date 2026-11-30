import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'

/** The small pieces the phone screens share: a coloured pill, a section label, and the card they sit on. */
const TONES = {
  ok: 'bg-success/15 text-success',
  warn: 'bg-warning/15 text-warning',
  bad: 'bg-danger/15 text-danger',
  info: 'bg-primary/12 text-primary',
  quiet: 'bg-muted text-muted-foreground',
} as const

export function Pill({ tone = 'quiet', children }: { tone?: keyof typeof TONES; children: ReactNode }) {
  return <span className={cn('inline-flex h-6 items-center rounded-full px-2.5 text-xs font-bold', TONES[tone])}>{children}</span>
}

/** A section heading in the display face, with an optional link on the right (in red). */
export function Label({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="mb-2.5 mt-6 flex items-center justify-between px-1">
      <h2 className="flex items-center gap-2 text-[18px] font-bold tracking-tight">{children}</h2>
      {action}
    </div>
  )
}

/** The card everything sits on: white with a hairline and a soft shadow below, rounded. */
export function Sheet({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn('rounded-[20px] border border-border bg-card p-4 shadow-[var(--app-card-shadow)]', className)}>{children}</div>
}

/** A round button with an icon in it: the bell, search, settings. */
export const roundBtn = 'grid size-11 shrink-0 place-items-center rounded-full border border-border bg-card shadow-[var(--app-card-shadow)] active:scale-95'

/** The red pill button, and its white outlined partner. */
export const redBtn = 'inline-flex items-center justify-center gap-1.5 rounded-full bg-primary font-bold text-primary-foreground shadow-[0_10px_18px_-10px_color-mix(in_srgb,var(--primary)_80%,transparent)] active:opacity-90'
export const ghostBtn = 'inline-flex items-center justify-center gap-1.5 rounded-full border border-border bg-card font-bold active:opacity-70'

/** A filter chip: the chosen one is ink-black. */
export const chip = (on: boolean) =>
  cn('h-9 shrink-0 rounded-full border px-4 text-sm font-semibold', on ? 'border-foreground bg-foreground text-background' : 'border-border bg-card')

/** Tabs with a red line under the chosen one. */
export function Underline<T extends string>({ value, onChange, items, label }: { value: T; onChange: (v: T) => void; items: { value: T; label: ReactNode }[]; label: string }) {
  return (
    <div role="tablist" aria-label={label} className="-mx-4 flex gap-6 overflow-x-auto border-b border-border px-5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
      {items.map((i) => {
        const on = i.value === value
        return (
          <button key={i.value} role="tab" aria-selected={on} type="button" onClick={() => onChange(i.value)} className={cn('relative shrink-0 pb-2.5 pt-1 text-[15px] font-semibold', on ? 'text-foreground' : 'text-muted-foreground')}>
            {i.label}
            {on && <span className="absolute inset-x-0 -bottom-px h-[3px] rounded-full bg-primary" aria-hidden />}
          </button>
        )
      })}
    </div>
  )
}

/** The big title at the top of a tab. */
export function LargeTitle({ title, sub, right }: { title: string; sub?: string; right?: ReactNode }) {
  return (
    <div className="flex items-end justify-between gap-3 pb-3 pt-2">
      <div className="min-w-0">
        <h1 className="text-[30px] font-bold leading-tight tracking-tight">{title}</h1>
        {sub && <p className="mt-0.5 text-sm text-muted-foreground">{sub}</p>}
      </div>
      {right}
    </div>
  )
}
