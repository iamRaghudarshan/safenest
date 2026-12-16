"""Dynamic probe of the SafeNest API, in-process, against a throwaway database.

No port, no tunnel, no startup jobs: the ASGI app is driven through TestClient,
outbound sockets and subprocesses are refused, and the database and media tree
are temp folders made here and deleted afterwards. Nothing touches the real
database, media, backups, tunnel or mail.

    cd backend && venv/Scripts/python.exe tools/probe_api.py

Re-run after adding routes. Expected: every section empty except 1 and 3
(the reviewed public/member endpoints) and the control, which must be > 0 --
if the control is 0 the probe is not seeing data and its "no leaks" means
nothing.

  1. Every route, no token          -> anything 2xx or 5xx is listed
  2. Every route, as member B, with every id pointing at member A's rows
       -> A's marker in a 2xx body is a READ leak; A's row changed is a WRITE leak
  3. Every route, as member B (not admin) -> 2xx on admin-ish paths listed
  4. Headers, CORS, traversal, methods, malformed bodies
"""
import json
import os
import re
import socket
import subprocess
import sys

import atexit
import shutil
import tempfile

_TMP = tempfile.mkdtemp(prefix="safenest-probe-")
atexit.register(shutil.rmtree, _TMP, True)
os.environ.update({"DB_ENGINE": "sqlite", "DB_FILE": os.path.join(_TMP, "probe.db"),
                   "MEDIA_ROOT": os.path.join(_TMP, "media"), "LOCALAPPDATA": _TMP,
                   "LICENSED_MODE": "false"})
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# ---- nothing leaves this process ------------------------------------------
def _refuse(*a, **k):
    raise OSError("probe: network/subprocess disabled")


_real_connect = socket.socket.connect


def _loopback_only(self, addr):
    host = addr[0] if isinstance(addr, tuple) else str(addr)
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise OSError(f"probe: outbound connection to {host} refused")
    return _real_connect(self, addr)


socket.socket.connect = _loopback_only
socket.create_connection = _refuse
_RealPopen = subprocess.Popen


class _NoPopen(_RealPopen):
    def __init__(self, *a, **k):
        raise OSError("probe: subprocess disabled")


subprocess.Popen = _NoPopen
subprocess.run = _refuse
subprocess.call = _refuse
subprocess.check_output = _refuse
os.system = _refuse
os.startfile = _refuse if hasattr(os, "startfile") else None

from fastapi.routing import APIRoute                      # noqa: E402
from fastapi.testclient import TestClient                 # noqa: E402
from sqlalchemy import String, Text, inspect as sa_inspect  # noqa: E402

from app import ist, models                               # noqa: E402
from app.config import settings                           # noqa: E402
from app.database import Base, SessionLocal, engine       # noqa: E402
from app.main import app                                  # noqa: E402
from app.security import create_token, hash_password      # noqa: E402

assert settings.is_sqlite and str(settings.sqlite_path).startswith(_TMP), "not the throwaway DB"
settings.cf_api_token = ""

Base.metadata.drop_all(engine)
Base.metadata.create_all(engine)

MARK = "Zq7A"
AID = 777
db = SessionLocal()
now = ist.now()
users = {}
for uid, role, email in ((1, "admin", "owner@x.test"), (2, "user", "a@x.test"), (3, "user", "b@x.test")):
    u = models.User(id=uid, name=email, email=email, password_hash=hash_password("pw-" + email),
                    role=role, status="active", token_version=0, failed_logins=0,
                    created_at=now, updated_at=now)
    db.add(u)
    users[role if uid != 3 else "b"] = u
db.commit()
for uid in (2, 3):
    for m in ["loans", "cards", "insurance", "investments", "expenses", "reminders", "todo",
              "habits", "vault", "gallery", "documents", "notes", "memory", "track"]:
        db.add(models.UserModule(user_id=uid, module_key=m, can_view=1, can_create=1,
                                 can_edit=1, can_delete=1, created_at=now, updated_at=now))
db.commit()

# Member A's rows: one per table that has a user_id, id 777, marker in every text column.
seeded = {}
for mapper in Base.registry.mappers:
    cls = mapper.class_
    cols = {c.key: c for c in mapper.columns}
    if "user_id" not in cols or "id" not in cols or cls is models.UserModule:
        continue
    obj = cls(id=AID, user_id=2)
    for k, c in cols.items():
        if k in ("id", "user_id"):
            continue
        if isinstance(c.type, (String, Text)) and not k.endswith(("_enc", "_hash")) \
                and k not in ("status", "role", "kind", "type", "module", "module_key"):
            n = getattr(c.type, "length", None) or 64
            setattr(obj, k, (MARK * 16)[:max(4, min(n, 16))])
    try:
        db.add(obj)
        db.commit()
        seeded[cls.__tablename__] = cls
    except Exception:
        db.rollback()

def snapshot():
    s = SessionLocal()
    try:
        out = {}
        for t, cls in seeded.items():
            row = s.get(cls, AID)
            out[t] = None if row is None else {c.key: repr(getattr(row, c.key))
                                              for c in sa_inspect(cls).mapper.column_attrs}
        return out
    finally:
        s.close()

before = snapshot()
print(f"seeded member A rows in {len(seeded)} tables")

# ---- routes -----------------------------------------------------------------
def walk(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif hasattr(r, "original_router"):
            yield from walk(r.original_router.routes)
        elif hasattr(r, "routes") and not hasattr(r, "app"):
            yield from walk(r.routes)

routes = sorted({(m, r.path) for r in walk(app.routes) for m in r.methods if m not in ("HEAD", "OPTIONS")},
                key=lambda x: (x[1], x[0]))
print(f"{len(routes)} method+path pairs")

def fill(path, val):
    return re.sub(r"\{[^}]+\}", str(val), path)

c = TestClient(app, raise_server_exceptions=False)

def call(method, path, token=None, body=None):
    h = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        if method in ("POST", "PUT", "PATCH"):
            return c.request(method, path, headers=h, json=body if body is not None else {})
        return c.request(method, path, headers=h)
    except Exception as e:  # an exception escaping the app
        class R: status_code = 599; text = repr(e)
        return R()

from app import ratelimit, shared_state  # noqa: E402

# 1. unauthenticated
unauth_2xx, unauth_5xx = [], []
for m, p in routes:
    ratelimit.reset()
    r = call(m, fill(p, AID))
    if 200 <= r.status_code < 300:
        unauth_2xx.append((m, p, r.status_code))
    elif r.status_code >= 500:
        unauth_5xx.append((m, p, r.status_code, r.text[:120]))

# 2+3. as member B, every id = member A's
tb = create_token(users["b"])
read_leaks, b_2xx, b_5xx = [], [], []
for m, p in routes:
    if m == "DELETE":
        continue                         # done last, so the reads see the rows
    ratelimit.reset()
    body = {k: "Yb3B" for k in ("name", "title", "note", "notes", "text")}
    r = call(m, fill(p, AID), tb, body)
    if 200 <= r.status_code < 300:
        b_2xx.append((m, p))
        if MARK in (r.text or "") and m == "GET":
            read_leaks.append((m, p))
    elif r.status_code >= 500:
        b_5xx.append((m, p, r.status_code, (r.text or "")[:120]))
for m, p in routes:
    if m == "DELETE":
        ratelimit.reset()
        r = call(m, fill(p, AID), tb)
        if 200 <= r.status_code < 300:
            b_2xx.append((m, p))
        elif r.status_code >= 500:
            b_5xx.append((m, p, r.status_code, (r.text or "")[:120]))

after = snapshot()
write_leaks = [t for t in before if before[t] != after[t]]

# 4. surface checks
surface = []
r = c.get("/")
for h in ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy"):
    if h not in {k.lower() for k in r.headers}:
        surface.append(f"missing header on / : {h}")
r = c.get("/api/health")
for h in ("x-content-type-options",):
    if h not in {k.lower() for k in r.headers}:
        surface.append(f"missing header on /api/health : {h}")
r = c.options("/api/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
if r.headers.get("access-control-allow-origin") in ("*", "https://evil.example"):
    surface.append(f"CORS allows evil origin: {r.headers.get('access-control-allow-origin')}")
r = c.get("/api/health", headers={"Origin": "https://evil.example"})
if r.headers.get("access-control-allow-origin") in ("*", "https://evil.example"):
    surface.append("CORS echoes evil origin on GET")
for path in ("/..%2f..%2fbackend%2f.env", "/%2e%2e/%2e%2e/backend/.env", "/../../backend/.env",
             "/assets/..%2f..%2f..%2fbackend%2f.env", "/api/gallery/media/..%2f..%2f.env?t=1.x",
             "/api/branding/files/..%2f..%2f.env", "/static/../.env", "/.env", "/backend/.env",
             "/.git/config", "/..%5c..%5cbackend%5c.env"):
    r = c.get(path)
    if "JWT_SECRET" in r.text or "[core]" in r.text or "VAULT_KEY" in r.text:
        surface.append(f"TRAVERSAL LEAK: {path} -> {r.status_code}")
for m in ("TRACE", "TRACK"):
    r = c.request(m, "/")
    if r.status_code < 400:
        surface.append(f"{m} / answered {r.status_code}")
ta = create_token(users["user"])
for path in ("/api/auth/login", "/api/todos", "/api/notes"):
    r = c.post(path, content=b"{not json", headers={"Content-Type": "application/json",
                                                   "Authorization": f"Bearer {ta}"})
    if r.status_code >= 500:
        surface.append(f"malformed JSON -> {r.status_code} on {path}")
    r = c.post(path, content=b'{"a":' * 5000 + b'1' + b'}' * 5000,
               headers={"Content-Type": "application/json", "Authorization": f"Bearer {ta}"})
    if r.status_code >= 500:
        surface.append(f"deeply nested JSON -> {r.status_code} on {path}")
r = c.get("/api/auth/me", headers={"Authorization": "Bearer " + create_token(users["user"])[:-3] + "AAA"})
if r.status_code < 400:
    surface.append("tampered token accepted")
import jwt as _jwt  # noqa: E402
none_tok = _jwt.encode({"sub": "2", "ver": 0}, key=None, algorithm="none") if hasattr(_jwt, "encode") else ""
r = c.get("/api/auth/me", headers={"Authorization": f"Bearer {none_tok}"})
if r.status_code < 400:
    surface.append("alg=none token accepted")

print("\n== 1. unauthenticated 2xx (review: should all be public) ==")
for x in unauth_2xx: print("  ", *x)
print("\n== 1b. unauthenticated 5xx ==")
for x in unauth_5xx: print("  ", *x)
print("\n== 2. READ leaks (member A's marker in member B's 2xx GET) ==")
for x in read_leaks: print("  ", *x)
print("\n== 2b. WRITE leaks (member A's rows changed by member B) ==")
for t in write_leaks:
    print("  ", t, "deleted" if after[t] is None else
          {k: (before[t][k], after[t][k]) for k in before[t] if before[t][k] != after[t][k]})
print("\n== 3. member B 2xx on admin/system-looking paths (review) ==")
for m, p in b_2xx:
    if re.search(r"/(admin|system|licen|hosting|releases|household|branding|storage|mail|users|devices|activity)", p):
        print("  ", m, p)
print("\n== 3b. member B 5xx ==")
for x in b_5xx: print("  ", *x)
print("\n== 4. surface ==")
for x in surface: print("  ", x)
ta2 = create_token(users["user"])
seen = []
for m, p in routes:
    if m == "GET":
        ratelimit.reset()
        r = call(m, fill(p, AID), ta2)
        if 200 <= r.status_code < 300 and MARK in (r.text or ""):
            seen.append(p)
print(f"\n== control: member A sees own marker on {len(seen)} GET routes ==")
print("  ", ", ".join(seen[:30]))
print("\nDONE")
