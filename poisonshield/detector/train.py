"""Train M2's model from files.

Practice: python -m poisonshield.detector.train --practice
Real:     python -m poisonshield.detector.train
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

from poisonshield.shared.contracts import FEATURES, SCHEMA, Batch, CaseRow, Event, Label, WalletContext

from .model import DEV_DATASET, LogisticTrainer

DEV_FOLDER = Path(__file__).resolve().parents[2] / "samples" / "dev"
DATA_FILES = ("cases.jsonl", "labels.jsonl")


def _require(valid, message):
    if not valid:
        raise ValueError(message)


def _rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]


def _case(row: dict) -> CaseRow:
    # An unexpected field, such as a leaked target, raises TypeError here.
    ctx = row["context"]
    context = WalletContext(**{**ctx, "verified_contacts": tuple(ctx["verified_contacts"]),
                               "events": tuple(Event(**e) for e in ctx["events"])})
    return CaseRow(**{**row, "context": context})


def read_training_files(manifest_path: Path, folder: Path, split: str):
    """Read cases and labels, and compare them with what the manifest promises."""
    manifest = json.loads(manifest_path.read_text(encoding="utf8"))
    _require(manifest["schema"] == SCHEMA, "manifest: wrong schema")
    if split == "dev":
        _require(manifest["split"] == "dev", "manifest: not the dev sample")
        promised = {"rows": manifest["rows"]}
    else:
        _require(manifest["dataset_id"] != DEV_DATASET, "dev data cannot be the real training set")
        promised = manifest["splits"][split]
        missing = [n for n in DATA_FILES if n not in promised.get("checksums", {})]
        _require(not missing, f"manifest: no checksum for {', '.join(missing)}")
    for name, expected in promised.get("checksums", {}).items():
        actual = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        _require(actual == expected, f"{name}: checksum differs from the manifest")
    cases = tuple(_case(r) for r in _rows(folder / "cases.jsonl"))
    labels = tuple(Label(**r) for r in _rows(folder / "labels.jsonl"))
    found = {"rows": len(cases), "positive": sum(x.target == 1 for x in labels),
             "negative": sum(x.target == 0 for x in labels)}
    if split != "dev":
        found["wallets"] = len({c.wallet_group for c in cases})
        _require(set(found) <= set(promised), f"manifest: needs {sorted(found)} for {split}")
    for key, value in found.items():
        _require(promised.get(key, value) == value,
                 f"{key}: manifest says {promised.get(key)}, files contain {value}")
    return Batch(SCHEMA, manifest["dataset_id"], split, cases), labels


def summarize(detector, batch, labels) -> list[str]:
    """Sanity information on training rows only. Never a performance result."""
    target = {x.case_id: x.target for x in labels}
    scores = [(r.assessment.score, target[r.case_id]) for r in detector.score_batch(batch)]
    groups = {t: [s for s, y in scores if y == t] for t in (0, 1)}
    lines = ["Weights (scaled features, + raises suspicion):"]
    lines += [f"  {name:24}{weight:+.2f}" for name, weight in
              zip(FEATURES, detector._pipeline[-1].coef_[0])]
    lines += [f"Average score, legitimate: {sum(groups[0]) / len(groups[0]):.3f}",
              f"Average score, attack:     {sum(groups[1]) / len(groups[1]):.3f}",
              f"Distinct scores: {len({s for s, _ in scores})}"]
    if min(groups[1]) > max(groups[0]):
        lines.append("WARNING: classes separate perfectly. Ask M1 to check for leakage "
                     "or an over-simple generator.")
    return lines


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--practice", action="store_true", help="use the 100 toy rows")
    parser.add_argument("--artifacts", type=Path, default=Path("artifacts"),
                        help="folder that contains data/ (default: artifacts)")
    parser.add_argument("--out", type=Path, help="new folder for the model")
    args = parser.parse_args(argv)
    data = args.artifacts / "data"
    out = args.out or args.artifacts / ("practice-model" if args.practice else "model")
    try:
        if args.practice:
            batch, labels = read_training_files(DEV_FOLDER / "manifest.json", DEV_FOLDER, "dev")
        else:
            batch, labels = read_training_files(data / "manifest.json", data / "train", "train")
        print(f"1. Read {len(batch.cases)} cases and {len(labels)} labels from {batch.dataset_id}")
        trainer = LogisticTrainer(allow_dev=args.practice)
        detector = trainer.fit(batch, labels)
        print(f"2. Trained model {detector.info.model_version}")
        trainer.save(detector, out)
        print(f"3. Saved to {out}")
        reloaded = trainer.load(out)
        print("4. Reloaded, and the reference score matches\n")
        print("\n".join(summarize(reloaded, batch, labels)))
    except FileNotFoundError as problem:
        print(f"STOPPED: file not found: {problem.filename}", file=sys.stderr)
        if not args.practice:
            print("The real run needs M1's data. Use --practice to try the toy rows.", file=sys.stderr)
        return 1
    except KeyError as problem:
        print(f"STOPPED: a required field is missing: {problem}", file=sys.stderr)
        return 1
    except (ValueError, TypeError, FileExistsError) as problem:
        print(f"STOPPED: {problem}", file=sys.stderr)
        return 1
    if args.practice:
        print("\nPRACTICE ONLY. Do not report these numbers or give this model to M3 or M4.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
