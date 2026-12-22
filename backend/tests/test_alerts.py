"""Alert words and the email's signed "I've paid it" link (app/alerts.py)."""
from datetime import date

from app import alerts


def test_status_words():
    assert alerts.card_status(-2) == ("late", "2 days late")
    assert alerts.card_status(-1) == ("late", "1 day late")
    assert alerts.card_status(0) == ("today", "Due today")
    assert alerts.card_status(1) == ("today", "Due tomorrow")
    assert alerts.card_status(17) == ("soon", "In 17 days")


def test_card_text_names_card_amount_and_date():
    t, b = alerts.card_text("d0", "HDFC Millennia ••2222", 18450, date(2026, 12, 22), 0)
    assert t == "HDFC Millennia ••2222 is due today"
    assert b == "₹18,450 to pay by tonight"
    t, b = alerts.card_text("late", "IndusInd ••4410", 9800, date(2026, 12, 20), -2)
    assert t == "IndusInd ••4410 is 2 days late"
    assert b.startswith("₹9,800 still to pay")
    t, b = alerts.card_text("bill", "Axis ••1111", 6210, date(2027, 1, 8), 17)
    assert t == "Axis ••1111 bill is ready" and "₹6,210 to pay by 8 Jan" in b


def test_card_text_without_amount_still_reads():
    t, b = alerts.card_text("d3", "Axis ••1111", 0, date(2027, 1, 8), 3)
    assert b == "Pay by 8 Jan"
    assert "₹" not in b


def test_reminder_body():
    assert alerts.reminder_body("9:00 AM", "none") == "Reminder · 9:00 AM"
    assert alerts.reminder_body("9:00 AM", "monthly") == "Reminder · 9:00 AM · repeats every month"


def test_paid_link_round_trip_and_tamper():
    t = alerts.sign_paid(7, 2, "2026-12", now=1_000_000)
    assert alerts.verify_paid(t, now=1_000_001) == {"card_id": 7, "user_id": 2, "period": "2026-12"}
    body, sig = t.split(".")
    other = alerts.sign_paid(8, 2, "2026-12", now=1_000_000).split(".")[0]
    assert alerts.verify_paid(other + "." + sig, now=1_000_001) is None      # another card
    assert alerts.verify_paid(body + "." + sig[:-2] + "AA", now=1_000_001) is None
    assert alerts.verify_paid("", now=1) is None
    assert alerts.verify_paid("garbage", now=1) is None


def test_paid_link_expires():
    t = alerts.sign_paid(7, 2, "2026-12", now=1_000_000)
    assert alerts.verify_paid(t, now=1_000_000 + alerts.PAID_LINK_DAYS * 86400 + 1) is None


def test_email_escapes_user_text():
    h = alerts.email_html(app="SafeNest", chip="DUE TODAY", tone="today", date_line="x",
                          kicker="k", headline="<script>x</script>", sub="a&b",
                          facts=[("Pay by", "22 Dec")], buttons=[("Go", "https://e/?a=1&b=2", True)],
                          also=[], footer="f")
    assert "<script>x" not in h and "&lt;script&gt;" in h
    assert "a&amp;b" in h and "a=1&amp;b=2" in h
