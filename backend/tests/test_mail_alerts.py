"""Website alerts: To / CC / BCC parsing and the fallback to the From address."""
from types import SimpleNamespace

import pytest

from app import mailer


def test_parse_accepts_commas_semicolons_spaces_and_dedupes():
    got = mailer.parse_addresses(" a@x.com, b@y.com;c@z.com\nA@X.com  <d@w.com> ")
    assert got == ["a@x.com", "b@y.com", "c@z.com", "d@w.com"]


def test_parse_empty_is_empty():
    assert mailer.parse_addresses("") == []
    assert mailer.parse_addresses(None) == []


def test_parse_names_the_bad_entry():
    with pytest.raises(ValueError) as e:
        mailer.parse_addresses("good@x.com, not-an-email")
    assert str(e.value) == "not-an-email"


def test_alert_to_falls_back_to_from_address():
    m = SimpleNamespace(from_addr="support@x.com", alert_to=None, alert_cc=None, alert_bcc=None)
    assert mailer.alert_recipients(m) == ("support@x.com", "", "")


def test_alert_recipients_use_saved_lists():
    m = SimpleNamespace(from_addr="support@x.com", alert_to="me@x.com, you@y.com",
                        alert_cc="boss@x.com", alert_bcc="audit@x.com")
    assert mailer.alert_recipients(m) == ("me@x.com, you@y.com", "boss@x.com", "audit@x.com")


def test_bcc_is_a_recipient_but_not_a_visible_header(monkeypatch):
    sent = {}

    class FakeSMTP:
        def send_message(self, msg):
            # smtplib reads To/Cc/Bcc for recipients and drops Bcc on the wire;
            # here we only check the message carries each where smtplib looks.
            sent["to"], sent["cc"], sent["bcc"] = msg["To"], msg["Cc"], msg["Bcc"]

        def quit(self):
            pass

    m = SimpleNamespace(host="h", from_addr="f@x.com", from_name="", port=587,
                        security="tls", username="", password_enc=None)
    monkeypatch.setattr(mailer, "settings_row", lambda db: m)
    monkeypatch.setattr(mailer, "_connect", lambda m: FakeSMTP())
    ok, _ = mailer.send(None, "a@x.com", "s", "b", cc="c@x.com", bcc="d@x.com")
    assert ok and sent == {"to": "a@x.com", "cc": "c@x.com", "bcc": "d@x.com"}
