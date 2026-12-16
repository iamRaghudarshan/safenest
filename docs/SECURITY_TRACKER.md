# SafeNest security tracker

## Result (phase 6 retest, 16 Dec 2026)

**48 items: 43 PASS, 3 BLOCKED (owner action), 2 N/A (accepted, with reasons). 0 FAIL.**

Retest evidence: backend suite 378 passed; phone suite 1444 passed (8 skipped);
`flutter analyze` and `tsc` clean; pip-audit, npm audit: 0 vulnerabilities;
gitleaks over both repos: only the 4 known historical hits (S-01, S-02), nothing new.

Not proven yet, and not claimed:
- The live server runs the old code until it is restarted; the phone fixes
  (delete account, location disclosure, iOS privacy manifest) reach phones
  only in the next build. Nothing was tested on a device (owner: no emulator).
- No dynamic scan (ZAP, MobSF) could be run here. This is a code-level audit
  with unit tests, not a penetration test, and it does not make the app
  "100% secure" or guarantee store approval.

Open, owner-side: S-01 (restrict Firebase keys in Google Cloud), M-01b (Play
Console location declarations), M-03 (Play build without self-update, or
stay sideload-only). Review the wording of `/privacy` and `/delete-account`.

---

Audit started 16 Dec 2026. Scope: backend (FastAPI), web frontend (React),
phone app (Flutter, Android + iOS), hosting on this PC behind a Cloudflare
tunnel. Status values: PASS (verified), FAIL (open), BLOCKED (needs access or
the owner), N/A (with reason). Nothing is PASS without the evidence column.

## Phase 1 — secrets and dependencies (16 Dec 2026)

| ID | Finding | Component | Severity | OWASP / CWE | Fix | Evidence | Status |
|---|---|---|---|---|---|---|---|
| S-01 | `firebase.env` committed (2 gitleaks `gcp-api-key` hits) | safenest-mobile | Info | MASVS-STORAGE / CWE-798 | None needed: Firebase client identifiers ship inside every app by design. Hardening: restrict the API keys to the app's package + signing SHA-256 and bundle id in Google Cloud | Key names only: FCM_API_KEY_*, FCM_APP_ID_*, FCM_PROJECT_ID, FCM_SENDER_ID; no server key or service account | BLOCKED (Cloud console, owner) |
| S-02 | Demo secrets committed in `backend/tools/screenshots/mkdemo.bat`, `demo_env.bat` | backend tools | Low | A02 / CWE-798 | Both scripts now `call demo_keys.bat`, which generates random values once (Python `secrets`) into `%TEMP%\safenest-demo\secrets.bat`, outside the repo | Before: SHA-256 compare showed all three DIFFERENT from live `.env`. After: no secret left in either script (grep count 0); two runs give the same 64-char values (fingerprints 08b29f/bbd12d/7fe7af, values not printed). The old demo values stay in git history; they never protected anything real, so history is not rewritten | PASS |
| S-03 | Live `.env` / `.env.bak-*` in git | backend | — | CWE-312 | — | `git ls-files` shows neither tracked | PASS |
| D-01 | Python packages with known CVEs | backend | — | A06 / CWE-1395 | — | pip-audit 2.10.1: 108 packages, 0 vulnerable | PASS |
| D-02 | npm packages with known CVEs | frontend | — | A06 / CWE-1395 | — | `npm audit`: 0 at every severity | PASS |
| D-03 | Dart/Flutter packages with known advisories | safenest-mobile | — | A06 / CWE-1395 | — | OSV querybatch over pubspec.lock: 174 packages, 0 advisories | PASS |
| C-01 | bandit B202 `tarfile/zip extractall` | backend `app/updates.py:360,364` | — | CWE-22 | False positive | Members validated before extract (`_check_tar_members`/`_check_zip_members`) and the disk re-checked after (`_check_extracted`); Python 3.13 takes the `filter="data"` path | PASS |
| C-02 | bandit B314 XML parse of untrusted input | backend `app/officedoc.py:81` | — | A05 / CWE-611 | False positive | DTD, entity and external-entity declarations refused by an expat pre-pass before `fromstring` | PASS |
| C-03 | bandit LOW: B105/B107 "hardcoded password" strings | backend | — | CWE-259 | False positives | Each read: a token URL, the brand word "App", empty-string defaults, a keyword list. No credential | PASS |
| C-04 | OS tools started by bare name (`netsh`, `powershell`, `schtasks`, `tasklist`, `cmd`, `tar`, `launchctl`, `ioreg`, `pgrep`); two of them elevated via UAC `runas` in `lanaccess.py` — a planted exe in the app or current folder would run instead, as administrator | backend `autostart.py`, `lanaccess.py`, `licensing.py`, `tunnelrun.py`, `updates.py` | Medium | A08 / CWE-426, CWE-427 | New `app/sysexe.py` resolves each tool to its System32 (or /usr/bin, /usr/sbin) path, falling back to the bare name only if absent; all 17 call sites use it | `sysexe('powershell')` → `C:\WINDOWS\System32\WindowsPowerShell\v1.0\powershell.exe` (and netsh, schtasks, tasklist, cmd, tar likewise); all 5 modules import; `tests/test_sysexe.py` fails if a bare tool name returns to any launch; full suite 365 passed | PASS |
| C-05 | `shell=True` / `os.system` / `os.popen` (command injection) | backend | — | A03 / CWE-78 | — | grep: none in `app/`; every subprocess call passes an argument list; both PowerShell scripts are constants | PASS |
| C-06 | 60 swallowed exceptions (B110/B112) | backend | Info | CWE-703 | Reviewed for fail-open in security paths | Only two sit in security files: `routers/vault.py:42` skips an undecryptable row in the owner's own health check; `licensing.py:414` falls back to the last revocation answer when the issuer is unreachable (documented fail-open). The rest are thumbnails, documents, OCR, sheets — best-effort work, not auth or permission checks | PASS |

## Phase 2 — every API route (16 Dec 2026)

Method: the app's real route table, enumerated from the running FastAPI
object (361 routes); every route without a sign-in dependency read by hand;
every query fetching a row by id without an owner condition read by hand.

| ID | Finding | Component | Severity | OWASP / CWE | Fix | Evidence | Status |
|---|---|---|---|---|---|---|---|
| P-01 | 37 of 361 routes take no sign-in | API | — | API2 / CWE-306 | Each read: sign-in, 2FA, handoff (rate-limited, single-use, 256-bit codes); file links (HMAC-SHA256 owner+name+expiry, constant-time compare, `is_safe_name`); licence/update (key-gated, no enumeration); storage recovery (loopback); openapi.json (loopback, 404 otherwise); storefront/support forms (rate-limited, length-capped) | Route table in `scratchpad/sec/routes.json`; all justified | PASS |
| P-02 | Sign-in reveals which emails have accounts: 5 bad passwords lock a real account (423) but not an unknown one (401) | `routers/auth.py` login | Medium | A07 / CWE-204 | Unknown addresses lock after the same MAX_ATTEMPTS, bounded in-memory table | `test_unknown_and_real_accounts_lock_identically`: identical status sequences; `test_phantom_table_stays_bounded` | PASS |
| P-03 | Storage recovery (`retry`, `use-local`) callable by any web page open on the server PC (loopback + no CSRF check) | `routers/storage.py` | Low | A01 / CWE-352 | Refuse when Origin is not loopback, `null`, or Sec-Fetch-Site is cross-site | `test_storage_buttons_refuse_another_sites_page`: 9 cases incl. `127.0.0.1.evil.example` | PASS |
| P-04 | Video-poster lookup used an unescaped LIKE with the requested name | `routers/gallery.py` media | Low | CWE-155 | `%` `_` `\` escaped, `escape="\\"` | Test + token still required (no leak possible before either) | PASS |
| P-05 | Client error log: newlines kept, so a report could forge log lines; callers keyed by raw peer (all tunnel traffic = 127.0.0.1); per-address table unbounded | `app/errorlog.py` | Medium | A09 / CWE-117, CWE-770 | Control characters stripped (stack keeps indented lines), real visitor IP, hard cap 2000 | `test_client_error_cannot_forge_log_lines`, `test_client_error_table_stays_bounded` | PASS |
| P-06 | Licence bind needed only a guessable 32-bit key id to lock an unused licence to another machine; unknown id answered 404 (enumeration) | `routers/licences.py` bind, `licensing.bind_machine` | Low | API2 / CWE-639, CWE-204 | New copies send the signed licence, verified and matched to the id; unknown id answers like a refused proof. Old copies (id only) still bind, logged `[licence] legacy bind` | `test_bind_needs_the_signed_licence_when_one_is_sent`: wrong-id, forged, garbage → 403; real → 200; other machine → 409 | PASS (legacy path: residual, see R-01) |
| P-07 | Public forms: a line break in a name reached the email alert subject | `storefront.py`, `support.py` | Low | CWE-93 | `helpers.one_line` strips control characters (EmailMessage already refused injection; the alert just failed) | Code review | PASS |
| P-08 | Licence check-ins and licence requests stored 127.0.0.1 as the visitor IP | `licences.py`, `storefront.py` | Info | A09 | `ratelimit.client_ip` (Cloudflare `cf-connecting-ip`) | Code review | PASS |
| P-09 | Records folder path and size shown to every household member | `routers/system.py` records_location | Low | CWE-200 | Only to whoever may move the records | Code review | PASS |
| P-10 | Fetch-by-id without owner condition (IDOR/BOLA) | all routers | — | API1 / CWE-639 | — | 39 such queries, each read: admin/publisher-only routes (dependency verified from the route table), the caller's own row, or ids taken from rows already owner-filtered (`_own_photo_ids`, `_own_album`, `_owned`, tag checks photo AND person) | PASS |
| P-11 | Uploaded HTML/SVG served inline (stored XSS) | documents, gallery | — | A03 / CWE-79 | — | Documents: only images + PDF inline, type from stored extension; gallery: image/video only, SVG/XML excluded; everything else `attachment` + `application/octet-stream` | PASS |
| P-12 | Cookies / CSRF on the API | all | — | CWE-352 | — | Auth is a bearer header only; no `set_cookie` / `request.cookies` anywhere | PASS |
| H-01 | Security headers (was listed as missing — wrong) | API + SPA | — | A05 | — | Live `curl -I https://app.safenesthub.in/api/health`: CSP (script-src 'self', frame-ancestors 'none', object-src 'none'), HSTS 1y incl. subdomains, nosniff, X-Frame-Options DENY, Referrer-Policy no-referrer, Permissions-Policy, COOP/CORP same-origin. Only `style-src 'unsafe-inline'` (React inline styles; not a script vector) | PASS |

Tests: backend suite 372 passed. Live server keeps running the old code until the owner says "restart".

## Phase 3 — sign-in, sessions, passwords (16 Dec 2026)

| ID | Finding | Component | Severity | OWASP / CWE | Fix | Evidence | Status |
|---|---|---|---|---|---|---|---|
| A-01 | Login tokens live 1 year (`jwt_expire_minutes`) | `security.py` | High | A07 / CWE-613 | Already fixed in an earlier round: `MAX_SESSION_MINUTES` caps every token at 30 days whatever the setting says; `_lifetime_ok` also refuses year-long tokens minted before (by `iat`; no-`iat` tokens die 6 Jan 2027); sliding renewal via `/api/auth/refresh` | Web `auth.tsx:82` and phone `session.dart:277` both call refresh, so nobody is signed out while using the app | PASS |
| A-03 | Password guessing through a signed-in session (change password, 2FA on/off, recovery codes) limited per address only — a stolen session spread over many addresses could keep guessing | `routers/auth.py` | Low | A07 / CWE-307 | Also limited per account: 10 checks / 15 min | `test_password_guess_limited_per_account_across_addresses`: 12 guesses from 12 addresses → 10×403, then 429 | PASS |
| A-04 | Rate-limiter clean-up judged every bucket by the calling route's window, so a 60 s route reset 1-hour sign-in counters; table had no hard cap | `app/ratelimit.py` | Low | CWE-770, CWE-307 | Each bucket keeps its own window; quietest half dropped past 20,000 | `test_short_window_cleanup_keeps_long_window_counts`, `test_limiter_table_has_a_hard_cap` | PASS |
| A-05 | Login brute force | `routers/auth.py` | — | A07 / CWE-307 | — | 10/5 min per address + account lock after 5 (also for unknown emails, P-02); a locked account answers the same whatever is typed; bcrypt with dummy-hash timing | PASS |
| A-06 | 2FA code guessing | `routers/auth.py` | — | A07 / CWE-307 | — | Wrong codes share the password lockout counter (not reset by a correct password); challenge single-use, 5 min, dies on password change; TOTP code single-use | PASS |
| A-07 | Password policy | `security.py` | — | A07 / CWE-521 | — | 12+ characters, 5+ distinct, applied at all 5 places a password is set (admin, household, licence, change-password) | PASS |
| A-08 | Session revocation | `security.py` | — | A07 / CWE-613 | — | `token_version` bumped on password change, 2FA change, admin reset; role re-read every request; algorithm pinned | PASS |
| A-09 | bcrypt reads only the first 72 bytes of a password | `security.py` | Info | CWE-640 | Accepted: 72 bytes is far above the 12-character minimum | — | N/A |

Tests: 377 passed.

## Phase 4 — account deletion and privacy pages (16 Dec 2026)

| ID | Finding | Component | Severity | Standard | Fix | Evidence | Status |
|---|---|---|---|---|---|---|---|
| A-02 | No self-service account deletion | API, web, phone | Store blocker | Play account-deletion policy; App Store 5.1.1(v); GDPR Art. 17 | `GET/POST /api/auth/delete-account`: password + typed DELETE, rate-limited, reuses `accounts.purge` (every owned row, every file, the audit rows naming their records); owner and last admin refused with a reason shown before any password is asked; the deletion is logged with no name or email. Web: Profile › Account & security › Delete account. Phone: same place | `test_member_can_delete_own_account_and_data` (data gone, session dead), `test_owner_cannot_delete_the_copy_out_from_under_everyone`; `tsc` clean; `flutter analyze` clean | PASS (code). Live after restart; phone after a build |
| A-10 | No public privacy policy URL | website | Store blocker | Play User Data policy; App Store 5.1.1(i) | `backend/storefront/privacy.html` at `/privacy`, written from the code: what stays on the user's computer, phone permissions and why, everything that leaves the computer (licence check-in fields from `licensing.about_this_copy`, FCM, OpenStreetMap tiles fetched by the server, own mail server, Cloudflare), site forms, retention, deletion | `test_store_required_pages_are_served` | PASS (owner to review the wording; it is a legal text) |
| A-11 | No public account-deletion URL | website | Store blocker (Play) | Play account-deletion policy | `backend/storefront/delete-account.html` at `/delete-account`: steps for phone and web, what is deleted, the owner exception, publisher-held data | Same test | PASS (owner to confirm the "within 30 days" commitment) |

## Phase 5 — phone apps and store compliance (16 Dec 2026)

| ID | Finding | Component | Severity | Standard | Fix | Evidence | Status |
|---|---|---|---|---|---|---|---|
| M-01a | Background location requested with no in-app explanation first | safenest-mobile `track_screen.dart` | Store blocker (Play) | Play prominent-disclosure policy; MASVS-PRIVACY | A disclosure dialog before the system prompt names the data, says "even when the app is closed or not in use", says where it goes; nothing is asked unless the person taps Continue; skipped once "all the time" is already granted | `flutter analyze` clean | PASS (code; on a phone after a build) |
| M-01b | Play Console declarations for ACCESS_BACKGROUND_LOCATION and FOREGROUND_SERVICE_LOCATION (form + short video) | Play Console | Store blocker (Play) | Play permissions policy | Owner fills the forms when a Play listing exists | — | BLOCKED (owner, Play Console) |
| M-01c | Manifest comment claimed location is not requested | `AndroidManifest.xml` | Info | — | Comment corrected | — | PASS |
| M-02 | No iOS privacy manifest | `ios/Runner/PrivacyInfo.xcprivacy` | Store blocker (iOS) | Apple privacy-manifest requirement (May 2024) | Added and wired into the Runner target's resources: no tracking, no tracking domains, FileTimestamp C617.1 (the app's own cache/temp files), UserDefaults CA92.1 | plistlib parses it; 4 project.pbxproj entries match the existing alarm.wav pattern. Proved only by the next iOS CI build | PASS (pending CI build) |
| M-03 | In-app APK self-update + REQUEST_INSTALL_PACKAGES | safenest-mobile | Store blocker (Play only) | Play Device and Network Abuse policy | Not allowed on Play; fine for the sideloaded app as distributed today | — | BLOCKED (owner decision: separate Play build or stay sideload-only) |
| M-04 | Cleartext traffic | `network_security_config.xml`, `Session.normaliseAddress` | — | MASVS-NETWORK | — | Cleartext only to loopback, emulator alias and `.local`; Dart client allows http only to private addresses; ATS `NSAllowsLocalNetworking` only | PASS |
| M-05 | Token storage and backups | safenest-mobile | — | MASVS-STORAGE | — | Token in Keychain/Keystore (`flutter_secure_storage`); backup and device-transfer rules exclude secure storage, databases and files | PASS |
| M-06 | WebView | `sheet_editor_screen.dart` | — | MASVS-PLATFORM | — | No JavaScript bridge; navigation limited to the user's own server (`sheetEditorMayNavigate`); session passed as a 90 s single-use code, never the token in a URL | PASS |
| M-07 | Secrets in logs | phone, web | — | MASVS-STORAGE / CWE-532 | — | grep: no token, password or secret value printed (only messages about them) | PASS |
| M-08 | Exported Android components | manifest | — | MASVS-PLATFORM | — | Only the launcher activity is exported; both notification receivers `exported=false` | PASS |
| M-09 | iOS permission explanations | `Info.plist` | — | App Store 5.1.1 | — | Photos, add photos, camera, microphone, speech, Face ID, local network, location (in use + always) all present and specific | PASS |
| M-10 | Web session token is in localStorage (readable by any script that runs on the page) | web | Info | CWE-922 | Accepted: CSP `script-src 'self'` blocks injected scripts; no third-party scripts | — | N/A (accepted) |

## Residual risks

| ID | Risk | Why accepted for now | Closes when |
|---|---|---|---|
| R-01 | Copies installed before this release bind a licence with the id only | Refusing them would stop paying customers activating | Every customer copy is on a build that sends the licence; then make `licence` required in `bind` |

## Found during discovery, to be worked in later phases

| ID | Finding | Severity | Phase |
|---|---|---|---|

Tools not available on this PC: Semgrep, Trivy, OWASP ZAP, MobSF. Device
testing is BLOCKED (owner: no emulator); iOS builds only in CI.
