import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Check, Cpu, Download, Fingerprint, History, KeyRound, MapPin, RadioTower, RefreshCw, Search, Users, X } from 'lucide-react'
import { Badge, Button, Card, ConfirmDialog, Input, Modal, Select, Stat, StatGrid, Tabs } from '@/components/ui'
import { apiUrl, get, post, put } from '@/lib/api'
import { toast } from '@/stores/toast'
import { projectLabel, useProjects } from '@/api/projects'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'
import { PunchHistory } from './PunchHistory'
import { filtering, machineShown, namesDiffer, NO_FILTERS, numberShown, officeProblems, personShown, spoken, type BioFilters, type OfficeReport } from './biometricReport'
import { jump } from '@/components/data/cardViews'

interface Device {
  id: number; device_code: string; name: string; job_id: number | null; site: string; last_punch_at: string
  /** The machine's serial number: how it is known when it sends to Y ERP itself. */
  serial?: string
  direction?: string
  /** When it last called Y ERP itself, and when it last called the office's eTimeTrackLite (as that says). */
  last_push_at?: string
  office_ping?: string
}
/** Machines sending to Y ERP themselves (ADMS / cloud server), and where Y ERP passes their messages on. */
interface Push {
  forward: string
  last_push: string
  waiting: number
  oldest_waiting: string
  forward_answering: boolean | null
  forward_error: string
  server: string
}
interface Person {
  id: number; name: string; employee_code: string; biometric_id: string
  /** Their newest punch this week, with the name the attendance system gave it. */
  last_punch?: { at: string; name: string; device: string } | null
}
interface Status {
  connected: boolean
  last_sync: string
  minutes_since_sync: number | null
  agent: string
  /** What the office program said of its last run (version 4 on). */
  report?: OfficeReport | null
  punches_today: number
  people_today: number
  devices: Device[]
  /** Newest first; unmatched_total says how many there are in all. */
  unmatched: { biometric_id: string; punches: number; last: string; name: string; suggestion: { id: number; name: string } | null; devices?: string[]; last_device?: string }[]
  unmatched_total?: number
  employees: Person[]
  /** A "send again from" day the Master asked for, until the office program picks it up on its next call. */
  resend_from?: string
  push?: Push
}

const KEY = ['attendance', 'biometric']
const INVALIDATE = [KEY, ['attendance']]
const SHOWN = 100     // rows drawn at once; the filters reach the rest
type Part = 'people' | 'numbers' | 'machines'
type Unmatched = Status['unmatched'][number]

/**
 * Attendance from the biometric machines. A small program in the office reads the attendance system (eSSL
 * eTimeTrackLite) and sends each punch here; this tab shows whether it is arriving, which machine stands at which site,
 * and the punches that belong to nobody yet because a person's number on the machine is not their employee code.
 */
export function BiometricTab() {
  const { can, user } = useSession()
  const master = user?.type === 'owner' && user.teamRole === 'owner'       // only the Master makes the key
  const q = useQuery({ queryKey: KEY, queryFn: () => get<Status>('/api/biometric/status'), refetchInterval: 60_000 })
  const projects = useProjects()
  const [key, setKey] = useState('')
  const [f, setF] = useState<BioFilters>(NO_FILTERS)
  const [part, setPart] = useState<Part>('people')
  // Whose punches are open: a person, everybody (null), or nobody's (undefined).
  const [history, setHistory] = useState<{ id: number; name: string } | null | undefined>(undefined)
  const pick = <K extends keyof BioFilters>(k: K, v: BioFilters[K]) => setF((x) => ({ ...x, [k]: v }))
  const [today] = useState(() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` })
  const [asking, setAsking] = useState(false)
  const make = useAction(() => post<{ key: string }>('/api/biometric/key'), { invalidate: [KEY], success: false, onSuccess: (r) => { setKey(r.key); setAsking(false) } })
  const [downloading, setDownloading] = useState(false)
  const [confirmPackage, setConfirmPackage] = useState(false)
  // The set-up package: the office program with this company's address and a new key already in it.
  const downloadPackage = async () => {
    setDownloading(true)
    try {
      const res = await fetch(apiUrl('/api/biometric/setup-package'), { method: 'POST', credentials: 'include' })
      if (!res.ok) throw new Error(res.status === 403 ? 'Only the Master can make the set-up package.' : 'Could not make the package. Try again.')
      const blob = await res.blob()
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob)
      a.download = 'YERP-biometric-setup.zip'
      document.body.appendChild(a)
      a.click()
      a.remove()
      setTimeout(() => URL.revokeObjectURL(a.href), 10_000)
      toast.success('Downloaded. Unzip it on the office computer and double-click SETUP.bat.')
      void q.refetch()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not make the package.')
    } finally {
      setDownloading(false)
      setConfirmPackage(false)
    }
  }
  // Send again from a day (greytHR calls it a back sweep): the office program reads from that day and sends every punch,
  // so punches a machine gave eTimeTrackLite late, or that went missing, arrive. Y ERP keeps none twice.
  const [resendDay, setResendDay] = useState<string | null>(null)
  const resend = useAction((day: string) => post<{ message: string }>('/api/biometric/resend', { from: day }), { invalidate: [KEY], onSuccess: () => setResendDay(null) })
  const [earliest] = useState(() => { const d = new Date(); d.setDate(d.getDate() - 62); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` })
  const match = useAction((v: { id: number; number: string }) => put<{ message: string }>(`/api/biometric/employees/${v.id}`, { biometric_id: v.number }), { invalidate: INVALIDATE })
  const rematch = useAction(() => post<{ message: string }>('/api/biometric/rematch'), { invalidate: INVALIDATE })
  const s = q.data
  const manage = can('people.manage')
  const late = s?.minutes_since_sync ?? null
  const problems = officeProblems(s?.report, undefined, (s?.devices ?? []).map((d) => d.last_punch_at ?? '').sort().pop() ?? '')
  const failing = !!s?.report?.error && late !== null && late <= 10
  const sites = (projects.data ?? []).map((p) => ({ value: p.id, label: projectLabel(p) }))
  // What the filters leave of each list.
  const machines = s?.devices ?? []
  const people = s?.employees ?? []
  const numbers = s?.unmatched ?? []
  const shownMachines = machines.filter((d) => machineShown(d, f, today, machines))
  const shownNumbers = numbers.filter((u) => numberShown(u, f, today, machines))
  const shownPeople = people.filter((p) => personShown(p, f, today, machines))
  // Only sites that have a machine, and head office where a machine has none.
  const machineSites = [
    ...(machines.some((d) => d.job_id === null) ? [{ value: 'office', label: 'Head office (no site)' }] : []),
    ...sites.filter((x) => machines.some((d) => d.job_id === x.value)).map((x) => ({ value: String(x.value), label: x.label })),
  ]
  const machineName = (code: string) => {
    const d = machines.find((m) => m.device_code === code)
    return d?.name && d.name !== `Machine ${code}` ? d.name : `Machine ${code}`
  }
  const newestPunch = machines.reduce((m, d) => (d.last_punch_at > m ? d.last_punch_at : m), '')
  const state = !s?.connected ? 'off' : late === null ? 'waiting' : failing ? 'failing' : late > 10 ? 'silent' : problems.some((p) => p.stalled) ? 'stalled' : 'working'
  const stateText = { off: 'Not set up', waiting: 'No punches yet', failing: 'Failing', working: 'Working', stalled: 'Running, but no punches coming', silent: `Silent for ${late === null ? '' : late >= 2880 ? `${Math.round(late / 1440)} days` : late >= 120 ? `${Math.round(late / 60)} hours` : `${late} minutes`}` }[state]
  const dot = { off: 'bg-muted-foreground', waiting: 'bg-muted-foreground', failing: 'bg-danger', working: 'bg-success', stalled: 'bg-warning', silent: 'bg-warning' }[state]
  // A card opens its own list with every other filter off.
  const openList = (to: typeof part, only: Partial<BioFilters> = {}) => ({ onClick: () => { setPart(to); setF({ ...NO_FILTERS, ...only }); jump('bio-lists').onClick() } })
  const shown = { people: [shownPeople.length, people.length], numbers: [shownNumbers.length, numbers.length], machines: [shownMachines.length, machines.length] }[part]

  return (
    <>
      <Card className="mb-4 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex min-w-0 items-center gap-3">
            <span className="relative grid size-10 shrink-0 place-items-center rounded-full bg-muted" aria-hidden>
              <span className={`size-3 rounded-full ${dot}`} />
              {state === 'working' && <span className={`absolute size-3 animate-ping rounded-full opacity-60 ${dot}`} />}
            </span>
            <div className="min-w-0">
              <p className="text-sm font-semibold">Office sync <span className="ml-1 font-normal text-muted-foreground">-</span> <span className={state === 'working' ? 'text-success' : state === 'failing' ? 'text-danger' : state === 'silent' || state === 'stalled' ? 'text-warning' : ''}>{stateText}</span></p>
              <p className="truncate text-xs text-muted-foreground">
                {s?.last_sync ? `Last heard ${spoken(s.last_sync, today)}` : 'Make a key and start the program on the office computer'}
                {s?.agent ? ` · ${s.agent}` : ''}
              </p>
              {/* "Working" only says the program checks in; this says when a punch last actually came. */}
              {newestPunch && <p className="truncate text-xs text-muted-foreground">Newest punch received {spoken(newestPunch, today)}</p>}
              {/* Version 10 reads the machines itself while eTimeTrackLite is closed or behind. */}
              {!!s?.report?.machines_reached && <p className="truncate text-xs text-muted-foreground" title={s.report.machines}>Reads the machines itself when eTimeTrackLite is closed - {s.report.machines_reached} answered last time</p>}
              {s?.resend_from && <p className="text-xs text-info">Asked the office computer to send every punch again from {spoken(`${s.resend_from} 00:00:00`, today).replace(/ 00:00$/, '').replace(/^(Today|Yesterday)$/, (w) => w.toLowerCase())} - it does on its next call, within a minute or two.</p>}
            </div>
          </div>
          {master && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" loading={downloading} onClick={() => (s?.connected ? setConfirmPackage(true) : void downloadPackage())}><Download /> Set-up package</Button>
              {s?.connected && <Button size="sm" variant="outline" onClick={() => setResendDay(today)}><History /> Send again</Button>}
              <Button size="sm" variant="ghost" onClick={() => setAsking(true)}><KeyRound /> Key only</Button>
            </div>
          )}
        </div>
        {(problems.length > 0 || (s?.connected && late !== null && late > 10)) && (
          <ul aria-label="What the office program reports" className="mt-3 space-y-1.5 border-t border-border pt-3">
            {s?.connected && late !== null && late > 10 && (
              <li className="rounded-lg bg-warning-soft px-3 py-2 text-[13px]">
                Nothing heard from the office computer since {spoken(s.last_sync, today)}. On that computer, run <strong>run_now.bat</strong> in the biometric folder: it says what is wrong. <strong>SETUP.bat</strong> puts the every-minute task back.
              </li>
            )}
            {problems.map((p) => (
              <li key={p.text} className={p.tone === 'danger' ? 'rounded-lg bg-danger-soft px-3 py-2 text-[13px] text-danger' : 'rounded-lg bg-warning-soft px-3 py-2 text-[13px]'}>{p.text}</li>
            ))}
          </ul>
        )}
        {master && !s?.connected && (
          <ol className="mt-3 list-decimal space-y-0.5 border-t border-border pl-5 pt-3 text-[13px] text-muted-foreground">
            <li>On the office computer that holds the attendance database, open this page and press <strong>Set-up package</strong>.</li>
            <li>Unzip it, double-click <strong>SETUP.bat</strong> and click Yes. It does the rest in about a minute, on any Windows from 7 to 11.</li>
            <li>This page then says <strong>Working</strong>, and attendance arrives by itself.</li>
          </ol>
        )}
      </Card>

      <StatGrid className="xl:grid-cols-4">
        <Stat onClick={() => setHistory(null)} label="Punches today" value={String(s?.punches_today ?? 0)} loading={q.isPending} />
        <Stat {...openList('people', { when: 'today' })} label="People in by machine today" value={String(s?.people_today ?? 0)} loading={q.isPending} />
        <Stat {...openList('machines')} label="Machines" value={String(machines.length)} sub={`${machines.filter((d) => (d.last_punch_at ?? '').startsWith(today)).length} punched today`} loading={q.isPending} />
        <Stat {...openList('numbers')} label="Numbers to match" value={String(s?.unmatched_total ?? numbers.length)} tone={numbers.length ? 'warning' : undefined}
          sub={numbers.length ? (() => { const n = numbers.reduce((t, u) => t + u.punches, 0); return `${n} punch${n === 1 ? '' : 'es'} waiting` })() : 'Every punch has its person'} loading={q.isPending} />
      </StatGrid>

      <div id="bio-lists" className="mb-3 flex scroll-mt-28 flex-wrap items-center justify-between gap-3">
        <Tabs label="Biometric lists" value={part} onChange={(v) => { setPart(v); setF((x) => ({ ...x, people: '', numbers: '' })) }} items={[
          { value: 'people', label: 'People', count: people.length },
          { value: 'numbers', label: 'Numbers to match', count: s?.unmatched_total ?? numbers.length },
          { value: 'machines', label: 'Machines', count: machines.length },
        ]} />
        {part === 'numbers' && manage && <Button size="sm" variant="outline" loading={rematch.isPending} onClick={() => rematch.mutate()}><RefreshCw /> Match again</Button>}
        {part === 'people' && <Button size="sm" variant="outline" onClick={() => setHistory(null)}><Download /> Everybody's punches</Button>}
      </div>

      <Card className="overflow-hidden">
        <div aria-label="Filters" role="group" className="flex flex-wrap items-center gap-2 border-b border-border bg-muted/30 p-3">
          {part !== 'machines' && <div className="relative min-w-52 flex-1 sm:max-w-72">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input aria-label="Find a number, a name or an employee code" placeholder="Find a number, name or code"
              className="h-9 pl-8" value={f.text} onChange={(e) => pick('text', e.target.value)} />
          </div>}
          <Select aria-label="Machine" className="h-9 w-40" value={f.machine} placeholder="All machines" onChange={(e) => pick('machine', e.target.value)}
            options={machines.map((d) => ({ value: d.device_code, label: machineName(d.device_code) }))} />
          <Select aria-label="Site" className="h-9 w-44" value={f.site} placeholder="All sites" onChange={(e) => pick('site', e.target.value)} options={machineSites} />
          <Select aria-label="Last punch" className="h-9 w-36" value={f.when} placeholder="Any time" onChange={(e) => pick('when', e.target.value as BioFilters['when'])}
            options={[{ value: 'today', label: 'Today' }, { value: 'yesterday', label: 'Yesterday' }, { value: 'week', label: 'Last 7 days' }, { value: 'older', label: 'Not in 7 days' }]} />
          {part === 'people' && (
            <Select aria-label="Which people" className="h-9 w-48" value={f.people} placeholder="Everybody" onChange={(e) => pick('people', e.target.value as BioFilters['people'])}
              options={[{ value: 'punched', label: 'Punched this week' }, { value: 'none', label: 'No punch this week' }, { value: 'differs', label: 'Machine says another name' }, { value: 'nonumber', label: 'No number set' }]} />
          )}
          {part === 'numbers' && (
            <Select aria-label="Which numbers" className="h-9 w-48" value={f.numbers} placeholder="All numbers" onChange={(e) => pick('numbers', e.target.value as BioFilters['numbers'])}
              options={[{ value: 'suggested', label: 'Looks like somebody' }, { value: 'named', label: 'With a name' }, { value: 'unnamed', label: 'With no name' }]} />
          )}
          {filtering(f) && <Button size="sm" variant="ghost" onClick={() => setF(NO_FILTERS)}><X /> Clear</Button>}
          <span className="ml-auto text-xs text-muted-foreground tabular">{filtering(f) ? `${shown[0]} of ${shown[1]}` : `${shown[1]}`} shown{shown[0] > SHOWN ? ` · first ${SHOWN}` : ''}</span>
        </div>

        {part === 'people' && (
          shownPeople.length === 0 ? <Empty icon={<Users />} text={people.length ? 'Nobody matches the filters.' : 'No employees yet.'} /> : (
            <>
              <p className="border-b border-border px-4 py-2 text-xs text-muted-foreground">A punch is matched on the employee code. Fill a number only where the machine knows the person by another one.</p>
              <ul className="divide-y divide-border">{shownPeople.slice(0, SHOWN).map((p) => <PersonRow key={p.id} p={p} manage={manage} today={today} machineName={machineName} onOpen={() => setHistory({ id: p.id, name: p.name })} />)}</ul>
            </>
          )
        )}

        {part === 'numbers' && (
          shownNumbers.length === 0 ? <Empty icon={<Check />} text={numbers.length ? 'No number matches the filters.' : 'Every punch belongs to somebody.'} /> : (
            <>
              <p className="border-b border-border px-4 py-2 text-xs text-muted-foreground">These numbers came from the machines and match no employee. Give each its person: their punches count at once.</p>
              <ul className="divide-y divide-border">
                {shownNumbers.slice(0, SHOWN).map((u) => <NumberRow key={u.biometric_id} u={u} today={today} manage={manage} people={people} machineName={machineName}
                  busy={match.isPending && match.variables?.number === u.biometric_id} onMatch={(id) => match.mutate({ id, number: u.biometric_id })} />)}
              </ul>
              {!filtering(f) && (s?.unmatched_total ?? 0) > numbers.length && <p className="border-t border-border px-4 py-2 text-xs text-muted-foreground">{s?.unmatched_total} numbers in all; the newest {numbers.length} are listed.</p>}
            </>
          )
        )}

        {part === 'machines' && (
          shownMachines.length === 0 ? <Empty icon={<Cpu />} text={machines.length ? 'No machine matches the filters.' : 'No machine has sent a punch yet. Each appears here the first time it does.'} /> : (
            <>
              {s?.push && <PushPanel push={s.push} master={master} today={today} />}
              <div className="grid gap-3 p-3 sm:grid-cols-2 xl:grid-cols-3">{shownMachines.map((d) => <MachineCard key={d.id} d={d} sites={sites} manage={manage} today={today} />)}</div>
            </>
          )
        )}
      </Card>

      {history !== undefined && <PunchHistory person={history} onClose={() => setHistory(undefined)} />}
      <ConfirmDialog open={confirmPackage} onOpenChange={setConfirmPackage} title="Make a new set-up package?" confirmLabel="Download"
        description="It carries a new key, so the key in use stops working: the program on the office computer sends nothing until it is set up again from this package." loading={downloading} onConfirm={() => void downloadPackage()} />
      <ConfirmDialog open={asking} onOpenChange={setAsking} title={s?.connected ? 'Make a new key?' : 'Make the key'} confirmLabel="Make the key"
        description={s?.connected ? 'The key in use stops working at once: the office program sends nothing until the new key is put in its settings.' : 'It is shown once. Put it in the sync program\'s settings file on the office computer.'}
        loading={make.isPending} onConfirm={() => make.mutate()} />
      <Modal open={resendDay !== null} onOpenChange={(o) => !o && setResendDay(null)} title="Send the punches again" size="sm"
        description="The office computer reads the attendance database again from this day and sends every punch it finds. Punches Y ERP already has are not counted twice; any it missed are added and the day's hours worked out again."
        footer={<>
          <Button variant="ghost" onClick={() => setResendDay(null)}>Cancel</Button>
          <Button loading={resend.isPending} disabled={!resendDay} onClick={() => resendDay && resend.mutate(resendDay)}>Send again</Button>
        </>}>
        <label className="block text-[13px] font-medium" htmlFor="resend-from">From</label>
        <Input id="resend-from" type="date" className="mt-1" min={earliest} max={today} value={resendDay ?? ''} onChange={(e) => setResendDay(e.target.value)} />
        <p className="mt-2 text-xs text-muted-foreground">Up to 62 days back. It only finds what eTimeTrackLite has downloaded from the machines.</p>
      </Modal>
      <Modal open={!!key} onOpenChange={(o) => !o && setKey('')} title="The key for the sync program" size="md"
        description="Copy it now into the program's settings (config.ini, api_key). It is not shown again; anybody holding it can send attendance, so do not share it."
        footer={<Button onClick={() => { void navigator.clipboard?.writeText(key) }}>Copy</Button>}>
        <Input readOnly value={key} className="font-mono text-xs" onFocus={(e) => e.currentTarget.select()} />
      </Modal>
    </>
  )
}

function Empty({ icon, text }: { icon: React.ReactNode; text: string }) {
  return (
    <div className="grid place-items-center gap-2 px-4 py-10 text-center text-sm text-muted-foreground">
      <span className="grid size-10 place-items-center rounded-full bg-muted [&_svg]:size-5" aria-hidden>{icon}</span>
      {text}
    </div>
  )
}

/**
 * A machine can be given one "cloud server". Given Y ERP's, it sends each punch here the moment it is made - with no
 * office computer in between - and Y ERP passes everything on to the server it sent to before, so eTimeTrackLite keeps
 * getting it too. While that server is off, what it missed waits here and goes when it is back.
 */
function PushPanel({ push, master, today }: { push: Push; master: boolean; today: string }) {
  const [url, setUrl] = useState(push.forward)
  const save = useAction(() => put<{ message: string }>('/api/biometric/forward', { url }), { invalidate: [KEY] })
  return (
    <div className="border-b border-border p-4 text-[13px]">
      <p className="flex items-center gap-2 font-medium"><RadioTower className="size-4 text-primary" aria-hidden /> Machines sending straight to Y ERP
        {push.last_push && <span className="font-normal text-muted-foreground">· last call {spoken(push.last_push, today)}</span>}</p>
      <p className="mt-1 text-muted-foreground">
        On each machine: Menu → Comm. → Cloud Server Setting. Server address <strong className="font-mono text-foreground">{push.server}</strong>, port <strong className="font-mono text-foreground">443</strong>, HTTPS on.
        The machine's serial number (Menu → System Info) must be on its card below - the office program fills it in from eTimeTrackLite.
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <label htmlFor="bio-forward" className="font-medium">Also pass every message on to</label>
        <Input id="bio-forward" disabled={!master} className="h-9 w-72 font-mono text-xs" placeholder="http://office public address:port" value={url} onChange={(e) => setUrl(e.target.value)} />
        {master && url !== push.forward && <Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>Save</Button>}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">The address the machines send to today (it is on the same machine screen). eTimeTrackLite then keeps getting every punch as before.{master ? '' : ' Only the Master changes it.'}</p>
      {push.forward && push.forward_answering === false && (
        <p className="mt-2 rounded-lg bg-warning-soft px-3 py-2">{push.forward} is not answering{push.forward_error ? ` (${push.forward_error})` : ''}. {push.waiting > 0 ? `${push.waiting} message${push.waiting === 1 ? '' : 's'} wait for it, from ${spoken(push.oldest_waiting, today)}; they go when it is back.` : 'What the machines send waits here until it is back.'}</p>
      )}
      {push.forward && push.forward_answering !== false && push.waiting > 0 && (
        <p className="mt-2 text-xs text-muted-foreground">{push.waiting} message{push.waiting === 1 ? '' : 's'} still to pass on, from {spoken(push.oldest_waiting, today)}.</p>
      )}
    </div>
  )
}

function MachineCard({ d, sites, manage, today }: { d: Device; sites: { value: number; label: string }[]; manage: boolean; today: string }) {
  const [name, setName] = useState(d.name)
  const [job, setJob] = useState<number | null>(d.job_id)
  const [serial, setSerial] = useState(d.serial ?? '')
  const save = useAction(() => put<{ message: string }>(`/api/biometric/devices/${d.id}`, { name, job_id: job, serial }), { invalidate: [KEY] })
  const dirty = name !== d.name || job !== d.job_id || serial !== (d.serial ?? '')
  const active = (d.last_punch_at ?? '').startsWith(today)
  return (
    <section aria-label={`Machine ${d.device_code}`} className="rounded-xl border border-border bg-card p-3">
      <div className="mb-2.5 flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="grid size-8 shrink-0 place-items-center rounded-lg bg-primary-soft font-mono text-xs font-semibold text-primary">{d.device_code}</span>
          <span className="truncate text-sm font-medium">{d.name || `Machine ${d.device_code}`}</span>
        </div>
        <Badge tone={active ? 'success' : 'neutral'} dot>{active ? 'Active today' : d.last_punch_at ? 'Quiet today' : 'Never'}</Badge>
      </div>
      <div className="grid gap-2">
        <Input aria-label={`Name of machine ${d.device_code}`} disabled={!manage} className="h-9" placeholder="Name it - gate, store, block A..." value={name} onChange={(e) => setName(e.target.value)} />
        <Select aria-label={`Site of machine ${d.device_code}`} disabled={!manage} className="h-9" value={job ?? ''} onChange={(e) => setJob(Number(e.target.value) || null)} placeholder="Head office" options={sites} />
        <Input aria-label={`Serial number of machine ${d.device_code}`} disabled={!manage} className="h-9 font-mono text-xs" placeholder="Serial number (System Info)" value={serial} onChange={(e) => setSerial(e.target.value)} />
      </div>
      {(d.last_push_at || d.office_ping) && (
        <p className="mt-2 text-xs text-muted-foreground">
          {d.last_push_at ? <>Sends to Y ERP itself · last call {spoken(d.last_push_at, today)}</> : <>Calls eTimeTrackLite over the internet · last {spoken(d.office_ping ?? '', today)}</>}
        </p>
      )}
      <div className="mt-2.5 flex min-h-8 items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="flex items-center gap-1"><MapPin className="size-3.5" aria-hidden />{d.site || 'Head office'} · last punch {spoken(d.last_punch_at, today) || 'none'}</span>
        {manage && dirty && <Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>Save</Button>}
      </div>
    </section>
  )
}

function Initial({ name, tone }: { name: string; tone?: 'warning' }) {
  return <span className={`grid size-9 shrink-0 place-items-center rounded-full text-sm font-semibold ${tone === 'warning' ? 'bg-warning-soft text-warning' : 'bg-muted text-muted-foreground'}`} aria-hidden>{(name.trim()[0] ?? '?').toUpperCase()}</span>
}

function PersonRow({ p, manage, today, machineName, onOpen }: { p: Person; manage: boolean; today: string; machineName: (code: string) => string; onOpen: () => void }) {
  const [id, setId] = useState(p.biometric_id)
  const save = useAction(() => put<{ message: string }>(`/api/biometric/employees/${p.id}`, { biometric_id: id }), { invalidate: INVALIDATE })
  const lp = p.last_punch
  const differs = !!lp && namesDiffer(lp.name, p.name)
  const inToday = !!lp && lp.at.startsWith(today)
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-2.5">
      <Initial name={p.name} />
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <button type="button" className="text-left hover:text-primary hover:underline underline-offset-2" title="Every punch, day by day" onClick={onOpen}>{p.name}</button>
          <span className="font-mono text-xs font-normal text-muted-foreground">{p.employee_code || 'no code'}</span>
          {inToday && <Badge tone="success" dot>In today</Badge>}
        </p>
        <p className="text-xs text-muted-foreground">
          {lp ? <>Last punch {spoken(lp.at, today)}{lp.device ? ` on ${machineName(lp.device)}` : ''}</> : 'No punch this week'}
          {differs && <span className="ml-1.5 font-medium text-warning">· the machine says "{lp.name}" - somebody else? Check the number.</span>}
        </p>
      </div>
      <div className="flex items-center gap-2">
        <Button size="sm" variant="ghost" aria-label={`Punches of ${p.name}`} onClick={onOpen}><Fingerprint /> Punches</Button>
        <Input aria-label={`Number on the machine for ${p.name}`} disabled={!manage} className="h-9 w-36 font-mono" value={id} placeholder={p.employee_code || 'Number'} onChange={(e) => setId(e.target.value)} />
        {manage && id !== p.biometric_id && <Button size="sm" loading={save.isPending} onClick={() => save.mutate()}>Save</Button>}
      </div>
    </li>
  )
}

function NumberRow({ u, today, manage, people, machineName, busy, onMatch }: {
  u: Unmatched; today: string; manage: boolean; people: Person[]; machineName: (code: string) => string; busy: boolean; onMatch: (id: number) => void
}) {
  const [who, setWho] = useState(0)
  const used = u.devices ?? []
  return (
    <li className="flex flex-wrap items-center gap-3 px-4 py-2.5">
      <Initial name={u.name || '?'} tone="warning" />
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <span className="font-mono">{u.biometric_id}</span>
          <span className={u.name ? '' : 'font-normal italic text-muted-foreground'}>{u.name || 'no name on the machine'}</span>
        </p>
        <p className="text-xs text-muted-foreground">
          {u.punches} punch{u.punches === 1 ? '' : 'es'} · last {spoken(u.last, today)}{u.last_device ? ` on ${machineName(u.last_device)}` : ''}
          {used.length > 1 ? ` · also ${used.filter((c) => c !== u.last_device).map(machineName).join(', ')}` : ''}
        </p>
      </div>
      {manage && (
        <div className="flex flex-wrap items-center gap-2">
          {u.suggestion && (
            <Button size="sm" variant="outline" loading={busy && who === 0} onClick={() => onMatch(u.suggestion!.id)}><Check /> {u.suggestion.name}</Button>
          )}
          <Select search aria-label={`Give number ${u.biometric_id} to`} className="h-9 w-44" value={who || ''} placeholder={u.suggestion ? 'Somebody else...' : 'Give it to...'}
            onChange={(e) => setWho(Number(e.target.value) || 0)} options={people.map((p) => ({ value: p.id, label: p.name }))} />
          {who > 0 && <Button size="sm" loading={busy} onClick={() => onMatch(who)}>Match</Button>}
        </div>
      )}
    </li>
  )
}
