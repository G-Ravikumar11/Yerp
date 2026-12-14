import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { Badge, Button, Field, Input, Modal, Select } from '@/components/ui'
import { boqKeys, createBoq, useBoqs, type BoqHead } from '@/api/boq'
import { projectLabel, useProjects } from '@/api/projects'
import { useAction } from '@/lib/mutate'
import { useOpenOnArrival } from '@/lib/hooks'
import { useSession } from '@/lib/session'
import { formatINR } from '@/lib/utils'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'

/** Every project's BOQ: the client's bill of quantities, once, with its revisions. */
export default function BoqListPage() {
  const nav = useNavigate()
  const { can } = useSession()
  const list = useBoqs()
  const projects = useProjects()
  const [creating, setCreating] = useState(false)
  // A project's BOQ is opened at head office, by HO QS (and the Master).
  const opens = can('boq.create')
  useOpenOnArrival(() => setCreating(true), opens)
  const [job, setJob] = useState('')
  const [title, setTitle] = useState('')
  const rows = list.data?.boqs ?? []
  const withBoq = new Set(rows.map((b) => b.job_id))
  const create = useAction(() => createBoq(Number(job), title.trim()), {
    invalidate: [boqKeys.all],
    success: (r) => r.message,
    onSuccess: (r) => {
      setCreating(false)
      nav(`/projects/boq/${r.boq.id}`)
    },
  })

  const columns: TableColumn<BoqHead>[] = [
    { id: 'no', header: 'BOQ', width: '7rem', sort: (b) => b.number, cell: (b) => <span className="font-mono text-[13px] font-semibold">{b.number}</span> },
    {
      id: 'project',
      header: 'Project',
      sort: (b) => b.project,
      cell: (b) => (
        <div className="max-w-sm">
          <div className="truncate font-medium">{b.project}</div>
          <div className="truncate text-xs text-muted-foreground">{b.customer || b.title}</div>
        </div>
      ),
    },
    { id: 'rev', header: 'Revision', cell: (b) => <Badge tone={b.status === 'OPEN' ? 'warning' : 'success'}>{b.revision}</Badge> },
    { id: 'items', header: 'Priced lines', align: 'right', hideBelow: 'md', cell: (b) => b.items },
    // The value is the client's price: shown only to whom the Master shows the BOQ's prices.
    ...(can('boq.prices') ? [{ id: 'total', header: 'Value', align: 'right' as const, sort: (b: BoqHead) => b.total, cell: (b: BoqHead) => <span className="font-semibold">{formatINR(b.total)}</span> }] : []),
    { id: 'master-del', header: '', align: 'right', width: '3.5rem', cell: (r) => <MasterDelete kind="boq" id={r.id} label={String(r.number)} noun="BOQ" /> },
  ]

  return (
    <>
      <PageHeader
        eyebrow="Projects"
        title="BOQ"
        description="The client's bill of quantities, kept once. Sections, items and sub-items as their sheet numbers them; orders and bills hang off it."
        actions={
          opens && (
            <Button onClick={() => setCreating(true)}>
              <Plus /> New BOQ
            </Button>
          )
        }
      />
      <DataTable label="BOQs" rows={rows} columns={columns} rowKey={(b) => b.id} loading={list.isPending} onRowClick={(b) => nav(`/projects/boq/${b.id}`)} empty={opens ? "No BOQ yet. Start one for a project, then paste or import the client's sheet." : 'No BOQ yet. HO QS opens them.'} />

      <Modal
        open={creating}
        onOpenChange={setCreating}
        title="New BOQ"
        description="One BOQ to a project. It opens as R0, ready for the client's sheet."
        footer={
          <>
            <Button variant="ghost" onClick={() => setCreating(false)}>
              Cancel
            </Button>
            <Button loading={create.isPending} disabled={!job} onClick={() => create.mutate()}>
              Open the BOQ
            </Button>
          </>
        }
      >
        <div className="grid gap-4">
          <Field
            label="Project"
            htmlFor="boq-project"
            hint={
              projects.isPending
                ? 'Loading your projects…'
                : !(projects.data ?? []).length
                  ? 'You have no projects yet. Create the project first, then open its BOQ here.'
                  : (projects.data ?? []).every((p) => withBoq.has(p.id))
                    ? 'Every project already has its BOQ - a project has only one. Open its BOQ to add a revision, or create a new project first.'
                    : 'A project has one BOQ. Projects that already have one are greyed out.'
            }
          >
            <Select
              id="boq-project"
              value={job}
              onChange={(e) => setJob(e.target.value)}
              placeholder={projects.isPending ? 'Loading…' : 'Choose the project'}
              options={(projects.data ?? []).map((p) => ({ value: p.id, label: projectLabel(p) + (withBoq.has(p.id) ? ' - already has a BOQ' : ''), disabled: withBoq.has(p.id) }))}
            />
          </Field>
          <Field label="Title (optional)" htmlFor="boq-title">
            <Input id="boq-title" value={title} onChange={(e) => setTitle(e.target.value)} placeholder="BOQ - Tower C" />
          </Field>
        </div>
      </Modal>
    </>
  )
}
