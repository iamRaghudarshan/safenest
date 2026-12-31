"""Getting a new customer from "asked" to "running" (app/onboarding.py).

Four things are pinned here:
  - the alert to the publisher opens the approve screen and approves nothing;
  - the customer's email leads with THEIR computer and carries no key to paste;
  - the Licences screen can tell approved / downloaded / opened apart;
  - an expired link can be renewed, but only ever to the licence's own address,
    and the "address is off" email goes out once, for the right customers.
"""
import json
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import ist, mailer, models, onboarding, personal_copy
from app.routers import licences, storefront

BASE = "https://app.example.in"
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15"
PHONE_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/131 Mobile Safari/537.36"
IPHONE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148"


def _licence(db, kid="L-ONB1", email="priya@example.in", **kw):
    now = ist.now()
    lic = models.License(key_id=kid, name=kw.pop("name", "Priya"), email=email, role="user",
                         issued_on=ist.today(), token="SIGNED-TOKEN",
                         created_at=now, updated_at=now, **kw)
    db.add(lic)
    db.commit()
    return lic


@pytest.fixture
def mail(monkeypatch):
    """Mail switched on, with everything queued captured instead of sent."""
    sent = []
    monkeypatch.setattr(mailer, "is_configured", lambda db: True)
    monkeypatch.setattr(mailer, "enqueue",
                        lambda db, to, subject, body, **k: sent.append(
                            SimpleNamespace(to=to, subject=subject, body=body,
                                            html=k.get("html") or "", kind=k.get("kind"))))
    monkeypatch.setattr(onboarding.weburl, "public_url", lambda db: BASE + "/")
    monkeypatch.setattr(onboarding, "live_platforms", lambda db: ["windows", "mac"])
    return sent


@pytest.fixture
def site():
    api = FastAPI()
    api.include_router(storefront.public)
    return TestClient(api)


# ------------------------------------------------------------ small helpers
@pytest.mark.parametrize("ua, want", [
    (WIN_UA, "windows"), (MAC_UA, "mac"),
    (PHONE_UA, ""), (IPHONE_UA, ""),          # a phone is not where it gets installed
    ("Mozilla/5.0 (X11; Linux x86_64)", ""), ("", ""), (None, ""),
])
def test_platform_is_read_from_the_browser(ua, want):
    assert onboarding.platform_from_user_agent(ua) == want


def test_masked_email_shows_which_inbox_and_not_the_address():
    assert onboarding.mask_email("priya.s@gmail.com") == "pr•••••@gmail.com"
    assert onboarding.mask_email("abc@x.in") == "a•••••@x.in"       # short names give less
    assert onboarding.mask_email("") == "" and onboarding.mask_email("nonsense") == ""


def test_their_platform_comes_first_and_the_other_is_still_offered(db, mail):
    assert onboarding.platforms_for("mac", db) == ["mac", "windows"]
    assert onboarding.platforms_for("windows", db) == ["windows", "mac"]
    assert onboarding.platforms_for("", db) == ["windows", "mac"]


# ------------------------------------------------------- remembered choices
def _approval(db, **meta):
    db.add(models.AuditLog(user_id=1, action="licence_issue", entity="licence",
                           entity_id=1, meta=json.dumps(meta), created_at=ist.now()))
    db.commit()


def test_defaults_start_at_one_year_for_one_person(db):
    assert onboarding.approval_defaults(db) == {"perpetual": False, "days": 365, "seats": 1}


def test_defaults_follow_the_last_approval_from_the_download_page(db):
    _approval(db, via="storefront", days=90, seats=3)
    _approval(db, label="made by hand", days=30, seats=9)      # not a request approval
    assert onboarding.approval_defaults(db) == {"perpetual": False, "days": 90, "seats": 3}
    _approval(db, via="storefront", days=None, seats=0)
    assert onboarding.approval_defaults(db) == {"perpetual": True, "days": 365, "seats": 0}


def test_defaults_ignore_a_record_that_makes_no_sense(db):
    _approval(db, via="storefront", days=90, seats=2)
    _approval(db, via="storefront", days="forever", seats=2)
    assert onboarding.approval_defaults(db)["days"] == 90


# --------------------------------------------------- E2: the alert, the list
def test_a_request_emails_a_button_that_opens_the_approve_screen(db, mail, site, monkeypatch):
    alerts = []
    monkeypatch.setattr(mailer, "enqueue_alert",
                        lambda db, subject, body, kind, html=None: alerts.append(
                            (subject, body, html)))
    r = site.post("/api/public/licence-request", headers={"user-agent": MAC_UA},
                  json={"name": "Priya", "email": "Priya@Example.in", "message": "For my shop"})
    # "confirm" is false while "no waiting" is off (growth.py): the page then
    # says "we will look at it", and the owner is told at once, as before.
    assert r.json() == {"ok": True, "queued": True, "confirm": False}

    req = db.query(models.LicenceRequest).one()
    assert req.platform == "mac"                       # the page did not say; the browser did
    (subject, text, html), = alerts
    assert subject == "New licence request - Priya"
    link = f"{BASE}/#/licences:req-{req.id}"
    assert link in text and link in html
    assert "Approve Priya" in html and "For my shop" in html
    assert "Nothing is approved until you press Approve" in text
    # The link is to the app's screen. Nothing in the email calls the approve API.
    assert "/approve" not in html and "/approve" not in text


def test_a_second_press_does_not_send_a_second_alert(db, mail, site, monkeypatch):
    alerts = []
    monkeypatch.setattr(mailer, "enqueue_alert", lambda *a, **k: alerts.append(a))
    for _ in range(2):
        site.post("/api/public/licence-request", json={"name": "Priya", "email": "p@example.in"})
    assert db.query(models.LicenceRequest).count() == 1 and len(alerts) == 1


def test_the_alert_says_when_they_are_already_a_customer(db, mail):
    _licence(db, kid="L-HELD", email="priya@example.in")
    req = models.LicenceRequest(name="Priya", email="priya@example.in", status="pending",
                                created_at=ist.now())
    db.add(req); db.commit()
    _, text, html = onboarding.request_alert(db, req)
    assert "L-HELD" in text and "Yes, L-HELD" in html
    assert "Review Priya" in html and "Approve Priya" not in html


def test_a_name_cannot_put_markup_in_the_alert(db, mail):
    req = models.LicenceRequest(name="<img src=x>", email="x@example.in", status="pending",
                                message="<script>alert(1)</script>", created_at=ist.now())
    db.add(req); db.commit()
    _, _, html = onboarding.request_alert(db, req)
    assert "<img src=x>" not in html and "<script>" not in html


def test_the_request_list_carries_the_defaults_and_who_is_already_a_customer(db, monkeypatch):
    monkeypatch.setattr(storefront, "_require_publisher", lambda: None)
    _approval(db, via="storefront", days=730, seats=2)
    held = _licence(db, kid="L-HELD", email="old@example.in")
    for email in ("old@example.in", "new@example.in"):
        db.add(models.LicenceRequest(name="A", email=email, status="pending",
                                     created_at=ist.now()))
    db.commit()
    out = storefront.list_requests("", SimpleNamespace(id=1), db)
    assert out["defaults"] == {"perpetual": False, "days": 730, "seats": 2}
    by = {r["email"]: r for r in out["requests"]}
    assert by["new@example.in"]["existing"] is None
    assert by["old@example.in"]["existing"] == {"id": held.id, "key_id": "L-HELD",
                                                "name": "Priya"}


# ----------------------------------------------------- E3: the ready email
LINKS = {"mac": f"{BASE}/api/public/my-copy/TOK/mac",
         "windows": f"{BASE}/api/public/my-copy/TOK/windows"}


def test_ready_email_leads_with_their_computer_and_has_no_key(db, mail):
    subject, text, html = onboarding.ready_email(db, name="Priya", links=LINKS,
                                                 token="SIGNED-TOKEN", brand="SafeNest")
    assert subject == "Your SafeNest is ready to download"
    assert "Download for Mac" in html
    assert html.index(LINKS["mac"]) < html.index(LINKS["windows"])
    assert text.index(LINKS["mac"]) < text.index(LINKS["windows"])
    # Their copy already holds the licence, so the key is not in the email at all.
    assert "SIGNED-TOKEN" not in text and "SIGNED-TOKEN" not in html
    assert "no key to type" in text


def test_ready_email_gives_the_key_only_when_there_is_no_personal_link(db, mail):
    _, text, html = onboarding.ready_email(db, name="Priya", links={},
                                           token="SIGNED-TOKEN", brand="SafeNest")
    assert f"{BASE}/get" in text and "SIGNED-TOKEN" in text and "SIGNED-TOKEN" in html
    assert "no key to type" not in text


def test_a_resent_link_does_not_claim_a_new_approval(db, mail):
    subject, text, _ = onboarding.ready_email(db, name="Priya", links=LINKS,
                                              reason="expired", brand="SafeNest")
    assert subject == "Your new SafeNest download link"
    assert "is approved" not in text


# --------------------------------------------------- E10: getting started
def test_progress_tells_approved_downloaded_and_opened_apart(db):
    lic = _licence(db)
    assert onboarding.progress(lic)["step"] == 2
    lic.downloaded_at = ist.now() - timedelta(days=3)
    lic.downloads = 2
    got = onboarding.progress(lic)
    assert (got["step"], got["downloaded_days"], got["downloads"], got["opened"]) == (3, 3, 2, False)
    lic.checkins = 1
    assert onboarding.progress(lic)["step"] == 4


def test_a_copy_that_checked_in_counts_as_opened_without_a_recorded_download(db):
    assert onboarding.progress(_licence(db, machine_id="M1"))["step"] == 4


def test_only_the_start_of_a_download_is_counted():
    def req(method="GET", rng=None):
        return SimpleNamespace(method=method, headers={"range": rng} if rng else {})
    assert storefront._starts_the_file(req())
    assert storefront._starts_the_file(req(rng="bytes=0-"))
    assert storefront._starts_the_file(req(rng="bytes=0-1048575"))
    assert not storefront._starts_the_file(req(rng="bytes=1048576-"))   # a later piece
    assert not storefront._starts_the_file(req(method="HEAD"))          # a link preview


def test_a_download_is_recorded_on_the_licence(db):
    lic = _licence(db)
    storefront._note_download("L-ONB1", "windows")
    storefront._note_download("L-ONB1", "mac")
    db.refresh(lic)
    first = lic.downloaded_at
    assert lic.downloads == 2 and lic.download_platform == "mac" and first is not None
    storefront._note_download("L-NOBODY", "windows")       # must not raise


def test_the_licence_row_carries_its_progress(db):
    lic = _licence(db)
    assert licences._row(lic)["getting_started"]["step"] == 2


def test_copy_link_and_send_again(db, mail, monkeypatch):
    monkeypatch.setattr(licences, "_require_publisher", lambda: None)
    monkeypatch.setattr(licences, "audit", lambda *a, **k: None)
    lic = _licence(db, download_platform="mac")
    admin = SimpleNamespace(id=1)

    out = licences.download_link(lic.id, None, admin, db)
    assert out["platform"] == "mac" and list(out["links"]) == ["mac", "windows"]
    token = out["link"].split("/my-copy/")[1].split("/")[0]
    assert personal_copy.read_link_token(token) == "L-ONB1"
    assert not mail                                        # copying a link emails nobody

    out = licences.send_link(lic.id, None, admin, db)
    assert out["emailed"] is True and out["getting_started"]["link_sent_days"] == 0
    (m,) = mail
    assert m.to == "priya@example.in" and m.subject.endswith("download link")
    assert "Download for Mac" in m.html


def test_no_link_for_a_licence_that_is_withdrawn_or_paused(db, mail, monkeypatch):
    monkeypatch.setattr(licences, "_require_publisher", lambda: None)
    admin = SimpleNamespace(id=1)
    gone = _licence(db, kid="L-GONE", revoked_at=ist.now())
    held = _licence(db, kid="L-HOLD", email="h@example.in", suspended_at=ist.now())
    for lic in (gone, held):
        for call in (licences.download_link, licences.send_link):
            with pytest.raises(HTTPException) as e:
                call(lic.id, None, admin, db)
            assert e.value.status_code == 409
    assert not mail


# ------------------------------------------------- E11: the expired link
def _expired(kid="L-ONB1"):
    return personal_copy.make_link_token(kid, days=30, now=time.time() - 31 * 86400)


def test_an_expired_link_offers_a_new_one_without_showing_the_address(db, mail, site):
    _licence(db)
    r = site.get(f"/api/public/my-copy/{_expired()}/windows")
    assert r.status_code == 200 and "This link has expired" in r.text
    assert "Email me a new link" in r.text and 'method="post"' in r.text
    assert "pr•••••@example.in" in r.text and "priya@example.in" not in r.text
    assert not mail                                  # opening the page sends nothing


def test_renewing_emails_the_licence_address_once_an_hour(db, mail, site):
    lic = _licence(db)
    url = f"/api/public/my-copy/{_expired()}/renew"
    r = site.post(url)
    assert "Check your email" in r.text and "pr•••••@example.in" in r.text
    (m,) = mail
    assert m.to == "priya@example.in" and m.subject == "Your new SafeNest download link"
    # The new link is in the email, never on the page.
    assert "/my-copy/" not in r.text and "/my-copy/" in m.body
    new = m.body.split("/my-copy/")[1].split("/")[0]
    assert personal_copy.read_link_token(new) == "L-ONB1"

    site.post(url); site.post(url)                    # pressed again, or a scanner
    assert len(mail) == 1
    lic.link_sent_at = ist.now() - timedelta(hours=2)
    db.commit()
    site.post(url)
    assert len(mail) == 2


def test_a_forged_link_gets_no_offer_and_no_email(db, mail, site):
    _licence(db)
    kid, exp, sig = _expired().split(".")
    for bad in (f"L-OTHER.{exp}.{sig}", f"{kid}.{exp}.AAAA", "nonsense", f"{kid}.{exp}.é"):
        page = site.get(f"/api/public/my-copy/{bad}/windows")
        assert "Email me a new link" not in page.text and "expired" in page.text
        assert "Check your email" not in site.post(f"/api/public/my-copy/{bad}/renew").text
    assert not mail


def test_a_withdrawn_or_paused_licence_cannot_renew(db, mail, site):
    lic = _licence(db)
    for field in ("revoked_at", "suspended_at"):
        setattr(lic, field, ist.now()); db.commit()
        assert "not available" in site.get(f"/api/public/my-copy/{_expired()}/windows").text
        assert "not available" in site.post(f"/api/public/my-copy/{_expired()}/renew").text
        setattr(lic, field, None); db.commit()
    assert not mail


def test_without_email_set_up_the_page_says_to_reply(db, site, monkeypatch):
    monkeypatch.setattr(mailer, "is_configured", lambda db: False)
    _licence(db)
    r = site.get(f"/api/public/my-copy/{_expired()}/windows")
    assert "Reply to your licence email" in r.text and "Email me a new link" not in r.text
    assert "Reply to your licence email" in site.post(
        f"/api/public/my-copy/{_expired()}/renew").text


# ------------------------------------------- E11: "your address is off"
NOW = ist.now().replace(microsecond=0)


def _hosted(**kw):
    base = dict(key_id="L-H", name="Priya", email="p@example.in", tunnel_id="T1",
                hostname="priya.example.in", revoked_at=None, suspended_at=None,
                expires_on=None, off_notified_at=None)
    return SimpleNamespace(**{**base, **kw})


def _down(days):
    return {"T1": {"status": "down", "since": NOW - timedelta(days=days)}}


def test_off_email_waits_two_days_and_gives_up_after_two_weeks():
    lic = _hosted()
    assert onboarding.due_address_alerts([lic], _down(1), NOW) == []       # a night off
    assert [l for l, _ in onboarding.due_address_alerts([lic], _down(3), NOW)] == [lic]
    assert onboarding.due_address_alerts([lic], _down(20), NOW) == []      # nobody is using it


def test_off_email_is_only_for_an_address_that_was_working():
    lic = _hosted()
    since = NOW - timedelta(days=3)
    for status in ("healthy", "degraded", "inactive"):                     # inactive = never set up
        assert onboarding.due_address_alerts(
            [lic], {"T1": {"status": status, "since": since}}, NOW) == []
    assert onboarding.due_address_alerts([lic], {}, NOW) == []             # unknown is not "off"
    assert onboarding.due_address_alerts([_hosted(tunnel_id=None)], _down(3), NOW) == []


def test_off_email_goes_once_per_outage():
    since = NOW - timedelta(days=3)
    told = _hosted(off_notified_at=since + timedelta(days=2))
    assert onboarding.due_address_alerts([told], _down(3), NOW) == []
    # It came back and went off again later: that is a new outage.
    again = _hosted(off_notified_at=NOW - timedelta(days=30))
    assert len(onboarding.due_address_alerts([again], _down(3), NOW)) == 1


def test_off_email_skips_licences_that_are_not_live():
    for lic in (_hosted(revoked_at=NOW), _hosted(suspended_at=NOW),
                _hosted(expires_on=(NOW - timedelta(days=1)).date())):
        assert onboarding.due_address_alerts([lic], _down(3), NOW) == []


def test_the_off_pass_sends_and_remembers(db, mail, monkeypatch):
    monkeypatch.setattr(onboarding.cftunnel, "configured", lambda: True)
    monkeypatch.setattr(onboarding, "address_states", lambda force=False: _down(3))
    lic = _licence(db, tunnel_id="T1", hostname="priya.example.in")
    db.add(models.MailSettings(enabled=1, host="smtp.example.in", from_addr="a@example.in"))
    db.commit()

    assert onboarding.run_address_alerts(db, now=NOW, force=True) == 1
    (m,) = mail
    assert m.to == "priya@example.in" and "priya.example.in" in m.body
    assert "Your photos and files are safe" in m.body
    db.refresh(lic)
    assert lic.off_notified_at is not None
    assert onboarding.run_address_alerts(db, now=NOW, force=True) == 0     # once


def test_the_off_pass_can_be_switched_off(db, mail, monkeypatch):
    monkeypatch.setattr(onboarding.cftunnel, "configured", lambda: True)
    monkeypatch.setattr(onboarding, "address_states", lambda force=False: _down(3))
    _licence(db, tunnel_id="T1", hostname="priya.example.in")
    db.add(models.MailSettings(enabled=1, host="smtp.example.in", from_addr="a@example.in",
                               address_alerts=0))
    db.commit()
    assert onboarding.run_address_alerts(db, now=NOW, force=True) == 0 and not mail


# ------------------------------------------------ E4: one Setup.exe on Windows
def test_the_email_explains_the_windows_warning_when_the_download_is_a_setup(db, mail, monkeypatch):
    from app import installer
    win_first = {"windows": LINKS["windows"], "mac": LINKS["mac"]}
    monkeypatch.setattr(installer, "available", lambda: True)
    _, text, html = onboarding.ready_email(db, name="Priya", links=win_first, brand="SafeNest")
    assert "Windows protected your PC" in text and "Run anyway" in html
    assert "README" not in text
    # A Mac download is still an archive with a README, and so is a zip.
    _, text, _ = onboarding.ready_email(db, name="Priya", links=LINKS, brand="SafeNest")
    assert "README" in text and "Run anyway" not in text
    monkeypatch.setattr(installer, "available", lambda: False)
    _, text, _ = onboarding.ready_email(db, name="Priya", links=win_first, brand="SafeNest")
    assert "README" in text


# ------------------------------------------- E1: "we got your request" email
def test_the_person_who_asked_gets_an_email_at_once(db, mail, site, monkeypatch):
    monkeypatch.setattr(mailer, "enqueue_alert", lambda *a, **k: None)
    site.post("/api/public/licence-request",
              json={"name": "Priya Sharma", "email": "Priya@Example.in",
                    "message": "For my shop <b>now</b> https://evil.example"})
    (ack,) = mail
    assert ack.to == "priya@example.in" and ack.kind == "request-ack"
    assert ack.subject.startswith("We got your ") and ack.subject.endswith(" request")
    assert "Hello Priya," in ack.body and "already activated" in ack.body
    assert "no key to paste" in ack.body and "no key to paste" in ack.html
    # Sent to an address a stranger typed: nothing of theirs but the first name.
    for part in (ack.body, ack.html):
        assert "evil.example" not in part and "For my shop" not in part
        assert "http" not in part.replace("http://www.w3.org", "")


def test_a_second_press_sends_one_acknowledgement(db, mail, site, monkeypatch):
    monkeypatch.setattr(mailer, "enqueue_alert", lambda *a, **k: None)
    for _ in range(2):
        site.post("/api/public/licence-request", json={"name": "Priya", "email": "p@example.in"})
    assert len(mail) == 1


def test_no_acknowledgement_when_mail_is_not_set_up(db, mail, site, monkeypatch):
    monkeypatch.setattr(mailer, "is_configured", lambda db: False)
    monkeypatch.setattr(mailer, "enqueue_alert", lambda *a, **k: None)
    r = site.post("/api/public/licence-request", json={"name": "Priya", "email": "p@example.in"})
    assert r.json() == {"ok": True, "queued": True, "confirm": False} and mail == []


def test_a_mail_fault_never_fails_the_request(db, mail, site, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("queue is down")

    monkeypatch.setattr(mailer, "enqueue_alert", lambda *a, **k: None)
    monkeypatch.setattr(mailer, "enqueue", boom)
    r = site.post("/api/public/licence-request", json={"name": "Priya", "email": "p@example.in"})
    assert r.status_code == 200 and db.query(models.LicenceRequest).count() == 1


def test_a_name_with_markup_is_escaped_in_the_acknowledgement(db, mail):
    req = models.LicenceRequest(name="<script>x</script> Rao", email="r@example.in",
                                status="pending", created_at=ist.now())
    _, text, html = onboarding.request_received(db, req, brand="SafeNest")
    assert "<script>" not in html
