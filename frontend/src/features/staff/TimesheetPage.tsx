import { PageHeader } from '@/components/layout/PageHeader'
import { Navigate } from 'react-router-dom'
import { useSession } from '@/lib/session'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Stat, StatGrid } from '@/components/ui'
import { useMyDashboard, type Attendance } from '@/api/staff'
import { formatDate } from '@/lib/format'
import { useCardViews } from '@/components/data/cardViews'

const hours = (n: number | undefined) => (n && n > 0 ? n.toFixed(2) : '-')

/** The MD keeps no attendance: this page is not theirs, and an old link to it lands on their front page. */
export default function TimesheetPage() {
  const { user } = useSession()
  return user?.noClock ? <Navigate to="/" replace /> : <Timesheet />
}

/** The last thirty days of the person's own clock. */
function Timesheet() {
  const q = useMyDashboard()
  const s = q.data?.attendance_summary
  const cards = useCardViews({
    present: { label: 'Days present', test: (a: Attendance) => !['absent', 'leave', 'on_leave'].includes(a.status ?? '') },
    hours: { label: 'Days with hours', test: (a: Attendance) => (a.total_hours ?? 0) > 0 },
  })
  const columns: TableColumn<Attendance>[] = [
    { id: 'date', header: 'Date', sort: (a) => a.date, cell: (a) => formatDate(a.date) },
    { id: 'in', header: 'In', cell: (a) => a.clock_in?.slice(0, 5) || '-' },
    { id: 'out', header: 'Out', cell: (a) => a.clock_out?.slice(0, 5) || '-' },
    { id: 'break', header: 'Break', hideBelow: 'md', align: 'right', cell: (a) => (a.break_minutes ? `${a.break_minutes} min` : '-') },
    { id: 'hours', header: 'Hours', align: 'right', sort: (a) => a.total_hours ?? 0, cell: (a) => hours(a.total_hours) },
    { id: 'ot', header: 'Overtime', hideBelow: 'md', align: 'right', cell: (a) => hours(a.overtime_hours) },
    { id: 'where', header: 'Where', hideBelow: 'lg', cell: (a) => (a.check_type ? a.check_type.charAt(0).toUpperCase() + a.check_type.slice(1) : '-') },
    { id: 'status', header: 'Status', cell: (a) => <Badge tone={a.status === 'late' ? 'warning' : a.status === 'absent' ? 'danger' : 'success'}>{a.status ? a.status.charAt(0).toUpperCase() + a.status.slice(1) : '-'}</Badge> },
  ]
  return (
    <>
      <PageHeader eyebrow="My work" title="Timesheet" description="Your clock in and out for the last thirty days." />
      <StatGrid>
        <Stat {...cards.card('present')} label="Days present" value={s?.days_present ?? 0} loading={q.isPending} />
        <Stat {...cards.card('hours')} label="Hours worked" value={s?.total_hours ?? 0} loading={q.isPending} />
        <Stat {...cards.all()} label="Average a day" value={s?.avg_hours ?? 0} sub="hours" loading={q.isPending} />
      </StatGrid>
      {cards.note}
      <DataTable label="Timesheet" rows={cards.of(q.data?.attendance ?? [])} columns={columns} rowKey={(a) => a.date} loading={q.isPending} empty="No days recorded yet. Clock in from My work and they appear here." />
    </>
  )
}
