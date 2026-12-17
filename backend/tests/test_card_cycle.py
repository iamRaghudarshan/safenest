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


class BillingPeriod(unittest.TestCase):
    def test_period_is_day_after_last_statement_to_statement(self):
        # Bill 12th, due 1st, today 17 Dec 2026: statement 12 Dec covers
        # 13 Nov – 12 Dec (30 days) and is due 1 Jan, 20 days later.
        c = cyc(12, 1, date(2026, 12, 17))
        self.assertEqual((c["period_from"], c["period_to"]), (date(2026, 11, 13), date(2026, 12, 12)))
        self.assertEqual((c["cycle_days"], c["grace_days"]), (30, 20))
        # Running cycle 13 Dec – 12 Jan (31 days), 5 done, 26 left.
        self.assertEqual((c["open_from"], c["open_to"]), (date(2026, 12, 13), date(2027, 1, 12)))
        self.assertEqual((c["open_days"], c["open_done"], c["open_left"]), (31, 5, 26))
        # Buy 13 Dec -> due 1 Feb = 50 days; buy 12 Jan -> 20 days.
        self.assertEqual((c["free_max"], c["free_min"]), (50, 20))

    def test_month_end_statement_period(self):
        # Bill 31st: the March statement is 31 Mar, covering 1 – 31 Mar
        # (the February one fell on 28 Feb).
        c = cyc(31, 20, date(2027, 4, 5))
        self.assertEqual((c["period_from"], c["period_to"], c["cycle_days"]),
                         (date(2027, 3, 1), date(2027, 3, 31), 31))
        c = cyc(31, 20, date(2027, 3, 5))
        self.assertEqual((c["period_from"], c["period_to"], c["cycle_days"]),
                         (date(2027, 2, 1), date(2027, 2, 28), 28))

    def test_every_month_length(self):
        # 30-day April: bill 31st -> 30 Apr, period 1 – 30 Apr (30 days).
        c = cyc(31, 20, date(2027, 5, 5))
        self.assertEqual((c["period_from"], c["period_to"], c["cycle_days"]),
                         (date(2027, 4, 1), date(2027, 4, 30), 30))
        # Leap February: bill 30th -> 29 Feb 2028, period 31 Jan – 29 Feb (30 days).
        c = cyc(30, 20, date(2028, 3, 5))
        self.assertEqual((c["period_from"], c["period_to"], c["cycle_days"]),
                         (date(2028, 1, 31), date(2028, 2, 29), 30))
        self.assertEqual((c["pay_by"], c["grace_days"]), (date(2028, 3, 20), 20))
        # The cycle after it: 1 – 30 Mar (30 days).
        c = cyc(30, 20, date(2028, 3, 31))
        self.assertEqual((c["period_from"], c["period_to"], c["cycle_days"]),
                         (date(2028, 3, 1), date(2028, 3, 30), 30))
        # Ordinary February, bill 15th, due 5th: statement 15 Feb, due 5 Mar = 18 days
        # (a 31-day month between gives 21).
        self.assertEqual(cyc(15, 5, date(2027, 2, 20))["grace_days"], 18)
        self.assertEqual(cyc(15, 5, date(2027, 3, 20))["grace_days"], 21)
        self.assertEqual(cyc(15, 5, date(2028, 2, 20))["grace_days"], 19)

    def test_every_day_of_every_year(self):
        # Nothing is tied to a year: every day 2024–2040 (leap 2024, 2028,
        # 2032, 2036, 2040), every statement day 1–31, a spread of due days.
        from calendar import monthrange
        from datetime import timedelta

        def stmt_on(d, bill):
            return d.day == min(bill, monthrange(d.year, d.month)[1])

        day, end = date(2024, 1, 1), date(2040, 12, 31)
        while day <= end:
            for bill in range(1, 32):
                for due in (1, 5, 18, 28, 31):
                    if due == bill:
                        continue
                    c = cyc(bill, due, day)
                    msg = f"{day} bill {bill} due {due}"
                    self.assertTrue(stmt_on(c["period_to"], bill), msg)
                    self.assertTrue(c["period_to"] <= day < c["open_to"], msg)
                    self.assertTrue(stmt_on(c["period_from"] - timedelta(days=1), bill), msg)
                    self.assertTrue(28 <= c["cycle_days"] <= 31, msg)
                    self.assertEqual(c["open_from"], c["period_to"] + timedelta(days=1), msg)
                    self.assertTrue(stmt_on(c["open_to"], bill) and 28 <= c["open_days"] <= 31, msg)
                    p = c["pay_by"]
                    self.assertEqual(p.day, min(due, monthrange(p.year, p.month)[1]), msg)
                    self.assertTrue(1 <= c["grace_days"] <= 31, msg)
                    self.assertEqual(c["free_max"], c["free_min"] + c["open_days"] - 1, msg)
            day += timedelta(days=7)

    def test_statement_day_itself_starts_a_new_period(self):
        c = cyc(12, 1, date(2026, 12, 12))
        self.assertEqual(c["period_to"], date(2026, 12, 12))
        self.assertEqual((c["open_from"], c["open_done"]), (date(2026, 12, 13), 0))


class EditedBill(unittest.TestCase):
    """Dates typed from a statement for one bill; the rest stay automatic."""

    def test_edited_bill_uses_the_typed_dates(self):
        # Bill 12th, due 1st. The bank moved December's statement to 14 Dec
        # (period 13 Nov – 13 Dec), due 3 Jan.
        e = {"2026-12": {"stmt": date(2026, 12, 14), "from": date(2026, 11, 13),
                         "to": date(2026, 12, 13), "due": date(2027, 1, 3)}}
        c = money.card_cycle(12, 1, date(2026, 12, 17), [], e)
        self.assertTrue(c["edited"])
        self.assertEqual((c["last_bill"], c["period_from"], c["period_to"], c["pay_by"]),
                         (date(2026, 12, 14), date(2026, 11, 13), date(2026, 12, 13), date(2027, 1, 3)))
        self.assertEqual((c["cycle_days"], c["grace_days"], c["days_left"]), (31, 20, 17))
        # The next bill is automatic again: 12 Jan, due 1 Feb; the running
        # period starts the day after the edited one ends.
        self.assertEqual((c["next_bill"], c["open_from"]), (date(2027, 1, 12), date(2026, 12, 14)))
        self.assertEqual(c["period"], "2026-12")

    def test_a_statement_moved_past_today_is_not_out_yet(self):
        # Automatic statement 12 Dec, but this month it comes on 20 Dec.
        e = {"2026-12": {"stmt": date(2026, 12, 20), "due": date(2027, 1, 9)}}
        c = money.card_cycle(12, 1, date(2026, 12, 17), [], e)
        self.assertEqual(c["last_bill"], date(2026, 11, 12))      # November's is the latest
        self.assertEqual(c["next_bill"], date(2026, 12, 20))
        t = c["today"]
        self.assertEqual((t["bill"], t["due"], t["free_days"]), (date(2026, 12, 20), date(2027, 1, 9), 23))
        self.assertFalse(c["edited"])

    def test_no_edits_is_unchanged(self):
        self.assertEqual(money.card_cycle(12, 1, date(2026, 12, 17), [], {}),
                         money.card_cycle(12, 1, date(2026, 12, 17), []))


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
