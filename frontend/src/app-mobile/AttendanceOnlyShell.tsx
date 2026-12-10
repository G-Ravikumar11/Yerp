import { Suspense, useEffect } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { ChevronLeft, LogOut } from 'lucide-react'
import { Skeleton } from '@/components/ui'
import { ErrorPage } from '@/components/errors/ErrorPage'
import { PageErrorBoundary } from '@/components/layout/PageErrorBoundary'
import { post } from '@/lib/api'
import { DELETE_ACCOUNT_PATH, LegalLink, PRIVACY_PATH } from '@/lib/legal'
import { forgetPush, markScreensGood } from '@/lib/mobile'
import { appUrl } from '@/lib/paths'
import { forgetLocalData } from '@/lib/query'
import { initials, useSession } from '@/lib/session'
import { useErrorPage } from '@/stores/errorPage'
import { ClockPanel } from './ClockPanel'
import { PhoneRow } from './PhoneRow'
import { Sheet } from './ui'
import './app-theme.css'

/**
 * The phone app for somebody kept for attendance only: they clock in and out, and register this phone for signed
 * clock-in (My Phone, which an iPhone needs to set up its passkey). No tab bar, no sites, no menu - the server refuses
 * them everything else too (core/permissions.py, ATTENDANCE_ONLY_PATHS).
 */
export function AttendanceOnlyShell() {
  const { pathname } = useLocation()
  const go = useNavigate()
  const { user } = useSession()
  const shownError = useErrorPage((s) => s.shown)
  const clearError = useErrorPage((s) => s.clear)
  const onPhonePage = pathname.startsWith('/me/phone')

  useEffect(() => {
    document.documentElement.classList.add('app-ui')
    document.title = 'Attendance - Y ERP'
    const t = window.setTimeout(markScreensGood, 1500)
    return () => {
      window.clearTimeout(t)
      document.documentElement.classList.remove('app-ui')
    }
  }, [])
  useEffect(() => {
    clearError()
    // Anywhere else in the app is not theirs: back to the clock.
    if (pathname !== '/' && !pathname.startsWith('/me/phone')) go('/', { replace: true })
  }, [pathname, clearError, go])

  const signOut = async () => {
    await forgetPush()
    try { await post('/api/employee/auth/logout') } catch { /* already signed out, or no signal */ }
    await forgetLocalData()
    window.location.assign(appUrl('login?signedout=1'))
  }

  return (
    <div className="relative isolate min-h-dvh">
      {shownError && <ErrorPage overlay kind={shownError.kind} code={shownError.code} errorRef={shownError.ref} message={shownError.message} onBack={clearError} />}
      {onPhonePage && (
        <header className="sticky top-0 z-30 flex h-12 items-center gap-1 border-b border-border bg-[var(--app-glass)] backdrop-blur-xl pl-[max(0.5rem,env(safe-area-inset-left))] pr-[max(0.5rem,env(safe-area-inset-right))]">
          <button type="button" onClick={() => go('/')} className="flex h-10 items-center gap-0.5 rounded-xl pl-1 pr-3 text-[15px] font-medium text-primary active:opacity-60">
            <ChevronLeft className="size-6" />Back
          </button>
          <span className="min-w-0 flex-1 truncate pr-14 text-center text-[15px] font-semibold">My Phone</span>
        </header>
      )}
      <main id="main" className="mx-auto w-full max-w-xl pb-[calc(32px+env(safe-area-inset-bottom))] pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))] pt-[max(1rem,env(safe-area-inset-top))]">
        {onPhonePage ? (
          <PageErrorBoundary resetKey={pathname}>
            <Suspense fallback={<div className="space-y-4" role="status" aria-label="Loading"><Skeleton className="h-9 w-48" /><Skeleton className="h-48 w-full rounded-lg" /></div>}>
              <Outlet />
            </Suspense>
          </PageErrorBoundary>
        ) : (
          <>
            <Sheet className="flex items-center gap-3.5">
              <span className="grid size-12 shrink-0 place-items-center rounded-full bg-[image:var(--app-grad)] font-[family-name:var(--font-display)] text-lg font-bold text-white" aria-hidden>{initials(user?.name)}</span>
              <div className="min-w-0 flex-1 leading-tight">
                <h1 className="truncate font-[family-name:var(--font-display)] text-[18px] font-bold tracking-tight">{user?.name}</h1>
                <p className="text-[13px] text-muted-foreground">Clock in and out here. This sign-in is for attendance only.</p>
              </div>
            </Sheet>
            <ClockPanel />
            <div className="mt-3"><PhoneRow /></div>
            <button type="button" onClick={() => void signOut()} className="mt-6 flex h-[52px] w-full items-center justify-center gap-2 rounded-full border border-[color-mix(in_srgb,var(--primary)_30%,var(--border))] bg-card text-[15px] font-bold text-primary active:opacity-80">
              <LogOut className="size-[18px]" />Sign out
            </button>
            <nav aria-label="Privacy" className="mt-5 flex justify-center gap-5 text-[13.5px] text-muted-foreground">
              <LegalLink path={PRIVACY_PATH} className="underline-offset-2 hover:underline">Privacy policy</LegalLink>
              <LegalLink path={DELETE_ACCOUNT_PATH} className="underline-offset-2 hover:underline">Delete my account</LegalLink>
            </nav>
          </>
        )}
      </main>
    </div>
  )
}
