"""The Growth jobs (app/growth.py) and what they hang on.

What is pinned here, by the item in docs/TASKS.md section F:

  the switches   everything a customer would notice starts OFF, and a value
                 that is not allowed is refused whole
  F1             opening the confirm link gives nothing (mail scanners open
                 links); pressing the button does, once, within a daily limit,
                 and never a second licence for the same email
  F2             the follow-up goes to people who got the link and did not
                 download, twice at most, and never at night
  F3             the videos are served in pieces, and plays are counted
  F3, F10        each page shows its video until the owner switches it off;
                 the guide has 5 steps; the words about how the link comes
                 follow "no waiting"; a fault in the switches serves the page
                 as it is written
  F6             the reminders before the end need a way to pay, and go once
                 for each end date
  F7             a renewal reaches the copy by itself, keeps the family's
                 sign-ins, and a wrong answer is never installed
  F8             one email for one long failure

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_growth.py -q
"""
from __future__ import annotations

import re
import struct
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import growth, ist, licensing, mailer, models, onboarding, personal_copy, ratelimit, weburl
from app.config import settings
from app.models import (AuditLog, GrowthEvent, License, LicenceRequest, SiteOutage, User)
from app.routers import admin as admin_router
from app.routers import licences, storefront
from app.security import create_token, hash_password

BASE = "https://app.example.in"
NOW = datetime(2026, 12, 31, 11, 0, 0)          # daytime: emails may go out
WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36"
MID = "m" * 64


# ----------------------------------------------------------------- fixtures
@pytest.fixture(autouse=True)
def _fresh_pacing():
    """Each job remembers when it last ran; a test must not inherit that."""
    for k in growth._ran:
        growth._ran[k] = 0.0
    yield


@pytest.fixture
def keys(monkeypatch):
    priv, pub = licensing.new_keypair()
    monkeypatch.setattr(settings, "license_signing_key_hex", priv)
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    return priv, pub


@pytest.fixture
def mail(monkeypatch):
    """Mail switched on, everything queued captured, and no road to Cloudflare
    or to a real build of somebody's copy."""
    sent = []

    def enqueue(db, to, subject, body, **k):
        sent.append(SimpleNamespace(to=to, subject=subject, body=body,
                                    html=k.get("html") or "", kind=k.get("kind")))
        return len(sent)

    def enqueue_alert(db, subject, body, kind="", html=None):
        return enqueue(db, "OWNER", subject, body, kind=kind, html=html)

    monkeypatch.setattr(mailer, "is_configured", lambda db: True)
    monkeypatch.setattr(mailer, "enqueue", enqueue)
    monkeypatch.setattr(mailer, "enqueue_alert", enqueue_alert)
    monkeypatch.setattr(weburl, "public_url", lambda db: BASE + "/")
    monkeypatch.setattr(onboarding, "live_platforms", lambda db: ["windows", "mac"])
    monkeypatch.setattr(onboarding, "_brand", lambda db: "SafeNest")
    monkeypatch.setattr(storefront, "app_name", lambda db: "SafeNest")
    monkeypatch.setattr(settings, "cf_api_token", "")
    monkeypatch.setattr(personal_copy, "ensure", lambda *a, **k: "building")
    return sent


@pytest.fixture
def site():
    api = FastAPI()
    api.include_router(storefront.public)
    api.include_router(storefront.pages)
    api.include_router(storefront.admin_r)
    api.include_router(licences.public)
    api.include_router(admin_router.router)
    return TestClient(api)


def _admin(db) -> dict:
    now = ist.now()
    u = User(name="Owner", email="owner@example.com", password_hash=hash_password("x" * 12),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return {"Authorization": f"Bearer {create_token(u)}"}


def _lic(db, kid="L-G1", email="priya@example.in", days_ago=3, **kw) -> License:
    born = kw.pop("created_at", NOW - timedelta(days=days_ago))
    lic = License(key_id=kid, name=kw.pop("name", "Priya Sharma"), email=email, role="user",
                  issued_on=kw.pop("issued_on", born.date()),
                  expires_on=kw.pop("expires_on", born.date() + timedelta(days=183)),
                  token=kw.pop("token", "SIGNED"), created_at=born, updated_at=born,
                  link_sent_at=kw.pop("link_sent_at", born), **kw)
    db.add(lic)
    db.commit()
    return lic


def _ask(site, name="Priya Sharma", email="priya@example.in"):
    return site.post("/api/public/licence-request", json={"name": name, "email": email},
                     headers={"user-agent": WIN_UA})


def _confirm_path(sent) -> str:
    body = next(m.body for m in reversed(sent) if m.kind == "confirm")
    return re.search(re.escape(BASE) + r"(/api/public/confirm/\S+)", body).group(1)


# ------------------------------------------------------------- the switches
def test_everything_a_customer_would_notice_starts_off(db):
    cfg = growth.read(db)
    assert cfg["no_waiting"]["on"] is False
    assert cfg["followup"]["on"] is False
    assert cfg["expiry"]["on"] is False
    assert cfg["watch"]["alert"] is False
    # The owner asked for the videos on the website; those two start on.
    assert cfg["videos"] == {"home": True, "guide": True}
    assert (cfg["no_waiting"]["days"], cfg["no_waiting"]["seats"]) == (183, 5)


def test_a_change_is_kept_and_the_rest_is_left_alone(db):
    growth.save(db, {"followup": {"on": True, "first_days": 3}}, user_id=7)
    cfg = growth.read(db)
    assert cfg["followup"] == {"on": True, "first_days": 3, "second_days": 7}
    assert cfg["no_waiting"] == growth.DEFAULTS["no_waiting"]
    row = db.query(models.GrowthSettings).one()
    assert row.updated_by == 7 and row.updated_at is not None


@pytest.mark.parametrize("patch, words", [
    ({}, "Nothing to save"),
    ({"nope": {"on": True}}, "Unknown setting: nope"),
    ({"followup": {"nope": 1}}, "Unknown setting: followup.nope"),
    ({"followup": {"on": 1}}, "on or off"),
    ({"followup": {"on": "yes"}}, "on or off"),
    ({"no_waiting": {"days": True}}, "whole number"),
    ({"no_waiting": {"days": "183"}}, "whole number"),
    ({"no_waiting": {"days": 3}}, "between 7 and 3650"),
    ({"no_waiting": {"seats": 51}}, "between 1 and 50"),
    ({"no_waiting": {"per_day": 0}}, "between 1 and 500"),
    ({"followup": {"first_days": 7, "second_days": 7}}, "must come after"),
    ({"expiry": {"first_days": 3, "second_days": 3}}, "must come before"),
    ({"stores": {"play_url": "http://play.example/app"}}, "https://"),
    ({"stores": {"appstore_url": "https://apps.example/a b"}}, "https://"),
    ({"payment": {"link": "javascript:alert(1)"}}, "https://"),
    ({"payment": {"upi_id": "not a upi id"}}, "UPI ID"),
    ({"expiry": {"on": True}}, "way to pay"),
])
def test_a_value_that_is_not_allowed_is_refused_and_nothing_is_saved(db, patch, words):
    with pytest.raises(ValueError, match=re.escape(words)):
        growth.save(db, patch)
    assert db.query(models.GrowthSettings).count() == 0
    assert growth.read(db) == growth.DEFAULTS


def test_one_bad_value_stops_the_good_ones_beside_it(db):
    with pytest.raises(ValueError):
        growth.save(db, {"followup": {"on": True}, "no_waiting": {"days": 1}})
    assert growth.read(db)["followup"]["on"] is False


def test_the_reminders_can_be_turned_on_once_there_is_a_way_to_pay(db):
    cfg = growth.save(db, {"payment": {"link": "https://pay.example/safenest",
                                       "upi_id": "safenest@okbank", "payee": "SafeNest"},
                           "expiry": {"on": True}})
    assert cfg["expiry"]["on"] is True and growth.pay_ready(cfg)
    # A UPI ID alone is not a way to pay yet: the page that would use it is
    # not built, so an email would have nowhere to send the customer.
    assert growth.pay_ready({"payment": {"link": "", "upi_id": "safenest@okbank"}}) is False


def test_a_damaged_or_wrongly_typed_saved_value_reads_as_the_default(db):
    db.add(models.GrowthSettings(id=1, data='{"no_waiting": {"on": 1, "days": "x", "seats": 9},'
                                            ' "junk": 5, "followup": "no"}'))
    db.commit()
    cfg = growth.read(db)
    assert cfg["no_waiting"] == {"on": False, "days": 183, "seats": 9, "per_day": 20}
    assert cfg["followup"] == growth.DEFAULTS["followup"] and "junk" not in cfg
    db.query(models.GrowthSettings).update({"data": "not json"})
    db.commit()
    assert growth.read(db) == growth.DEFAULTS


# ------------------------------------------------------- F1: the small parts
def test_the_confirm_link_proves_the_request_and_nothing_else():
    t = growth.confirm_token(41)
    assert growth.confirm_token_state(t) == (41, False)
    rid, exp, sig = t.split(".")
    assert growth.confirm_token_state(f"42.{exp}.{sig}") == (None, False)       # another request
    assert growth.confirm_token_state(f"{rid}.{int(exp) + 9}.{sig}") == (None, False)
    for junk in ("", "x", "1.2", "a.b.c", "٤١.1.x", f"{rid}.{exp}.é", f"{rid}.{exp}."):
        assert growth.confirm_token_state(junk) == (None, False)
    old = growth.confirm_token(41, now=time.time() - 8 * 86400)
    assert growth.confirm_token_state(old) == (41, True)
    # Not a download link, and a download link is not a confirm link.
    assert personal_copy.link_token_state(t) == (None, False)
    assert growth.confirm_token_state(personal_copy.make_link_token("41")) == (None, False)


@pytest.mark.parametrize("days, words", [
    (183, "6 months"), (180, "6 months"), (365, "1 year"), (366, "1 year"),
    (90, "3 months"), (30, "1 month"), (14, "14 days"), (45, "45 days"), (7, "7 days"),
])
def test_the_free_time_is_said_as_a_person_says_it(days, words):
    assert growth.free_words(days) == words


# ------------------------------------------------- F1: off is the old road
def test_with_the_switch_off_a_request_waits_for_the_owner_as_before(db, keys, mail, site):
    r = _ask(site)
    assert r.json() == {"ok": True, "queued": True, "confirm": False}
    assert [m.kind for m in mail] == ["request", "request-ack"]
    assert mail[0].to == "OWNER" and mail[1].subject == "We got your SafeNest request"
    assert db.query(GrowthEvent).count() == 0 and db.query(License).count() == 0


def test_without_working_email_the_switch_changes_nothing(db, keys, mail, site, monkeypatch):
    growth.save(db, {"no_waiting": {"on": True}})
    monkeypatch.setattr(mailer, "is_configured", lambda db: False)
    assert _ask(site).json()["confirm"] is False
    assert [m.kind for m in mail] == ["request"]         # the owner is still told
    assert db.query(GrowthEvent).count() == 0


# --------------------------------------------------------- F1: no waiting
def test_asking_sends_one_email_and_the_owner_is_not_needed_yet(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    assert _ask(site).json() == {"ok": True, "queued": True, "confirm": True}
    (m,) = mail
    assert (m.to, m.kind) == ("priya@example.in", "confirm")
    assert m.subject == "Confirm your email to get SafeNest"
    assert "Hi Priya," in m.body and "Free for 6 months, with every feature." in m.body
    assert "If you did not ask for SafeNest, do nothing." in m.body
    assert "Confirm my email" in m.html and _confirm_path(mail) in m.html
    assert db.query(LicenceRequest).one().status == "pending"
    assert db.query(License).count() == 0


def test_asking_again_cannot_fill_an_inbox(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)
    _ask(site)
    _ask(site)
    assert len(mail) == 1 and db.query(LicenceRequest).count() == 1
    # An hour later the email may have been lost: one more is sent.
    ev = db.query(GrowthEvent).filter(GrowthEvent.kind == "confirm_sent").one()
    ev.at = ist.now() - timedelta(hours=2)
    db.commit()
    _ask(site)
    assert [m.kind for m in mail] == ["confirm", "confirm"]


def test_opening_the_link_gives_nothing_because_mail_scanners_open_links(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)
    path = _confirm_path(mail)
    for _ in range(3):
        r = site.get(path)
        assert r.status_code == 200 and "One more press, Priya" in r.text
        assert f'<form method="post" action="{path}">' in r.text
        assert "pr•••••@example.in" in r.text and "priya@example.in" not in r.text
    assert db.query(License).count() == 0
    assert db.query(LicenceRequest).one().status == "pending"
    assert db.query(GrowthEvent).filter(GrowthEvent.kind == "confirmed").count() == 0
    assert len(mail) == 1


def test_pressing_the_button_gives_the_licence_once(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)
    path = _confirm_path(mail)
    r = site.post(path)
    assert r.status_code == 200 and "Thank you, Priya." in r.text
    assert "Your download link is on its way" in r.text

    lic = db.query(License).one()
    seen = licensing.parse(lic.token, keys[1])
    assert seen["state"] == licensing.OK and licensing.seats_allowed(seen) == 5
    assert lic.expires_on == ist.today() + timedelta(days=183)
    assert (lic.seats, lic.created_by, lic.note) == (5, None, f"No waiting, request #{lic_req(db).id}")
    req = lic_req(db)
    assert (req.status, req.key_id, req.handled_by) == ("approved", lic.key_id, None)
    assert req.handled_at is not None

    kinds = [m.kind for m in mail]
    assert kinds == ["confirm", "licence", "no-waiting"]
    ready, fyi = mail[1], mail[2]
    assert ready.to == "priya@example.in" and "/api/public/my-copy/" in ready.body
    assert lic.token not in ready.body                  # the copy carries it; no key to paste
    assert fyi.to == "OWNER" and fyi.subject == "New customer - Priya Sharma (no waiting)"
    assert "Nothing is needed from you." in fyi.body and lic.key_id in fyi.body

    assert growth.noted(db, "auto_issue", lic.key_id) and growth.noted(db, "confirmed", req.id)
    audit = db.query(AuditLog).filter(AuditLog.action == "licence_issue").one()
    assert audit.user_id is None and '"via": "no-waiting"' in audit.meta
    # It is not the owner's choice, so it must not become the Approve screen's.
    assert onboarding.approval_defaults(db) == {"perpetual": False, "days": 365, "seats": 1}

    # Pressing again, or opening the email again: the same page, nothing new.
    assert "Thank you, Priya." in site.post(path).text
    assert "Thank you, Priya." in site.get(path).text
    assert db.query(License).count() == 1 and len(mail) == 3


def lic_req(db) -> LicenceRequest:
    return db.query(LicenceRequest).order_by(LicenceRequest.id.desc()).first()


def test_two_presses_in_the_same_moment_make_one_licence(db, keys, mail, monkeypatch):
    """A double-click. Both presses read the request while it is pending; one
    makes the licence and the other is told it is already approved. Each press
    is allowed a second licence for the email, so the only thing that can stop
    the second is the request itself, looked at again under the lock."""
    import threading

    from fastapi import HTTPException

    from app.database import SessionLocal

    req = LicenceRequest(name="Priya Sharma", email="priya@example.in", status="pending",
                         platform="windows", created_at=ist.now())
    db.add(req)
    db.commit()
    rid = req.id

    real = storefront.issue_and_store

    def slow(*a, **k):
        time.sleep(0.3)                 # long enough for the other press to arrive
        return real(*a, **k)

    monkeypatch.setattr(storefront, "issue_and_store", slow)
    together = threading.Barrier(2)
    made, refused, broke = [], [], []

    def press():
        s = SessionLocal()
        try:
            mine = s.query(LicenceRequest).filter(LicenceRequest.id == rid).one()
            assert mine.status == "pending"
            together.wait(timeout=10)
            out = storefront.issue_for_request(s, mine, days=183, seats=5, note="t", by=None,
                                               via="no-waiting", allow_duplicate=True,
                                               reserve=False)
            made.append(out["lic"].key_id)
        except HTTPException as exc:
            refused.append((exc.status_code, exc.detail))
        except Exception as exc:        # a thread must not fail in silence
            broke.append(repr(exc))
        finally:
            s.close()

    presses = [threading.Thread(target=press) for _ in range(2)]
    for t in presses:
        t.start()
    for t in presses:
        t.join(timeout=30)
    assert not broke and len(made) == 1
    assert refused == [(409, "This request is already approved.")]
    db.expire_all()
    assert db.query(License).count() == 1 and lic_req(db).key_id == made[0]
    assert sum(1 for m in mail if m.kind == "licence") == 1


def test_the_free_time_and_sign_ins_come_from_the_settings(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True, "days": 30, "seats": 2}})
    _ask(site)
    assert "Free for 1 month, with every feature." in mail[0].body
    site.post(_confirm_path(mail))
    lic = db.query(License).one()
    assert lic.expires_on == ist.today() + timedelta(days=30) and lic.seats == 2


def test_past_the_daily_limit_a_person_looks_at_the_rest(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True, "per_day": 1}})
    _ask(site, "Priya Sharma", "priya@example.in")
    site.post(_confirm_path(mail))
    assert db.query(License).count() == 1
    _ask(site, "Ravi Kumar", "ravi@example.in")
    path = _confirm_path(mail)
    r = site.post(path)
    assert "Thank you, Ravi." in r.text and "usually within a day" in r.text
    assert "on its way" not in r.text
    assert db.query(License).count() == 1 and lic_req(db).status == "pending"
    alert = mail[-1]
    assert (alert.to, alert.kind) == ("OWNER", "request") and "Ravi Kumar" in alert.subject
    # Pressing again does not email the owner again.
    n = len(mail)
    site.post(path)
    assert len(mail) == n
    # The owner can still approve it by hand, the usual way.
    r = site.post(f"/api/licence-requests/{lic_req(db).id}/approve", json={"days": 365},
                  headers=_admin(db))
    assert r.status_code == 200 and db.query(License).count() == 2


def test_an_email_that_already_holds_a_licence_never_gets_a_second_by_itself(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _lic(db, kid="L-OLD1", email="Priya@Example.in", created_at=ist.now() - timedelta(days=200))
    _ask(site)
    r = site.post(_confirm_path(mail))
    assert "usually within a day" in r.text
    assert db.query(License).count() == 1 and lic_req(db).status == "pending"
    assert mail[-1].kind == "request" and "L-OLD1" in mail[-1].body


def test_turned_off_after_the_email_went_the_request_waits_for_the_owner(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)
    growth.save(db, {"no_waiting": {"on": False}})
    r = site.post(_confirm_path(mail))
    assert "usually within a day" in r.text and db.query(License).count() == 0
    assert mail[-1].kind == "request" and mail[-1].to == "OWNER"
    assert growth.noted(db, "confirmed", lic_req(db).id)


def test_a_dead_link_says_the_same_thing_whatever_is_wrong_with_it(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)
    req = lic_req(db)
    good = growth.confirm_token(req.id)
    forged = good[:-2] + ("AA" if not good.endswith("AA") else "BB")
    expired = growth.confirm_token(req.id, now=time.time() - 8 * 86400)
    unknown = growth.confirm_token(999)
    pages = set()
    for token in (forged, expired, unknown, "nonsense"):
        for call in (site.get, site.post):
            r = call(f"/api/public/confirm/{token}")
            assert r.status_code == 200
            pages.add(r.text)
    req.status = "rejected"
    db.commit()
    pages.add(site.post(f"/api/public/confirm/{good}").text)
    assert len(pages) == 1 and "This link is not active" in pages.pop()
    assert db.query(License).count() == 0


def test_a_failure_while_issuing_leaves_it_for_the_owner(db, keys, mail, site, monkeypatch):
    growth.save(db, {"no_waiting": {"on": True}})
    _ask(site)

    def boom(*a, **k):
        raise RuntimeError("signing failed")

    monkeypatch.setattr(storefront, "issue_and_store", boom)
    r = site.post(_confirm_path(mail))
    assert "usually within a day" in r.text
    assert lic_req(db).status == "pending" and mail[-1].kind == "request"


def test_the_owner_sees_who_has_confirmed(db, keys, mail, site):
    growth.save(db, {"no_waiting": {"on": True, "per_day": 1}})
    head = _admin(db)
    _ask(site, "Priya Sharma", "priya@example.in")
    rows = site.get("/api/licence-requests", headers=head).json()["requests"]
    assert rows[0]["confirm"] == "sent"
    site.post(_confirm_path(mail))                         # issued: no longer pending
    _ask(site, "Ravi Kumar", "ravi@example.in")
    site.post(_confirm_path(mail))                         # past the limit: confirmed, waiting
    rows = site.get("/api/licence-requests", headers=head).json()["requests"]
    assert [(r["name"], r["status"], r.get("confirm")) for r in rows] == [
        ("Ravi Kumar", "pending", "done"), ("Priya Sharma", "approved", None)]


def test_a_request_from_before_the_switch_has_no_mark(db, keys, mail, site):
    _ask(site)
    rows = site.get("/api/licence-requests", headers=_admin(db)).json()["requests"]
    assert rows[0]["confirm"] == ""


# ----------------------------------------------------------- F2: follow-up
@pytest.mark.parametrize("why, kw, sent, want", [
    ("two days and no download", dict(days_ago=2), {}, 1),
    ("one day is too soon", dict(days_ago=1), {}, None),
    ("they downloaded", dict(days_ago=5, downloaded_at=NOW - timedelta(days=1)), {}, None),
    ("they opened it", dict(days_ago=5, checkins=1), {}, None),
    ("activated on a computer", dict(days_ago=5, machine_id=MID), {}, None),
    ("withdrawn", dict(days_ago=5, revoked_at=NOW), {}, None),
    ("suspended", dict(days_ago=5, suspended_at=NOW), {}, None),
    ("past its date", dict(days_ago=5, expires_on=NOW.date() - timedelta(days=1)), {}, None),
    ("never emailed a link", dict(days_ago=5, link_sent_at=None), {}, None),
    ("a link was sent this morning", dict(days_ago=5, link_sent_at=NOW - timedelta(hours=3)), {}, None),
    ("approved 31 days ago: the link is dead", dict(days_ago=31), {}, None),
    ("the first went; a week is not up", dict(days_ago=6), {1: NOW - timedelta(days=4)}, None),
    ("a week, and five days since the first", dict(days_ago=7), {1: NOW - timedelta(days=5)}, 2),
    ("a week, but the first went yesterday", dict(days_ago=12), {1: NOW - timedelta(days=1)}, None),
    ("both went", dict(days_ago=20), {1: NOW - timedelta(days=18), 2: NOW - timedelta(days=13)}, None),
])
def test_who_is_due_a_follow_up(db, why, kw, sent, want):
    lic = _lic(db, **kw)
    due = growth.due_followups([lic], {lic.key_id: sent} if sent else {}, NOW)
    assert due == ([(lic, want)] if want else []), why


def test_the_follow_up_goes_out_once_then_once_more_then_never(db, keys, mail):
    growth.save(db, {"followup": {"on": True}})
    lic = _lic(db, days_ago=2)
    assert growth.run_followups(db, NOW) == 1
    (m,) = mail
    assert (m.to, m.kind, m.subject) == ("priya@example.in", "followup",
                                         "Your SafeNest copy is waiting")
    assert "Hi Priya," in m.body and "Setting it up takes about 5 minutes." in m.body
    assert "/api/public/my-copy/" in m.body and "SIGNED" not in m.body + m.html
    assert "Download SafeNest for Windows" in m.html and "Using a Mac?" in m.html
    assert "Stuck? Reply to this email and we will help." in m.body
    db.refresh(lic)
    assert lic.link_sent_at == NOW

    later = NOW + timedelta(hours=2)
    growth._ran["followups"] = 0.0
    assert growth.run_followups(db, later) == 0            # not again the same week
    week = NOW + timedelta(days=5)
    growth._ran["followups"] = 0.0
    assert growth.run_followups(db, week) == 1
    assert "This is our last reminder." in mail[1].body
    growth._ran["followups"] = 0.0
    assert growth.run_followups(db, week + timedelta(days=9)) == 0
    assert len(mail) == 2
    assert growth.followup_results(db) == {"sent": 2, "people": 1, "came_back": 0}
    lic.downloaded_at = week + timedelta(hours=1)
    db.commit()
    assert growth.followup_results(db)["came_back"] == 1


def test_the_follow_up_is_off_until_it_is_turned_on(db, keys, mail):
    _lic(db, days_ago=3)
    assert growth.run_followups(db, NOW, force=True) == 0 and mail == []


def test_no_follow_up_at_night_or_twice_in_an_hour_or_from_a_customers_copy(db, keys, mail, monkeypatch):
    growth.save(db, {"followup": {"on": True}})
    _lic(db, days_ago=3)
    assert growth.run_followups(db, NOW.replace(hour=3)) == 0
    growth._ran["followups"] = time.time()                 # it ran a moment ago
    assert growth.run_followups(db, NOW) == 0
    growth._ran["followups"] = 0.0
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    assert growth.run_followups(db, NOW) == 0 and mail == []


def test_a_wrong_rule_cannot_email_everybody_at_once(db, keys, mail):
    growth.save(db, {"followup": {"on": True}})
    for i in range(growth.PER_PASS + 5):
        _lic(db, kid=f"L-M{i:03d}", email=f"p{i}@example.in", days_ago=3)
    assert growth.run_followups(db, NOW) == growth.PER_PASS


def test_the_email_only_promises_a_video_the_guide_really_has(db, keys, mail, monkeypatch):
    lic = _lic(db)
    links = {"windows": BASE + "/api/public/my-copy/t/windows"}
    monkeypatch.setattr(growth, "guide_has_video", lambda db=None: False)
    _, text, html = growth.followup_email(db, lic, links, 1)
    assert "Read the short guide." in text and "video" not in text + html
    monkeypatch.setattr(growth, "guide_has_video", lambda db=None: True)
    _, text, html = growth.followup_email(db, lic, links, 1)
    assert "Watch the 2-minute video." in text and f'href="{BASE}/guide"' in html


def test_the_guide_has_the_video_only_when_the_page_and_the_file_both_do(tmp_path, monkeypatch):
    video = tmp_path / "video"
    video.mkdir()
    monkeypatch.setattr(growth, "VIDEO_DIR", video)
    assert growth.guide_has_video() is False                # no page at all
    (tmp_path / "guide.html").write_text('<video src="/storefront-video/safenest-how-to.mp4">',
                                         encoding="utf-8")
    assert growth.guide_has_video() is False                # the page names a file that is not there
    (video / "safenest-how-to.mp4").write_bytes(b"x")
    assert growth.guide_has_video() is True
    (tmp_path / "guide.html").write_text("<p>Six easy steps</p>", encoding="utf-8")
    assert growth.guide_has_video() is False


def test_the_number_of_guide_steps_is_counted_on_the_page(tmp_path, monkeypatch):
    """The videos say "step 1 of 5". The Growth page must show what the guide
    really has, not what it is meant to have one day."""
    assert growth.guide_steps() >= 5                        # the real page
    video = tmp_path / "video"
    video.mkdir()
    monkeypatch.setattr(growth, "VIDEO_DIR", video)
    assert growth.guide_steps() == 0                        # no page at all
    (tmp_path / "guide.html").write_text(
        '<ol class="steps">' + "".join(f'<li class="st" id="step-{n}" style="--c:#000">'
                                       for n in (1, 2, 3)) + "</ol>", encoding="utf-8")
    assert growth.guide_steps() == 3


# ------------------------------------------------------ F6: before it ends
def _ending(db, left, **kw) -> License:
    kw.setdefault("checkins", 3)
    end = NOW.date() + timedelta(days=left)
    born = datetime.combine(end - timedelta(days=183), datetime.min.time())
    return _lic(db, created_at=born, expires_on=end, **kw)


@pytest.mark.parametrize("why, left, kw, sent, want", [
    ("fourteen days left", 14, {}, {}, 1),
    ("fifteen is too early", 15, {}, {}, None),
    ("ten days left and never reminded", 10, {}, {}, 1),
    ("the first went", 10, {}, {1: NOW - timedelta(days=4)}, None),
    ("three days left", 3, {}, {1: NOW - timedelta(days=11)}, 2),
    ("three days left and never reminded", 3, {}, {}, 2),
    ("the first went yesterday", 3, {}, {1: NOW - timedelta(days=1)}, None),
    ("the last day", 0, {}, {1: NOW - timedelta(days=14)}, 2),
    ("both went", 2, {}, {1: NOW - timedelta(days=12), 2: NOW - timedelta(days=1)}, None),
    ("already over", -1, {}, {}, None),
    ("never opened: nothing to continue", 10, dict(checkins=0), {}, None),
    ("opened, known by its computer", 10, dict(checkins=0, machine_id=MID), {}, 1),
    ("withdrawn", 10, dict(revoked_at=NOW), {}, None),
    ("suspended", 10, dict(suspended_at=NOW), {}, None),
])
def test_who_is_due_a_reminder(db, why, left, kw, sent, want):
    lic = _ending(db, left, **kw)
    key = (lic.key_id, lic.expires_on.isoformat())
    due = growth.due_expiry([lic], {key: sent} if sent else {}, NOW)
    assert due == ([(lic, want, left)] if want else []), why


def test_a_licence_with_no_end_is_never_reminded(db):
    lic = _lic(db, checkins=3)
    lic.expires_on = None
    assert growth.due_expiry([lic], {}, NOW) == []


def test_the_first_reminder_says_the_price_and_that_the_files_stay(db, mail):
    lic = _ending(db, 14)
    subject, text, html = growth.expiry_email(db, lic, 1, 14, "https://pay.example/x", 499, NOW)
    assert subject == "14 days left of your free time"
    assert "Hi Priya," in text
    assert "Your 6 free months end on 14 January 2027." in text
    assert "To keep SafeNest, it is ₹499 a year. That is about ₹42 a month." in text
    assert "Continue for ₹499:\nhttps://pay.example/x" in text
    assert "You can always take all of them out." in text
    assert 'href="https://pay.example/x"' in html and "Continue for ₹499" in html


def test_the_last_reminder_says_what_happens_next(db, mail):
    lic = _ending(db, 3)
    subject, text, _ = growth.expiry_email(db, lic, 2, 3, "https://pay.example/x", 499, NOW)
    assert subject == "3 days left of your free time"
    assert "Your free time ends on 3 January 2027. After that the app stops until you start again." in text
    assert "Your photos and files stay safe on your computer." in text
    assert growth.expiry_email(db, lic, 2, 1, "u", 499, NOW)[0] == "1 day left of your free time"
    assert growth.expiry_email(db, lic, 2, 0, "u", 499, NOW)[0] == "Your free time ends today"


def test_a_paid_year_is_not_called_free_time(db, mail):
    lic = _ending(db, 14)
    lic.issued_on = lic.expires_on - timedelta(days=365)     # it was extended once
    lic.created_at = datetime.combine(lic.issued_on - timedelta(days=183), datetime.min.time())
    subject, text, _ = growth.expiry_email(db, lic, 1, 14, "u", 499, NOW)
    assert subject == "14 days left of your SafeNest year"
    assert "Your year of SafeNest ends on 14 January 2027." in text and "free" not in text


def test_no_reminder_goes_out_without_a_way_to_pay(db, keys, mail):
    _ending(db, 10)
    assert growth.run_expiry(db, NOW, force=True) == 0       # the switch is off
    # Force the switch on behind save()'s back: still nothing, because the
    # button in the email would have nowhere to go.
    db.add(models.GrowthSettings(id=1, data='{"expiry": {"on": true}}'))
    db.commit()
    assert growth.run_expiry(db, NOW, force=True) == 0 and mail == []


def test_one_reminder_for_one_end_date_and_again_after_a_renewal(db, keys, mail):
    growth.save(db, {"payment": {"link": "https://pay.example/safenest"}, "expiry": {"on": True}})
    lic = _ending(db, 10)
    assert growth.run_expiry(db, NOW) == 1
    (m,) = mail
    assert (m.to, m.kind, m.subject) == ("priya@example.in", "expiry",
                                         "10 days left of your free time")
    assert "https://pay.example/safenest" in m.body
    growth._ran["expiry"] = 0.0
    assert growth.run_expiry(db, NOW + timedelta(days=1)) == 0
    growth._ran["expiry"] = 0.0
    assert growth.run_expiry(db, NOW + timedelta(days=7)) == 1       # three days left
    assert mail[1].subject == "3 days left of your free time"
    growth._ran["expiry"] = 0.0
    assert growth.run_expiry(db, NOW + timedelta(days=8)) == 0
    # They paid, and the owner extended it by a year: a new date, so next
    # year's reminders are due again.
    lic.issued_on = (NOW + timedelta(days=8)).date()
    lic.expires_on = lic.issued_on + timedelta(days=365)
    db.commit()
    year = datetime.combine(lic.expires_on - timedelta(days=14), datetime.min.time()).replace(hour=11)
    growth._ran["expiry"] = 0.0
    assert growth.run_expiry(db, year) == 1
    assert mail[2].subject == "14 days left of your SafeNest year"


def test_no_reminder_at_night(db, keys, mail):
    growth.save(db, {"payment": {"link": "https://pay.example/safenest"}, "expiry": {"on": True}})
    _ending(db, 10)
    assert growth.run_expiry(db, NOW.replace(hour=22)) == 0 and mail == []


# -------------------------------------------------------------- F3: videos
def test_a_video_is_served_in_pieces_and_only_from_its_folder(tmp_path, monkeypatch, site):
    monkeypatch.setattr(storefront, "_VIDEO", tmp_path)
    (tmp_path / "safenest-advert.mp4").write_bytes(bytes(range(256)) * 40)
    (tmp_path / "safenest-advert.vtt").write_text("WEBVTT\n", encoding="utf-8")
    (tmp_path / "safenest-advert.webp").write_bytes(b"RIFFxxxxWEBP")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")

    r = site.get("/storefront-video/safenest-advert.mp4")
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert len(r.content) == 10240 and "max-age=604800" in r.headers["cache-control"]
    # An iPhone asks for the first two bytes before it will play anything.
    r = site.get("/storefront-video/safenest-advert.mp4", headers={"Range": "bytes=0-1"})
    assert r.status_code == 206 and r.content == b"\x00\x01"
    assert r.headers["content-range"] == "bytes 0-1/10240"
    r = site.get("/storefront-video/safenest-advert.mp4", headers={"Range": "bytes=10000-"})
    assert r.status_code == 206 and len(r.content) == 240
    assert site.head("/storefront-video/safenest-advert.mp4").status_code == 200
    assert site.get("/storefront-video/safenest-advert.vtt").headers["content-type"].startswith("text/vtt")
    assert site.get("/storefront-video/safenest-advert.webp").headers["content-type"] == "image/webp"
    for bad in ("secret.txt", "missing.mp4", "..%2Fguide.html", "a.b.mp4", "x.MP4", ".mp4"):
        assert site.get(f"/storefront-video/{bad}").status_code == 404, bad


def test_the_real_video_files_are_there_and_small_enough():
    """The website is one home computer behind a tunnel, not a video service."""
    for key, name in growth.VIDEOS.items():
        for ext in ("mp4", "webp", "vtt"):
            assert (growth.VIDEO_DIR / f"{name}.{ext}").is_file(), f"{name}.{ext}"
        assert (growth.VIDEO_DIR / f"{name}.mp4").stat().st_size < 12 * 1024 * 1024, key
        head = (growth.VIDEO_DIR / f"{name}.mp4").read_bytes()[:64]
        assert head[4:8] == b"ftyp"
        assert (growth.VIDEO_DIR / f"{name}.vtt").read_text(encoding="utf-8").startswith("WEBVTT")


def test_a_press_of_play_is_counted_and_nothing_else_is(db, site):
    for body in ({"video": "advert"}, {"video": "advert"}, {"video": "how-to"},
                 {"video": "../../etc"}, {"video": 7}, {}):
        assert site.post("/api/public/video-play", json=body).json() == {"ok": True}
    assert growth.counted(db, "play:advert") == 2 and growth.counted(db, "play:how-to") == 1
    assert db.query(models.GrowthCount).count() == 2
    # Yesterday's presses are yesterday's.
    growth.bump(db, "play:advert", ist.now() - timedelta(days=40))
    assert growth.counted(db, "play:advert") == 3 and growth.counted(db, "play:advert", 30) == 2


def test_play_counting_has_a_ceiling_of_its_own(db, site):
    for _ in range(20):
        assert site.post("/api/public/video-play", json={"video": "advert"}).status_code == 200
    assert site.post("/api/public/video-play", json={"video": "advert"}).status_code == 429
    assert growth.counted(db, "play:advert") == 20


# ------------------------------------ F3, F10: the videos on the two pages
STORE = growth.VIDEO_DIR.parent
MARKED = ('<p>Always.</p>'
          '<!--if:video-home--><section id="watch">advert</section><!--/if:video-home-->'
          '<p>Link <!--else:confirm-->once approved.<!--/else:confirm-->'
          '<!--if:confirm: once you confirm.--></p>'
          '<!--else:video-home: <p>No video today.</p>-->'
          '<!--if:other-->left alone<!--/if:other-->')


def test_a_marked_part_of_a_page_is_kept_or_cut_by_its_switch():
    as_written = growth.page_parts(MARKED, {"video-home": True, "confirm": False})
    assert as_written == ('<p>Always.</p><section id="watch">advert</section>'
                          '<p>Link once approved.</p>'
                          '<!--if:other-->left alone<!--/if:other-->')
    the_other_way = growth.page_parts(MARKED, {"video-home": False, "confirm": True})
    assert the_other_way == ('<p>Always.</p><p>Link once you confirm.</p>'
                             '<p>No video today.</p>'
                             '<!--if:other-->left alone<!--/if:other-->')
    assert growth.page_parts(MARKED, {}) == MARKED          # nothing asked, nothing touched


@pytest.mark.parametrize("page", ["index.html", "guide.html"])
def test_every_mark_on_the_real_pages_is_one_the_server_knows(page):
    """A mark with a typo in it is never cut and never shown: it would stay in
    the page for good, as a comment or as a part no switch can take away."""
    html = (STORE / page).read_text(encoding="utf-8")
    names = set(re.findall(r"<!--/?(?:if|else):([a-z]+(?:-[a-z]+)*)", html))
    assert names and names <= {"video-home", "video-guide", "confirm"}
    for flags in ({"video-home": True, "video-guide": True, "confirm": False},
                  {"video-home": False, "video-guide": False, "confirm": True}):
        assert not re.search(r"<!--/?(?:if|else):", growth.page_parts(html, flags)), page


def test_the_home_page_shows_the_advert_until_it_is_switched_off(db, site):
    page = site.get("/get").text
    assert 'data-video="advert"' in page and "/storefront-video/safenest-advert.mp4" in page
    assert 'preload="none"' in page                         # nothing loads before Play
    assert "/storefront-video.js" in page and "<!--if:" not in page and "<!--else:" not in page

    growth.save(db, {"videos": {"home": False}})
    page = site.get("/get").text
    assert "safenest-advert" not in page and "/storefront-video.js" not in page
    assert 'id="keep"' in page and 'id="licence"' in page   # the rest of the page is whole


def test_the_guide_shows_the_how_to_video_until_it_is_switched_off(db, site):
    def lead(html):
        return re.search(r'<p class="lead">(.*?)</p>', html, re.S).group(1)

    page = site.get("/guide").text
    assert 'data-video="how-to"' in page and "/storefront-video/safenest-how-to.mp4" in page
    assert lead(page) == "You do this once. Watch the video, or follow the steps."
    assert page.count('<li class="st" id="step-') == 5 == growth.guide_steps()
    assert growth.guide_has_video(db) is True

    growth.save(db, {"videos": {"guide": False}})
    page = site.get("/guide").text
    assert "safenest-how-to" not in page and "<video" not in page and "<script" not in page
    assert lead(page) == "You do this once. Each step tells you what to press."
    assert page.count('<li class="st" id="step-') == 5 and 'class="quick"' in page
    # No email may promise a video the page no longer shows, though the file has it.
    assert growth.guide_has_video(db) is False and growth.guide_has_video() is True
    # The home page stops promising it too.
    assert "with a 2-minute video" not in site.get("/get").text


def test_the_pages_say_how_the_link_comes_and_follow_the_switch(db, keys, mail, site):
    home, guide = site.get("/get").text, site.get("/guide").text
    assert "comes by email once the request is approved. It is free" in home
    assert "We reply by email, usually within a day." in home
    assert "comes by email, usually within a day. The Android app link" in guide
    assert _ask(site).json()["confirm"] is False

    growth.save(db, {"no_waiting": {"on": True}})
    home, guide = site.get("/get").text, site.get("/guide").text
    assert "comes by email as soon as you confirm your address. It is free" in home
    assert "Then press the button in our email, and your download link follows." in home
    assert "once the request is approved. It is free" not in home
    assert ("Press the button in that email, and your download link comes by email too. "
            "The Android app link") in guide
    assert "usually within a day" not in guide
    # The form's answer and the words on the page come from one rule.
    assert _ask(site, email="second@example.in").json()["confirm"] is True
    # Both sentences for after the form are in the page; the answer picks one.
    assert 'id="req-ok"' in home and 'id="req-ok-confirm"' in home
    assert "<b>Confirm my email</b>" in home and "Confirm my email" in mail[-1].html


def test_a_fault_in_the_switches_never_takes_a_page_down(db, site, monkeypatch):
    def broken(db):
        raise RuntimeError("no settings today")
    monkeypatch.setattr(growth, "read", broken)
    for path, mark in (("/get", 'data-video="advert"'), ("/guide", 'data-video="how-to"')):
        r = site.get(path)
        assert r.status_code == 200 and mark in r.text      # the page as it is written


def test_the_play_button_is_a_file_of_its_own_because_the_pages_may_carry_no_script(site):
    r = site.get("/storefront-video.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert "/api/public/video-play" in r.text
    # The site's policy is script-src 'self': script written into a page, or an
    # onclick on a button, is blocked by the browser and simply does nothing.
    for page in ("index.html", "guide.html"):
        html = (STORE / page).read_text(encoding="utf-8")
        assert not re.search(r"<script(?![^>]*\bsrc=)(?![^>]*application/ld\+json)", html), page
        assert not re.search(r"\son[a-z]+=\"", html), page
        assert 'src="/storefront-video.js' in html, page


def _seconds(mp4: bytes) -> float:
    """The length an .mp4 says it has (its mvhd box)."""
    at = mp4.find(b"mvhd")
    if mp4[at + 4] == 1:
        scale, length = struct.unpack(">IQ", mp4[at + 24:at + 36])
    else:
        scale, length = struct.unpack(">II", mp4[at + 16:at + 24])
    return length / scale


@pytest.mark.parametrize("page, key", [("index.html", "advert"), ("index.html", "how-to"),
                                       ("guide.html", "how-to")])
def test_the_length_printed_beside_the_play_button_is_the_real_one(page, key):
    """Made again a little longer or shorter, a video must not keep its old
    "1:27" on the page."""
    html = (STORE / page).read_text(encoding="utf-8")
    box = html.split(f'data-video="{key}"')[1].split("<!--/if:")[0]
    shown = re.search(r'<span class="(?:vid-len" hidden|watch-len")>(\d+):(\d\d)</span>', box)
    real = int(_seconds((growth.VIDEO_DIR / f"{growth.VIDEOS[key]}.mp4").read_bytes()))
    assert int(shown.group(1)) * 60 + int(shown.group(2)) == real
    assert f"/storefront-video/{growth.VIDEOS[key]}.webp" in box    # its cover picture
    assert f"/storefront-video/{growth.VIDEOS[key]}.vtt" in box     # its subtitles


# ------------------------------------------------- F7: renewal by itself
@pytest.mark.parametrize("new, old, want", [
    ({"expires": "2028-01-01"}, {"expires": "2027-06-30"}, True),
    ({"expires": "2027-06-30"}, {"expires": "2027-06-30"}, False),
    ({"expires": "2027-01-01"}, {"expires": "2027-06-30"}, False),
    ({"perpetual": True}, {"expires": "2027-06-30"}, True),
    ({"expires": "2099-01-01"}, {"perpetual": True}, False),
    ({"perpetual": True}, {"perpetual": True}, False),
    ({"expires": "soon"}, {"expires": "2027-06-30"}, False),
    ({}, {"expires": "2027-06-30"}, False),
])
def test_what_counts_as_a_renewal(new, old, want):
    assert licensing.runs_later(new, old) is want


def _issued(db, keys, *, days=30, seats=5, kid="L-R1", bound=MID, back=0, **kw) -> tuple[License, str]:
    """A licence as approval leaves it. `back` issues it that many days ago."""
    real_today = ist.today
    if back:
        licensing.ist.today = lambda: real_today() - timedelta(days=back)
    try:
        token, _ = licensing.issue(keys[0], key_id=kid, name="Meera", email="m@example.com",
                                   days=days, issuer=BASE, seats=seats)
    finally:
        licensing.ist.today = real_today
    now = ist.now() - timedelta(days=back)
    lic = License(key_id=kid, name="Meera", email="m@example.com", role="user", seats=seats,
                  issued_on=now.date(), expires_on=now.date() + timedelta(days=days),
                  token=token, machine_id=bound, created_at=now, updated_at=now, **kw)
    db.add(lic)
    db.commit()
    return lic, token


def _extend(db, lic, **body) -> str:
    out = licences.extend(lic.id, None, body or {"days": 365}, SimpleNamespace(id=1), db)
    db.refresh(lic)
    return out["token"]


def test_extending_keeps_the_familys_sign_ins(db, keys, mail):
    """Until 31 December 2026 a renewal cut every family to one sign-in."""
    lic, old = _issued(db, keys, seats=5)
    new = _extend(db, lic, days=365)
    seen = licensing.parse(new, keys[1])
    assert licensing.seats_allowed(seen) == 5 and lic.seats == 5
    assert lic.expires_on == ist.today() + timedelta(days=365) and new != old
    # A licence the old code already cut down gets its number back.
    lic.token, _ = licensing.issue(keys[0], key_id=lic.key_id, name="Meera",
                                   email="m@example.com", days=30, issuer=BASE, seats=1)
    db.commit()
    assert licensing.seats_allowed(licensing.parse(_extend(db, lic, days=365), keys[1])) == 5
    # And the number can be changed while extending.
    assert licensing.seats_allowed(licensing.parse(_extend(db, lic, days=365, seats=8), keys[1])) == 8
    assert lic.seats == 8
    assert licensing.seats_allowed(
        licensing.parse(_extend(db, lic, days=365, unlimited_seats=True), keys[1])) == 0


def test_a_licence_from_before_sign_ins_existed_keeps_what_its_token_says(db, keys, mail):
    lic, _ = _issued(db, keys, seats=1)
    lic.seats = None
    db.commit()
    assert licences.seats_of(lic) == 1


def test_extending_to_a_licence_that_never_ends_no_longer_crashes(db, keys, mail):
    lic, _ = _issued(db, keys)
    new = _extend(db, lic, perpetual=True)
    assert licensing.parse(new, keys[1]).get("perpetual") is True and lic.expires_on is None
    audit = db.query(AuditLog).filter(AuditLog.action == "licence_extend").one()
    assert '"expires": "never"' in audit.meta


def test_a_copy_is_handed_its_renewal_and_nobody_else_is(db, keys, mail, site):
    lic, old = _issued(db, keys, days=30)
    ask = lambda **b: site.post("/api/licence/renew", json=b).json()      # noqa: E731
    assert ask(licence=old, machine_id=MID) == {"token": None}             # nothing newer yet
    new = _extend(db, lic, days=365)
    assert ask(licence=old, machine_id=MID) == {"token": new}
    assert ask(licence=new, machine_id=MID) == {"token": None}             # already has it
    # Every refusal is the same answer.
    assert ask(licence=old, machine_id="x" * 64) == {"token": None}        # another computer
    assert ask(licence=old) == {"token": None}
    assert ask(licence=old[:-6] + "AAAAAA", machine_id=MID) == {"token": None}
    assert ask(licence="", machine_id=MID) == {"token": None}
    assert ask(machine_id=MID) == {"token": None}
    stranger, _ = licensing.new_keypair()
    forged, _ = licensing.issue(stranger, key_id=lic.key_id, name="Meera", email="m@example.com",
                                days=30, issuer=BASE)
    assert ask(licence=forged, machine_id=MID) == {"token": None}
    for field in ("suspended_at", "revoked_at"):
        setattr(lic, field, ist.now())
        db.commit()
        assert ask(licence=old, machine_id=MID) == {"token": None}, field
        setattr(lic, field, None)
        db.commit()
    assert ask(licence=old, machine_id=MID) == {"token": new}


def test_a_copy_that_ran_out_still_collects_its_renewal(db, keys, mail, site):
    lic, old = _issued(db, keys, days=30, back=45)                         # ended 15 days ago
    assert licensing.evaluate(licensing.parse(old, keys[1]))["state"] == licensing.EXPIRED
    new = _extend(db, lic, days=365)
    assert site.post("/api/licence/renew", json={"licence": old, "machine_id": MID}).json() == {"token": new}


def test_a_licence_not_tied_to_a_computer_is_renewed_for_its_holder(db, keys, mail, site):
    lic, old = _issued(db, keys, bound=None)
    new = _extend(db, lic, days=365)
    assert site.post("/api/licence/renew", json={"licence": old, "machine_id": "any"}).json() == {"token": new}


def test_a_shorter_licence_is_never_handed_out_as_a_renewal(db, keys, mail, site):
    lic, old = _issued(db, keys, days=300)
    _extend(db, lic, days=30)                                              # the owner shortened it
    assert site.post("/api/licence/renew", json={"licence": old, "machine_id": MID}).json() == {"token": None}


@pytest.fixture
def copy(tmp_path, keys, site, monkeypatch):
    """A customer's copy: a licence file, and a supplier reached over `site`."""
    import requests
    calls = []

    def post(url, json=None, timeout=None):
        calls.append((url, json))
        return site.post(url[len(BASE):], json=json)

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.setattr(licensing, "machine_id", lambda: MID)
    return SimpleNamespace(path=tmp_path / "licence.key", calls=calls, pub=keys[1])


def test_the_copy_puts_the_renewal_in_by_itself(db, keys, mail, copy):
    lic, old = _issued(db, keys, days=30, back=45)
    licensing.install_token(copy.path, old)
    assert licensing.status(copy.path, copy.pub)["state"] == licensing.EXPIRED
    assert licensing.fetch_renewal(copy.path, copy.pub) is False           # nothing newer yet
    new = _extend(db, lic, days=365)
    assert licensing.fetch_renewal(copy.path, copy.pub) is True
    assert licensing.read_token(copy.path) == new
    state = licensing.status(copy.path, copy.pub)
    assert state["state"] == licensing.OK and state["days_left"] == 365
    assert licensing.seats_allowed(state) == 5
    # Only what the supplier already has is sent: the licence and this computer.
    url, body = copy.calls[-1]
    assert url == f"{BASE}/api/licence/renew" and set(body) == {"licence", "machine_id"}
    assert licensing.fetch_renewal(copy.path, copy.pub) is False           # nothing more to fetch


@pytest.mark.parametrize("answer", [
    "another licence", "a shorter one", "a forged one", "not a licence", "nothing", "an error",
    "no answer",
])
def test_a_wrong_answer_is_never_installed(db, keys, copy, monkeypatch, answer):
    import requests
    _, held = _issued(db, keys, days=30)
    licensing.install_token(copy.path, held)
    stranger, _ = licensing.new_keypair()
    token = {
        "another licence": licensing.issue(keys[0], key_id="L-OTHER", name="X", email="x@example.com",
                                           days=900, issuer=BASE)[0],
        "a shorter one": licensing.issue(keys[0], key_id="L-R1", name="Meera", email="m@example.com",
                                         days=5, issuer=BASE)[0],
        "a forged one": licensing.issue(stranger, key_id="L-R1", name="Meera", email="m@example.com",
                                        days=900, issuer=BASE)[0],
        "not a licence": "hello",
        "nothing": None,
    }.get(answer)

    def post(url, json=None, timeout=None):
        if answer == "no answer":
            raise requests.exceptions.ConnectionError("down")
        return SimpleNamespace(status_code=500 if answer == "an error" else 200,
                               json=lambda: {"token": token})

    monkeypatch.setattr(requests, "post", post)
    assert licensing.fetch_renewal(copy.path, copy.pub) is False
    assert licensing.read_token(copy.path) == held


def test_a_copy_with_no_valid_licence_asks_nobody(tmp_path, keys, copy):
    assert licensing.fetch_renewal(copy.path, copy.pub) is False           # no file at all
    copy.path.write_text("FINMATE-1.broken.token", encoding="utf-8")
    assert licensing.fetch_renewal(copy.path, copy.pub) is False
    assert copy.calls == []


def test_the_licence_check_collects_a_renewal_first():
    """main.py: the renewal is fetched before the state is read, so a copy that
    ran out starts again in the same pass."""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "main.py").read_text(encoding="utf-8")
    loop = src[src.index("def _check_licence():"):src.index("threading.Thread(target=_check_licence")]
    assert loop.index("licensing.fetch_renewal(") < loop.index("licensing.refresh(")


# ---------------------------------------------------------- F8: staying up
def _outage(db, start_min_ago, end_min_ago=None, what="outside") -> SiteOutage:
    o = SiteOutage(started_at=NOW - timedelta(minutes=start_min_ago),
                   ended_at=None if end_min_ago is None else NOW - timedelta(minutes=end_min_ago),
                   what=what, detail="No answer in 15 seconds.", checks=3)
    db.add(o)
    db.commit()
    return o


def test_which_failure_the_owner_is_told_about(db):
    short = _outage(db, 3)
    assert growth.due_site_alert([short], set(), NOW, 5) is None            # not long enough yet
    long = _outage(db, 6)
    assert growth.due_site_alert([short, long], set(), NOW, 5) is long
    assert growth.due_site_alert([short, long], {long.id}, NOW, 5) is None  # told already
    off = _outage(db, 400, 20, what="off")                                  # the PC was off all night
    assert growth.due_site_alert([off], set(), NOW, 5) is off
    old = _outage(db, 400, 90)
    blip = _outage(db, 30, 28)
    assert growth.due_site_alert([old, blip], set(), NOW, 5) is None


def test_one_email_for_one_long_failure(db, keys, mail):
    _outage(db, 12)
    assert growth.run_site_alert(db, NOW) == 0 and mail == []               # the switch is off
    growth.save(db, {"watch": {"alert": True}})
    assert growth.run_site_alert(db, NOW) == 1
    (m,) = mail
    assert (m.to, m.kind, m.subject) == ("OWNER", "site-down", "The website is not answering")
    assert "has not answered for 12 minutes" in m.body and "No answer in 15 seconds." in m.body
    growth._ran["site"] = 0.0
    assert growth.run_site_alert(db, NOW + timedelta(minutes=5)) == 0 and len(mail) == 1


def test_a_night_with_the_pc_off_is_reported_in_the_morning(db, keys, mail):
    growth.save(db, {"watch": {"alert": True}})
    _outage(db, 400, 2, what="off")
    assert growth.run_site_alert(db, NOW) == 1
    assert mail[0].subject == "The website was down for 398 minutes"
    assert "The server was not running." in mail[0].body


def test_failures_one_after_another_do_not_become_a_flood(db, keys, mail):
    growth.save(db, {"watch": {"alert": True}})
    _outage(db, 30, 20)
    assert growth.run_site_alert(db, NOW) == 1
    _outage(db, 10)
    assert growth.run_site_alert(db, NOW) == 0                              # within half an hour
    growth._ran["site"] = time.time() - growth.SITE_ALERT_GAP_SECONDS - 1
    assert growth.run_site_alert(db, NOW) == 1 and len(mail) == 2


def test_one_job_failing_does_not_stop_the_others(db, keys, mail, monkeypatch):
    ran = []
    monkeypatch.setattr(growth, "run_site_alert", lambda db: 1 / 0)
    monkeypatch.setattr(growth, "run_followups", lambda db: ran.append("followups"))
    monkeypatch.setattr(growth, "run_expiry", lambda db: ran.append("expiry"))
    growth.run_passes(db)
    assert ran == ["followups", "expiry"]


def test_the_scheduler_runs_the_jobs_on_the_publisher_only():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "app" / "scheduler.py").read_text(encoding="utf-8")
    block = src[src.index("from . import growth"):src.index("time.sleep(CHECK_SECONDS)")]
    assert "if settings.is_publisher:" in block and "growth.run_passes(db)" in block
    assert src.index("sitewatch.run(db)") < src.index("growth.run_passes(db)")


# ------------------------------------------------------ F9: the Growth page
def test_the_funnel_counts_each_step_inside_the_one_before(db, keys, mail):
    now = ist.now()
    for i in range(4):
        db.add(LicenceRequest(name=f"P{i}", email=f"p{i}@example.in", status="pending",
                              created_at=now - timedelta(days=1)))
    db.add(LicenceRequest(name="Old", email="old@example.in", status="pending",
                          created_at=now - timedelta(days=60)))
    db.commit()
    born = now - timedelta(days=2)
    _lic(db, kid="L-F1", created_at=born)                                   # got the link
    _lic(db, kid="L-F2", created_at=born, downloaded_at=now)                # downloaded
    _lic(db, kid="L-F3", created_at=born, checkins=2, link_sent_at=None)    # opened, hand-made
    _lic(db, kid="L-F4", created_at=born, link_sent_at=None)                # made, nothing sent
    _lic(db, kid="L-F5", created_at=now - timedelta(days=90), checkins=9)   # too long ago
    assert growth.funnel(db, now) == {"days": 30, "asked": 4, "link": 3, "downloaded": 2, "opened": 1}


def test_the_page_gets_every_item_with_its_numbers(db, keys, mail, site):
    head = _admin(db)
    assert site.get("/api/admin/growth").status_code in (401, 403)
    body = site.get("/api/admin/growth", headers=head).json()
    assert body["settings"] == growth.DEFAULTS and body["mail_ready"] is True
    assert set(body) == {"settings", "limits", "mail_ready", "funnel", "using_now", "no_waiting",
                         "followup", "videos", "guide", "payment", "expiry", "renewal", "watch"}
    assert body["using_now"] == 0 and body["expiry"] == {"sent_30": 0, "ending_30": 0}
    assert body["limits"]["no_waiting.days"] == [7, 3650]
    assert set(body["videos"]) == {"advert", "how-to"} and body["videos"]["advert"]["ready"] is True
    assert body["payment"] == {"ready": False, "page_ready": False, "to_check": 0}
    assert body["renewal"] == {"from_version": "3.51", "copies": 0, "ready": 0}
    assert body["guide"]["steps"] == growth.guide_steps() and body["guide"]["video_steps"] == 5
    assert body["watch"]["checks"] == 0


def test_using_it_now_and_ending_soon_count_live_licences_only(db, keys, mail):
    day = NOW.date()
    _lic(db, kid="L-U1", last_seen_at=NOW - timedelta(days=1), expires_on=day + timedelta(days=10))
    _lic(db, kid="L-U2", last_seen_at=NOW - timedelta(days=13), expires_on=day + timedelta(days=30))
    _lic(db, kid="L-U3", last_seen_at=NOW - timedelta(days=20), expires_on=day + timedelta(days=31))
    _lic(db, kid="L-U4", expires_on=day - timedelta(days=1))             # never opened, already over
    _lic(db, kid="L-U5", last_seen_at=NOW, expires_on=day, revoked_at=NOW)     # withdrawn
    _lic(db, kid="L-U6", last_seen_at=NOW, expires_on=None)              # never ends
    assert growth.using_now(db, NOW) == 3                   # U1, U2, U6
    assert growth.ending_soon(db, NOW) == 2                 # U1, U2


@pytest.mark.parametrize("which, words", [
    ("confirm", "Confirm my email"), ("followup1", "Your copy is ready"),
    ("followup2", "This is our last reminder."), ("expiry1", "14 days left"),
    ("expiry2", "3 days left"), ("site-down", "has not answered for 5 minutes")])
def test_the_owner_can_read_each_email_before_turning_it_on(db, keys, mail, site, which, words):
    head = _admin(db)
    r = site.get(f"/api/admin/growth/email/{which}", headers=head)
    assert r.status_code == 200
    body = r.json()
    assert body["which"] == which and body["subject"] and "<html" in body["html"].lower()
    assert words in body["subject"] + body["text"]
    assert "Priya" in body["text"] or which == "site-down"
    assert mail == []                                       # read, and sent to nobody
    assert db.query(License).count() == 0 and db.query(LicenceRequest).count() == 0


def test_an_email_that_does_not_exist_cannot_be_read(db, keys, mail, site, monkeypatch):
    head = _admin(db)
    assert site.get("/api/admin/growth/email/everything", headers=head).status_code == 404
    assert site.get("/api/admin/growth/email/confirm").status_code in (401, 403)
    monkeypatch.setattr(settings, "license_signing_key_hex", "")       # a customer's copy
    assert site.get("/api/admin/growth/email/confirm", headers=head).status_code == 409


def test_copies_that_can_renew_by_themselves_are_counted_by_version(db, keys, mail):
    _lic(db, kid="L-V1", last_version="3.50")
    _lic(db, kid="L-V2", last_version="3.51")
    _lic(db, kid="L-V3", last_version="3.60")
    _lic(db, kid="L-V4", last_version="3.9")                # 3.9 is older than 3.51
    _lic(db, kid="L-V5", last_version="4.0", revoked_at=NOW)
    _lic(db, kid="L-V6")                                    # never checked in
    assert growth.renewal_state(db) == {"from_version": "3.51", "copies": 4, "ready": 2}


def test_the_owner_changes_a_switch_and_it_is_written_down_who_did(db, keys, mail, site):
    head = _admin(db)
    r = site.put("/api/admin/growth", headers=head,
                 json={"settings": {"followup": {"on": True, "first_days": 3},
                                    "payment": {"upi_id": "safenest@okbank"}}})
    assert r.status_code == 200 and r.json()["settings"]["followup"]["on"] is True
    assert growth.read(db)["payment"]["upi_id"] == "safenest@okbank"
    row = db.query(AuditLog).filter(AuditLog.action == "growth_settings").one()
    assert '"followup.on": true' in row.meta and '"followup.first_days": 3' in row.meta
    assert '"payment.upi_id": "changed"' in row.meta and "okbank" not in row.meta

    r = site.put("/api/admin/growth", headers=head, json={"settings": {"expiry": {"on": True}}})
    assert r.status_code == 422 and "way to pay" in r.json()["detail"]
    assert site.put("/api/admin/growth", headers=head, json={}).status_code == 422
    assert site.put("/api/admin/growth", json={"settings": {}}).status_code in (401, 403)
    assert db.query(AuditLog).filter(AuditLog.action == "growth_settings").count() == 1


def test_a_customers_copy_has_no_growth_page(db, site, monkeypatch):
    monkeypatch.setattr(settings, "license_signing_key_hex", "")
    head = _admin(db)
    assert site.get("/api/admin/growth", headers=head).status_code == 409
    r = site.put("/api/admin/growth", headers=head, json={"settings": {"followup": {"on": True}}})
    assert r.status_code == 409 and growth.read(db)["followup"]["on"] is False


def test_nothing_here_needs_a_new_column_on_a_table_the_live_database_already_has():
    """The live database is MySQL, and a model column it does not have is a 500
    on the live site until somebody runs an ALTER. Growth keeps to its own
    three tables, which create_all makes."""
    from app.database import Base
    mine = {"growth_settings", "growth_events", "growth_counts"}
    assert mine <= set(Base.metadata.tables)
    for name in mine:
        cols = {c.name for c in Base.metadata.tables[name].columns}
        assert "id" in cols
    # The two tables Growth reads the most have exactly the columns they had.
    assert "alerted_at" not in {c.name for c in Base.metadata.tables["site_outages"].columns}
    assert not {c.name for c in Base.metadata.tables["licence_requests"].columns} & {
        "confirmed_at", "confirm_token", "confirm_sent_at"}
