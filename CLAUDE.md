# SafeNest — project guide

Read this first. It is written so that someone — or another Claude session — who
has never seen this codebase can pick it up and be productive without asking
anything.

**If you are setting this up on a new machine, read [§5](#5-moving-this-to-another-computer)
before anything else.** The folder does not contain the database or the database
server, so copying it alone gives you a working app with no data in it.

> **Name note.** The product is now called **SafeNest**. The folder, the Python
> package, the database and dozens of internal identifiers still say `finmate`.
> That is deliberate — see [§9 Branding](#9-branding-the-name-and-icon-are-data). Do not
> rename files or database columns to "fix" it.

---

## 1. What this is

A private personal-finance and life-records app. One person's money, documents,
photos and passwords in one place, running **on their own computer** — not on a
server anyone else controls. It is sold as a **licensed copy**, not a subscription.

Ten modules: Expenses, Loans, Cards, Insurance, Investments, Documents, Photos
(Gallery), Vault, Reminders, To-dos. Plus a dashboard, unified search, activity
log, notifications and an admin area.

The whole product argument rests on one property: **customer records never leave
the customer's machine.** Every design decision below follows from it. If you are
about to add something that uploads user data anywhere, stop and reconsider.

---

## 2. Stack and versions

| Part | What | Version on the original machine |
|---|---|---|
| Frontend | React 19 + TypeScript + Vite, PWA | Node 20.19.4, npm 10.8.2 |
| Backend | FastAPI + SQLAlchemy 2 | Python 3.13.5 |
| Database | MySQL 8.4 **on port 3307**, or SQLite | MySQL 8.4.6 |
| Auth | PyJWT (HS256) + bcrypt | — |
| Crypto | `cryptography` — AES-256-GCM, Ed25519 | — |
| AI | onnxruntime: OpenCV YuNet + SFace, CLIP ViT-B/32, rapidocr 3.9.2 | — |
| Tunnel | cloudflared named tunnel | — |

**Port 3307 is not a typo.** A separate MySQL 8.4 instance runs there for this app.
The machine also has a stock `MySQL84` service on 3306 that is **a different
instance and must be left alone**.

---

## 3. Layout

```
finmate-react/
├── backend/
│   ├── app/
│   │   ├── main.py          FastAPI app, migrations, licence gate, SPA mount
│   │   ├── config.py        settings from backend/.env — no defaults for secrets
│   │   ├── models.py        every SQLAlchemy table
│   │   ├── database.py      engine + SessionLocal
│   │   ├── security.py      hashing, JWT, require_admin, per-module guards
│   │   ├── crypto.py        AES-256-GCM vault encryption + key rotation
│   │   ├── signing.py       HMAC-signed, expiring media URLs
│   │   ├── licensing.py     Ed25519 licences — issue, parse, evaluate, poll
│   │   ├── bundler.py       builds the portable/licensed copies
│   │   ├── ocr.py           reads text off documents and photos
│   │   ├── vision.py        CLIP embeddings; albums_auto.py clusters faces
│   │   ├── ist.py           the single clock (IST, UTC+05:30)
│   │   └── routers/         one module per feature area
│   ├── venv/                Python virtualenv (not in git)
│   ├── models/              ~190 MB of ONNX weights (not in git)
│   └── .env                 ALL SECRETS (not in git)
├── frontend/
│   ├── src/
│   │   ├── branding.ts      app name + icon store — read this before renaming
│   │   ├── api.ts           fetch wrapper, JWT, typed ApiError
│   │   ├── screens/         one file per screen
│   │   └── index.css        the whole design system
│   ├── public/sw.js         service worker
│   └── dist/                built SPA — the backend serves this
├── bundle/                  what gets copied into a portable copy
│   ├── setup.py             the installer that runs on the customer's machine
│   ├── wizard.py            its tkinter GUI
│   └── Start App (…)    launcher TEMPLATES — renamed at build time
├── cloudflared/config.yml   tunnel ingress
└── *.bat / *.ps1            start/stop/install helpers
```

---

## 4. Getting it running

### Order matters: MySQL → backend → tunnel.

```bash
# 1. MySQL on 3307 (its config lives outside the repo)
"D:\AI PRO\tools\mysql-8.4.6-winx64\bin\mysqld.exe" --defaults-file="D:\AI PRO\tools\my.ini"

# 2. Backend
cd backend
venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8080 \
    --no-access-log --no-server-header

# 3. Frontend (dev)
cd frontend && npm run dev          # Vite on 5173, proxies /api to 8080
npm run build                       # writes dist/, which the backend serves
```

`--no-server-header` matters: without it uvicorn advertises its version.

**On a new machine you must create `backend/.env` yourself.** There are no
in-code defaults for secrets — the app refuses to boot without them, on purpose.
Required keys:

```
DB_HOST DB_PORT DB_NAME DB_USER DB_PASSWORD   # or DB_ENGINE=sqlite
JWT_SECRET            >= 32 chars
VAULT_KEY_HEX         exactly 64 hex chars (32 bytes)
MEDIA_SECRET          >= 32 chars
LICENSE_SIGNING_KEY_HEX  publisher only — see §8
LICENSE_PUBLIC_KEY_HEX
PUBLIC_BASE_URL
VAPID_PUBLIC_KEY VAPID_PRIVATE_KEY VAPID_SUBJECT   # optional, enables push
CF_API_TOKEN CF_ZONE_ID CF_ACCOUNT_ID              # optional, per-customer subdomains
```

Generate secrets:
```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # JWT_SECRET, MEDIA_SECRET
python -c "import secrets; print(secrets.token_hex(32))"       # VAULT_KEY_HEX
```

`config.py` keeps a `_BURNED` set of secrets that shipped in old builds and
**refuses to start** if it sees one. Do not remove that check.

### Make it survive a reboot

Everything above dies with its shell. `Install App Services.bat`
(**run as administrator**) registers MySQL as a service, the API as a
boot-triggered scheduled task, and cloudflared as a service. Without it, a sleep
or a closed terminal takes the app down — this has happened repeatedly.

---

## 5. Moving this to another computer

**The folder alone is not enough.** It carries the code and the uploaded photos and
documents, but *not the database*, not the database server, and not the tunnel.
Copy only this folder and you get a working app with nothing in it.

### Inside the folder (~1.3 GB)

- source, `backend/models/` (188 MB of ONNX weights), `backend/private/` (uploaded
  photos and documents), `backend/.env`, `frontend/dist/`
- `backend/venv/` (562 MB) and `frontend/node_modules/` (87 MB) — **rebuild these,
  do not trust the copy.** They hold absolute paths and platform-specific binaries
  and will not work on another OS.

### NOT inside the folder

| Thing | Where it actually lives | Why it matters |
|---|---|---|
| **The database** | `D:/AI PRO/tools/mysql-data/finmate` | every record you have. Without it the app starts empty |
| MySQL config | `D:/AI PRO/tools/my.ini` | defines port 3307 and the datadir |
| MySQL server | `D:/AI PRO/tools/mysql-8.4.6-winx64/` | the binaries |
| cloudflared | `C:\Program Files (x86)\cloudflared\` | the tunnel binary |
| Tunnel credentials | `%USERPROFILE%\.cloudflared\` | without these the public address never comes up |

### What to copy — the short answer

Copy **`finmate-react/` and part of `tools/`**. They are siblings under `D:\AI PRO`.

| Copy | Size | Why |
|---|---|---|
| `finmate-react/` | 1.3 GB | the app |
| `tools/mysql-data/` | 264 MB | **the database — every record** |
| `tools/my.ini` | 1 KB | defines port 3307 and the datadir |
| `tools/mysql-8.4.6-winx64/` | 991 MB | the MySQL server. Skip it if you would rather install MySQL 8.4 fresh on the new machine |

**≈ 2.6 GB total.** Copying all of `D:\AI PRO` (3.4 GB) also works and is simpler —
it just brings unrelated projects with it.

Safe to leave behind (~880 MB of `tools/`): `dl/` (download cache), `php/`,
`ci-tmp/`, and `faceenv/` + `faceservice/` — that external face service is dead
code. `face_service_url` appears in `config.py` and nowhere else; face matching
runs in-process from `backend/models/`.

### Five files hold absolute paths — repaired automatically

The new machine's drive is rarely `D:`, so these would otherwise need hand-editing
on every move. **Run `Fix Paths After Moving.bat`** (or `fix-paths.ps1`) once after
copying. It works out where everything now is from its own location and rewrites
all five. It is idempotent — run it as often as you like — and
`install-services.ps1` calls it automatically, so installing the services on a new
machine already does the right thing.

Tested by copying the config files to a `C:` path and running it: all five
repaired, `port=3307` untouched, and a second run reported "Nothing needed
changing".

What it fixes, and what you would otherwise edit by hand:

| File | What to change |
|---|---|
| `tools/my.ini` | `basedir`, `datadir`, `log-error` |
| `finmate-react/install-services.ps1` | lines ~60–61: `$mysqld`, `$myini` |
| `finmate-react/uninstall-services.ps1` | line ~14: `$mysqld` |
| `finmate-react/start-finmate-react.ps1` | line ~7: `$root` |
| `finmate-react/cloudflared/config.yml` | `credentials-file` — points at `C:\Users\<you>\.cloudflared\`, so it changes with the **user**, not just the drive |

`backend/.env` contains no absolute paths, so it needs no edits for a move — only
if the database host, port or password differ.

### Manual move

1. Copy the folders listed above.
2. **Run `Fix Paths After Moving.bat`.** Nothing below will work until the paths
   point at the new location.
3. **Bring the database.** With MySQL stopped, copy the whole `mysql-data`
   directory — or, safer across versions, take a dump:
   `mysqldump --port=3307 -u finmate -p finmate > finmate.sql`
4. Install MySQL 8.4 on the new machine, place `my.ini`, point `datadir` at the
   copied data (or import the dump), and start it **on 3307**.
5. Rebuild the environments rather than copying them:
   ```
   cd backend  && python -m venv venv && venv\Scripts\pip install -r requirements.txt
   cd frontend && npm install && npm run build
   ```
6. Check `backend/.env` — host, port and password must match the new machine.
7. Install cloudflared and copy `~/.cloudflared/` if you want the public address;
   otherwise clear `PUBLIC_BASE_URL`.
8. Start in order: **MySQL → backend → tunnel**.

### The supported path is easier

Profile → **Move everything to another computer** builds a self-contained folder
holding a SQLite database, the media and an installer that configures the far end.
It avoids every step above. Use the manual route only when you specifically want a
MySQL setup on the new machine.

### Before handing this folder to anyone

`backend/.env` travels with it and contains **`LICENSE_SIGNING_KEY_HEX`** — the
private Ed25519 half. Anyone holding it can mint licences for your product and the
whole scheme becomes decorative. It also carries the vault key, the JWT and media
secrets and the Cloudflare token.

Never send this folder to a customer. Use the licensed build (§8), which strips
every one of those. Sending it to another *developer* means handing over the keys
to the business — rotate them afterwards if that was not intended.

---

## 6. Database

Dual dialect. `DB_ENGINE=mysql` (default) or `sqlite` — the portable copies use
SQLite so the whole app is one folder.

Migrations live in `main.py::_migrate()` and are **idempotent top-ups**, not a
migration framework:

- **SQLite** → `Base.metadata.create_all()` and stop. A SQLite file is either brand
  new or was written by this same version.
- **MySQL** → a list of `(table, column, DDL)` tuples, each applied only if
  `information_schema` says the column is missing, followed by
  `Table.__table__.create(checkfirst=True)` for whole new tables.

**To add a column:** append to the `stmts` list *and* add it to the model. To add a
table: add the model and a `create(checkfirst=True)` line. Never edit an existing
entry — installs that already ran it will not re-run it.

---

### A macOS .app puts the payload in Contents/Frameworks

Not `Contents/MacOS/_internal`. `Contents/MacOS` holds the executable and nothing
else, so anything that looks for `_internal` beside the executable finds nothing:

```
Contents/MacOS/     <the executable>, version.txt          <- just these
Contents/Frameworks/   454 entries                <- the payload
```

`updates.install_root()` did exactly that and returned `None`, so `/api/update`
reported `installable: false` and the update row **never rendered**. A customer
reported "I clicked and there was no action" about a button that was not on the
screen at all — and the self-update system could not deliver its own fix, because
the broken part was the updater. That copy needed a manual reinstall.

The unit an update replaces on macOS is the **whole .app**, never pieces of it: a
bundle is signed as one thing. `install_root()` walks up to the `.app`, and the
swap uses `ditto` (which preserves symlinks and the extended attributes the
signature lives in) rather than `cp -R`.

**Records are never inside the .app.** They live in
`~/Library/Application Support/<Brand>/`, because writing into a bundle breaks its
signature and anything in there is destroyed by a drag to Applications or an
update. The licence travels read-only in `Contents/Resources/seed-data` and
`runner.py` copies it out on first run.

### Updating a copy that is already in someone's hands

**The data-safety half came first, because it was already broken.** `_migrate()`
did `create_all()` and nothing else for SQLite, on the reasoning that such a file
is "either brand new or written by this same version". Shipping updates destroys
that assumption: `create_all()` creates missing **tables** and never missing
**columns**, so a customer updating to a build with a new field would keep the old
table and every query touching it would fail with *no such column* — their records
present and unreadable, the worst shape a data problem takes.

`_sqlite_topup()` now derives the missing columns **from the models**, so anything
added to `models.py` reaches existing customer databases without a hand-kept list
to forget. `_sqlite_pending()` checks first so a launch with nothing to do copies
nothing, and `_backup_sqlite()` takes a copy (with `-wal`/`-shm`, or the newest
writes are missing) before altering anything. Columns are added NULLable whatever
the model says — SQLite cannot add NOT NULL without a constant default, and a
nullable column the app then fills is recoverable where a refused migration is not.
A column *with* a default is backfilled by SQLite, which is why `seats` reads 1 on
old rows and agrees with `seats_allowed()`.

Verified against a database rebuilt to look like an older build's: columns added,
new tables created, every row still there, backup holds them too, and a second run
changes nothing.

**`updates.py` is the delivery half**, and it is signed the same way licences are:
a release manifest is an Ed25519 statement of version, size and SHA-256. HTTPS says
the bytes arrived unaltered from whoever answered, not that it was us who answered
— and an update replaces the program that reads someone's whole financial history.
Refused: a manifest signed by another key, an edited version number, a download
whose checksum differs, and a zip with an entry pointing outside its folder.

**Only the program is replaced.** `data/` is never touched, the download is
unpacked *outside* the app folder, and the swap script excludes `data`. Windows
will not let a running program overwrite its own `.exe`, so the app writes a
script, starts it and exits; the script waits for the process to go, swaps the
files and relaunches.

**Nothing downloads by itself.** `releases.py` is the publisher half (package the
built folder, release it to everyone, which also posts an announcement so the
prompt is not a surprise); `household.py::updater` is the customer half, and it
only acts when someone presses the button. An app that replaces itself unasked is
what people are rightly taught to refuse.

## 7. Security model

This is the product, not a checklist. A full VAPT/SAST/DAST pass was done; keep it
that way.

| Concern | How |
|---|---|
| Vault contents | AES-256-GCM (`crypto.py`), key from `VAULT_KEY_HEX`, never leaves the machine |
| Passwords | bcrypt; login compares against a dummy hash on miss so timing cannot enumerate emails |
| Sessions | JWT HS256; `users.token_version` is bumped on password change, killing every existing token |
| Photos/documents | **Never** served by a static mount. `/api/gallery/media/{name}` checks an HMAC signature bound to the owner and an expiry (`signing.py`) |
| Licences | Ed25519, verified offline on the customer's machine |
| Rate limits | `ratelimit.py` on every public unauthenticated endpoint |
| Two-step sign-in | Authenticator app (`totp.py`) and/or email codes (`email_mfa.py`: 6 digits, HMAC-stored in memory, 10 min, single use, 5 tries, 1/min + 5/h per account, only where SMTP is configured — an account with email codes on is never waved through when mail later breaks, it gets recovery codes). One recovery-code set covers both. Every enable/disable/regenerate needs the PASSWORD (403 on a wrong one — never 401, which signs the web tab out). Tests: `backend/tests/test_email_mfa.py` |
| Headers | `Cache-Control: no-store` on all `/api/*`; HSTS when the forwarded scheme is https; `Server:` carries the app name and replaces uvicorn's banner |

**Never re-add a `StaticFiles` mount over the media tree.** It would make every
photo world-readable to anyone who guesses a filename.

**What must never appear in a customer's copy:** the vault key, the licence
*signing* key, VAPID keys, tunnel credentials, or anyone else's records. The
bundler strips all of them; there are tests for this.

---

## 8. Licensing

Two roles, and **one build must never hold both**:

- **Publisher** — this installation. Holds `LICENSE_SIGNING_KEY_HEX` (the private
  Ed25519 half) and can mint licences.
- **Customer** — a copy handed to someone else. Holds only the public key, its own
  `licence.key`, and `LICENSED_MODE=true`.

`config.is_publisher` is simply "is the signing key set".

### Perpetual licences and seats

**`days=None` issues a licence that never expires.** It carries an explicit
`perpetual: true` rather than simply omitting `expires`: a token that has merely
*lost* its expiry must stay INVALID, and "sold outright" is not something to infer
from an absence. `evaluate()` short-circuits on the flag before any date
arithmetic; `expires_on` is NULL in the row. A perpetual licence can still be
**withdrawn** — it just never lapses on its own.

`parse()` rejected anything without `expires`, so the first perpetual token came
back INVALID. It now accepts either, and rejects a payload with neither.

**`seats` is how many sign-ins the customer's household may have.** 0 is
unlimited. It lives inside the signed token, so a customer cannot raise their own
limit — verified by editing `seats` and `perpetual` in a real token and watching
both fail the signature.

`seats_allowed()` reads a **missing** `seats` as **1**, not unlimited. Licences
already in the field have no such key, and 1 is exactly what those copies can do
today. Defaulting to unlimited would silently widen every licence ever issued.

**`routers/household.py`** lets the licence holder add family members. Same
reasoning as the web address in §10: a licensed copy has no administrator by
design, so `require_admin` would put this behind a role nobody there ever has.
Members are always created as `user` — a household member must not become the
exception that quietly reintroduces an admin. Removing the last sign-in, or your
own, is refused: there is no administrator anywhere in a licensed copy to rescue
it from having no accounts.

`payload["expires"]` in the issue endpoint's audit line raised KeyError on the
first perpetual licence — a 500 *after* the row was written, so it was issued,
recorded, and reported as a server fault. It is `.get(...,` "never"`)` now.

### States

`licensing.py`: `OK / EXPIRING / GRACE / EXPIRED / REVOKED / INVALID / MISSING`.
`GRACE_DAYS = 3`. `BLOCKING = {EXPIRED, REVOKED, INVALID, MISSING}`.

The `licence_gate` middleware in `main.py` returns **402** when blocked. During
GRACE, reads work and writes are refused.

`_LICENCE_OPEN` stays reachable when blocked: health, login, `/api/auth/me`,
licence status/activate, and `/api/branding` (the lapsed-licence screen still has
to show the app's own name).

### Export is never blocked — `_DATA_OUT`

`/api/system/export` returns **before** the blocking check, so it works in every
state: expired, withdrawn, corrupt licence, no licence at all.

A lapsed licence ends someone's right to *use* the software. It does not make
their records ours to withhold, and holding them hostage over a renewal is not a
position to be in. This used to be a GRACE-only exemption, which meant that three
days after expiry a customer who simply forgot to renew could no longer get their
own data out. The prefix covers the whole flow — POST to start, GET to poll, the
history list — and it is still behind authentication, so this lets the signed-in
owner take their own data, not a stranger.

**It is not a bypass, and that was checked rather than assumed.** The exported
copy carries the customer's *own* licence, so it is blocked exactly as the
original was. Verified by tampering with `licence.key`, exporting from the blocked
copy, then launching the export: it runs, and `/api/expenses` still returns 402.

### A customer's copy exports by cloning itself

`bundler.build()` assembles a bundle from the source tree — `backend/`,
`frontend/dist`, `bundle/setup.py`. **A customer's copy has none of those**, so
export there failed with *"frontend/dist is missing — build the web app first"*
in every licence state. The one feature that gets someone's records out of the
app did not work for the people who most needed it, and nothing surfaced that
until the packaged build was actually run.

`bundler.build_installed()` handles it: `installed_root()` detects a frozen build
(`sys.frozen`, with `_internal` beside the executable), and the copy is made from
the installation itself rather than from sources the customer was never given.
The data half is shared with `build()` — `userexport`, `_copy_media`,
`_write_carried_secrets` — so a personal export is still a strict slice of that
one user with the vault re-encrypted under a fresh key. `system.py::_run_export()`
picks the path; the source bundle stays the publisher's route.

It **refuses to export for the other platform**. The copy is made of the binaries
on this machine, so a Windows copy asking for a Mac bundle would produce a
Mac-named folder full of Windows executables — a failure discovered only after
someone carried it to the other computer.

`userexport` deliberately promotes the exported account to **admin** ("on their
own computer they are the only account"). For a licensed customer that means
exporting and reopening yields an admin of their own copy. That is not an
escalation — the gate is machine code and still enforced, and no signing key
travels — but it does mean §10's "a customer's copy has no administrator at all"
holds only until they export.

### Nothing of the publisher's may appear in a customer's copy

`config.py`'s `public_base_url` **must stay `""`**. It was hard-coded to
`https://finmate.raghudarshan.online`, so every customer copy showed the
publisher's private domain on their own Profile screen as "your web address" — on
their computer, twice. Because it was a default compiled into the build, no
launcher fix could override it. Found on a real customer install, not here.

`runner.py` made it worse by copying `licence.json`'s `check_url` into
`PUBLIC_BASE_URL`. That is the **publisher's** address, and it is not needed there
at all: `licensing.check_revoked()` takes the issuer from inside the *signed*
token. It now writes `LICENSE_CHECK_URL`, which is what `bundle/setup.py` always
did correctly.

`/api/licence/status` no longer returns `reports` / `reports_to` either. Listing
the machine details a copy sends, next to the supplier's address, was meant as
candour and read as surveillance — customers took "sent … once a day" for the app
reporting on them. That belongs in the licence terms, not in Settings.

**Before every release, grep a built customer copy for your own domain and for the
brand token.** Both are checked in the smoke script; both had leaked.

### The polling loop — expiry-driven, not clock-driven

A licensed copy still re-checks (a withdrawal has to reach a machine left running
for weeks — that was a real failure once), but the cadence follows the licence
rather than the clock. `main.py::_wait_seconds()`: once at startup, then silence
until the licence is within `licence_watch_days` (7) of expiry, then every
`licence_poll_minutes` while it matters.

| Days left | Next network check |
|---|---|
| 365 | 358 days |
| 28 | 21 days |
| 8 | 1 day |
| ≤ 7 | 15 minutes |

It used to ask **every 15 minutes for the licence's whole life**. Expiry itself
needs no network at all — the date is inside the signed licence and is evaluated
offline on every request. The trip exists only to hear about a withdrawal.

**The trade-off, stated plainly:** withdrawing a licence mid-term now takes effect
when that copy restarts, or when it comes within a week of expiry — not within
fifteen minutes. Announcements ride the same trip and arrive on the same schedule.

### The polling loop — do not remove it

A customer copy checks its licence **every `licence_poll_minutes` (default 15)**,
not just at startup. This was a real bug once: suspension never took effect
because the licence was read once at boot, so a suspended copy kept working
indefinitely while online. `main.py::_check_licence()` loops.

`check_revoked()` **fails open** — if the publisher's server is unreachable, the
customer keeps working. That is deliberate: our downtime is not their problem.

### Broadcasts and receipts

Delivery to customers is **pull-only** — you cannot push to a machine you do not
run. Copies poll `/api/licence/announcements/{key_id}` with a `since` high-water
mark and turn each message into a local notification.

Two consequences that bit us, both now handled:

1. **A resend must be a new row.** A copy only ever asks for ids *above* the
   highest it has stored, so re-flagging an old row can never reach it.
2. **`_newest_of_each()`** collapses a message and its resends at delivery time.
   Without it, a copy that never collected the original gets both it *and* the
   resend — worst for exactly the person the resend was chasing.

`broadcast_receipts` records who actually collected what, so the admin list can
tell "never opened their copy" from "read it days ago". Those look identical
otherwise, and mean opposite things.

---

## 9. Branding: the name and icon are data

**This is how you rename the app. Do not edit source to do it.**

Admin → Profile → **Administration → App name and icon**. Set the name, short
name, tagline, and upload an icon. One upload is rendered server-side into 32,
180, 192 and 512 px (`branding.py::SIZES`). Non-square images are **padded, not
cropped**, so a wide wordmark keeps both ends.

Where it reaches:

- `GET /api/branding` — **public, unauthenticated** (the login screen needs the
  name before anyone signs in) and rate limited at 120/min
- `GET /manifest.webmanifest` — **generated**, registered *before* the SPA mount so
  it wins over the compiled file. Without this, home-screen shortcuts would keep
  the old name for ever
- `GET /` and `/index.html` — **rewritten** by `main.py::_branded_index()`, also
  registered ahead of the SPA mount. The compiled `index.html` carries the
  build-time name in `<title>` and `apple-mobile-web-app-title`, and the browser
  reads both *before* any JavaScript runs — so a renamed app flashed the old name
  in the tab on every cold load, and an iPhone home-screen shortcut kept it
  permanently. `theme-color` is substituted too. Falls back to the file unchanged
  if the branding lookup fails: a missing name must never cost someone their app
- `GET /branding/icon-{size}.png` and `/favicon.ico`
- Frontend `branding.ts` sets `document.title`, favicon, apple-touch-icon,
  theme-color and the manifest link
- `useBranding()` in components; `appName()` for prose and plain modules
- Backend: the daily push title (`digest.py`) and the licence-gate message
  (`main.py::_app_name()`)
- **Bundles**: folder becomes `<Name>-for-Windows`, launcher becomes
  `Start <Name> (Windows).bat`, and `setup.py` / `wizard.py` / `README.txt` are
  rebranded as they are copied

### `branding.app_name()` — use it for any string a person reads

The name was hard-coded in a dozen places the branding screen could not reach, so
a rename produced a half-rebranded copy: the login screen said the new name and
the push notification that arrived an hour later said the old one. Those are now
all `routers/branding.py::app_name(db=None)` — takes a session if the caller has
one, opens its own if not, and **never raises**, because every caller is either a
notification or an error message and neither may fail over the app's own name.

Now dynamic: push titles (`notifications.py`), the export-ready and export-failed
alerts (`system.py`), "this is not a X licence" (`licensing.py`), "this copy
cannot issue licences" (`licences.py`), the Cloudflare DNS record comment
(`cftunnel.py`), the `Server:` header and the OpenAPI title (`main.py`), and the
console the customer sees at launch (`packaging/runner.py::brand()`).

**`app_name_cached()` for hot paths only.** The `Server` header is set on every
response; a database round-trip per response for a header is absurd. `update()`
calls `forget_name()` after committing, so a rename still takes effect without a
restart — verified by renaming through the real API and watching the header, the
manifest and the licence message all follow, then restoring.

Two deliberately **not** dynamic:
- `config.py`'s configuration-error banner says `[config]`. It fires before the
  database is open, and the name lives in the database. Naming the file that needs
  fixing is more use to whoever is reading it.
- `bundler.py`'s `COMPILED_DIR`, `App.exe` and the launcher templates. Those
  are the template *filenames* the bundler looks for and renames per customer.

### The one rule that makes bundle rebranding safe

`bundler.BRAND_TOKEN = "App"` is replaced **case-sensitively** at build time.
Every *functional* string in the bundle scripts is lower case — `finmate.db`,
`finmate-config.json`, the MySQL user — so the swap renames all the wording and
touches none of the plumbing. **If you add a new user-visible string to
`bundle/setup.py` or `wizard.py`, write the brand as `App` (capitalised) and it
will be renamed automatically. Never introduce a capitalised `App` as a
filename, path or dict key.**

`_display_name()` strips characters illegal in filenames and caps at 40 chars;
a blank name falls back to the default.

**Licensed copies carry the branding.** The licensed bundle ships a deliberately
empty database, so `_carry_branding()` copies the branding row and the icon files
in explicitly. Verified: the branding row travels and **zero** rows from any other
table do.

`frontend/src/branding.ts` has a `FALLBACK` constant used before the server
answers. `api.ts` deliberately does **not** import `branding.ts` — that would be a
circular import, so its error messages are worded without a product name.

---

## 10. The web address is data too

Same idea as branding: **Profile → Administration → 🌐 Web address**. Set the
domain, paste the Cloudflare tunnel id and token, write the tunnel config, and
test that the address really reaches this server.

`PUBLIC_BASE_URL` in `.env` is now only a **fallback**. Everything reads
`weburl.public_url(db)`, which returns the stored value when there is one and the
`.env` value otherwise — so an installation that never opens this screen behaves
exactly as it always did. The screen says "currently using … from the
configuration file" when that is what is happening.

### The website and the app can have separate hostnames

`SITE_BASE_URL` (`.env` only, publisher only) names the address the **storefront**
answers on, when that is not the same address as the app —
`safenesthub.in` for the website, `app.safenesthub.in` for the app.

**It is one origin, not two servers.** Same process, same port, same tunnel; the
only thing the setting changes is what `/` returns, chosen from the Host header in
`main.py::_index`. That matters because every link on the storefront page is
relative — the downloads, the licence form, `/api/public/...`, the icons — so
splitting the two across origins would have meant CORS rules on a public page for
no gain. `/get` keeps working on both, so no existing link breaks.

Three things to keep in mind if you touch this:

- **The Host comes from the header, never the socket.** Every request arrives over
  the tunnel from 127.0.0.1, so the socket can only ever say "localhost" and could
  never tell the two apart. `_request_host()` prefers `x-forwarded-host` and falls
  back to `host`.
- **`www.` is stripped from both sides** (`settings.matches_site_host`), rather
  than asking the setting to list both spellings. Someone who types the www and
  lands on the sign-in screen has been dropped somewhere they were not going, and
  nobody would think to configure a second hostname to prevent it. The comparison
  is exact after that — `safenesthub.in.evil.com` does not match, and there is a
  check for it.
- **Blank means the old behaviour, exactly.** No `site_host` and `/` is the app on
  every hostname, and the storefront's "Sign in" stays the relative `href="/"` it
  always was. That is the case every customer copy is in, so it is the one worth
  re-testing after any change here: rewriting a relative link into an absolute one
  is a regression for installations that never asked for the split, and it slipped
  in once already.

`PUBLIC_BASE_URL` stays the address customers' copies call and the one signed into
licences, so it is the **app** hostname, not the website's.

### Who may change it — and why it is not admin-only

`hosting.can_manage()`: an **administrator always**, and in a **licensed copy any
signed-in user**.

That second half is not a loosening, it is the whole point. A licensed customer is
given the `user` role deliberately — they administer nothing of the publisher's —
so a customer's copy has **no administrator at all**. Gating the web address on the
admin role would have put it behind a role that, by design, nobody in a customer's
copy ever has: the feature would exist and be permanently unreachable for exactly
the people it is for.

On the publisher's own installation `licensed_mode` is off and several people may
share it, so it stays admin-only. Verified both ways: plain user here gets **403**,
and a real licensed copy running with `LICENSED_MODE=true` lets its `user` set both
the domain and the tunnel id.

### Profile is grouped on purpose — do not append to the bottom

Profile reached **eighteen** top-level sections, and the growth was not anyone's
mistake: each feature arrived with its own heading, its own card and its own
explanatory footer, which is right for one feature and wrong for eighteen. Between
them they printed the Wi-Fi address three times and the web address four, had two
different sections called Notifications, offered "Edit profile" eight pixels below
a hero card that opened the same sheet, and split the three exports across two
distant groups worded as three unrelated features.

It is now **eleven** groups, and the rules that keep it there:

- **One question, one group.** "Reaching this app", "Use it on your phone", "Act
  as my server" and "On my Wi-Fi" were four headings for *can I open this from
  somewhere else*; they are now one, `AccessSection`.
- **A heading over a single row is noise.** Household, iPhone backup and the web
  address are rows inside a group that already exists, not sections.
- **Diagnostics collapse; problems do not.** `SettingsDisclosure` (settings.tsx)
  takes an `attention` flag — pass it when the thing being hidden is broken, and
  the row opens itself and shows a dot. The firewall and always-on blocks exist
  precisely because they *fail invisibly*, so collapsing them silently over a
  failure would have undone the reason they were written.
- **Rename the sheet when you rename the row**, and grep for the old heading:
  `lanaccess.py` printed "Profile > On my Wi-Fi" to a user, and this file named
  two groups that no longer existed.

Adding a setting means finding the group it belongs to. If it genuinely belongs to
none, that is worth a conversation, not a nineteenth heading.

The Profile entry therefore sits in the **"Use it on another device"** group, not
inside Administration, and `WebAddressRow` asks the server for `can_manage`
rather than checking the role itself. Keep that arrangement — deciding permission
in the frontend is how the two halves drift apart.

### One token instead of four terminal commands

`POST /api/hosting/auto` does steps 4–7 — create the tunnel, tell it where to
route, point the DNS record at it, start the connector. The customer pastes a
Cloudflare API token and a domain; nothing else.

**The trick that removes the terminal:** a tunnel created with
`config_src: "cloudflare"` keeps its ingress at Cloudflare, so the connector runs
from a token alone — `cloudflared tunnel run --token <TOKEN>`. No
`tunnel login`, no cert.pem, no credentials JSON, no `config.yml`.
`tunnelrun._command()` prefers the stored token and falls back to the config file
for installations set up by hand.

**The API token is used and dropped.** Never stored, never returned to the
browser. It can edit DNS and create tunnels across the whole zone; the tunnel
token it produces is scoped to one tunnel and is the only thing worth keeping.

Steps 1–3 stay manual because they cannot be otherwise: nobody but the owner can
add a domain to their Cloudflare account or change nameservers at their registrar.
The manual steps are still there, folded into a `<details>` — someone whose token
cannot be created must not be stuck.

`/auto/check` exists so the two failures people actually hit are reported **before
anything is created**: a token for the wrong Cloudflare account (the error lists
the zones the token *can* see), and a zone whose `status` is not `active`, which
means the nameservers have not switched over yet. `setup()` reuses a tunnel of the
same name rather than making a second one, and `upsert_dns` replaces rather than
adds — both matter because people re-run this after a half-working first attempt.

### It is a walkthrough, not a form

The first version of this screen asked for a tunnel id — which is the *last* step
of a process nothing on screen explained. It now walks through all nine steps: buy
a domain, add it to Cloudflare, switch the nameservers, install the connector, log
in, create the tunnel, route DNS, save, restart, test.

**Every command is built from what the person has typed**, so there is never a
`<placeholder>` left to substitute. Type `finmate.example.com` and step 7 already
reads `cloudflared tunnel route dns <their-id> finmate.example.com`. Each command
has a copy button, because these get mistyped otherwise. The tunnel name in step 6
comes from `appName()`, so a renamed app suggests a matching tunnel name.

If you add a step, keep it in the same shape: a real instruction naming the actual
buttons on the far side ("choose **Add a site**", "find the **Nameservers**
setting"), not a summary of what the step is for.

`weburl.normalise()` accepts what a person would actually type
(`finmate.example.com`, `https://Finmate.Example.com/`) and always returns
`https://…`; a plain-http address would send the licence key in the clear. It
refuses a port, because the tunnel handles that.

### The trap this screen must keep warning about

**Changing the address does not move licences already issued.** The issuer is
inside a signed Ed25519 token and cannot be rewritten. Those copies keep calling
the old address for ever. So the endpoint counts the live licences and returns
`licences_on_old_url`, and the screen says: keep the old address working, or issue
those licences again. Do not remove that warning.

### Why it does not restart the tunnel

Writing `~/.cloudflared/config.yml` is safe and reversible. Stopping a Windows
service from inside a web request is neither — and it would cut off the very
connection the request arrived on. The screen writes the file and tells the person
to run `net stop cloudflared && net start cloudflared`.

### `/api/hosting/check` compares a build marker, not just the status code

A domain that resolves to somebody else's site, or to an **older copy of this app
on another machine**, answers `200` perfectly happily. The check reads
`/api/health` and confirms `service == "finmate-api"`, because that second failure
is the one worth catching: everything looks fine from the outside.

Tunnel tokens are never returned to the browser in full — only `first6…last4` and
a length. Sending an empty token means "keep the stored one", since the screen
cannot round-trip a value it was never given.

---

## 11. Protecting the code in a customer's copy

```bash
python packaging/build_exe.py --native            # machine code, for customers
python packaging/build_exe.py                     # bytecode only, faster
```

`--native` runs **Nuitka** over `backend/app` first, producing a single
`app.cp313-win_amd64.pyd` (~4.4 MB) of machine code, which PyInstaller then
bundles. Nuitka is a **build-time** dependency and is deliberately NOT in
`requirements.txt` — that file is installed on customers' machines by `setup.py`.

    backend\venv\Scripts\pip install nuitka

It compiles with **ziglang**, which Nuitka downloads itself (~50 MB). No Visual
Studio Build Tools needed.

### What each build actually exposes

| Build | Your source | Your bytecode | Editable? |
|---|---|---|---|
| Before any of this | **2,214 `.py` files** | — | yes, in Notepad |
| Default | none | in the PYZ archive | only via a decompiler |
| `--native` | none | **none** | no — machine code |

Verified on the `--native` build: `0` source files, `0` app modules in the PYZ,
and the `.pyd` present. It runs — it creates `finmate.db` with an 800 KB WAL,
which only happens if `app.models` and `app.database` loaded and built the schema.

### Four traps, all hit for real

**1. `datas` shipped the source.** The spec listed `backend/app` as a *data*
directory, so PyInstaller copied 2,214 `.py` files verbatim and never compiled
them. It is now imported, not copied.

**1b. The same trap, smaller, survived the fix.** `datas` still listed
`create_account.py`, `create_admin.py` and `wizard.py`, so those three shipped as
readable source in every customer copy long after `backend/app` stopped doing so.
`create_admin.py` was the one that mattered: it promotes any existing email to
admin and resets its password, and a licensed copy is meant to have **no
administrator at all** (§10). All three are already in `HIDDEN`, and `runner.py`
only ever *imports* them, so the bytecode in the archive was always enough.
`bundle/setup.py` does run them as files via `subprocess` — but that is the
**source** bundle, which carries its own copies and never uses this build.
**Check `datas` before every release: anything of ours listed there ships in the
clear.**

**2. Excluding `app` also hid its dependencies.** PyInstaller finds third-party
packages by following our imports. With `app` in `excludes`, it found none — the
build dropped from 372 MB to 118 MB, silently missing fastapi, uvicorn, pydantic,
cv2 and PIL. That fails on the customer's machine, not on ours. Hence
`NATIVE_DEPS`: with the app excluded, the runtime dependencies must be declared.
**If you add a new third-party import, add it to `NATIVE_DEPS`.**

**3. Both copies shipped at once.** Without the exclusion PyInstaller followed
`from app.main import app`, found the source on `pathex`, and bundled all 50
modules as bytecode *alongside* the compiled module — and the frozen importer
wins over `sys.path`, so the bytecode would have been what actually ran.

**4. `hiddenimports` names a package; it does not collect it.** PyInstaller
imports the name and then follows whatever that package's `__init__` imports.
`fastapi/__init__.py` never imports `fastapi.middleware.cors`, so the packaged app
died on its sixth line with `ModuleNotFoundError` — **after printing a completely
healthy banner**, which is exactly why it read as working for so long. With `app`
excluded there is nothing left to discover these by following, so `_FRAMEWORKS`
in `build_exe.py` is run through `collect_submodules()` in the spec.

`_FRAMEWORKS` deliberately omits numpy, cv2, PIL and transformers: those ship
PyInstaller hooks of their own that already collect correctly, and walking
transformers' submodule tree pulls in optional ML backends we exclude.
**If you add a third-party import, add it to `NATIVE_DEPS` — and if you import a
*submodule* of it, add the package to `_FRAMEWORKS` too.**

The warnings about `rapidocr…tensorrt`, `urllib3.contrib.emscripten` and
`onnxruntime.quantization` during the build are optional backends that are not
installed. They are expected; the build is fine.

### Where a customer's records live

A packaged copy asks on first run and remembers the answer in
`data-location.txt` beside the executable. Photos and scanned documents grow
without limit, and the folder someone unzipped into is usually Downloads on a full
C: drive; an external disk is a reasonable answer and moving afterwards is not.
`wizard.ask_first_run()` shows free space and refuses a read-only path before
anything is written.

**The first run is ONE window (E6, 24 December 2026), and it is drawn, not built
from widgets.** `wizard.ask_first_run()` asks for the password and shows the
folder together: the name and email come from the licence, the folder is already
picked, and the password is typed once and shown. It replaced two windows in a
row (`ask_location`, then `ask_account` with the password twice), which stay in
the file only as the fallback for a copy that cannot draw the new one. Things
to know before touching it:

- **It opens before the database exists**, so `runner._ask_first_run` keeps the
  answer in `runner._first_run` (memory only) and `ensure_account` makes the
  account from it later. A Mac, and a copy whose folder is already settled, get
  the same window without the folder card, from `ensure_account` itself.
- **Closing it makes nothing** (`wizard.CLOSED` → `SystemExit(0)`): no secrets,
  no folder, no account. It used to fall through to a console prompt.
- **Nothing may close or redraw the window from inside a button's own event.**
  Doing so crashed tk outright ("alloc: invalid block"), on the very click that
  finishes setup. Buttons run their command with `after_idle`, every way out
  only calls `root.quit()`, and `run()` destroys the window after the loop ends.
- **The shapes are painted with Pillow** at 4x and scaled down (tk has no
  rounded corners or smooth edges); tk places only the words and the boxes
  typed into. All sizes are the design's times the screen scale (`px`).
- **A folder that already holds records asks for no password** (the launcher's
  own `_has_records` rule is handed in as `in_use`): those records have their
  sign-in already, and a password typed there would be silently unused.
- Check it with `tools/first_run_window_check.py <work dir>` (opens the real
  window on this screen and presses its buttons; 32 checks, saves pictures),
  `tools/first_run_check.py` (the launcher's use of the answer, 20 checks) and
  `tests/test_first_run_window.py`.

**After the first sign-in comes the welcome screen (E7, 24 December 2026).**
`#/welcome` (`screens/Welcome.tsx`) is a whole window, like a sheet editor, with
three cards: web address, phone, spare copy. Things to know before touching it:

- **Nothing about it is stored.** `GET /api/welcome` (`routers/welcome.py`)
  works the steps out each time: the address from `weburl.public_url`, the phone
  from a live phone-app session (`signins.phone_apps`; a browser on a phone does
  not count), the spare copy from the user's own finished `export_bundle` audit
  row with data in it. So a removed phone or a new installation shows the step
  again by itself.
- **Done means phone + spare copy.** A connected phone settles the address
  question (home Wi-Fi only is a fair choice), so the address is not required.
  Profile's "Finish setting up" row shows until then, only for the person who
  can manage the address (`hosting.can_manage`), never on the publisher's copy.
- **It opens by itself once**, because the launcher's first address carries
  `open=welcome` (`runner.first_url`), which `handoff.ts` turns into the route.
- **It reuses the real tools, not copies**: `useFreeName` (FreeAddress.tsx),
  `usePairCode` and `pairPayload` (ConnectPhone.tsx), `ExportBundle` with
  `spare` (Profile.tsx). The QR payload is made in `pairPayload` only: E8
  changes it there.
- Check it with `tools/welcome_test_server.py <work dir>` (a throwaway new copy;
  the supplier, the copy build and this PC's firewall/start-up are stand-ins
  inside that process) and `node tools/welcome_browser_check.mjs <work dir>`
  (real Chrome, 81 checks, saves pictures; start the server fresh for each
  run), plus `tests/test_welcome.py`.
- Known limit: a licence holder who is not admin gets a spare copy of their own
  records (`scope: 'mine'`), not other household members'.

**A free address is reserved when a licence is approved, and the copy asks for
it (24-25 December 2026).** `storefront.approve_request` calls
`licences.reserve_address` (first free name from the holder's name; never
raises; `{"reserve_address": false}` skips it). The copy asks for it on its first
start, and again after a pasted key: `app/reserved_address.py` posts to the
supplier's `POST /api/licence/address/mine` with its licence, machine id and real
port. Things to know:

- **Never carry the address in the download.** The first version did
  (`hosting.json`) and it was unsafe: one download on two computers ran one
  tunnel, and a kept download took up a renamed or reused name. Only the
  supplier knows which computer, which name today, which port.
- **First computer wins.** `_address_owner` ties an unclaimed licence to the
  computer asking (`_bind_first`, one guarded UPDATE, same rule as /bind) and
  refuses any other. Personal downloads never go through /bind, so before this
  they could never claim an address. Moving computers = Reset activation.
- **Version gate.** Nothing is reserved until every desktop release on offer is
  at least `ASKS_FOR_ADDRESS_FROM` (3.50): older copies never ask, and their own
  name box would call the held name taken. Bump it if 3.50 is skipped.
- **Asked until answered.** Marker `address.asked` beside the licence after a
  yes or "nothing kept"; no marker after no answer (retries 30 s, 2 min, 10 min,
  then next start) or a refusal. `SAFENEST_NO_TUNNEL` also stops it asking, so a
  launch test never ties the real licence to this PC.
- **Welcome screen**: `/api/welcome` holds up to 4 s for the supplier's answer
  and returns `address.pending` / `address.coming`; the card shows "Checking…"
  then "Getting <name> ready" and polls every 3 s.
- Each approval costs one Cloudflare tunnel + DNS name until released.
- `bundler._carry_hosting` is still used by the admin's own "licensed copy"
  export (Licences issue screen) and read by `bundle/setup.py`; the compiled
  program ignores the file and asks instead.
- Tests: `test_reserved_address.py`, `test_free_address.py`,
  `test_personal_copy.py`; browser: `welcome_test_server.py` +
  `welcome_browser_check.mjs <dir> --kept` (fresh server). Not seen on a
  customer's computer.

**The download page no longer hands out the generic download (E1, 25 December
2026).** After a request, `/get` says the download link comes by email, already
activated, with no key to paste; `storefront.js` (v7.3-e1) no longer reveals
`#req-download`. That block is still in `index.html`, hidden and unused: the
load script fills its buttons, so removing the markup means reading that script
first. The person who asked gets an instant "We got your request" email
(`onboarding.request_received`, mail kind `request-ack`). Things to know:

- **The email goes to an address a stranger typed**, so it carries their first
  name and nothing else of theirs: no link, none of their message, nothing about
  whether that address already holds a licence. One per open request.
- **The page says "We have emailed you"**, which is only true while SMTP is set
  up on the publisher. If mail is ever switched off, change that sentence.
- Checked in a real browser on the throwaway publisher, never on the live form
  (that would create a real request and send real email):
  `tools/publisher_test_server.py <work dir>` then
  `node tools/licences_browser_check.mjs <work dir>` (52 checks: the Licences
  screen, the Approved sheet and its reserved address, the `/get` form, phone
  width, five emails pictured). Start the server fresh for each run. In that
  server the reserved address is a stand-in (`_reserve_stand_in`); Cloudflare is
  never reached.

**`ocr.read_pdf` is the only code that uses pypdf, and no test read a real PDF
until 25 December 2026.** Every other test hands the app a few bytes starting
with `%PDF` or replaces `read_pdf`, so the 6 → 7 upgrade (for CVE-2026-150312,
which had turned the GitHub security check red) passed all 745 tests while
proving nothing. `tests/test_read_pdf.py` builds real PDFs by hand and reads
them through the app's own function. Before trusting a green suite after a
dependency bump, check that something actually calls the library.

**`/connect` is the page a phone's camera will open from the QR code (E8,
24 December 2026). The QR itself is NOT a link yet.** `routers/connectpage.py`
serves the page and `/connect.js` on every copy. Things to know:

- **The order is fixed:** phone build that opens `safenest://connect` → tested
  on real phones → published → only then may `pairPayload` (ConnectPhone.tsx,
  the one place the QR is made) change from JSON to
  `https://<address>/connect#sn=1&c=…&l=…&p=…`. A phone without that build
  cannot read a link QR, and the changed QR reaches customers only in a
  desktop build.
- **The page makes no request, ever.** The one-time code is after the `#`, so
  it never reaches a server; `tests/test_connect_page.py` refuses `fetch(`,
  `XMLHttpRequest`, `.src =` and the rest in the script, and the browser check
  lists every request. Do not add analytics, an image, or a "did it work" call.
- **It never says "connected".** It cannot know. The app does the asking: a
  link only opens a screen there, never connects by itself, and never moves a
  phone that is already connected (phone repo, `lib/pair_link.dart`).
- **The page and script are Python strings**, not files: `backend/app` is
  compiled into the customer's program and a loose `.html` would not exist.
  The script is its own address because the CSP is `script-src 'self'`.
- **`sw.js` must keep `/connect` in `NEVER_CACHE`.** Handled as a navigation,
  the page would be saved as the web app's offline shell.
- Where the app comes from is this computer's own answer, never the link's:
  the publisher's APK, or the customer's licence issuer; the iPhone button
  needs `IOS_TESTFLIGHT_URL`.
- Check it with `tools/welcome_test_server.py <work dir>` running, then
  `node tools/connect_page_browser_check.mjs <work dir>` (real Chrome as an
  Android phone, an iPhone and a computer; 48 checks, saves pictures).

**"Has this copy been used yet?" is `instance.env`, not `finmate.db`.** A licensed
bundle *ships* `data/finmate.db` already made — an empty database carrying the
branding — so the original test never fired on the one kind of copy it was written
for, and a real customer install went straight past the question.
`instance.env` holds the per-installation secrets and is generated on the first
real run, which makes it the marker that distinguishes "fresh out of the zip" from
"in use".

**Choosing another folder has to take the shipped data with it.** That folder is
not empty: it holds the signed licence and the branded database, and on a copy
installed before 3.52 the vault key it was sent with. Left behind, the copy starts
with no licence (so it refuses to run) and a different vault key (so saved
passwords are unreadable) — both of which look like picking a folder broke the app.
`_carry_shipped_data()` copies rather than moves and never overwrites, and the
pointer is written only after it returns, so a failure leaves everything where it
was.

**A chosen location that is now unreachable is a hard stop, never a fresh start.**
Falling back to the default folder would create an empty database and present it as
the app, which to the owner is indistinguishable from every record they have ever
kept being deleted. `resolve_data_dir()` names the drive and the folder, says the
old records are untouched, and exits.

**Nothing before `prepare_environment()` may import `app`.** The secrets do not
exist yet, so `config.py` raises **SystemExit** — which `except Exception` does not
catch. The drive-not-connected message called `brand()`, and the config validation
error replaced it entirely; on the first-run path the same call would have killed
the launch outright. Hence `early_brand()`, which reads the executable's own name
and imports nothing. Verified on a real build: the message now appears verbatim,
correctly branded, and no database is created.

### Never ship without launching the executable

Every check in the table below is static inspection of the zip, and the crash
above passed all of them. The build printed its banner, created `finmate.db` with
a WAL, and *then* died — so "the database was created" was taken as proof it ran.
It was not. Before any release: build a licensed copy, seed an account, run the
`.exe`, and drive it over HTTP. Doing that the first time found the crash
immediately.

### What this does not do

It is not encryption, and nothing that runs on someone else's machine can be.

Docstrings and string literals survive as data in the binary — true of any native
binary; `strings` works on C too. `--python-flag=no_docstrings` would remove them
but produces a module that dies at import on Python 3.13 with
*"SystemError: bad argument to internal function"*, so it is not used.

What it does achieve: the licence gate is machine code. It cannot be opened in an
editor and deleted, which was the actual exposure.

### One machine, both platforms

**Compiling** must happen on the matching system — PyInstaller freezes the
interpreter it runs under, and nothing changes that. **Issuing** does not. The two
were conflated, so a Windows machine refused to produce a Mac copy even when Mac
binaries were available to it.

`dist-app/<platform>/<APP_DIR_NAME>` holds a build per platform, and
`compiled_dir(platform)` picks the right one. `dist-app/App` stays the host
platform's build so every existing script and path keeps working.

So: compile the Mac build once per release — on a Mac, or with
`.github/workflows/build-mac.yml` on GitHub's macOS runners, which needs **no
secrets** because the signing key signs licences and release manifests, not the
app. After that one laptop issues both, from one copy of the source, with the
licences and the signing key never leaving it.

### Carrying the Mac build back — `Get Mac Build.bat`

**The workflow starts itself whenever `VERSION` changes.** It used to run only on
a tag, and this repo has never had one, so a version bump built the Windows half
and silently left the Mac half on the previous release — visible nowhere until it
reached a customer.

Then double-click **`Get Mac Build.bat`** (or
`python packaging/fetch_mac_build.py`). It waits out a build still in progress,
because the natural moment to run it is straight after pushing the bump and taking
the newest *finished* run then would fetch the release before — the same mismatch,
arrived at by being helpful.

It **refuses** an archive whose version differs from `VERSION` (`--any-version`
overrides), and refuses one with **zero symlinks**: a flattened `Python.framework`
looks perfectly healthy here and dies on the customer's Mac with a message naming
none of this. The tar is never unpacked on the way through — Windows cannot
represent those links.

Needs `GITHUB_TOKEN` in `backend/.env` (fine-grained, one repository, Actions
read-only). Deliberately **not** a `config.py` setting: the app has no business
holding a credential for the publisher's source repository, and a setting it never
loads is one no endpoint can ever return. `.env` is in `bundler.SKIP_FILES`, so it
never travels — like the signing key beside it.

Once per *release*, not per customer: every Mac copy is built from that one file.

`ready_platforms()` is what the screen asks — which builds are *present*, not what
this machine can compile. It accepts the Mac **tarball** as well as an unpacked
folder, because that is what `build_licensed()` accepts; asking only
`compiled_available()` greyed out a button for a copy that would have built fine. Verified by standing in a Mac-shaped build and issuing
both from Windows: the Mac bundle carries no `.exe`, its executable is unsuffixed
and is the Mac binary; the Windows one is a `.exe` and is the Windows binary.

### The Mac copy signed by Apple: signed, not wired

**State, 1 January 2027: version 3.50 is signed and Apple accepted it. It is
kept in `releases/mac-signed/3.50/` and handed out at
`/api/public/download?platform=mac&format=dmg`. No page links to that address,
so customers do not get it yet, and nobody has opened it on a real Mac.** Run
`53099616543` in `safenest-mobile`
(commit `cdce15d`) took under eight minutes: 242 program files signed with the
hardened runtime, the program started on the runner and was still running 25
seconds later (its pages were not opened), Apple said
Accepted with no notes for the app and for the disk image, and Gatekeeper
answered "Notarized Developer ID" for both. Keep this paragraph to the newest
signed version.

**Tried like a customer on GitHub's Mac, 1 January 2027 (run `53109944763`,
`safenest-mobile` commit `a751422`, workflow `try-mac.yml`, script
`mac-sign/try.sh`).** The disk image was downloaded from the public `format=dmg`
address, given Safari's quarantine mark, opened, and the app copied to
Applications: macOS accepted both as "Notarized Developer ID". The app started,
showed its first-run window (a picture of it was taken), and after the test
wrote one account into its records it answered on port 8080: `/api/health` 200,
first page 200. It made `data/finmate.db`, `instance.env` and `licence.json`,
and no `licence.key`. Two things the earlier runs taught: on first start the
app waits at that window for a person and serves no pages until an account
exists, and its records are in `~/Library/Application Support/SafeNest/data/`,
one folder deeper than the test first looked. Still not done: a person
double-clicking it on a real Mac, signing in, and pasting a licence key. Run
the test again with "Run workflow" on `try-mac.yml`; it changes nothing.

**Given to Mac customers from 1 January 2027 (owner: "publish new signed
copy"; commit `78bf619`).** While a signed copy is kept for the current Mac
version, `/api/public/my-copy/<token>/mac` opens a page, not a download:
`?file=dmg` is the signed disk image, and the page shows the customer's licence
key (`License.token`) with a Copy button (`/copy-key.js`, a file because of the
CSP) to paste once in the app's Activation screen. `?file=inside` still gives
the unsigned copy with the licence inside. With no signed copy for the version,
or no stored key, the link behaves as before, so **a new Mac release falls back
to the unsigned copy until a signing run is fetched for it**. `ready_email` and
`request_received` stop saying "no key to type" to a Mac customer while this is
so (`onboarding.mac_is_signed`). Tests: `test_mac_signed_download.py`. Not seen:
a real customer using the page; the paste step on a real Mac. Also learnt that
day: after the PC restarts, the API runs from the SYSTEM task and
`restart_timed.ps1` cannot stop it ("Access is denied"); start
`Restart App API.bat` and the owner presses Yes. And a `.js` address asked for
before it exists is answered 404 from Cloudflare's cache for a few minutes.

**Written for desktop 3.51, not built (1 January 2027, commits `4c3a4ef` and
the one after).** (1) One press instead of a paste: from version 3.51 the Mac
page's step 3 is a button to `http://127.0.0.1:8080/#licence=<key>`, and
`Activation.tsx` tries a key handed that way once (`_ONE_PRESS_FROM` in
`routers/storefront.py`; the key to paste stays under it, for a copy on another
port). (2) An update that keeps Apple's seal: a sealed copy
(`updates.apple_sealed`, read from `codesign`) sends `seal=apple` with its
update check; `routers/releases.py` then offers only the kept
`*-mac-signed.tar.gz` under a manifest signed on the spot, or says "not ready
yet"; the swap (`_sealed_swap_body`) puts the bundle in untouched, checks the
seal, and puts the old copy back if it does not hold. Tests:
`test_sealed_update.py`. **None of this has run on a Mac.** Two limits: a
signed 3.50 copy does not know the word, so its first in-app update to 3.51 is
the old ad-hoc one and loses the seal (it still opens); and the server half is
live only after the next API restart.

**Published 1 January 2027 (owner: "publish"): desktop 3.51 for Windows and Mac (release rows 12 and 11, `release-to-all` done, announced to 1), Android 2.0.17 build 292 in both spots (`releases/SafeNest-android.apk`, `mobile/`), iOS build 291 on TestFlight. `publish_android_build.py --tag` picked the `security` run of the tag, which has no artifact, so the APK was placed by hand. Mac 3.51 was signed the same day (owner: "sign"; safenest-mobile `625ea2f`, run `53123780649`), fetched into `releases/mac-signed/3.51`, and tried on GitHub's Mac (run `53125817983`: accepted as Notarized Developer ID, started, pages answered). Mac links now give the signed 3.51 page with the Activate button; the press itself has not been tried on a Mac.** As built: Desktop 3.51
(`d8f2657`): Windows in `dist-app/App` (started once from a copy on port 8137:
health 200, first page 200, the `#licence=` code is in its bundle), Mac in
`dist-app/mac/mac-app.tar.gz` (CI run `53120063439`, fetched with
`--any-version` because only the never-commit storefront files differed). Phone
2.0.17: iOS build 291 on TestFlight, Android build 292 kept at
`dist-app/android/SafeNest-android-2.0.17.apk` (not yet at
`releases/SafeNest-android.apk`). Publishing 3.51 for Mac sends Mac customers
back to the unsigned copy until a signing run for 3.51 is fetched, so ask for
"sign" straight after "publish". The server half of the sealed update is live
only after an API restart (owner presses Yes on `Restart App API.bat`).

**The videos moved to the end of the home page (1 January 2027, owner's pick:
design E, "at last section").** The "watch" card under the first section is
gone. `#watch` is now the last section before the closing band: two colourful
cards, the advert (orange, between the `if:video-home` marks) and the how-to
video (green, between `if:video-guide` marks), then Start free and the guide
link. Same `.vid` block and `storefront-video.js`, so plays are still counted.
With both switches off the section keeps its heading and links only. The page
before it is `index-before-videolast-20270101.html`. Looked at as a picture at
desktop and phone width from a copy of the file; not looked at on the live
address, because opening `/get` counts a visit.

The owner made a "Developer ID Application" certificate that day (team
`P57Y6ND67Y`, ends **31 January 2028**). Its key, the request file, the
certificate and a README with the renewal steps are in
`C:\Users\Pro-TEAM\.safenest-signing\mac`, with a copy in
`D:\SafeNest signing backup\mac`. Never print or commit the key, never make a
second one, and never cancel ("revoke") a certificate: Apple then refuses to
open every app that was signed with it. Only the Account Holder can make the
next certificate; it is made from the SAME request file.

**The signing runs in the PHONE repository, `safenest-mobile`**
(`.github/workflows/sign-mac.yml` and `mac-sign/`), not here. Apple's check
("notarisation") needs an Apple ID and an app password, and both were already
secrets there for the iPhone build, so the owner did not have to make another.
The certificate is stored beside them (`MAC_CERT_P12_BASE64`,
`MAC_CERT_PASSWORD`, made by `mac-sign/store_secrets.py` from the folder
above).

**It compiles nothing.** The job downloads the Mac copy the website serves
(`/api/public/download?platform=mac`), refuses it unless its sha256 is the one
in `mac-sign/request.json`, signs it, has Apple check it, and hands back a
`.dmg` and a `.tar.gz` as the artifact `mac-signed`, kept two days. To sign a
later version: edit `request.json` and push, with the owner's go-ahead first
(the run uses the Apple account). `mac-sign/README.md` has the rest, including
what a green run proves.

**`python packaging/fetch_mac_signed.py` brings it back** into
`releases/mac-signed/<version>/` and checks it on this PC first. That folder is
ignored by git. **Keeping a copy there makes its disk image downloadable:**
`app/mac_signed.py` serves the `.dmg` of the current Mac version at
`/api/public/download?platform=mac&format=dmg`, after checking it once more
against the `SHA256SUMS.txt` beside it (`test_mac_signed_download.py`). Nothing
else in the folder is served. It is deliberately not in `dist-app/`, which
`build_exe.py --clean` empties, because a signed copy costs a signing run to
make again. A Windows machine cannot judge a signature, so it checks what
it can: the files are the ones the job made; they were signed from the Mac copy
in `releases/`; and inside the app **nothing changed but the signatures** —
every other file byte for byte, the code of each of the 242 program files (the
part between its load commands and its signature), `licence.json` there and no
`licence.key`, Apple's ticket inside, Apple's two logs saying Accepted. It
refuses to keep a copy that fails any of these and leaves the files in
`.incoming` to look at; `--again` then re-checks them without fetching 330 MB a
second time. `test_fetch_mac_signed.py` has a case for each rule. One case came
from the first real copy, which the checker refused wrongly: the Mac's tar lists
every folder as an entry of its own, the archive made on this PC lists
`seed-data` only through the file inside it, and that difference is not a
change. The token is git's own for github.com, not the one in `backend/.env`,
which cannot see the phone repository.

Three facts it rests on, each measured on the 3.50 copy:

- **A signed copy is ONE app for everybody.** `bundler._mac_from_tar` edits
  `Info.plist` and puts the customer's licence inside the bundle, and either
  breaks Apple's seal. So what is signed is the generic website copy
  (`build_mac_release`): it carries only `licence.json`, starts blocked, and
  the customer pastes the licence key on the screen that exists.
- **`version.txt` sat as a plain file in `Contents/MacOS` and
  `Contents/Frameworks`.** macOS treats everything there as code, and keeps
  the signature of a file that is not a program in extended attributes, which
  an archive loses on the way to the customer. The job moves both onto the
  `Contents/Resources/version.txt` that already exists and leaves symlinks.
  A later build could write it to Resources only (`build_exe.py`, where it
  writes `version.txt`); check what reads it first (`updates.py`, `runner.py`,
  `fetch_mac_build.py`).
- **The "TO ENABLE" comment above "Sign ad-hoc" in `build-mac.yml` is out of
  date**: it describes signing inside the Mac build, with secrets in this
  repository. Do not edit it just to correct it. A push that changes
  `build-mac.yml` starts a Mac build. Correct it with the next desktop build.

**Customers still get the unsigned copy, and the website's own Mac download is
not where they get it.** The storefront's download block (`#req-download`) has
been hidden since E1. A Mac customer downloads from the personal link in the
approval email (`/api/public/my-copy/<token>/mac`): the unsigned tar with their
licence inside. So the signed link reaches a customer only when somebody gives
it to them. This was found on 1 January 2027, AFTER the owner had been asked to
approve "the website's Mac download" as the smallest step. Read `storefront.js`
and the email before naming a step.

What has to change before customers get the signed copy, each waiting for the
owner's word:

- **The personal Mac download.** A signed copy cannot carry a licence (one app
  for everybody), so a Mac customer would get the signed disk image and paste
  the licence key once. There is no way round the paste for 3.50: that app
  finds a licence only in its own `seed-data` or in
  `~/Library/Application Support/<name>/licence.key` (`runner.py`; the
  activation screen writes the pasted key there), and only a Terminal line or
  another signed program could put a file there for the customer. The website
  and the email say "no key to paste" today; for a Mac that sentence would
  change.
  A later desktop version could fetch its own licence from a short code, which
  needs a desktop build and a new signing run.
- **The updater's swap script** in `updates.py`, whose two
  `codesign --force --deep` lines re-sign ad hoc and strip Apple's seal. A
  customer on signed 3.50 who updates ends with an ad-hoc signed app, like
  every updated copy today (reasoned from the script, not tried).
- **The hidden storefront block and `/install-mac.sh`** still describe the
  Terminal line. `/api/public/download?platform=mac` without `format` must keep
  returning the unsigned tar: `/install-mac.sh` unpacks a tar, and the signing
  job fetches the original from that address and checks its hash.

The executable's suffix is chosen by the **target** platform, not by `os.name`.
Building a Mac copy on Windows looked for `App.exe` and renamed it to
`SafeNest.exe`, inside a bundle whose launcher expects a Unix executable.

### macOS symlinks: the trap that reaches the customer, not you

`Python.framework` is built from symlinks — `Python` → `Versions/Current/Python`,
`Versions/Current` → `3.13` — and the **code signature seals that structure**.
Flatten them and macOS refuses to load the interpreter at all:

    code signature ... not valid for use in process:
    library load disallowed by system policy

Nothing on the build side notices. The folder looks right, zips, sends, and dies
on the customer's Mac with a message that names none of this. It happened: a
customer received four identical 6.7 MB Pythons where there should have been one
file and three links.

**`shutil.copytree` dereferences by default.** That is where they were lost —
in `build_exe.py`'s per-platform copy, *on the Mac*, before anything was packed.
`symlinks=True` is not optional there.

**A zip cannot carry them either**, nor can a Windows filesystem. So the Mac build
travels as a **tar.gz** made on the Mac, and `bundler._mac_from_tar()` copies
entries from it straight into the customer's archive — symlink members are
re-added as symlinks and never materialised on a filesystem that cannot represent
them. `build_licensed` refuses a Mac copy on Windows unless that tarball is
present, rather than producing another broken bundle.

**CI fails the build when the archive contains no symlinks.** A count of zero is
not a warning; it is the whole defect, and the only other place it shows up is a
customer's machine. A healthy archive has ~116 of them, and is ~45 MB smaller than
the flattened one because the duplicates are gone.

### A copy can only be compiled on the system it is for

PyInstaller freezes the interpreter it runs under. There is no cross-compiling and
no flag that changes it, so **a Mac executable must be compiled on a Mac**.

`build_licensed()` did not check this. Asking for a Mac copy on Windows copied
`dist-app/App` — the Windows build — into a Mac-named folder, renamed nothing
that mattered, and zipped it. The result looks completely right: correct folder
name, correct licence, correct branding, `README.txt`, `THIRD-PARTY-NOTICES.txt`.
Inside is `SafeNest.exe`, a Windows binary, and a Mac cannot start it. Found in a
real bundle already sitting on the Desktop, extracted and ready to send.

It now refuses, naming the machine the build has to happen on. The Licences screen
also disables the button and says so **before** the build, because a bundle that
fails this way gives no sign until it reaches the customer. `/api/system/export`
reports `compiled_platform` for that.

To ship for Mac: copy the project to a Mac, `python packaging/build_exe.py
--native` there, and issue the copy from that machine. The licence itself is
platform-independent — the same signed token works on either.

### Issuing a copy to a customer

```
1. python packaging/build_exe.py --native       (once per release, per OS)
2. Licences → issue a licence → build for it
3. Send them the .zip
```

Step 2 calls `bundler.build_licensed()`, **not** `bundler.build()`. The routing is
in `system.py`: any build with a `licence_token` takes the compiled path. The
source bundle is for moving your OWN installation between your OWN machines.

`build_licensed()` copies `dist-app/App`, renames the executable to the app's
current name, then writes the `data/` folder the packaged runner already knows how
to read: an empty database, the branding and their signed licence. It always
produces a zip — one file to send, and on a Mac the zip is the only way the
executable arrives with its executable bit intact.

**A customer copy carries no vault key.** It used to carry a vault key and
push keys made on this computer (`data/carried-secrets.env`). The vault key seals
the passwords a family saves, so one made here was a key this computer, and every
backup of it, could still hold. The copy now makes its vault key, session keys and
push keys itself on its first start (`runner.instance_secrets`,
`bundle/setup.py new_push_pair`, `app/vapid_keys.py`). `carried-secrets.env` still
wins where it exists: records moved from another computer were sealed with the key
in it, and a copy installed before 3.52 has used its key ever since. A copy of a
release before 3.52 still gets push keys made here (`bundler._carry_push_keys`),
because its launcher cannot make them; they open nothing without each browser's
subscription, which lives only in the customer's database. Pinned by
`tests/test_copy_makes_its_own_keys.py` and a real personal-copy build in
`tests/test_personal_copy.py`.

**It refuses rather than falling back.** With no compiled build present it raises
with the exact command to run. A silent fallback to the source bundle would be the
one failure nobody notices until the code is already in someone else's hands.

Verified on a real copy for `L-32968114` (153 MB zip):

| Check | Result |
|---|---|
| Readable `.py` of ours | **0** |
| Our modules as bytecode | **0** |
| Compiled `app.*.pyd` present | yes |
| Publisher signing key / vault key / `.env` | **absent** |
| Database | 31 tables, **only** the branding row |
| Their own licence + fresh vault key | present (no key from 3.52: the copy makes its own) |
| Executable named | `SafeNest.exe` |
| `THIRD-PARTY-NOTICES.txt` | present, 57 packages |

And driven as a running program (15 checks, all passing): the SPA is served with
the branded `<title>`, login works, the account is `role=user`, the licence reads
`OK` with 28 days left, an expense round-trips, a vault item encrypts and reveals
with the copy's own carried key, an unauthenticated call is 401, and the customer
gets 403 on the admin API. Tampering with `licence.key` and restarting returns
**402** on reads *and* writes, with the message correctly branded.

The 2,168 readable `.py` files still in the zip are all `transformers` (2,157) and
`cv2` (11) — those packages ship their own source, which is theirs to ship. Count
by owning folder rather than in total, or the number looks alarming and means
nothing.

### Third-party notices

`packaging/notices.py` writes `THIRD-PARTY-NOTICES.txt` beside the executable at
build time, and `copytree` carries it into every customer bundle. It reads the
**build output**, not `requirements.txt`: requirements say what we asked for, the
build says what the customer actually received, transitive packages included.

Two things it has to work around, both of which silently lost real obligations:

- **PyInstaller only copies `.dist-info` when something reads it at runtime.** The
  heavyweights — onnxruntime, sqlalchemy, bcrypt, cv2, transformers — arrive as
  bare folders with no metadata, and they are exactly the Apache-2.0 ones whose
  notices must travel. `_from_environment()` looks them up in the build venv.
- **Some packages leave no folder at all** (requests is one; its source lives
  entirely in the archive). Hence `collect(extra=...)`, which `build_exe.py` feeds
  `NATIVE_DEPS`.

Testing the folder for an `__init__.py` looks like the obvious guard and is wrong —
PyInstaller moves the source into the archive and leaves only binaries, so those
folders look empty of Python. That check alone cost 35 of the 57 packages.

---

## 12. Things that are easy to get wrong

- **`/api/health` does not touch the database.** The app can report healthy while
  every login fails. When sign-in breaks, check MySQL on 3307 first.
- **Cloudflare rewrites `no-cache` to `max-age=14400` on `/sw.js`**, pinning
  devices to an old build for four hours. `swUrl.ts` carries `?v=N` — bump it when
  `public/sw.js` changes. The real fix is Cloudflare → Caching → Browser Cache TTL
  → "Respect Existing Headers".
- **The service worker is registered from one place** (`swUrl.ts`). Registering a
  bare `/sw.js` elsewhere creates a *second* worker fighting over one scope.
- **`navigator.serviceWorker.ready` never settles when nothing is registered.** It
  is a wait, not a check. `enable()` and `disable()` awaited it directly, so the
  Daily reminder switch could be pressed and simply sit there — no error, no
  toast, no movement, because the promise was pending and always would be. Both
  now go through `readyRegistration()`, which registers on demand and rejects
  after 10s.
- **Push needs a secure origin, and the LAN address is not one.** The app tells
  people to open `http://192.168.x.x:8080` on their phone; browsers withhold the
  push APIs there, and the old message blamed the *browser*. `blockedReason()`
  checks `window.isSecureContext` first and names the real cause.
- **`int(x or 30)` is a trap** — `0` is falsy, so a zero-day licence silently
  became 30 days. See `licences.py::_days()`.
- **CLIP cosine scores are not comparable across queries.** Nonsense text can
  outscore a real word. There is no usable threshold; content search is disabled
  below 50 photos (`CLIP_MIN_LIBRARY`).
- **OCR emits one line per text *box*, not per printed line.** `ocr.py` uses a
  look-ahead window instead of assuming layout.
- **A "failed" flag has to be *read*, not just set.** `ocr._get()` recorded
  `_failed = True` and never consulted it, so every document and every indexer
  pass rebuilt the engine, failed identically, and printed again — a customer's
  console scrolling past itself every two seconds. One attempt, one message, and
  `available()` goes false so nothing keeps queueing work that cannot run.
- **A client's dropdown must offer values the ENUM accepts.** Several columns are
  MySQL ENUMs — `todos.priority` is `(low,medium,high)`, `todos.status` is
  `(pending,done)`, `insurance.frequency` is `half_yearly` with an underscore,
  `credit_cards.status` is `(paid,unpaid)`. The phone app's field table was
  written from memory and got four of them wrong; each looked fine in the form
  and was refused by the database on save. `SELECT column_type FROM
  information_schema.columns WHERE data_type='enum'` before writing one, and note
  that SQLite does not enforce them — so a customer copy accepts what this
  installation rejects. `safenest-mobile/test/record_form_test.dart` pins them.
- **A field a router does not list is silently dropped, not refused.** Every
  record router filters the body through its own `FIELDS` (or `CONFIG[...]
  ["fields"]` in `resources.py`). Anything else is ignored without an error, so a
  form offering it looks like it saved and the value is simply gone. `cards.py`
  accepts neither `statement_amount` nor `status`, and the phone offered both.
  Nothing in the product writes `statement_amount` at all.
- **`paid_this_month` is what says a card or a loan is paid.** Not `is_paid`, not
  `paid` — neither is a field of anything, and a client reading them shows
  "unpaid" for ever however often the button is pressed. The state lives in
  `CardPayment` / `LoanPayment` rows keyed by period, not on the card itself.
- **Reminders carry a `due_time`, and it is a `VARCHAR(5)` holding "HH:MM".**
  Every other date here goes through `FlexDate` because MySQL and SQLite
  disagree; a short string agrees with both and compares to the current minute
  exactly. `scheduler.run_reminders()` rings it — today's only, `now >= target`
  so a PC asleep at 18:30 still fires once when it wakes, and `notified_on`
  stops it firing again every minute for the rest of the evening. Editing the
  time or reopening the reminder clears `notified_on`, or the alarm you just set
  stays silent. An unreadable time is refused by the router rather than stored:
  a reminder that sits in the list looking set and never arrives is worse than
  one that was never accepted.
- **`scheduler.start()` no longer requires push to be configured.** It used to
  return early without VAPID keys, so on those installations the whole thread
  never ran. `push.notify()` writes the in-app row before it tries any device, so
  a timed reminder reaches the bell either way; only the daily digest half is
  still gated.
- **Native DLLs in a subfolder need their directory registered.**
  `onnxruntime_pybind11_state.pyd` lives in `_internal/onnxruntime/capi/` and
  needs the Microsoft C++ runtime, which PyInstaller puts in `_internal/`. Since
  Python 3.8 an extension module's dependencies are no longer resolved via PATH,
  so an unregistered folder is simply not searched, and the whole of onnxruntime
  dies with *"DLL load failed … A dynamic link library (DLL) initialization
  routine failed"* — taking OCR, face matching and photo search with it. Two
  belts: `runner.py::_register_dll_dirs()` calls `os.add_dll_directory()` for
  both folders, and `build_exe.py::mirror_msvc_runtime()` copies the runtime
  beside onnxruntime's own DLLs after the build. Seen on a customer's Windows 10
  machine and never on the build machine, which is what a search-path difference
  looks like from outside.
- **Table names are not what you would guess, and three cost real time.**
  The activity table is **`audit_logs`**, not `activity_log`. Push tokens live
  in **`push_subscriptions`** (with a `kind` of `web` or `fcm`) — **`device_tokens`
  is something else entirely**, the Shortcuts upload credential that reaches one
  endpoint and nothing else. Reminders key on **`due_date`**, not `remind_date`.
  Read `information_schema` before writing a throwaway query; guessing costs a
  round trip each time.
- **`content_hash` is not the hash of what the phone sent.** It is taken after
  re-encoding and stripping metadata, deliberately, so a photo and its shared
  copy collide — which is what the duplicate finder wants and what a phone
  cannot reproduce without doing the same decode. **`source_hash` is the raw
  bytes**, and it exists so `POST /api/gallery/have` can answer "which of these
  do you already hold?" before a backup sends a library the server already has.
  Backfilled from the stored originals: exact for JPEG and video (the file on
  disk IS what was sent), never matching for HEIC (the stored file is a
  re-encode). That asymmetry is safe in one direction only — a wrong
  `source_hash` costs a needless upload and can never cause a photo to be
  SKIPPED, because a match means identical bytes.
- **`/api/gallery/have` must exclude trashed rows.** Reporting a photo in the
  bin as held would have the phone skip it for ever, and it would be gone from
  both places.
- **Text search matches a person's NAME, and the clustering names nobody.** It
  calls them "Person 3", "Person 12". So "search by person" was reachable only
  for faces somebody had already named — on this installation, none of the six.
  `?person=<id>` on the gallery index exists so a face can be tapped instead,
  and it composes with the date grouping and the other filters where
  `/api/people/{id}/photos` cannot.
- **The API runs as a SYSTEM scheduled task and cannot be restarted without
  elevation.** `schtasks /end /tn AppAPI` from an ordinary prompt answers
  "Access is denied". Double-click **`Restart App API.bat`**, which self-elevates.
  To test new code without that, start a second uvicorn on another port against
  the same database — and **kill any old one first**: a stale process on the
  test port answers `/api/health` perfectly while serving code from an hour ago,
  which reads exactly like a route that failed to register.
- **A migration entry keys on a COLUMN existing.** Adding an index that way —
  `("gallery_photos", "source_hash_idx", "ALTER TABLE ... ADD INDEX ...")` —
  re-runs on every single startup, because no column of that name ever appears.
- **`sync_ops` is what stops the phone creating a record twice, and the records
  themselves cannot do that job.** A phone that saved something while this
  machine was asleep replays it later, and cannot tell "it never arrived" from
  "it arrived and I missed the reply" — so it retries. Asking "does a record
  like this exist?" gets it wrong both ways: two identical expenses on one day
  is an ordinary thing to enter twice. So the phone mints a uuid per operation
  and `sync_ops` remembers the honoured ones. **One table for every module** on
  purpose — a `client_uuid` column on nine tables is nine migrations across two
  dialects to keep in step forever, and v7 in §6 is what happens when one is
  missed. `routers/sync.py::replay` writes the uuid BEFORE the handler runs so
  the handler's own commit carries both; written after, a crash between them
  leaves a record nothing marks as accepted. Verified by `backend/verify_sync.py`
  against a running server — 35 checks, including that replaying a create leaves
  exactly one record, and that **vault is refused**.
- **A media URL from this server is RELATIVE, and a phone cannot resolve one.**
  `media_url()` mints `/api/gallery/media/<variant>/<name>?t=<signature>`, which
  is right for the web app — same origin — and useless to Flutter, where
  `Image.network` simply fails. The phone's faces strip passed `cover_url`
  straight through and every face fell to its errorBuilder, so the top of the
  gallery was a row of grey silhouettes. It read as "face detection is broken"
  when every face had been found and the pictures were merely never fetched.
  The rule was written out in four widgets already; the fifth forgot it. It is
  now one function, `absoluteMedia()` in `photo_tile.dart`. **Any new field
  carrying a media URL to a client that is not same-origin has to go through
  it.**
- **The phone talks to whatever server version the owner is running, so it must
  not depend on a new endpoint or parameter.** `album_id` was added to the
  upload and the phone was written to use it. FastAPI ignores a query parameter
  no argument claims, so against an older installation the photos uploaded
  perfectly and the album stayed empty — no error anywhere, on either side.
  Reported off a real phone: two photos sent, both visible in the gallery, the
  album still reading "0 photos". The app now attaches them itself through
  `/albums/{id}/photos`, which has existed as long as albums have. **A server
  feature and a phone release do not ship together; assume the far end is
  older, and fall back to what has always been there.** (There is more than one
  installation in this household, which is how this surfaced at all.)
- **`uuid.getnode()` is not a stable machine id, and the warning it powered was
  the alarming kind.** `hosts.fingerprint()` deliberately excludes the hostname
  and IP because those change on their own — but it is built on
  `uuid.getnode()`, which returns the MAC of *an* adapter, and a laptop moving
  between Wi-Fi, Ethernet or a VPN hands back a different one. The same machine
  then registers twice and Profile announces "SafeNest has run on more than one
  computer… two will answer from two different sets of records". That tells
  somebody their records are SPLIT when they are not, which is far worse than a
  cosmetic bug. Seen on the publisher's own box: two rows, both `PTS-048`,
  differing only in a local IP that had changed between them. `record()` now
  falls back to matching hostname + platform + **data_dir** and adopts the new
  fingerprint. Matching the data directory is the part that matters — two copies
  on ONE machine really are two installations and must still be reported, which
  is the whole point of the warning.
- **A flag read once at mount can never be corrected, and `navigator.onLine` is
  the one that bites.** The connection banner took its `offline` state from
  `navigator.onLine` at page load and cleared it ONLY on the browser's `online`
  event — which does not reliably arrive after a laptop sleeps or a network
  changes. Once stuck, it stayed stuck: `probe()` reset a different flag, so
  **Retry did nothing**, and the auto-retry loop had `if (!down || offline)
  return`, so it gave up entirely in exactly the state that needed it most. The
  result was "No internet connection" shown over an app talking to
  `127.0.0.1`, on a Mac whose other browser tabs were online throughout, and no
  way to clear it but reloading the page. **A reply is proof and outranks any
  flag**: a successful ping now clears both, and the loop keeps running. When
  something says it cannot reach the network, check what would ever change its
  mind.
- **Limits that a person cannot raise need a reason, not just a number.**
  Documents were capped at 25 MB, hard-coded, and the refusal said only "max
  25 MB" — on a product whose whole argument is that these are your files on
  your own computer. A scanned passport passes it without trying. It is
  `settings.document_max_mb` now (default 500) and the message quotes the real
  limit, so raising it is an .env line rather than a new build.
- **`.btn.primary` does not exist in the CSS.** `.btn` is already the filled style;
  `.btn.ghost` is the quiet one.
- **`tk.Button` ignores `bg` on macOS** — the installer uses a drawn `Btn`
  (Frame + Label) because a purple button rendered as invisible white-on-grey.
- **Batch files**: nested `if` blocks break `%VAR%` expansion, and `%SystemRoot%`
  left unexpanded drops System32 from PATH. Use `goto` and `call set`.
- Times are **IST everywhere** via `ist.py`. Do not introduce `datetime.now()`.
- **`bundler.TEMPLATES` is the list of supported platforms**, and `system.py` reads
  it to answer `/api/system/export`. It replaced a constant called `PLATFORMS`;
  removing that without updating `system.py` and `make_bundle.py` produced a 500
  that the endpoint sweep caught. If you rename a module-level constant in
  `bundler.py`, grep the repo for it.
- **`dist-app/` and `build-app/` are stale packaged copies**, not source. Editing
  them does nothing. They are gitignored.

---

## 13. Verifying a change

```bash
# Frontend — tsc -b is stricter than --noEmit and catches things it misses
cd frontend && npm run build

# Backend
cd backend && venv\Scripts\python.exe -m compileall -q app
venv\Scripts\python.exe -c "import app.main"
```

There is no test suite in the repo. Verification is done with throwaway scripts
that drive the real running server. Useful patterns:

- **Endpoint sweep** — read `/openapi.json`, GET every path with an admin token,
  flag anything `>= 500`. Last run: 49 ok, **0 crashes**.
- **Licence gate** — start a *second* uvicorn on another port with its own SQLite
  database and only the public key, then drive it over HTTP through every state.
  A middleware test that mocks the middleware proves nothing.
- **Auth boundary** — every protected route must be 401 without a token;
  `/api/branding` is the only public one.

Mint an admin token for testing:
```python
from app.database import SessionLocal
from app.models import User
from app.security import create_token
s = SessionLocal(); admin = s.query(User).filter(User.role == "admin").first()
H = {"Authorization": f"Bearer {create_token(admin)}"}
```

**Always clean up test data.** Broadcasts, receipts and licences are real records
the operator sees.

---

## 14. Current state (17 September 2026)

> **Read this section first if you are new to this machine.** It is the handover:
> what is running, what changed, what is still owed, and the traps that cost time.
> Everything below the "Earlier runs" heading is history and can be skimmed.

### 14.0 The 60-second picture

| | |
|---|---|
| Website | `https://safenesthub.in` (and `www.`) |
| App | `https://app.safenesthub.in` — sign in here |
| Machine | `DESKTOP-6KK3ELO`, rebuilt from scratch 16 Sep 2026 |
| Desktop release | **3.42**, Windows **and** Mac, published and downloadable |
| Repos | `iamRaghudarshan/safenest`, `/ai-bit`, `/safenest-mobile` — all **public** |
| Secrets | `D:\AI PRO\SafeNest-Setup-and-Credentials.md` — **outside every repo, never commit it** |

**Both domains matter.** `safenest.raghudarshan.online` is the OLD address, still
live on the OLD machine, and must keep answering until §6 is cleared. Retiring it
early strands customers — it has already happened once.

**No secrets in this file or any CLAUDE.md.** All three repositories are public.
Credentials, keys and tokens live only in the setup document above and in
`backend/.env`, both gitignored and neither ever committed.

### 14.1 Why this machine was rebuilt

A whole-of-D: drive copy in Sep 2026 completed partially: some folders arrived
intact, others got their top layer of files and empty subfolders. It was not a
disk fault. The clearest tell was `.git` — the index survived while
`.git/objects` did not, so git reported every tracked file as deleted and could
restore none of it.

Destroyed and since restored from GitHub: this repo, `D:\AI TUBE` (ai-bit),
`D:\AI PRO\safenest-mobile`. Also destroyed: **the Flutter SDK** at `D:\flutter`
(3.2 MB of a ~2 GB install), replaced with a clean 3.47.4; the remains are parked
at `D:\flutter.broken-20260916`.

**If you ever re-copy this drive, use robocopy, not Explorer** — it logs what it
skips and handles paths over 260 characters, which is what kills `node_modules`
and `venv` every time:

```
robocopy "<source>" "<dest>" /E /Z /R:1 /W:1 /XJ /LOG:D:\copy.log /TEE
```

**Before any `git reset --hard` on a gutted checkout**, hash-compare every
surviving file against the remote first (`git ls-tree -r origin/main` for blob
hashes vs `git hash-object` locally). `reset --hard` does not delete *untracked*
files, so generated leftovers are safe — check whether a file is in the index
before worrying about it.

### 14.2 What is running here

| Name | Kind | What it runs |
|---|---|---|
| `AppMySQL` | Windows service | mysqld on **port 3307** |
| `AppAPI` | SYSTEM scheduled task | uvicorn on `0.0.0.0:8080` |
| `AppTunnel` | SYSTEM scheduled task | cloudflared, the named tunnel |

The stock `MySQL80` service on 3306 is a **different instance — leave it alone.**

These run as SYSTEM, so an ordinary PowerShell session **cannot see them**:
`Get-ScheduledTask AppAPI` answers "not found" from a normal prompt even though
the task exists. Check from an elevated prompt before concluding anything is
broken.

**Restarting the API needs elevation.** Run `Restart App API.bat` and approve the
UAC prompt. Two things to know:

- `schtasks /end` ends the TASK and does **not** reliably take its process tree.
  The uvicorn parent survives, the task still reads Running, the following `/run`
  is a no-op, and a naive script reports success while the OLD code serves every
  request. The .bat now kills whatever holds port 8080 first. This cost an
  afternoon of "my change has no effect".
- **Verify the process actually changed**, not merely that the API answers.
  Compare the PID on 8080 before and after. A declined UAC prompt looks exactly
  like a successful restart from the outside.

### 14.3 What shipped on 16–17 September

- **Domain move.** One origin serves both hostnames; only what `/` returns
  differs, decided from the Host header (`settings.matches_site_host`). `www.` is
  stripped from both sides, and `safenesthub.in.evil.com` correctly does not match.
- **Desktop 3.42, Windows and Mac**, published and current. The Mac half is built
  by the existing `build-mac.yml` workflow on GitHub's macOS runners and fetched
  with `packaging/fetch_mac_build.py`. **A Mac build cannot be produced on this
  machine** — PyInstaller freezes the interpreter running it — but CI has always
  been the route, so "we cannot build for Mac" is wrong.
- **Two-step sign-in is reachable at last.** `auth.py` had six careful routes and
  nothing in `frontend/src` called any of them. Worse, enabling it via the API
  would have BROKEN the login screen: `auth.tsx` ran `tokenStore.set(s.token)`
  unconditionally and a 2FA response carries no token, so it stored the string
  `"undefined"`. Now at **Profile → Account → Two-step sign-in**.
- **A replay hole, found by testing it.** `login_2fa`'s own docstring claimed the
  challenge was single-use. It was not — a stateless JWT that nothing consumed, so
  the same challenge and code signed in twice. Challenges now carry a `jti`, are
  spent on success, allow a few attempts for a mistyped code, and are checked
  against `token_version` (which they carried and never verified).
- **Profile went from eighteen top-level sections to eleven.** See §14.5.
- **The storefront was redesigned** and now shows real screenshots of the app.
- **The AI BIT download site was rescued.** See §14.4.
- `VAULT_KEY_LEGACY_HEX` removed from `.env` after confirming zero vault rows
  still needed it. The previous file is beside it as `.env.bak-<timestamp>`.

### 14.4 `frontend/dist/` is a build output — never park anything there

`npm run build` **empties it** (vite's `emptyOutDir` defaults to true). The AI BIT
download site used to live there, so every web rebuild silently deleted the phone
app's APK, its update manifest and the download gate. From a phone the symptom is
an update check that times out, which gets debugged as a network fault.

Those three files now live in **`aibit/`** and are served at root paths by
explicit routes in `main.py` — root because every installed copy of the phone app
polls `https://<host>/ai-bit-latest.json` forever (the address is compiled in) and
the gate must be same-origin under `script-src 'self'`. Publishing stays
restart-free: drop a new APK in that folder and edit the manifest. The APK is
gitignored; the manifest and the gate are tracked.

The APK route takes the version as a path parameter and **validates it against a
pattern rather than joining it** — without that, `/ai-bit-../../backend/.env.apk`
would serve the licence signing key, because the segment arrives URL-decoded.

Storefront images live in `backend/storefront/img/` for the same reason, served by
`/storefront-img/{name}` with the same kind of guard.

### 14.5 The Profile screen is grouped on purpose — do not append to the bottom

It reached **eighteen** top-level sections. The growth was nobody's mistake: each
feature arrived with its own heading, card and explanatory footer, which is right
for one feature and wrong for eighteen. Between them they printed the Wi-Fi
address three times and the web address four, had two different sections titled
Notifications, and split the three exports across two distant groups worded as
three unrelated features.

It is now eleven groups. The rules that keep it there:

- **One question, one group.** "Reaching this app", "Use it on your phone", "Act
  as my server" and "On my Wi-Fi" were four headings for *can I open this from
  somewhere else*; they are one section, `AccessSection`.
- **A heading over a single row is noise.** Household, iPhone backup and the web
  address are rows inside groups that already exist.
- **Diagnostics collapse; problems do not.** `SettingsDisclosure` (settings.tsx)
  takes an `attention` flag — pass it when the thing being hidden is broken and
  the row carries a badge. It badges rather than auto-expanding: on a machine
  reached only by its public address the firewall block is real, permanent and
  irrelevant, and auto-expanding meant a wall of Windows instructions on every
  visit.
- **Rename the sheet when you rename the row, then grep for the old heading.**
  `lanaccess.py` was printing "Profile > On my Wi-Fi" to a user, and this file
  named two groups that no longer existed.

Adding a setting means finding the group it belongs to. If it genuinely belongs to
none, that is worth a conversation, not a nineteenth heading.

### 14.6 The app must not lie about whether it is serving

Profile's "Keep it running" read *"Only runs while you have it open"* and *"On
this network only"* on a machine that had been answering the public internet
continuously since its last reboot. Two causes, same shape — each check only
recognised the mechanism the app sets up **itself**:

- `autostart._win_enabled()` looked only for the per-user `.cmd` in the Startup
  folder. `install-services.ps1` registers SYSTEM scheduled tasks instead.
- `tunnelrun.status()` read `running` from `_proc`, which only knows about a
  connector *this process* launched.

Both now also report **who owns it** (`managed`, `external`), because the screen
must not offer "set up my web address" to fix a tunnel that is already up, nor
show a toggle that would report success and stop nothing — switching off a SYSTEM
task needs rights the app does not have.

### 14.7 Taking product screenshots without touching real records

Marketing images are not worth one invented row in somebody's financial records.
The storefront screenshots were made like this, and it is the pattern to reuse:

1. Start a second instance on its own port against a throwaway SQLite file —
   `DB_ENGINE=sqlite`, `DB_FILE=%TEMP%\...`, `MEDIA_ROOT=%TEMP%\...`, a dummy
   `JWT_SECRET`/`VAULT_KEY_HEX`, and **no licence signing key**.
2. `create_admin.py` against it (there is no register endpoint), seed via the API.
3. Screenshot with headless Chrome over CDP.
4. Stop it and delete the database.

The live MySQL on 3307 is never touched. The page says out loud that the records
shown are a sample.

### 14.8 Verifying anything on this project

**There is no backend test suite.** End-to-end scripts are the only tests, and on
this project "it compiles" and "the endpoint answers" have been wrong repeatedly.
Three real bugs in one session were found only by exercising things:

- Rendering Profile in headless Chrome showed a row silently missing:
  `/api/system/records-location` answers **200 with an empty path** on this
  install, and the fallback only fired on an HTTP error. tsc and the build were
  both clean.
- The 2FA replay hole, above.
- A restart that reported success had not restarted.

Useful specifics: headless Chrome over CDP with the `websockets` package (already
in `backend/venv`) works well — seed `localStorage['finmate.token']`, click
through, read the DOM. Wait **9s+** after opening Profile;
`/api/hosting/local-network` shells out to netsh and takes ~3.4s. Write scripts
that restore state in a `finally` block — one of mine enabled 2FA on the only
admin account.

Two edge traps: **Cloudflare 403s the default `Python-urllib` User-Agent** (send a
browser one), and **it caches a `.js` or image URL for hours** — so fixing a file
is not enough, bump its `?v=` too.

**Headless Chrome reports `prefers-reduced-motion: reduce` by default.** Every CSS
animation on the storefront is correctly gated on that, so a headless check will
report `animationName: none` for all of them and look like the motion is broken
when it is working exactly as intended. To test motion, send

```
Emulation.setEmulatedMedia features=[{name:"prefers-reduced-motion", value:"no-preference"}]
```

first. It also means screenshots are taken with entrance animations already
settled, which is what you want for a still.

### 14.9 GitHub: use `iamRaghudarshan`, and why it kept breaking

`iamRaghudarshan` is the owner's **personal** account and the only one these three
repositories may be pushed under. `proteamsolutionsit-pixel` is their employer's.

The stored credential reverted to the company account **three times in two days**,
and the cause was not a mistake anyone made: the system gitconfig sets
`credential.helper=manager`, so every repository on the machine shared one Windows
Credential Manager entry, and VS Code and the codex CLI both sign in to GitHub and
both write it.

Fixed permanently, two layers:

1. Each repo has a local `credential.helper=` (**empty — this resets the inherited
   list**; without it `manager` is still consulted and nothing changes) followed by
   `store --file=C:/Users/Pro-TEAM/.git-credentials-personal`, locked to the user
   with icacls. Verified by writing the company account into the Windows store on
   purpose: all three repos still authenticated correctly.
2. A `pre-push` hook in each repo asks GitHub who the credential belongs to and
   refuses anything that is not `iamRaghudarshan`. This catches what layer 1
   cannot: a VALID token for the wrong account, where the push would otherwise
   succeed silently under the employer's name.

**Hooks live in `.git/hooks/`, which is not cloned** — a fresh clone needs both
layers set up again. Commit identity is set **per repo**, never globally: the
machine's global identity belongs to unrelated company work.

`backend/.env` also holds a `GITHUB_TOKEN`, read **only** by
`packaging/fetch_mac_build.py` to download the Mac artifact. The app never loads
it, so no endpoint can return it. It had silently expired (401), which is the
whole reason the Mac build appeared impossible for a while — **check that token
before believing the Mac half cannot be built.**

### 14.10 Still owed

1. **Rotate the secrets that passed through a chat transcript** — the Cloudflare
   API token, the GitHub PAT, and the admin password. Replacing the PAT means two
   places: the credential file in §14.9 **and** `GITHUB_TOKEN` in `backend/.env`.
2. **Reissue the live licences from this machine.** The issuer is inside a signed
   Ed25519 token and cannot be rewritten remotely, so every live licence has to be
   reissued against the new domain and *activated* before the old hostname stops
   answering.
3. **Ship an AI BIT build before retiring the old domain.**
   `lib/src/data/update_service.dart` now points at `safenesthub.in`, but only in
   source — no build carries it. Installed copies only learn a new address from a
   build that already has it. A tag triggers CI, so that is the owner's to run.
4. **The app icon is still the old raster.** The website uses a new vector mark at
   `backend/storefront/img/logo-mark.svg`; the app's branding icon was left alone
   because changing it regenerates the PWA icons and goes into every customer
   bundle.
5. **RESOLVED 7 Dec 2026** — owner verified; NS back on Cloudflare
   (`suzanne`/`sri.ns.cloudflare.com`), all hosts 200 through Cloudflare. History:
   **`safenesthub.in` was SUSPENDED (6 Dec 2026, 17:00 UTC).** The registrar
   (OVI Hosting / HostingRaja) put it on *verification hold*: its nameservers are
   now `ns1/2.verification-hold.suspended-domain.com` because the registrant email
   was never verified. Every subdomain is dark, including the AI BIT manifest. The
   server and tunnel are fine. Only the owner can lift it (verification link in the
   registrar's email, or the HostingRaja panel). Check it with
   `curl https://rdap.org/domain/safenesthub.in`. Local DNS is useless for this,
   because this PC resolves the domain to 127.0.0.1. Meanwhile
   `safenest.raghudarshan.online` still answers.

### 14.11 What shipped on 6 December 2026

- **Website redesign is live** (`backend/storefront/index.html`, read on every
  request, so no restart is needed). It has animated sections, iPhone-style frames,
  a full-colour hero, glass panels and a new footer. Motion is CSS keyed on
  `.js .reveal.in`, set by `storefront.js`, and is skipped under
  `prefers-reduced-motion`. The previous page is
  `index-before-modern-2026-12-06.html`, untracked.
- **SMTP is configured** for `support.safenest@gmail.com`; the password is stored
  encrypted and never in a file. **Who gets website alerts** (contact form, licence
  requests, new tickets) is set in Admin → Email / SMTP as To/CC/BCC
  (`mail_settings.alert_to/alert_cc/alert_bcc`; `mail_log.cc_addrs/bcc_addrs`).
  Everything goes through `mailer.enqueue_alert`. If To is empty it falls back to
  `from_addr`, and Bcc is never written into the headers. Tests:
  `tests/test_mail_alerts.py`.
- **The main admin account is now `support.safenest@gmail.com`** (user 1).
- **New admin screens:**
  - Shared pieces live in `frontend/src/adminKit.tsx` (`ADM` colours, `AdminBand`,
    `AdmChips`) and `frontend/src/admin.css`. Each screen sets `--ac` on
    `.screen.adm`, and its band is a gradient into a partner hue.
  - Overview shows Needs attention, key numbers, task tiles and the latest
    activity, with the charts below.
  - Users & access is a table, Support is an inbox with a conversation pane, and
    Email has provider presets and address tags.
  - Menu labels are now Overview, Users & access and Lists.
- **Storage shows the space available, not just the space used:**
  - `/api/system/storage` now returns `disk` to every user (it was admin-only),
    so household members can see the free space.
  - The web storage card (`YourSafeNest.tsx`) and the phone's `your_safenest.dart`
    and `storage_hero.dart` lead with "X available".
  - Live since the 7 December restart; the phone change ships in 1.94.1.

### 14.12 7 December 2026

- **The server's libraries now match `requirements.txt`.** Nine packages were
  updated: PyJWT 2.15.0, cryptography 50.0.2, pillow 13.0.0, pypdf 6.21.4,
  aiohttp 3.14.5, multidict 7.2.1, filelock 4.3.3, certifi 2026.11.20 and
  setuptools 84.2.1. A way to do this without pausing the watchdog:
  1. Download the wheels first.
  2. Prove them with `pip install --target <scratch>` and run the test suite with
     that folder first on `PYTHONPATH` (202 pass).
  3. Stop the API.
  4. `pip install --no-deps --no-index <wheels>`. This takes a few seconds, well
     inside the watchdog's ~90 s restart.
- **Users & access has a Two-step column.** `/api/admin/users` returns
  `two_step: ['app'|'email']`.
- **The Cloudflare token in `.env` cannot change zone settings.** Reading the
  zone works, but `/settings/*` returns 403. Minimum TLS 1.2 and browser cache
  TTL therefore have to be set in the dashboard, or with a token that has Zone
  Settings: Edit.

### 14.13 8 December 2026

- **Global search covers every module, settings and photos.**
  - Web: `screens/Search.tsx`. Phone: `search_screen.dart`.
  - Released as phone 1.96.2: Android build 227, iOS build 226.
  - Photos are found by what is in them. `app/photoindex.py` scores each photo
    by its CLIP match margin over a fixed set of labels. It has two tiers:
    exact up to 20k photos, and a PCA-128 summary plus exact re-scoring above
    that. Libraries of 100k photos or more build the index in the background.
  - It scales to 1M photos: about 170 ms per scan.
  - Nonsense queries are refused by how the tokeniser splits them.
- **The Media page's own search box now also finds photos by what is in them.**
  - In `GET /api/gallery?q=`, word matches and look-alikes are combined and
    ranked by relevance.
  - Typing a whole label word (such as "beach") also finds photos that look
    like it but were never tagged.
  - `smart=1` is the looks-only view.
  - Search and Media share `LABEL_ALIASES` in `routers/search.py`, for example
    gold, bangles and earrings → jewellery.
  - Tests: `tests/test_gallery_search.py`.
- **The phone dashboard header (`aurora_header.dart`) shows the profile photo.**
  Before this it showed only the initial. The fix is committed but not yet built
  (it goes out in 1.96.3).
- **Already built, so do not propose these as new:** duplicates and similar
  photos, suggested albums (`albums_auto.py`), memories, people
  merge/split/regroup, upload de-duplication (`/gallery/have`) and chunked
  resume. Since then, the best-shot burst cover and search that learns from
  what gets opened have also been built (below). Still a real gap: expiry and
  due dates read from documents, with reminders.
- **Records are also matched by meaning** (`app/meaning.py`, commit `950992a`).
  - A 22 MB sentence model, all-MiniLM-L6-v2 (Apache-2.0), in
    `backend/models/text/`. That folder is gitignored like the other models;
    `NOTICE.txt` there has the hashes and the fetch commands.
  - Without the model, search falls back to words alone.
  - Word matches still lead. A record that shares no word with the query but
    means the same ("mortgage" → home loan) is listed below them, if its
    similarity is at least `FLOOR = 0.35`.
  - If no record matches every word, the relaxed pass still runs and flags its
    results as partial.
  - Measured on 36 reworded queries: the right record was in the top 3 for 34,
    against 29 for words alone. Twelve unrelated queries matched nothing.
  - Test: `test_meaning_finds_records_that_share_no_word`.
- **Screens for the smart features shipped on 9 Dec: web, plus phone 1.96.3**
  (Android build 229, iOS build 228).
  - Expenses: this month against the usual, repeat payments, and a category
    suggested from the note.
  - Loans: the pay-off order and the prepay planner.
  - Cards: the best card today.
  - Vault: password health, plus a strong-password button.
  - To-do and Reminders: dates read from plain words.
  - The card form stores only the due day, so `/api/cards/best` estimates the
    statement day as 20 days earlier (`money.statement_day_for`) and flags the
    result `estimated`.
  - The APK went to both `releases/` and `mobile/`, verified through the public
    download and `/api/mobile/latest`.
  - Not yet tried on a real phone.
- **A stronger photo model was measured and rejected (8 Dec).**
  - The candidates were CLIP ViT-B/16 and ViT-L/14. Ground truth came from
    *other* models, the OCR text length and the face detector's counts. The
    photo labels could not be used, because the current model produced them.
  - Mean AUC: current B/32 0.730, B/16 0.682, L/14 0.657.
  - Speed: 36, 127 and 567 ms per photo.
  - Switching would also mean re-measuring every calibrated threshold:
    `DOCUMENT_MARGIN`, the label thresholds and the look margins. Do not
    re-propose it without new numbers.

### 14.14 30 December 2026: the price and the setup guide are on the website

- **The offer, as the owner set it:** free for 6 months with every feature,
  then ₹499 a year.
  - Nothing in the code charges anyone. The owner issues each licence by hand,
    with 6 months of `days` and enough `seats` for the family.
  - There is no payment step yet. One is needed before the first free users
    reach month 6.
- **Where the website says it.** All of it is in `backend/storefront/index.html`,
  which is live on save and whose edits are never committed.
  - The hero strip's 4th figure: "6 months / free, then ₹499 a year". This is
    the only change in the first section. The owner's instruction was that its
    look stays and only words change where they must.
  - A `#price` section between `#how` and `#licence`.
  - The licence copy, the closing band, the menu and the footer.
  - One FAQ entry, "What does SafeNest cost?", mirrored in the FAQPage JSON-LD.
- **The "If you stop" line is a promise about `licensing.py`.** The app stops
  3 days after a licence runs out (`GRACE_DAYS`), and `/api/system/export` is
  never blocked. Change either one and that line, the FAQ answer and its
  JSON-LD copy must change too.
- **`/guide` is `backend/storefront/guide.html`**, served by
  `storefront.guide_page` the same way as the privacy page: a plain file, read
  per request, so an edit needs no restart.
  - It carries the same two Carlito font lines as the home page, and no script
    but the video's play button.
  - It names real buttons. `test_the_setup_guide_names_buttons_that_exist`
    reads those names out of `Welcome.tsx`, `Profile.tsx`, `onboarding.py`,
    `bundle/wizard.py` (the setup window's button, with the program's name put
    in) and, when the folder is there, `../safenest-mobile/lib`. Rename a
    button and the test says the guide is out of date. It reads EVERY plain
    `<b>` from the first step to the end of the page as a button, so a title
    there must be an `<h3>`, never a `<b>`.
  - **"The steps in pictures" (31 December 2026) is under the five steps**:
    six files `guide-*-v1.webp` in `backend/storefront/img/`.
    - They are real screens with example answers (Priya,
      `your-name.safenesthub.in`, pairing code EXAMPLE1). The form and the
      Welcome screen come from the throwaway on 8099, with the answers of
      `/api/welcome`, `/api/hosting/addresses` and `/api/auth/pair` given in
      the browser. The setup window is `wizard._FirstRun` itself, opened for
      two seconds the way `tools/first_run_window_check.py` does, with
      `review_folder` answered by hand so the example folder is never looked
      for on the disk. It appears on the screen while it is photographed.
      The three tools are `backend/tools/screenshots/guide_pictures.py`,
      `guide_setup_window.py` and `guide_pictures_cut.py`; the README beside
      them has the order.
    - A picture is a link to its own file. Pressing it opens it full size in
      the browser, where it can be zoomed: no script, so nothing to break.
    - From 940px the whole Welcome screen is shown with 3, 4 and 5 pinned on
      its three cards (`.pin`, placed in percent: retake the picture and the
      pins must be placed again). Its cards say STEP 1, 2, 3 of their own, so
      a line under the picture says so. Below 940px that picture would be too
      small to read, and the three cards are shown one by one instead
      (`.shots3`), cut without their STEP labels.
    - The first row's columns are 1.68fr and 1fr because the form is wide and
      the window is tall: that ratio makes the two equally tall.
    - `loading="lazy"` and no `decoding="async"`: with it headless Chrome
      photographed the largest picture as an empty frame.
    - `your-name` and `yourname` are in `cftunnel.RESERVED`. The QR code in
      the pictures points at that address, so nobody may own it.
    - A picture made again needs a new file name (`-v2`): the route caches a
      week. `test_the_guide_pictures_are_real_files_of_the_size_the_page_says`
      pins the names, the sizes, the five numbers and the reserved name.
    - Step 2's words were wrong until its picture was beside them: "Choose
      where to keep your things. Then choose a password." The window picks
      the folder itself, and a Mac has no folder card at all. It now names
      the one button, as the how-to video always said.
    - Chrome's window cannot be narrower than about 500px. A picture taken
      "390 wide" is the page laid out 500 wide and cut off, which looks like
      text running off the screen. Put the page in a 390px frame instead.
  - Step 4 says the web address is made for the customer, because it is:
    `licences.reserve_address` keeps one at approval, and the Welcome screen
    opens with it ready. Only a copy with nothing kept for it asks for a name.
    The guide's first day told everybody to type a name, which sends people
    looking for a box that is not on their screen. The button test cannot
    catch that, because the button exists: read the screen's states, not only
    its words.
  - From the guide, link home as `/get`, never `/`: on the app's own address
    `/` is the sign-in screen.
- **The menu's width was measured, not guessed.** With 11 items it needs a
  1172px window at full size and 1000px in its tight form.
  - The tight form now runs up to 1200px, and "Other products" is hidden from
    901px to 1010px.
  - Before this the menu ran off the right edge from 901 to 993px and from 1121
    to 1157px, cutting "Get started" in half.
  - The phone menu scrolls inside itself on a short screen, and its links are
    tighter below 700px of height, so all of it fits on a 640px-high phone.
- **`/private-photo-backup/` still says "No monthly fee".** That is still true
  with a yearly price, so the page was left alone.
- **The sitemap lists `/guide`.** `frontend/public/sitemap.xml` is the source;
  the live copy in `frontend/dist/` was updated by hand to match.
- The page as it was before this: `backend/storefront/index-before-price-20261230.html`.

### 14.15 31 December 2026: the website watcher, the videos, and the Growth list

- **The owner's Growth list is `docs/TASKS.md` section F.** Read it before
  proposing anything about onboarding or money.
  - F1 ("no waiting") is the self-serve trial the owner ruled out on
    23 December. It was suggested again without that list being read. The
    owner has since asked for it, so it is built with its switch off.
- **`app/growth.py` is the whole Growth backend, publisher only, and every
  switch a customer would notice starts off.** The Growth page
  (`screens/Growth.tsx`, below) reads `GET /api/admin/growth` and saves with
  `PUT /api/admin/growth`.
  - It adds no column to a table that already exists. The switches are one
    JSON row (`growth_settings`), what a job did is one row in
    `growth_events`, and plays are counted per day in `growth_counts`. All
    three tables are new, so `create_all` makes them and the ALTER list is
    not involved. A test pins that the columns it was tempting to add
    (`site_outages.alerted_at`, `licence_requests.confirmed_at`) are not
    there.
  - `DEFAULTS` is everything that can be set and `LIMITS` the range of each
    number. `save()` refuses a whole change over one bad value, with words fit
    to show the owner. The reminders before the end cannot be turned on until
    there is a way to pay (`pay_ready`).
  - Customer emails go out between 09:00 and 20:00 only, at most 20 in one
    pass, and each job runs at most once an hour (`run_passes`, from
    `scheduler._loop`).
- **F1: the confirm link gives nothing when it is opened. The button on its
  page does.** Mail scanners and link previews open every link in a message.
  If a GET were enough, a licence would go to any address a stranger typed.
  - `GET /api/public/confirm/{token}` is a page with one POST form button.
    `POST` is what confirms. Same pattern as "Email me a new link".
  - The token is `<request id>.<expiry>.<signature>`, signed under its own
    label from `jwt_secret`, good for 7 days. Every dead link shows the same
    page, so the page cannot be used to test a link.
  - After the press: with the switch on, the daily limit not used up, and no
    licence under that email, `issue_for_request(... via="no-waiting")` runs,
    exactly the road the owner's Approve button takes. In every other case the
    request stays pending and the owner gets the usual alert, now.
  - With the switch on, the owner is not emailed when the form is sent, only
    when the person confirms. `GET /api/licence-requests` marks each pending
    row `confirm`: `sent`, `done` or empty.
  - `via` matters. `onboarding.approval_defaults` reads the owner's last
    choice from audit rows with `via: "storefront"` only, so a no-waiting
    licence never changes what the Approve screen starts with.
- **One request becomes one licence: `storefront._granting`.** Two presses in
  the same moment each found the request pending and each made a licence. The
  lock is held for the two database writes only.
  - Inside it the session is committed before the request is read again.
    MySQL shows a transaction the database as it was when it began, so
    without that commit the second press still reads "pending".
  - The test starts two threads and passes only with the lock. This was
    checked once by taking the lock away: two licences.
- **F7: a copy collects its renewal by itself, from desktop 3.51 on.**
  `licensing.fetch_renewal` runs in `main._check_licence` before the
  withdrawal check and posts the licence it holds to
  `POST /api/licence/renew`.
  - The supplier hands over the newest licence only when the one shown
    verifies, the licence is not withdrawn or suspended, the computer matches
    when the licence is tied to one, and the new one runs later
    (`licensing.runs_later`). Every refusal is the same `{"token": null}`.
  - The copy installs the answer only when it verifies under the same key,
    names the same key id and runs later. So a wrong answer can never make
    things worse.
  - `RENEWS_BY_ITSELF_FROM = "3.51"` in `routers/licences.py`. If the build
    that first carries it gets another number, change it: the Growth page
    counts ready copies from it. Copies on 3.50 and older never ask.
- **"Renew or extend" used to cut every family to one sign-in.** `extend`
  re-signed with the default of 1 and never read the licence's own number. It
  also crashed on a licence that never ends. Fixed with `seats_of(lic)`, which
  reads the row. Found before the first renewal: the live system had one
  licence and it had never been extended.
- **F8: an email to the owner when the site has been down for N minutes**
  (`run_site_alert`, switch `watch.alert`, off). One email per failure, never
  more than one in 30 minutes. A failure that ended in the last hour and was
  never mailed is reported too, because the email cannot leave while the
  internet is down.
- **`app/sitewatch.py` checks the website once a minute and keeps every
  failure.** That morning three requests to the public address got no answer
  for a few seconds and nothing could say why: the server had not restarted,
  and the SafeNest tunnel runs with no log file.
  - One check is a GET of the PUBLIC address's `/api/health` from this PC, out
    to Cloudflare and back through the tunnel. A loopback check would have
    passed that morning.
  - It runs last in `scheduler._loop`, publisher only, and does nothing when
    no public address is set.
  - Three kinds are kept in `site_outages.what`: `outside` (tunnel or this
    PC's internet), `database`, and `off`.
  - `off` is found afterwards, as a gap of more than 10 minutes between two
    checks: a watcher that is switched off records nothing. The 10 minutes is
    longer than the daily backup can hold the loop for.
  - Uptime counts those unchecked minutes as down. Without that a PC that was
    off all night would read 100%.
  - `GET /api/admin/site-watch` returns the week and the last 50 failures.
    Its screen is card 8 of the Growth page. Both tables are new, so
    `create_all` makes them and the ALTER list is not involved.
- **The two videos are on the website: the advert on the home page (the
  "See SafeNest in 90 seconds" card under the first section), the how-to
  video at the top of the guide.** `backend/storefront/video/` holds
  `safenest-advert` and `safenest-how-to`, each as a 720p `.mp4`, a `.webp`
  cover and `.vtt` subtitles (untracked, like the newer pictures). The
  masters are in `D:/AI PRO/SafeNest marketing/`.
  - `GET|HEAD /storefront-video/{name}` serves that folder and nothing else
    (`.mp4`, `.webp`, `.vtt`; a week of caching). It answers Range requests.
  - Cloudflare caches the `.mp4`, so the server does not see most plays.
    `storefront-video.js` calls `POST /api/public/video-play` with
    `{"video": "advert"}` or `"how-to"` on the first play of a page view. It
    keeps one number a day and nothing about who pressed. Never call it on
    the live site as a test.
  - The markup is a plain `<video controls preload="none">`. The script
    takes the browser's controls away until Play, and shows the round button
    and the length. With no script the video still plays, and counts
    nothing. It is a file of its own (`/storefront-video.js`) because the
    CSP allows no inline script.
  - The length beside the button is written in the page. A test reads the
    `.mp4` and fails when the two differ.
  - The length badge sits where the cover has no words: bottom right on the
    advert, top right on the how-to video, whose cover has a caption along
    the bottom.
  - Bump `?v=` on a script tag when its file changes. Cloudflare keeps a
    `.js` for 4 hours and can keep a 404 too, so do not put a new address in
    a live page before the server answers it.
  - `growth.guide_has_video()` and `guide_steps()` read `guide.html` itself.
    The follow-up email says "watch the video" only when the page has it.
  - Made with the venv's ffmpeg: `scale=1280:720`, `libx264 -crf 27 -maxrate
    1500k`, AAC 96k, `-movflags +faststart`, 2 threads. 44 MB became 5.6 MB.
  - The advert's master is full-range (`yuvj420p`), so its scale filter needs
    `in_range=pc:out_range=tv`. The colours were compared after: identical.
  - `/storefront-img/{name}` serves pictures only, which is why the videos
    have their own route. The CSP already allows `media-src 'self'`, and
    Starlette 1.6 answers Range requests, which iPhones need to play a video
    at all.
  - Both videos say "step 1 of 5", and since that day the guide has 5 steps:
    asking and the email are one step.
  - **1 January 2027: both videos made again.** The how-to video is now built
    like the advert (`SafeNest marketing/howto/`: `script.json`, `body.html` +
    `render.js` joined onto the advert's head and helpers into `howto.html`,
    same voice at `+0%%`, music from `ad/music.py` with a re-keyed timing file).
    It is 1:58. Neither video says "no monthly fee" any more: both say free
    for 6 months, then ₹499 a year, and neither says "already activated" (a
    Mac copy takes its key once). The page's search description was corrected
    the same way. The files kept their names, so the pages ask for them with
    `?v=3` (the original colour logo was added bottom left on every frame, `#wmark`, the same day): Cloudflare keeps an `.mp4` for a week. Bump it on the next remake.
    The old files are in `SafeNest marketing/site-before-price/`. On the home
    page the length is in `.watch-len`; the length test reads both pages.
- **A part of the home page or the guide can be cut when it is served:
  `growth.page_parts`, called from `storefront._with_parts`.** This is how
  the owner's switches reach two pages that are plain files.
  - Shown as the file stands: `<!--if:NAME-->…<!--/if:NAME-->`. Hidden as
    the file stands: `<!--if:NAME: …-->`, the words inside one comment.
    `else` is the same two, the other way round.
  - Three names, from `storefront._page_flags`: `video-home` and
    `video-guide` (the switch is on and the file is there), and `confirm`
    (`_no_waiting`: the same rule the form's answer uses, so the page and
    the form cannot disagree).
  - **The file as written must be a whole, true page**: both videos, and the
    words for approval by hand. A fault reading the switches serves it as
    written, and so does a server that has not restarted yet.
  - A test reads both pages and fails on a name the server does not know.
    Do not write anything shaped like a mark inside a comment or the CSS.
  - After the form, `storefront.js` shows "One more step… Confirm my email"
    when the answer carries `confirm`, and the old sentence otherwise.
  - Opening `/get` counts a visit (`_track_visit`). To look at a page at two
    widths, load it once in headless Chrome and change the width on the
    loaded page (`Emulation.setDeviceMetricsOverride`). Press nothing.
- **The Growth page: Administration → Growth (`screens/Growth.tsx`), the
  owner's controls for all of section F.** Publisher only, like Licences. On
  a phone the way in is Profile → Administration → Growth.
  - Every number on it comes from `GET /api/admin/growth`. A save is a `PUT`
    of one key, and the answer is the whole overview again, so the page never
    works a number out for itself.
  - **A number or a link is saved by its Save button (or Enter), never when
    the box is left.** A half-typed number must not reach a customer's email.
    The page checks the range itself from `limits`, because the server's
    range sentence names the key (`no_waiting.days must be…`). Every other
    refusal is shown in the server's own words.
  - The three switches that send email to customers (No waiting, follow-up,
    the reminder before the end) ask first with `confirm()`. The video
    switches do not: they are seen and undone at once.
  - **It says what is true where the picked design showed more than the
    server has.** The store links are "kept, not used yet". The UPI pay page
    and "mark as paid" are "not made yet". Renewal has no switch. The watcher
    is always on, and only its email has a switch. When one of these is
    built, change the card with it.
  - "N waiting for you" on card 1 is pending minus the ones whose email is
    not confirmed yet: those wait for the person, not for the owner.
  - The title bar's words on each card (`On`, `Off`, `Needs email`, `Waiting
    for you`, `Needs a way to pay`…) are worked out in one place, the `state`
    list, and the band's "X on, Y off, Z waiting for you" counts that list.
  - Styles are the `gr-*` block at the end of `admin.css`. The email reader
    and the failures list open in a `Sheet`, which is moved to `<body>`, so
    their rules cannot hang off `.adm` or `.gr`.
  - On the Licences list, "Email not confirmed yet" and "Email confirmed"
    are a small label on a line of their own (`pendingNote`). In the first
    line the cell cut them off, and they are the words that matter.
  - **`frontend/dist/brand.json` is not made by `npm run build`.** The
    packager writes it and the build empties `dist/`. Copy it away before a
    build of the live web app and put it back after.
  - **To look at it without the live site: `tools/screenshots/
    demo_publisher.py`**, a throwaway on 8099 with a made-up signing key.
    `demo_env.bat` has no key, so the Growth API answers 409 there. A `.bat`
    that failed to set the made-up key started an instance on
    `backend/.env`, where the real key is; it was stopped within a minute
    and had issued nothing.
  - Seen on that throwaway only, with example requests and no email set up:
    computer and phone width, light and dark, every switch, a number out of
    range, a refused link, the three email readers, the failures list. Not
    seen: the page on the live site, which needs the owner's sign-in.
- **The version on every page, small and light (`frontend/src/
  appVersion.ts`).** Asked 31 December 2026: "display versions in all pages
  light small font".
  - The number is `version` from `GET /api/system/status`, which any
    signed-in user may read. `useAppVersion()` asks once for the whole app
    and keeps the answer. It gives `''` until the answer is known, and when
    the answer is "0", and then nothing is drawn. `/api/health` says a fixed
    "2.0" on purpose, because it needs no sign-in: never show that one.
  - Three places, all inside the signed-in shell in `App.tsx`, so nothing
    asks before sign-in. `.sb-ver` is the bottom of the side menu: it is
    sticky, so it stays when the menu scrolls, and the narrow rail shows the
    number only. `.tn-ver` is the right end of the top menu. `.tab-ver` is
    one 20px line above the bottom bar at phone width.
  - **`--tabbar-h` now includes that line, and `--ver-h` is the line alone**
    (0px when there is none). Anything placed above the bottom bar by a fixed
    number has to add `var(--ver-h, 0px)`, as `.drv-up`, `.selbar` and
    `.nt-undo` do. Anything that uses `--tabbar-h` is already right.
  - The line above the bottom bar is a SOLID strip in the page's own colour.
    A see-through one (88% and a blur) let the coloured tiles show through
    the words while the page scrolled.
  - The colours are `--ver-ink`: `#667085` light, `#8A91A6` dark. Light, and
    still about 4.5 to 1 on the page. The board's `#7C8798` was under that.
  - Not shown: before sign-in, inside the sheet and document editors (they
    return before the shell), over the photo or video viewer (it covers the
    bar), and on a phone held sideways (under 500px of height).
  - Profile → Licence & updates said a hard-coded "2.0". It reads the same
    hook now.
  - **The phone app has the same line** (`safenest-mobile`,
    `lib/widgets/version_line.dart`, above the bottom bar in
    `home_screen.dart`). It shows the PHONE APP's version, which is a
    different number from the computer's. There, a page opened on top of the
    tabs has no bottom bar, so it shows no version: that needs a pick before
    it is built (TASKS F11).
  - Seen on the throwaway (8099) only: every menu layout, light and dark,
    phone width, sideways. Not seen: on the live site with the owner's
    sign-in, or on a real phone.
- **Low memory is the thing to check first on this PC.** Free memory went from
  1.9 GB to 0.3 GB within the hour while a browser tab held 2.3 GB. The video
  work was done one file at a time with 2 threads, and the site was checked
  after each. The whole test suite takes about 6 minutes here and 400 MB;
  when memory is short, run the files that touch the change instead.
- **Time the restart, or the site is down for up to 3 minutes.** Stopping the
  server is all a restart does here. What starts it again is the
  `SafeNestWatchdog` task, and that runs every 3 minutes.
  - Stopped at a random moment that morning: about 2 minutes down. Stopped
    6 seconds before the task's next run: 15 seconds down.
  - `Get-ScheduledTaskInfo -TaskName SafeNestWatchdog` gives `NextRunTime`.
    Wait until a few seconds before it, then stop the python process that
    listens on 8080, then poll `http://127.0.0.1:8080/api/health`.
  - Still put all the backend changes of a sitting into one restart.
  - Windows PowerShell 5 cannot send a `Range` header with
    `Invoke-WebRequest`. To check that a video is served in pieces, use the
    venv's Python with `requests`.

### Earlier runs

#### 23 August – 4 September 2026

### "Build the app" / "build all" = EVERY platform

When the owner says **build the app**, build and ship the WHOLE product so a user
can get it from the website OR a command — never just one half:

- **Desktop** — Windows (`packaging/build_exe.py --native --no-models`) **and** Mac
  (GitHub CI on a VERSION bump, fetched with `fetch_mac_build.py`), then
  `POST /api/releases` + `release-to-all` so it lands on the website `/get`,
  `install-mac.sh` (the `curl | bash` command), and the in-app updater.
- **Mobile — iOS (TestFlight) AND Android.** iOS cannot be a plain website
  download (Apple), so it ships via TestFlight (push a `vX.Y.Z` tag). **Android is
  a downloadable APK on the website**: push an `android-X.Y.Z` tag, download the
  `safenest-android` artifact, and place `app-release.apk` at
  `releases/SafeNest-android.apk` (served by `storefront.py` at
  `/api/public/download?platform=android`). **Every mobile release MUST refresh
  that APK.** (Android CI works now; the keystore was restored 22 Aug.)

PUBLISHING IS TWO STEPS AND THE FIRST ONE LOOKS FINISHED. `POST /api/releases`
returns 200 with the row, the archive on disk and a signed manifest -- and
`is_current: false`, which means it is offered to nobody. `POST
/api/releases/{id}/release-to-all` is what customers actually see. Stopping after
the first is indistinguishable from a finished release until somebody checks, so
verify through the customer endpoint before saying it shipped:
`curl "$DOMAIN/api/licence/update/$KID?platform=mac"` must report the new
version, and `$DOMAIN/api/public/download/meta` must report it for all three.

Latest shipped (4 Sep 2026): **Desktop 3.40 (both platforms)**, **Mobile 1.61.0**
(iOS build 124 TestFlight, Android build 125 APK). Both verified live through the
public domain. That run fixed the records-drive guard: `Path.anchor` is `"/"` on
macOS, so the "is your drive connected?" check had never once fired there -- a
failing USB drive produced a licence error and 500s instead of naming the disk,
and the customer reinstalled. See `packaging/runner.py::_volume_of` / `_probe`,
`main.py::storage_gate` and `verify_storage_guard.py` (35 checks).

Earlier: **Desktop 3.32**, **Mobile 1.52.1** (25 Aug 2026). Big things this run:
- **Photos can be uploaded straight into an album.** `POST /api/gallery/upload`
  takes an optional `album_id`; the album is resolved BEFORE the file is read,
  so an upload aimed at somebody else's album costs one query and stores
  nothing. A duplicate still lands in the album — the library already holding a
  copy is not a reason to refuse "put this in the album". Both clients offer the
  two things the button implies: photos already in the gallery, or files from
  the device.
- **The phone attaches album photos ITSELF** (1.52.1), through
  `/albums/{id}/photos`, instead of trusting `album_id`. See §12 — this is the
  version-drift trap and it reached a real phone.
- **The faces strip never loaded a single face** (1.52.1). See §12.
- **Customer builds carried 228 MB of another product.** `frontend/dist` is
  where the website stages its other downloads, and PyInstaller copies the whole
  directory, so three unrelated APKs shipped inside 3.32.
  `build_exe.py::packaged_dist()` now stages a filtered copy and prints what it
  left out. The build went from 677 MB to 449 MB. **Anything dropped into
  `frontend/dist` that is not the SPA will ship to customers unless it matches
  that filter.**

Earlier (23 Aug 2026): Desktop Windows 3.30 / Mac 3.31, Mobile 1.50.0.
- **Gallery People finally works on customer copies (3.30).** It never had before:
  releases build `--no-models` and the app never downloaded them, so the face
  models were absent and `faces_available()` was always False. 3.30 bundles the
  ~40 MB face models AND makes `vision.py` SEARCH for them (frozen apps put data in
  `_internal`/`Contents/Resources`, not beside the code). Verified by launching the
  frozen exe: `models.faces=True`. CLIP content-search stays opt-in (`--with-models`).
  See the memory `customer-builds-had-no-face-models`.
- **Mac in-app updater made reliable (3.31, Mac-only).** The swap now `xattr -cr`
  + ad-hoc `codesign` ALWAYS (matching `install-mac.sh`), so Profile → App &
  updates installs with no Terminal. A customer must curl-install 3.31 ONCE to land
  on the good updater. UNVERIFIED (no Mac here) but matches the proven curl steps.
  Windows stayed 3.30 (its updater already works; the fix is Mac-specific).
- **Mobile 1.45–1.50:** colourful bottom bar; **fully customisable bottom bar**
  (add/remove/reorder tabs, incl. Notes/Documents/Habits/Vault) + Profile →
  **Personalise** (colourful/plain icons, nature/plain background); redesigned
  Profile hero card; gallery count matches the Modules tile; notifications
  read/unread fixed (server sends `read`/`at`, not `is_read`/`created_at`); iOS
  push APNs-token await fix.

Earlier this cycle: **Notes** module (Google-Keep style, web+phone), 1-year phone
sign-ins (`jwt_expire_minutes`), external-drive records + auto-backups.

- Branding: **SafeNest**, theme `#1656C6`, custom icon uploaded (`icon_version 1`)
- **This is a NEW machine and a FRESH database, as of 16 Sep 2026.** `DESKTOP-6KK3ELO`,
  LAN `192.168.0.130`. The move from the previous PC brought the folder structure,
  `backend/.env` and `releases/` and **nothing else** — no source (restored from
  GitHub `832d20a`), no database, no media, no venv, no MySQL binaries. The owner
  decided the old records were not needed, so nothing was migrated: the database was
  built from scratch, MySQL 8.4.6 was reinstalled to `tools/mysql-8.4.6-winx64`, and
  the venv rebuilt on Python 3.13.15.
- Users on THIS machine's DB: `admin@finmate.app` (admin) and nobody else. Zero
  photos, zero documents, zero licences. The branding row was recreated by hand and
  its icon pulled off the still-live old site, which is why `icon_version` is 1 here
  and 9 there.
- **The OLD machine is still running** at `safenest.raghudarshan.online` via tunnel
  `b6ea7271`, serving the real customer data. It has not been touched. Until the
  licences are reissued against the new address it is the only thing keeping existing
  customer copies working — see the tunnel note above.
- Desktop **Windows 3.30 / Mac 3.31**, built for BOTH platforms: Windows compiled
  here with `--native`, Mac fetched from CI. `dist-app/App` and
  `dist-app/mac/mac-app.tar.gz`. NOTE: `dist-app/App` may be left locked by
  orphaned build processes after a frozen-app verification run — kill stray
  `python.exe`/`App.exe` (keep the :8080 owner) or reboot before the next Windows
  build.
- Live licences **on this machine: none.** The fresh database has an empty
  `licenses` table and the owner has said they will issue new ones.
  The licences below were issued by the OLD machine and are still live there. They
  carry `https://safenest.raghudarshan.online` as their signed issuer, which cannot
  be rewritten — reissuing them from here is what lets the old address be retired:
  - `L-218E2470` Raghudarshan S — **perpetual**, seats 0 (unlimited)
  - `L-118D98BF` Ashok — expired 10 Aug. **The owner said on 10 Aug to ignore
    this one.** Do not act on it.
- Phone app **1.50.0** on TestFlight (iOS) **and Android APK on the website**. Repo
  `D:\AI PRO\safenest-mobile`, which now has **its own CLAUDE.md** — read it before
  touching the phone.
- Public URL — **two hostnames since 16 Sep 2026, and they are not interchangeable**:
  **`safenesthub.in`** (plus `www.`) is the WEBSITE, **`app.safenesthub.in`** is the
  APP. Both route to the same tunnel and the same 127.0.0.1:8080; the only thing
  that differs is what `/` returns, decided from the Host header in
  `main.py::_index`. Keeping one origin is what lets every link on the storefront
  stay relative, so the split costs no CORS and no second server.
  `SITE_BASE_URL` in `.env` names the website; `PUBLIC_BASE_URL` names the app and
  is what gets signed into licences. Leave `SITE_BASE_URL` blank and everything
  behaves exactly as it did before — that is the customer-copy case, and it is
  tested.
  Replaces **`safenest.raghudarshan.online`** (itself renamed from
  `finmate.raghudarshan.online` on 15 Aug), which ran on the PREVIOUS machine via
  tunnel `b6ea7271-4d37-414e-9899-55be7f3903c5`. **This machine's LAN address is now
  `192.168.31.159`** (it was `192.168.0.170`).
- Cloudflare, so nobody has to go digging in the dashboard for an id again:
  account **`e22d3a7c9fd63b985cec44c5dceb2cac`**, zone `safenesthub.in`
  **`7954ac2bbf6a1917393ba019582da60e`** (active; nameservers moved off
  HostingRaja), zone `raghudarshan.online` `334d07bdac5d020eb147bdcb7e503751`.
  Tunnel **`1922fb4d-5f3c-4421-8187-9fd12a68514b`**, named `safenesthub.in`.
  All three are in `backend/.env` as `CF_ACCOUNT_ID` / `CF_ZONE_ID` /
  `CF_API_TOKEN`, which is what turns on the CDN-purge button and per-customer
  subdomains (`licence_hosting_enabled`).
  **Four tunnels exist on that account and only one of them is this app.**
  `b6ea7271` (`finmate`, locally managed) is the OLD machine and is still live.
  `73bf7102` (`Office laptop tunnel`) is the `Cloudflared` Windows SERVICE
  running on this box from `C:\ProgramData\cloudflared\token` — it has no ingress
  rules, so it routes nothing, but it will fight `Restart App Tunnel.bat` for
  `cloudflared.exe`: that script kills every connector and the service simply
  restarts its own. Uninstall the service, or stop using the script, but do not
  run both. `9c101571` (`safenest`) points at `safenest.srpmshop.online` and has
  no connector, which is why that hostname answers Cloudflare error 1033.
  **The credentials file was built from the connector token**, not by
  `cloudflared tunnel login` — so there is no `cert.pem` here, and commands that
  need one (`tunnel create`, `tunnel route dns`) will ask you to log in first.
  Routing DNS through the API avoids that.
  **The old domain cannot simply be switched off.** Two separate systems hold it
  as a hard-coded or signed constant and neither can be rewritten remotely:
  every licence carries its issuer inside a signed Ed25519 token, and AI BIT's
  `update_service.dart` has `manifestUrl` as a `static const` pointing at
  `safenest.raghudarshan.online/ai-bit-latest.json`. Both need a new artefact
  delivered over the OLD address before that address stops answering — reissued
  licences, and an AI BIT build pointing at the new domain. See §10's warning;
  this is the same trap that stranded a Mac customer in August.
  **Changing the tunnel hostname:** edit the hostname in `cloudflared/config.yml`
  (the source of truth — the AppTunnel SYSTEM task reads it via `--config`, and the
  Web-address screen writes it) then double-click **`Restart App Tunnel.bat`** (it
  self-elevates). cloudflared keeps THREE config copies — the repo one, the user's
  `~/.cloudflared`, and (because the task runs as LocalSystem) the SYSTEM profile at
  `System32\config\systemprofile\.cloudflared`. If they disagree, a connector
  reading a stale one serves the old hostname; the restart helper syncs the repo
  config into the other two before restarting, and kills stray connectors (they
  accumulate and Cloudflare load-balances across all of them).
- **The `safenest` repo is PUBLIC** as of 8 Aug, so GitHub's free macOS minutes
  would build the Mac half. Anyone can build and run this from source with no
  licence; the Ed25519 signing key is not in the repo, so nobody can mint
  licences, but the gate only binds people who take the compiled build.

### Shipped 10–11 August

- **`source_hash` + `POST /api/gallery/have`** — a phone can ask what the server
  already holds before uploading. See §12. All 141 existing rows backfilled.
- **`?person=<id>`** on the gallery index, so a face can be tapped. Scoped to
  the caller's own people; another account's id is 404.
- Phone 1.16.0: the Videos filter (a reset was refused whenever a page was in
  flight, which pressing a chip mid-scroll always is), the pre-flight backup
  check, a strip of faces in the gallery, month grouping when zoomed out, and
  Screenshots / Recently added chips that the server always answered and only
  Collections ever asked for.
- Committed but **not yet tagged**: the backup headline now reports what was
  uploaded rather than the size of the library.

### Known outstanding

1. **iPhone push has never worked, and the cause is found.** There was no
   `aps-environment` entitlement in the iOS project at all, so iOS never issued
   an APNs token and Firebase never had one to wrap. `push_subscriptions` holds
   two rows, both `kind='web'` from Safari in July — not one from the phone app
   across three releases. The fix is on the branch **`push-entitlement`** and is
   deliberately NOT on main: signing is manual, and an entitlement the profile
   does not carry fails the build outright. Four owner-only steps unblock it —
   they are listed in the phone app's CLAUDE.md §7.
2. **Two-step sign-in has no screens.** `totp.py`, the login challenge and the
   setup endpoints are done and tested (22/22, plus the RFC 6238 vectors), and
   there is no way to turn it on from either client. **Deferred twice by the
   owner** — this is a decision, not an oversight.
3. `VAULT_KEY_LEGACY_HEX` — the migration now reports nothing remains on the
   legacy key, so the line can be deleted from `backend/.env`.
4. Cloudflare Browser Cache TTL is still "4 hours"; set it to "Respect Existing
   Headers".
5. `CF_ACCOUNT_ID` unset, so per-customer subdomains are built but disabled.
6. ~5,002 orphaned `photo_vectors` rows.
7. **A second installation in this household is behind on server code.** The
   owner's phone talks to it, not to this machine — this database holds 218
   photos and the phone shows 1,118 — so a backend change made here does not
   reach the app the owner actually uses until that copy updates itself
   (Profile → This app). This is what made the `album_id` trap in §12 show
   up as a bug rather than as a working feature.
8. The phone app's minimum iOS is 13.0; Apple requires 15.0 from Spring 2027.

### One piece of history worth keeping, because it looked like a bug and was not

`raghudarshan10@gmail.com` has **0 photos**, and the phone reported a library of
1,048 needing backup. That is correct on both sides: on 8 Aug the owner emptied
the trash twice, deleting 79 then 42 photos permanently. Nothing was lost by the
app and there is no second server — the domain and the LAN address were both
checked reaching this installation.

The same account shows **43 `login_failed` and 0 `login_locked`**. That
distinction is the diagnosis: `login_locked` is recorded when the password was
*correct* but the account was locked, so every one of the 43 was a genuine
password mismatch. Five wrong tries locks for 15 minutes and `failed_logins`
persists between sessions, which is why a third attempt one evening tipped it
over rather than the fifth.

## 15. House style

Comments explain **why**, not what. The codebase is full of notes recording a real
failure and the reasoning that fixed it — that is the convention, keep it. If you
find yourself writing `# increment the counter`, delete it; if you are writing
`# 0 is falsy, so a zero-day licence became a thirty-day one`, keep it.

Match the surrounding code's naming and density. British spelling in user-facing
copy ("licence" the noun, "organised"). Amounts are rupees.
