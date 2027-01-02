"""Consumer checks for the Streamlit M4 wallet using isolated wallet doubles."""

from __future__ import annotations

import unittest
from dataclasses import dataclass, replace
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from poisonshield.app.view import WalletView
from poisonshield.shared.contracts import (
    Decision,
    Draft,
    Evidence,
    ExecutionResult,
    ReviewState,
    RiskAssessment,
    Status,
    ThresholdSelection,
    TransferRequest,
)

if find_spec("streamlit") and find_spec("eth_utils"):
    from streamlit.testing.v1 import AppTest
else:
    AppTest = None


SENDER = "0x" + "1" * 40
RECIPIENT = "0x" + "4" * 40
CONTACT = "0xabcd" + "2" * 32 + "7890"
SIMILAR = "0xabcd" + "3" * 32 + "7890"
ENTRY = Path(__file__).resolve().parents[1] / "poisonshield" / "app" / "main.py"


def evidence(guard: bool = False) -> Evidence:
    return Evidence(
        4 if guard else 0,
        4 if guard else 0,
        guard,
        guard,
        False,
        0,
        guard,
        guard,
        CONTACT if guard else None,
        CONTACT if guard else None,
        ("SIMILAR_VERIFIED", "INBOUND_ONLY") if guard else ("NO_REFERENCE",),
    )


@dataclass
class Scenario:
    status: Status = Status.VERIFY
    guard: bool = True


class WalletDouble:
    """Small stateful consumer double; the app owns the rendered interaction."""

    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.reviews = []
        self.verifications = []
        self.approvals = []
        self.cancellations = []
        self.executions = []
        self.lookups = []
        self.result = None

    def review(self, request: TransferRequest) -> ReviewState:
        self.reviews.append(request)
        draft = Draft(request.chain_id, request.sender, request.recipient, request.value_wei,
                      1, 21000, 20, 1)
        ready = self.scenario.status in (Status.REVIEW, Status.VERIFY)
        return ReviewState(
            f"review-{len(self.reviews)}", draft if ready else None, "rev-1",
            Decision(
                self.scenario.status,
                ("SIMILAR_VERIFIED",) if self.scenario.guard else (),
                RiskAssessment(0.10, "ui-test") if ready else None,
                ThresholdSelection("sparse", 0.55, "ui-policy") if ready else None,
                self.scenario.guard,
            ),
            evidence(self.scenario.guard) if ready else None,
        )

    def verify(self, review_id: str, independently_obtained_address: str) -> bool:
        self.verifications.append((review_id, independently_obtained_address))
        return independently_obtained_address.lower() == SIMILAR.lower()

    def approve(self, review_id: str) -> str:
        self.approvals.append(review_id)
        return "approval-1"

    def cancel(self, review_id: str) -> None:
        self.cancellations.append(review_id)

    def execute_once(self, approval_id: str) -> ExecutionResult:
        self.executions.append(approval_id)
        self.result = ExecutionResult("execution-12345678", "CONFIRMED", "0xhash", 12)
        return self.result

    def reconcile(self, execution_id: str) -> ExecutionResult:
        self.lookups.append(execution_id)
        self.result = ExecutionResult(execution_id, "PENDING")
        return self.result


@unittest.skipIf(AppTest is None, "Streamlit UI dependencies are not installed")
class WalletUiTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.wallet = WalletDouble(Scenario())
        self.view = WalletView("SIMULATION", SENDER, 31337, RECIPIENT, self._latest, "test-run")
        self.patch = patch.dict("os.environ", {
            "POISONSHIELD_MODE": "SIMULATION",
            "POISONSHIELD_HOME": str(self.temp),
        })
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def _latest(self):
        if self.wallet.result is None:
            return None
        return self.wallet.result, Draft(31337, SENDER, RECIPIENT, 10**16, 1, 21000, 20, 1)

    def app(self):
        app = AppTest.from_string(
            "import streamlit as st\n"
            "from poisonshield.app.wallet_ui import render_wallet\n"
            "render_wallet(st.session_state.test_wallet, st.session_state.test_view)",
            default_timeout=15,
        )
        app.session_state["test_wallet"] = self.wallet
        app.session_state["test_view"] = self.view
        return app.run()

    def entry(self):
        return AppTest.from_file(str(ENTRY), default_timeout=15).run()

    @staticmethod
    def field(app, label):
        return next(x for x in app.text_input if x.label == label)

    @staticmethod
    def button(app, label):
        return next(x for x in app.button if x.label == label)

    def test_guard_warning_cancel_and_no_dispatch(self):
        app = self.app()
        self.assertIn("SIMULATION", " ".join(x.value for x in app.markdown))
        self.assertEqual(len(self.wallet.reviews), 0)
        self.field(app, "Recipient address").set_value(SIMILAR)
        self.button(app, "Review transfer").click().run()
        self.assertIn("Review transfer · VERIFY", [x.value for x in app.subheader])
        self.assertTrue(any("verified contact" in x.value.lower() for x in app.warning))
        rendered = " ".join(x.value for x in app.markdown)
        self.assertIn("0.01 ETH", rendered)
        self.assertIn("Simulation", rendered)
        self.assertIn("Maximum fee", rendered)
        self.assertIn("0.00000000000042 ETH", rendered)
        self.assertIn("Chain ID 31337", rendered)
        self.assertTrue(any("cannot establish recipient identity" in x.value for x in app.caption))
        self.assertIn("Experimental score **0.10**", rendered)
        self.assertIn("Policy cutoff **0.55**", rendered)
        self.assertIn(SIMILAR, [x.value for x in app.code])
        self.assertIn(CONTACT, [x.value for x in app.code])
        self.assertFalse(any(x.label == "Approve and send" for x in app.button))
        self.button(app, "Cancel transfer").click().run()
        self.assertEqual(len(self.wallet.cancellations), 1)
        self.assertEqual(self.wallet.approvals, [])
        self.assertEqual(self.wallet.executions, [])

    def test_mismatch_closes_review_and_correct_verification_needs_explicit_approval(self):
        app = self.app()
        self.field(app, "Recipient address").set_value(SIMILAR)
        self.button(app, "Review transfer").click().run()
        independent = next(x for x in app.text_input if x.label == "Independent recipient address")
        independent.set_value(RECIPIENT)
        self.button(app, "Verify address").click().run()
        self.assertEqual(len(self.wallet.verifications), 1)
        self.assertTrue(any("Compose transfer" in x.value for x in app.subheader))
        self.assertEqual(self.wallet.approvals, [])

        app = self.app()
        self.field(app, "Recipient address").set_value(SIMILAR)
        self.button(app, "Review transfer").click().run()
        next(x for x in app.text_input if x.label == "Independent recipient address").set_value(SIMILAR)
        self.button(app, "Verify address").click().run()
        self.assertEqual(self.wallet.approvals, [])
        self.assertTrue(any("Independent address verified" in x.value for x in app.success))
        self.button(app, "Approve and send").click().run()
        self.assertEqual(len(self.wallet.approvals), 1)
        self.assertEqual(len(self.wallet.executions), 1)
        self.assertTrue(any("Transfer confirmed" in x.value for x in app.success))

    def test_edit_invalidates_review_and_invalid_or_unavailable_have_no_send(self):
        app = self.app()
        self.field(app, "Recipient address").set_value(SIMILAR)
        self.button(app, "Review transfer").click().run()
        self.button(app, "Edit transfer").click().run()
        self.assertEqual(len(self.wallet.cancellations), 1)
        self.assertEqual(self.wallet.approvals, [])

        for status in (Status.INVALID, Status.UNAVAILABLE):
            self.wallet.scenario.status = status
            app = self.app()
            self.field(app, "Recipient address").set_value(RECIPIENT)
            self.button(app, "Review transfer").click().run()
            self.assertFalse(any(x.label == "Approve and send" for x in app.button))
            self.assertEqual(self.wallet.executions, [])

    def test_failed_cancel_only_allows_explicit_retry(self):
        from poisonshield.execution.m4_wallet import Denied
        self.wallet.scenario = Scenario(Status.REVIEW, False)
        app = self.app()
        self.button(app, "Review transfer").click().run()
        with patch.object(self.wallet, "cancel", side_effect=Denied("STORAGE_UNAVAILABLE")) as cancel:
            self.button(app, "Cancel transfer").click().run()
            app.run()
            cancel.assert_called_once()
            self.assertFalse(app.success or app.info)
            self.assertEqual([b.label for b in app.button], ["Retry cancellation"])
        self.button(app, "Retry cancellation").click().run()
        self.assertIn("Transfer canceled.", [x.value for x in app.info])
        self.assertFalse(self.wallet.executions or self.wallet.approvals)

    def test_history_outage_hides_actions_until_recovery(self):
        self.wallet.result = ExecutionResult("saved-id", "UNKNOWN")
        def unavailable():
            raise OSError("private storage details")

        with patch.object(self, "view", replace(self.view, latest=unavailable)):
            app = self.app()
            self.assertIn("UNAVAILABLE", app.error[0].value)
            self.assertEqual([b.label for b in app.button], ["Check status"])
        app.session_state["test_view"] = self.view
        self.button(app, "Check status").click().run()
        self.assertIn("Transfer status · UNKNOWN", [x.value for x in app.subheader])
        self.assertFalse(self.wallet.executions or self.wallet.lookups)

    def test_reopened_pending_is_lookup_only(self):
        self.wallet.result = ExecutionResult("execution-12345678", "PENDING")
        app = self.app()
        self.assertIn("Transfer status · PENDING", [x.value for x in app.subheader])
        self.assertTrue(any(x.label == "Check status" for x in app.button))
        self.assertFalse(any(x.label == "Approve and send" for x in app.button))
        self.button(app, "Check status").click().run()
        self.assertEqual(self.wallet.lookups, ["execution-12345678"])
        self.assertEqual(self.wallet.executions, [])
        self.assertIn("Transfer status · PENDING", [x.value for x in app.subheader])

    def test_failed_receipt_and_expired_approval_are_distinct(self):
        from poisonshield.execution.m4_wallet import Denied

        self.wallet.scenario = Scenario(Status.REVIEW, False)
        app = self.app()
        self.button(app, "Review transfer").click().run()
        with patch.object(self.wallet, "approve", side_effect=Denied("EXPIRED")):
            self.button(app, "Approve and send").click().run()
        self.assertIn("Transfer status · BLOCKED", [x.value for x in app.subheader])
        self.assertIn("expired", app.error[0].value)
        self.assertFalse(self.wallet.executions)

        self.wallet.result = ExecutionResult("failed-id", "FAILED", "mock-hash", 12)
        app = self.app()
        self.assertIn("Transfer status · FAILED", [x.value for x in app.subheader])
        self.assertIn("failed", app.error[0].value)
        self.assertFalse(app.success)
        self.button(app, "Start another transfer").click().run()
        self.assertIn("Compose transfer", [x.value for x in app.subheader])
        self.assertFalse(self.wallet.executions)

    def test_same_sender_new_instance_drops_old_receipt_and_waiting_state(self):
        for status in ("CONFIRMED", "UNKNOWN"):
            with self.subTest(status=status):
                self.wallet.result = ExecutionResult("old-run-id", status, "mock-hash", 10)
                app = self.app()
                self.assertIn(f"Transfer status · {status}", [x.value for x in app.subheader])
                self.wallet.result = None
                app.session_state["test_view"] = replace(self.view, instance="new-run")
                app.run()
                self.assertIn("Compose transfer", [x.value for x in app.subheader])
                self.assertFalse(app.success)
                self.assertFalse(self.wallet.lookups)

    def test_real_entry_f3_cancel_f1_approval_and_reopen(self):
        from poisonshield.app.simulation import SimulationExecutor

        with (patch.object(SimulationExecutor, "submit_local", autospec=True,
                           side_effect=SimulationExecutor.submit_local) as submit,
              patch.object(SimulationExecutor, "lookup", autospec=True) as lookup):
            app = self.entry()
            self.assertIn("Review transfer", [x.label for x in app.button])
            self.button(app, "Review transfer").click().run()
            self.assertIn("Review transfer · VERIFY", [x.value for x in app.subheader])
            self.button(app, "Cancel transfer").click().run()
            submit.assert_not_called()

            app = self.entry()
            app.selectbox(key="m4_scenario_picker").select("F1").run()
            self.button(app, "Review transfer").click().run()
            self.assertIn("Review transfer · REVIEW", [x.value for x in app.subheader])
            self.button(app, "Approve and send").click().run()
            submit.assert_called_once()
            self.assertTrue(any("Transfer confirmed" in x.value for x in app.success))
            app = self.entry()
            app.run()
            submit.assert_called_once()
            lookup.assert_not_called()
            self.assertTrue(any("Transfer confirmed" in x.value for x in app.success))

    def test_real_entry_fixture_status_matrix(self):
        expected = {
            "F1": "REVIEW", "F2": "REVIEW", "F3": "VERIFY",
            "F4": "REVIEW", "F5": "REVIEW", "F6": "UNAVAILABLE",
        }
        for case, status in expected.items():
            with self.subTest(case=case):
                app = self.entry()
                app.selectbox(key="m4_scenario_picker").select(case).run()
                self.button(app, "Review transfer").click().run()
                self.assertIn(f"Review transfer · {status}", [x.value for x in app.subheader])
                if status == "UNAVAILABLE":
                    self.assertFalse(any(x.label == "Approve and send" for x in app.button))

    def test_lost_response_reopens_for_explicit_lookup_only(self):
        from poisonshield.app.simulation import SimulationExecutor

        dispatch = SimulationExecutor.submit_local

        def lose_response(executor, draft, execution_id):
            dispatch(executor, draft, execution_id)
            raise TimeoutError("Response lost after the simulated receipt was saved")

        with (patch.object(SimulationExecutor, "submit_local", autospec=True, side_effect=lose_response) as submit,
              patch.object(SimulationExecutor, "lookup", autospec=True, side_effect=SimulationExecutor.lookup) as lookup):
            app = self.entry()
            self.button(app, "Review transfer").click().run()
            self.assertEqual(self.field(app, "Independent recipient address").value, "")
            self.field(app, "Independent recipient address").set_value(SIMILAR)
            self.button(app, "Verify address").click().run()
            submit.assert_not_called()
            self.button(app, "Approve and send").click().run()
            self.assertIn("Transfer status · UNKNOWN", [x.value for x in app.subheader])
            app = self.entry()
            self.assertEqual([x.label for x in app.button], ["Check status"])
            lookup.assert_not_called()
            self.button(app, "Check status").click().run()
            self.assertIn("Transfer status · CONFIRMED", [x.value for x in app.subheader])
            self.assertIn(SIMILAR, [x.value for x in app.code])
            submit.assert_called_once()
            lookup.assert_called_once()
            self.assertEqual(lookup.call_args.args[-1], submit.call_args.args[-1])


if __name__ == "__main__":
    unittest.main()
