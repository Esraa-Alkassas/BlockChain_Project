"""Read-only data supplied by trusted startup code to the Streamlit wallet."""
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from poisonshield.shared.contracts import Draft, ExecutionResult


@dataclass(frozen=True)
class WalletView:
    mode: Literal["SIMULATION", "LOCAL ANVIL"]
    sender: str
    chain_id: int
    recipient: str
    latest: Callable[[], tuple[ExecutionResult, Draft] | None]
    instance: str
