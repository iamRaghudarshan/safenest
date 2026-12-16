"""Email codes as a second factor, and the password rule for every 2FA change.

No real email is ever sent: mailer.send and mailer.is_configured are replaced
in every test, and the "sent" codes are read back from the fake outbox.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

import json
import re
import time
import types

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import crypto, email_mfa, ist, mailer, totp
from app.models import User
from app.security import create_token, hash_password

PW = "correct horse battery staple"


def _client() -> TestClient:
    from app.routers import auth
    app = FastAPI()
    app.include_router(auth.router)
    return TestClient(app)


def _user(db, email="owner@example.com", **kw) -> User:
    now = ist.now()
    u = User(name="Owner", email=email, password_hash=hash_password(PW), role="user",
             status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now, **kw)
    db.add(u)
    db.commit()
    db.refresh(u)
    return u


def _bearer(u) -> dict:
    return {"Authorization": f"Bearer {create_token(u)}"}


class Outbox:
    def __init__(self):
        self.sent: list[dict] = []
        self.configured = True
        self.fail = False

    def last_code(self) -> str:
        return re.search(r"code is (\d{6})", self.sent[-1]["body"]).group(1)


class Clock:
    def __init__(self):
        self.now = time.time()

    def time(self):
        return self.now

    def advance(self, s):
        self.now += s


@pytest.fixture(autouse=True)
def outbox(monkeypatch):
    box = Outbox()

    def fake_send(db, to, subject, body, html=None):
        if box.fail:
            return False, "SMTPServerDisconnected: gone"
        box.sent.append({"to": to, "subject": subject, "body": body, "html": html})
        return True, "sent"

    monkeypatch.setattr(mailer, "send", fake_send)
    monkeypatch.setattr(mailer, "is_configured", lambda db: box.configured)
    email_mfa._reset_for_tests()
    from app.routers import auth
    auth._TOTP_STEPS.clear()
    yield box
    email_mfa._reset_for_tests()


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(email_mfa, "time", types.SimpleNamespace(time=c.time))
    return c


def _email_user(db, **kw):
    return _user(db, mfa_email_enabled=1, recovery_codes=json.dumps(
        [totp.hash_recovery("ABCDE-FGHJK")]), **kw)


def _challenge(c, u) -> dict:
    r = c.post("/api/auth/login", json={"email": u.email, "password": PW})
    assert r.status_code == 200, r.text
    return r.json()


def _fresh(db, u) -> User:
    db.expire_all()
    return db.query(User).get(u.id)


# ------------------------------------------------------------ turning it on --

def test_enabling_needs_the_password_then_the_emailed_code(db, outbox):
    c = _client()
    u = _user(db)
    h = _bearer(u)

    r = c.post("/api/auth/2fa/email/start", json={"password": "wrong"}, headers=h)
    assert r.status_code == 403            # 403, never 401: 401 signs the web tab out
    assert outbox.sent == []

    r = c.post("/api/auth/2fa/email/start", json={"password": PW}, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["sent"] and r.json()["expires_in"] == 600
    assert outbox.sent[-1]["to"] == u.email

    assert c.post("/api/auth/2fa/email/enable", json={"code": "000000"},
                  headers=h).status_code in (422,)
    r = c.post("/api/auth/2fa/email/enable",
               json={"code": outbox.last_code(), "adopt_token": True}, headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["email"] is True and len(body["recovery_codes"]) == 10 and body["token"]
    # Other sessions retired, the adopted one works.
    assert c.get("/api/auth/me", headers=h).status_code == 401
    st = c.get("/api/auth/2fa", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert st["email"] is True and st["totp"] is False and st["any"] is True
    assert st["recovery_left"] == 10


def test_email_codes_cannot_be_enabled_when_mail_is_not_configured(db, outbox):
    outbox.configured = False
    c = _client()
    u = _user(db)
    r = c.post("/api/auth/2fa/email/start", json={"password": PW}, headers=_bearer(u))
    assert r.status_code == 409 and "email" in r.json()["detail"].lower()
    assert outbox.sent == []
    assert c.get("/api/auth/2fa", headers=_bearer(u)).json()["email_available"] is False


def test_enable_without_a_pending_code_is_refused(db):
    c = _client()
    u = _user(db)
    r = c.post("/api/auth/2fa/email/enable", json={"code": "123456"}, headers=_bearer(u))
    assert r.status_code == 409
    assert not email_mfa.enabled(db, u)


def test_an_enable_code_cannot_finish_a_sign_in(db, outbox):
    """Codes are bound to their purpose."""
    c = _client()
    u = _email_user(db)
    c.post("/api/auth/2fa/email/disable", json={"password": PW}, headers=_bearer(u))
    u = _fresh(db, u)
    c.post("/api/auth/2fa/email/start", json={"password": PW}, headers=_bearer(u))
    enable_code = outbox.last_code()
    db.query(User).filter(User.id == u.id).update({User.mfa_email_enabled: 1})
    db.commit()
    ch = _challenge(c, u)["challenge"]
    r = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": enable_code,
                                            "method": "email"})
    assert r.status_code == 401


# ------------------------------------------------------------------ sign-in --

def test_sign_in_with_an_emailed_code_works_once(db, outbox):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)
    assert ch["two_factor"] is True
    assert ch["methods"] == ["email", "recovery"]
    assert ch["email_hint"] == "o•••@example.com"

    r = c.post("/api/auth/login/2fa/email", json={"challenge": ch["challenge"]})
    assert r.status_code == 200, r.text
    assert r.json()["resend_in"] == 60
    code = outbox.last_code()

    ok = c.post("/api/auth/login/2fa", json={"challenge": ch["challenge"], "code": code,
                                             "method": "email"})
    assert ok.status_code == 200 and ok.json()["token"]

    ch2 = _challenge(c, u)["challenge"]
    again = c.post("/api/auth/login/2fa", json={"challenge": ch2, "code": code,
                                                "method": "email"})
    assert again.status_code == 401 and "token" not in again.json()


def test_an_emailed_code_works_without_naming_the_method(db, outbox):
    """Older clients send only {challenge, code}."""
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    r = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": outbox.last_code()})
    assert r.status_code == 200


def test_both_methods_are_offered_when_both_are_on(db):
    c = _client()
    u = _email_user(db, two_factor_enabled=1, totp_secret_enc=crypto.encrypt(totp.new_secret()))
    assert _challenge(c, u)["methods"] == ["totp", "email", "recovery"]


def test_asking_for_a_code_does_not_spend_the_challenges_tries(db, outbox, clock):
    from app import security
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    for _ in range(3):
        assert c.post("/api/auth/login/2fa/email", json={"challenge": ch}).status_code == 200
        clock.advance(61)
    import jwt
    jti = jwt.decode(ch, options={"verify_signature": False})["jti"]
    from app import shared_state
    assert shared_state.get(security._2fa_key(jti))["tries"] == 0
    r = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": outbox.last_code(),
                                            "method": "email"})
    assert r.status_code == 200


def test_a_new_code_replaces_the_previous_one(db, outbox, clock):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    first = outbox.last_code()
    clock.advance(61)
    c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    second = outbox.last_code()
    if first != second:
        assert c.post("/api/auth/login/2fa", json={"challenge": ch, "code": first,
                                                   "method": "email"}).status_code == 401
    assert c.post("/api/auth/login/2fa", json={"challenge": ch, "code": second,
                                               "method": "email"}).status_code == 200


def test_sending_needs_a_live_challenge(db, outbox):
    c = _client()
    _email_user(db)
    assert c.post("/api/auth/login/2fa/email", json={"challenge": "nope"}).status_code == 401
    assert outbox.sent == []


def test_sending_to_an_account_without_email_codes_is_refused(db, outbox):
    c = _client()
    u = _user(db, two_factor_enabled=1, totp_secret_enc=crypto.encrypt(totp.new_secret()))
    ch = _challenge(c, u)["challenge"]
    assert c.post("/api/auth/login/2fa/email", json={"challenge": ch}).status_code == 409
    assert outbox.sent == []


# ------------------------------------------------------------ rate limiting --

def test_one_email_a_minute(db, outbox, clock):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    assert c.post("/api/auth/login/2fa/email", json={"challenge": ch}).status_code == 200
    r = c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    assert r.status_code == 429
    assert 1 <= int(r.headers["Retry-After"]) <= 60
    clock.advance(61)
    assert c.post("/api/auth/login/2fa/email", json={"challenge": ch}).status_code == 200
    assert len(outbox.sent) == 2


def test_five_emails_an_hour(db, outbox, clock):
    u = _email_user(db)
    for _ in range(email_mfa.HOURLY_MAX):
        email_mfa.send_code(db, u, email_mfa.LOGIN)
        clock.advance(61)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        email_mfa.send_code(db, u, email_mfa.LOGIN)
    assert e.value.status_code == 429
    assert int(e.value.headers["Retry-After"]) > 60
    clock.advance(3600)
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    assert len(outbox.sent) == email_mfa.HOURLY_MAX + 1


def test_the_limit_is_shared_between_enabling_and_signing_in(db, outbox):
    c = _client()
    u = _user(db)
    assert c.post("/api/auth/2fa/email/start", json={"password": PW},
                  headers=_bearer(u)).status_code == 200
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as e:
        email_mfa.send_code(db, u, email_mfa.LOGIN)
    assert e.value.status_code == 429


def test_a_failed_send_keeps_no_code_and_says_so(db, outbox):
    outbox.fail = True
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    r = c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    assert r.status_code == 424
    assert not email_mfa.pending(u.id, email_mfa.LOGIN)


# ------------------------------------------------------ expiry, use, attempts --

def test_a_code_expires_after_ten_minutes(db, outbox, clock):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    clock.advance(601)
    r = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": outbox.last_code(),
                                            "method": "email"})
    assert r.status_code == 401


def test_a_code_still_works_just_inside_ten_minutes(db, outbox, clock):
    u = _email_user(db)
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    clock.advance(599)
    assert email_mfa.verify(u.id, email_mfa.LOGIN, outbox.last_code())


def test_five_wrong_guesses_kill_the_code(db, outbox):
    u = _email_user(db)
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    code = outbox.last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(email_mfa.MAX_TRIES):
        assert not email_mfa.verify(u.id, email_mfa.LOGIN, wrong)
    assert not email_mfa.pending(u.id, email_mfa.LOGIN)
    assert not email_mfa.verify(u.id, email_mfa.LOGIN, code)


def test_four_wrong_guesses_then_the_right_one_works(db, outbox):
    u = _email_user(db)
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    code = outbox.last_code()
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(email_mfa.MAX_TRIES - 1):
        email_mfa.verify(u.id, email_mfa.LOGIN, wrong)
    assert email_mfa.verify(u.id, email_mfa.LOGIN, code)
    assert not email_mfa.verify(u.id, email_mfa.LOGIN, code)      # single use


def test_codes_are_stored_hashed(db, outbox):
    u = _email_user(db)
    email_mfa.send_code(db, u, email_mfa.LOGIN)
    code = outbox.last_code()
    from app import shared_state
    stored = shared_state.get(email_mfa._code_key(u.id, email_mfa.LOGIN))
    assert stored and code not in repr(stored)


def test_wrong_email_codes_count_towards_the_lockout(db, outbox, clock):
    from app.routers import auth
    c = _client()
    u = _email_user(db)
    for _ in range(auth.MAX_ATTEMPTS):
        ch = _challenge(c, u)["challenge"]
        c.post("/api/auth/login/2fa", json={"challenge": ch, "code": "000000",
                                            "method": "email"})
    fresh = _fresh(db, u)
    assert fresh.locked_until and fresh.locked_until > ist.now()


def test_a_locked_account_is_sent_no_code_and_cannot_use_one(db, outbox, clock):
    from app.security import create_2fa_challenge
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    c.post("/api/auth/login/2fa/email", json={"challenge": ch})
    code = outbox.last_code()
    sent = len(outbox.sent)

    from datetime import timedelta
    db.query(User).filter(User.id == u.id).update(
        {User.locked_until: ist.now() + timedelta(minutes=10)})
    db.commit()
    clock.advance(61)
    assert c.post("/api/auth/login/2fa/email", json={"challenge": ch}).status_code == 423
    assert len(outbox.sent) == sent
    r = c.post("/api/auth/login/2fa", json={"challenge": ch, "code": code, "method": "email"})
    assert r.status_code == 423 and "token" not in r.json()


# ----------------------------------------------- mail switched off later ---

def test_mail_switched_off_later_does_not_drop_the_second_factor(db, outbox):
    outbox.configured = False
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)
    assert "token" not in ch
    assert ch["methods"] == ["recovery"] and ch["email_unavailable"] is True
    assert c.post("/api/auth/login/2fa/email",
                  json={"challenge": ch["challenge"]}).status_code == 409
    assert outbox.sent == []
    # Recovery codes keep working.
    r = c.post("/api/auth/login/2fa", json={"challenge": ch["challenge"],
                                            "code": "abcde fghjk", "method": "recovery"})
    assert r.status_code == 200 and r.json()["token"]


def test_recovery_codes_work_for_an_email_only_account(db, outbox):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    assert c.post("/api/auth/login/2fa",
                  json={"challenge": ch, "code": "ABCDE-FGHJK"}).status_code == 200


def test_a_totp_secret_set_up_but_not_enabled_opens_nothing(db, outbox):
    """A stolen session can call /2fa/setup; that secret must not become a way
    past an account protected by email codes alone."""
    c = _client()
    u = _email_user(db)
    secret = c.post("/api/auth/2fa/setup", headers=_bearer(u)).json()["secret"]
    ch = _challenge(c, u)["challenge"]
    code = totp._code_at(secret, int(time.time() // totp.STEP))
    assert c.post("/api/auth/login/2fa",
                  json={"challenge": ch, "code": code}).status_code == 401


# --------------------------------------------- the password, for every change --

def _totp_ready(c, u):
    return c.post("/api/auth/2fa/setup", headers=_bearer(u)).json()["secret"]


def test_turning_the_app_on_needs_the_password(db):
    c = _client()
    u = _user(db)
    secret = _totp_ready(c, u)
    code = totp._code_at(secret, int(time.time() // totp.STEP))
    for body in ({"code": code}, {"code": code, "password": "wrong"}):
        r = c.post("/api/auth/2fa/enable", json=body, headers=_bearer(u))
        assert r.status_code == 403
    assert not _fresh(db, u).two_factor_enabled
    r = c.post("/api/auth/2fa/enable", json={"code": code, "password": PW},
               headers=_bearer(u))
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10


@pytest.mark.parametrize("path", ["/api/auth/2fa/disable", "/api/auth/2fa/email/disable",
                                  "/api/auth/2fa/recovery/new"])
def test_weakening_changes_need_the_password_and_answer_403(db, path):
    c = _client()
    u = _email_user(db, two_factor_enabled=1, totp_secret_enc=crypto.encrypt(totp.new_secret()))
    before = _fresh(db, u).recovery_codes
    for body in ({}, {"password": "wrong"}):
        r = c.post(path, json=body, headers=_bearer(u))
        assert r.status_code == 403, (path, r.text)
    fresh = _fresh(db, u)
    assert fresh.two_factor_enabled and email_mfa.enabled(db, fresh)
    assert fresh.recovery_codes == before


def test_turning_email_off_keeps_the_app_and_the_recovery_codes(db):
    c = _client()
    u = _email_user(db, two_factor_enabled=1, totp_secret_enc=crypto.encrypt(totp.new_secret()))
    r = c.post("/api/auth/2fa/email/disable", json={"password": PW, "adopt_token": True},
               headers=_bearer(u))
    assert r.status_code == 200 and r.json()["token"]
    fresh = _fresh(db, u)
    assert not email_mfa.enabled(db, fresh) and fresh.two_factor_enabled
    assert json.loads(fresh.recovery_codes)


def test_turning_the_app_off_keeps_email_and_the_recovery_codes(db):
    c = _client()
    u = _email_user(db, two_factor_enabled=1, totp_secret_enc=crypto.encrypt(totp.new_secret()))
    r = c.post("/api/auth/2fa/disable", json={"password": PW}, headers=_bearer(u))
    assert r.status_code == 200
    fresh = _fresh(db, u)
    assert email_mfa.enabled(db, fresh) and not fresh.two_factor_enabled
    assert json.loads(fresh.recovery_codes)
    assert _challenge(c, fresh)["methods"] == ["email", "recovery"]


def test_turning_off_the_last_method_signs_in_with_the_password_alone(db):
    c = _client()
    u = _email_user(db)
    r = c.post("/api/auth/2fa/email/disable", json={"password": PW}, headers=_bearer(u))
    assert r.status_code == 200
    fresh = _fresh(db, u)
    assert fresh.recovery_codes is None and fresh.two_factor_at is None
    assert _challenge(c, fresh)["token"]


def test_new_recovery_codes_for_an_email_only_account(db):
    c = _client()
    u = _email_user(db)
    r = c.post("/api/auth/2fa/recovery/new", json={"password": PW, "adopt_token": True},
               headers=_bearer(u))
    assert r.status_code == 200 and len(r.json()["recovery_codes"]) == 10 and r.json()["token"]


def test_unknown_method_is_rejected(db):
    c = _client()
    u = _email_user(db)
    ch = _challenge(c, u)["challenge"]
    assert c.post("/api/auth/login/2fa", json={"challenge": ch, "code": "123456",
                                               "method": "sms"}).status_code == 422


# ------------------------------------------------------------------ the email --

def test_the_email_is_short_branded_and_has_no_links(db):
    subject, text, html = email_mfa.compose(db, "123456", email_mfa.LOGIN)
    from app.routers.branding import app_name
    name = app_name(db)
    assert name in subject and "123456" not in subject
    for part in (text, html):
        assert "123456" in part
        assert "10 minutes" in part
        assert "change your password" in part
        assert "http" not in part.lower().replace("http-equiv", "")
        assert "<a " not in part.lower()
    assert len(text) < 400


def test_ensure_security_columns_knows_the_new_column(db):
    from app import accounts
    from app.database import engine
    assert accounts.ensure_security_columns(engine) == []      # already there
