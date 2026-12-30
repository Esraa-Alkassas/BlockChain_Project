"""See M2's real code run on F1 to F6. Five repeated toy cases, so scores mean nothing."""
from examples.fixtures import CASES
from examples.reference import load_dev
from poisonshield.detector import LogisticTrainer, baseline_flags
from poisonshield.shared.contracts import FEATURES


def main():
    batch, labels = load_dev()
    detector = LogisticTrainer(allow_dev=True).fit(batch, labels)
    print("Feature order:", ", ".join(FEATURES), "\n")
    for case in CASES:
        try:
            e = detector.extract_features(case.draft.recipient, case.context)
        except ValueError as problem:
            print(f"{case.case_id}  no vector, no score: {problem}")
            continue
        b0, h = baseline_flags(e)
        print(f"{case.case_id}  {e.vector()}  B0={b0!s:5} H={h!s:5} "
              f"score={detector.score(e).score:.3f}  {' '.join(e.reasons)}")
    distinct = {r.assessment.score for r in detector.score_batch(batch)}
    print(f"\n{len(batch.cases)} dev rows give only {len(distinct)} distinct scores.")
    print("Dev model for learning only. LogisticTrainer() refuses to fit or load it.")


if __name__ == "__main__":
    main()
