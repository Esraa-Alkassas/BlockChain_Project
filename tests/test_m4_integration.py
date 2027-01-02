"""Exercise the packaged M4 composition without a node or model artifacts."""
from importlib.util import find_spec
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from poisonshield.app.bootstrap import open_wallet
from poisonshield.shared.contracts import Status, TransferRequest


@unittest.skipUnless(find_spec("eth_utils"), "M4 checksum dependency unavailable")
class SimulationIntegration(unittest.TestCase):
    def setUp(self):
        from poisonshield.app.simulation import SimulationExecutor

        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.executor = SimulationExecutor

    @staticmethod
    def request(view, recipient=None):
        return TransferRequest(view.chain_id, view.sender, recipient or view.recipient, 10**16)

    def test_fixture_outcomes_and_warning_evidence(self):
        results = []
        for index in range(1, 7):
            case_id = f"F{index}"
            wallet, view = open_wallet("SIMULATION", self.root, "browser", case_id)
            with self.subTest(case=case_id):
                self.assertEqual(view.mode, "SIMULATION")
                results.append(wallet.review(self.request(view)))

        self.assertEqual([result.decision.status for result in results],
                         [Status.REVIEW, Status.REVIEW, Status.VERIFY, Status.REVIEW, Status.REVIEW, Status.UNAVAILABLE])
        warning, verified = results[2:4]
        self.assertEqual(warning.decision.assessment.score, 0.10)
        self.assertEqual(warning.decision.selection.threshold, 0.55)
        self.assertTrue(warning.decision.mandatory_verification)
        self.assertEqual((warning.evidence.prefix, warning.evidence.suffix), (4, 4))
        self.assertEqual(warning.evidence.guard_reference, results[0].draft.recipient)
        self.assertNotEqual(warning.draft.recipient, warning.evidence.guard_reference)
        self.assertEqual(warning.evidence.approved_outgoing_count, 0)
        self.assertTrue(warning.evidence.inbound_only)
        self.assertFalse(warning.evidence.exact_verified)
        self.assertTrue(verified.evidence.exact_verified)
        self.assertTrue(verified.evidence.inbound_only)
        self.assertFalse(verified.decision.mandatory_verification)
        self.assertIsNone(results[4].evidence.matched_reference)
        self.assertIsNone(results[5].draft)

    def test_partial_store_never_reopens_as_a_new_wallet(self):
        from shutil import copyfile
        from poisonshield.app.bootstrap import StartupUnavailable

        wallet, view = open_wallet("SIMULATION", self.root, "first", "F1")
        approval = wallet.approve(wallet.review(self.request(view)).review_id)
        self.assertEqual(wallet.execute_once(approval).outcome, "CONFIRMED")
        for file in self.root.glob("*.sqlite3"):
            with self.subTest(file=file.name), TemporaryDirectory() as folder:
                partial = Path(folder)
                copyfile(file, partial / file.name)
                with self.assertRaises(StartupUnavailable):
                    open_wallet("SIMULATION", partial, "restart")
                self.assertEqual(len(list(partial.iterdir())), 1)

    def test_incorrect_mixed_case_is_invalid(self):
        from eth_utils import to_checksum_address

        wallet, view = open_wallet("SIMULATION", self.root, "browser", "F3")
        checksummed = to_checksum_address(view.recipient)
        incorrect = "0xaBCd" + view.recipient[6:]
        if incorrect == checksummed:
            incorrect = "0xAbCd" + view.recipient[6:]
        self.assertIs(wallet.review(self.request(view, incorrect)).decision.status, Status.INVALID)
        self.assertIs(wallet.review(self.request(view, checksummed)).decision.status, Status.VERIFY)

    def test_two_sequential_approvals_and_durable_lookup(self):
        submit_local = self.executor.submit_local
        lookup = self.executor.lookup
        first, view = open_wallet("SIMULATION", self.root, "first-browser", "F1")
        first_review = first.review(self.request(view))
        first_approval = first.approve(first_review.review_id)
        saved_reply = None

        def submit_then_lose_reply(executor, draft, execution_id):
            nonlocal saved_reply
            saved_reply = submit_local(executor, draft, execution_id)
            raise ConnectionError("Simulated lost response")

        with patch.object(self.executor, "submit_local", autospec=True, side_effect=submit_then_lose_reply) as submit:
            uncertain = first.execute_once(first_approval)
            self.assertEqual(uncertain.outcome, "UNKNOWN")
            self.assertEqual(first.execute_once(first_approval), uncertain)
            submit.assert_called_once()

        resumed, resumed_view = open_wallet("SIMULATION", self.root, "second-browser", "F2")
        self.assertEqual(resumed_view.latest(), (uncertain, first_review.draft))
        with (patch.object(self.executor, "lookup", autospec=True, side_effect=lookup) as read,
              patch.object(self.executor, "submit_local", autospec=True, side_effect=submit_local) as submit):
            receipt = resumed.reconcile(uncertain.execution_id)
            self.assertEqual(receipt, saved_reply)
            self.assertEqual(resumed.reconcile(uncertain.execution_id), receipt)
            read.assert_called_once()
            submit.assert_not_called()

            second_review = resumed.review(self.request(resumed_view))
            self.assertEqual(second_review.draft.nonce, first_review.draft.nonce + 1)
            second_approval = resumed.approve(second_review.review_id)
            second_receipt = resumed.execute_once(second_approval)
            self.assertEqual(second_receipt.outcome, "CONFIRMED")
            self.assertEqual(second_receipt.block, receipt.block + 1)
            reopened, _ = open_wallet("SIMULATION", self.root, "first-browser", "F1")
            self.assertEqual(reopened.execute_once(first_approval), receipt)
            submit.assert_called_once()


@unittest.skipUnless(find_spec("streamlit") and find_spec("eth_utils"), "M4 UI dependencies unavailable")
class EntryPointStartup(unittest.TestCase):
    def run_app(self, root, mode=None):
        from streamlit.testing.v1 import AppTest

        settings = {"POISONSHIELD_HOME": str(root)}
        if mode is not None:
            settings["POISONSHIELD_MODE"] = mode
        script = Path(__file__).resolve().parents[1] / "poisonshield" / "app" / "main.py"
        with patch.dict("os.environ", settings):
            if mode is None:
                os.environ.pop("POISONSHIELD_MODE", None)
            return AppTest.from_file(str(script), default_timeout=15).run()

    def test_default_mode_opens_offline_simulation(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = self.run_app(root)
            self.assertFalse(app.exception)
            self.assertEqual(app.title[0].value, "PoisonShield Wallet")
            self.assertIn("SIMULATION", " ".join(element.value for element in app.markdown))
            self.assertEqual(app.sidebar.selectbox[0].value, "F3")
            self.assertEqual({path.name for path in root.iterdir()},
                             {"simulation-wallet.sqlite3", "simulation-receipts.sqlite3"})

    def test_scenario_survives_review_and_cancel_reruns(self):
        with (TemporaryDirectory() as tmp,
              patch.dict(os.environ, {"POISONSHIELD_MODE": "SIMULATION", "POISONSHIELD_HOME": tmp})):
            app = self.run_app(Path(tmp), "SIMULATION")
            app.sidebar.selectbox[0].select("F1").run()
            suggested = app.text_input[0].value
            next(button for button in app.button if button.label == "Review transfer").click().run()
            self.assertFalse(app.exception)
            self.assertFalse(app.sidebar.selectbox)
            self.assertTrue(any("REVIEW" in header.value for header in app.subheader))
            next(button for button in app.button if button.label == "Cancel transfer").click().run()
            self.assertFalse(app.exception)
            self.assertEqual(app.sidebar.selectbox[0].value, "F1")
            self.assertEqual(app.text_input[0].value, suggested)

    def test_local_and_invalid_modes_have_no_simulation_fallback(self):
        for mode in ("LOCAL ANVIL", "unexpected"):
            with self.subTest(mode=mode), TemporaryDirectory() as tmp:
                root = Path(tmp)
                app = self.run_app(root, mode)
                self.assertFalse(app.exception)
                self.assertIn("UNAVAILABLE", app.error[0].value)
                self.assertFalse(app.sidebar.selectbox)
                self.assertFalse(app.button)
                self.assertEqual(list(root.iterdir()), [])
