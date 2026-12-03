import { MapPin } from 'lucide-react'
import { Select } from '@/components/ui'
import { projectLabel, useProjects } from '@/api/projects'

/** One site's books: every project in the company to choose from; "All sites" shows them all. */
export function SiteFilter({ value, onChange }: { value: number; onChange: (job: number) => void }) {
  const projects = useProjects()
  return (
    <div className="flex w-56 items-center gap-1.5">
      <MapPin className="size-4 shrink-0 text-muted-foreground" aria-hidden />
      <Select aria-label="Site" value={value ? String(value) : ''} onChange={(e) => onChange(Number(e.target.value) || 0)} placeholder="All sites"
        options={(projects.data ?? []).map((p) => ({ value: p.id, label: projectLabel(p) }))} />
    </div>
  )
}
