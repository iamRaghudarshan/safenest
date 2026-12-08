"""Dates, times and repeats typed in plain words.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_whenparse.py -q
"""
from datetime import date

import pytest

from app.whenparse import parse

TODAY = date(2026, 12, 8)          # a Tuesday


@pytest.mark.parametrize("text,title,due,time,rec", [
    ("Pay rent every 5th", "Pay rent", "2027-01-05", None, "monthly"),
    ("call bank tomorrow 4pm", "Call bank", "2026-12-09", "16:00", "none"),
    ("car service next friday", "Car service", "2026-12-18", None, "none"),
    ("car service friday", "Car service", "2026-12-11", None, "none"),
    ("renew passport on 12 March", "Renew passport", "2027-03-12", None, "none"),
    ("renew passport March 12 2028", "Renew passport", "2028-03-12", None, "none"),
    ("medicine every day 9am", "Medicine", "2026-12-08", "09:00", "daily"),
    ("team call every monday at 10:30", "Team call", "2026-12-14", "10:30", "weekly"),
    ("insurance premium every year on 20/01", "Insurance premium", "2027-01-20", None, "yearly"),
    ("water plants in 3 days", "Water plants", "2026-12-11", None, "none"),
    ("pay electricity bill by the 15th", "Pay electricity bill", "2026-12-15", None, "none"),
    ("dinner with amma tonight", "Dinner with amma", "2026-12-08", "20:00", "none"),
    ("call mom at 4", "Call mom", None, "16:00", "none"),
    ("buy milk", "Buy milk", None, None, "none"),
    ("file taxes day after tomorrow evening", "File taxes", "2026-12-10", "18:00", "none"),
])
def test_phrases(text, title, due, time, rec):
    r = parse(text, TODAY)
    assert (r["title"], r["due_date"], r["due_time"], r["recurrence"]) == (title, due, time, rec)


def test_words_that_only_look_like_dates_are_left_alone():
    r = parse("may i borrow the march edition", TODAY)
    assert r["due_date"] is None and r["title"] == "May i borrow the march edition"
    assert parse("buy 2 kg rice", TODAY)["due_date"] is None


def test_urgent_and_todos_have_no_yearly():
    assert parse("urgent pay school fees", TODAY)["priority"] == "high"
    r = parse("renew licence every year", TODAY, yearly=False)
    assert r["recurrence"] == "none"


def test_bad_times_and_dates_are_not_invented():
    assert parse("meet 25:99", TODAY)["due_time"] is None
    assert parse("event on 31/02", TODAY)["due_date"] is None
