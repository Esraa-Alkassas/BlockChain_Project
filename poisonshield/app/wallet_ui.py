"""Streamlit presentation for the authorized test ETH wallet."""
from __future__ import annotations

from hashlib import sha256

import streamlit as st
from eth_utils import to_checksum_address

from poisonshield.app.view import WalletView
from poisonshield.execution.m4_checks import parse_eth
from poisonshield.execution.m4_wallet import Denied
from poisonshield.shared.contracts import (
    Draft,
    Evidence,
    ExecutionResult,
    ReviewState,
    Status,
    TransferRequest,
    Wallet,
)


_OPEN = {"PENDING", "UNKNOWN"}
_STATE = "m4_wallet"


def _eth(wei: int) -> str:
    whole, fraction = divmod(wei, 10**18)
    return f"{whole}.{fraction:018d}".rstrip("0").rstrip(".")


def _address(address: str, view: WalletView) -> str:
    return to_checksum_address(address) if view.mode == "LOCAL ANVIL" else address.lower()


def _network(view: WalletView) -> str:
    name = "Anvil" if view.mode == "LOCAL ANVIL" else "Simulation"
    return f"{name} · Chain ID {view.chain_id}"


def _show_address(label: str, address: str, view: WalletView) -> None:
    st.markdown(f"**{label}**")
    st.code(_address(address, view), language=None, wrap_lines=True)


def _transfer_details(draft: Draft, view: WalletView) -> None:
    amount, network, fee = st.columns(3)
    amount.markdown(f"**Amount**\n\n{_eth(draft.value_wei)} ETH")
    network.markdown(f"**Network**\n\n{_network(view)}")
    maximum_fee = _eth(draft.gas_limit * draft.max_fee_per_gas)
    fee.markdown(f"**Maximum fee**\n\n{maximum_fee} ETH")
    _show_address("Selected recipient", draft.recipient, view)


def _show_evidence(evidence: Evidence, review: ReviewState, view: WalletView) -> None:
    st.subheader("Recipient comparison")
    reference = evidence.guard_reference or evidence.matched_reference
    if reference:
        same_address = review.draft is not None and review.draft.recipient.lower() == reference.lower()
        verified_contact = evidence.guard_reference is not None or (same_address and evidence.exact_verified)
        label = "Verified contact" if verified_contact else "Comparison reference"
        _show_address(label, reference, view)
        if same_address:
            st.write("The selected recipient matches the full comparison address.")
        elif evidence.guard_reference:
            st.write(
                "The first four and last four digits match this verified contact. "
                "The full addresses differ. Compare the middle digits."
            )
        else:
            st.write(
                f"The comparison reports {evidence.prefix} matching digits at the start "
                f"and {evidence.suffix} at the end. Compare both full addresses."
            )
        if evidence.matched_reference and evidence.matched_reference.lower() != reference.lower():
            _show_address("Additional comparison reference", evidence.matched_reference, view)
    else:
        st.write("No comparison reference is available.")

    count = evidence.approved_outgoing_count
    st.write(f"Approved outgoing transfers to this address · {count}")
    if evidence.inbound_only:
        st.write("You have only received funds from this address.")
    if evidence.exact_verified:
        st.write("The full address matches a verified contact.")


def _blocked_message(reason: str | None) -> str:
    if reason == "EXPIRED":
        return "This review expired. Start another transfer to review a fresh draft."
    if reason in {"NOT_READY", "NOT_FOUND", "CLOSED", "NO_APPROVAL"}:
        return "This review is no longer active. Start another transfer to review a fresh draft."
    return "The wallet stopped before submission because the final checks could not confirm this draft."


def _receipt(wallet: Wallet, view: WalletView, state: dict) -> None:
    result, draft = state["receipt"]
    reference = result.execution_id
    incomplete_confirmation = result.outcome == "CONFIRMED" and (
        not reference or not result.tx_hash or result.block is None
    )
    outcome = "UNKNOWN" if incomplete_confirmation else result.outcome
    st.subheader(f"Transfer status · {outcome}")
    if state.get("recovered_receipt"):
        st.caption("Latest saved transfer for this wallet")
    if view.mode == "SIMULATION":
        st.caption("Simulated transfer activity. Any receipt or transaction hash shown here is fictional.")

    _transfer_details(draft, view)
    if outcome in _OPEN:
        if outcome == "PENDING":
            st.info("The transfer is waiting for a confirmed receipt.")
        else:
            st.warning("Status uncertain. Check this transfer before sending again.")
        if reference:
            st.caption(f"Execution reference ending in {reference[-8:]}")
            if st.button("Check status", key=f"m4_lookup_{sha256(reference.encode()).hexdigest()}"):
                try:
                    updated = wallet.reconcile(reference)
                except Exception:
                    st.error("The wallet could not check this transfer. Try checking again.")
                else:
                    if updated.execution_id == reference and updated.outcome != "BLOCKED":
                        state["receipt"] = (updated, draft)
                        st.rerun()
                    st.error("The wallet could not match a status to this transfer.")
        return

    if result.outcome == "CONFIRMED":
        st.success("Transfer confirmed.")
    elif result.outcome == "FAILED":
        st.error("The receipt reports that the transfer failed.")
    else:
        st.error(_blocked_message(result.reason))
    if result.tx_hash:
        st.markdown("**Transaction hash**")
        st.code(result.tx_hash, language=None, wrap_lines=True)
    if result.block is not None:
        st.write(f"Block {result.block}")
    if st.button("Start another transfer", key="m4_start_another"):
        if reference:
            state["dismissed"] = reference
        state.pop("receipt")
        state.pop("recovered_receipt", None)
        state["amount"] = "0.01"
        state["recipient"] = view.recipient
        st.session_state["m4_composing"] = True
        st.rerun()


def _compose(wallet: Wallet, view: WalletView, state: dict) -> None:
    st.subheader("Compose transfer")
    st.caption(f"{_network(view)} · Native test ETH")
    _show_address("Sender", view.sender, view)
    if notice := state.pop("notice", None):
        st.info(notice)

    form_key = sha256(repr(state["scope"]).encode()).hexdigest()
    with st.form(f"m4_compose_{form_key}"):
        recipient = st.text_input("Recipient address", value=state["recipient"])
        amount = st.text_input(
            "Amount (ETH)", value=state["amount"], help="Enter a positive decimal with up to 18 decimal places."
        )
        submitted = st.form_submit_button("Review transfer", type="primary")
    if not submitted:
        return

    state["recipient"], state["amount"] = recipient, amount
    try:
        value = parse_eth(amount)
    except ValueError:
        st.error("INVALID · Enter a positive decimal ETH amount with up to 18 decimal places.")
        return
    try:
        review = wallet.review(TransferRequest(view.chain_id, view.sender, recipient, value))
    except Exception:
        st.error("UNAVAILABLE · The wallet could not prepare a review. Try again.")
        return

    state["review"] = review
    state.pop("verified", None)
    st.session_state["m4_composing"] = False
    st.rerun()


def _return_to_compose(state: dict, notice: str) -> None:
    state.pop("review", None)
    state.pop("verified", None)
    state["notice"] = notice
    st.session_state["m4_composing"] = True
    st.rerun()


def _review(wallet: Wallet, view: WalletView, state: dict) -> None:
    review: ReviewState = state["review"]
    if "closing" in state:
        st.error("Cancellation unresolved. Sending is disabled. Retry cancellation.")
        if st.button("Retry cancellation", key=f"m4_retry_{review.review_id}"):
            _close_review(wallet, state, review, state["closing"])
        return
    decision = review.decision
    draft = review.draft
    ready = draft is not None and decision.status in (Status.REVIEW, Status.VERIFY)
    review_key = sha256(review.review_id.encode()).hexdigest()
    checked = state.get("verified") == review.review_id

    st.subheader(f"Review transfer · {decision.status.value}")
    if ready and decision.mandatory_verification:
        st.warning(
            "Verify the full recipient address. The verified-contact guard found an unfamiliar "
            "recipient that resembles a different verified contact and requires an independent check."
        )
    elif ready and decision.status == Status.VERIFY:
        st.warning("Verify the full recipient address. The experimental score met or exceeded the policy cutoff.")
    if draft:
        _transfer_details(draft, view)
    if decision.status == Status.INVALID:
        st.error("The request could not be reviewed. Check the full recipient address and amount.")
    elif not ready:
        st.error("The wallet could not assess this transfer. You can edit the request and try again.")
    if review.evidence is not None and ready:
        _show_evidence(review.evidence, review, view)
    if ready and decision.assessment and decision.selection:
        st.subheader("Risk assessment")
        st.write(
            f"Experimental score **{decision.assessment.score:.2f}** · "
            f"Policy cutoff **{decision.selection.threshold:.2f}**"
        )
        st.text(f"Policy {decision.selection.policy_version} · {decision.selection.profile} profile")
        if decision.selection.fallback_reason:
            st.caption("The policy used its global cutoff for this profile.")
        st.caption("A low score cannot establish recipient identity.")
    if ready and decision.status == Status.VERIFY and not checked:
        with st.form(f"m4_verify_{review_key}", clear_on_submit=True):
            st.write("Enter the full address from the test invoice or another trusted source.")
            independent = st.text_input("Independent recipient address")
            verified = st.form_submit_button("Verify address", type="primary")
        if verified:
            try:
                matched = wallet.verify(review.review_id, independent)
            except Exception:
                st.error("The wallet could not verify this address. Try again or cancel the transfer.")
            else:
                if matched:
                    state["verified"] = review.review_id
                    st.rerun()
                _return_to_compose(state, "Transfer canceled. The independent check did not confirm this review.")
    elif ready:
        if checked:
            st.success("Independent address verified. Review the details before approving and sending.")
        with st.form(f"m4_approve_{review_key}"):
            approved = st.form_submit_button("Approve and send", type="primary")
        if approved:
            try:
                approval_id = wallet.approve(review.review_id)
            except Denied as error:
                if error.args == ("ALREADY_CLAIMED",):
                    state["waiting"] = True
                else:
                    reason = error.args[0] if error.args else None
                    state["receipt"] = (ExecutionResult("", "BLOCKED", reason=reason), draft)
            except Exception:
                st.error("The wallet could not approve this transfer. Edit the request or try again.")
                return
            else:
                state["waiting"] = True
                try:
                    result = wallet.execute_once(approval_id)
                except Exception:
                    pass  # A claim may exist. Recover through the read-only view.
                else:
                    state["receipt"] = (result, draft)
                    state.pop("waiting", None)
            state.pop("review")
            state.pop("verified", None)
            st.rerun()

    edit, cancel = st.columns(2)
    editing = edit.button("Edit transfer", key=f"m4_edit_{review_key}")
    canceling = cancel.button("Cancel transfer", key=f"m4_cancel_{review_key}")
    if editing or canceling:
        _close_review(wallet, state, review, editing)


def _close_review(wallet: Wallet, state: dict, review: ReviewState, editing: bool) -> None:
    state["closing"] = editing
    try:
        if review.draft is not None:
            wallet.cancel(review.review_id)
    except Denied as error:
        if error.args == ("ALREADY_CLAIMED",):
            state["waiting"] = True
            state.pop("closing")
            state.pop("review")
            state.pop("verified", None)
        st.rerun()
    except Exception:
        st.rerun()
    state.pop("closing")
    notice = "Review closed. Review your changes before sending." if editing else "Transfer canceled."
    _return_to_compose(state, notice)


def render_wallet(wallet: Wallet, view: WalletView) -> None:
    """Render one wallet for the trusted sender and mode supplied by startup."""
    st.title("PoisonShield Wallet")
    st.badge(view.mode, color="blue" if view.mode == "SIMULATION" else "orange")

    scope = (view.mode, view.chain_id, view.sender, view.instance)
    state = st.session_state.get(_STATE, {})
    if state.get("scope") != scope:
        state = {"scope": scope, "amount": "0.01"}
        st.session_state[_STATE] = state
    if state.get("suggested") != view.recipient:
        state["suggested"] = state["recipient"] = view.recipient

    try:
        latest = view.latest()
    except Exception:
        st.session_state["m4_composing"] = False
        st.error("UNAVAILABLE · The wallet could not check transfer history.")
        if st.button("Check status", key="m4_reload_status"):
            st.rerun()
        return

    if latest and (latest[0].outcome in _OPEN or latest[0].execution_id != state.get("dismissed")):
        previous = state.get("receipt")
        if previous is None or previous[0].execution_id != latest[0].execution_id:
            state["recovered_receipt"] = True
        state["receipt"] = latest
        state.pop("closing", None)
        state.pop("review", None)
        state.pop("verified", None)
        state.pop("waiting", None)

    composing = not any(key in state for key in ("receipt", "review", "waiting"))
    show_fixture_picker = st.session_state.get("m4_composing", True)
    st.session_state["m4_composing"] = composing
    if latest and composing != show_fixture_picker:
        st.rerun()
    if "receipt" in state:
        _receipt(wallet, view, state)
    elif "waiting" in state:
        st.subheader("Transfer status · UNKNOWN")
        st.warning("Status uncertain. Check this transfer before sending again.")
        if st.button("Check status", key="m4_find_transfer"):
            st.rerun()
    elif "review" in state:
        _review(wallet, view, state)
    else:
        _compose(wallet, view, state)
