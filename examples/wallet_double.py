"""Test double exercising the M4 / M1 boundary. No keys, network, persistence or real funds."""
from dataclasses import dataclass
from poisonshield.shared.contracts import ExecutionResult, Status


@dataclass
class CountingAdapter:
    outcome: str = "CONFIRMED"
    sign_calls: int = 0
    submit_calls: int = 0

    def submit_local(self, draft, execution_id):
        self.sign_calls += 1
        self.submit_calls += 1
        return ExecutionResult(execution_id, self.outcome, "mock-hash",
                               11 if self.outcome == "CONFIRMED" else None)

    def lookup(self, execution_id):
        return ExecutionResult(execution_id, "CONFIRMED", "mock-hash", 11)


class OneReview:
    """One in-memory review only. Simulates control flow, not a signing implementation."""
    def __init__(self, state, adapter):
        self.original = self.current = state
        self.adapter = adapter
        self.checked = self.approved = self.closed = False
        self.result = None

    def cancel(self, review_id):
        if review_id == self.original.review_id:
            self.closed = True

    def verify(self, review_id, independently_obtained_address):
        if self.closed or review_id != self.original.review_id or self.original.draft is None:
            return False
        self.checked = self.original.draft.recipient == independently_obtained_address
        if not self.checked:
            self.closed = True
        return self.checked

    def approve(self, review_id):
        status = self.original.decision.status
        if (self.closed or self.approved or review_id != self.original.review_id or
                status not in (Status.REVIEW, Status.VERIFY) or
                (status == Status.VERIFY and not self.checked)):
            raise ValueError("Approval blocked")
        self.approved = True
        return "demo-approval"

    def execute_once(self, approval_id):
        if (approval_id != "demo-approval" or not self.approved or
                self.current != self.original or self.closed):
            self.closed = True
            return ExecutionResult("demo-execution", "BLOCKED")
        self.closed = True
        self.result = self.adapter.submit_local(self.original.draft, "demo-execution")
        return self.result

    def reconcile(self, execution_id):
        if not self.result or self.result.execution_id != execution_id:
            raise ValueError("Unknown execution")
        self.result = self.adapter.lookup(execution_id)
        return self.result
