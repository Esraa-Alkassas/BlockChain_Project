"""Print the six UI states and the complete F3 handoff, offline."""
from dataclasses import asdict
import json
from .fixtures import CASES
from .reference import mock_review, load_dev, mock_score_rows, check_score_rows


def main():
    print("OFFLINE ONLY | arbitrary scores and thresholds | zero network operations")
    batch, _ = load_dev()
    check_score_rows(batch, tuple(mock_score_rows(batch)), "mock-1")
    print(len(batch.cases), "development rows joined successfully")
    for c in CASES:
        r = mock_review(c.draft, c.context)
        print(c.case_id, r.decision.status.value, *r.decision.reasons)
    c = CASES[2]
    state = mock_review(c.draft, c.context)
    print(json.dumps({"M1_context": asdict(c.context),
                      "M2_evidence": asdict(state.evidence),
                      "M2_vector": state.evidence.vector(),
                      "M3_decision_for_M4": asdict(state.decision),
                      "M4_action": "Cancel before signing"}, indent=2))


if __name__ == "__main__":
    main()
