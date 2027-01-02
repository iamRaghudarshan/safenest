"""Fifth security round (re-audit of 1-2 January 2027) — one test per fix.

  1. One crafted HTML/XML file no longer freezes the server (the tag
     stripping is linear), and a file is stamped before it is read.
  2. Mail checks the server's certificate, and refuses to send a password
     without encryption.
  3. A line break in a subject can no longer stop the whole mail queue.
  4. A card keeps its last four digits and nothing more.
  5. Searches are bounded; the second OCR pass works on a shrunk picture.
  6. Per-visitor limits count an IPv6 /64 as one visitor.
  7. A free address cannot pass for a bank, a brand or a sign-in page, and
     the owner is told of every new one.
  8. A given-up name is kept for its licence for 180 days; a licence past its
     date cannot take one, and gives its own up 60 days after it ran out;
     name checks are remembered and have a site-wide ceiling.
  9. The request form: one open request per inbox, three confirm emails at
     most, and a daily ceiling on the emails it can cause.
 10. A download link starts six downloads at most.
 11. A family member cannot put their own licence into a lapsed copy.
 12. Key ids are longer, and a bare key id cannot speak for an updated copy.
 13. Signing the other devices out needs the password or a fresh sign-in.
 14. Smaller points: greeting names, Cloudflare's words, the retired Mac
     installer, security.txt, and the records problem through the tunnel.

The desktop copy (part 3):
 15. The tunnel token stays off the command line; the tunnel hands visits to
     127.0.0.1, never to "localhost".
 16. An update comes only from the supplier's own site, is newer than the
     running copy, and stops at the signed size.
 17. The swap helper waits for this program by its number and names every
     Windows tool in full; a Mac update reaches the swap at all.
 18. Other devices on the network are kept out when the owner says so, and a
     Mac answers phones only on the network it was set up on.
 19. The app starts on its web address's port, or keeps the address off.
 20. The licence key is built into the program; turning the clock back does
     not bring a licence back; a copy kept from its supplier stops after 60 days.

For the phone app (part 4):
 21. Every sign-in answer names this computer, so a phone can tell whose
     offline copy it holds before it shows any of it.

Run from backend/:  venv/Scripts/python.exe -m pytest tests/test_security_round5.py -q
"""
from __future__ import annotations

import smtplib
import ssl
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import docsearch, indexer, ist, mailer, officedoc, ratelimit
from app.models import Document, MailLog, MailSettings, User
from app.security import hash_password


# ------------------------------------------------------------ 1. the freeze ---

def test_two_megabytes_of_angle_brackets_take_no_time():
    """The old expressions took about 74 minutes on this (measured)."""
    for bad in ("<" * 2_000_000, "<script " * 250_000, "<style" * 330_000,
                "<a" * 1_000_000):
        start = time.perf_counter()
        officedoc.strip_markup(bad)
        assert time.perf_counter() - start < 3.0


def test_markup_is_stripped_as_before():
    s = officedoc.strip_markup
    assert s("<p>Hello <b>there</b></p>").split() == ["Hello", "there"]
    assert s("a<SCRIPT type='x'>var x = 1;</Script>b").split() == ["a", "b"]
    assert s("a<style>p{}</STYLE >b").split() == ["a", "b"]
    assert "kept" in s("<scripts>kept</scripts>")          # not a script tag
    assert s("x < y and no close") == "x < y and no close"
    assert s("a<script>never closed").split() == ["a"]
    # A letter that changes length when lowered must not shift what is cut.
    assert s("İİİ<b>word</b>").split() == ["İİİ", "word"]


def _owner(db):
    now = ist.now()
    u = User(name="Owner", email="o@example.com", password_hash=hash_password("x" * 12),
             role="admin", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def test_a_document_is_stamped_before_it_is_read(db, monkeypatch):
    """A reader that crashes or stalls costs one attempt, not one per restart."""
    u = _owner(db)
    now = ist.now()
    d = Document(user_id=u.id, title="page", ext="html", filename="page.html",
                 orig_name="page.html", mime="text/html", size_bytes=1, ocr_text=None,
                 ocr_at=None, is_favorite=0, is_trashed=0, created_at=now, updated_at=now)
    db.add(d)
    db.commit()
    seen = []

    def reader(_path, _ext):
        seen.append((d.ocr_at is not None, not db.dirty))
        return "words"

    monkeypatch.setattr(indexer.officedoc, "text_for_search", reader)
    indexer.index_ocr_doc(db, d)
    assert seen == [(True, True)] and d.ocr_text == "words"


# ---------------------------------------------------------------- 2. mail TLS ---

class _FakeSMTP:
    made: list = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.context, self.tls = host, context, None
        _FakeSMTP.made.append(self)

    def starttls(self, context=None):
        self.tls = context

    def login(self, *_a):
        pass

    def send_message(self, msg):
        self.sent = msg

    def quit(self):
        pass

    def close(self):
        pass


def _mail(db, **kw):
    m = MailSettings(id=1, enabled=1, host=kw.get("host", "smtp.gmail.com"),
                     port=kw.get("port", 587), security=kw.get("security", "tls"),
                     username=kw.get("username", "me@gmail.com"), password_enc=None,
                     from_addr="me@gmail.com", from_name=kw.get("from_name", "SafeNest"))
    db.add(m)
    db.commit()
    return m


@pytest.fixture
def fake_smtp(monkeypatch):
    _FakeSMTP.made = []
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTP)
    return _FakeSMTP


def _verifies(ctx) -> bool:
    return (isinstance(ctx, ssl.SSLContext) and ctx.verify_mode == ssl.CERT_REQUIRED
            and ctx.check_hostname)


def test_starttls_and_ssl_check_the_certificate(db, fake_smtp):
    m = _mail(db, security="tls")
    mailer._connect(m)
    assert _verifies(fake_smtp.made[-1].tls)
    m.security, m.port = "ssl", 465
    mailer._connect(m)
    assert _verifies(fake_smtp.made[-1].context)


def test_no_password_without_encryption_except_to_this_computer(db, fake_smtp):
    m = _mail(db, security="none", port=25)
    with pytest.raises(smtplib.SMTPException):
        mailer._connect(m)
    m.host = "127.0.0.1"
    mailer._connect(m)              # a relay on this computer may be plain


# ------------------------------------------------------------ 3. the mail queue ---

def test_a_line_break_in_a_subject_cannot_stop_the_queue(db, fake_smtp):
    _mail(db, from_name="Safe\nNest")
    ok, why = mailer.send(db, "a@example.com", "Bill for Visa\r\nBcc: x@evil.test", "body")
    assert ok, why
    sent = fake_smtp.made[-1].sent
    assert "\n" not in sent["Subject"] and sent["Bcc"] is None
    assert sent["From"].startswith("Safe Nest")
    # And a row queued with one is stored as one line.
    rid = mailer.enqueue(db, "a@example.com", "Reminder:\nrent", "body")
    assert db.get(MailLog, rid).subject == "Reminder: rent"


def test_send_never_raises(db, monkeypatch):
    _mail(db)
    monkeypatch.setattr(mailer, "_connect", lambda _m: (_ for _ in ()).throw(OSError("down")))
    ok, why = mailer.send(db, "a@example.com", "s", "b")
    assert not ok and "down" in why


# ---------------------------------------------------------------- 4. the card ---

def test_a_card_keeps_only_its_last_four_digits():
    from app.routers.cards import _clean
    assert _clean({"last4": "4111 1111 1111 1234"})["last4"] == "1234"
    assert _clean({"last4": "1234"})["last4"] == "1234"
    assert _clean({"bank": "HDFC\nRegalia"})["bank"] == "HDFC Regalia"
    with pytest.raises(HTTPException):
        _clean({"last4": "12"})


# ----------------------------------------------------- 5. bounded searches ---

def test_a_pasted_page_is_not_a_query():
    p = docsearch.parse("word " * 5000)
    assert len(p["text"]) <= docsearch.MAX_QUERY_CHARS
    p = docsearch.parse(" ".join(f"w{i}x" for i in range(100)))
    assert len(p["terms"]) <= docsearch.MAX_TERMS


def test_second_ocr_pass_works_on_a_shrunk_picture():
    from PIL import Image

    from app import ocr
    out = ocr._enhanced(Image.new("RGB", (6000, 4000), "white"))
    assert max(out.size) <= ocr.MAX_SIDE


# ------------------------------------------------------------ 6. IPv6 /64 ---

def _req(ip: str, **headers):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers=headers)


def test_one_ipv6_network_is_one_visitor():
    assert ratelimit.visitor("2001:db8:1:2:aaaa::1") == "2001:db8:1:2::/64"
    assert ratelimit.visitor("::ffff:203.0.113.9") == "203.0.113.9"
    assert ratelimit.visitor("203.0.113.9") == "203.0.113.9"
    for i in range(3):
        ratelimit.rate_limit(_req(f"2001:db8:1:2::{i + 1:x}"), "form", limit=3, window=60)
    with pytest.raises(HTTPException):   # a new address in the same /64
        ratelimit.rate_limit(_req("2001:db8:1:2:ffff::9"), "form", limit=3, window=60)
    ratelimit.rate_limit(_req("2001:db8:1:3::1"), "form", limit=3, window=60)  # another home


def test_a_forwarded_value_must_be_an_address():
    assert ratelimit.client_ip(_req("127.0.0.1", **{"cf-connecting-ip": "made-up-1"})) \
        == "127.0.0.1"
    assert ratelimit.client_ip(_req("127.0.0.1", **{"cf-connecting-ip": "198.51.100.7"})) \
        == "198.51.100.7"
    assert ratelimit.client_ip(_req("10.0.0.5", **{"cf-connecting-ip": "198.51.100.7"})) \
        == "10.0.0.5"                    # believed only from this computer


# ==================================================================== part 2 ===
# Licences, free addresses, the request form and sign-ins (2 January 2027).

from app import cftunnel, personal_copy  # noqa: E402

MID = "m" * 64


@pytest.fixture
def keys(monkeypatch):
    from app import licensing
    from app.config import settings
    priv, pub = licensing.new_keypair()
    monkeypatch.setattr(settings, "license_signing_key_hex", priv)
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    return priv, pub


@pytest.fixture
def cf(monkeypatch):
    """A fake Cloudflare that counts what it is asked."""
    from app.config import settings
    monkeypatch.setattr(settings, "cf_api_token", "t" * 40)
    monkeypatch.setattr(settings, "cf_account_id", "acc")
    monkeypatch.setattr(settings, "cf_zone_id", "zone")
    monkeypatch.setattr(settings, "licence_domain", "safenesthub.in")
    state = {"dns": set(), "gone": [], "asked": []}

    def provision_free(label, tunnel_name, port=8080):
        host = cftunnel.hostname_for(label)
        if host in state["dns"]:
            raise cftunnel.NameTaken(f"{host} is taken.")
        state["dns"].add(host)
        return {"hostname": host, "tunnel_id": f"tid-{label}", "token": f"tok-{label}"}

    def deprovision(hostname, tunnel_id):
        state["dns"].discard(hostname)
        state["gone"].append(hostname)
        return {}

    def dns_exists(host):
        state["asked"].append(host)
        return host in state["dns"]

    monkeypatch.setattr(cftunnel, "provision_free", provision_free)
    monkeypatch.setattr(cftunnel, "deprovision", deprovision)
    monkeypatch.setattr(cftunnel, "dns_exists", dns_exists)
    monkeypatch.setattr(cftunnel, "set_ingress", lambda *a: None)
    monkeypatch.setattr(cftunnel, "tunnel_token", lambda tid: "tok-again")
    return state


def _client(router_of="licences"):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import licences, storefront
    app = FastAPI()
    if router_of == "licences":
        app.include_router(licences.public)
    else:
        app.include_router(storefront.public)
        app.include_router(storefront.pages)
    return TestClient(app)


def _lic(db, keys, kid="K1", mid=MID, **kw):
    from app import licensing
    from app.models import License
    email = f"{kid.lower()}@example.com"
    token, _ = licensing.issue(keys[0], key_id=kid, name="Meera", email=email, days=30,
                               issuer="https://app.safenesthub.in")
    now = ist.now()
    lic = License(key_id=kid, name="Meera", email=email, role="user", issued_on=ist.today(),
                  token=token, machine_id=mid, created_at=now, updated_at=now, **kw)
    db.add(lic)
    db.commit()
    return lic, token


def _claim(c, token, name, mid=MID):
    return c.post("/api/licence/address", json={"licence": token, "machine_id": mid,
                                                "name": name})


def _user(db, email, pw="correct horse battery"):
    now = ist.now()
    u = User(name=email.split("@")[0], email=email, password_hash=hash_password(pw),
             role="user", status="active", token_version=0, failed_logins=0,
             created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


# ------------------------------------------- 7. names that pass for a bank ---

@pytest.mark.parametrize("name", [
    "paypal-help", "pay-pal", "g00gle", "sbi-kyc", "sbi1", "5bi-home", "hdfc-netbanking",
    "my-bank", "upi", "secure-login", "safe-nest", "apple", "verify-me", "amazon-offers",
    "customer-care", "income-tax", "whatsapp-web"])
def test_a_name_that_passes_for_a_bank_or_brand_is_refused(name):
    assert cftunnel.free_label_problem(name)


@pytest.mark.parametrize("name", [
    "payal", "ismail", "kotak-family", "pineapple", "priya-home", "meera", "bob-home",
    "bhim", "rahul2", "the-sharmas", "nicole", "designer"])
def test_ordinary_family_names_still_pass(name):
    assert cftunnel.free_label_problem(name) == ""


def test_a_name_held_before_the_new_rules_still_repoints(db, keys, cf):
    _, token = _lic(db, keys, hostname="sharma-care.safenesthub.in", tunnel_id="tid-x",
                    tunnel_token="tok-x")
    assert _claim(_client(), token, "sharma-care").status_code == 200
    assert _claim(_client(), token, "sbi-care").status_code == 422


def test_the_owner_hears_of_every_new_address(db, keys, cf, monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "enqueue_alert",
                        lambda _db, subject, body, kind, html=None: sent.append((subject, kind)))
    c = _client()
    _, token = _lic(db, keys)
    assert _claim(c, token, "meera").status_code == 200
    assert _claim(c, token, "meera").status_code == 200     # the same name again: no email
    assert _claim(c, token, "meera-home").status_code == 200
    assert [k for _, k in sent] == ["address", "address"]
    assert "meera-home.safenesthub.in" in sent[-1][0]


# ------------------------------------------- 8. a given-up name is kept ---

def test_a_given_up_name_is_kept_for_its_licence(db, keys, cf):
    from app.models import AddressHold
    c = _client()
    _, ta = _lic(db, keys, "K1", "a" * 64)
    _, tb = _lic(db, keys, "K2", "b" * 64)
    assert _claim(c, ta, "meera", "a" * 64).status_code == 200
    # Renamed: the old name is not free for somebody else.
    assert _claim(c, ta, "meera-home", "a" * 64).status_code == 200
    assert "meera.safenesthub.in" in cf["gone"]
    assert c.get("/api/licence/address/check", params={"name": "meera"}).json()["ok"] is False
    assert _claim(c, tb, "meera", "b" * 64).status_code == 409
    # Given up: the same.
    r = c.post("/api/licence/address/release", json={"licence": ta, "machine_id": "a" * 64})
    assert r.status_code == 200
    assert _claim(c, tb, "meera-home", "b" * 64).status_code == 409
    # Its own licence may take it back.
    assert _claim(c, ta, "meera", "a" * 64).status_code == 200
    # After the hold, anybody may.
    row = db.query(AddressHold).filter_by(hostname="meera-home.safenesthub.in").one()
    row.hold_until = ist.now() - ist.timedelta(minutes=1)
    db.commit()
    assert _claim(c, tb, "meera-home", "b" * 64).status_code == 200


def test_a_licence_past_its_date_cannot_take_a_name_but_can_give_one_up(db, keys, cf):
    c = _client()
    _, token = _lic(db, keys, hostname="meera.safenesthub.in", tunnel_id="tid-meera",
                    expires_on=ist.today() - ist.timedelta(days=1))
    assert _claim(c, token, "meera-new").status_code == 403
    r = c.post("/api/licence/address/mine", json={"licence": token, "machine_id": MID})
    assert r.status_code == 403
    r = c.post("/api/licence/address/release", json={"licence": token, "machine_id": MID})
    assert r.status_code == 200


def test_an_address_outlives_its_licence_by_sixty_days_at_most(db, keys, cf):
    from app.models import AddressHold, License
    from app.routers import licences
    old, _ = _lic(db, keys, "K1", hostname="old.safenesthub.in", tunnel_id="tid-old",
                  expires_on=ist.today() - ist.timedelta(days=61))
    recent, _ = _lic(db, keys, "K2", "b" * 64, hostname="new.safenesthub.in",
                     tunnel_id="tid-new", expires_on=ist.today() - ist.timedelta(days=10))
    assert licences.release_lapsed_addresses(db) == 1
    db.expire_all()
    assert db.get(License, old.id).hostname is None
    assert db.get(License, recent.id).hostname == "new.safenesthub.in"
    held = db.query(AddressHold).filter_by(hostname="old.safenesthub.in").one()
    assert held.license_id == old.id
    assert licences.release_lapsed_addresses(db) == 0          # once a day


def test_name_checks_are_remembered_and_have_a_ceiling(db, keys, cf, monkeypatch):
    from app.routers import licences
    c = _client()
    for _ in range(3):
        assert c.get("/api/licence/address/check", params={"name": "meera"}).json()["ok"]
    assert cf["asked"] == ["meera.safenesthub.in"]            # Cloudflare asked once
    monkeypatch.setattr(licences, "LOOKUPS_PER_5_MIN", 2)
    assert c.get("/api/licence/address/check", params={"name": "ravi"}).status_code == 200
    r = c.get("/api/licence/address/check", params={"name": "anita"})
    assert r.status_code == 502 and "few minutes" in r.json()["detail"]


# ----------------------------------------------- 9. the request form ---

def test_one_inbox_however_it_is_typed():
    from app.helpers import email_key
    assert email_key("Priya.S+shop@GoogleMail.com") == "priyas@gmail.com"
    assert email_key("priya.s+x@example.com") == "priya.s@example.com"
    assert email_key("not-an-email") == "not-an-email"


def test_one_open_request_per_inbox(db):
    from app.models import LicenceRequest
    c = _client("storefront")
    for e in ("priyas@gmail.com", "Priya.S+2@gmail.com", "p.r.i.y.a.s@googlemail.com"):
        r = c.post("/api/public/licence-request", json={"name": "Priya", "email": e})
        assert r.status_code == 200, r.text
    assert db.query(LicenceRequest).count() == 1


def test_a_licence_is_found_under_another_spelling(db):
    from app import onboarding
    from app.models import License
    db.add(License(key_id="K9", name="P", email="priyas@gmail.com", role="user",
                   issued_on=ist.today()))
    db.commit()
    assert onboarding.existing_licence(db, "Priya.S+new@googlemail.com").key_id == "K9"
    assert onboarding.existing_licence(db, "priyas@example.com") is None


def test_the_request_form_has_a_daily_email_ceiling(db):
    from app.routers import storefront
    now = ist.now()
    for i in range(storefront.FORM_MAILS_PER_DAY["request-ack"]):
        db.add(MailLog(to_addr=f"x{i}@example.com", subject="s", body="b", kind="request-ack",
                       status="sent", attempts=1, created_at=now))
    db.add(MailLog(to_addr="y@example.com", subject="s", body="b", kind="request",
                   status="sent", attempts=1, created_at=now - ist.timedelta(days=1)))
    db.commit()
    assert not storefront._form_mail_allowed(db, "request-ack")
    assert storefront._form_mail_allowed(db, "request")          # yesterday's do not count


def test_a_confirm_email_is_sent_three_times_at_most(db, monkeypatch):
    from datetime import timedelta
    from app import growth
    from app.routers import storefront
    sends = []
    monkeypatch.setattr(storefront, "_no_waiting", lambda _db, _cfg: True)

    def fake_send(_db, req, _cfg):
        sends.append(req.id)
        growth.note(_db, "confirm_sent", req.id, at=ist.now() - timedelta(hours=2))
    monkeypatch.setattr(storefront, "_send_confirm", fake_send)
    c = _client("storefront")
    for _ in range(5):
        c.post("/api/public/licence-request", json={"name": "Priya", "email": "p@example.com"})
    assert len(sends) == storefront.CONFIRM_SENDS == 3


# ------------------------------------------------ 10. a download link ---

def test_a_download_link_counts_its_downloads():
    t = personal_copy.make_link_token("K1")
    assert personal_copy.link_uses(t) == 0
    for i in range(personal_copy.LINK_USES):
        assert personal_copy.note_link_use(t) == i + 1
    assert personal_copy.link_uses(t) == personal_copy.LINK_USES
    assert personal_copy.link_uses(personal_copy.make_link_token("K2")) == 0


def test_a_used_up_link_offers_a_new_one_instead_of_a_copy(db, monkeypatch):
    from app.models import License
    db.add(License(key_id="K1", name="P", email="p@example.com", role="user",
                   issued_on=ist.today()))
    db.commit()
    monkeypatch.setattr(mailer, "is_configured", lambda _db: True)
    t = personal_copy.make_link_token("K1")
    for _ in range(personal_copy.LINK_USES):
        personal_copy.note_link_use(t)
    r = _client("storefront").get(f"/api/public/my-copy/{t}/windows")
    assert "used up" in r.text and "Email me a new link" in r.text


# ------------------------------------ 11. a lapsed copy keeps its owner ---

def test_a_family_member_cannot_make_a_lapsed_copy_theirs(db, monkeypatch, tmp_path):
    from pathlib import Path
    from app import licensing, reserved_address
    from app.config import settings
    from app.routers import licences
    priv, pub = licensing.new_keypair()
    path = Path(tmp_path) / "licence.key"
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(settings, "license_file", str(path))
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    monkeypatch.setattr(settings, "license_check_url", "")
    monkeypatch.setattr(licensing, "bind_machine", lambda *a, **k: (True, ""))
    monkeypatch.setattr(reserved_address, "ask_soon", lambda: None)
    with monkeypatch.context() as m:        # issued 60 days ago for 30: run out
        m.setattr(ist, "today", lambda: ist.date.today() - ist.timedelta(days=60))
        old, _ = licensing.issue(priv, key_id="K1", name="Meera", email="meera@example.com",
                                 days=30, issuer="https://x.example")
    theirs, _ = licensing.issue(priv, key_id="K2", name="Kid", email="kid@example.com",
                                days=30, issuer="https://x.example")
    renewed, _ = licensing.issue(priv, key_id="K1", name="Meera", email="meera@example.com",
                                 days=30, issuer="https://x.example")
    holder, child = _user(db, "meera@example.com"), _user(db, "kid@example.com")
    req = _req("127.0.0.1")

    licensing.install_token(path, old)
    licensing.forget()
    with pytest.raises(HTTPException) as e:
        licences.activate(req, {"token": theirs}, child, db)
    assert e.value.status_code == 403
    # The same licence renewed: anybody in the family may put it in.
    assert licences.activate(req, {"token": renewed}, child, db)["key_id"] == "K1"
    # A different one: the holder may.
    licensing.install_token(path, old)
    licensing.forget()
    assert licences.activate(req, {"token": theirs}, holder, db)["key_id"] == "K2"


# ---------------------------------------- 12. a key id is not a licence ---

def test_new_key_ids_are_longer_and_still_fit():
    from app import licensing
    kid = licensing.new_key_id()
    assert kid.startswith("L-") and len(kid) == 14 and len(kid) <= 16


def test_a_bare_key_id_cannot_speak_for_an_updated_copy(db, keys):
    from app.models import Broadcast, BroadcastReceipt, License
    c = _client()
    lic, token = _lic(db, keys, last_version="3.52")
    db.add(Broadcast(title="Only for you", body="b", kind="news", audience="licence:K1",
                     created_at=ist.now()))
    db.add(Broadcast(title="For all", body="b", kind="news", audience="all",
                     created_at=ist.now()))
    db.commit()
    # Somebody who only knows the id: the yes/no answer, nothing written, nothing personal.
    r = c.get("/api/licence/check/K1", params={"version": "9.9", "os": "Fake"})
    assert r.json()["revoked"] is False
    got = c.get("/api/licence/announcements/K1").json()["items"]
    assert [i["title"] for i in got] == ["For all"]
    db.expire_all()
    assert not db.get(License, lic.id).checkins
    assert db.query(BroadcastReceipt).count() == 0
    # The copy itself, carrying its licence.
    h = {"X-Licence": token}
    c.get("/api/licence/check/K1", params={"version": "3.52"}, headers=h)
    got = c.get("/api/licence/announcements/K1", headers=h).json()["items"]
    assert {i["title"] for i in got} == {"Only for you", "For all"}
    db.expire_all()
    assert db.get(License, lic.id).checkins == 1


def test_an_older_copy_is_still_answered_by_its_key_id(db, keys):
    from app.models import License
    lic, _ = _lic(db, keys, last_version="3.51")
    _client().get("/api/licence/check/K1", params={"version": "3.51"})
    db.expire_all()
    assert db.get(License, lic.id).checkins == 1


# ---------------------------------- 13. signing the other devices out ---

def test_signing_the_others_out_needs_the_password_or_a_fresh_sign_in(db):
    from app.models import UserSession
    from app.routers import signins as sr
    u = _user(db, "meera@example.com")
    old = ist.now() - ist.timedelta(hours=2)
    db.add(UserSession(sid="s-old", user_id=u.id, via="password", created_at=old,
                       last_seen_at=old, token_ver=0))
    db.commit()
    u._session_id = "s-old"
    req = _req("127.0.0.1")
    with pytest.raises(HTTPException) as e:
        sr.sign_out_others(req, None, u, db)
    assert e.value.status_code == 403
    with pytest.raises(HTTPException):
        sr.sign_out_others(req, {"password": "wrong one"}, u, db)
    assert sr.sign_out_others(req, {"password": "correct horse battery"}, u, db)["ok"]
    # A device that signed in with its password a minute ago needs nothing more.
    fresh = ist.now() - ist.timedelta(minutes=1)
    db.add(UserSession(sid="s-new", user_id=u.id, via="password", created_at=fresh,
                       last_seen_at=fresh, token_ver=int(u.token_version or 0)))
    db.commit()
    u._session_id = "s-new"
    assert sr.sign_out_others(req, None, u, db)["ok"]


# ------------------------------------------------ 14. smaller points ---

def test_a_typed_name_greets_and_nothing_more():
    from app.helpers import mail_name
    assert mail_name("Priya https://pay-here.example") == "Priya"
    assert mail_name("Dr. Priya Sharma", whole=True) == "Priya Sharma"
    assert mail_name("https://x.example") == "there"
    assert mail_name("Mary-Jane O'Neil", whole=True) == "Mary-Jane O'Neil"


def test_a_customer_is_not_shown_cloudflare_s_own_words(capsys):
    from app.routers import licences
    said = licences._cf_failed("remove the address",
                               RuntimeError("https://api.cloudflare.com/client/v4/zones/abc123"))
    assert "cloudflare.com" not in said and "abc123" not in said
    assert "abc123" in capsys.readouterr().out                  # kept for the log


def test_the_terminal_installer_installs_nothing(db):
    r = _client("storefront").get("/install-mac.sh")
    assert r.status_code == 200
    body = r.text
    assert "exit 1" in body and "platform=mac&format=dmg" in body
    for gone in ("xattr", "codesign", "tar ", "curl", "sudo"):
        assert gone not in body


def test_security_txt_says_where_to_report(db):
    r = _client("storefront").get("/.well-known/security.txt")
    assert r.status_code == 200
    assert "Contact:" in r.text and "Expires:" in r.text
    assert "@" not in r.text                                     # no address published


def test_the_records_problem_hides_the_path_from_the_internet(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import storage
    monkeypatch.setattr(storage, "_problem",
                        lambda: {"mode": "fallback", "reason": "unreadable",
                                 "folder": r"C:\Users\Someone\Records", "detail": "denied"})
    app = FastAPI()
    app.include_router(storage.router)
    c = TestClient(app)
    prefix = storage.router.prefix
    inside = c.get(f"{prefix}/problem").json()
    outside = c.get(f"{prefix}/problem", headers={"cf-connecting-ip": "198.51.100.7"}).json()
    assert inside["folder"].endswith("Records")
    assert outside == {"ok": False, "mode": "fallback", "reason": "unreadable"}


# ==================================================================== part 3 ===
# The desktop copy: the tunnel, updates and the swap helper (2 January 2027).

import hashlib  # noqa: E402
import os  # noqa: E402

from app import updates  # noqa: E402


def test_the_tunnel_token_stays_off_the_command_line(monkeypatch):
    from app import tunnelrun
    monkeypatch.setattr(tunnelrun, "binary", lambda: "cloudflared")
    monkeypatch.setattr(tunnelrun, "stored_token", lambda: "tok-" + "s" * 40)
    cmd, env = tunnelrun._launch()
    assert not any("tok-" in part for part in cmd)
    assert env == {"TUNNEL_TOKEN": "tok-" + "s" * 40}
    assert tunnelrun._command() == cmd


def test_the_tunnel_hands_visits_to_this_computer_by_number(monkeypatch):
    sent = []
    monkeypatch.setattr(cftunnel, "_call", lambda method, path, **kw: sent.append(kw) or {})
    cftunnel.set_ingress("tid", "meera.safenesthub.in", 8080)
    assert sent[0]["json"]["config"]["ingress"][0]["service"] == "http://127.0.0.1:8080"


class _Resp:
    """Just enough of a requests response for the update download."""

    def __init__(self, status=200, location="", chunks=()):
        self.status_code = status
        self.headers = {"location": location} if location else {}
        self.is_redirect = bool(location)
        self._chunks = chunks

    def raise_for_status(self):
        pass

    def iter_content(self, _size):
        yield from self._chunks

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_an_update_is_only_fetched_from_the_supplier_s_own_site():
    from app.routers import household as hh
    issuer = "https://app.safenesthub.in"
    assert hh._download_address(
        "https://elsewhere.example/api/licence/download/K1?platform=windows", issuer) \
        == f"{issuer}/api/licence/download/K1?platform=windows"
    assert hh._download_address("/api/licence/download/K1", issuer) \
        == f"{issuer}/api/licence/download/K1"
    for unreadable in ("", "javascript:alert(1)"):
        with pytest.raises(HTTPException):
            hh._download_address(unreadable, issuer)


def test_a_redirect_may_not_leave_the_supplier_s_site():
    from app.routers import household as hh
    site = "https://app.safenesthub.in"
    answers = {f"{site}/a": _Resp(302, "/b"), f"{site}/b": _Resp(200),
               f"{site}/c": _Resp(302, "http://192.168.1.1/admin")}
    asked = []
    fake = SimpleNamespace(get=lambda url, **kw: asked.append(url) or answers[url])
    assert hh._open_download(fake, f"{site}/a").status_code == 200
    with pytest.raises(updates.UpdateError):
        hh._open_download(fake, f"{site}/c")
    assert "http://192.168.1.1/admin" not in asked


@pytest.fixture
def supplier(keys, monkeypatch, tmp_path):
    """An installed 3.52 copy, and a supplier that offers whatever `offer` says."""
    import requests
    from app.routers import household as hh
    monkeypatch.setattr(updates, "install_root", lambda: tmp_path / "App")
    monkeypatch.setattr(updates, "staging_dir", lambda: tmp_path / "staging")
    monkeypatch.setattr(updates, "current_version", lambda: "3.52")
    monkeypatch.setattr(updates, "seal", lambda: "")

    def no_swap(_staged):
        raise AssertionError("a test must never swap the program")

    monkeypatch.setattr(updates, "apply_staged", no_swap)
    monkeypatch.setattr(hh, "_licence",
                        lambda: {"issuer": "https://app.safenesthub.in", "kid": "K1"})
    state = {"asked": [], "staging": tmp_path / "staging"}

    def offer(version, signed_size, body):
        token, _ = updates.sign(keys[0], version=version, size=signed_size,
                                sha256=hashlib.sha256(body).hexdigest(),
                                filename="update.zip")
        state.update(body=body, offer={
            "available": True, "manifest": token,
            "url": "https://elsewhere.example/api/licence/download/K1?platform=windows"})

    def get(url, **_kw):
        state["asked"].append(url)
        if "/api/licence/update/" in url:
            return SimpleNamespace(json=lambda: state["offer"])
        body = state["body"]
        return _Resp(200, chunks=[body[i:i + 4] for i in range(0, len(body), 4)])

    monkeypatch.setattr(requests, "get", get)
    state["offer_for"] = offer
    hh._INSTALL.clear()
    hh._INSTALL.update({"state": "idle"})
    yield state
    hh._INSTALL.clear()
    hh._INSTALL.update({"state": "idle"})


def test_an_older_signed_release_is_not_put_back(db, supplier):
    from app.routers import household as hh
    supplier["offer_for"]("3.51", 8, b"12345678")
    with pytest.raises(HTTPException) as e:
        hh.install_update(_req("127.0.0.1"), _user(db, "owner@example.com"), db)
    assert e.value.status_code == 409
    assert not any("/download/" in u for u in supplier["asked"])


def test_a_download_stops_at_the_signed_size(db, supplier):
    from app.routers import household as hh
    supplier["offer_for"]("3.53", 8, b"x" * 64)         # 64 bytes sent, 8 signed
    assert hh.install_update(_req("127.0.0.1"), _user(db, "owner@example.com"), db)["started"]
    for _ in range(200):
        if hh._INSTALL.get("state") == "failed":
            break
        time.sleep(0.02)
    assert "larger than what your supplier signed" in hh._INSTALL["note"]
    assert supplier["asked"][-1] == \
        "https://app.safenesthub.in/api/licence/download/K1?platform=windows"
    assert not (supplier["staging"] / "update.zip").exists()


def test_the_swap_waits_for_this_program_and_names_its_tools_in_full(tmp_path):
    new_root = tmp_path / "staging" / "unpacked" / "App"
    new_root.mkdir(parents=True)
    if os.name == "nt":
        from app.sysexe import sysexe
        app_root = tmp_path / "SafeNest"
        app_root.mkdir()
        text = updates._swap_script(new_root, app_root, app_root / "SafeNest.exe",
                                    src_exe_name="App.exe", pid=4242).read_text()
        assert '/FI "PID eq 4242"' in text
        for tool in ("tasklist", "find", "ping", "robocopy"):
            assert f'"{sysexe(tool)}"' in text
        firsts = {line.split(" ")[0].lower() for line in text.splitlines()}
        assert not firsts & {"tasklist", "find", "robocopy", "timeout"}
    mac = tmp_path / "SafeNest.app"
    for body in (updates._posix_swap_body(new_root, mac, mac / "Contents/MacOS/App",
                                          False, 4242),
                 updates._sealed_swap_body(new_root, mac, 4242)):
        assert "kill -0 4242" in body and "pgrep" not in body
        assert body.splitlines()[1] == "PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH"


def test_a_mac_update_reaches_the_swap(tmp_path, monkeypatch):
    app = tmp_path / "SafeNest.app"
    new = tmp_path / "staging" / "unpacked" / "SafeNest.app"
    for root in (app, new):
        (root / "Contents" / "MacOS").mkdir(parents=True)
    monkeypatch.setattr(updates, "install_root", lambda: app)
    monkeypatch.setattr(updates, "is_app_bundle", lambda root=None: True)
    monkeypatch.setattr(updates, "apple_sealed", lambda root=None: False)
    seen = {}

    def swap(source, app_root, exe, src_exe_name=None, sealed=False, pid=None):
        seen["source"] = source
        return tmp_path / "swap.sh"

    monkeypatch.setattr(updates, "_swap_script", swap)
    monkeypatch.setattr(updates.subprocess, "Popen", lambda *a, **k: None)
    assert updates.apply_staged(new) == tmp_path / "swap.sh"
    assert seen["source"] == new


# ------------------------------------------------ the owner's Wi-Fi choice ---

@pytest.fixture
def records(monkeypatch, tmp_path):
    """A licensed copy whose records are in tmp_path, with netsh faked out."""
    from app import lanaccess
    from app.config import settings
    monkeypatch.setattr(settings, "license_file", str(tmp_path / "licence.key"))
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(lanaccess.subprocess, "run",
                        lambda cmd, **kw: SimpleNamespace(returncode=0, stdout=""))
    lanaccess.reset_cache()
    yield tmp_path
    lanaccess.reset_cache()


def _visit(host, path="/api/auth/me"):
    """One request through main.lan_gate; "answered" when it reached the app."""
    import asyncio
    from app import main

    async def call_next(_request):
        return "answered"

    req = SimpleNamespace(client=SimpleNamespace(host=host), url=SimpleNamespace(path=path))
    return asyncio.run(main.lan_gate(req, call_next))


def test_other_devices_are_kept_out_when_the_owner_says_so(records):
    from app import lanaccess
    for who in ("127.0.0.1", "1.1.1.1", "testclient", "192.168.1.20"):
        assert _visit(who) == "answered"
    assert lanaccess.remove()
    assert (records / lanaccess.OFF_MARKER).exists()
    # This computer, and the internet through the copy's web address, still get in.
    for who in ("127.0.0.1", "1.1.1.1", "testclient"):
        assert _visit(who) == "answered"
    for who in ("192.168.1.20", "10.0.0.7", "::ffff:172.16.0.4"):
        assert _visit(who).status_code == 403
    assert _visit("192.168.1.20", "/").media_type.startswith("text/plain")
    ok, _how = lanaccess.ensure()
    assert ok and not (records / lanaccess.OFF_MARKER).exists()
    assert _visit("192.168.1.20") == "answered"


def test_a_mac_answers_phones_only_on_the_network_it_was_set_up_on(records, monkeypatch):
    from app import lanaccess
    monkeypatch.setattr(lanaccess, "_WINDOWS", False)
    here = {"net": "a4:2b:b0:00:00:01"}
    monkeypatch.setattr(lanaccess, "network_id", lambda: here["net"])

    def move(net):
        here["net"] = net
        lanaccess.reset_cache()

    lanaccess.startup(first_time=True)                 # set up at home
    assert lanaccess.wanted()
    move("f0:9f:c2:00:00:99")                          # a cafe
    assert not lanaccess.wanted()
    assert _visit("192.168.1.20").status_code == 403
    lanaccess.ensure()                                 # the owner allows it here
    assert lanaccess.wanted()
    move("a4:2b:b0:00:00:01")
    assert lanaccess.wanted()                          # home still counts
    lanaccess.remove()
    assert not lanaccess.wanted()
    lanaccess.startup(first_time=False)                # a restart keeps "this computer only"
    assert not lanaccess.wanted()


def test_the_router_is_read_from_the_mac_s_own_tables():
    from app import lanaccess
    route = """   route to: default
destination: default
       mask: default
    gateway: 192.168.1.1
  interface: en0
"""
    assert lanaccess.parse_gateway(route) == "192.168.1.1"
    assert lanaccess.parse_gateway("") == ""
    assert lanaccess.parse_router_id(
        "? (192.168.1.1) at a4:2b:b0:c:1:ff on en0 ifscope [ethernet]") == "a4:2b:b0:0c:01:ff"
    assert lanaccess.parse_router_id(
        "? (192.168.1.1) at (incomplete) on en0 ifscope [ethernet]") == ""


def test_a_no_in_the_windows_box_is_kept(records, monkeypatch):
    from app import lanaccess
    monkeypatch.setattr(lanaccess, "_WINDOWS", True)
    monkeypatch.setattr(lanaccess, "ensure", lambda elevate=False: (False, "permission refused"))
    lanaccess.startup(first_time=True)
    assert (records / lanaccess.OFF_MARKER).exists()
    asked = []
    monkeypatch.setattr(lanaccess, "ensure",
                        lambda elevate=False: asked.append(elevate) or (True, "added"))
    lanaccess.startup(first_time=False)
    assert asked == []                # not added again behind the owner's back
    rule = " ".join(lanaccess._add_command())
    assert "localport=8080-8099" in rule and "remoteip=localsubnet" in rule


# ------------------------------------------------- the web address's port ---

def _runner():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / "packaging" / "runner.py"
    spec = importlib.util.spec_from_file_location("runner_round5", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_app_starts_on_its_address_s_port_or_keeps_the_address_off(tmp_path, monkeypatch):
    runner = _runner()
    monkeypatch.delenv("PORT", raising=False)
    monkeypatch.delenv("SAFENEST_NO_TUNNEL", raising=False)
    monkeypatch.setattr(runner, "free_port", lambda preferred=8080: preferred)
    assert runner.choose_port(tmp_path) == (8080, "")          # no address yet
    (tmp_path / ".web-port").write_text("8085\n", encoding="utf-8")
    assert runner.choose_port(tmp_path) == (8085, "")          # the address's own port
    assert "SAFENEST_NO_TUNNEL" not in os.environ
    monkeypatch.setattr(runner, "free_port", lambda preferred=8080: 8081)
    port, said = runner.choose_port(tmp_path)                   # 8085 is taken
    assert port == 8081 and "8085" in said
    assert os.environ["SAFENEST_NO_TUNNEL"] == "1"


def test_the_address_s_port_is_noted(monkeypatch, tmp_path):
    from app import tunnelrun
    from app.config import settings
    monkeypatch.setattr(settings, "license_file", str(tmp_path / "licence.key"))
    assert tunnelrun.remembered_port() is None
    monkeypatch.setattr(tunnelrun, "stored_token", lambda: "tok")
    tunnelrun.note_port_of_an_older_address()          # made before ports were noted
    assert tunnelrun.remembered_port() == 8080
    tunnelrun.remember_port(8083)
    tunnelrun.note_port_of_an_older_address()
    assert tunnelrun.remembered_port() == 8083


def test_a_rename_through_the_web_address_keeps_the_real_port(db, monkeypatch, tmp_path):
    from app import cfbinary, tunnelrun
    from app.config import settings
    from app.routers import hosting
    monkeypatch.setattr(settings, "license_file", str(tmp_path / "licence.key"))
    monkeypatch.setattr(hosting, "_licence_ctx", lambda: {"licence": "L", "machine_id": MID})
    monkeypatch.setattr(cfbinary, "ensure", lambda: None)
    sent = {}

    def supplier(method, path, ctx=None, json=None):
        sent.update(json or {})
        return {"url": "https://meera.safenesthub.in", "hostname": "meera.safenesthub.in",
                "tunnel_id": "tid", "tunnel_token": "tok-" + "t" * 30}

    monkeypatch.setattr(hosting, "_ask_supplier", supplier)
    monkeypatch.setattr(tunnelrun, "restart", lambda: None)
    monkeypatch.setattr(tunnelrun, "status", lambda: {})
    monkeypatch.setattr(hosting, "_wait_public_dns", lambda host: True)
    # Arrived through the web address: the browser's URL says 443, the server 8082.
    req = SimpleNamespace(scope={"server": ("127.0.0.1", 8082)},
                          client=SimpleNamespace(host="127.0.0.1"), headers={})
    hosting.free_claim(req, {"name": "meera"}, _user(db, "owner@example.com"), db)
    assert sent["port"] == 8082
    assert tunnelrun.remembered_port() == 8082


# ------------------------------------------------- the licence's own clock ---

def test_the_key_that_proves_licences_is_built_into_the_program():
    from pathlib import Path

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from app.publisher_key import PUBLIC_KEY_HEX
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(PUBLIC_KEY_HEX))
    src = (Path(__file__).resolve().parents[2] / "packaging" / "runner.py").read_text(
        encoding="utf-8")
    assert 'os.environ["LICENSED_MODE"] = "true"' in src
    assert 'os.environ["LICENSE_PUBLIC_KEY_HEX"] = built_in' in src


def test_turning_the_clock_back_does_not_bring_a_licence_back(keys, tmp_path, monkeypatch):
    from app import licensing
    path = tmp_path / "licence.key"
    token, _ = licensing.issue(keys[0], key_id="K9", name="Meera", email="m@example.com",
                               days=30)
    licensing.install_token(path, token)
    real = ist.today()
    monkeypatch.setattr(ist, "today", lambda: real + ist.timedelta(days=40))
    assert licensing.status(path, keys[1])["state"] == licensing.EXPIRED
    monkeypatch.setattr(ist, "today", lambda: real)             # the clock turned back
    assert licensing.status(path, keys[1])["state"] == licensing.EXPIRED


def test_a_copy_kept_from_its_supplier_stops_after_sixty_days(keys, tmp_path, monkeypatch):
    import requests
    from email.utils import format_datetime

    from app import licensing
    path = tmp_path / "licence.key"
    token, _ = licensing.issue(keys[0], key_id="K8", name="Meera", email="m@example.com",
                               days=None, issuer="https://app.safenesthub.in")
    licensing.install_token(path, token)
    real_day, real_now = ist.today(), ist.now()

    def jump(days):
        monkeypatch.setattr(ist, "today", lambda: real_day + ist.timedelta(days=days))
        monkeypatch.setattr(ist, "now", lambda: real_now + ist.timedelta(days=days))

    jump(30)
    assert licensing.status(path, keys[1])["state"] == licensing.OK
    jump(61)
    out = licensing.status(path, keys[1])
    assert out["state"] == licensing.OFFLINE and licensing.is_blocked(out["state"])
    # The supplier answers: it opens again at once, and its date is kept.
    noon = (real_now + ist.timedelta(days=61)).replace(hour=12)
    monkeypatch.setattr(requests, "get", lambda *a, **k: SimpleNamespace(
        status_code=200, json=lambda: {"revoked": False},
        headers={"Date": format_datetime(noon.astimezone(ist.TZ), usegmt=False)}))
    assert licensing.check_revoked("K8", "https://app.safenesthub.in", path) is False
    assert licensing.status(path, keys[1])["state"] == licensing.OK


# ============================================================ part 4: phone ---
# ------------------------- 21. every sign-in answer names this computer ---

def test_every_sign_in_answer_names_this_computer(db):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers import auth, connect
    app = FastAPI()
    app.include_router(auth.router)
    c = TestClient(app)
    _user(db, "asha@example.com")
    sid = connect.server_id()
    assert len(sid) == 32
    r = c.post("/api/auth/login",
               json={"email": "asha@example.com", "password": "correct horse battery"})
    assert r.status_code == 200, r.text
    assert r.json()["server_id"] == sid
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    assert c.get("/api/auth/me", headers=h).json()["server_id"] == sid
    made = c.post("/api/auth/pair", headers=h).json()
    red = c.post("/api/auth/pair/redeem", json={"code": made["code"], "device": "Android phone"})
    assert red.status_code == 200, red.text
    assert red.json()["server_id"] == sid


# ------------------------------------- what the new screens ask the server ---

def test_the_devices_list_says_when_the_password_box_shows(db):
    from app.models import UserSession
    from app.routers import signins as sr
    u = _user(db, "lata@example.com")
    now = ist.now()
    db.add(UserSession(sid="s-qr", user_id=u.id, via="qr", created_at=now,
                       last_seen_at=now, token_ver=0))
    db.add(UserSession(sid="s-pw", user_id=u.id, via="password",
                       created_at=now - ist.timedelta(minutes=2), last_seen_at=now, token_ver=0))
    db.commit()
    u._session_id = "s-qr"          # a phone connected by QR code is always asked
    assert sr.listing(u, db)["password_needed"] is True
    u._session_id = "s-pw"          # signed in with the password two minutes ago
    assert sr.listing(u, db)["password_needed"] is False


def test_a_licence_key_is_shown_before_it_is_put_in(db, monkeypatch, tmp_path):
    from pathlib import Path
    from app import licensing
    from app.config import settings
    from app.routers import licences
    priv, pub = licensing.new_keypair()
    path = Path(tmp_path) / "licence.key"
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(settings, "license_file", str(path))
    monkeypatch.setattr(settings, "license_public_key_hex", pub)
    token, _ = licensing.issue(priv, key_id="K7", name="Priya", email="priya@example.com",
                               days=30, issuer="https://x.example")
    u = _user(db, "priya@example.com")
    out = licences.preview(_req("127.0.0.1"), {"token": token}, u)
    assert (out["name"], out["email"], out["key_id"], out["usable"]) == \
        ("Priya", "priya@example.com", "K7", True)
    assert not path.exists()                           # looked at, never put in
    stranger, _ = licensing.new_keypair()
    forged, _ = licensing.issue(stranger, key_id="K7", name="Priya",
                                email="priya@example.com", days=30, issuer="https://x.example")
    with pytest.raises(HTTPException) as e:
        licences.preview(_req("127.0.0.1"), {"token": forged}, u)
    assert e.value.status_code == 422


def test_check_again_asks_the_supplier_now(db, monkeypatch, tmp_path):
    from app import licensing
    from app.config import settings
    from app.routers import licences
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(settings, "license_file", str(tmp_path / "licence.key"))
    asked = []
    monkeypatch.setattr(licensing, "fetch_renewal",
                        lambda *a, **k: asked.append("renewal") or False)
    monkeypatch.setattr(licensing, "refresh",
                        lambda *a, **k: asked.append("check") or {"state": licensing.OK})
    licensing._runtime.update({"checked_at": ist.now(), "state": {"state": licensing.OFFLINE}})
    out = licences.check_now(_req("127.0.0.1"), _user(db, "asha@example.com"))
    assert asked == ["renewal", "check"] and out["blocked"] is False
    assert licensing._runtime["state"] is None         # the gate asks afresh


def test_a_blocked_copy_can_still_look_at_a_key_and_check_again():
    from app import main
    for path in ("/api/licence/preview", "/api/licence/check-now"):
        assert path.startswith(main._LICENCE_OPEN)


def test_a_copy_kept_offline_is_told_why_and_for_how_long(monkeypatch):
    """The screen shown instead of the app reads the state, the reason and the
    days from the 402. It said only "Activate this copy" whatever the cause, and
    an offline copy needs "Check again", not a new key."""
    import asyncio
    import json
    from app import licensing, main
    from app.config import settings
    said = "This copy has not reached its supplier for 64 days, so it cannot tell."
    monkeypatch.setattr(settings, "licensed_mode", True)
    monkeypatch.setattr(licensing, "cached_status", lambda *a, **k: {
        "state": licensing.OFFLINE, "days_away": 64, "reason": said,
        "kid": "L-0123456789AB", "expires_on": None})

    async def route(_request):
        raise AssertionError("a blocked copy must not reach the route")

    out = asyncio.run(main.licence_gate(
        SimpleNamespace(url=SimpleNamespace(path="/api/notes"), method="GET"), route))
    assert out.status_code == 402
    body = json.loads(out.body)
    assert body["detail"] == said
    assert body["licence"]["state"] == "offline"
    assert body["licence"]["days_away"] == 64
    assert body["licence"]["reason"] == said
    assert body["licence"]["key_id"] == "L-0123456789AB"


def test_the_wifi_row_knows_a_mac_and_the_owner_s_choice(records, monkeypatch):
    from app import lanaccess
    from app.routers import hosting
    monkeypatch.setattr(hosting, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(hosting, "sys", SimpleNamespace(platform="darwin"))
    assert hosting._platform_name() == "mac"
    monkeypatch.setattr(hosting, "sys", SimpleNamespace(platform="linux"))
    assert hosting._platform_name() == "other"
    assert not lanaccess.choice_off()
    lanaccess.remove()
    assert lanaccess.choice_off()
    lanaccess.ensure()
    assert not lanaccess.choice_off()
