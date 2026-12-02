import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { AnimatePresence, motion } from 'framer-motion'
import { AlertTriangle, BookOpen, Camera, ClipboardCheck, ListChecks, MapPin, PackageCheck, Receipt, Ruler, Wallet, X, type LucideIcon } from 'lucide-react'
import { useSiteCash } from '@/api/sitecash'
import { useSession } from '@/lib/session'
import { FeedSheet } from './FeedSheet'
import { useCurrentSite } from './site'

/**
 * The things recorded on site, and where each is recorded. `to` gets the site the person is on, so the screen opens on it
 * (and, for the diary, the measurement book, the goods receipt and the cash box, on today's form). A tile appears only for
 * someone who may do it.
 */
export const TILES: { label: string; hint: string; to: (site: number) => string; perm?: string; icon: LucideIcon; needsBox?: boolean; staffOnly?: boolean; feed?: boolean }[] = [
  { label: 'Site diary', hint: 'Labour, weather, photos', to: (s) => `/projects/diary?job=${s}&today=1`, perm: 'site.record', icon: BookOpen },
  // Opens its own sheet (photos and a line, posted into today's diary); `to` is where the diary itself is.
  { label: 'Feed', hint: 'Post a photo of the site', to: (s) => `/projects/diary?job=${s}&today=1`, perm: 'site.record', icon: Camera, feed: true },
  { label: 'Tasks', hint: 'Tick what got done', to: (s) => `/projects/programme?job=${s}`, icon: ListChecks },
  { label: 'Measurement', hint: 'No × L × B × D', to: (s) => `/subcontractors/measurement-book?site=${s}&add=1`, perm: 'site.record', icon: Ruler },
  { label: 'Goods in', hint: 'Material at the gate', to: (s) => `/store/hub/inward/grn/new?project=${s}`, perm: 'store.inward.create', icon: PackageCheck },
  { label: 'Site cash', hint: 'Spent from the box', to: (s) => `/me/site-cash?job=${s}&spend=1`, icon: Wallet, needsBox: true },
  { label: 'Expense claim', hint: 'Your own money, with the bill', to: (s) => `/me/claims?job=${s}&add=1`, icon: Receipt, staffOnly: true },
  { label: 'Safety', hint: 'Near miss or incident', to: () => '/projects/safety', icon: AlertTriangle },
  { label: 'Quality', hint: 'Inspection or snag', to: () => '/projects/quality', icon: ClipboardCheck },
]

/** The tiles themselves. Kept apart so the cash boxes are looked up only while the sheet is open, not every time the app starts. */
function Tiles({ onClose, onFeed }: { onClose: () => void; onFeed: () => void }) {
  const go = useNavigate()
  const { can, user } = useSession()
  const { site } = useCurrentSite()
  const boxes = useSiteCash().data?.boxes
  const tiles = TILES.filter((t) => (!t.perm || can(t.perm)) && (!t.needsBox || !!boxes?.length) && (!t.staffOnly || user?.type === 'employee'))
  // Four across on a phone, as the app's other icon rows; more where there is room.
  const wide = tiles.length > 8 ? 'md:grid-cols-6 [@media(max-height:480px)]:grid-cols-6' : 'md:grid-cols-8 [@media(max-height:480px)]:grid-cols-8'
  return (
    <div className={`grid grid-cols-4 gap-x-2 gap-y-4 ${wide}`}>
      {tiles.map(({ label, hint, to, icon: Icon, feed }) => (
        <button key={label} type="button" title={hint} onClick={() => { onClose(); if (feed) onFeed(); else go(to(site?.id ?? 0)) }} className="flex flex-col items-center gap-2 text-center active:scale-95">
          <span className="grid size-[58px] place-items-center rounded-[18px] border border-white/12 bg-white/[0.06] text-[#ff8a7d]"><Icon className="size-6" strokeWidth={1.9} /></span>
          <span className="text-[12px] font-semibold leading-tight text-[#f1e9ea]">{label}</span>
        </button>
      ))}
    </div>
  )
}

/** The sheet the + slides up: record something for the site you are on, in two taps from anywhere. */
export function AddSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { site } = useCurrentSite()
  const name = site?.name
  const [feed, setFeed] = useState(false)
  return (
    <>
    <FeedSheet open={feed} onClose={() => setFeed(false)} />
    <AnimatePresence>
      {open && (
        <>
          <motion.button type="button" aria-label="Close" onClick={onClose} className="fixed inset-0 z-50 bg-black/55 backdrop-blur-[2px]" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
          <motion.div
            role="dialog"
            aria-label="Add a record"
            className="fixed inset-x-0 bottom-0 z-[51] mx-auto max-w-xl rounded-t-[28px] bg-[image:var(--app-dark)] pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))] pb-[calc(28px+env(safe-area-inset-bottom))] pt-2.5 md:max-w-3xl"
            initial={{ y: '100%' }}
            animate={{ y: 0 }}
            exit={{ y: '100%' }}
            transition={{ type: 'spring', stiffness: 420, damping: 38 }}
            drag="y"
            dragConstraints={{ top: 0, bottom: 0 }}
            dragElastic={{ top: 0, bottom: 0.5 }}
            onDragEnd={(_, i) => i.offset.y > 80 && onClose()}
          >
            <div className="mx-auto mb-4 h-[5px] w-11 rounded-full bg-white/25" />
            <div className="flex items-center gap-2 text-[11.5px] font-bold uppercase tracking-[0.14em] text-[#ff8a7d]">
              <span className="rounded-md bg-[var(--app-amber)] px-2 py-0.5 text-[10.5px] tracking-[0.08em] text-[#2a1a00]">New</span>Add from site
            </div>
            <button type="button" onClick={onClose} aria-label="Close" className="absolute right-4 top-5 grid size-9 place-items-center rounded-full border border-white/20 text-white/80"><X className="size-4" /></button>
            <h2 className="mb-3.5 mt-3 text-[24px] font-bold tracking-tight text-white">What are you adding?</h2>
            <div className="mb-5 flex items-center gap-2.5 rounded-2xl border border-white/14 bg-white/[0.04] px-3.5 py-3 text-white">
              <MapPin className="size-5 shrink-0 text-[#ff8a7d]" />
              <span className="min-w-0 leading-tight"><b className="block truncate text-[14px] font-semibold">{name ?? 'No site chosen'}</b><span className="text-[12px] text-[#b9aeb0]">{name ? 'Change the site on Home' : 'Pick a site on Home first'}</span></span>
            </div>
            <Tiles onClose={onClose} onFeed={() => setFeed(true)} />
          </motion.div>
        </>
      )}
    </AnimatePresence>
    </>
  )
}
