"""The person this request is being made by, and the small line at the foot of what they print.

Set when the sign-in is worked out (core/auth.py), so a document deep inside a route can say who it is from without every
route handing the person down. Unset for a scheduled job and for a partner on the portal, who are not staff."""
import contextvars
from typing import NamedTuple, Optional


class Person(NamedTuple):
    name: str
    employee_id: Optional[int] = None
    member_id: Optional[int] = None


CURRENT_PERSON = contextvars.ContextVar("current_person", default=None)


def clean_name(value):
    return " ".join(str(value or "").split())[:60]


def set_master(client):
    name = clean_name(client.contact_name)
    CURRENT_PERSON.set(Person("%s (Master)" % name if name else "Master"))


def set_colleague(member):
    CURRENT_PERSON.set(Person(clean_name(member.name) or clean_name((member.email or "").split("@")[0]), None, member.id))


def set_employee(emp):
    CURRENT_PERSON.set(Person(clean_name("%s %s" % (emp.first_name or "", emp.last_name or "")) or clean_name((emp.email or "").split("@")[0]), emp.id))


def prepared_line(company=""):
    """The line of a report or a statement, which nobody raised: whoever asked for it, else the company it is from."""
    person = CURRENT_PERSON.get()
    name = person.name if person is not None else clean_name(company)
    return "Prepared by: %s" % name if name else ""


def foot_sheets(book, line="", company=""):
    """Put the line at the foot of every printed page of a workbook. It is the page footer, not a cell: nothing read back from
    the sheet changes."""
    line = line or prepared_line(company)
    if not line:
        return book
    for ws in book.worksheets:
        for footer in (ws.oddFooter, ws.evenFooter, ws.firstFooter):
            footer.center.text, footer.center.size, footer.center.color = line.replace("&", "&&"), 7, "888888"
            if not footer.right.text:
                footer.right.text, footer.right.size = "Page &P of &N", 7
    return book
