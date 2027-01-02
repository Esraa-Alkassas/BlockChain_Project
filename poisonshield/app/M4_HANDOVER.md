# M4 integration handover

Use the [v2 contracts](../shared/contracts.py) and [artifact definitions](../../INTERFACES.md). M4 accepts injected objects. All compatibility evidence so far comes from simulation and protocol doubles. No real provider, trained bundle or report has been verified.

## M1 — Reader and private executor

- `prepare(request: TransferRequest) -> Draft`, `next_block() -> int`, `get_context(wallet: str, before_block: int) -> WalletContext`, `balance_wei(wallet: str) -> int`.
- `submit_local(draft: Draft, execution_id: str) -> ExecutionResult`, `lookup(execution_id: str) -> ExecutionResult`. Lookup must never send. Persist ID, exact draft and expected transaction identity before broadcast. Deduplicate by ID and reject conflicting drafts. Verify receipt hash, fields, block and status. Record one successful locally approved outgoing payment.
- Return stable native test ETH quotes with empty data. Raise ValueError for unsupported requests. Indicate missing history separately from available empty history. Exclude events at or beyond the cutoff. Change the revision on contact or history updates.
- Supply a trusted live callback for the same adapters returning `AnvilStatus(endpoint, chain_id, instance, disposable_accounts, unforked, durable_journal, pre_sign_revalidation, receipt_matching)`. This is an M4 startup input. Verify loopback-only unforked Anvil, port on 127.0.0.1, chain 31337, disposable allowlist and all three execution guarantees. Rotate instance on reset. Revalidate before signing. Preserve the original journal across restarts.

## M2 — Frozen detector

- `info: ModelInfo`, `normalize_recipient(text: str) -> str`, `extract_features(candidate: str, context: WalletContext) -> Evidence`, `score(evidence: Evidence) -> RiskAssessment`. Validate original mixed-case checksum before canonical lowercase conversion.
- Provide trusted local `model/features.json`, `model/pipeline.joblib` and `model/check.json`. Verify provenance before using M2's `Trainer.load(folder: str) -> Detector`. Supply the check candidate, context and expected score separately to M4. Require ps-v2, train split, exact FEATURES order, pinned dataset/model IDs and installed scikit-learn version. Absolute score tolerance is 0.000001. M4 neither trains nor deserializes a pipeline.

## M3 — Policy and results

- `choose_cutoff(context: WalletContext, policy: PolicyConfig) -> ThresholdSelection`, `decide(assessment: RiskAssessment, selection: ThresholdSelection, evidence: Evidence) -> Decision`, `render_results(report: Report) -> None` on the evaluator.
- Supply `policy/policy.json` as PolicyConfig with the matching release, five-payee boundary and at least 50 positive and 50 negative validation examples per independent cutoff. Otherwise specify a null cutoff and global fallback reason. Verify when score meets or exceeds the selected cutoff, or when one distinct verified contact matches both the first and last four hex digits, the candidate is not exactly verified and its approved outgoing count is zero. Count distinct successful, positive, locally approved prior payees for the profile. Keep mandatory guard separate and preserve evidence reasons.
- Provide trusted `results/report.json` as Report with matching run, dataset, model and policy IDs and readable metrics and paired CSV paths. Missing results are visible and do not replace a missing scoring policy.

## Trusted launcher example

Set the server environment to `POISONSHIELD_MODE=LOCAL ANVIL` only for a reviewed local release. These parameters come from team startup code. The stock entry point has no configured real adapters.

```python
from poisonshield.app.local import LocalPeers
from poisonshield.app.main import main
from poisonshield.execution.m4_checks import Settings

def launch(run, release, reader, executor, inspect_anvil, detector, policy,
           params, check, report, evaluator):
    cfg = Settings(run.instance, run.sender, frozenset(run.recipients),
                   release.dataset_id, release.model_version, release.policy_version,
                   release.sklearn_version, simulation=False)
    peers = LocalPeers(cfg, inspect_anvil, reader, executor, detector, policy,
                       params, check.candidate, check.context, check.expected_score)
    main(peers=peers, run_id=release.run_id, report=report, evaluator=evaluator)
```

The run, release and check objects above illustrate trusted configuration fields. They introduce no shared contract. Keep browser values, keys and simulation addresses out of startup.

Before integration agree on who pins release IDs, validates artifact provenance, converts check.json to the candidate and WalletContext, and supplies live node status. The evaluation run ID and blockchain instance ID are independent. M1 must keep the same history revision and unsigned quote across unchanged reads. M3 must return the evidence reasons unchanged.

## Joint acceptance

Run `python -B -m unittest tests.test_m4_local tests.test_m4_integration -v` for the offline gates. Then verify the same cases with actual team components.

1. M2 and M3 reproduce the reference score and F3/F4 distinction offline. Check empty and unavailable history, equality, fallback, incompatible releases and missing reports.
2. M1 records zero signatures and broadcasts for cancellation, mismatch, expired approval, altered quote, changed context or wrong network. Verify unchanged nonce.
3. On isolated disposable Anvil only, approve 0.01 test ETH, repeat the click, lose the response and restart. Require one signature, one broadcast, a matching successful receipt recovered by original ID, recipient gain of 10^16 wei, nonce increase of one and one approved history event. Record gas separately. Preserve unresolved claims for investigation.
