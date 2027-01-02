"""Raised outside Accounts and not in the books yet: the list, and the ways in (services/into_books.py)."""
from typing import List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.auth import require_items_access, wo_actor
from app.db import get_db, get_read_db
from app.services import into_books

router = APIRouter()
DO = ("accounts.manage", "bills.pay")


class BillFromIn(BaseModel):
    keys: List[str]                          # "hire:12", "fuel:40"
    vendor_name: Optional[str] = ""          # only where the records name none
    invoice_no: Optional[str] = ""           # the supplier's own number
    bill_date: Optional[str] = ""


class InBooksIn(BaseModel):
    keys: List[str]
    note: str


@router.get("/api/money/not-in-books")
def not_in_books(request: Request, db: Session = Depends(get_read_db)):
    client = require_items_access(request, db, "bills.view_all")
    return into_books.waiting(db, client.id)


@router.post("/api/money/not-in-books/bill")
def bill_them(body: BillFromIn, request: Request, db: Session = Depends(get_db)):
    client, _, who = wo_actor(request, db, DO)
    return into_books.make_bill(db, client, body, who, request)


@router.post("/api/money/not-in-books/mark")
def mark_them(body: InBooksIn, request: Request, db: Session = Depends(get_db)):
    client, _, who = wo_actor(request, db, DO)
    return into_books.mark_in_books(db, client, body, who, request)


@router.delete("/api/money/not-in-books/mark/{link_id}")
def unmark_it(link_id: int, request: Request, db: Session = Depends(get_db)):
    client, _, _ = wo_actor(request, db, DO)
    return into_books.unmark(db, client, link_id, request)
