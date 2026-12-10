"""Classify deposit preflight refusals and guard reverts without a chain.

The fork test in ``tests/guard/test_guard_deposit_admission.py`` covers the
real ``validateCall()`` path. These tests pin the two tables a consumer relies
on to turn adapter exceptions and guard reverts into decisions, and check that
those tables still match the code they summarise.
"""

import re
from pathlib import Path

import pytest
from eth_abi import encode as abi_encode
from web3.exceptions import ContractLogicError

from eth_defi.erc_4626.vault_protocol.t3tris.deposit_redeem import T3TRIS_OPEN_MODE_UNSUPPORTED, T3TRIS_REQUEST_IN_PROGRESS
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.deposit_admission import (
    DEPOSIT_PREFLIGHT_REFUSALS,
    GUARD_DEPOSIT_DENIAL_REASONS,
    SOLIDITY_ERROR_SELECTOR,
    DepositRefusalKind,
    classify_deposit_preflight_failure,
    extract_guard_revert_reason,
)
from eth_defi.vault.deposit_redeem import VaultFlowUnavailable, VaultRequestInvariantViolation, WhitelistingRequired
from eth_defi.vault.exception import UnsupportedVaultProtocol, UnsupportedVaultVersion

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "eth_defi"
GUARD_SOURCES = [
    Path(__file__).resolve().parents[2] / "contracts" / "guard" / "src" / "GuardV0Base.sol",
    Path(__file__).resolve().parents[2] / "contracts" / "guard" / "src" / "lib" / "ERC4626Lib.sol",
]

#: Codes raised only for redemptions, claims or reconciliation. They are not
#: deposit refusals and are deliberately absent from the deposit mapping.
NON_DEPOSIT_PREFLIGHT_CODES = {
    "zero_payout",
    "whitelisting-needed",
}


def _deposit_failure(preflight_result: str | None) -> VaultFlowUnavailable:
    """Build the structured refusal an adapter raises during a deposit preflight."""
    return VaultFlowUnavailable(
        "refused",
        protocol="Example",
        vault_address="0x0000000000000000000000000000000000000001",
        caller="0x0000000000000000000000000000000000000002",
        direction="deposit",
        phase="preflight",
        preflight_result=preflight_result,
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (WhitelistingRequired("Depositor 0x2 is not whitelisted for vault 0x1 on chain 1"), (DepositRefusalKind.whitelisting_required, False)),
        (_deposit_failure("deposit_paused"), (DepositRefusalKind.paused, False)),
        (_deposit_failure("deposit_closed"), (DepositRefusalKind.closed, False)),
        (_deposit_failure("deposit_capacity_limited"), (DepositRefusalKind.capacity_limited, True)),
        (_deposit_failure("below_minimum"), (DepositRefusalKind.below_minimum, True)),
        (_deposit_failure("deposit_admission_rejected"), (DepositRefusalKind.admission_rejected, False)),
        (VaultRequestInvariantViolation("request_reconciliation_required", preflight_result="request_reconciliation_required"), (DepositRefusalKind.request_pending, False)),
        (_deposit_failure("unsupported_implementation"), (DepositRefusalKind.unsupported, False)),
        (UnsupportedVaultProtocol("data-only protocol"), (DepositRefusalKind.unsupported, False)),
        (UnsupportedVaultVersion("unreviewed implementation"), (DepositRefusalKind.unsupported, False)),
        (_deposit_failure("deposit_unavailable"), (DepositRefusalKind.unavailable, False)),
        # An adapter refusal without a stable code must still refuse at execution.
        (_deposit_failure(None), (DepositRefusalKind.unavailable, False)),
        (ContractLogicError("execution reverted", data="0x"), (DepositRefusalKind.unknown, False)),
        (TimeoutError("read timed out"), (DepositRefusalKind.unknown, False)),
    ],
    ids=lambda value: value[0].value if isinstance(value, tuple) else type(value).__name__,
)
def test_classify_deposit_preflight_failure(error: BaseException, expected: tuple[DepositRefusalKind, bool]) -> None:
    """Map each adapter refusal shape to its kind and amount dependence."""
    assert classify_deposit_preflight_failure(error) == expected


def test_every_deposit_preflight_code_is_mapped() -> None:
    """A new adapter code must not fall through to the generic refusal unnoticed.

    Scans adapter sources for literal ``preflight_result`` codes. The T3tris
    helper takes its code as the fourth positional argument, so its deposit
    calls are scanned separately. Redemption codes are excluded by prefix;
    anything else must appear in :py:data:`DEPOSIT_PREFLIGHT_REFUSALS`.
    """
    literal = re.compile(r'preflight_result="([a-z_\-]+)"')
    conditional = re.compile(r'preflight_result="[a-z_]+" if [^\n]+ else "([a-z_]+)"')
    codes = set()
    for path in PACKAGE_ROOT.rglob("*.py"):
        source = path.read_text()
        for pattern in (literal, conditional):
            codes.update(pattern.findall(source))
    t3tris_source = (PACKAGE_ROOT / "erc_4626" / "vault_protocol" / "t3tris" / "deposit_redeem.py").read_text()
    codes.update(re.findall(r'_unavailable\([^\n]*"deposit",\s*"([a-z_]+)"\)', t3tris_source))
    codes.update({T3TRIS_OPEN_MODE_UNSUPPORTED, T3TRIS_REQUEST_IN_PROGRESS})
    deposit_codes = {code for code in codes if not code.startswith("redemption_") and code not in NON_DEPOSIT_PREFLIGHT_CODES}
    assert "deposit_closed" in deposit_codes
    assert deposit_codes - set(DEPOSIT_PREFLIGHT_REFUSALS) == set()


def test_guard_denial_reasons_exist_in_guard_sources() -> None:
    """Every recognised denial must still be a revert string in the guard contracts."""
    source = "\n".join(path.read_text() for path in GUARD_SOURCES)
    missing = {reason for reason in GUARD_DEPOSIT_DENIAL_REASONS if f'"{reason}"' not in source}
    assert missing == set()


def _error_string_revert(reason: str) -> str:
    """Encode a Solidity ``Error(string)`` payload as a hex string."""
    return "0x" + (bytes(SOLIDITY_ERROR_SELECTOR) + abi_encode(["string"], [reason])).hex()


def test_extract_guard_revert_reason_from_provider_shapes() -> None:
    """Read the reason from revert data, then from the node message, and reject anything else."""
    # web3.py's own error carries the ABI-encoded reason.
    assert extract_guard_revert_reason(ContractLogicError("execution reverted: Approve address not allowed", data=_error_string_revert("Approve address not allowed"))) == "Approve address not allowed"
    # The fallback provider wraps the node response; only the message is reliable.
    wrapped = ExtraValueError({"code": 3, "message": "execution reverted: Target not allowed"})
    assert extract_guard_revert_reason(wrapped) == "Target not allowed"
    # A revert from the target or an unrelated guard branch is not a deposit denial.
    assert extract_guard_revert_reason(ContractLogicError("execution reverted: Cooldown active", data=_error_string_revert("Cooldown active"))) is None
    assert extract_guard_revert_reason(ContractLogicError("execution reverted", data="0x")) is None
    # A substring of a longer reason must not match.
    assert extract_guard_revert_reason(ValueError("execution reverted: Target not allowed for now")) is None
