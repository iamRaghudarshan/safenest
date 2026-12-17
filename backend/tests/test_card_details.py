"""Card name, bank, card type and validity (17 Dec 2026).

Run from backend/:  venv/Scripts/python.exe -m unittest tests.test_card_details -v
"""
from __future__ import annotations

import unittest
from datetime import date

from fastapi import HTTPException

from app.routers import cards


class GuessIssuer(unittest.TestCase):
    def test_names_people_gave_their_cards(self):
        for name, bank in [("HDFC SWIGGY", "HDFC Bank"), ("HDFC TATA NEU", "HDFC Bank"),
                           ("hdfc times card", "HDFC Bank"), ("SBI SimplySAVE", "SBI Card"),
                           ("Axis Ace", "Axis Bank"), ("Amex Platinum", "American Express"),
                           ("IndusInd easy dinner", "IndusInd Bank"), ("ICICI Amazon Pay", "ICICI Bank"),
                           ("Yes Bank Marquee", "Yes Bank"), ("AU LIT", "AU Small Finance Bank"),
                           ("BOB Eterna", "Bank of Baroda (BOBCARD)"), ("Kotak 811", "Kotak Mahindra Bank")]:
            self.assertEqual(cards.guess_issuer(name), bank, name)

    def test_unknown_or_empty_is_left_alone(self):
        for name in ("OneCard", "My travel card", "", None):
            self.assertIsNone(cards.guess_issuer(name), name)


class Clean(unittest.TestCase):
    def test_card_types_by_what_people_call_them(self):
        for typed, network in [("rupay", "RuPay"), ("RuPay", "RuPay"), ("visa", "Visa"),
                               ("Master", "Mastercard"), ("mastercard", "Mastercard"),
                               ("amex", "American Express"), ("Diners", "Diners Club")]:
            self.assertEqual(cards._clean({"network": typed})["network"], network)
        with self.assertRaises(HTTPException):
            cards._clean({"network": "discover-ish"})

    def test_validity(self):
        b = cards._clean({"expiry_month": "08", "expiry_year": "29"})
        self.assertEqual((b["expiry_month"], b["expiry_year"]), (8, 2029))
        self.assertEqual(cards._clean({"expiry_year": 2031})["expiry_year"], 2031)
        for bad in ({"expiry_month": 13}, {"expiry_month": 0}, {"expiry_year": "abc"}, {"expiry_year": 1999}):
            with self.assertRaises(HTTPException, msg=str(bad)):
                cards._clean(bad)

    def test_card_name_is_the_name(self):
        self.assertEqual(cards._clean({"card_name": " HDFC Swiggy "})["bank"], "HDFC Swiggy")
        # An older phone sends `bank`: still the name.
        self.assertEqual(cards._clean({"bank": "Axis Ace"})["bank"], "Axis Ace")


class Out(unittest.TestCase):
    def _card(self, m, y):
        c = cards.CreditCard(id=1, bank="Axis Ace", expiry_month=m, expiry_year=y)
        return cards._out(c, date(2026, 12, 17))

    def test_validity_read_out(self):
        d = self._card(8, 2029)
        self.assertEqual((d["card_name"], d["expiry"], d["expired"], d["expires_soon"]),
                         ("Axis Ace", "08/29", False, False))
        # Valid THRU the month: December 2026 is still good on 17 Dec.
        self.assertEqual((self._card(12, 2026)["expired"], self._card(12, 2026)["expires_soon"]), (False, True))
        self.assertTrue(self._card(11, 2026)["expired"])
        self.assertTrue(self._card(1, 2027)["expires_soon"])      # ends 31 Jan: 45 days
        self.assertFalse(self._card(2, 2027)["expires_soon"])     # ends 28 Feb: 73 days
