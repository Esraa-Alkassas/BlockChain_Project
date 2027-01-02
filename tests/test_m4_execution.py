"""M4 authorization and recovery tests using SQLite files and simulated peers."""

import inspect
import re
import sqlite3
import subprocess
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from poisonshield.execution.m4_checks import Settings, parse_eth
from poisonshield.execution.m4_wallet import Denied, WalletService, initialize
from poisonshield.shared.contracts import (
    FEATURES, SCHEMA, Decision, Draft, Event, Evidence, ExecutionResult, ModelInfo,
    PolicyConfig, ProfileRule, RiskAssessment, Status, ThresholdSelection,
    TransferRequest, Wallet, WalletContext,
)

SENDER = "0x" + "1" * 40
CONTACT = "0xabcd" + "2" * 32 + "7890"
SIMILAR = "0xabcd" + "3" * 32 + "7890"
NEW = "0x" + "4" * 40
REQUEST = TransferRequest(31337, SENDER, NEW, 10**16)
WARNING = replace(REQUEST, recipient=SIMILAR)
SETTINGS = Settings("instance-a", SENDER, frozenset({CONTACT, SIMILAR, NEW}),
                    "dev-fixtures", "mock-scorer", "mock-policy", "mock-runtime", True)
MODEL = ModelInfo(SCHEMA, SETTINGS.dataset, SETTINGS.model, "dev", FEATURES, SETTINGS.sklearn)
PARAMS = PolicyConfig(SCHEMA, SETTINGS.dataset, SETTINGS.model, SETTINGS.policy, 0.6,
                      ProfileRule(0.55, 0, 0), ProfileRule(0.7, 0, 0))
EMPTY = WalletContext(SENDER, 31337, 10, (), (), True, "revision-1")
GUARDED = replace(EMPTY, verified_contacts=(CONTACT,), events=(
    Event("paid", 5, SENDER, CONTACT, 1, True, True, "fixture"),
    Event("received", 8, SIMILAR, SENDER, 1, True, False, "fixture"),
))
EMPTY_EVIDENCE = Evidence(0, 0, False, False, False, 0, False, False, None, None, ("NO_REFERENCE",))
GUARD_EVIDENCE = Evidence(4, 4, True, True, False, 0, True, True, CONTACT, CONTACT,
                          ("SIMILAR_VERIFIED", "INBOUND_ONLY"))


class Lab:
    """One set of deterministic test doubles shared by separate service instances."""

    def __init__(self, path):
        initialize(path)
        self.path = path
        self.now = 1000.25
        self.context = EMPTY
        self.block = 10
        self.balance = 10**19
        self.draft = Draft(31337, SENDER, NEW, REQUEST.value_wei, 1, 21000, 20, 1)
        self.info = MODEL
        self.evidence = EMPTY_EVIDENCE
        self.risk = RiskAssessment(0.1, SETTINGS.model)
        self.profile = "sparse"
        self.before_prepare = lambda: None
        self.calls = []
        self.lookups = []
        self.reply = lambda xid: ExecutionResult(xid, "CONFIRMED", "mock-hash", 11)
        self.lookup_reply = self.reply

    def wallet(self, owner="operator", session="session-a", cfg=SETTINGS, params=PARAMS):
        return WalletService(self.path, owner, session, cfg, self, self, self, params, self, lambda: self.now)

    def set_warning(self):
        self.context = GUARDED
        self.evidence = GUARD_EVIDENCE

    def prepare(self, request):
        self.before_prepare()
        return replace(self.draft, recipient=request.recipient, value_wei=request.value_wei)

    def balance_wei(self, wallet):
        return self.balance

    def next_block(self):
        return self.block

    def get_context(self, wallet, before_block):
        return self.context

    def normalize_recipient(self, text):
        if not re.fullmatch(r"0x[0-9a-f]{40}", text):
            raise ValueError("test validator rejects malformed or unexpected mixed-case input")
        return text

    def extract_features(self, candidate, context):
        return self.evidence

    def score(self, evidence):
        return self.risk

    def choose_cutoff(self, context, params):
        rule = params.sparse if self.profile == "sparse" else params.established
        cutoff = params.global_threshold if rule.threshold is None else rule.threshold
        return ThresholdSelection(self.profile, cutoff, params.policy_version, rule.fallback_reason)

    def decide(self, risk, selection, evidence):
        guard = evidence.verified_match_4_4 and not evidence.exact_verified and not evidence.approved_outgoing_count
        status = Status.VERIFY if guard or risk.score >= selection.threshold else Status.REVIEW
        return Decision(status, evidence.reasons, risk, selection, guard)

    def submit_local(self, draft, execution_id):
        self.calls.append((draft, execution_id))
        return self.reply(execution_id)

    def lookup(self, execution_id):
        self.lookups.append(execution_id)
        return self.lookup_reply(execution_id)


class WalletExecutionTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "wallet.sqlite3"
        self.lab = Lab(self.path)
        self.wallet = self.lab.wallet()

    def approve_ready(self, wallet=None, request=REQUEST):
        wallet = wallet or self.wallet
        review = wallet.review(request)
        self.assertIs(review.decision.status, Status.REVIEW)
        return review, wallet.approve(review.review_id)

    def test_v2_signatures_and_exact_eth(self):
        for method in ("review", "verify", "approve", "cancel", "execute_once", "reconcile"):
            self.assertEqual(inspect.signature(getattr(WalletService, method)), inspect.signature(getattr(Wallet, method)))
        self.assertEqual(parse_eth("0.000000000000000001"), 1)
        self.assertEqual(parse_eth("0.01"), 10**16)
        max_wei = 2**256 - 1
        whole, fraction = divmod(max_wei, 10**18)
        self.assertEqual(parse_eth(f"{whole}.{fraction:018d}"), max_wei)
        for bad in (0.1, "0", "1e-3", "NaN", "-1", "+1", "1.", " 1", "0.0000000000000000001", "9" * 60):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "INVALID_AMOUNT"):
                parse_eth(bad)

    def test_invalid_inputs_and_prepare_rejection(self):
        cases = (
            dict(chain_id=1), dict(sender=CONTACT), dict(recipient=SENDER), dict(recipient=NEW[:-1]),
            dict(recipient="0x" + "0" * 40), dict(recipient="0x" + "9" * 40),
            dict(recipient=CONTACT.replace("a", "A")), dict(value_wei=1.0), dict(value_wei=True), dict(value_wei=0),
        )
        for change in cases:
            with self.subTest(change=change):
                review = self.wallet.review(replace(REQUEST, **change))
                self.assertIs(review.decision.status, Status.INVALID)
                self.assertIsNone(review.draft)
                with self.assertRaises(Denied):
                    self.wallet.approve(review.review_id)
        with patch.object(self.lab, "prepare", side_effect=ValueError("private adapter details")):
            review = self.wallet.review(REQUEST)
            self.assertIs(review.decision.status, Status.INVALID)
            self.assertEqual(review.decision.reasons, ("UNSUPPORTED_DRAFT",))
        with patch.object(self.lab, "prepare", side_effect=TimeoutError("private adapter details")):
            self.assertEqual(self.wallet.review(REQUEST).decision.reasons, ("ASSESSMENT_ERROR",))
        self.assertFalse(self.lab.calls)

    def test_empty_history_and_threshold_equality(self):
        review, _ = self.approve_ready()
        self.assertEqual(review.draft.value_wei, 10**16)
        self.assertEqual(review.draft.gas_limit * review.draft.max_fee_per_gas, 420000)
        self.assertFalse(review.evidence.has_reference)
        self.lab.risk = replace(self.lab.risk, score=0.55)
        self.assertIs(self.wallet.review(REQUEST).decision.status, Status.VERIFY)
        self.assertFalse(self.lab.calls)

    def test_bad_context_draft_and_score_are_unavailable(self):
        invalid_event = replace(GUARDED.events[0], block=EMPTY.before_block)
        duplicate = GUARDED.events[0]
        for change in (dict(wallet=CONTACT), dict(available=False), dict(revision=""), dict(chain_id=1),
                       dict(events=(invalid_event,)), dict(events=(duplicate, duplicate)),
                       dict(events=(replace(duplicate, source="anvil"),))):
            with self.subTest(context=change):
                self.lab.context = replace(EMPTY, **change)
                self.assert_unavailable()
        self.lab.context = EMPTY
        draft = self.lab.draft
        for change in (dict(nonce=-1), dict(data=b"\x01"), dict(gas_limit=20999), dict(priority_fee_per_gas=21)):
            with self.subTest(draft=change):
                self.lab.draft = replace(draft, **change)
                self.assert_unavailable()
        self.lab.draft = draft
        for score in (float("nan"), float("inf"), -0.1, 1.1, True):
            with self.subTest(score=score):
                self.lab.risk = RiskAssessment(score, SETTINGS.model)
                self.assert_unavailable()
        self.lab.risk = RiskAssessment(0.1, SETTINGS.model)
        self.lab.balance = REQUEST.value_wei
        self.assert_unavailable()

    def assert_unavailable(self, request=REQUEST):
        review = self.wallet.review(request)
        self.assertIs(review.decision.status, Status.UNAVAILABLE)
        self.assertIsNone(review.decision.assessment)
        with self.assertRaises(Denied):
            self.wallet.approve(review.review_id)
        self.assertFalse(self.lab.calls)

    def test_release_is_checked_each_time_and_unsupported_profile_falls_back(self):
        self.approve_ready()
        for change in (dict(fit_split="train"), dict(dataset_id="other"), dict(feature_names=FEATURES[::-1]),
                       dict(model_version="other"), dict(sklearn_version="other")):
            with self.subTest(change=change):
                self.lab.info = replace(MODEL, **change)
                self.assert_unavailable()
        self.lab.info = MODEL
        params = replace(PARAMS, sparse=ProfileRule(None, 20, 4, "LOW_SUPPORT"))
        review = self.lab.wallet(params=params).review(REQUEST)
        self.assertEqual(review.decision.selection.threshold, params.global_threshold)
        self.assertEqual(review.decision.selection.fallback_reason, "LOW_SUPPORT")

    def test_guard_below_threshold_and_suppression_rejected(self):
        self.lab.set_warning()
        review = self.wallet.review(WARNING)
        self.assertIs(review.decision.status, Status.VERIFY)
        self.assertTrue(review.decision.mandatory_verification)
        self.assertLess(review.decision.assessment.score, review.decision.selection.threshold)
        self.lab.evidence = replace(GUARD_EVIDENCE, verified_match_4_4=False, guard_reference=None)
        self.assert_unavailable(WARNING)
        self.lab.evidence = replace(GUARD_EVIDENCE, approved_outgoing_count=1)
        self.assert_unavailable(WARNING)
        self.lab.evidence = GUARD_EVIDENCE
        with patch.object(self.lab, "decide", return_value=replace(review.decision, mandatory_verification=False)):
            self.assert_unavailable(WARNING)

    def test_profile_counts_distinct_approved_payees(self):
        payees = tuple("0x" + str(i) * 40 for i in (2, 3, 5, 6, 7))
        payments = tuple(Event(f"pay{i}", i, SENDER, payee, 1, True, True, "fixture")
                         for i, payee in enumerate(payees, 1))
        extra = (replace(payments[0], tx_id="repeat"),
                 replace(payments[-1], tx_id="failed", successful=False),
                 replace(payments[-1], tx_id="unapproved", locally_approved=False),
                 replace(payments[-1], tx_id="zero", value_wei=0))
        self.lab.evidence = replace(EMPTY_EVIDENCE, matched_reference=payees[0], has_reference=True, reasons=())
        self.lab.context = replace(EMPTY, events=payments[:-1] + extra)
        self.assertIs(self.wallet.review(REQUEST).decision.status, Status.REVIEW)
        self.lab.profile = "established"
        self.assert_unavailable()
        self.lab.context = replace(EMPTY, events=payments + extra)
        self.assertIs(self.wallet.review(REQUEST).decision.status, Status.REVIEW)
        self.lab.profile = "sparse"
        self.assert_unavailable()

    def test_full_address_verification_precedes_separate_approval(self):
        self.lab.set_warning()
        for mismatch in (CONTACT, SIMILAR[2:6] + SIMILAR[-4:], SIMILAR.replace("a", "A")):
            review = self.wallet.review(WARNING)
            self.assertFalse(self.wallet.verify(review.review_id, mismatch))
            self.assertFalse(self.wallet.verify(review.review_id, SIMILAR))
            with self.assertRaises(Denied):
                self.wallet.approve(review.review_id)
        review = self.wallet.review(WARNING)
        with self.assertRaises(Denied):
            self.wallet.approve(review.review_id)
        self.assertTrue(self.wallet.verify(review.review_id, SIMILAR))
        self.assertFalse(self.lab.calls)
        approval = self.wallet.approve(review.review_id)
        self.assertEqual(self.wallet.approve(review.review_id), approval)
        self.assertFalse(self.lab.calls)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "CONFIRMED")

    def test_failed_verification_write_keeps_warning_unapproved(self):
        self.lab.set_warning()
        review = self.wallet.review(WARNING)
        with patch.object(self.wallet, "_event", side_effect=sqlite3.OperationalError("injected")):
            with self.assertRaisesRegex(Denied, "STORAGE_UNAVAILABLE"):
                self.wallet.verify(review.review_id, SIMILAR)
        with self.assertRaisesRegex(Denied, "NOT_READY"):
            self.wallet.approve(review.review_id)
        self.assertTrue(self.wallet.verify(review.review_id, SIMILAR))
        self.assertFalse(self.lab.calls)

    def test_approval_expires_from_original_review_even_after_repeated_approval(self):
        review, approval = self.approve_ready()
        self.lab.now += 299
        self.assertEqual(self.wallet.approve(review.review_id), approval)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "CONFIRMED")
        for elapsed in (300, -0.01):
            with self.subTest(elapsed=elapsed):
                _, ticket = self.approve_ready()
                self.lab.now += elapsed
                self.assertEqual(self.wallet.execute_once(ticket).reason, "EXPIRED")
        self.assertEqual(len(self.lab.calls), 1)

    def test_cancel_and_replacement_invalidate_outstanding_approval(self):
        review, approval = self.approve_ready()
        self.wallet.cancel(review.review_id)
        self.wallet.cancel(review.review_id)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "BLOCKED")
        _, next_approval = self.approve_ready()
        self.wallet.review(replace(REQUEST, value_wei=2))
        self.assertEqual(self.wallet.execute_once(next_approval).outcome, "BLOCKED")
        _, fresh_approval = self.approve_ready()
        self.wallet.review(replace(REQUEST, value_wei=0))
        self.assertEqual(self.wallet.execute_once(fresh_approval).outcome, "BLOCKED")
        self.assertFalse(self.lab.calls)

    def test_owner_session_instance_and_sender_scope(self):
        review, approval = self.approve_ready()
        wrong_sender = replace(SETTINGS, sender=CONTACT)
        wrong_instance = replace(SETTINGS, instance="other")
        others = (self.lab.wallet(owner="stranger"), self.lab.wallet(session="tab-b"),
                  self.lab.wallet(cfg=wrong_sender), self.lab.wallet(cfg=wrong_instance))
        for wallet in others:
            self.assertFalse(wallet.verify(review.review_id, NEW))
            with self.assertRaises(Denied):
                wallet.approve(review.review_id)
            with self.assertRaises(Denied):
                wallet.cancel(review.review_id)
            self.assertEqual(wallet.execute_once(approval).outcome, "BLOCKED")
        execution = self.wallet.execute_once(approval)
        for wallet in (others[0], others[2], others[3]):
            self.assertIsNone(wallet.latest())
            self.assertEqual(wallet.reconcile(execution.execution_id).outcome, "BLOCKED")
        self.assertEqual(others[1].latest(), (execution, review.draft))
        self.assertFalse(self.lab.lookups)

    def test_delayed_review_cannot_overwrite_newer_review(self):
        entered, release = threading.Event(), threading.Event()

        def delay_prepare():
            entered.set()
            if not release.wait(5):
                raise TimeoutError

        self.lab.before_prepare = delay_prepare
        with ThreadPoolExecutor(max_workers=1) as pool:
            earlier = pool.submit(self.wallet.review, REQUEST)
            try:
                self.assertTrue(entered.wait(5))
                self.lab.before_prepare = lambda: None
                fresh, _ = self.approve_ready(request=replace(REQUEST, value_wei=2))
            finally:
                release.set()
            self.assertEqual(earlier.result().decision.reasons, ("SUPERSEDED",))
        self.assertTrue(self.wallet.approve(fresh.review_id))

    def test_cancel_and_expiry_win_during_reassessment(self):
        review, approval = self.approve_ready()
        self.lab.before_prepare = lambda: self.lab.wallet().cancel(review.review_id)
        self.assertEqual(self.wallet.execute_once(approval).reason, "CLOSED")
        self.lab.before_prepare = lambda: None
        _, approval = self.approve_ready()
        self.lab.before_prepare = lambda: setattr(self.lab, "now", self.lab.now + 300)
        self.assertEqual(self.wallet.execute_once(approval).reason, "EXPIRED")
        self.assertFalse(self.lab.calls)

    def test_reassessment_binds_draft_balance_block_context_model_and_policy(self):
        changes = (
            ("draft", replace(self.lab.draft, nonce=2)), ("draft", replace(self.lab.draft, gas_limit=22000)),
            ("draft", replace(self.lab.draft, max_fee_per_gas=21)), ("draft", replace(self.lab.draft, priority_fee_per_gas=2)),
            ("balance", self.lab.balance - 1), ("context", replace(EMPTY, revision="revision-2")),
            ("context", replace(EMPTY, events=(GUARDED.events[1],))),
            ("risk", replace(self.lab.risk, score=0.2)), ("info", replace(MODEL, model_version="other")),
        )
        for field, value in changes:
            with self.subTest(field=field, value=value):
                _, approval = self.approve_ready()
                with patch.object(self.lab, field, value):
                    self.assertEqual(self.wallet.execute_once(approval).reason, "REVIEW_REQUIRED")
        _, approval = self.approve_ready()
        with patch.object(self.lab, "block", 11), patch.object(self.lab, "context", replace(EMPTY, before_block=11)):
            self.assertEqual(self.wallet.execute_once(approval).reason, "REVIEW_REQUIRED")
        _, approval = self.approve_ready()
        self.assertEqual(self.lab.wallet(params=replace(PARAMS, global_threshold=0.7)).execute_once(approval).reason,
                         "REVIEW_REQUIRED")
        self.assertFalse(self.lab.calls)

    def test_changes_during_final_decision_prevent_dispatch(self):
        decide = self.lab.decide
        changes = (
            ("context", replace(EMPTY, revision="revision-2")),
            ("context", replace(EMPTY, verified_contacts=(CONTACT,))),
            ("context", replace(EMPTY, events=GUARDED.events)),
            ("info", replace(MODEL, model_version="new-release")),
        )
        for field, changed in changes:
            with self.subTest(field=field, changed=changed):
                _, approval = self.approve_ready(request=WARNING)

                def change_provider(*args):
                    setattr(self.lab, field, changed)
                    return decide(*args)

                with patch.object(self.lab, field, getattr(self.lab, field)):
                    with patch.object(self.lab, "decide", side_effect=change_provider):
                        result = self.wallet.execute_once(approval)
                self.assertEqual(result, ExecutionResult("", "BLOCKED", reason="REVIEW_REQUIRED"))
        self.assertIsNone(self.wallet.latest())
        self.assertFalse(self.lab.calls)

    def test_same_block_revision_change_during_final_cutoff_read_prevents_dispatch(self):
        _, approval = self.approve_ready(request=WARNING)
        guarded = replace(GUARDED, revision="revision-2")
        reads = iter((False, True))

        def cutoff_with_context_change():
            if next(reads):
                self.lab.context = guarded
            return self.lab.block

        with patch.object(self.lab, "next_block", side_effect=cutoff_with_context_change) as next_block:
            result = self.wallet.execute_once(approval)
        self.assertEqual(next_block.call_count, 2)
        self.assertEqual(result, ExecutionResult("", "BLOCKED", reason="REVIEW_REQUIRED"))
        self.assertIsNone(self.wallet.latest())
        self.assertFalse(self.lab.calls)

    def test_eight_calls_race_for_one_committed_execution(self):
        review, approval = self.approve_ready()
        workers = 8
        barrier = threading.Barrier(workers, timeout=8)
        self.lab.before_prepare = barrier.wait
        observed_claims = []

        def after_claim(xid):
            with closing(sqlite3.connect(self.path, isolation_level=None, timeout=2)) as db:
                db.execute("BEGIN IMMEDIATE")
                observed_claims.extend(db.execute("""SELECT r.state, e.outcome FROM executions e
                                                     JOIN reviews r ON e.rid=r.rid WHERE xid=?""", (xid,)))
            return ExecutionResult(xid, "CONFIRMED", "mock-hash", 11)

        self.lab.reply = after_claim
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda _: self.lab.wallet().execute_once(approval), range(workers)))
        self.assertEqual(len(self.lab.calls), 1)
        self.assertEqual(observed_claims, [("CLAIMED", "UNKNOWN")])
        self.assertEqual({result.execution_id for result in results}, {self.lab.calls[0][1]})
        self.assertIn("CONFIRMED", {result.outcome for result in results})
        with self.assertRaisesRegex(Denied, "ALREADY_CLAIMED"):
            self.wallet.cancel(review.review_id)

    def test_separate_tabs_compete_for_nonce_and_unresolved_sender(self):
        second = self.lab.wallet(session="second-tab")
        _, first_approval = self.approve_ready()
        _, second_approval = self.approve_ready(second)
        self.lab.reply = lambda xid: ExecutionResult(xid, "PENDING", "mock-hash")
        pending = self.wallet.execute_once(first_approval)
        self.assertEqual(pending.outcome, "PENDING")
        self.assertEqual(second.execute_once(second_approval).reason, "EXECUTION_CONFLICT")
        self.lab.draft = replace(self.lab.draft, nonce=2)
        _, next_approval = self.approve_ready(second)
        self.assertEqual(second.execute_once(next_approval).reason, "EXECUTION_CONFLICT")
        self.assertEqual(len(self.lab.calls), 1)
        self.assertEqual(second.reconcile(pending.execution_id).outcome, "CONFIRMED")
        self.lab.draft = replace(self.lab.draft, nonce=1)
        _, same_nonce = self.approve_ready(second)
        self.assertEqual(second.execute_once(same_nonce).reason, "EXECUTION_CONFLICT")
        self.lab.draft = replace(self.lab.draft, nonce=2)
        new_review, next_approval = self.approve_ready(second)
        next_attempt = second.execute_once(next_approval)
        self.assertEqual(self.wallet.latest(), (next_attempt, new_review.draft))
        self.assertEqual(len(self.lab.calls), 2)

    def test_claim_failure_rolls_back_and_returns_a_stable_error(self):
        review, approval = self.approve_ready()
        audit = self.wallet._event

        def fail_claim(db, rid, event):
            if event == "CLAIMED":
                raise sqlite3.OperationalError("private storage details")
            audit(db, rid, event)

        with patch.object(self.wallet, "_event", side_effect=fail_claim):
            result = self.wallet.execute_once(approval)
        self.assertEqual(result, ExecutionResult("", "BLOCKED", reason="STORAGE_UNAVAILABLE"))
        self.assertFalse(self.lab.calls)
        self.assertIsNone(self.lab.wallet().latest())
        self.assertEqual(self.wallet.approve(review.review_id), approval)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "CONFIRMED")

    def test_lost_reply_reopens_original_execution_and_retains_terminal_result(self):
        review, approval = self.approve_ready()

        def lose_reply(xid):
            raise TimeoutError("private adapter details")

        self.lab.reply = lose_reply
        unknown = self.wallet.execute_once(approval)
        self.assertEqual(unknown.outcome, "UNKNOWN")
        self.assertEqual(self.wallet.execute_once(approval), unknown)
        reopened = self.lab.wallet(session="reopened")
        self.assertEqual(reopened.latest(), (unknown, review.draft))
        confirmed = reopened.reconcile(unknown.execution_id)
        self.assertEqual(confirmed.outcome, "CONFIRMED")
        self.assertEqual(reopened.latest(), (confirmed, review.draft))
        self.assertEqual(reopened.reconcile(unknown.execution_id), confirmed)
        self.assertEqual(self.wallet.execute_once(approval), confirmed)
        self.assertEqual(self.lab.lookups, [unknown.execution_id])
        self.assertEqual(len(self.lab.calls), 1)

    def test_conflicting_incomplete_and_late_receipt_responses(self):
        _, approval = self.approve_ready()
        self.lab.reply = lambda xid: ExecutionResult(xid, "PENDING", "original")
        xid = self.wallet.execute_once(approval).execution_id
        for reply in (ExecutionResult("wrong", "CONFIRMED", "original", 11),
                      ExecutionResult(xid, "CONFIRMED", "different", 11),
                      ExecutionResult(xid, "CONFIRMED", "original"),
                      ExecutionResult(xid, "CONFIRMED", "original", 2**63)):
            with self.subTest(reply=reply):
                self.lab.lookup_reply = lambda _: reply
                result = self.wallet.reconcile(xid)
                self.assertEqual((result.outcome, result.tx_hash, result.block), ("UNKNOWN", "original", None))
        self.lab.lookup_reply = lambda _: ExecutionResult(xid, "FAILED", "original", 11)
        terminal = self.wallet.reconcile(xid)
        self.assertEqual(terminal.outcome, "FAILED")
        self.lab.lookup_reply = lambda _: ExecutionResult(xid, "CONFIRMED", "original", 11)
        self.assertEqual(self.wallet.reconcile(xid), terminal)
        self.assertEqual(len(self.lab.lookups), 5)

    def test_first_incomplete_receipt_keeps_hash_for_late_reconciliation(self):
        _, approval = self.approve_ready()
        self.lab.reply = lambda xid: ExecutionResult(xid, "CONFIRMED", "original")
        first = self.wallet.execute_once(approval)
        self.assertEqual((first.outcome, first.tx_hash, first.block), ("UNKNOWN", "original", None))
        self.lab.lookup_reply = lambda xid: ExecutionResult(xid, "CONFIRMED", "different", 11)
        self.assertEqual(self.wallet.reconcile(first.execution_id), first)
        self.lab.lookup_reply = lambda xid: ExecutionResult(xid, "CONFIRMED", "original", 11)
        self.assertEqual(self.wallet.reconcile(first.execution_id).outcome, "CONFIRMED")

    def test_confirmed_lookup_wins_over_late_submit_reply(self):
        _, approval = self.approve_ready()

        def late_unknown(xid):
            self.lab.wallet(session="reopened").reconcile(xid)
            return ExecutionResult(xid, "UNKNOWN")

        def confirmed_lookup(xid):
            with closing(sqlite3.connect(self.path, isolation_level=None, timeout=2)) as db:
                db.execute("BEGIN IMMEDIATE")
            return ExecutionResult(xid, "CONFIRMED", "mock-hash", 11)

        self.lab.reply = late_unknown
        self.lab.lookup_reply = confirmed_lookup
        terminal = self.wallet.execute_once(approval)
        self.assertEqual(terminal.outcome, "CONFIRMED")
        self.assertEqual(self.wallet.execute_once(approval), terminal)
        self.assertEqual(self.lab.lookups, [terminal.execution_id])
        self.assertEqual(len(self.lab.calls), 1)

    def test_process_exit_at_handoff_keeps_original_claim_unresolved(self):
        script = """
import os
import sys
from tests.test_m4_execution import Lab, REQUEST

lab = Lab(sys.argv[1])
wallet = lab.wallet()
approval = wallet.approve(wallet.review(REQUEST).review_id)
lab.submit_local = lambda *_: os._exit(73)
wallet.execute_once(approval)
"""
        child = subprocess.run([sys.executable, "-B", "-c", script, str(self.path)],
                               cwd=Path(__file__).resolve().parents[1], timeout=12)
        self.assertEqual(child.returncode, 73)
        reopened = self.lab.wallet(session="reopened")
        unresolved, _ = reopened.latest()
        self.assertEqual(unresolved.outcome, "UNKNOWN")
        self.lab.lookup_reply = lambda xid: ExecutionResult(xid, "UNKNOWN")
        self.assertEqual(reopened.reconcile(unresolved.execution_id).outcome, "UNKNOWN")
        self.lab.draft = replace(self.lab.draft, nonce=2)
        _, approval = self.approve_ready(reopened)
        self.assertEqual(reopened.execute_once(approval).reason, "EXECUTION_CONFLICT")
        self.assertFalse(self.lab.calls)
