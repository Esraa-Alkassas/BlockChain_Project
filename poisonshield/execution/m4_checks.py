"""Validate provider data and bind an M4 review to an exact snapshot."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from math import isfinite

from poisonshield.shared.contracts import (
    FEATURES, SCHEMA, ContextProvider, Decision, Detector, Draft, Event, Evidence,
    ModelInfo, Policy, PolicyConfig, ProfileRule, ReviewState, RiskAssessment,
    Status, ThresholdSelection, TransferRequest, WalletContext,
)

MAX_WEI = 2**256 - 1


def parse_eth(text: str) -> int:
    """Convert positive decimal ETH to integer wei without rounding."""
    if type(text) is not str or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,18})?", text):
        raise ValueError("INVALID_AMOUNT")
    whole, _, fraction = text.partition(".")
    significant = whole.lstrip("0")
    if len(significant) > 60:
        raise ValueError("INVALID_AMOUNT")
    amount = int(significant or "0") * 10**18 + int(fraction.ljust(18, "0"))
    if not 0 < amount <= MAX_WEI:
        raise ValueError("INVALID_AMOUNT")
    return amount


@dataclass(frozen=True)
class Settings:
    """Values supplied by trusted startup code."""

    instance: str
    sender: str
    recipients: frozenset[str]
    dataset: str
    model: str
    policy: str
    sklearn: str
    simulation: bool


class BadRequest(ValueError):
    """A request rejected before it can become a review."""


def _require(condition: bool) -> None:
    if not condition:
        raise RuntimeError("INCONSISTENT_PROVIDER")


def _text(value: object) -> bool:
    return type(value) is str and bool(value.strip())


def address(value: object) -> bool:
    return (type(value) is str and bool(re.fullmatch(r"0x[0-9a-f]{40}", value))
            and value != "0x" + "0" * 40)


def _uint(value: object) -> bool:
    return type(value) is int and 0 <= value <= MAX_WEI


def probability(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 1 and isfinite(value)


def dump(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _canonical(request: TransferRequest, detector: Detector, cfg: Settings) -> TransferRequest:
    if (type(request) is not TransferRequest or type(request.chain_id) is not int
            or request.chain_id != 31337 or not address(request.sender)
            or request.sender != cfg.sender or not _uint(request.value_wei)
            or request.value_wei == 0 or type(request.recipient) is not str):
        raise BadRequest("BAD_REQUEST")
    try:
        recipient = detector.normalize_recipient(request.recipient)
    except ValueError as exc:
        raise BadRequest("BAD_ADDRESS") from exc
    if (not address(recipient) or recipient != request.recipient.lower()
            or recipient not in cfg.recipients or recipient == cfg.sender):
        raise BadRequest("UNSUPPORTED_RECIPIENT")
    return replace(request, recipient=recipient)


def check_release(cfg: Settings, info: ModelInfo, params: PolicyConfig) -> None:
    """Check that model metadata and policy describe the configured release."""
    _require(type(cfg.simulation) is bool and type(info) is ModelInfo and type(params) is PolicyConfig)
    _require(all(_text(value) for value in (cfg.dataset, cfg.model, cfg.policy, cfg.sklearn)))
    _require(info.schema == params.schema == SCHEMA and info.feature_names == FEATURES)
    _require(info.dataset_id == params.dataset_id == cfg.dataset)
    _require(info.model_version == params.model_version == cfg.model)
    _require(info.sklearn_version == cfg.sklearn and params.policy_version == cfg.policy)
    _require(info.fit_split == ("dev" if cfg.simulation else "train"))
    if not cfg.simulation:
        _require(not any(v.lower().startswith(("dev", "mock")) for v in (cfg.dataset, cfg.model, cfg.policy)))
    _require(type(params.boundary) is int and params.boundary == 5 and probability(params.global_threshold))
    for rule in (params.sparse, params.established):
        _require(type(rule) is ProfileRule and _uint(rule.positive) and _uint(rule.negative))
        if rule.threshold is None:
            _require(_text(rule.fallback_reason))
        else:
            _require(probability(rule.threshold) and rule.fallback_reason is None)
            if not cfg.simulation:
                _require(min(rule.positive, rule.negative) >= 50)


def _check_draft(draft: Draft, request: TransferRequest, balance: int) -> None:
    _require(type(draft) is Draft and type(draft.data) is bytes and not draft.data)
    _require((draft.chain_id, draft.sender, draft.recipient, draft.value_wei) ==
             (request.chain_id, request.sender, request.recipient, request.value_wei))
    _require(address(draft.sender) and address(draft.recipient))
    amounts = (draft.chain_id, draft.value_wei, draft.nonce, draft.gas_limit,
               draft.max_fee_per_gas, draft.priority_fee_per_gas)
    _require(all(_uint(value) for value in amounts))
    _require(draft.gas_limit >= 21000 and draft.max_fee_per_gas >= draft.priority_fee_per_gas)
    _require(_uint(balance) and balance >= draft.value_wei + draft.gas_limit * draft.max_fee_per_gas)


def _check_context(ctx: WalletContext, request: TransferRequest, cutoff: int, cfg: Settings) -> None:
    _require(type(ctx) is WalletContext and ctx.available is True and _text(ctx.revision))
    _require(type(ctx.before_block) is int and ctx.before_block == cutoff
             and ctx.wallet == request.sender and type(ctx.chain_id) is int and ctx.chain_id == request.chain_id)
    _require(type(ctx.verified_contacts) is tuple and all(address(a) for a in ctx.verified_contacts))
    _require(type(ctx.events) is tuple)
    source = "fixture" if cfg.simulation else "anvil"
    for event in ctx.events:
        _require(type(event) is Event and event.source == source and _text(event.tx_id))
        _require(_uint(event.block) and event.block < cutoff and request.sender in (event.sender, event.recipient))
        _require(address(event.sender) and address(event.recipient) and _uint(event.value_wei)
                 and type(event.successful) is bool and type(event.locally_approved) is bool)
    _require(len({event.tx_id for event in ctx.events}) == len(ctx.events))


def _context_payload(ctx: WalletContext) -> dict:
    return asdict(replace(ctx, verified_contacts=tuple(sorted(ctx.verified_contacts)),
                          events=tuple(sorted(ctx.events, key=lambda event: event.tx_id))))


def _overlap(left: str, right: str) -> int:
    return next((i for i, (a, b) in enumerate(zip(left, right)) if a != b), len(left))


def _check_evidence(evidence: Evidence, candidate: str, ctx: WalletContext) -> tuple[str, bool]:
    """Check evidence and warning-critical facts against the read-only context."""
    _require(type(evidence) is Evidence)
    counts = (evidence.prefix, evidence.suffix, evidence.approved_outgoing_count)
    flags = (evidence.any_match_3_4, evidence.verified_match_4_4, evidence.exact_verified,
             evidence.inbound_only, evidence.has_reference)
    _require(all(type(value) is int for value in counts) and all(type(value) is bool for value in flags))
    _require(evidence.matched_reference is None or address(evidence.matched_reference))
    _require(evidence.guard_reference is None or address(evidence.guard_reference))
    _require(type(evidence.reasons) is tuple and all(_text(reason) for reason in evidence.reasons))

    contacts = set(ctx.verified_contacts)
    approved = [event.recipient for event in ctx.events if event.sender == ctx.wallet
                and event.recipient != ctx.wallet and event.successful and event.locally_approved and event.value_wei > 0]
    references = (contacts | set(approved)) - {candidate}
    digits = candidate[2:]
    pairs = sorted(
        ((_overlap(digits, ref[2:]), _overlap(digits[::-1], ref[2:][::-1]), ref) for ref in references),
        key=lambda pair: (-(pair[0] + pair[1]), -min(pair[:2]), pair[2]),
    )
    prefix, suffix, matched = pairs[0] if pairs else (0, 0, None)
    guard_ref = next((ref for pre, suf, ref in pairs if pre >= 4 and suf >= 4 and ref in contacts), None)
    count = approved.count(candidate)
    exact = candidate in contacts
    inbound = count == 0 and any(event.sender == candidate and event.recipient == ctx.wallet and event.successful
                                 for event in ctx.events)
    expected = (prefix, suffix, any(pre >= 3 and suf >= 4 for pre, suf, _ in pairs), bool(guard_ref),
                exact, count, inbound, bool(references), matched, guard_ref)
    actual = (evidence.prefix, evidence.suffix, evidence.any_match_3_4, evidence.verified_match_4_4,
              evidence.exact_verified, evidence.approved_outgoing_count, evidence.inbound_only,
              evidence.has_reference, evidence.matched_reference, evidence.guard_reference)
    _require(actual == expected)
    profile = "sparse" if len(set(approved)) < 5 else "established"
    return profile, guard_ref is not None and not exact and count == 0


def inspect_request(review_id: str, request: TransferRequest, cfg: Settings, chain: ContextProvider,
                    detector: Detector, policy: Policy, params: PolicyConfig) -> tuple[ReviewState, str]:
    """Produce a display result and its server-held comparison string."""
    request = _canonical(request, detector, cfg)
    info = detector.info
    check_release(cfg, info, params)
    model_payload = asdict(info)

    cutoff = chain.next_block()
    _require(_uint(cutoff) and cutoff > 0)
    try:
        draft = chain.prepare(request)
    except ValueError as exc:
        raise BadRequest("UNSUPPORTED_DRAFT") from exc
    balance = chain.balance_wei(request.sender)
    _check_draft(draft, request, balance)
    ctx = chain.get_context(request.sender, cutoff)
    _check_context(ctx, request, cutoff, cfg)
    context_payload = _context_payload(ctx)

    evidence = detector.extract_features(request.recipient, ctx)
    profile, guard = _check_evidence(evidence, request.recipient, ctx)
    risk = detector.score(evidence)
    _require(type(risk) is RiskAssessment and risk.model_version == cfg.model and probability(risk.score))
    selected = policy.choose_cutoff(ctx, params)
    _require(type(selected) is ThresholdSelection and selected.policy_version == cfg.policy
             and selected.profile == profile)
    rule = params.sparse if profile == "sparse" else params.established
    threshold = params.global_threshold if rule.threshold is None else rule.threshold
    _require(probability(selected.threshold) and selected.threshold == threshold
             and selected.fallback_reason == rule.fallback_reason)
    decision = policy.decide(risk, selected, evidence)
    status = Status.VERIFY if guard or risk.score >= threshold else Status.REVIEW
    _require(type(decision) is Decision and decision.status is status and decision.assessment == risk
             and decision.selection == selected and decision.mandatory_verification is guard
             and decision.reasons == evidence.reasons)
    _require(probability(decision.assessment.score) and probability(decision.selection.threshold))

    rechecked_cutoff = chain.next_block()
    _require(type(rechecked_cutoff) is int and rechecked_cutoff == cutoff)
    # Contacts and history revisions can change without advancing the chain tip.
    rechecked_context = chain.get_context(request.sender, cutoff)
    _check_context(rechecked_context, request, cutoff, cfg)
    _require(_context_payload(rechecked_context) == context_payload)
    rechecked_info = detector.info
    _require(type(rechecked_info) is ModelInfo and asdict(rechecked_info) == model_payload)

    review = ReviewState(review_id, draft, context_payload["revision"], decision, evidence)
    review_payload = asdict(review)
    review_payload["draft"]["data"] = "0x"
    snapshot = dump(dict(review=review_payload, instance=cfg.instance, block_limit=cutoff, balance=balance,
                         context=context_payload, model=model_payload, policy=asdict(params)))
    return review, snapshot
