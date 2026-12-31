"""A project's own budget: what the work will cost us, line by line, against what the client's BOQ pays.

The client's BOQ gives a rate for every line. The budget gives ours: for each BOQ line the material, the labour and
anything else that goes into one unit of it (a cubic metre of M25 needs so many bags of cement and so many man-days).
The difference is the profit - per line, per section and for the project - before any of the work is bought or done.
"""
from datetime import datetime

from sqlalchemy import Column, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from app.db.session import Base


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class DBBoqBudget(Base):
    """The budget of one project as a whole: the overheads and contingency added on top of the direct cost, and where the
    budget stands on its way to approval (services/budget_approval.py)."""
    __tablename__ = "boq_budgets"
    __table_args__ = (UniqueConstraint("client_id", "job_id", name="uq_boq_budget"),)

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    overhead_percent = Column(Float, default=0.0)             # site and head-office overheads, as a share of direct cost
    contingency_percent = Column(Float, default=0.0)          # kept back for what is not foreseen, the same way
    note = Column(Text, default="")
    updated_by_name = Column(String, default="")
    updated_at = Column(String, default=_now)
    # '' or DRAFT being prepared | SUBMITTED | SENT_BACK | APPROVED. A budget from before this is '', and in use as it was.
    status = Column(String, default="")
    submitted_by = Column(Integer, nullable=True)             # the member of staff; empty when the Master or a colleague sent it
    submitted_by_name = Column(String, default="")
    submitted_at = Column(String, default="")
    sent_note = Column(Text, default="")
    sent_cost = Column(Float, default=0.0)                    # what it came to, and how much of the BOQ it covered, as it was sent
    sent_lines = Column(Integer, default=0)
    sent_of_lines = Column(Integer, default=0)
    sent_back_by_name = Column(String, default="")
    sent_back_at = Column(String, default="")
    sent_back_reason = Column(Text, default="")
    # The last approval. Kept when the budget is changed afterwards, so the screen can say what was approved and when.
    approved_by_name = Column(String, default="")
    approved_at = Column(String, default="")
    approved_cost = Column(Float, default=0.0)
    approved_lines = Column(Integer, default=0)
    changed_by_name = Column(String, default="")              # who first changed it after that approval, and when
    changed_at = Column(String, default="")

    job = relationship("DBJob", viewonly=True)

    @property
    def number(self):
        """What it is called on its way up: the project it is for."""
        return (self.job.number or self.job.name or "") if self.job is not None else ""

    @property
    def amount(self):
        return self.sent_cost or 0.0


class DBBoqBudgetItem(Base):
    """One thing that goes into one unit of a BOQ line: a material, a kind of labour, a machine, a sub-contract.

    `coefficient` is how much of it one unit of the BOQ line takes, `rate` is what one unit of it costs us; the line
    cost per unit is the sum of coefficient x rate over its items. Tied to the BOQ line by its `key`, which stays the
    same through every revision of the BOQ, so a new revision does not lose the budget.
    """
    __tablename__ = "boq_budget_items"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False, index=True)
    boq_key = Column(String, nullable=False, index=True)
    kind = Column(String, default="MATERIAL")                 # MATERIAL | LABOUR | OTHER
    description = Column(String, default="")
    uom = Column(String, default="")
    coefficient = Column(Float, default=0.0)
    rate = Column(Float, default=0.0)
    # The budget's own wastage allowance on a material, as a share of its quantity. It is what the budget is costed at only
    # where the store has no norm for the material on this BOQ item (services/budget_wastage.py), and it is never
    # overwritten by a norm: it stays as typed, for reference and to fall back to.
    wastage_percent = Column(Float, default=0.0)
    item_code = Column(String, default="")                    # the item master's code, when a material came from it
    display_order = Column(Integer, default=0)
    updated_by_name = Column(String, default="")
    updated_at = Column(String, default=_now)
