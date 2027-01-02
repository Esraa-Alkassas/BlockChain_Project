"""Streamlit entry point for a single trusted local operator."""
from __future__ import annotations

from secrets import token_urlsafe
from typing import TYPE_CHECKING

import streamlit as st

from poisonshield.app.bootstrap import StartupUnavailable, open_wallet, server_config
from poisonshield.app.wallet_ui import render_wallet

if TYPE_CHECKING:
    from poisonshield.app.local import LocalPeers
    from poisonshield.shared.contracts import Evaluation, Report


_SCENARIOS = {
    "F1": "Known contact with a prior approved transfer.",
    "F2": "New address with an available history.",
    "F3": "Unfamiliar address that resembles a verified contact.",
    "F4": "Same history as F3 with the exact address verified.",
    "F5": "New address with an empty history.",
    "F6": "History unavailable.",
}


def _simulation_case() -> str:
    from poisonshield.app.simulation import CASE_IDS

    scenario = st.session_state.get("m4_scenario", "F3")
    if st.session_state.get("m4_composing", True):
        scenario = st.sidebar.selectbox("Scenario", CASE_IDS, index=CASE_IDS.index(scenario), key="m4_scenario_picker")
        st.session_state["m4_scenario"] = scenario
    else:
        st.sidebar.caption(f"Scenario {scenario}")
    st.sidebar.caption(_SCENARIOS[scenario])
    st.sidebar.caption("Transfers use fictional test ETH.")
    return scenario


def main(*, peers: LocalPeers | None = None, run_id: str = "", report: Report | None = None,
         evaluator: Evaluation | None = None) -> None:
    st.set_page_config(page_title="PoisonShield Wallet")
    mode, root = server_config()
    if "m4_session" not in st.session_state:
        st.session_state["m4_session"] = token_urlsafe(24)

    case_id = _simulation_case() if mode == "SIMULATION" else "F3"
    try:
        wallet, view = open_wallet(mode, root, st.session_state["m4_session"], case_id, peers)
    except StartupUnavailable as error:
        st.title("PoisonShield Wallet")
        st.badge(mode if mode in {"SIMULATION", "LOCAL ANVIL"} else "UNAVAILABLE")
        st.error(f"UNAVAILABLE · {error}")
        if mode == "LOCAL ANVIL":
            st.info("Evaluation results unavailable.")
        return

    render_wallet(wallet, view)
    if mode == "LOCAL ANVIL" and peers is not None:
        from poisonshield.app.local import render_report

        if not render_report(peers.settings, run_id, report, evaluator):
            st.info("Evaluation results unavailable.")


if __name__ == "__main__":
    main()
