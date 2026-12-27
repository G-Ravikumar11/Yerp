import { useSearchParams } from 'react-router-dom'

/** '' is every site, 'none' no site, otherwise a project's id. Kept in the address, so it stays while the tabs change and on going back. */
export function useSiteFilter(): [string, (v: string) => void] {
  const [params, setParams] = useSearchParams()
  const set = (v: string) => setParams((was) => {
    const p = new URLSearchParams(was)
    if (v) p.set('site', v); else p.delete('site')
    return p
  }, { replace: true })
  return [params.get('site') ?? '', set]
}
