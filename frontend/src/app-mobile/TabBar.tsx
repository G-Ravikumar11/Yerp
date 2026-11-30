import { NavLink } from 'react-router-dom'
import { CheckCircle2, FolderKanban, Grid2x2, House, Plus, type LucideIcon } from 'lucide-react'
import { useInbox } from '@/api/approvals'
import { cn } from '@/lib/utils'

/**
 * The bar at the bottom of the phone app: a white bar across the foot of the screen with the four places people go, each
 * with its name under it, and a raised red + in the middle that adds a record. The open tab is red.
 */
export function TabBar({ onAdd }: { onAdd: () => void }) {
  const inbox = useInbox()
  const waiting = inbox.data?.mine ?? 0
  const tab = ({ isActive }: { isActive: boolean }) =>
    cn('relative flex h-[60px] min-w-0 flex-col items-center justify-center gap-0.5 text-[11.5px] font-semibold outline-offset-2 transition-colors', isActive ? 'text-primary' : 'text-muted-foreground')
  const item = (Icon: LucideIcon, label: string, badge?: number) => (
    <>
      <span className="relative">
        <Icon className="size-[23px]" strokeWidth={1.9} />
        {!!badge && (
          <span className="absolute -right-3 -top-1.5 grid h-[18px] min-w-[18px] place-items-center rounded-full bg-primary px-1 text-[10.5px] font-bold leading-none text-white ring-2 ring-card">
            {badge > 9 ? '9+' : badge}
          </span>
        )}
      </span>
      <span className="truncate">{label}</span>
    </>
  )
  return (
    <nav
      aria-label="Main"
      className="fixed inset-x-0 bottom-0 z-40 border-t border-border bg-[var(--app-glass)] pb-[max(0.5rem,env(safe-area-inset-bottom))] pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)] shadow-[var(--app-bar-shadow)] backdrop-blur-xl"
    >
      <div className="mx-auto grid max-w-xl grid-cols-[1fr_1fr_80px_1fr_1fr] items-center px-1 md:max-w-3xl">
        <NavLink to="/" end className={tab}>{item(House, 'Home')}</NavLink>
        <NavLink to="/projects" className={tab}>{item(FolderKanban, 'Projects')}</NavLink>
        <button
          type="button"
          onClick={onAdd}
          aria-label="Add a record"
          className="-mt-8 mx-auto grid size-[58px] place-items-center rounded-full bg-primary text-white shadow-[0_12px_22px_-8px_color-mix(in_srgb,var(--primary)_85%,transparent)] ring-[5px] ring-background active:scale-95"
        >
          <Plus className="size-7" strokeWidth={2.5} />
        </button>
        <NavLink to="/approvals" className={tab} aria-label={waiting > 0 ? `Approvals, ${waiting} waiting` : undefined}>{item(CheckCircle2, 'Approvals', waiting)}</NavLink>
        <NavLink to="/more" className={tab}>{item(Grid2x2, 'Menu')}</NavLink>
      </div>
    </nav>
  )
}
