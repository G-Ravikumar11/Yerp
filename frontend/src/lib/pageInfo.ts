/**
 * What each screen is for, in a few lines: shown from the (i) button in the top bar. Keyed by the screen's address;
 * a screen with an id in it ("/projects/:id") is a detail page of the list it sits under.
 */
export const PAGE_INFO: Record<string, string> = {
  '/': 'Your front page. The money, progress and attention items across every project, and a link into each portal. For staff it is Overview: your own work, leave and what is waiting on you.',
  '/feed': 'What HR has announced - sites, holidays, anything important - with any birthdays and special days today. Everybody reads it; HR and the Master post. It opens first each time you sign in.',
  '/celebrations': 'Birthdays, festivals and special days across the company. React with an emoji or write a message; HR can add a special day, and everybody is notified on the day.',
  '/calendar': 'India\'s public holidays and the days off this business has added. The Master can mark one day or a run of days; every employee has them off for leave, attendance and payslips.',
  '/ho': 'Head Office\'s front page: every site\'s vendors, work orders, BOQs and bills in one place, and what is waiting on whom.',
  '/more': 'The phone menu: every screen you may open, a search across them by name, and your own work.',
  '/approvals': 'Everything waiting for your decision - bills, work orders, leave and the like. Open one, look at it, and approve or send it back with a reason.',

  '/me/timesheet': 'Record the hours you worked on each project and day, and send the week for approval.',
  '/me/costs': 'Claim what you spent on site - fuel, materials, travel - with the bill attached, and follow it to payment.',
  '/me/claims': 'Money you spent yourself for the company, claimed back with a photo of the bill. Once accounts approve it, it is paid to you or set against an advance you hold.',
  '/money/bank-payments': 'Pay many bills at once with a file in your bank upload layout (HDFC, ICICI, SBI, Axis or plain), then mark it paid to enter every payment in the bank book. Post-dated cheques given and held, and cheque books leaf by leaf.',
  '/me/site-cash': 'The cash box you hold for the site: enter each payment as you make it with a photo of the bill, see what should be in hand, and print the cash book.',
  '/me/orders': 'The work orders and purchase orders you raised or are responsible for, and where each one stands.',
  '/me/leave': 'Your leave balance, your requests and their status. Apply for leave here; holidays and days off are not counted against you.',
  '/me/payslips': 'Your payslips month by month, with earnings, deductions and the working days they were based on.',
  '/me/documents': 'Your own documents - letters, certificates and anything HR has asked you for - kept in one place.',
  '/me/goals': 'The goals set for you and how far along each is. Update your progress as you go.',
  '/me/onboarding': 'The steps to finish when you join: forms, documents and introductions. Each step ticks off as it is done.',
  '/me/team': 'Who you work with and who you report to, with their roles.',
  '/me/phone': 'The one phone the Master has approved for your clock-in, and how to ask for another. Every clock-in needs the phone’s own unlock.',
  '/me/profile': 'Your own details - contact, address, bank and emergency contact. Keep them current; payroll uses them.',

  '/projects': 'Every project with its client, status and money in and out. Open one for its orders, bills, diary and progress.',
  '/projects/:id': 'One project: its client, budget, orders, bills, team and what has been done to date.',
  '/projects/programme': 'The programme: activities, sub-items and their dates as a grid and a chart. Draw it from the BOQ, record progress by quantity, save a baseline and export it to Excel or PDF.',
  '/projects/programme/:job/activity/:id': 'One activity of the programme: its dates, quantities done, and the tasks and diary entries against it.',
  '/projects/drawings': 'The drawings register. Every revision is kept, and the latest is always the one to build to.',
  '/projects/documents': 'Transmittals, RFIs and submittals: what went to whom, what came back, and what is overdue.',
  '/projects/quality': 'Quality control: inspection checklists, cube tests and non-conformance reports (NCRs) with who must fix what and by when.',
  '/projects/safety': 'Workers and Safety. Workers: every worker screened before they start. Safety: incidents, toolbox talks, permits to work, safe days and the equipment checklists.',
  '/projects/diary': 'The site diary: one entry a day with weather, labour, plant, work done, hold-ups and visitors. A signed-off day is changed only with a reason, and the change is kept.',
  '/projects/chart': 'The project chart: every activity as a bar against time, to see what is running, late or next.',
  '/projects/equipment': 'Equipment & Plant: machines and vehicles, where each one is, service due dates, fuel and rentals.',
  '/projects/bbs': 'Every bar mark of a project: what it takes to cut, what the steel weighs, and who approved it.',
  '/projects/budgeting': "Our own cost for each line of the client's BOQ - material, labour and the rest - against what the BOQ pays, and the profit that leaves.",
  '/projects/profit': 'What each project has earned against what it has cost, so you can see where money is made or lost.',
  '/projects/costs': 'The cost of each project by head - materials, labour, subcontract and plant. Open one for the lines behind it.',
  '/projects/costs/:id': 'The costs of one project, line by line, by head and by month.',
  '/projects/boq': 'The Bill of Quantities. Each BOQ has revisions (tender, award, variations), so what it said when an order was placed is never overwritten.',
  '/projects/boq/:id': 'One BOQ: its sections and items with quantities and rates, its revisions, and variations to raise.',

  '/clients/pipeline': 'Tenders and leads as they move from enquiry to won or lost, so nothing sits forgotten.',
  '/clients/estimates': 'Tender estimates: price a job line by line, compare versions and turn a won tender into a project.',
  '/clients/estimates/:id': 'One estimate: its lines, rates and totals, and the versions behind it.',
  '/clients/measurement': 'Measure the work done for the client and raise running-account (RA) bills against the BOQ.',
  '/clients/work-orders': 'The work orders the client has placed with you, with what is billed against each.',
  '/clients/work-orders/:id/budget-report': 'What one client work order allows against what it is costing, and where the budget is going.',
  '/clients/customers': 'Your customers with their GST details, projects and what they owe.',
  '/clients/contacts': 'The people at your clients and prospects - who to call, and for what.',

  '/subcontractors/vendors': 'Sub Contract Registration: the subcontractors you work with, their papers, rates and trades.',
  '/subcontractors/work-orders': 'Work orders placed with subcontractors: the scope, rate and value of each, and where it stands in approval and progress.',
  '/subcontractors/work-orders/:id': 'One subcontract work order: its items, approvals, measurements and bills.',
  '/subcontractors/measurement-book': 'The subcontractors\' measurement book: record work done against each work order, to be checked and billed.',
  '/subcontractors/ra-bills': 'Running-account bills from subcontractors: certify what is measured, apply deductions and retention, and send for payment.',
  '/subcontractors/ra-bills/:id': 'One RA bill: the measured work, deductions, retention and what is payable.',
  '/subcontractors/registers': 'Recoveries and kinds of work: the material issued to contractors and taken back off their bills, and the kinds of work that orders are raised for.',
  '/subcontractors/compliance': 'Each subcontractor\'s statutory papers - registrations, insurance, licences - with expiry dates so nothing lapses unnoticed.',

  '/store/items': "The store's one list: every material with what it opened with, received, issued and has now. Add new items here or from Excel; receipts, requests and issues are made from it. The Master can delete items.",
  '/store/suppliers': 'Everybody material is bought from: add a new supplier with their GSTIN, phone and bank details, or change one. The same list accounts uses.',
  '/store/rate-contracts': 'Rates agreed with a supplier for chosen items, usually for a year. Orders to that supplier pick them up, and you are told before a contract ends.',
  '/store/enquiries': 'Send an enquiry to several suppliers and compare their quotes side by side before ordering.',
  '/store/enquiries/:id': 'One enquiry: the items asked for, the suppliers asked and their quotes side by side, and the award that makes the purchase orders.',
  '/store/purchase-orders': 'Purchase orders to suppliers: what was ordered, at what rate, what has arrived and what is billed.',
  '/store/eway': 'E-way bills for goods moving between places, with their validity so a load is never on the road without one.',
  '/store': "Everything in the store from one place: receive and issue material, what is in stock and running low, then purchase and the rest of the store below.",
  '/store/more': 'The rest of the store, used less often: low stock, suppliers and their quotes, moving and counting stock, gate passes, tools, reports and settings.',
  '/store/issue/*': 'A material issue: make a new one, open one to submit, approve and post it, or edit a draft.',
  '/store/issue': 'Material issued to site and projects, line by line, with who issued it. New Issue opens the issue form.',
  '/store/receive/*': 'A goods receipt: make a new one, open one to check quality, submit, approve and post it, or edit a draft.',
  '/store/receive': 'Material received from vendors, line by line, with the receipt and who took it in. New Receive opens the goods receipt.',
  '/store/low-stock': 'Materials at or below their minimum or reorder level, worst first, with how much each is short.',
  '/store/hub': 'The full store: stock held at each store and everything that moves it - transfers, counts, quality, returns and reports. Open a part below.',
  '/store/hub/masters/*': 'Stores, their bins and who works in each, and the store controls.',
  '/store/hub/enquiry/*': 'What each store holds, and the movements behind every balance.',
  '/store/hub/inward/*': 'Goods received against purchase orders, quality checks and returns to suppliers.',
  '/store/hub/outward/*': 'Issues to site and to subcontractors, returnable tools and write-offs.',
  '/store/hub/control/*': 'Transfers between stores, stock counts, adjustments and scrap.',
  '/store/hub/reports/*': 'Stock, consumption and material cost reports.',
  '/store/invoice-tracker': 'Purchases by trade and supplier invoice, with each bill checked against what was received, plus a ready-mix register by lorry and block.',

  '/money/dashboard': "The accounts at a glance: total receivables, payables, expenses, cash position and overdue amount, insights drawn from the books, and the cash flow and revenue against expense trends.",
  '/money/ledgers': 'Payments and ledgers: what has been paid to or received from each party, and the running balance.',
  '/money/approvals': 'Payments waiting for a decision: accounts ask, the accounts head checks, and the MD releases those over the limit. Once approved, accounts pay them here.',
  '/money/owed': 'What you have to pay, what you have to receive and the retention held, with ageing and a project filter. Accounts pay the approved bills here; with payment approval on, the accounts head checks first and the MD releases the large ones.',
  '/money/loans': 'Loans and their EMIs: what was borrowed, what is left, the next instalment. An EMI is paid like a bill; the books put the principal on the loan and the interest on expenses.',
  '/money/recurring': 'Rent, internet, hire and insurance, set once: on its day each month a payment request is raised for approval and paid from Payment Approvals. Pause, change or end one here.',
  '/money/expenses': 'Every day’s spend - diesel, transport, sundries, rentals - entered by the site from its cash box or by accounts, by category, project and status. The Site cash boxes tab is each site’s box.',
  '/money/advances': 'Every advance paid ahead of a bill, site by site: mobilisation advances to contractors, money paid on account to suppliers and contractors, and staff advances and the cash staff hold for the site.',
  '/money/adjustments': 'Journal vouchers - adjustments between ledgers, a project on each line, counted once the Master approves them - and debit notes that take back part of a supplier bill, from a store purchase return or by hand. Both go to Tally.',
  '/money/cash-flow': 'Money in and money out each month across every bank account and cash box, the balance left, and what is still outstanding by age.',
  '/money/supplier-bills': 'Bills from suppliers: enter, check against the order and receipt, approve and pay.',
  '/money/gst': 'GST on sales and purchases for the period, and what is payable or claimable.',
  '/money/assets': 'Fixed assets with cost, depreciation and book value.',
  '/money/registers': 'TDS by quarter and bank guarantees: the registers you must keep, with amounts and due dates.',
  '/money/books': 'Check the books before Tally: the trial balance (each ledger with its opening, debits, credits and closing) and the day book (every voucher of a day), with what is not a voucher yet. Both to Excel.',
  '/money/tally': 'The period for the books in Tally Prime: an XML of ledgers and projects (cost centres) to import first, then one of vouchers - receipts, payments, expenses, transfers, client and contractor RA bills and supplier bills.',
  '/money/site-cash': 'The cash box of each site: what it should hold, what the site spent and is waiting to be checked, accepting or rejecting it against the bill, and topping the float back up.',

  '/people/employees': 'Everyone who works for you: details, role, sites, pay and, under Access, what each person may see and do.',
  '/people/employees/:id': 'One employee: their details, documents, pay, leave and - under Access - their portals and permissions.',
  '/people/org-chart': 'Who reports to whom, what each person does, who approves each kind of paper and in what order, and the people on each site. Open a person to change their manager, designation, access or sites.',
  '/people/departments': 'Departments are set per site. Choose a site, press Edit to add or remove its departments, and open one to see its people as a chart by level.',
  '/people/attendance': 'Who is in, absent, late or on leave today, with history and overtime. Holidays are not counted as absent.',
  '/people/leave': 'Leave requests waiting for you, and the leave taken across the business. Approve or decline with a reason.',
  '/people/payroll': 'Run the month\'s payroll: working days, earnings and deductions for each person, then payslips. The pay period can be the calendar month or a cycle such as the 26th to the 25th. Once a month is approved, Send on a row emails one person their own payslip.',

  '/offer-letters': 'Offer, joining, internship, experience and other letters on the company\'s letterhead. Type the name, check the wording, make the PDF and email it from the company\'s mail.',
  '/website': 'The company website: its words, pictures, projects and openings, drafted and published.',
  '/settings': 'The business\'s own settings: company details, numbering, approval rules, notifications and the Master\'s controls.',
}

/** The words for one address: the exact screen, or the detail page of a list ("/projects/12" -> "/projects/:id"). */
export function infoFor(pathname: string): string {
  const clean = pathname.replace(/\/+$/, '') || '/'
  if (PAGE_INFO[clean]) return PAGE_INFO[clean]!
  // A screen with sub-pages of its own, registered as "/store/hub/inward/*": every address beneath it reads as it does.
  const wide = Object.keys(PAGE_INFO).find((k) => k.endsWith('/*') && (clean + '/').startsWith(k.slice(0, -1)))
  if (wide) return PAGE_INFO[wide]!
  const parts = clean.split('/')
  let best = ''
  let bestLiterals = -1
  for (const pattern of Object.keys(PAGE_INFO)) {
    const p = pattern.split('/')
    if (p.length !== parts.length || !pattern.includes(':')) continue
    if (!p.every((seg, i) => seg.startsWith(':') || seg === parts[i])) continue
    const literals = p.filter((s) => !s.startsWith(':')).length
    if (literals > bestLiterals) { best = pattern; bestLiterals = literals }
  }
  return best ? PAGE_INFO[best]! : ''
}
