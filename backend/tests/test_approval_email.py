"""The approval email a new customer receives.

It used to cover only the computer. From 3.47 it also says how to get the
phone app and connect it with one QR code (Connect my phone), so these pin that
wording and that the Android link in it really serves the app.
"""
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import bundler, ist, mailer, models
from app.routers import storefront

BASE = "https://app.example.in"


def _approve(db, monkeypatch):
    sent = []
    monkeypatch.setattr(storefront, "_require_publisher", lambda: None)
    monkeypatch.setattr(storefront, "_platforms_for", lambda platform, db: [])
    monkeypatch.setattr(storefront, "audit", lambda *a, **k: None)
    monkeypatch.setattr(storefront, "app_name", lambda db: "SafeNest")
    monkeypatch.setattr(storefront.weburl, "public_url", lambda db: BASE + "/")
    monkeypatch.setattr(mailer, "is_configured", lambda db: True)
    monkeypatch.setattr(mailer, "enqueue",
                        lambda db, to, subject, body, **k: sent.append((to, subject, body)))

    def fake_issue(db, **kw):
        now = ist.now()
        lic = models.License(key_id="L-MAIL1", name=kw["name"], email=kw["email"],
                             role="user", issued_on=ist.today(), token="SIGNED-TOKEN",
                             created_at=now, updated_at=now)
        db.add(lic)
        db.commit()
        return lic, "SIGNED-TOKEN"

    monkeypatch.setattr(storefront, "issue_and_store", fake_issue)

    req = models.LicenceRequest(name="Asha", email="asha@example.in", platform="windows",
                                status="pending", created_at=ist.now())
    db.add(req)
    db.commit()
    out = storefront.approve_request(req.id, None, {}, SimpleNamespace(id=1), db)
    return out, sent


def test_email_says_how_to_connect_the_phone(db, monkeypatch):
    out, sent = _approve(db, monkeypatch)
    assert out["emailed"] is True
    (to, subject, body), = sent
    assert to == "asha@example.in"
    assert subject == "Your SafeNest is ready to download"
    assert "On your phone: install the SafeNest app." in body
    assert f"Android: {BASE}/api/public/download?platform=android" in body
    assert "iPhone: it installs through TestFlight." in body
    assert 'click "Connect my phone"' in body
    assert '"Scan QR code"' in body
    # The key is still there for the one case that asks for it.
    assert body.rstrip().endswith("Thank you.")
    assert "SIGNED-TOKEN" in body


def test_email_phone_steps_come_after_the_computer(db, monkeypatch):
    _, sent = _approve(db, monkeypatch)
    body = sent[0][2]
    assert body.index("Create your account") < body.index("On your phone")


def test_the_android_link_in_the_email_serves_the_app(tmp_path, monkeypatch, db):
    monkeypatch.setattr(bundler, "PROJECT_ROOT", tmp_path)
    api = FastAPI()
    api.include_router(storefront.public)
    c = TestClient(api)

    # No phone build published yet: a plain 404 with a sentence, not a crash.
    r = c.get("/api/public/download?platform=android")
    assert r.status_code == 404
    assert "Android" in r.json()["detail"]

    apk = tmp_path / "releases" / "SafeNest-android.apk"
    apk.parent.mkdir(parents=True)
    apk.write_bytes(b"PK stand-in apk")
    r = c.get("/api/public/download?platform=android")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.android.package-archive"
    assert r.content == b"PK stand-in apk"
