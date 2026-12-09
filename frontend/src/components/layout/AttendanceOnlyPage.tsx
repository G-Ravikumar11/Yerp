import { LogOut } from 'lucide-react'
import { Button } from '@/components/ui'
import { ErrorPage } from '@/components/errors/ErrorPage'
import { ClockCard } from '@/features/staff/ClockCard'
import PhonePage from '@/features/staff/PhonePage'
import { post } from '@/lib/api'
import { forgetPush } from '@/lib/mobile'
import { appUrl } from '@/lib/paths'
import { forgetLocalData } from '@/lib/query'
import { initials, useSession } from '@/lib/session'
import { useErrorPage } from '@/stores/errorPage'
import { useOffline } from '@/stores/offline'

/**
 * The website for somebody kept for attendance only, in place of the whole frame: they clock in and out, and register
 * their phone (an iPhone sets up its passkey here, having no app). The server refuses them everything else
 * (core/permissions.py, ATTENDANCE_ONLY_PATHS); the phone app shows them the same (app-mobile/AttendanceOnlyShell.tsx).
 */
export function AttendanceOnlyPage() {
  const { user } = useSession()
  const shownError = useErrorPage((s) => s.shown)
  const clearError = useErrorPage((s) => s.clear)

  const signOut = async () => {
    await forgetPush()
    try { await post('/api/employee/auth/logout') } catch { /* already signed out, or no signal */ }
    useOffline.getState().clearQueue()
    await forgetLocalData()
    window.location.assign(appUrl('login?signedout=1'))
  }

  return (
    <div className="relative isolate min-h-dvh">
      {shownError && <ErrorPage overlay kind={shownError.kind} code={shownError.code} errorRef={shownError.ref} message={shownError.message} onBack={clearError} />}
      <header className="sticky top-0 z-30 border-b border-border bg-background/90 backdrop-blur">
        <div className="mx-auto flex h-14 max-w-3xl items-center gap-3 px-4">
          <span className="grid size-8 place-items-center rounded-full bg-gradient-to-br from-blue-500 to-blue-700 text-[11px] font-semibold text-white" aria-hidden>{initials(user?.name)}</span>
          <div className="min-w-0 flex-1 leading-tight">
            <p className="truncate text-sm font-semibold">{user?.name}</p>
            <p className="truncate text-xs text-muted-foreground">Attendance only</p>
          </div>
          <Button size="sm" variant="outline" onClick={() => void signOut()}><LogOut /> Sign out</Button>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-3xl space-y-6 px-4 py-6">
        <h1 className="sr-only">Attendance</h1>
        <ClockCard />
        <PhonePage />
      </main>
    </div>
  )
}
