# PoisonShield | Implementation and integration plan

## 01 · What each member delivers

Build a local Ethereum wallet that checks a recipient before signing. Demonstrate one cancelled warning and one approved test transfer. Then measure whether wallet-specific thresholds reduce false warnings at comparable detection rates.

### Who gives what to whom

| Owner | Receives | Delivers and to whom |
|---|---|---|
| **M1** · Data and blockchain | Shared schema, scenario rules and M4's transfer request | Labeled training cases to M2. Validation cases and labels to M3. Wallet history, prepared draft and transaction outcome to M4. |
| **M2** · Detector | M1's cases and training labels. At runtime, M4 supplies the candidate and history. | Fitted model and scoring code to M3 and M4. Evidence, rule flags and one score per valid case. |
| **M3** · Policy and evaluation | M1's validation labels and histories, plus M2's scores for those same cases | Thresholds, warning decision and reasons to M4. Comparison tables and results view for the team. |
| **M4** · Wallet and integration | User input, M1's blockchain adapter, M2's detector and M3's policy | Review and verification screens for the user. One authorized execution request to M1. Receipt and integration evidence for the team. |

### Two workflows share one detector

**Offline training.** M1 releases training records. M2 trains a logistic regression model on CPU. M3 uses that frozen model on separate validation cases to choose cutoffs. M4 loads the compatible model and policy together.

**Wallet review.** M4 calls M1 for history, M2 for evidence and risk, then M3 for the decision. Only M4's execution service can request an approved transfer from M1. The training and evaluation programs never receive an executor.

### First team meeting

1. Assign the four owners. Create one repository from the v2 kit. Run `python -B -m unittest discover -v` from the kit root with Python 3.12.
2. Use `python -B -m examples.walkthrough` to trace F3 and F4 in section 8. Confirm which field changed, who calculated the risk and who can authorize a send.
3. Open four tasks using sections 4-7. Agree on the first dataset handoff before assigning a time to model fitting.

> **Scope** · See `INTERFACES.md` in the kit for the exact field types, method signatures and file formats. The final dataset, experiment, Streamlit wallet and Anvil execution are team deliverables. Use only disposable local accounts and test ETH.

## 02 · When work can start

The five-day estimate assumes four people working in parallel. The schedule depends on accepted inputs. Move dependent work when a handoff slips.

### Five-day schedule

| Window | M1 · Data | M2 · Detector | M3 · Policy | M4 · Wallet |
|---|---|---|---|---|
| **D1 AM** | Agree cases and labels | Lock eight features | Lock metrics and profiles | Commit contracts and tests |
| **D1 PM** | Allocate wallet groups, build generator | Test extractor, B0, H and CPU fit on dev | Exercise joins and cutoffs on mock scores | Build review and cancellation with fakes |
| **D2 AM** | Release checked training files and split manifest | Accept or reject the training bundle | Test fallback and score boundaries | Test approval, edits and duplicate clicks |
| **D2 PM** | Deliver validation files and local reader | Fit only after G1. Save and reload model. | Prepare runner and test version checks | Connect reader and local executor with M1 |
| **D3 AM** | Complete cross-split audit and local setup | Freeze model and score a reference case | Run M2 on validation and select cutoffs after G2 | Connect real evidence and policy |
| **D3 PM** | Verify local history refresh | Confirm online and offline score parity | Freeze policy and reporting code | Run one approved transfer and one cancel |
| **D4** | Release blind cases, then labels to runner | Review errors after predictions lock | Run final comparison once | Run failure tests and load results |
| **D5** | Reset local demo | Explain detector limits | Defend results and uncertainty | Rehearse clean install and record demo |

### Required handoffs

| Checkpoint | Acceptance condition | Work unlocked |
|---|---|---|
| **G0 · All** | Contracts agreed. Starter tests and six cases pass. | Parallel module development. |
| **G1 · M1 to M2** | Wallet allocation fixed. Training cases and labels pass section 3 checks. | Final training can begin. |
| **G2 · M1 + M2 to M3** | Validation cases and labels align. Frozen model reloads and reproduces a reference score. | Real cutoff selection can begin. |
| **G3 · All** | Policy matches model. All splits audited. Guard, cancellation and local receipt tests pass. | Freeze the release and evaluate it. |
| **G4 · All** | Saved predictions precede label access. Metrics reconcile. Clean rerun succeeds. | Report, demonstration and submission. |

> **If G1 slips** · M2 continues on dev data, M3 uses mock scores and M4 tests review with a fake executor. Move fitting and calibration together. Keep the final test set sealed.

## 03 · Files exchanged offline

M1 owns the raw histories and scenario labels. M2 alone turns each history into numeric model features. M3 calls M2’s frozen code for validation and testing. Everyone joins records by ID, never by file position.

### File contract

All paths below are relative to the project artifact directory. Use one immutable folder per dataset or run. The split names are train, validation, test and stress. The kit's dev folder is disposable.

| From and to | File or folder | Required contents and checks |
|---|---|---|
| **M1 to M2, M3** | `data/manifest.json` | Schema ps-v2, dataset ID, generator version, seed, wallet allocation ID, split counts and file checksums. M1 retains the private assignment map. |
| **M1 to M2** | `data/train/cases.jsonl` and `labels.jsonl` | One CaseRow and one Label per case ID. M2 accepts 6,000 unique IDs after exact set comparison. |
| **M1 to M3** | `data/validation/` | Same two filenames. M3 receives 2,000 separate examples and uses their labels only to calibrate. |
| **M2 to M3, M4** | `model/pipeline.joblib` and `model/features.json` | Fitted preprocessing and classifier, ModelInfo and exact feature order. Include a reference input and expected score in `model/check.json`. |
| **M3 using M2** | `scores/{split}.jsonl` | One unlabeled ScoreRow per case. Preserve failed rows. B1 and B2 read the same saved score. |
| **M3 to M4** | `policy/policy.json` | PolicyConfig includes model, dataset and policy versions, global and group cutoffs, support counts and fallback reasons. |
| **M1 to runner** | `data/test/` and `data/stress/` | After G3, score cases and save predictions. Then release the corresponding labels only to the evaluation runner. Keep the stress results separate. |
| **M3 to M4** | `results/report.json`, `metrics.csv` and `paired_decisions.csv` | Matching run ID and frozen versions. M4 imports M3's results screen. No hardcoded charts. |

### Acceptance and recovery

- **Before fitting** · Check required types, both classes, exact counts, unique IDs, chronological events and disjoint wallet assignments. Reject missing or extra labels. Reject overlap with known partitions.
- **Before freezing** · M1 checks all partitions for repeated wallets, candidate-reference pairs or duplicated snapshots across splits. Changed training data invalidates the model and policy. Changed validation data invalidates the policy.
- **For every delivery** · The producer publishes a version and command. The consumer runs the acceptance test and records the result in the pull request. Keep blind files outside the shared repository.

## 04 · M1 | Data and blockchain

M1 provides two independent services. The offline data generator supplies the research inputs. The local Ethereum adapter supplies the wallet. Prioritize the training handoff before dashboard or chain enhancements.

### A. Produce the dataset

| Interface | Inputs from the caller | Output to the consumer |
|---|---|---|
| `load_cases` | M2 or M3 requests dataset ID and allowed split. | Batch with schema, dataset ID, split and CaseRow records. |
| `load_labels` | Same ID and split, subject to the release schedule. | Separate Label records with case_id and target 0 for a legitimate payment or 1 for a simulated misdirection. |

**CaseRow** carries case_id, wallet_group, candidate and context. Only candidate and context reach feature extraction. Keep intended payee, scenario family, group ID, labels and future events outside the model. Define payment intent before generating observations. Include legitimate lookalikes and incoming-only legitimate cases so a rule cannot simply reproduce the label.

### B. Supply the wallet adapter

| M4 calls M1 | Inputs | Returned value and rule |
|---|---|---|
| `prepare` | TransferRequest with chain, sender, recipient and value in wei | Unsigned Draft with nonce, gas limit, fee caps and empty data. Never sign here. |
| `next_block` | No arguments | Latest local block number plus one. This is the exclusive history boundary. |
| `get_context` | Wallet and before_block | WalletContext with wallet, chain, cutoff, verified contacts, events, availability and revision. |
| `balance_wei` | Wallet address | Integer balance for the demo comparison. |
| `submit_local` | Exact approved Draft and unique execution_id from M4's private service | ExecutionResult. Record the execution identity before broadcast. Permit only configured local test payees. |
| `lookup` | Existing execution_id | Reconcile the original result without starting a second payment. |

### What counts as history

Each Event records transaction ID, block, sender, recipient, integer wei, receipt success, local approval and source. Count an outgoing payee only for a successful, locally approved, positive transfer to another address. Incoming entries cannot grant approval or contact status.

> **Acceptance** · Events at or after the cutoff are excluded. Empty history is available with zero events. Provider failure is unavailable. On success, reconcile the local approval and receipt exactly once. Keep fictional samples outside the executor.

## 05 · M2 | Features and model

M2 can develop the complete training pipeline with the 100 disposable rows. Fit the project model only when M1's training release passes G1. Training never needs the wallet or a running blockchain.

### Interfaces provided by M2

| Function | Input | Output and caller |
|---|---|---|
| `normalize_recipient` | M4 supplies the original string. | Validate format and any mixed-case checksum before canonical comparison. Return the address or raise ValueError. |
| `extract_features` | Candidate and WalletContext from M4 or an offline case | Evidence with eight numeric inputs, matched references and factual reasons. |
| `fit` | M1's train Batch and labels joined by case_id | Fitted Detector. Fit preprocessing and logistic regression on training rows only. |
| `save` and `load` | Detector and model folder, or folder alone | Save the bundle and restore the same model for M3 and M4. Check metadata and reference score. |
| `score` | Evidence and the loaded detector | RiskAssessment with finite score from 0 to 1 and model_version. |
| `score_batch` | M3 supplies a validation or frozen test Batch without labels. | One ScoreRow per case with split, IDs, model version, assessment, evidence, B0 and H flags or an error. |

### Fixed numeric feature order

| Positions | Field names | Meaning |
|---|---|---|
| 1, 2 | `prefix`, `suffix` | Matching hex digits at each end of one distinct reference, excluding 0x. |
| 3, 4 | `any_match_3_4`, `verified_match_4_4` | At least one reference matches 3 and 4 digits, or one verified reference matches 4 and 4. Evaluate each pair separately. |
| 5, 6 | `exact_verified`, `approved_outgoing_count` | Exact verified contact flag and count of approved successful prior payments to this candidate. |
| 7, 8 | `inbound_only`, `has_reference` | Successful incoming activity with no approved outgoing payment, and availability of any distinct reference. |

Compare against verified contacts and approved prior payees. Exclude exact matches from similarity. Rank by largest prefix plus suffix, then largest shorter end, then ascending canonical address. With no distinct reference, emit zero lengths and a null reference.

> **Acceptance** · Keep matched_reference, guard_reference and reason codes out of the vector. Test opposing ends on two different contacts. M3 and M4 must reproduce the same saved reference score within 0.000001 using one loaded model.

## 06 · M3 | Policy and evaluation

M3 owns the warning thresholds, the fair comparison and the results screen. Start with mock scores. Use the frozen detector and M1's separate validation cases for the real thresholds.

### Interfaces provided by M3

| Function | Input | Output and caller |
|---|---|---|
| `calibrate` | Validation Batch, M2 ScoreRows and validation labels | PolicyConfig saved for M4. Reject a wrong split, incompatible versions or unmatched IDs. |
| `choose_cutoff` | M4 supplies WalletContext and PolicyConfig. | ThresholdSelection with profile, resolved cutoff, policy version and optional fallback reason. |
| `decide` | M4 supplies RiskAssessment, ThresholdSelection and Evidence. | Decision with status, reasons, score, threshold and mandatory_verification flag. |
| `lock_predictions` | Test Batch, ScoreRows and policy, before label access | Save one PredictionRow per case with all four raw flags and the safeguard. |
| `evaluate` | Test Batch, locked predictions, released labels and policy | Report with run and version IDs, plus paths to metrics and paired results. |
| `render_results` | Report selected by M4 | Read-only dashboard displaying actual counts, comparisons, errors and timing. |

### Four methods on identical cases

| ID | Warning rule before the common safeguard |
|---|---|
| **B0** | At least one distinct reference matches the first three and last four digits. |
| **H** | B0 plus an unfamiliar candidate, meaning no exact verification and no approved outgoing payment. |
| **B1** | M2 score at or above the single global threshold. |
| **B2** | The same score at or above the threshold for the wallet profile. |

**Profile.** Count distinct approved prior payees using M1's event rule. Zero to four is sparse. Five or more is established. Repeated payments to one address count once. Do not count incoming transactions or contacts alone.

**Common safeguard.** When an unfamiliar candidate matches the first four and last four digits of a distinct verified contact, require verification even below the cutoff. Apply the safeguard equally to all four methods in the guarded comparison. Keep raw results separately.

> **Acceptance** · Test four versus five payees, exact cutoff equality, a missing profile and an adaptive policy that loses. Never retune on the held-out set. Missing or invalid scores cannot become low-risk results.

## 07 · M4 | Wallet and approval

M4 coordinates every runtime call. The browser receives review information and opaque IDs. The wallet service retains the authoritative draft, evidence, verification and approval records.

### Public wallet interface

| Call | Input from the user or UI | Output and required behavior |
|---|---|---|
| `review` | TransferRequest | ReviewState with review_id, draft if valid, context revision, decision and evidence if available. Never sign. |
| `verify` | Review ID and full address from a separate test invoice or trusted contact | Boolean result stored by the service. Cancel a mismatch. A match still needs approval. |
| `approve` | Review ID after explicit user confirmation | Return a single-use approval ID only for an eligible review. Reject invalid, expired, cancelled or unverified warnings. |
| `cancel` | Review ID before execution | Void the review and all unused approvals. Zero calls to the signer or broadcaster. |
| `execute_once` | Approval ID only | Reload the bound draft, verify fresh state, atomically consume approval and call M1 at most once. Return ExecutionResult. |
| `reconcile` | Execution ID for an uncertain result | Call M1 lookup. Show confirmed, failed, pending or unknown. Never resubmit automatically. |

### Runtime order

1. **Validate.** M4 checks chain 31337, configured local endpoint, sender, positive integer wei and native ETH scope. Use M2's address validator. M1 prepares the unsigned draft and reads history.
2. **Assess.** M4 calls M2 for features and score, then M3 for profile and decision. Show the full recipient, comparison reference and factual reasons. A score cannot certify a payee's identity.
3. **Review.** REVIEW requires explicit approval. VERIFY adds independent verification first. M4 uses INVALID for malformed requests and UNAVAILABLE for missing or inconsistent dependencies. Both block execution.
4. **Recheck.** Bind the complete draft, context revision, verification record, decision, model and policy to the approval. Set a five-minute demo expiry. Refresh chain, nonce, fee validity, context and decision. Any changed approved field requires a fresh review.
5. **Execute.** M4 consumes the approval once. Only M1’s private adapter signs and broadcasts. Persist an execution ID before submission. On timeout, reconcile by ID. Count a successful payment only after a confirmed receipt.

> **Acceptance** · No UI button, script or benchmark bypasses the service. An unavailable model, wrong chain, expired approval or changed amount must produce zero signer calls. The in-memory example cannot prove concurrent or restart behavior.

## 08 · One transaction across four members

Trace case F3 in the kit. The candidate and a verified contact have the same visible ends. The addresses are fictional. The model score and cutoff are chosen only to exercise the interfaces.

### What the user sees

| Source | Full address |
|---|---|
| Verified contact | `0xabcd222222222222222222222222222222227890` |
| Candidate from history | `0xabcd333333333333333333333333333333337890` |

### Data passed at each step

| Call and owner | Input | Result returned to M4 |
|---|---|---|
| **1 · M4** | User selects the candidate and 0.01 test ETH. | The draft represents 10,000,000,000,000,000 wei. |
| **2 · M1** | Wallet, chain 31337 and exclusive block 10 | A verified payee was paid at block 5. The candidate sent an incoming payment at block 8. Context revision r2. |
| **3 · M2** | Candidate and the M1 context | Vector [4, 4, 1, 1, 0, 0, 1, 1]. The candidate has no approved outgoing payment. Mock score 0.10. |
| **4 · M3** | Score, evidence and sparse profile | Mock cutoff 0.55. The raw B2 rule would allow ordinary review. The shared 4 + 4 safeguard requires VERIFY. |
| **5 · M4** | Decision and comparison addresses | Show both addresses. User cancels. Expect zero signing calls, zero broadcasts and no receipt. |

### Why the second example matters

F4 keeps the same recipient and the same two events. The only business change is that the recipient has now been verified independently. The context revision changes to r3. The fifth feature changes from 0 to 1. The incoming-only history remains true.

| Case | B0 | H | Raw B2 | Mandatory check | Final review |
|---|---|---|---|---|---|
| F3 · Unverified | Warn | Warn | No warning | Yes | VERIFY |
| F4 · Verified | Warn | No warning | No warning | No | REVIEW |

> **Interpretation** · The safeguard caused the F3 warning. Crediting that warning to the ML model would exaggerate its performance. This is why the evaluation reports raw and guarded decisions separately.

## 09 · How to judge the result

The primary question is whether B2 reduces interruptions per 1,000 legitimate decisions while keeping detection comparable to B1. The secondary question is whether a learned score improves on the two deterministic rules.

### Predeclare the split

| Split | Wallets | Decisions | Misdirected | Legitimate | Used by |
|---|---|---|---|---|---|
| Training | 300 | 6,000 | 1,200 | 4,800 | M2 fits |
| Validation | 100 | 2,000 | 400 | 1,600 | M3 calibrates |
| Held-out test | 100 | 2,000 | 400 | 1,600 | M3 reports |
| **Total** | **500** | **10,000** | **2,000** | **8,000** | **Main study** |

Assign half of each split's wallets to each profile. Keep each wallet within its assigned profile over 20 decisions, including four simulated misdirections. Publish the artificial 20% prevalence. Report legitimate lookalikes, first payments and empty histories separately. Reserve a separate stress family, such as a known supplier changing payment address.

### Validation protocol

1. Search the observed scores plus 0 and 1. A score equal to a threshold triggers a warning. For B1 minimize false warnings subject to at least 95% recall overall and in each supported profile. For B2 apply the same rule per supported profile.
2. Require at least 50 positive and 50 negative validation examples for an independent profile cutoff. Otherwise use the global threshold and record why. Break ties by higher recall and then the larger threshold. Flag unsupported comparisons explicitly.
3. Lock code revision, data version, feature order, model, cutoffs, safeguard and report script. Save all four methods' held-out predictions before revealing test labels. Do not use the 100 dev examples or published address pairs as blind test data.

### Reporting and decision rule

Report confusion counts, recall, precision, F1 and false warnings per 1,000 scored legitimate attempts. Report unavailable cases by class and total coverage. Time features, scoring and policy together, separate from chain and UI time. Target warm p95 under 100 ms for at most 100 references. Include CPU and history size.

Compare B2 minus B1 on identical rows. Resample whole wallets within each profile 2,000 times for paired 95% intervals. Prefer B2 only if overall and per-profile recall reach 95%, none falls more than one percentage point below B1 and overall false warnings decrease.

> **If evidence is weak** · Report uncertainty or a tie. Keep the simpler supported rule for the demo. Synthetic outcomes cannot establish real-world loss prevention.

## 10 · Integration and release checklist

The team should be able to point to a test, a file or a local receipt for every claim. Passing the example suite is the starting point.

### Integration tests to run with real modules

| Owners | Test | Required evidence |
|---|---|---|
| **M1 + M2** | Join shuffled labels and reject duplicate, unknown or missing IDs. Inject an event at the cutoff. | Labels still align by ID. Invalid partitions are rejected. No future information enters the vector. |
| **M2 + M3** | Compare batch and single-case results. Swap versions or inject a non-finite score. | Same valid score within tolerance. Incompatible inputs stop the run or block the review. |
| **M3 + M4** | Test F3, F4, valid empty history and unavailable history. | Show real evidence. Empty history has no distinct reference. Missing history cannot silently continue. |
| **M4 + M1** | Cancel, change a field, expire approval, fail verification or use the wrong network. | Zero signer calls, zero broadcast calls and unchanged sender nonce. |
| **M4 + M1** | Approve one 0.01 test ETH transfer on Anvil. Repeat click and simulate a timeout. | One transaction, successful receipt, recipient gains 0.01 test ETH, sender nonce increases by one. Reconcile uncertainty without a second send. |
| **All** | Reset from a clean checkout on another machine. | Same data IDs, fixed artifacts and counts. Separate screenshots for simulated and local-chain activity. |

### Team workflow

- **Repository** · One branch per small change. M1 reviews M4 and vice versa. M2 reviews M3 and vice versa. Consumers approve interface changes. M4 coordinates shared files, CI and pinned dependencies.
- **Technology** · Python 3.12, Anvil and Web3.py, SQLite, scikit-learn, pandas, NumPy, Streamlit and Plotly. Use direct Python calls. No hosted LLM or GPU is required for this plan.
- **Contingency** · If the model cannot be fitted, disclose the change and compare the same deterministic score under both threshold policies. If Anvil is unavailable, label the demo offline and keep the transfer milestone open. Drop extra charts and token support first.

> **Submission** · Include the runnable repository, environment lock, setup steps, data manifest, split checks, model, policy, results and test log. Each member presents their input, one transformation, an output and a failure case. Record a backup demo.
