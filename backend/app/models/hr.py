"""Departments, employees, pay, attendance and leave."""
from datetime import datetime
import uuid

from sqlalchemy import Boolean, Column, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.session import Base


class DBDepartment(Base):
    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    description = Column(String, default="")
    color = Column(String, default="#00f0ff")
    icon = Column(String, default="building")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    client = relationship("DBClient", back_populates="departments")
    employees = relationship("DBEmployee", back_populates="department")


class DBEmployee(Base):
    __tablename__ = "employees"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True, index=True)
    reports_to = Column(Integer, ForeignKey("employees.id"), nullable=True, index=True)

    employee_id = Column(String, default="")
    # The person's number on the biometric attendance machines, where it is not the employee code above.
    biometric_id = Column(String, default="")
    # The random value a passkey is made under (WebAuthn's user handle): never the email or the employee id, so a passkey
    # says nothing about who it belongs to. Made once, the first time the person registers a phone.
    webauthn_user_handle = Column(String, default="")
    first_name = Column(String, nullable=False)
    last_name = Column(String, nullable=False)
    email = Column(String, nullable=False)
    # The address the organisation issued, for signing in and for their login email; `email` is their personal one.
    org_email = Column(String, default="", index=True)
    phone = Column(String, default="")
    address = Column(String, default="")

    job_title = Column(String, default="")
    role = Column(String, default="")
    # What this person may DO in the portal, decided by HR. Deliberately
    # separate from `role`, which is their place in the reporting line: a site
    # supervisor may need to raise costs without being anyone's manager, and a
    # department head may have no business touching payroll.
    permission_role = Column(String, default="staff", index=True)
    # What the owner has granted or withheld for this person on top of their
    # role. A role is a sensible starting point, not a straitjacket: one
    # supervisor may also settle bills, one manager may be kept out of payroll,
    # and neither should need a new role invented for them. Comma separated
    # permission keys; a denial beats a grant.
    extra_permissions = Column(Text, default="")
    denied_permissions = Column(Text, default="")
    # Seniority band (L1..L19). Kept separate from `role`, which describes what
    # the person does in the reporting line, not how senior they are.
    level = Column(String, default="", index=True)
    employment_type = Column(String, default="full_time")
    pay_frequency = Column(String, default="monthly")

    salary = Column(Float, default=0.0)
    hourly_rate = Column(Float, default=0.0)
    tax_rate = Column(Float, default=0.0)
    deductions = Column(Float, default=0.0)
    allowances = Column(Float, default=0.0)
    bonus = Column(Float, default=0.0)

    bank_name = Column(String, default="")
    bank_account = Column(String, default="")
    tax_id = Column(String, default="")
    bank_ifsc = Column(String, default="")           # 11-character IFSC for bank transfers

    # Statutory deductions, switchable per person. PT follows the state's slab: TS Telangana or AP Andhra Pradesh.
    pf_enabled = Column(Boolean, default=True)
    esi_enabled = Column(Boolean, default=True)
    pt_enabled = Column(Boolean, default=True)
    pt_state = Column(String, default="TS")
    probation_end_date = Column(String, nullable=True)   # YYYY-MM-DD; drives the probation-ending notice
    contract_end_date = Column(String, nullable=True)    # YYYY-MM-DD; drives the contract-expiry notice

    emergency_contact = Column(String, default="")
    emergency_phone = Column(String, default="")
    # Field staff with no fixed site: Job Lock lets them clock in anywhere.
    job_lock_exempt = Column(Boolean, default=False)
    # The Master's own attendance record (services/master_clock.py): made the first time the Master clocks in, signs in to
    # nothing, clocks in anywhere, is never marked absent and is never on the payroll.
    is_master = Column(Boolean, default=False)

    # Optional; the employee gives them in their own portal. Aadhaar is kept as 12 digits and shown masked to HR.
    gender = Column(String, default="")
    date_of_birth = Column(String, default="")      # YYYY-MM-DD; only the day and month are shown to colleagues
    aadhaar_no = Column(String, default="")
    pan_no = Column(String, default="")
    uan_no = Column(String, default="")
    esi_no = Column(String, default="")      # the ESIC insurance number; 10 digits (17 for an employer code)

    annual_leave_entitlement = Column(Float, default=25.0)
    sick_leave_entitlement = Column(Float, default=10.0)

    password_hash = Column(String, default="")
    # How the login email went: "" never sent, then sending, sent or failed. Never the password.
    credentials_email_status = Column(String, default="")
    credentials_email_at = Column(String, default="")
    work_location = Column(String, default="")
    latitude = Column(Float, default=0.0)
    longitude = Column(Float, default=0.0)

    start_date = Column(String, default="")
    end_date = Column(String, default="")
    status = Column(String, default="active", index=True)
    onboarding_complete = Column(Boolean, default=False)
    offboarding_complete = Column(Boolean, default=False)

    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    client = relationship("DBClient", back_populates="employees")
    department = relationship("DBDepartment", back_populates="employees")
    manager = relationship("DBEmployee", remote_side=[id], backref="direct_reports")
    payslips = relationship("DBPayslip", back_populates="employee")
    onboarding_items = relationship("DBOnboardingItem", back_populates="employee")
    attendance = relationship("DBAttendance")


class DBPayslip(Base):
    __tablename__ = "payslips"
    __table_args__ = (
        UniqueConstraint('client_id', 'number', name='uq_client_payslip_number'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    number = Column(String, index=True)

    period_start = Column(String, default="")
    period_end = Column(String, default="")
    pay_date = Column(String, default="")

    hours_worked = Column(Float, default=0.0)
    overtime_hours = Column(Float, default=0.0)
    overtime_rate = Column(Float, default=0.0)

    basic_salary = Column(Float, default=0.0)
    overtime_pay = Column(Float, default=0.0)
    bonus = Column(Float, default=0.0)
    allowances = Column(Float, default=0.0)
    gross_pay = Column(Float, default=0.0)

    tax_amount = Column(Float, default=0.0)
    tax_typed = Column(Boolean, default=False)       # the tax is HR's own figure, kept until they clear it
    insurance = Column(Float, default=0.0)
    retirement = Column(Float, default=0.0)
    other_deductions = Column(Float, default=0.0)
    total_deductions = Column(Float, default=0.0)

    net_pay = Column(Float, default=0.0)

    working_days = Column(Float, default=0.0)        # scheduled working days in the month
    lop_days = Column(Float, default=0.0)            # loss of pay: unpaid leave and unexplained absences
    paid_days = Column(Float, default=0.0)           # working_days - lop_days
    days_typed = Column(Boolean, default=False)      # the paid days are HR's own correction, not the attendance's count
    professional_tax = Column(Float, default=0.0)
    pf_wage = Column(Float, default=0.0)             # the wage PF was worked on, by the rules of the month; what the ECR declares
    employer_pf = Column(Float, default=0.0)         # the employer's share in all, 12% as a rule
    employer_epf = Column(Float, default=0.0)        # 3.67% share
    employer_eps = Column(Float, default=0.0)        # 8.33% pension share, capped at 1,250
    employer_esi = Column(Float, default=0.0)        # 3.25%
    # A salary advance taken back this month: typed by HR against the advance the person holds (money paid to them on
    # account, Accounts > Advances). When the payslip is released (marked paid) an adjustment receipt is written for
    # it, which is what brings their advance balance down; that receipt's id is kept so it is made once.
    advance_recovery = Column(Float, default=0.0)
    advance_entry_id = Column(Integer, nullable=True)
    # Approved expense claims paid with this salary: added to the net pay, outside the gross, so never taxed.
    reimbursement = Column(Float, default=0.0)

    status = Column(String, default="Draft", index=True)
    sent = Column(String, default="")
    notes = Column(String, default="")
    pay_frequency = Column(String, default="")

    tracking_id = Column(String, unique=True, index=True, default=lambda: str(uuid.uuid4()))
    open_count = Column(Integer, default=0)
    last_opened = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    employee = relationship("DBEmployee", back_populates="payslips")
    # What the pay is made of, line by line, when the company's salary structure was used. Gone with the payslip.
    lines = relationship("DBPayslipLine", cascade="all, delete-orphan", order_by="DBPayslipLine.sort_order, DBPayslipLine.id")


class DBPayComponent(Base):
    """One line of a company's salary structure: Basic is 40% of the monthly salary, PF is 12%, and so on.

    HR keeps this list. It is read when a payslip is created, never when one is viewed or downloaded.
    """
    __tablename__ = "pay_components"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    kind = Column(String, default="earning")             # earning | deduction
    basis = Column(String, default="percent")            # percent of the monthly salary | manual (HR types it on each payslip) | balance (what the others leave)
    percent = Column(Float, default=0.0)
    # Where the amount goes among the payslip's own totals: earning -> basic | allowance; deduction -> pf | esi | other.
    counts_as = Column(String, default="")
    sort_order = Column(Integer, default=0)
    is_active = Column(Boolean, default=True)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBEmployeePayPart(Base):
    """One part of an employee's own salary structure. Somebody with any of these is paid by them; everybody else by the
    company's list (DBPayComponent). PF and ESI are not parts: the law sets them, by the employee's own switches."""
    __tablename__ = "employee_pay_parts"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    kind = Column(String, default="earning")              # earning | deduction
    basis = Column(String, default="percent")             # percent of the monthly salary | fixed (so much a month) | balance
    percent = Column(Float, default=0.0)
    amount = Column(Float, default=0.0)                   # what a fixed part comes to in a full month
    counts_as = Column(String, default="")                # earning -> basic | allowance; deduction -> other
    sort_order = Column(Integer, default=0)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBPayslipLine(Base):
    """A payslip's own copy of one component: its name, how it was worked out and the amount, as they stood when it was
    made. Changing the salary structure afterwards does not touch payslips already issued."""
    __tablename__ = "payslip_lines"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    payslip_id = Column(Integer, ForeignKey("payslips.id"), nullable=False, index=True)
    # Also names the employee, so deleting an employee takes their payslip lines with them.
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    component_id = Column(Integer, nullable=True)         # which component it came from; not a link, so removing one keeps history
    name = Column(String, nullable=False)
    kind = Column(String, default="earning")
    basis = Column(String, default="percent")
    percent = Column(Float, default=0.0)
    counts_as = Column(String, default="")
    amount = Column(Float, default=0.0)
    sort_order = Column(Integer, default=0)


class DBSalaryRevision(Base):
    """One salary increment: what the monthly salary was, what it became and from which day. Kept so a payslip for an
    earlier period is made from the salary of the time."""
    __tablename__ = "salary_revisions"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    old_salary = Column(Float, default=0.0)
    new_salary = Column(Float, default=0.0)
    mode = Column(String, default="percent")             # how it was given: percent | amount
    percent = Column(Float, default=0.0)
    effective_date = Column(String, nullable=False)
    valid_until = Column(String, default="")             # the day the next review falls due; a year on unless HR says otherwise
    reason = Column(String, default="")
    changed_by = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBOnboardingItem(Base):
    __tablename__ = "onboarding_items"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)

    title = Column(String, nullable=False)
    description = Column(String, default="")
    category = Column(String, default="general")
    is_completed = Column(Boolean, default=False)
    completed_at = Column(String, default="")
    assigned_to = Column(String, default="")
    due_date = Column(String, default="")
    sort_order = Column(Integer, default=0)

    employee = relationship("DBEmployee", back_populates="onboarding_items")


class DBOnboardingTemplate(Base):
    __tablename__ = "onboarding_templates"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    items_json = Column(Text, default="[]")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBAttendance(Base):
    __tablename__ = "attendance"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    date = Column(String, nullable=False, index=True)
    clock_in = Column(String, default="")
    clock_out = Column(String, default="")
    total_hours = Column(Float, default=0.0)
    status = Column(String, default="present", index=True)
    check_type = Column(String, default="manual")
    ip_address = Column(String, default="")
    device_info = Column(String, default="")
    location_lat = Column(Float, default=0.0)
    location_lng = Column(Float, default=0.0)
    location_label = Column(String, default="")
    # How sure the phone was of the position (metres), which phone it was, and anything about the punch worth a second look.
    location_accuracy = Column(Float, default=0.0)
    device_id = Column(String, default="")
    location_flag = Column(String, default="")
    break_start = Column(String, default="")
    break_minutes = Column(Float, default=0.0)
    is_on_break = Column(Boolean, default=False)
    overtime_hours = Column(Float, default=0.0)
    overtime_announced = Column(Boolean, default=False)
    overtime_announced_by = Column(String, default="")
    # Which job the day was worked on, so labour reaches job costing. Left
    # empty for office staff and anyone whose time is not chargeable to a site.
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)
    notes = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBAttendanceSettings(Base):
    __tablename__ = "attendance_settings"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, unique=True)
    office_name = Column(String, default="Head Office")
    office_lat = Column(Float, default=0.0)
    office_lng = Column(Float, default=0.0)
    geofence_radius = Column(Float, default=200.0)
    work_start = Column(String, default="09:00")
    work_end = Column(String, default="17:30")
    grace_minutes = Column(Float, default=15.0)
    auto_clockout_hours = Column(Float, default=10.0)
    max_overtime_hours = Column(Float, default=4.0)
    allow_remote = Column(Boolean, default=True)
    require_location = Column(Boolean, default=True)
    # Job Lock: staff clock in only inside the fence of a site they are assigned to, or the office. Over allow_remote.
    job_lock = Column(Boolean, default=True)
    # A position less sure than this many metres is refused: a laptop, or a phone indoors, can be a kilometre out.
    max_gps_accuracy = Column(Float, default=150.0)
    # ISO weekday numbers, Monday = 1 through Sunday = 7.
    working_days = Column(String, default="1,2,3,4,5")
    # Whether signing in to the portal counts as starting a shift. Off means
    # people clock in deliberately, so opening the portal on a day off - to
    # read a payslip or upload a document - does not record attendance.
    auto_clock_in = Column(Boolean, default=True)
    # Device-locked clock-in: when on, only a punch signed by the person's approved phone counts. Off until every paid person
    # has an approved phone; only the Master turns it on.
    signed_clock_only = Column(Boolean, default=False)
    # This many late arrivals in a month cost late_penalty_lop days of pay.
    late_threshold = Column(Integer, default=3)
    late_penalty_lop = Column(Float, default=0.5)
    # Email each payslip as soon as the month is approved.
    auto_email_on_approval = Column(Boolean, default=False)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBPayrollMonth(Base):
    """Where a month's payroll stands: Draft, Approved, Paid, then Locked. A locked month is reopened only with a reason."""
    __tablename__ = "payroll_months"
    __table_args__ = (
        UniqueConstraint('client_id', 'month', name='uq_payroll_month'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    month = Column(String, nullable=False, index=True)   # YYYY-MM
    status = Column(String, default="Draft", index=True)
    approved_at = Column(String, default="")
    approved_by = Column(String, default="")
    paid_at = Column(String, default="")
    locked_at = Column(String, default="")
    locked_by = Column(String, default="")
    reopened_at = Column(String, default="")
    reopened_by = Column(String, default="")
    reopen_reason = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBOvertimeLog(Base):
    __tablename__ = "overtime_logs"
    __table_args__ = (
        UniqueConstraint('employee_id', 'date', name='uq_overtime_employee_date'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    date = Column(String, nullable=False)
    hours = Column(Float, default=0.0)
    reason = Column(String, default="")
    announced_by = Column(String, default="")
    status = Column(String, default="announced")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBEmployeeGoal(Base):
    __tablename__ = "employee_goals"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True, index=True)
    title = Column(String, nullable=False)
    description = Column(String, default="")
    target_value = Column(Float, default=100.0)
    current_value = Column(Float, default=0.0)
    unit = Column(String, default="%")
    category = Column(String, default="performance")
    priority = Column(String, default="medium")
    start_date = Column(String, default="")
    due_date = Column(String, default="")
    status = Column(String, default="in_progress")
    created_by = Column(String, default="HR")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    employee = relationship("DBEmployee")
    department = relationship("DBDepartment")


class DBDepartmentGoal(Base):
    __tablename__ = "department_goals"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False, index=True)
    title = Column(String, nullable=False)
    description = Column(String, default="")
    target_value = Column(Float, default=100.0)
    unit = Column(String, default="%")
    category = Column(String, default="performance")
    priority = Column(String, default="medium")
    start_date = Column(String, default="")
    due_date = Column(String, default="")
    created_by = Column(String, default="HR")
    is_assigned = Column(Boolean, default=False)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    department = relationship("DBDepartment")


class DBLeaveRequest(Base):
    __tablename__ = "leave_requests"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    leave_type = Column(String, default="annual")
    start_date = Column(String, nullable=False)
    end_date = Column(String, nullable=False)
    days = Column(Float, default=0.0)
    reason = Column(String, default="")
    status = Column(String, default="pending")
    approved_by = Column(String, default="")
    decided_at = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    employee = relationship("DBEmployee")


class DBLeaveLedger(Base):
    """One credit or debit to somebody's leave, when the company accrues leave month by month.

    accrual: a month's share of the year's entitlement. carry_forward: what came over from last year. lapse: what did
    not (negative). adjustment: HR's own correction, either way. Leave taken is not written here; it is read from the
    approved leave requests, so cancelling a request needs nothing undone. One entry per person, kind and period, so a
    job that runs twice credits once."""
    __tablename__ = "leave_ledger"
    __table_args__ = (
        UniqueConstraint('employee_id', 'leave_type', 'kind', 'period', name='uq_leave_ledger_entry'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    leave_type = Column(String, nullable=False)          # annual | sick
    kind = Column(String, nullable=False)                # accrual | carry_forward | lapse | adjustment
    period = Column(String, nullable=False)              # YYYY-MM for an accrual, YYYY for the year end, a stamp for an adjustment
    entry_date = Column(String, nullable=False, index=True)
    days = Column(Float, default=0.0)
    note = Column(String, default="")
    created_by = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBEmployeeSite(Base):
    """Which sites a person works on.

    A row per person per site rather than a column on the employee, because
    crews move and most of them are on more than one job in a season. No rows
    at all means no restriction - see employee_site_ids.
    """
    __tablename__ = "employee_sites"
    __table_args__ = (
        UniqueConstraint('employee_id', 'job_id', name='uq_employee_site'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBDepartmentSite(Base):
    """Which sites a department operates on.

    Same shape and the same rule as DBEmployeeSite: a department with no rows
    here runs on every site, so nothing changes until the owner narrows one.
    """
    __tablename__ = "department_sites"
    __table_args__ = (
        UniqueConstraint('department_id', 'job_id', name='uq_department_site'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBCustomHoliday(Base):
    """A day the business has marked as a holiday, on top of the public ones.

    It is the whole business's: every employee has it off, so it takes no part in who works where.
    The date is kept as YYYY-MM-DD, the way every other date in the app is."""
    __tablename__ = "custom_holidays"
    __table_args__ = (
        UniqueConstraint('client_id', 'date', name='uq_custom_holiday_day'),
    )

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    date = Column(String, nullable=False, index=True)
    name = Column(String, nullable=False)
    created_by = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBClockSelfie(Base):
    """The optional selfie a phone sends with a clock-in, kept for HR and the Master alone: it is not in the file store, so
    it never turns up in a site's photos or a file list. One per day's attendance record."""
    __tablename__ = "clock_selfies"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    attendance_id = Column(Integer, ForeignKey("attendance.id"), nullable=False, unique=True, index=True)
    data = Column(LargeBinary, nullable=False)
    taken_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))


class DBClockRefusal(Base):
    """A clock-in Job Lock turned away: who, when, where they were and why, for HR to read."""
    __tablename__ = "clock_refusals"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"), index=True)
    lat = Column(Float, default=0.0)
    lng = Column(Float, default=0.0)
    accuracy = Column(Float, default=0.0)
    distance_m = Column(Float, nullable=True)      # from the nearest place they may clock in
    nearest = Column(String, default="")
    reason = Column(String, default="")
    ip_address = Column(String, default="")
    device_info = Column(String, default="")


class DBEmployeeDevice(Base):
    """The one phone a member of staff clocks in from. Android: a key made inside the phone's secure hardware, of which the
    server holds the public half. iPhone: a passkey made by the phone for the website. It is PENDING until the Master
    approves it; approving a new one revokes the old."""
    __tablename__ = "employee_devices"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    kind = Column(String, nullable=False)                 # android_key | passkey
    device_id = Column(String, default="")                # Android: the app's install id. iPhone: empty.
    credential_id = Column(String, nullable=True, unique=True)   # iPhone: the passkey's id (base64url)
    public_key = Column(Text, default="")                 # Android: base64 of the EC P-256 key. iPhone: base64 of the passkey's key.
    sign_count = Column(Integer, default=0)
    aaguid = Column(String, default="")
    backup_state = Column(String, default="")             # information only
    model = Column(String, default="")
    os_version = Column(String, default="")
    app_version = Column(String, default="")
    browser = Column(String, default="")
    status = Column(String, default="PENDING", index=True)   # PENDING | APPROVED | REJECTED | REVOKED
    requested_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    approved_by_name = Column(String, default="")
    approved_at = Column(String, default="")
    revoked_at = Column(String, default="")
    revoke_reason = Column(String, default="")
    last_used_at = Column(String, default="")
    request_note = Column(String, default="")             # why the person is changing their phone, in their own words
    hardware_id = Column(String, default="")             # Android: a hash of the phone's own id, the same after the app is put on again


class DBClockChallenge(Base):
    """A one-time code for one clock-in or clock-out, asked for with the phone's position and kept with it, so the position
    that counts is the one the server saved and not one sent later with the signature. Good for two minutes, and once."""
    __tablename__ = "clock_challenges"

    id = Column(Integer, primary_key=True, index=True)
    nonce = Column(String, nullable=False, unique=True, index=True)     # 32 random bytes, base64url
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=False, index=True)
    device_record_id = Column(Integer, ForeignKey("employee_devices.id"), nullable=True)
    purpose = Column(String, nullable=False)              # in | out | register
    lat = Column(Float, default=0.0)
    lng = Column(Float, default=0.0)
    accuracy = Column(Float, default=0.0)
    mock_location = Column(Boolean, default=False)
    created_at = Column(String, default="")
    expires_at = Column(String, default="")
    used_at = Column(String, default="")


class DBSiteGeofence(Base):
    """Where a project's site is, for attendance: a point and how far from it
    still counts as on site. A clock-in inside it is tagged to the project -
    the man-hours land on the job they were worked on."""
    __tablename__ = "site_geofences"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True, unique=True)
    lat = Column(Float, default=0.0)
    lng = Column(Float, default=0.0)
    radius_m = Column(Float, default=300.0)
    set_by_name = Column(String, default="")
    updated_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
