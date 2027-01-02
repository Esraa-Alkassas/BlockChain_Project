"""Persist wallet reviews, consume approvals once, and recover executions by ID."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from poisonshield.shared.contracts import (
    ContextProvider, Decision, Detector, Draft, ExecutionResult, LocalExecutor,
    Policy, PolicyConfig, ReviewState, Status, TransferRequest,
)

from .m4_checks import BadRequest, Settings, dump, inspect_request

_TERMINAL = frozenset({"CONFIRMED", "FAILED"})
_ACTIVE = frozenset({"NEEDS_CHECK", "READY", "APPROVED"})
_STORE_ERROR = "STORAGE_UNAVAILABLE"
# Streamlit rebuilds services on rerun. Keep a deny-only fallback for the
# current process if SQLite cannot even commit the initial revocation.
_pending_cancellations: set[tuple[str, str, str, str]] = set()


class Denied(Exception):
    """A stable reason code for the wallet presenter."""


def _token() -> str:
    return secrets.token_urlsafe(24)


@contextmanager
def _connection(path: str | Path, *, write: bool = False):
    db = sqlite3.connect(path, isolation_level=None, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        if write:
            db.commit()
    finally:
        db.close()


def initialize(path: str | Path) -> None:
    """Initialize the on-disk store before accepting requests."""
    schema = Path(__file__).with_name("m4_schema.sql").read_text(encoding="utf-8")
    with _connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")


def _result(row: sqlite3.Row) -> ExecutionResult:
    return ExecutionResult(row["xid"], row["outcome"], row["tx_hash"], row["block_number"], row["reason"])


def _blocked(reason: str) -> ExecutionResult:
    return ExecutionResult("", "BLOCKED", reason=reason)


def _review_error(rid: str, status: Status, reason: str) -> ReviewState:
    return ReviewState(rid, None, None, Decision(status, (reason,)), None)


class WalletService:
    """Bind the trusted operator, session, instance, and sender at construction."""

    def __init__(self, path: str | Path, owner: str, session: str, cfg: Settings,
                 chain: ContextProvider, detector: Detector, policy: Policy,
                 params: PolicyConfig, executor: LocalExecutor,
                 clock: Callable[[], float] = time.time):
        if not all(type(value) is str and value.strip() for value in (owner, session, cfg.instance)):
            raise ValueError("Missing server identity")
        self._path, self._cfg = path, cfg
        self._scope = (owner, session, cfg.instance)
        self._recovery_scope = (owner, cfg.instance, cfg.sender)
        self._reader, self._detector, self._policy = chain, detector, policy
        self._params, self._executor, self._clock = params, executor, clock

    def _event(self, db, rid, event):
        db.execute("INSERT INTO audit (at_utc, rid, event) VALUES (?, ?, ?)", (self._clock(), rid, event))

    def _state(self, db, rid, state):
        db.execute("UPDATE reviews SET state=? WHERE rid=?", (state, rid))
        self._event(db, rid, state)

    def _row(self, db, key, *, approval=False):
        column = "approval_id" if approval else "rid"
        return db.execute(f"""SELECT * FROM reviews WHERE {column}=?
                              AND owner=? AND session=? AND instance=? AND sender=?""",
                          (key, *self._scope, self._cfg.sender)).fetchone()

    def _inspect(self, rid, request):
        return inspect_request(rid, request, self._cfg, self._reader,
                               self._detector, self._policy, self._params)

    def review(self, request: TransferRequest) -> ReviewState:
        rid = _token()
        try:
            with _connection(self._path, write=True) as db:
                db.execute("""INSERT INTO review_slots VALUES (?, ?, ?, ?)
                              ON CONFLICT (owner, session, instance) DO UPDATE SET latest_rid=excluded.latest_rid""",
                           (*self._scope, rid))
                old = db.execute("""SELECT rid FROM reviews WHERE owner=? AND session=? AND instance=?
                                    AND state IN ('NEEDS_CHECK', 'READY', 'APPROVED')""", self._scope).fetchall()
                for row in old:
                    self._state(db, row["rid"], "CANCELLED")
        except sqlite3.Error:
            return _review_error(rid, Status.UNAVAILABLE, _STORE_ERROR)

        try:
            display, snapshot = self._inspect(rid, request)
        except BadRequest as exc:
            return _review_error(rid, Status.INVALID, str(exc))
        except Exception:
            return _review_error(rid, Status.UNAVAILABLE, "ASSESSMENT_ERROR")

        needs_check = display.decision.status is Status.VERIFY
        phase = "NEEDS_CHECK" if needs_check else "READY"
        try:
            with _connection(self._path, write=True) as db:
                latest = db.execute("""SELECT latest_rid FROM review_slots
                                       WHERE owner=? AND session=? AND instance=?""", self._scope).fetchone()
                if not latest or latest["latest_rid"] != rid:
                    return _review_error(rid, Status.UNAVAILABLE, "SUPERSEDED")
                now = self._clock()
                db.execute("""INSERT INTO reviews (rid, owner, session, instance, sender, state, request_json,
                              snapshot, needs_check, created, expires) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, *self._scope, self._cfg.sender, phase, dump(asdict(request)), snapshot,
                            int(needs_check), now, now + 300))
                self._event(db, rid, phase)
        except sqlite3.Error:
            return _review_error(rid, Status.UNAVAILABLE, _STORE_ERROR)
        return display

    def verify(self, review_id: str, independently_obtained_address: str) -> bool:
        if type(review_id) is not str:
            return False
        checked = None
        if type(independently_obtained_address) is str:
            try:
                checked = self._detector.normalize_recipient(independently_obtained_address)
            except Exception:
                pass
        try:
            with _connection(self._path, write=True) as db:
                row = self._row(db, review_id)
                if not row or row["state"] != "NEEDS_CHECK":
                    return False
                if not row["created"] <= self._clock() < row["expires"]:
                    self._state(db, review_id, "EXPIRED")
                    return False
                recipient = json.loads(row["snapshot"])["review"]["draft"]["recipient"]
                if (type(checked) is not str or checked != recipient
                        or independently_obtained_address.lower() != recipient):
                    self._state(db, review_id, "CANCELLED")
                    return False
                db.execute("UPDATE reviews SET verified_ref=? WHERE rid=?", (_token(), review_id))
                self._state(db, review_id, "READY")
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            raise Denied(_STORE_ERROR) from None
        return True

    def approve(self, review_id: str) -> str:
        if type(review_id) is not str:
            raise Denied("NOT_READY")
        try:
            with _connection(self._path, write=True) as db:
                row = self._row(db, review_id)
                if (not row or row["state"] not in ("READY", "APPROVED")
                        or (*self._scope, review_id) in _pending_cancellations):
                    raise Denied("NOT_READY")
                if not row["created"] <= self._clock() < row["expires"]:
                    self._state(db, review_id, "EXPIRED")
                elif row["state"] == "APPROVED":
                    return row["approval_id"]
                else:
                    approval_id = _token()
                    db.execute("UPDATE reviews SET approval_id=? WHERE rid=?", (approval_id, review_id))
                    self._state(db, review_id, "APPROVED")
                    return approval_id
        except sqlite3.Error:
            raise Denied(_STORE_ERROR) from None
        raise Denied("EXPIRED")

    def cancel(self, review_id: str) -> None:
        if type(review_id) is not str:
            raise Denied("NOT_FOUND")
        key = (*self._scope, review_id)
        try:
            with _connection(self._path, write=True) as db:
                row = self._row(db, review_id)
                if not row:
                    raise Denied("NOT_FOUND")
                if row["state"] == "CLAIMED":
                    raise Denied("ALREADY_CLAIMED")
                # Commit revocation first. A later cancellation/audit failure
                # must not roll the review back to a spendable state.
                if row["state"] in _ACTIVE:
                    self._state(db, review_id, "STALE")
            with _connection(self._path, write=True) as db:
                row = self._row(db, review_id)
                if row and row["state"] == "STALE":
                    self._state(db, review_id, "CANCELLED")
        except sqlite3.Error:
            _pending_cancellations.add(key)
            raise Denied(_STORE_ERROR) from None
        _pending_cancellations.discard(key)

    def _claim(self, approval_id: str) -> tuple[ExecutionResult, Draft | None]:
        with _connection(self._path) as db:
            previous = self._row(db, approval_id, approval=True)
            if not previous:
                return _blocked("NO_APPROVAL"), None
            if previous["state"] == "CLAIMED":
                return self._claimed(db, previous["rid"]), None
            if previous["state"] != "APPROVED":
                return _blocked("CLOSED"), None

        # Reassessment may call peers. The claim transaction starts once they return.
        try:
            current, snapshot = self._inspect(previous["rid"], TransferRequest(**json.loads(previous["request_json"])))
            draft = current.draft
        except Exception:
            draft, snapshot = None, None

        with _connection(self._path, write=True) as db:
            row = self._row(db, approval_id, approval=True)
            if not row:
                return _blocked("NO_APPROVAL"), None
            rid = row["rid"]
            if row["state"] == "CLAIMED":
                return self._claimed(db, rid), None
            if row["state"] != "APPROVED" or (*self._scope, rid) in _pending_cancellations:
                return _blocked("CLOSED"), None
            now = self._clock()
            if not row["created"] <= now < row["expires"]:
                self._state(db, rid, "EXPIRED")
                return _blocked("EXPIRED"), None
            if (draft is None or snapshot != row["snapshot"] or rid != previous["rid"]
                    or (row["needs_check"] and not row["verified_ref"])
                    or row["verified_ref"] != previous["verified_ref"]):
                self._state(db, rid, "STALE")
                return _blocked("REVIEW_REQUIRED"), None

            xid = _token()
            claim = db.execute("""INSERT INTO executions (xid, rid, instance, chain_id, sender, nonce, outcome,
                                  reason, created, updated) VALUES (?, ?, ?, ?, ?, ?, 'UNKNOWN', 'CLAIMED', ?, ?)
                                  ON CONFLICT DO NOTHING""",
                               (xid, rid, self._cfg.instance, draft.chain_id, draft.sender, str(draft.nonce), now, now))
            if claim.rowcount != 1:
                self._state(db, rid, "STALE")
                return _blocked("EXECUTION_CONFLICT"), None
            self._state(db, rid, "CLAIMED")
        return ExecutionResult(xid, "UNKNOWN", reason="CLAIMED"), draft

    def _claimed(self, db, review_id):
        row = db.execute("SELECT * FROM executions WHERE rid=?", (review_id,)).fetchone()
        return _result(row) if row else _blocked(_STORE_ERROR)

    def execute_once(self, approval_id: str) -> ExecutionResult:
        if type(approval_id) is not str:
            return _blocked("NO_APPROVAL")
        try:
            attempt, draft = self._claim(approval_id)
        except sqlite3.Error:
            return _blocked(_STORE_ERROR)
        if draft is None:
            return attempt

        # The committed claim leaves this caller as the only dispatcher.
        xid = attempt.execution_id
        try:
            reply = self._executor.submit_local(draft, xid)
        except Exception:
            reply = None
        return self._record(xid, reply)

    def _owned(self, db, xid):
        return db.execute("""SELECT e.* FROM executions e JOIN reviews r ON e.rid=r.rid
                             WHERE e.xid=? AND r.owner=? AND e.instance=? AND e.sender=?""",
                          (xid, *self._recovery_scope)).fetchone()

    def _record(self, xid, reply):
        try:
            with _connection(self._path, write=True) as db:
                existing = self._owned(db, xid)
                if not existing:
                    return _blocked("NOT_FOUND")
                if existing["outcome"] in _TERMINAL:
                    return _result(existing)

                # M1 verifies the actual transaction and receipt. Here we check its reply
                # against the persisted execution identity and any previously known hash.
                outcome, tx_hash = "UNKNOWN", existing["tx_hash"]
                if (type(reply) is ExecutionResult and type(reply.execution_id) is str and reply.execution_id == xid
                        and type(reply.outcome) is str and reply.outcome in ("PENDING", "UNKNOWN", "CONFIRMED", "FAILED")):
                    supplied_hash = reply.tx_hash
                    if supplied_hash is None:
                        outcome = reply.outcome
                    elif self._valid_hash(supplied_hash):
                        if not self._cfg.simulation:
                            supplied_hash = supplied_hash.lower()
                        if tx_hash is None or tx_hash == supplied_hash:
                            tx_hash = supplied_hash
                            outcome = reply.outcome
                    if outcome in _TERMINAL and (supplied_hash is None or type(reply.block) is not int
                                                 or not 0 <= reply.block < 2**63):
                        outcome = "UNKNOWN"
                block = reply.block if outcome in _TERMINAL else None
                reason = None if outcome in _TERMINAL else "LOOKUP_REQUIRED"
                db.execute("""UPDATE executions SET outcome=?, tx_hash=?, block_number=?, reason=?, updated=?
                              WHERE xid=?""", (outcome, tx_hash, block, reason, self._clock(), xid))
                self._event(db, existing["rid"], outcome)
                return ExecutionResult(xid, outcome, tx_hash, block, reason)
        except sqlite3.Error:
            return ExecutionResult(xid, "UNKNOWN", reason=_STORE_ERROR)

    def _valid_hash(self, tx_hash: object) -> bool:
        if type(tx_hash) is not str:
            return False
        if self._cfg.simulation:
            return bool(tx_hash.strip()) and tx_hash.isprintable()
        return bool(re.fullmatch(r"0x[0-9a-fA-F]{64}", tx_hash))

    def reconcile(self, execution_id: str) -> ExecutionResult:
        if type(execution_id) is not str:
            return _blocked("NOT_FOUND")
        try:
            with _connection(self._path) as db:
                existing = self._owned(db, execution_id)
                if not existing:
                    return _blocked("NOT_FOUND")
                if existing["outcome"] in _TERMINAL:
                    return _result(existing)
        except sqlite3.Error:
            return _blocked(_STORE_ERROR)
        try:
            reply = self._executor.lookup(execution_id)
        except Exception:
            reply = None
        return self._record(execution_id, reply)

    def latest(self) -> tuple[ExecutionResult, Draft] | None:
        """Read the latest claimed attempt for this operator and sender across sessions."""
        try:
            with _connection(self._path) as db:
                row = db.execute("""SELECT e.*, r.snapshot FROM executions e JOIN reviews r ON e.rid=r.rid
                                    WHERE r.owner=? AND e.instance=? AND e.sender=?
                                    ORDER BY e.rowid DESC LIMIT 1""", self._recovery_scope).fetchone()
            if row is None:
                return None
            draft = json.loads(row["snapshot"])["review"]["draft"]
            if draft["data"] != "0x":
                raise ValueError(_STORE_ERROR)
            return _result(row), Draft(**{**draft, "data": b""})
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            raise Denied(_STORE_ERROR) from None
