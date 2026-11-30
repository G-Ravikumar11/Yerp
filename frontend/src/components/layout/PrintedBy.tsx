import { useSession } from '@/lib/session'

/** A screen printed from the browser says who printed it at the foot of every page, as every document does. Not on screen. */
export function PrintedBy() {
  const { user } = useSession()
  if (!user?.name) return null
  const master = user.type === 'owner' && user.teamRole === 'owner'
  return <div className="pointer-events-none fixed inset-x-0 bottom-0 hidden text-center text-[8px] italic text-gray-400 print:block">Prepared by: {user.name}{master ? ' (Master)' : ''}</div>
}
