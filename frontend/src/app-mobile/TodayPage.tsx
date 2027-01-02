import { Link } from 'react-router-dom'
import { ArrowRight, Bell, BookOpen, ChevronRight, FileCheck2, Grid2x2, ListChecks, PackageCheck, Ruler, ShieldAlert, type LucideIcon } from 'lucide-react'
import { useInbox } from '@/api/approvals'
import { attentionHref, useAttention } from '@/api/dashboard'
import { useDayPlan } from '@/api/schedule'
import { useStories } from '@/api/stories'
import { Skeleton } from '@/components/ui'
import { today } from '@/lib/format'
import { mayOpen } from '@/lib/nav'
import { useSession } from '@/lib/session'
import { cn, compactINR } from '@/lib/utils'
import { ClockPanel } from './ClockPanel'
import { letters, useCurrentSite, useSite } from './site'
import { SiteCards } from './SiteCards'
import { StoriesRow } from './Stories'
import { Label, Pill, redBtn, roundBtn, Sheet } from './ui'

const greeting = () => {
  const h = new Date().getHours()
  return h < 12 ? 'Good morning' : h < 17 ? 'Good afternoon' : 'Good evening'
}

const COLOURS = ['#d0463c', '#3b63c4', '#1f9d55', '#b7791f', '#8a4bb8', '#1d8197']

function Ring({ percent }: { percent: number }) {
  const p = Math.max(0, Math.min(100, Math.round(percent)))
  return (
    <div className="relative size-[72px] shrink-0">
      <svg viewBox="0 0 36 36" className="size-[72px] -rotate-90" aria-hidden>
        <circle cx="18" cy="18" r="15.5" fill="none" strokeWidth="4" className="stroke-foreground/10" />
        <circle cx="18" cy="18" r="15.5" fill="none" strokeWidth="4" strokeLinecap="round" className="stroke-primary" strokeDasharray={`${(p / 100) * 97.4} 97.4`} />
      </svg>
      <span className="absolute inset-0 grid place-items-center text-lg font-extrabold">{p}%</span>
    </div>
  )
}

/** Each opens on the site chosen above, as the + sheet does (the diary on today's form, the book on its entry box). */
const QUICK: { label: string; path: (site: number) => string; perm?: string; icon: LucideIcon }[] = [
  { label: 'Diary', path: (s) => `/projects/diary?job=${s}&today=1`, perm: 'site.record', icon: BookOpen },
  { label: 'Tasks', path: (s) => `/projects/programme?job=${s}`, icon: ListChecks },
  { label: 'Measure', path: (s) => `/subcontractors/measurement-book?site=${s}&add=1`, perm: 'mb.record', icon: Ruler },
  { label: 'Goods in', path: (s) => `/store/hub/inward/grn/new?project=${s}`, perm: 'store.inward.create', icon: PackageCheck },
  { label: 'Safety', path: () => '/projects/safety', icon: ShieldAlert },
]

/** One figure in the row of small white tiles under the photo card: it opens what it counts, for whoever may open that. */
function Figure({ big, label, to }: { big: string | number; label: string; to: string }) {
  const { can } = useSession()
  const box = 'block rounded-2xl border border-border bg-card px-3 py-2.5 shadow-[var(--app-card-shadow)]'
  const body = (
    <>
      <span className="block text-[11.5px] font-semibold text-muted-foreground">{label}</span>
      <b className="mt-0.5 block font-[family-name:var(--font-display)] text-[22px] font-bold leading-tight tracking-tight">{big}</b>
    </>
  )
  return mayOpen(to, can) ? <Link to={to} className={cn(box, 'active:scale-95')}>{body}</Link> : <div className={box}>{body}</div>
}

/** The phone app's front page, the same for everybody: today at a glance, the sites you work on, and only what needs you. */
export default function TodayPage() {
  const { user, can, isLoading } = useSession()
  const { site, sites: list, isPending: loadingSites } = useCurrentSite()
  const set = useSite((s) => s.set)
  const plan = useDayPlan(site?.id ?? 0, today())
  const attention = useAttention()
  const inbox = useInbox()
  const stories = useStories()
  // Every person - head office too - gets this same front page; what is on it follows their rights.
  if (isLoading) return <Skeleton className="mt-4 h-64 w-full rounded-2xl" />

  const tasks = plan.data?.tasks ?? []
  const done = tasks.filter((t) => t.done).length
  const percent = tasks.length ? (done / tasks.length) * 100 : (plan.data?.summary.done_percent ?? 0)
  const variance = plan.data?.summary.variance ?? 0
  const items = (attention.data?.items ?? []).slice(0, 3)
  const waiting = inbox.data?.mine ?? 0
  const waitingValue = (inbox.data?.items ?? []).filter((i) => i.mine).reduce((n, i) => n + (i.amount || 0), 0)
  // Each site's card shows the newest photo its diary has in the row, or the standard one until it has any.
  const cards = list.map((p) => ({ id: p.id, name: p.name, cover: stories.data?.sites.find((x) => x.job_id === p.id)?.stories.at(-1)?.thumb_url }))
  const quick = QUICK.filter((q) => !q.perm || can(q.perm))

  return (
    <div className="pb-4">
      <div className="flex items-center gap-3 pb-4 pt-1">
        <span className="grid size-12 shrink-0 place-items-center rounded-2xl border border-border bg-card shadow-[var(--app-card-shadow)]">
          <img src={`${import.meta.env.BASE_URL}brand/yalavarti-mark.svg`} alt="" className="size-7" />
        </span>
        <div className="min-w-0 flex-1 leading-tight">
          <div className="truncate font-[family-name:var(--font-display)] text-[21px] font-bold tracking-tight">{greeting()}{user?.name ? `, ${user.name.split(' ')[0]}` : ''}</div>
          <div className="mt-0.5 truncate text-[12.5px] text-muted-foreground">
            {new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })} · {list.length} {list.length === 1 ? 'site' : 'sites'} live
          </div>
        </div>
        <Link to="/approvals" aria-label={waiting > 0 ? `${waiting} approvals waiting` : 'Approvals'} className={cn(roundBtn, 'relative')}>
          <Bell className="size-5" />
          {waiting > 0 && <span className="absolute right-2.5 top-2.5 size-2.5 rounded-full bg-primary ring-2 ring-card" />}
        </Link>
      </div>

      {/* The sites' photos from their diaries, as stories. */}
      <StoriesRow />

      {/* Today at a glance: a photo card for each site (swipe sideways), and the day's figures under it. */}
      <SiteCards sites={cards} currentId={site?.id} onPick={set} waiting={waiting} waitingValue={waitingValue} />
      <div className="mt-3 grid grid-cols-3 gap-2">
        <Figure big={tasks.length ? `${done}/${tasks.length}` : `${Math.round(percent)}%`} label={tasks.length ? 'Tasks done' : 'Work done'} to={`/projects/programme${site ? `?job=${site.id}` : ''}`} />
        <Figure big={list.length} label="Sites active" to="/projects" />
        <Figure big={waiting} label="To approve" to="/approvals" />
      </div>

      {/* Staff clock in and out here; the account holder and the company's team have no clock. */}
      {user?.type === 'employee' && !user.noClock && <ClockPanel />}

      {/* Your sites, as circles: the open one has the blue ring. */}
      <Label action={<Link to="/projects" className="text-sm font-bold text-primary">See all</Link>}>Your sites</Label>
      {loadingSites ? <Skeleton className="h-20 w-2/3 rounded-full" /> : (
        <div role="tablist" aria-label="Site" className="-mx-4 flex gap-3.5 overflow-x-auto px-4 pb-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {list.map((p, i) => {
            const on = p.id === site?.id
            return (
              <button key={p.id} role="tab" aria-selected={on} type="button" onClick={() => set(p.id)} className="w-16 shrink-0 text-center active:scale-95">
                <span className="block size-16 rounded-full p-[3px]" style={{ background: on ? 'conic-gradient(var(--primary), #f5a39a, var(--primary))' : 'var(--border)' }}>
                  <span className="grid size-full place-items-center rounded-full border-[3px] border-background text-base font-bold text-white" style={{ background: COLOURS[i % COLOURS.length] }}>{letters(p.name)}</span>
                </span>
                <span className={cn('mt-1.5 block truncate text-[11.5px]', on ? 'font-semibold text-foreground' : 'text-muted-foreground')}>{p.name}</span>
              </button>
            )
          })}
          <Link to="/projects" className="w-16 shrink-0 text-center active:scale-95" aria-label="All projects">
            <span className="grid size-16 place-items-center rounded-full border-2 border-dashed border-primary text-primary"><Grid2x2 className="size-6" /></span>
            <span className="mt-1.5 block text-[11.5px] text-muted-foreground">All</span>
          </Link>
        </div>
      )}

      {site && (
        <Link to={`/projects/programme?job=${site.id}`} className="mt-4 block active:scale-[0.99]">
          <Sheet className="flex items-center gap-4">
            {plan.isPending ? <Skeleton className="size-[72px] rounded-full" /> : <Ring percent={percent} />}
            <div className="min-w-0 flex-1">
              <div className="text-[17px] font-bold tracking-tight">{tasks.length ? `${done} of ${tasks.length} tasks done` : 'Work done so far'}</div>
              <p className="mt-0.5 truncate text-[13px] text-muted-foreground">{site.number ? `${site.number} · ` : ''}{site.name}</p>
              {plan.data && <div className="mt-2"><Pill tone={variance < -5 ? 'bad' : variance < 0 ? 'warn' : 'ok'}>{variance === 0 ? 'On plan' : `${Math.abs(variance)} pts ${variance < 0 ? 'behind' : 'ahead of'} plan`}</Pill></div>}
            </div>
            <ChevronRight className="size-5 shrink-0 text-muted-foreground" />
          </Sheet>
        </Link>
      )}

      {quick.length > 0 && (
        <>
          <Label>Quick actions</Label>
          <div className="grid grid-cols-5 gap-2 text-center">
            {quick.map(({ label, path, icon: Icon }) => (
              <Link key={label} to={path(site?.id ?? 0)} className="rounded-2xl border border-border bg-card px-1 pb-2 pt-2.5 shadow-[var(--app-card-shadow)] active:scale-95">
                <span className="mx-auto grid size-10 place-items-center rounded-xl bg-primary-soft text-primary"><Icon className="size-5" strokeWidth={1.9} /></span>
                <span className="mt-1.5 block truncate text-[11.5px] font-semibold">{label}</span>
              </Link>
            ))}
          </div>
        </>
      )}

      <Label action={<Link to="/approvals" className="text-sm font-bold text-primary">See all</Link>}>
        Needs you
        {waiting > 0 && <span className="rounded-full bg-primary px-2 py-0.5 text-[11px] font-bold text-primary-foreground">{waiting}</span>}
      </Label>
      <div className="space-y-2.5">
        {waiting > 0 && (
          <Sheet>
            <div className="flex items-center gap-3">
              <span className="grid size-11 shrink-0 place-items-center rounded-[14px] bg-primary-soft text-primary"><FileCheck2 className="size-5" /></span>
              <span className="min-w-0 flex-1"><b className="block text-[15px] font-semibold">{waiting === 1 ? '1 approval waiting' : `${waiting} approvals waiting`}</b><span className="text-[12.5px] text-muted-foreground">Clear them so work and payments can move</span></span>
            </div>
            <Link to="/approvals" className={cn(redBtn, 'mt-3 flex h-11 w-full text-sm')}>Review <ArrowRight className="size-4" /></Link>
          </Sheet>
        )}
        {items.map((it) => (
          <Link key={it.kind + it.title} to={attentionHref(it.view).external ? '/approvals' : attentionHref(it.view).to} className="block active:scale-[0.99]">
            <Sheet className="flex items-center gap-3">
              <span className="min-w-0 flex-1"><b className="block truncate text-[15px] font-semibold">{it.title}</b><span className="block truncate text-[12.5px] text-muted-foreground">{it.detail}</span></span>
              {it.value > 0 && <span className="font-[family-name:var(--font-display)] text-[17px] font-bold tracking-tight">{compactINR(it.value)}</span>}
              <ChevronRight className="size-4 shrink-0 text-muted-foreground" />
            </Sheet>
          </Link>
        ))}
        {waiting === 0 && items.length === 0 && (
          <Sheet>{attention.isPending ? <Skeleton className="h-10 w-full" /> : <p className="py-2 text-center text-sm text-muted-foreground">{attention.isError ? 'Could not load this. Pull down or reopen the app to try again.' : 'Nothing needs you right now.'}</p>}</Sheet>
        )}
      </div>
    </div>
  )
}
