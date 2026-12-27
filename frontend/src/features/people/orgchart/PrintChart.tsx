import { useEffect } from 'react'
import { createPortal } from 'react-dom'
import type { ApprovalKind, OrgChart, RouteStep } from '@/api/orgChart'
import { formatDate, today } from '@/lib/format'
import { FLAG_TEXT, sitesText, type OrgNode } from './tree'

/** The chart on paper: everybody, whatever is folded away on screen, then who signs each kind of paper. Prints as soon as it is shown. */
export function PrintChart({ chart, nodes, kinds, title, onDone }: { chart: OrgChart; nodes: OrgNode[]; kinds: ApprovalKind[]; title: string; onDone: () => void }) {
  useEffect(() => {
    document.body.classList.add('printing-org')
    window.addEventListener('afterprint', onDone, { once: true })
    const t = window.setTimeout(() => window.print(), 50)
    return () => { window.clearTimeout(t); window.removeEventListener('afterprint', onDone); document.body.classList.remove('printing-org') }
  }, [onDone])
  const name = (id: number) => chart.people.find((p) => p.id === id)?.name ?? ''
  const step = (s: RouteStep) => (s.note ? `${s.note}: ` : '') + [...s.people.map(name), ...(s.master ? ['Master'] : [])].join(' or ')
  const draw = (n: OrgNode) => (
    <li key={n.key}>
      <div className="op-line">{n.person ? <><b>{n.person.name}</b>{n.person.title && `, ${n.person.title}`} <span className="op-note">{[n.person.department, n.person.access_label, sitesText(n.person, chart), ...n.person.flags.filter((f) => f !== 'no_department').map((f) => FLAG_TEXT[f])].filter(Boolean).join(' · ')}</span></> : <><i>{n.post!.label}</i> <span className="op-note">vacant</span></>}</div>
      {n.children.length > 0 && <ul>{n.children.map(draw)}</ul>}
    </li>
  )
  return createPortal(
    <div id="org-print-root">
      <h1>{title}</h1>
      <p className="op-note">{chart.master.company} · {formatDate(today())}</p>
      <h2>Who reports to whom</h2>
      <div><b>{chart.master.name}</b>, Master</div>
      <ul>{nodes.map(draw)}</ul>
      {kinds.length > 0 && <h2>Who approves what</h2>}
      {kinds.map((k) => (
        <div key={k.kind} className="op-line" style={{ marginTop: '2.5mm' }}>
          <b>{k.label}</b>{!k.climbs && <span className="op-note"> any one of them decides</span>}
          {k.routes.map((r) => <div key={r.raised_by.join()}>{r.raised_by.length > 0 && <span className="op-note">{r.raised_by.map(name).join(', ')}: </span>}{r.steps.map(step).join(' → ')}</div>)}
          {k.notes.map((n) => <div key={n} className="op-note">{n}</div>)}
        </div>
      ))}
    </div>, document.body)
}
