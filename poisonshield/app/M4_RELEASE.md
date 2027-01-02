# M4 release verification

Baseline `dac7146`. The [runbook](M4.md) covers setup and demonstration. Final verification passed 78 tests (21 baseline and 57 M4), with no skips. Branch-aware coverage of app and execution was 92%. Ruff passed. Use Python 3.12 and the [M4 requirements](requirements-m4.txt). Run `python -B -m unittest discover -v` at the repository root. Test names below are searchable in `tests/test_m4_*.py`. Implementation filenames are relative to [app](.) or [execution](../execution). PASS covers the stated offline scope only.

| ID | Verdict | Test or command | Implementation | Evidence | Limit |
|---|---|---|---|---|---|
| C1 | PASS | test_v2_signatures_and_exact_eth, test_invalid_inputs_and_prepare_rejection, test_incorrect_mixed_case_is_invalid, test_bad_context_draft_and_score_are_unavailable | m4_checks.py, m4_wallet.py, simulation.py, wallet_ui.py | Six signatures preserved. Invalid decimals, scope, checksum and unsupported drafts blocked. Exact fee and amount checked in U1. | M2 production validator pending. |
| C2 | PASS | test_empty_history_and_threshold_equality, test_bad_context_draft_and_score_are_unavailable, test_guard_below_threshold_and_suppression_rejected | m4_checks.py, m4_wallet.py | INVALID and UNAVAILABLE deny approval. Empty history scores, equality warns and the guard survives a low score. | Synthetic scores. |
| C3 | PASS | test_full_address_verification_precedes_separate_approval, test_approval_expires_from_original_review_even_after_repeated_approval, test_owner_session_instance_and_sender_scope, test_cancel_and_replacement_invalidate_outstanding_approval | m4_wallet.py, wallet_ui.py | Mismatch closes review. Separate consent required. 299/300 seconds, rollback and identity isolation exercised. | Address equality cannot prove independent sourcing. |
| C4 | PASS | test_reassessment_binds_draft_balance_block_context_model_and_policy, test_same_block_revision_change_during_final_cutoff_read_prevents_dispatch, test_cancel_and_expiry_win_during_reassessment, test_delayed_review_cannot_overwrite_newer_review, test_reset_during_review_prevents_handoff | m4_checks.py, m4_wallet.py, local.py | Reassessment rejects changes, late replies and interrupted consent without automatic repricing. | External state may change after last read. M1 must recheck. |
| C5 | PASS | test_eight_calls_race_for_one_committed_execution, test_separate_tabs_compete_for_nonce_and_unresolved_sender, test_deferred_constraint_rejects_claim_at_commit | m4_wallet.py, m4_schema.sql | File-backed barrier race produced one committed ID and handoff. Nonce and unresolved sender constraints held. Deferred SQL commit failure rolled back with zero calls. | Requires one intact shared store. |
| C6 | PASS | test_lost_reply_reopens_original_execution_and_retains_terminal_result, test_process_exit_at_handoff_keeps_original_claim_unresolved, test_conflicting_incomplete_and_late_receipt_responses, test_receipt_write_failure_recovers_by_lookup_without_second_send | m4_wallet.py, m4_schema.sql | Restart, foreign scope checks, conflicting replies, terminal stability and lookup after failed receipt writes tested. | A claim with no M1 record may remain paused indefinitely. |
| U1 | PASS | test_guard_warning_cancel_and_no_dispatch, test_injected_local_ui_uses_checksum_and_no_fixture_selector | wallet_ui.py, view.py | Mode, full addresses, matching ends, amount, chain, maximum fee, policy, score and identity warning displayed. | Local display uses doubles. |
| U2 | PASS | test_fixture_outcomes_and_warning_evidence, test_real_entry_fixture_status_matrix | simulation.py, wallet_ui.py | F1–F6 yield REVIEW, REVIEW, VERIFY, REVIEW, REVIEW, UNAVAILABLE. F3 guard fires at 0.10 versus 0.55. F4 keeps both events and adds exact verification. | Fixed fictional history. |
| U3 | PASS | test_mismatch_closes_review_and_correct_verification_needs_explicit_approval, test_edit_invalidates_review_and_invalid_or_unavailable_have_no_send, test_real_entry_f3_cancel_f1_approval_and_reopen | wallet_ui.py | No send on cancel, edit, invalid input, verification alone or reopened page. Independent field starts blank. | AppTest simulates navigation via state changes and reruns. Native browser back history is not exhaustively tested. |
| U4 | PASS | test_lost_response_reopens_for_explicit_lookup_only, test_reopened_pending_is_lookup_only, test_failed_receipt_and_expired_approval_are_distinct, test_history_outage_hides_actions_until_recovery | wallet_ui.py, m4_wallet.py | One dispatch, original-ID lookup, separate blocked, failed and uncertain outcomes. Unreadable history hides send actions. | Manual status checks. |
| U5 | PASS | test_real_entry_f3_cancel_f1_approval_and_reopen, test_scenario_survives_review_and_cancel_reruns | main.py, wallet_ui.py | Actual Streamlit script exercised with adapter counts and reload. | Simulation only. |
| I1 | PASS | test_two_sequential_approvals_and_durable_lookup, test_partial_store_never_reopens_as_a_new_wallet | bootstrap.py, simulation.py | Advancing clock, fresh nonces, persistent lookup and no replay. Missing half-store stops startup. | Complete loss or mismatched valid backups cannot be detected. |
| I2 | BLOCKED | test_incompatible_release_cannot_open, test_report_version_and_run_gate, test_injected_local_ui_uses_checksum_and_no_fixture_selector | local.py, m4_checks.py, main.py | Metadata, runtime, score tolerance, policy support and report gates exercised with doubles. | Await trusted M2 train bundle and M3 policy and report. |
| I3 | BLOCKED | test_untrusted_run_or_missing_capability_never_opens_store, test_local_and_invalid_modes_have_no_simulation_fallback, test_reset_at_handoff_or_lookup_stays_unresolved | local.py, bootstrap.py | Invalid run, missing capabilities and fixture accounts rejected. No fallback. | M1 live assertions and durable journal unverified. |
| I4 | BLOCKED | test_compatible_protocols_and_recovery_without_a_node is an offline precursor only | local.py, m4_wallet.py | No actual signatures, broadcasts, receipts or balance measurements. | Requires the [joint Anvil procedure](M4_HANDOVER.md). |
| I5 | PASS | python -B -m unittest discover -q, python -m pip check, test_default_mode_opens_offline_simulation | requirements-m4.txt, main.py, m4_schema.sql | Clean baseline export passed 76 tests and loopback startup before the cancellation changes. The final suite also exercises the actual Streamlit script. Separate interpreter, virtual environment and loopback launch. | Direct versions pinned. No shared lock or CI changes. |

## Storage boundaries

A rejected commit creates no dispatch. Cancellation commits revocation before recording final cancellation. A failed cancellation leaves the UI in retry-only mode. If the initial write fails entirely, the running server denies the old approval in memory until cancellation succeeds. This fallback cannot coordinate independent server processes or survive a restart. Keep a single server, preserve the store and retry cancellation before proceeding. A new browser session cannot spend the old session?s approval. See test_failed_cancel_is_reported_and_retry_closes_review, test_cancel_during_database_outage_blocks_old_approval_across_reruns and test_failed_cancel_only_allows_explicit_retry. Failed receipt writes leave the original claim unresolved. Reopen and use lookup only. Never delete a claim. Keep both simulation databases together with their SQLite sidecars. A simultaneous first launch may need a refresh. These tests cover injected SQLite faults and process interruption, not physical media loss or hostile database changes.

## Proposed commit contents

Only the following paths belong in the M4 change. Keep the handoff untracked.

```text
poisonshield/app/M4.md
poisonshield/app/M4_RELEASE.md
poisonshield/app/M4_HANDOVER.md
poisonshield/app/bootstrap.py
poisonshield/app/local.py
poisonshield/app/main.py
poisonshield/app/requirements-m4.txt
poisonshield/app/simulation.py
poisonshield/app/view.py
poisonshield/app/wallet_ui.py
poisonshield/execution/m4_checks.py
poisonshield/execution/m4_schema.sql
poisonshield/execution/m4_wallet.py
tests/test_m4_execution.py
tests/test_m4_integration.py
tests/test_m4_local.py
tests/test_m4_storage.py
tests/test_m4_ui.py
```
