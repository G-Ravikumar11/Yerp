import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button, Field, Input, Modal, Select } from '@/components/ui'
import { createOrder, orderKeys, useBusinessUnits, useContractors, useOrderVocabulary } from '@/api/orders'
import { useBoqs } from '@/api/boq'

/** The project chosen as "none yet": every registered contractor is listed. */
const NONE = 'none'
import { useAction } from '@/lib/mutate'

/**
 * Opens a draft. Only the few things that decide the order's number and
 * routing are asked here; the schedule, dates and terms are filled in on the
 * order itself, where a half-finished draft can wait.
 */
export function NewOrderModal({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const nav = useNavigate()
  const vocab = useOrderVocabulary()
  const units = useBusinessUnits()
  const contractors = useContractors()
  const boqs = useBoqs()
  const [f, setF] = useState({ contractor_id: '', job_id: '', department: '', subject: '' })
  const [everyone, setEveryone] = useState(false)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF((s) => ({ ...s, [k]: e.target.value }))

  const create = useAction(
    () =>
      createOrder({
        contractor_id: f.contractor_id ? Number(f.contractor_id) : null,
        job_id: onProject ? Number(f.job_id) : null,
        department: f.department,
        subject: f.subject,
        // The company itself, when it is the only one there is.
        business_unit_id: units.data?.length === 1 ? units.data[0].id : null,
      }),
    {
      invalidate: [orderKeys.all],
      onSuccess: (res) => {
        onOpenChange(false)
        setF({ contractor_id: '', job_id: '', department: '', subject: '' })
        setEveryone(false)
        // On a project with a BOQ the order is built from it: open its schedule with the BOQ to pick from.
        nav(`/subcontractors/work-orders/${res.order.id}${boq ? '?boq=1' : ''}`)
      },
    },
  )

  // The project first, then the sub contractors on it: named on their registration form, or already given work there.
  const onProject = !!f.job_id && f.job_id !== NONE
  const boq = onProject ? (boqs.data?.boqs ?? []).find((b) => b.job_id === Number(f.job_id)) : undefined
  const registered = (contractors.data?.contractors ?? []).filter((c) => c.registration_status === 'APPROVED')
  const listed = onProject && !everyone ? registered.filter((c) => (c.job_ids ?? []).includes(Number(f.job_id))) : registered
  const pickProject = (job: string) => {
    setEveryone(false)
    // A contractor chosen before stays only while they are on the project chosen now.
    const keep = (id: string) => !id || job === NONE || registered.some((c) => String(c.id) === id && (c.job_ids ?? []).includes(Number(job)))
    setF((s) => ({ ...s, job_id: job, contractor_id: keep(s.contractor_id) ? s.contractor_id : '' }))
  }

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="New work order"
      description="It opens as a draft with its number issued. You can finish it later."
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button loading={create.isPending} disabled={!f.contractor_id} onClick={() => create.mutate()}>
            Open the draft
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        <Field
          label="Project"
          htmlFor="no-job"
          hint={!f.job_id ? 'Choose it first: its sub contractors are listed next, and the order is built from its BOQ.' : f.job_id === NONE ? 'Every registered sub contractor is listed.' : boq ? `Against ${boq.number}: you pick this order's lines from it next.` : boqs.isPending ? undefined : 'This project has no BOQ yet. Open one under Projects, BOQ to build orders against it.'}
        >
          <Select
            id="no-job"
            value={f.job_id}
            onChange={(e) => pickProject(e.target.value)}
            placeholder="Choose the project"
            options={[...(vocab.data?.jobs ?? []).map((j) => ({ value: String(j.id), label: `${j.number} ${j.name}` })), { value: NONE, label: 'No project yet - choose later' }]}
          />
        </Field>
        <Field
          label="Sub contractor *"
          htmlFor="no-con"
          hint={
            !f.job_id
              ? 'Choose the project first.'
              : onProject && !everyone
                ? listed.length
                  ? `${listed.length} on this project: named on their registration form, or already given work here.`
                  : 'Nobody is on this project yet. Tick below to choose from every registered sub contractor.'
                : 'Only contractors whose registration form has been signed off can be issued an order.'
          }
        >
          <Select
            id="no-con"
            value={f.contractor_id}
            onChange={set('contractor_id')}
            disabled={!f.job_id}
            placeholder={f.job_id ? 'Choose the sub contractor' : 'Choose the project first'}
            options={listed.map((c) => ({ value: String(c.id), label: c.company_name + (c.vendor_code ? ` (${c.vendor_code})` : '') }))}
          />
        </Field>
        {onProject && (
          <label className="-mt-2 flex items-center gap-2 text-[13px] text-muted-foreground">
            <input type="checkbox" className="size-4 accent-[var(--primary)]" checked={everyone} onChange={(e) => setEveryone(e.target.checked)} />
            Show every registered sub contractor (someone new to this project)
          </label>
        )}
        <div className="grid gap-4">
          <Field label="What is the work?" htmlFor="no-subject" hint="The department and its number series (e.g. SITEQS) are set for you: yours, or for an order the Master raises, its kind of work's.">
            <Input id="no-subject" value={f.subject} onChange={set('subject')} placeholder="Shuttering, tower C" />
          </Field>
        </div>
      </div>
    </Modal>
  )
}
