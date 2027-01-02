import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { Button, Field, Modal, Select, Skeleton } from '@/components/ui'
import { useOrgChanges, type OrgChart } from '@/api/orgChart'
import { formatDate } from '@/lib/format'
import { below } from './tree'
import { useBulk } from './useChanges'

const byName = (chart: OrgChart) => [...chart.people].sort((a, b) => a.name.localeCompare(b.name))
const option = (p: OrgChart['people'][number]) => ({ value: p.id, label: p.title ? `${p.name} · ${p.title}` : p.name })

/** An empty post: give it to somebody already here, or take somebody on for it. */
export function FillPost({ chart, code, onClose, onNew }: { chart: OrgChart; code: string; onClose: () => void; onNew: (role: string, level: string) => void }) {
  const post = chart.vacant.find((v) => v.code === code)
  const bulk = useBulk(chart)
  const [who, setWho] = useState('')
  const [team, setTeam] = useState(true)
  if (!post) return null
  const waiting = post.people.filter((id) => chart.people.find((p) => p.id === id)?.vacant_boss === code)
  const chosen = Number(who)
  const theirs = waiting.filter((id) => id !== chosen && !(chosen && below(chart.people, id).has(chosen)))
  const save = async () => {
    const ok = await bulk.run([{ id: chosen, patch: { role: post.code, level: post.level } }], `${chart.people.find((p) => p.id === chosen)?.name} is now ${post.label}.`)
    if (ok && team && theirs.length) await bulk.run(theirs.map((id) => ({ id, patch: { reports_to: chosen } })), `{n} now report to the new ${post.label}.`)
    if (ok) onClose()
  }
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={`Fill the post: ${post.label}`} description={`${post.level}, under ${post.above}.`}
      footer={<><Button variant="ghost" className="mr-auto" onClick={() => onNew(post.code, post.level)}>Add somebody new</Button><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!who} loading={!!bulk.progress} onClick={() => void save()}>Give them the post</Button></>}>
      <Field label="Who" htmlFor="oc-fill" hint="Those with no designation yet come first. Somebody who holds another post moves to this one."><Select search id="oc-fill" value={who} onChange={(e) => setWho(e.target.value)} placeholder="Choose a person"
        options={byName(chart).sort((a, b) => Number(!!a.role) - Number(!!b.role)).map(option)} /></Field>
      {theirs.length > 0 && <label className="mt-4 flex items-start gap-2 text-sm"><input type="checkbox" className="mt-1" checked={team} onChange={(e) => setTeam(e.target.checked)} /><span>Make {theirs.map((id) => chart.people.find((p) => p.id === id)?.name).join(', ')} report to them</span></label>}
    </Modal>
  )
}

/** Everybody reporting to one person given to another: a manager leaving, or two teams made one. */
export function HandOver({ chart, id, onClose }: { chart: OrgChart; id: number; onClose: () => void }) {
  const bulk = useBulk(chart)
  const [to, setTo] = useState('')
  const from = chart.people.find((p) => p.id === id)
  const team = chart.people.filter((p) => p.parent === id)
  if (!from) return null
  // The new manager may be one of the team; they then go up to where the old one reports.
  const inside = (p: { id: number }) => team.find((t) => t.id === p.id || below(chart.people, t.id).has(p.id))
  const target = chart.people.find((p) => p.id === Number(to))
  const lifted = target && inside(target)
  const save = async () => {
    const up = lifted ? await bulk.run([{ id: lifted.id, patch: { reports_to: from.reports_to } }], `${lifted.name} now reports one step higher.`) : true
    if (up && await bulk.run(team.filter((t) => t.id !== lifted?.id).map((t) => ({ id: t.id, patch: { reports_to: target!.id } })), `{n} moved from ${from.name} to ${target!.name}.`)) onClose()
    else if (up && team.length === 1 && lifted) onClose()
  }
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={`Hand over ${from.name}'s team`} description={`${team.length === 1 ? '1 person reports' : `${team.length} people report`} to them. What the team sends from now on goes to the new manager.`}
      footer={<><Button variant="ghost" onClick={onClose}>Cancel</Button><Button disabled={!to} loading={!!bulk.progress} onClick={() => void save()}>{bulk.progress ? `${bulk.progress.done} of ${bulk.progress.of}` : 'Hand over'}</Button></>}>
      <Field label="New manager" htmlFor="oc-hand"><Select search id="oc-hand" value={to} onChange={(e) => setTo(e.target.value)} placeholder="Choose a person" options={byName(chart).filter((p) => p.id !== id).map(option)} /></Field>
      {lifted && <p className="mt-3 text-sm text-muted-foreground">{lifted.id === target.id ? `${target.name} is in this team, so they take it over and report where ${from.name} does.` : `${target.name} is under ${lifted.name}, who moves up to report where ${from.name} does.`}</p>}
      <ul className="mt-4 flex flex-wrap gap-1.5">{team.map((t) => <li key={t.id} className="rounded-md border border-border px-2.5 py-1 text-[13px]">{t.name}</li>)}</ul>
      <p className="mt-4 text-[13px] text-muted-foreground">Papers already waiting on {from.name} stay with them. The Master can sign any of them.</p>
    </Modal>
  )
}

/** What was changed lately, and by whom. */
export function Changes({ onClose, onPerson }: { onClose: () => void; onPerson: (id: number) => void }) {
  const q = useOrgChanges()
  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="lg" title="Recent changes" description="Managers, designations, departments, access and project managers, the newest first." footer={<Button variant="ghost" onClick={onClose}>Close</Button>}>
      {q.isPending ? <Skeleton className="h-40 w-full" /> : !q.data?.length ? <p className="text-sm text-muted-foreground">{q.isError ? 'Could not read the changes.' : 'Nothing has been changed yet.'}</p> : (
        <ul className="divide-y divide-border">
          {q.data.map((c) => (
            <li key={c.id} className="grid gap-0.5 py-2.5 text-sm sm:grid-cols-[1fr_auto] sm:gap-4">
              <span className="min-w-0">{c.person ? <button type="button" className="font-medium hover:underline" onClick={() => onPerson(c.person!)}>{c.who}</button> : <span className="font-medium">{c.who}</span>}
                <ArrowRight className="mx-1.5 inline size-3.5 text-muted-foreground" aria-hidden /><span className="break-words text-muted-foreground">{[c.what, c.detail].filter(Boolean).join(': ')}</span></span>
              <span className="whitespace-nowrap text-[12.5px] text-muted-foreground">{formatDate(c.at)} {c.at.slice(11, 16)}{c.by && ` · ${c.by}`}</span>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  )
}
