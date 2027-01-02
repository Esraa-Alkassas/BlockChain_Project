"""Trusted, server-side composition for a future isolated M1/M2/M3 release.

No discovery, remote loads, RPC clients or signing here. Only the team startup
code may construct LocalPeers, after checking provenance of the local artifacts.
"""
from collections.abc import Callable
from dataclasses import dataclass
from importlib.metadata import version
from math import isclose
from pathlib import Path
import re

from poisonshield.app.view import WalletView
from poisonshield.execution.m4_checks import Settings, address, check_release, probability
from poisonshield.execution.m4_wallet import WalletService, initialize
from poisonshield.shared.contracts import (
    ContextProvider, Detector, Draft, Evaluation, ExecutionResult, LocalExecutor,
    Policy, PolicyConfig, Report, TransferRequest, WalletContext,
)

# Never route the kit's fictional sender or any of F1–F6 to an executor.
_FIXTURES = frozenset({
    "0x" + "1" * 40, "0x" + "4" * 40,
    "0xabcd" + "2" * 32 + "7890", "0xabcd" + "3" * 32 + "7890",
})


class LocalUnavailable(RuntimeError):
    """No trustworthy local release is ready. Do not start a simulation instead."""


@dataclass(frozen=True)
class AnvilStatus:
    """M1's live assertions for the actual reader and private executor."""
    endpoint: str
    chain_id: int
    instance: str
    disposable_accounts: frozenset[str]
    unforked: bool
    durable_journal: bool
    pre_sign_revalidation: bool
    receipt_matching: bool


@dataclass(frozen=True)
class LocalPeers:
    settings: Settings
    inspect_anvil: Callable[[], AnvilStatus]
    reader: ContextProvider
    executor: LocalExecutor
    detector: Detector
    policy: Policy
    params: PolicyConfig
    # M2's known input and expected score from the trusted model/check.json.
    check_candidate: str
    check_context: WalletContext
    expected_score: float


def _require_run(cfg: Settings, run: AnvilStatus) -> None:
    endpoint = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", run.endpoint)
    accounts = cfg.recipients | {cfg.sender}
    if not (
        endpoint and int(endpoint[1]) <= 65535 and type(run.chain_id) is int and run.chain_id == 31337
        and cfg.simulation is False and cfg.instance and run.instance == cfg.instance
        and cfg.recipients and cfg.sender not in cfg.recipients
        and all(address(a) for a in accounts) and accounts.isdisjoint(_FIXTURES)
        and accounts <= run.disposable_accounts
        and run.unforked is True and run.durable_journal is True
        and run.pre_sign_revalidation is True and run.receipt_matching is True
    ):
        raise LocalUnavailable("Local node or execution guarantees unavailable")


class _Reader:
    def __init__(self, peers: LocalPeers):
        self._reader = peers.reader
        self._cfg, self._inspect = peers.settings, peers.inspect_anvil

    def next_block(self) -> int:
        _require_run(self._cfg, self._inspect())
        return self._reader.next_block()

    def prepare(self, request: TransferRequest) -> Draft:
        return self._reader.prepare(request)

    def get_context(self, wallet: str, before_block: int) -> WalletContext:
        return self._reader.get_context(wallet, before_block)

    def balance_wei(self, wallet: str) -> int:
        return self._reader.balance_wei(wallet)


class _Executor:
    def __init__(self, peers: LocalPeers):
        self._executor = peers.executor
        self._cfg, self._inspect = peers.settings, peers.inspect_anvil

    def submit_local(self, draft: Draft, execution_id: str) -> ExecutionResult:
        _require_run(self._cfg, self._inspect())
        return self._executor.submit_local(draft, execution_id)

    def lookup(self, execution_id: str) -> ExecutionResult:
        _require_run(self._cfg, self._inspect())
        return self._executor.lookup(execution_id)


def open_local(root: Path, session: str, peers: LocalPeers | None = None
               ) -> tuple[WalletService, WalletView]:
    """Fail closed until trusted launch code supplies an actual release."""
    if peers is None:
        raise LocalUnavailable("M1, M2 and M3 local adapters are not configured")
    try:
        cfg, detector = peers.settings, peers.detector
        _require_run(cfg, peers.inspect_anvil())
        if not all(callable(method) for method in (
            peers.reader.prepare, peers.reader.balance_wei, peers.reader.get_context,
            peers.reader.next_block, peers.executor.submit_local, peers.executor.lookup,
            peers.policy.choose_cutoff, peers.policy.decide,
        )):
            raise LocalUnavailable("Incomplete adapters")
        check_release(cfg, detector.info, peers.params)
        if version("scikit-learn") != cfg.sklearn:
            raise LocalUnavailable("Incompatible model runtime")
        candidate = detector.normalize_recipient(peers.check_candidate)
        evidence = detector.extract_features(candidate, peers.check_context)
        risk = detector.score(evidence)
        if not (risk.model_version == cfg.model and probability(risk.score)
                and probability(peers.expected_score)
                and isclose(risk.score, peers.expected_score, abs_tol=1e-6, rel_tol=0)):
            raise LocalUnavailable("Reference score mismatch")
        root.mkdir(parents=True, exist_ok=True)
        path = root / "anvil.sqlite3"
        initialize(path)
        wallet = WalletService(path, "local-operator", session, cfg, _Reader(peers),
                               detector, peers.policy, peers.params, _Executor(peers))
        return wallet, WalletView("LOCAL ANVIL", cfg.sender, 31337, "", wallet.latest, cfg.instance)
    except Exception:
        raise LocalUnavailable("Local startup checks failed") from None


def render_report(cfg: Settings, run_id: str, report: Report | None,
                  evaluator: Evaluation | None) -> bool:
    """Delegate only a trusted, matching report to M3. False means unavailable."""
    if cfg.simulation or not run_id or report is None or evaluator is None:
        return False
    if (report.run_id, report.dataset_id, report.model_version, report.policy_version) != (
        run_id, cfg.dataset, cfg.model, cfg.policy
    ):
        return False
    try:
        if not all(Path(p).is_file() for p in (report.metrics_csv, report.paired_csv)):
            return False
        evaluator.render_results(report)
        return True
    except Exception:
        return False
