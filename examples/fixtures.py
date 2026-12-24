"""Fictional, offline interface cases. Never pass any fixture to a signer."""
from dataclasses import dataclass, replace
from poisonshield.shared.contracts import Draft, Event, WalletContext

SENDER = "0x" + "1" * 40
CONTACT = "0xabcd" + "2" * 32 + "7890"
SIMILAR = "0xabcd" + "3" * 32 + "7890"
NEW = "0x" + "4" * 40
BASE = Draft(31337, SENDER, CONTACT, 10**16, 1, 21000, 2_000_000_000, 1_000_000_000)
PAID = Event("fixture-1", 5, SENDER, CONTACT, 10**16, True, True, "fixture")
INBOUND = Event("fixture-2", 8, SIMILAR, SENDER, 1, True, False, "fixture")
KNOWN = WalletContext(SENDER, 31337, 10, (CONTACT,), (PAID,), True, "r1")


@dataclass(frozen=True)
class Case:
    case_id: str
    draft: Draft
    context: WalletContext


CASES = (
    Case("F1", BASE, KNOWN),
    Case("F2", replace(BASE, recipient=NEW), KNOWN),
    Case("F3", replace(BASE, recipient=SIMILAR),
         replace(KNOWN, events=(PAID, INBOUND), revision="r2")),
    Case("F4", replace(BASE, recipient=SIMILAR),
         replace(KNOWN, verified_contacts=(CONTACT, SIMILAR), events=(PAID, INBOUND), revision="r3")),
    Case("F5", replace(BASE, recipient=NEW),
         replace(KNOWN, verified_contacts=(), events=(), revision="r4")),
    Case("F6", replace(BASE, recipient=NEW),
         replace(KNOWN, verified_contacts=(), events=(), available=False, revision="r5")),
)
