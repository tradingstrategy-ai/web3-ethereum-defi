"""Lighter guard whitelisting and library deployment.

Production helpers for enabling Lighter (a zk-rollup perpetuals/spot DEX on
Ethereum L1) deposits and withdrawals through an asset-managed Gnosis Safe
governed by :py:class:`GuardV0` / ``TradingStrategyModuleV0``.

This module is the single source of truth for Lighter guard configuration. It
is called both by the Lagoon vault deployment flow
(:py:mod:`eth_defi.erc_4626.vault_protocol.lagoon.deployment`) and by the
Anvil-fork tests (via :py:mod:`eth_defi.lighter.testing`).

The onchain asset-manager scope is the L1 custody flow only: ``deposit`` /
``withdraw`` / ``withdrawPendingBalance``. Safe-owned account key registration
uses a direct L1 ``changePubKey`` Safe transaction: it bypasses the asset-manager
module, while the installed Safe guard permits it through the intentional
governance bypass. Subsequent trading is offchain.

See ``eth_defi/lighter/README-lighter-guard.md`` for the architecture and
security model.

Authoritative docs:

- Lighter: https://docs.lighter.xyz
- Lighter L1 contract (proxy — the address operators whitelist and call):
  https://etherscan.io/address/0x3b4d794a66304f130a4db8f2551b0070dfcf5ca7
- ``ZkLighter`` implementation (verified source behind the proxy):
  https://etherscan.io/address/0x831ef69bab8af8b1037a4961b8d0674b124e7008
"""

import logging
from dataclasses import dataclass
from typing import Callable

from eth_account.signers.local import LocalAccount
from eth_typing import HexAddress
from hexbytes import HexBytes
from web3 import Web3
from web3.contract import Contract
from web3.contract.contract import ContractFunction

from eth_defi.abi import encode_multicalls, get_deployed_contract
from eth_defi.deploy import deploy_contract
from eth_defi.hotwallet import HotWallet
from eth_defi.lighter.constants import LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID, LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING, LIGHTER_L1_CORE_MESSAGING_BLOCK, LIGHTER_USDC_ETHEREUM
from eth_defi.trace import assert_transaction_success_with_explanation

logger = logging.getLogger(__name__)

#: The two custody contracts share the withdrawal selector across the upgrade.
LIGHTER_WITHDRAW_SELECTOR = Web3.keccak(text="withdraw(uint48,uint16,uint8,uint64)")[:4]
#: Deposit and pending-balance claims remain on ZkLighter.
LIGHTER_DEPOSIT_SELECTOR = Web3.keccak(text="deposit(address,uint16,uint8,uint256)")[:4]
LIGHTER_CLAIM_SELECTOR = Web3.keccak(text="withdrawPendingBalance(address,uint16,uint128)")[:4]


def fetch_lighter_priority_contract(web3: Web3, zk_lighter: HexAddress | str = LIGHTER_L1_CONTRACT) -> Contract:
    """Resolve the active L1 withdrawal request target.

    The canonical Ethereum deployment uses L1CoreMessaging from the activation
    block. Reject earlier state even if the new proxy already has bytecode.
    Explicitly configured, distinct custody deployments use their own ABI.

    :param web3: Connection used to check the chain and activation block.
    :param zk_lighter: Custody proxy or explicitly selected priority contract.
    :return: The withdrawal request target bound to its ABI.
    """
    zk_lighter = Web3.to_checksum_address(zk_lighter)
    if zk_lighter not in {LIGHTER_L1_CONTRACT, LIGHTER_L1_CORE_MESSAGING}:
        return get_deployed_contract(web3, "lighter/ZkLighter.json", zk_lighter)

    if web3.eth.chain_id != LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID:
        msg = "The canonical Lighter withdrawal contract requires Ethereum mainnet"
        raise ValueError(msg)
    if web3.eth.block_number < LIGHTER_L1_CORE_MESSAGING_BLOCK:
        msg = f"Lighter L1CoreMessaging withdrawals require Ethereum block {LIGHTER_L1_CORE_MESSAGING_BLOCK:,} or later"
        raise RuntimeError(msg)
    if not web3.eth.get_code(LIGHTER_L1_CORE_MESSAGING):
        msg = "Lighter L1CoreMessaging has no code at the configured chain head"
        raise RuntimeError(msg)
    return get_deployed_contract(web3, "lighter/L1CoreMessaging.json", LIGHTER_L1_CORE_MESSAGING)


@dataclass(slots=True)
class LighterDeployment:
    """Lighter L1 deployment configuration for guard whitelisting.

    .. note::

        **USDC-only.** This integration currently whitelists a single Lighter
        deposit asset — USDC — whose onchain asset index is read from
        ``ZkLighter.USDC_ASSET_INDEX()`` at whitelist time. Multiple deposit
        assets / asset indexes are not yet supported (unlike Hypercore, which
        whitelists multiple vaults via a single multicall). Adding more assets
        would require a multi-asset ``whitelistLighter`` (or a
        ``whitelistLighterAssetIndex`` helper) plus multicall batching.

    :ivar zk_lighter:
        The ``ZkLighter`` L1 contract (proxy) address. Holds user deposits.

    :ivar usdc:
        The USDC token address used as the (single) Lighter deposit asset.
    """

    #: ZkLighter L1 contract (proxy) address.
    zk_lighter: HexAddress

    #: USDC token address — the single supported Lighter deposit asset.
    usdc: HexAddress

    @classmethod
    def create_ethereum(cls) -> "LighterDeployment":
        """Create the canonical Ethereum mainnet Lighter deployment."""
        return cls(
            zk_lighter=Web3.to_checksum_address(LIGHTER_L1_CONTRACT),
            usdc=Web3.to_checksum_address(LIGHTER_USDC_ETHEREUM),
        )


@dataclass(slots=True, frozen=True)
class LighterWhitelistEntry:
    """A single Lighter whitelisting action, for deployment reporting.

    Deliberately Lagoon-independent: the Lagoon deployment module wraps these
    rows into its own ``WhitelistEntry`` type. ``eth_defi.lighter.deployment``
    must **not** import ``WhitelistEntry`` from the Lagoon module, as that would
    create a circular import (Lagoon imports this module).
    """

    #: Protocol category, e.g. ``"Lighter"``.
    category: str

    #: Human-readable name of the whitelisted target.
    name: str

    #: The whitelisted address.
    address: HexAddress


def deploy_lighter_lib(web3: Web3, deployer: HexAddress | LocalAccount | HotWallet) -> Contract:
    """Deploy the ``LighterLib`` external Forge library.

    The library must be deployed and linked into the guard / module at
    deployment time, exactly like ``GmxLib`` and ``HypercoreVaultLib``. The
    Lagoon deployment flow calls this to populate
    ``library_addresses["LighterLib"]``.

    :param web3:
        Web3 connection.

    :param deployer:
        Deployer account — a plain address (Anvil unlocked), a ``LocalAccount``
        or a :py:class:`~eth_defi.hotwallet.HotWallet`.

    :return:
        The deployed ``LighterLib`` contract.
    """
    return deploy_contract(web3, "guard/LighterLib.json", deployer)


def _default_broadcast(web3: Web3, owner: HexAddress | str) -> Callable[[ContractFunction], HexBytes]:
    """Build the default transaction broadcaster.

    Sends the bound contract function from ``owner`` and asserts success.
    """

    def broadcast(func: ContractFunction) -> HexBytes:
        tx_hash = func.transact({"from": owner})
        assert_transaction_success_with_explanation(web3, tx_hash)
        return tx_hash

    return broadcast


def build_lighter_whitelist_call(
    web3: Web3,
    module: Contract,
    deployment: LighterDeployment,
    notes: str,
    *,
    fresh_guard: bool = False,
) -> tuple[ContractFunction, list[LighterWhitelistEntry]]:
    """Prepare the guard owner's atomic Lighter custody policy update.

    The original whitelist function configures both the library's target
    mapping and the guard's call sites. Register L1CoreMessaging through
    that function and remove its deposit, claim and spender grants in the
    same transaction. The legacy custody proxy retains deposits and claims.
    Use the returned call for a fresh guard or submit it through an existing
    guard's owner Safe to migrate its policy.

    :param web3: Connection to the guard and Lighter contracts.
    :param module: Trading module or standalone guard whose owner executes the call.
    :param deployment: ZkLighter and USDC addresses.
    :param fresh_guard: Install the full initial policy. For migration, preserve the existing custody and token restrictions.
    :param notes: Reason recorded in the guard events.
    :return: Bound guard call and entries for the deployment report.
    """
    zk_lighter = Web3.to_checksum_address(deployment.zk_lighter)
    if zk_lighter == LIGHTER_L1_CORE_MESSAGING:
        msg = "L1CoreMessaging is a priority request contract and cannot be configured as custody"
        raise ValueError(msg)
    usdc = Web3.to_checksum_address(deployment.usdc)
    priority = fetch_lighter_priority_contract(web3, zk_lighter).address
    zk = get_deployed_contract(web3, "lighter/ZkLighter.json", zk_lighter)
    asset_index = zk.functions.USDC_ASSET_INDEX().call()
    functions = module.functions
    whitelist = functions.whitelistLighter(zk_lighter, usdc, asset_index, notes)
    entries = [
        LighterWhitelistEntry("Lighter", "ZkLighter contract", zk_lighter),
        LighterWhitelistEntry("Lighter", "USDC", usdc),
    ]
    if priority == zk_lighter:
        if not fresh_guard:
            msg = "Lighter withdrawal requests already use the custody contract on this chain"
            raise ValueError(msg)
        return whitelist, entries

    if not fresh_guard and not functions.isAllowedCallSite(zk_lighter, LIGHTER_WITHDRAW_SELECTOR).call():
        msg = "The guard has no legacy Lighter withdrawal permission to migrate"
        raise ValueError(msg)

    calls = [
        functions.whitelistLighter(priority, usdc, asset_index, notes),
        functions.removeCallSite(priority, LIGHTER_DEPOSIT_SELECTOR, notes),
        functions.removeCallSite(priority, LIGHTER_CLAIM_SELECTOR, notes),
        functions.removeApprovalDestination(priority, notes),
        functions.removeCallSite(zk_lighter, LIGHTER_WITHDRAW_SELECTOR, notes),
    ]
    if fresh_guard:
        calls.insert(0, whitelist)
    else:
        # whitelistLighter also grants USDC transfer, approval and asset permissions.
        # Undo any of those grants the owner had previously removed in this same batch.
        for signature in ("transfer(address,uint256)", "approve(address,uint256)"):
            selector = Web3.keccak(text=signature)[:4]
            if not functions.isAllowedCallSite(usdc, selector).call():
                calls.append(functions.removeCallSite(usdc, selector, notes))
        if not functions.allowedAssets(usdc).call():
            calls.append(functions.removeAsset(usdc, notes))
    entries.append(LighterWhitelistEntry("Lighter", "L1CoreMessaging withdrawal requests", priority))
    return functions.multicall(encode_multicalls(calls)), entries


def setup_lighter_whitelisting(
    web3: Web3,
    module: Contract,
    owner: HexAddress | str,
    deployment: LighterDeployment,
    safe_address: HexAddress | str,
    notes: str = "Lighter deposits",
    broadcast: Callable[[ContractFunction], HexBytes] | None = None,
) -> list[LighterWhitelistEntry]:
    """Whitelist the Lighter L1 contract on a guard / module.

    Read the USDC asset index from ZkLighter and use
    :py:func:`build_lighter_whitelist_call` to install the policy for the
    chain's current Lighter contracts.

    The Safe must be an allowed receiver (for ``deposit._to`` /
    ``withdrawPendingBalance._owner``). In the Lagoon flow ``setup_guard``
    already calls ``allowReceiver(safe)`` globally, so this helper calls it
    **only if** ``isAllowedReceiver(safe)`` is currently false — avoiding a
    duplicate receiver event. Standalone/test callers still get the Safe
    whitelisted.

    :param web3:
        Web3 connection.

    :param module:
        Deployed ``GuardV0`` or ``TradingStrategyModuleV0`` contract exposing
        ``whitelistLighter`` / ``allowReceiver`` / ``isAllowedReceiver``.

    :param owner:
        Guard owner address (used by the default broadcaster).

    :param deployment:
        Lighter deployment configuration (contract + USDC addresses).

    :param safe_address:
        The Safe address — the Lighter account owner and the allowed receiver.

    :param notes:
        Annotation stored in the whitelisting event logs.

    :param broadcast:
        Optional transaction broadcaster taking a bound contract function and
        returning a tx hash (lets the Lagoon flow reuse its own broadcaster).
        Defaults to ``func.transact({"from": owner})`` + success assertion.

    :return:
        Lagoon-independent :py:class:`LighterWhitelistEntry` rows.
    """

    if broadcast is None:
        broadcast = _default_broadcast(web3, owner)

    safe_address = Web3.to_checksum_address(safe_address)
    whitelist, entries = build_lighter_whitelist_call(web3, module, deployment, notes, fresh_guard=True)
    broadcast(whitelist)

    # Only add the Safe as a receiver if it is not already whitelisted, to avoid
    # emitting a duplicate receiver event (setup_guard does this globally).
    if not module.functions.isAllowedReceiver(safe_address).call():
        broadcast(module.functions.allowReceiver(safe_address, notes))
        entries.append(LighterWhitelistEntry("Lighter", "Safe receiver", safe_address))

    logger.info("Lighter whitelisting complete: %d entries", len(entries))
    return entries
