"""Expense category suggestions, repeat payments and the month outlook.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_spending.py -q
"""
from datetime import date, timedelta

from app import spending

TODAY = date(2026, 12, 20)


def row(note, cat, amount, d, kind="expense"):
    return {"note": note, "category": cat, "amount": amount, "txn_date": d, "kind": kind}


# ── 1. category ─────────────────────────────────────────────────────────────

def test_common_merchants_on_a_fresh_install():
    for note, cat in [("Swiggy order", "Food"), ("HP petrol pump", "Transport"),
                      ("Netflix", "Entertainment"), ("BESCOM electricity", "Bills"),
                      ("Apollo pharmacy", "Health"), ("Blinkit", "Groceries")]:
        s = spending.suggest_category(note, [])
        assert s and s["category"] == cat, note
        assert s["source"] == "common"


def test_nothing_said_means_no_guess():
    assert spending.suggest_category("", []) is None
    assert spending.suggest_category("abc xyz", []) is None
    assert spending.suggest_category("12345", []) is None


def test_the_households_own_habit_beats_the_common_word():
    hist = [row("Amazon", "Groceries", 900, date(2026, 11, d)) for d in (1, 8, 15)]
    s = spending.suggest_category("amazon", hist)
    assert s["category"] == "Groceries" and s["source"] == "history"


def test_learns_a_word_it_never_knew():
    hist = [row("Ravi tailor stitching", "Shopping", 400, date(2026, 10, d)) for d in (3, 9)]
    assert spending.suggest_category("tailor", hist)["category"] == "Shopping"


def test_income_rows_do_not_teach_expense_categories():
    hist = [row("swiggy refund", "Refund", 200, date(2026, 11, 1), kind="income")]
    assert spending.suggest_category("swiggy", hist)["category"] == "Food"


# ── 2. recurring ────────────────────────────────────────────────────────────

def _monthly(note, cat, amounts, last=date(2026, 12, 5)):
    out, d = [], last
    for a in reversed(amounts):
        out.append(row(note, cat, a, d))
        d = (d.replace(day=1) - timedelta(days=1)).replace(day=min(d.day, 28))
    return out


def test_a_monthly_subscription_is_found_and_its_rise_flagged():
    rows = _monthly("Netflix premium", "Entertainment", [499, 499, 499, 649])
    rec = spending.recurring(rows, TODAY)
    assert len(rec) == 1
    r = rec[0]
    assert r["every"] == "monthly" and r["went_up"] and r["usual"] == 499 and r["amount"] == 649
    assert r["next_due"].startswith("2027-01")


def test_irregular_and_stopped_payments_are_not_recurring():
    odd = [row("Zomato", "Food", 300, date(2026, m, d)) for m, d in [(9, 2), (9, 4), (10, 29), (12, 1)]]
    stopped = _monthly("Gym", "Health", [1000] * 4, last=date(2026, 6, 5))
    assert spending.recurring(odd + stopped, TODAY) == []


def test_weekly_and_yearly():
    weekly = [row("Milk man", "Groceries", 210, TODAY - timedelta(days=7 * k)) for k in range(5)]
    yearly = [row("LIC premium", "Bills", 12000, date(y, 3, 10)) for y in (2024, 2025, 2026)]
    found = {r["key"]: r for r in spending.recurring(weekly + yearly, TODAY)}
    assert found["milk man"]["every"] == "weekly"
    assert found["lic premium"]["every"] == "yearly"
    assert found["lic premium"]["per_month"] == 1000.0


# ── 3. outlook ──────────────────────────────────────────────────────────────

def test_an_unusual_category_needs_a_real_difference():
    rows = []
    for m in range(6, 12):                       # Jun–Nov: ₹2,000 fuel a month
        rows.append(row("petrol", "Transport", 2000, date(2026, m, 10)))
        rows.append(row("snacks", "Food", 20, date(2026, m, 10)))
    rows.append(row("petrol", "Transport", 4500, date(2026, 12, 12)))
    rows.append(row("snacks", "Food", 60, date(2026, 12, 12)))   # 3x, but ₹40
    o = spending.month_outlook(rows, TODAY)
    assert [c["category"] for c in o["unusual"]] == ["Transport"]
    assert o["usual"] == 2020 and o["months_compared"] == 6


def test_forecast_does_not_multiply_the_rent():
    rows = _monthly("Rent flat", "Rent", [15000] * 4, last=date(2026, 12, 1))
    rows.append(row("vegetables", "Groceries", 1000, date(2026, 12, 10)))
    o = spending.month_outlook(rows, date(2026, 12, 10))
    # Rent once, groceries scaled to 31 days from 10.
    assert o["forecast"] == round(15000 + 1000 * 31 / 10, 2)


def test_a_new_household_has_nothing_unusual():
    o = spending.month_outlook([row("swiggy", "Food", 900, TODAY)], TODAY)
    assert o["unusual"] == [] and o["months_compared"] == 0 and o["spent"] == 900
