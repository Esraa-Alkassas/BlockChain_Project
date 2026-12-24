"""PoisonShield v2. Dataclasses carry data. Protocols describe dependencies.
No concrete signer, keys, model files or application state belong here.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
from typing import Literal, Protocol

SCHEMA = "ps-v2"
FEATURES = ("prefix", "suffix", "any_match_3_4", "verified_match_4_4",
            "exact_verified", "approved_outgoing_count", "inbound_only", "has_reference")
Split = Literal["dev", "train", "validation", "test", "stress"]
Profile = Literal["sparse", "established"]


class Status(str, Enum):
    REVIEW = "REVIEW"
    VERIFY = "VERIFY"
    INVALID = "INVALID"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class TransferRequest:
    """M4 input. Native test ETH only. Require a positive integer amount."""
    chain_id: int
    sender: str
    recipient: str
    value_wei: int


@dataclass(frozen=True)
class Draft:
    """M1 prepares all unsigned fields. M4 binds approval to every field."""
    chain_id: int
    sender: str
    recipient: str
    value_wei: int
    nonce: int
    gas_limit: int
    max_fee_per_gas: int
    priority_fee_per_gas: int
    data: bytes = b""


@dataclass(frozen=True)
class Event:
    """A past native transfer. Successful receipt and local approval are separate."""
    tx_id: str
    block: int
    sender: str
    recipient: str
    value_wei: int
    successful: bool
    locally_approved: bool
    source: Literal["fixture", "anvil"]


@dataclass(frozen=True)
class WalletContext:
    """Only events with block < before_block. No evaluation metadata."""
    wallet: str
    chain_id: int
    before_block: int
    verified_contacts: tuple[str, ...]
    events: tuple[Event, ...]
    available: bool
    revision: str


@dataclass(frozen=True)
class CaseRow:
    """Offline only. Pass just candidate and context to feature extraction."""
    case_id: str
    wallet_group: str
    candidate: str
    context: WalletContext


@dataclass(frozen=True)
class Label:
    """Offline only. Target 1 represents a simulated misdirection."""
    case_id: str
    target: Literal[0, 1]


@dataclass(frozen=True)
class Batch:
    """Split identity accompanies cases, never enters the numeric features."""
    schema: str
    dataset_id: str
    split: Split
    cases: tuple[CaseRow, ...]


@dataclass(frozen=True)
class Evidence:
    """Only the eight fields in FEATURES feed the model. References explain rules."""
    prefix: int
    suffix: int
    any_match_3_4: bool
    verified_match_4_4: bool
    exact_verified: bool
    approved_outgoing_count: int
    inbound_only: bool
    has_reference: bool
    matched_reference: str | None
    guard_reference: str | None
    reasons: tuple[str, ...]

    def vector(self) -> tuple[int, ...]:
        return tuple(int(getattr(self, field)) for field in FEATURES)


@dataclass(frozen=True)
class ModelInfo:
    """Metadata saved beside the fitted pipeline. Runtime accepts train only."""
    schema: str
    dataset_id: str
    model_version: str
    fit_split: Literal["dev", "train"]
    feature_names: tuple[str, ...]
    sklearn_version: str


@dataclass(frozen=True)
class RiskAssessment:
    """Finite score in [0,1]. Display as an experimental score."""
    score: float
    model_version: str


@dataclass(frozen=True)
class ScoreRow:
    """Unlabeled M2 output for M3. Failed rows retain IDs and a failure code."""
    case_id: str
    dataset_id: str
    split: Split
    model_version: str
    assessment: RiskAssessment | None
    evidence: Evidence | None
    b0: bool | None
    h: bool | None
    error: str | None = None


@dataclass(frozen=True)
class ProfileRule:
    """Null threshold selects global fallback. Counts refer to validation support."""
    threshold: float | None
    positive: int
    negative: int
    fallback_reason: str | None = None


@dataclass(frozen=True)
class PolicyConfig:
    """Validation choices. Guard logic and profile boundary belong to this version."""
    schema: str
    dataset_id: str
    model_version: str
    policy_version: str
    global_threshold: float
    sparse: ProfileRule
    established: ProfileRule
    boundary: int = 5


@dataclass(frozen=True)
class ThresholdSelection:
    """M3 resolves a usable threshold, with a reason when falling back."""
    profile: Profile
    threshold: float
    policy_version: str
    fallback_reason: str | None = None


@dataclass(frozen=True)
class Decision:
    """REVIEW and VERIFY still require explicit approval. Errors carry no score."""
    status: Status
    reasons: tuple[str, ...]
    assessment: RiskAssessment | None = None
    selection: ThresholdSelection | None = None
    mandatory_verification: bool = False


@dataclass(frozen=True)
class ReviewState:
    """Read-only UI response. The service retains the authoritative copy."""
    review_id: str
    draft: Draft | None
    context_revision: str | None
    decision: Decision
    evidence: Evidence | None


@dataclass(frozen=True)
class Approval:
    """Server-only record. The UI receives only its opaque ID."""
    approval_id: str
    review: ReviewState
    verification_ref: str | None
    expires_at_utc: str
    consumed: bool


@dataclass(frozen=True)
class ExecutionResult:
    """Never infer a successful receipt from a transaction hash alone."""
    execution_id: str
    outcome: Literal["BLOCKED", "PENDING", "UNKNOWN", "CONFIRMED", "FAILED"]
    tx_hash: str | None = None
    block: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class PredictionRow:
    """One pre-label case. Preserve raw flags and the shared guard for all methods."""
    case_id: str
    wallet_group: str
    dataset_id: str
    split: Split
    model_version: str
    policy_version: str
    profile: Profile | None
    score: float | None
    global_threshold: float
    selected_threshold: float | None
    b0: bool | None
    h: bool | None
    b1: bool | None
    b2: bool | None
    guard: bool | None
    error: str | None = None


@dataclass(frozen=True)
class Report:
    """M3 exports these paths. M4 loads only outputs matching the run."""
    run_id: str
    dataset_id: str
    model_version: str
    policy_version: str
    metrics_csv: str
    paired_csv: str


class ContextProvider(Protocol):
    """M1 supplies read-only operations to M4."""
    def prepare(self, request: TransferRequest) -> Draft: ...
    def next_block(self) -> int: ...
    def get_context(self, wallet: str, before_block: int) -> WalletContext: ...
    def balance_wei(self, wallet: str) -> int: ...


class LocalExecutor(Protocol):
    """M1 private adapter. Inject only into the authorized M4 execution service."""
    def submit_local(self, draft: Draft, execution_id: str) -> ExecutionResult: ...
    def lookup(self, execution_id: str) -> ExecutionResult: ...


class Dataset(Protocol):
    """M1 controls file access. Test inputs and labels stay private until release."""
    def load_cases(self, dataset_id: str, split: Split) -> Batch: ...
    def load_labels(self, dataset_id: str, split: Split) -> tuple[Label, ...]: ...


class Detector(Protocol):
    """M2 exposes one fitted detector for offline and runtime scoring."""
    info: ModelInfo
    def normalize_recipient(self, text: str) -> str: ...
    def extract_features(self, candidate: str, context: WalletContext) -> Evidence: ...
    def score(self, evidence: Evidence) -> RiskAssessment: ...
    def score_batch(self, batch: Batch) -> tuple[ScoreRow, ...]: ...


class Trainer(Protocol):
    """M2 fits train only. Dev demonstration is a separate test command."""
    def fit(self, train: Batch, labels: tuple[Label, ...]) -> Detector: ...
    def save(self, detector: Detector, folder: str) -> None: ...
    def load(self, folder: str) -> Detector: ...


class Policy(Protocol):
    """M3 implements policy selection and decisions. No threshold fitting in the UI."""
    def choose_cutoff(self, context: WalletContext, policy: PolicyConfig) -> ThresholdSelection: ...
    def decide(self, assessment: RiskAssessment, selection: ThresholdSelection,
               evidence: Evidence) -> Decision: ...


class Evaluation(Protocol):
    """M3 joins by case ID. M1 releases test labels to this offline runner only."""
    def calibrate(self, validation: Batch, scores: tuple[ScoreRow, ...],
                  labels: tuple[Label, ...]) -> PolicyConfig: ...
    def lock_predictions(self, test: Batch, scores: tuple[ScoreRow, ...],
                         policy: PolicyConfig) -> tuple[PredictionRow, ...]: ...
    def evaluate(self, test: Batch, predictions: tuple[PredictionRow, ...],
                 labels: tuple[Label, ...], policy: PolicyConfig) -> Report: ...
    def render_results(self, report: Report) -> None: ...


class Wallet(Protocol):
    """M4 public service. Never accept a client-authored approval or refreshed context."""
    def review(self, request: TransferRequest) -> ReviewState: ...
    def verify(self, review_id: str, independently_obtained_address: str) -> bool: ...
    def approve(self, review_id: str) -> str: ...
    def cancel(self, review_id: str) -> None: ...
    def execute_once(self, approval_id: str) -> ExecutionResult: ...
    def reconcile(self, execution_id: str) -> ExecutionResult: ...
