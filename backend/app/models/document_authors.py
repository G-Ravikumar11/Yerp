"""Who raised each document: one row per document, written when it is first saved (services/document_authors.py)."""
from datetime import datetime

from sqlalchemy import Column, ForeignKey, Integer, String, UniqueConstraint

from app.db.session import Base


class DBDocumentAuthor(Base):
    __tablename__ = "document_authors"
    __table_args__ = (UniqueConstraint("doc_table", "doc_id", name="uq_document_author"),)

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    doc_table = Column(String, nullable=False)
    doc_id = Column(Integer, nullable=False)
    name = Column(String, default="")                   # as it stood that day: somebody's later change of name is not backdated
    employee_id = Column(Integer, nullable=True)        # empty for the Master and for a colleague signed in as the company
    member_id = Column(Integer, nullable=True)          # the colleague (team_members)
    created_at = Column(String, default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
