"""Bringing an existing database up to the shape the models describe: columns added since it was created."""
import re
import sys

from sqlalchemy import inspect, text
from app.db.session import DATABASE_URL, engine


# Populated by ensure_columns(). A migration that silently did not run is
# indistinguishable from one that succeeded, so failures are recorded and
# surfaced on /api/health rather than disappearing.
MIGRATION_ERRORS = []


# Old level code -> new code, when the levels were put in hierarchy order.
LEVEL_RENUMBER = {"L8": "L4", "L4": "L5", "L9": "L6", "L5": "L7", "L6": "L8", "L10": "L9", "L11": "L10",
                  "L12": "L11", "L13": "L12", "L7": "L13"}


def migration_report():
    return list(MIGRATION_ERRORS)


# What start-up asks of the database "if it is not there yet", and the one read that says what is. Names are compared
# in lower case, as Postgres folds them.
_IF_MISSING = (
    (re.compile(r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I),
     "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()"),
    (re.compile(r"^\s*CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I),
     "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()"),
    (re.compile(r"^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+IF\s+NOT\s+EXISTS\s+(\w+)", re.I),
     "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()"),
)


class SkipWhatExists:
    """A connection that does not send `ADD COLUMN IF NOT EXISTS`, `CREATE TABLE IF NOT EXISTS` or `CREATE INDEX IF NOT
    EXISTS` for something the database already has.

    ensure_columns sends about 350 column additions, 40 table creations and 85 index creations on every start-up. Nearly
    all do nothing, but each is a round trip (a quarter of a second or more across an ocean, and the column and index ones
    take a lock on the table for the moment they run): minutes of start-up. What exists is read once for each kind, and
    only what is missing is created, exactly as before. Everything else passes straight through to the connection."""

    def __init__(self, conn):
        self._conn = conn
        self._known = {}

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def rollback(self):
        self._known = {}                     # what was created since the last commit may be undone with it
        return self._conn.rollback()

    def _have(self, kind):
        if kind not in self._known:
            try:
                rows = self._conn.execute(text(_IF_MISSING[kind][1])).fetchall()
                self._known[kind] = {tuple(c.lower() for c in row) if len(row) > 1 else row[0].lower() for row in rows}
            except Exception:
                self._conn.rollback()
                self._known = {}
                self._known[kind] = set()    # could not tell: everything is created if missing, as it always was
        return self._known[kind]

    def has_index(self, name):
        """Whether the database already has this index, from the list read once for the whole start-up."""
        return name.lower() in self._have(2)

    def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        for kind, (pattern, _query) in enumerate(_IF_MISSING):
            match = pattern.match(sql)
            if match:
                names = match.groups()
                key = tuple(n.lower() for n in names) if len(names) > 1 else names[0].lower()
                if key in self._have(kind):
                    return None
                result = self._conn.execute(statement, *args, **kwargs)
                self._known.setdefault(kind, set()).add(key)
                return result
        return self._conn.execute(statement, *args, **kwargs)


def create_missing_tables(metadata, bind):
    """metadata.create_all, asking which tables exist once rather than once per table.

    create_all checks every table on its own before creating it - about 265 round trips on every start-up, of which
    nearly all find the table there. Only the tables the database does not have are handed to it."""
    have = set(inspect(bind).get_table_names())
    missing = [t for t in metadata.sorted_tables if t.name not in have]
    if missing:
        metadata.create_all(bind=bind, tables=missing)
    return [t.name for t in missing]


ITEM_MASTER_COLUMNS = (
    # (table, column, type) - what the BOQ item master added. Additive and defaulted, safe on a live database.
    ("erp_items", "item_category", "VARCHAR DEFAULT ''"), ("erp_items", "item_subcategory", "VARCHAR DEFAULT ''"),
    ("erp_items", "specification", "VARCHAR DEFAULT ''"), ("erp_items", "purchase_rate", "FLOAT DEFAULT 0"),
    ("erp_items", "selling_rate", "FLOAT DEFAULT 0"), ("erp_items", "preferred_supplier", "VARCHAR DEFAULT ''"),
    ("erp_items", "remarks", "VARCHAR DEFAULT ''"), ("erp_items", "created_by_name", "VARCHAR DEFAULT ''"),
    ("erp_items", "updated_by_name", "VARCHAR DEFAULT ''"), ("erp_items", "updated_at", "VARCHAR DEFAULT ''"),
    ("boq_lines", "item_id", "INTEGER"),
    ("erp_items", "source_boq_id", "INTEGER"), ("erp_items", "source_boq_key", "VARCHAR DEFAULT ''"),
    # What one piece of steel counted in numbers weighs (kg); empty until somebody who knows it says - never assumed.
    ("erp_items", "weight_per_piece_kg", "NUMERIC(12,4)"),
)

SITE_RATE_COLUMNS = (
    # (table, column, type) - site-wise item pricing. A database that already had an earlier site_item_rates (finalized_rate, tax_inclusive)
    # kept that shape, since create_all never alters a table that exists, and every read of a site rate then failed on item_code.
    ("site_item_rates", "item_code", "VARCHAR DEFAULT ''"), ("site_item_rates", "site_rate", "FLOAT"),
    ("site_item_rates", "default_rate_snapshot", "FLOAT"), ("site_item_rates", "effective_date", "VARCHAR DEFAULT ''"),
    ("site_item_rates", "remarks", "TEXT DEFAULT ''"),
    # Who an employee is, for onboarding: gender and the Aadhaar, PAN and UAN numbers (all optional).
    ("employees", "gender", "VARCHAR DEFAULT ''"), ("employees", "aadhaar_no", "VARCHAR DEFAULT ''"),
    ("employees", "pan_no", "VARCHAR DEFAULT ''"), ("employees", "uan_no", "VARCHAR DEFAULT ''"),
    ("employees", "esi_no", "VARCHAR DEFAULT ''"), ("employees", "date_of_birth", "VARCHAR DEFAULT ''"),
    # Until when a salary increment holds: the day its pay review falls due.
    ("salary_revisions", "valid_until", "VARCHAR DEFAULT ''"),
)

SITE_PLAN_COLUMNS = (
    # (table, column, type) - Planning & Progress: which site diary made a progress report (so deleting the draft diary takes it back).
    ("schedule_progress", "diary_id", "INTEGER"),
    # Why an activity is late against its baseline, when no hindrance explains it.
    ("schedule_activities", "delay_reason", "VARCHAR DEFAULT ''"),
    ("schedule_activities", "delay_note", "TEXT DEFAULT ''"),
    # Who signed a site diary day off (when was already kept), for the daily progress report.
    ("site_diaries", "submitted_by_name", "VARCHAR DEFAULT ''"),
)

HR_PAYROLL_COLUMNS = (
    # (table, column, type) - payroll: added to tables that always exist.
    ("employees", "bank_ifsc", "VARCHAR DEFAULT ''"),
    ("employees", "pf_enabled", "BOOLEAN DEFAULT TRUE"), ("employees", "esi_enabled", "BOOLEAN DEFAULT TRUE"),
    ("employees", "pt_enabled", "BOOLEAN DEFAULT TRUE"), ("employees", "pt_state", "VARCHAR DEFAULT 'TS'"),
    ("employees", "probation_end_date", "VARCHAR"), ("employees", "contract_end_date", "VARCHAR"),
    ("payslips", "working_days", "FLOAT DEFAULT 0"), ("payslips", "lop_days", "FLOAT DEFAULT 0"),
    ("payslips", "paid_days", "FLOAT DEFAULT 0"), ("payslips", "professional_tax", "FLOAT DEFAULT 0"),
    ("payslips", "employer_pf", "FLOAT DEFAULT 0"), ("payslips", "employer_epf", "FLOAT DEFAULT 0"),
    ("payslips", "employer_eps", "FLOAT DEFAULT 0"), ("payslips", "employer_esi", "FLOAT DEFAULT 0"),
    # A salary advance recovered on the payslip, and the adjustment receipt written for it on release.
    ("payslips", "advance_recovery", "FLOAT DEFAULT 0"), ("payslips", "advance_entry_id", "INTEGER"),
    # Expense claims paid with the salary: the reimbursement on the payslip, and the claim's link to it.
    ("payslips", "reimbursement", "FLOAT DEFAULT 0"),
    # The tax was typed by HR, so working the payslip out again leaves it alone.
    ("payslips", "tax_typed", "BOOLEAN DEFAULT FALSE"),
    # The wage PF was worked on.
    ("payslips", "pf_wage", "FLOAT DEFAULT 0"),
    # The paid days were corrected by HR, so counting the month again leaves the correction standing.
    ("payslips", "days_typed", "BOOLEAN DEFAULT FALSE"),
    ("expense_claims", "pay_with_salary", "BOOLEAN DEFAULT FALSE"), ("expense_claims", "payslip_id", "INTEGER"),
    ("expense_claims", "salary_amount", "FLOAT DEFAULT 0"), ("expense_claims", "salary_entry_id", "INTEGER"),
    ("attendance_settings", "late_threshold", "INTEGER DEFAULT 3"),
    ("attendance_settings", "late_penalty_lop", "FLOAT DEFAULT 0.5"),
    ("attendance_settings", "auto_email_on_approval", "BOOLEAN DEFAULT FALSE"),
    # Steel past the BBS allowance, approved.
    ("store_issue", "steel_override_by", "VARCHAR DEFAULT ''"), ("store_issue", "steel_override_note", "VARCHAR DEFAULT ''"),
    # Job Lock: a project frozen by the Master.
    ("jobs", "is_locked", "BOOLEAN DEFAULT FALSE"), ("jobs", "locked_at", "VARCHAR DEFAULT ''"),
    ("jobs", "locked_by_name", "VARCHAR DEFAULT ''"), ("jobs", "lock_reason", "VARCHAR DEFAULT ''"),
    # Site Lock (attendance).
    ("attendance_settings", "job_lock", "BOOLEAN DEFAULT TRUE"), ("attendance_settings", "max_gps_accuracy", "FLOAT DEFAULT 150"),
    ("attendance", "location_accuracy", "FLOAT DEFAULT 0"), ("attendance", "device_id", "VARCHAR DEFAULT ''"),
    ("attendance", "location_flag", "VARCHAR DEFAULT ''"), ("employees", "job_lock_exempt", "BOOLEAN DEFAULT FALSE"),
    ("employees", "is_master", "BOOLEAN DEFAULT FALSE"),
    # MSME (Udyam) suppliers and contractors.
    ("suppliers", "msme_type", "VARCHAR DEFAULT ''"), ("suppliers", "udyam_no", "VARCHAR DEFAULT ''"),
    ("contractors", "msme_type", "VARCHAR DEFAULT ''"), ("contractors", "udyam_no", "VARCHAR DEFAULT ''"),
    # Attendance from the biometric machines.
    ("employees", "biometric_id", "VARCHAR DEFAULT ''"),
    ("biometric_punches", "employee_name", "VARCHAR DEFAULT ''"),
    ("biometric_punches", "device_number", "VARCHAR DEFAULT ''"),
    ("biometric_devices", "serial", "VARCHAR DEFAULT ''"),
    ("biometric_devices", "direction", "VARCHAR DEFAULT ''"),
    ("biometric_devices", "last_push_at", "VARCHAR DEFAULT ''"),
    ("biometric_devices", "office_ping", "VARCHAR DEFAULT ''"),
    # Device-locked clock-in: the passkey user handle, and whether only a signed punch counts.
    ("employees", "webauthn_user_handle", "VARCHAR DEFAULT ''"), ("attendance_settings", "signed_clock_only", "BOOLEAN DEFAULT FALSE"),
    # Why a person is changing their phone, in their own words, for the Master to read beside the approval.
    ("employee_devices", "request_note", "VARCHAR DEFAULT ''"),
    ("employee_devices", "hardware_id", "VARCHAR DEFAULT ''"),
)

# One overtime entry per person per day. Run after any duplicates are removed, or the index cannot be built.
OVERTIME_DEDUPE = (
    "DELETE FROM overtime_logs WHERE id NOT IN (SELECT MAX(id) FROM overtime_logs GROUP BY employee_id, date)"
)
OVERTIME_UNIQUE = "CREATE UNIQUE INDEX IF NOT EXISTS uq_overtime_employee_date ON overtime_logs (employee_id, date)"

STORE_OUTWARD_COLUMNS = (
    # (table, column, type) - what the outward slice added to its own tables after they were first made (indents, who received the issue, the
    # recovery basis, damaged returns). create_all makes new tables but never adds a column to one that exists, so a database that already has
    # store_issue needs these. Additive and defaulted, safe on a live database.
    ("store_issue", "indent_id", "INTEGER"), ("store_issue", "subcontract_order_id", "INTEGER"), ("store_issue", "received_by_type", "VARCHAR DEFAULT ''"),
    ("store_issue", "received_by_employee_id", "INTEGER"), ("store_issue", "received_by_name", "VARCHAR DEFAULT ''"),
    ("store_issue_line", "indent_line_id", "INTEGER"), ("store_issue_line", "recovery_basis", "VARCHAR DEFAULT ''"), ("store_issue_line", "handling_pct", "NUMERIC(7,3) DEFAULT 0"),
    ("store_issue_return_line", "condition", "VARCHAR DEFAULT 'GOOD'"), ("store_issue_return_line", "bin_id", "INTEGER"),
    # Gate deliveries on the goods receipt: received before their purchase order, linked to it later.
    ("store_grn", "gate_delivery", "INTEGER DEFAULT 0"), ("store_grn", "driver_remarks", "VARCHAR DEFAULT ''"), ("store_grn", "linked_at", "TIMESTAMP"),
    ("store_grn", "linked_by_name", "VARCHAR DEFAULT ''"), ("store_grn", "price_variance", "NUMERIC(18,2) DEFAULT 0"),
    # Shelf life: the dates on a receipt line, and the batch an issue took.
    ("store_item_settings", "barcode", "VARCHAR DEFAULT ''"),
    ("store_grn_line", "manufacturing_date", "DATE"), ("store_grn_line", "expiry_date", "DATE"), ("store_issue_line", "batch_no", "VARCHAR DEFAULT ''"),
    # Landed cost on a receipt, the debit note on a purchase return, who raised a write-off, and the stock item a purchase-order line is for.
    ("store_grn", "charges", "TEXT DEFAULT '[]'"), ("store_grn", "charges_total", "NUMERIC(18,2) DEFAULT 0"),
    ("store_grn_line", "charges_share", "NUMERIC(18,2) DEFAULT 0"), ("store_grn_line", "landed_rate", "NUMERIC(18,4)"),
    ("store_purchase_return", "debit_value", "NUMERIC(18,2) DEFAULT 0"), ("store_purchase_return", "tax_value", "NUMERIC(18,2) DEFAULT 0"),
    ("store_purchase_return_line", "rate", "NUMERIC(18,4) DEFAULT 0"), ("store_purchase_return_line", "value", "NUMERIC(18,2) DEFAULT 0"),
    ("store_purchase_return_line", "tax_pct", "NUMERIC(7,3) DEFAULT 0"), ("store_purchase_return_line", "tax_value", "NUMERIC(18,2) DEFAULT 0"),
    ("store_writeoff_request", "requested_by_id", "INTEGER"), ("purchase_order_line_items", "item_id", "INTEGER"),
    # The thread from an indent to its enquiry and order: what each enquiry line and order line was raised for.
    ("rfq_lines", "indent_line_id", "INTEGER"), ("purchase_order_line_items", "rfq_line_id", "INTEGER"),
    ("purchase_order_line_items", "indent_line_id", "INTEGER"),
    # Document control: the drawing an RFI is about, what kind of submittal it is, who received a transmittal and when.
    ("doc_control", "drawing_id", "INTEGER"), ("doc_control", "submittal_type", "VARCHAR DEFAULT ''"),
    ("doc_control", "received_by", "VARCHAR DEFAULT ''"), ("doc_control", "received_on", "VARCHAR DEFAULT ''"),
    # A purchase order checked against the budget and past prices: the BOQ item a line buys for, and what the check found.
    ("purchase_order_line_items", "boq_key", "VARCHAR DEFAULT ''"), ("purchase_orders", "budget_reason", "TEXT DEFAULT ''"),
    ("purchase_orders", "rate_flags", "TEXT DEFAULT ''"),
    # Rate contracts held together under a number, and the expiry notices given.
    ("rate_contracts", "contract_no", "VARCHAR DEFAULT ''"), ("rate_contracts", "reminded_30", "INTEGER DEFAULT 0"),
    ("rate_contracts", "reminded_7", "INTEGER DEFAULT 0"),
    ("purchase_orders", "late_chased_on", "VARCHAR DEFAULT ''"), ("purchase_orders", "late_chases", "INTEGER DEFAULT 0"),
    # Suppliers chased for their quotes: when they are due, where the links point, who opened it, and what was sent.
    ("rfqs", "quotes_due", "VARCHAR DEFAULT ''"), ("rfqs", "link_base", "VARCHAR DEFAULT ''"), ("rfqs", "l1_sent_at", "VARCHAR DEFAULT ''"),
    ("rfqs", "created_by_id", "INTEGER"), ("rfq_invites", "emailed_at", "VARCHAR DEFAULT ''"), ("rfq_invites", "reminded_on", "VARCHAR DEFAULT ''"),
    ("rfq_invites", "reminders", "INTEGER DEFAULT 0"),
    # MSME status as the supplier gave it on the enquiry reply form.
    ("rfq_invites", "msme_type", "VARCHAR DEFAULT ''"), ("rfq_invites", "udyam_no", "VARCHAR DEFAULT ''"),
    # NCRs, incidents and permits: an owner on the staff, reminded daily as each falls due (services/follow_up.py).
    ("qc_ncrs", "owner_id", "INTEGER"), ("qc_ncrs", "reminded_on", "VARCHAR DEFAULT ''"), ("qc_ncrs", "overdue_told", "INTEGER DEFAULT 0"),
    ("safety_incidents", "owner_id", "INTEGER"), ("safety_incidents", "due_date", "VARCHAR DEFAULT ''"),
    ("safety_incidents", "reminded_on", "VARCHAR DEFAULT ''"), ("safety_incidents", "overdue_told", "INTEGER DEFAULT 0"),
    ("work_permits", "owner_id", "INTEGER"), ("work_permits", "reminded_on", "VARCHAR DEFAULT ''"), ("work_permits", "overdue_told", "INTEGER DEFAULT 0"),
)

SUBCONTRACT_CONTROL_COLUMNS = (
    # (table, column, Postgres type, SQLite type) - closing orders out, liquidated damages, the bank guarantee
    # register, retention releases that need a second signature, and who set a budget. All additive and defaulted.
    ("subcontract_orders", "bank_guarantee_number", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "bank_guarantee_bank", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "bank_guarantee_returned_at", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "ld_percent_per_week", "DOUBLE PRECISION DEFAULT 0", "FLOAT DEFAULT 0"),
    ("subcontract_orders", "ld_cap_percent", "DOUBLE PRECISION DEFAULT 0", "FLOAT DEFAULT 0"),
    ("subcontract_orders", "actual_completion_date", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "closed_at", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "closed_by_name", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("subcontract_orders", "close_reason", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("project_budgets", "set_by_name", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("project_budgets", "confirmed", "BOOLEAN DEFAULT TRUE", "BOOLEAN DEFAULT 1"),
    ("project_budgets", "confirmed_by_name", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("sub_bills", "ld_amount", "DOUBLE PRECISION DEFAULT 0", "FLOAT DEFAULT 0"),
    ("sub_bills", "ld_note", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("sub_bills", "ld_set_by_hand", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
    ("sub_bills", "override_note", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("sub_bills", "store_material", "DOUBLE PRECISION DEFAULT 0", "FLOAT DEFAULT 0"),
    ("retention_releases", "raised_by", "INTEGER", "INTEGER"),
    ("retention_releases", "certified_by_name", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("retention_releases", "certified_at", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("retention_releases", "override_note", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    # The end of the defects period stated on a client release, and whether a project's retention was stated at all.
    ("retention_releases", "dlp_ends", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
    ("jobs", "retention_stated", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
)

BILL_GST_COLUMNS = (
    # (table, column, Postgres type, SQLite type) - a supplier bill's own tax split (NULL until it is saved with one),
    # whether its input credit may be taken and whether it is under reverse charge; and when an e-way bill was
    # generated, to the minute, for the portal's 24-hour cancellation window.
    ("bills", "cgst", "DOUBLE PRECISION", "FLOAT"),
    ("bills", "sgst", "DOUBLE PRECISION", "FLOAT"),
    ("bills", "igst", "DOUBLE PRECISION", "FLOAT"),
    ("bills", "itc_eligible", "BOOLEAN DEFAULT TRUE", "BOOLEAN DEFAULT 1"),
    # A drawing ever released Good for construction stays on the register.
    ("drawings", "ever_gfc", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
    ("purchase_orders", "over_budget", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
    ("bills", "reverse_charge", "BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
    ("eway_bills", "ewb_generated_at", "TEXT DEFAULT ''", "TEXT DEFAULT ''"),
)

ACCOUNTS_COLUMNS = (
    # (table, column, type) - the accounts vouchers: an expense or sundry receipt's head, and the other leg of a transfer.
    ("money_entries", "head", "VARCHAR DEFAULT ''"), ("money_entries", "pair_id", "INTEGER"),
    # A plant expense's or a formwork hire's payment made in Accounts, on the supplier bill it was brought in on.
    ("plant_expense_payments", "bill_id", "INTEGER"), ("formwork_payments", "bill_id", "INTEGER"),
    # A payment request raised by one of the Master's colleagues, who may not then approve it themselves.
    ("payment_requests", "requested_by_member", "INTEGER"),
    # A site's cash box: its site, who holds it, and its float.
    ("bank_accounts", "job_id", "INTEGER"), ("bank_accounts", "custodian_id", "INTEGER"),
    ("bank_accounts", "imprest_amount", "FLOAT DEFAULT 0"),
    # Bank reconciliation: when the bank moved it, and the statement line it was matched to.
    ("money_entries", "cleared_on", "VARCHAR DEFAULT ''"), ("money_entries", "statement_line_id", "INTEGER"),
    # An expense voucher's tax selection (taxable / non_taxable) and, for a taxable one, local / non_local.
    ("money_entries", "tax", "VARCHAR DEFAULT ''"), ("money_entries", "supply", "VARCHAR DEFAULT ''"),
    ("payment_requests", "tax", "VARCHAR DEFAULT ''"), ("payment_requests", "supply", "VARCHAR DEFAULT ''"),
    ("money_entries", "supply_state", "VARCHAR DEFAULT ''"), ("payment_requests", "supply_state", "VARCHAR DEFAULT ''"),
    ("money_entries", "gst_rate", "FLOAT DEFAULT 0"), ("payment_requests", "gst_rate", "FLOAT DEFAULT 0"),
    ("recurring_payments", "tax", "VARCHAR DEFAULT ''"), ("recurring_payments", "supply", "VARCHAR DEFAULT ''"),
    ("recurring_payments", "supply_state", "VARCHAR DEFAULT ''"), ("recurring_payments", "gst_rate", "FLOAT DEFAULT 0"),
    ("recurring_payments", "payee_bank", "VARCHAR DEFAULT ''"), ("recurring_payments", "payee_account", "VARCHAR DEFAULT ''"),
    ("recurring_payments", "payee_ifsc", "VARCHAR DEFAULT ''"),
    ("money_entries", "payee_bank", "VARCHAR DEFAULT ''"), ("money_entries", "payee_account", "VARCHAR DEFAULT ''"), ("money_entries", "payee_ifsc", "VARCHAR DEFAULT ''"),
    # A sub contractor work order priced above the budget: the reason given when it was sent, for its approvers only.
    ("subcontract_orders", "over_budget_reason", "TEXT DEFAULT ''"),
    ("contractors", "details_changed_by", "INTEGER"),
    ("contractors", "details_changers", "VARCHAR DEFAULT ''"),
    ("payment_requests", "payee_bank", "VARCHAR DEFAULT ''"), ("payment_requests", "payee_account", "VARCHAR DEFAULT ''"), ("payment_requests", "payee_ifsc", "VARCHAR DEFAULT ''"),
    # A site expense entered by the Master or a colleague of theirs, who may not then approve it.
    ("site_cash_expenses", "submitted_by_master", "BOOLEAN DEFAULT FALSE"),
    ("site_cash_expenses", "submitted_by_member", "INTEGER"),
    # A supplier bill drawn from a goods receipt, and the receipt line each of its lines bills (signed: minus for the Hub).
    ("bills", "grn_id", "INTEGER"), ("bill_line_items", "grn_line_id", "INTEGER"),
    # When a cross-charge adjustment was reversed: the date its reversing journal carries in Tally (empty until it is).
    ("store_cross_charge", "reversed_on", "TIMESTAMP"),
)

# (table, column, type) - a project shown on the company website, and what its public card says.
WEBSITE_COLUMNS = (
    # The project's working hours, from and to (HH:MM).
    ("jobs", "timing_from", "VARCHAR DEFAULT ''"), ("jobs", "timing_to", "VARCHAR DEFAULT ''"),
    ("jobs", "show_on_website", "BOOLEAN DEFAULT FALSE"), ("jobs", "website_sector", "VARCHAR DEFAULT ''"),
    ("jobs", "website_location", "VARCHAR DEFAULT ''"), ("jobs", "website_scope", "TEXT DEFAULT ''"),
    # The experience an opening on the careers page asks for.
    ("job_requisitions", "experience", "VARCHAR DEFAULT ''"),
    # The budget's own wastage % on a material item; the store's norm, where one is set, is used instead of it.
    ("boq_budget_items", "wastage_percent", "FLOAT DEFAULT 0"),
    # A project's budget on its way to approval: HO QS sends it, then the HO Coordinator, the Master and the MD.
    ("boq_budgets", "status", "VARCHAR DEFAULT ''"), ("boq_budgets", "submitted_by", "INTEGER"),
    ("boq_budgets", "submitted_by_name", "VARCHAR DEFAULT ''"), ("boq_budgets", "submitted_at", "VARCHAR DEFAULT ''"),
    ("boq_budgets", "sent_note", "TEXT DEFAULT ''"), ("boq_budgets", "sent_cost", "FLOAT DEFAULT 0"),
    ("boq_budgets", "sent_lines", "INTEGER DEFAULT 0"), ("boq_budgets", "sent_of_lines", "INTEGER DEFAULT 0"),
    ("boq_budgets", "sent_back_by_name", "VARCHAR DEFAULT ''"), ("boq_budgets", "sent_back_at", "VARCHAR DEFAULT ''"),
    ("boq_budgets", "sent_back_reason", "TEXT DEFAULT ''"), ("boq_budgets", "approved_by_name", "VARCHAR DEFAULT ''"),
    ("boq_budgets", "approved_at", "VARCHAR DEFAULT ''"), ("boq_budgets", "approved_cost", "FLOAT DEFAULT 0"),
    ("boq_budgets", "approved_lines", "INTEGER DEFAULT 0"), ("boq_budgets", "changed_by_name", "VARCHAR DEFAULT ''"),
    ("boq_budgets", "changed_at", "VARCHAR DEFAULT ''"),
    # A reorder alert's lifecycle: its figures at the last check, the indent or enquiry raised for it, and its earlier episodes.
    ("store_reorder_alert", "status", "VARCHAR DEFAULT 'OPEN'"), ("store_reorder_alert", "project_id", "INTEGER"),
    ("store_reorder_alert", "on_hand", "NUMERIC(18,3)"), ("store_reorder_alert", "available", "NUMERIC(18,3)"),
    ("store_reorder_alert", "reorder_level", "NUMERIC(18,3)"), ("store_reorder_alert", "target_level", "NUMERIC(18,3)"),
    ("store_reorder_alert", "suggested_qty", "NUMERIC(18,3)"), ("store_reorder_alert", "suggest_basis", "VARCHAR DEFAULT ''"),
    ("store_reorder_alert", "last_checked_at", "TIMESTAMP"), ("store_reorder_alert", "resolved_qty", "NUMERIC(18,3)"),
    ("store_reorder_alert", "times_raised", "INTEGER DEFAULT 1"), ("store_reorder_alert", "action", "VARCHAR DEFAULT ''"),
    ("store_reorder_alert", "action_doc_id", "INTEGER"), ("store_reorder_alert", "action_ref", "VARCHAR DEFAULT ''"),
    ("store_reorder_alert", "action_qty", "NUMERIC(18,3)"), ("store_reorder_alert", "action_by", "VARCHAR DEFAULT ''"),
    ("store_reorder_alert", "action_at", "TIMESTAMP"), ("store_reorder_alert", "action_key", "VARCHAR DEFAULT ''"),
    ("store_reorder_alert", "history", "TEXT DEFAULT '[]'"),
)

QUALITY_COLUMNS = (
    ("rfq_quotes", "source", "VARCHAR DEFAULT ''"),
    # (table, column, Postgres type, SQLite type) - what the quality module grew after it was first created.
    ("qc_inspections", "building", "VARCHAR DEFAULT ''"), ("qc_inspections", "floor_area", "VARCHAR DEFAULT ''"),
    ("qc_inspections", "work_activity", "VARCHAR DEFAULT ''"), ("qc_inspections", "assigned_to", "VARCHAR DEFAULT ''"),
    ("qc_inspections", "measurements", "TEXT DEFAULT ''"), ("qc_inspections", "approval_status", "VARCHAR DEFAULT ''"),
    ("qc_inspections", "submitted_by", "VARCHAR DEFAULT ''"), ("qc_inspections", "submitted_on", "VARCHAR DEFAULT ''"),
    ("qc_inspections", "approved_by", "VARCHAR DEFAULT ''"), ("qc_inspections", "approved_on", "VARCHAR DEFAULT ''"),
    ("qc_inspections", "return_note", "TEXT DEFAULT ''"), ("qc_inspections", "reinspection_of", "INTEGER"),
    ("qc_cube_sets", "pour_ref", "VARCHAR DEFAULT ''"), ("qc_cube_sets", "cube_ids", "VARCHAR DEFAULT ''"),
    ("qc_cube_sets", "test_ages", "VARCHAR DEFAULT ''"), ("qc_cube_sets", "acceptance", "VARCHAR DEFAULT ''"),
    ("qc_cube_sets", "acceptance_note", "TEXT DEFAULT ''"), ("qc_cube_sets", "accepted_by", "VARCHAR DEFAULT ''"),
    ("qc_cube_sets", "accepted_on", "VARCHAR DEFAULT ''"), ("qc_cube_sets", "reviewed_results", "INTEGER DEFAULT 0"),
    ("qc_cube_results", "remarks", "TEXT DEFAULT ''"), ("qc_cube_results", "flagged", "BOOLEAN DEFAULT FALSE"),
    ("qc_cube_results", "evaluation", "VARCHAR DEFAULT ''"), ("qc_cube_results", "criteria_min", "FLOAT DEFAULT 0"),
    ("qc_cube_results", "criteria_single", "FLOAT DEFAULT 0"), ("qc_cube_results", "criteria_ref", "VARCHAR DEFAULT ''"),
    ("qc_ncrs", "source_ref", "VARCHAR DEFAULT ''"), ("qc_ncrs", "root_cause", "TEXT DEFAULT ''"),
    ("qc_ncrs", "assigned_by", "VARCHAR DEFAULT ''"), ("qc_ncrs", "assigned_on", "VARCHAR DEFAULT ''"),
    ("qc_ncrs", "corrective_done", "TEXT DEFAULT ''"), ("qc_ncrs", "corrective_on", "VARCHAR DEFAULT ''"),
    ("qc_ncrs", "verification_result", "VARCHAR DEFAULT ''"), ("qc_ncrs", "verification_note", "TEXT DEFAULT ''"),
    ("qc_ncrs", "verified_by", "VARCHAR DEFAULT ''"), ("qc_ncrs", "verified_on", "VARCHAR DEFAULT ''"),
    ("qc_ncrs", "reinspection_ref", "VARCHAR DEFAULT ''"),
    # Project chat
    ("project_threads", "description", "TEXT DEFAULT ''"), ("project_threads", "category", "VARCHAR DEFAULT 'General'"),
    ("project_threads", "priority", "VARCHAR DEFAULT 'Normal'"), ("project_threads", "members", "VARCHAR DEFAULT ''"),
    ("project_threads", "link_type", "VARCHAR DEFAULT ''"), ("project_threads", "link_ref", "VARCHAR DEFAULT ''"),
    ("project_threads", "link_id", "INTEGER"),
    ("schedule_activities", "assigned_to_id", "INTEGER"),
    # Equipment & Plant
    ("assets", "condition", "VARCHAR DEFAULT 'Good'"),
    ("assets", "location_type", "VARCHAR DEFAULT ''"),
    ("assets", "is_archived", "BOOLEAN DEFAULT FALSE"),
    ("assets", "service_interval_type", "VARCHAR DEFAULT ''"),
    ("assets", "reminder_meter", "FLOAT"),
    ("assets", "reminder_days", "INTEGER"),
    ("assets", "next_service_meter", "FLOAT"),
    ("assets", "next_service_on", "VARCHAR DEFAULT ''"),
    ("asset_logs", "employee_id", "INTEGER"),
    ("asset_logs", "shift", "VARCHAR DEFAULT ''"),
    ("asset_logs", "start_time", "VARCHAR DEFAULT ''"),
    ("asset_logs", "end_time", "VARCHAR DEFAULT ''"),
    ("asset_logs", "break_minutes", "INTEGER DEFAULT 0"),
    ("asset_logs", "opening_meter", "FLOAT"),
    ("asset_logs", "closing_meter", "FLOAT"),
    ("asset_logs", "breakdown_hours", "FLOAT DEFAULT 0"),
    ("asset_logs", "attendance_hours", "FLOAT DEFAULT 0"),
    ("asset_logs", "regular_hours", "FLOAT DEFAULT 0"),
    ("asset_logs", "overtime_hours", "FLOAT DEFAULT 0"),
    ("asset_logs", "approval_status", "VARCHAR DEFAULT ''"),
    ("asset_logs", "approved_by", "VARCHAR DEFAULT ''"),
    ("asset_logs", "approved_on", "VARCHAR DEFAULT ''"),
    ("asset_logs", "supervisor_remarks", "VARCHAR DEFAULT ''"),
    ("asset_services", "number", "VARCHAR DEFAULT ''"),
    ("asset_services", "priority", "VARCHAR DEFAULT 'Normal'"),
    ("asset_services", "status", "VARCHAR DEFAULT 'Completed'"),
    ("asset_services", "reported_on", "VARCHAR DEFAULT ''"),
    ("asset_services", "scheduled_on", "VARCHAR DEFAULT ''"),
    ("asset_services", "completed_on", "VARCHAR DEFAULT ''"),
    ("asset_services", "mechanic", "VARCHAR DEFAULT ''"),
    ("asset_services", "parts_used", "TEXT DEFAULT ''"),
    ("asset_services", "downtime_start", "VARCHAR DEFAULT ''"),
    ("asset_services", "downtime_end", "VARCHAR DEFAULT ''"),
    ("asset_services", "work_performed", "TEXT DEFAULT ''"),
    ("asset_services", "invoice_no", "VARCHAR DEFAULT ''"),
    ("asset_services", "next_service_on", "VARCHAR DEFAULT ''"),
    ("asset_services", "next_service_meter", "FLOAT"),
    ("asset_services", "approval_status", "VARCHAR DEFAULT ''"),
    ("asset_services", "approved_by", "VARCHAR DEFAULT ''"),
    ("schedule_activities", "status", "VARCHAR DEFAULT ''"), ("schedule_activities", "notes", "TEXT DEFAULT ''"),
    ("project_messages", "parent_id", "INTEGER"), ("project_messages", "edited_at", "VARCHAR DEFAULT ''"),
    # The programme (Planning & Progress, the Excel-style schedule)
    ("schedule_activities", "parent_id", "INTEGER"), ("schedule_activities", "description", "TEXT DEFAULT ''"),
    ("schedule_activities", "boq_ref", "VARCHAR DEFAULT ''"), ("schedule_activities", "uom", "VARCHAR DEFAULT ''"),
    ("schedule_activities", "quantity", "FLOAT DEFAULT 0"), ("schedule_activities", "rate", "FLOAT DEFAULT 0"),
    ("schedule_activities", "amount", "FLOAT DEFAULT 0"), ("schedule_activities", "labour_required", "FLOAT DEFAULT 0"),
    ("schedule_activities", "duration_days", "INTEGER"), ("schedule_activities", "not_before", "VARCHAR DEFAULT ''"),
    ("schedule_activities", "productivity", "BOOLEAN DEFAULT FALSE"),
    ("schedule_activities", "output_per_day", "FLOAT DEFAULT 0"), ("schedule_activities", "gangs", "FLOAT DEFAULT 0"),
    ("schedule_activities", "qty_done", "FLOAT DEFAULT 0"),
    ("schedule_progress", "qty_done", "FLOAT"),
    ("boq_lines", "item_no", "VARCHAR DEFAULT ''"),
    ("schedule_activities", "measured_boq_key", "VARCHAR DEFAULT ''"),
)


# A machine set up before the schedule had a type: its type is read from the intervals it already has,
# so no schedule is lost. Only rows with no type yet are touched; running it again changes nothing.
SCHEDULE_BACKFILL = (
    "UPDATE assets SET service_interval_type = CASE "
    "WHEN COALESCE(service_every, 0) > 0 AND COALESCE(service_every_days, 0) > 0 THEN 'Both' "
    "WHEN COALESCE(service_every, 0) > 0 THEN 'Meter' "
    "WHEN COALESCE(service_every_days, 0) > 0 THEN 'Days' ELSE 'None' END "
    "WHERE service_interval_type IS NULL OR service_interval_type = ''")


# A machine already on a site is on a site; one in the yard is not guessed at, it is left to be said.
LOCATION_BACKFILL = (
    "UPDATE assets SET location_type = 'Site' "
    "WHERE current_job_id IS NOT NULL AND (location_type IS NULL OR location_type = '')")


def rename_asset_make_to_brand(conn, columns):
    """A machine's make is now its brand: the column is renamed, so every value stays.
    Runs once - after it, there is no make column to rename. serial_no is left in place,
    no longer read or written, so the numbers already entered are not lost."""
    if "make" in columns and "brand" not in columns:
        conn.execute(text("ALTER TABLE assets RENAME COLUMN make TO brand"))


def ensure_columns():
    """Add missing columns to existing tables."""
    if DATABASE_URL.startswith("sqlite"):
        return
    try:
        with engine.connect() as raw_conn:
            conn = SkipWhatExists(raw_conn)
            # line_items.name
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='line_items' AND column_name='name'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE line_items ADD COLUMN name VARCHAR DEFAULT ''"))
                conn.commit()
                print("Added 'name' column to line_items table")

            # invoices.client_id
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='invoices' AND column_name='client_id'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE invoices ADD COLUMN client_id INTEGER"))
                conn.commit()
                print("Added 'client_id' column to invoices table")

            # settings.client_id
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='settings' AND column_name='client_id'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE settings ADD COLUMN client_id INTEGER"))
                conn.commit()
                print("Added 'client_id' column to settings table")

            # contacts.client_id
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='contacts' AND column_name='client_id'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE contacts ADD COLUMN client_id INTEGER"))
                conn.commit()
                print("Added 'client_id' column to contacts table")

            # invoices.tracking_id
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='invoices' AND column_name='tracking_id'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE invoices ADD COLUMN tracking_id VARCHAR"))
                conn.commit()
                print("Added 'tracking_id' column to invoices table")

            # invoices.open_count
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='invoices' AND column_name='open_count'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE invoices ADD COLUMN open_count INTEGER DEFAULT 0"))
                conn.commit()
                print("Added 'open_count' column to invoices table")

            # invoices.last_opened
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='invoices' AND column_name='last_opened'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE invoices ADD COLUMN last_opened VARCHAR DEFAULT ''"))
                conn.commit()
                print("Added 'last_opened' column to invoices table")

            # invoices.currency
            result = conn.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name='invoices' AND column_name='currency'"))
            if not result.fetchone():
                conn.execute(text("ALTER TABLE invoices ADD COLUMN currency VARCHAR DEFAULT ''"))
                conn.commit()
                print("Added 'currency' column to invoices table")

            # Backfill tracking_ids for existing invoices (single query, no SQL injection)
            try:
                conn.execute(text("UPDATE invoices SET tracking_id = gen_random_uuid()::text WHERE tracking_id IS NULL OR tracking_id = ''"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 1: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Make settings.key non-unique (now per-client)
            try:
                # indisprimary excludes settings_pkey. It is a unique index
                # whose name contains "key", so a name match alone selected
                # it - and Postgres refuses to drop the index behind a
                # constraint, which aborted the whole migration transaction.
                result = conn.execute(text("""
                    SELECT i.indexname FROM pg_indexes i
                    JOIN pg_class c ON c.relname = i.indexname
                    JOIN pg_index x ON x.indexrelid = c.oid
                    WHERE i.tablename = :tname
                      AND i.indexdef LIKE '%UNIQUE%'
                      AND i.indexdef LIKE '%(key)%'
                      AND NOT x.indisprimary
                """), {"tname": "settings"})
                for row in result.fetchall():
                    conn.execute(text(f"DROP INDEX IF EXISTS {row[0]}"))
                    conn.commit()
                    print(f"Dropped unique index on settings.key: {row[0]}")
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 2: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass
            try:
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_settings_key ON settings (key)"))
                conn.commit()
                print("Created non-unique index ix_settings_key")
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 3: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Drop old global unique constraint on invoices.number (now per-client unique)
            try:
                result = conn.execute(text("SELECT indexname FROM pg_indexes WHERE tablename = :tname"), {"tname": "invoices"})
                for row in result.fetchall():
                    idx_name = row[0]
                    if "number" in idx_name and idx_name != "uq_client_invoice_number":
                        conn.execute(text(f"DROP INDEX IF EXISTS {idx_name}"))
                        conn.commit()
                        print(f"Dropped old index: {idx_name}")
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 4: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Add composite unique constraint (client_id, number) if not exists.
            # Checked first rather than caught afterwards: the constraint
            # already being there is the migration having worked, not a
            # problem, and reporting it as a warning on every boot teaches
            # people to ignore the warnings that do matter.
            try:
                already = conn.execute(text(
                    "SELECT 1 FROM pg_constraint WHERE conname = :c"),
                    {"c": "uq_client_invoice_number"}).first()
                if not already:
                    conn.execute(text("ALTER TABLE invoices ADD CONSTRAINT uq_client_invoice_number UNIQUE (client_id, number)"))
                    conn.commit()
                    print("Added composite unique constraint (client_id, number)")
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 5: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Create performance indexes on foreign keys (safe to run multiple times)
            idx_statements = [
                "CREATE INDEX IF NOT EXISTS ix_invoices_client_id ON invoices (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_invoices_status ON invoices (status)",
                "CREATE INDEX IF NOT EXISTS ix_line_items_invoice_id ON line_items (invoice_id)",
                "CREATE INDEX IF NOT EXISTS ix_contacts_client_id ON contacts (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_settings_client_id ON settings (client_id)",
            ]
            for stmt in idx_statements:
                try:
                    conn.execute(text(stmt))
                except Exception:
                    MIGRATION_ERRORS.append(f"migration step 6: {sys.exc_info()[1]}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            conn.commit()

            # Create HR tables if they don't exist
            hr_tables = [
                """CREATE TABLE IF NOT EXISTS departments (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id),
                    name VARCHAR NOT NULL,
                    description VARCHAR DEFAULT '',
                    created_at VARCHAR DEFAULT ''
                )""",
                """CREATE TABLE IF NOT EXISTS employees (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id),
                    department_id INTEGER REFERENCES departments(id),
                    reports_to INTEGER REFERENCES employees(id),
                    employee_id VARCHAR DEFAULT '',
                    first_name VARCHAR NOT NULL,
                    last_name VARCHAR NOT NULL,
                    email VARCHAR NOT NULL,
                    phone VARCHAR DEFAULT '',
                    address VARCHAR DEFAULT '',
                    job_title VARCHAR DEFAULT '',
                    role VARCHAR DEFAULT 'employee',
                    employment_type VARCHAR DEFAULT 'full_time',
                    pay_frequency VARCHAR DEFAULT 'monthly',
                    salary DOUBLE PRECISION DEFAULT 0,
                    hourly_rate DOUBLE PRECISION DEFAULT 0,
                    tax_rate DOUBLE PRECISION DEFAULT 0,
                    deductions DOUBLE PRECISION DEFAULT 0,
                    allowances DOUBLE PRECISION DEFAULT 0,
                    bonus DOUBLE PRECISION DEFAULT 0,
                    bank_name VARCHAR DEFAULT '',
                    bank_account VARCHAR DEFAULT '',
                    tax_id VARCHAR DEFAULT '',
                    emergency_contact VARCHAR DEFAULT '',
                    emergency_phone VARCHAR DEFAULT '',
                    start_date VARCHAR DEFAULT '',
                    end_date VARCHAR DEFAULT '',
                    status VARCHAR DEFAULT 'active',
                    onboarding_complete BOOLEAN DEFAULT FALSE,
                    offboarding_complete BOOLEAN DEFAULT FALSE,
                    created_at VARCHAR DEFAULT ''
                )""",
                """CREATE TABLE IF NOT EXISTS payslips (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id),
                    employee_id INTEGER REFERENCES employees(id) NOT NULL,
                    number VARCHAR,
                    period_start VARCHAR DEFAULT '',
                    period_end VARCHAR DEFAULT '',
                    pay_date VARCHAR DEFAULT '',
                    hours_worked DOUBLE PRECISION DEFAULT 0,
                    overtime_hours DOUBLE PRECISION DEFAULT 0,
                    overtime_rate DOUBLE PRECISION DEFAULT 0,
                    basic_salary DOUBLE PRECISION DEFAULT 0,
                    overtime_pay DOUBLE PRECISION DEFAULT 0,
                    bonus DOUBLE PRECISION DEFAULT 0,
                    allowances DOUBLE PRECISION DEFAULT 0,
                    gross_pay DOUBLE PRECISION DEFAULT 0,
                    tax_amount DOUBLE PRECISION DEFAULT 0,
                    insurance DOUBLE PRECISION DEFAULT 0,
                    retirement DOUBLE PRECISION DEFAULT 0,
                    other_deductions DOUBLE PRECISION DEFAULT 0,
                    total_deductions DOUBLE PRECISION DEFAULT 0,
                    net_pay DOUBLE PRECISION DEFAULT 0,
                    status VARCHAR DEFAULT 'Draft',
                    sent VARCHAR DEFAULT '',
                    notes VARCHAR DEFAULT '',
                    tracking_id VARCHAR,
                    open_count INTEGER DEFAULT 0,
                    last_opened VARCHAR DEFAULT '',
                    created_at VARCHAR DEFAULT '',
                    UNIQUE(client_id, number)
                )""",
                """CREATE TABLE IF NOT EXISTS onboarding_items (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id),
                    employee_id INTEGER REFERENCES employees(id) NOT NULL,
                    title VARCHAR NOT NULL,
                    description VARCHAR DEFAULT '',
                    category VARCHAR DEFAULT 'general',
                    is_completed BOOLEAN DEFAULT FALSE,
                    completed_at VARCHAR DEFAULT '',
                    assigned_to VARCHAR DEFAULT '',
                    due_date VARCHAR DEFAULT ''
                )""",
                """CREATE TABLE IF NOT EXISTS attendance (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id),
                    employee_id INTEGER REFERENCES employees(id) NOT NULL,
                    date VARCHAR NOT NULL,
                    clock_in VARCHAR DEFAULT '',
                    clock_out VARCHAR DEFAULT '',
                    total_hours FLOAT DEFAULT 0.0,
                    status VARCHAR DEFAULT 'present',
                    check_type VARCHAR DEFAULT 'manual',
                    ip_address VARCHAR DEFAULT '',
                    device_info VARCHAR DEFAULT '',
                    location_lat FLOAT DEFAULT 0.0,
                    location_lng FLOAT DEFAULT 0.0,
                    location_label VARCHAR DEFAULT '',
                    break_minutes FLOAT DEFAULT 0.0,
                    overtime_hours FLOAT DEFAULT 0.0,
                    notes VARCHAR DEFAULT '',
                    created_at VARCHAR DEFAULT ''
                )""",
                """CREATE TABLE IF NOT EXISTS attendance_settings (
                    id SERIAL PRIMARY KEY,
                    client_id INTEGER REFERENCES clients(id) UNIQUE,
                    office_name VARCHAR DEFAULT 'Head Office',
                    office_lat FLOAT DEFAULT 0.0,
                    office_lng FLOAT DEFAULT 0.0,
                    geofence_radius FLOAT DEFAULT 200.0,
                    work_start VARCHAR DEFAULT '09:00',
                    work_end VARCHAR DEFAULT '17:30',
                    grace_minutes FLOAT DEFAULT 15.0,
                    auto_clockout_hours FLOAT DEFAULT 10.0,
                    max_overtime_hours FLOAT DEFAULT 4.0,
                    allow_remote BOOLEAN DEFAULT TRUE,
                    require_location BOOLEAN DEFAULT TRUE,
                    created_at VARCHAR DEFAULT ''
                )""",
            ]
            for sql in hr_tables:
                try:
                    conn.execute(text(sql))
                except Exception:
                    MIGRATION_ERRORS.append(f"migration step 7: {sys.exc_info()[1]}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            conn.commit()

            # Create indexes for HR tables
            hr_indexes = [
                "CREATE INDEX IF NOT EXISTS ix_employees_client_id ON employees (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_employees_department_id ON employees (department_id)",
                "CREATE INDEX IF NOT EXISTS ix_employees_reports_to ON employees (reports_to)",
                "CREATE INDEX IF NOT EXISTS ix_employees_status ON employees (status)",
                "CREATE INDEX IF NOT EXISTS ix_payslips_client_id ON payslips (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_payslips_employee_id ON payslips (employee_id)",
                "CREATE INDEX IF NOT EXISTS ix_payslips_status ON payslips (status)",
                "CREATE INDEX IF NOT EXISTS ix_departments_client_id ON departments (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_onboarding_items_client_id ON onboarding_items (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_onboarding_items_employee_id ON onboarding_items (employee_id)",
                "CREATE INDEX IF NOT EXISTS ix_attendance_client_id ON attendance (client_id)",
                "CREATE INDEX IF NOT EXISTS ix_attendance_employee_id ON attendance (employee_id)",
                "CREATE INDEX IF NOT EXISTS ix_attendance_date ON attendance (date)",
                "CREATE INDEX IF NOT EXISTS ix_attendance_status ON attendance (status)",
                "CREATE INDEX IF NOT EXISTS ix_attendance_settings_client_id ON attendance_settings (client_id)",
            ]
            for stmt in hr_indexes:
                try:
                    conn.execute(text(stmt))
                except Exception:
                    MIGRATION_ERRORS.append(f"migration step 8: {sys.exc_info()[1]}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            conn.commit()

            # Add new columns to existing tables
            alter_statements = [
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS password_hash VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS org_email VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS credentials_email_status VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS credentials_email_at VARCHAR DEFAULT ''",
                "ALTER TABLE assets ADD COLUMN IF NOT EXISTS fuel_norm_lph DOUBLE PRECISION",
                "ALTER TABLE assets ADD COLUMN IF NOT EXISTS tank_capacity_l DOUBLE PRECISION",
                "ALTER TABLE asset_logs ADD COLUMN IF NOT EXISTS day_key VARCHAR",
                "ALTER TABLE plant_rental_invoices ADD COLUMN IF NOT EXISTS verification_status VARCHAR DEFAULT ''",
                "ALTER TABLE plant_rental_invoices ADD COLUMN IF NOT EXISTS expected_at_review DOUBLE PRECISION",
                "ALTER TABLE plant_rental_invoices ADD COLUMN IF NOT EXISTS verified_by VARCHAR DEFAULT ''",
                "ALTER TABLE plant_rental_invoices ADD COLUMN IF NOT EXISTS verified_on VARCHAR DEFAULT ''",
                "ALTER TABLE plant_rental_invoices ADD COLUMN IF NOT EXISTS verification_note TEXT DEFAULT ''",
                "ALTER TABLE plant_rentals ADD COLUMN IF NOT EXISTS return_meter DOUBLE PRECISION",
                "ALTER TABLE plant_rentals ADD COLUMN IF NOT EXISTS return_condition VARCHAR DEFAULT ''",
                "ALTER TABLE plant_rentals ADD COLUMN IF NOT EXISTS return_charges DOUBLE PRECISION DEFAULT 0",
                "ALTER TABLE plant_rentals ADD COLUMN IF NOT EXISTS return_note TEXT DEFAULT ''",
                "ALTER TABLE plant_rentals ADD COLUMN IF NOT EXISTS returned_by VARCHAR DEFAULT ''",
                "ALTER TABLE plant_expenses ADD COLUMN IF NOT EXISTS approved_on VARCHAR DEFAULT ''",
                "ALTER TABLE plant_expenses ADD COLUMN IF NOT EXISTS decision_note TEXT DEFAULT ''",
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_asset_logs_day_key ON asset_logs (day_key)",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS dup_key VARCHAR",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS merged_into_id INTEGER",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS merged_at VARCHAR DEFAULT ''",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS merged_by VARCHAR DEFAULT ''",
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_erp_items_dup_key ON erp_items (dup_key)",
                "ALTER TABLE store_batch ADD COLUMN IF NOT EXISTS on_hold BOOLEAN NOT NULL DEFAULT FALSE",
                "ALTER TABLE store_batch ADD COLUMN IF NOT EXISTS lot_status VARCHAR DEFAULT ''",
                "ALTER TABLE store_batch ADD COLUMN IF NOT EXISTS expired_noted BOOLEAN DEFAULT FALSE",
                "CREATE INDEX IF NOT EXISTS ix_store_batch_lot_status ON store_batch (lot_status)",
                "ALTER TABLE store_rejection ALTER COLUMN grn_id DROP NOT NULL",
                "ALTER TABLE store_rejection ALTER COLUMN grn_line_id DROP NOT NULL",
                "ALTER TABLE store_rejection ADD COLUMN IF NOT EXISTS ncr_id INTEGER",
                "ALTER TABLE store_rejection ADD COLUMN IF NOT EXISTS batch_id INTEGER",
                "ALTER TABLE store_rejection ADD COLUMN IF NOT EXISTS rejected_by VARCHAR DEFAULT ''",
                "ALTER TABLE store_issue_line ADD COLUMN IF NOT EXISTS fefo_reason VARCHAR DEFAULT ''",
                "ALTER TABLE store_issue_line ADD COLUMN IF NOT EXISTS fefo_skipped VARCHAR DEFAULT ''",
                "ALTER TABLE store_issue_line ADD COLUMN IF NOT EXISTS fefo_by VARCHAR DEFAULT ''",
                "ALTER TABLE store_issue_line ADD COLUMN IF NOT EXISTS fefo_at VARCHAR DEFAULT ''",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS shelf_life_applicable BOOLEAN DEFAULT FALSE",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS shelf_life_days INTEGER",
                "ALTER TABLE erp_items ADD COLUMN IF NOT EXISTS expiry_tracking BOOLEAN DEFAULT FALSE",
                "ALTER TABLE store_batch_hold ADD COLUMN IF NOT EXISTS inspection_ref VARCHAR DEFAULT ''",
                "CREATE INDEX IF NOT EXISTS ix_store_batch_on_hold ON store_batch (on_hold)",
                # A receipt's history is read by (doc_type, doc_id) on every detail view, as the outward and control logs are.
                "CREATE INDEX IF NOT EXISTS ix_store_inward_log_doc ON store_inward_log (doc_type, doc_id)",
                "ALTER TABLE qc_ncrs ADD COLUMN IF NOT EXISTS origin VARCHAR DEFAULT ''",
                "ALTER TABLE qc_ncrs ADD COLUMN IF NOT EXISTS auto_key VARCHAR",
                "ALTER TABLE qc_ncrs ADD COLUMN IF NOT EXISTS store_batch_id INTEGER",
                "CREATE INDEX IF NOT EXISTS ix_qc_ncrs_store_batch_id ON qc_ncrs (store_batch_id)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_qc_ncr_auto_key ON qc_ncrs (auto_key)",
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_cube_result_age ON qc_cube_results (set_id, age_days)",
                "ALTER TABLE jobs ADD COLUMN IF NOT EXISTS timezone VARCHAR DEFAULT ''",
                "CREATE INDEX IF NOT EXISTS ix_erp_items_merged_into_id ON erp_items (merged_into_id)",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS work_location VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS gender VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS aadhaar_no VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS pan_no VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS uan_no VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS date_of_birth VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS esi_no VARCHAR DEFAULT ''",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS latitude FLOAT DEFAULT 0.0",
                "ALTER TABLE employees ADD COLUMN IF NOT EXISTS longitude FLOAT DEFAULT 0.0",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS check_type VARCHAR DEFAULT 'manual'",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS ip_address VARCHAR DEFAULT ''",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS device_info VARCHAR DEFAULT ''",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS location_lat FLOAT DEFAULT 0.0",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS location_lng FLOAT DEFAULT 0.0",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS location_label VARCHAR DEFAULT ''",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS break_minutes FLOAT DEFAULT 0.0",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS overtime_hours FLOAT DEFAULT 0.0",
                "ALTER TABLE clients ADD COLUMN IF NOT EXISTS last_login VARCHAR DEFAULT ''",
                "ALTER TABLE clients ADD COLUMN IF NOT EXISTS login_count INTEGER DEFAULT 0",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS break_start VARCHAR DEFAULT ''",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS is_on_break BOOLEAN DEFAULT FALSE",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS overtime_announced BOOLEAN DEFAULT FALSE",
                "ALTER TABLE attendance ADD COLUMN IF NOT EXISTS overtime_announced_by VARCHAR DEFAULT ''",
            ]
            for stmt in alter_statements:
                try:
                    conn.execute(text(stmt))
                except Exception:
                    MIGRATION_ERRORS.append(f"migration step 9: {sys.exc_info()[1]}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
            conn.commit()

            # Create client_login_logs table
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS client_login_logs (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        email VARCHAR NOT NULL,
                        user_type VARCHAR DEFAULT 'client',
                        login_type VARCHAR DEFAULT 'password',
                        ip_address VARCHAR DEFAULT '',
                        device_info VARCHAR DEFAULT '',
                        location_label VARCHAR DEFAULT '',
                        status VARCHAR DEFAULT 'success',
                        created_at VARCHAR DEFAULT ''
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_login_logs_client_id ON client_login_logs (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_login_logs_email ON client_login_logs (email)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_login_logs_created_at ON client_login_logs (created_at)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 10: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Create overtime_logs table
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS overtime_logs (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        employee_id INTEGER REFERENCES employees(id) NOT NULL,
                        date VARCHAR NOT NULL,
                        hours FLOAT DEFAULT 0.0,
                        reason VARCHAR DEFAULT '',
                        announced_by VARCHAR DEFAULT '',
                        status VARCHAR DEFAULT 'announced',
                        created_at VARCHAR DEFAULT ''
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_overtime_logs_client_id ON overtime_logs (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_overtime_logs_employee_id ON overtime_logs (employee_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 11: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Recruitment tables
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS recruitment_forms (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        title VARCHAR NOT NULL,
                        description VARCHAR DEFAULT '',
                        fields TEXT DEFAULT '[]',
                        is_active BOOLEAN DEFAULT TRUE,
                        form_token VARCHAR UNIQUE,
                        pipeline_stages TEXT DEFAULT '["Applied","Screening","Interview","Offer","Hired"]',
                        created_at VARCHAR DEFAULT ''
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_recruitment_forms_client_id ON recruitment_forms (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_recruitment_forms_form_token ON recruitment_forms (form_token)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 12: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS form_submissions (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        form_id INTEGER REFERENCES recruitment_forms(id) NOT NULL,
                        answers TEXT DEFAULT '{}',
                        file_name VARCHAR DEFAULT '',
                        file_type VARCHAR DEFAULT '',
                        file_data TEXT DEFAULT '',
                        candidate_name VARCHAR DEFAULT '',
                        candidate_email VARCHAR DEFAULT '',
                        status VARCHAR DEFAULT 'new',
                        current_stage VARCHAR DEFAULT 'Applied',
                        stage_order INTEGER DEFAULT 0,
                        notes VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT ''
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_form_submissions_client_id ON form_submissions (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_form_submissions_form_id ON form_submissions (form_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 13: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            try:
                conn.execute(text("ALTER TABLE recruitment_forms ADD COLUMN IF NOT EXISTS pipeline_stages TEXT DEFAULT '[]'"))
                conn.execute(text("ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS current_stage VARCHAR DEFAULT 'Applied'"))
                conn.execute(text("ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS stage_order INTEGER DEFAULT 0"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 14: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Department color/icon
            try:
                conn.execute(text("ALTER TABLE departments ADD COLUMN IF NOT EXISTS color VARCHAR DEFAULT '#00f0ff'"))
                conn.execute(text("ALTER TABLE departments ADD COLUMN IF NOT EXISTS icon VARCHAR DEFAULT 'building'"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 15: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Onboarding item sort_order
            try:
                conn.execute(text("ALTER TABLE onboarding_items ADD COLUMN IF NOT EXISTS sort_order INTEGER DEFAULT 0"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 16: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Onboarding templates table
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS onboarding_templates (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        name VARCHAR NOT NULL,
                        items_json TEXT DEFAULT '[]',
                        created_at VARCHAR DEFAULT ''
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_onboarding_templates_client_id ON onboarding_templates (client_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 17: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # employee_goals.department_id
            try:
                conn.execute(text("ALTER TABLE employee_goals ADD COLUMN IF NOT EXISTS department_id INTEGER"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employee_goals_department_id ON employee_goals (department_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 18: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Invoices bank_details
            try:
                conn.execute(text("ALTER TABLE invoices ADD COLUMN IF NOT EXISTS bank_details TEXT DEFAULT ''"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 19: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Bills tables
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS bills (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        number VARCHAR,
                        vendor_name VARCHAR DEFAULT '',
                        vendor_email VARCHAR DEFAULT '',
                        issue_date VARCHAR DEFAULT '',
                        due_date VARCHAR DEFAULT '',
                        amount DOUBLE PRECISION DEFAULT 0,
                        tax_amount DOUBLE PRECISION DEFAULT 0,
                        total DOUBLE PRECISION DEFAULT 0,
                        amount_paid DOUBLE PRECISION DEFAULT 0,
                        status VARCHAR DEFAULT 'Draft',
                        category VARCHAR DEFAULT 'general',
                        reference VARCHAR DEFAULT '',
                        notes VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT '',
                        UNIQUE(client_id, number)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_bills_client_id ON bills (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_bills_status ON bills (status)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 20: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS bill_line_items (
                        id SERIAL PRIMARY KEY,
                        bill_id INTEGER REFERENCES bills(id),
                        description VARCHAR DEFAULT '',
                        qty DOUBLE PRECISION DEFAULT 1,
                        price DOUBLE PRECISION DEFAULT 0,
                        tax_rate VARCHAR DEFAULT '20%'
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_bill_line_items_bill_id ON bill_line_items (bill_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 21: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Department goals table
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS department_goals (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        department_id INTEGER REFERENCES departments(id),
                        title VARCHAR NOT NULL,
                        description VARCHAR DEFAULT '',
                        target_value DOUBLE PRECISION DEFAULT 100,
                        unit VARCHAR DEFAULT '%',
                        category VARCHAR DEFAULT 'performance',
                        priority VARCHAR DEFAULT 'medium',
                        start_date VARCHAR DEFAULT '',
                        due_date VARCHAR DEFAULT '',
                        created_by VARCHAR DEFAULT 'HR',
                        is_assigned BOOLEAN DEFAULT FALSE,
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_department_goals_client_id ON department_goals (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_department_goals_department_id ON department_goals (department_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 22: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # clients.currency
            try:
                conn.execute(text("ALTER TABLE clients ADD COLUMN IF NOT EXISTS currency VARCHAR DEFAULT 'GBP'"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 23: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Invoice payment ledger
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS payments (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        invoice_id INTEGER REFERENCES invoices(id) NOT NULL,
                        amount DOUBLE PRECISION DEFAULT 0,
                        paid_on VARCHAR DEFAULT '',
                        method VARCHAR DEFAULT 'bank_transfer',
                        reference VARCHAR DEFAULT '',
                        note VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_payments_client_id ON payments (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_payments_invoice_id ON payments (invoice_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 24: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Leave entitlement / balance tracking
            try:
                conn.execute(text("ALTER TABLE leave_requests ADD COLUMN IF NOT EXISTS decided_at VARCHAR DEFAULT ''"))
                conn.execute(text("ALTER TABLE employees ADD COLUMN IF NOT EXISTS annual_leave_entitlement DOUBLE PRECISION DEFAULT 25"))
                conn.execute(text("ALTER TABLE employees ADD COLUMN IF NOT EXISTS sick_leave_entitlement DOUBLE PRECISION DEFAULT 10"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 25: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Recruitment: job requisitions, interviews and offers
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS job_requisitions (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        reference VARCHAR DEFAULT '',
                        title VARCHAR NOT NULL,
                        department_id INTEGER REFERENCES departments(id),
                        hiring_manager_id INTEGER REFERENCES employees(id),
                        description TEXT DEFAULT '',
                        requirements TEXT DEFAULT '',
                        location VARCHAR DEFAULT '',
                        work_mode VARCHAR DEFAULT 'onsite',
                        employment_type VARCHAR DEFAULT 'full_time',
                        level VARCHAR DEFAULT '',
                        salary_min DOUBLE PRECISION DEFAULT 0,
                        salary_max DOUBLE PRECISION DEFAULT 0,
                        salary_currency VARCHAR DEFAULT '',
                        show_salary BOOLEAN DEFAULT TRUE,
                        openings INTEGER DEFAULT 1,
                        status VARCHAR DEFAULT 'draft',
                        is_published BOOLEAN DEFAULT FALSE,
                        closing_date VARCHAR DEFAULT '',
                        opened_at VARCHAR DEFAULT '',
                        closed_at VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_job_requisitions_client ON job_requisitions (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_job_requisitions_status ON job_requisitions (status)"))
                conn.execute(text("ALTER TABLE recruitment_forms ADD COLUMN IF NOT EXISTS job_id INTEGER"))

                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS interviews (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        submission_id INTEGER REFERENCES form_submissions(id) NOT NULL,
                        round_name VARCHAR DEFAULT 'Interview',
                        scheduled_at VARCHAR DEFAULT '',
                        duration_minutes INTEGER DEFAULT 45,
                        mode VARCHAR DEFAULT 'video',
                        location VARCHAR DEFAULT '',
                        meeting_link VARCHAR DEFAULT '',
                        interviewer_id INTEGER REFERENCES employees(id),
                        interviewer_name VARCHAR DEFAULT '',
                        status VARCHAR DEFAULT 'scheduled',
                        outcome VARCHAR DEFAULT '',
                        score INTEGER DEFAULT 0,
                        feedback TEXT DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_interviews_submission ON interviews (submission_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_interviews_scheduled ON interviews (scheduled_at)"))

                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS offers (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        submission_id INTEGER REFERENCES form_submissions(id) NOT NULL,
                        job_title VARCHAR DEFAULT '',
                        level VARCHAR DEFAULT '',
                        salary DOUBLE PRECISION DEFAULT 0,
                        currency VARCHAR DEFAULT '',
                        start_date VARCHAR DEFAULT '',
                        expires_on VARCHAR DEFAULT '',
                        notes TEXT DEFAULT '',
                        status VARCHAR DEFAULT 'draft',
                        sent_at VARCHAR DEFAULT '',
                        responded_at VARCHAR DEFAULT '',
                        decline_reason VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_offers_submission ON offers (submission_id)"))

                for col in [
                    "source VARCHAR DEFAULT 'direct'",
                    "owner_name VARCHAR DEFAULT ''",
                    "rejected_reason VARCHAR DEFAULT ''",
                    "rejected_at VARCHAR DEFAULT ''",
                    "hired_at VARCHAR DEFAULT ''",
                ]:
                    conn.execute(text(f"ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS {col}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 26: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Recruitment: candidate documents, pipeline history, rating
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS candidate_documents (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        submission_id INTEGER REFERENCES form_submissions(id) NOT NULL,
                        doc_type VARCHAR DEFAULT 'other',
                        file_name VARCHAR DEFAULT '',
                        file_type VARCHAR DEFAULT '',
                        file_size INTEGER DEFAULT 0,
                        file_data TEXT DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_candidate_documents_submission ON candidate_documents (submission_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_candidate_documents_client ON candidate_documents (client_id)"))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS submission_events (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        submission_id INTEGER REFERENCES form_submissions(id) NOT NULL,
                        from_stage VARCHAR DEFAULT '',
                        to_stage VARCHAR DEFAULT '',
                        note VARCHAR DEFAULT '',
                        actor VARCHAR DEFAULT 'HR',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_submission_events_submission ON submission_events (submission_id)"))
                conn.execute(text("ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS rating INTEGER DEFAULT 0"))
                conn.execute(text("ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS candidate_phone VARCHAR DEFAULT ''"))
                conn.execute(text("ALTER TABLE form_submissions ADD COLUMN IF NOT EXISTS hired_employee_id INTEGER"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 27: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Onboarding document requirements and per-employee requests
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS document_requirements (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        name VARCHAR NOT NULL,
                        description VARCHAR DEFAULT '',
                        doc_type VARCHAR DEFAULT 'other',
                        is_mandatory BOOLEAN DEFAULT TRUE,
                        due_days INTEGER DEFAULT 7,
                        applies_to VARCHAR DEFAULT 'all',
                        department_id INTEGER REFERENCES departments(id),
                        level VARCHAR DEFAULT '',
                        is_active BOOLEAN DEFAULT TRUE,
                        sort_order INTEGER DEFAULT 0,
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_doc_reqs_client ON document_requirements (client_id)"))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS document_requests (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        employee_id INTEGER REFERENCES employees(id) NOT NULL,
                        requirement_id INTEGER REFERENCES document_requirements(id),
                        document_id INTEGER REFERENCES employee_documents(id),
                        name VARCHAR NOT NULL,
                        description VARCHAR DEFAULT '',
                        doc_type VARCHAR DEFAULT 'other',
                        is_mandatory BOOLEAN DEFAULT TRUE,
                        due_date VARCHAR DEFAULT '',
                        status VARCHAR DEFAULT 'pending',
                        submitted_at VARCHAR DEFAULT '',
                        reviewed_at VARCHAR DEFAULT '',
                        reviewed_by VARCHAR DEFAULT '',
                        review_note VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_doc_requests_employee ON document_requests (employee_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_doc_requests_status ON document_requests (status)"))
                conn.execute(text("ALTER TABLE employee_documents ADD COLUMN IF NOT EXISTS file_size INTEGER DEFAULT 0"))
                for col in [
                    "requires_expiry BOOLEAN DEFAULT FALSE",
                    "expiry_reminder_days INTEGER DEFAULT 30",
                    "template_file_name VARCHAR DEFAULT ''",
                    "template_file_type VARCHAR DEFAULT ''",
                    "template_file_data TEXT DEFAULT ''",
                ]:
                    conn.execute(text(f"ALTER TABLE document_requirements ADD COLUMN IF NOT EXISTS {col}"))
                for col in [
                    "requires_expiry BOOLEAN DEFAULT FALSE",
                    "expires_on VARCHAR DEFAULT ''",
                ]:
                    conn.execute(text(f"ALTER TABLE document_requests ADD COLUMN IF NOT EXISTS {col}"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_doc_requests_expires ON document_requests (expires_on)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 28: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Wallet, metered billing and top-up orders
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS wallets (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL UNIQUE,
                        balance_minor INTEGER DEFAULT 0,
                        currency VARCHAR DEFAULT 'GBP',
                        low_balance_minor INTEGER DEFAULT 500,
                        is_suspended BOOLEAN DEFAULT FALSE,
                        lifetime_topped_up_minor INTEGER DEFAULT 0,
                        lifetime_spent_minor INTEGER DEFAULT 0,
                        created_at VARCHAR DEFAULT (NOW()::TEXT),
                        updated_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS wallet_transactions (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL,
                        wallet_id INTEGER REFERENCES wallets(id),
                        direction VARCHAR DEFAULT 'debit',
                        amount_minor INTEGER DEFAULT 0,
                        balance_after_minor INTEGER DEFAULT 0,
                        currency VARCHAR DEFAULT 'GBP',
                        action_key VARCHAR DEFAULT '',
                        module VARCHAR DEFAULT '',
                        description VARCHAR DEFAULT '',
                        reference VARCHAR DEFAULT '',
                        quantity INTEGER DEFAULT 1,
                        performed_by VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_wallet_tx_client ON wallet_transactions (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_wallet_tx_created ON wallet_transactions (created_at)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_wallet_tx_action ON wallet_transactions (action_key)"))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS pricing_rules (
                        id SERIAL PRIMARY KEY,
                        action_key VARCHAR NOT NULL UNIQUE,
                        label VARCHAR NOT NULL,
                        description VARCHAR DEFAULT '',
                        module VARCHAR DEFAULT 'platform',
                        unit_price_minor INTEGER DEFAULT 0,
                        currency VARCHAR DEFAULT 'GBP',
                        free_allowance INTEGER DEFAULT 0,
                        is_active BOOLEAN DEFAULT TRUE,
                        sort_order INTEGER DEFAULT 0,
                        updated_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS topup_orders (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL,
                        provider VARCHAR DEFAULT '',
                        amount_minor INTEGER DEFAULT 0,
                        currency VARCHAR DEFAULT 'GBP',
                        status VARCHAR DEFAULT 'created',
                        provider_order_id VARCHAR DEFAULT '',
                        provider_payment_id VARCHAR DEFAULT '',
                        checkout_url VARCHAR DEFAULT '',
                        failure_reason VARCHAR DEFAULT '',
                        credited BOOLEAN DEFAULT FALSE,
                        credited_at VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_topup_client ON topup_orders (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_topup_provider_order ON topup_orders (provider_order_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 29: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Employee seniority level
            try:
                conn.execute(text("ALTER TABLE employees ADD COLUMN IF NOT EXISTS level VARCHAR DEFAULT ''"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_level ON employees (level)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 30: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # The level codes were renumbered into hierarchy order (L1..L19). Every saved level is moved to its new code
            # exactly once: the marker row stops a second start-up from moving them again.
            try:
                conn.execute(text("CREATE TABLE IF NOT EXISTS data_fixes (name VARCHAR PRIMARY KEY)"))
                done = conn.execute(text("SELECT 1 FROM data_fixes WHERE name = 'levels_in_hierarchy_order'")).fetchone()
                if not done:
                    case = "CASE level " + " ".join(f"WHEN '{o}' THEN '{n}'" for o, n in LEVEL_RENUMBER.items()) + " ELSE level END"
                    for table in ("employees", "job_requisitions", "offers", "document_requirements", "approval_chains"):
                        conn.execute(text(f"UPDATE {table} SET level = {case} WHERE level IS NOT NULL AND level <> ''"))
                    conn.execute(text("INSERT INTO data_fixes (name) VALUES ('levels_in_hierarchy_order')"))
                # HR got its own level (L4) under Coordinator / HO: every saved level from L4 down moves one step,
                # and the people in the HR role move to the new L4. Once, as above.
                done = conn.execute(text("SELECT 1 FROM data_fixes WHERE name = 'levels_hr_inserted'")).fetchone()
                if not done:
                    case = "CASE level " + " ".join(f"WHEN 'L{n}' THEN 'L{n + 1}'" for n in range(4, 20)) + " ELSE level END"
                    for table in ("employees", "job_requisitions", "offers", "document_requirements", "approval_chains"):
                        conn.execute(text(f"UPDATE {table} SET level = {case} WHERE level IS NOT NULL AND level <> ''"))
                    conn.execute(text("UPDATE employees SET level = 'L4' WHERE role = 'hr'"))
                    conn.execute(text("INSERT INTO data_fixes (name) VALUES ('levels_hr_inserted')"))
                # MD became L1 and HOD L2 (they were the other way round): every saved L1 and L2 trade places. Once.
                done = conn.execute(text("SELECT 1 FROM data_fixes WHERE name = 'levels_md_above_hod'")).fetchone()
                if not done:
                    case = "CASE level WHEN 'L1' THEN 'L2' WHEN 'L2' THEN 'L1' ELSE level END"
                    for table in ("employees", "job_requisitions", "offers", "document_requirements", "approval_chains"):
                        conn.execute(text(f"UPDATE {table} SET level = {case} WHERE level IN ('L1', 'L2')"))
                    conn.execute(text("INSERT INTO data_fixes (name) VALUES ('levels_md_above_hod')"))
                # Photos sent with no type (saved from a phone's editor) were kept as documents, so the daily report and the
                # site stories left them out. Those named as pictures are put right once; new ones are read from their bytes.
                done = conn.execute(text("SELECT 1 FROM data_fixes WHERE name = 'untyped_photos'")).fetchone()
                if not done:
                    for ext, ctype in ((".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".png", "image/png"), (".webp", "image/webp")):
                        conn.execute(text("UPDATE project_files SET content_type = :t, kind = CASE WHEN kind = 'document' THEN 'photo' ELSE kind END "
                                          "WHERE (content_type IS NULL OR content_type IN ('', 'application/octet-stream')) AND LOWER(name) LIKE :e"),
                                     {"t": ctype, "e": "%" + ext})
                    conn.execute(text("INSERT INTO data_fixes (name) VALUES ('untyped_photos')"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 30b: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # A department is listed on the sites its people work on: put each department on its people's sites,
            # for those saved before that was done on every save. Only missing links are added, so it is safe to repeat.
            try:
                conn.execute(text("""
                    INSERT INTO department_sites (client_id, department_id, job_id, created_at)
                    SELECT DISTINCT e.client_id, e.department_id, es.job_id, to_char(now(), 'YYYY-MM-DD HH24:MI:SS')
                    FROM employees e JOIN employee_sites es ON es.employee_id = e.id
                    WHERE e.department_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM department_sites ds WHERE ds.department_id = e.department_id AND ds.job_id = es.job_id)
                """))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 30c: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Somebody saved with a department but no site was counted on every site that department is on. Where
            # their department is on exactly one site, place them on that site; anybody else is left for HR to place.
            try:
                conn.execute(text("""
                    INSERT INTO employee_sites (client_id, employee_id, job_id, created_at)
                    SELECT e.client_id, e.id, MIN(ds.job_id), to_char(now(), 'YYYY-MM-DD HH24:MI:SS')
                    FROM employees e JOIN department_sites ds ON ds.department_id = e.department_id
                    WHERE e.department_id IS NOT NULL
                      AND NOT EXISTS (SELECT 1 FROM employee_sites es WHERE es.employee_id = e.id)
                    GROUP BY e.client_id, e.id
                    HAVING COUNT(DISTINCT ds.job_id) = 1
                """))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 30d: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Payslip period guard + YTD support
            try:
                conn.execute(text("ALTER TABLE payslips ADD COLUMN IF NOT EXISTS pay_frequency VARCHAR DEFAULT ''"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_payslips_period ON payslips (employee_id, period_start, period_end)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 31: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Audit logs table
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS audit_logs (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        user_type VARCHAR DEFAULT 'client',
                        user_name VARCHAR DEFAULT '',
                        action VARCHAR NOT NULL,
                        entity_type VARCHAR DEFAULT '',
                        entity_id INTEGER,
                        entity_name VARCHAR DEFAULT '',
                        details TEXT DEFAULT '',
                        ip_address VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_client_id ON audit_logs (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs (created_at)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 32: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Quotes: priced proposals, numbered separately from invoices
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS quotes (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        number VARCHAR,
                        ref VARCHAR DEFAULT '',
                        to_contact VARCHAR,
                        email VARCHAR DEFAULT '',
                        phone_number VARCHAR DEFAULT '',
                        issue_date VARCHAR,
                        expiry_date VARCHAR,
                        total FLOAT DEFAULT 0.0,
                        status VARCHAR DEFAULT 'Draft',
                        sent VARCHAR DEFAULT '',
                        tax_type VARCHAR DEFAULT 'exclusive',
                        currency VARCHAR DEFAULT '',
                        title VARCHAR DEFAULT '',
                        summary VARCHAR DEFAULT '',
                        terms VARCHAR DEFAULT '',
                        invoice_number VARCHAR DEFAULT '',
                        decided_at VARCHAR DEFAULT '',
                        CONSTRAINT uq_client_quote_number UNIQUE (client_id, number)
                    )
                """))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS quote_line_items (
                        id SERIAL PRIMARY KEY,
                        quote_id INTEGER REFERENCES quotes(id),
                        name VARCHAR DEFAULT '',
                        description VARCHAR,
                        qty FLOAT,
                        price FLOAT,
                        disc FLOAT DEFAULT 0.0,
                        account VARCHAR DEFAULT '200 - Sales',
                        tax_rate VARCHAR DEFAULT '20% (VAT on Income)'
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_quotes_client_id ON quotes (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_quotes_number ON quotes (number)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_quotes_status ON quotes (status)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_quote_line_items_quote_id ON quote_line_items (quote_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 33: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Tenant-defined tax rates
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS tax_rates (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        name VARCHAR NOT NULL,
                        percent FLOAT DEFAULT 0.0,
                        sort_order INTEGER DEFAULT 0,
                        is_default BOOLEAN DEFAULT FALSE
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_tax_rates_client_id ON tax_rates (client_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 34: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Working days, and whether signing in starts a shift
            try:
                conn.execute(text("ALTER TABLE attendance_settings ADD COLUMN IF NOT EXISTS working_days VARCHAR DEFAULT '1,2,3,4,5'"))
                conn.execute(text("ALTER TABLE attendance_settings ADD COLUMN IF NOT EXISTS auto_clock_in BOOLEAN DEFAULT TRUE"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 35: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Password reset links
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS password_resets (
                        id SERIAL PRIMARY KEY,
                        user_type VARCHAR DEFAULT 'client',
                        client_id INTEGER REFERENCES clients(id),
                        employee_id INTEGER REFERENCES employees(id),
                        token_hash VARCHAR NOT NULL,
                        expires_at VARCHAR NOT NULL,
                        used_at VARCHAR DEFAULT '',
                        requested_ip VARCHAR DEFAULT '',
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_password_resets_token ON password_resets (token_hash)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_password_resets_client_id ON password_resets (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_password_resets_employee_id ON password_resets (employee_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 36: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Scheduled job claims
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS job_runs (
                        id SERIAL PRIMARY KEY,
                        job_name VARCHAR NOT NULL,
                        period_key VARCHAR NOT NULL,
                        status VARCHAR DEFAULT 'running',
                        detail VARCHAR DEFAULT '',
                        started_at VARCHAR DEFAULT (NOW()::TEXT),
                        finished_at VARCHAR DEFAULT '',
                        CONSTRAINT uq_job_period UNIQUE (job_name, period_key)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_job_runs_job_name ON job_runs (job_name)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 37: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Recurring invoices and the reminder ladder
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS recurring_invoices (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL,
                        name VARCHAR DEFAULT '',
                        to_contact VARCHAR DEFAULT '',
                        email VARCHAR DEFAULT '',
                        phone_number VARCHAR DEFAULT '',
                        reference VARCHAR DEFAULT '',
                        tax_type VARCHAR DEFAULT 'exclusive',
                        currency VARCHAR DEFAULT '',
                        bank_details VARCHAR DEFAULT '',
                        frequency VARCHAR DEFAULT 'monthly',
                        payment_terms_days INTEGER DEFAULT 14,
                        next_run VARCHAR DEFAULT '',
                        end_date VARCHAR DEFAULT '',
                        is_active BOOLEAN DEFAULT TRUE,
                        auto_send BOOLEAN DEFAULT FALSE,
                        last_run VARCHAR DEFAULT '',
                        last_invoice_number VARCHAR DEFAULT '',
                        invoices_created INTEGER DEFAULT 0,
                        created_at VARCHAR DEFAULT (NOW()::TEXT)
                    )
                """))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS recurring_line_items (
                        id SERIAL PRIMARY KEY,
                        recurring_id INTEGER REFERENCES recurring_invoices(id),
                        name VARCHAR DEFAULT '',
                        description VARCHAR,
                        qty FLOAT,
                        price FLOAT,
                        disc FLOAT DEFAULT 0.0,
                        account VARCHAR DEFAULT '200 - Sales',
                        tax_rate VARCHAR DEFAULT '20% (VAT on Income)'
                    )
                """))
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS invoice_reminders (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        invoice_id INTEGER REFERENCES invoices(id) NOT NULL,
                        stage_days INTEGER DEFAULT 0,
                        sent_to VARCHAR DEFAULT '',
                        sent_at VARCHAR DEFAULT (NOW()::TEXT),
                        CONSTRAINT uq_invoice_reminder_stage UNIQUE (invoice_id, stage_days)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_recurring_client_id ON recurring_invoices (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_recurring_next_run ON recurring_invoices (next_run)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_invoice_reminders_invoice ON invoice_reminders (invoice_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 38: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Team members, so a company is not one shared login
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS team_members (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL,
                        email VARCHAR NOT NULL,
                        name VARCHAR DEFAULT '',
                        password_hash VARCHAR DEFAULT '',
                        role VARCHAR DEFAULT 'admin',
                        is_active BOOLEAN DEFAULT TRUE,
                        invited_at VARCHAR DEFAULT (NOW()::TEXT),
                        accepted_at VARCHAR DEFAULT '',
                        last_login VARCHAR DEFAULT '',
                        CONSTRAINT uq_client_member_email UNIQUE (client_id, email)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_client_id ON team_members (client_id)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_team_members_email ON team_members (email)"))
                conn.execute(text("ALTER TABLE password_resets ADD COLUMN IF NOT EXISTS member_id INTEGER"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 39: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Interview reminders
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS interview_reminders (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id),
                        interview_id INTEGER REFERENCES interviews(id) NOT NULL,
                        recipient VARCHAR DEFAULT 'candidate',
                        sent_to VARCHAR DEFAULT '',
                        sent_at VARCHAR DEFAULT (NOW()::TEXT),
                        CONSTRAINT uq_interview_reminder UNIQUE (interview_id, recipient)
                    )
                """))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_interview_reminders_iv ON interview_reminders (interview_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 40: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Branding themes - how invoices and quotes are presented
            try:
                conn.execute(text("""
                    CREATE TABLE IF NOT EXISTS branding_themes (
                        id SERIAL PRIMARY KEY,
                        client_id INTEGER REFERENCES clients(id) NOT NULL,
                        name VARCHAR DEFAULT 'Standard',
                        is_default BOOLEAN DEFAULT FALSE,
                        logo_data TEXT DEFAULT '',
                        logo_position VARCHAR DEFAULT 'right',
                        brand_color VARCHAR DEFAULT '#4F46E5',
                        font VARCHAR DEFAULT 'helvetica',
                        show_item BOOLEAN DEFAULT FALSE,
                        show_quantity BOOLEAN DEFAULT TRUE,
                        show_price BOOLEAN DEFAULT TRUE,
                        show_discount BOOLEAN DEFAULT FALSE,
                        show_tax BOOLEAN DEFAULT TRUE,
                        label_item VARCHAR DEFAULT 'Item',
                        label_description VARCHAR DEFAULT 'Description',
                        label_quantity VARCHAR DEFAULT 'Quantity',
                        label_price VARCHAR DEFAULT 'Unit Price',
                        label_discount VARCHAR DEFAULT 'Discount',
                        label_tax VARCHAR DEFAULT 'Tax',
                        label_amount VARCHAR DEFAULT 'Amount',
                        tax_breakdown VARCHAR DEFAULT 'separate_rates',
                        exclude_zero_rates BOOLEAN DEFAULT FALSE,
                        always_show_currency_code BOOLEAN DEFAULT FALSE,
                        show_conversion_rate BOOLEAN DEFAULT FALSE,
                        show_text_links BOOLEAN DEFAULT TRUE,
                        show_qr_code BOOLEAN DEFAULT TRUE,
                        approved_invoice_title VARCHAR DEFAULT 'TAX INVOICE',
                        draft_invoice_title VARCHAR DEFAULT 'DRAFT INVOICE',
                        quote_title VARCHAR DEFAULT 'QUOTE',
                        payment_terms TEXT DEFAULT '',
                        footer_note TEXT DEFAULT '',
                        address_position VARCHAR DEFAULT 'default',
                        show_page_numbers BOOLEAN DEFAULT TRUE,
                        created_at VARCHAR DEFAULT (NOW()::TEXT),
                        updated_at VARCHAR DEFAULT (NOW()::TEXT),
                        CONSTRAINT uq_client_theme_name UNIQUE (client_id, name)
                    )
                """))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_branding_themes_client "
                    "ON branding_themes (client_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 41: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Approval workflow. These columns were only ever added by
            # migrate_sqlite(), which returns early on Postgres, so production
            # had the ORM reading columns the database did not have.
            try:
                for table, column, typedef in (
                    ("invoices", "approval_status", "VARCHAR DEFAULT 'none'"),
                    ("invoices", "submitted_by", "INTEGER"),
                    ("invoices", "current_approval_step", "INTEGER DEFAULT 0"),
                    ("bills", "approval_status", "VARCHAR DEFAULT 'none'"),
                    ("bills", "submitted_by", "INTEGER"),
                    ("bills", "current_approval_step", "INTEGER DEFAULT 0"),
                    ("bills", "rejection_reason", "VARCHAR DEFAULT ''"),
                    ("employees", "permission_role", "VARCHAR DEFAULT 'staff'"),
                    ("employees", "org_email", "VARCHAR DEFAULT ''"),
                    ("employees", "credentials_email_status", "VARCHAR DEFAULT ''"),
                    ("employees", "credentials_email_at", "VARCHAR DEFAULT ''"),
                    # Job costing. Nullable throughout: a business that does not
                    # work job-by-job is unaffected.
                    ("invoices", "job_id", "INTEGER"),
                    ("bills", "job_id", "INTEGER"),
                    ("bills", "purchase_order_id", "INTEGER"),
                    ("quotes", "job_id", "INTEGER"),
                    ("attendance", "job_id", "INTEGER"),
                    # A customer is more than a name once contracts are involved.
                    ("jobs", "retention_percent", "DOUBLE PRECISION DEFAULT 0"),
                    ("contacts", "code", "VARCHAR DEFAULT ''"),
                    ("contacts", "contact_person", "VARCHAR DEFAULT ''"),
                    ("contacts", "gstin", "VARCHAR DEFAULT ''"),
                    ("contacts", "pan", "VARCHAR DEFAULT ''"),
                    ("contacts", "address", "VARCHAR DEFAULT ''"),
                    ("contacts", "city", "VARCHAR DEFAULT ''"),
                    ("contacts", "state", "VARCHAR DEFAULT ''"),
                    ("contacts", "pincode", "VARCHAR DEFAULT ''"),
                    ("contacts", "notes", "TEXT DEFAULT ''"),
                    ("contacts", "is_active", "BOOLEAN DEFAULT TRUE"),
                    ("contacts", "created_at", "VARCHAR DEFAULT ''"),
                    # What the owner has granted or withheld for one person on
                    # top of their role. Added to the model without being added
                    # here, which is invisible on SQLite - the table is built
                    # fresh with them - and fatal on a Postgres where employees
                    # already existed: every query naming the column failed, and
                    # the aborted transaction took the rest of the request too.
                    ("employees", "extra_permissions", "TEXT DEFAULT ''"),
                    ("employees", "denied_permissions", "TEXT DEFAULT ''"),

                    # Which order line a bill line settles, so the three-way
                    # match compares numbers rather than guessing that two
                    # descriptions mean the same material.
                    ("bill_line_items", "po_line_id", "INTEGER"),
                    # A purchase order line that names a stock code and a unit
                    # can be received against; one that is only free text
                    # cannot be counted off a lorry.
                    ("purchase_order_line_items", "item_code", "TEXT DEFAULT ''"),
                    ("purchase_order_line_items", "uom", "TEXT DEFAULT ''"),
                    # Added to an existing table, so it needs an entry here as
                    # well as on the model - the omission that took production
                    # down once already.
                    ("erp_items", "reorder_level", "DOUBLE PRECISION DEFAULT 0"),
                    ("erp_items", "last_rate", "DOUBLE PRECISION DEFAULT 0"),
                    # GST done properly: who we are, where the site is, and
                    # the split every bill carries.
                    ("clients", "gstin", "TEXT DEFAULT ''"),
                    ("clients", "state_code", "TEXT DEFAULT ''"),
                    ("jobs", "state_code", "TEXT DEFAULT ''"),
                    ("measurements", "location", "TEXT DEFAULT ''"),
                    ("sub_measurements", "location", "TEXT DEFAULT ''"),
                    ("ra_bills", "submitted_by", "INTEGER"),
                    ("sub_bills", "submitted_by", "INTEGER"),
                    ("ra_bills", "cgst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("ra_bills", "sgst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("ra_bills", "igst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("ra_bills", "place_of_supply", "TEXT DEFAULT ''"),
                    ("sub_bills", "cgst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("sub_bills", "sgst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("sub_bills", "igst_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("sub_bills", "place_of_supply", "TEXT DEFAULT ''"),
                    # What the Farvision walkthrough's work order carries that
                    # ours did not: a tolerance and heading rows on the
                    # schedule, labour cess and payment terms on the head.
                    ("subcontract_items", "is_header", "BOOLEAN DEFAULT FALSE"),
                    ("subcontract_items", "tolerance_percent", "DOUBLE PRECISION DEFAULT 0"),
                    ("subcontract_orders", "labour_cess_percent", "DOUBLE PRECISION DEFAULT 0"),
                    ("subcontract_orders", "labour_cess_amount", "DOUBLE PRECISION DEFAULT 0"),
                    ("subcontract_orders", "billing_cycle", "TEXT DEFAULT ''"),
                    ("subcontract_orders", "payment_days", "INTEGER DEFAULT 0"),
                    ("subcontract_orders", "copied_from_id", "INTEGER"),
                    ("sub_bills", "labour_cess_percent", "DOUBLE PRECISION DEFAULT 0"),
                    ("sub_bills", "labour_cess_amount", "DOUBLE PRECISION DEFAULT 0"),
                    # The registration form, the book's NoM and blocks, and the
                    # certificate of payment with its signatures.
                    ("contractors", "registered_project", "TEXT DEFAULT ''"),
                    ("contractors", "joining_date", "TEXT DEFAULT ''"),
                    ("contractors", "pin_code", "TEXT DEFAULT ''"),
                    ("contractors", "city", "TEXT DEFAULT ''"),
                    ("contractors", "state", "TEXT DEFAULT ''"),
                    ("contractors", "nature_of_work", "TEXT DEFAULT ''"),
                    ("contractors", "entity_type", "TEXT DEFAULT ''"),
                    ("contractors", "aadhaar", "TEXT DEFAULT ''"),
                    ("contractors", "bank_branch", "TEXT DEFAULT ''"),
                    ("contractors", "documents", "TEXT DEFAULT ''"),
                    ("contractors", "document_files", "TEXT DEFAULT '{}'"),
                    ("contractors", "document_names", "TEXT DEFAULT '{}'"),
                    ("contractors", "declaration_signed", "BOOLEAN DEFAULT FALSE"),
                    ("contractors", "registration_status", "TEXT DEFAULT 'APPROVED'"),
                    ("contractors", "registered_by", "INTEGER"),
                    ("contractors", "registered_by_name", "TEXT DEFAULT ''"),
                    ("contractors", "approved_by_name", "TEXT DEFAULT ''"),
                    ("contractors", "approved_at", "TEXT DEFAULT ''"),
                    ("contractors", "rejection_reason", "TEXT DEFAULT ''"),
                    ("sub_measurements", "multiplier", "DOUBLE PRECISION DEFAULT 1"),
                    ("sub_measurements", "section", "TEXT DEFAULT ''"),
                    ("sub_measurements", "block_label", "TEXT DEFAULT ''"),
                    ("sub_measurements", "group_ref", "TEXT DEFAULT ''"),
                    ("sub_measurements", "kind", "TEXT DEFAULT ''"),
                    ("sub_measurements", "hold_of", "INTEGER"),
                    ("sub_measurements", "code", "TEXT DEFAULT ''"),
                    ("sub_measurements", "code_no", "INTEGER"),
                    ("subcontract_orders", "mb_code_seq", "INTEGER DEFAULT 0"),
                    ("subcontract_items", "boq_key", "TEXT DEFAULT ''"),
                    ("work_orders", "boq_id", "INTEGER"),
                    ("boq_lines", "material", "TEXT DEFAULT ''"),
                    ("boq_lines", "group_code", "TEXT DEFAULT ''"),
                    ("schedule_tasks", "percent", "DOUBLE PRECISION DEFAULT 0"),
                    ("site_diaries", "amendments", "TEXT DEFAULT ''"),
                    ("schedule_activities", "boq_key", "TEXT DEFAULT ''"),
                    ("diary_labour", "worker_ids", "TEXT DEFAULT ''"),
                    ("diary_labour", "nature_of_work", "TEXT DEFAULT ''"),
                    ("worker_screenings", "contractor_name", "TEXT DEFAULT ''"),
                    ("worker_screenings", "father_name", "TEXT DEFAULT ''"),
                    ("worker_screenings", "dob", "TEXT DEFAULT ''"),
                    ("worker_screenings", "sex", "TEXT DEFAULT ''"),
                    ("worker_screenings", "marital_status", "TEXT DEFAULT ''"),
                    ("worker_screenings", "children", "INTEGER DEFAULT 0"),
                    ("worker_screenings", "mother_tongue", "TEXT DEFAULT ''"),
                    ("worker_screenings", "other_languages", "TEXT DEFAULT ''"),
                    ("worker_screenings", "emergency_contact", "TEXT DEFAULT ''"),
                    ("worker_screenings", "phone", "TEXT DEFAULT ''"),
                    ("worker_screenings", "signature", "TEXT DEFAULT ''"),
                    ("worker_screenings", "signed_at", "TEXT DEFAULT ''"),
                    ("worker_screenings", "identification_mark", "TEXT DEFAULT ''"),
                    ("worker_screenings", "vision_normal", "BOOLEAN DEFAULT TRUE"),
                    ("worker_screenings", "vision_problem", "TEXT DEFAULT ''"),
                    ("worker_screenings", "health_normal", "BOOLEAN DEFAULT TRUE"),
                    ("worker_screenings", "health_problem", "TEXT DEFAULT ''"),
                    ("worker_screenings", "weight_kg", "DOUBLE PRECISION DEFAULT 0"),
                    ("worker_screenings", "height_cm", "DOUBLE PRECISION DEFAULT 0"),
                    ("worker_screenings", "blood_group", "TEXT DEFAULT ''"),
                    ("worker_screenings", "education", "TEXT DEFAULT '[]'"),
                    ("worker_screenings", "experience", "TEXT DEFAULT '[]'"),
                    ("worker_screenings", "certificates_verified", "BOOLEAN DEFAULT FALSE"),
                    ("worker_screenings", "trial_briefed", "BOOLEAN DEFAULT FALSE"),
                    ("worker_screenings", "safety_officer_name", "TEXT DEFAULT ''"),
                    ("worker_screenings", "pan", "TEXT DEFAULT ''"),
                    ("worker_screenings", "aadhaar", "TEXT DEFAULT ''"),
                    ("boq_lines", "rate_only", "BOOLEAN DEFAULT FALSE"),
                    ("boq_lines", "ro_quantity", "FLOAT DEFAULT 0"),
                    ("sub_bills", "entry_mode", "TEXT DEFAULT ''"),
                    ("sub_bills", "scan_file_id", "INTEGER"),
                    ("sub_bills", "scan_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "scan_type", "TEXT DEFAULT ''"),
                    ("sub_bills", "scan_size", "INTEGER DEFAULT 0"),
                    ("sub_bills", "scan_amount", "DOUBLE PRECISION"),
                    ("sub_bills", "scan_by_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "scan_at", "TEXT DEFAULT ''"),
                    ("sub_bills", "back_charges", "FLOAT DEFAULT 0"),
                    ("measurement_dimensions", "nom", "DOUBLE PRECISION"),
                    ("measurement_dimensions", "is_heading", "BOOLEAN DEFAULT FALSE"),
                    ("sub_bills", "bill_date", "TEXT DEFAULT ''"),
                    ("sub_bills", "work_type", "TEXT DEFAULT ''"),
                    ("sub_bills", "work_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "hsn_sac", "TEXT DEFAULT ''"),
                    ("sub_bills", "debit_notes", "DOUBLE PRECISION DEFAULT 0"),
                    ("sub_bills", "submitted_by", "INTEGER"),
                    ("sub_bills", "submitted_by_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "submitted_at", "TEXT DEFAULT ''"),
                    ("sub_bills", "approved_by_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "accepted_by_name", "TEXT DEFAULT ''"),
                    ("sub_bills", "accepted_at", "TEXT DEFAULT ''"),
                    # Files made smaller, and a file kept twice stored once.
                    ("project_files", "original_size", "INTEGER DEFAULT 0"),
                    ("project_files", "blob_of", "INTEGER"),
                ):
                    conn.execute(text(
                        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_bills_approval_status "
                    "ON bills (approval_status)"))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_invoices_approval_status "
                    "ON invoices (approval_status)"))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_employees_permission_role "
                    "ON employees (permission_role)"))
                for table in ("invoices", "bills", "quotes", "attendance"):
                    conn.execute(text(
                        f"CREATE INDEX IF NOT EXISTS ix_{table}_job ON {table} (job_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 42: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Which project allocation a subcontract BOQ line spends. Nullable:
            # every order raised before budgets existed has none, and stays
            # valid without one.
            try:
                conn.execute(text(
                    "ALTER TABLE subcontract_items "
                    "ADD COLUMN IF NOT EXISTS budget_id INTEGER"))
                conn.execute(text(
                    "CREATE INDEX IF NOT EXISTS ix_subcontract_items_budget "
                    "ON subcontract_items (budget_id)"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 43: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # The commercial terms a subcontract order carries beyond its
            # price, and the letterhead it prints on. All default to nothing,
            # so an order raised before they existed reads exactly as it did.
            try:
                for table, column, typedef in (
                    ("subcontract_orders", "retention_percent", "FLOAT DEFAULT 0"),
                    ("subcontract_orders", "retention_amount", "FLOAT DEFAULT 0"),
                    ("subcontract_orders", "mobilization_advance_percent", "FLOAT DEFAULT 0"),
                    ("subcontract_orders", "mobilization_advance_amount", "FLOAT DEFAULT 0"),
                    ("subcontract_orders", "advance_recovery_percent", "FLOAT DEFAULT 0"),
                    ("subcontract_items", "technical_spec", "TEXT DEFAULT ''"),
                    ("subcontract_items", "boq_parts", "TEXT DEFAULT ''"),
                    ("subcontract_items", "material", "VARCHAR DEFAULT ''"),
                    ("subcontract_items", "heading_level", "INTEGER DEFAULT 0"),
                    ("business_units", "logo_url", "TEXT DEFAULT ''"),
                ):
                    conn.execute(text(
                        f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step 44: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # BOQ item master: new columns on items and BOQ lines. Additive, defaulted, safe on a live database.
            try:
                for table, column, typedef in ITEM_MASTER_COLUMNS:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step item master: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Site-wise item pricing: the columns an earlier shape of site_item_rates did not have. Only where the table exists.
            try:
                have = {r[0] for r in conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")).fetchall()}
                for table, column, typedef in SITE_RATE_COLUMNS:
                    if table in have:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step site rates: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Payroll columns on the HR tables.
            try:
                for table, column, typedef in HR_PAYROLL_COLUMNS:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step payroll columns: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # One overtime entry per person per day: drop older duplicates, then enforce it.
            try:
                # Only while the index is missing: the clean-up scans the whole table, and once the index exists a
                # duplicate cannot be added, so there is nothing left to remove on any later start-up.
                if not conn.has_index("uq_overtime_employee_date"):
                    conn.execute(text(OVERTIME_DEDUPE))
                    conn.execute(text(OVERTIME_UNIQUE))
                    conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step overtime unique: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # The Store module's outward tables: columns added after the tables were first made. A database that has no store tables yet is not an error.
            try:
                have = {r[0] for r in conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")).fetchall()}
                for table, column, typedef in STORE_OUTWARD_COLUMNS + SITE_PLAN_COLUMNS:
                    if table in have:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step store outward: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Subcontract controls: close-out, LD, the BG register, two-signature retention releases.
            try:
                for table, column, pg_type, _ in SUBCONTRACT_CONTROL_COLUMNS:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {pg_type}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step subcontract controls: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Supplier bills' GST split, credit and reverse charge; the e-way bill's generation time.
            try:
                for table, column, pg_type, _ in BILL_GST_COLUMNS:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {pg_type}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step bill gst: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

            # Quality: the workflow columns. Additive, defaulted, safe on a live database.
            try:
                for table, column, typedef in QUALITY_COLUMNS + ACCOUNTS_COLUMNS + WEBSITE_COLUMNS:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {typedef}"))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step quality: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass
            try:
                conn.execute(text(SCHEDULE_BACKFILL))
                conn.execute(text(LOCATION_BACKFILL))
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step service schedule: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass
            try:
                cols = {r[0] for r in conn.execute(text(
                    "SELECT column_name FROM information_schema.columns WHERE table_name = 'assets'")).fetchall()}
                rename_asset_make_to_brand(conn, cols)
                conn.commit()
            except Exception:
                MIGRATION_ERRORS.append(f"migration step asset brand: {sys.exc_info()[1]}")
                try:
                    conn.rollback()
                except Exception:
                    pass

    except Exception as e:
        print(f"Column check skipped: {e}")


def migrate_sqlite():
    """Add missing columns to existing tables for SQLite."""
    if not DATABASE_URL.startswith("sqlite"):
        return
    try:
        with engine.connect() as conn:
            # Helper: add column if not exists
            def add_col(table, column, typedef):
                try:
                    cols = [r[1] for r in conn.execute(text(f"PRAGMA table_info({table})")).fetchall()]
                    if column not in cols:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {typedef}"))
                        print(f"  Added {column} to {table}")
                except Exception:
                    pass

            # Approval chain columns on invoices
            add_col("invoices", "approval_status", "VARCHAR DEFAULT 'none'")
            add_col("invoices", "submitted_by", "INTEGER")
            add_col("invoices", "current_approval_step", "INTEGER DEFAULT 0")

            # Approval chain columns on bills
            add_col("bills", "approval_status", "VARCHAR DEFAULT 'none'")
            add_col("bills", "submitted_by", "INTEGER")
            add_col("bills", "current_approval_step", "INTEGER DEFAULT 0")
            add_col("bills", "rejection_reason", "VARCHAR DEFAULT ''")

            # What a member of staff is allowed to do in the portal, set by HR.
            add_col("employees", "permission_role", "VARCHAR DEFAULT 'staff'")
            add_col("employees", "org_email", "VARCHAR DEFAULT ''")
            add_col("employees", "credentials_email_status", "VARCHAR DEFAULT ''")
            add_col("employees", "credentials_email_at", "VARCHAR DEFAULT ''")
            add_col("store_batch", "on_hold", "BOOLEAN NOT NULL DEFAULT 0")
            add_col("store_batch", "lot_status", "VARCHAR DEFAULT ''")
            add_col("store_batch", "expired_noted", "BOOLEAN DEFAULT 0")
            add_col("store_rejection", "ncr_id", "INTEGER")
            add_col("store_rejection", "batch_id", "INTEGER")
            add_col("store_rejection", "rejected_by", "VARCHAR DEFAULT ''")
            add_col("store_issue_line", "fefo_reason", "VARCHAR DEFAULT ''")
            add_col("store_issue_line", "fefo_skipped", "VARCHAR DEFAULT ''")
            add_col("store_issue_line", "fefo_by", "VARCHAR DEFAULT ''")
            add_col("store_issue_line", "fefo_at", "VARCHAR DEFAULT ''")
            add_col("erp_items", "shelf_life_applicable", "BOOLEAN DEFAULT 0")
            add_col("erp_items", "shelf_life_days", "INTEGER")
            add_col("erp_items", "expiry_tracking", "BOOLEAN DEFAULT 0")
            add_col("store_batch_hold", "inspection_ref", "VARCHAR DEFAULT ''")
            add_col("qc_ncrs", "origin", "VARCHAR DEFAULT ''")
            add_col("qc_ncrs", "auto_key", "VARCHAR")
            add_col("qc_ncrs", "store_batch_id", "INTEGER")
            add_col("jobs", "timezone", "VARCHAR DEFAULT ''")
            for statement in ("CREATE UNIQUE INDEX IF NOT EXISTS uq_qc_ncr_auto_key ON qc_ncrs (auto_key)",
                              "CREATE UNIQUE INDEX IF NOT EXISTS uq_cube_result_age ON qc_cube_results (set_id, age_days)"):
                try:
                    conn.execute(text(statement))
                except Exception:
                    pass
            add_col("erp_items", "dup_key", "VARCHAR")
            add_col("erp_items", "merged_into_id", "INTEGER")
            add_col("erp_items", "merged_at", "VARCHAR DEFAULT ''")
            add_col("erp_items", "merged_by", "VARCHAR DEFAULT ''")
            try:
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_erp_items_dup_key ON erp_items (dup_key)"))
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_erp_items_merged_into_id ON erp_items (merged_into_id)"))
            except Exception:
                pass
            try:
                conn.execute(text("CREATE INDEX IF NOT EXISTS ix_store_inward_log_doc ON store_inward_log (doc_type, doc_id)"))
            except Exception:
                pass                                  # the table is made by create_all with the index on a new database
            add_col("assets", "fuel_norm_lph", "FLOAT")
            add_col("assets", "tank_capacity_l", "FLOAT")
            add_col("asset_logs", "day_key", "VARCHAR")
            add_col("plant_rental_invoices", "verification_status", "VARCHAR DEFAULT ''")
            add_col("plant_rental_invoices", "expected_at_review", "FLOAT")
            add_col("plant_rental_invoices", "verified_by", "VARCHAR DEFAULT ''")
            add_col("plant_rental_invoices", "verified_on", "VARCHAR DEFAULT ''")
            add_col("plant_rental_invoices", "verification_note", "TEXT DEFAULT ''")
            add_col("plant_rentals", "return_meter", "FLOAT")
            add_col("plant_rentals", "return_condition", "VARCHAR DEFAULT ''")
            add_col("plant_rentals", "return_charges", "FLOAT DEFAULT 0")
            add_col("plant_rentals", "return_note", "TEXT DEFAULT ''")
            add_col("plant_rentals", "returned_by", "VARCHAR DEFAULT ''")
            add_col("plant_expenses", "approved_on", "VARCHAR DEFAULT ''")
            add_col("plant_expenses", "decision_note", "TEXT DEFAULT ''")
            try:
                conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_asset_logs_day_key ON asset_logs (day_key)"))
            except Exception:
                pass                                   # an older database with no logbook yet: create_all makes it with the index

            # Job costing: what each document was for.
            add_col("invoices", "job_id", "INTEGER")
            add_col("bills", "job_id", "INTEGER")
            add_col("bills", "purchase_order_id", "INTEGER")
            add_col("quotes", "job_id", "INTEGER")
            add_col("attendance", "job_id", "INTEGER")

            add_col("jobs", "retention_percent", "FLOAT DEFAULT 0")

            # Customer detail, for the contracts side.
            for column in ("code", "contact_person", "gstin", "pan", "address",
                           "city", "state", "pincode", "notes", "created_at"):
                add_col("contacts", column, "VARCHAR DEFAULT ''")
            for column in ("extra_permissions", "denied_permissions"):
                add_col("employees", column, "TEXT DEFAULT ''")
            add_col("contacts", "is_active", "BOOLEAN DEFAULT 1")
            add_col("measurements", "location", "TEXT DEFAULT ''")
            add_col("sub_measurements", "location", "TEXT DEFAULT ''")
            add_col("ra_bills", "submitted_by", "INTEGER")
            add_col("sub_bills", "submitted_by", "INTEGER")

            # Which project allocation a subcontract BOQ line spends.
            add_col("subcontract_items", "budget_id", "INTEGER")

            # What a subcontract order carries beyond its price.
            for column in ("retention_percent", "retention_amount",
                           "mobilization_advance_percent",
                           "mobilization_advance_amount", "advance_recovery_percent"):
                add_col("subcontract_orders", column, "FLOAT DEFAULT 0")
            add_col("subcontract_items", "technical_spec", "TEXT DEFAULT ''")
            add_col("subcontract_items", "boq_parts", "TEXT DEFAULT ''")
            add_col("subcontract_items", "material", "VARCHAR DEFAULT ''")
            add_col("subcontract_items", "heading_level", "INTEGER DEFAULT 0")
            add_col("business_units", "logo_url", "TEXT DEFAULT ''")
            for table, column, typedef in QUALITY_COLUMNS + ACCOUNTS_COLUMNS + WEBSITE_COLUMNS + ITEM_MASTER_COLUMNS + STORE_OUTWARD_COLUMNS + SITE_RATE_COLUMNS + SITE_PLAN_COLUMNS + HR_PAYROLL_COLUMNS:
                add_col(table, column, typedef.replace("BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0").replace("BOOLEAN DEFAULT TRUE", "BOOLEAN DEFAULT 1"))
            try:
                if conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='overtime_logs'")).fetchone() and not                         conn.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND name='uq_overtime_employee_date'")).fetchone():
                    conn.execute(text(OVERTIME_DEDUPE))
                    conn.execute(text(OVERTIME_UNIQUE))
            except Exception:
                MIGRATION_ERRORS.append(f"sqlite overtime unique: {sys.exc_info()[1]}")
            try:
                conn.execute(text(SCHEDULE_BACKFILL))
                conn.execute(text(LOCATION_BACKFILL))
            except Exception:
                MIGRATION_ERRORS.append(f"sqlite service schedule: {sys.exc_info()[1]}")
            try:
                rename_asset_make_to_brand(conn, {r[1] for r in conn.execute(text("PRAGMA table_info(assets)")).fetchall()})
            except Exception:
                MIGRATION_ERRORS.append(f"sqlite asset brand: {sys.exc_info()[1]}")

            # The goods receipt columns. Both migrations have to be fed, not
            # one: the Postgres list alone left every existing SQLite database
            # querying a column that was not there, and every screen touching
            # a purchase order returned a 500.
            add_col("bill_line_items", "po_line_id", "INTEGER")
            add_col("purchase_order_line_items", "item_code", "TEXT DEFAULT ''")
            add_col("purchase_order_line_items", "uom", "TEXT DEFAULT ''")
            # Below this the store is running out. Named erp_items, not items -
            # the Postgres entry said the latter and the whole stock screen
            # 500ed on a database that already existed.
            add_col("erp_items", "reorder_level", "FLOAT DEFAULT 0")
            add_col("erp_items", "last_rate", "FLOAT DEFAULT 0")
            add_col("clients", "gstin", "TEXT DEFAULT ''")
            add_col("clients", "state_code", "TEXT DEFAULT ''")
            add_col("jobs", "state_code", "TEXT DEFAULT ''")
            for t in ("ra_bills", "sub_bills"):
                add_col(t, "cgst_amount", "FLOAT DEFAULT 0")
                add_col(t, "sgst_amount", "FLOAT DEFAULT 0")
                add_col(t, "igst_amount", "FLOAT DEFAULT 0")
                add_col(t, "place_of_supply", "TEXT DEFAULT ''")
            # The subcontract order as the Farvision walkthrough builds it.
            add_col("subcontract_items", "is_header", "BOOLEAN DEFAULT 0")
            add_col("subcontract_items", "tolerance_percent", "FLOAT DEFAULT 0")
            add_col("subcontract_orders", "labour_cess_percent", "FLOAT DEFAULT 0")
            add_col("subcontract_orders", "labour_cess_amount", "FLOAT DEFAULT 0")
            add_col("subcontract_orders", "billing_cycle", "TEXT DEFAULT ''")
            add_col("subcontract_orders", "payment_days", "INTEGER DEFAULT 0")
            add_col("subcontract_orders", "copied_from_id", "INTEGER")
            add_col("sub_bills", "labour_cess_percent", "FLOAT DEFAULT 0")
            add_col("sub_bills", "labour_cess_amount", "FLOAT DEFAULT 0")
            # Registration form, NoM and blocks, certificate of payment.
            add_col("contractors", "registered_project", "TEXT DEFAULT ''")
            add_col("contractors", "joining_date", "TEXT DEFAULT ''")
            add_col("contractors", "pin_code", "TEXT DEFAULT ''")
            add_col("contractors", "city", "TEXT DEFAULT ''")
            add_col("contractors", "state", "TEXT DEFAULT ''")
            add_col("contractors", "nature_of_work", "TEXT DEFAULT ''")
            add_col("contractors", "entity_type", "TEXT DEFAULT ''")
            add_col("contractors", "aadhaar", "TEXT DEFAULT ''")
            add_col("contractors", "bank_branch", "TEXT DEFAULT ''")
            add_col("contractors", "documents", "TEXT DEFAULT ''")
            add_col("contractors", "document_files", "TEXT DEFAULT '{}'")
            add_col("contractors", "document_names", "TEXT DEFAULT '{}'")
            add_col("contractors", "declaration_signed", "BOOLEAN DEFAULT 0")
            add_col("contractors", "registration_status", "TEXT DEFAULT 'APPROVED'")
            add_col("contractors", "registered_by", "INTEGER")
            add_col("contractors", "registered_by_name", "TEXT DEFAULT ''")
            add_col("contractors", "approved_by_name", "TEXT DEFAULT ''")
            add_col("contractors", "approved_at", "TEXT DEFAULT ''")
            add_col("contractors", "rejection_reason", "TEXT DEFAULT ''")
            add_col("sub_measurements", "multiplier", "FLOAT DEFAULT 1")
            add_col("sub_measurements", "section", "TEXT DEFAULT ''")
            add_col("sub_measurements", "block_label", "TEXT DEFAULT ''")
            add_col("sub_measurements", "group_ref", "TEXT DEFAULT ''")
            add_col("sub_measurements", "kind", "TEXT DEFAULT ''")
            add_col("sub_measurements", "hold_of", "INTEGER")
            add_col("sub_measurements", "code", "TEXT DEFAULT ''")
            add_col("sub_measurements", "code_no", "INTEGER")
            add_col("subcontract_orders", "mb_code_seq", "INTEGER DEFAULT 0")
            add_col("subcontract_items", "boq_key", "TEXT DEFAULT ''")
            add_col("work_orders", "boq_id", "INTEGER")
            add_col("boq_lines", "material", "TEXT DEFAULT ''")
            add_col("boq_lines", "group_code", "TEXT DEFAULT ''")
            add_col("schedule_tasks", "percent", "FLOAT DEFAULT 0")
            add_col("site_diaries", "amendments", "TEXT DEFAULT ''")
            add_col("schedule_activities", "boq_key", "TEXT DEFAULT ''")
            add_col("boq_lines", "rate_only", "BOOLEAN DEFAULT 0")
            add_col("boq_lines", "ro_quantity", "FLOAT DEFAULT 0")
            add_col("sub_bills", "entry_mode", "TEXT DEFAULT ''")
            add_col("sub_bills", "scan_file_id", "INTEGER")
            add_col("sub_bills", "scan_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "scan_type", "TEXT DEFAULT ''")
            add_col("sub_bills", "scan_size", "INTEGER DEFAULT 0")
            add_col("sub_bills", "scan_amount", "FLOAT")
            add_col("sub_bills", "scan_by_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "scan_at", "TEXT DEFAULT ''")
            add_col("sub_bills", "back_charges", "FLOAT DEFAULT 0")
            add_col("measurement_dimensions", "nom", "FLOAT")
            add_col("measurement_dimensions", "is_heading", "BOOLEAN DEFAULT 0")
            add_col("sub_bills", "bill_date", "TEXT DEFAULT ''")
            add_col("sub_bills", "work_type", "TEXT DEFAULT ''")
            add_col("sub_bills", "work_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "hsn_sac", "TEXT DEFAULT ''")
            add_col("sub_bills", "debit_notes", "FLOAT DEFAULT 0")
            add_col("sub_bills", "submitted_by", "INTEGER")
            add_col("sub_bills", "submitted_by_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "submitted_at", "TEXT DEFAULT ''")
            add_col("sub_bills", "approved_by_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "accepted_by_name", "TEXT DEFAULT ''")
            add_col("sub_bills", "accepted_at", "TEXT DEFAULT ''")
            add_col("project_files", "original_size", "INTEGER DEFAULT 0")
            add_col("project_files", "blob_of", "INTEGER")
            add_col("diary_labour", "worker_ids", "TEXT DEFAULT ''")
            add_col("diary_labour", "nature_of_work", "TEXT DEFAULT ''")
            for table, column, _, lite_type in SUBCONTRACT_CONTROL_COLUMNS + BILL_GST_COLUMNS:
                add_col(table, column, lite_type)
            add_col("worker_screenings", "contractor_name", "TEXT DEFAULT ''")
            add_col("worker_screenings", "father_name", "TEXT DEFAULT ''")
            add_col("worker_screenings", "dob", "TEXT DEFAULT ''")
            add_col("worker_screenings", "sex", "TEXT DEFAULT ''")
            add_col("worker_screenings", "marital_status", "TEXT DEFAULT ''")
            add_col("worker_screenings", "children", "INTEGER DEFAULT 0")
            add_col("worker_screenings", "mother_tongue", "TEXT DEFAULT ''")
            add_col("worker_screenings", "other_languages", "TEXT DEFAULT ''")
            add_col("worker_screenings", "emergency_contact", "TEXT DEFAULT ''")
            add_col("worker_screenings", "phone", "TEXT DEFAULT ''")
            add_col("worker_screenings", "signature", "TEXT DEFAULT ''")
            add_col("worker_screenings", "signed_at", "TEXT DEFAULT ''")
            add_col("worker_screenings", "identification_mark", "TEXT DEFAULT ''")
            add_col("worker_screenings", "vision_normal", "BOOLEAN DEFAULT 1")
            add_col("worker_screenings", "vision_problem", "TEXT DEFAULT ''")
            add_col("worker_screenings", "health_normal", "BOOLEAN DEFAULT 1")
            add_col("worker_screenings", "health_problem", "TEXT DEFAULT ''")
            add_col("worker_screenings", "weight_kg", "FLOAT DEFAULT 0")
            add_col("worker_screenings", "height_cm", "FLOAT DEFAULT 0")
            add_col("worker_screenings", "blood_group", "TEXT DEFAULT ''")
            add_col("worker_screenings", "education", "TEXT DEFAULT '[]'")
            add_col("worker_screenings", "experience", "TEXT DEFAULT '[]'")
            add_col("worker_screenings", "certificates_verified", "BOOLEAN DEFAULT 0")
            add_col("worker_screenings", "trial_briefed", "BOOLEAN DEFAULT 0")
            add_col("worker_screenings", "safety_officer_name", "TEXT DEFAULT ''")
            add_col("worker_screenings", "pan", "TEXT DEFAULT ''")
            add_col("worker_screenings", "aadhaar", "TEXT DEFAULT ''")

            # Create approval_chains table
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS approval_chains (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_id INTEGER,
                    entity_type VARCHAR NOT NULL,
                    entity_id INTEGER NOT NULL,
                    employee_id INTEGER,
                    approver_id INTEGER,
                    level VARCHAR DEFAULT '',
                    step INTEGER DEFAULT 1,
                    status VARCHAR DEFAULT 'pending',
                    notes TEXT DEFAULT '',
                    decided_at VARCHAR DEFAULT '',
                    created_at VARCHAR DEFAULT ''
                )
            """))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_approval_chains_entity ON approval_chains (entity_type, entity_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_approval_chains_approver ON approval_chains (approver_id, status)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_approval_chains_client ON approval_chains (client_id)"))
            conn.commit()
            print("SQLite approval chain migration complete")
    except Exception as e:
        print(f"SQLite migration skipped: {e}")
