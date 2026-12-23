"""Store - the item list: the materials a store keeps, one list per store. New table, made by create_all at start-up.

A store's list is what is put on it here and whatever it has ever held (services/store_items.py). Stock itself is never kept
here: received, issued and in stock are read from the stock ledger."""
from datetime import datetime

from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint

from app.db.session import Base


class DBStoreListItem(Base):
    __tablename__ = "store_list_item"
    __table_args__ = (UniqueConstraint("store_id", "item_id", name="uq_store_list_item"),)

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    store_id = Column(Integer, ForeignKey("store_store.id"), nullable=False, index=True)
    item_id = Column(Integer, ForeignKey("erp_items.id"), nullable=False, index=True)
    added_by_name = Column(String, default="")
    created_at = Column(DateTime, default=datetime.now)


class DBStoreDefaultItem(Base):
    """The materials every store of a company starts with: the company's code list, brought in once
    (services/store_defaults.py). When the Master deletes a material the row stays with no item, so it is not brought back."""
    __tablename__ = "store_default_item"
    __table_args__ = (UniqueConstraint("client_id", "code", name="uq_store_default_item"),)

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id"), nullable=False, index=True)
    code = Column(String, nullable=False)                      # as on the code list; the item itself may have another
    item_id = Column(Integer, ForeignKey("erp_items.id"), nullable=True, index=True)
