# Tasks

**The owner's own reports come first.** Everything below that is derived by
diffing what the web app calls against what the phone calls — not written from
memory. An earlier list was written from memory, scored itself, and reported
91% while 17 features were missing.

Nothing here is built or released without explicit approval, each time.

Last derived **25 September 2026** — server 3.45, phone 1.65.0 (unreleased
work on `main`).

---

## A — reported by the owner

| # | Task | Phone | Note |
|---|---|---|---|
| A1 | People circles show whole photos, not faces | ✅ done | the restart happened; see below |
| A2 | Name people one by one | ✅ done | cleared with A1 |
| A3 | Search a person by NAME | ✅ done | matching people now head the faces strip |
| A4 | Merge two people into one | ✅ done | Review faces → merge |
| A5 | Split one person into two | ✅ done | pick the wrong faces, "New person" |
| A6 | Reassign a mis-grouped face | ✅ done | "Move to…" or "Not a person" |
| A7 | See every face filed under a person | ✅ done | the Review faces grid |

### A1 — done, and it needed more than the restart

The restart was run and the face box reached the app — and the circles were
still unusable, which is the part worth recording. Three further faults, each
found only by rendering the portraits and LOOKING at them:

1. The crop was taken from a 360x480 thumbnail, where a face is 19-34 pixels.
   The rectangle was right and there was nothing behind it. Faces are now cut
   from the original, where they are 250-400.
2. The face came from `cover_id` — the first photo somebody appeared in, which
   says nothing about how well it shows their face. 15 of 36 people had a face
   elsewhere 1.4x to 3.2x bigger.
3. A third of the circles were not faces at all: temple carvings, a hand
   across a face, an ear, a wristwatch, full profiles. Those are filtered out
   now, and faces seen in only one photograph are hidden by default.

The owner's library went from 36 entries, most of them unusable, to 17 that
can all be named.

**The lesson, for the next time this shape appears:** every measurement said
the feature worked. The box was correct, the fractions were right, 39 of 39
people "produced a real face crop". Rendering them to a contact sheet and
looking took two minutes and found all three.

### A1 — the original diagnosis

Several circles showed the same wide restaurant photo, so nobody could be told
apart and naming them was impossible.

*Cause:* the server sends `cover_url` and the phone crops to a `box` it was not
being sent. The server code that sends it is written, committed and pushed.
**The live server is still running old code.**

*Checked against the real library on 25 September:* all 36 people have a cover
photo whose face row carries a usable box, so the crop will work the moment the
new code is running. The demo database could not show this — its photos had no
width or height recorded, so the box came back null and the first verification
run reported a failure that was in the fixture, not the product.

*Blocked on:* `D:\AI PRO\finmate-react\Restart App API.bat`, run as
administrator. It cannot be done from a tool. **No further code will fix this.**

*Note for that restart:* `people.is_me`, `people.is_hidden` and
`gallery_photos.place` are in the model and not yet in the live MySQL schema.
Migrations for all three exist in `main.py` and run at startup, so the restart
adds them — but a restart is required before any of those columns can be read.

---

## B — documents on the phone — all done

| # | Task | Phone |
|---|---|---|
| B1 | Recycle bin: see it, restore, empty | ✅ `doc_trash.dart` |
| B2 | Delete permanently | ✅ |
| B3 | Replace a file (keeps the old as a version) | ✅ |
| B4 | Correct the document type | ✅ |
| B5 | Star / favourite a document | ✅ |
| B6 | Copy a document | ✅ |
| B7 | Recent — added, changed, starred | ✅ `doc_recent.dart` |
| B8 | Values read out of a scan, offered to fill the form | ✅ |

## C — photos on the phone — all done

| # | Task | Phone |
|---|---|---|
| C1 | Tag a person in a photo, and untag | ✅ details sheet |
| C2 | Multi-select, bulk favourite / trash | ✅ now one request, not one per photo |
| C3 | Bulk archive | ✅ beside Delete in the selection bar |
| C4 | Suggested albums, from clustering | ✅ strip on the Albums tab |

Two bugs fell out of C2. The per-photo favourite route TOGGLES, so starring a
mixed selection un-starred the ones already starred — fifty photos of which ten
were starred lost those ten. And every bulk action now falls back to per-photo
calls on a 404, because a computer running an older SafeNest answers 404 and
without the fallback bulk actions would stop working the day the phone was
updated ahead of the computer, which is the normal order.

---

## D — the web, measured the other way

Parity had only ever been measured in one direction. The task list above was
derived by diffing what the web calls against what the phone calls, so "the
phone matches the web" was true by construction and said nothing about the
reverse. Run the other way it found two features the server has had all along
and the web could not reach:

| # | Task | Web |
|---|---|---|
| D1 | Places — where the photos were taken | ✅ done, a seventh tab |
| D2 | Group again — re-cluster every face | ✅ done, on the People tab |

Everything else the phone calls and the web does not is phone-only by design:
eight backup routes (the web has no camera roll), per-photo archive (the web
archives a selection of one through the bulk route), and thumbnail URL
building.

## Count

- Owner-reported: **7**, all done.
- Missing on the phone: **0**. Missing on the web: **0**.
- **Endpoint parity: 67 of 67, both directions.**

## How that was checked

Endpoint parity alone proves the phone MENTIONS a path, which is the same blind
spot the 91% claim had. So each call was also sent to a running server with the
phone's own body shape — `scratchpad/phone_wire.py`, 36 checks, all passing.
That is what caught the routes where the phone sends `const {}` against a
router that declares a required body.

`flutter analyze` is clean and 246 tests pass.

The web is rendered and driven rather than typechecked —
`backend/verify_places_regroup.py`, 12 checks on a 390px viewport. Worth
knowing: `npx tsc --noEmit -p tsconfig.json` silently checks nothing in this
project. Use `npm run build`, which runs `tsc -b`.

## Backup — closed 25 September

Videos over about 28 MB could never arrive, and it took three rounds of
guesswork to see why. The chunk size limit was chosen by
`looks_like_video(b"", filename)`; the phone sends no filename, so the answer
was "photo", so every video got the 30 MB photo ceiling and was refused one
chunk later. Raising the ceiling to 16 GB had not helped, because the wrong
ceiling was being read.

What actually found it was making the server write down what it refused —
`backend/upload_failures.log`, added after the third round of asking the owner
to read error text off their phone. It answered on its first run, in eleven
minutes. **Instrument before interrogating**: a failure the user can see and
the machine cannot is a missing log, not a mystery, and an empty log is an
answer too — it means the request never arrived.

Also fixed in the same pass: videos of any size stream rather than being held
in memory, photos are fetched back from iCloud instead of being written off as
failures, and the backup screen shows the actual photographs going up with
their own progress.

## E — Getting a customer started (proposed 23 December 2026, waiting for the owner's pick)

The owner's rule: **no trial.** A customer asks for a licence and the owner
approves each one by hand. These ideas keep that rule and remove the steps
around it. This list replaces the earlier chat list #4–#11.

**Today it is about ten steps**, checked in the code:
1. Ask on /get.
2. The page then offers the generic download, which stays locked.
3. Wait, with no reply.
4. The approval email.
5. Choose the Windows or Mac link.
6. Unzip and read the README.
7. Run the .bat.
8. The location window, then the password typed twice.
9. A firewall prompt, then sign in again in the browser.
10. Find Profile › Connect devices, install the phone app, then scan. The iPhone line in the email is "TestFlight" with no link.

**Target: three steps.**
1. Click the link in the email.
2. Open Setup and choose a password.
3. Scan the code with the phone's camera.

**pypdf 6.21.4 → 7.2.0 (25 December 2026)** for CVE-2026-150312, which had turned the GitHub security check red. Live on the publisher. Desktop 3.49 was built the day before and still carries 6.21.4; the next desktop build picks up 7.2.0.

**Desktop 3.50 is PUBLISHED (25 December 2026), to every customer, Windows and Mac.** It carries E6 (one first-run window), the first-run sign-in, E7 (welcome screen, `open=welcome`), the free names, the kept address asked for on first start (`reserved_address.py`), E12, the `/connect` page and pypdf 7.2.0. Verified through `/api/public/download/meta` and `/api/licence/update/<kid>` for both platforms. Every desktop on offer is now 3.50, so approvals reserve an address from now on (`copies_ask_for_their_address`). Windows build launch-tested on a copy (version 3.50, `/api/welcome` with the new address fields). Mac built by CI (run 84, second attempt; the first was not picked up by a runner). 3.48 and 3.49 were never published. Not yet seen on a real customer's computer. How-to video (Indian English voice, 2 min 14 s): `D:/AI PRO/SafeNest marketing/SafeNest-how-to-get-started.mp4`, source beside it.

| # | Idea | What it removes | Where | Needs |
|---|---|---|---|---|
| E1 | After a request, say "your download comes by email, already activated" instead of revealing the generic download. Send the customer an instant "we got your request" email | A second, locked download; the "paste the key" step; the silent wait | `storefront.js` reveals `#req-download`; `request_licence` alerts only the publisher | **Done 25 December 2026 (live).** Owner said to complete it. The page no longer reveals the generic download after a request; it says the download link comes by email, already activated, no key to paste (`storefront.js` v7.3-e1; the three steps and the list beside the form reworded; backup `index-before-e1-20261225.html`). The person who asked gets an instant "We got your request" email (`onboarding.request_received`, kind `request-ack`; first name only, no link, none of their message; one per open request). The heading is now "Request a licence." 5 tests in `test_onboarding.py`. Checked in a real browser on the throwaway publisher (`tools/publisher_test_server.py` + `tools/licences_browser_check.mjs`, 52 checks, desktop and phone width; the email pictured). The hidden `#req-download` markup is still in the page, unused. Not seen: a real request sent through the live form (it would create a real request) |
| E2 | An "Approve" button in the new-request email that opens that request with saved defaults (length, seats), so approving is one click | Finding the request, filling the form | `request_licence` alert, Licences screen | Must open a signed-in page and need a click. Mail scanners open GET links **Done 23 December 2026 (live):** the alert email has an Approve button that opens `#/licences:req-<id>`; the approve sheet starts from the last approval's length and seats and warns about an existing customer. After approving, an "Approved" sheet offers Copy download link; the key is one press away. **Seen 23 December 2026** in a real headless Chrome on a throwaway publisher (`tools/publisher_test_server.py`, then `node tools/licences_browser_check.mjs <work dir>`; 34 checks, and it saves pictures to look at): the sheet starts from the last approval and says so, the Approved sheet copies the customer's own link, and the email button's link opens the right request. Re-run it after any change to the Licences screen or these emails. Not seen on the live site with a real request. |
| E3 | A ready email with one button for their own system, detected from the browser when they asked. No raw licence key | Picking between links; a 300-character key | `approve_request` email. `storefront.js` never sends `platform`, so read the User-Agent server-side | — **Done 23 December 2026 (live):** computer read from the browser at request time, their own download first, the other as a small link, no key when a personal link exists (`onboarding.ready_email`). The Windows-first and Mac-first emails, and the new-request alert, were built by the real builders and seen rendered in Chrome at 640 px (the E2 browser check). Not seen in a real inbox. The step after opening the download now reads "Choose a password in the window that opens" (24 December 2026, live): true for the two old windows and for E6's one window. |
| E4 | Windows: one `Setup.exe` with the licence inside. It adds the icons, the firewall rule and start-with-Windows during install | Unzip, README, .bat, the surprise admin prompt on first launch | `personal_copy`, `bundler.build_licensed`, Inno Setup (free) | Optional paid code-signing certificate to stop "Windows protected your PC" **Done 23 December 2026 (live, server only, no desktop build):** a Windows personal download is now one `Setup.exe` (`app/installer.py`, Inno Setup 6.7.3 installed per-user on this PC; falls back to the zip if the compiler is missing). Installs to the user's Programs folder without administrator, Start menu and desktop icons, the phone/Wi-Fi firewall rule asked during install, opens the app at the end. Tried for real from the 3.46 release: install, reinstall (records kept, licence replaced), uninstall (records kept). Not seen: the wizard pages on screen, the firewall permission box, SmartScreen on a customer PC. Every customer's Setup is a different file, so the SmartScreen warning will show each time until it is code-signed. |
| E5 | Mac: notarise with the Apple account already used for TestFlight | Right-click → Open, "Move to Bin", the Terminal workaround | `build-mac.yml` has the TODO and the rename caveat. The licence must then live outside the signed .app | Owner creates a Developer ID certificate and an app-specific password |
| E6 | First run in one window: name pre-filled, choose a password, records folder pre-picked with a Change button. The browser opens already signed in | The second window; typing the password a third time | `runner.py`: `ask_location`, `ask_account`, `webbrowser.open` | — **Part done 23 December 2026 (code only; reaches customers with the next desktop build, which needs "build"):** the browser opens already signed in. On the run that makes the account the launcher opens `http://127.0.0.1:<port>/?handoff=<code>` and the page spends the code the way it spends the phone's (`handoff.ts`), so no page changed. The code comes from a function, not a route (`auth.first_run_code`): only for an account under 15 minutes old that nobody has signed in to; random, 90 seconds, one use. It is spent only by this computer's own browser at 127.0.0.1 (`auth._own_browser` = the recovery screen's `_at_the_machine` plus the Host must be this computer's own), and is listed under Signed-in devices as "Signed in when it was set up". The launcher also waits for the app to answer instead of a fixed 2 seconds (`runner.open_browser`): here the app took 2.0 to 5.2 s to start, so the old wait could show "site can't be reached". Checked with `tools/first_run_check.py` (the launcher beside the real app on a throwaway database, 16 checks) and `tests/test_first_run_signin.py` (17 tests). Seen in a real headless Chrome on this PC against that throwaway copy: it opens on Home as the new owner, the code is gone from the address bar, a reload stays signed in, and the same link in a clean browser opens the ordinary sign-in page. Not tried inside the packaged app or on a customer PC. `bundle/setup.py` still opens the plain sign-in page: that is the publisher's own "move my installation" route and is never sent to a customer, so it is left as it is. **The one window: done 24 December 2026 (code only, same desktop build).** Design picked by the owner. `wizard.ask_first_run` replaces the two windows: "Welcome, <first name>", "You sign in as <email> · Licence inside", a password typed once and shown (Hide/Show) with the server's two rules ticking as it is typed, the folder already picked with its free space and a Change button, then "Create my account and open <name>". No folder card on a Mac. With no licence it asks for a name and email. A folder that already holds records asks for no password and the button says "Open <name>". Closing the window makes nothing (it used to fall through to a console prompt). The window opens before the database exists, so the launcher holds the answer in memory and makes the account after (`runner._ask_first_run`, `ensure_account`); the two old windows stay only as the fallback where the new one cannot be drawn. **Found by pressing the real button:** closing the window from inside its own click crashed tk ("alloc: invalid block"), fixed (buttons run after the event, the window is destroyed after its loop). Seen on this PC at 125% scale with `tools/first_run_window_check.py <work dir>` (opens the real window and presses its buttons: 32 checks, 9 pictures; it matches the picked design); the launcher's side with `tools/first_run_check.py` (19 checks) and `tests/test_first_run_window.py` (23 tests). Not seen: inside the packaged app, on a Mac, or on a customer PC (needs the build). |
| E7 | A welcome screen after the first sign-in: Connect your phone (QR), choose a free web address, a backup tip. This was "getting-started checklist". **Free name: done 23 December 2026 (code).** The address box opens with a free name made from the licence holder's name (e.g. `priya.safenesthub.in`) and 3 other free names to tap. They can still type their own; a taken name shows free names built on it. Option: reserve the name at approval and carry it in the download (`_carry_hosting`), so it works on first start | Hunting through Profile; thinking of a name | Web app. Names: `cftunnel.free_name_candidates` (customer copy, from the licence's name or email) → `GET /api/hosting/free/suggest` → the publisher's `POST /api/licence/address/check-many` (live; checks Cloudflare 4 at a time, stops at 4 free). Not built: the welcome screen itself, reserve-at-approval | Free name: reaches customers in the next desktop release (needs "build"); untested on a customer's computer. **Welcome screen: done 24 December 2026 (web, live).** `#/welcome`, a whole window with three cards: web address (free name box, or own domain → the guide with the domain typed), phone (its own QR; turns green by itself when the app signs in), spare copy (the copy tool in "spare" wording). The server works out the steps (`GET /api/welcome`, `routers/welcome.py`, nothing stored): a live phone-app session, and a finished copy-with-data in the audit log. Profile shows "Finish setting up" until phone and spare copy are done; only the person who can manage the address sees either; never on the publisher's own installation. A new copy's first start opens it (`packaging/runner.py` adds `open=welcome`; reaches customers in the next desktop build, which needs "build"). Checked in a real browser: `tools/welcome_test_server.py` + `tools/welcome_browser_check.mjs`, 81 checks; 24 unit tests. Not seen in the packaged app. Known limit: a licence holder who is not admin makes a copy of their own records only, not other household members'. **Reserve-at-approval: done 24 December 2026 (code; live on the supplier side).** Owner said yes. Approving a request reserves the first free name made from the holder's name (`routers/licences.py reserve_address`; never stops an approval; `{"reserve_address": false}` skips it; the answer carries `reserved_address`). **Redone 25 December 2026: the copy ASKS for it, the download no longer carries it.** Carrying it was unsafe (one download on two computers shared one address; an old download took up a dead or reused name) and personal downloads could never claim an address at all (they never bind to a computer). Now: the supplier ties a licence to the first computer that proves it (`_address_owner`/`_bind_first`, the same rule as /bind) and refuses any other; `POST /api/licence/address/mine` hands that computer its kept address, pointed at its real port; the copy asks on its first start and after a pasted key (`app/reserved_address.py`, marker `address.asked`, retries 30 s / 2 min / 10 min when there is no answer); the welcome card says "Checking…" / "Getting priya.safenesthub.in ready" meanwhile. **Nothing is reserved until every desktop release on offer is 3.50 or newer** (`ASKS_FOR_ADDRESS_FROM`), because older copies never ask. So it reaches customers only with desktop 3.50 (needs "build", then "publish"); 3.49 as built does not ask. Moving a personal copy to a new computer now needs the Licences screen's Reset activation, as a pasted key always did. Tests: `test_reserved_address.py`, `test_free_address.py` (mine, first-computer tie), `test_personal_copy.py` (no address in the download); browser: `welcome_browser_check.mjs --kept` (11). Limits: the name is picked for them (they can rename in Profile); every approved licence holds one Cloudflare tunnel + DNS name even if never installed (given back when the address is released). The approved sheet on the Licences screen shows the reserved address (25 December 2026, live). Not seen on a customer's computer |
| E8 | One QR for everything. The QR becomes a link: the phone's own camera opens a page with two steps: install the app, then one button that opens it. The app asks once before it connects. A phone that already has the app skips the install step. (The page cannot open the app by itself and cannot know the phone connected, so it never says so. Opening the app straight from the camera, with no page, would need verified app links for every customer address: not planned) | "Install the app first, then find Scan QR code" | Today the QR is JSON, made in `ConnectPhone.tsx` (`JSON.stringify({sn:1,c,l,p})`). The link will be `https://<address>/connect#sn=1&c=<code>&l=<home>&p=<web>` (home Wi-Fi only: `http://192.168.x.x:8080/connect#…`), and the page hands the app `safenest://connect?sn=1&c=…&l=…&p=…`. The fields sit after `#`, so they never reach a server. Not built: the `/connect` page, the custom URL scheme on both phones, the "Connect this phone?" screen, the link QR on the computer | Order matters: phone build → publish → only then may the computer's QR change, because a phone without the new reader cannot read a link QR (and the changed QR reaches customers only in a desktop build). iPhone also needs the TestFlight link. **Part done 23 December 2026 (code only; phone repo commit `714dc36`, not pushed; reaches phones with the next phone build, which needs "build"):** the phone reads the link as well as the JSON (`lib/pairing.dart` `parsePairPayload`; 27 reader tests, whole suite 1555 passed). The address the link is on is never used or trusted; `c`, `l` and `p` pass exactly the old rules. Untested on a device. **Safety rule found while building it:** a link that opens the app must never connect by itself. One tap on a bad link in a message could point the phone at a stranger's computer, and photo backup would go there. So the app shows the address and waits for Connect, and a link can never move a phone that is already connected (sign out first). Scanning inside the app stays as it is today. **Built 24 December 2026, the design picked by the owner:** (1) **the `/connect` page, live** on every copy (`routers/connectpage.py`, page and script as Python strings because `backend/app` is compiled into the customer's program; `sw.js` leaves `/connect` alone). It makes no request at all, so the code after `#` goes nowhere; it never says "connected". The Android button is the publisher's own file or, on a customer's copy, the site its licence came from; the iPhone button shows only when `IOS_TESTFLIGHT_URL` (`settings.ios_testflight_url`) holds a real TestFlight address, otherwise it says to reply to the email. 42 tests + `tools/connect_page_browser_check.mjs` (48 checks in real Chrome). (2) **the phone app, code only** (phone repo commit `90dc4db`, not pushed; reaches phones with the next phone build, which needs "build"; **untested on a device**): `safenest://connect` opens the app (Android intent-filter + `MainActivity` channel `safenest/pair_link`; iPhone `CFBundleURLTypes`, no native code, the link arrives as a Flutter route), `lib/pair_link.dart` `decidePairLink` is the pure rule, `lib/screens/pair_link_screen.dart` has "Connect this phone?" and "Nothing was changed"; 35 + 20 tests. **Phone 2.0.16 BUILT 25 December 2026 (not published):** Android build 290 (APK in `D:/AI PRO/SafeNest phone builds/2.0.16-build290`, versionName 2.0.16, `safenest://connect` in the manifest, same signing key as the published APK), iPhone build 289 to TestFlight (second attempt; the first got no Mac runner). 1628 tests, analyze clean. **Still to do, in this order:** ~~phone "build"~~ → test on a real Android phone and an iPhone → "publish" → only then switch the computer's QR to the link (`pairPayload` in `ConnectPhone.tsx`, one place) → desktop "build". **Needed from the owner:** the public TestFlight link. **Least sure part:** the iPhone hand-over (no Mac here, nothing native was added so the build cannot break, but whether the link reaches the app on a cold start is unproven). |
| E9 | The phone app on Google Play and the App Store. Until then, a public TestFlight link | The "unknown apps" prompt; TestFlight invites; 90-day build expiry | Store blockers A-02 and A-10 already PASS in `SECURITY_TRACKER.md` | Play account (one-time fee; a new personal account first runs a closed test). A demo login for Apple's review |
| E10 | The owner sees each customer's progress: Requested → Approved → Downloaded → Installed (first check-in, `last_seen_at`). With "Copy download link" for WhatsApp and "Send again" | Guessing who is stuck | Licences screen, `personal_download`, `/api/licence/check` | — **Done 23 December 2026 (live):** downloads recorded on the licence, `getting_started` and `address` on `/api/licences`, `POST /api/licences/{id}/download-link` and `/send-link`. Licences screen: Getting started column (4 steps), "Not set up" filter, Copy link and Send again, address online/off. **Seen 23 December 2026** in the same browser check as E2: all four steps, Copy link (the customer's own computer first), Send again (it refuses plainly when email is not set up), and no sideways scroll at phone width. On a phone the table scrolls inside its card, so the row buttons are off to the right. Not seen: the address online/off pill (it needs Cloudflare, which the throwaway copy never contacts). Note: a copy checks in only when it starts, so "last seen" cannot show a computer is off; the address state comes from Cloudflare. |
| E11 | Self-service: the expired-link page offers "Email me a new link", sent only to the licence's own email. Plus a "your computer is off" email | The owner resending links by hand | `personal_download` now says "Reply to your licence email…" | — **Done 23 December 2026 (live):** expired link page offers "Email me a new link" (to the licence's own address only, one an hour); address-off email after 2 days down, once per outage, switch in Email / SMTP. The off email has not been seen on a real customer yet (no customer has their own address); its layout was seen rendered in Chrome (the E2 browser check). |
| E12 | Own domain: recommend buying it inside Cloudflare, so the address sets itself up | Nameserver steps | Domain chooser | **Done 24 December 2026 (web, live):** a green tip above the four steps of "My own domain" in the Connect-your-phone guide, "No domain yet? Buy one in Cloudflare", with a "Buy a domain" button that opens Cloudflare in a new tab (`CF_BUY` in `ConnectPhone.tsx`, styles `.cp-buy`). Seen in a real browser (`welcome_browser_check.mjs`). Nobody has bought a domain through it. Link checked 23 December 2026 in Cloudflare's own guide: `https://dash.cloudflare.com/?to=/:account/registrar/register` ("Register domains"); a domain bought there always uses Cloudflare's nameservers, so steps 1 and 2 of the own-domain page are already done. It needs a Cloudflare account with a verified email and a payment method. |

Where the old chat list went:
- #4 → E12
- #5 → E11
- #6 → E9
- #7 → E7
- #9 → E3
- #10 → E1 and E3
- #11 → E10
- #8 (an instant trial) was dropped by the owner.

## F — Growth (the owner's list, 31 December 2026: "implement all this")

Eight things, the two videos on the website, and one admin page that tracks
all of it with controls. The owner picked the design on 31 December 2026
("ok do it"; canvas "SafeNest videos and Growth page", 5 boards). The screens
were built one piece at a time: the website (done), the Growth page (F9,
done), the version label (F11, done in the web app; written in the phone app,
which waits for "build"). The canvas is deleted, as all three are built.

**Where it stands (31 December 2026):** everything that needs no screen is
built and live, behind switches that are all off: `app/growth.py`, 149 tests
in `tests/test_growth.py`. The website part is done and live: the advert on
the home page, the how-to video on the guide, the guide in 5 steps (F3, F10),
and the words about "how the link comes" follow the No waiting switch (F1).
The Growth page is done and live: Administration → Growth, with every switch
and number (F9). The version shows on every page of the web app (F11, live).
What is left: a phone build for the phone app's version line, and a pick of
where the version goes on its pages that have no bottom bar (F11); the pay
page (F5); and the things only the owner can give (F4, F5). The guide
pictures are done and live (F3, design B). Added 1 January 2027: the Mac copy
signed by Apple (F12). Version 3.50 is signed, Apple accepted it, and it has a
link of its own (`/api/public/download?platform=mac&format=dmg`, live). From 1 January 2027
Mac customers get it from the email's personal link, on a page that also
shows their key to paste once (F12). Nobody has opened the signed copy on a
real Mac by hand yet.

**F1 changes a rule, so it is built switched off.** On 23 December the owner
ruled out any self-serve or instant trial: each request is approved by hand
(see "Not in scope" below). F1 sends the licence and the download by
themselves once the email is confirmed, which is exactly that. It was
suggested again on 31 December without this list being read first, which was
a mistake; the owner then asked how it works and said to build it. The rule
changes only when the owner turns the switch on.

| # | Item | State | Needs |
|---|---|---|---|
| F1 | No waiting: a "confirm your email" step, then the licence and download by themselves (6 months, 5 sign-ins, at most 20 a day; all three can be changed) | **Built 31 December 2026, live, switched OFF.** With it on, the form sends only a "Confirm your email" email. The link opens a page with one button; the button is what confirms (mail scanners open links, so opening the link gives nothing). Then the licence goes out the same way the Approve button sends it, and the owner gets a "New customer" email to read. Past the daily limit, or when the email already holds a licence, the request waits for the owner as before. The Licences list marks who was asked to confirm and who did (`confirm`). **The website follows the switch (31 December 2026):** after the form it says "One more step… press Confirm my email" when the answer carries `confirm`, and the sentences on the home page and in the guide about how the link comes are cut or kept at serve time (`<!--if:confirm…-->`, see CLAUDE.md 14.15). **The Licences list shows it (31 December 2026):** a small label under a waiting request, "Email not confirmed yet" or "Email confirmed"; seen on a throwaway copy with example requests. Not seen: a real confirm email in a real inbox | The owner turns it on. It changes the "no trial" rule below |
| F2 | Follow-up email to people who got the link and did not download: after 2 days, once more after 7, then no more | **Built 31 December 2026, live, switched OFF.** Never to a copy that was downloaded or opened, never for a licence that is withdrawn or over a month old, never within a day of another download email, never at night, at most 20 in one pass. It carries a fresh link. It says "watch the video" only when the guide really has the video | The owner turns it on |
| F3 | The two videos on the website; real pictures in the guide | **Web copies made and the server can serve them (31 December 2026, live):** `backend/storefront/video/` holds `safenest-advert` (1 min 27 s, 5.6 MB) and `safenest-how-to` (2 min 13 s, 10.5 MB), each as 720p `.mp4`, a `.webp` cover and `.vtt` subtitles, served at `/storefront-video/<name>`. Plays are counted by `POST /api/public/video-play`. **On both pages since 31 December 2026 (live, looked at on a computer and at phone width):** the advert is the "See SafeNest in 90 seconds" card on the home page, right under the first section; the how-to video is at the top of the guide beside the 5 steps. A video loads only when Play is pressed, and each page view counts one play at most (`storefront-video.js`). The Growth switches `videos.home` and `videos.guide` take a video off its page at once, and the words that mention it go with it. Not seen: a video played on a real phone. Guide pictures: **done and live, 31 December** (the owner picked B). "The steps in pictures" is under the five steps: the form, the real setup window, and the Welcome screen with 3, 4 and 5 pinned on its three cards; on a phone or tablet the three cards are shown one by one. All are real screens with example answers (Priya, `your-name.safenesthub.in`). A picture opens full size when pressed (a link to its own file, no script). `your-name` and `yourname` are reserved, so nobody can own the address in the pictures. Step 2's words now match the window: one window, a password, one button. Seen at computer, tablet and phone width on a copy of the page; the live page answers with all six pictures. Not seen on a real phone | Nothing |
| F4 | Phone app on Google Play and the App Store (the same as E9) | Not started. The Growth settings hold the two store links for when they exist | Owner's accounts |
| F5 | A way to pay ₹499 | Not started. The settings hold the price, a UPI ID, the name paid to, and a payment link. With a payment link saved, the reminder emails (F6) can already use it. The page a customer pays on by UPI is not built (`PAY_PAGE_READY` in `growth.py`) | Owner's UPI ID or payment link |
| F6 | Emails 14 days and 3 days before the free time ends | **Built 31 December 2026, live, switched OFF, and it cannot be turned on yet:** the button in them is "Continue for ₹499" and it needs somewhere to go (F5). Only to a copy somebody opened. Once for each end date, so a renewed licence is reminded again next year. A paid year is not called "free time" | F5 first |
| F7 | Renewal by itself: the copy fetches its new date, with no key to type | **Both sides built 31 December 2026. The supplier's side is live (`POST /api/licence/renew`). The copy's side reaches customers only with the next desktop build**, expected to be 3.51 (`RENEWS_BY_ITSELF_FROM`). A copy on 3.50 or older never asks, so its owner must still be given the new licence to put in. **A fault found and fixed on the way:** "Renew or extend" re-signed every licence with ONE sign-in, whatever the family had, and crashed on a licence that never ends. It now keeps the licence's own number. Nobody was harmed: the live system had 1 licence, never renewed | A desktop build ("build"), then "publish" |
| F8 | Website watcher: one check a minute, every failure kept with its reason | **Done 31 December 2026 (live).** `app/sitewatch.py`, tables `site_days` and `site_outages`, `GET /api/admin/site-watch`, 13 tests. Its screen is card 8 of the Growth page (up time, the last failure, "All failures"). **The email to the owner on a long failure is built, switched OFF** (after 5 minutes down; one email for each failure) | The owner turns the email on |
| F9 | A Growth page in Administration: every item above with its numbers and its switches | **The numbers and the switches are built and live** (`GET` and `PUT /api/admin/growth`; every change is written to the audit log with who made it). Added 31 December 2026 for the page: people using it now, licences ending in 30 days, and `GET /api/admin/growth/email/{which}`, which gives each Growth email as it would be written today, sent to nobody. **The page is done 31 December 2026 (live): Administration → Growth** (`screens/Growth.tsx`; on a phone, Profile → Administration → Growth). The road from asking to using, then 8 cards with their switches and numbers, and "Read the email" beside each email. A number or a link is saved only by its Save button; the three switches that email customers ask first. Where the picked design showed something the server does not have, the page says what is true instead: the store links are "kept, not used yet", the UPI pay page and "mark as paid" are "not made yet", renewal has no switch, the watcher is always on. Pressed on a throwaway copy (computer and phone width, light and dark): every switch, the number range, a refused link, the three email readers, the failures list. Not seen: the page on the live site with real numbers (it needs the owner's sign-in), and with email set up | Nothing. Store links, the pay page and guide pictures fill in as F3, F4, F5 are done |
| F10 | The guide in 5 steps instead of 6, because both videos say "step 1 of 5" | **Done 31 December 2026 (live).** Asking and the email are one step now. Step 1's words follow the No waiting switch | Nothing |
| F11 | The version on every page, small and light, in the web app and the phone app (asked 31 December 2026) | **Web app: done 31 December 2026 (live).** "Version 3.50" at the bottom of the left menu (it stays there when the menu scrolls; the narrow rail shows the number only), at the right end of the top menu, and as one thin line above the bottom bar at phone width. Only after sign-in. Not inside the editors, not over the photo or video viewer, not on a phone held sideways. Profile → Licence & updates said a fixed "2.0" on every copy and now says the real version. Seen on a throwaway copy: every menu layout, light and dark, phone width. Not seen: on the live site with the owner's sign-in, or on a real phone. Live means this computer's own site: a customer's copy carries its own web app, so it shows the label from the next desktop build (3.51). **Phone app: written 31 December 2026, not built** (`safenest-mobile`, commit only). The same thin line above the bottom bar, on every tab, showing the phone app's own version (2.0.16 now), which is a different number from the computer's. Analyze clean, the whole test suite passes (1638), seen in the pictures of the shell. Untested on a device. **Open:** in the phone app a page opened on top of the tabs has no bottom bar, so it shows no version. Where it goes there needs a pick (a design first) | "build" for the phone app, and for the desktop (customers' copies). A pick for the phone pages without the bottom bar |
| F12 | The Mac copy signed by Apple, so it opens with a double-click and no warning (asked 1 January 2027: "sign the copy and keep it ready") | **Signed, accepted by Apple, kept, and handed out at its own link (1 January 2027). No page links to it, so customers do not get it yet.** The owner said "sign", and run `53099616543` in `safenest-mobile` (commit `cdce15d`, pushed by itself) took under eight minutes. What the run showed: the 3.50 copy it fetched matched the hash in `mac-sign/request.json`; 242 program files signed with the hardened runtime, none missed; the program started on the Mac runner and was still running 25 seconds later (nobody looked at its screens); Apple said **Accepted**, with no notes, for the app and for the disk image; Gatekeeper answered "Notarized Developer ID" for both; the `.tar.gz` unpacks with its seal whole in both ways the updater unpacks. The name on the certificate is not in the public log. **Checked again on this PC** (`python packaging/fetch_mac_signed.py`, 19 tests): it was signed from our own 3.50 copy, and inside the app nothing changed but the signatures (303 links and 467 files identical, the code of all 242 program files unchanged, 2 plain files moved to Resources, `licence.json` inside and nobody's licence). **Kept in `releases/mac-signed/3.50/`**: a disk image (`.dmg`) and a `.tar.gz`, about 170 MB each, with their hashes, the job's record and Apple's two logs. Not in `dist-app/`, which a clean build empties. **The link (owner: "do it", the same day; live):** `/api/public/download?platform=mac&format=dmg` gives the signed disk image of the current Mac version as `SafeNest-3.50.dmg` (`app/mac_signed.py`, 10 tests). The server checks the file against the job's hash list before serving it. Checked through the public address: right type, right length, first and last megabyte identical to the kept file. The plain Mac address (without `format`) is unchanged, and must stay so: `/install-mac.sh` and the signing job both fetch the unsigned tar from it. **Found while doing it: the website's own Mac download is hidden (E1).** Mac customers download from the email's personal link, which is the unsigned copy with their licence inside. So the link above reaches a customer only when somebody gives it to them. **Not seen: the signed copy opened on a real Mac by a person.** Certificate: team `P57Y6ND67Y`, ends **31 January 2028**; the key, the request file, the certificate and the renewal steps are in `C:\Users\Pro-TEAM\.safenest-signing\mac` (copy in `D:\SafeNest signing backup\mac`); never make a second key and never cancel a certificate. The signing runs in the phone repository (`.github/workflows/sign-mac.yml`, `mac-sign/`) because the Apple ID and app password Apple's check needs were already stored there. It is not a build. To sign a later version: put its number and sha256 in `mac-sign/request.json` and push (ask the owner first). A new Mac release has no signed copy until that is done, and the link answers "not ready" for it | **The owner's pick for Mac customers:** (1) the email's Mac link gives the signed disk image and the customer pastes the licence key once (the download page shows the key with a Copy button; "no key to paste" changes for Mac; page design to be shown first), or (2) stay as today until a desktop version in which a signed copy fetches its own licence from a short code (needs a desktop build and a new signing run). After that the updater (it re-signs ad hoc, which strips Apple's seal). Tried like a customer on GitHub's Mac on 1 January 2027 (safenest-mobile `try-mac.yml`, run `53109944763`): downloaded from the link, macOS accepted the disk image and the app, the first-run window showed, and once an account existed its pages answered. **Live for Mac customers from 1 January 2027** (`78bf619`): their email link opens a page with the signed download and their key to paste once; emails changed to match; a new Mac release falls back to the unsigned copy until its signing run is fetched. Written for desktop 3.51 and waiting for "build" (then "sign"): one press to activate instead of a paste, and an in-app update that keeps Apple's seal (`test_sealed_update.py`; neither has run on a Mac). Still open: the hidden storefront block and `install-mac.sh` text. Still not seen: a person opening it on a real Mac and pasting a key; the link can be sent to anyone who has one |

Asked about, not asked for: the spare copy in one press, a Windows
code-signing certificate (see E4), and a Docker image for NAS and Linux.
Suggested 1 January 2027 for the computer's program ("the tiny app"), not
asked for: a small icon near the clock that shows it is starting or running
(there is none; after a double-click nothing shows until the browser opens),
and the Setup's last page, which still says "It opens in your browser, where
you create your account" although the account is made in the small window
before the browser (`app/installer.py`, `FinishedLabel`; it needs no desktop
build).

## G — Security re-audit (1 and 2 January 2027)

The owner asked for everything to be checked again "like an expert security
officer", for the Mac, Windows, Android and iPhone apps, with several helpers.
Five helpers each read one part; every finding was then checked again in the
code before it was counted. Nothing was changed while checking.

Passed: all 994 backend tests; 410 routes tried with two members (no member
could read or change another's records); no known-vulnerable packages in the
server, the web app or the phone app (one Pillow warning, for a part that is
not used); the website's security headers; the signature on the published
Android app; sign-in and pairing.

49 points were found (6 high, 24 medium, 19 low). **The details are not in
this file or in `SECURITY_TRACKER.md` on purpose:** both repositories are
public, and a list of open problems with file and line numbers tells anyone
where to look. They are kept on the publisher PC only, in
`backend/private/security-audit-2027-01-01.md` (that folder is never
committed), with the state of each point. Each point moves into
`SECURITY_TRACKER.md` once it is fixed everywhere it runs.

State on 2 January 2027, after the owner asked to fix every point: 39 are
fixed in the code or the settings and tested (all backend and phone tests
pass). GitHub's secret scanning, push protection, Dependabot alerts and
approval for every outside pull request are on for both repositories, and
the domain now says that no mail is sent from it (SPF and DMARC). Still to do:

- The six small screens are built (the owner said OK to the design board on
  2 January 2027): the account check after a QR code or a link, the password
  box before removing a device or signing the others out (web and phone), the
  licence screen (a key from a link only fills the box and shows whose
  licence it is), the offline-licence screen and the Mac "Phones on this
  Wi-Fi" row. The web part is live; the rest goes out with the builds below.
- The server fixes are live (restarted 2 January 2027; 13 of them are in
  `SECURITY_TRACKER.md` Phase 8). Still: a desktop build ("build") and a Mac
  signing run ("sign") for customers' copies, a phone build, and a push for
  two workflow fixes (pushing the Mac signing files starts a signing run).
- The owner: BitLocker on D:, a copy of the signing keys kept off this PC,
  passwords on every Windows account, Minimum TLS 1.2 in Cloudflare, and a
  yes for the script that locks the signing keys' folders on this PC.
- Decisions: whether one licence may run on a second computer, and TLS for
  phones on home Wi-Fi (accepted as later on 16 December 2026).

## Not in scope — decisions, not a backlog

**No trial** (owner, 23 December 2026). A customer requests a licence and the
owner approves it by hand. Do not suggest a self-serve or instant trial again.
**31 December 2026:** the owner asked for F1 above, which is one. Until its
switch is turned on, this rule stands.

Sharing with named people, public links, shared albums, comments,
collaboration, Docs-style editors. A Selfies category: nothing recorded
distinguishes one, since the stored EXIF has make and model but not which
camera took it.

## Cannot be checked here

Face precision and recall — needs real photographs. Scale beyond 10k items —
needs infrastructure. **Anything about how the phone LOOKS or BEHAVES:** no
Android SDK and no Xcode on this machine, so `flutter analyze` and the tests
prove it compiles and the logic holds, and prove nothing about the screen.
Every visual bug so far was found by the owner, not by CI.
