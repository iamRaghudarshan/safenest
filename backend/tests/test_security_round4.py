"""Fourth security round (16 Dec 2026, audit phase 3) — one test per fix.

  1. Rate limits are judged per bucket and kept in the database
     (security_state), so they survive a restart and are shared by workers.
  2. Expired security state is swept.
  3. Guessing the current password through a signed-in session is limited per
     account, not only per address.

Run from backend/:  venv/Scripts/python.exe -m pytest tests -q
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import ist, ratelimit
from app.models import User
from app.routers import auth as auth_router
from app.security import create_token, hash_password

PW = "correct horse battery staple"


def _req(ip: str):
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers={})


def test_short_window_activity_keeps_long_window_counts():
    for _ in range(3):
        ratelimit.rate_limit(_req("9.9.9.9"), "hourly", limit=3, window=3600)
    for i in range(50):                   # plenty of traffic on a 60 s route
        ratelimit.rate_limit(_req(f"10.0.0.{i}"), "minutely", limit=5, window=60)
    with pytest.raises(HTTPException) as e:
        ratelimit.rate_limit(_req("9.9.9.9"), "hourly", limit=3, window=3600)
    assert e.value.status_code == 429


def test_limits_survive_a_restart(db):
    """The counts are rows in security_state, not process memory."""
    from app import shared_state
    from app.models import SecurityState
    for _ in range(3):
        ratelimit.rate_limit(_req("9.9.9.8"), "login", limit=3, window=300)
    shared_state._mem.clear()             # all a restart would lose
    assert db.query(SecurityState).filter(SecurityState.key.like("rl:login:%")).count() == 1
    with pytest.raises(HTTPException):
        ratelimit.rate_limit(_req("9.9.9.8"), "login", limit=3, window=300)


def test_expired_state_is_swept(db, monkeypatch):
    from app import shared_state
    from app.models import SecurityState
    shared_state.update("t:old", lambda _c: (1, None), ttl=-1)   # already expired
    assert shared_state.get("t:old") is None
    monkeypatch.setattr(shared_state, "_last_purge", 0.0)
    shared_state.update("t:new", lambda _c: (1, None), ttl=60)
    db.expire_all()
    assert db.query(SecurityState).filter(SecurityState.key == "t:old").count() == 0


def test_password_guess_limited_per_account_across_addresses(db):
    ratelimit._buckets.clear()
    now = ist.now()
    u = User(name="Owner", email="o@example.com", password_hash=hash_password(PW), role="user",
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    app = FastAPI()
    app.include_router(auth_router.router)
    c = TestClient(app, client=("127.0.0.1", 50000))   # behind the tunnel
    h = {"Authorization": f"Bearer {create_token(u)}"}
    codes = []
    for i in range(12):
        # A different address each time: the per-address limit never trips.
        r = c.post("/api/auth/2fa/disable", json={"password": "wrong guess"},
                   headers={**h, "x-forwarded-for": f"203.0.113.{i}"})
        codes.append(r.status_code)
    assert codes[:10] == [403] * 10
    assert codes[10:] == [429, 429]


# --------------------------------------------------- deleting your account ---

def _person(db, email, role="user"):
    now = ist.now()
    u = User(name=email, email=email, password_hash=hash_password(PW), role=role,
             status="active", token_version=0, failed_logins=0, created_at=now, updated_at=now)
    db.add(u)
    db.commit()
    return u


def _authed(u):
    app = FastAPI()
    app.include_router(auth_router.router)
    return TestClient(app), {"Authorization": f"Bearer {create_token(u)}"}


def test_member_can_delete_own_account_and_data(db):
    from app.models import Note
    ratelimit._buckets.clear()
    _person(db, "owner@example.com", role="admin")
    member = _person(db, "member@example.com")
    mid = member.id
    db.add(Note(user_id=mid, title="private", created_at=ist.now(), updated_at=ist.now()))
    db.commit()
    c, h = _authed(member)
    info = c.get("/api/auth/delete-account", headers=h).json()
    assert info["allowed"] is True and info["summary"]["counts"].get("notes") == 1
    # Needs the word AND the password.
    assert c.post("/api/auth/delete-account", json={"password": PW}, headers=h).status_code == 422
    assert c.post("/api/auth/delete-account", json={"password": "nope", "confirm": "DELETE"},
                  headers=h).status_code == 403
    r = c.post("/api/auth/delete-account", json={"password": PW, "confirm": "delete"}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.query(User).get(mid) is None
    assert db.query(Note).filter(Note.user_id == mid).count() == 0
    # The old session is dead with the account.
    assert c.get("/api/auth/me", headers=h).status_code == 401


def test_owner_cannot_delete_the_copy_out_from_under_everyone(db):
    ratelimit._buckets.clear()
    owner = _person(db, "owner@example.com", role="admin")
    _person(db, "member@example.com")
    c, h = _authed(owner)
    info = c.get("/api/auth/delete-account", headers=h).json()
    assert info["allowed"] is False and info["reason"]
    r = c.post("/api/auth/delete-account", json={"password": PW, "confirm": "DELETE"}, headers=h)
    assert r.status_code == 409
    db.expire_all()
    assert db.query(User).get(owner.id) is not None


def test_store_required_pages_are_served():
    from app.routers import storefront
    app = FastAPI()
    app.include_router(storefront.pages)
    c = TestClient(app)
    for path, words in (("/privacy", "Privacy Policy"), ("/delete-account", "Delete your SafeNest account"),
                        ("/guide", "Set up SafeNest in 5 easy steps")):
        r = c.get(path)
        assert r.status_code == 200 and words in r.text


def test_the_setup_guide_names_buttons_that_exist():
    """The guide tells people what to press, so each name must be a real one.

    A button renamed in the app and not in the guide sends a customer looking
    for something that is not on their screen. The names are read out of the
    screens themselves rather than repeated here.
    """
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2]
    guide = (root / "backend" / "storefront" / "guide.html").read_text(encoding="utf-8")
    # From the first step to the end of the page body: the steps and "Good to
    # know". Bold there is always something to press; "What you need", above
    # it, uses bold for plain labels and is left out.
    named = set(re.findall(r"<b>([^<]+)</b>", guide.split('<ol class="steps">')[1].split("</main>")[0]))
    assert named >= {"Create my account and open SafeNest", "Use this address", "Scan QR code",
                     "Back up my photos", "Make a spare copy", "Keep it running", "Who can sign in"}

    text = "".join(p.read_text(encoding="utf-8") for p in (
        root / "frontend" / "src" / "screens" / "Welcome.tsx",
        root / "frontend" / "src" / "screens" / "Profile.tsx",
        root / "backend" / "app" / "onboarding.py"))
    # The setup window writes its button with the program's name in it.
    text += (root / "bundle" / "wizard.py").read_text(encoding="utf-8").replace("{brand()}", "SafeNest")
    # The phone app is its own project beside this one. Its one name is checked
    # when the project is there; a checkout without it cannot know, and a test
    # that fails for a missing folder would only teach people to ignore it.
    phone = root.parent / "safenest-mobile" / "lib"
    if phone.is_dir():
        text += "".join(p.read_text(encoding="utf-8", errors="ignore")
                        for p in sorted(phone.rglob("*.dart")))
    else:
        named -= {"Back up my photos"}
    missing = sorted(n for n in named if n not in text)
    assert not missing, f"the guide names buttons the app does not have: {missing}"


def test_the_guide_pictures_are_real_files_of_the_size_the_page_says():
    """A picture renamed, or made again in another size, must not leave the
    guide with a hole, or with a frame that jumps as the picture loads.

    Every picture is a link to its own file: that is how it opens bigger, with
    no script. And the address the pictures show is one no customer can take.
    """
    import pathlib
    import re
    from PIL import Image
    from app import cftunnel
    store = pathlib.Path(__file__).resolve().parents[2] / "backend" / "storefront"
    guide = (store / "guide.html").read_text(encoding="utf-8")
    part = guide.split('aria-labelledby="see-h"')[1].split("</section>")[0]
    shots = re.findall(r'<a class="frame" href="/storefront-img/([^"]+)"><img src="/storefront-img/([^"]+)" '
                       r'alt="([^"]+)" width="(\d+)" height="(\d+)" loading="lazy">', part)
    assert len(shots) == 6 == part.count("<img ")
    for link, name, alt, wide, tall in shots:
        assert link == name and len(alt) > 20, name
        with Image.open(store / "img" / name) as im:
            assert im.size == (int(wide), int(tall)), name
    # All five steps are shown, on a wide screen and on a narrow one: the whole
    # Welcome screen carries 3, 4 and 5 where its three cards carry one each.
    assert set(re.findall(r'<span class="no" style="[^"]+">(\d)</span>', part)) == set("12345")
    assert re.findall(r'<span class="pin" style="[^"]+" aria-hidden="true">(\d)</span>', part) == ["3", "4", "5"]
    assert "your-name.safenesthub.in" in part
    assert cftunnel.free_label_problem("your-name") == "That name is reserved. Try another."


def test_security_status_adds_up_and_reports_the_account(db):
    from app import security_audit as sa
    a = sa.AUDIT
    assert sum(c["passed"] for c in a["categories"]) == a["passed"]
    assert sum(c["total"] for c in a["categories"]) == sa.total() == 53
    ratelimit._buckets.clear()
    u = _person(db, "someone@example.com")
    c, h = _authed(u)
    r = c.get("/api/auth/security", headers=h).json()
    assert r["account"] == {"two_factor": False, "recovery_left": None}
    assert r["audit"]["failing"] == 0 and r["audit"]["total"] == 53
