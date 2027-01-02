import { useState } from 'react'
import { Download } from 'lucide-react'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, Input } from '@/components/ui'
import { attKeys, clockFor, exportAttendance, useAttRecords, type AttRecord } from '@/api/attendance'
import { useAction } from '@/lib/mutate'
import { toast } from '@/stores/toast'
import { formatDate } from '@/lib/format'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { PersonDaysModal } from './PersonDays'

const csv = (rows: Record<string, unknown>[]) => [Object.keys(rows[0]).join(','), ...rows.map((r) => Object.values(r).map((v) => `"${String(v ?? '').replace(/"/g, '""')}"`).join(','))].join('\n')

/** The record of clock-ins, for one day or all of them, with a file to take away. */
export function HistoryTab({ site = '' }: { site?: string }) {
  const [date, setDate] = useState('')
  const [person, setPerson] = useState<{ id: number; name: string } | null>(null)
  const q = useAttRecords(date, site)
  const out = useAction((r: AttRecord) => clockFor(r.employee_id, 'out'), { invalidate: [attKeys.all], success: (r) => r.message })
  const download = async () => {
    const rows = await exportAttendance(date, site)
    if (!rows.length) return toast.brief('No records to export')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([csv(rows)], { type: 'text/csv' }))
    a.download = `attendance-${date || 'all'}.csv`
    a.click()
    toast.success(`Exported ${rows.length} records`)
  }
  const columns: TableColumn<AttRecord>[] = [
    { id: 'who', header: 'Employee', sort: (r) => r.employee_name, cell: (r) => <div><button type="button" className="text-left font-medium underline-offset-2 hover:text-primary hover:underline" title="All their days" onClick={() => setPerson({ id: r.employee_id, name: r.employee_name })}>{r.employee_name}</button><div className="text-xs text-muted-foreground">{r.employee_email}</div></div> },
    { id: 'date', header: 'Date', sort: (r) => r.date, cell: (r) => formatDate(r.date) },
    // Said by the filter once a site is chosen.
    ...(site ? [] : [{ id: 'site', header: 'Site', hideBelow: 'xl', sort: (r) => r.site ?? '', cell: (r) => (r.site ? <span className="block max-w-44 truncate" title={r.site}>{r.site}</span> : <span className="text-subtle">none</span>) } satisfies TableColumn<AttRecord>]),
    { id: 'in', header: 'In', cell: (r) => r.clock_in?.slice(0, 5) || '-' },
    { id: 'out', header: 'Out', cell: (r) => r.clock_out?.slice(0, 5) || '-' },
    { id: 'hours', header: 'Hours', align: 'right', sort: (r) => r.total_hours ?? 0, cell: (r) => (r.total_hours ? `${r.total_hours}h` : '-') },
    { id: 'type', header: 'Type', hideBelow: 'lg', cell: (r) => (r.check_type ? <Badge tone={r.check_type === 'office' ? 'info' : 'neutral'}>{r.check_type}</Badge> : '-') },
    { id: 'status', header: 'Status', cell: (r) => <Badge tone={r.status === 'completed' ? 'success' : r.status === 'present' ? 'info' : 'neutral'} dot>{r.status}</Badge> },
    { id: 'act', header: '', align: 'right', cell: (r) => (!r.clock_out && r.clock_in ? <Button size="sm" variant="outline" loading={out.isPending && out.variables?.id === r.id} onClick={() => out.mutate(r)}>Clock out</Button> : null) },
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="attendance" id={r.id} label={`${r.employee_name} on ${formatDate(r.date)}`} noun="timesheet entry" /> },
  ]
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <label htmlFor="att-date" className="text-sm font-medium">Day</label>
        <div className="w-44"><Input id="att-date" type="date" value={date} onChange={(e) => setDate(e.target.value)} /></div>
        {date && <Button variant="ghost" size="sm" onClick={() => setDate('')}>All days</Button>}
        <Button variant="outline" className="ml-auto" onClick={() => void download()}><Download /> Export</Button>
      </div>
      <DataTable find={(r) => `${r.employee_name} ${r.employee_email}`} label="Attendance" rows={q.data ?? []} columns={columns} rowKey={(r) => r.id} loading={q.isPending} empty={site ? 'No clock-ins there.' : 'No attendance records found.'} footer={<p className="px-4 py-2 text-xs text-muted-foreground">{q.data?.length ?? 0} records</p>} />
      <PersonDaysModal person={person} onClose={() => setPerson(null)} />
    </>
  )
}
