"""Credit-card cycle maths: free days on the real calendar, paid status, alerts.

Run from backend/:  venv/Scripts/python.exe -m unittest tests.test_card_cycle -v

Pure. Each case is a date someone would check by hand on a calendar.
"""
from __future__ import annotations

import unittest
from datetime import date

from app import money


def cyc(bill, due, today, pays=()):
    return money.card_cycle(bill, due, today, list(pays))


class FreeDays(unittest.TestCase):
    def test_split_adds_up(self):
        # Axis-like: bill 12th, due 1st. Bought 15 Dec 2026 -> bill 12 Jan, due 1 Feb.
        t = cyc(12, 1, date(2026, 12, 15))["today"]
        self.assertEqual((t["bill"], t["due"]), (date(2027, 1, 12), date(2027, 2, 1)))
        self.assertEqual((t["to_bill"], t["to_pay"], t["free_days"]), (28, 20, 48))

    def test_february_gives_fewer_days_to_pay(self):
        t = cyc(12, 1, date(2027, 2, 1))["today"]           # bill 12 Feb -> due 1 Mar
        self.assertEqual(t["to_pay"], 17)
        t = cyc(12, 1, date(2028, 2, 1))["today"]           # leap year
        self.assertEqual(t["to_pay"], 18)
        t = cyc(12, 1, date(2027, 4, 1))["today"]           # 30-day April
        self.assertEqual(t["to_pay"], 19)
        t = cyc(12, 1, date(2027, 3, 1))["today"]           # 31-day March
        self.assertEqual(t["to_pay"], 20)

    def test_bill_on_31st_moves_to_month_end(self):
        t = cyc(31, 20, date(2027, 4, 10))["today"]
        self.assertEqual(t["bill"], date(2027, 4, 30))
        self.assertEqual(t["due"], date(2027, 5, 20))
        t = cyc(31, 20, date(2027, 2, 3))["today"]
        self.assertEqual(t["bill"], date(2027, 2, 28))

    def test_purchase_on_bill_date_is_in_that_bill(self):
        t = cyc(12, 1, date(2027, 1, 12))["today"]
        self.assertEqual((t["bill"], t["to_bill"]), (date(2027, 1, 12), 0))
        t = cyc(12, 1, date(2027, 1, 13))["today"]          # the day after: longest wait
        self.assertEqual(t["bill"], date(2027, 2, 12))

    def test_due_same_month_when_due_day_is_later(self):
        t = cyc(5, 25, date(2026, 12, 15))["today"]
        self.assertEqual((t["bill"], t["due"], t["free_days"]), (date(2027, 1, 5), date(2027, 1, 25), 41))


class Status(unittest.TestCase):
    def test_last_bill_and_pay_by(self):
        c = cyc(28, 17, date(2026, 12, 15))
        self.assertEqual((c["last_bill"], c["pay_by"], c["days_left"]), (date(2026, 11, 28), date(2026, 12, 17), 2))
        self.assertEqual(c["period"], "2026-11")
        self.assertEqual(c["next_bill"], date(2026, 12, 28))
        self.assertEqual(c["next_due"], date(2026, 12, 17))

    def test_paid_on_or_after_the_bill(self):
        c = cyc(12, 1, date(2026, 12, 20), [("2026-12", date(2026, 12, 18))])
        self.assertTrue(c["paid"])
        self.assertEqual(c["next_due"], date(2027, 2, 1))   # next bill's due once paid

    def test_payment_for_previous_bill_does_not_count(self):
        c = cyc(12, 1, date(2026, 12, 20), [("2026-12", date(2026, 12, 1))])
        self.assertFalse(c["paid"])

    def test_old_row_filed_under_pay_month_still_counts_by_date(self):
        # Bill 12 Dec paid on 1 Jan, stored by an older version as period 2027-01.
        c = cyc(12, 1, date(2027, 1, 5), [("2027-01", date(2027, 1, 1))])
        self.assertTrue(c["paid"])
        self.assertEqual(c["period"], "2026-12")

    def test_undated_row_matches_bill_month(self):
        self.assertTrue(cyc(12, 1, date(2026, 12, 20), [("2026-12", None)])["paid"])
        self.assertFalse(cyc(12, 1, date(2026, 12, 20), [("2026-11", None)])["paid"])


class BestToday(unittest.TestCase):
    CARDS = [{"id": 1, "bill_day": 12, "due_day": 1}, {"id": 2, "bill_day": 5, "due_day": 25},
             {"id": 3, "bill_day": 28, "due_day": 17}, {"id": 4, "bill_day": 20, "due_day": 9},
             {"id": 5, "bill_day": 16, "due_day": 3}]

    def test_winner_and_handover(self):
        b = money.best_today(self.CARDS, date(2026, 12, 15))
        self.assertEqual((b["id"], b["free_days"]), (1, 48))
        self.assertEqual((b["until"], b["then_id"], b["then_days"]), (date(2026, 12, 17), 5, 48))

    def test_no_cards(self):
        self.assertIsNone(money.best_today([], date(2026, 12, 15)))


class Alerts(unittest.TestCase):
    def slots(self, today, pays=()):
        return [s for s, _, _ in money.card_alert_slots(cyc(12, 1, today, pays), today)]

    def test_schedule(self):
        self.assertEqual(self.slots(date(2026, 12, 12)), ["bill"])
        self.assertEqual(self.slots(date(2026, 12, 29)), ["d3"])
        self.assertEqual(self.slots(date(2026, 12, 31)), ["d1"])
        self.assertEqual(self.slots(date(2027, 1, 1)), ["d0", "d0pm"])
        self.assertEqual(self.slots(date(2027, 1, 4)), ["late"])
        self.assertEqual(self.slots(date(2026, 12, 20)), [])

    def test_paid_stops_them(self):
        self.assertEqual(self.slots(date(2027, 1, 1), [("2026-12", date(2026, 12, 20))]), [])

    def test_evening_alert_is_at_seven(self):
        hours = {s: h for s, h, _ in money.card_alert_slots(cyc(12, 1, date(2027, 1, 1)), date(2027, 1, 1))}
        self.assertEqual(hours, {"d0": 9, "d0pm": 19})


if __name__ == "__main__":
    unittest.main()
