# PoisonShield | Team integration kit v2

Start with [the plan](PoisonShield_Team_Plan_v2.md) and [the interface reference](INTERFACES.md). Python 3.12 is the team's proposed baseline. This is an offline scaffold for four people to build against. It has no network calls, keys, actual blockchain transactions, UI or final classifier.

## Run from the extracted directory

```bash
python -B -m unittest discover -v
python -B -m examples.walkthrough
```

The standard library is sufficient. Expect 21 tests and six review states in order. F1 and F2 return REVIEW, F3 returns VERIFY, F4 and F5 return REVIEW and F6 returns UNAVAILABLE. The walkthrough prints each member's data for F3.

### Optional CPU fit for M2

Use a dedicated Python 3.12 virtual environment. Install the optional dependency if needed.

```bash
python -m pip install -r requirements-smoke.txt
python -B -m examples.cpu_smoke
```

This fits logistic regression in memory on a repeated, fictional sample of 100 decisions and eight numeric features. It checks software compatibility only. It saves no model, reports no accuracy and uses no GPU or cloud credits. The five available cases in the six-case walkthrough are repeated with some conflicting toy labels. Never include this sample in the main study.

## Use the right example

| Location | Intended use |
|---|---|
| `poisonshield/shared/contracts.py` | Versioned dataclasses and Protocol definitions. These are interfaces. Implement them in the member folders. |
| `examples/fixtures.py` and `examples/walkthrough.py` | Six human-readable reviews, including missing history. The UI example uses a deliberately low constant 0.10 to isolate the guard. |
| `samples/dev/` | Development file examples. Labels are intentionally shuffled. Scores are independent test inputs that straddle policy cutoffs. The example cutoffs are hand-set, with no measured support. |
| `examples/reference.py` | Offline examples for feature construction, threshold selection, checking IDs and producing paired flags. Only lower-case toy addresses are supported. |
| `examples/wallet_double.py` | In-memory fake counters. Never use this fake as authorization or a signer. IDs are fixed, and there is no persistence, expiry handling or concurrency support. |
| `tests/test_handoffs.py` | Executable examples of the expected behavior. Add tests for your own implementations. These examples do not test a real wallet. |

Run `python -B -m examples.make_dev` only to rebuild the six disposable files in `samples/dev/`. It overwrites that directory's example files. Never put real data there.

## Assign the first four pull requests

| Owner and reviewer | Project folders under poisonshield | First pull request and proof |
|---|---|---|
| M1, reviewed by M4 | data, chain | Build the split manifest, train reader and context reader. Prove ID alignment and exclusion of future events. Separate the private local executor from the reader. |
| M2, reviewed by M3 | detector | Implement the feature vector, B0, H and a disposable fit. Show F3/F4, same-reference matching and model reload parity. |
| M3, reviewed by M2 | policy, evaluation | Read the dev score rows. Demonstrate the 4/5 payee boundary, inclusive threshold, fallback and a label-free prediction table. |
| M4, reviewed by M1 | app, execution, shared | Build review, verify and cancel with an injected fake. Show an expired approval, changed draft and two concurrent clicks. Document local boot and CI. |

**Working agreement.** Give an AI coding assistant the owner's section of the plan, the interfaces and the tests. Ask it to implement one task at a time, add a new consumer test, run it and report remaining assumptions. Keep test examples out of application imports. Any changed public signature requires review by its consumer and a matching test. Never put real wallet secrets or the sealed test answers in prompts.

## Full-project commands to implement

These are proposed command names for the finished repository. They are not part of this starter. M4 should put the final commands and pinned dependencies in the release README.

| Step | Owner | Proposed command |
|---|---|---|
| G1 | M1 | `python -m poisonshield.data.prepare --seed 42` |
| G2 | M2 | `python -m poisonshield.detector.train` |
| G2 | M3 | `python -m poisonshield.evaluation.validate` |
| Local node in a separate terminal | M1 | `anvil --host 127.0.0.1 --chain-id 31337` |
| G3 | M4 | `python -m streamlit run poisonshield/app/main.py` |
| After G3 | M3 | `python -m poisonshield.evaluation.lock_predictions` |
| After M1 releases labels to the runner | M3 | `python -m poisonshield.evaluation.test_frozen` |

## Moving from the original starter

Start a fresh branch and use this kit as the v2 baseline. Do not mix v1 and v2 contracts. The v2 detector owns a fitted model. The UI sends a request and opaque IDs. A server record holds the actual approval. The backend alone checks current state and calls the local adapter. F4 now preserves F3's two events and changes only verification status and the corresponding revision. F4 still has incoming-only activity. Test fixture destinations stay offline even when the fake returns a simulated confirmation.
