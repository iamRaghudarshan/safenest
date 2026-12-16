# SafeNest security tracker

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

## Found during discovery, to be worked in later phases

| ID | Finding | Severity | Phase |
|---|---|---|---|
| A-01 | Login tokens live 1 year (`jwt_expire_minutes`) | High | 3 |
| A-02 | No self-service account deletion | Store blocker | 4 |
| H-01 | No CSP / HSTS / X-Frame-Options / nosniff on API and SPA | Medium | 3 |
| M-01 | Android: REQUEST_INSTALL_PACKAGES, ACCESS_BACKGROUND_LOCATION, FOREGROUND_SERVICE_LOCATION need Play declarations or removal | Store blocker | 5 |
| M-02 | iOS: no `PrivacyInfo.xcprivacy` | Store blocker | 5 |
| M-03 | In-app APK self-update is against Play policy | Store blocker (Play build) | 5, owner decision |

Tools not available on this PC: Semgrep, Trivy, OWASP ZAP, MobSF. Device
testing is BLOCKED (owner: no emulator); iOS builds only in CI.
