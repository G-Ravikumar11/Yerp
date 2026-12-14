import { describe, expect, it } from 'vitest'
import { matchRoutes } from 'react-router-dom'
import { TILES } from '@/app-mobile/AddSheet'
import { TABS, TAB_TITLES } from '@/app-mobile/tabs'
import { SCREENS } from '@/routes'
import { linkTarget } from './deepLink'
import { itemFor, trailFor, visibleNav } from './nav'
import { infoFor } from './pageInfo'

const canWith = (...held: string[]) => (perm: string) => perm.split('|').some((p) => held.includes(p))
// Everybody on staff has their own work in the menu, so it is left out of what is compared.
const groups = (held: string[], staff = true) => visibleNav(canWith(...held), staff).filter((e) => e.kind === 'group' && e.id !== 'me').map((e) => e.id)

describe('the menu follows the portals a person holds', () => {
  it('shows site staff their own work and the Projects portal, and nothing else', () => {
    expect(groups(['self.service', 'projects.view'])).toEqual(['projects'])
  })
  it('hides a portal from somebody without its right, whatever else they hold', () => {
    expect(groups(['self.service', 'bills.view_all', 'purchase.manage'])).toEqual([])
  })
  it('shows each portal on its own right', () => {
    expect(groups(['money.view', 'bills.view_all'])).toEqual(['money'])
    expect(groups(['store.view', 'purchase.manage'])).toEqual(['store'])
    expect(groups(['subcontractors.view'])).toEqual(['subcontractors'])
    expect(groups(['clients.view', 'customers.manage'])).toEqual(['clients'])
    expect(groups(['people.manage'])).toEqual(['people'])
  })
  it('still asks a screen for its own right inside a portal', () => {
    const money = visibleNav(canWith('money.view'), true).find((e) => e.kind === 'group' && e.id === 'money')
    expect(money).toBeUndefined() // every Money screen also needs View all bills
  })
  it('shows the Website page to whoever has "Manage website", and Settings to the Master alone', () => {
    const link = (can: (p: string) => boolean, staff: boolean, id: string) => visibleNav(can, staff).some((e) => e.kind === 'link' && e.id === id)
    expect(link(canWith('people.manage', 'projects.view', 'bills.view_all'), true, 'website')).toBe(false)
    expect(link(canWith('website.manage'), true, 'website')).toBe(true)
    expect(link(canWith('website.manage'), true, 'settings')).toBe(false)
    expect(link(() => true, false, 'website')).toBe(true)
    expect(link(() => true, false, 'settings')).toBe(true)
  })
  it("gives the MD the Master's menu: the Command Center, no HO Portal and no \"My work\", and Settings stays the Master's", () => {
    const md = canWith('ho.view_all', 'projects.view', 'clients.view', 'subcontractors.view', 'store.view', 'money.view', 'bills.view_all', 'people.view', 'reports.view')
    const ids = visibleNav(md, true, false, true, true).map((e) => e.id)
    expect(ids).toContain('dashboard')
    expect(ids).not.toContain('ho')
    expect(ids).not.toContain('me')
    expect(ids).not.toContain('settings')
    expect(ids).toEqual(expect.arrayContaining(['approvals', 'projects', 'clients', 'subcontractors', 'money', 'people']))
    // The same rights without the Master's view are an ordinary staff menu.
    const staff = visibleNav(md, true, false, true).map((e) => e.id)
    expect(staff).toEqual(expect.arrayContaining(['ho', 'me']))
    expect(staff).not.toContain('dashboard')
    expect(trailFor('/', false).map((t) => t.label)).toEqual(['Command Center'])
  })
  it('gives the Master every portal', () => {
    const everything = () => true
    const ids = visibleNav(everything, false).filter((e) => e.kind === 'group').map((e) => e.id)
    expect(ids).toEqual(expect.arrayContaining(['projects', 'clients', 'subcontractors', 'store', 'money', 'people']))
  })
  it('gives the store its numbered steps, shown to whoever has the Store portal and something to do in it', () => {
    const store = (held: string[]) => visibleNav(canWith(...held), true).some((e) => e.kind === 'group' && e.id === 'store')
    expect(store(['store.view', 'purchase.manage'])).toBe(true)          // purchase
    expect(store(['store.view', 'store.inward.view'])).toBe(true)        // a storekeeper
    expect(store(['purchase.manage'])).toBe(false)                       // no Store portal
    expect(store(['store.view'])).toBe(false)                            // the portal, and nothing in it
  })
  it('keeps a store screen under Store in the path shown at the top', () => {
    expect(trailFor('/store/purchase-orders').map((t) => t.label)).toEqual(['Home', 'Store', '2. Buy (Purchase Order)'])
    expect(trailFor('/store/enquiries/4').map((t) => t.label)).toEqual(['Home', 'Store', 'Supplier Quotes', 'Details'])
    expect(trailFor('/store/hub/outward/indent/7').map((t) => t.label)).toEqual(['Home', 'Store', '4. Material Request', 'Details'])
    expect(trailFor('/store/hub/inward/grn').map((t) => t.label)).toEqual(['Home', 'Store', 'All Store Screens', 'Details'])
    expect(trailFor('/store/receive').map((t) => t.label)).toEqual(['Home', 'Store', '3. Receive Material'])
    expect(trailFor('/store').map((t) => t.label)).toEqual(['Home', 'Store', 'Store Home'])
  })
  it('lists the store work as numbered steps in the order it is done', () => {
    const store = visibleNav(() => true, false).find((e) => e.kind === 'group' && e.id === 'store')
    const labels = store && store.kind === 'group' ? store.items.map((i) => i.label) : []
    expect(labels.slice(0, 7)).toEqual(['Store Home', '1. Items & Stock', '2. Buy (Purchase Order)', '3. Receive Material', '4. Material Request',
      '5. Issue Material', '6. Return Material'])
  })
  it('keeps the store menu short: the steps and More, the rest on the More page but still found by name', () => {
    const store = visibleNav(() => true, false).find((e) => e.kind === 'group' && e.id === 'store')
    const items = store && store.kind === 'group' ? store.items : []
    expect(items.filter((i) => !i.hidden).map((i) => i.label)).toEqual(['Store Home', '1. Items & Stock', '2. Buy (Purchase Order)',
      '3. Receive Material', '4. Material Request', '5. Issue Material', '6. Return Material', 'More'])
    expect(items.filter((i) => i.hidden).map((i) => i.label)).toContain('Low Stock')
    expect(itemFor(items, '/store/low-stock')?.hidden).toBe(true)
    expect(itemFor(items, '/store/hub/outward/indent/7')?.label).toBe('4. Material Request')
    expect(trailFor('/store/more').map((t) => t.label)).toEqual(['Home', 'Store', 'More'])
  })
  it('gives everybody the Feed, which holds the celebrations, whatever they hold and wherever they land', () => {
    const has = (entries: ReturnType<typeof visibleNav>) => entries.some((e) => e.kind === 'link' && e.path === '/feed')
    expect(has(visibleNav(canWith(), true))).toBe(true)                    // staff with no rights at all
    expect(has(visibleNav(canWith('ho.view_all'), true, true))).toBe(true) // head office
    expect(has(visibleNav(() => true, false))).toBe(true)                  // the Master
  })
})

// ---- the phone layout: its tabs, its + sheet and the links notices carry must all lead to a screen that exists -------------
describe('the phone layout agrees with the menu, the routes and the page info', () => {
  const screens = [...SCREENS.map((s) => ({ path: s.path })), { path: '/more' }] // /more is the phone's own (app-mobile/entry.tsx)
  const routed = (path: string) => path === '/' || !!matchRoutes(screens, path.split(/[?#]/)[0])

  it('has a screen, a title and a line of page info for each tab, and titles exactly the tabs', () => {
    expect([...TABS].sort()).toEqual(Object.keys(TAB_TITLES).sort())
    for (const tab of TABS) expect([tab, routed(tab), !!infoFor(tab)]).toEqual([tab, true, true])
  })

  it('sends every + sheet tile, on a site or on none, to a screen that exists and says what it is for', () => {
    expect(TILES.length).toBeGreaterThan(0)
    for (const tile of TILES) {
      for (const site of [0, 7]) {
        const target = tile.to(site)
        expect([tile.label, target, routed(target), !!infoFor(target.split(/[?#]/)[0])]).toEqual([tile.label, target, true, true])
      }
    }
    expect(new Set(TILES.map((t) => t.label)).size).toBe(TILES.length)
  })

  it('opens the site the person is on, for each tile that is about one', () => {
    for (const tile of TILES) {
      const url = tile.to(7)
      if (url.includes('?')) expect([tile.label, /(^|[?&])(job|site|project)=7(&|$)/.test(url)]).toEqual([tile.label, true])
    }
  })

  it('has each link the server puts on a notice open a screen of the app', () => {
    // Every "/next/..." link the backend gives notify_employee, tell_approvers and push (with an id where it has one).
    const sent = [
      '/next/approvals', '/next/store/enquiries/12', '/next/store/purchase-orders', '/next/projects/documents', '/next/projects/quality?ncr=3',
      '/next/projects/safety', '/next/projects/drawings', '/next/projects/diary', '/next/projects/chart', '/next/subcontractors/work-orders',
      '/next/subcontractors/vendors', '/next/money/dashboard', '/next/people/attendance', '/next/people/employees',
    ]
    for (const link of sent) expect([link, routed(linkTarget(link))]).toEqual([link, true])
  })
})

describe('the MD keeps no attendance', () => {
  const mine = (noClock: boolean) => {
    const me = visibleNav(() => true, true, false, noClock).find((e) => e.kind === 'group' && e.id === 'me')
    return me && me.kind === 'group' ? me.items.map((i) => i.path) : []
  }
  it('leaves Timesheet and My Phone out of their menu', () => {
    expect(mine(true)).not.toContain('/me/timesheet')
    expect(mine(true)).not.toContain('/me/phone')
    expect(mine(true)).toContain('/me/payslips')
  })
  it('keeps them for everybody else', () => {
    expect(mine(false)).toEqual(expect.arrayContaining(['/me/timesheet', '/me/phone']))
  })
})
