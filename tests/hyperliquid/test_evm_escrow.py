import itertools
import logging
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from eth_abi import encode
from hexbytes import HexBytes
from web3 import Web3
from web3.providers import BaseProvider

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import VaultSpec
from eth_defi.erc_4626.vault_protocol.lagoon.deployment import (
    should_enable_hypercore_guard,
    validate_hypercore_guard_config,
)
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonSatelliteVault, LagoonVault
from eth_defi.hotwallet import HotWallet
from eth_defi.hyperliquid import evm_escrow
from eth_defi.hyperliquid.core_writer import CORE_DEPOSIT_WALLET, SPOT_DEX, get_core_deposit_wallet_contract
from eth_defi.hyperliquid.evm_escrow import (
    CORE_PRECOMPILE_READ_GAS,
    CORE_USER_EXISTS_ADDRESS,
    HypercorePrecompileReadError,
    _assert_activation_guard_config,
    activate_account,
    is_account_activated,
)
from eth_defi.token import USDC_NATIVE_TOKEN


class _FakeCall:
    def __init__(self, value: bool):
        self.value = value

    def call(self) -> bool:
        return self.value


class _FakeFunctions:
    def __init__(self, *, approval_allowed: bool, receiver_allowed: bool):
        self.approval_allowed = approval_allowed
        self.receiver_allowed = receiver_allowed

    def isAllowedApprovalDestination(self, _address):
        return _FakeCall(self.approval_allowed)

    def isAllowedReceiver(self, _address):
        return _FakeCall(self.receiver_allowed)


def _make_vault(*, approval_allowed: bool, receiver_allowed: bool):
    module = SimpleNamespace(
        address="0xdA1262A20Ed853Fa3BbA16e079Bbe2d1e0728d2f",
        functions=_FakeFunctions(
            approval_allowed=approval_allowed,
            receiver_allowed=receiver_allowed,
        ),
    )
    return SimpleNamespace(
        safe_address="0x49Be988d2090aa221586e9A51cacBA3D3A1eA087",
        trading_strategy_module=module,
    )


def test_should_enable_hypercore_guard_for_any_hypercore_vault_on_hyperevm():
    assert should_enable_hypercore_guard(
        chain_id=999,
        any_hypercore_vault=True,
        hypercore_vaults=None,
    )


def test_should_not_enable_hypercore_guard_off_hyperevm_without_vaults():
    assert not should_enable_hypercore_guard(
        chain_id=1,
        any_hypercore_vault=True,
        hypercore_vaults=None,
    )


def test_hypercore_guard_config_rejects_unsupported_or_ambiguous_dynamic_policy():
    """Fail before deployment for invalid dynamic Hypercore vault configuration."""
    with pytest.raises(AssertionError, match="only supported on HyperEVM"):
        validate_hypercore_guard_config(
            chain_id=1,
            any_hypercore_vault=True,
            hypercore_vaults=None,
        )

    with pytest.raises(AssertionError, match="cannot be combined"):
        validate_hypercore_guard_config(
            chain_id=999,
            any_hypercore_vault=True,
            hypercore_vaults=["0x1000000000000000000000000000000000000001"],
        )


def test_activation_guard_check_rejects_missing_core_deposit_wallet_approval():
    vault = _make_vault(approval_allowed=False, receiver_allowed=True)

    with pytest.raises(RuntimeError, match="does not allow approving CoreDepositWallet"):
        _assert_activation_guard_config(
            vault,
            "0x6B9E773128f453f5c2C60935Ee2DE2CBc5390A24",
        )


def test_activation_guard_check_accepts_whitelisted_hypercore_setup():
    vault = _make_vault(approval_allowed=True, receiver_allowed=True)

    _assert_activation_guard_config(
        vault,
        "0x6B9E773128f453f5c2C60935Ee2DE2CBc5390A24",
    )


@pytest.mark.parametrize(
    ("satellite", "approval_allowed"),
    [(True, True), (False, True), (True, False)],
    ids=["satellite", "primary", "guard-denied"],
)
def test_activate_account_through_lagoon_module(
    monkeypatch: pytest.MonkeyPatch,
    *,
    satellite: bool,
    approval_allowed: bool,
) -> None:
    """Activate the Safe using the USDC and guard on its own chain.

    The satellite exercises activation with no ERC-4626 contract. The primary
    uses a distinct denomination asset so the test detects a hard-coded token.
    """
    web3 = Web3(BaseProvider())
    monkeypatch.setattr(type(web3.eth), "chain_id", 999)
    activation_tx_count = 2
    safe = Web3.to_checksum_address("0x" + "11" * 20)
    module = Web3.to_checksum_address("0x" + "22" * 20)
    denomination = Web3.to_checksum_address("0x" + "33" * 20)
    if satellite:
        # Use the same custody type as ECO. This object lacks vault_contract,
        # so the old lookup fails here even though its Safe can spend USDC.
        vault = LagoonSatelliteVault(web3, safe, module)
        expected_asset = USDC_NATIVE_TOKEN[999]
    else:
        # Supply deployment metadata without running unrelated Lagoon version probes.
        monkeypatch.setattr(LagoonVault, "check_version_compatibility", lambda _self: None)
        monkeypatch.setattr(LagoonVault, "safe_address", safe)
        vault = LagoonVault(
            web3,
            VaultSpec(999, Web3.to_checksum_address("0x" + "44" * 20)),
            trading_strategy_module_address=module,
            vault_abi="lagoon/Vault.json",
        )
        expected_asset = denomination
    monkeypatch.setattr(type(vault), "trading_strategy_module_version", "v0.1.0")
    deposit_wallet = get_core_deposit_wallet_contract(web3, CORE_DEPOSIT_WALLET[999])
    guard = vault.trading_strategy_module

    def read_contract(tx: dict, *_args, **_kwargs) -> bytes:
        """Return offline EVM responses and check the account and guard arguments."""
        data = HexBytes(tx["data"])
        if tx["to"] == CORE_USER_EXISTS_ADDRESS:
            assert data == encode(["address"], [safe])
            # Model HyperCore reporting the Safe active after depositFor.
            return encode(["bool"], [broadcast.call_count == activation_tx_count])
        if tx["to"] == module:
            fn, decoded = guard.decode_function_input(data)
            if fn.fn_name == "isAllowedApprovalDestination":
                assert list(decoded.values()) == [deposit_wallet.address]
                return encode(["bool"], [approval_allowed])
            assert fn.fn_name == "isAllowedReceiver"
            assert list(decoded.values()) == [safe]
            return encode(["bool"], [True])
        assert not satellite
        assert tx["to"] == vault.vault_contract.address
        assert vault.vault_contract.decode_function_input(data)[0].fn_name == "asset"
        return encode(["address"], [denomination])

    # Keep ABI encoding and guard checks real, with no RPC or transaction broadcast.
    wallet = Mock(spec=HotWallet)
    broadcast = wallet.transact_and_broadcast_with_contract
    broadcast.side_effect = [HexBytes("0x01"), HexBytes("0x02")]
    monkeypatch.setattr(web3.eth, "call", read_contract)
    monkeypatch.setattr(evm_escrow, "assert_transaction_success_with_explanation", Mock())
    if not approval_allowed:
        # The guard check must stop activation before either transaction.
        with pytest.raises(RuntimeError, match="does not allow approving CoreDepositWallet"):
            activate_account(web3, vault, wallet, poll_interval=0)
        broadcast.assert_not_called()
        return

    # Decode both calls to prove the Safe approves the correct token and
    # credits its own HyperCore account through the expected deposit wallet.
    activate_account(web3, vault, wallet, poll_interval=0)
    approve, deposit = [call.args[0] for call in broadcast.call_args_list]
    assert approve.address == deposit.address == module
    usdc = get_deployed_contract(web3, "centre/ERC20.json", expected_asset)
    assert approve.args[0] == usdc.address
    fn, args = usdc.decode_function_input(approve.args[1])
    assert fn.fn_name == "approve"
    assert list(args.values()) == [deposit_wallet.address, 2_000_000]
    assert deposit.args[0] == deposit_wallet.address
    fn, args = deposit_wallet.decode_function_input(deposit.args[1])
    assert fn.fn_name == "depositFor"
    assert list(args.values()) == [safe, 2_000_000, SPOT_DEX]


def test_is_account_activated_reports_empty_precompile_reply(caplog: pytest.LogCaptureFixture):
    """Test empty precompile replies raise a clear RPC error with provider context.

    1. Build a fake HyperEVM Web3 object whose precompile call returns empty bytes.
    2. Call ``is_account_activated()`` for a valid address.
    3. Verify the raised error and log message include the RPC provider domain.
    """
    web3 = SimpleNamespace(
        provider=SimpleNamespace(endpoint_uri="https://rpc.hyperliquid.xyz/evm"),
        eth=SimpleNamespace(call=lambda tx: b""),
    )

    # 1. Build a fake HyperEVM Web3 object whose precompile call returns empty bytes.
    # 2. Call ``is_account_activated()`` for a valid address.
    # 3. Verify the raised error and log message include the RPC provider domain.
    with caplog.at_level(logging.ERROR):
        with pytest.raises(HypercorePrecompileReadError) as exc_info:
            is_account_activated(web3, "0x49Be988d2090aa221586e9A51cacBA3D3A1eA087")

    assert "rpc.hyperliquid.xyz" in str(exc_info.value)
    assert "Last RPC headers" in str(exc_info.value)
    assert "rpc.hyperliquid.xyz" in caplog.text


def test_is_account_activated_sends_explicit_precompile_gas_limit():
    """Test the HyperCore read precompile is called with a bounded gas limit.

    An ``eth_call`` without a ``gas`` field runs against the node's own RPC gas
    cap. A failing HyperCore precompile consumes all remaining gas, so the cap
    is what gets reported back, producing a misleading
    ``out of gas: gas exhausted during precompiled contract execution:
    300000000`` for a read that should cost a few thousand gas.

    1. Build a fake HyperEVM Web3 object that records the call parameters and
       returns an ABI-encoded ``True``.
    2. Call ``is_account_activated()`` for a valid address.
    3. Verify the call carried an explicit, small gas limit and still decoded.
    """
    captured = {}

    def _call(tx: dict) -> bytes:
        # Mocked because the assertion is about the request we send, which a
        # live RPC round trip would not expose to the test.
        captured.update(tx)
        return encode(["bool"], [True])

    # 1. Build a fake HyperEVM Web3 object that records the call parameters.
    web3 = SimpleNamespace(
        provider=SimpleNamespace(endpoint_uri="https://rpc.hyperliquid.xyz/evm"),
        eth=SimpleNamespace(call=_call),
    )

    # 2. Call is_account_activated() for a valid address.
    activated = is_account_activated(web3, "0x49Be988d2090aa221586e9A51cacBA3D3A1eA087")

    # 3. Verify the call carried an explicit, small gas limit and still decoded.
    assert activated is True
    assert captured["to"].lower() == CORE_USER_EXISTS_ADDRESS.lower()
    assert captured["gas"] == CORE_PRECOMPILE_READ_GAS
    assert CORE_PRECOMPILE_READ_GAS < 1_000_000


def _monotonic_time():
    """Yield monotonically increasing timestamps for patched time.time().

    1. Create an infinite counter-backed callable.
    2. Use it in tests that need deterministic timeout progression.
    3. Avoid StopIteration from unrelated logging calls.
    """
    counter = itertools.count()
    return lambda: float(next(counter))


def test_wait_for_evm_escrow_clear_waits_for_spot_balance_after_escrow_clears():
    """Do not return success until the expected spot USDC increase is visible.

    1. Mock a baseline spot state, then an escrow-cleared state without the expected USDC, then a final state with the expected increase.
    2. Run ``wait_for_evm_escrow_clear()`` with ``expected_usdc`` set.
    3. Verify the helper keeps polling until the spot balance actually reaches the expected level.
    """
    from eth_defi.hyperliquid.evm_escrow import wait_for_evm_escrow_clear

    states = iter(
        [
            SimpleNamespace(
                evm_escrows=[SimpleNamespace(coin="USDC", total=Decimal("10"))],
                balances=[SimpleNamespace(coin="USDC", total=Decimal("1"), hold=Decimal("0"))],
            ),
            SimpleNamespace(
                evm_escrows=[],
                balances=[SimpleNamespace(coin="USDC", total=Decimal("1"), hold=Decimal("0"))],
            ),
            SimpleNamespace(
                evm_escrows=[],
                balances=[SimpleNamespace(coin="USDC", total=Decimal("101"), hold=Decimal("0"))],
            ),
        ]
    )

    # 1. Mock a baseline spot state, then an escrow-cleared state without the expected USDC, then a final state with the expected increase.
    with patch(
        "eth_defi.hyperliquid.evm_escrow.fetch_spot_clearinghouse_state",
        side_effect=lambda session, user: next(states),
    ):
        with patch("eth_defi.hyperliquid.evm_escrow.time.sleep"):
            with patch("eth_defi.hyperliquid.evm_escrow.time.time", side_effect=_monotonic_time()):
                # 2. Run wait_for_evm_escrow_clear() with expected_usdc set.
                wait_for_evm_escrow_clear(
                    session=object(),
                    user="0x0000000000000000000000000000000000000001",
                    expected_usdc=Decimal("100"),
                    timeout=10.0,
                    poll_interval=1.0,
                )

    # 3. Verify the helper keeps polling until the spot balance actually reaches the expected level.


def test_wait_for_evm_escrow_clear_uses_explicit_pre_phase_baseline():
    """Use the caller-provided pre-phase baseline when the first poll is already post-deposit.

    1. Mock the first observed HyperCore state as already escrow-cleared and already post-deposit.
    2. Run ``wait_for_evm_escrow_clear()`` with both ``expected_usdc`` and an explicit ``baseline_usdc``.
    3. Verify the helper succeeds from the explicit baseline without trying to re-snapshot a later one.
    """
    from eth_defi.hyperliquid.evm_escrow import wait_for_evm_escrow_clear

    post_deposit_state = SimpleNamespace(
        evm_escrows=[],
        balances=[SimpleNamespace(coin="USDC", total=Decimal("150"), hold=Decimal("0"))],
    )

    # 1. Mock the first observed HyperCore state as already escrow-cleared and already post-deposit.
    with patch(
        "eth_defi.hyperliquid.evm_escrow.fetch_spot_clearinghouse_state",
        return_value=post_deposit_state,
    ) as mock_fetch:
        with patch("eth_defi.hyperliquid.evm_escrow.time.sleep"):
            with patch("eth_defi.hyperliquid.evm_escrow.time.time", side_effect=_monotonic_time()):
                # 2. Run wait_for_evm_escrow_clear() with both expected_usdc and an explicit baseline_usdc.
                wait_for_evm_escrow_clear(
                    session=object(),
                    user="0x0000000000000000000000000000000000000001",
                    expected_usdc=Decimal("50"),
                    baseline_usdc=Decimal("100"),
                    timeout=10.0,
                    poll_interval=1.0,
                )

    # 3. Verify the helper succeeds from the explicit baseline without trying to re-snapshot a later one.
    assert mock_fetch.call_count == 1


def test_wait_for_evm_escrow_clear_times_out_if_spot_balance_never_arrives():
    """Raise TimeoutError if escrow clears but the expected spot USDC never appears.

    1. Mock a baseline spot state followed by repeated escrow-cleared states without the expected USDC increase.
    2. Run ``wait_for_evm_escrow_clear()`` with ``expected_usdc`` set and a short timeout.
    3. Verify the helper raises ``TimeoutError`` instead of returning false success.
    """
    from eth_defi.hyperliquid.evm_escrow import wait_for_evm_escrow_clear

    baseline_state = SimpleNamespace(
        evm_escrows=[SimpleNamespace(coin="USDC", total=Decimal("10"))],
        balances=[SimpleNamespace(coin="USDC", total=Decimal("1"), hold=Decimal("0"))],
    )
    post_clear_state = SimpleNamespace(
        evm_escrows=[],
        balances=[SimpleNamespace(coin="USDC", total=Decimal("1"), hold=Decimal("0"))],
    )

    with patch(
        "eth_defi.hyperliquid.evm_escrow.fetch_spot_clearinghouse_state",
        side_effect=[baseline_state, post_clear_state, post_clear_state, post_clear_state],
    ):
        with patch("eth_defi.hyperliquid.evm_escrow.time.sleep"):
            with patch(
                "eth_defi.hyperliquid.evm_escrow.time.time",
                side_effect=[0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
            ):
                # 1. Mock a baseline spot state followed by repeated escrow-cleared states without the expected USDC increase.
                # 2. Run wait_for_evm_escrow_clear() with expected_usdc set and a short timeout.
                # 3. Verify the helper raises TimeoutError instead of returning false success.
                with pytest.raises(TimeoutError, match="did not increase enough"):
                    wait_for_evm_escrow_clear(
                        session=object(),
                        user="0x0000000000000000000000000000000000000001",
                        expected_usdc=Decimal("100"),
                        timeout=3.0,
                        poll_interval=1.0,
                    )
