# KirayaSetu: work report (23 December 2026)

This replaces any earlier HANDOFF.md. Base: the `kirayasetu-review.zip` the owner sent
(your Phase 3 plus pre-Phase-4 fixes). Changes below are on top of that.

## Owner's decisions
- Keep the current stack and the existing Supabase project.
- No PIN accounts. Email + password or Google only.
- The approved owner sees full Aadhaar/ID numbers and documents.
- Any approved ID type is accepted; masked Aadhaar is not required.
- APK builds are paused until the owner asks.
- Purge keeps name, room number, amounts, dates and transaction IDs.

## What was done in this round
1. `supabase/migrations/0019_retention_and_pending_owner.sql` (new):
   - Security: a new owner could insert their own row as `approved`. Now forced to `pending`.
   - Purge scrubs the tenant row (`lifecycle_status = 'purged'`) instead of deleting it, so
     payments, dues, payment history and rent history survive. IDs, files, contacts,
     co-residents and notifications are removed.
   - Deletes files only from the tenant's own folders/staged uploads, never one another
     tenant refers to. Replaced files are tracked in `tenant_replaced_docs`.
   - File and login deletions are queued and retried (`confirm_retention_deletions`).
   - `owners.was_approved` + `is_owner_read_eligible()`: a previously approved owner who is
     pending again can read but not write. Never-approved, rejected and inactive cannot.
   - `get_tenant_ledger`, `get_owner_monthly_summary`, `get_payments_page` are now wrappers
     (originals renamed `*_impl`) that refuse ineligible owners.
   - Only name or phone changes reset approval.
2. `supabase/functions/retention-purge/index.ts`: retries, returns 502 while deletions remain.
3. Web: read-only screens and banner for pending owners; purged tenants hidden.
4. Android: same, with write buttons hidden (`data="write"`); purged tenants hidden.
5. Tests: added for the above. One old purge test was changed because its file paths were
   outside tenant folders, which the new safety rule refuses to delete.

## Verification
- `pytest tests` with `TEST_DATABASE_URL` on local Postgres 16: 59 passed, 0 skipped.
  Supabase auth and storage were stand-ins.
- Retention Edge Function: syntax/bundle check only, never run.
- Android owner screens: button visibility checked with fake data. Not run on a device.

## Live Supabase (as far as known)
- Applied: 0013, 0014.
- Unknown: 0015, 0016, 0017, deployed function versions.
- Not applied: 0018 (owner confirmed), 0019.
- `fix_owner_self_approval.sql` (same fix as in 0019, safe to run twice) was given to the
  owner to run now. Not confirmed as run.

## Known limits
- Web hides write controls with CSS; the server and database enforce the rule.
- Android read-only screens may still show input fields without a submit button.
- Pending owners cannot open the Approvals or Settings pages on web.
- Files replaced before 0019 is applied are only found if they sit in the tenant's folder.
- 0019 must be run once; it renames functions.

## Still to do
1. Deploy: check what is live, run missing migrations 0015 to 0018, then 0019. Deploy
   `auth-pin` (`--no-verify-jwt`) and the web app. Set `INTERNAL_PROXY_SECRET` in both places.
2. Dashboard: own SMTP, 8-character minimum password, Google redirect URLs.
3. Test by hand: admin, owner approval, tenant sign-up, payment, password reset, lockout.
4. `retention-purge`: deploy with `--no-verify-jwt`, set `RETENTION_PURGE_SECRET`, dry run first.
5. Phase 4: screen mockups. Phase 5: build. Phase 6: release check.

## Rules
- No SQL, deploy, secret change or push without the owner's approval.
- Never edit an applied migration; add a new one.
- Security rules belong in the database or Edge Function.
- Never weaken a test to get a pass. Show real output with zero skips.
- Plan first, then wait for approval.
