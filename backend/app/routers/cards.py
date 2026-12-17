import calendar
from datetime import date, datetime

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import ist, money
from ..database import get_db
from ..helpers import audit, changes, snapshot, to_dict
from ..models import CardCycleEdit, CardPayment, CreditCard, User
from ..security import guard

router = APIRouter(prefix="/api/cards", tags=["cards"])
# statement_amount was in the table and never accepted here, so a bill amount
# typed on the phone was dropped. The overview needs it for "still to pay".
FIELDS = ["bank", "last4", "credit_limit", "billing_day", "due_date", "statement_amount"]
#: Money fields an edit may empty (saved as 0).
CLEARABLE = ("credit_limit", "statement_amount")


def _due_on(day: int, y: int, m: int) -> date:
    day = max(1, min(day, 31))
    last = calendar.monthrange(y, m)[1]
    return date(y, m, min(day, last))


def _as_date(v) -> date | None:
    if v is None or isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, datetime):
        return v.date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def cycle_for(card: CreditCard, db: Session, today: date) -> dict:
    """money.card_cycle for a stored card, with its payments read in.

    A card with no bill date (older ones saved only the due day) is worked out
    as if the bill comes GRACE_DAYS before the due date, and says so
    (``estimated``). Shared by the cards screen, Home's bills, the digest and
    the alert pass, so all four agree on whether a bill is paid."""
    due_day, bill_day = money.card_days(card.billing_day, card.due_date)
    estimated = bill_day is None
    if estimated:
        bill_day = money.statement_day_for(due_day)
    pays = [(p.period, _as_date(p.paid_date)) for p in
            db.query(CardPayment).filter(CardPayment.card_id == card.id)
            .order_by(CardPayment.id.desc()).limit(24)]
    cy = money.card_cycle(bill_day, due_day, today, pays, _edits(card, db))
    cy.update(bill_day=bill_day, due_day=due_day, estimated=estimated)
    return cy


def _edits(card: CreditCard, db: Session) -> dict:
    out = {}
    for e in (db.query(CardCycleEdit).filter(CardCycleEdit.card_id == card.id)
              .order_by(CardCycleEdit.id.desc()).limit(24)):
        out[e.period] = {"stmt": _as_date(e.statement_date), "from": _as_date(e.period_from),
                         "to": _as_date(e.period_to), "due": _as_date(e.due_date)}
    return out


#: The four dates of one bill, by the names the card rows carry, so a form
#: filled from a row sends them straight back.
EDIT_KEYS = {"last_bill": "stmt", "period_from": "from", "period_to": "to", "pay_by": "due"}


def _apply_cycle_edit(c: CreditCard, body: dict, db: Session, old: dict | None) -> None:
    """Keep the dates typed for the latest bill, only when they differ from
    the automatic ones. Used by add (``old`` None) and edit alike.

    - Dates equal to the automatic dates for the card's (new) days, or
      ``cycle_auto`` with nothing changed: automatic, nothing stored.
    - Dates equal to what the edit screen was showing: left as they were. A
      form that sends the old dates back while the bill DAY changed must not
      pin them to the bill.
    - Otherwise they are this bill's dates, filed under its automatic month.
    """
    sent = {k: _as_date(body.get(k)) for k in EDIT_KEYS if body.get(k)}
    # The fields were just set from the request, so the due date may still
    # be the string that was sent.
    due_day, bill_day = money.card_days(c.billing_day, _as_date(c.due_date))
    auto = money.card_cycle(bill_day or money.statement_day_for(due_day), due_day, ist.today())
    periods = {auto["period"]} | ({old["period"]} if old else set())
    rows = (db.query(CardCycleEdit)
            .filter(CardCycleEdit.card_id == c.id, CardCycleEdit.period.in_(periods)).all())

    def clear():
        for r in rows:
            db.delete(r)
        db.commit()

    base = old or auto
    want = {EDIT_KEYS[k]: sent.get(k) or base[k] for k in EDIT_KEYS}
    untouched = old is not None and all(sent.get(k) in (None, old[k]) for k in EDIT_KEYS)
    asks_auto = str(body.get("cycle_auto")).lower() in ("1", "true")
    if not sent and not asks_auto:
        return                      # an older app that knows nothing of dates
    if all(want[v] == auto[k] for k, v in EDIT_KEYS.items()) or (asks_auto and untouched):
        clear()                     # automatic again
        return
    if untouched:
        return                      # shown dates sent back unchanged
    if not (want["from"] <= want["to"] <= want["stmt"] < want["due"]):
        raise HTTPException(422, "Dates must run: period from, period to, statement date, then due date.")
    if (want["to"] - want["from"]).days > 45 or (want["due"] - want["stmt"]).days > 60:
        raise HTTPException(422, "Those dates are too far apart for one bill. Check the statement.")
    now = ist.now()
    row = next((r for r in rows if r.period == auto["period"]), None)
    for r in rows:
        if r is not row:
            db.delete(r)
    if not row:
        row = CardCycleEdit(card_id=c.id, user_id=c.user_id, period=auto["period"], created_at=now)
        db.add(row)
    row.statement_date, row.period_from, row.period_to, row.due_date = (
        want["stmt"], want["from"], want["to"], want["due"])
    row.updated_at = now
    db.commit()


def _iso(d: date) -> str:
    return d.isoformat()


def _cycle_json(cy: dict) -> dict:
    t = cy["today"]
    return {
        "bill_day": cy["bill_day"], "due_day": cy["due_day"], "estimated": cy["estimated"],
        "last_bill": _iso(cy["last_bill"]), "pay_by": _iso(cy["pay_by"]),
        "cycle_period": cy["period"], "paid": cy["paid"], "days_left": cy["days_left"],
        "next_bill": _iso(cy["next_bill"]), "next_due_date": _iso(cy["next_due"]),
        "today_bill": _iso(t["bill"]), "today_due": _iso(t["due"]),
        "to_bill": t["to_bill"], "to_pay": t["to_pay"], "free_days": t["free_days"],
        "period_from": _iso(cy["period_from"]), "period_to": _iso(cy["period_to"]),
        "cycle_days": cy["cycle_days"], "grace_days": cy["grace_days"],
        "open_from": _iso(cy["open_from"]), "open_to": _iso(cy["open_to"]),
        "open_days": cy["open_days"], "open_done": cy["open_done"], "open_left": cy["open_left"],
        "free_max": cy["free_max"], "free_min": cy["free_min"],
        "edited": cy["edited"], "cycle_auto": not cy["edited"],
    }


def _payment_status(card: CreditCard, db: Session, today: date) -> dict:
    """The card's cycle, plus the older field names phones before 1.98 read
    (paid_this_month, next_due, days_until), now taken from the same cycle."""
    cy = cycle_for(card, db, today)
    last = (db.query(CardPayment)
            .filter(CardPayment.card_id == card.id)
            .order_by(CardPayment.paid_date.desc()).first())
    pay = None
    if cy["paid"]:
        pay = next((p for p in db.query(CardPayment).filter(CardPayment.card_id == card.id)
                    if (_as_date(p.paid_date) or date.min) >= cy["last_bill"]
                    or (p.paid_date is None and p.period == cy["period"])), None)
    due = cy["next_due"]
    return {
        **_cycle_json(cy),
        "period": cy["period"],
        "paid_this_month": cy["paid"],
        "paid_date": pay.paid_date.strftime("%d-%m-%Y") if pay and pay.paid_date else None,
        "last_paid": last.paid_date.strftime("%d-%m-%Y") if last and last.paid_date else None,
        "next_due": due.isoformat(),
        "next_due_fmt": due.strftime("%d-%m-%Y"),
        "days_until": (due - today).days,
    }


@router.get("/best")
def best(user: User = Depends(guard("cards", "view")), db: Session = Depends(get_db)):
    """The card that gives the longest interest-free wait for a purchase
    today, and each card's best day to buy."""
    rows = db.query(CreditCard).filter(CreditCard.user_id == user.id).limit(100).all()
    cards = []
    for c in rows:
        due_day = c.due_date.day if c.due_date else c.billing_day
        if not due_day:
            continue
        stmt, estimated = c.billing_day, False
        # The card form asks only for the due day and saves it in both
        # columns, so the statement day is usually unknown. Indian cards are
        # due about 20 days after the statement; estimate it that way and say so.
        if not stmt or stmt == due_day:
            stmt, estimated = money.statement_day_for(due_day), True
        cards.append({"id": c.id, "bank": c.bank, "last4": c.last4, "billing_day": stmt,
                      "due_date": c.due_date or date(2000, 1, due_day), "estimated": estimated})
    ranked = money.best_card(cards, ist.today())
    est = {c["id"]: c["estimated"] for c in cards}
    for r in ranked:
        r["estimated"] = est.get(r["id"], False)
    return {"cards": ranked}


@router.get("/overview")
def overview(user: User = Depends(guard("cards", "view")), db: Session = Depends(get_db)):
    """What the cards screen leads with: this month's total, the next bills,
    the month's bill and due days, the card to buy with today, and tips."""
    today = ist.today()
    cards = []
    for c in db.query(CreditCard).filter(CreditCard.user_id == user.id).limit(100):
        st = _payment_status(c, db, today)
        cards.append({"id": c.id, "bank": c.bank, "last4": c.last4,
                      "limit": float(c.credit_limit) if c.credit_limit else None,
                      "amount": float(c.statement_amount) if c.statement_amount else None,
                      "bill_day": None if st["estimated"] else st["bill_day"], "due_day": st["due_day"],
                      "cycle_bill_day": st["bill_day"],
                      "paid": st["paid_this_month"], "days_until": st["days_until"],
                      "next_due": date.fromisoformat(st["next_due"])})
    out = money.card_overview(cards, today)
    # The Cards screen's "Use today": the card with the most free days for a
    # purchase today, and from which date another card gives more.
    b = money.best_today([{"id": c["id"], "bill_day": c["cycle_bill_day"], "due_day": c["due_day"]}
                          for c in cards], today)
    if b:
        b["until"] = b["until"].isoformat() if b["until"] else None
    out["use_today"] = b
    return out


@router.get("")
def index(user: User = Depends(guard("cards", "view")), db: Session = Depends(get_db)):
    today = ist.today()
    out = []
    for c in db.query(CreditCard).filter(CreditCard.user_id == user.id).limit(500):
        d = to_dict(c)
        d.update(_payment_status(c, db, today))
        out.append(d)
    out.sort(key=lambda x: x["days_until"])
    return {"items": out}


@router.post("")
def create(body: dict = Body(...), user: User = Depends(guard("cards", "create")), db: Session = Depends(get_db)):
    now = ist.now()
    c = CreditCard(user_id=user.id, created_at=now, updated_at=now)
    for f in FIELDS:
        if body.get(f) not in ("", None):
            setattr(c, f, body[f])
    db.add(c); db.flush()
    # The bill dates typed on the add screen. Before the commit: dates that
    # are refused must not leave a card behind without them.
    _apply_cycle_edit(c, body, db, None)
    db.commit(); db.refresh(c)
    # No Reminder row any more. That was one monthly reminder fixed to the due
    # date it was created with, so editing the card's dates left it ringing on
    # the old day and marking the bill paid did not stop it. The scheduler's
    # card pass (scheduler.run_card_alerts) works the alerts out from the card
    # itself every day instead: bill date, 3 and 1 days before due, due day,
    # and daily when late, until it is marked paid.
    audit(db, user.id, "create", "card", c.id, {"label": f"{c.bank} ••{c.last4}"})
    return {"item": to_dict(c)}


@router.put("/{id}")
def update(id: int, body: dict = Body(...), user: User = Depends(guard("cards", "edit")), db: Session = Depends(get_db)):
    c = db.query(CreditCard).filter(CreditCard.id == id, CreditCard.user_id == user.id).first()
    if not c:
        raise HTTPException(404, "card not found")
    before = snapshot(c)
    # The dates the form was showing, before any day changes below.
    old = cycle_for(c, db, ist.today())
    for f in FIELDS:
        if f not in body:
            continue
        if body[f] in ("", None):
            # An emptied limit or bill amount is a change, not "leave it". It
            # used to be skipped, so clearing a wrong limit kept it for ever
            # and the edit log showed an update with no changes.
            if f in CLEARABLE:
                setattr(c, f, 0)
            continue
        setattr(c, f, body[f])
    _apply_cycle_edit(c, body, db, old)
    c.updated_at = ist.now(); db.commit(); db.refresh(c)
    # `c.card_name` was here, and CreditCard has no such column — so EVERY edit
    # raised AttributeError and returned 500. Worse than a plain crash, because
    # the commit above had already run: the change was saved, no audit row was
    # written, and the person was told the server had failed. They then edit it
    # again, and the log shows nothing either time.
    #
    # The same shape as the licence-issue bug this project already recorded —
    # a 500 from the AUDIT line, after the row was written. Anything between
    # commit() and return is on that footing and has to be attribute-safe.
    audit(db, user.id, "update", "card", id,
          {"label": f"{c.bank} ••{c.last4}" if c.last4 else (c.bank or f"card {id}"),
           "changes": changes(before, snapshot(c))})
    return {"item": to_dict(c)}


@router.delete("/{id}")
def delete(id: int, user: User = Depends(guard("cards", "delete")), db: Session = Depends(get_db)):
    c = db.query(CreditCard).filter(CreditCard.id == id, CreditCard.user_id == user.id).first()
    if not c:
        raise HTTPException(404, "card not found")
    label = f"{c.bank} ••{c.last4}"
    db.query(CardPayment).filter(CardPayment.card_id == id).delete()
    db.query(CardCycleEdit).filter(CardCycleEdit.card_id == id).delete()
    db.delete(c); db.commit()
    audit(db, user.id, "delete", "card", id, {"label": label})
    return {"deleted": id}


def _owned_card(id: int, user: User, db: Session) -> CreditCard:
    c = db.query(CreditCard).filter(CreditCard.id == id, CreditCard.user_id == user.id).first()
    if not c:
        raise HTTPException(404, "card not found")
    return c


@router.post("/{id}/pay")
def mark_paid(id: int, body: dict = Body(default={}), user: User = Depends(guard("cards", "edit")), db: Session = Depends(get_db)):
    """Mark a month's bill paid. Defaults to the current month, paid today."""
    c = _owned_card(id, user, db)
    today = ist.today()
    # Filed under the BILL's month, not today's: a bill made on 12 Dec and
    # paid on 1 Jan belongs to December's cycle.
    period = body.get("period") or cycle_for(c, db, today)["period"]
    paid_date = body.get("paid_date") or today.isoformat()
    row = db.query(CardPayment).filter(CardPayment.card_id == id, CardPayment.period == period).first()
    if row:
        row.paid_date = paid_date
        if body.get("amount") not in (None, ""):
            row.amount = body["amount"]
    else:
        row = CardPayment(card_id=id, user_id=user.id, period=period, paid_date=paid_date,
                          amount=body.get("amount") or c.statement_amount or None, created_at=ist.now())
        db.add(row)
    db.commit()
    audit(db, user.id, "card_paid", "card", id, {"label": f"{c.bank} ••{c.last4}", "period": period})
    return {"id": id, "period": period, "paid_date": paid_date}


@router.post("/{id}/unpay")
def mark_unpaid(id: int, body: dict = Body(default={}), user: User = Depends(guard("cards", "edit")), db: Session = Depends(get_db)):
    """Undo a payment for a month (defaults to current month)."""
    c = _owned_card(id, user, db)
    if body.get("period"):
        period = body["period"]
        db.query(CardPayment).filter(CardPayment.card_id == id, CardPayment.period == period).delete()
    else:
        # The current bill: whatever row made it count as paid, including one
        # filed under the month it was paid in by an older version.
        cy = cycle_for(c, db, ist.today())
        period = cy["period"]
        for p in db.query(CardPayment).filter(CardPayment.card_id == id).all():
            pd = _as_date(p.paid_date)
            if p.period == period or (pd is not None and pd >= cy["last_bill"]):
                db.delete(p)
    db.commit()
    return {"id": id, "period": period, "paid": False}


@router.get("/{id}/payments")
def payments(id: int, user: User = Depends(guard("cards", "view")), db: Session = Depends(get_db)):
    _owned_card(id, user, db)
    rows = (db.query(CardPayment).filter(CardPayment.card_id == id)
            .order_by(CardPayment.period.desc()).limit(36).all())

    def _label(period: str) -> str:
        try:
            y, m = period.split("-")
            return f"{calendar.month_abbr[int(m)]} {y}"
        except Exception:
            return period

    return {"items": [{
        "period": r.period, "period_label": _label(r.period),
        "paid_date": r.paid_date.strftime("%d-%m-%Y") if r.paid_date else None,
        "amount": float(r.amount) if r.amount is not None else None,
    } for r in rows]}
