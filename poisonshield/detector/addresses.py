"""Step 1. Turn text into one canonical address, or refuse it."""
import re

from eth_utils import is_checksum_address

_HEX40 = re.compile(r"0x[0-9a-fA-F]{40}")
_CANONICAL = re.compile(r"0x[0-9a-f]{40}")


def is_canonical(address) -> bool:
    """True for a non-zero, lower-case address: the only form compared internally."""
    return (isinstance(address, str) and bool(_CANONICAL.fullmatch(address))
            and int(address, 16) != 0)


def normalize_recipient(text: str) -> str:
    """Validate what the user typed, then return the lower-case form.

    The checksum lives in the letter casing (ERC-55), so it must be checked
    BEFORE lower-casing. All-lower and all-upper text carries no checksum.
    """
    if not isinstance(text, str) or not _HEX40.fullmatch(text):
        raise ValueError("BAD_ADDRESS")
    digits = text[2:]
    mixed_case = digits != digits.lower() and digits != digits.upper()
    if mixed_case and not is_checksum_address(text):
        raise ValueError("BAD_CHECKSUM")
    canonical = text.lower()
    if not is_canonical(canonical):
        raise ValueError("ZERO_ADDRESS")
    return canonical
