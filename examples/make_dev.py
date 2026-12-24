"""Generate a disposable, intentionally repetitive input for a software check only."""
from dataclasses import asdict, replace
import json
from .fixtures import CASES
from .reference import DEV, DEMO_POLICY, SCHEMA, load_dev, mock_score_rows, preview_predictions
from poisonshield.shared.contracts import CaseRow, Label


def write_rows(path, rows):
    path.write_text("".join(json.dumps(asdict(x), separators=(",", ":"))+"\n" for x in rows),
                    encoding="utf8")


def main():
    DEV.mkdir(parents=True, exist_ok=True)
    cases, labels = [], []
    for i in range(100):
        fixture = CASES[i % 5]  # no unavailable rows in this fit smoke test
        key = f"d{i:03d}"
        ctx = replace(fixture.context, revision="sample-"+key)
        cases.append(CaseRow(key, "dev-wallet", fixture.draft.recipient, ctx))
        # Scripted toy labels. Some identical observations have different labels.
        labels.append(Label(key, int(i % 5 == 2 and i < 80 or i in (1, 16, 31, 46))))
    manifest = dict(schema=SCHEMA, dataset_id="dev-only", split="dev", rows=len(cases),
                    purpose="Repeated fixtures for interface checks only. Never evaluate on these.")
    (DEV / "manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf8")
    write_rows(DEV / "cases.jsonl", cases)
    write_rows(DEV / "labels.jsonl", reversed(labels))
    batch, _ = load_dev()
    scores = tuple(mock_score_rows(batch))
    write_rows(DEV / "scores.jsonl", scores)
    write_rows(DEV / "predictions.jsonl", preview_predictions(batch, scores))
    (DEV / "policy.json").write_text(json.dumps(asdict(DEMO_POLICY), indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
