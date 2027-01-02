import { useEffect, useMemo, useRef, useState } from 'react'
import { FileSignature, FileText, Mail, Pencil, Plus, RotateCcw, Trash2, Upload, X } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { Badge, Button, ConfirmDialog, Field, Input, Modal, Select, Skeleton, Textarea } from '@/components/ui'
import {
  createLetter, deleteLetter, draftLetter, letterKeys, letterPdfUrl, removeSigned, sendLetter, signedPdfUrl, updateLetter, uploadSigned,
  useLetter, useLetterKinds, useLetters, type HrLetter, type LetterFields, type LetterKind,
} from '@/api/hrLetters'
import { useEmployees } from '@/api/people'
import { apiUrl } from '@/lib/api'
import { formatDate } from '@/lib/format'
import { useDebounced } from '@/lib/hooks'
import { useAction } from '@/lib/mutate'
import { useSession } from '@/lib/session'

const SIGNATORIES = ['VP - Human Relations', 'HR Manager', 'HR Head', 'Director', 'Managing Director', 'General Manager', 'Project Manager', 'Chief Executive Officer']
const today = () => new Date().toISOString().slice(0, 10)

/**
 * Offer Letters: offer, joining, internship and the other letters HR issues, written on the company's letterhead from
 * a name and a few particulars. The letter is made as a PDF with the authorised signatory's place left empty for a
 * signature; the signed copy can be uploaded back, and either is emailed to the person from the company's mail.
 */
export default function OfferLettersPage() {
  const kinds = useLetterKinds()
  // Read only (the Offer Letters card set to Read only) opens the letters and their PDFs; Read & write makes and sends them.
  const canWrite = useSession().can('letters.manage')
  const letters = useLetters()
  const [editing, setEditing] = useState<{ id: number; kind: string } | null>(null)
  const [filter, setFilter] = useState('')
  const [sending, setSending] = useState<HrLetter | null>(null)
  const [removing, setRemoving] = useState<HrLetter | null>(null)
  const drop = useAction((l: HrLetter) => deleteLetter(l.id), { invalidate: [letterKeys.all] })
  const shown = (letters.data ?? []).filter((l) => !filter || l.kind === filter)
  const co = kinds.data?.company

  return (
    <>
      <PageHeader eyebrow="People" title="Offer Letters"
        description="Offer, joining, internship and other letters on the company's letterhead. Type the person's name, check the wording, make the PDF, then email it from the company's mail."
        actions={canWrite && <Button onClick={() => setEditing({ id: 0, kind: 'offer' })} disabled={!kinds.data}><Plus /> New letter</Button>} />

      {kinds.isPending ? <Skeleton className="h-28 w-full" /> : kinds.data && (
        <>
          <section aria-label="Kinds of letter" className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {kinds.data.kinds.map((k) => (
              <button key={k.key} type="button" disabled={!canWrite} onClick={() => setEditing({ id: 0, kind: k.key })}
                className="group flex items-start gap-3 rounded-xl border border-border bg-card p-4 text-left shadow-card transition-colors enabled:hover:border-primary/40 enabled:hover:bg-accent disabled:cursor-default">
                <span className="mt-0.5 rounded-lg bg-primary-soft p-2 text-primary [&_svg]:size-4"><FileSignature /></span>
                <span className="min-w-0">
                  <span className="block text-sm font-semibold">{k.label}</span>
                  <span className="block text-[12px] text-muted-foreground">{k.addressed ? 'Addressed to the person' : 'To whom it may concern'}{k.acceptance ? ', with acceptance slip' : ''}</span>
                </span>
              </button>
            ))}
          </section>
          {co && (
            <p className="mb-4 text-[13px] text-muted-foreground">
              Letters are written for <span className="font-medium text-foreground">{co.name || 'your company'}</span>
              {co.address ? `, ${co.address.split('\n').join(', ')}` : ''}. Change these details in Settings.
              {!kinds.data.mail_ready && <span className="text-warning"> No mail account is connected yet, so letters cannot be emailed until one is set up in Settings.</span>}
            </p>
          )}
        </>
      )}

      <section aria-label="Letters" className="rounded-xl border border-border bg-card shadow-card">
        <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
          <h2 className="mr-auto text-sm font-semibold">Letters made</h2>
          <Select aria-label="Show letters of kind" className="h-9 w-56" value={filter} onChange={(e) => setFilter(e.target.value)}
            placeholder="Every kind" options={(kinds.data?.kinds ?? []).map((k) => ({ value: k.key, label: k.label }))} />
        </div>
        {letters.isPending ? <Skeleton className="m-4 h-24" /> : shown.length === 0 ? (
          <p className="p-6 text-sm text-muted-foreground">{canWrite ? 'No letters yet. Choose a kind of letter above to make one.' : 'No letters yet.'}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-[12px] uppercase tracking-wide text-muted-foreground">
                <tr className="border-b border-border">
                  <th className="px-4 py-2 font-medium">Letter</th><th className="px-4 py-2 font-medium">For</th>
                  <th className="px-4 py-2 font-medium">Date</th><th className="px-4 py-2 font-medium">Status</th><th className="px-4 py-2" />
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {shown.map((l) => (
                  <tr key={l.id}>
                    <td className="px-4 py-2.5">{l.kind_label}</td>
                    <td className="px-4 py-2.5"><span className="block font-medium">{l.name}</span><span className="block text-[12px] text-muted-foreground">{[l.fields.mobile, l.email].filter(Boolean).join(' · ') || 'No mobile or email'}</span></td>
                    <td className="whitespace-nowrap px-4 py-2.5">{formatDate(l.letter_date)}</td>
                    <td className="px-4 py-2.5">
                      <div className="flex flex-wrap gap-1">
                        {l.status === 'sent' ? <Badge tone="success" dot title={`To ${l.sent_to}`}>Sent {formatDate(l.sent_at)}</Badge> : <Badge dot>Not sent</Badge>}
                        {l.has_signed ? <Badge tone="info">Signed</Badge> : <Badge tone="warning">Needs signature</Badge>}
                      </div>
                    </td>
                    <td className="px-4 py-2.5">
                      <div className="flex justify-end gap-1">
                        <Button size="sm" variant="ghost" asChild><a href={apiUrl(letterPdfUrl(l.id))} target="_blank" rel="noopener" aria-label={`Open the PDF of the letter for ${l.name}`}><FileText /> PDF</a></Button>
                        {l.has_signed && <Button size="sm" variant="ghost" asChild><a href={apiUrl(signedPdfUrl(l.id))} target="_blank" rel="noopener" aria-label={`Open the signed letter for ${l.name}`}><FileSignature /> Signed</a></Button>}
                        {canWrite && <>
                        <Button size="sm" variant="ghost" aria-label={`Change the letter for ${l.name}`} onClick={() => setEditing({ id: l.id, kind: l.kind })}><Pencil /></Button>
                        <Button size="sm" variant="outline" onClick={() => setSending(l)}><Mail /> Email</Button>
                        <Button size="sm" variant="ghost" aria-label={`Delete the letter for ${l.name}`} onClick={() => setRemoving(l)}><Trash2 /></Button>
                        </>}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {editing && kinds.data && (
        <LetterEditor key={`${editing.id}-${editing.kind}`} id={editing.id} kinds={kinds.data.kinds} salutations={kinds.data.salutations}
          startKind={editing.kind} onClose={() => setEditing(null)}
          onSaved={(l, send) => { setEditing(null); if (send) setSending(l) }} />
      )}
      {sending && <SendLetter key={sending.id} letter={sending} onClose={() => setSending(null)} />}
      <ConfirmDialog open={!!removing} onOpenChange={(o) => !o && setRemoving(null)} title={removing ? `Delete the ${removing.kind_label.toLowerCase()} for ${removing.name}?` : 'Delete this letter?'}
        description="The letter and any signed copy uploaded for it are deleted. A letter already emailed stays in the person's mailbox."
        confirmLabel="Delete it" tone="danger" onConfirm={() => { if (removing) drop.mutate(removing); setRemoving(null) }} />
    </>
  )
}

/** The form on the left, the letter's words on the right: written from the form until HR changes them by hand. */
function LetterEditor({ id, kinds, salutations, startKind, onClose, onSaved }: {
  id: number; kinds: LetterKind[]; salutations: string[]; startKind: string; onClose: () => void; onSaved: (l: HrLetter, send: boolean) => void
}) {
  const existing = useLetter(id)
  const employees = useEmployees('active')
  const [kind, setKind] = useState(startKind)
  const [employeeId, setEmployeeId] = useState<number | null>(null)
  const [fields, setFields] = useState<LetterFields>({ salutation: 'Mr.' })
  const [letterDate, setLetterDate] = useState(today())
  const [sig, setSig] = useState({ title: kinds.find((k) => k.key === startKind)?.signatory ?? 'HR Manager', name: '' })
  const [words, setWords] = useState({ subject: '', body: '' })
  const [handEdited, setHandEdited] = useState(false)
  const [redo, setRedo] = useState(false)
  const loaded = useRef(false)
  const k = kinds.find((x) => x.key === kind) ?? kinds[0]!

  // An existing letter: its own particulars and words, which are kept as they are.
  useEffect(() => {
    const l = existing.data
    if (!l || loaded.current) return
    loaded.current = true
    setKind(l.kind)
    setEmployeeId(l.employee_id)
    setFields({ ...l.fields })
    setLetterDate(l.letter_date || today())
    setSig({ title: l.signatory_title, name: l.signatory_name })
    setWords({ subject: l.subject, body: l.body ?? '' })
    setHandEdited(true)
  }, [existing.data])

  // A new letter's words follow the form until they are changed by hand.
  const typed = useDebounced(JSON.stringify(fields), 350)
  useEffect(() => {
    if (handEdited || (id && !loaded.current)) return
    let live = true
    draftLetter(kind, JSON.parse(typed) as LetterFields).then((d) => { if (live) setWords({ subject: d.subject, body: d.body }) }).catch(() => {})
    return () => { live = false }
  }, [kind, typed, handEdited, id])

  const set = (key: string, value: string) => setFields((f) => ({ ...f, [key]: value }))
  const chooseKind = (next: string) => {
    setKind(next)
    setSig((s) => ({ ...s, title: kinds.find((x) => x.key === next)?.signatory ?? s.title }))
    setHandEdited(false)
  }
  const chooseEmployee = (value: string) => {
    const e = employees.data?.find((x) => String(x.id) === value)
    setEmployeeId(e ? e.id : null)
    if (!e) return
    setFields((f) => ({
      ...f, name: e.full_name || `${e.first_name} ${e.last_name}`.trim(), email: e.email || e.org_email || '', mobile: e.phone || f.mobile || '',
      designation: e.job_title || f.designation || '', department: e.department_name || f.department || '',
      employee_code: e.employee_id || f.employee_code || '', start_date: e.start_date || f.start_date || '',
      ...(e.end_date ? { end_date: e.end_date } : {}),
    }))
  }

  const payload = () => ({ kind, employee_id: employeeId, letter_date: letterDate, fields, subject: words.subject, body: words.body, signatory_title: sig.title, signatory_name: sig.name })
  const save = useAction((send: boolean) => (id ? updateLetter(id, payload()) : createLetter(payload())).then((l) => ({ l, send })), {
    invalidate: [letterKeys.all],
    success: ({ l }) => (id ? `Letter for ${l.name} saved` : `Letter for ${l.name} made`),
    onSuccess: ({ l, send }) => onSaved(l, send),
  })
  const ready = !!(fields.name ?? '').trim() && !!words.body.trim()
  const people = useMemo(() => (employees.data ?? []).map((e) => ({ value: e.id, label: `${e.full_name || e.first_name}${e.job_title ? ` - ${e.job_title}` : ''}` })), [employees.data])

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} size="xl" title={id ? `Change ${k.label.toLowerCase()}` : `New ${k.label.toLowerCase()}`}
      description="Fill in the person's details on the left. The wording on the right is written for you and can be changed before the letter is made.">
      {id > 0 && existing.isPending ? <Skeleton className="h-64" /> : (
        <form onSubmit={(e) => { e.preventDefault(); if (ready) save.mutate(false) }}>
          <div className="grid gap-6 lg:grid-cols-2">
            <div className="grid content-start gap-4">
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Kind of letter" htmlFor="ol-kind">
                  <Select id="ol-kind" value={kind} disabled={id > 0} onChange={(e) => chooseKind(e.target.value)} options={kinds.map((x) => ({ value: x.key, label: x.label }))} />
                </Field>
                <Field label="Letter date" htmlFor="ol-date"><Input id="ol-date" type="date" value={letterDate} onChange={(e) => setLetterDate(e.target.value)} /></Field>
              </div>
              <Field label="Fill from an employee" htmlFor="ol-emp" hint="Optional. For a new joiner who is not in the app yet, just type the name below.">
                <Select search id="ol-emp" value={employeeId ?? ''} onChange={(e) => chooseEmployee(e.target.value)} placeholder="Not an employee yet" options={people} />
              </Field>
              <div className="grid gap-4 sm:grid-cols-[6rem_1fr]">
                <Field label="Title" htmlFor="ol-sal">
                  <Select id="ol-sal" value={fields.salutation ?? ''} onChange={(e) => set('salutation', e.target.value)} options={salutations.map((s) => ({ value: s, label: s || 'None' }))} />
                </Field>
                <Field label="Name of the employee" htmlFor="ol-name">
                  <Input id="ol-name" value={fields.name ?? ''} maxLength={200} autoFocus onChange={(e) => set('name', e.target.value)} placeholder="Full name as it should appear" />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Mobile number" htmlFor="ol-mobile" hint={k.addressed ? 'Printed under the name.' : undefined}>
                  <Input id="ol-mobile" type="tel" inputMode="tel" value={fields.mobile ?? ''} maxLength={20} onChange={(e) => set('mobile', e.target.value)} placeholder="+91 98765 43210" />
                </Field>
                <Field label="Email" htmlFor="ol-email" hint={k.addressed ? 'Printed under the name, and where the letter is emailed.' : 'Where the letter is emailed.'}>
                  <Input id="ol-email" type="email" value={fields.email ?? ''} maxLength={200} onChange={(e) => set('email', e.target.value)} placeholder="name@example.com" />
                </Field>
              </div>
              {k.addressed && (
                <Field label="Name after “Dear”" htmlFor="ol-greet" hint="Optional. How the letter greets them, e.g. Nihas. Leave empty for the full name.">
                  <Input id="ol-greet" value={fields.greeting_name ?? ''} maxLength={100} onChange={(e) => set('greeting_name', e.target.value)} />
                </Field>
              )}
              <div className="grid gap-4 sm:grid-cols-2">
                {k.fields.map((f) => (
                  <Field key={f.key} label={f.label} htmlFor={`ol-${f.key}`}>
                    <Input id={`ol-${f.key}`} type={f.type === 'date' ? 'date' : f.type === 'text' ? 'text' : 'number'} min={f.type === 'text' || f.type === 'date' ? undefined : 0}
                      inputMode={f.type === 'money' || f.type === 'number' ? 'decimal' : undefined}
                      value={fields[f.key] ?? ''} maxLength={200} onChange={(e) => set(f.key, e.target.value)} />
                  </Field>
                ))}
              </div>
              <div className="grid gap-4 rounded-lg border border-dashed border-border p-3 sm:grid-cols-2">
                <p className="text-[12px] text-muted-foreground sm:col-span-2">The authorised signatory's place is left empty on the letter, for the signature of whoever signs for this designation.</p>
                <Field label="Signatory's designation" htmlFor="ol-sig">
                  <Input id="ol-sig" list="ol-sig-list" value={sig.title} maxLength={100} onChange={(e) => setSig((s) => ({ ...s, title: e.target.value }))} />
                  <datalist id="ol-sig-list">{SIGNATORIES.map((s) => <option key={s} value={s} />)}</datalist>
                </Field>
                <Field label="Signatory's name" htmlFor="ol-signame" hint="Optional.">
                  <Input id="ol-signame" value={sig.name} maxLength={100} onChange={(e) => setSig((s) => ({ ...s, name: e.target.value }))} />
                </Field>
              </div>
            </div>

            <div className="grid content-start gap-4">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold">The letter</h3>
                {handEdited && <Button type="button" size="sm" variant="ghost" onClick={() => setRedo(true)}><RotateCcw /> Write it again from the details</Button>}
              </div>
              <Field label="Subject" htmlFor="ol-subject">
                <Input id="ol-subject" value={words.subject} maxLength={200} onChange={(e) => { setHandEdited(true); setWords((w) => ({ ...w, subject: e.target.value })) }} />
              </Field>
              <Field label="Wording" htmlFor="ol-body" hint="Leave a blank line between paragraphs. A paragraph starting 1. 2. 3. is printed as a numbered term. Lines like ______ are details not filled in yet.">
                <Textarea id="ol-body" rows={20} className="font-[inherit] text-[13px] leading-relaxed" value={words.body}
                  onChange={(e) => { setHandEdited(true); setWords((w) => ({ ...w, body: e.target.value })) }} />
              </Field>
            </div>
          </div>
          <div className="mt-5 flex flex-wrap items-center justify-end gap-2 border-t border-border pt-4">
            {id > 0 && existing.data?.has_signed && <p className="mr-auto text-[12px] text-warning">Saving changes removes the signed copy uploaded for this letter.</p>}
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" variant="outline" loading={save.isPending && save.variables === false} disabled={!ready || save.isPending}>Save letter</Button>
            <Button type="button" loading={save.isPending && save.variables === true} disabled={!ready || save.isPending} onClick={() => save.mutate(true)}><Upload /> Save, then sign and email</Button>
          </div>
        </form>
      )}
      <ConfirmDialog open={redo} onOpenChange={setRedo} title="Write the letter again?" description="Your changes to the subject and wording are replaced by wording written from the details."
        confirmLabel="Write it again" onConfirm={() => { setHandEdited(false); setRedo(false) }} />
    </Modal>
  )
}

/** Emails the letter from the company's mail: the signed copy once one is uploaded, else the letter as the app makes it. */
function SendLetter({ letter, onClose }: { letter: HrLetter; onClose: () => void }) {
  const fresh = useLetter(letter.id)
  const l = fresh.data ?? letter
  const [email, setEmail] = useState(letter.email)
  const [message, setMessage] = useState('')
  const file = useRef<HTMLInputElement>(null)
  const refresh = [letterKeys.all, letterKeys.one(letter.id)]
  const send = useAction(() => sendLetter(letter.id, email.trim(), message.trim()), { invalidate: refresh, onSuccess: onClose })
  const upload = useAction((f: File) => uploadSigned(letter.id, f), { invalidate: refresh })
  const unsign = useAction(() => removeSigned(letter.id), { invalidate: refresh })
  const valid = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())

  return (
    <Modal open onOpenChange={(o) => !o && onClose()} title={`Email the letter to ${l.name}`}
      description={`${l.kind_label} for ${l.name}, sent from the company's mail with the letter attached as a PDF.`}>
      <form onSubmit={(e) => { e.preventDefault(); if (valid && l.has_signed) send.mutate() }}>
        <div className="grid gap-4">
          <Field label="Send to" htmlFor="sl-email"><Input id="sl-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoFocus /></Field>
          <Field label="A note in the email" htmlFor="sl-msg" hint="Optional. Goes in the email above the signature.">
            <Textarea id="sl-msg" rows={3} maxLength={2000} value={message} onChange={(e) => setMessage(e.target.value)} />
          </Field>
          <div className="rounded-lg border border-border bg-muted/30 p-3 text-[13px]">
            <p className="mb-2 font-medium">Signed letter</p>
            {l.has_signed ? (
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="info">Signed copy</Badge>
                <a className="text-primary hover:underline" href={apiUrl(signedPdfUrl(l.id))} target="_blank" rel="noopener">{l.signed_name}</a>
                <Button type="button" size="sm" variant="ghost" loading={unsign.isPending} onClick={() => unsign.mutate()}><X /> Remove and upload again</Button>
              </div>
            ) : (
              <>
                <p className="text-muted-foreground">
                  A letter cannot be sent without the signature. Download the <a className="text-primary hover:underline" href={apiUrl(letterPdfUrl(l.id))} target="_blank" rel="noopener">letter</a>,
                  add the signatory's digital signature in the empty place, and upload the signed PDF here.
                </p>
                <input ref={file} type="file" accept="application/pdf,.pdf" className="hidden"
                  onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = '' }} />
                <Button type="button" size="sm" variant="outline" className="mt-2" loading={upload.isPending} onClick={() => file.current?.click()}><Upload /> Upload the signed PDF</Button>
              </>
            )}
          </div>
          {!l.has_signed && <p role="status" className="text-[13px] font-medium text-warning">Upload the signed letter to send it.</p>}
          {l.status === 'sent' && <p className="text-[12px] text-muted-foreground">Already sent to {l.sent_to} on {formatDate(l.sent_at)}. Sending again emails it once more.</p>}
        </div>
        <div className="mt-5 flex items-center justify-end gap-2 border-t border-border pt-4">
          <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
          <Button type="submit" loading={send.isPending} disabled={!valid || !l.has_signed || upload.isPending}><Mail /> Send email</Button>
        </div>
      </form>
    </Modal>
  )
}
