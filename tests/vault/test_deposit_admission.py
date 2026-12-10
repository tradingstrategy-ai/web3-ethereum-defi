"""State and read typed deposit acceptance, and classify guard reverts, without a chain.

The fork test in ``tests/guard/test_guard_deposit_admission.py`` covers the
real ``validateCall()`` path. These tests pin how a deposit manager states a
refusal, how a consumer reads it back as a value, and that the guard reason
table still matches the contract sources.
"""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_abi import encode as abi_encode
from web3.exceptions import ContractLogicError

from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.deposit_admission import (
    GUARD_DEPOSIT_DENIAL_REASONS,
    SOLIDITY_ERROR_SELECTOR,
    extract_guard_revert_reason,
)
from eth_defi.vault.deposit_redeem import (
    DepositAcceptance,
    DepositAcceptanceStatus,
    VaultDepositManager,
    VaultFlowUnavailable,
    WhitelistingRequired,
    classify_deposit_refusal,
    create_deposit_refusal,
)
from eth_defi.vault.exception import UnsupportedVaultProtocol, UnsupportedVaultVersion

GUARD_SOURCES = [
    Path(__file__).resolve().parents[2] / "contracts" / "guard" / "src" / "GuardV0Base.sol",
    Path(__file__).resolve().parents[2] / "contracts" / "guard" / "src" / "lib" / "ERC4626Lib.sol",
]

VAULT = SimpleNamespace(address="0x0000000000000000000000000000000000000001", chain_id=1, get_protocol_name=lambda: "Example")
OWNER = "0x0000000000000000000000000000000000000002"


def test_deposit_refusal_states_its_acceptance_and_keeps_the_legacy_code() -> None:
    """One helper builds every refusal: typed status, shared context, legacy string."""
    error = create_deposit_refusal(VAULT, DepositAcceptanceStatus.paused, "Deposits are paused", OWNER, detail="deposit_paused", available_raw_amount=0)

    assert type(error) is VaultFlowUnavailable
    assert error.deposit_acceptance == DepositAcceptance(DepositAcceptanceStatus.paused, "deposit_paused")
    assert (error.protocol, error.vault_address, error.caller, error.direction, error.phase) == ("Example", VAULT.address, OWNER, "deposit", "preflight")
    # Consumers that still read the legacy string see the same value as before.
    assert error.preflight_result == "deposit_paused"
    assert error.available_raw_amount == 0

    # An allow-list refusal keeps its dedicated exception type.
    denied = create_deposit_refusal(VAULT, DepositAcceptanceStatus.whitelisting_required, "Not whitelisted", OWNER, protocol="Lagoon")
    assert isinstance(denied, WhitelistingRequired)
    assert denied.protocol == "Lagoon"
    assert denied.deposit_acceptance.status is DepositAcceptanceStatus.whitelisting_required


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (create_deposit_refusal(VAULT, DepositAcceptanceStatus.capacity_limited, "Too much", OWNER, detail="deposit_capacity_limited"), DepositAcceptance(DepositAcceptanceStatus.capacity_limited, "deposit_capacity_limited")),
        # Built directly, without the helper.
        (WhitelistingRequired("Depositor is not whitelisted", direction="deposit"), DepositAcceptance(DepositAcceptanceStatus.whitelisting_required)),
        (UnsupportedVaultProtocol("data-only protocol"), DepositAcceptance(DepositAcceptanceStatus.unsupported)),
        (UnsupportedVaultVersion("unreviewed implementation"), DepositAcceptance(DepositAcceptanceStatus.unsupported)),
        # A refusal that states no acceptance still refuses; its string is kept as detail only.
        (VaultFlowUnavailable("refused", direction="deposit", preflight_result="some_new_code"), DepositAcceptance(DepositAcceptanceStatus.unavailable, "some_new_code")),
        (ContractLogicError("execution reverted", data="0x"), DepositAcceptance(DepositAcceptanceStatus.unknown)),
        (TimeoutError("read timed out"), DepositAcceptance(DepositAcceptanceStatus.unknown)),
    ],
    ids=["stated", "whitelist_direct", "unsupported_protocol", "unsupported_version", "unstated", "revert", "timeout"],
)
def test_classify_deposit_refusal(error: BaseException, expected: DepositAcceptance) -> None:
    """Read the stated acceptance; fall back by exception type only."""
    assert classify_deposit_refusal(error) == expected


def test_a_redemption_whitelist_denial_states_no_deposit_acceptance() -> None:
    """``WhitelistingRequired`` is also raised for exits; those are not deposit answers."""
    assert WhitelistingRequired("Owner cannot redeem", direction="redeem").deposit_acceptance is None


def test_amount_dependent_statuses() -> None:
    """Only capacity, minimum and balance answers can change with the amount."""
    dependent = {status for status in DepositAcceptanceStatus if status.amount_dependent}
    assert dependent == {DepositAcceptanceStatus.capacity_limited, DepositAcceptanceStatus.below_minimum, DepositAcceptanceStatus.insufficient_balance}


class _StubManager(VaultDepositManager):
    """Deposit manager whose preflight outcome the test controls."""

    def __init__(self, outcome: BaseException | None) -> None:
        self.vault = VAULT
        self.outcome = outcome
        self.calls: list[dict] = []

    def create_deposit_request(self, **kwargs: object) -> None:
        self.calls.append(kwargs)
        if self.outcome is not None:
            raise self.outcome


_StubManager.__abstractmethods__ = frozenset()


def test_fetch_deposit_acceptance_returns_a_value() -> None:
    """The manager answers as a value, running the preflight execution runs."""
    accepted = _StubManager(None)
    assert accepted.fetch_deposit_acceptance(OWNER, Decimal(10)) == DepositAcceptance(DepositAcceptanceStatus.accepted)
    # Capacity and closure checks keep their defaults; only the owner's balance is not required.
    assert accepted.calls == [{"owner": OWNER, "amount": Decimal(10), "check_enough_token": False}]

    paused = _StubManager(None)
    paused.outcome = paused.refuse_deposit(DepositAcceptanceStatus.paused, "Deposits are paused", OWNER, detail="deposit_paused")
    answer = paused.fetch_deposit_acceptance(OWNER, Decimal(10))
    assert (answer.accepted, answer.status, answer.detail) == (False, DepositAcceptanceStatus.paused, "deposit_paused")

    # A failed read is not an answer and still raises.
    with pytest.raises(TimeoutError):
        _StubManager(TimeoutError("read timed out")).fetch_deposit_acceptance(OWNER, Decimal(10))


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
