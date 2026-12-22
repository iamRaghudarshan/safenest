"""The Alerts page (live bills and reminders) and the email's paid link."""
import html

from fastapi import APIRouter, Depends, Form
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from .. import alerts, ist
from ..database import get_db
from ..helpers import audit
from ..models import CardPayment, CreditCard, User
from ..security import get_current_user

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
public = APIRouter(prefix="/api/public", tags=["alerts"])


@router.get("")
def live(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Needs action / coming up, worked out now from the cards and reminders
    themselves — so what the page shows is never staler than the data."""
    return alerts.live(db, user.id, ist.now())


def _page(title: str, text: str, form: str = "") -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex">
<title>{html.escape(title)}</title></head>
<body style="margin:0;background:#EEF0F6;font-family:Segoe UI,Roboto,Arial,sans-serif;color:#111827">
<div style="max-width:420px;margin:12vh auto 0;background:#fff;border-radius:16px;padding:26px;box-shadow:0 1px 3px rgba(16,24,40,.08)">
<h1 style="font-size:20px;margin:0 0 8px">{html.escape(title)}</h1>
<p style="font-size:14px;color:#374151;line-height:1.5;margin:0">{html.escape(text)}</p>{form}</div></body></html>""",
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _resolve(t: str, db: Session):
    data = alerts.verify_paid(t)
    if not data:
        return None, None
    c = db.query(CreditCard).filter(CreditCard.id == data["card_id"],
                                    CreditCard.user_id == data["user_id"]).first()
    return data, c


@public.get("/card-paid", response_class=HTMLResponse)
def paid_ask(t: str = "", db: Session = Depends(get_db)):
    """Opening the link only ASKS. Mail scanners and link previews fetch every
    URL in an email, and a GET that marked the bill paid would let one of them
    do it before the person has paid anything."""
    data, c = _resolve(t, db)
    if not c:
        return _page("This link has expired",
                     "Open SafeNest and mark the bill paid from Credit Cards.")
    form = (f'<form method="post" style="margin-top:18px">'
            f'<input type="hidden" name="t" value="{html.escape(t, quote=True)}">'
            f'<button style="border:0;background:#2549E0;color:#fff;font-size:15px;font-weight:700;'
            f'border-radius:10px;padding:12px 18px;cursor:pointer">Yes, mark it paid</button></form>')
    return _page(f"Mark {alerts.card_name(c)} paid?",
                 f"This marks the bill for {data['period']} as paid today.", form)


@public.post("/card-paid", response_class=HTMLResponse)
def paid_do(t: str = Form(""), db: Session = Depends(get_db)):
    data, c = _resolve(t, db)
    if not c:
        return _page("This link has expired",
                     "Open SafeNest and mark the bill paid from Credit Cards.")
    period = data["period"]
    row = db.query(CardPayment).filter(CardPayment.card_id == c.id,
                                       CardPayment.period == period).first()
    if not row:
        db.add(CardPayment(card_id=c.id, user_id=c.user_id, period=period,
                           paid_date=ist.today().isoformat(),
                           amount=c.statement_amount or None, created_at=ist.now()))
        db.commit()
        audit(db, c.user_id, "card_paid", "card", c.id,
              {"label": alerts.card_name(c), "period": period, "via": "email link"})
    return _page("Marked paid", f"{alerts.card_name(c)}: no more alerts for this bill.")
