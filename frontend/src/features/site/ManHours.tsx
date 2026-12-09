import { useEffect, useRef, useState } from 'react'
import { inr } from './lib'
import { useContent } from './siteContent'
import { apiPath } from './siteApi'

/** How often the figure is fetched again (the server works it out at most once a minute); in between it runs on by
 *  itself, so it keeps step when people clock in or out and when a gang's day ends. */
const REFRESH_MS = 60 * 1000

/** The man-hours worked without a lost-time incident, as the server counts them (/api/public/safe-man-hours), running on
 *  each second at `per_hour` hours an hour - one for each person at work. Never goes back: a fresh count a few seconds
 *  behind what is already shown leaves the figure where it is. Null until it arrives, and if the server cannot be reached. */
export function useManHours() {
  const [hours, setHours] = useState<number | null>(null)
  const base = useRef<{ hours: number; perHour: number; at: number } | null>(null)
  useEffect(() => {
    let gone = false
    const shown = () => {
      const b = base.current
      return b ? b.hours + (b.perHour * (Date.now() - b.at)) / 3_600_000 : 0
    }
    const load = () => fetch(apiPath('/api/public/safe-man-hours'))
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { hours?: number; per_hour?: number } | null) => {
        if (gone || !d || typeof d.hours !== 'number') return
        const now = shown()
        base.current = { hours: Math.max(d.hours, now), perHour: Math.max(0, d.per_hour ?? 0), at: Date.now() }
        setHours(base.current.hours)
      })
      .catch(() => undefined)
    void load()
    const tick = window.setInterval(() => { if (base.current?.perHour) setHours(shown()) }, 1000)
    const again = window.setInterval(() => void load(), REFRESH_MS)
    return () => { gone = true; window.clearInterval(tick); window.clearInterval(again) }
  }, [])
  return { hours, running: (base.current?.perHour ?? 0) > 0 }
}

const two = (n: number) => String(n).padStart(2, '0')

/** Hours as the counter shows them: whole hours in Indian grouping, then minutes and seconds. */
export function clock(h: number) {
  const s = Math.floor(h * 3600)
  return { whole: inr(Math.floor(s / 3600)), rest: `${two(Math.floor((s % 3600) / 60))}:${two(s % 60)}` }
}

/** The live counter under the opening's title block: drawn as one more strip of the drawing's title block, the hours in
 *  large figures, the minutes and seconds in red pen. Shown once past the level set in Settings -> Website. */
export function ManHours() {
  const { SITE } = useContent()
  const { hours, running } = useManHours()
  const from = SITE.options.safeHoursFrom ?? 0
  if (hours == null || hours <= 0 || hours < from) return null
  const c = clock(hours)
  return (
    <div className="mhours" role="group" aria-label="Safe man-hours">
      <small>Safe man-hours without a lost-time incident</small>
      <p className="num" aria-label={`${c.whole} man-hours`}>
        <b>{c.whole}</b><span className="rest" aria-hidden="true">:{c.rest}</span>
      </p>
      <small className={running ? 'live' : undefined}>{running ? 'Counting live from attendance and site diaries' : 'From attendance and site diaries'}</small>
    </div>
  )
}
