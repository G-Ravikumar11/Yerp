import { useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { Camera, Images, MapPin, X } from 'lucide-react'
import { diaryKeys } from '@/api/diary'
import { fileKeys, uploadFiles } from '@/api/files'
import { storyKeys } from '@/api/stories'
import { api, get } from '@/lib/api'
import { today } from '@/lib/format'
import { takePhoto } from '@/lib/mobile'
import { queryClient } from '@/lib/query'
import { cn } from '@/lib/utils'
import { toast } from '@/stores/toast'
import { useCurrentSite } from './site'
import { ghostBtn, redBtn } from './ui'

/**
 * Today's diary for the site, opened if the site has none yet. The Feed is the diary's own photos, so a post is a photo
 * added to today's diary (and shows in the Site stories row at once); nothing else on the day is filled in.
 */
async function todaysDiary(job: number) {
  const day = today()
  const found = await get<{ diaries: { id: number }[] }>(`/api/diary?job_id=${job}&date_from=${day}&date_to=${day}`)
  if (found.diaries[0]) return found.diaries[0].id
  return (await api<{ diary: { id: number } }>('/api/diary', { method: 'POST', body: { job_id: job, diary_date: day } })).diary.id
}

function Thumb({ file, onRemove }: { file: File; onRemove: () => void }) {
  const src = useMemo(() => URL.createObjectURL(file), [file])
  useEffect(() => () => URL.revokeObjectURL(src), [src])
  return (
    <span className="relative block aspect-square overflow-hidden rounded-xl bg-white/10">
      <img src={src} alt="" className="size-full object-cover" />
      <button type="button" onClick={onRemove} aria-label="Remove this photo" className="absolute right-1 top-1 grid size-7 place-items-center rounded-full bg-black/60 text-white active:bg-black/80"><X className="size-4" /></button>
    </span>
  )
}

/** The sheet the + opens for "Feed": photos from the camera or the gallery, a line about them, and Post. */
export function FeedSheet({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { site } = useCurrentSite()
  const [photos, setPhotos] = useState<File[]>([])
  const [caption, setCaption] = useState('')
  const [busy, setBusy] = useState(false)
  const camera = useRef<HTMLInputElement>(null)
  const gallery = useRef<HTMLInputElement>(null)
  useEffect(() => { if (!open) { setPhotos([]); setCaption('') } }, [open])

  const add = (list: ArrayLike<File> | null) => {
    const chosen = list ? Array.from(list).filter((f) => f.type.startsWith('image/')) : [] // copied now: the input is emptied straight after
    if (chosen.length) setPhotos((p) => [...p, ...chosen])
  }
  const post = async () => {
    if (!site || !photos.length || busy) return
    setBusy(true)
    try {
      const diary = await todaysDiary(site.id)
      const { done, failed } = await uploadFiles(photos, 'diary', diary, caption.trim() ? { caption: caption.trim() } : {})
      void queryClient.invalidateQueries({ queryKey: storyKeys.row })
      void queryClient.invalidateQueries({ queryKey: fileKeys.all })
      void queryClient.invalidateQueries({ queryKey: diaryKeys.all })
      if (failed.length) {
        // What went up stays up; only what did not is kept to send again.
        const sent = photos.length - failed.length
        toast.error(`${failed.join(' - ')}${sent ? ` (${sent} went up)` : ''}`)
        if (done) setPhotos(photos.filter((f) => failed.some((m) => m.startsWith(`${f.name}:`))))
        return
      }
      toast.success(`Posted to ${site.name}`)
      onClose()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not post. Check the connection and try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <AnimatePresence>
      {open && (
        <>
          <motion.button type="button" aria-label="Close" onClick={() => !busy && onClose()} className="fixed inset-0 z-50 bg-black/55 backdrop-blur-[2px]" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} />
          <motion.div
            role="dialog"
            aria-label="Post to the feed"
            className="fixed inset-x-0 bottom-0 z-[51] mx-auto max-h-[90dvh] max-w-xl overflow-y-auto rounded-t-[28px] bg-[image:var(--app-dark)] pl-[max(1rem,env(safe-area-inset-left))] pr-[max(1rem,env(safe-area-inset-right))] pb-[calc(24px+env(safe-area-inset-bottom))] pt-2.5 text-white"
            initial={{ y: '100%' }}
            animate={{ y: 0 }}
            exit={{ y: '100%' }}
            transition={{ type: 'spring', stiffness: 420, damping: 38 }}
          >
            <div className="mx-auto mb-4 h-[5px] w-11 rounded-full bg-white/25" />
            <button type="button" onClick={onClose} aria-label="Close" className="absolute right-4 top-5 grid size-9 place-items-center rounded-full border border-white/20 text-white/80"><X className="size-4" /></button>
            <h2 className="mb-3 text-[24px] font-bold tracking-tight">Post to the feed</h2>
            <div className="mb-4 flex items-center gap-2.5 rounded-2xl border border-white/14 bg-white/[0.04] px-3.5 py-3">
              <MapPin className="size-5 shrink-0 text-[#ff8a7d]" />
              <span className="min-w-0 leading-tight"><b className="block truncate text-[14px] font-semibold">{site?.name ?? 'No site chosen'}</b><span className="text-[12px] text-[#b9aeb0]">{site ? 'Goes into today’s diary and shows as a Site story. Change the site on Home.' : 'Pick a site on Home first'}</span></span>
            </div>

            <input ref={camera} type="file" accept="image/*" capture="environment" className="sr-only" aria-label="Take a photo" onChange={(e) => { add(e.target.files); e.target.value = '' }} />
            <input ref={gallery} type="file" accept="image/*" multiple className="sr-only" aria-label="Choose photos" onChange={(e) => { add(e.target.files); e.target.value = '' }} />
            <div className="grid grid-cols-2 gap-2.5">
              <button type="button" onClick={() => void takePhoto(camera.current, add)} className={cn(ghostBtn, 'h-12 border-white/20 bg-white/[0.06] text-sm text-white')}><Camera className="size-5" /> Take a photo</button>
              <button type="button" onClick={() => gallery.current?.click()} className={cn(ghostBtn, 'h-12 border-white/20 bg-white/[0.06] text-sm text-white')}><Images className="size-5" /> From gallery</button>
            </div>

            {photos.length > 0 && (
              <div className="mt-3.5 grid grid-cols-4 gap-2" aria-label="Photos to post">
                {photos.map((f, i) => <Thumb key={`${f.name}-${f.size}-${i}`} file={f} onRemove={() => setPhotos(photos.filter((_, j) => j !== i))} />)}
              </div>
            )}

            <label htmlFor="feed-caption" className="mb-1.5 mt-4 block text-[12.5px] font-semibold text-[#d9cfd1]">A line about it (optional)</label>
            <textarea
              id="feed-caption"
              rows={2}
              maxLength={200}
              value={caption}
              onChange={(e) => setCaption(e.target.value)}
              placeholder="What is this? Slab shuttering on level 4..."
              className="w-full resize-none rounded-2xl border border-white/20 bg-white/[0.06] px-3.5 py-3 text-[15px] text-white placeholder:text-white/40 focus:outline-none focus-visible:border-primary"
            />

            <button type="button" disabled={!site || !photos.length || busy} onClick={() => void post()} className={cn(redBtn, 'mt-4 h-12 w-full text-[15px] disabled:opacity-50')}>
              {busy ? 'Posting...' : photos.length ? `Post ${photos.length} ${photos.length === 1 ? 'photo' : 'photos'}` : 'Add a photo to post'}
            </button>
          </motion.div>
        </>
      )}
    </AnimatePresence>
  )
}
