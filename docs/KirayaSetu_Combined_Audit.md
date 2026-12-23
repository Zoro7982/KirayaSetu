# KirayaSetu — Combined Security, Data and UI/UX Audit

**Date:** 22 December 2026 • **Build:** same archive as the 19 December UI/UX audit • **Items:** 186 (154 from that audit, 32 new)

## Verdict

**Do not put real tenant data in this build yet.** The 19 December audit is a sound UI/UX backlog, but it was not a security review. The most serious problems are underneath the screens: PIN accounts can be attacked outside the app's lockout, any account can be locked by a stranger, and a signed-in tenant can create approved payments and replace the proof afterwards. Fix those first; most screen redesign can wait.

## Fix first, in this order

| Order | Items | What to do | Why now |
|---|---|---|---|
| 1 | S01, S02 | Rebuild PIN passwords with a server secret; make locks expire | Account takeover and lockout, admin included |
| 2 | K01, K02, K03 | All tenant payments pending; database sets expected rent; reject any payment | Money records can be forged |
| 3 | S03–S07 | Tighten storage and table rules; add a test for each | Tenants can change records and proof |
| 4 | R01 | Add table grants | A fresh deployment would likely not work |
| 5 | E01, E02, E03, K04 | Period-correct rent, real totals, IST dates | Wrong figures |
| 6 | C17, R06, H02, B04, C02 | Safe saves and honest status messages | Lost or partial data |
| 7 | J01, D10, R03, R04, R02, S10 | Mask IDs, notice and deletion, review Aadhaar collection | DPDP date is 13 May 2027 |
| 8 | B03, R07, S11 | Account recovery, backups, dependency upgrades | Before onboarding users |

Then test with real tenants and owners, and let that decide the order of the remaining UI items.

## Priority counts

| Priority | From 19 Dec | New | Total |
|---|---|---|---|
| P0 | 10 | 5 | 15 |
| P1 | 94 | 19 | 113 |
| P2 | 47 | 8 | 55 |
| P3 | 3 | 0 | 3 |

P0: fix before any real use. P1: first release. P2: polish and scale. P3: optional.

## What was checked, and what was not

- Applied all 12 migrations to a local PostgreSQL 16 with stand-ins for Supabase's `auth` and `storage` schemas, then ran attacks as a signed-in tenant. A control check (tenant changing their own rent) was correctly blocked.
- Rendered 18 web pages in English and Hindi at 360×740 with made-up data (36 renders) and ran axe-core on each.
- Ran the existing tests (18 passed) and `pip-audit`.
- Read the main auth, payment, upload and sync paths. This was not a line-by-line review of all code.
- **Not done:** no live Supabase project, no Android device or APK run, no load test, no screen-reader or user testing. Not a full penetration test or legal opinion. Reproduce S01–S07 and K01 on a staging project.

"Check" column for 19 December items: **Confirmed** (27) and **Adjusted** (6) were re-checked this time; **Carried** (121) are reproduced as written and not re-verified.

## New findings: security and access

| ID | Priority | Finding and evidence | Recommended fix | How checked |
|---|---|---|---|---|
| S01 | P0 | A PIN login is a normal Supabase password built from a fixed, predictable pattern around the 4 digits (`auth-pin/index.ts`). Someone with the pattern and the publishable key can call the Auth token endpoint directly, skipping the app's lockout. The default limit is 150 requests per 5 minutes per IP, so all 10,000 PINs take about 5.5 hours from one address. Admin accounts are included. | Derive the password inside the Edge Function using a server-only secret. Migrate or reset every PIN account. Move admin off PIN login. | Code reading; not tried against a live project |
| S02 | P0 | Anyone who knows a phone number or email can lock that account: 7 wrong attempts over about 67 minutes of waiting sets an admin-only lock. The message says 24 hours, but `checkLockout` never expires it. This works on the admin too, who then has nobody to unlock them. | Make every lock expire. Throttle by IP as well as account. Give admin a separate recovery path. | Code reading |
| S03 | P0 | A tenant can overwrite their stored files at any time, including payment screenshots after the 18-minute window and ID documents after approval, because the storage update policy has no time or status check. | Remove tenant update rights on stored files. Upload replacements under new names and keep the old ones. | Tested on local Postgres (storage is a stand-in) |
| S04 | P1 | A tenant can set their own `email_verified`, `occupants_count` and `phone` through the data API. `email_verified` feeds the mandatory email check at login. | Allow tenants to update a named list of columns only; block the rest in the guard trigger. | Tested on local Postgres |
| S05 | P1 | A tenant can rewrite an approved co-resident's name and ID number by moving the row back to `pending_add`, and can deactivate a co-resident with no owner approval. | Lock identity columns and `is_active` on approved rows; accept changes only in `pending_payload`. | Tested on local Postgres |
| S06 | P1 | Every signed-in user can read every owner row, including phone, email and property address (`using (true)`). | Limit to own record, own tenant's owner, and admin. Serve the public owner picker with minimal fields. | Tested on local Postgres |
| S07 | P1 | Owner write policies check role and ownership but not approval or active status, so a pending or deactivated owner can still write through the API. | Require approved and active in owner write policies. | Code reading |
| S08 | P2 | A tenant can rewrite the text of their own notifications, not only mark them read. | Allow updates to `is_read` only. | Tested on local Postgres |
| S09 | P1 | Android keeps the refresh token in SharedPreferences. Web logout only deletes cookies, so the refresh token is not revoked. | Use platform secure storage on Android; call Supabase sign-out on logout. | Code reading |
| S10 | P1 | Android uploads the chosen image unchanged, so photo metadata such as location can be stored. The web path re-encodes images. | Re-encode on device or process all uploads server-side. | Code reading |
| S11 | P1 | `pip-audit` reports published advisories for pillow 11.1.0, starlette 0.41.3 (pulled in by fastapi 0.115.6) and python-dotenv 1.0.1. Pillow parses user uploads. Which advisories are reachable was not checked. | Upgrade, run tests, and add the audit to CI. | pip-audit |
| S12 | P2 | `/auth/callback-fragment` accepts posted tokens without confirming this browser started the sign-in (login CSRF). `redirect_to` checks only for a leading `/`, which also allows `//other-host`. | Require the PKCE cookie; allow only known local paths. | Code reading |
| S13 | P2 | Login answers "No user found" for unknown identifiers, so anyone can test which phone numbers are registered. | Use one message for unknown user and wrong password. | Code reading |
| S14 | P1 | Admin impersonation creates a real user session, and no record of it or of actions taken inside it was found. | Log who, whom, when and why; mark actions; shorten the session. | Code reading |

## New findings: money

| ID | Priority | Finding and evidence | Recommended fix | How checked |
|---|---|---|---|---|
| K01 | P0 | A tenant's non-cash payment is approved automatically. The database accepted ₹999,999 for January 2031, with a made-up transaction ID, a screenshot path pointing to no file, and `expected_rent` set to ₹1. The README describes non-cash approval as intended, so this is a product decision to revisit. | Make every tenant-logged payment pending until the owner confirms. Set `expected_rent` in the database. Validate month range and that the file exists. | Tested on local Postgres |
| K02 | P1 | The same transaction ID was accepted twice. | Unique constraint per owner on transaction ID, ignoring rejected rows; warn on likely duplicates. | Tested on local Postgres |
| K03 | P1 | The web screens offer approve/reject only for pending payments, so an auto-approved one has no reject button. The review notice is worded for cash only. | Let the owner reject or reverse any payment, with a reason and history. | Code reading |
| K04 | P1 | Web billing month and default date use the server clock. On a UTC host, from 00:00 to 05:30 IST on the 1st the default is still the previous month. | Compute dates in Asia/Kolkata everywhere. | Code reading |
| K05 | P2 | Several list queries have no paging. Supabase caps rows per request (1,000 by default), so totals could be silently cut as data grows. | Aggregate in SQL and page lists. | Code reading; not load-tested |

## New findings: deployment, data lifecycle and compliance

| ID | Priority | Finding and evidence | Recommended fix | How checked |
|---|---|---|---|---|
| R01 | P0 | The migrations grant no table access. Since 30 May 2026, new Supabase projects no longer expose new `public` tables to the Data API automatically, so a fresh setup following the README would likely fail with "permission denied". Existing tables keep their grants. | Add explicit GRANT statements (least privilege, RLS still on) and test on a new project. | Code reading and Supabase changelog |
| R02 | P1 | The UI promises 6-month retention and a 14-day restore window, and dates are stored, but no scheduled job was found that deletes anything afterwards. | Scheduled purge of rows and files, with a log. | Code reading |
| R03 | P1 | India's DPDP duties on notice, consent, security safeguards, breach reporting and erasure apply from 13 May 2027, under five months away. | Plain-language notice at collection, deletion and access requests, breach runbook. Get legal advice. | Published summaries; not legal advice |
| R04 | P1 | The app requires Aadhaar number and copy for tenants and co-residents. UIDAI is moving private checks toward registered offline verification; a secondary source says there is no blanket photocopy ban. | Offer other ID types in place of Aadhaar, or take masked Aadhaar. Confirm the legal position first. | Secondary sources |
| R05 | P1 | If deployed on Vercel, request bodies are capped at 4.5 MB by default, while one onboarding can carry several 2 MB files. The 20 MiB limit is opt-in. | Upload files directly to storage with signed URLs. | Vercel changelog; not reproduced |
| R06 | P1 | Owner "add tenant" also saves in separate steps (profile, documents, members, login), so a failure leaves a partial record. | One server operation with idempotency; resumable uploads. | Code reading |
| R07 | P1 | A free Supabase project can pause after 7 days of low activity, and the repository has no backup or restore procedure. | Scheduled exports of database and files; test a restore; consider a paid plan before real users. | Supabase docs |
| R08 | P1 | The 18 existing tests pass, but none exercise the database access rules, and there is no CI workflow. | Add rule tests for every S and K item and run them on each push. | Ran pytest |
| R09 | P2 | `render.yaml` does not set `APP_ENV=production`; unless set by hand, as the README says, session cookies lack the Secure flag. | Set it in the blueprint. | Code reading |

## New findings: interface

| ID | Priority | Finding and evidence | Recommended fix | How checked |
|---|---|---|---|---|
| U01 | P1 | Low text contrast flagged as serious by axe on most signed-in pages. | Fix token colours and faded button states to 4.5:1. | axe on rendered pages |
| U02 | P2 | Login heading says "Mobile & 4-Digit PIN" while the form also takes email and password. | Title it "Sign in". | Rendered page |
| U03 | P2 | A rent increase notice is styled like an error, in red. | Use an information or attention style. | Rendered page |
| U04 | P2 | axe flags nested interactive controls on the admin page and links told apart only by colour. | Separate row toggle from actions; underline inline links. | axe on rendered pages |

## The 19 December UI/UX register

Original wording and priorities are kept. Evidence references inside these rows are the original audit's.

### A. Cross-platform architecture, navigation, hierarchy

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| A01 | P1 | Web and Android role navigation differs. Owner web mobile has five text tabs including Add tenant, while Android uses four icon tabs. Sources: base.html, owner_views.py render_owner_screen. | Standardize destination names/order and selected state. Add tenant as contextual CTA; put archive under tenant filters or More. | Carried |
| A02 | P1 | Web mobile footer is text-only, 12px and no explicit 44px min-height; five destinations plus counts can crowd Hindi. CSS .bottom-nav. | Icon + short label; 48dp/44px target; safe-area padding; verify 320–430 px, large font and Hindi. | Carried |
| A03 | P1 | Settings is excluded from owner mobile footer and linked in dashboard banner in 12px text. | Profile/account menu available from every authenticated screen. | Confirmed |
| A04 | P1 | “KirayaSetu” used as Android app bar title on multiple tabs instead of screen title. main.py / ui_helpers.py / view render functions. | Show Home, Tenants, Payments etc. Add proper contextual titles and back navigation. | Carried |
| A05 | P2 | Desktop max width 960px and same mobile-card pattern for dense admin records. static/styles.css. | Role-based desktop shell, max-width 1200–1440, sidebar 224–256px, desktop tables; keep forms constrained to readable width. | Carried |
| A06 | P2 | Page heading hierarchy weak: none of 29 sample renders contains H1; some start directly with alert cards or h2. | One semantic heading, short purpose line if necessary, consistent action toolbar. | Confirmed: No H1 in any of 36 renders. |
| A07 | P1 | On Android, system back changes tab to 0 or exits subview, without unsaved form guard. Language toggle also rerenders. | Preserve scroll/filter state, warn on dirty forms and implement route-aware history/back. | Carried |
| A08 | P2 | Always-visible logout at top (web and Android) competes with tasks. | Put Logout in account menu; confirm only if unsaved data exists. Keep language selector visible at onboarding. | Carried |
| A09 | P2 | Brand block repeated in Android appbar + login hero; browser login is 2 large competing cards. | Single brand area with one-line benefit; separate sign-in and registration. | Carried |
| A10 | P2 | Owner dashboard includes “max 500,” infrastructure language rather than useful task status. | Show occupancy and tenant counts; surface actual limits only when approaching them. | Confirmed: Seen on owner dashboard. |
| A11 | P2 | Inline styles across templates and hardcoded per-view colors / labels on Android. | Shared design tokens, documented components (button, field, badge, alert, summary card, sheet, dialog, table), cross-platform parity. | Carried |
| A12 | P1 | Destructive actions appear near routine work: Android delete card even before co-resident/payment summaries, owner approve/reject inline, vacate on tenant home. | Keep common actions first; use separate Move-out and danger zone sections; red reserved for actual danger. | Carried |

### B. Authentication, onboarding and account recovery

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| B01 | P1 | Web login includes both full login and tenant registration in two columns; registration appears below login on narrow screens. login.html. | One sign-in card, “Create account” action, then choose Owner or Tenant. Separate dedicated tenant registration route. | Confirmed |
| B02 | P1 | Combined email/mobile and password/PIN fields don't explain which combination applies; web password field no reveal. | Use “Email + password” and “Mobile + PIN” choices, or smart identifier detection with explicit credential label and numeric keyboard. Add accessible reveal. | Carried |
| B03 | P1 | No discoverable forgot password, forgotten PIN or recovery path found in web/Android screens or route list. | Add verified recovery by email, owner-assisted PIN reset where applicable, contact support, clear recovery success and fallback. | Confirmed: No recovery route found in either client or the auth function. |
| B04 | P0 | Android start_lock_timer sets login_btn.disabled=True and on finish only validator.refresh, which updates bgcolor, not disabled. auth_views.py lines 385–405, ui_helpers.py refresh. | Explicitly re-enable on expiry where valid; reliable server expiry, preserve identifier, test timer completes and login works. | Confirmed: Nothing sets the button back to enabled. |
| B05 | P1 | Locked account says only admin can unlock but no help/contact or request unlock visible. | Explain next step, wait until exact local time, support contact and what information to give. Never expose sensitive debug info. | Carried |
| B06 | P1 | Owner picker preselects first owner in Android and browser select defaults first option; Google completion defaults Tenant. | Require explicit confirmation, show property/address/owner code, searchable picker or invitation code/QR; warn before submitting. | Carried |
| B07 | P1 | Web & Android public owner fetch swallow errors and produce “No approved owners” state; no distinct network failure on web. login_page / _fetch_public_owners. | Separate zero-result and error; retry, retain cached last-known choices with freshness, enter owner ID manually if supported. | Carried |
| B08 | P2 | Dropdown lists owners and Android disables search. Long list is difficult at scale. | Search by code/name/property; allow invitation link and copyable owner code. | Carried |
| B09 | P1 | Owner registration’s low-emphasis 12px link; hard to discover. | Role choice with plain-language cards and distinct Owner CTA. | Carried |
| B10 | P1 | Google sign-in links used on login and registration with same web path; complete role screen defaults tenant. | Preserve intent (sign in, join as tenant, register property). Let returning users skip registration; confirm selected role before completion. | Carried |
| B11 | P2 | Android Google OAuth waits in browser-handoff dialog using polling, timeout after roughly 3 minutes without explicit retry in dialog. | “Continue in browser” progress, Retry, Cancel, foreground return/resume handling, use secure app-link flow where supported. | Carried |
| B12 | P1 | Verify-email screen gives resend/check/back but no straightforward pending email correction; old-account verification can look dense. | Show recipient, change email, resend countdown, open mail app, clear confirmed/expired/invalid states. Do not claim delivery if only queued. | Carried |
| B13 | P1 | Existing assisted mobile/PIN users are gated by mandatory email verification; may be low-tech users. auth guard, Android main. | Explain requirement before setup; assisted verified-email path, support and recovery options; verify account policy. | Carried |
| B14 | P1 | Language switch reloads web route and rebuilds Android forms, potentially discarding in-progress entries. | Update language in place, preserve non-sensitive draft, or warn if dirty; language first at onboarding. | Carried |
| B15 | P1 | No visible onboarding consent/explanation before collecting Aadhaar, email, co-resident data. | Short privacy notice before collection, why each field is needed, who sees it, retention and contact; validate policy with appropriate experts. | Confirmed: No privacy or consent text found in templates. |
| B16 | P2 | Mixed “register,” “submit,” “save” and “complete registration” copy. | Use task-specific CTA: Create account, Verify email, Submit profile, Send to owner. | Carried |

### C. Form interaction and identity documents

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| C01 | P1 | Tenant onboarding and owner add tenant contain large forms, with dynamically repeated co-resident cards and mandatory documents. | Short stepper 1 Personal & room, 2 Identity, 3 Emergency contact, 4 People, 5 Review; save progress with minimum sensitive data. | Carried |
| C02 | P0 | Web form errors often redirect to GET and original inputs/files are not retained (app/main.py tenant_save_profile and others). | Return field-level errors and preserve valid non-file values; upload as staged draft with secure temporary identifiers; avoid storing IDs/passwords in localStorage. | Confirmed: Errors redirect, so typed values are lost. |
| C03 | P1 | Changing co-resident quantity down deletes already entered fields/files (JS renderCoresidentSlots). Android rebuild logic needs equivalent retention test. | Add/remove individual person cards; confirm removing a populated person; stable IDs and preserve untouched cards. | Carried |
| C04 | P1 | Enter “0” even when living alone is required. | Choice: “I live alone” / “Others live with me”, then add person; keep required data rules after choice. | Confirmed |
| C05 | P2 | Optional secondary ID appears as three fields regardless of choice. | Collapse into “Add another ID (optional)”; reveal correct document rules only when selected. | Carried |
| C06 | P1 | Browser rejects files >2MB before compression; Android same 2MB validation without image resizing. | Accept supported original images within reasonable input cap, resize/re-encode locally then validate final size/legibility. Keep server storage cap if necessary. | Confirmed: 2 MB check runs before compression. |
| C07 | P1 | JPG and PDF only, PNG screenshots/HEIC likely unsupported. | Accept common image format inputs and convert to JPEG before upload; avoid silently converting PDF. Explain fallback for unsupported format. | Confirmed |
| C08 | P1 | Upload controls show file name/size but no preview/replace/remove workflow in shared native helper; web native file field feedback is basic. | Camera / Photos / Files, preview, file name/size, replace/remove, quality check, upload progress, cancel/retry, distinguish selected from uploaded. | Carried |
| C09 | P1 | Upload picker's Android dialog title hardcoded English. ui_helpers.py pick_doc. | Translate all instructions and errors. | Confirmed |
| C10 | P1 | No global retry-saving state or upload progress in standard web posts; JPEG compression disables button without explanatory text. | Button becomes “Preparing photo…” then “Uploading…” with progress/indeterminate state. Disable duplicates, retain inputs on error. | Carried |
| C11 | P1 | JS numeric sanitization strips nondigits and keypresses +/-, may transform pasted values or country-code phone numbers silently. | Use field-specific validation and normalization; correct invalid input with message; make +91 prefix explicit, accept paste. For IDs use strings preserving leading zeros. | Carried |
| C12 | P1 | Many web labels are not associated with input IDs (60/197 in sample set). JS-generated members likewise. | Unique IDs, label for, aria-describedby for help/error, fieldset/legend for groups; screen-reader review. | Carried |
| C13 | P1 | Disabled-looking but clickable submit buttons (“btn-incomplete”, Android bgcolor changes), web aria-disabled=true yet handles click. | Prefer always actionable primary submit with errors on tap, or genuinely disabled with concise reason and progress; semantics match behavior. | Carried |
| C14 | P2 | Red heavy borders, bold titles and text across every missing field can overwhelm. | Inline concise error + icon; top summary with links; only validate after interaction/submit; keep first invalid scroll and focus (good existing feature). | Carried |
| C15 | P2 | Hometown/previous address and relations generic text fields; unclear example/format. | Example, address multiline and relation suggestions, “Other” free text; avoid forcing artificial address structure. | Carried |
| C16 | P1 | Owner and tenant forms lack reliable save-later and data retention when navigating/refreshing. | Explicit saved draft with expiry and secure storage for sensitive details; show completed sections, resume draft, discard confirmation. | Carried |
| C17 | P0 | New tenant profile created before all document/member uploads are completed, multiple sequential calls (tenant_save_profile). Partial failure may leave incomplete record. | Stage uploads first and commit atomically via server operation; idempotency; show incomplete account recovery and retry; clean orphaned files separately. | Adjusted: Worse than stated: after a failed upload, retry takes the edit path and never saves co-residents. Owner-side add tenant is also multi-step (see R6). |
| C18 | P2 | Required/optional indicators inconsistently used e.g. payment month, owner property-name settings. | Consistent required semantics; use “(optional)” and exact requirements near affected fields, align web, Android and server. | Carried |

### D. Tenant dashboard, household, alerts and account settings

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| D01 | P1 | Approved dashboard still displays “Subject to Owner Approval” next to approved status. tenant/dashboard.html, and owner card in Android. | State-specific approved/pending/rejected message; owner contact separate from approval. | Confirmed |
| D02 | P1 | Unread notifications all rendered above rent summary in web dashboard; can bury task CTA. | One “Action needed” section with up to 2 prioritized events; alert inbox link. | Carried |
| D03 | P1 | Tenant dashboard emphasizes rent and approved paid but lacks explicit remaining due and treatment of pending payments/credit. | Show month, rent, approved paid, outstanding, pending separately, data timestamp. | Confirmed |
| D04 | P1 | Rent not set still tagged unpaid by web owner/tenant and Android status computation. app/main.py, owner_views.py, tenant_views.py. | Add “Rent not set” distinct neutral state, don't label overdue or suggest payment until owner resolves. | Confirmed: A tenant with rent ₹0 renders as Unpaid. |
| D05 | P1 | Tenant dashboard native contains static summary but no clear Record payment CTA; no occupant count emphasis. | Primary “Record payment”, secondary “View history”; People shortcut; owner call action. | Carried |
| D06 | P1 | Approved/pending/rejected tenant experiences are largely same dashboard, and available payment/profile privileges may be unclear. | Gate actions by real permissions and explain state; step timeline with rejection reason and resubmit. | Carried |
| D07 | P1 | Native tenant dashboard no self-profile edit or view-own Aadhaar/secondary doc action comparable to web. | Add profile tab/route with edit, docs, security, language, support. | Carried |
| D08 | P1 | Android tenant co-resident tab add form before list; web list first and add form below. | Show current people list + “Add person”; dedicated add sheet/form. | Carried |
| D09 | P1 | Android co-resident list has removal but no edit flow like web; ID type dropdown only four options vs web seven. | Implement edit request, full consistent ID types, current/proposed details, request status/history. | Carried |
| D10 | P1 | Both surfaces display full ID numbers in members and profile views. | Mask by default, authorized detail reveal with purpose, keep full ID off list and dashboard. | Confirmed |
| D11 | P2 | Web member removal request immediately submits with no explanatory confirmation; Android request remove likewise. | Confirmation: name, what changes, owner review, not deleting account. | Carried |
| D12 | P2 | Household cards show status but pending change/resubmission/cancellation not clearly guided. | Request timeline, show prior and proposed values, reason, available correction/cancel actions. | Carried |
| D13 | P2 | Alerts web show raw database timestamp slice; Android notification list lacks timestamp. | Localized timestamp & unread indicator, related action/deep link, mark all read. | Carried |
| D14 | P1 | Native navigation destinations lack unread counts, unlike web badges. | Add semantic badge and count from accurate aggregated data, capped display 99+. | Carried |
| D15 | P2 | Tenant vacate/deletion actions live in home/profile rather than separate workflow. | Move-out card in tenancy details; use deliberate request, expected next steps and archive/export. | Carried |
| D16 | P1 | “Delete profile to change owner” is offered for unapproved users. | Provide safe correction/reassignment request when feasible, rather than account destruction; explicit fallback if policy prohibits reassignment. | Carried |

### E. Payments, rent and financial truthfulness

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| E01 | P0 | Web selected historical month expected rent calculated from current tenant monthly_rent, not historical billing/rent snapshot. owner_payments_page. | Use immutable period-level expected rent and active periods; reconcile arrears/credit. Historical month must not reinterpret old balances. | Adjusted: Each payment does store an expected_rent snapshot, but the client supplies it (K1) and the monthly page ignores it and uses today's rent. |
| E02 | P0 | Rent “effective from” date on web updates monthly_rent immediately via RPC, stores effective date in history (0001 migration owner_update_rent). | Implement actual scheduled effective date semantics, or label “record effective date; applies now” explicitly. Review tenant notification and historical totals. | Confirmed: Rent changes immediately; the date is only recorded. |
| E03 | P0 | Native owner dashboard derives collection from latest 200 payments across months; at 500 tenants may undercount. _fetch_owner_data, render_owner_screen. Web admin sums at most latest 500 while label “Total Approved Payments.” | Query month aggregate / server summary independently of paginated list; label scope. Reconcile against source ledger. | Confirmed: Android reads 200 payments; web admin 500. |
| E04 | P1 | Both default new amount to full monthly rent even when partial payment exists; may create duplicate/overpayment. | Suggest remaining balance, not rent; explicit partial, full, advance/credit handling. Never silently overwrite entered amount. | Confirmed: ₹6,500 prefilled with ₹3,000 already paid. |
| E05 | P1 | Default Cash on form may lead to wrong payment category. | Require deliberate method selection, with icons/labels; “Cash handed to owner”, “UPI/bank already transferred”; no payment initiation implied. | Confirmed |
| E06 | P1 | “Log Payment” potentially unclear to tenant who expects paying in app. | “Record a payment you already made”; pre-submit confirmation lists payer, month, date, amount, method and proof. | Confirmed |
| E07 | P1 | On Android date/month are text fields; native tenant payment always sets payment date to today, unlike web. | Localized month picker/date picker; separate billing month and actual payment date; validate ranges. | Carried |
| E08 | P1 | Android owner payment tab only recent 50 records, not monthly overview or quick record like web. | Month switch with total expected/collected/pending/outstanding, filter by status, search tenant; quick record CTA. | Carried |
| E09 | P1 | Android owner detail logs payment with transaction ID but no optional screenshot/receipt or note equivalent to website. | Match field rules by role, attachment and reference details; ensure backend accepts same semantics. | Carried |
| E10 | P1 | Website shows full edit form for each editable tenant payment; clutter and expiry can hide dirty edits. | Single edit action to sheet/dialog, prefill, countdown uses authoritative editable_until, warn at 1 min; preserve unsaved changes for owner correction request if expires. | Confirmed |
| E11 | P1 | JS tick decrements once per second; background/tab throttling may show stale timer; Android displays static rough m left and no expired update until rerender. | Use absolute UTC deadline and local presentation, refresh on foreground/visibility; disable exact expiry and handle server race gracefully. | Carried |
| E12 | P1 | Android payment editing only amount + note, web also method, transaction ID, replacement screenshot. | Align supported fields and editable policy across platforms; test at boundary. | Carried |
| E13 | P1 | Rejected or locked payment may appear with error badge but no correction pathway. | Show review note, rejection reason, request correction, not misleadingly label ordinary lock as failure. | Carried |
| E14 | P1 | Payment list limited 50 records on web/native; owner detail 36 web/24 native (and 10 visible). No older page control. | Paginate with explicit “Showing latest…” and month filtering; search transaction and downloadable ledger. | Carried |
| E15 | P2 | Receipt evidence opens external browser/private doc links, no payment acknowledgment/receipt download screen. | Detail view with record ID, status, receipt proof, payment history, export/share verified receipt if supported. | Carried |
| E16 | P1 | Formatting differs: web format_inr uses western commas, native uses Indian comma grouping and rounds. Billing month web and native derive local environment date independently. | Shared rupee policy, Indian grouping, whole rupees where business requires; explicit India billing timezone and consistent month labels. | Confirmed: Web uses western digit grouping. |
| E17 | P2 | Owner list “Edit” links to log-payment anchor rather than a specific edit item. | “View payments” or “Record payment”; deep-link to specific payment for edits. | Carried |
| E18 | P1 | Rent changes on Android have no effective-date field or rent history shown unlike web. | Show current vs new rent, change amount/percentage, effective date, reason, confirmation and history. | Carried |
| E19 | P2 | No visible due date, arrears, upcoming payment, or statement concept. | Define rent schedule and billing semantics with owner; add only after reliable ledger. Do not invent due dates or overdue statuses. | Carried |
| E20 | P2 | Cash pending approval presented as amount but not actionable or explanatory on cards. | Pending sum independent of approved sums; “Awaiting owner confirmation”; allow owner to review via link; send explicit confirmed/rejected feedback. | Carried |

### F. Owner dashboard, tenants and approvals

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| F01 | P1 | Owner dashboard mixes business summary, move-out alerts, search and large tenant cards; three stats stack at mobile widths. | Compact monthly collection hero, collection progress, payout/approval tasks; put tenant search immediately after summary, collapse move-out alerts. | Carried |
| F02 | P1 | Web owner route accepts page argument but renders all active tenants; list filtering scans DOM. Android eagerly builds controls for all tenants. | Incremental/paginated list (25–50), server search with debounce; desktop table, mobile compact cards, total count. | Carried |
| F03 | P2 | Web filters All/Pending/Owner-filled/Unpaid; no room sorting/status combinations, Android only search. | Search + separate filter chips: all, dues, pending approval, vacating; sorting by room/name/balance; Clear filters. | Carried |
| F04 | P2 | Search placeholder only, no label, no count in native or no-match clear filter action on either. | Visible label/accessible name, results count, clear button, distinct no records/no matches states. | Carried |
| F05 | P2 | Tenant list name text link is main web tap area; Android entire card clickable but affordance weak. | Large tappable row, chevron and separate call/payment controls; no nested accidental clicks. | Carried |
| F06 | P1 | Tenant detail web does profile, rent, household add, payments, login PIN, vacate, deletion in long page; Android similar. | Tabs/sections Overview, Payments, People, Documents, Activity; primary Record payment; menu for profile edit, invite/PIN, move-out; danger zone at bottom. | Carried |
| F07 | P1 | Android detail no equivalent owner edit tenant form, no actionable member management/payment edits compared with web; mostly static summaries. | Add edit profile, manage household, owner payment adjustments and review, edit history; honor read-only legacy records. | Carried |
| F08 | P1 | Owner approvals native only short name/amount and approve/reject, p_note empty; web includes optional notes and more details. | Dedicated review view, verify documents, old/proposed change comparison, reason required on reject, explain result and confirmation. | Carried |
| F09 | P2 | Owner approvals page web groups cash first regardless of priority; Android groups tenants first, no category section counts. | Tabs/counts by types, oldest first or configurable urgency; review queue and completed log. | Carried |
| F10 | P1 | Owner pending/rejected web screen shows status but no recovery/reapply or contact action. Native offers edit settings. | Distinct review submitted, needs changes, suspended cases; clear reasons and edit/request support. | Carried |
| F11 | P1 | Owner settings changes trigger reapproval: web warning exists, native always updates approval_status pending. May lock unchanged submit. | Diff changes, no-op when unchanged, show reapproval consequence at confirmation, edit/resubmit paths. Consider preserving access during verified review if business allows. | Carried |
| F12 | P2 | Old tenant page retention “saved until” dates, no searchable archive or filtering. | Rename Former tenants, read-only record, retention expiry, search/sort, export authorized records; distinguish vacated from deleted. | Carried |
| F13 | P1 | Archived tenant detail Android still has delete action and lacks obvious expiry badge. Old web detail read-only language can conflict with destructive actions elsewhere. | Explicit read-only/retention and separate archive actions with explanation of permanent vs recoverable. | Carried |
| F14 | P2 | Initial owner dashboard lacks guided first use when no tenants or no rent. | Empty states: “Add your first tenant”; invite flow; setup checklist only during onboarding. | Carried |
| F15 | P2 | Tenant assisted login uses separate provision PIN form with plain warning, difficult to find and understand. | “Invite tenant to access their account”; show invited/linked/not linked, safe PIN creation and explicit reset consequence; verify identity first. | Carried |
| F16 | P1 | Owner settings web has PIN change (not email/password path); Android native settings lacks PIN change. | Unified Security settings by sign-in method and support recovery. | Carried |

### G. Admin experience and sensitive operations

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| G01 | P1 | Admin all dashboard contains stats, create actions, search, nested owner/tenant/payment expanders. admin/dashboard.html, admin_views.py. | Entity-specific pages with global search results grouped by result type; desk tables and mobile drill-down. | Carried |
| G02 | P2 | Admin all and By Owner overlap; tab labels “All”, “By Owner”, “Deleted 2w” vague. | Owners, Tenants, Payments, Reviews, Archive, Security; consistent names, one owner filter. | Carried |
| G03 | P1 | Hidden admin login route and long-press logo documented but no accessibility-friendly entry. | Keep admin access separate (e.g. staff portal with authentication and permissions). Provide intentional known access route, not gesture-only. | Carried |
| G04 | P1 | Admin lockout list is mixed with every approval type and may show failures without active lock. | Security queue separate, show status, exact expiry and safe unlock action; confirmation and audit log. | Carried |
| G05 | P1 | Admin approves/rejects from brief list with optional notes; risk of wrong entity, especially changes. | Full review detail with subject/context, old→new values, document status, reject reason and result. | Carried |
| G06 | P1 | Native admin All search includes owners/tenants/people but unlike web does not match transaction references/payments. | Shared search scope with filters and highlighted results; paginate across owners/tenants/payment records. | Carried |
| G07 | P1 | Admin by owner selection dropdown defaults first, large owner list. | Searchable owner selector, clear selection, persistent route query; no surprise navigation. | Carried |
| G08 | P0 | Admin web optimistic form hides record immediately; toast “Updated! Syncing…” before confirmation, counters can remain stale, fetch redirect HTML could be mistaken for success. static/app.js. | Require positive confirmed JSON, pending row state, update counters after acknowledgment, rollback exact record, persistent failure. For permanent deletes wait for server. | Carried |
| G09 | P1 | Custom delete modal (div) no dialog role/aria-modal, focus trap/return or Escape handler. | Native dialog or accessible modal, explicit cancel, target name and consequences, focus restore; test keyboard. | Carried |
| G10 | P1 | Impersonation entered with one click, web banner present, native banner untranslated. | Explicit “View as [name]” confirmation plus reason, time-limited scoped session, persistent banner on every screen, Exit always visible; audit. | Carried |
| G11 | P1 | Admin destructive owner removal, permanent deletion and tenant restore are placed with ordinary controls. | Action menu with differentiated deactivate / restore / permanent delete; typed confirmation for permanent destruction; show linked records affected. | Carried |
| G12 | P1 | Deleted tenant list has restoration dates but no conflict-resolution workflow in UI. | Display restore deadline and login/owner state; restore result with required next steps, explicit conflicts and safe recovery. | Carried |
| G13 | P2 | Active/non-active owners and vacated/deleted tenant states distinct in policy but easy to confuse in UI. | Lifecycle chips, filters, exact timeframe and read-only semantics; neutral archive palette. | Carried |
| G14 | P2 | Create owner and create tenant buttons repeated on admin tabs even for account locks or deleted records. | Contextual primary action only in owners/tenants pages, no creation CTA in review/archive. | Carried |
| G15 | P2 | Operational records, approvals and payment adjusted actions have no discoverable unified activity view. | Audit trail with actor, time, action, old/new values; search and export subject to policy. | Carried |

### H. State management, low connectivity, notifications and resilience

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| H01 | P0 | Android background sync updates cache and triggers full screen render while controls are alive. _sync_tenant_bg, _sync_owner_bg, _sync_admin_bg. Tenant payment/member inputs can be replaced. | Separate view state/draft from data cache. Update summaries/list selectively; prevent rebuild while editing, defer conflicting updates. Test dirty drafts during refresh. | Adjusted: Real but narrower: background sync redraws only when data changed, and the owner side skips subviews. Optimistic actions always redraw. |
| H02 | P0 | Android optimistic actions show green snack “Updated!”, “Tenant deleted!”, etc. before backend. If remote and refetch fail, mutated cache remains. | Snapshot/rollback, explicit pending state and server acknowledgment, error persistent until retry; avoid optimistic financial/delete operations. Guard tasks against session switch. | Adjusted: On failure the app does show the error and refetch. The defect is success wording before the server replies, and stale data if the refetch also fails. |
| H03 | P1 | First load shows generic progress; if fetch fails, only short snackbar and no retry, remains in loading-like screen. | Full-page error with retry and back/help action, distinguish timeout/offline/expired login. | Carried |
| H04 | P1 | Background exceptions swallowed and UI stale without indicator. | “Last synced” timestamp when useful, offline/stale banner, pull-to-refresh and clear retry. | Carried |
| H05 | P1 | Web uncaught exceptions return plain text 500, not a recoverable app shell. app/main.py exception handler. | Branded bilingual error page with retry, Home, reference ID (not stack trace), don't discard draft. | Carried |
| H06 | P1 | Most submit UIs do not have single-flight protection (except some upload/auth logic). | Disable during active request, idempotency keys for financial and account mutations, explicit success details. | Carried |
| H07 | P1 | Alerts use plain div; toasts fade rapidly without persistent result; no aria-live or status role in shared layout. | Announce async status in polite live region; critical errors persistent; focus on error summary only when appropriate. | Carried |
| H08 | P2 | Real-time or scheduled notification delivery outside app not demonstrated. | In-app notification deep links first; optional push with clear permission timing and notification settings. | Carried |
| H09 | P2 | Loading all data on role screens and long lists risks low-end device lag; eager scroll_col intended for scrolling. | Lazy/paginated controls, parallel reads where needed, summary queries, debounce, minimal rerender. Benchmark before/after. | Carried |
| H10 | P2 | static CSS/JS served with no-cache despite version query. | Cache immutable versioned assets; keep private data uncached; use small payloads and no external-heavy UI framework. | Carried |
| H11 | P1 | Android configuration missing text exposes technical setup rather than end-user guidance. main.py. | “App setup unavailable” with retry/support and diagnostic code. Keep developer detail out of production. | Carried |
| H12 | P2 | No clear offline notification about whether a request saved. | Display offline, allow read-only cached data if policy-safe; do not queue irreversible actions silently. | Carried |
| H13 | P1 | Device/browser logout while sync tasks in flight can leave stale requests or cache state (risk). | Session-bound cancellation, clear private cache on logout, ensure impersonation session not confused. | Carried |

### I. Accessibility, language, visual system and responsive quality

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| I01 | P1 | 60 unassociated form-control instances in sample web HTML; JS-generated labels similarly unbound. | Label all interactive elements and validate accessible names for every control. | Confirmed: axe reports unlabeled inputs and selects on payments, tenant detail and settings pages. |
| I02 | P1 | No H1, skip link or main-page identity in many web views; nav active CSS only, no aria-current. | Correct landmark/heading structure, skip to content, aria-current=page, meaningful titles. | Confirmed: Missing H1 confirmed. |
| I03 | P1 | Web .btn-sm min-height 38px, text links and bottom nav small; some Android text buttons/long-press gesture likely difficult. | Recommended 44–48px touch targets with sufficient separation; test 320px and large text. | Adjusted: Many controls are under 44px (14 of 22 on owner home). WCAG 2.2 AA only requires 24px, so treat 44–48px as the design target, not a pass/fail line. |
| I04 | P1 | Inline validation lacks aria-invalid / aria-describedby programmatic references, uses bold red outlines. | Bind error messages to controls, scroll/focus first invalid field, communicate state with icon/text/color. | Carried |
| I05 | P1 | Native status_badge accepts lang but returns raw uppercase English status; many native labels hardcoded. | Localized status dictionary and consistent labels (pending edit/remove, partial, approved, unread etc). | Carried |
| I06 | P1 | Native hardcoded English in admin nav, date/format labels, “Loading…”, “Receipt”, “Mark Read”, “Cancel”, etc; web some strings (“Google Email”, “yrs”, confirm remove) untranslated. | Extract all user-visible strings into shared bilingual catalog; automated translation key coverage and Hindi-native review. | Carried |
| I07 | P2 | Native ID type labels English and choices differ, web Hindi labels often longer. | Translate ID types, relations, status and date/number placeholders. Preserve official identifiers. | Carried |
| I08 | P1 | Bottom nav fixed padding 84px hardcoded, no env(safe-area-inset-bottom). Header sticky, no safe area browser handling. | Safe-area-aware layout, account for actual tab height, test browser toolbar, virtual keyboard, landscape, notches. | Carried |
| I09 | P1 | Input/grid layout switched to 2/3 columns at 640px; desktop nav at 720px; no container queries/minmax(0,1fr) and long values can overflow (risk). | Responsive grid with minmax, wrap IDs/long words, stacked actions at narrow widths, never force horizontal page scroll. | Adjusted: No horizontal overflow at 360px on any of 18 pages in either language. Narrower widths not tested. |
| I10 | P2 | Visual hierarchy mostly cards with same 12px radius, same heading size, almost identical importance. | Reduce boxes; subtle dividers for related rows; emphasize one primary task, amount/status. | Carried |
| I11 | P2 | Color logic differs: blue and green both used as generic primary CTA, red for vacated/locked neutral state. | One blue brand CTA, green for confirmed/approve, amber pending/action needed, neutral gray archived/locked, red destructive/rejected. | Carried |
| I12 | P2 | Font sizes on web 12/13px; native list labels 12–13. Target users may have poor eyesight or font scaling. | Body 15–16sp/px, labels 14–16, helper 13–14, headings 20–24, amounts 28–32; support 200% web zoom and Android text scaling. | Carried |
| I13 | P2 | Cards cramped with compound strings “Name • room • count • status” and raw codes. | Separate label-value rows and semantic status chips, prefer human-friendly room name; copy code only where useful. | Carried |
| I14 | P2 | Motion scroll behavior always smooth on first error; no reduced-motion preference. | Respect reduced motion; limit animation, avoid large decorative gradients and imagery that tax low-end phones. | Carried |
| I15 | P2 | No visible dark/system theme support (Android hardcoded LIGHT). | Optional system light/dark after color/a11y basics; high contrast mode, do not force a redesign. | Carried |
| I16 | P2 | Web input focus exists (good) but buttons, links, nav and custom dialogs lack dedicated focus-visible styling and some very low-opacity incomplete CTAs. | Strong visible focus rings on all interactive controls; verify contrast, do not equate caution with disabled opacity. | Carried |
| I17 | P2 | Android appbar actions and containers lack consistently explicit tooltips/semantic labels except Logout. | TalkBack descriptions for icon controls and tappable cards; semantic headings where available; screen-reader order. | Carried |
| I18 | P2 | Desktop dense records have no optimized sortable columns or keyboard movement. | Accessible table with scoped headers, sort state, row-actions menu, desktop sticky header; mobile switch to cards. | Carried |

### J. Trust, data handling and feature expansion

| ID | Priority | Finding and evidence | Recommended improvement | Check |
|---|---|---|---|---|
| J01 | P0 | Full Aadhaar numbers and co-resident ID numbers displayed on routine dashboards, detail and approval cards; admin search includes full member IDs in HTML data-search. | Minimize data in DOM and list payloads; mask ID, authorized reveal/document view, only necessary search fields; avoid client logs/analytics. | Confirmed: Full numbers present in tenant, owner and admin page HTML. |
| J02 | P1 | Documents launch external tab/browser and can be hard to read on small screens; expiry/failure unclear. | In-app authorized viewer with zoom, clear doc name, replace/retry controls and access-denied/expired handling. | Carried |
| J03 | P1 | Vacate confirmation visible for scheduled dates before due date (web dashboard, native detail even with no scheduled date), server may reject. | Show “Confirm departure” only if valid; otherwise disabled with reason and scheduled date. Confirm tenant, date, effects and final rent. | Carried |
| J04 | P1 | Default vacate date today invites accidental notice. | Require explicit date selection, identify whether initiated by owner or tenant, preview notice and cancellation rules. | Carried |
| J05 | P1 | Six-month former-tenant retention and 14-day deleted restore explained but not consistently shown exact expiry and login effects. | Distinct lifecycle timeline: active → notice → vacated → archive expires or deleted → restore deadline. | Carried |
| J06 | P1 | Existing web/Android settings lacks a clear privacy/help/about surface. | Support FAQ, contact, privacy/data-handling information, language, account and notification preferences. | Confirmed |
| J07 | P2 | Tenant deletion closes login, so they may lose easy access to personal receipts. | Offer authorized export of payment summary before closure; explain when access ends and support process. | Carried |
| J08 | P3 | Single property-level view may not serve owners with multiple buildings. | If required by real users, property selector with room inventory, occupancy and vacancy. Avoid adding complex feature before basics fixed. | Carried |
| J09 | P3 | App currently tracks rent records and payment proof, not payment processing. | If requested later, integrate payment gateway/UPI only after reconciliation, authorization and clear labels; never call “Pay” unless money actually moves. | Carried |
| J10 | P3 | No clear analytics/reporting export. | CSV/printable month statement, consent-respecting aggregate metrics and due filters; add once counts are accurate. | Carried |

## Recommended information architecture

**Tenant mobile:** Home | Payments | People | Alerts; profile/account menu in app bar. Home leads with outstanding rent, approved paid, pending verification, billing month; one clear “Record a payment” CTA; then attention items, owner contact, people. Profile and move-out are separate.
**Owner mobile:** Overview | Tenants | Payments | Approvals; profile menu houses settings, archive, help. “Add tenant” is a page-specific prominent button rather than a permanent destination. Optional five-tab version uses More for secondary tasks. Desktop: left sidebar with Dashboard, Tenants, Payments, Approvals, Former tenants, Settings; tenant list in compact table with a detail page/drawer.
**Admin desktop:** Overview | Owners | Tenants | Approvals | Payments | Account locks | Archived / Deleted | Activity. Admin mobile: Overview | Search | Review queue | More. Keep dangerous and rarely used operations off primary surfaces. Preserve existing roles and authorization model.

## Design specification

Use current KirayaSetu navy and blue as recognizable brand, not a flashy marketing website. Suggested tokens (validate contrast in actual UI):
- Background #F4F6F8; surface #FFFFFF; primary #0F62FE; navy #0B2545; dark text #14202B; secondary #526273; border #D7E0E8.
- Success #137333, pending #8A4B00 (on light amber), danger #C5221F; neutral gray for archival status.
- 4/8/12/16/24/32px spacing system. Mobile content gutter 16px, desktop 24–32px, card radius 12–16px, field/button minimum 48px, page title 24px, mobile card title 18px, amount 30–32px, body 16px.
- Font stack: system Roboto/Segoe, Noto Sans Devanagari fallback; validate Hindi shaping and long labels. Use icons with text, not icon-only for primary actions.
- Responsive: 320–599 mobile stacked; 600–899 tablet adaptive; 900+ desktop sidebar/table; 1280–1440+ give content space. Exact cutoffs tune after real device tests. Content independently constrained for auth forms (~440–480px).
- One primary CTA per surface, secondary outline/text, destructive red only with explicit impact. No decorative labels. Use charts only to improve comprehension (monthly progress, trend not arbitrary donut).

### Sample rent card (illustrative amounts, not production data)

December 2026 · Rent summary  
**₹3,500 outstanding**  
Monthly rent ₹6,500 | Approved paid ₹3,000 | Awaiting confirmation ₹1,000 (not counted toward approved payment)  
[Record a payment] [View history]  
If rent is not set, show “Rent not set — Contact owner” rather than zero/unpaid.

### Sample review card

Tenant profile · Pending since 18 Dec  
Demo user · Room 203  
Identity document: Available (masked) · Emergency contact: Provided  
[Review details]  
Inside review: inspect documents, compare requested changes, approve or reject with reason, confirm and show saved result.

### Sample setup flow

Choose role → enter account info → confirm owner/invitation → verify email → complete profile in steps → review & submit → approval tracking → dashboard. Existing assisted accounts: owner creates record and invites/links tenant, tenant sees what to do next in their preferred language.

## Cross-platform parity checklist

| Capability | Web | Android | Required outcome |
|---|---|---|---|
| Tenant registration | Form on login + Google | Separate screen + Google | Shared dedicated role-first flow |
| Tenant self profile edit | Yes | No equivalent discovered in tenant render | Add native profile edit and doc viewer |
| Tenant member edit request | Yes | Add/remove only found | Add parity |
| Tenant payment date | Date input | Today derived at submit | Native date picker |
| Tenant editable payment | Amount, mode, txn, proof, note | Amount/note dialog | Same policy and fields |
| Payment edit deadline | JS countdown | Static approximation at render | Absolute shared deadline |
| Owner filter tenants | Search + filter | Search only | Same filters |
| Owner quick payments/monthly overview | Yes | Recent payments list | Summary, month, quick record |
| Owner tenant edit / member actions | Yes | Detail mostly summary and selected operations | Native equivalent |
| Owner rent effective date/history | Yes (date semantics bug) | Basic rent update | Correct scheduling/history |
| Owner payment log fields | Note, optional proof for noncash | Mode/txn without proof/note | Field parity |
| Owner approvals notes/review | Notes and details | Lightweight approve/reject with empty note | Review and reason parity |
| Owner pending account resolution | Passive pending/reject | Edit settings | Shared recovery path |
| Owner security/PIN settings | PIN change | Not visible on settings | Method-aware shared security |
| Admin search payments | Yes | Not equivalent | Unified search |
| Alerts | Badge/timestamp | No count on nav/timestamp | Badge and localized date |
| ID masking and document view | Full ID visible | Full ID visible | Mask everywhere by default |
| English/Hindi | Mostly translated | Many hardcoded strings | All strings and state copy |

## Verification and launch acceptance checklist

1. Auth: email/password and mobile/PIN, invalid login, closed/reopened app, cooldown expiry, admin-only lock, forgot credential, Google canceled/timed out/returned, verify link, resend, wrong address, no owners vs network error.
2. Registration: 0/1/20 co-residents; change person count without losing others; set owner explicitly; wrong owner; edit current draft; reload and language toggle; decline/discard draft; required optional errors.
3. Docs: normal JPEG, PNG screenshot converted, PDF, HEIC if supported, 2MB boundary, large camera photo, unreadable/corrupt image, no camera permission, replacement, offline during upload, timeout, retry, no duplicates, photo legibility after compression.
4. Payments: cash pending, UPI proof, bank/other, full/partial/advance and zero/unset rent; duplicate submission; 18-minute edit boundary and browser suspended; reject/approve/reconcile; owner role edit; month change; historical rent increase; Indian formatting and timezone; compare sums for 500 tenants.
5. Profiles: pending, approved, rejected, owner changes, co-resident additions/edits/removals; review notes and notification delivery; accidental back; background data refresh during dirty form; stale cache on session switch.
6. Lifecycle: future/invalid vacate date, confirm only when eligible, cancel, six-month archive, delete/restore deadlines, linked record conflict, irreversible deletion, admin impersonation in both orientations, secure account logout.
7. Accessibility: screen reader (TalkBack + browser screen reader), keyboard-only Tab/Shift+Tab/Enter/Escape, focus order and return, label association, live announcements, status not color-only, contrast normal text target 4.5:1, large text/200% zoom, reduced motion.
8. Visual and mobile: physical Android 360/390/412 logical px; narrow 320 CSS px; tablets 768/820; desktop 1024/1280/1440/1920; Hindi long labels, long property/tenant names, large INR numbers, no horizontal overflow, keyboard and system bars, landscape and orientation changes.
9. Performance: test low-memory Android and throttled 3G/4G; first meaningful interaction, document resize and upload, 500 tenants, admin large result set, no 500-card eager mount. Establish real baseline before setting targets.
10. Usability: recruit representative tenants/owners/admins (at least 5 per role for initial formative testing, including Hindi-first and low-tech). Observe without coaching. Measure registration completion, time and errors to log payment, find an unpaid tenant, approve cash, recover failed upload and locate help. Iterate on actual tasks.

## Revised roadmap

- **Phase 0, before real data:** orders 1–4 above, with automated tests for each rule.
- **Phase 1, correctness and safety:** orders 5–8.
- **Phase 2, mobile-first flows:** role-first sign-in, step-by-step profile, upload experience, clear rent summary, consistent navigation, labels, contrast and language.
- **Phase 3, owner and admin workbench:** tables, filters, review queue, web and Android parity.
- **Phase 4:** performance at 500 tenants, device and screen-reader testing, usability sessions, optional reports and push.

### Release gates

- No login path bypasses throttling, and no lock is permanent.
- A tenant cannot change approval, verification, rent, proof or co-resident identity through the API.
- No payment counts as collected until the owner or a verified payment source confirms it.
- Monthly totals match the ledger across rent changes and large datasets.
- A new Supabase project built from the repository works.
- No full ID numbers on routine screens; deletion promises are actually carried out.
- A backup has been restored successfully at least once.

## External sources (accessed 22 December 2026)

- [Supabase Auth rate limits](https://supabase.com/docs/guides/auth/rate-limits)
- [Supabase: tables no longer exposed automatically](https://supabase.com/changelog/45329-breaking-change-tables-not-exposed-to-data-and-graphql-api-automatically)
- [Supabase free project pausing](https://supabase.com/docs/guides/platform/free-project-pausing)
- [Vercel: larger request bodies](https://vercel.com/changelog/vercel-functions-now-support-request-bodies-up-to-20mib)
- [DPDP timeline and duties (IDfy summary)](https://www.privybyidfy.com/blog/dpdp-compliance-guide-2026-what-indian-enterprises-must-do-before-may-2027)
- [Aadhaar offline verification rules (WebLex summary)](https://www.weblex.co.in/blogs/aadhaar-photocopy-hotel-check-in-rules-2027-offline-verification)
- [WCAG 2.2 target size](https://www.w3.org/WAI/WCAG22/understanding/target-size-minimum.html)
