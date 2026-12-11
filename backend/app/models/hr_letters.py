"""Letters HR issues on the company's letterhead: offers, appointments, internships, experience and the like."""
from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, LargeBinary, String, Text

from app.db.session import Base


class DBHrLetter(Base):
    """One letter to one person. `fields` is what was typed into the form (JSON); `subject` and `body` are the
    letter's own words, written from those fields and then free for HR to change. The authorised signatory's place is
    left empty on the PDF the app makes, for a signature to be added; `signed_pdf` is the copy HR uploads once it is
    signed, and that copy is what is emailed when there is one."""
    __tablename__ = "hr_letters"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    number = Column(String, default="", index=True)
    kind = Column(String, nullable=False)                 # offer, appointment, internship, ... (documents/hr_letter.py)
    employee_id = Column(Integer, ForeignKey("employees.id"), nullable=True, index=True)
    name = Column(String, nullable=False)
    email = Column(String, default="")
    letter_date = Column(String, default="")              # YYYY-MM-DD
    fields = Column(Text, default="{}")
    subject = Column(String, default="")
    body = Column(Text, default="")
    signatory_title = Column(String, default="")
    signatory_name = Column(String, default="")
    status = Column(String, default="draft")              # draft, sent
    sent_at = Column(String, default="")
    sent_to = Column(String, default="")
    signed_pdf = Column(LargeBinary, nullable=True)
    signed_name = Column(String, default="")
    created_by = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String, default="")
