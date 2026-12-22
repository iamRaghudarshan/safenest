"""Signed-in devices: the list in Profile > Connect devices, and Remove.

Pins what the screen promises: every sign-in is listed under a name a person
recognises, Remove signs that one device out at once and leaves the rest
alone, "Sign out all other devices" keeps the one asking, a renewed token is
still the same device, and tokens from before the list existed are neither
signed out nor beyond reach.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_signins.py -q
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import ist, mailer, models, signins
from app.database import engine
from app.models import User, UserSession
from app.routers import auth
from app.routers import signins as signins_router
from app.security import create_token, decode_token, hash_password

CHROME_WIN = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
SAFARI_MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
              "(KHTML, like Gecko) Version/18.1 Safari/605.1.15")
PIXEL_APP = "SafeNest/2.0.15 (Android 14; Pixel 7)"
IPHONE_APP = "SafeNest/2.0.15 (iOS 18.1; iPhone 13)"
WEBVIEW = ("Mozilla/5.0 (Linux; Android 14; Pixel 7 Build/UQ1A; wv) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Version/4.0 Chrome/131.0.0.0 Mobile Safari/537.36")
PASSWORD = "pw-pw-pw-pw-pw"


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(signins_router.router)
    return TestClient(app)


def _user(db, email="owner@example.com") -> User:
    now = ist.now()
    u = User(name="Asha Rao", email=email, password_hash=hash_password(PASSWORD),
             role="user", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _h(token: str, agent: str = CHROME_WIN) -> dict:
    return {"Authorization": f"Bearer {token}", "User-Agent": agent}


def _login(c: TestClient, agent: str = CHROME_WIN, email="owner@example.com") -> str:
    r = c.post("/api/auth/login", json={"email": email, "password": PASSWORD},
               headers={"User-Agent": agent})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _pair(c: TestClient, computer_token: str, agent: str = PIXEL_APP) -> str:
    made = c.post("/api/auth/pair", headers=_h(computer_token)).json()
    r = c.post("/api/auth/pair/redeem", json={"code": made["code"], "device": "Android phone"},
               headers={"User-Agent": agent})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _devices(c: TestClient, token: str, agent: str = CHROME_WIN) -> dict:
    r = c.get("/api/signins", headers=_h(token, agent))
    assert r.status_code == 200, r.text
    return r.json()


# ----------------------------------------------------------------- listing --

def test_every_sign_in_is_listed_by_a_name_people_recognise(db):
    _user(db)
    c = _client()
    computer = _login(c)
    _pair(c, computer)

    out = _devices(c, computer)
    assert out["others"] == 1
    me, phone = out["devices"]
    assert me["current"] and me["name"] == "Chrome on Windows" and me["kind"] == "computer"
    assert me["how"] == "Signed in with password" and me["seen"] == "Active now"
    assert phone["name"] == "Pixel 7" and phone["kind"] == "phone" and not phone["current"]
    assert phone["system"] == "Android 14" and phone["app"] == "2.0.15"
    assert phone["how"] == "Connected by QR code"
    assert phone["since"] == f"{ist.now().day} {ist.now().strftime('%b %Y')}"


def test_the_token_names_its_device(db):
    _user(db)
    c = _client()
    token = _login(c)
    sid = decode_token(token)["sid"]
    row = db.query(UserSession).filter(UserSession.sid == sid).one()
    assert row.via == "password" and row.user_agent == CHROME_WIN and row.ip


def test_a_renewed_token_is_still_the_same_device(db):
    _user(db)
    c = _client()
    token = _login(c)
    fresh = c.post("/api/auth/refresh", headers=_h(token)).json()["token"]
    assert decode_token(fresh)["sid"] == decode_token(token)["sid"]
    assert len(_devices(c, fresh)["devices"]) == 1


def test_another_accounts_devices_are_not_listed(db):
    _user(db)
    _user(db, "other@example.com")
    c = _client()
    mine = _login(c)
    _login(c, SAFARI_MAC, email="other@example.com")
    names = [d["name"] for d in _devices(c, mine)["devices"]]
    assert names == ["Chrome on Windows"]


# ------------------------------------------------------------------ remove --

def test_remove_signs_that_device_out_and_only_that_one(db):
    _user(db)
    c = _client()
    computer = _login(c)
    phone = _pair(c, computer)
    laptop = _login(c, SAFARI_MAC)

    listed = _devices(c, computer)["devices"]
    pixel = next(d for d in listed if d["name"] == "Pixel 7")
    r = c.delete(f"/api/signins/{pixel['id']}", headers=_h(computer))
    assert r.status_code == 200 and r.json()["name"] == "Pixel 7"

    refused = c.get("/api/auth/me", headers=_h(phone, PIXEL_APP))
    assert refused.status_code == 401
    assert refused.json()["detail"] == signins.REMOVED
    # Renewing is no way back in.
    assert c.post("/api/auth/refresh", headers=_h(phone, PIXEL_APP)).status_code == 401

    assert c.get("/api/auth/me", headers=_h(computer)).status_code == 200
    assert c.get("/api/auth/me", headers=_h(laptop, SAFARI_MAC)).status_code == 200
    assert [d["name"] for d in _devices(c, computer)["devices"]] == \
        ["Chrome on Windows", "Safari on Mac"]


def test_the_device_in_use_is_signed_out_with_sign_out_not_remove(db):
    _user(db)
    c = _client()
    token = _login(c)
    me = _devices(c, token)["devices"][0]
    r = c.delete(f"/api/signins/{me['id']}", headers=_h(token))
    assert r.status_code == 400
    assert c.get("/api/auth/me", headers=_h(token)).status_code == 200


def test_nobody_can_remove_another_accounts_device(db):
    _user(db)
    _user(db, "other@example.com")
    c = _client()
    mine = _login(c)
    theirs = _login(c, SAFARI_MAC, email="other@example.com")
    their_id = _devices(c, theirs, SAFARI_MAC)["devices"][0]["id"]
    assert c.delete(f"/api/signins/{their_id}", headers=_h(mine)).status_code == 404
    assert c.get("/api/auth/me", headers=_h(theirs, SAFARI_MAC)).status_code == 200


def test_sign_out_all_other_devices_keeps_the_one_asking(db):
    _user(db)
    c = _client()
    computer = _login(c)
    phone = _pair(c, computer)
    laptop = _login(c, SAFARI_MAC)

    r = c.post("/api/signins/sign-out-others", headers=_h(computer))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signed_out"] == 2
    fresh = body["token"]
    assert decode_token(fresh)["sid"] == decode_token(computer)["sid"]

    for token, agent in ((phone, PIXEL_APP), (laptop, SAFARI_MAC)):
        gone = c.get("/api/auth/me", headers=_h(token, agent))
        assert gone.status_code == 401 and gone.json()["detail"] == signins.REMOVED
    # The old token of the device asking is retired too; the new one carries on.
    assert c.get("/api/auth/me", headers=_h(computer)).status_code == 401
    assert c.get("/api/auth/me", headers=_h(fresh)).status_code == 200
    out = _devices(c, fresh)
    assert out["others"] == 0 and [d["name"] for d in out["devices"]] == ["Chrome on Windows"]


def test_signing_out_ends_the_session_and_leaves_the_list(db):
    _user(db)
    c = _client()
    computer = _login(c)
    phone = _pair(c, computer)
    assert c.post("/api/auth/logout", headers=_h(phone, PIXEL_APP)).status_code == 200
    assert c.get("/api/auth/me", headers=_h(phone, PIXEL_APP)).status_code == 401
    assert [d["name"] for d in _devices(c, computer)["devices"]] == ["Chrome on Windows"]


def test_a_password_change_leaves_only_this_device_listed(db):
    _user(db)
    c = _client()
    computer = _login(c)
    _pair(c, computer)
    r = c.post("/api/auth/change-password", headers=_h(computer),
               json={"current_password": PASSWORD, "new_password": "a-new-pass-phrase"})
    assert r.status_code == 200, r.text
    fresh = r.json()["token"]
    assert [d["name"] for d in _devices(c, fresh)["devices"]] == ["Chrome on Windows"]


# ------------------------------------------------------------ the web view --

def test_the_phones_web_view_is_part_of_the_phone(db):
    _user(db)
    c = _client()
    computer = _login(c)
    phone = _pair(c, computer)
    code = c.post("/api/auth/handoff", headers=_h(phone, PIXEL_APP)).json()["code"]
    view = c.post("/api/auth/handoff/redeem", json={"code": code},
                  headers={"User-Agent": WEBVIEW}).json()["token"]
    assert decode_token(view)["sid"] == decode_token(phone)["sid"]
    assert c.get("/api/auth/me", headers=_h(view, WEBVIEW)).status_code == 200

    listed = _devices(c, computer)["devices"]
    assert [d["name"] for d in listed] == ["Chrome on Windows", "Pixel 7"]

    pixel = listed[1]
    c.delete(f"/api/signins/{pixel['id']}", headers=_h(computer))
    assert c.get("/api/auth/me", headers=_h(view, WEBVIEW)).status_code == 401


def test_a_handoff_code_dies_with_its_removed_device(db):
    _user(db)
    c = _client()
    computer = _login(c)
    phone = _pair(c, computer)
    code = c.post("/api/auth/handoff", headers=_h(phone, PIXEL_APP)).json()["code"]
    pixel = _devices(c, computer)["devices"][1]
    c.delete(f"/api/signins/{pixel['id']}", headers=_h(computer))
    r = c.post("/api/auth/handoff/redeem", json={"code": code}, headers={"User-Agent": WEBVIEW})
    assert r.status_code == 401


# ------------------------------------------------- tokens from before sids --

def test_a_token_from_before_the_list_still_works_and_can_be_removed(db):
    u = _user(db)
    c = _client()
    old = create_token(u)                      # no sid: minted before this existed
    assert "sid" not in decode_token(old)
    assert c.get("/api/auth/me", headers=_h(old, "Dart/3.5 (dart:io)")).status_code == 200

    computer = _login(c)
    listed = _devices(c, computer)["devices"]
    earlier = next(d for d in listed if not d["current"])
    assert earlier["how"] == "Signed in earlier" and earlier["kind"] == "phone"

    # Renewing moves it onto a token that names the same row.
    renewed = c.post("/api/auth/refresh", headers=_h(old, "Dart/3.5 (dart:io)")).json()["token"]
    assert decode_token(renewed)["sid"] == signins.legacy_sid(decode_token(old))
    assert len(_devices(c, computer)["devices"]) == 2

    c.delete(f"/api/signins/{earlier['id']}", headers=_h(computer))
    for token in (old, renewed):
        r = c.get("/api/auth/me", headers=_h(token, "Dart/3.5 (dart:io)"))
        assert r.status_code == 401 and r.json()["detail"] == signins.REMOVED


def test_a_sid_from_another_account_opens_nothing(db):
    a = _user(db)
    b = _user(db, "other@example.com")
    c = _client()
    token_a = _login(c)
    sid = decode_token(token_a)["sid"]
    forged = create_token(b, sid=sid)
    assert c.get("/api/auth/me", headers=_h(forged)).status_code == 401
    assert a.id != b.id


def test_without_the_table_signing_in_still_works(db):
    """A database the migration has not reached must not lock everybody out."""
    _user(db)
    c = _client()
    models.UserSession.__table__.drop(engine)
    try:
        token = _login(c)
        assert "sid" not in decode_token(token)
        assert c.get("/api/auth/me", headers=_h(token)).status_code == 200
    finally:
        models.UserSession.__table__.create(engine)


def test_old_ended_rows_are_tidied_away(db):
    u = _user(db)
    long_ago = ist.now() - timedelta(days=signins.KEEP_DAYS + 1)
    db.add(UserSession(sid="old-one", user_id=u.id, via="password", token_ver=0,
                       created_at=long_ago, last_seen_at=long_ago))
    db.commit()
    c = _client()
    _devices(c, _login(c))
    assert db.query(UserSession).filter(UserSession.sid == "old-one").count() == 0


# ------------------------------------------------------------------ emails --

@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "is_configured", lambda db: True)
    monkeypatch.setattr(mailer, "enqueue",
                        lambda db, to, subject, body, kind="broadcast", **kw:
                        sent.append({"to": to, "subject": subject, "body": body, "kind": kind}))
    return sent


def test_a_new_device_is_emailed_to_the_owner(db, outbox):
    _user(db)
    c = _client()
    computer = _login(c)
    _pair(c, computer)
    assert [m["subject"] for m in outbox] == [
        "A new browser signed in to your SafeNest",
        "A new phone signed in to your SafeNest",
    ]
    mail = outbox[1]
    assert mail["to"] == "owner@example.com" and mail["kind"] == "security"
    assert mail["body"].startswith("Hello Asha,")
    assert "Pixel 7 (Android 14)" in mail["body"] and "Connected by QR code" in mail["body"]
    assert "Remove next to this phone" in mail["body"]


def test_the_same_browser_signing_in_again_is_not_news(db, outbox):
    _user(db)
    c = _client()
    first = _login(c)
    c.post("/api/auth/logout", headers=_h(first))
    _login(c)
    assert len(outbox) == 1


def test_no_email_when_the_owner_turned_it_off(db, outbox):
    _user(db)
    c = _client()
    computer = _login(c)
    outbox.clear()
    r = c.put("/api/signins/alerts", json={"on": False}, headers=_h(computer))
    assert r.json() == {"alerts": False}
    assert _devices(c, computer)["alerts"] is False
    _pair(c, computer)
    assert outbox == []


def test_alert_text_reads_as_the_design(db):
    subject, body = signins.alert_text(
        "SafeNest", "Asha", {"kind": "phone", "name": "Pixel 7", "system": "Android 14"},
        "Connected by QR code", "22 Dec 2026, 9:41 pm", "Over the internet", "203.0.113.24")
    assert subject == "A new phone signed in to your SafeNest"
    assert "  Pixel 7 (Android 14)\n  Connected by QR code\n  22 Dec 2026, 9:41 pm\n" \
           "  Over the internet, from 203.0.113.24\n" in body
    assert "If this was you, there is nothing to do." in body


# ------------------------------------------------------------- describing --

@pytest.mark.parametrize("agent, device, name, kind", [
    (CHROME_WIN, None, "Chrome on Windows", "computer"),
    (SAFARI_MAC, None, "Safari on Mac", "computer"),
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
     "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", None, "Safari on iPhone", "phone"),
    (CHROME_WIN + " Edg/131.0.0.0", None, "Edge on Windows", "computer"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 14.1; rv:133.0) Gecko/20100101 Firefox/133.0",
     None, "Firefox on Mac", "computer"),
    ("Mozilla/5.0 (Linux; Android 14; SM-S911B) AppleWebKit/537.36 (KHTML, like Gecko) "
     "SamsungBrowser/26.0 Chrome/122.0.0.0 Mobile Safari/537.36", None,
     "Samsung Internet on Android", "phone"),
    (PIXEL_APP, None, "Pixel 7", "phone"),
    (IPHONE_APP, "iPhone", "iPhone 13", "phone"),
    ("SafeNest/2.0.15 (iPadOS 18.1; iPad Air 13-inch)", None, "iPad Air 13-inch", "tablet"),
    ("Dart/3.5 (dart:io)", "Android phone", "Android phone", "phone"),
    ("Dart/3.5 (dart:io)", None, "SafeNest app", "phone"),
    ("", None, "Unknown device", "computer"),
    ("curl/8.4.0", None, "Unknown device", "computer"),
])
def test_devices_are_named_the_way_people_name_them(agent, device, name, kind):
    got = signins.describe(agent, device)
    assert (got["name"], got["kind"]) == (name, kind)


def test_a_device_cannot_put_control_characters_in_its_name():
    got = signins.describe("SafeNest/2.0.15 (Android 14; Pixel\x00 7\n<b>)", None)
    assert got["name"] == "Pixel 7 <b>"


@pytest.mark.parametrize("ip, where", [
    ("127.0.0.1", "On this computer"), ("::1", "On this computer"),
    ("192.168.1.20", "Home Wi-Fi"), ("10.0.0.5", "Home Wi-Fi"),
    ("203.0.113.24", "Over the internet"), ("", "Over the internet"),
    ("testclient", "Over the internet"),
])
def test_network(ip, where):
    assert signins.network(ip) == where


def test_last_used_reads_like_a_person_wrote_it():
    now = ist.now().replace(hour=12)
    assert signins.seen_text(now - timedelta(minutes=3), now) == ("Active now", True)
    assert signins.seen_text(now - timedelta(minutes=25), now)[0] == "Last used 25 minutes ago"
    assert signins.seen_text(now - timedelta(hours=1, minutes=5), now)[0] == "Last used an hour ago"
    assert signins.seen_text(now - timedelta(hours=5), now)[0] == "Last used 5 hours ago"
    assert signins.seen_text(now - timedelta(days=1, hours=2), now)[0] == "Last used yesterday"
    assert signins.seen_text(now - timedelta(days=3), now)[0] == "Last used 3 days ago"
