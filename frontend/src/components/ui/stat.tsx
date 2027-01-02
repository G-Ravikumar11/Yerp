import { Link } from 'react-router-dom'
import { ArrowUpRight } from 'lucide-react'
import { mayOpen } from '@/lib/nav'
import { useSession } from '@/lib/session'
import { cn } from '@/lib/utils'
import { Skeleton } from './skeleton'

const toneClass = { success: 'text-success', warning: 'text-warning', danger: 'text-danger' } as const

interface StatProps {
  label: string
  value: React.ReactNode
  sub?: React.ReactNode
  tone?: 'success' | 'warning' | 'danger'
  loading?: boolean
  /** Makes the whole tile a link to the page this figure comes from. Left plain for somebody who may not open that page. */
  to?: string
  /** Makes the tile a button instead - a figure that narrows the list below it (see useCardViews). */
  onClick?: () => void
  /** Marks the tile whose filter is applied. */
  active?: boolean
  className?: string
}

/** One figure with its label - the tiles across the top of a screen. It opens the records behind it: `to` or `onClick`. */
export function Stat(props: StatProps) {
  return props.to && !props.onClick ? <LinkedStat {...props} to={props.to} /> : <StatBox {...props} />
}

function LinkedStat({ to, ...rest }: StatProps & { to: string }) {
  const { can } = useSession()
  return <StatBox {...rest} to={mayOpen(to, can) ? to : undefined} />
}

function StatBox({
  label,
  value,
  sub,
  tone,
  loading,
  to,
  onClick,
  active,
  className,
}: StatProps) {
  const body = (
    <>
      <div className="flex items-center justify-between gap-2">
        <p className="text-[12.5px] text-muted-foreground">{label}</p>
        {(to || onClick) && <ArrowUpRight className="size-3.5 shrink-0 text-subtle transition-colors group-hover:text-primary" />}
      </div>
      {loading ? (
        <Skeleton className="mt-2.5 h-7 w-28" />
      ) : (
        <p className={cn('tabular mt-1.5 break-words font-display text-xl font-semibold leading-tight sm:text-2xl', tone ? toneClass[tone] : 'title-gradient w-fit max-w-full')}>{value}</p>
      )}
      {sub && <p className="mt-1 text-xs text-muted-foreground">{sub}</p>}
    </>
  )
  const box = 'card-lit stat-lit min-w-0 rounded-xl border border-border bg-card p-4'
  if (onClick)
    return (
      <button
        type="button"
        onClick={onClick}
        aria-pressed={active}
        className={cn(box, 'card-lit-hover group block w-full text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring', active && 'border-ring ring-1 ring-ring/60', className)}
      >
        {body}
      </button>
    )
  if (!to) return <div className={cn(box, className)}>{body}</div>
  return (
    <Link
      to={to}
      className={cn(box, 'card-lit-hover group block focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring', className)}
    >
      {body}
    </Link>
  )
}

export function StatGrid({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn('mb-6 grid grid-cols-2 gap-3 lg:grid-cols-4 xl:grid-cols-5', className)}>{children}</div>
}
