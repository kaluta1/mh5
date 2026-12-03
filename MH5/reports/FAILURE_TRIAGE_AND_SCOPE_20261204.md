# MyHigh5 — Failure triage and develop release scope (verification only)

Date: 2026-12-04 · Branch `feature/mh5-advertising-finalize` · remote tip `a4848edd` (pushed, not merged).
Production = `phase1-financial-controls` @ `8f1f85b8` (alembic `c2e4a6b8d0f1`). Develop = `bf235b3d`.

**Method.**
- Every commit was tested in its own temporary git worktree, all removed afterwards.
- Every run used the same local virtual environment and the same test configuration (no `.env` in any worktree).
- Nothing was deployed. No production system was contacted. No settings, emails or charges.
- No test or application code was changed. Three throwaway probe tests were run inside temporary worktrees and deleted. Their code is quoted where it matters.
- Clock-dependent runs used freezegun (ticking), started after test collection. It was installed outside the project.

## 0. Summary

- **None of the 18 failures is a code defect or a develop regression.**
  - 16 fail identically on production `8f1f85b8`, develop `bf235b3d` and `a4848edd`. The assertion messages were compared line by line.
  - The other 2 fail only because their fixture dates are now in the past. They pass on `a4848edd`.
- **All 16 production-baseline failures are stale tests.**
  - 13 are tied to the clock or to a snapshot: 10 are email-outbox tests with `T0 = 2026-10-06`, and 3 are a registry count frozen at 57.
  - 3 predate later, deliberate rule changes: provider-only KYC, KYC before cashout, and the case-insensitive account lookup.
- **One real defect was found, in the new image-cleanup code** (section 5).
  - An approved image that already served can become a deletion candidate after an admin later rejects the creative and the advertiser replaces the image.
  - Cleanup is OFF (dry run) by default, so nothing is deleted today.
- **Release scope:** 7 feature commits and 4 merges.
  - 6 are advertising.
  - 1 is not: SoncoPay mobile money phone approval (`1f62511c`), a payment money-in path.
  - There is one Alembic head, `c7e9a1b3d5f8`, with 5 migrations above production.

## 1. All 18 failures

"FAIL (same)" = identical assertion message on all three commits. "n/a" = the test does not exist on that commit.

| # | Test ID (`backend/tests/unit/…`) | 8f1f85b8 | bf235b3d | a4848edd | Class | Root cause | Verdict |
|---|---|---|---|---|---|---|---|
| 1 | `test_advertising_completion.py::test_admin_pause_and_resume_are_audited_and_paused_campaigns_do_not_serve` | FAIL `CAMPAIGN_ENDED` | FAIL `CAMPAIGN_ENDED` | PASS | date-dependent fixture | Fixture campaign ends `T0+30d` = 2026-11-09; `resume` checks the real clock | Stale test (fixed in a4848edd, test-only) |
| 2 | `test_advertising_phase_a.py::test_d1_click_endpoint_counts_once_and_keeps_the_token_out_of_the_destination` | n/a | FAIL `KeyError 'creative'` | PASS | date-dependent fixture | Same fixture end date; `decide()` at real time finds no live campaign | Stale test (fixed in a4848edd, test-only) |
| 3 | `test_db_log_redaction.py::test_authenticate_database_error_not_logged_with_identifier` | FAIL (same) | FAIL (same) | FAIL (same) | (a) production baseline | Test patches `get_by_email`; since `67dedd8a` (2026-10-27) `authenticate()` uses `auth_security.find_account`, so the patched failure is never hit (`DID NOT RAISE`) | Stale test (redaction verified working, §3a) |
| 4 | `test_email2_auth_security.py::test_registry_keys_are_unchanged_and_welcome_is_live` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | `assert len(EMAIL_EVENTS) == 57`; registry is 60 since 3 events were added deliberately (§3d) | Stale test |
| 5 | `test_email2_login_policy.py::test_email1_registry_is_unchanged` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same 57-vs-60 snapshot | Stale test |
| 6 | `test_email3_kyc_contest.py::test_registry_is_unchanged_and_only_the_audited_events_are_wired` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same 57-vs-60 snapshot | Stale test |
| 7 | `test_email5_immutable_content.py::test_the_real_nomination_path_end_to_end` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | Outbox processed at fixed `T0=2026-10-06 09:00`; rows queued at real time are not yet due → `QUEUED, attempts 0` | Stale test (clock) |
| 8 | `…::test_a_state_change_before_the_first_attempt_still_cancels_the_email` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same clock cause | Stale test (clock) |
| 9–14 | `…::test_a_kyc_email_is_retried_as_it_was_first_sent[KYC.ACTION_REQUIRED\|APPROVED\|REJECTED - crash-after-accept\|timeout]` (6 cases) | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same clock cause | Stale test (clock) |
| 15 | `…::test_a_kyc_state_change_before_the_first_attempt_still_cancels_the_email` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same clock cause | Stale test (clock) |
| 16 | `…::test_the_real_registration_email_is_retried_identically` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | same clock cause (`QUEUED` ≠ `SENT`) | Stale test (clock) |
| 17 | `test_phase10_financial_eligibility.py::test_S_AA_AB_adult_withdrawal_works_and_replay_is_idempotent` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | Test (2026-09-28) withdraws for an adult without KYC; since `209dd82d` (2026-11-02) USD cashout needs approved KYC → 403 `KYC_NOT_APPROVED` | Stale test (rule is intended, §3b) |
| 18 | `test_super_admin.py::test_a_super_admin_is_still_bound_by_the_password_and_the_financial_safeguards` | FAIL (same) | FAIL (same) | FAIL (same) | (a) | Expects `SELF_ACTION_FORBIDDEN` on an admin's own KYC verify; since `f68c9889` (2026-10-25) every manual KYC decision answers 410 `KYC_DECIDED_BY_PROVIDER` for everyone (stricter) | Stale test (rule is intended, §3c) |

**Clock evidence.**
- Rows 7–16 (10 tests) all pass on `8f1f85b8` and on `a4848edd` with the clock frozen at 2026-10-06 08:59.
- Rows 1–2 pass on `a4848edd` with the real clock (2026-12-03) and with the clock frozen at:
  - 2027-01-01 12:00
  - 2027-01-31 23:59:30 (end of month)
  - 2027-02-28 23:59:30 (end of month)

**Recommended follow-up:** a test-only change that pins the clock in the email-5 tests, updates the registry count to 60, points the redaction test at `find_account`, gives the S_AA_AB adult an approved KYC, and expects `KYC_DECIDED_BY_PROVIDER` in the super-admin test. It is not done here, by instruction.

## 2. Develop regressions

**None.** No test passes on `8f1f85b8` and fails on `bf235b3d`, so there was nothing to bisect (`git bisect run` not needed).

## 3. The four sensitive groups

### 3a. Database-log redaction: stale test, Low severity

**What changed.** `crud_user.authenticate()` looks the address up with `auth_security.find_account()` since `67dedd8a`, "email sign-in ignores letter case". The test still patches the old `get_by_email`.

**Verified.** A probe applied the same checks (`assert_clean`, the address is absent, and the "Database error during authentication: IntegrityError" line is present) with `find_account` raising an `IntegrityError` that carries the address. It **passes on `8f1f85b8` and on develop**. The `except SQLAlchemyError` branch logs only `describe_exception` and `safe_traceback`.

**Develop scan.** Ten log lines are added in `8f1f85b8..a4848edd`. None logs an email, password, token or full phone number; SoncoPay mobile money logs `mask_phone()` only.

**Residual risk, pre-existing and not develop-specific.**
- There are 45 `logger.exception(...)` calls in the app.
- The engine is not created with `hide_parameters=True`.
- A raw traceback of a database error can therefore print SQL bound parameters.
- Develop adds one such call (`ad_geo`, user id and city id only).

Recommendation: `create_engine(..., hide_parameters=True)`, or route the remaining calls through `safe_traceback`. **Severity: Low.**

### 3b. "KYC must be approved before cashout": code correct, test stale

- **Commit:** `209dd82d` (2026-11-02), "fix(mh5): enforce cashout KYC, SoncoPay review and geography RBAC". It is in production.
- **Basis:** item **P0-D4** of the full application audit of 2026-11-02, "USD cashout request and settlement paths have no KYC check" (`MYHIGH5_REMAINING_WORK_20261102.md` and `MYHIGH5_FULL_APPLICATION_AUDIT_20261102.md`). It was implemented as Prompt 1 of the owner's 8-prompt plan and released to production on 2026-11-02.
- **Paths affected.** There is a single rule, `cashout_service.kyc_problem()`:
  - USD request: `POST /wallet/cashout/usd` and `/wallet/withdraw`. When refused, nothing is reserved or posted.
  - Admin `settle_usd_cashout`: re-checked at settlement.
  - Crypto payout candidates: `cashout_engine` delegates to the same rule.
- The test was written before the rule (2026-09-28).

### 3c. "KYC decided by provider": code correct, test stale

- **Commit:** `f68c9889` (2026-10-25), "feat(kyc): decide KYC through Kaluta only". Released in production on 2026-10-25.
- **Basis:** owner decision of 2026-10-25, "KYC is 100% automated through Kaluta; no administrator decides".
- **What admins can no longer do.** Each of these answers 410 and changes nothing:
  - admin approve or reject;
  - admin identity verify or unverify;
  - the manual-payment "verify identity" grant;
  - the legacy review submission;
  - the self-declared proof of address.
- **What admins can still do:**
  - read records, results and history;
  - allow one additional Kaluta session (not a decision);
  - manage KYC fee and settings, which still require the password.
- The old test asserted a narrower guard (no self-verification). The new rule is stricter.

### 3d. Email "sent" vs "queued": no behaviour change, test stale

- **Delivery is unchanged.** `email_outbox.py`, `tasks/email_outbox.py`, `celery_app.py`, `main.py`, `scheduler_manager.py` and `auth_throttle.py` show **no diff** in `8f1f85b8..a4848edd`.
- **Cause of the failures.** The tests process the outbox at a fixed `T0`. Queued rows carry the real time, so they are not due. They pass with the clock frozen before `T0`.
- **The worker.** The outbox is drained every 15 s:
  - by Celery beat (`drain-email-outbox`) when `USE_CELERY` is true;
  - otherwise by the in-process `EmailOutboxScheduler` (`USE_CELERY` defaults to false).
  - Defaults: interval 10 s, batch 20, which is about 7,200 per hour of capacity.
  - The repo's systemd unit starts uvicorn with one worker and defines no Celery services. Production therefore relies on the in-process scheduler unless its environment sets `USE_CELERY`.
- **Live evidence.** On 2026-10-28, verification, welcome and password-reset emails were delivered to a real inbox through Resend on production. The code paths are unchanged since.
- **Not re-checked today.** The production `USE_CELERY` value was not read; production access needs a separate go-ahead. Recommended: a post-deploy smoke check that one verification email reaches `SENT`.
- **The 300-per-hour limit.** `RESET_GLOBAL` and `VERIFY_GLOBAL` are request-acceptance throttles (300 per hour, site-wide), unchanged since 2026-10-13. Queueing only delays sending by ≤ ~15 s and does not consume or lift the limit. A bulk onboarding of more than 300 password setups an hour is still refused by design. That is a known onboarding risk: **OWNER DECISION NEEDED** if a bulk import is planned.

## 4. Release scope inventory (`8f1f85b8..a4848edd`)

| Group | Commits | Purpose | Migrations | Switches (default) | Tests added | Touches |
|---|---|---|---|---|---|---|
| Advertising Phase A | `244da8e6`, `915c5147` (merge `e077c22b`) | Eight-package foundation, package-aware events; billing and targeting remediation | `d4f6a8b0c2e5`, `e7b9d1f3a5c8` | `campaigns_enabled` OFF, `funding_enabled` OFF (existing) | 62 BE + 2 FE | KYC (eligibility snapshot, `crud_kyc` read), ledger (ad revenue) |
| Campaign and creative workflow | `aaa8d157` (merge `d0763b2a`) | Draft → review → revision workflow, creative editor | `f1a3c5e7b9d2` | `advertiser_sponsor_commission_enabled` OFF (new) | 29 BE + 9 FE | Commissions and ledger (sponsor commission decision), KYC, payout reservations (read) |
| Final integration | `eda33343`, `d1b40171` (merge `bcce8066`) | Sponsor commission recovery, click revenue sharing, fixed-price allocation, lead privacy, location foundations | `a2c4e6f8b0d3` | no new switch; behind the above OFF switches | 32 BE | Commissions, ledger (receivable 1200/5001, 4020/4030), payout and internal-wallet state (read), KYC |
| Campaign builder | `a4848edd` | Guided builder, autosave, image pipeline, pre-review, reports | `c7e9a1b3d5f8` | env `AD_MEDIA_CLEANUP_ENABLED` unset = dry run | 26 BE + 14 FE | Email (2 advertising texts on the existing `BILLING.ADVERTISING_UPDATE` event) |
| **Non-advertising:** SoncoPay mobile money | `1f62511c` (merge `bf235b3d`) | Local "approve on your phone" step: SoncoPay quote, phone check, one request per payment; credit only through the existing confirmation path | none | none new; availability follows the existing SoncoPay method settings (mobile money currently hidden) | 19 BE + 7 FE | **Payments (money-in)**, SoncoPay. Not wallet, cashout, payout, KYC, DSM, email or referral pool (one DSM mention is a comment) |

**Alembic.** One head, `c7e9a1b3d5f8`. The chain from production's `c2e4a6b8d0f1`:

`c2e4a6b8d0f1` (Prompt 7 marketplace, production) → `d4f6a8b0c2e5` → `e7b9d1f3a5c8` → `f1a3c5e7b9d2` → `a2c4e6f8b0d3` → `c7e9a1b3d5f8`.

## 5. Section F safety check

| Item | Switch and default | Result |
|---|---|---|
| Sightengine image moderation | `ENABLE_CONTENT_MODERATION` (default **false**) **and** API keys; `is_configured()` needs both | PASS: OFF by default. The pre-review is advisory only; no code sets a review status from it, and it never approves. **Caveat:** the switch is global. Turning it on also turns on moderation for comments, contestant uploads, verifications and content safety. **OWNER DECISION NEEDED.** |
| Refund flow | No advertiser refund flow exists (nothing to switch on) | PASS. The internal-wallet admin refund refuses advertising credit (`REFUND_POLICY_NOT_APPROVED`). Unspent campaign budget returns to credit only. A provider refund (chargeback) of a credit deposit reverses that deposit's recognition, takes the credit back and pauses the advertiser's active or pending campaigns when credit goes negative. It never touches recognized ad revenue and does not bypass sponsor commission recovery, which runs only on ad-revenue reversals. **Finding:** a negative advertiser credit balance is not booked as a receivable. **OWNER DECISION NEEDED** (finance policy). |
| Old-image deletion | env `AD_MEDIA_CLEANUP_ENABLED` (unset = **dry run**, logs only) | **FAIL, keep OFF.** `_referenced()` checks only current creative rows, not billing events (which reference the creative id) and not disputes or the audit trail (the media audit row deliberately omits URLs). Probe on `a4848edd`: an approved image served, then the admin rejected that creative (APPROVED → REJECTED is allowed), then the advertiser uploaded a new image (200). The served image disappeared from the creative and became a deletion candidate after the 7-day grace period. Even with cleanup off, replacing the image in place loses the record of what was served. **Fix needed before enabling:** keep media of any creative that was ever APPROVED, or open a revision instead of an in-place change, and record served media URLs. |

## 6. Updated blockers

- [BLOCKS A code deploy] Owner sign-off on the **whole** develop scope above, including sponsor commission recovery (ledger) and the non-advertising SoncoPay mobile money change. Alternative: a production-only branch.
- [BLOCKS A code deploy] Decide how to treat the 16 stale tests: fix them test-only first (recommended, so the release gate is green), or accept them as documented baseline failures.
- [BLOCKS A code deploy] Post-deploy check that the email outbox drains (one verification email reaches `SENT`). The production `USE_CELERY` value needs a read-only go-ahead.
- [BLOCKS A code deploy] Standard release procedure: backup, 5 migrations `d4f6a8b0c2e5…c7e9a1b3d5f8`, rollback script. The migrations refuse to downgrade over new data, so rollback is code-only after first use.
- [BLOCKS B ad activation] Owner switches `campaigns_enabled`, `funding_enabled` and `advertiser_sponsor_commission_enabled`, all OFF.
- [BLOCKS B ad activation] Fix the served-media retention defect (§5) before `AD_MEDIA_CLEANUP_ENABLED=1`. Until then, also note that the evidence of what was served is lost when an image is replaced on a creative rejected after serving.
- [BLOCKS B ad activation] Moderation decision: the global switch affects other features (§5), or ads stay manual-review only. Confirm that manual approval of every ad is intended (no auto-approval exists).
- [BLOCKS B ad activation] Advertiser refund policy and the treatment of negative credit after chargebacks (finance).
- [BLOCKS C public launch] Live end-to-end acceptance on myhigh5.com (credit purchase → approval → delivery → charging → revenue share → reconciliation), with explicit approval per production step.
- [BLOCKS C public launch] SoncoPay mobile money: no live phone-approval test yet. Keep the method hidden until one passes.
- [BLOCKS C public launch] Bulk onboarding above 300 password setups an hour is refused by the global throttle: OWNER DECISION NEEDED if a bulk import is planned.
- [BLOCKS C public launch] Low: hide SQL parameters in database-error tracebacks (§3a). Hydration mismatch in the dashboard sidebar. The country header can be spoofed by a visitor without a profile country.
