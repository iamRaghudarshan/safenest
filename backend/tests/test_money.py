"""Loan prepayment and credit-card interest-free days.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_money.py -q
"""
from datetime import date

import pytest

from app import money


def test_a_standard_emi_runs_its_full_tenure():
    # ₹10L at 9% for 20 years: EMI 8,997.26 → 240 months.
    assert money.months_left(1_000_000, 9, 8997.26) == 240
    assert money.interest_left(1_000_000, 9, 8997.26) == pytest.approx(1_159_342, rel=1e-3)


def test_an_emi_below_the_interest_never_ends():
    assert money.months_left(1_000_000, 12, 9000) is None
    assert money.prepay(1_000_000, 12, 9000, lump=10000) is None


def test_prepayment_saves_months_and_interest():
    p = money.prepay(1_000_000, 9, 8997.26, lump=100_000)
    assert p["months_saved"] > 30 and p["interest_saved"] > 200_000
    q = money.prepay(1_000_000, 9, 8997.26, extra_monthly=2000)
    assert q["months_saved"] > 60
    assert money.prepay(1_000_000, 9, 8997.26)["interest_saved"] == 0


def test_zero_interest_and_closing_the_loan():
    assert money.months_left(12000, 0, 1000) == 12
    p = money.prepay(50_000, 10, 5000, lump=60_000)
    assert p["months_after"] == 0 and p["interest_after"] == 0


def test_payoff_order_is_highest_rate_first():
    order = money.payoff_order([
        {"id": 1, "lender": "Home", "outstanding": 2_000_000, "interest_rate": 8.5, "emi": 20000},
        {"id": 2, "lender": "Personal", "outstanding": 200_000, "interest_rate": 14, "emi": 7000},
        {"id": 3, "lender": "Closed", "outstanding": 0, "interest_rate": 20, "emi": 0},
    ])
    assert [o["id"] for o in order] == [2, 1]
    assert order[0]["saves_per_10k"] > 0


def test_buying_the_day_after_the_statement_waits_longest():
    # Statement on the 15th, due on the 5th of the next month.
    after = money.free_days(15, 5, date(2026, 12, 16))
    on = money.free_days(15, 5, date(2026, 12, 15))
    assert after["statement"] == "2027-01-15" and after["due"] == "2027-02-05"
    assert after["days"] == 51
    assert on["days"] == 21
    assert after["best_day"] == "2027-01-16"


def test_due_in_the_same_month_and_short_months():
    f = money.free_days(1, 20, date(2026, 12, 2))           # due after billing day
    assert f["statement"] == "2027-01-01" and f["due"] == "2027-01-20"
    g = money.free_days(31, 18, date(2027, 2, 10))          # Feb has no 31st
    assert g["statement"] == "2027-02-28"


def test_best_card_today():
    cards = [{"id": 1, "bank": "A", "billing_day": 15, "due_date": date(2026, 12, 5)},
             {"id": 2, "bank": "B", "billing_day": 1, "due_date": "2026-12-20"},
             {"id": 3, "bank": "No dates", "billing_day": None, "due_date": None}]
    ranked = money.best_card(cards, date(2026, 12, 16))
    assert [c["id"] for c in ranked] == [1, 2]


def test_statement_day_is_estimated_twenty_days_before_due():
    from app.money import statement_day_for
    assert statement_day_for(25) == 5
    assert statement_day_for(5) == 15            # previous month
    assert statement_day_for(19) == 28           # never a day some months lack
    assert all(1 <= statement_day_for(d) <= 28 for d in range(1, 32))


def test_best_card_route_estimates_when_only_the_due_day_is_known():
    """The card form saves the due day in both columns; the answer must not
    treat it as the statement day (that gave ~30 days for every card)."""
    from datetime import date
    from app.money import best_card, statement_day_for
    on = date(2026, 12, 8)
    r = best_card([{"id": 1, "bank": "A", "last4": "1", "billing_day": statement_day_for(25),
                    "due_date": date(2026, 12, 25)}], on)[0]
    assert r["statement"] == "2027-01-05" and r["due"] == "2027-01-25" and r["days"] == 48


def test_the_due_day_is_never_read_from_the_bill_day():
    # Billed on the 5th, due on the 25th: reminders must chase the 25th.
    assert money.card_days(5, date(2026, 12, 25)) == (25, 5)
    # Older web cards saved one day in both columns: bill day unknown.
    assert money.card_days(25, date(2026, 12, 25)) == (25, None)
    # No due date at all: the only day known stands in for it.
    assert money.card_days(7, None) == (7, None)
    assert money.card_days(None, None) == (1, None)


def _cards():
    T = date(2026, 12, 11)
    return T, [
        dict(id=1, bank="HDFC", last4="4242", limit=300000, amount=48200, bill_day=3, due_day=23,
             paid=False, days_until=12, next_due=date(2026, 12, 23)),
        dict(id=2, bank="ICICI", last4="1107", limit=200000, amount=None, bill_day=18, due_day=6,
             paid=True, days_until=26, next_due=date(2027, 1, 6)),
        dict(id=3, bank="SBI", last4="8890", limit=150000, amount=21750, bill_day=25, due_day=14,
             paid=False, days_until=3, next_due=date(2026, 12, 14)),
        dict(id=4, bank="Axis", last4="5521", limit=200000, amount=None, bill_day=12, due_day=1,
             paid=True, days_until=21, next_due=date(2027, 1, 1)),
    ]


def test_overview_totals_next_bills_and_best_card():
    T, cards = _cards()
    o = money.card_overview(cards, T)
    assert o["summary"]["to_pay"] == 69950
    assert (o["summary"]["paid"], o["summary"]["total"], o["summary"]["used_pct"]) == (2, 4, 8)
    assert [n["id"] for n in o["next"]] == [3, 1]
    assert o["next"][0]["bill_fmt"] == "25 Nov"          # the bill BEFORE the due date
    assert (o["best"][0]["id"], o["best"][0]["days"]) == (1, 43)
    assert len(o["tips"]) <= 4


def test_overview_tips_say_what_to_do_first():
    T, cards = _cards()
    titles = [t["title"] for t in money.card_overview(cards, T)["tips"]]
    assert titles[0].startswith("Pay SBI")               # due in 3 days leads
    assert any("Wait until Sun 13 Dec" in t for t in titles)  # Axis bills tomorrow


def test_indian_money_grouping():
    assert money.inr(300000) == "₹3,00,000"
    assert money.inr(48200) == "₹48,200"
    assert money.inr(999) == "₹999"
