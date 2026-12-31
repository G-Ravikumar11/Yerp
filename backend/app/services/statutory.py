"""Statutory deductions on a monthly payslip: Provident Fund, Employee State Insurance and Professional Tax.

Pure arithmetic over an employee's switches (pf_enabled, esi_enabled, pt_enabled, pt_state), the month's figures and the
rules in force that month, so the payslip, the salary-structure preview and the tests all work it out the same way. The
rules - rates, limits and slabs - change with the law, so they are data: LAW below is what the government has set, by the
pay month it applies from, and a company may keep its own (services.statutory_rules). These are for a month's pay:
somebody paid weekly or by the day is not given them (see applies_to).
"""
import math

from app.core.currency import money

PT_STATES = ("TS", "AP")
PT_STATE_NAMES = {"TS": "Telangana", "AP": "Andhra Pradesh"}
DEFAULT_PT_STATE = "TS"

# What each rule means:
#   pf.employee, pf.employer   per cent of the PF wage; the employer's is the pension (EPS) and what is left of it (EPF)
#   pf.max_wage                the PF wage counts only up to this (0: no maximum)
#   pf.min_percent             the PF wage is at least this much of the gross, whatever is called basic pay (0: no minimum)
#   pf.above                   who contributes on pay above max_wage: none, the employee alone, or both
#   pf.eps, pf.eps_max_wage    the pension's per cent, out of the employer's, and the wage it counts up to
#   esi.salary_limit           somebody is covered while their monthly salary is no more than this
#   whole                      rounded to whole rupees: PF to the nearest, ESI up, as the two offices do
#   pt                         by state: [gross up to and including, tax a month], the last with no limit (None)
_PT = {"TS": [[15000, 0], [20000, 150], [None, 200]], "AP": [[15000, 0], [20000, 150], [None, 200]]}
BEFORE = {
    "pf": {"employee": 12.0, "employer": 12.0, "max_wage": 15000.0, "min_percent": 0.0, "above": "none", "eps": 8.33, "eps_max_wage": 15000.0, "whole": False},
    "esi": {"employee": 0.75, "employer": 3.25, "salary_limit": 21000.0, "whole": False},
    "pt": _PT,
}
# From 17 September 2026 the PF ceiling is 25,000 (S.O. 5109(E) under the Code on Social Security, 2020), for the pension too;
# October is the first whole month of it. The Code's meaning of wages, by which allowances past half of the pay count as
# wages, puts the PF wage at 50% of the gross at least.
FROM_OCTOBER_2026 = {**BEFORE, "pf": {**BEFORE["pf"], "max_wage": 25000.0, "min_percent": 50.0, "eps_max_wage": 25000.0}}
LAW = (("0000-00", BEFORE), ("2026-10", FROM_OCTOBER_2026))


def _on(emp, flag):
    """A switch on the employee; an employee record from before the switches existed has them on."""
    value = getattr(emp, flag, None)
    return True if value is None else bool(value)


def applies_to(emp):
    """The statutory deductions are a monthly reckoning on a monthly salary: hourly, weekly and fortnightly pay is left as typed."""
    return (getattr(emp, "pay_frequency", None) or "monthly") == "monthly" and (getattr(emp, "salary", 0) or 0) > 0


def pf_wage(basic, gross=None, rules=None):
    """The wage PF is worked on: the basic pay, raised to the least share of the gross the rules ask, and held to the most
    they count (unless somebody contributes above it)."""
    pf = (rules or BEFORE)["pf"]
    wage = max(float(basic or 0), float(gross or 0) * pf["min_percent"] / 100.0, 0.0)
    return money(wage if pf["above"] != "none" else _held(wage, pf["max_wage"]))


def _held(wage, most):
    return min(wage, most) if most > 0 else wage


def _rupee(value, whole):
    return float(math.floor(value + 0.5)) if whole else money(value)


def provident_fund(emp, basic, gross=None, rules=None):
    """(employee PF, employer EPF, employer EPS) for the month. `rules` are the month's (statutory_rules.for_month); without
    them, the ones from before October 2026."""
    if not _on(emp, "pf_enabled") or not applies_to(emp):
        return 0.0, 0.0, 0.0
    pf = (rules or BEFORE)["pf"]
    wage = pf_wage(basic, gross, rules)
    held = _held(wage, pf["max_wage"])
    employee = _rupee(wage * pf["employee"] / 100.0, pf["whole"])
    employer = _rupee((wage if pf["above"] == "both" else held) * pf["employer"] / 100.0, pf["whole"])
    eps = min(_rupee(_held(wage, pf["eps_max_wage"]) * pf["eps"] / 100.0, pf["whole"]), employer)
    return employee, money(employer - eps), eps          # the EPF is what is left of the employer's share: 3.67% as a rule


def esi_applies(emp, gross, rules=None):
    """Whether somebody is covered is settled by the monthly salary, not by what one month came to: a highly paid person
    away for most of a month is not brought in, and overtime or a bonus does not put anybody out."""
    return (_on(emp, "esi_enabled") and applies_to(emp) and float(gross or 0) > 0
            and float(getattr(emp, "salary", 0) or 0) <= (rules or BEFORE)["esi"]["salary_limit"])


def state_insurance(emp, gross, rules=None):
    """(employee ESI, employer ESI) for the month, on the gross earned; nothing for a salary over the limit."""
    if not esi_applies(emp, gross, rules):
        return 0.0, 0.0
    esi, gross = (rules or BEFORE)["esi"], float(gross)
    share = lambda rate: float(math.ceil(round(gross * rate / 100.0, 4))) if esi["whole"] else money(gross * rate / 100.0)
    return share(esi["employee"]), share(esi["employer"])


def pt_state_of(emp):
    state = (getattr(emp, "pt_state", None) or DEFAULT_PT_STATE).strip().upper()
    return state if state in PT_STATES else DEFAULT_PT_STATE


def professional_tax(emp, gross, rules=None):
    """The month's professional tax by the gross and the employee's state slab."""
    if not _on(emp, "pt_enabled") or not applies_to(emp):
        return 0.0
    gross = float(gross or 0)
    for limit, tax in (rules or BEFORE)["pt"][pt_state_of(emp)]:
        if limit is None or gross <= limit:
            return float(tax)
    return 0.0


def employer_contributions(emp, basic, gross, rules=None):
    """What the company pays on top, for the payslip's employer columns."""
    _, epf, eps = provident_fund(emp, basic, gross, rules)
    _, esi = state_insurance(emp, gross, rules)
    return {"employer_pf": money(epf + eps), "employer_epf": epf, "employer_eps": eps, "employer_esi": esi}
