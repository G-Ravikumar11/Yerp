import { Suspense, useEffect, useState, type CSSProperties } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { ChevronLeft } from 'lucide-react'
import { Button, Skeleton } from '@/components/ui'
import { CompanyNotice } from '@/components/company/CompanyNotice'
import { PageErrorBoundary } from '@/components/layout/PageErrorBoundary'
import { SyncIndicator } from '@/components/layout/SyncIndicator'
import { ErrorPage } from '@/components/errors/ErrorPage'
import { useErrorPage } from '@/stores/errorPage'
import { useInbox } from '@/api/approvals'
import { attachNavigator } from '@/lib/deepLink'
import { useNativeTabBar } from '@/lib/glassTabBar'
import { ShellTitle } from '@/lib/shellTitle'
import { markScreensGood, registerPush } from '@/lib/mobile'
import { trailFor } from '@/lib/nav'
import { REFUSED_TEXT, useRefusedNotOffline } from '@/lib/blocked'
import { appUrl } from '@/lib/paths'
import { staffMenu, useSession } from '@/lib/session'
import { cn } from '@/lib/utils'
import { useOffline } from '@/stores/offline'
import { AddSheet } from './AddSheet'
import { AttendanceOnlyShell } from './AttendanceOnlyShell'
import { TabBar } from './TabBar'
import { TAB_TITLES, TABS } from './tabs'
import '@fontsource-variable/plus-jakarta-sans'
import '@fontsource-variable/space-grotesk'
import './app-theme.css'

/**
 * The frame of the phone app, in place of the website's sidebar and top bar: the screen, a bottom tab bar, and the
 * sheet the + opens. Only the installed app (and a browser asked for it) draws this; the website never does.
 */
export default function MobileShell() {
  const { user } = useSession()
  // Somebody kept for attendance only gets the clock and their phone, and none of the rest of the app.
  return user?.attendanceOnly ? <AttendanceOnlyShell /> : <FullShell />
}

function FullShell() {
  const { pathname } = useLocation()
  const go = useNavigate()
  const { isLoading, isAnonymous, error, user } = useSession()
  // Asked again, a server that answers means the phone is online and it was the request that was refused.
  const refused = useRefusedNotOffline(error)
  const [adding, setAdding] = useState(false)
  const isTab = TABS.has(pathname)
  // The iPhone app draws the bar natively (lib/glassTabBar.ts); everywhere else the web bar below is the one.
  const waiting = useInbox().data?.mine ?? 0
  const bar = useNativeTabBar({ pathname, waiting, covered: adding, go, onAdd: () => setAdding(true) })
  const title = TAB_TITLES[pathname] ?? trailFor(pathname, staffMenu(user)).at(-1)?.label ?? ''

  useEffect(() => {
    document.title = `${title || 'Y ERP'} - Y ERP`
  }, [title])
  // The phone app's look (app-theme.css) is scoped to this class on <html>, so a dialog that opens outside this element is
  // restyled with the rest, and it goes the moment the shell does.
  useEffect(() => {
    document.documentElement.classList.add('app-ui')
    return () => document.documentElement.classList.remove('app-ui')
  }, [])
  useEffect(() => {
    if (isAnonymous && (import.meta.env.PROD || import.meta.env.VITE_API_BASE_URL)) window.location.assign(appUrl('login'))
  }, [isAnonymous])
  useEffect(() => {
    if (isLoading || isAnonymous || error) return
    void registerPush()
    // What this person entered without signal goes up now that it is known who they are.
    void useOffline.getState().flush()
    // Signed in and still standing after a moment: these screens are good (the updater keeps them).
    const t = window.setTimeout(markScreensGood, 1500)
    return () => window.clearTimeout(t)
  }, [isLoading, isAnonymous, error])
  // A tapped notification opens its screen from here, by moving inside the app (lib/deepLink.ts).
  useEffect(() => attachNavigator((to) => go(to)), [go])
  useEffect(() => {
    window.scrollTo({ top: 0 })
    setAdding(false)
  }, [pathname])
  // A press the server turned away, or that never reached it (too far from the site, a server fault, no signal), is answered with
  // the error page over the screen, as on the website; without it here the screen stayed as it was and said nothing. It belongs to
  // the screen it happened on: going somewhere else closes it.
  const shownError = useErrorPage((s) => s.shown)
  const clearError = useErrorPage((s) => s.clear)
  useEffect(() => {
    clearError()
  }, [pathname, clearError])

  return (
    // --tabbar is the height of the bottom bar: shorter when the phone is turned on its side, so the screen keeps its room.
    // The sides keep clear of a camera cut-out or a fold (the safe-area insets), which only show up when turned.
    <div
      className="relative isolate min-h-dvh [--tabbar:78px] [@media(max-height:480px)]:[--tabbar:70px]"
      style={bar.height ? ({ '--tabbar': `${bar.height}px` } as CSSProperties) : undefined}
    >
      {shownError && <ErrorPage overlay kind={shownError.kind} code={shownError.code} errorRef={shownError.ref} message={shownError.message} onBack={clearError} />}
      {!isTab && (
        <header className="sticky top-0 z-30 flex h-12 items-center gap-1 border-b border-border bg-[var(--app-glass)] backdrop-blur-xl pl-[max(0.5rem,env(safe-area-inset-left))] pr-[max(0.5rem,env(safe-area-inset-right))]">
          <button type="button" onClick={() => (window.history.length > 1 ? go(-1) : go('/'))} className="flex h-10 items-center gap-0.5 rounded-xl pl-1 pr-3 text-[15px] font-medium text-primary active:opacity-60">
            <ChevronLeft className="size-6" />Back
          </button>
          <span className="min-w-0 flex-1 truncate pr-14 text-center text-[15px] font-semibold">{title}</span>
        </header>
      )}
      <main id="main" className={cn(
          'mx-auto w-full pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))] pb-[calc(var(--tabbar)+32px+env(safe-area-inset-bottom))]',
          // The four tabs read as one column that widens with the screen (phone, large phone, tablet, unfolded); every other
          // screen is the website's own and takes the whole width, up to a size where a line would be too long to follow.
          isTab ? 'max-w-xl pt-3 md:max-w-3xl xl:max-w-5xl' : 'min-w-0 max-w-[1600px] overflow-x-clip pt-4',
        )}>
        {!isLoading && !isAnonymous && !pathname.startsWith('/settings') && pathname === '/more' && <CompanyNotice />}
        {isLoading ? (
          <div className="space-y-4" role="status" aria-label="Loading"><Skeleton className="h-9 w-48" /><Skeleton className="h-48 w-full rounded-lg" /></div>
        ) : isAnonymous || error ? (
          <div className="py-24 text-center">
            <h1 className="text-2xl font-semibold">{refused ? 'The server did not take that' : error ? 'Could not reach the server' : 'Please sign in'}</h1>
            <p className="mt-2 text-[15px] text-muted-foreground">{refused ? REFUSED_TEXT : error ? 'Check the connection and try again.' : 'Your session has ended, or you have not signed in yet.'}</p>
            {error ? (
              <Button className="mt-6" onClick={() => window.location.reload()}>Try again</Button>
            ) : (
              <Button asChild className="mt-6"><a href={appUrl('login')}>Go to sign in</a></Button>
            )}
          </div>
        ) : (
          <PageErrorBoundary resetKey={pathname}>
            <Suspense fallback={<div className="space-y-4" role="status" aria-label="Loading"><Skeleton className="h-9 w-48" /><Skeleton className="h-64 w-full rounded-lg" /></div>}>
              <ShellTitle.Provider value={isTab ? '' : title}><Outlet /></ShellTitle.Provider>
            </Suspense>
          </PageErrorBoundary>
        )}
      </main>
      {/* Changes kept on this phone, with Retry and Remove, just above the tab bar; nothing shows while all has been sent. */}
      <div className="pointer-events-none fixed inset-x-0 bottom-[calc(var(--tabbar)+22px+env(safe-area-inset-bottom))] z-40 flex justify-center">
        <SyncIndicator className="pointer-events-auto rounded-full px-4 py-2 shadow-[var(--app-card-shadow)]" />
      </div>
      {bar.webBar && <TabBar onAdd={() => setAdding(true)} />}
      <AddSheet open={adding} onClose={() => setAdding(false)} />
    </div>
  )
}
