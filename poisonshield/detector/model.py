"""Steps 3 and 4. Fit, score, save and reload one logistic regression pipeline."""
import hashlib
import json
import math
from dataclasses import asdict
from pathlib import Path

import joblib
import sklearn
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from poisonshield.shared.contracts import (
    FEATURES, SCHEMA, Batch, Event, Evidence, Label, ModelInfo, RiskAssessment,
    ScoreRow, WalletContext,
)

from . import features
from .addresses import normalize_recipient

SCORE_TOLERANCE = 1e-6
DEV_DATASET = "dev-only"
# The training split fixed in section 9 of the team plan.
TRAIN_COUNTS = {"rows": 6000, "positive": 1200, "negative": 4800, "wallets": 300}

# Fixed fictional input for model/check.json. Offline only, never a payee.
_WALLET = "0x" + "1" * 40
_CONTACT = "0xabcd" + "2" * 32 + "7890"
_CANDIDATE = "0xabcd" + "3" * 32 + "7890"
_CHECK_CONTEXT = WalletContext(
    _WALLET, 31337, 10, (_CONTACT,),
    (Event("check-1", 5, _WALLET, _CONTACT, 10**16, True, True, "fixture"),
     Event("check-2", 8, _CANDIDATE, _WALLET, 1, True, False, "fixture")),
    True, "check")


def _require(valid, code):
    if not valid:
        raise ValueError(code)


def _check_batch(batch: Batch) -> None:
    _require(batch.schema == SCHEMA, "WRONG_SCHEMA")
    ids = [c.case_id for c in batch.cases]
    _require(ids and len(set(ids)) == len(ids), "DUPLICATE_OR_EMPTY_CASES")


def _targets_by_id(batch: Batch, labels: tuple[Label, ...]) -> dict[str, int]:
    """Join by ID, never by position. Any missing, extra or repeated ID stops the run."""
    targets = {x.case_id: x.target for x in labels}
    _require(len(targets) == len(labels), "DUPLICATE_LABELS")
    _require(set(targets) == {c.case_id for c in batch.cases}, "LABEL_ID_MISMATCH")
    _require(all(type(t) is int and t in (0, 1) for t in targets.values()), "BAD_TARGET")
    _require(set(targets.values()) == {0, 1}, "ONE_CLASS_ONLY")
    return targets


def _check_release(batch: Batch, targets: dict[str, int]) -> None:
    """The real training split must be M1's full release, not a sample or dev data."""
    _require(batch.dataset_id != DEV_DATASET, "DEV_DATA_AS_TRAIN")
    positive = sum(targets.values())
    found = {"rows": len(targets), "positive": positive, "negative": len(targets) - positive,
             "wallets": len({c.wallet_group for c in batch.cases})}
    for name, expected in TRAIN_COUNTS.items():
        _require(found[name] == expected,
                 f"BAD_TRAIN_COUNTS {name}: expected {expected}, found {found[name]}")


def _check_event_order(context: WalletContext) -> None:
    """Oldest first. Several events may share one block."""
    blocks = [e.block for e in context.events]
    _require(blocks == sorted(blocks), "EVENTS_OUT_OF_ORDER")


class FittedDetector:
    """Implements the Detector protocol. Owns the frozen pipeline."""

    def __init__(self, pipeline, info: ModelInfo):
        self._pipeline = pipeline
        self._positive = list(pipeline.classes_).index(1)
        self.info = info

    def normalize_recipient(self, text: str) -> str:
        return normalize_recipient(text)

    def extract_features(self, candidate: str, context: WalletContext) -> Evidence:
        return features.extract_features(candidate, context)

    def score(self, evidence: Evidence) -> RiskAssessment:
        row = [evidence.vector()]
        value = float(self._pipeline.predict_proba(row)[0][self._positive])
        _require(math.isfinite(value) and 0 <= value <= 1, "BAD_SCORE")
        return RiskAssessment(value, self.info.model_version)

    def score_batch(self, batch: Batch) -> tuple[ScoreRow, ...]:
        """One row per case. A bad case becomes an error row, never a zero score."""
        _check_batch(batch)
        _require(batch.dataset_id == self.info.dataset_id, "DATASET_MISMATCH")
        rows = []
        for case in batch.cases:
            key = (case.case_id, batch.dataset_id, batch.split, self.info.model_version)
            try:
                evidence = self.extract_features(case.candidate, case.context)
            except ValueError as problem:
                rows.append(ScoreRow(*key, None, None, None, None, str(problem)))
                continue
            # A failure here is a broken model, so it stops the whole run.
            rows.append(ScoreRow(*key, self.score(evidence), evidence,
                                 *features.baseline_flags(evidence)))
        return tuple(rows)


class LogisticTrainer:
    """Implements the Trainer protocol. Development data needs allow_dev=True."""

    def __init__(self, allow_dev: bool = False):
        self._splits = ("train", "dev") if allow_dev else ("train",)

    def fit(self, train: Batch, labels: tuple[Label, ...]) -> FittedDetector:
        _check_batch(train)
        _require(train.split in self._splits, "TRAIN_SPLIT_ONLY")
        targets = _targets_by_id(train, labels)
        if train.split == "train":
            _check_release(train, targets)
        x, y = [], []
        cases = sorted(train.cases, key=lambda c: c.case_id)  # file order is irrelevant
        for case in cases:
            try:
                _check_event_order(case.context)
                x.append(features.extract_features(case.candidate, case.context).vector())
            except ValueError as problem:
                raise ValueError(f"BAD_TRAINING_CASE {case.case_id} {problem}") from problem
            y.append(targets[case.case_id])
        pipeline = make_pipeline(StandardScaler(),
                                 LogisticRegression(max_iter=1000, random_state=42))
        pipeline.fit(x, y)
        # Same data, features and library version give the same model version.
        identity = json.dumps([train.dataset_id, train.split, FEATURES, sklearn.__version__,
                               repr(pipeline), [c.case_id for c in cases], x, y])
        version = "lr-" + hashlib.sha256(identity.encode()).hexdigest()[:12]
        return FittedDetector(pipeline, ModelInfo(
            SCHEMA, train.dataset_id, version, train.split, FEATURES, sklearn.__version__))

    def save(self, detector: FittedDetector, folder: str) -> None:
        """Write a new bundle. An existing one is frozen and never overwritten."""
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        if any(path.iterdir()):
            raise FileExistsError(f"{folder} is not empty. Use a new folder per run.")
        evidence = detector.extract_features(_CANDIDATE, _CHECK_CONTEXT)
        joblib.dump(detector._pipeline, path / "pipeline.joblib")
        check = {"model_version": detector.info.model_version,
                 "pipeline_sha256": _sha256(path / "pipeline.joblib"),
                 "candidate": _CANDIDATE, "context": asdict(_CHECK_CONTEXT),
                 "vector": evidence.vector(),
                 "expected_score": detector.score(evidence).score}
        _write_json(path / "features.json", asdict(detector.info))
        _write_json(path / "check.json", check)

    def load(self, folder: str) -> FittedDetector:
        """Check metadata, restore, then prove the reference score still holds.

        joblib files can run code when opened. Load only your team's own bundle;
        the hash catches damage and mix-ups, not a deliberate attacker.
        """
        path = Path(folder)
        saved = json.loads((path / "features.json").read_text(encoding="utf8"))
        check = json.loads((path / "check.json").read_text(encoding="utf8"))
        info = ModelInfo(**{**saved, "feature_names": tuple(saved["feature_names"])})
        _require(info.schema == SCHEMA, "WRONG_SCHEMA")
        _require(info.feature_names == FEATURES, "FEATURE_ORDER_MISMATCH")
        _require(info.sklearn_version == sklearn.__version__, "SKLEARN_MISMATCH")
        _require(info.fit_split in self._splits, "DEV_MODEL_REJECTED")
        _require(check["model_version"] == info.model_version, "MIXED_BUNDLE")
        _require(check["pipeline_sha256"] == _sha256(path / "pipeline.joblib"), "MIXED_BUNDLE")
        detector = FittedDetector(joblib.load(path / "pipeline.joblib"), info)
        evidence = detector.extract_features(check["candidate"], _context(check["context"]))
        _require(list(evidence.vector()) == check["vector"], "CHECK_VECTOR_MISMATCH")
        difference = abs(detector.score(evidence).score - check["expected_score"])
        _require(difference <= SCORE_TOLERANCE, "CHECK_SCORE_MISMATCH")
        return detector


def _context(record: dict) -> WalletContext:
    return WalletContext(**{**record,
                            "verified_contacts": tuple(record["verified_contacts"]),
                            "events": tuple(Event(**e) for e in record["events"])})


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf8")
