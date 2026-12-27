import { Field, Select } from '@/components/ui'
import { useSiteChoices } from '@/api/attendance'

/** The site a People page is narrowed to. `none` says what having no site means on that page. */
export function SiteFilter({ value, onChange, none, className = 'mb-4 w-full sm:w-80' }: { value: string; onChange: (v: string) => void; none: string; className?: string }) {
  const sites = useSiteChoices().data ?? []
  return (
    <Field label="Site" htmlFor="site-filter" className={className}>
      <Select id="site-filter" value={value} onChange={(e) => onChange(e.target.value)} placeholder="All sites" className={value ? 'border-primary bg-primary-soft font-medium' : undefined}
        options={[...sites.map((s) => ({ value: s.id, label: s.live ? s.name : `${s.name} (closed)` })), { value: 'none', label: none }]} />
    </Field>
  )
}
