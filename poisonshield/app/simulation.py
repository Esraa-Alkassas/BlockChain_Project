"""Offline wallet adapters with fictional evidence and a simulated receipt journal."""
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
import sqlite3

from eth_utils import is_checksum_address

from poisonshield.app.view import WalletView
from poisonshield.execution.m4_checks import Settings, address, dump
from poisonshield.execution.m4_wallet import WalletService, initialize
from poisonshield.shared.contracts import (
    FEATURES, SCHEMA, Decision, Draft, Event, Evidence, ExecutionResult, ModelInfo,
    PolicyConfig, ProfileRule, RiskAssessment, Status, ThresholdSelection, TransferRequest,
    WalletContext,
)


_SENDER = "0x" + "1" * 40
_CONTACT = "0xabcd" + "2" * 32 + "7890"
_SIMILAR = "0xabcd" + "3" * 32 + "7890"
_NEW = "0x" + "4" * 40
_CONFIG = Settings("simulation-v1", _SENDER, frozenset({_CONTACT, _SIMILAR, _NEW}),
                   "dev-fixtures", "dev-constant", "dev-policy", "simulation", True)
_CHAIN_ID = 31337
_FIRST_BLOCK = 10
_INITIAL_BALANCE = 100 * 10**18
_GAS_LIMIT = 21_000
_MAX_FEE_PER_GAS = 2_000_000_000
_PRIORITY_FEE_PER_GAS = 1_000_000_000
_PAID = Event("fixture-1", 5, _SENDER, _CONTACT, 10**16, True, True, "fixture")
_INBOUND = Event("fixture-2", 8, _SIMILAR, _SENDER, 1, True, False, "fixture")
_KNOWN = WalletContext(_SENDER, _CHAIN_ID, _FIRST_BLOCK, (_CONTACT,), (_PAID,), True, "r1")
_WITH_INBOUND = replace(_KNOWN, events=(_PAID, _INBOUND), revision="r2")
_EMPTY = replace(_KNOWN, verified_contacts=(), events=(), revision="r4")
_CASES = {
    "F1": (_CONTACT, _KNOWN),
    "F2": (_NEW, _KNOWN),
    "F3": (_SIMILAR, _WITH_INBOUND),
    "F4": (_SIMILAR, replace(_WITH_INBOUND, verified_contacts=(_CONTACT, _SIMILAR), revision="r3")),
    "F5": (_NEW, _EMPTY),
    "F6": (_NEW, replace(_EMPTY, available=False, revision="r5")),
}
CASE_IDS = tuple(_CASES)
_NO_REFERENCE = Evidence(0, 0, False, False, False, 0, False, False, None, None, ("NO_DISTINCT_REFERENCE",))
_PAID_CONTACT = replace(_NO_REFERENCE, exact_verified=True, approved_outgoing_count=1,
                        reasons=("EXACT_VERIFIED", "PRIOR_APPROVED", "NO_DISTINCT_REFERENCE"))
_MATCH = Evidence(4, 4, True, True, False, 0, False, True, _CONTACT, _CONTACT, ("SIMILAR_VERIFIED",))
_UNFAMILIAR = replace(_NO_REFERENCE, has_reference=True, matched_reference=_CONTACT, reasons=())
_WITH_CONTACT = {_CONTACT: _PAID_CONTACT, _SIMILAR: _MATCH, _NEW: _UNFAMILIAR}
_EVIDENCE = {
    "r1": _WITH_CONTACT,
    "r2": {**_WITH_CONTACT, _SIMILAR: replace(_MATCH, inbound_only=True,
                                             reasons=("SIMILAR_VERIFIED", "INBOUND_ONLY"))},
    "r3": {
        **_WITH_CONTACT,
        _CONTACT: replace(_MATCH, exact_verified=True, approved_outgoing_count=1,
                          matched_reference=_SIMILAR, guard_reference=_SIMILAR,
                          reasons=("SIMILAR_VERIFIED", "EXACT_VERIFIED", "PRIOR_APPROVED")),
        _SIMILAR: replace(_MATCH, exact_verified=True, inbound_only=True,
                          reasons=("SIMILAR_VERIFIED", "INBOUND_ONLY", "EXACT_VERIFIED")),
    },
    "r4": dict.fromkeys(_CONFIG.recipients, _NO_REFERENCE),
}
_PARAMS = PolicyConfig(SCHEMA, _CONFIG.dataset, _CONFIG.model, _CONFIG.policy, 0.55,
                       ProfileRule(0.55, 0, 0), ProfileRule(0.55, 0, 0))


class SimulationExecutor:
    """Advance the simulation only after committing its synthetic receipt."""

    def __init__(self, path: Path):
        self._path = path
        with closing(self._connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                execution_id TEXT PRIMARY KEY, nonce INTEGER NOT NULL UNIQUE,
                draft TEXT NOT NULL, tx_hash TEXT NOT NULL, block INTEGER NOT NULL,
                balance_after TEXT NOT NULL
            )""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, timeout=2)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _position(db: sqlite3.Connection) -> tuple[int, int]:
        last = db.execute("SELECT nonce, balance_after FROM receipts ORDER BY nonce DESC LIMIT 1").fetchone()
        if last is None:
            return 1, _INITIAL_BALANCE
        return last["nonce"] + 1, int(last["balance_after"])

    def position(self) -> tuple[int, int]:
        with closing(self._connect()) as db:
            return self._position(db)

    def submit_local(self, draft: Draft, execution_id: str) -> ExecutionResult:
        # Only the wallet service calls this method, after claiming an approval.
        encoded = dump({**asdict(draft), "data": draft.data.hex()})
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT * FROM receipts WHERE execution_id=?", (execution_id,)).fetchone()
            if found:
                if found["draft"] != encoded:
                    raise ValueError("Simulated execution identity conflict")
                return ExecutionResult(execution_id, "CONFIRMED", found["tx_hash"], found["block"])
            nonce, balance = self._position(db)
            cost = draft.value_wei + draft.gas_limit * draft.max_fee_per_gas
            if draft.nonce != nonce or cost > balance:
                raise ValueError("Stale simulated draft")
            block = _FIRST_BLOCK + nonce - 1
            tx_hash = "sim-" + sha256(f"{execution_id}:{encoded}".encode()).hexdigest()
            db.execute("INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?)",
                       (execution_id, nonce, encoded, tx_hash, block, str(balance - cost)))
        return ExecutionResult(execution_id, "CONFIRMED", tx_hash, block)

    def lookup(self, execution_id: str) -> ExecutionResult:
        with closing(self._connect()) as db:
            found = db.execute("SELECT tx_hash, block FROM receipts WHERE execution_id=?",
                               (execution_id,)).fetchone()
        if found is None:
            return ExecutionResult(execution_id, "UNKNOWN")
        return ExecutionResult(execution_id, "CONFIRMED", found["tx_hash"], found["block"])


class _Reader:
    def __init__(self, context: WalletContext, position: Callable[[], tuple[int, int]]):
        self._context = context
        self._position = position

    def next_block(self) -> int:
        nonce, _ = self._position()
        return _FIRST_BLOCK + nonce - 1

    def prepare(self, request: TransferRequest) -> Draft:
        nonce, _ = self._position()
        return Draft(request.chain_id, request.sender, request.recipient, request.value_wei, nonce,
                     _GAS_LIMIT, _MAX_FEE_PER_GAS, _PRIORITY_FEE_PER_GAS)

    def get_context(self, wallet: str, before_block: int) -> WalletContext:
        # Exercise the same fixture evidence even after other simulated transfers.
        return replace(self._context, before_block=before_block)

    def balance_wei(self, wallet: str) -> int:
        _, balance = self._position()
        return balance


class _Detector:
    info = ModelInfo(SCHEMA, _CONFIG.dataset, _CONFIG.model, "dev", FEATURES, _CONFIG.sklearn)

    def normalize_recipient(self, text: str) -> str:
        normalized = text.lower()
        digits = text[2:]
        if (not text.startswith("0x") or not address(normalized)
                or (digits != digits.lower() and digits != digits.upper() and not is_checksum_address(text))):
            raise ValueError("Invalid or incorrectly checksummed address")
        return normalized

    def extract_features(self, candidate: str, context: WalletContext) -> Evidence:
        return _EVIDENCE[context.revision][candidate]

    def score(self, evidence: Evidence) -> RiskAssessment:
        return RiskAssessment(0.10, self.info.model_version)


class _Policy:
    def choose_cutoff(self, context: WalletContext, params: PolicyConfig) -> ThresholdSelection:
        # No fixture contains five distinct approved recipients.
        return ThresholdSelection("sparse", params.global_threshold, params.policy_version)

    def decide(self, assessment: RiskAssessment, selection: ThresholdSelection, evidence: Evidence) -> Decision:
        guard = evidence.verified_match_4_4 and not evidence.exact_verified and evidence.approved_outgoing_count == 0
        status = Status.VERIFY if guard or assessment.score >= selection.threshold else Status.REVIEW
        return Decision(status, evidence.reasons, assessment, selection, guard)


def open_simulation(root: Path, session: str, case_id: str) -> tuple[WalletService, WalletView]:
    recipient, context = _CASES[case_id]
    root.mkdir(parents=True, exist_ok=True)
    wallet_path = root / "simulation-wallet.sqlite3"
    journal_path = root / "simulation-receipts.sqlite3"
    # Recreating one missing half can silently discard an outstanding claim.
    if wallet_path.exists() or journal_path.exists():
        if not wallet_path.is_file() or not journal_path.is_file():
            raise OSError("Incomplete simulation store")
        for path, table in ((wallet_path, "executions"), (journal_path, "receipts")):
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                db.execute(f"SELECT 1 FROM {table} LIMIT 0")
    initialize(wallet_path)
    journal = SimulationExecutor(journal_path)
    wallet = WalletService(wallet_path, "simulation-operator", session, _CONFIG, _Reader(context, journal.position),
                           _Detector(), _Policy(), _PARAMS, journal)
    return wallet, WalletView("SIMULATION", _SENDER, _CHAIN_ID, recipient, wallet.latest, _CONFIG.instance)
