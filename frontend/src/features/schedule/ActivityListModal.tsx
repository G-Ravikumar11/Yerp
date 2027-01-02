import { Link } from 'react-router-dom'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Modal } from '@/components/ui'
import type { Activity } from '@/api/schedule'
import { formatDate } from '@/lib/format'

/** The activities behind a figure of the programme, each opening its own page. */
export function ActivityListModal({ title, job, rows, onClose }: { title: string; job: number; rows: Activity[]; onClose: () => void }) {
  const columns: TableColumn<Activity>[] = [
    { id: 'name', header: 'Activity', sort: (a) => a.code, cell: (a) => <Link to={`/projects/programme/${job}/activity/${a.id}`} className="font-medium text-primary underline-offset-4 hover:underline"><span className="mr-1.5 font-mono text-xs font-normal text-muted-foreground">{a.code}</span>{a.name}</Link> },
    { id: 'finish', header: 'Should finish', sort: (a) => a.planned_finish, cell: (a) => formatDate(a.planned_finish) },
    { id: 'late', header: 'Days behind', align: 'right', sort: (a) => a.delay_days ?? a.days_late ?? 0, cell: (a) => a.delay_days || a.days_late || '-' },
    { id: 'done', header: 'Done', align: 'right', sort: (a) => a.actual_percent, cell: (a) => `${a.actual_percent}%` },
    { id: 'why', header: 'Reason', hideBelow: 'md', cell: (a) => a.delay_reason || <span className="text-muted-foreground">not given</span> },
  ]
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="xl" title={title} description="Press an activity to open it.">
      <div className="max-h-[65dvh] overflow-auto"><DataTable label={title} rows={rows} columns={columns} rowKey={(a) => a.id} empty="None." /></div>
    </Modal>
  )
}
