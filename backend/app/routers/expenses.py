from datetime import date, datetime

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import ist
from .. import dialect, spending
from ..database import get_db
from ..helpers import audit, changes, snapshot, to_dict
from ..models import Expense, User
from ..security import guard

router = APIRouter(prefix="/api/expenses", tags=["expenses"])
FIELDS = ["kind", "category", "amount", "method", "txn_date", "note"]


@router.get("")
def index(month: str | None = None, kind: str | None = None,
          user: User = Depends(guard("expenses", "view")), db: Session = Depends(get_db)):
    filters = [Expense.user_id == user.id]
    if month:
        span = _month_span(month)
        if span:
            # A range, so the (user_id, txn_date) index serves it; the old
            # ym(txn_date) = :m wrapped the column in a function and scanned.
            filters += [Expense.txn_date >= span[0], Expense.txn_date < span[1]]
        else:
            filters.append(dialect.ym(Expense.txn_date) == month)
    if kind:
        filters.append(Expense.kind == kind)
    rows = (db.query(Expense).filter(*filters)
            .order_by(Expense.txn_date.desc(), Expense.id.desc()).limit(300).all())
    # Totals over EVERY matching row, in SQL. They were summed over the 300
    # rows listed, so a month with more entries showed wrong totals.
    sums = dict(db.query(Expense.kind, func.sum(Expense.amount))
                .filter(*filters).group_by(Expense.kind).all())
    income = float(sums.get("income") or 0)
    expense = float(sums.get("expense") or 0)
    return {"items": [to_dict(r) for r in rows], "totals": {"income": income, "expense": expense}}


#: How much history the suggestions and insights read: about two years of a
#: busy household, which is plenty and keeps each call to one small query.
HISTORY_ROWS = 3000


def _history(db: Session, uid: int) -> list[dict]:
    rows = (db.query(Expense.kind, Expense.category, Expense.amount,
                     Expense.txn_date, Expense.note)
            .filter(Expense.user_id == uid)
            .order_by(Expense.txn_date.desc(), Expense.id.desc())
            .limit(HISTORY_ROWS).all())
    return [{"kind": k, "category": c, "amount": float(a or 0), "txn_date": d, "note": n}
            for k, c, a, d, n in rows]


@router.get("/suggest")
def suggest(note: str = "", user: User = Depends(guard("expenses", "view")),
            db: Session = Depends(get_db)):
    """The category this description most likely belongs to, or null.
    Asked while typing, so it returns nothing rather than a weak guess."""
    note = (note or "").strip()[:120]
    return {"suggestion": spending.suggest_category(note, _history(db, user.id))}


@router.get("/insights")
def insights(user: User = Depends(guard("expenses", "view")), db: Session = Depends(get_db)):
    """Repeat payments, this month against the usual, and where it will end."""
    rows = _history(db, user.id)
    today = ist.today()
    rec = spending.recurring(rows, today)
    return {"recurring": rec,
            "recurring_per_month": round(sum(r["per_month"] for r in rec), 2),
            "outlook": spending.month_outlook(rows, today)}


def _month_span(month: str) -> tuple[date, date] | None:
    """[first day, first day of next month) for 'YYYY-MM', or None if malformed."""
    try:
        y, m = (int(p) for p in month.strip().split("-")[:2])
        start = date(y, m, 1)
    except (ValueError, TypeError):
        return None
    end = date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)
    return start, end


@router.post("")
def create(body: dict = Body(...), user: User = Depends(guard("expenses", "create")), db: Session = Depends(get_db)):
    try:
        amount = float(body.get("amount") or 0)
    except (TypeError, ValueError):
        raise HTTPException(422, "Amount must be a number")
    if amount <= 0:
        raise HTTPException(422, "Enter an amount greater than zero")
    if body.get("kind") not in (None, "", "expense", "income"):
        raise HTTPException(422, "Type must be either expense or income")
    now = ist.now()
    # category and txn_date are NOT NULL; fall back rather than letting a cleared
    # field surface as a database error.
    e = Expense(user_id=user.id, kind=body.get("kind") or "expense",
                category=(body.get("category") or "Others"),
                amount=amount, method=body.get("method"),
                txn_date=body.get("txn_date") or ist.today(),
                note=body.get("note"), created_at=now, updated_at=now)
    db.add(e); db.commit(); db.refresh(e)
    audit(db, user.id, "create", "expense", e.id, {"label": f"{e.category} {e.amount}"})
    return {"item": to_dict(e)}


@router.put("/{id}")
def update(id: int, body: dict = Body(...), user: User = Depends(guard("expenses", "edit")), db: Session = Depends(get_db)):
    e = db.query(Expense).filter(Expense.id == id, Expense.user_id == user.id).first()
    if not e:
        raise HTTPException(404, "expense not found")
    before = snapshot(e)
    for f in FIELDS:
        if f in body and body[f] not in ("", None):
            setattr(e, f, body[f])
    e.updated_at = ist.now(); db.commit(); db.refresh(e)
    audit(db, user.id, "update", "expense", id,
          {"label": f"{e.category} {e.amount}", "changes": changes(before, snapshot(e))})
    return {"item": to_dict(e)}


@router.delete("/{id}")
def delete(id: int, user: User = Depends(guard("expenses", "delete")), db: Session = Depends(get_db)):
    e = db.query(Expense).filter(Expense.id == id, Expense.user_id == user.id).first()
    if not e:
        raise HTTPException(404, "expense not found")
    label = f"{e.category} {e.amount}"
    db.delete(e); db.commit()
    audit(db, user.id, "delete", "expense", id, {"label": label})
    return {"deleted": id}
