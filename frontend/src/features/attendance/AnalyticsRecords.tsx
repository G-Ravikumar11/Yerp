import { useState } from 'react'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Modal } from '@/components/ui'
import { useAnalyticsRecords, type AnalyticsRecord } from '@/api/attendance'
import { formatDate } from '@/lib/format'
import { hoursMinutes, PersonDaysModal } from './PersonDays'

/** The days behind Late arrivals or Overtime sessions: who, when and by how much, over the same thirty days and site. */
export function AnalyticsRecords({ kind, site, onClose }: { kind: 'late' | 'overtime'; site: string; onClose: () => void }) {
  const q = useAnalyticsRecords(kind, 30, site)
  const [person, setPerson] = useState<{ id: number; name: string } | null>(null)
  const rows = q.data ?? []
  const columns: TableColumn<AnalyticsRecord>[] = [
    { id: 'who', header: 'Employee', sort: (r) => r.employee_name, cell: (r) => <button type="button" className="text-left font-medium underline-offset-2 hover:text-primary hover:underline" title="All their days" onClick={() => setPerson({ id: r.employee_id, name: r.employee_name })}>{r.employee_name || '-'}</button> },
    { id: 'date', header: 'Date', sort: (r) => r.date, cell: (r) => formatDate(r.date) },
    { id: 'site', header: 'Site', hideBelow: 'md', cell: (r) => r.site || '-' },
    { id: 'in', header: 'In', cell: (r) => r.clock_in.slice(0, 5) || '-' },
    { id: 'out', header: 'Out', hideBelow: 'sm', cell: (r) => r.clock_out.slice(0, 5) || '-' },
    kind === 'late'
      ? { id: 'late', header: 'Late by', align: 'right', sort: (r) => r.late_minutes, cell: (r) => (r.late_minutes >= 60 ? hoursMinutes(r.late_minutes / 60) : `${r.late_minutes} min`) }
      : { id: 'ot', header: 'Overtime', align: 'right', sort: (r) => r.overtime_hours, cell: (r) => hoursMinutes(r.overtime_hours) },
  ]
  return (
    <>
      <Modal open onOpenChange={(o) => !o && onClose()} size="xl" title={kind === 'late' ? 'Late arrivals' : 'Overtime sessions'} description="The last thirty days, newest first. Press a name to see all their days.">
        {q.error ? <p role="alert" className="text-sm text-danger">{q.error.message}</p> : (
          <div className="max-h-[65dvh] overflow-auto">
            <DataTable label={kind === 'late' ? 'Late arrivals' : 'Overtime sessions'} rows={rows} columns={columns} rowKey={(r) => r.id} loading={q.isPending} empty={kind === 'late' ? 'Nobody was late.' : 'Nobody worked overtime.'} footer={`${rows.length} in all`} />
          </div>
        )}
      </Modal>
      <PersonDaysModal person={person} onClose={() => setPerson(null)} />
    </>
  )
}
