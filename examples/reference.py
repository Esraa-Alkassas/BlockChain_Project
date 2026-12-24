"""Offline examples for exchanging objects. Use only fictional, lower-case fixtures."""
import json
import math
import re
from pathlib import Path
from poisonshield.shared.contracts import (
    SCHEMA, Batch, CaseRow, Decision, Draft, Event, Evidence, Label, PolicyConfig,
    ProfileRule, ReviewState, RiskAssessment, ScoreRow, Status, ThresholdSelection,
    WalletContext,
)

DEV = Path(__file__).resolve().parents[1] / "samples" / "dev"
DEMO_POLICY = PolicyConfig(SCHEMA, "dev-only", "mock-1", "mock-policy", .60,
                           ProfileRule(.55, 0, 0), ProfileRule(.70, 0, 0))


def require(valid, message):
    if not valid:
        raise ValueError(message)


def valid_address(text):
    return bool(re.fullmatch("0x[0-9a-f]{40}", text)) and int(text[2:], 16) != 0


def context_from_dict(record):
    values = dict(record)
    values["verified_contacts"] = tuple(values["verified_contacts"])
    values["events"] = tuple(Event(**e) for e in values["events"])
    return WalletContext(**values)


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line]


def load_dev(folder=DEV):
    m = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    require(m["schema"] == SCHEMA and m["split"] == "dev" and m["dataset_id"] == "dev-only",
            "This loader accepts only the development sample")
    rows = tuple(CaseRow(**{**x, "context": context_from_dict(x["context"])})
                 for x in read_jsonl(folder / "cases.jsonl"))
    labels = tuple(Label(**x) for x in read_jsonl(folder / "labels.jsonl"))
    require(len(rows) == m["rows"], "Unexpected case count")
    batch = Batch(SCHEMA, m["dataset_id"], "dev", rows)
    join_labels(batch, labels)
    return batch, labels


def join_labels(batch, labels):
    ids = [c.case_id for c in batch.cases]
    by_id = {x.case_id: x.target for x in labels}
    require(len(set(ids)) == len(ids) and len(by_id) == len(labels), "Duplicate IDs")
    require(set(by_id) == set(ids), "Missing or extra IDs")
    require(all(type(y) is int and y in (0, 1) for y in by_id.values()), "Invalid target")
    return [by_id[i] for i in ids]


def check_context(ctx):
    require(ctx.available, "NO_CONTEXT")
    require(ctx.chain_id == 31337 and valid_address(ctx.wallet), "BAD_CONTEXT")
    require(all(valid_address(a) for a in ctx.verified_contacts), "BAD_CONTACT")
    require(len({e.tx_id for e in ctx.events}) == len(ctx.events), "DUPLICATE_EVENT")
    for e in ctx.events:
        require(0 <= e.block < ctx.before_block, "FUTURE_EVENT")
        require(ctx.wallet in (e.sender, e.recipient), "UNRELATED_EVENT")
        require(e.source == "fixture", "OFFLINE_ONLY")
        require(valid_address(e.sender) and valid_address(e.recipient), "BAD_EVENT")


def approved(ctx):
    return [e.recipient for e in ctx.events if e.sender == ctx.wallet and e.successful
            and e.locally_approved and e.recipient != ctx.wallet and e.value_wei > 0]


def common(a, b):
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), len(a))


def extract_features(candidate, context):
    check_context(context)
    require(valid_address(candidate), "BAD_ADDRESS")
    payees = approved(context)
    contacts = set(context.verified_contacts)
    refs = (contacts | set(payees)) - {candidate}
    pairs = []
    for r in refs:
        a, b = candidate[2:], r[2:]
        pairs.append((common(a, b), common(a[::-1], b[::-1]), r))
    pairs.sort(key=lambda x: (-(x[0]+x[1]), -min(x[:2]), x[2]))
    p, s, best = pairs[0] if pairs else (0, 0, None)
    guarded = next((r for u, v, r in pairs if u >= 4 and v >= 4 and r in contacts), None)
    b0 = any(u >= 3 and v >= 4 for u, v, _ in pairs)
    count = payees.count(candidate)
    received = any(e.sender == candidate and e.recipient == context.wallet and e.successful
                   and e.sender != context.wallet for e in context.events)
    inbound = received and count == 0
    reasons = tuple(k for k, flag in [
        ("SIMILAR_VERIFIED", bool(guarded)), ("INBOUND_ONLY", inbound),
        ("EXACT_VERIFIED", candidate in contacts), ("PRIOR_APPROVED", count > 0),
        ("NO_DISTINCT_REFERENCE", not refs)] if flag)
    return Evidence(p, s, b0, bool(guarded), candidate in contacts, count, inbound,
                    bool(refs), best, guarded, reasons)


def baselines(e):
    return e.any_match_3_4, e.any_match_3_4 and not e.exact_verified and not e.approved_outgoing_count


def choose_cutoff(context, policy):
    check_context(context)
    require(policy.schema == SCHEMA and policy.boundary == 5, "WRONG_SCHEMA")
    sparse = len(set(approved(context))) < policy.boundary
    rule = policy.sparse if sparse else policy.established
    t = rule.threshold if rule.threshold is not None else policy.global_threshold
    require(math.isfinite(t) and 0 <= t <= 1, "BAD_THRESHOLD")
    return ThresholdSelection("sparse" if sparse else "established", t,
                              policy.policy_version, rule.fallback_reason)


def decide(assessment, selection, evidence):
    require(math.isfinite(assessment.score) and 0 <= assessment.score <= 1, "BAD_SCORE")
    require(math.isfinite(selection.threshold) and 0 <= selection.threshold <= 1, "BAD_THRESHOLD")
    guard = (evidence.verified_match_4_4 and not evidence.exact_verified
             and evidence.approved_outgoing_count == 0)
    warning = guard or assessment.score >= selection.threshold
    return Decision(Status.VERIFY if warning else Status.REVIEW, evidence.reasons,
                    assessment, selection, guard)


def mock_review(draft: Draft, context: WalletContext, score=.10,
                policy=DEMO_POLICY, model_version="mock-1"):
    # Contract example only. Closed to all networks. Inputs are simple fixture objects.
    evidence = None
    if (draft.chain_id != 31337 or type(draft.value_wei) is not int or draft.value_wei <= 0
            or not valid_address(draft.recipient) or not valid_address(draft.sender) or draft.data):
        result = Decision(Status.INVALID, ("BAD_DRAFT",))
    else:
        try:
            require(context.wallet == draft.sender and draft.chain_id == context.chain_id,
                    "CONTEXT_MISMATCH")
            require(policy.model_version == model_version and policy.dataset_id == "dev-only",
                    "VERSION_MISMATCH")
            evidence = extract_features(draft.recipient, context)
            result = decide(RiskAssessment(score, model_version),
                            choose_cutoff(context, policy), evidence)
        except ValueError as exc:
            result = Decision(Status.UNAVAILABLE, (str(exc),))
    return ReviewState("offline-only", draft, context.revision, result, evidence)


def mock_score_rows(batch):
    """Arbitrary scores to exercise M3 joins without a fitted M2 model."""
    require(batch.split == "dev", "Use only with development fixtures")
    for i, c in enumerate(batch.cases):
        e = extract_features(c.candidate, c.context)
        b0, h = baselines(e)
        yield ScoreRow(c.case_id, batch.dataset_id, "dev", "mock-1",
                       RiskAssessment((.10, .54, .55, .60, .90)[i % 5], "mock-1"), e, b0, h)


def check_score_rows(batch, rows, version):
    ids = {c.case_id for c in batch.cases}
    require(len(rows) == len(ids) == len(batch.cases)
            and {r.case_id for r in rows} == ids, "BAD_SCORE_IDS")
    for r in rows:
        require((r.dataset_id, r.split, r.model_version) ==
                (batch.dataset_id, batch.split, version), "SCORE_VERSION_MISMATCH")
        if r.error is not None:
            require(all(x is None for x in (r.assessment, r.evidence, r.b0, r.h)), "BAD_ERROR_ROW")
        else:
            require(r.evidence is not None and r.assessment is not None and
                    r.assessment.model_version == version and
                    math.isfinite(r.assessment.score) and 0 <= r.assessment.score <= 1 and
                    (r.b0, r.h) == baselines(r.evidence), "BAD_SCORE_ROW")


def preview_predictions(batch, scores, policy=DEMO_POLICY):
    """Example of a label-free M3 join. This preview does not freeze a real study."""
    from poisonshield.shared.contracts import PredictionRow
    require(batch.split == "dev" and policy.dataset_id == batch.dataset_id, "DEV_ONLY")
    check_score_rows(batch, scores, policy.model_version)
    by_id = {x.case_id: x for x in scores}
    result = []
    for case in batch.cases:
        row = by_id[case.case_id]
        fields = (case.case_id, case.wallet_group, batch.dataset_id, batch.split,
                  row.model_version, policy.policy_version)
        if row.error is not None:
            pred = PredictionRow(*fields, None, None, policy.global_threshold, None,
                                 None, None, None, None, None, row.error)
        else:
            selection = choose_cutoff(case.context, policy)
            risk = row.assessment.score
            guard = decide(row.assessment, selection, row.evidence).mandatory_verification
            pred = PredictionRow(*fields, selection.profile, risk, policy.global_threshold,
                                 selection.threshold, row.b0, row.h, risk >= policy.global_threshold,
                                 risk >= selection.threshold, guard)
        result.append(pred)
    return tuple(result)
