import { useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilterBar, useListFilters } from '@/components/data/filters'
import { Badge, Button, Stat, StatGrid, Tabs } from '@/components/ui'
import { onSite, prefetchEmployee, useEmployees, useHrStats, type Employee } from '@/api/people'
import { formatDate } from '@/lib/format'
import { prefetchAddEmployee } from '@/lib/prefetch'
import { SiteFilter } from './SiteFilter'
import { useSiteFilter } from './useSiteFilter'
import { EmployeeFormModal } from './EmployeeFormModal'
import { useSession } from '@/lib/session'
import { useTabParam } from '@/components/data/cardViews'

type Tab = '' | 'active' | 'onboarding' | 'offboarding' | 'terminated'
export const EMPLOYEE_TONE: Record<string, 'success' | 'warning' | 'neutral' | 'danger'> = { active: 'success', onboarding: 'warning', offboarding: 'warning', terminated: 'neutral' }

export default function EmployeesPage() {
  const nav = useNavigate()
  // Somebody who only reads the People portal (the MD) sees everybody and adds nobody.
  const canManage = useSession().can('people.manage')
  const [tab, setTab] = useTabParam<Tab>(['', 'active', 'onboarding', 'offboarding', 'terminated'], '')
  const qc = useQueryClient()
  // Everybody in one read; the tabs filter it here, so switching tab is instant rather than another trip.
  const q = useEmployees('')
  const [site, setSite] = useSiteFilter()
  const staff = useMemo(() => q.data?.filter((e) => onSite(e, site)), [q.data, site])
  // Those who report to nobody: whatever they send for approval comes straight to the Master.
  // Opened from the setup check's "Set their Reports to": already showing only them.
  const [params] = useSearchParams()
  const [noManager, setNoManager] = useState(() => params.get('no_manager') === '1')
  const unassigned = useMemo(() => (staff ?? []).filter((e) => !e.reports_to && e.status !== 'terminated'), [staff])
  const rows = useMemo(() => {
    const byTab = tab ? staff?.filter((e) => e.status === tab) : staff
    return noManager ? byTab?.filter((e) => !e.reports_to && e.status !== 'terminated') : byTab
  }, [staff, tab, noManager])
  const stats = useHrStats()
  const [creating, setCreating] = useState(false)
  const filters = useListFilters(rows, { search: (e) => [e.full_name, e.email, e.employee_id, e.job_title, e.department_name].join(' ') })
  // The cards follow the site: the company's figures come from the server, a site's from its people in the list.
  const of = (status: string) => staff?.filter((e) => e.status === status).length ?? 0
  const s = site ? { total_employees: staff?.length ?? 0, active: of('active'), onboarding: of('onboarding'), offboarding: of('offboarding'), departments: new Set(staff?.map((e) => e.department_id).filter(Boolean)).size } : stats.data
  const reading = site ? q.isPending : stats.isPending

  // The cards and the tabs are one filter; a card also takes off what would hide part of what it counted.
  const open = (t: Tab) => ({ active: !!t && tab === t, onClick: () => { filters.clear(); setNoManager(false); setTab(tab === t ? '' : t) } })

  const columns: TableColumn<Employee>[] = [
    { id: 'name', header: 'Employee', sort: (e) => e.full_name, cell: (e) => <div><span className="font-medium">{e.full_name}</span>{e.level && <Badge className="ml-2" tone="ember">{e.level}</Badge>}<div className="text-xs text-muted-foreground">{e.email}</div></div> },
    { id: 'id', header: 'ID', hideBelow: 'lg', cell: (e) => <span className="font-mono text-[13px]">{e.employee_id || '-'}</span> },
    { id: 'dept', header: 'Department', hideBelow: 'md', sort: (e) => e.department_name, cell: (e) => e.department_name || <span className="text-subtle">none</span> },
    { id: 'title', header: 'Title', hideBelow: 'lg', cell: (e) => e.job_title || '-' },
    { id: 'boss', header: 'Reports to', hideBelow: 'md', sort: (e) => e.manager_name, cell: (e) => e.manager_name || <span className="text-subtle">The Master</span> },
    { id: 'start', header: 'Started', hideBelow: 'xl', sort: (e) => e.start_date, cell: (e) => formatDate(e.start_date) },
    { id: 'status', header: 'Status', cell: (e) => <Badge tone={EMPLOYEE_TONE[e.status] ?? 'neutral'}>{e.status}</Badge> },
    { id: 'act', header: '', align: 'right', cell: (e) => <Button size="sm" variant="outline" onClick={() => nav(`/people/employees/${e.id}`)}>View</Button> },
  ]

  return (
    <>
      <PageHeader eyebrow="People" title="Employees" description="Everyone who works for the business, the department each belongs to, and what each may do. What you set here is what they see when they sign in." actions={canManage && <Button onClick={() => setCreating(true)} onMouseEnter={() => prefetchAddEmployee(qc)} onFocus={() => prefetchAddEmployee(qc)}><Plus /> Add an employee</Button>} />
      <SiteFilter value={site} onChange={setSite} none="Put on no site (they work on every site)" />
      <StatGrid>
        <Stat {...open('')} label="Employees" value={s?.total_employees ?? 0} loading={reading} />
        <Stat {...open('active')} label="Active" value={s?.active ?? 0} loading={reading} />
        <Stat {...open('onboarding')} label="Onboarding" value={s?.onboarding ?? 0} loading={reading} />
        <Stat {...open('offboarding')} label="Offboarding" value={s?.offboarding ?? 0} loading={reading} />
        <Stat to={site ? undefined : '/people/departments'} label="Departments" value={s?.departments ?? 0} loading={reading} />
      </StatGrid>
      <div className="mb-4"><Tabs label="Status" value={tab} onChange={setTab} items={[{ value: '', label: 'All' }, { value: 'active', label: 'Active' }, { value: 'onboarding', label: 'Onboarding' }, { value: 'offboarding', label: 'Offboarding' }, { value: 'terminated', label: 'Terminated' }]} /></div>
      {unassigned.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg bg-warning-soft p-3 text-[13px] text-warning" role="note">
          <span>
            <strong>{unassigned.length === 1 ? '1 person reports' : `${unassigned.length} people report`} to nobody</strong> - what they send for approval comes straight to the Master. Open each one and set their Reports to.
          </span>
          <Button size="sm" variant="outline" onClick={() => setNoManager((v) => !v)}>{noManager ? 'Show everybody' : 'Show only them'}</Button>
        </div>
      )}
      <FilterBar filters={filters} placeholder="Search by name, email, ID, title or department..." />
      <DataTable label="Employees" rows={filters.filtered} columns={columns} rowKey={(e) => e.id} loading={q.isPending} onRowClick={(e) => nav(`/people/employees/${e.id}`)} onRowHover={(e) => prefetchEmployee(qc, e.id)} empty={filters.active || tab || noManager ? 'Nothing matches those filters.' : site ? 'Nobody is put on this site by name. Open a person and set their sites under Access.' : 'No employees found.'} />
      <EmployeeFormModal open={creating} onClose={() => setCreating(false)} />
    </>
  )
}
