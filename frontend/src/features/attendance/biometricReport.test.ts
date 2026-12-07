import { describe, expect, it } from 'vitest'
import { officeProblems, type OfficeReport } from './biometricReport'

const report = (over: Partial<OfficeReport> = {}): OfficeReport => ({
  at: '2026-12-07 17:30:00', error: '', source: 'DeviceLogs', newest_in_db: '2026-12-07 17:20:00', read: 4, ahead: 0, refused: 0, clock_off_minutes: 0, ...over,
})
const NOW = new Date('2026-12-07T17:31:00')

describe("What the office biometric program reports, in words", () => {
  it('says nothing when all is well, or when an older program sent no report', () => {
    expect(officeProblems(report(), NOW)).toEqual([])
    expect(officeProblems(null, NOW)).toEqual([])
  })

  it('names each thing wrong at the office', () => {
    const got = officeProblems(report({ error: "Login failed for user 'NT AUTHORITY\\SYSTEM'.", newest_in_db: '2026-10-02 18:01:00', clock_off_minutes: -1080, ahead: 2, refused: 3 }), NOW)
    expect(got[0]).toMatchObject({ tone: 'danger' })
    expect(got[0].text).toMatch(/could not read the attendance database: Login failed/)
    expect(got[1].text).toMatch(/eTimeTrackLite\) has saved no punch since .* not downloading/)
    expect(got[2].text).toMatch(/clock is 18 hours behind/)
    expect(got[3].text).toMatch(/2 punches are dated after the office computer's clock/)
    expect(got[4].text).toMatch(/3 punches were refused/)
  })

  it('lets a clock a few minutes out, and the newest punch from yesterday evening, pass', () => {
    expect(officeProblems(report({ clock_off_minutes: 6, newest_in_db: '2026-12-06 19:00:00' }), NOW)).toEqual([])
  })
})
