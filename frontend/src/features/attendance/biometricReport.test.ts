import { describe, expect, it } from 'vitest'
import { inWhen, spoken, machineShown, namesDiffer, NO_FILTERS, numberShown, officeProblems, personShown, unmatchedFound, type BioFilters, type OfficeReport } from './biometricReport'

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

  it('lets a clock a few minutes out, and the newest punch from Saturday evening, pass', () => {
    expect(officeProblems(report({ clock_off_minutes: 6, newest_in_db: '2026-12-06 19:00:00' }), new Date('2026-12-07T10:30:00'))).toEqual([])
    expect(officeProblems(report({ newest_in_db: '2026-12-05 18:00:00' }), new Date('2026-12-07T08:00:00'))).toEqual([])
  })

  it('says what the program sees when it reads nothing', () => {
    const got = officeProblems(report({ source: 'AttendanceLogs', read: 0, account: 'NT AUTHORITY/SYSTEM', detail: 'rows since 2026-12-05: 0' }), NOW, '2026-12-07 17:49:23')
    expect(got).toHaveLength(1)
    expect(got[0].text).toMatch(/read no punches .*running as NT AUTHORITY\/SYSTEM.*rows since 2026-12-05: 0/)
  })

  it('says so when no punch has come by 11:00 on a working day, but not before, nor on a Sunday', () => {
    const office = report({ source: 'AttendanceLogs', newest_in_db: '2020-12-27 08:32:02', read: 0 })
    const tuesday = (hhmm: string) => new Date(`2026-12-08T${hhmm}:00`)
    const got = officeProblems(office, tuesday('14:51'), '2026-12-07 17:49:23')
    expect(got).toHaveLength(1)
    expect(got[0].text).toMatch(/No punch has come in today - the newest is from 07 Dec 2026 17:49.*eTimeTrackLite/)
    expect(officeProblems(office, tuesday('10:59'), '2026-12-07 17:49:23')).toEqual([])
    expect(officeProblems(office, tuesday('11:05'), '2026-12-08 09:02:00')).toEqual([])          // punches came today
    expect(officeProblems(office, new Date('2026-12-13T14:00:00'), '2026-12-12 18:00:00')).toEqual([])   // Sunday
    // Version 7 lists the databases it sees, and says when it moved to the live one.
    const seen = officeProblems({ ...office, found: 'YPPL_WEB01 as yerp_reader: etimetracklite1 newest 2020-01-31 00:00' }, tuesday('10:00'), '2026-12-07 17:49:23')
    expect(seen.map((p) => p.text).join(' ')).toMatch(/databases the sync can see on the office server.*etimetracklite1 newest 2020-01-31/)
    const locked = officeProblems({ ...office, found: 'YPPL_WEB01 as Windows: no attendance database it can read; other databases (no attendance tables, or no access): etimetracklite' }, tuesday('10:00'), '2026-12-07 17:49:23')
    expect(locked.map((p) => p.text).join(' ')).toMatch(/not allowed to read.*Run as administrator/)
    const moved = officeProblems({ ...office, found: 'SWITCHED to etimetracklite on . (newest punch 2026-12-08 09:12:00, was etimetracklite1) - ...' }, tuesday('10:00'), '2026-12-08 09:12:00')
    expect(moved[0].text).toMatch(/moved to it by itself: etimetracklite on \./)
    // Punches today, then an hour of the working day with none while eTimeTrackLite is closed: said, with what to do.
    const closed = report({ source: 'DeviceLogs', newest_in_db: '2026-12-08 19:16:26', software: 'none running' })
    expect(officeProblems(closed, tuesday('17:02'), '2026-12-08 15:45:26').map((p) => p.text).join(' ')).toMatch(/No punch has come in since 15:45 \(76 minutes\), and eTimeTrackLite is closed/)
    expect(officeProblems(closed, tuesday('16:30'), '2026-12-08 15:45:26').filter((p) => p.stalled)).toEqual([])       // 45 minutes: not yet
    expect(officeProblems({ ...closed, software: 'open: eTimeTrackLite' }, tuesday('17:02'), '2026-12-08 15:45:26').filter((p) => p.stalled)).toEqual([])
    expect(officeProblems(closed, tuesday('21:00'), '2026-12-08 15:45:26').filter((p) => p.stalled)).toEqual([])       // after hours
    // Version 10 reads the machines itself: with all of them answering, a closed eTimeTrackLite is not raised; one that
    // does not answer is named.
    const selfRead = { ...closed, machines: 'Office (82) 192.168.0.201: read 1520, newest 08 Dec 15:45', machines_reached: 1 }
    expect(officeProblems(selfRead, tuesday('17:02'), '2026-12-08 15:45:26').filter((p) => p.stalled)).toEqual([])
    const oneDown = officeProblems({ ...selfRead, machines: selfRead.machines + ' | Site gate (91) 10.0.0.9: could not read - no answer on port 4370' }, tuesday('17:02'), '2026-12-08 15:45:26')
    expect(oneDown.some((p) => p.stalled)).toBe(true)
    expect(oneDown.map((p) => p.text).join(' ')).toMatch(/could not read this machine directly: Site gate \(91\) 10\.0\.0\.9: could not read - no answer/)
    // Version 8 says when a password like sa's is still kept on the server, and nothing when the sync has its own access.
    expect(officeProblems({ ...report(), login: 'sa - its password is still kept in config.ini (could not give the sync its own access)' }, NOW)[0].text).toMatch(/signs in with sa, and that password is kept/)
    expect(officeProblems({ ...report(), login: 'yerp_reader (read-only) - the sa password was taken out of config.ini' }, NOW)).toEqual([])
    // Version 6 says what of the attendance software is running on the server.
    expect(officeProblems({ ...office, software: 'none running' }, tuesday('14:51'), '2026-12-07 17:49:23')[0].text).toMatch(/Nothing of the attendance software \(eTimeTrackLite\) is open/)
    expect(officeProblems({ ...office, software: 'open: eTimeTrackLite; iClock service STOPPED' }, tuesday('14:51'), '2026-12-07 17:49:23')[0].text).toMatch(/On the server now: open: eTimeTrackLite; iClock service STOPPED\./)
  })

  it('does not call the office stale when punches arrived today from AttendanceLogs', () => {
    // The office: raw DeviceLogs stop in 2020, the program reads AttendanceLogs, and punches came in today.
    const office = report({ source: 'AttendanceLogs', newest_in_db: '2020-12-27 08:32:02', read: 0 })
    expect(officeProblems(office, NOW, '2026-12-07 17:49:23')).toEqual([])
    expect(officeProblems(office, NOW)[0].text).toMatch(/no punch since/)
  })
})

describe('A punch counted for somebody the machine names differently', () => {
  it('is flagged when the names share no word, not for the same person written another way', () => {
    expect(namesDiffer('MANASA BONGURU', 'Hr Infra')).toBe(true)
    expect(namesDiffer('MANASA  BONGURU', 'Manasa Bonguru')).toBe(false)
    expect(namesDiffer('G. Prasanth', 'Prasanth Kumar Guddati')).toBe(false)
    expect(namesDiffer('', 'Hr Infra')).toBe(false)
  })
})

describe('unmatchedFound', () => {
  const u = { biometric_id: '100239', name: 'sathish' }
  it('finds a name spelt with or without the h', () => {
    expect(unmatchedFound(u, 'Satish')).toBe(true)
    expect(unmatchedFound(u, 'SATHI')).toBe(true)
    expect(unmatchedFound(u, 'manasa')).toBe(false)
  })
  it('finds a number with or without leading zeros', () => {
    expect(unmatchedFound(u, '100239')).toBe(true)
    expect(unmatchedFound(u, '0100239')).toBe(true)
    expect(unmatchedFound(u, '800043')).toBe(false)
  })
  it('shows everything when the search is empty', () => {
    expect(unmatchedFound(u, '  ')).toBe(true)
  })
})

describe('Biometric tab filters', () => {
  const today = '2026-12-08'
  const machines = [{ device_code: '82', job_id: 5 }, { device_code: '91', job_id: null }]
  const f = (over: Partial<BioFilters>): BioFilters => ({ ...NO_FILTERS, ...over })

  it('reads the last punch against today, yesterday, the week and older', () => {
    expect(inWhen('2026-12-08 09:00:00', 'today', today)).toBe(true)
    expect(inWhen('2026-12-07 17:00:00', 'yesterday', today)).toBe(true)
    expect(inWhen('2026-12-02 08:00:00', 'week', today)).toBe(true)
    expect(inWhen('2026-12-01 08:00:00', 'week', today)).toBe(false)
    expect(inWhen('2026-12-01 08:00:00', 'older', today)).toBe(true)
    expect(inWhen(null, 'older', today)).toBe(true)
    expect(inWhen(null, 'today', today)).toBe(false)
  })

  it('finds numbers for nobody by machine, site, name and suggestion', () => {
    const u = { biometric_id: '4400', name: 'RAJU', last: '2026-12-08 08:00:00', devices: ['82'], suggestion: null }
    expect(numberShown(u, f({ machine: '82' }), today, machines)).toBe(true)
    expect(numberShown(u, f({ machine: '91' }), today, machines)).toBe(false)
    expect(numberShown(u, f({ site: '5' }), today, machines)).toBe(true)
    expect(numberShown(u, f({ site: 'office' }), today, machines)).toBe(false)
    expect(numberShown(u, f({ numbers: 'unnamed' }), today, machines)).toBe(false)
    expect(numberShown(u, f({ numbers: 'suggested' }), today, machines)).toBe(false)
    expect(numberShown(u, f({ text: 'raj', when: 'today' }), today, machines)).toBe(true)
  })

  it('finds people by their last punch, number and name on the machine', () => {
    const p = { name: 'Manasa Bonguru', employee_code: '100482', biometric_id: '', last_punch: { at: '2026-12-08 09:08:00', name: 'HR INFRA', device: '91' } }
    expect(personShown(p, f({ site: 'office' }), today, machines)).toBe(true)
    expect(personShown(p, f({ machine: '82' }), today, machines)).toBe(false)
    expect(personShown(p, f({ people: 'differs' }), today, machines)).toBe(true)
    expect(personShown(p, f({ people: 'nonumber' }), today, machines)).toBe(true)
    expect(personShown(p, f({ people: 'none' }), today, machines)).toBe(false)
    expect(personShown({ ...p, last_punch: null }, f({ people: 'none', when: 'older' }), today, machines)).toBe(true)
    expect(personShown(p, f({ text: '100482' }), today, machines)).toBe(true)
  })

  it('shows machines at the chosen site and the one chosen', () => {
    const d = { device_code: '82', job_id: 5, last_punch_at: '2026-12-08 08:00:00' }
    expect(machineShown(d, f({ site: '5' }), today, machines)).toBe(true)
    expect(machineShown(d, f({ site: 'office' }), today, machines)).toBe(false)
    expect(machineShown(d, f({ machine: '91' }), today, machines)).toBe(false)
    expect(machineShown(d, f({ when: 'older' }), today, machines)).toBe(false)
  })
})

describe('spoken punch times', () => {
  it('says today, yesterday, or the date', () => {
    expect(spoken('2026-12-08 09:08:00', '2026-12-08')).toBe('Today 09:08')
    expect(spoken('2026-12-07 17:43:10', '2026-12-08')).toBe('Yesterday 17:43')
    expect(spoken('2026-12-05 17:43:10', '2026-12-08')).toBe('5 Dec 17:43')
    expect(spoken('2025-12-05 17:43:10', '2026-12-08')).toBe('5 Dec 2025 17:43')
    expect(spoken('', '2026-12-08')).toBe('')
  })
})
