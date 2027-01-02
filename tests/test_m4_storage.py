"""Failure injection against disposable, file-backed SQLite wallets."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from poisonshield.execution.m4_wallet import Denied
from poisonshield.shared.contracts import ExecutionResult, Status
from tests.test_m4_execution import Lab, REQUEST


class WalletStorageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "wallet.sqlite3"
        self.lab = Lab(self.path)
        self.wallet = self.lab.wallet()

    def sql(self, statement):
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            return db.execute(statement).fetchall()

    def interrupt_audit(self, event):
        self.sql(f"""CREATE TRIGGER fail_write BEFORE INSERT ON audit
                     WHEN NEW.event = '{event}' BEGIN
                     SELECT RAISE(ABORT, 'private SQLite failure'); END""")

    def test_review_and_approval_write_faults_grant_no_authority(self):
        self.interrupt_audit("READY")
        failed = self.wallet.review(REQUEST)
        self.assertIs(failed.decision.status, Status.UNAVAILABLE)
        self.assertEqual(failed.decision.reasons, ("STORAGE_UNAVAILABLE",))
        self.assertEqual(self.sql("SELECT state FROM reviews"), [])
        with self.assertRaises(Denied):
            self.wallet.approve(failed.review_id)
        self.sql("DROP TRIGGER fail_write")

        review = self.wallet.review(REQUEST)
        self.interrupt_audit("APPROVED")
        with self.assertRaisesRegex(Denied, "^STORAGE_UNAVAILABLE$"):
            self.wallet.approve(review.review_id)
        self.assertEqual(self.sql("SELECT state, approval_id FROM reviews"), [("READY", None)])
        self.assertIsNone(self.wallet.latest())
        self.assertFalse(self.lab.calls)

    def test_failed_cancel_is_reported_and_retry_closes_review(self):
        review = self.wallet.review(REQUEST)
        approval = self.wallet.approve(review.review_id)
        self.interrupt_audit("CANCELLED")
        with self.assertRaisesRegex(Denied, "^STORAGE_UNAVAILABLE$"):
            self.wallet.cancel(review.review_id)
        self.assertEqual(self.sql("SELECT state FROM reviews"), [("STALE",)])
        reopened = self.lab.wallet()
        self.assertEqual(reopened.execute_once(approval).outcome, "BLOCKED")
        with self.assertRaises(Denied):
            reopened.approve(review.review_id)
        self.assertFalse(self.lab.calls)
        self.sql("DROP TRIGGER fail_write")
        self.wallet.cancel(review.review_id)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "BLOCKED")
        self.assertFalse(self.lab.calls)

    def test_cancel_during_database_outage_blocks_old_approval_across_reruns(self):
        review = self.wallet.review(REQUEST)
        approval = self.wallet.approve(review.review_id)
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("offline")):
            with self.assertRaises(Denied):
                self.wallet.cancel(review.review_id)
        resumed = self.lab.wallet()
        with self.assertRaises(Denied):
            resumed.approve(review.review_id)
        self.assertEqual(resumed.execute_once(approval).outcome, "BLOCKED")
        resumed.cancel(review.review_id)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "BLOCKED")
        self.assertFalse(self.lab.calls)

    def test_deferred_constraint_rejects_claim_at_commit(self):
        review = self.wallet.review(REQUEST)
        approval = self.wallet.approve(review.review_id)
        # Force an actual commit failure after the claim and audit inserts have run.
        self.sql("""CREATE TABLE invalid_claim (
                    rid TEXT REFERENCES reviews(rid) DEFERRABLE INITIALLY DEFERRED)""")
        self.sql("""CREATE TRIGGER fail_commit AFTER INSERT ON executions BEGIN
                    INSERT INTO invalid_claim VALUES ('no-such-review'); END""")
        result = self.wallet.execute_once(approval)
        self.assertEqual(result, ExecutionResult("", "BLOCKED", reason="STORAGE_UNAVAILABLE"))
        self.assertFalse(self.lab.calls)
        self.assertEqual(self.sql("SELECT state FROM reviews"), [("APPROVED",)])
        self.assertEqual(self.sql("SELECT outcome FROM executions"), [])
        self.assertEqual(self.sql("SELECT event FROM audit WHERE event='CLAIMED'"), [])
        self.sql("DROP TRIGGER fail_commit")
        self.wallet.cancel(review.review_id)
        self.assertEqual(self.wallet.execute_once(approval).outcome, "BLOCKED")
        self.assertFalse(self.lab.calls)

    def test_receipt_write_failure_recovers_by_lookup_without_second_send(self):
        approval = self.wallet.approve(self.wallet.review(REQUEST).review_id)
        self.interrupt_audit("CONFIRMED")
        uncertain = self.wallet.execute_once(approval)
        self.assertEqual((uncertain.outcome, uncertain.reason), ("UNKNOWN", "STORAGE_UNAVAILABLE"))
        xid = uncertain.execution_id
        self.assertEqual(self.sql("SELECT outcome, tx_hash, block_number FROM executions"),
                         [("UNKNOWN", None, None)])
        self.assertEqual(self.wallet.execute_once(approval).execution_id, xid)
        reopened = self.lab.wallet(session="new-tab")
        self.assertEqual(reopened.latest()[0].execution_id, xid)
        self.lab.draft = replace(self.lab.draft, nonce=2)
        another = reopened.approve(reopened.review(REQUEST).review_id)
        self.assertEqual(reopened.execute_once(another).outcome, "BLOCKED")
        self.assertEqual(reopened.reconcile(xid).outcome, "UNKNOWN")
        self.sql("DROP TRIGGER fail_write")
        recovered = reopened.reconcile(xid)
        self.assertEqual(recovered.outcome, "CONFIRMED")
        self.assertEqual(self.wallet.execute_once(approval), recovered)
        self.assertEqual(reopened.reconcile(xid), recovered)
        self.assertEqual(self.lab.lookups, [xid, xid])
        self.assertEqual(len(self.lab.calls), 1)

    def test_unreadable_store_denies_actions_and_recovers_original_id(self):
        approval = self.wallet.approve(self.wallet.review(REQUEST).review_id)
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("private path")):
            self.assertIs(self.wallet.review(REQUEST).decision.status, Status.UNAVAILABLE)
            self.assertEqual(self.wallet.execute_once(approval).reason, "STORAGE_UNAVAILABLE")
            with self.assertRaisesRegex(Denied, "^STORAGE_UNAVAILABLE$"):
                self.wallet.latest()
        self.assertFalse(self.lab.calls)
        self.lab.reply = lambda xid: ExecutionResult(xid, "UNKNOWN")
        first = self.wallet.execute_once(approval)
        with patch("sqlite3.connect", side_effect=sqlite3.OperationalError("private path")):
            self.assertEqual(self.wallet.reconcile(first.execution_id).reason, "STORAGE_UNAVAILABLE")
        self.assertFalse(self.lab.lookups)
        self.assertEqual(self.wallet.execute_once(approval), first)
        self.assertEqual(self.wallet.reconcile(first.execution_id).outcome, "CONFIRMED")
        self.assertEqual(len(self.lab.calls), 1)
