import { useEffect, useMemo } from 'react'
import { NavLink, useLocation, useMatch } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { AnimatePresence, motion } from 'framer-motion'
import { ChevronDown, PanelLeftClose, PanelLeftOpen, Plus } from 'lucide-react'
import { cn } from '@/lib/utils'
import { groupFor, itemFor, visibleNav, type NavGroup } from '@/lib/nav'
import { prefetchPage, preloadScreen, preloadScreens } from '@/lib/prefetch'
import { useSession } from '@/lib/session'
import { useInbox } from '@/api/approvals'
import { useUI } from '@/stores/ui'
import { useVoucher } from '@/stores/voucher'
import { canPassVouchers, SHORTCUT } from '@/lib/voucher'
import { Tooltip } from '@/components/ui'
import { useIdentity } from '@/api/identity'
import { CompanyMark } from '@/components/company/CompanyMark'

export const SIDEBAR_WIDTH = 272
export const SIDEBAR_COLLAPSED = 76

function Brand({ collapsed }: { collapsed: boolean }) {
  const { data: company } = useIdentity()
  return (
    <NavLink to="/" className="flex items-center gap-3 rounded-lg px-1 outline-offset-4" aria-label="Y ERP home">
      <CompanyMark className="size-10" />
      <AnimatePresence initial={false}>
        {!collapsed && (
          <motion.span
            initial={{ opacity: 0, x: -6 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: -6 }}
            transition={{ duration: 0.15 }}
            className="min-w-0 leading-tight"
          >
            <span className="block truncate font-display text-[15px] font-semibold tracking-tight">{company?.name || 'Y ERP'}</span>
            <span className="block text-[11px] text-muted-foreground">{company?.name ? 'Y ERP' : 'Civil contracting'}</span>
          </motion.span>
        )}
      </AnimatePresence>
    </NavLink>
  )
}

const itemBase =
  'group relative flex items-center gap-3 rounded-lg px-3 text-[13.5px] font-medium transition-colors duration-150'

function LinkItem({ to, label, icon: Icon, collapsed }: { to: string; label: string; icon: NavGroup['icon']; collapsed: boolean }) {
  const inbox = useInbox()
  // Approvals says how many are waiting on this person.
  const badge = to === '/approvals' ? (inbox.data?.mine ?? 0) : 0
  // The class is a plain string, not NavLink's function form: the tooltip wraps this link and merges its className,
  // which turns a function into its own source text and leaves the link unstyled.
  // A link with screens beneath it (Store: /store/purchase-orders...) stays lit on them.
  const { pathname } = useLocation()
  const isActive = !!useMatch({ path: to, end: true }) || (to === '/store' && pathname.startsWith('/store/'))
  return (
    <Tooltip content={label} disabled={!collapsed}>
      <NavLink
        to={to}
        end
        onMouseEnter={() => preloadScreen(to)}
        onFocus={() => preloadScreen(to)}
        className={cn(itemBase, 'h-10', collapsed && 'justify-center px-0', isActive ? 'text-foreground dark:text-slate-900' : 'text-muted-foreground hover:bg-accent hover:text-foreground')}
      >
        {isActive && (
          <motion.span
            layoutId="nav-active"
            className="absolute inset-0 rounded-lg bg-primary-soft shadow-[0_6px_16px_-8px_rgb(37_99_235/0.5)] ring-1 ring-primary/25 dark:bg-white dark:shadow-[0_6px_20px_-8px_rgb(255_255_255/0.35)] dark:ring-0"
            transition={{ type: 'spring', stiffness: 500, damping: 38 }}
          />
        )}
        <Icon className={cn('relative size-[18px] shrink-0', isActive && 'text-primary dark:text-blue-600')} />
        {!collapsed && <span className="relative truncate">{label}</span>}
        {badge > 0 && (
          <span className={cn('tabular relative grid min-w-5 place-items-center rounded-full bg-primary px-1.5 text-[11px] font-semibold text-primary-foreground', collapsed ? 'absolute right-1.5 top-1' : 'ml-auto')} aria-label={`${badge} waiting`}>
            {badge}
          </span>
        )}
      </NavLink>
    </Tooltip>
  )
}

/** At the top of Accounts: one place to pass any voucher, whichever page it would otherwise be passed from. */
function NewVoucherEntry() {
  const { can } = useSession()
  const show = useVoucher((s) => s.show)
  if (!canPassVouchers(can)) return null
  return (
    <li>
      <button type="button" onClick={show} className="relative flex h-8 w-full items-center gap-1.5 rounded-md px-2.5 text-left text-[13px] font-medium text-primary transition-colors duration-150 hover:bg-primary-soft">
        <Plus className="size-3.5 shrink-0" />
        <span className="flex-1 truncate">New voucher</span>
        <kbd className="hidden rounded border border-border bg-muted px-1 py-px text-[10px] font-medium text-muted-foreground lg:block">{SHORTCUT}</kbd>
      </button>
    </li>
  )
}

function Group({ group, collapsed }: { group: NavGroup; collapsed: boolean }) {
  const { pathname } = useLocation()
  const qc = useQueryClient()
  const { openGroups, toggleGroup, setGroup, toggleSidebar } = useUI()
  const active = groupFor(pathname) === group.id
  const open = !!openGroups[group.id]
  const Icon = group.icon
  // A page the menu does not list (Store's Low Stock...) lights the group's More item instead.
  const underMore = !!itemFor(group.items, pathname)?.hidden

  // Arriving on a page by URL opens the section it lives in.
  useEffect(() => {
    if (active) setGroup(group.id, true)
  }, [active, group.id, setGroup])

  if (collapsed) {
    return (
      <Tooltip content={group.label}>
        <button
          type="button"
          onClick={() => {
            toggleSidebar()
            setGroup(group.id, true)
          }}
          className={cn(itemBase, 'h-10 w-full justify-center px-0', active ? 'bg-primary-soft text-primary' : 'text-muted-foreground hover:bg-accent hover:text-foreground')}
          aria-label={group.label}
        >
          <Icon className="size-[18px] shrink-0" />
        </button>
      </Tooltip>
    )
  }

  return (
    <div>
      <button
        type="button"
        onClick={() => toggleGroup(group.id)}
        aria-expanded={open}
        aria-controls={`nav-${group.id}`}
        className={cn(itemBase, 'h-10 w-full', active ? 'text-foreground' : 'text-muted-foreground hover:bg-accent hover:text-foreground')}
      >
        <Icon className={cn('size-[18px] shrink-0', active && 'text-primary')} />
        <span className="flex-1 truncate text-left">{group.label}</span>
        <ChevronDown className={cn('size-4 shrink-0 opacity-60 transition-transform duration-200', open && 'rotate-180')} />
      </button>
      <AnimatePresence initial={false}>
        {open && (
          <motion.ul
            id={`nav-${group.id}`}
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
            className="overflow-hidden"
          >
            <div className="relative ml-[21px] mt-0.5 flex flex-col gap-0.5 border-l border-border pb-1 pl-3">
              {group.id === 'money' && <NewVoucherEntry />}
              {group.items.filter((item) => !item.hidden).map((item) => (
                <li key={item.path}>
                  <NavLink
                    to={item.path}
                    end
                    // The page's data starts loading as the pointer arrives, not after the click.
                    onMouseEnter={() => prefetchPage(qc, item.path)}
                    onFocus={() => prefetchPage(qc, item.path)}
                    className={({ isActive }) =>
                      cn(
                        'relative flex h-8 items-center rounded-md px-2.5 text-[13px] transition-colors duration-150',
                        isActive || (item.more && underMore) ? 'font-medium text-foreground' : 'text-muted-foreground hover:bg-accent hover:text-foreground',
                      )
                    }
                  >
                    {({ isActive: own }) => { const isActive = own || (!!item.more && underMore); return (
                      <>
                        {isActive && (
                          <motion.span
                            layoutId="nav-active-sub"
                            className="absolute -left-[13px] top-1/2 h-4 w-0.5 -translate-y-1/2 rounded-full bg-primary"
                            transition={{ type: 'spring', stiffness: 500, damping: 38 }}
                          />
                        )}
                        <span className="truncate">{item.label}</span>
                      </>
                    ) }}
                  </NavLink>
                </li>
              ))}
            </div>
          </motion.ul>
        )}
      </AnimatePresence>
    </div>
  )
}

function SidebarBody({ collapsed, showToggle }: { collapsed: boolean; showToggle: boolean }) {
  const toggle = useUI((s) => s.toggleSidebar)
  const { user, can } = useSession()
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const nav = useMemo(() => visibleNav(can, user?.type === 'employee', !!user?.headOffice, !!user?.noClock, !!user?.masterView), [user])
  // Every screen this person's menu leads to, loaded ahead in idle time (once, however many sidebars are drawn).
  useEffect(() => {
    preloadScreens(nav.flatMap((e) => (e.kind === 'link' ? [e.path] : e.items.map((i) => i.path))))
  }, [nav])
  return (
    <div className="flex h-full flex-col">
      <div className={cn('flex h-16 shrink-0 items-center px-4', collapsed && 'justify-center px-0')}>
        <Brand collapsed={collapsed} />
      </div>
      <nav aria-label="Main" className="flex-1 overflow-y-auto overflow-x-hidden px-3 pb-4 pt-2">
        <div className="flex flex-col gap-1">
          {nav.map((entry) =>
            entry.kind === 'link' ? (
              <LinkItem key={entry.id} to={entry.path} label={entry.label} icon={entry.icon} collapsed={collapsed} />
            ) : (
              <Group key={entry.id} group={entry} collapsed={collapsed} />
            ),
          )}
        </div>
      </nav>
      {showToggle && (
        <div className="shrink-0 border-t border-sidebar-border p-3">
          <Tooltip content="Expand sidebar" disabled={!collapsed}>
            <button
              type="button"
              onClick={toggle}
              className={cn(itemBase, 'h-9 w-full text-muted-foreground hover:bg-accent hover:text-foreground', collapsed && 'justify-center px-0')}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <PanelLeftOpen className="size-[18px]" /> : <PanelLeftClose className="size-[18px]" />}
              {!collapsed && <span>Collapse</span>}
            </button>
          </Tooltip>
        </div>
      )}
    </div>
  )
}

/** Fixed rail on desktop; a slide-in drawer below `lg`. */
export function Sidebar() {
  const { sidebarCollapsed, mobileNavOpen, setMobileNav } = useUI()
  const { pathname } = useLocation()

  // A drawer that stays open after choosing a page is in the way.
  useEffect(() => {
    setMobileNav(false)
  }, [pathname, setMobileNav])

  return (
    <>
      <motion.aside
        initial={false}
        animate={{ width: sidebarCollapsed ? SIDEBAR_COLLAPSED : SIDEBAR_WIDTH }}
        transition={{ type: 'spring', stiffness: 420, damping: 40 }}
        className="sidebar-lit fixed inset-y-0 left-0 z-30 hidden border-r border-sidebar-border bg-sidebar lg:block"
      >
        <SidebarBody collapsed={sidebarCollapsed} showToggle />
      </motion.aside>

      <AnimatePresence>
        {mobileNavOpen && (
          <>
            <motion.div
              className="fixed inset-0 z-40 bg-black/55 lg:hidden"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setMobileNav(false)}
            />
            <motion.aside
              className="sidebar-lit pt-safe pb-safe fixed inset-y-0 left-0 z-50 w-[min(86vw,20rem)] border-r border-sidebar-border bg-sidebar shadow-pop lg:hidden"
              initial={{ x: '-100%' }}
              animate={{ x: 0 }}
              exit={{ x: '-100%' }}
              transition={{ type: 'spring', stiffness: 400, damping: 40 }}
              aria-label="Navigation"
            >
              <SidebarBody collapsed={false} showToggle={false} />
            </motion.aside>
          </>
        )}
      </AnimatePresence>
    </>
  )
}

