"""Read server configuration and open only the requested wallet mode."""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
from typing import TYPE_CHECKING

from poisonshield.app.view import WalletView
from poisonshield.shared.contracts import Wallet

if TYPE_CHECKING:
    from poisonshield.app.local import LocalPeers


class StartupUnavailable(RuntimeError):
    """The configured wallet could not be opened."""


def server_config() -> tuple[str, Path]:
    return (os.environ.get("POISONSHIELD_MODE", "SIMULATION"),
            Path(os.environ.get("POISONSHIELD_HOME", "artifacts/m4")))


def open_wallet(mode: str, root: Path, session: str, case_id: str = "F3",
                peers: LocalPeers | None = None) -> tuple[Wallet, WalletView]:
    if mode == "SIMULATION":
        from poisonshield.app.simulation import open_simulation

        try:
            return open_simulation(root, session, case_id)
        except (OSError, sqlite3.Error) as error:
            raise StartupUnavailable("The simulation store is unavailable.") from error
    if mode == "LOCAL ANVIL":
        from poisonshield.app.local import LocalUnavailable, open_local

        try:
            return open_local(root, session, peers)
        except LocalUnavailable as error:
            raise StartupUnavailable(str(error)) from error
    raise StartupUnavailable("The server wallet mode is invalid.")
