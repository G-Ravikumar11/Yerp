import { useState } from 'react'
import { WHY_CHANGED } from '@/api/phone'
import { Button, Textarea } from '@/components/ui'

/** The longest note the server keeps with a request (backend/app/services/device_clock.py). */
export const NOTE_MAX = 300

/**
 * "I changed my phone": a person who already has a phone on record and signs in on another one does not ask by a single tap.
 * They say why the phone is changing (the old one broke, was lost, was replaced), and "Send to Master" sends that note with the
 * request, so the Master reads the reason beside the approval.
 */
export function ChangePhoneAsk({ label, busy, onSend, className, question = WHY_CHANGED }: { label: string; busy?: boolean; onSend: (note: string) => void; className?: string; question?: string }) {
  const [open, setOpen] = useState(false)
  const [note, setNote] = useState('')
  const ready = note.trim().length >= 3

  if (!open) {
    return (
      <button type="button" disabled={busy} onClick={() => setOpen(true)} className={className ?? 'mt-2 rounded-full border border-border bg-card px-3.5 py-1.5 text-[13px] font-semibold disabled:opacity-60'}>
        {label}
      </button>
    )
  }
  return (
    <form
      className="mt-3 space-y-2"
      onSubmit={(e) => { e.preventDefault(); if (ready && !busy) onSend(note.trim()) }}
    >
      <label htmlFor="change-phone-why" className="block text-[13px] font-semibold">{question}</label>
      <Textarea
        id="change-phone-why" rows={3} maxLength={NOTE_MAX} value={note} autoFocus
        onChange={(e) => setNote(e.target.value)}
        placeholder={question === WHY_CHANGED ? 'For example: my old phone broke, or I bought a new phone' : 'For example: this is my own phone, I only changed it last week'}
      />
      <div className="flex gap-2">
        <Button type="submit" size="sm" loading={busy} disabled={!ready}>Send to Master</Button>
        <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => setOpen(false)}>Cancel</Button>
      </div>
    </form>
  )
}
