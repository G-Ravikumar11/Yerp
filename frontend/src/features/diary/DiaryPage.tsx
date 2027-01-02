import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { FileSpreadsheet, FileText, Image, Plus } from 'lucide-react'
import { PageHeader } from '@/components/layout/PageHeader'
import { DataTable, type TableColumn } from '@/components/data/DataTable'
import { FilesModal } from '@/components/data/FilesModal'
import { ProjectPicker } from '@/components/data/ProjectPicker'
import { Badge, Button, Skeleton, Stat, StatGrid } from '@/components/ui'
import { useDiaries, useLabourHistory, type DiaryRow } from '@/api/diary'
import { formatDate, today } from '@/lib/format'
import { formatINR } from '@/lib/utils'
import { personKey, useSession } from '@/lib/session'
import { isMine, useOffline } from '@/stores/offline'
import { DiaryFormModal } from './DiaryFormModal'
import { MasterDelete } from '@/features/deleteorder/MasterDelete'
import { useCardViews } from '@/components/data/cardViews'

/** The daily site record: who turned up, what the weather did, what got built and what stopped it. */
export default function DiaryPage() {
  // The phone's + sheet sends the site it is on (?job=) and asks for today's form (&today=1); a site story asks for the day
  // its photo is on (&day=); the website just opens the page.
  const [params, setParams] = useSearchParams()
  // The day's two PDFs, the Daily Labour Report and the Daily Progress Report, for those given "Download the daily reports".
  const reports = useSession().can('diary.reports')
  const [job, setJob] = useState(Number(params.get('job')) || 0)
  const wantsToday = useRef(params.get('today') === '1')
  const [open, setOpen] = useState<number | 'new' | null>(Number(params.get('day')) || null)
  const [photos, setPhotos] = useState<DiaryRow | null>(null)
  const q = useDiaries(job)
  // Today's diary for that site: the day already started if there is one, else a new day.
  useEffect(() => {
    if (!wantsToday.current || !job || !q.data) return
    wantsToday.current = false
    const started = q.data.diaries.find((d) => d.diary_date === today())
    setOpen(started ? started.id : 'new')
    setParams({}, { replace: true })
  }, [job, q.data, setParams])
  const labour = useLabourHistory(job)
  // Days entered here without signal are not on the server yet, so the counts above do not include them.
  const kept = useOffline((s) => s.queue.filter((x) => x.method === 'POST' && x.url === '/api/diary' && isMine(x, personKey()) && (x.body as { job_id?: number } | undefined)?.job_id === job).length)
  const s = q.data?.summary
  const cards = useCardViews({
    mandays: { label: 'Days with mandays', test: (r: DiaryRow) => r.total_mandays > 0 },
    labour: { label: 'Days with labour cost', test: (r: DiaryRow) => r.labour_cost > 0 },
    plant: { label: 'Days with plant', test: (r: DiaryRow) => r.plant_cost > 0 },
    rain: { label: 'Rained off', test: (r: DiaryRow) => r.lost_to_weather },
  })
  const columns: TableColumn<DiaryRow>[] = [
    { id: 'date', header: 'Date', sort: (r) => r.diary_date, cell: (r) => <div><button type="button" className="font-semibold text-primary underline-offset-2 hover:underline" onClick={() => setOpen(r.id)}>{formatDate(r.diary_date)}</button>{r.lost_to_weather && <div className="text-xs text-warning">rained off</div>}
      {/* On a phone the column of downloads is hidden for room, so the two daily reports sit under the date. */}
      {reports && (
        <div className="mt-1.5 flex gap-1.5 md:hidden">
          <Button size="sm" variant="outline" asChild><a href={`/api/diary/${r.id}/labour.pdf`} target="_blank" rel="noreferrer" aria-label={`Daily Labour Report (PDF) for ${formatDate(r.diary_date)}`}><FileText /> DLR</a></Button>
          <Button size="sm" variant="outline" asChild><a href={`/api/diary/${r.id}/report.pdf`} target="_blank" rel="noreferrer" aria-label={`Daily Progress Report (PDF) for ${formatDate(r.diary_date)}`}><FileText /> DPR</a></Button>
        </div>
      )}</div> },
    { id: 'weather', header: 'Weather', hideBelow: 'md', cell: (r) => `${r.weather}${r.rain_hours ? ` - ${r.rain_hours}h` : ''}` },
    { id: 'md', header: 'Mandays', align: 'right', sort: (r) => r.total_mandays, cell: (r) => <strong>{r.total_mandays}</strong> },
    { id: 'lab', header: 'Labour', hideBelow: 'lg', align: 'right', cell: (r) => formatINR(r.labour_cost) },
    { id: 'plant', header: 'Plant', hideBelow: 'lg', align: 'right', cell: (r) => formatINR(r.plant_cost) },
    { id: 'work', header: 'Work done', hideBelow: 'md', cell: (r) => <div className="max-w-64"><span className="line-clamp-2">{r.work_done}</span>{r.holdups && <div className="line-clamp-1 text-xs text-warning">held up: {r.holdups}</div>}</div> },
    { id: 'status', header: 'Status', cell: (r) => <Badge tone={r.status === 'SUBMITTED' ? 'success' : 'neutral'} dot>{r.status === 'SUBMITTED' ? 'Signed off' : 'Draft'}</Badge> },
    { id: 'photos', header: '', align: 'right', cell: (r) => <Button size="sm" variant="outline" onClick={() => setPhotos(r)}><Image /> Photos</Button> },
    {
      id: 'act',
      header: '',
      align: 'right',
      hideBelow: 'md',
      cell: (r) => (
        <div className="flex justify-end gap-1.5">
          <Button size="sm" variant="outline" asChild><a href={`/api/diary/${r.id}/export.xlsx`} title="The day as a workbook"><FileSpreadsheet /> Excel</a></Button>
          {reports && <Button size="sm" variant="outline" asChild><a href={`/api/diary/${r.id}/labour.pdf`} target="_blank" rel="noreferrer" title="Daily Labour Report (PDF): each trade on site with its nature of work, agency, heads and mandays"><FileText /> DLR</a></Button>}
          {reports && <Button size="sm" variant="outline" asChild><a href={`/api/diary/${r.id}/report.pdf`} target="_blank" rel="noreferrer" title="Daily Progress Report (PDF) on the letterhead, with the plan against the day, hindrances and photos"><FileText /> DPR</a></Button>}
        </div>
      ),
    },
    { id: 'master-del', header: '', align: 'right', hideBelow: 'md', width: '3.5rem', cell: (r) => <MasterDelete kind="diary" id={r.id} label={String(r.diary_date)} noun="diary day" /> },
  ]
  const top = Math.max(...(labour.data?.by_trade.map((t) => t.mandays) ?? [0]), 1)
  return (
    <>
      <PageHeader eyebrow="Projects" title="Site Diary" description="Who turned up, what the weather did, what got built and what stopped it." actions={<Button disabled={!job} onClick={() => setOpen('new')}><Plus /> Record a day</Button>} />
      <div className="mb-6"><ProjectPicker value={job} onChange={setJob} id="diary-job" /></div>
      {kept > 0 && <p role="status" className="mb-3 rounded-lg bg-info-soft px-3 py-2 text-[13px] text-info">{kept === 1 ? '1 day is' : `${kept} days are`} kept on this phone and not counted below until {kept === 1 ? 'it has' : 'they have'} gone up.</p>}
      <StatGrid>
        <Stat {...cards.all()} label="Days recorded" value={s?.days_recorded ?? 0} loading={q.isPending && job > 0} />
        <Stat {...cards.card('mandays')} label="Mandays" value={s?.mandays ?? 0} loading={q.isPending && job > 0} />
        <Stat {...cards.card('labour')} label="Labour" value={formatINR(s?.labour_cost ?? 0)} loading={q.isPending && job > 0} />
        <Stat {...cards.card('plant')} label="Plant" value={formatINR(s?.plant_cost ?? 0)} loading={q.isPending && job > 0} />
        <Stat {...cards.card('rain')} label="Rained off" value={s?.days_lost_to_weather ?? 0} loading={q.isPending && job > 0} />
      </StatGrid>
      {cards.note}
      <DataTable label="Diary days" rows={cards.of(q.data?.diaries ?? [])} columns={columns} rowKey={(r) => r.id} loading={q.isPending && job > 0} empty="No days recorded on this site yet." />
      {(labour.data?.by_trade.length ?? 0) > 0 && (
        <section aria-label="Who has been on this site" className="mt-6 rounded-xl border border-border bg-card p-4 shadow-card">
          <h2 className="text-sm font-semibold">Who has been on this site</h2>
          <p className="mb-3 text-[13px] text-muted-foreground">{labour.data?.summary.mandays} mandays over {labour.data?.summary.days_worked} working days - average labour strength {labour.data?.summary.average_crew} - {formatINR(labour.data?.summary.labour_cost)} in wages - {labour.data?.summary.rain_hours} hours of rain</p>
          {labour.data?.by_trade.map((t) => (
            <div key={t.trade} className="mb-2">
              <div className="flex justify-between text-[13px]"><span>{t.trade}</span><span className="text-muted-foreground">{t.mandays} md - {formatINR(t.cost)}</span></div>
              <div className="mt-1 h-2 overflow-hidden rounded-md bg-muted"><div className="h-full bg-primary" style={{ width: `${(t.mandays / top) * 100}%` }} /></div>
            </div>
          ))}
        </section>
      )}
      {labour.isPending && job > 0 && <Skeleton className="mt-6 h-24 w-full" />}
      <DiaryFormModal job={job} id={open} onClose={() => setOpen(null)} onOpen={setOpen} />
      {photos && <FilesModal type="diary" id={photos.id} title={`diary ${formatDate(photos.diary_date)}`} onClose={() => setPhotos(null)} />}
    </>
  )
}
