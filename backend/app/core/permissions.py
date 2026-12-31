"""Levels, roles and what each role may do in the portal."""



# TEAM - more than one person per business
# owner  - everything, and the only role that can manage the team
# admin  - everything else, including billing and the wallet
# viewer - read-only
TEAM_ROLES = ("owner", "admin", "viewer")

# `level` is the seniority band; `role` is the person's place in the reporting
# line. They are deliberately separate: a senior engineer (L4) and a team lead
# can be the same band but different roles.
# L1 is the top of the ladder, as in the company's own org notes, so a HIGHER rank is a MORE senior level.
EMPLOYEE_LEVELS = [
    {"code": "L1", "label": "L1 - MD", "rank": 20},
    {"code": "L2", "label": "L2 - HOD", "rank": 19},
    {"code": "L3", "label": "L3 - Coordinator / HO", "rank": 18},
    {"code": "L4", "label": "L4 - HR", "rank": 17},
    {"code": "L5", "label": "L5 - Construction Manager", "rank": 16},
    {"code": "L6", "label": "L6 - Project Manager", "rank": 15},
    {"code": "L7", "label": "L7 - Deputy Manager Q.S.", "rank": 14},
    {"code": "L8", "label": "L8 - Site Director / Sr. Engineer", "rank": 13},
    {"code": "L9", "label": "L9 - Site Engineer", "rank": 12},
    {"code": "L10", "label": "L10 - Accounts & Store", "rank": 11},
    {"code": "L11", "label": "L11 - Civil Supervisor", "rank": 10},
    {"code": "L12", "label": "L12 - Surveyor", "rank": 9},
    {"code": "L13", "label": "L13 - Jr. QS", "rank": 8},
    {"code": "L14", "label": "L14 - Engineer / Assistant", "rank": 7},
    {"code": "L15", "label": "L15 - Junior Engineer", "rank": 6},
    {"code": "L16", "label": "L16 - GET", "rank": 5},
    {"code": "L17", "label": "L17 - Steel Foreman", "rank": 4},
    {"code": "L18", "label": "L18 - P&M Technician", "rank": 3},
    {"code": "L19", "label": "L19 - Jr. Safety Officer", "rank": 2},
    {"code": "L20", "label": "L20 - Store Keeper", "rank": 1},
]
LEVEL_CODES = {lvl["code"] for lvl in EMPLOYEE_LEVELS}
LEVEL_RANK = {lvl["code"]: lvl["rank"] for lvl in EMPLOYEE_LEVELS}

# The designations. `level` is where the role sits; `reports_to` is the role it normally reports to (the
# default reporting line, which HR still sets person by person); `access` is the access level (a
# PERMISSION_ROLES code) the Master would normally give it. Nothing here grants access by itself: the
# Master sets each person's access, as before.
EMPLOYEE_ROLES = [
    {"code": "md", "label": "MD", "level": "L1", "department": "Management",
     "reports_to": None, "access": "md"},
    {"code": "hod", "label": "HOD", "level": "L2", "department": "Management",
     "reports_to": "md", "access": "head_projects"},
    {"code": "coordinator", "label": "Coordinator", "level": "L3", "department": "Head office",
     "reports_to": "md", "access": "ho_coordinator"},
    {"code": "ho_planning_head", "label": "HO Planning Head", "level": "L3", "department": "Head office",
     "reports_to": "md", "access": "ho_coordinator"},
    {"code": "ho_qs", "label": "HO QS", "level": "L3", "department": "Head office",
     "reports_to": "md", "access": "ho_qs"},
    {"code": "store_coordinator", "label": "Coordinator Store / Sr. Store", "level": "L3",
     "department": "Store", "reports_to": "hod", "access": "store_incharge"},
    {"code": "hr", "label": "HR", "level": "L4", "department": "HR",
     "reports_to": "hod", "access": "hr"},
    {"code": "project_manager", "label": "Project Manager", "level": "L6", "department": "Projects",
     "reports_to": "ho_planning_head", "access": "project_manager"},
    {"code": "safety_head", "label": "Safety Head", "level": "L6", "department": "Site",
     "reports_to": "ho_planning_head", "access": "construction"},
    {"code": "tpt", "label": "TPT (Transport)", "level": "L6", "department": "Transport",
     "reports_to": "hod", "access": "staff"},
    {"code": "site_director", "label": "Site Director", "level": "L8", "department": "Site",
     "reports_to": "project_manager", "access": "construction"},
    {"code": "sr_engineer", "label": "Sr. Engineer", "level": "L8", "department": "Site",
     "reports_to": "project_manager", "access": "construction"},
    {"code": "site_engineer", "label": "Site Engineer", "level": "L9", "department": "Site",
     "reports_to": "site_director", "access": "construction"},
    {"code": "safety_engineer", "label": "Safety Engineer", "level": "L9", "department": "Site",
     "reports_to": "safety_head", "access": "safety_engineer"},
    {"code": "quality_engineer", "label": "Quality Engineer", "level": "L9", "department": "Site",
     "reports_to": "project_manager", "access": "quality_engineer"},
    {"code": "planning_engineer", "label": "Planning Engineer", "level": "L9", "department": "Projects",
     "reports_to": "project_manager", "access": "planning_engineer"},
    {"code": "pm_engineer", "label": "P&M Engineer", "level": "L9", "department": "Site",
     "reports_to": "project_manager", "access": "pm_engineer"},
    {"code": "store_executive", "label": "Store Executive", "level": "L9", "department": "Store",
     "reports_to": "project_manager", "access": "stores"},
    {"code": "engineer", "label": "Engineer", "level": "L14", "department": "Site",
     "reports_to": "site_engineer", "access": "staff"},
    {"code": "store_assistant", "label": "Store Assistant", "level": "L14", "department": "Store",
     "reports_to": "store_executive", "access": "stores"},
    {"code": "construction_manager", "label": "Construction Manager", "level": "L5", "department": "Site",
     "reports_to": "ho_planning_head", "access": "construction"},
    {"code": "deputy_manager_qs", "label": "Deputy Manager Q.S.", "level": "L7", "department": "Projects",
     "reports_to": "project_manager", "access": "planning_billing"},
    {"code": "surveyor", "label": "Surveyor", "level": "L12", "department": "Site",
     "reports_to": "sr_engineer", "access": "staff"},
    {"code": "civil_supervisor", "label": "Civil Supervisor", "level": "L11", "department": "Site",
     "reports_to": "sr_engineer", "access": "staff"},
    {"code": "accounts_store", "label": "Accounts & Store", "level": "L10", "department": "Store",
     "reports_to": "project_manager", "access": "stores"},
    {"code": "jr_qs", "label": "Jr. QS", "level": "L13", "department": "Projects",
     "reports_to": "deputy_manager_qs", "access": "planning_billing"},
    {"code": "store_keeper", "label": "Store Keeper", "level": "L20", "department": "Store",
     "reports_to": "store_executive", "access": "stores"},
    {"code": "steel_foreman", "label": "Steel Foreman", "level": "L17", "department": "Site",
     "reports_to": "site_engineer", "access": "staff"},
    {"code": "jr_safety_officer", "label": "Jr. Safety Officer", "level": "L19", "department": "Site",
     "reports_to": "safety_head", "access": "staff"},
    {"code": "get", "label": "GET", "level": "L16", "department": "Site",
     "reports_to": "site_engineer", "access": "staff"},
    {"code": "junior_engineer", "label": "Junior Engineer", "level": "L15", "department": "Site",
     "reports_to": "sr_engineer", "access": "staff"},
    {"code": "pm_technician", "label": "P&M Technician", "level": "L18", "department": "Site",
     "reports_to": "site_engineer", "access": "staff"},
]
ROLE_LEVEL = {r["code"]: r["level"] for r in EMPLOYEE_ROLES}
# Roles that can be held but never handed out: they are not in the role picker and no create, update or
# hire can give one to anybody. Whoever already holds one keeps it.
FIXED_ROLES = frozenset({"hod", "md", "coordinator", "ho_planning_head", "ho_qs", "store_coordinator", "hr"})
ASSIGNABLE_ROLES = [r for r in EMPLOYEE_ROLES if r["code"] not in FIXED_ROLES]
ROLE_CODES = {r["code"] for r in EMPLOYEE_ROLES}
# Who never clocks in: no clock on their pages, the portal and HR turn a clock-in for them away, and the nightly check
# never marks them absent. Their role or their access level, either one.
NO_CLOCK_ROLES = frozenset({"md"})


def clocks_in(emp):
    """False for somebody whose role or access level keeps no attendance (the MD)."""
    return not (emp is not None and ((getattr(emp, "role", "") or "") in NO_CLOCK_ROLES
                                     or (getattr(emp, "permission_role", "") or "") in NO_CLOCK_ROLES))


# HR decides this per employee. It is kept apart from `role` (the reporting
# line) and `level` (seniority) on purpose: on a contracting business the
# person who signs off costs, the person who runs the crew and the person who
# is most senior are frequently three different people.
PORTAL_PERMISSIONS = [
    {"key": "self.service", "group": "Everyone",
     "label": "My timesheet, payslips and leave"},
    # WHICH PORTALS A PERSON SEES. One right for each part of the menu that is not everybody's: with it the
    # group is in the person's sidebar, without it the group is not. What they may do inside is decided by
    # the rights below, as before. Calendar, Approvals and My work are everybody's; People and Settings are
    # the Master's; the HO portal has its own right (ho.view_all).
    {"key": "projects.view", "group": "Portals", "label": "Projects portal"},
    {"key": "clients.view", "group": "Portals", "label": "Clients portal"},
    {"key": "subcontractors.view", "group": "Portals", "label": "Subcontractors portal"},
    {"key": "store.view", "group": "Portals", "label": "Store portal"},
    {"key": "money.view", "group": "Portals", "label": "Money portal"},
    {"key": "bills.submit", "group": "Costs",
     "label": "Raise bills & expenses"},
    {"key": "bills.approve", "group": "Costs",
     "label": "Approve team bills"},
    {"key": "bills.view_all", "group": "Costs",
     "label": "View all bills"},
    {"key": "bills.pay", "group": "Costs",
     "label": "Pay approved bills"},
    {"key": "payments.approve", "group": "Costs",
     "label": "Check payments before they are made (accounts head)"},
    {"key": "payments.approve_high", "group": "Costs",
     "label": "Release payments over the MD's limit"},
    {"key": "invoices.manage", "group": "Sales",
     "label": "Invoices & quotes"},
    {"key": "reports.view", "group": "Sales",
     "label": "View reports"},
    {"key": "attendance.view_team", "group": "People",
     "label": "Team attendance"},
    {"key": "leave.approve", "group": "People",
     "label": "Approve leave"},
    # Employee records and payslips are changed by HR and the Master and nobody else, however the boxes were
    # ticked (see HR_ONLY): the way to give somebody them is to make that person HR.
    {"key": "people.manage", "group": "People", "only_role": "hr",
     "label": "Manage employees & access"},
    {"key": "payroll.manage", "group": "People", "only_role": "hr",
     "label": "Payroll & payslips"},
    {"key": "recruitment.manage", "group": "People",
     "label": "Recruitment"},
    # Every People screen to look at - employees, departments, attendance, leave, payroll, recruitment - and nothing
    # in it to change: the MD's. Seeing a record is not keeping it, so this one is not HR's alone.
    {"key": "people.view", "group": "People",
     "label": "See the People portal (read only)"},
    # OFFER LETTERS: offer, joining, internship and the other HR letters. Opening the screen and its letters is one
    # right, making, changing, signing and emailing them another. HR holds both; the Master can give either to anybody.
    {"key": "letters.view", "group": "Offer Letters",
     "label": "Offer Letters portal"},
    {"key": "letters.manage", "group": "Offer Letters",
     "label": "Make, sign and email offer letters"},
    {"key": "items.manage", "group": "Contracts",
     "label": "Item master"},
    {"key": "siteprices.view", "group": "Contracts",
     "label": "View site item prices"},
    {"key": "siteprices.edit", "group": "Contracts",
     "label": "Edit site item prices"},
    {"key": "siteprices.finalize", "group": "Contracts",
     "label": "Finalise and reopen site item prices"},
    {"key": "workorders.manage", "group": "Contracts",
     "label": "Work orders & budgets"},
    {"key": "customers.manage", "group": "Contracts",
     "label": "Customers"},
    {"key": "subcontracts.approve", "group": "Contracts",
     "label": "Approve subcontract orders"},
    # Deliberately not part of any preset below except the owner's. Whoever
    # holds it signs off work that somebody else priced, and a right that
    # arrives with a job title is one nobody remembers deciding to give.
    {"key": "workorders.approve", "group": "Contracts",
     "label": "Final work order approval (MD)"},
    # The budget is what a work order is held against, so the people who price work orders do not also move it: a
    # budget raised by the person about to send an order at that rate is no check at all.
    {"key": "budget.edit", "group": "Contracts",
     "label": "Edit project budgets"},
    # What each line costs us and what it makes: the margins. Kept from everybody who merely reads reports.
    {"key": "budget.view", "group": "Contracts",
     "label": "See project budgets and margins"},
    # THE SUBCONTRACTORS PORTAL, job by job. Each was carried by a broader right that also did something else.
    {"key": "contractors.register", "group": "Subcontractors",
     "label": "Register subcontractors"},
    {"key": "contractors.edit", "group": "Subcontractors",
     "label": "Edit contractor details (bank, GST, contacts)"},
    {"key": "contractors.portal", "group": "Subcontractors",
     "label": "Give contractors portal access"},
    {"key": "worktypes.approve", "group": "Subcontractors",
     "label": "Approve new work types"},
    {"key": "compliance.manage", "group": "Subcontractors",
     "label": "Contractor compliance documents and ratings"},
    {"key": "backcharges.manage", "group": "Subcontractors",
     "label": "Back charges and recoveries"},
    {"key": "retention.prepare", "group": "Subcontractors",
     "label": "Prepare and cancel retention releases"},
    {"key": "retention.certify", "group": "Subcontractors",
     "label": "Certify a contractor's retention release"},
    {"key": "mb.record", "group": "Subcontractors",
     "label": "Enter measurements in the measurement book"},
    {"key": "mb.delete", "group": "Subcontractors",
     "label": "Delete measurement book entries"},
    # Seeing the orders of one's own sites, not only those one raised, sent or signs: what a site's QS measures and
    # bills against. A right to see, so it sits on no portal card's write side (setting a card never moves it).
    {"key": "workorders.view_site", "group": "Subcontractors",
     "label": "See every work order on their sites (and its measurement book and RA bills)"},
    # The budget's signature. Whoever holds it (the MD) signs last, after the Master and only once the Master has
    # approved, where a project's budget is exceeded: a purchase or subcontract order past its project's budget
    # and a budget raised after it was approved. Everything else follows its usual route, and the MD is not on
    # it. With nobody holding it, the Master's signature is the last word, as before.
    {"key": "budgets.approve", "group": "Contracts",
     "label": "Project budget approvals (MD)"},
    # The first signature on a project's whole budget, before the Master's and the MD's (services/budget_approval.py).
    {"key": "budgets.check", "group": "Contracts",
     "label": "Check a project's budget first (HO Coordinator)"},
    # Receiving is its own job, done by whoever is at the gate when the lorry
    # arrives - usually not the person who raised the order and never the one
    # who pays the bill. Kept separate so those three signatures stay apart.
    {"key": "stores.receive", "group": "Contracts",
     "label": "Receive goods"},
    # The departments' own work, split out of "workorders.manage", which had
    # grown to cover tenders, stock, purchasing and GST alike - so that giving
    # a storekeeper the store also gave them the tender book.
    {"key": "billing.manage", "group": "Planning & Billing",
     "label": "Tenders, RA bills & variations"},
    {"key": "purchase.manage", "group": "Purchase",
     "label": "Purchase & suppliers"},
    {"key": "stores.manage", "group": "Stores",
     "label": "Stock & plant register"},
    {"key": "accounts.manage", "group": "Accounts",
     "label": "GST, e-invoices & assets"},
    # The site's own record. Held by the people who are on the site, not only
    # by whoever manages the contract - a diary is written by the engineer
    # standing in the rain, and it could not be while writing it needed the
    # right to manage work orders.
    {"key": "site.record", "group": "Site",
     "label": "Record site work"},
    {"key": "site.signoff", "group": "Site",
     "label": "Sign off site work"},
    # One part of the sign-off each, for the engineer who answers for that part and no other: "Sign off site work" covers
    # both already, and steel, plant logs and the diary besides (SAFETY_SIGNOFF and QUALITY_SIGNOFF below).
    {"key": "safety.signoff", "group": "Site",
     "label": "Sign off safety only (close incidents, issue and close permits, remove workers and equipment checks)"},
    {"key": "quality.signoff", "group": "Site",
     "label": "Sign off quality only (inspections, cube results, NCRs, checklists, material on hold)"},
    # The site diary's day as the two PDFs that go out: the Daily Labour Report and the Daily Progress Report.
    {"key": "diary.reports", "group": "Site",
     "label": "Download the daily reports (DLR and DPR PDFs)"},
    # Every project, whatever sites HR put the person on. Without it somebody put on sites works on those sites only
    # (core/site_scope.py); somebody put on none still sees every site.
    {"key": "sites.all", "group": "Site",
     "label": "Every site, not only the sites they are put on"},
    # HEAD OFFICE
    #
    # A vendor code, a work order and a BOQ are opened at head office, by its
    # quantity surveyor, and by nobody else in the business. Three sites each
    # registering contractors and raising orders is how one contractor ends up with two
    # vendor codes and one project with two BOQs. The Master holds these as
    # well. They are never handed out one by one (see HO_QS_ONLY): the way to
    # give somebody them is to make that person HO QS.
    {"key": "vendors.create", "group": "Head office", "only_role": "ho_qs",
     "label": "Open vendor codes"},
    {"key": "workorders.create", "group": "Head office", "only_role": "ho_qs",
     "label": "Open work orders"},
    {"key": "boq.create", "group": "Head office", "only_role": "ho_qs",
     "label": "Open project BOQ"},
    # The client's rates are the selling price, the margin beside a contractor's: shown only to whom the Master allows.
    # Without it the BOQ reads with its quantities and words, and no rate, amount or value.
    {"key": "boq.prices", "group": "Head office",
     "label": "See BOQ prices (the client's rates, amounts and the BOQ value)"},
    # Head office looks after every site, so it sees every order and every
    # bill - not only those it has a hand in, which is all a site sees.
    {"key": "ho.view_all", "group": "Head office",
     "label": "HO portal (all sites)"},
    # THE PHONE APP
    #
    # The app is a narrower door than the website: whoever signs in there can look at everything their access lets them
    # see, but changes only what these rights allow (core/app_limits.py). They do nothing on the website. The Master and
    # the account's admins are not held to them: the app is the whole website to them.
    {"key": "app.site_edit", "group": "Phone app",
     "label": "Record site work in the app (diary, photos, measurements, material in, task progress)"},
    {"key": "app.approve", "group": "Phone app",
     "label": "Approve and reject in the app"},
    {"key": "app.download_pdf", "group": "Phone app",
     "label": "Download PDFs in the app"},
    {"key": "app.download_excel", "group": "Phone app",
     "label": "Download Excel reports in the app"},
    # WHAT USED TO BE THE MASTER'S ALONE (14 Dec 2026). The owner asked for a switch for every action in the app: each of
    # these was done by the Master's own login only. None is in any access level but the Master's, so the Master gives
    # them person by person, and HR cannot hand them out (hr.MASTER_ONLY_RIGHTS). Each check is auth.master_or().
    {"key": "jobs.lock", "group": "Project control",
     "label": "Job Lock: lock and unlock a project"},
    {"key": "budget.upload", "group": "Project control",
     "label": "Upload a project budget from Excel"},
    {"key": "records.delete", "group": "Project control",
     "label": "Delete records for good (projects, work orders, bills, contractors, any record)",
     "warning": "Deleting takes the record and everything about it away for good."},
    {"key": "workorders.share", "group": "Subcontractors",
     "label": "Choose who sees any work order (not only their own)"},
    {"key": "holds.release", "group": "Subcontractors",
     "label": "Release measurement holds"},
    {"key": "retention.release_early", "group": "Client billing",
     "label": "Release the client's retention early (before the defects period ends)"},
    {"key": "store.free_issue.approve", "group": "Stores",
     "label": "Approve free-issue material past its allowance"},
    {"key": "journals.approve", "group": "Accounts",
     "label": "Approve, send back and cancel journals"},
    {"key": "books.lock", "group": "Accounts",
     "label": "Close and reopen the money books"},
    {"key": "money.void_cleared", "group": "Accounts",
     "label": "Void an entry the bank has already cleared"},
    {"key": "payroll.reopen", "group": "People",
     "label": "Reopen a locked payroll month"},
    {"key": "biometric.manage", "group": "People",
     "label": "Biometric machine set-up"},
    {"key": "devices.approve", "group": "People",
     "label": "Approve, refuse and remove phones for clock-in"},
    {"key": "settings.company", "group": "Settings",
     "label": "Company details, logo, GSTIN, tax rates, themes, signatories and order terms"},
    {"key": "settings.approvals", "group": "Settings",
     "label": "Approval rules and payment approval settings"},
    {"key": "settings.alerts", "group": "Settings",
     "label": "Alert settings"},
    {"key": "settings.email", "group": "Settings",
     "label": "Company email (Gmail) connection"},
    {"key": "settings.holidays", "group": "Settings",
     "label": "Weekly offs and company holidays"},
    {"key": "settings.storage", "group": "Settings",
     "label": "File storage report and clean-up"},
    {"key": "settings.errors", "group": "Settings",
     "label": "Error log and set-up check"},
    {"key": "ai.use", "group": "Settings",
     "label": "AI assistant and AI writing tools (spends the wallet)"},
    # THE COMPANY WEBSITE. Its words and pictures are kept here (Settings -> Website) and shown at yalavartiinfra.com.
    # Part of no access level but the Master's: it is given person by person, by the Master, to whoever runs the site.
    {"key": "website.manage", "group": "Website",
     "label": "Manage website"},
]

# THE STORE MODULE: store.<slice>.<action>. The six slices and five actions are every combination, so a new screen
# never has to add a right; the four extras are the ones worth deciding on their own and are never part of a card.
STORE_SLICES = ("masters", "enquiry", "inward", "outward", "control", "reports")
STORE_ACTIONS = ("view", "create", "approve", "post", "cancel")
STORE_EXTRAS = [
    {"key": "store.outward.direct_issue", "group": "Store module", "label": "Issue material without a requisition"},
    {"key": "store.control.reveal_count", "group": "Store module", "label": "See system quantity during a stock count"},
    {"key": "store.control.approve_high_value", "group": "Store module", "label": "Approve high-value adjustments and transfers"},
    # One tick that opens every store and every Store right, whatever the stores the person is assigned to. The Master alone sets
    # rights (hr.set_permissions); the warning is shown where it is ticked, so it is never given without being meant.
    {"key": "store.admin", "group": "Store module", "label": "Store administrator (every store, every right)",
     "warning": "Opens every store and every Store right - receiving, issuing, approving, cancelling and posting - whatever stores "
                "this person is assigned to. Give it only to whoever runs the stores for the whole company."},
]
STORE_KEYS = [f"store.{sl}.{act}" for sl in STORE_SLICES for act in STORE_ACTIONS]
PORTAL_PERMISSIONS += [{"key": k, "group": "Store module", "label": "Store %s: %s" % (k.split(".")[1], k.split(".")[2])}
                       for k in STORE_KEYS] + STORE_EXTRAS
PERMISSION_KEYS = {p["key"] for p in PORTAL_PERMISSIONS}
# Who may take a safety or a quality decision: whoever signs off all site work, or whoever signs off that part of it.
SAFETY_SIGNOFF = ("site.signoff", "safety.signoff")
QUALITY_SIGNOFF = ("site.signoff", "quality.signoff")
SUBCONTRACTOR_KEYS = [p["key"] for p in PORTAL_PERMISSIONS
                      if p["group"] == "Subcontractors" and p["key"] != "workorders.view_site"]

# The rights only HO QS (and the Master) can hold, whatever else is ticked.
HO_QS_ONLY = frozenset(p["key"] for p in PORTAL_PERMISSIONS if p.get("only_role") == "ho_qs")
HO_QS_ONLY_ROLES = frozenset({"ho_qs", "owner"})
# The rights only HR (and the Master) can hold: the people records and the payroll.
HR_ONLY = frozenset(p["key"] for p in PORTAL_PERMISSIONS if p.get("only_role") == "hr")
HR_ONLY_ROLES = frozenset({"hr", "owner"})
# The rights a People screen asks for. "people.view" answers for any of them when the request only reads.
PEOPLE_VIEW = "people.view"
PEOPLE_RIGHTS = frozenset({"people.manage", "payroll.manage", "recruitment.manage", "attendance.view_team", "leave.approve"})
READ_METHODS = frozenset({"GET", "HEAD"})
# The HO Coordinator follows up and keeps drafts current; it opens projects, but starts no tender, bill
# or variation. (It still edits what is already open.)
HO_FOLLOW_UP_ONLY_ROLES = frozenset({"ho_coordinator"})
# What is said to somebody who tries one of them: who does it instead.
HO_QS_ONLY_REFUSAL = {
    "vendors.create": "Vendor codes are opened by HO QS",
    "workorders.create": "Work orders are opened by HO QS",
    "boq.create": "BOQs are opened by HO QS",
}
# Presets rather than per-person checkboxes: with a workforce that turns over,
# the question asked at hiring is "what does this person do", and a fixed set
# of answers is far harder to get quietly wrong than twelve tick boxes. The
# answers are the firm's own departments.
#
# `rank` is the ladder a document climbs when the person who raised it has
# no manager set: it goes to the nearest rank above them that holds the right
# to approve it, and from the top of the staff to the owner.
_SITE = ["site.record"]
# Every portal, for the roles that oversee the whole business. The ladder is the hierarchy: the further up it, the
# more of the portals a role is given, and from the project manager (rank 3) up it is all of them. Nobody higher
# holds fewer portals than somebody below (tests/test_portal_access.py holds that).
MANAGEMENT_RANK = 3
_ALL_PORTALS = ["projects.view", "clients.view", "subcontractors.view", "store.view", "money.view"]
_PROJECT_MANAGER = ["self.service", "bills.submit", "bills.approve", "bills.view_all",
                    "attendance.view_team", "leave.approve", "reports.view",
                    "site.record", "site.signoff", "stores.receive",
                    "workorders.manage", "billing.manage", "subcontracts.approve",
                    "customers.manage", "items.manage", "siteprices.view", "siteprices.edit"] + _ALL_PORTALS
# What "workorders.manage" used to open on its own. The older presets keep all
# of it, so nobody already on one loses a screen the day the split lands.
_SPLIT_OUT = ["billing.manage", "purchase.manage", "stores.manage", "accounts.manage"]
# What both people at head office hold: every site's orders, BOQs and bills in
# sight, and the right to keep them up to date.
_HEAD_OFFICE = ["self.service", "bills.submit", "bills.view_all", "reports.view",
                "workorders.manage", "billing.manage", "customers.manage", "ho.view_all"] + _ALL_PORTALS
# THE STORE HUB, BY JOB. Every Hub screen asks for store.<slice>.<action>; the old store's rights (stores.receive,
# stores.manage) open none of them. Each bundle is what that job does in the Hub - and staff still work only in the
# stores they are assigned to.
_STORE_VIEW = ["store.%s.view" % s for s in STORE_SLICES]
# Asks for material and looks up stock: raises an indent (a draft issue too, which somebody else posts).
_STORE_REQUEST = ["store.enquiry.view", "store.outward.view", "store.outward.create"]
# Keeps a store: receives, issues, returns, moves and counts stock and posts it - but approves nothing.
_STORE_KEEPER = _STORE_VIEW + ["store.inward.create", "store.inward.post", "store.outward.create", "store.outward.post",
                               "store.control.create", "store.control.post"]
# Runs the stores: approves and cancels what the keepers raise, sets up stores and items, and the counts' controls.
_STORE_INCHARGE = _STORE_KEEPER + ["store.%s.%s" % (s, a) for s in ("inward", "outward", "control") for a in ("approve", "cancel")] + [
    "store.masters.create", "store.masters.approve", "store.reports.create", "store.outward.direct_issue",
    "store.control.reveal_count", "store.control.approve_high_value"]
# Approves the indents and issues of a project and reads its material cost.
_STORE_APPROVE_PROJECT = ["store.enquiry.view", "store.inward.view", "store.outward.view", "store.outward.create",
                          "store.outward.approve", "store.reports.view"]
_PROJECT_MANAGER = _PROJECT_MANAGER + _STORE_APPROVE_PROJECT
_HEAD_OFFICE = _HEAD_OFFICE + _STORE_VIEW
PERMISSION_ROLES = [
    {
        "code": "attendance", "label": "Attendance only", "rank": 0,
        "description": "Signs in (with a password) only to clock in and out and register their phone, on the phone app "
                       "or the website; nothing else. Their attendance and salary are recorded by HR.",
        "permissions": [],
    },
    {
        "code": "staff", "label": "Site staff", "rank": 1,
        "description": "Their own timesheet, leave and payslips; records site work "
                       "and sends a cost up for approval.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE,
    },
    {
        "code": "construction", "label": "Sr. Engineer", "rank": 2,
        "description": "Site engineers and supervisors running the work: the site's "
                       "record and its sign-offs, material received at the gate, and "
                       "their crew's costs, leave and attendance.",
        "permissions": ["self.service", "bills.submit", "bills.approve",
                        "attendance.view_team", "leave.approve", "stores.receive",
                        "site.record", "site.signoff",
                        "projects.view", "subcontractors.view", "store.view"] + _STORE_REQUEST,
    },
    {
        "code": "planning_billing", "label": "Planning & Billing", "rank": 2,
        "description": "Tenders, estimates and budgets; works on the work orders "
                       "HO QS opens; measures and bills the client; checks "
                       "subcontractor bills. Sends them for approval - does not "
                       "approve them.",
        "permissions": ["self.service", "bills.submit", "billing.manage",
                        "workorders.manage", "items.manage", "customers.manage",
                        "reports.view", "projects.view", "clients.view",
                        "subcontractors.view", "store.view", "store.enquiry.view", "store.reports.view"] + _SITE,
    },
    {
        "code": "purchase", "label": "Purchase", "rank": 2,
        "description": "Enquiries, quote comparison, purchase orders and suppliers. "
                       "An order goes for approval before it is placed.",
        "permissions": ["self.service", "bills.submit", "purchase.manage", "items.manage",
                        "projects.view", "store.view", "store.enquiry.view", "store.inward.view", "store.reports.view"],
    },
    {
        "code": "stores", "label": "Stores", "rank": 2,
        "description": "Receives material against orders, issues it to site, "
                       "transfers and adjusts stock, keeps the item list and the "
                       "plant register.",
        "permissions": ["self.service", "bills.submit", "stores.receive",
                        "stores.manage", "items.manage",
                        "projects.view", "store.view"] + _SITE + _STORE_KEEPER,
    },
    {
        "code": "store_incharge", "label": "Store in-charge", "rank": 2,
        "description": "Runs the stores: everything a storekeeper does, plus approving and cancelling "
                       "receipts, issues, transfers, counts and scrap, setting up stores and items, and "
                       "the stock-count controls.",
        "permissions": ["self.service", "bills.submit", "stores.receive",
                        "stores.manage", "items.manage",
                        "projects.view", "store.view"] + _SITE + _STORE_INCHARGE,
    },
    {
        "code": "accounts", "label": "Accounts", "rank": 2,
        "description": "The money: supplier bills, payments, GST, TDS, e-invoices, "
                       "fixed assets and the reports. Pays what has been approved; "
                       "does not approve it.",
        "permissions": ["self.service", "bills.submit", "bills.view_all", "bills.pay",
                        "invoices.manage", "reports.view", "accounts.manage",
                        "customers.manage",
                        "projects.view", "clients.view", "subcontractors.view", "store.view", "money.view",
                        "store.enquiry.view", "store.inward.view", "store.reports.view"],
    },
    {
        "code": "hr", "label": "HR", "rank": 2,
        "description": "Looks after people: employees, payroll, hiring, attendance and leave. "
                       "Can see every other portal but change nothing in them.",
        "permissions": ["self.service", "people.view", "people.manage", "payroll.manage", "recruitment.manage",
                        "letters.view", "letters.manage",
                        "attendance.view_team", "leave.approve",
                        "projects.view", "clients.view", "subcontractors.view", "store.view",
                        "money.view", "bills.view_all"] + _STORE_VIEW,
    },
    {
        "code": "project_manager", "label": "Project manager", "rank": 3,
        "description": "Runs projects: everything on site, work orders and billing, "
                       "and approves the work orders, bills, variations and costs "
                       "raised below them.",
        "permissions": list(_PROJECT_MANAGER),
    },
    {
        "code": "head_projects", "label": "Head projects", "rank": 5,
        "description": "Over every project: a project manager's rights on all of "
                       "them plus purchase and stores, and the last approval before "
                       "the Master.",
        "permissions": _PROJECT_MANAGER + ["purchase.manage", "stores.manage"],
    },
    # HEAD OFFICE - its two people. They sign in at the same page as everybody
    # else and land on the HO portal rather than on a site's day. HO QS sits on
    # the approval ladder right after the project manager: what a site raises
    # goes site -> project manager -> HO QS -> head projects -> the Master. The
    # coordinator approves nothing; it follows up.
    {
        "code": "ho_qs", "label": "HO QS", "rank": 4, "head_office": True,
        "description": "Head office quantity surveyor. The only one who opens vendor "
                       "codes, work orders (the client's and the sub contractors') and "
                       "BOQs. Sees every order, BOQ and bill on every site and approves "
                       "what the project manager has approved, before head projects "
                       "and the Master.",
        "permissions": _HEAD_OFFICE + ["items.manage", "bills.approve",
                                       "subcontracts.approve", "vendors.create",
                                       "workorders.create", "boq.create", "siteprices.view",
                                       "siteprices.edit", "siteprices.finalize"],
    },
    {
        "code": "ho_coordinator", "label": "HO Coordinator", "rank": 4, "head_office": True,
        "description": "Head office coordinator - the middleman between the sites and the heads. Sees every "
                       "vendor, work order, BOQ and bill on every site, follows up whatever is waiting, keeps "
                       "drafts up to date, and signs work orders and bills on their way up when somebody reports "
                       "to them. Checks each project's budget first, before the Master. Creates projects, but starts nothing else new: no vendor codes, work orders, "
                       "BOQs, tenders, bills or variations.",
        "permissions": list(_HEAD_OFFICE) + ["subcontracts.approve", "bills.approve", "boq.prices", "budgets.check"],
    },
    # ONE FOR EACH LEVEL (L1 - L19) that had no access level of its own. Project manager (L5) and HO Coordinator
    # (L3) already exist and are left as they are. Ranks keep the ladder rules: from rank 3 up every portal, and
    # nobody at rank 1 sees a portal a rank-2 role lacks.
    {
        "code": "hod", "label": "HOD", "rank": 5,
        "description": "L2 - Head of department, under the MD. Over every project: a project manager's rights on all of them, "
                       "purchase and stores, checks payments, finalises site prices and sees the money.",
        "permissions": _PROJECT_MANAGER + ["purchase.manage", "stores.manage", "payments.approve",
                                           "siteprices.finalize", "invoices.manage", "recruitment.manage"],
    },
    {
        "code": "construction_manager", "label": "Construction Manager", "rank": 3,
        "description": "L4 - Runs construction across sites: every site's record and sign-offs, the crews' costs, "
                       "leave and attendance, and approves what site raises.",
        "permissions": [k for k in _PROJECT_MANAGER if k != "customers.manage"],
    },
    {
        "code": "deputy_manager_qs", "label": "Deputy Manager Q.S.", "rank": 2,
        "description": "L6 - Leads planning & billing: tenders, budgets, client bills and subcontractor bills, and "
                       "checks the Jr. QS's work.",
        "permissions": ["self.service", "bills.submit", "bills.approve", "billing.manage", "workorders.manage",
                        "items.manage", "customers.manage", "subcontracts.approve", "siteprices.view",
                        "siteprices.edit", "reports.view", "attendance.view_team", "leave.approve",
                        "projects.view", "clients.view", "subcontractors.view", "store.view",
                        "store.enquiry.view", "store.reports.view"] + _SITE,
    },
    {
        "code": "site_director", "label": "Site Director", "rank": 2,
        "description": "L7 - Runs a site: its record and sign-offs, material at the gate, the crew's costs, leave "
                       "and attendance, and the site's bills and reports.",
        "permissions": ["self.service", "bills.submit", "bills.approve", "bills.view_all", "reports.view",
                        "attendance.view_team", "leave.approve", "stores.receive", "site.record", "site.signoff",
                        "siteprices.view", "projects.view", "subcontractors.view", "store.view"]
                       + _STORE_REQUEST + ["store.outward.approve"],
    },
    {
        "code": "sr_engineer", "label": "Sr. Engineer", "rank": 2,
        "description": "L7 - Senior engineer on site: the site's record and sign-offs, material at the gate, and "
                       "the crew's costs, leave and attendance.",
        "permissions": ["self.service", "bills.submit", "bills.approve", "attendance.view_team", "leave.approve",
                        "stores.receive", "site.record", "site.signoff",
                        "projects.view", "subcontractors.view", "store.view"] + _STORE_REQUEST,
    },
    {
        "code": "site_engineer", "label": "Site Engineer", "rank": 2,
        "description": "L8 - Records and signs off site work, receives material, asks for material and checks "
                       "the crew's costs and attendance.",
        "permissions": ["self.service", "bills.submit", "bills.approve", "attendance.view_team",
                        "stores.receive", "site.record", "site.signoff",
                        "projects.view", "subcontractors.view", "store.view"] + _STORE_REQUEST,
    },
    # THE ENGINEERS WHO ANSWER FOR ONE PART OF A SITE. Each signs off that part and nothing else on it, approves no money,
    # and sees only the sites HR puts them on.
    {
        "code": "safety_engineer", "label": "Safety Engineer", "rank": 2,
        "description": "L9 - Safety on site: closes incidents, issues and closes work permits, screens workers and keeps "
                       "the equipment checks. Records site work and asks for material. Signs off nothing but safety.",
        "permissions": ["self.service", "bills.submit", "attendance.view_team", "safety.signoff",
                        "projects.view", "store.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "quality_engineer", "label": "Quality Engineer", "rank": 2,
        "description": "L9 - Quality on site: passes or fails inspections and cube results, runs the NCRs, keeps the "
                       "checklists and holds or releases material. Signs off nothing but quality.",
        "permissions": ["self.service", "bills.submit", "attendance.view_team", "quality.signoff",
                        "projects.view", "store.view", "store.inward.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "planning_engineer", "label": "Planning Engineer", "rank": 2,
        "description": "L9 - Keeps the programme, the drawings and the document register, and prepares subcontractor work "
                       "orders for approval. Bills nobody and approves nothing.",
        "permissions": ["self.service", "bills.submit", "workorders.manage", "projects.view", "subcontractors.view",
                        "store.view", "store.enquiry.view"] + _SITE,
    },
    {
        "code": "pm_engineer", "label": "P&M Engineer", "rank": 2,
        "description": "L9 - Plant and machinery: the plant register, hire, allocation, logbooks, fuel and repairs, and asks "
                       "for parts. Approves nothing.",
        "permissions": ["self.service", "bills.submit", "attendance.view_team", "stores.manage",
                        "projects.view", "store.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "accounts_store", "label": "Accounts & Store", "rank": 2,
        "description": "L9 - Keeps a site's store and its books: receives, issues and counts stock, and sees the "
                       "site's bills and reports. Pays nothing and approves nothing.",
        "permissions": ["self.service", "bills.submit", "bills.view_all", "reports.view", "stores.receive",
                        "stores.manage", "items.manage", "projects.view", "store.view", "money.view"]
                       + _SITE + _STORE_KEEPER,
    },
    {
        "code": "jr_qs", "label": "Jr. QS", "rank": 2,
        "description": "L12 - Measures and prepares bills and variations; sends them for approval.",
        "permissions": ["self.service", "bills.submit", "billing.manage", "siteprices.view",
                        "projects.view", "clients.view", "subcontractors.view", "store.view",
                        "store.enquiry.view"] + _SITE,
    },
    {
        "code": "store_keeper", "label": "Store Keeper", "rank": 2,
        "description": "L19 - Keeps a store: receives, issues, returns, moves and counts stock. Approves nothing.",
        "permissions": ["self.service", "bills.submit", "stores.receive", "projects.view", "store.view"]
                       + _SITE + _STORE_KEEPER,
    },
    {
        "code": "civil_supervisor", "label": "Civil Supervisor", "rank": 1,
        "description": "L10 - Runs a crew on site: records the work, receives material, asks for material and "
                       "sees the crew's attendance.",
        "permissions": ["self.service", "bills.submit", "attendance.view_team", "stores.receive",
                        "projects.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "surveyor", "label": "Surveyor", "rank": 1,
        "description": "L11 - Records levels and measurements on site; own timesheet, leave and payslips.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE,
    },
    {
        "code": "engineer", "label": "Engineer / Assistant", "rank": 1,
        "description": "L13 - Records site work and asks for material; sends costs up for approval.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "junior_engineer", "label": "Junior Engineer", "rank": 1,
        "description": "L14 - Records site work and asks for material; sends costs up for approval.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "get", "label": "GET", "rank": 1,
        "description": "L15 - Graduate engineer trainee: records site work; own timesheet, leave and payslips.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE,
    },
    {
        "code": "steel_foreman", "label": "Steel Foreman", "rank": 1,
        "description": "L16 - Records the steel work and asks for material.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "pm_technician", "label": "P&M Technician", "rank": 1,
        "description": "L17 - Plant & machinery: records work on site and asks for parts.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE + _STORE_REQUEST,
    },
    {
        "code": "jr_safety_officer", "label": "Jr. Safety Officer", "rank": 1,
        "description": "L18 - Records safety on site; own timesheet, leave and payslips.",
        "permissions": ["self.service", "bills.submit", "projects.view"] + _SITE,
    },
    # THE MD, L1: the top of the staff ladder, a rank above HOD and Head projects (and below the Master). Sees every
    # portal and every site and changes nothing in them; the one thing they do is approve where a project's budget is
    # exceeded (budgets.approve), last, after the Master.
    {
        "code": "md", "label": "MD", "rank": 6,
        "description": "L1 - Managing Director. Everything else in the application read only, the People portal too. Owns the project budget: "
                       "sets and edits it (the Budgeting tab and cost centres), and signs last, after the Master, where it is "
                       "exceeded - a purchase or subcontract order past it, a budget raised after approval. Sees the "
                       "Master's own menu and front page. Every other approval stays on its usual route.",
        "permissions": ["self.service", "reports.view", "bills.view_all", "ho.view_all", "siteprices.view",
                        "budget.view", "budget.edit", "budgets.approve", "boq.prices", PEOPLE_VIEW, "app.approve", "app.download_pdf",
                        "app.download_excel"] + _ALL_PORTALS + _STORE_VIEW,
    },
    # The first presets, before the list followed the departments. Still
    # honoured for whoever holds one, and offered only to them.
    {
        "code": "supervisor", "label": "Supervisor", "rank": 2, "retired": True,
        "description": "Runs a crew. Everything staff can do, plus signing off "
                       "their crew's costs, leave and attendance.",
        "permissions": ["self.service", "bills.submit", "bills.approve",
                        "attendance.view_team", "leave.approve",
                        "stores.receive", "site.record", "site.signoff",
                        "projects.view", "subcontractors.view", "store.view"],
    },
    {
        "code": "manager", "label": "Manager", "rank": 3, "retired": True,
        "description": "Runs a part of the business. A supervisor's rights plus "
                       "sight of all costs and the financial reports.",
        "permissions": ["self.service", "bills.submit", "bills.approve",
                        "bills.view_all", "attendance.view_team",
                        "leave.approve", "reports.view",
                        "items.manage", "workorders.manage",
                        "customers.manage", "subcontracts.approve",
                        "stores.receive", "site.record", "site.signoff"] + _SPLIT_OUT + _ALL_PORTALS,
    },
    {
        "code": "finance", "label": "Finance", "rank": 3, "retired": True,
        "description": "Looks after the money. Approves and pays bills, raises "
                       "invoices and quotes, sees the reports.",
        "permissions": ["self.service", "bills.submit", "bills.approve",
                        "bills.view_all", "bills.pay", "invoices.manage",
                        "reports.view", "items.manage", "workorders.manage",
                        "customers.manage", "subcontracts.approve"] + _SPLIT_OUT + _ALL_PORTALS,
    },
    {
        "code": "owner", "label": "Master", "rank": 7,
        "description": "Full access to everything in the portal.",
        "permissions": sorted(PERMISSION_KEYS),
    },
]

# WHO HOLDS THE SUBCONTRACTOR RIGHTS: whoever already did that job under the broader right, up the ladder.
# The Master holds every one of them already; HOD is given them here. The MD holds only budget.view and budget.edit.
_SUB_PREPARE = {"planning_billing", "deputy_manager_qs", "project_manager", "construction_manager",
                "head_projects", "hod", "ho_qs", "ho_coordinator"}
_SUB_DECIDE = {"deputy_manager_qs", "project_manager", "construction_manager", "head_projects", "hod", "ho_qs",
               "manager", "finance"}
SUBCONTRACTOR_RIGHTS = {
    # The bank account a contractor is paid into: those who keep the contractor's record, not every billing clerk.
    "contractors.edit": _SUB_PREPARE - {"planning_billing"} | {"manager", "finance"},
    "contractors.portal": _SUB_DECIDE,
    "worktypes.approve": _SUB_DECIDE - {"manager", "finance"},   # the old presets never decided these
    "compliance.manage": _SUB_PREPARE | {"jr_qs", "manager", "finance"},
    "backcharges.manage": _SUB_PREPARE | {"manager", "finance"},
    "retention.prepare": _SUB_PREPARE | {"manager", "finance"},
    "retention.certify": _SUB_DECIDE,
    # Taking a measurement back: the one who signs site work off, not everybody who writes it.
    "mb.delete": {"site_director", "construction", "site_engineer", "deputy_manager_qs", "project_manager",
                  "construction_manager", "head_projects", "hod", "ho_qs", "supervisor", "manager"},
}
# Who sets the budget by default: the heads, not the people who prepare work orders. The Master gives it to others.
SUBCONTRACTOR_RIGHTS["budget.edit"] = {"md", "hod", "head_projects", "ho_qs"}
# Who sees the budget and its margins by default: those who set it and those who run the projects against it.
SUBCONTRACTOR_RIGHTS["budget.view"] = {"md", "hod", "head_projects", "ho_qs", "ho_coordinator", "construction_manager",
                                       "project_manager"}
for _r in PERMISSION_ROLES:
    for _key, _holders in SUBCONTRACTOR_RIGHTS.items():
        if _r["code"] in _holders and _key not in _r["permissions"]:
            _r["permissions"] = list(_r["permissions"]) + [_key]

# THE SITE QS. A Deputy Manager Q.S. or Jr. QS works on the sites HR puts them on: every work order there is theirs to
# measure and bill, and the other sites are not theirs at all. Everybody else is left where they stood: whoever records
# site work enters measurements as before (mb.record), and whoever saw every site through the billing, reports or
# all-bills rights still does (sites.all) - now a right of its own that the Master can take away or give.
SITE_QS_ROLES = frozenset({"deputy_manager_qs", "jr_qs"})
# They record site work, but a measurement a contractor is paid on is not theirs to enter.
_NOT_MEASURING = {"safety_engineer", "quality_engineer", "pm_engineer"}
_SAW_EVERY_SITE = {"bills.view_all", "reports.view", "billing.manage"}
for _r in PERMISSION_ROLES:
    _held = set(_r["permissions"])
    if "site.record" in _held and _r["code"] not in _NOT_MEASURING:
        _held.add("mb.record")
    if _r["code"] in SITE_QS_ROLES:
        _held.add("workorders.view_site")
    elif _held & _SAW_EVERY_SITE:
        _held.add("sites.all")
    _r["permissions"] = sorted(_held)

# Level roles that turned out to carry exactly the rights of another: kept for whoever holds one (retired), but no
# longer offered. Surveyor, GET and Jr. Safety Officer = Site staff; Sr. Engineer (old) = construction (now named Sr. Engineer);
# Junior Engineer, Steel Foreman and P&M Technician = Engineer / Assistant.
_DUPLICATES = {"surveyor", "get", "jr_safety_officer", "sr_engineer", "junior_engineer", "steel_foreman", "pm_technician"}
for _r in PERMISSION_ROLES:
    if _r["code"] in _DUPLICATES:
        _r["retired"] = True
# The order the picker shows them in: from the top of the business down, then the older ones nobody new is given.
_PICKER_ORDER = ["owner", "md", "hod", "head_projects", "ho_qs", "construction_manager", "project_manager",
                 "ho_coordinator", "deputy_manager_qs", "planning_billing", "jr_qs", "site_director", "construction",
                 "site_engineer", "safety_engineer", "quality_engineer", "planning_engineer", "pm_engineer", "civil_supervisor", "engineer", "staff", "store_incharge", "stores", "store_keeper",
                 "accounts_store", "purchase", "accounts", "hr", "attendance"]
PERMISSION_ROLES.sort(key=lambda r: (r.get("retired", False),
                                     _PICKER_ORDER.index(r["code"]) if r["code"] in _PICKER_ORDER else len(_PICKER_ORDER)))

# The base role for people kept only for attendance and pay: they hold nothing and may not sign in.
NO_ACCESS_ROLE = "attendance"


def is_no_access(emp) -> bool:
    return (getattr(emp, "permission_role", "") or "").lower() == NO_ACCESS_ROLE


# What somebody kept for attendance only may do once signed in - on the phone app or the website (an iPhone has no app, so
# its owner clocks in and sets up the iPhone's passkey on the website): clock in and out (with breaks and the site they book
# to), and register their phone for signed clock-in. Nothing else.
ATTENDANCE_ONLY_PATHS = ("/api/employee/auth/me", "/api/employee/auth/logout", "/api/employee/today", "/api/employee/device",
                         "/api/employee/jobs")
ATTENDANCE_ONLY_PREFIXES = ("/api/employee/attendance/", "/api/employee/device/")
ATTENDANCE_ONLY_REFUSAL = "This person is kept for attendance only: they can clock in and out and register their phone, nothing else."


def attendance_only_allows(path: str) -> bool:
    return path in ATTENDANCE_ONLY_PATHS or path.startswith(ATTENDANCE_ONLY_PREFIXES)


# What each role gets in the phone app to begin with, from what it already does on the website: the people who record site
# work may record it from the phone, the people who approve may approve there, and everybody may download a PDF. Excel
# reports are given by hand. The Master changes any of this for one person on the same Access screen as every other right.
# Who downloads the site's daily reports (DLR and DPR) to begin with: those who sign site work off, those who see the
# reports, and head office. The Master gives it to, or takes it from, anybody else on the Access screen.
DIARY_REPORTS = "diary.reports"
_DIARY_REPORTS_FROM = {"site.signoff", "reports.view", "ho.view_all"}
for _role in PERMISSION_ROLES:
    if set(_role["permissions"]) & _DIARY_REPORTS_FROM and DIARY_REPORTS not in _role["permissions"]:
        _role["permissions"] = list(_role["permissions"]) + [DIARY_REPORTS]

_APP_DEFAULTS = (
    ("app.site_edit", {"site.record"}),
    ("app.approve", {"bills.approve", "subcontracts.approve", "site.signoff", "safety.signoff", "quality.signoff"}),
    ("app.download_pdf", None),
)
for _role in PERMISSION_ROLES:
    if _role["code"] in ("owner", NO_ACCESS_ROLE):
        continue
    _held = set(_role["permissions"])
    for _key, _needs in _APP_DEFAULTS:
        if _needs is None or _held & _needs:
            _held.add(_key)
    _role["permissions"] = sorted(_held)


# THE PORTALS, AS THE MASTER SEES THEM. Each is a card with three settings: No access, Read only, Read & write.
# They are not new rights but a way of setting the rights above together, so every check in the app is
# unchanged and a role's preset already says which setting it is:
#   read  - the right that puts the portal in the menu, and any right its screens need just to open;
#   write - the rights that let somebody create or change things in it.
# No access holds none of the portal's rights, Read only holds `read` alone, Read & write holds both.
# A right belongs to one portal only, so setting one card never moves another. Rights in none of them
# (approving a team's bills, signing off leave, the head office rights) stay as the role or the Master set them.
PORTALS = [
    {"code": "projects", "label": "Projects Portal",
     "blurb": "Sites, drawings, quality, safety and the site diary.",
     "read": ["projects.view"], "write": ["site.record", "site.signoff", "safety.signoff", "quality.signoff"]},
    {"code": "clients", "label": "Clients Portal",
     "blurb": "Tenders, estimates, BOQs, measurement and billing the client.",
     "read": ["clients.view"], "write": ["billing.manage", "customers.manage"]},
    {"code": "subcontractors", "label": "Subcontractors Portal",
     "blurb": "Contractors, work orders, the measurement book and RA bills.",
     "read": ["subcontractors.view"], "write": ["workorders.manage", "subcontracts.approve"] + SUBCONTRACTOR_KEYS},
    {"code": "store", "label": "Store & Supplies",
     "blurb": "Items, enquiries, purchase orders, goods received and stock.",
     "read": ["store.view"] + [k for k in STORE_KEYS if k.endswith(".view")],
     "write": ["items.manage", "purchase.manage", "stores.manage", "stores.receive"]
              + [k for k in STORE_KEYS if not k.endswith(".view")]},
    {"code": "money", "label": "Money Portal",
     "blurb": "Supplier bills, payments, GST, assets and the registers.",
     "read": ["money.view", "bills.view_all"], "write": ["bills.pay", "invoices.manage", "accounts.manage"]},
    {"code": "people", "label": "People Portal",
     "blurb": "Employees, departments, attendance, leave and payroll.",
     "read": ["people.view"],
     "write": ["people.manage", "payroll.manage", "recruitment.manage", "attendance.view_team", "leave.approve"]},
    {"code": "letters", "label": "Offer Letters Portal",
     "blurb": "Offer, joining, internship and other HR letters, signed and emailed.",
     "read": ["letters.view"], "write": ["letters.manage"]},
]
PORTAL_KEYS = {k for pt in PORTALS for k in pt["read"] + pt["write"]}

# HOW THE ACCESS SCREEN LAYS THE RIGHTS OUT: every right under an area (the parts of the menu, in the menu's order) and a
# heading within it, so the Master finds each action where the screen that does it lives. Every right has a place here;
# tests/test_access_layout.py fails for one that has none.
ACCESS_AREAS = ["Everyone", "Projects", "Clients", "Subcontractors", "Store & Supplies", "Money", "People", "Offer Letters",
                "Head office", "Settings & company", "Phone app", "Website"]
_LAYOUT = {
    "Everyone": {"Own work": ["self.service", "bills.submit"]},
    "Projects": {"Portal": ["projects.view"],
                 "Site work": ["site.record", "site.signoff", "safety.signoff", "quality.signoff", "diary.reports", "sites.all"],
                 "Budgets": ["budget.view", "budget.edit", "budget.upload", "budgets.check", "budgets.approve"],
                 "Project control": ["jobs.lock", "records.delete"],
                 "Reports": ["reports.view"]},
    "Clients": {"Portal": ["clients.view"],
                "Customers": ["customers.manage"],
                "Tenders, measurement & billing": ["billing.manage", "retention.release_early"],
                "Site item prices": ["siteprices.view", "siteprices.edit", "siteprices.finalize"],
                "Work order approval": ["workorders.approve"]},
    "Subcontractors": {"Portal": ["subcontractors.view"],
                       "Contractors": ["contractors.register", "contractors.edit", "contractors.portal", "compliance.manage",
                                       "worktypes.approve"],
                       "Work orders": ["workorders.manage", "subcontracts.approve", "workorders.view_site", "workorders.share"],
                       "Measurement book": ["mb.record", "mb.delete", "holds.release"],
                       "Money owed to contractors": ["backcharges.manage", "retention.prepare", "retention.certify"]},
    "Store & Supplies": {"Portal": ["store.view"],
                         "Buying and stock": ["items.manage", "purchase.manage", "stores.manage", "stores.receive",
                                              "store.free_issue.approve"]},
    "Money": {"Portal": ["money.view", "bills.view_all"],
              "Bills and payments": ["bills.approve", "bills.pay", "payments.approve", "payments.approve_high"],
              "Invoices and quotes": ["invoices.manage"],
              "Accounts": ["accounts.manage", "journals.approve", "books.lock", "money.void_cleared"]},
    "People": {"Portal": ["people.view"],
               "Employees and access": ["people.manage", "recruitment.manage"],
               "Attendance and leave": ["attendance.view_team", "leave.approve", "biometric.manage", "devices.approve"],
               "Payroll": ["payroll.manage", "payroll.reopen"]},
    "Offer Letters": {"Letters": ["letters.view", "letters.manage"]},
    "Head office": {"Head office": ["vendors.create", "workorders.create", "boq.create", "ho.view_all"],
                    "BOQ prices": ["boq.prices"]},
    "Settings & company": {"Company settings": ["settings.company", "settings.approvals", "settings.alerts", "settings.email",
                                                "settings.holidays"],
                           "Upkeep": ["settings.storage", "settings.errors"],
                           "Tools": ["ai.use"]},
    "Phone app": {"Phone app": ["app.site_edit", "app.approve", "app.download_pdf", "app.download_excel"]},
    "Website": {"Website": ["website.manage"]},
}
_STORE_SECTION = {"masters": "Store masters", "enquiry": "Enquiries and supplier quotes", "inward": "Receiving",
                  "outward": "Issues and returns", "control": "Stock control", "reports": "Store reports"}
ACCESS_PLACE = {k: (area, section) for area, sections in _LAYOUT.items() for section, keys in sections.items() for k in keys}
for _p in PORTAL_PERMISSIONS:
    if _p["key"] not in ACCESS_PLACE and _p["key"].startswith("store."):
        _slice = _p["key"].split(".")[1]
        ACCESS_PLACE[_p["key"]] = ("Store & Supplies", _STORE_SECTION.get(_slice, "Store extras"))
    _p["area"], _p["section"] = ACCESS_PLACE.get(_p["key"], ("Other", _p["group"]))


def portal_level(held, portal) -> str:
    """"none", "read" or "write": where a set of rights stands on one portal card."""
    if not portal["read"] or portal["read"][0] not in held:
        return "none"
    return "write" if any(k in held for k in portal["write"]) else "read"


ROLE_PERMISSIONS = {r["code"]: set(r["permissions"]) for r in PERMISSION_ROLES}
ROLE_RANK = {r["code"]: r.get("rank", 1) for r in PERMISSION_ROLES}
DEFAULT_PERMISSION_ROLE = "staff"
# The access levels that make somebody head office: they land on the HO portal.
HEAD_OFFICE_ROLES = frozenset(r["code"] for r in PERMISSION_ROLES if r.get("head_office"))


def permission_list(raw) -> set:
    """A stored comma separated permission list, ignoring anything unknown.

    Silently dropping a key that is not a real permission rather than trusting
    it: the column is written by the owner through a form, and a typo must not
    become a right nobody can see or audit.
    """
    return {p.strip() for p in (raw or "").split(",")
            if p.strip() in PERMISSION_KEYS}


def permissions_for(emp) -> set:
    """The action keys an employee holds.

    The role is the starting point; what the owner has granted or withheld for
    this person on top of it decides the rest. An unrecognised or missing role
    falls back to the least privileged one rather than to everything, and a
    denial always beats a grant - taking a right away has to be reliable in a
    way that handing one out does not.
    """
    if emp is None or is_no_access(emp):
        return set()
    role = (getattr(emp, "permission_role", "") or DEFAULT_PERMISSION_ROLE).lower()
    held = set(ROLE_PERMISSIONS.get(role, ROLE_PERMISSIONS[DEFAULT_PERMISSION_ROLE]))
    held |= permission_list(getattr(emp, "extra_permissions", ""))
    held -= permission_list(getattr(emp, "denied_permissions", ""))
    if role not in HO_QS_ONLY_ROLES:
        # Ticked by hand for somebody who is not HO QS: not honoured. Opening
        # codes and orders stays with one desk however the boxes were set.
        held -= HO_QS_ONLY
    if role not in HR_ONLY_ROLES:
        held -= HR_ONLY            # the same for the people records and payroll: HR and the Master only
    return held


def employee_can(emp, permission: str) -> bool:
    return permission in permissions_for(emp)


def reads_people(emp, wanted, method) -> bool:
    """Whether somebody holding "people.view" may have this: a People screen, read and not changed."""
    return (method or "").upper() in READ_METHODS and bool(set(wanted) & PEOPLE_RIGHTS) and employee_can(emp, PEOPLE_VIEW)


def is_head_office(emp) -> bool:
    """Whether this member of staff is one of head office's people (HO QS or HO Coordinator)."""
    return (getattr(emp, "permission_role", "") or "").lower() in HEAD_OFFICE_ROLES


# HO QS approves at rank 4, above the project manager - but the paper HO QS raises (the work orders it
# opens) is prepared like a department's: it climbs from the bottom, through the project manager.
RAISING_RANK = {"ho_qs": 2}


def raising_rank(emp):
    """Where a document climbs from when this person raised it."""
    role = (getattr(emp, "permission_role", "") or DEFAULT_PERMISSION_ROLE).lower()
    return RAISING_RANK.get(role, ROLE_RANK.get(role, 1))


def role_rank(emp):
    return ROLE_RANK.get((getattr(emp, "permission_role", "") or DEFAULT_PERMISSION_ROLE).lower(), 1)
