import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import { useFileBlob } from '@/components/data/FileView'
import { cn, compactINR } from '@/lib/utils'
import { redBtn } from './ui'

/** The photo used for a site that has none of its own yet. */
const FALLBACK = `${import.meta.env.BASE_URL}site/img/sites/giddaluru-c2.jpg`

export interface CardSite { id: number; name: string; cover?: string }

type Slide = { key: string; kind: 'approvals' | 'site' | 'none'; site?: CardSite }

/** One photo card: a label, a title and one red button over a photo. */
function Card({ photo, label, title, to, cta, wide }: { photo?: string; label: string; title: string; to: string; cta: string; wide: boolean }) {
  const own = useFileBlob(photo ?? '')
  return (
    <div className={cn('relative h-[188px] shrink-0 snap-start snap-always overflow-hidden rounded-[22px] bg-[image:var(--app-dark)] shadow-[0_18px_30px_-18px_rgb(0_0_0/0.55)]', wide ? 'w-[86%]' : 'w-full')}>
      <img src={FALLBACK} alt="" className="absolute inset-0 size-full object-cover" draggable={false} />
      {own.src && <img src={own.src} alt="" className="absolute inset-0 size-full object-cover" draggable={false} />}
      <span className="absolute inset-0 bg-gradient-to-b from-black/5 via-black/25 to-black/80" aria-hidden />
      <div className="absolute inset-x-4 bottom-[62px] text-white">
        <div className="text-[10.5px] font-bold uppercase tracking-[0.14em] text-[#ffb4a8]">{label}</div>
        <div className="mt-1 truncate font-[family-name:var(--font-display)] text-[19px] font-bold leading-tight">{title}</div>
      </div>
      <Link to={to} className={cn(redBtn, 'absolute bottom-3.5 left-4 h-10 px-4 text-[13.5px]')}>
        {cta} <ArrowRight className="size-4" />
      </Link>
    </div>
  )
}

/**
 * The photo card at the top of Home, one card for each site: swipe sideways to go from site to site. The site in view is
 * the site in use, so the rest of Home follows it, and choosing a site in the row below brings its card into view.
 * When approvals wait, their card comes first.
 */
export function SiteCards({ sites, currentId, onPick, waiting, waitingValue }: { sites: CardSite[]; currentId?: number; onPick: (id: number) => void; waiting: number; waitingValue: number }) {
  const slides: Slide[] = [
    ...(waiting > 0 ? [{ key: 'approvals', kind: 'approvals' as const }] : []),
    ...sites.map((s) => ({ key: `site-${s.id}`, kind: 'site' as const, site: s })),
  ]
  if (!slides.length) slides.push({ key: 'none', kind: 'none' })
  const wide = slides.length > 1

  const box = useRef<HTMLDivElement>(null)
  const touching = useRef(false)
  const timer = useRef(0)
  const first = useRef(true)
  const [at, setAt] = useState(0)

  // Where the card at `i` sits when it is at the left edge of the strip (past the strip's own padding).
  const left = (i: number) => {
    const el = box.current
    const card = el?.children[i] as HTMLElement | undefined
    return el && card ? card.offsetLeft - parseFloat(getComputedStyle(el).paddingLeft || '0') : 0
  }
  // The card nearest the left edge now.
  const nearest = () => {
    const el = box.current
    if (!el) return 0
    let best = 0
    for (let i = 0; i < slides.length; i++) if (Math.abs(left(i) - el.scrollLeft) < Math.abs(left(best) - el.scrollLeft)) best = i
    return best
  }

  const onPickRef = useRef(onPick)
  const slidesRef = useRef(slides)
  const currentRef = useRef(currentId)
  useEffect(() => {
    onPickRef.current = onPick
    slidesRef.current = slides
    currentRef.current = currentId
  })

  // The strip has come to rest on a site's card: that site is now the one in use.
  const settle = () => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => {
      if (touching.current) return
      const card = slidesRef.current[nearest()]
      if (card?.kind === 'site' && card.site && card.site.id !== currentRef.current) onPickRef.current(card.site.id)
    }, 140)
  }
  useEffect(() => () => window.clearTimeout(timer.current), [])

  // The site was chosen somewhere else (the row below): bring its card into view. At the start, go to the site in use
  // at once, unless approvals are first in line, which are shown first.
  useEffect(() => {
    const el = box.current
    const i = slides.findIndex((s) => s.site?.id === currentId)
    const start = first.current
    first.current = false
    if (!el || i < 0 || (start && slides[0].kind === 'approvals')) return
    if (nearest() !== i) el.scrollTo({ left: left(i), behavior: start ? 'auto' : 'smooth' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentId])

  return (
    <div>
      <div
        ref={box}
        role="group"
        aria-label="Your sites, swipe sideways"
        className="relative -mx-4 flex snap-x snap-mandatory gap-3 overflow-x-auto scroll-pl-4 px-4 pb-0.5 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        onScroll={() => { setAt(nearest()); settle() }}
        onTouchStart={() => { touching.current = true }}
        onTouchEnd={() => { touching.current = false; settle() }}
        onTouchCancel={() => { touching.current = false; settle() }}
      >
        {slides.map((s) =>
          s.kind === 'approvals' ? (
            <Card key={s.key} wide={wide} label={`${waiting} ${waiting === 1 ? 'approval' : 'approvals'}${waitingValue > 0 ? ` · ${compactINR(waitingValue)}` : ''}`} title="Clear them so work can move" to="/approvals" cta="Review" />
          ) : s.kind === 'site' && s.site ? (
            <Card key={s.key} wide={wide} photo={s.site.cover} label="Today on site" title={s.site.name} to={`/projects/programme?job=${s.site.id}`} cta="Open today" />
          ) : (
            <Card key={s.key} wide={false} label="Today on site" title="All quiet: nothing waits on you" to="/projects" cta="Open today" />
          ),
        )}
        <span className="w-1 shrink-0" aria-hidden />
      </div>
      {slides.length > 1 && (
        <div className="mt-2.5 flex justify-center gap-1.5" aria-hidden>
          {slides.map((s, i) => <span key={s.key} className={cn('h-1.5 rounded-full transition-all', i === at ? 'w-4 bg-primary' : 'w-1.5 bg-foreground/20')} />)}
        </div>
      )}
    </div>
  )
}
