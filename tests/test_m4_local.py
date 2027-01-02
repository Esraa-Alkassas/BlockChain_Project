"""Composition tests with protocol doubles only. No Anvil, keys or RPC."""
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from poisonshield.app.local import (
    AnvilStatus, LocalPeers, LocalUnavailable, open_local, render_report,
)
from poisonshield.execution.m4_checks import Settings
from poisonshield.shared.contracts import (
    FEATURES, SCHEMA, ContextProvider, Decision, Detector, Draft, Evaluation, Evidence,
    ExecutionResult, LocalExecutor, ModelInfo, Policy, PolicyConfig, ProfileRule,
    Report, RiskAssessment, Status, ThresholdSelection, TransferRequest, WalletContext,
)


class LocalComposition(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        runtime = patch("poisonshield.app.local.version", return_value="1.8.0")
        self.version = runtime.start()
        self.addCleanup(runtime.stop)
        sender, recipient = "0x" + "a" * 40, "0x" + "b" * 40
        self.req = TransferRequest(31337, sender, recipient, 10**16)
        self.cfg = Settings("run-a", sender, frozenset({recipient}),
                            "dataset-1", "model-1", "policy-1", "1.8.0", False)
        self.status = AnvilStatus("http://127.0.0.1:8545", 31337, "run-a",
                                  frozenset({sender, recipient}), True, True, True, True)
        self.inspect = Mock(return_value=self.status)
        chain = Mock(spec=ContextProvider)
        chain.next_block.return_value = 10
        chain.balance_wei.return_value = 10**18
        self.draft = Draft(31337, sender, recipient, 10**16, 0, 21000, 20, 1)
        chain.prepare.return_value = self.draft
        context = WalletContext(sender, 31337, 10, (), (), True, "rev-1")
        chain.get_context.return_value = context
        self.detector = Mock(spec=Detector)
        self.info = ModelInfo(SCHEMA, "dataset-1", "model-1", "train", FEATURES, "1.8.0")
        self.detector.info = self.info
        self.detector.normalize_recipient.side_effect = str.lower
        reasons = ("NO_DISTINCT_REFERENCE",)
        self.detector.extract_features.return_value = Evidence(
            0, 0, False, False, False, 0, False, False, None, None, reasons,
        )
        risk = RiskAssessment(0.25, "model-1")
        self.detector.score.return_value = risk
        selection = ThresholdSelection("sparse", 0.6, "policy-1")
        policy = Mock(spec=Policy)
        policy.choose_cutoff.return_value = selection
        policy.decide.return_value = Decision(Status.REVIEW, reasons, risk, selection)
        rule = ProfileRule(0.6, 50, 50)
        self.params = PolicyConfig(SCHEMA, "dataset-1", "model-1", "policy-1", 0.5, rule, rule)
        self.executor = Mock(spec=LocalExecutor)
        self.executor.submit_local.side_effect = lambda draft, xid: ExecutionResult(xid, "UNKNOWN")
        self.executor.lookup.side_effect = lambda xid: ExecutionResult(xid, "PENDING", "0x" + "c" * 64)
        self.peers = LocalPeers(self.cfg, self.inspect, chain, self.executor, self.detector,
                                policy, self.params, recipient, context, 0.25)

    def test_compatible_protocols_and_recovery_without_a_node(self):
        wallet, view = open_local(self.root, "session", replace(self.peers, expected_score=0.2500009))
        self.assertEqual(view.mode, "LOCAL ANVIL")
        self.assertTrue((self.root / "anvil.sqlite3").is_file())
        review = wallet.review(self.req)
        self.assertIs(review.decision.status, Status.REVIEW)
        self.executor.submit_local.assert_not_called()
        approval = wallet.approve(review.review_id)
        result = wallet.execute_once(approval)
        self.assertEqual(result.outcome, "UNKNOWN")
        self.assertEqual(wallet.execute_once(approval), result)
        self.executor.submit_local.assert_called_once_with(self.draft, result.execution_id)
        reopened, after = open_local(self.root, "new-session", self.peers)
        self.assertEqual(after.latest(), (result, self.draft))
        self.assertEqual(reopened.reconcile(result.execution_id).outcome, "PENDING")
        self.executor.lookup.assert_called_once_with(result.execution_id)
        self.assertEqual(self.executor.submit_local.call_count, 1)

    def test_reset_during_review_prevents_handoff(self):
        wallet, _ = open_local(self.root, "session", self.peers)
        approval = wallet.approve(wallet.review(self.req).review_id)
        self.inspect.return_value = replace(self.status, instance="reset")
        self.assertEqual(wallet.execute_once(approval).outcome, "BLOCKED")
        self.executor.submit_local.assert_not_called()

    def test_reset_at_handoff_or_lookup_stays_unresolved(self):
        wallet, view = open_local(self.root, "session", self.peers)
        approval = wallet.approve(wallet.review(self.req).review_id)
        # The two reads around the final assessment still see the original run.
        changed = replace(self.status, instance="reset")
        self.inspect.side_effect = (self.status, self.status, changed, changed)
        result = wallet.execute_once(approval)
        self.assertEqual(result.outcome, "UNKNOWN")
        self.assertEqual(wallet.reconcile(result.execution_id).outcome, "UNKNOWN")
        self.assertEqual(view.latest()[0].execution_id, result.execution_id)
        self.executor.submit_local.assert_not_called()
        self.executor.lookup.assert_not_called()

    def test_real_mode_does_not_accept_a_fictional_receipt(self):
        wallet, _ = open_local(self.root, "session", self.peers)
        self.executor.submit_local.side_effect = lambda draft, xid: ExecutionResult(
            xid, "CONFIRMED", "fictional-receipt", 10,
        )
        approval = wallet.approve(wallet.review(self.req).review_id)
        result = wallet.execute_once(approval)
        self.assertEqual(result.outcome, "UNKNOWN")
        self.assertIsNone(result.tx_hash)

    def test_untrusted_run_or_missing_capability_never_opens_store(self):
        for change in (
            dict(endpoint="http://example.invalid:8545"), dict(endpoint="http://127.0.0.1:8545@host"),
            dict(endpoint="http://127.0.0.1:65536"), dict(chain_id=1), dict(instance="reset"),
            dict(disposable_accounts=frozenset()), dict(unforked=False), dict(durable_journal=False),
            dict(pre_sign_revalidation=False), dict(receipt_matching=False),
        ):
            with self.subTest(change=change), self.assertRaises(LocalUnavailable):
                self.inspect.return_value = replace(self.status, **change)
                open_local(self.root, "session", self.peers)
        self.inspect.return_value = self.status
        with self.assertRaises(LocalUnavailable):
            open_local(self.root, "session")
        with self.assertRaises(LocalUnavailable):
            open_local(self.root, "session", replace(self.peers, executor=None))
        fictional = "0xabcd" + "3" * 32 + "7890"
        self.inspect.return_value = replace(
            self.status, disposable_accounts=self.status.disposable_accounts | {fictional},
        )
        cfg = replace(self.cfg, recipients=frozenset({fictional}))
        with self.assertRaises(LocalUnavailable):
            open_local(self.root, "session", replace(self.peers, settings=cfg))
        self.assertFalse(list(self.root.iterdir()))

    def test_incompatible_release_cannot_open(self):
        for change in (dict(fit_split="dev"), dict(schema="v1"), dict(dataset_id="other"),
                       dict(feature_names=FEATURES[::-1]), dict(model_version="other"),
                       dict(sklearn_version="other")):
            with self.subTest(change=change), self.assertRaises(LocalUnavailable):
                self.detector.info = replace(self.info, **change)
                open_local(self.root, "session", self.peers)
        self.detector.info = self.info
        for params in (replace(self.params, policy_version="other"),
                       replace(self.params, sparse=ProfileRule(0.6, 49, 50)),
                       replace(self.params, sparse=ProfileRule(None, 0, 0))):
            with self.subTest(params=params), self.assertRaises(LocalUnavailable):
                open_local(self.root, "session", replace(self.peers, params=params))
        for expected in (0.2500011, float("nan"), float("inf"), True):
            with self.subTest(score=expected), self.assertRaises(LocalUnavailable):
                open_local(self.root, "session", replace(self.peers, expected_score=expected))
        self.version.return_value = "other"
        with self.assertRaises(LocalUnavailable):
            open_local(self.root, "session", self.peers)
        self.assertFalse(list(self.root.iterdir()))

    def test_report_version_and_run_gate(self):
        metrics, paired = self.root / "metrics.csv", self.root / "paired.csv"
        renderer = Mock(spec=Evaluation)
        report = Report("run", "dataset-1", "model-1", "policy-1", str(metrics), str(paired))
        self.assertFalse(render_report(self.cfg, "run", report, renderer))
        metrics.touch()
        paired.touch()
        for field in ("run_id", "dataset_id", "model_version", "policy_version"):
            self.assertFalse(render_report(self.cfg, "run", replace(report, **{field: "wrong"}), renderer))
        renderer.render_results.assert_not_called()
        self.assertTrue(render_report(self.cfg, "run", report, renderer))
        renderer.render_results.assert_called_once_with(report)

    @unittest.skipUnless(find_spec("streamlit") and find_spec("eth_utils"), "M4 UI dependencies unavailable")
    def test_injected_local_ui_uses_checksum_and_no_fixture_selector(self):
        from eth_utils import to_checksum_address
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_string(
            "import streamlit as st\n"
            "from poisonshield.app.main import main\n"
            "main(peers=st.session_state.trusted_test_peers)",
            default_timeout=15,
        )
        app.session_state["trusted_test_peers"] = self.peers
        with patch.dict("os.environ", {"POISONSHIELD_MODE": "LOCAL ANVIL", "POISONSHIELD_HOME": str(self.root)}):
            app.run()
            self.assertFalse(app.exception)
            self.assertFalse(app.sidebar.selectbox)
            self.assertEqual(app.text_input[0].value, "")
            self.assertIn(to_checksum_address(self.req.sender), [x.value for x in app.code])
            self.assertTrue(any("results unavailable" in x.value for x in app.info))
            app.text_input[0].set_value(self.req.recipient)
            next(b for b in app.button if b.label == "Review transfer").click().run()
            self.assertIn(to_checksum_address(self.req.recipient), [x.value for x in app.code])
            self.inspect.return_value = replace(self.status, instance="run-b")
            app.session_state["trusted_test_peers"] = replace(
                self.peers, settings=replace(self.cfg, instance="run-b"),
            )
            app.run()
            self.assertIn("Compose transfer", [x.value for x in app.subheader])
            self.assertFalse(any(b.label == "Approve and send" for b in app.button))
        self.executor.submit_local.assert_not_called()
