"""What was raised outside Accounts - hire bills, plant expenses, fuel, repairs, formwork hire, tender deposits - and how it got into the books."""
from datetime import datetime

from sqlalchemy import Column, Float, ForeignKey, Integer, String

from app.db.session import Base


class DBBooksLink(Base):
    """One record's way into the books: the supplier bill that carries it, or - with no bill - somebody's word that it was
    entered there already. While the bill is alive the record is not waiting any more (see services/into_books.py)."""
    __tablename__ = "books_links"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    source = Column(String, nullable=False, index=True)             # hire | expense | fuel | repair | formwork | emd | emd_return | sub_advance
    source_id = Column(Integer, nullable=False, index=True)
    bill_id = Column(Integer, nullable=True, index=True)            # bills.id; none: marked as already in the books
    amount = Column(Float, default=0.0)                             # how much of the record it covers
    paid_before = Column(Float, default=0.0)                        # what its own register already showed as paid then
    note = Column(String, default="")
    by_name = Column(String, default="")
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
