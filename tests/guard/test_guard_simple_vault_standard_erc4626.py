"""Exercise representative synchronous ERC-4626 managers through GuardV0.

Each case uses a fixed Anvil block where the deposit-status compatibility
probe or a protocol smoke test completed a deposit and immediate redemption.
The compatibility probe used governance as the
asset manager, so this suite independently exercises the guarded lifecycle with
a distinct asset-manager wallet. Keep one generic manager, a generic rounding
case and the custom managers rather than repeating the same lifecycle for every
protocol. Receiver and owner substitution checks live separately in
``test_guard_standard_erc4626_rejection.py`` on the canonical fork.

.. code-block:: text

    asset manager -> SimpleVault / GuardV0 -> protocol vault
                            ^                       |
                            +--- shares or assets --+

The custody contract holds the tokens while the manager authorises calls.
This matters for ERC-4626 methods whose owner and receiver are explicit
arguments: the contract receiving the shares must also be able to redeem
them through the guard.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

import pytest
from eth_account import Account
from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract import Contract
from web3.contract.contract import ContractFunction

from eth_defi.abi import get_deployed_contract
from eth_defi.deploy import deploy_contract, deploy_vault_guard_libraries
from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.deposit_redeem import ERC4626DepositManager
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.alphaprimer.vault import AlphaPrimerVault
from eth_defi.erc_4626.vault_protocol.autopool.vault import AutoPoolVault
from eth_defi.erc_4626.vault_protocol.d2.vault import D2Vault
from eth_defi.erc_4626.vault_protocol.euler.vault import EulerEarnVault, EulerVault
from eth_defi.erc_4626.vault_protocol.ipor.vault import IPORVault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v1 import MorphoV1Vault
from eth_defi.erc_4626.vault_protocol.morpho.vault_v2 import MorphoV2Vault
from eth_defi.erc_4626.vault_protocol.plutus.vault import PlutusVault
from eth_defi.erc_4626.vault_protocol.yearn.compounder import YearnCompounderVault
from eth_defi.erc_4626.vault_protocol.yearn.vault import YearnV3Vault
from eth_defi.hotwallet import HotWallet
from eth_defi.provider.anvil import AnvilLaunch, fund_erc20_on_anvil, mine, set_balance
from eth_defi.simple_vault.transact import encode_simple_vault_transaction
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.testing.evm_snapshot_fixture import evm_snapshot_revert
from eth_defi.testing.fork_blocks import ARBITRUM_MIDNIGHT_BLOCK, ATOMA_LIFECYCLE_FORK_BLOCK
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.vault.deposit_redeem import VaultFlowUnavailable

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")


@dataclass(frozen=True, slots=True)
class StandardERC4626Profile:
    """One historical immediate-redemption GuardV0 test case."""

    #: Pytest case identifier.
    name: str
    #: Historical deployment address.
    vault_address: HexAddress
    #: Fixed block where the lifecycle can complete.
    fork_block: int
    #: Expected autodetected adapter.
    vault_type: type[ERC4626Vault]
    #: Whether admission requires funding and redemption phases to overlap.
    requires_simultaneous_funding_and_redemption: bool = False
    #: Raw denomination balance retained to satisfy admission rules.
    required_remaining_denomination_raw: int = 0


#: Compatibility-probe states from ``vault-deposit-status.json``.
#:
#: These blocks are protocol-specific exceptions to the shared midnight block.
#: They prove a full manager lifecycle for the exact vault, but not GuardV0
#: policy: the probe called the guard as governance. This test uses them only
#: as deterministic liquidity candidates and independently exercises GuardV0.
#:
#: Select by manager behaviour, not protocol count: AlphaPrimer's fee
#: settlement inside each flow, AutoPool's redemption estimate, D2's admission rules, Euler's generic manager, Euler Earn's share
#: rounding, IPOR's redemption lock, Plutus' deposit estimate and Yearn's
#: custom preflight and exact full exit. Other adapters retain their separate
#: protocol tests but do not repeat this guarded synchronous lifecycle.
PROFILES = (
    # Deployed after the canonical block. Every deposit and redemption first
    # settles the pending fees, which moves the share price in the same call.
    StandardERC4626Profile("alphaprimer", "0x87ef5c25203886b1026ad907e7f84fbaabdf1fa9", ATOMA_LIFECYCLE_FORK_BLOCK, AlphaPrimerVault),
    StandardERC4626Profile("autopool", "0xf63b7f49b4f5dc5d0e7e583cfd79dc64e646320c", 483_533_711, AutoPoolVault),
    # D2 Finance accepts the lifecycle only during its funding phase, before
    # funds are custodied. Its admission rule is strictly greater than one
    # USDC, so retain one raw unit beyond that threshold for redemption too.
    StandardERC4626Profile("d2_finance", "0x75288264fdfea8ce68e6d852696ab1ce2f3e5004", 387_000_000, D2Vault, requires_simultaneous_funding_and_redemption=True, required_remaining_denomination_raw=1_000_001),
    StandardERC4626Profile("euler", "0x05d28a86e057364f6ad1a88944297e58fc6160b3", 483_530_654, EulerVault),
    StandardERC4626Profile("euler_earn", "0xe4783824593a50bfe9dc873204cec171ebc62de0", 483_533_574, EulerEarnVault),
    StandardERC4626Profile("ipor", "0x7fbfd8cda97c0221b39c581c34afd24c523a3990", 483_532_955, IPORVault),
    # Verify both managers can dispose of all minted shares through the same
    # Guard policy despite reporting capacity differently.
    StandardERC4626Profile("morpho_v1", "0x7e97fa6893871a2751b5fe961978dccb2c201e65", ARBITRUM_MIDNIGHT_BLOCK, MorphoV1Vault),
    StandardERC4626Profile("morpho_v2", "0xbeeff1d5de8f79ff37a151681100b039661da518", ARBITRUM_MIDNIGHT_BLOCK, MorphoV2Vault),
    StandardERC4626Profile("plutus", "0xf2ee51a5e7af0f59e27dda070ce79c3c935a2a67", 483_533_532, PlutusVault),
    # Yearn's standalone TokenizedStrategy has separate deploy/free-funds hooks.
    StandardERC4626Profile("yearn_compounder", "0xcacc53bacce744ac7b5c1ec7eb7e3ab01330733b", 530_598_453, YearnCompounderVault),
    StandardERC4626Profile("yearn_v3", "0x2e7aa06a0f0816de4b1a32a12b0ac4eb584bff2a", 483_531_738, YearnV3Vault),
)

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run these tests"),
    # Keep the exceptional historical Arbitrum forks on one worker, retaining
    # the existing sequential snapshot isolation for these mutating lifecycles.
    pytest.mark.xdist_group("fork:arbitrum:guard-standard-erc4626"),
]


@pytest.fixture(params=PROFILES, ids=lambda profile: profile.name)
def profile(request: pytest.FixtureRequest) -> StandardERC4626Profile:
    """Select one protocol's known-liquid guarded lifecycle state.

    The profile binds the deployment to its known-liquid historical state.

    :param request:
        Pytest request selecting the parametrised profile.

    :return:
        Selected historical profile.
    """
    return request.param


@pytest.fixture
def anvil_fork(profile: StandardERC4626Profile, anvil_fork_pool: AnvilForkPool) -> AnvilLaunch:
    """Return the shared Anvil launch for the selected immutable state.

    The session pool owns the process; per-test snapshots isolate mutations.

    :param profile:
        Fixed deployment and expected lifecycle behaviour.

    :param anvil_fork_pool:
        Session pool owning the fixed-block Anvil forks.

    :return:
        Pooled Anvil launch.
    """
    return anvil_fork_pool.get_launch(JSON_RPC_ARBITRUM, profile.fork_block)


@pytest.fixture
def web3(profile: StandardERC4626Profile, anvil_fork_pool: AnvilForkPool) -> Web3:
    """Connect to the selected pooled Arbitrum fork.

    The pool supplies a connection matching the fork used by snapshot isolation.

    :param profile:
        Fixed deployment and expected lifecycle behaviour.

    :param anvil_fork_pool:
        Session pool owning the fixed-block Anvil forks.

    :return:
        Connected Web3 instance.
    """
    return anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, profile.fork_block)


@pytest.fixture(autouse=True)
def _evm_snapshot(anvil_fork: AnvilLaunch) -> Iterator[None]:
    """Restore the selected pooled fork after every mutating protocol test.

    Bracket the complete mutating lifecycle so later tests see the original fork state.

    :param anvil_fork:
        Pooled fork restored after the test.

    :return:
        Iterator yielding once before reverting the test mutations.
    """
    yield from evm_snapshot_revert(anvil_fork)


@pytest.fixture
def protocol_vault(web3: Web3, profile: StandardERC4626Profile) -> ERC4626Vault:
    """Open and type-check the protocol-specific ERC-4626 deployment.

    Autodetection must preserve the adapter selected for this representative.

    :param web3:
        Web3 connection to the selected Anvil fork.

    :param profile:
        Fixed deployment and expected lifecycle behaviour.

    :return:
        Protocol-specific ERC-4626 vault adapter.
    """
    vault = create_vault_instance_autodetect(web3, profile.vault_address)
    assert isinstance(vault, profile.vault_type)
    return vault


@pytest.fixture
def guarded_simple_vault(web3: Web3, protocol_vault: ERC4626Vault) -> tuple[Contract, Contract, HotWallet]:
    """Deploy a SimpleVaultV0 and allow its standard ERC-4626 call surface.

    Use a separate funded asset manager to exercise the guard independently of ownership.

    :param web3:
        Web3 connection to the selected Anvil fork.

    :param protocol_vault:
        Detected protocol adapter for the selected deployment.

    :return:
        Simple vault, guard and asset-manager wallet.
    """
    deployer = HotWallet(Account.create())
    asset_manager = HotWallet(Account.create())
    set_balance(web3, deployer.address, Web3.to_wei(10, "ether"))
    set_balance(web3, asset_manager.address, Web3.to_wei(10, "ether"))
    deployer.sync_nonce(web3)
    asset_manager.sync_nonce(web3)
    simple_vault = deploy_contract(web3, "guard/SimpleVaultV0.json", deployer, asset_manager.address, libraries=deploy_vault_guard_libraries(web3, deployer))
    initialise_hash = _broadcast(web3, deployer, simple_vault.functions.initialiseOwnership(deployer.address))
    assert_transaction_success_with_explanation(web3, initialise_hash)

    guard = get_deployed_contract(web3, "guard/GuardV0.json", simple_vault.functions.guard().call())
    whitelist_hash = _broadcast(web3, deployer, guard.functions.whitelistERC4626(protocol_vault.address, f"Allow {protocol_vault.get_protocol_name()}"))
    assert_transaction_success_with_explanation(web3, whitelist_hash)
    return simple_vault, guard, asset_manager


def _broadcast(web3: Web3, control: HotWallet, func: ContractFunction, gas: int = 2_000_000) -> HexBytes:
    """Broadcast a generously gas-limited transaction from the Anvil control wallet.

    Use the wallet nonce tracker and explicit gas so the test checks the mined result.

    :param web3:
        Web3 connection to the selected Anvil fork.

    :param control:
        Wallet signing the transaction.

    :param func:
        Bound contract call to encode and execute.

    :param gas:
        Gas limit for the signed transaction.

    :return:
        Broadcast transaction hash.
    """
    signed = control.sign_bound_call_with_new_nonce(func, {"gas": gas}, web3=web3, fill_gas_price=True)
    return web3.eth.send_raw_transaction(signed.rawTransaction)


def _perform_guarded_call(
    web3: Web3,
    simple_vault: Contract,
    control: HotWallet,
    func: ContractFunction,
) -> HexBytes:
    """Execute one manager-generated call through SimpleVaultV0 and GuardV0.

    Route the encoded manager transaction through the vault and assert its receipt succeeded.

    :param web3:
        Web3 connection to the selected Anvil fork.

    :param simple_vault:
        SimpleVaultV0 executing manager calls through GuardV0.

    :param control:
        Wallet signing the transaction.

    :param func:
        Bound contract call to encode and execute.

    :return:
        Successful transaction hash.
    """
    target, call_data = encode_simple_vault_transaction(func)
    tx_hash = _broadcast(web3, control, simple_vault.functions.performCall(target, call_data))
    assert_transaction_success_with_explanation(web3, tx_hash)
    return tx_hash


def test_guarded_standard_erc4626_deposit_and_redeem(  # noqa: PLR0914
    web3: Web3,
    profile: StandardERC4626Profile,
    protocol_vault: ERC4626Vault,
    guarded_simple_vault: tuple[Contract, Contract, HotWallet],
) -> None:
    """Execute every synchronous manager phase through GuardV0.

    Retained representatives exercise distinct manager or contract quirks with real approvals, deposits, event analysis and redemptions.

    :param web3:
        Web3 connection to the selected Anvil fork.

    :param profile:
        Fixed deployment and expected lifecycle behaviour.

    :param protocol_vault:
        Detected protocol adapter for the selected deployment.

    :param guarded_simple_vault:
        Configured SimpleVaultV0, its guard and asset-manager wallet.

    :return:
        ``None``; assertions verify the guarded lifecycle.
    """
    simple_vault, guard, control = guarded_simple_vault
    manager = protocol_vault.get_deposit_manager()
    assert isinstance(manager, ERC4626DepositManager)

    if profile.requires_simultaneous_funding_and_redemption:
        assert protocol_vault.vault_contract.functions.isFunding().call() is True
        assert protocol_vault.vault_contract.functions.notCustodiedAndNotDuringEpoch().call() is True
        assert protocol_vault.vault_contract.functions.whitelistAsset().call().lower() == protocol_vault.denomination_token.address.lower()

    raw_amount = protocol_vault.denomination_token.convert_to_raw(Decimal(10))

    if profile.requires_simultaneous_funding_and_redemption:
        # D2 allows either an explicit mapping entry or a strictly-greater
        # whitelist-asset balance. Deposit all balance-based admission funds,
        # then prove redemption is preflight-rejected instead of broadcasting a
        # call which its identical ``onlyWhitelisted`` modifier would revert.
        snapshot_id = web3.provider.make_request("evm_snapshot", [])["result"]
        try:
            fund_erc20_on_anvil(web3, protocol_vault.denomination_token.address, simple_vault.address, raw_amount)
            approval = protocol_vault.denomination_token.contract.functions.approve(protocol_vault.address, raw_amount)
            _perform_guarded_call(web3, simple_vault, control, approval)
            deposit_request = manager.create_deposit_request(owner=simple_vault.address, raw_amount=raw_amount)
            _perform_guarded_call(web3, simple_vault, control, deposit_request.funcs[0])
            raw_shares = protocol_vault.share_token.fetch_raw_balance_of(simple_vault.address)
            assert raw_shares > 0
            assert protocol_vault.is_account_eligible(simple_vault.address) is False
            with pytest.raises(VaultFlowUnavailable, match="public USDC balance eligibility minimum") as exc_info:
                manager.create_redemption_request(owner=simple_vault.address, raw_shares=raw_shares)
            assert exc_info.value.preflight_result == "below_minimum"
        finally:
            assert web3.provider.make_request("evm_revert", [snapshot_id])["result"] is True
            # Anvil restores the account nonce but a HotWallet intentionally
            # refuses to move its local counter backwards without this reset.
            control.current_nonce = None
            control.sync_nonce(web3)

    fund_erc20_on_anvil(
        web3,
        protocol_vault.denomination_token.address,
        simple_vault.address,
        raw_amount + profile.required_remaining_denomination_raw,
    )
    assert protocol_vault.denomination_token.fetch_raw_balance_of(simple_vault.address) == raw_amount + profile.required_remaining_denomination_raw

    approval_target = manager.get_deposit_approval_target()
    approval = protocol_vault.denomination_token.contract.functions.approve(approval_target, raw_amount)
    _perform_guarded_call(web3, simple_vault, control, approval)
    assert protocol_vault.denomination_token.contract.functions.allowance(simple_vault.address, approval_target).call() == raw_amount
    assert guard.functions.isAllowedApprovalDestination(approval_target).call() is True

    deposit_request = manager.create_deposit_request(owner=simple_vault.address, raw_amount=raw_amount)
    assert len(deposit_request.funcs) == 1
    deposit_hash = _perform_guarded_call(web3, simple_vault, control, deposit_request.funcs[0])
    deposit_ticket = deposit_request.parse_deposit_transaction([deposit_hash])
    deposit_analysis = manager.analyse_deposit(deposit_hash, deposit_ticket)
    assert deposit_analysis.denomination_amount == Decimal(10)
    assert deposit_analysis.share_count > 0
    assert protocol_vault.denomination_token.fetch_raw_balance_of(simple_vault.address) == profile.required_remaining_denomination_raw

    raw_shares = protocol_vault.share_token.fetch_raw_balance_of(simple_vault.address)
    assert raw_shares > 0
    assert manager.force_settle(None).settlement_required is False

    if isinstance(protocol_vault, IPORVault):
        # IPOR's account lock starts with this deposit. Mine the exact
        # protocol-configured delay before its otherwise synchronous redeem.
        redemption_delay = protocol_vault.get_redemption_delay()
        assert redemption_delay is not None
        mine(web3, increase_timestamp=redemption_delay.total_seconds())

    redemption_request = manager.create_redemption_request(owner=simple_vault.address, raw_shares=raw_shares)
    assert redemption_request.raw_shares == raw_shares
    assert len(redemption_request.funcs) == 1
    # Compare the fee-aware executable quote with the mined payout. One raw
    # asset unit covers conversion rounding; one ppm covers inter-block yield.
    quoted_raw_assets = redemption_request.funcs[0].call({"from": simple_vault.address})
    quoted_assets = protocol_vault.denomination_token.convert_to_decimals(quoted_raw_assets)
    redemption_hash = _perform_guarded_call(web3, simple_vault, control, redemption_request.funcs[0])
    redemption_ticket = redemption_request.parse_redeem_transaction([redemption_hash])
    redemption_analysis = manager.analyse_redemption(redemption_hash, redemption_ticket)
    analysed_raw_shares = protocol_vault.share_token.convert_to_raw(redemption_analysis.share_count)
    assert analysed_raw_shares == raw_shares
    assert redemption_analysis.denomination_amount > 0
    assert redemption_analysis.denomination_amount == pytest.approx(quoted_assets, rel=Decimal("0.000001"), abs=protocol_vault.denomination_token.convert_to_decimals(1))
    assert protocol_vault.share_token.fetch_raw_balance_of(simple_vault.address) == 0
    assert protocol_vault.denomination_token.fetch_raw_balance_of(simple_vault.address) == profile.required_remaining_denomination_raw + protocol_vault.denomination_token.convert_to_raw(redemption_analysis.denomination_amount)
