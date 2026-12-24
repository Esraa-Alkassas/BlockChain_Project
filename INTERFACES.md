# PoisonShield | Component interfaces v2

The Python definitions in `poisonshield/shared/contracts.py` in the companion kit govern how the modules connect. Use direct Python calls in one repository. No HTTP API, external service or shared global model is assumed.

## Find your dependencies

| Responsible member | Provides | Called by |
|---|---|---|
| M1 | Dataset, ContextProvider, LocalExecutor | M2 training, M3 offline evaluation, M4 runtime and private execution service |
| M2 | Trainer, Detector | M2 training, M3 offline evaluation, M4 runtime |
| M3 | Policy, Evaluation | M3 offline runner, M4 runtime and dashboard |
| M4 | Wallet | Streamlit UI and integration tests |

**Common conventions.** Use UTF-8, JSON objects in JSONL, one object per line, unique opaque string IDs, JSON arrays for tuples, native booleans, base-10 integers and UTC timestamps with a Z suffix. For the local Python draft, data is empty bytes. If logged as JSON use "0x" for the empty value and serialize monetary integers as decimal strings at any JavaScript boundary. Never export a signed payload. Omit secrets entirely.

Use canonical lower-case 0x plus 40 hexadecimal digits for internal address comparison. Validate the original mixed-case checksum before converting. Show the entire checksummed address in the UI. The example library deliberately handles only lower-case fixtures.

**Versions.** Use schema ps-v2 and a single immutable dataset_id for all main partitions. Split is one of dev, train, validation, test, stress. Profile is sparse or established. At load time compare schema, dataset_id, model_version, feature order and the declared dependency versions. Reject a dev model or mock policy in the wallet. A policy version changes whenever thresholds, profile boundary or mandatory logic changes. M4 never loads an untrusted model file.

## Calls by provider

### ContextProvider

M1 supplies read-only operations to M4.

```python
prepare(request: TransferRequest) -> Draft
next_block() -> int
get_context(wallet: str, before_block: int) -> WalletContext
balance_wei(wallet: str) -> int
```

### LocalExecutor

M1 private adapter. Inject only into the authorized M4 execution service.

```python
submit_local(draft: Draft, execution_id: str) -> ExecutionResult
lookup(execution_id: str) -> ExecutionResult
```

### Dataset

M1 controls file access. Test inputs and labels stay private until release.

```python
load_cases(dataset_id: str, split: Split) -> Batch
load_labels(dataset_id: str, split: Split) -> tuple[Label, ...]
```

### Detector

M2 exposes one fitted detector for offline and runtime scoring.

```python
normalize_recipient(text: str) -> str
extract_features(candidate: str, context: WalletContext) -> Evidence
score(evidence: Evidence) -> RiskAssessment
score_batch(batch: Batch) -> tuple[ScoreRow, ...]
```

### Trainer

M2 fits train only. Dev demonstration is a separate test command.

```python
fit(train: Batch, labels: tuple[Label, ...]) -> Detector
save(detector: Detector, folder: str) -> None
load(folder: str) -> Detector
```

### Policy

M3 implements policy selection and decisions. No threshold fitting in the UI.

```python
choose_cutoff(context: WalletContext, policy: PolicyConfig) -> ThresholdSelection
decide(assessment: RiskAssessment, selection: ThresholdSelection, evidence: Evidence) -> Decision
```

### Evaluation

M3 joins by case ID. M1 releases test labels to this offline runner only.

```python
calibrate(validation: Batch, scores: tuple[ScoreRow, ...], labels: tuple[Label, ...]) -> PolicyConfig
lock_predictions(test: Batch, scores: tuple[ScoreRow, ...], policy: PolicyConfig) -> tuple[PredictionRow, ...]
evaluate(test: Batch, predictions: tuple[PredictionRow, ...], labels: tuple[Label, ...], policy: PolicyConfig) -> Report
render_results(report: Report) -> None
```

### Wallet

M4 public service. Never accept a client-authored approval or refreshed context.

```python
review(request: TransferRequest) -> ReviewState
verify(review_id: str, independently_obtained_address: str) -> bool
approve(review_id: str) -> str
cancel(review_id: str) -> None
execute_once(approval_id: str) -> ExecutionResult
reconcile(execution_id: str) -> ExecutionResult
```

## Failure and state contract

| Condition | Owner's behavior | Consumer reaction |
|---|---|---|
| Bad recipient, chain, amount or unsupported draft | M2 validator or M1 prepare raises ValueError. M4 rejects invalid input. | INVALID. Return explanation and allow editing. No approval. |
| Missing provider, stale or inconsistent snapshot, incompatible policy or missing model | M1 sets available false or raises a provider exception. M2 and M3 reject incompatible or non-finite inputs. | M4 returns UNAVAILABLE. Do not substitute zero for an unknown score. |
| Valid empty history | M1 sets available true with empty arrays. | M2 records the lack of a distinct reference. M4 still presents review and requires approval. |
| Eligible review | M3 returns REVIEW or VERIFY. | M4 shows evidence. VERIFY requires a recorded independent full-address match and separate approval. |
| Failed verification, cancellation, stale draft or stale approval | M4 invalidates the review and its unused approvals. | Block execution. Re-review if the user starts again. |
| Broadcast outcome uncertain | M1 records PENDING or UNKNOWN, retains execution identity and any known transaction hash. | M4 calls lookup through reconcile and prevents a fresh send while unresolved. |
| Confirmed success or failed receipt | M1 reports CONFIRMED or FAILED. | Successful payments enter context only after a successful receipt and matching local approval. |
| Per-case scoring unavailable | M2 emits an error ScoreRow with null assessment, evidence and flags. | M3 retains the error in PredictionRow. Report coverage and counts separately. Any systemic artifact incompatibility stops the run. |

**Atomic execution rule.** M4 looks up approval_id inside the owning wallet session, revalidates all fields and the decision, then atomically changes a single unexpired approval to consumed and stores its unique execution_id. M1 deduplicates that ID and persists the expected transaction identity before broadcasting. An in-flight or ambiguous submission is reconciled by its original ID. The test double exercises call counts only.

## Field dictionary

A field with the value None is unknown or inapplicable. A numerical zero remains a valid measurement. For a successful score, evidence and both rule flags are required. For a failed score, they are null and error carries a code. An incoming-only recipient can also be a verified contact.

### TransferRequest

M4 input. Native test ETH only. Require a positive integer amount.

```python
chain_id: int
sender: str
recipient: str
value_wei: int
```

### Draft

M1 prepares all unsigned fields. M4 binds approval to every field.

```python
chain_id: int
sender: str
recipient: str
value_wei: int
nonce: int
gas_limit: int
max_fee_per_gas: int
priority_fee_per_gas: int
data: bytes = b''
```

### Event

A past native transfer. Successful receipt and local approval are separate.

```python
tx_id: str
block: int
sender: str
recipient: str
value_wei: int
successful: bool
locally_approved: bool
source: Literal['fixture', 'anvil']
```

### WalletContext

Only events with block < before_block. No evaluation metadata.

```python
wallet: str
chain_id: int
before_block: int
verified_contacts: tuple[str, ...]
events: tuple[Event, ...]
available: bool
revision: str
```

### CaseRow

Offline only. Pass just candidate and context to feature extraction.

```python
case_id: str
wallet_group: str
candidate: str
context: WalletContext
```

### Label

Offline only. Target 1 represents a simulated misdirection.

```python
case_id: str
target: Literal[0, 1]
```

### Batch

Split identity accompanies cases, never enters the numeric features.

```python
schema: str
dataset_id: str
split: Split
cases: tuple[CaseRow, ...]
```

### Evidence

Only the eight fields in FEATURES feed the model. References explain rules.

```python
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
```

### ModelInfo

Metadata saved beside the fitted pipeline. Runtime accepts train only.

```python
schema: str
dataset_id: str
model_version: str
fit_split: Literal['dev', 'train']
feature_names: tuple[str, ...]
sklearn_version: str
```

### RiskAssessment

Finite score in [0,1]. Display as an experimental score.

```python
score: float
model_version: str
```

### ScoreRow

Unlabeled M2 output for M3. Failed rows retain IDs and a failure code.

```python
case_id: str
dataset_id: str
split: Split
model_version: str
assessment: RiskAssessment | None
evidence: Evidence | None
b0: bool | None
h: bool | None
error: str | None = None
```

### ProfileRule

Null threshold selects global fallback. Counts refer to validation support.

```python
threshold: float | None
positive: int
negative: int
fallback_reason: str | None = None
```

### PolicyConfig

Validation choices. Guard logic and profile boundary belong to this version.

```python
schema: str
dataset_id: str
model_version: str
policy_version: str
global_threshold: float
sparse: ProfileRule
established: ProfileRule
boundary: int = 5
```

### ThresholdSelection

M3 resolves a usable threshold, with a reason when falling back.

```python
profile: Profile
threshold: float
policy_version: str
fallback_reason: str | None = None
```

### Decision

REVIEW and VERIFY still require explicit approval. Errors carry no score.

```python
status: Status
reasons: tuple[str, ...]
assessment: RiskAssessment | None = None
selection: ThresholdSelection | None = None
mandatory_verification: bool = False
```

### ReviewState

Read-only UI response. The service retains the authoritative copy.

```python
review_id: str
draft: Draft | None
context_revision: str | None
decision: Decision
evidence: Evidence | None
```

### Approval

Server-only record. The UI receives only its opaque ID.

```python
approval_id: str
review: ReviewState
verification_ref: str | None
expires_at_utc: str
consumed: bool
```

### ExecutionResult

Never infer a successful receipt from a transaction hash alone.

```python
execution_id: str
outcome: Literal['BLOCKED', 'PENDING', 'UNKNOWN', 'CONFIRMED', 'FAILED']
tx_hash: str | None = None
block: int | None = None
reason: str | None = None
```

### PredictionRow

One pre-label case. Preserve raw flags and the shared guard for all methods.

```python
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
```

### Report

M3 exports these paths. M4 loads only outputs matching the run.

```python
run_id: str
dataset_id: str
model_version: str
policy_version: str
metrics_csv: str
paired_csv: str
```

## Artifact layout and checks

The kit includes sample records under `samples/dev/`. Read the shipped filenames directly for dev. In the final study, the manifest and separate split files described below replace the dev folder. An optional value is written as JSON null. Empty lists and zero are distinct from null.

| Artifact | Format and owner | Consumption |
|---|---|---|
| data/manifest.json | M1 JSON with schema, dataset_id, generator_version, seed, allocation_id and splits. Each split specifies wallets, rows, positive, negative and file checksums. | Publish the allocation ID at G1. Track each delivery by manifest revision. M1 retains unreleased files and map. |
| data/{split}/cases.jsonl | M1 CaseRow records. Batch wraps a tuple of cases with manifest identity and split in memory. | M2 training and M3 scoring. Case IDs are unique, do not encode labels and stay out of features. |
| data/{split}/labels.jsonl | M1 Label records. | Join on case_id with an exact one-to-one key check. M2 receives training labels only. M3 gets validation, then locked-test labels via the runner. |
| model/features.json, model/pipeline.joblib, model/check.json | M2 ModelInfo, locally fitted pipeline and a fixed fictional input with expected_score. | M3 and M4 compare a reloaded score within absolute tolerance 0.000001. No case labels in model/check.json. |
| scores/{split}.jsonl | M2 score_batch produces ScoreRow. M3 writes one file per split. | M3 rejects any missing, extra or duplicate ID, incompatible version or score outside the closed interval [0, 1]. |
| policy/policy.json | M3 PolicyConfig. A null profile cutoff requires a reason and selects the global cutoff. | M4 resolves only the current profile and validates membership of the model and policy in the same release. |
| results/{split}_predictions.jsonl | M3 PredictionRow records, one per case before releasing labels. | Compare the saved file checksum, record freeze time and refuse to change the rows when joining labels. |
| results/report.json | M3 Report metadata and paths to metrics.csv and paired_decisions.csv. | M4 passes this to render_results. Show missing or incompatible results visibly. |

**Paired CSV.** Use one row per case. Include run_id, PredictionRow fields, target, and b0_guarded, h_guarded, b1_guarded, b2_guarded. Each guarded flag is the corresponding raw flag OR guard. Error rows have null flags. Never mark an unavailable case as a true negative.

**Metrics CSV.** Use one row per run_id, method, split, profile and mode. Mode is raw or guarded. Include n_total, n_scored, n_unavailable, tp, fp, tn, fn, precision, recall, f1, false_warnings_per_1000, p50_ms and p95_ms. Count class-specific unavailable cases separately. For an undefined denominator write an empty field and label it unavailable in the dashboard. Verify that tp + fp + tn + fn equals n_scored. Report bootstrap intervals for differences in a separate comparison table.

## Runtime pseudocode

```python
# M4 orchestrates the happy path. Handle errors and verify versions first.
canonical = detector.normalize_recipient(request.recipient)
draft = chain.prepare(replace(request, recipient=canonical))
context = chain.get_context(draft.sender, chain.next_block())
evidence = detector.extract_features(draft.recipient, context)
risk = detector.score(evidence)
selected = policy.choose_cutoff(context, policy_config)
decision = policy.decide(risk, selected, evidence)
# Store the review and present it to the user. No submission from this path.
```

## Offline pseudocode

```python
train = data.load_cases(dataset_id, "train")
model = trainer.fit(train, data.load_labels(dataset_id, "train"))
trainer.save(model, model_folder)
model = trainer.load(model_folder)
validation = data.load_cases(dataset_id, "validation")
scores = model.score_batch(validation)
policy_config = evaluator.calibrate(
    validation, scores, data.load_labels(dataset_id, "validation"))
# After G3, with versions frozen
test = data.load_cases(dataset_id, "test")
predictions = evaluator.lock_predictions(test, model.score_batch(test), policy_config)
# Only now does M1 release labels to the runner
report = evaluator.evaluate(
    test, predictions, data.load_labels(dataset_id, "test"), policy_config)
```

The pseudocode describes the real modules to implement. The included examples are isolated offline checks. The mock policy has arbitrary thresholds and zero empirical support. It exists to test wiring only.
