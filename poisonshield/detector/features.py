"""Step 2. Turn a candidate and the wallet's past into eight facts (Evidence)."""
from poisonshield.shared.contracts import Evidence, WalletContext

from .addresses import is_canonical

LOCAL_CHAIN = 31337


def _require(valid, code):
    if not valid:
        raise ValueError(code)


def check_context(ctx: WalletContext) -> None:
    """Refuse unusable history. Empty history is fine; unavailable history is not."""
    _require(ctx.available, "NO_CONTEXT")
    _require(ctx.chain_id == LOCAL_CHAIN and is_canonical(ctx.wallet), "BAD_CONTEXT")
    _require(all(is_canonical(a) for a in ctx.verified_contacts), "BAD_CONTACT")
    _require(len({e.tx_id for e in ctx.events}) == len(ctx.events), "DUPLICATE_EVENT")
    for e in ctx.events:
        _require(is_canonical(e.sender) and is_canonical(e.recipient), "BAD_EVENT")
        _require(type(e.value_wei) is int and e.value_wei >= 0, "BAD_EVENT")
        _require(ctx.wallet in (e.sender, e.recipient), "UNRELATED_EVENT")
        _require(0 <= e.block < ctx.before_block, "FUTURE_EVENT")


def approved_payees(ctx: WalletContext) -> list[str]:
    """Recipient of every payment that counts as history. Repeats are kept."""
    return [e.recipient for e in ctx.events
            if e.sender == ctx.wallet and e.recipient != ctx.wallet
            and e.successful and e.locally_approved and e.value_wei > 0]


def matching_ends(a: str, b: str) -> tuple[int, int]:
    """Matching leading and trailing hex digits of two addresses, ignoring 0x."""
    def run(x, y):
        count = 0
        for left, right in zip(x, y):
            if left != right:
                break
            count += 1
        return count
    a, b = a[2:], b[2:]
    return run(a, b), run(a[::-1], b[::-1])


def extract_features(candidate: str, context: WalletContext) -> Evidence:
    """Uses only the candidate and past context. Raises ValueError with a code."""
    _require(is_canonical(candidate), "BAD_ADDRESS")
    check_context(context)
    contacts = set(context.verified_contacts)
    payees = approved_payees(context)

    # References are other addresses the user trusts. Never the candidate itself.
    references = (contacts | set(payees)) - {candidate}
    pairs = [(*matching_ends(candidate, r), r) for r in references]
    # Best first: largest sum, then larger shorter end, then address order.
    pairs.sort(key=lambda m: (-(m[0] + m[1]), -min(m[0], m[1]), m[2]))
    prefix, suffix, best = pairs[0] if pairs else (0, 0, None)

    # These two scan EVERY reference. The best-ranked one may fail the rule
    # (8+0 digits) while another passes it (3+4 digits).
    any_match = any(p >= 3 and s >= 4 for p, s, _ in pairs)
    guard = next((r for p, s, r in pairs if p >= 4 and s >= 4 and r in contacts), None)

    exact = candidate in contacts
    paid_count = payees.count(candidate)
    received = any(e.sender == candidate and e.recipient == context.wallet
                   and e.sender != context.wallet and e.successful for e in context.events)
    inbound_only = received and paid_count == 0

    reasons = tuple(code for code, present in (
        ("SIMILAR_VERIFIED", guard is not None), ("INBOUND_ONLY", inbound_only),
        ("EXACT_VERIFIED", exact), ("PRIOR_APPROVED", paid_count > 0),
        ("NO_DISTINCT_REFERENCE", not references)) if present)
    return Evidence(prefix, suffix, any_match, guard is not None, exact, paid_count,
                    inbound_only, bool(references), best, guard, reasons)


def baseline_flags(e: Evidence) -> tuple[bool, bool]:
    """B0: looks similar. H: looks similar AND the candidate is unfamiliar."""
    unfamiliar = not e.exact_verified and e.approved_outgoing_count == 0
    return e.any_match_3_4, e.any_match_3_4 and unfamiliar
