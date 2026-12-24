"""Deploy new Lagoon vaults.

Lagoon automatised vault consists of

- Safe multisig - we use 1.4.1 here
- Vault module
- Lagoon protocol smart contracts
- TradingStrategyModuleV0 module enabling guarded automated trade executor for the Safe
- Support deployments with Forge and Etherscan verification

The Safe starts as a 1-of-1 deployer-owned multisig. Requested owners and the
final threshold are configured during deployment; the deployer remains an owner.
"""

import copy
import json
import logging
import os
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from decimal import Decimal
from io import StringIO
from pathlib import Path
from pprint import pformat
from typing import TYPE_CHECKING, Any, Callable, Literal

import eth_abi
from eth_account.signers.local import LocalAccount
from eth_typing import BlockNumber, HexAddress
from hexbytes import HexBytes
from safe_eth.safe.safe import Safe
from web3 import Web3
from web3._utils.events import EventLogErrorFlags
from web3.contract import Contract
from web3.contract.contract import ContractFunction
from web3.exceptions import ContractLogicError

from eth_defi.aave_v3.deployment import AaveV3Deployment
from eth_defi.abi import ZERO_ADDRESS, ZERO_ADDRESS_STR, encode_function_call, encode_multicalls, get_deployed_contract
from eth_defi.cctp.whitelist import CCTPDeployment
from eth_defi.cow.constants import COWSWAP_SETTLEMENT, COWSWAP_VAULT_RELAYER
from eth_defi.deploy import deploy_contract
from eth_defi.erc_4626.classification import create_vault_instance, detect_vault_features
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.atoma.vault import AtomaVault
from eth_defi.erc_4626.vault_protocol.lagoon.beacon_proxy import deploy_beacon_proxy
from eth_defi.erc_4626.vault_protocol.lagoon.funding import fund_lagoon_vault
from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonSatelliteVault, LagoonVault
from eth_defi.erc_4626.vault_protocol.shift.vault import ShiftVault
from eth_defi.erc_4626.vault_protocol.t3tris.vault import T3trisVault
from eth_defi.erc_4626.vault_protocol.upshift.deployment import fetch_upshift_guard_calls
from eth_defi.erc_4626.vault_protocol.upshift.vault import UpshiftVault
from eth_defi.foundry.forge import deploy_contract_with_forge
from eth_defi.gas import apply_gas, estimate_gas_price
from eth_defi.gmx.whitelist import GMXDeployment, resolve_gmx_market_labels
from eth_defi.hotwallet import HotWallet
from eth_defi.hyperliquid.block import HYPEREVM_FAST_BLOCK_GAS_LIMIT
from eth_defi.hyperliquid.core_writer import CORE_DEPOSIT_WALLET, CORE_WRITER_ADDRESS
from eth_defi.hyperliquid.guard_whitelist import get_core_deposit_wallet
from eth_defi.lighter.activation import create_activation_report, record_activation
from eth_defi.lighter.api import LIGHTER_MIN_MAINNET_USDC, wait_for_lighter_account, wait_for_lighter_api_key, wait_for_lighter_collateral
from eth_defi.lighter.api_key import LighterApiKey
from eth_defi.lighter.api_key import generate_lighter_api_key as generate_lighter_api_key_pair
from eth_defi.lighter.constants import LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID
from eth_defi.lighter.deployment import LighterDeployment, setup_lighter_whitelisting
from eth_defi.lighter.lagoon import deposit_usdc_from_lagoon_safe_into_lighter
from eth_defi.lighter.pubkey import MAX_API_KEY_INDEX, MIN_API_KEY_INDEX, execute_change_pubkey
from eth_defi.lighter.sdk import import_lighter_sdk
from eth_defi.lighter.session import LighterSession, create_lighter_session
from eth_defi.lighter.sub_account import LIGHTER_MAX_SUB_ACCOUNTS, create_lighter_sub_accounts
from eth_defi.provider.anvil import is_anvil
from eth_defi.safe.deployment import (
    DEFAULT_TX_CONFIRMATION_TIMEOUT,
    add_new_safe_owners,
    assert_safe_fallback_handler_disabled,
    deploy_safe,
    deploy_safe_with_deterministic_address,
    fetch_safe_deployment,
)
from eth_defi.safe.execute import execute_safe_tx
from eth_defi.token import WRAPPED_NATIVE_TOKEN, fetch_erc20_details, get_wrapped_native_token_address
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.tx import get_tx_broadcast_data
from eth_defi.uniswap_v2.deployment import UniswapV2Deployment
from eth_defi.uniswap_v3.deployment import UniswapV3Deployment
from eth_defi.utils import chunked
from eth_defi.vault.base import VaultSpec
from eth_defi.velora.api import get_augustus_swapper, get_token_transfer_proxy

if TYPE_CHECKING:
    from eth_defi.erc_4626.vault_protocol.lagoon.lighter import LagoonLighterActivation

logger = logging.getLogger(__name__)

DEFAULT_RATE_UPDATE_COOLDOWN = 86400

#: Default fixed window for the asset-manager's gross Lagoon settlement budget.
DEFAULT_LAGOON_SETTLEMENT_WINDOW = 24 * 60 * 60

#: Initial Lagoon subscription for a Lighter-enabled vault.
#:
#: The minimum: it pays exactly the Lighter activation deposit, which is the
#: 1 USDC minimum of a direct Ethereum deposit, so the Safe holds no USDC
#: after deployment. Add operating capital through a normal Lagoon
#: subscription afterwards.
LIGHTER_BOOTSTRAP_SUBSCRIPTION = LIGHTER_MIN_MAINNET_USDC

DEFAULT_MANAGEMENT_RATE = 200

DEFAULT_PERFORMANCE_RATE = 2000

#: Earliest GuardV0 internal ABI version with the complete Lagoon v0.5
#: asset-manager settlement safety policy: cumulative gross cap plus window.
LAGOON_SETTLEMENT_LIMIT_INTERNAL_VERSION = 4

#: Earliest GuardV0 internal ABI version with ``whitelistT3tris()``.
T3TRIS_GUARD_INTERNAL_VERSION = 5

#: Safety multiplier applied to the node ``eth_estimateGas`` result for guard
#: setup / deployment broadcasts.
#:
#: Some L2s — Arbitrum in particular — under-estimate ``eth_estimateGas`` for
#: simple guard-configuration calls (e.g. ``allowReceiver``), causing the
#: transaction to revert onchain with "out of gas" even though the estimate
#: was accepted.  A multiplier on the estimate avoids this; the sender is still
#: only charged for gas actually used, so over-provisioning the limit is free.
DEFAULT_DEPLOYMENT_GAS_MULTIPLIER = 2.0

#: Maximum explicit Hypercore native vaults whitelisted in one GuardV0
#: multicall. HyperEVM fast blocks have a 2M gas limit, so do not use the
#: caller-configurable generic multicall chunk size here.
#: The 40-vault batch, including CoreWriter and USDC setup, is regression-tested
#: to consume less than 2M gas on the fixed HyperEVM fork.
HYPERCORE_MULTICALL_CHUNK_SIZE = 40

#: Maximum ERC-4626 vaults whitelisted in one GuardV0 multicall on HyperEVM.
#: ``whitelistERC4626()`` writes about 30 fresh storage slots per vault (its
#: call sites, approval destination and both tokens), roughly 750k gas, so
#: three vaults already exceed the 2M gas of a HyperEVM fast block, where guard
#: configuration runs. The generic ``multicall_chunk_size`` of 40 cannot apply.
HYPEREVM_ERC_4626_MULTICALL_CHUNK_SIZE = 2

#: Dense allow-lists can exceed mainnet transaction limits once the gas
#: estimate is doubled. The ECO rehearsal measured signed limits above
#: 60M on Arbitrum and 41M on Monad with the default batch size.
GAS_LIMITED_ERC_4626_MULTICALL_CHUNK_SIZE = 10

#: Maximum wait for a load-balanced read RPC to observe activation funding.
LIGHTER_ACTIVATION_BALANCE_TIMEOUT = 120

#: Delay between Safe-balance reads after Lagoon settlement.
LIGHTER_ACTIVATION_BALANCE_POLL_SECONDS = 5


CONTRACTS_ROOT = Path(os.path.dirname(__file__)) / ".." / ".." / ".." / ".." / "contracts"

DEFAULT_LAGOON_VAULT_ABI = "v0.5.0/Vault.sol"

#: Packaged ABI for the only Lagoon version whose settlement balance invariant
#: is currently enforced by LagoonLib.
DEFAULT_LAGOON_VAULT_JSON = "lagoon/v0.5.0/Vault.json"

#: Packaged ABI for the unsupported pre-v0.5 Lagoon deployment path.
LEGACY_LAGOON_VAULT_JSON = "lagoon/Vault.json"


def _validate_lagoon_settlement_limit_config(
    max_settlement_amount: Decimal | None,
    settlement_window: int,
    vault_abi: str,
    satellite_chain: bool,
) -> None:
    """Validate whether a public deployment can enforce settlement safety.

    Settlement enforcement currently relies on the stock Lagoon v0.5 balance
    directions and an execution-aware Safe module. Reject other vault ABIs and
    satellite deployments rather than accepting a policy which cannot run.

    :param max_settlement_amount:
        Human-readable underlying-token limit, or ``None`` for unlimited mode.
    :param settlement_window:
        Fixed duration in seconds for the cumulative gross settlement budget.
        Used only when ``max_settlement_amount`` enables the safety feature.
    :param vault_abi:
        Packaged Lagoon vault ABI selected by the deployment.
    :param satellite_chain:
        Whether this deployment intentionally omits the Lagoon vault.
    """
    if max_settlement_amount is None:
        return

    assert isinstance(max_settlement_amount, Decimal), "max_settlement_amount must be Decimal"
    assert max_settlement_amount.is_finite(), "max_settlement_amount must be finite"
    assert max_settlement_amount >= 0, "max_settlement_amount cannot be negative"
    assert type(settlement_window) is int, "settlement_window must be an int number of seconds"
    assert settlement_window > 0, "settlement_window must be positive when max_settlement_amount is configured"
    assert vault_abi == DEFAULT_LAGOON_VAULT_JSON, f"max_settlement_amount requires the stock Lagoon v0.5 vault ABI {DEFAULT_LAGOON_VAULT_JSON}, got {vault_abi}"
    assert not satellite_chain, "max_settlement_amount cannot be configured on a satellite chain without a Lagoon vault"


def should_enable_hypercore_guard(
    *,
    chain_id: int,
    any_hypercore_vault: bool,
    hypercore_vaults: list[HexAddress | str] | None,
) -> bool:
    """Should Hypercore guard support be enabled for this deployment.

    ``any_hypercore_vault=True`` intentionally bypasses only the per-vault
    Hypercore address check. Hypercore deposits and withdrawals still require
    CoreWriter actions, the CoreDepositWallet approval/target, and ERC-20
    token validation to be explicitly whitelisted.

    :param chain_id:
        EVM chain ID for the deployment.
    :param any_hypercore_vault:
        Whether to enable the narrow dynamic Hypercore vault policy.
    :param hypercore_vaults:
        Explicit Hypercore vault addresses, if any.
    :return:
        ``True`` when the deployment must install Hypercore guard rules.
    """
    return bool(hypercore_vaults) or (any_hypercore_vault and chain_id in CORE_DEPOSIT_WALLET)


def validate_hypercore_guard_config(
    *,
    chain_id: int,
    any_hypercore_vault: bool,
    hypercore_vaults: list[HexAddress | str] | None,
) -> None:
    """Reject ambiguous or unsupported Hypercore guard configuration.

    The dynamic policy cannot be combined with an explicit list: the former
    permits every native vault, so retaining the latter would mislead an
    operator into believing it constrains CoreWriter action-2 transfers.

    :param chain_id:
        EVM chain ID for the deployment.
    :param any_hypercore_vault:
        Whether to enable the dynamic native-vault policy.
    :param hypercore_vaults:
        Explicit Hypercore vault addresses, if any.
    :return:
        ``None``. Raises :class:`AssertionError` for invalid configuration.
    """
    if any_hypercore_vault:
        assert not hypercore_vaults, "any_hypercore_vault cannot be combined with hypercore_vaults; omit the explicit list"

    if any_hypercore_vault or hypercore_vaults:
        assert chain_id in CORE_DEPOSIT_WALLET, f"Hypercore guard is only supported on HyperEVM, got chain {chain_id}"


# struct InitStruct {
#     IERC20 underlying;
#     string name;
#     string symbol;
#     address safe;
#     address whitelistManager;
#     address valuationManager;
#     address admin;
#     address feeReceiver;
#     uint16 managementRate;
#     uint16 performanceRate;
#     bool enableWhitelist;
#     uint256 rateUpdateCooldown;
# }


@dataclass(slots=True)
class LagoonDeploymentParameters:
    """Capture core parameters needed to deploy a Lagoon vault"""

    underlying: HexAddress
    name: str
    symbol: str
    safe: str | None = None
    whitelistManager: str | None = None
    valuationManager: str | None = None
    admin: str = None
    feeReceiver: str = None
    feeRegistry: str = None

    #: Integer basis points match the rate expected by Lagoon initialisation.
    managementRate: int = DEFAULT_MANAGEMENT_RATE

    #: Performance-fee rate in basis points, passed unchanged to Lagoon.
    performanceRate: int = DEFAULT_PERFORMANCE_RATE
    enableWhitelist: bool = False

    #: Fee-rate update cooldown in seconds.
    rateUpdateCooldown: int = DEFAULT_RATE_UPDATE_COOLDOWN

    #: If set None, then autoresolve
    wrappedNativeToken: HexAddress | None = None

    def __post_init__(self):
        if self.underlying:
            assert self.underlying.startswith("0x"), f"Underlying token address must be a valid hex address, got {self.underlying}"
            self.underlying = Web3.to_checksum_address(self.underlying)

        if self.managementRate:
            assert isinstance(self.managementRate, int)

    def as_solidity_struct(self) -> dict:
        # Return Vault.InitStruct to be passed to the constructor
        return asdict(self)

    def as_solidity_struct_v_0_1_0(self) -> list:
        parameters = asdict(self)
        return [
            parameters["underlying"],
            parameters["name"],
            parameters["symbol"],
            parameters["safe"],
            parameters["whitelistManager"],
            parameters["valuationManager"],
            parameters["admin"],
            parameters["feeReceiver"],
            parameters["feeRegistry"],
            parameters["wrappedNativeToken"],
            parameters["managementRate"],
            parameters["performanceRate"],
            parameters["enableWhitelist"],
            parameters["rateUpdateCooldown"],
        ]
        # Return Vault.InitStruct to be passed to the constructor
        #     struct InitStruct {

    #         IERC20 underlying;
    #         string name;
    #         string symbol;
    #         address safe;
    #         address whitelistManager;
    #         address valuationManager;
    #         address admin;
    #         address feeReceiver;
    #         address feeRegistry;
    #         address wrappedNativeToken;
    #         uint16 managementRate;
    #         uint16 performanceRate;
    #         bool enableWhitelist;
    #         uint256 rateUpdateCooldown;
    #     }

    def as_abi_encoded_bytes(self) -> HexBytes:
        """Return Lagoon vault initialization struct ABI encoded.

        - Before was passed as is, was changed to ABI encoded bytes in Lagoon v0.5.0.
        - Does **not** include wrappedNativeToken
        - Does **not** include feeRegistry, as it is passed separately.
        """
        abi_types = [
            "address",  # underlying (IERC20)
            "string",  # name
            "string",  # symbol
            "address",  # safe
            "address",  # whitelistManager
            "address",  # valuationManager
            "address",  # admin
            "address",  # feeReceiver
            "uint16",  # managementRate
            "uint16",  # performanceRate
            "bool",  # enableWhitelist
            "uint256",  # rateUpdateCooldown
        ]

        export_data = {"underlying": self.underlying, "name": self.name, "symbol": self.symbol, "safe": self.safe, "whitelistManager": self.whitelistManager, "valuationManager": self.valuationManager, "admin": self.admin, "feeReceiver": self.feeReceiver, "managementRate": self.managementRate, "performanceRate": self.performanceRate, "enableWhitelist": self.enableWhitelist, "rateUpdateCooldown": self.rateUpdateCooldown}

        abi_data = list(export_data.values())
        assert len(abi_data) == len(abi_types), f"ABI data length {len(abi_data)} does not match ABI types length {len(abi_types)}"
        return eth_abi.encode(abi_types, abi_data)

    def get_create_vault_proxy_arguments(self) -> list[Any]:
        """For createVaultProxy()"""
        export_data = {"underlying": self.underlying, "name": self.name, "symbol": self.symbol, "safe": self.safe, "whitelistManager": self.whitelistManager, "valuationManager": self.valuationManager, "admin": self.admin, "feeReceiver": self.feeReceiver, "managementRate": self.managementRate, "performanceRate": self.performanceRate, "enableWhitelist": self.enableWhitelist, "rateUpdateCooldown": self.rateUpdateCooldown}
        return list(export_data.values())


@dataclass(slots=True)
class LagoonConfig:
    """Configuration for Lagoon vault deployment.

    Captures all parameters needed to deploy a Lagoon vault except the
    chain connection (``web3``) and deployer account.

    Can be passed to :func:`deploy_automated_lagoon_vault` (single chain)
    or :func:`deploy_multichain_lagoon_vault` (multiple chains).

    The optional :attr:`max_settlement_amount` is a Guard safety policy, not a
    Lagoon vault initialisation parameter. It is therefore kept on this
    deployment configuration instead of :class:`LagoonDeploymentParameters`.
    When configured, deployment binds the Guard to the stock Lagoon v0.5
    vault's underlying token and pending-deposit Silo, and enables atomic
    post-call validation in ``TradingStrategyModuleV0``.

    The safety feature controls cumulative gross underlying-token movement in
    one fixed settlement window.
    Deposit assets moving from the Silo to the Safe and redemption assets
    moving from the Safe to the vault are added rather than netted. The paired
    :attr:`settlement_window` defaults to 24 hours. Empty settlements neither
    start nor alter a window. The policy does not
    validate the NAV supplied to Lagoon. Safe governance can still settle
    directly without going through the asset-manager module.
    """

    #: Vault parameters (name, symbol, underlying token, fees)
    parameters: LagoonDeploymentParameters

    #: Addresses of Safe multisig owners
    safe_owners: list[HexAddress | str]

    #: Number of owner signatures required for Safe transactions
    safe_threshold: int

    #: Primary asset manager kept for backwards compatibility.
    #:
    #: Deprecated in favour of ``asset_managers``. When both are provided,
    #: ``asset_managers`` wins.
    asset_manager: HexAddress | None = None

    #: Addresses that manage vault assets and execute trades.
    #:
    #: All entries are whitelisted as guard senders. The first entry becomes
    #: the primary asset manager and is used as the Lagoon valuation manager
    #: unless ``parameters.valuationManager`` was explicitly set.
    #:
    #: The main use case today is splitting permissions between FreqTrade and
    #: GMX trading keys while keeping the same Guard rights. Future automated
    #: trading or operational workflows may reuse the same mechanism.
    asset_managers: list[HexAddress | str] | None = None

    #: Uniswap V2 deployment for router whitelisting
    uniswap_v2: UniswapV2Deployment | None = None

    #: Uniswap V3 deployment for router/quoter whitelisting
    uniswap_v3: UniswapV3Deployment | None = None

    #: Aave V3 deployment for lending whitelisting
    aave_v3: AaveV3Deployment | None = None

    #: Enable CowSwap settlement contract whitelisting
    cowswap: bool = False

    #: Enable Velora contract whitelisting
    velora: bool = False

    #: GMX perpetuals deployment for whitelisting
    gmx_deployment: GMXDeployment | None = None

    #: Lighter (zk-rollup perps DEX, Ethereum L1) deployment for whitelisting
    lighter_deployment: "LighterDeployment | None" = None

    #: Activate the Safe-owned Lighter account and register a trading API key.
    #:
    #: This Ethereum-only deployment ceremony funds the Safe through Lagoon,
    #: subscribes :data:`LIGHTER_BOOTSTRAP_SUBSCRIPTION` through Lagoon, transfers
    #: it to Lighter, then performs ``changePubKey`` before the requested
    #: Safe owners and threshold are configured. The deployer remains an owner,
    #: matching the existing Lagoon deployment flow.
    generate_lighter_api_key: bool = False

    #: User API-key slot to register during Lighter activation.
    lighter_api_key_index: int = MIN_API_KEY_INDEX

    #: Number of Lighter sub-accounts to create during activation.
    #:
    #: Each sub-account gets one API key at
    #: :attr:`lighter_sub_account_api_key_index` for an external trading
    #: process. Sub-accounts are not funded during deployment.
    #:
    #: The generated master and sub-account private keys exist only in the
    #: returned deployment object until the caller writes them out, so a
    #: failure after activation loses them.
    lighter_sub_account_count: int = 0

    #: Stable ids of the sub-accounts to create, in creation order; overrides the count.
    lighter_sub_account_labels: tuple[str, ...] = ()

    #: API-key slot registered on every created sub-account.
    lighter_sub_account_api_key_index: int = MIN_API_KEY_INDEX

    #: Called with each generated Lighter API key before it is registered.
    #:
    #: Receives the key and its role, ``master`` or ``sub-account <id>``.
    #: Deployment returns the keys only when it completes, so a caller that
    #: must not lose a registered key on a later failure saves it here, for
    #: example to a mode-0600 file. An exception aborts the deployment before
    #: the key is registered.
    lighter_api_key_callback: "Callable[[LighterApiKey, str], None] | None" = None

    #: CCTP V2 deployment for cross-chain USDC transfers
    cctp_deployment: CCTPDeployment | None = None

    #: Development and live-network rehearsal escape hatch for any ERC-20.
    #:
    #: Product deployments must provide ``assets`` and leave this disabled. It
    #: remains permitted on mainnet for testing because the helper cannot
    #: distinguish a rehearsal from a product deployment on the same network.
    #: With anyAsset enabled, GuardV0Base skips ERC-20 approval token/call-site
    #: checks and approvals are therefore unsafe for product asset managers.
    any_asset: bool = False

    #: Etherscan API key for contract verification
    etherscan_api_key: str | None = None

    #: Block explorer for contract verification
    verifier: Literal["etherscan", "blockscout", "sourcify", "oklink"] | None = None

    #: Custom block explorer URL
    verifier_url: str | None = None

    #: Use Forge for contract deployment
    use_forge: bool = False

    #: Delay between contract deployments (seconds) for nonce propagation
    between_contracts_delay_seconds: float = 5.0

    #: ERC-4626 vaults to whitelist for deposit/withdrawal
    erc_4626_vaults: list[ERC4626Vault] | None = None

    #: Deploy only the guard, skip vault deployment
    guard_only: bool = False

    #: Reuse an existing vault (requires guard_only=True)
    existing_vault_address: HexAddress | str | None = None

    #: Reuse an existing Safe instead of deploying a new one
    existing_safe_address: HexAddress | str | None = None

    #: Vault contract ABI file path
    vault_abi: str = DEFAULT_LAGOON_VAULT_JSON

    #: Use BeaconProxyFactory for vault deployment
    factory_contract: bool = True

    #: Deploy fresh Lagoon protocol (fee registry + vault implementation + factory)
    from_the_scratch: bool = False

    #: Maximum cumulative gross Lagoon v0.5 settlement in one asset-manager window.
    #:
    #: Expressed as a :class:`~decimal.Decimal` in human-readable underlying
    #: token units; for example, ``Decimal("10000")`` means 10,000 USDC for a
    #: USDC vault. Deployment converts this value to raw token units using the
    #: underlying token's onchain ``decimals()`` value.
    #:
    #: ``None`` is the backwards-compatible default and keeps Lagoon settlement
    #: unlimited. Zero is a valid strict cap which permits only a settlement
    #: with zero measured asset movement.
    #:
    #: The cap is supported only for a stock Lagoon v0.5 vault executed through
    #: its paired ``TradingStrategyModuleV0``. It must not be
    #: set for a legacy Lagoon ABI or a satellite-chain configuration, because
    #: neither has the execution-aware vault settlement path needed to enforce
    #: the post-call balance check.
    max_settlement_amount: Decimal | None = None

    #: Fixed duration of the cumulative gross settlement budget.
    #:
    #: Expressed in seconds and enforced only when ``max_settlement_amount`` is
    #: configured. The default is 24 hours. Empty settlements do not start,
    #: extend or reset the window. The value must be positive. Direct Safe
    #: governance calls bypass this module policy.
    settlement_window: int = DEFAULT_LAGOON_SETTLEMENT_WINDOW

    #: Hypercore native vault addresses to whitelist (HyperEVM only).
    #: When set, also whitelists CoreWriter and CoreDepositWallet.
    hypercore_vaults: list[HexAddress | str] | None = None

    #: Allow CoreWriter deposits and withdrawals for every Hypercore native
    #: vault. This narrowly bypasses the per-vault allowlist while preserving
    #: explicit ERC-20 approval and call-site validation. It is independent of
    #: and narrower than :attr:`any_asset`. Cannot be combined with
    #: :attr:`hypercore_vaults`, because an explicit list would not constrain
    #: the dynamic policy.
    any_hypercore_vault: bool = False

    #: ERC-20 token addresses to whitelist
    assets: list[HexAddress | str] | None = None

    #: CREATE2 salt for deterministic Safe address across chains
    safe_salt_nonce: int | None = None

    #: Override Safe ProxyFactory address (default: v1.4.1 canonical).
    #: See `Safe canonical deployments <https://github.com/safe-global/safe-deployments>`__
    #: and `Safe contract deployment docs <https://docs.safe.global/core-api/safe-contracts-deployment>`__.
    safe_proxy_factory_address: HexAddress | str | None = None

    #: Isolated directory for forge cache and output artifacts.
    #: Allows concurrent forge deployments from the same source tree.
    forge_cache_dir: Path | None = None

    #: Number of forge deploy retries on ``"contract was not deployed"`` errors.
    #: Only allowed on testnets.  Default: 1 (no retries).
    deploy_retries: int = 1

    #: When True, deploy only Safe + TradingStrategyModuleV0 guard (no vault).
    #: Used for satellite chains in multichain deployments where only the
    #: source chain needs a vault contract.
    satellite_chain: bool = False

    #: Admit generic vaults through the fixed v7 selector group.
    group_generic_vaults: bool = False

    #: With no external vaults on this chain, reserve the validator for future registration.
    #: None preserves this capability for legacy deployments and skips it in grouped mode.
    link_erc4626_lib: bool | None = None

    def __post_init__(self) -> None:
        """Normalise and validate the public deployment configuration.

        Populate the multi-key asset-manager configuration from the legacy
        single-key field and reject settlement-safety combinations which cannot
        be enforced by the deployed module topology.
        """
        if self.asset_managers is None and self.asset_manager is not None:
            self.asset_managers = [self.asset_manager]
        _validate_lagoon_settlement_limit_config(
            self.max_settlement_amount,
            self.settlement_window,
            self.vault_abi,
            self.satellite_chain,
        )


@dataclass(slots=True, frozen=True)
class WhitelistEntry:
    """A single guard whitelist entry recorded during deployment."""

    #: Category (e.g. "Uniswap V3 router", "ERC-4626 vault", "CCTP")
    kind: str

    #: Human-readable name (e.g. token symbol, vault name)
    name: str

    #: On-chain address, or empty string for non-address entries
    address: HexAddress | str = ""


@dataclass(slots=True, frozen=True)
class LighterSubAccountSetup:
    """A Lighter sub-account created and keyed during Lagoon deployment.

    The API key is meant for an external trading process, such as a Nautilus
    strategy. Its private key exists only in the deployment object returned
    by a successful deployment and is never written to deployment reports;
    the caller writes it out with :py:meth:`as_handover_dict`.
    """

    #: Sub-account index owned by the Safe's master account.
    account_index: int

    #: Registered API-key slot on the sub-account.
    api_key_index: int

    #: Private key for the external trading process, never in ``repr()``.
    private_key: str | None = field(repr=False)

    #: Registered 40-byte Lighter public key.
    public_key: str

    #: Safe ``changePubKey`` transaction hash for this sub-account.
    change_pubkey_tx_hash: str

    #: Stable id the strategy gave this sub-account, recorded in every report.
    label: str | None = None

    def as_public_dict(self) -> dict[str, Any]:
        """Return the public metadata of the sub-account.

        :return:
            JSON-serialisable fields without the private key.
        """
        return {
            "account_index": self.account_index,
            "api_key_index": self.api_key_index,
            "public_key": self.public_key,
            "change_pubkey_tx_hash": self.change_pubkey_tx_hash,
            "label": self.label,
        }

    def as_handover_dict(self, *, safe_address: HexAddress | str, vault_address: HexAddress | str | None) -> dict[str, Any]:
        """Return the secret-bearing record handed to the external trader.

        Write it only to a mode ``0600`` file.

        :param safe_address:
            Safe owning the Lighter account tree.
        :param vault_address:
            Lagoon vault address.
        :return:
            Public metadata plus the sub-account private key.
        """
        if not self.private_key:
            raise ValueError(f"Lighter sub-account {self.account_index} has no private key to hand over")
        return {
            **self.as_public_dict(),
            "safe_address": safe_address,
            "vault_address": vault_address,
            "private_key": self.private_key,
        }

    @classmethod
    def from_public_dict(cls, data: dict[str, Any]) -> "LighterSubAccountSetup":
        """Recreate redacted sub-account metadata.

        :param data:
            Output of :py:meth:`as_public_dict`.
        :return:
            Sub-account setup without a private key.
        """
        return cls(
            account_index=int(data["account_index"]),
            api_key_index=int(data["api_key_index"]),
            private_key=None,
            public_key=data["public_key"],
            change_pubkey_tx_hash=data["change_pubkey_tx_hash"],
            label=data.get("label"),
        )


@dataclass(slots=True, frozen=True)
class LighterAccountSetup:
    """Registered Lighter account details created by Lagoon deployment.

    The private key is present only on a successful in-memory deployment or a
    deliberately secret-bearing report. Redacted report hydration sets it to
    ``None``.
    """

    #: Lighter account owned by the deployed Safe.
    account_index: int

    #: Registered Lighter API-key slot.
    api_key_index: int

    #: Private key for downstream trading, never included in ``repr()``.
    private_key: str | None = field(repr=False)

    #: Registered 40-byte Lighter public key.
    public_key: str

    #: Fixed Lagoon-accounted amount deposited to activate Lighter.
    activation_amount: Decimal

    #: Lighter L1 deposit transaction hash.
    deposit_tx_hash: str

    #: Safe ``changePubKey`` transaction hash.
    change_pubkey_tx_hash: str

    #: Collateral observed by the Lighter public API after activation.
    observed_collateral: Decimal

    #: Sub-accounts created and keyed during activation, in creation order.
    sub_accounts: tuple[LighterSubAccountSetup, ...] = ()


@dataclass(slots=True, frozen=True)
class LagoonAutomatedDeployment:
    """Capture information of the lagoon automated deployment.

    - Have the deployment report for the users for diagnostics
    """

    chain_id: int

    #: The deployed Lagoon vault, or :class:`LagoonSatelliteVault` for satellite chains.
    vault: LagoonVault | LagoonSatelliteVault

    trading_strategy_module: Contract
    asset_managers: tuple[HexAddress, ...]
    valuation_manager: HexAddress
    multisig_owners: list[HexAddress]
    deployer: HexAddress
    block_number: BlockNumber
    parameters: LagoonDeploymentParameters

    #: Vault ABI file we use
    vault_abi: str

    #: The Safe multisig address, stored explicitly so it is available
    #: even on satellite chains where there is no vault contract.
    safe_address: HexAddress = None

    #: In redeploy guard, the old module
    old_trading_strategy_module: Contract | None = None

    #: Address of beacon proxy factory
    beacon_proxy_factory: HexAddress | None = None

    #: How much ETH deployment used
    gas_used: Decimal | None = None

    #: Salt nonce used for deterministic Safe proxy deployment.
    #:
    #: Recorded so the deployment can be reproduced or debugged later.
    #: ``None`` when deployed without a deterministic address (e.g. from-scratch testnet).
    safe_salt_nonce: int | None = None

    #: Items whitelisted on the guard during deployment.
    whitelisted_items: tuple[WhitelistEntry, ...] = ()

    #: Optional Lighter activation and API-key registration completed during deployment.
    lighter_account_setup: LighterAccountSetup | None = None

    #: Registration mode requested for this guard. Older records omit it.
    group_generic_vaults: bool | None = None

    #: Whether the deployer linked ERC4626Lib into this module. Older records omit it.
    erc4626_lib_linked: bool | None = None

    @property
    def safe(self) -> Safe:
        return self.vault.safe

    @property
    def asset_manager(self) -> HexAddress:
        """Get the primary asset manager.

        Kept for backwards compatibility with single-key deployments.
        """
        return self.asset_managers[0]

    @property
    def is_satellite(self) -> bool:
        """Whether this deployment is a satellite chain (Safe + guard only, no vault)."""
        return isinstance(self.vault, LagoonSatelliteVault)

    def is_asset_manager(self, address: HexAddress) -> bool:
        return self.trading_strategy_module.functions.isAllowedSender(address).call()

    def get_deployment_data(self) -> dict:
        """Get JSON data describing the deployment.

        Store all addresses etc.
        """
        fields = {
            "Deployer": self.deployer,
            "Safe": self.safe_address,
            "Beacon proxy factory": self.beacon_proxy_factory,
            "Trading strategy module": self.trading_strategy_module.address,
            "Asset manager": self.asset_manager,
            "Asset managers": ", ".join(self.asset_managers),
            "Valuation manager": self.valuation_manager,
            "Multisig owners": ", ".join(self.multisig_owners),
            "Block number": f"{self.block_number:,}",
            "Performance fee": f"{self.parameters.performanceRate / 100:,} %",
            "Management fee": f"{self.parameters.managementRate / 100:,} %",
            "ABI": self.vault_abi,
            "Gas used": float(self.gas_used) if self.gas_used else 0.0,
            "Safe salt nonce": self.safe_salt_nonce,
            "Group generic vaults": self.group_generic_vaults,
            "ERC4626Lib linked": self.erc4626_lib_linked,
        }

        if self.lighter_account_setup is not None:
            fields.update(
                {
                    "Lighter account": self.lighter_account_setup.account_index,
                    "Lighter API-key index": self.lighter_account_setup.api_key_index,
                    "Lighter public key": self.lighter_account_setup.public_key,
                    "Lighter collateral": self.lighter_account_setup.observed_collateral,
                }
            )
            if self.lighter_account_setup.sub_accounts:
                fields["Lighter sub-accounts"] = ", ".join(str(sub.account_index) for sub in self.lighter_account_setup.sub_accounts)

        if not self.is_satellite:
            vault = self.vault
            fields["Vault"] = vault.address
            fields["Underlying token"] = vault.underlying_token.address
            fields["Underlying symbol"] = vault.underlying_token.symbol
            fields["Share token"] = vault.share_token.address
            fields["Share token symbol"] = vault.share_token.symbol
        else:
            fields["Vault"] = "N/A (satellite chain)"

        return fields

    def as_json_friendly_dict(self, *, include_secrets: bool = False) -> dict[str, Any]:
        """Get JSON-serialisable deployment data.

        :class:`LagoonAutomatedDeployment` contains live Web3 contract and
        vault objects that cannot be written to JSON directly. This method
        captures the deployment as plain JSON values, keeping enough addresses
        and parameters to reconstruct the deployment object with
        :py:meth:`from_json_friendly_dict`.

        :param include_secrets:
            Include the Lighter API private key. Use this only for a local file
            created with restrictive permissions.

        :return:
            JSON-serialisable Lagoon deployment information.
        """
        data = {
            "chain_id": self.chain_id,
            "is_satellite": self.is_satellite,
            "vault_address": None,
            "safe_address": self.safe_address,
            "trading_strategy_module_address": self.trading_strategy_module.address,
            "old_trading_strategy_module_address": self.old_trading_strategy_module.address if self.old_trading_strategy_module else None,
            "asset_manager": self.asset_manager,
            "asset_managers": list(self.asset_managers),
            "valuation_manager": self.valuation_manager,
            "multisig_owners": list(self.multisig_owners),
            "deployer": self.deployer,
            "block_number": int(self.block_number),
            "parameters": asdict(self.parameters),
            "vault_abi": self.vault_abi,
            "beacon_proxy_factory": self.beacon_proxy_factory,
            "gas_used": str(self.gas_used) if self.gas_used is not None else None,
            "safe_salt_nonce": self.safe_salt_nonce,
            "group_generic_vaults": self.group_generic_vaults,
            "erc4626_lib_linked": self.erc4626_lib_linked,
            "whitelisted_items": [asdict(entry) for entry in self.whitelisted_items],
            "lighter_account_setup": None,
        }

        if self.lighter_account_setup is not None:
            lighter_data = {
                "account_index": self.lighter_account_setup.account_index,
                "api_key_index": self.lighter_account_setup.api_key_index,
                "public_key": self.lighter_account_setup.public_key,
                "activation_amount": str(self.lighter_account_setup.activation_amount),
                "deposit_tx_hash": self.lighter_account_setup.deposit_tx_hash,
                "change_pubkey_tx_hash": self.lighter_account_setup.change_pubkey_tx_hash,
                "observed_collateral": str(self.lighter_account_setup.observed_collateral),
                # Sub-account keys belong to the external trader. They are
                # never part of a deployment report, even a secret-bearing one;
                # see LighterSubAccountSetup.as_handover_dict().
                "sub_accounts": [sub.as_public_dict() for sub in self.lighter_account_setup.sub_accounts],
            }
            if include_secrets:
                lighter_data["private_key"] = self.lighter_account_setup.private_key
            data["lighter_account_setup"] = lighter_data

        if not self.is_satellite:
            vault = self.vault
            data.update(
                {
                    "vault_address": vault.address,
                    "underlying_token_address": vault.underlying_token.address,
                    "underlying_token_symbol": vault.underlying_token.symbol,
                    "share_token_address": vault.share_token.address,
                    "share_token_symbol": vault.share_token.symbol,
                }
            )

        return data

    def write_json_file(self, path: Path, *, include_secrets: bool = False) -> None:
        """Create a private deployment-report file without overwriting data.

        Deployment reports may contain API private keys when explicitly
        requested, so both redacted and secret-bearing files are created with
        mode ``0600``. The exclusive create also prevents accidental loss of a
        previous report.

        :param path:
            New report path. Its parent directory is created when needed.
        :param include_secrets:
            Include the Lighter API private key in the report.
        :return:
            ``None`` after the complete JSON document is written.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.as_json_friendly_dict(include_secrets=include_secrets), indent=2, sort_keys=True) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as report_file:
            report_file.write(payload)

    @classmethod
    def from_json_friendly_dict(cls, web3: Web3, data: dict[str, Any]) -> "LagoonAutomatedDeployment":
        """Recreate deployment information from JSON data.

        This recreates the live Web3 contract and vault reader objects from
        addresses stored by :py:meth:`as_json_friendly_dict`. The payload may
        contain a Lighter private key only when its writer explicitly requested
        secret-bearing output; it never contains signed transactions.

        :param web3:
            Web3 connection for the deployment chain.

        :param data:
            JSON data produced by :py:meth:`as_json_friendly_dict`.

        :return:
            Hydrated Lagoon deployment information.
        """
        required_keys = {
            "chain_id",
            "is_satellite",
            "safe_address",
            "trading_strategy_module_address",
            "asset_managers",
            "valuation_manager",
            "multisig_owners",
            "deployer",
            "block_number",
            "parameters",
            "vault_abi",
        }
        missing = sorted(key for key in required_keys if key not in data)
        if missing:
            msg = f"Lagoon deployment JSON is missing required keys: {', '.join(missing)}"
            raise ValueError(msg)

        chain_id = int(data["chain_id"])
        if chain_id != web3.eth.chain_id:
            msg = f"Lagoon deployment JSON is for chain {chain_id}, but Web3 is connected to chain {web3.eth.chain_id}"
            raise ValueError(msg)

        module_address = Web3.to_checksum_address(data["trading_strategy_module_address"])
        module = get_deployed_contract(web3, "safe-integration/TradingStrategyModuleV0.json", module_address)
        old_module_address = data.get("old_trading_strategy_module_address")
        old_module = get_deployed_contract(web3, "safe-integration/TradingStrategyModuleV0.json", Web3.to_checksum_address(old_module_address)) if old_module_address else None

        if data["is_satellite"]:
            vault = LagoonSatelliteVault(
                web3,
                safe_address=Web3.to_checksum_address(data["safe_address"]),
                trading_strategy_module_address=module_address,
            )
        else:
            vault_address = data.get("vault_address")
            if not vault_address:
                msg = "Lagoon deployment JSON for a vault deployment must contain vault_address"
                raise ValueError(msg)
            vault = LagoonVault(
                web3,
                VaultSpec(chain_id, Web3.to_checksum_address(vault_address)),
                trading_strategy_module_address=module_address,
                vault_abi=data["vault_abi"],
                features={ERC4626Feature.lagoon_like, ERC4626Feature.erc_7540_like},
                default_block_identifier="latest",
                require_denomination_token=True,
            )

        lighter_data = data.get("lighter_account_setup")
        lighter_account_setup = None
        if lighter_data is not None:
            lighter_account_setup = LighterAccountSetup(
                account_index=int(lighter_data["account_index"]),
                api_key_index=int(lighter_data["api_key_index"]),
                private_key=lighter_data.get("private_key"),
                public_key=lighter_data["public_key"],
                activation_amount=Decimal(lighter_data["activation_amount"]),
                deposit_tx_hash=lighter_data["deposit_tx_hash"],
                change_pubkey_tx_hash=lighter_data["change_pubkey_tx_hash"],
                observed_collateral=Decimal(lighter_data["observed_collateral"]),
                sub_accounts=tuple(LighterSubAccountSetup.from_public_dict(sub) for sub in lighter_data.get("sub_accounts", [])),
            )

        return cls(
            chain_id=chain_id,
            vault=vault,
            trading_strategy_module=module,
            asset_managers=tuple(Web3.to_checksum_address(address) for address in data["asset_managers"]),
            valuation_manager=Web3.to_checksum_address(data["valuation_manager"]),
            multisig_owners=[Web3.to_checksum_address(address) for address in data["multisig_owners"]],
            deployer=Web3.to_checksum_address(data["deployer"]),
            block_number=BlockNumber(int(data["block_number"])),
            parameters=LagoonDeploymentParameters(**data["parameters"]),
            vault_abi=data["vault_abi"],
            safe_address=Web3.to_checksum_address(data["safe_address"]) if data["safe_address"] else None,
            old_trading_strategy_module=old_module,
            beacon_proxy_factory=Web3.to_checksum_address(data["beacon_proxy_factory"]) if data.get("beacon_proxy_factory") else None,
            gas_used=Decimal(data["gas_used"]) if data.get("gas_used") else None,
            safe_salt_nonce=data.get("safe_salt_nonce"),
            group_generic_vaults=data.get("group_generic_vaults"),
            erc4626_lib_linked=data.get("erc4626_lib_linked"),
            whitelisted_items=tuple(WhitelistEntry(**entry) for entry in data.get("whitelisted_items", [])),
            lighter_account_setup=lighter_account_setup,
        )

    def pformat(self) -> str:
        """Return pretty print of deployment info."""
        fields = self.get_deployment_data()
        # https://stackoverflow.com/a/17330263/315168
        io = StringIO()
        print("{:<30} {:30}".format("Key", "Label"), file=io)
        for k, v in fields.items():
            value = str(v) if isinstance(v, bool) else v or "-"
            print("{:<30} {:<30}".format(k, value), file=io)

        return io.getvalue()

    def format_whitelisted_items(self, indent: str = "    ") -> str:
        """Format whitelisted items as a human-readable string."""
        if not self.whitelisted_items:
            return f"{indent}(none)"
        lines = []
        for entry in self.whitelisted_items:
            if entry.address:
                lines.append(f"{indent}{entry.kind}: {entry.name} ({entry.address})")
            else:
                lines.append(f"{indent}{entry.kind}: {entry.name}")
        return "\n".join(lines)


@dataclass(slots=True, frozen=True)
class LagoonMultichainDeployment:
    """Result of deploying Lagoon vaults across multiple chains with a shared deterministic Safe.

    All vaults share the same deterministic Safe address created via CREATE2
    with the same salt nonce on each chain.
    """

    #: The deterministic Safe address shared by all chains
    safe_address: HexAddress

    #: Per-chain deployment results keyed by chain name (lowercase)
    deployments: dict[str, LagoonAutomatedDeployment]

    #: The salt nonce used for deterministic Safe deployment
    safe_salt_nonce: int

    #: Redacted bootstrap funding, absent on legacy deployments.
    lighter_funding: dict[str, Any] | None = None

    #: Protected progress/key backup location, never the key itself.
    activation_report_path: Path | None = None

    def as_json_friendly_dict(self, *, include_secrets: bool = False) -> dict[str, Any]:
        """Serialise addresses and funding, omitting API keys by default.

        :param include_secrets: Explicit opt-in for protected report export.
        :return: JSON-compatible complete multichain report.
        """
        return {
            "safe_address": self.safe_address,
            "safe_salt_nonce": self.safe_salt_nonce,
            "deployments": {name: value.as_json_friendly_dict(include_secrets=include_secrets) for name, value in self.deployments.items()},
            "lighter_funding": self.lighter_funding,
            "activation_report_path": str(self.activation_report_path) if self.activation_report_path else None,
        }

    @classmethod
    def from_json_friendly_dict(cls, chain_web3: dict[str, Web3], data: dict[str, Any]) -> "LagoonMultichainDeployment":
        """Hydrate both old reports and reports with satellite funding metadata.

        :param chain_web3: Connections matching the report's chain names.
        :param data: JSON-compatible deployment report.
        :return: Deployment metadata; hydration never resumes transactions.
        """
        return cls(
            safe_address=data["safe_address"],
            deployments={name: LagoonAutomatedDeployment.from_json_friendly_dict(chain_web3[name], value) for name, value in data["deployments"].items()},
            safe_salt_nonce=data["safe_salt_nonce"],
            lighter_funding=data.get("lighter_funding"),
            activation_report_path=Path(data["activation_report_path"]) if data.get("activation_report_path") else None,
        )


def _normalise_asset_managers(
    asset_manager: HexAddress | str | None,
    asset_managers: list[HexAddress | str] | tuple[HexAddress | str, ...] | None,
) -> tuple[HexAddress, ...]:
    """Normalise single- and multi-key asset manager inputs.

    ``asset_managers`` is the preferred input. ``asset_manager`` is kept as a
    backwards-compatible fallback for older call sites.

    The primary use case today is allowing separate FreqTrade and GMX trading
    keys to share the same Guard permissions while keeping a single Lagoon
    valuation manager. Other multi-key workflows may be added later.

    An explicitly passed empty ``asset_managers`` list is treated the same as
    ``None`` and will fail with the validation assert below.
    """
    raw_addresses: list[HexAddress | str]

    if asset_managers:
        raw_addresses = list(asset_managers)
    elif asset_manager:
        raw_addresses = [asset_manager]
    else:
        raw_addresses = []

    assert raw_addresses, "At least one asset manager address must be provided"

    seen: set[HexAddress] = set()
    normalised: list[HexAddress] = []
    for address in raw_addresses:
        checksum = Web3.to_checksum_address(address)
        if checksum in seen:
            continue
        seen.add(checksum)
        normalised.append(checksum)

    assert normalised, "At least one asset manager address must remain after normalisation"
    return tuple(normalised)


def deploy_lagoon_protocol_registry(
    web3: Web3,
    deployer: HotWallet,
    safe: Safe,
    broadcast_func: Callable,
    etherscan_api_key: str = None,
    verifier: Literal["etherscan", "blockscout", "sourcify", "oklink"] | None = None,
    verifier_url: str | None = None,
    cache_dir: Path | None = None,
    deploy_retries: int = 1,
) -> Contract:
    """Deploy a fee registry contract.

    - This is referred by all Lagoon deployments
    """

    logger.info("Deploying ProtocolRegistry for Lagoon")

    _broadcast = broadcast_func
    use_big_blocks = web3.eth.chain_id in (998, 999)

    lagoon_folder = CONTRACTS_ROOT / "lagoon-v0"
    full_path = CONTRACTS_ROOT / "lagoon-v0/src/protocol-v2/ProtocolRegistry.sol"
    full_path = full_path.resolve()

    assert full_path.exists(), f"Does not exist: {full_path}"

    if use_big_blocks:
        from eth_defi.hyperliquid.block import big_blocks_for_deployment

        big_block_context = big_blocks_for_deployment(web3, deployer.private_key.hex())
    else:
        big_block_context = nullcontext()

    with big_block_context:
        contract, tx_hash = deploy_contract_with_forge(
            web3,
            lagoon_folder,
            "protocol-v2/ProtocolRegistry.sol",
            "ProtocolRegistry",
            deployer=deployer,
            constructor_args=["false"],
            etherscan_api_key=etherscan_api_key,
            verifier=verifier,
            verifier_url=verifier_url,
            contract_file_out="ProtocolRegistry.sol",
            verbose=True,
            cache_dir=cache_dir,
            deploy_retries=deploy_retries,
        )

    time.sleep(4)
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    #     function initialize(address initialOwner, address _protocolFeeReceiver) public initializer {
    #         __Ownable_init(initialOwner);
    #         FeeRegistryStorage storage $ = _getFeeRegistryStorage();
    #         $.protocolFeeReceiver = _protocolFeeReceiver;
    #     }
    tx_hash = _broadcast(
        contract.functions.initialize(
            safe.address,
            safe.address,
        )
    )
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    return contract


def deploy_fresh_lagoon_protocol(
    web3: Web3,
    deployer: HotWallet,
    safe: Safe,
    broadcast_func: Callable,
    etherscan_api_key: str = None,
    verifier: Literal["etherscan", "blockscout", "sourcify", "oklink"] | None = None,
    verifier_url: str | None = None,
    forge_sync_delay=4.0,
    cache_dir: Path | None = None,
    deploy_retries: int = 1,
    use_forge=True,
) -> Contract:
    """Deploy a fresh Lagoon implementation from the scratch.

    - Fee registry contract
    - Vault implementation
    - Beacon proxy factory contract

    :param cache_dir:
        Isolated directory for forge cache and output artifacts.
        Allows concurrent deployments from the same source tree.

    :param use_forge:
        Use Forge source deployment for the vault implementation.
        Set to ``False`` in local testing when packaged ABI artefacts are enough.
    """

    assert isinstance(deployer, HotWallet), f"Can be only deployed with HotWallet deployer. got: {type(deployer)}: {deployer}"

    _broadcast = broadcast_func
    use_big_blocks = web3.eth.chain_id in (998, 999)

    wrapped_native_token_address = WRAPPED_NATIVE_TOKEN[web3.eth.chain_id]

    if not use_forge:
        fee_registry = deploy_contract(web3, "lagoon/ProtocolRegistry.json", deployer, False, gas=4_000_000)
        tx_hash = broadcast_func(fee_registry.functions.initialize(safe.address, safe.address))
        assert_transaction_success_with_explanation(web3, tx_hash)
        implementation_contract = deploy_contract(web3, DEFAULT_LAGOON_VAULT_JSON, deployer, True, gas=9_000_000)
        return deploy_contract(
            web3,
            "lagoon/BeaconProxyFactory.json",
            deployer,
            fee_registry.address,
            implementation_contract.address,
            safe.address,
            wrapped_native_token_address,
            gas=6_000_000,
        )

    # Deploy fee registry
    fee_registry = deploy_lagoon_protocol_registry(
        web3=web3,
        deployer=deployer,
        safe=safe,
        etherscan_api_key=etherscan_api_key,
        verifier=verifier,
        verifier_url=verifier_url,
        broadcast_func=broadcast_func,
        cache_dir=cache_dir,
        deploy_retries=deploy_retries,
    )

    lagoon_folder = CONTRACTS_ROOT / "lagoon-v0"

    if use_big_blocks:
        from eth_defi.hyperliquid.block import big_blocks_for_deployment

        big_block_context = big_blocks_for_deployment(web3, deployer.private_key.hex())
    else:
        big_block_context = nullcontext()

    with big_block_context:
        if web3.eth.chain_id == 998:
            from eth_defi.hyperliquid.block import wait_for_using_big_blocks

            wait_for_using_big_blocks(web3, deployer.address, enabled=True)
        implementation_contract, tx_hash = deploy_contract_with_forge(
            web3,
            project_folder=lagoon_folder,
            contract_file=DEFAULT_LAGOON_VAULT_ABI,
            contract_name="Vault",
            deployer=deployer,
            etherscan_api_key=etherscan_api_key,
            verifier=verifier,
            verifier_url=verifier_url,
            constructor_args=["true"],
            contract_file_out="Vault.sol",
            verbose=True,
            cache_dir=cache_dir,
            deploy_retries=deploy_retries,
        )
    time.sleep(forge_sync_delay)
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    #     constructor(
    #         address _registry,
    #         address _implementation,
    #         address _owner,
    #         address _wrappedNativeToken
    #     ) UpgradeableBeacon(_implementation, _owner) {
    #         REGISTRY = _registry;
    #         WRAPPED_NATIVE = _wrappedNativeToken;
    #     }

    if use_big_blocks:
        from eth_defi.hyperliquid.block import big_blocks_for_deployment

        big_block_context = big_blocks_for_deployment(web3, deployer.private_key.hex())
    else:
        big_block_context = nullcontext()

    with big_block_context:
        beacon_proxy_factory_contract, tx_hash = deploy_contract_with_forge(
            web3,
            project_folder=lagoon_folder,
            contract_file="protocol-v1/BeaconProxyFactory.sol",
            contract_name="BeaconProxyFactory",
            deployer=deployer,
            etherscan_api_key=etherscan_api_key,
            verifier=verifier,
            verifier_url=verifier_url,
            constructor_args=[
                fee_registry.address,
                implementation_contract.address,
                safe.address,
                wrapped_native_token_address,
            ],
            contract_file_out="BeaconProxyFactory.sol",
            verbose=True,
            cache_dir=cache_dir,
            deploy_retries=deploy_retries,
        )
    time.sleep(forge_sync_delay)
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    logger.info(f"Deployed Lagoon protocol. Fee registry: {fee_registry.address}, implementation: {implementation_contract.address}, beacon proxy factory: {beacon_proxy_factory_contract.address}")

    return beacon_proxy_factory_contract


def deploy_lagoon(
    web3: Web3,
    deployer: LocalAccount | HotWallet,
    safe: Safe,
    asset_manager: HexAddress,
    parameters: LagoonDeploymentParameters,
    owner: HexAddress | None,
    gas=2_000_000,
    etherscan_api_key: str = None,
    use_forge=False,
    beacon_proxy=False,
    factory_contract=True,
    beacon_address="0x652716FaD571f04D26a3c8fFd9E593F17123Ab20",
    beacon_proxy_factory_address=None,
    beacon_proxy_factory_abi="lagoon/BeaconProxyFactory.json",
    vault_abi=DEFAULT_LAGOON_VAULT_JSON,
    deploy_fee_registry: bool = True,
    fee_registry_address: HexAddress | None = None,
    legacy: bool = False,
    salt=Web3.to_bytes(hexstr="0x" + "01" * 32),
    optin_proxy_delay=3 * 24 * 3600,
) -> Contract:
    """Deploy a new Lagoon vault.

    - Create a new Safe

    - Create a new Lagoon vault

    - Set guard policies

    - Set owership

    This is a low-level Lagoon protocol deployment helper. It deploys the vault
    contract but does not deploy or configure ``TradingStrategyModuleV0``, so it
    cannot establish the asset-manager settlement safety policy by itself. Applications
    needing the settlement security policy must use
    :func:`deploy_automated_lagoon_vault` and pass
    ``max_settlement_amount=Decimal(...)`` or use :class:`LagoonConfig`.

    For Foundry recipe see https://github.com/hopperlabsxyz/lagoon-v0/blob/main/script/deploy_vault.s.sol

    :param deployer:
        The initial account used to deploy smart contracts

    :param owner:
        All transfership is transferred to this user after.

        Usually defaults to newly deployed Safe the vault is associated with.

    :param asset_manager:
        Able to perform trades, valuations

    :param beacon_address:
        Vault beacon on base.

    :param use_forge:
        Deploy a new vault contract from source with Forge and Etherscan verification.

    :param etherscan_api_key:
        For Forge.

    :param vault_abi:
        Which Lagoon vault version we deploy.

        Use :data:`LEGACY_LAGOON_VAULT_JSON` for the legacy version. **Warning**: unsafe.

    :param beacon_proxy:
        TODO

    :param deploy_fee_registry:
        Deploy a fee registry contract needed for deployment.

        Set the fee receiver as the owner.

    :return:
        Vault contract.

        Is a proxy contract.
    """

    assert isinstance(safe, Safe)
    assert isinstance(deployer, (LocalAccount, HotWallet))

    chain_id = web3.eth.chain_id

    def _resolve_deployer():
        """Normalise deployer to (nonce, LocalAccount).

        When deployer is a :class:`~eth_defi.hotwallet.HotWallet`, uses its
        internal nonce counter (avoids stale reads from load-balanced RPCs).
        For a plain :class:`LocalAccount`, falls back to onchain nonce lookup.
        """
        if isinstance(deployer, HotWallet):
            return deployer.allocate_nonce(), deployer.account
        return web3.eth.get_transaction_count(deployer.address), deployer

    logger.info(
        "Deploying Lagoon vault on chain %d, deployer is %s, legacy is %s",
        chain_id,
        deployer,
        legacy,
    )

    if owner is None:
        owner = safe.address

    # Autoresolve some parameters based on our deployment structure

    if parameters.wrappedNativeToken is None:
        parameters.wrappedNativeToken = get_wrapped_native_token_address(chain_id)

    if parameters.feeReceiver is None:
        parameters.feeReceiver = owner

    if parameters.whitelistManager is None:
        parameters.whitelistManager = owner

    if parameters.valuationManager is None:
        parameters.valuationManager = asset_manager

    if not factory_contract:
        # Factory contract takes care of fee registry for us
        if parameters.feeRegistry is None:
            parameters.feeRegistry = LAGOON_FEE_REGISTRIES[chain_id]
    else:
        parameters.feeRegistry = None

    if parameters.admin is None:
        parameters.admin = owner

    wrapped_native_token = WRAPPED_NATIVE_TOKEN.get(chain_id)
    assert wrapped_native_token is not None, f"Lagoon deployment needs WRAPPED_NATIVE_TOKEN configured for chain {chain_id}"

    logger.info("Wrapped native token is: %s", wrapped_native_token)

    if legacy:
        assert not factory_contract
        assert vault_abi == LEGACY_LAGOON_VAULT_JSON, f"Legacy Lagoon vault ABI must be {LEGACY_LAGOON_VAULT_JSON}: {vault_abi}"
        logger.info("Deploying Lagoon vault in legacy mode, beacon proxy is %s", beacon_proxy)

        #     function initialize(
        #         InitStruct memory init
        #     ) public virtual initializer {
        init_struct = parameters.as_solidity_struct_v_0_1_0()

        if beacon_proxy:
            vault = deploy_beacon_proxy(
                web3,
                deployer=deployer,
                beacon_address=beacon_address,
                implementation_contract_abi=vault_abi,
            )
        else:
            vault = deploy_contract(
                web3,
                vault_abi,
                deployer,
                False,
            )

        nonce, acct = _resolve_deployer()
        tx_params = vault.functions.initialize(
            init_struct,
        ).build_transaction(
            {
                "gas": 2_000_000,
                "chainId": chain_id,
                "nonce": nonce,
            }
        )

        signed_tx = acct.sign_transaction(tx_params)
        raw_bytes = get_tx_broadcast_data(signed_tx)
        tx_hash = web3.eth.send_raw_transaction(raw_bytes)
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
    elif factory_contract:
        # Latest method
        # https://docs.lagoon.finance/vault/create-your-vault
        assert not beacon_proxy
        assert not legacy
        if beacon_proxy_factory_address is None:
            beacon_proxy_factory_address = LAGOON_BEACON_PROXY_FACTORIES.get(chain_id)
        assert beacon_proxy_factory_address, f"Cannot deploy Lagoon vault beacon proxy on chain {chain_id}, no factory address found. Registered factories: {pformat(LAGOON_BEACON_PROXY_FACTORIES)}"
        beacon_proxy_factory = get_deployed_contract(
            web3,
            beacon_proxy_factory_abi,
            beacon_proxy_factory_address,
        )

        # Deal with unstable ABI madness
        match beacon_proxy_factory_abi:
            case "lagoon/BeaconProxyFactory.json":
                # Leacy
                args = [parameters.get_create_vault_proxy_arguments(), salt]
                logger.info(
                    "Transacting with factory contract %s.createVaultProxy() with args %s",
                    beacon_proxy_factory_address,
                    [args[0], "0x" + salt.hex()],
                )
                bound_func = beacon_proxy_factory.functions.createVaultProxy(*args)
            case "lagoon/OptinProxyFactory.json":
                # https://docs.lagoon.finance/vault/create-your-vault
                assert len(salt) == 32
                args = [
                    ZERO_ADDRESS_STR,  # _logic
                    safe.address,  # __initialOwner
                    optin_proxy_delay,  # _initialDelay
                    parameters.get_create_vault_proxy_arguments(),
                    salt,
                ]
                logger.info(
                    "Transacting with OptinBeaconFactory contract %s.createVaultProxy() with args %s",
                    beacon_proxy_factory_address,
                    [*args[:-1], "0x" + salt.hex()],
                )
                bound_func = beacon_proxy_factory.functions.createVaultProxy(
                    *args,
                )
            case _:
                raise NotImplementedError(f"Unknown Lagoon proxy factory ABI pattern: {beacon_proxy_factory_abi}")

        nonce, acct = _resolve_deployer()
        tx_params = {
            "gas": 2_000_000,
            "chainId": chain_id,
            "nonce": nonce,
        }
        tx_data = bound_func.build_transaction(tx_params)
        signed_tx = acct.sign_transaction(tx_data)
        raw_bytes = get_tx_broadcast_data(signed_tx)
        tx_hash = web3.eth.send_raw_transaction(raw_bytes)
        receipt = assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        match beacon_proxy_factory_abi:
            case "lagoon/BeaconProxyFactory.json":
                events = beacon_proxy_factory.events.BeaconProxyDeployed().process_receipt(receipt, EventLogErrorFlags.Discard)
            case "lagoon/OptinProxyFactory.json":
                events = beacon_proxy_factory.events.ProxyDeployed().process_receipt(receipt, EventLogErrorFlags.Discard)
            case _:
                raise NotImplementedError(f"Unknown Lagoon proxy factory ABI pattern: {beacon_proxy_factory_abi}")
        event = events[0]
        contract_address = event["args"]["proxy"]
        vault = get_deployed_contract(
            web3,
            vault_abi,
            contract_address,
        )
    else:
        # Direct deployment without factory, new Lagoon version
        vault = deploy_beacon_proxy(
            web3,
            deployer=deployer,
            beacon_address=beacon_address,
            implementation_contract_abi=DEFAULT_LAGOON_VAULT_JSON,
        )
        logger.info("Deployed Lagoon vault at %s", vault.address)

    return vault


def deploy_safe_trading_strategy_module(
    web3: Web3,
    deployer: LocalAccount | HotWallet,
    safe: Safe,
    use_forge: bool = False,
    etherscan_api_key: str | None = None,
    verifier: Literal["etherscan", "blockscout", "sourcify", "oklink"] | None = None,
    verifier_url: str | None = None,
    enable_on_safe: bool = True,
    uniswap_v2: UniswapV2Deployment | None = None,
    uniswap_v3: UniswapV3Deployment | None = None,
    cowswap: bool = False,
    velora: bool = False,
    gmx_deployment: GMXDeployment | None = None,
    lighter_deployment: "LighterDeployment | None" = None,
    lagoon: bool = True,
    redemption_recovery: bool = False,
    link_erc4626_lib: bool = True,
) -> Contract:
    """Deploy TradingStrategyModuleV0 for Safe and Lagoon.

    On HyperEVM chains, automatically enables big blocks only for the
    TradingStrategyModuleV0 deployment (~5.4M gas). Library deployments
    (CowSwapLib, GmxLib, HypercoreVaultLib, VeloraLib) fit in small blocks and
    are deployed without toggling.

    This function only deploys and links the execution module. When ``lagoon``
    is true it links ``LagoonLib``, making settlement-safety calls available, but
    it does not know the vault, underlying asset, Silo or desired amount and
    therefore does not configure a limit. Use
    :func:`deploy_automated_lagoon_vault` for the public human-readable API, or
    call :func:`setup_guard` with raw token units in lower-level integrations.

    Lagoon Safes must have no fallback handler. This prevents a lower-level
    caller from attaching the execution module to a Safe with an unnecessary
    second authentication surface.

    :param web3: Connection for the chain receiving the deployment or policy transactions.
    :param deployer:
        Deployer account. When a :class:`~eth_defi.hotwallet.HotWallet` is
        passed, nonces are managed internally (avoids stale RPC nonce reads
        on load-balanced public endpoints).
    :param safe: Custody Safe to pair with the execution module.
    :param use_forge:
        Must be False: this module needs dynamic library linking through the
        precompiled ABI path. True raises NotImplementedError because
        ``forge create`` does not support that linking path.
    :param etherscan_api_key: Optional explorer credential for source verification; never include it in reports.
    :param verifier: Explorer verification backend used by the selected deployment tool.
    :param verifier_url: Custom verification API endpoint when the chain needs one.
    :param enable_on_safe:
        Automatically enable this module on the Safe multisig.
        Must be 1-of-1 deployer address multisig.
    :param uniswap_v2: Select deployment/linking of Uniswap V2 validation. Router permissions are configured later by :py:func:`setup_guard`.
    :param uniswap_v3: Select deployment/linking of Uniswap V3 validation. This does not whitelist its router.
    :param cowswap: Deploy and link CoW Swap validation; :py:func:`setup_guard` configures its permissions separately.
    :param velora: Deploy and link Velora validation; this function does not grant swap permissions.
    :param gmx_deployment: Select GMX validation-library deployment/linking; Guard contract and market permissions are configured separately.
    :param lighter_deployment: Select Lighter validation-library deployment/linking; this function does not configure Guard permissions.
    :param lagoon:
        Deploy and link ``LagoonLib``. Satellite modules without
        a Lagoon vault link the zero address and fail closed on Lagoon calls.
    :param redemption_recovery:
        Deploy and link public redemption-recovery validation. Enable only when
        at least one reviewed descriptor supplies a fee cap. Existing modules
        without this library must be redeployed, not granted an unchecked call.
    :param link_erc4626_lib:
        Link the external vault validator. Defaults to true for callers that register
        vaults after deploying the module. A zero link requires a replacement module
        before owners can register external vaults.
    :return:
        TradingStrategyModuleV0 instance
    """
    if lagoon:
        # SECURITY: Keep the Safe fallback handler disabled. Gnosis Pay reports
        # the June 2026 ERC-1271 bug in Zodiac Delay/Roles, not the handler, but
        # Lagoon has no reason to add a second authentication path. See:
        # https://www.gnosis.io/blog/post-mortem-gnosis-pay-vulnerability-exploit
        assert_safe_fallback_handler_disabled(safe)

    logger.info("Deploying TradingStrategyModuleV0")

    # Extract the LocalAccount for signing operations that need it directly
    if isinstance(deployer, HotWallet):
        _deployer_account = deployer.account
    else:
        _deployer_account = deployer

    owner = _deployer_account.address
    chain_id = web3.eth.chain_id
    library_addresses = {}

    # NOTE: ``forge create`` does not support dynamic library linking, so we
    # always use the pre-compiled ABI path (non-Forge) for TradingStrategyModuleV0.
    # The caller (``deploy_automated_lagoon_vault``) enforces ``use_forge=False``.
    if use_forge:
        raise NotImplementedError("forge create does not support dynamic library linking. Use use_forge=False for TradingStrategyModuleV0 deployment.")
    else:
        # Use explicit gas to skip eth_estimateGas (very slow on HyperEVM Anvil fork).
        # HyperEVM dual-block architecture: small blocks have only 2–3M gas limit,
        # while large blocks allow 30M. TradingStrategyModuleV0 needs ~5.4M gas.
        # On HyperEVM, eth_getBlock("latest") may return a small block's gas limit
        # even when the deployer has big blocks enabled, so we use the known big
        # block gas limit constant instead.
        # https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/dual-block-architecture
        from eth_defi.hyperliquid.block import HYPEREVM_BIG_BLOCK_GAS_LIMIT, is_hyperevm

        actual_block_gas_limit = web3.eth.get_block("latest")["gasLimit"]
        if is_hyperevm(chain_id):
            # Big block gas limit for deployments wrapped in big_blocks_for_deployment()
            big_block_gas_limit = HYPEREVM_BIG_BLOCK_GAS_LIMIT
        else:
            big_block_gas_limit = actual_block_gas_limit
        if is_hyperevm(chain_id):
            # Library deployments run in small blocks, while the module uses a
            # HyperEVM large block. Explicit limits avoid inaccurate estimates
            # from a small latest block.
            guard_gas = min(10_000_000, actual_block_gas_limit - 100_000)
            module_gas = min(10_000_000, big_block_gas_limit - 100_000)
        else:
            # Let Ethereum estimate each deployment. A 10M gas limit would
            # reserve 10M times the EIP-1559 fee cap from the deployer balance,
            # even though these contracts use substantially less gas.
            guard_gas = None
            module_gas = None

        # TradingStrategyModuleV0 uses external Forge libraries via DELEGATECALL:
        # - ERC4626Lib: external vault operations
        # - MorphoLib: redemption recovery
        # - UniswapLib: Uniswap V2/V3 swap validation
        # - CowSwapLib: CowSwap order creation/signing
        # - GmxLib: GMX perpetuals validation
        # - HypercoreVaultLib: Hypercore vault validation (HyperEVM only)
        # Libraries not needed by this deployment are linked to zero address.
        chain_id = web3.eth.chain_id

        library_addresses = {}

        library_addresses["ERC4626Lib"] = deploy_contract(web3, "guard/ERC4626Lib.json", deployer, gas=guard_gas).address if link_erc4626_lib else ZERO_ADDRESS

        # Link recovery only when a reviewed descriptor explicitly enables it.
        # Existing deployments need a new module before adding this permission.
        library_addresses["MorphoLib"] = deploy_contract(web3, "guard/MorphoLib.json", deployer).address if redemption_recovery else ZERO_ADDRESS

        if lagoon:
            lagoon_lib = deploy_contract(
                web3,
                "guard/LagoonLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["LagoonLib"] = lagoon_lib.address
            logger.info("Deployed LagoonLib at %s", lagoon_lib.address)
        else:
            library_addresses["LagoonLib"] = ZERO_ADDRESS
            logger.info("LagoonLib not needed, linking with zero address")

        if uniswap_v2 or uniswap_v3:
            uniswap_lib = deploy_contract(
                web3,
                "guard/UniswapLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["UniswapLib"] = uniswap_lib.address
            logger.info("Deployed UniswapLib at %s", uniswap_lib.address)
        else:
            library_addresses["UniswapLib"] = ZERO_ADDRESS
            logger.info("UniswapLib not needed, linking with zero address")

        if cowswap:
            cowswap_lib = deploy_contract(
                web3,
                "guard/CowSwapLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["CowSwapLib"] = cowswap_lib.address
            logger.info("Deployed CowSwapLib at %s", cowswap_lib.address)
        else:
            library_addresses["CowSwapLib"] = ZERO_ADDRESS
            logger.info("CowSwapLib not needed, linking with zero address")

        if gmx_deployment:
            gmx_lib = deploy_contract(
                web3,
                "guard/GmxLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["GmxLib"] = gmx_lib.address
            logger.info("Deployed GmxLib at %s", gmx_lib.address)
        else:
            library_addresses["GmxLib"] = ZERO_ADDRESS
            logger.info("GmxLib not needed, linking with zero address")

        if lighter_deployment:
            lighter_lib = deploy_contract(
                web3,
                "guard/LighterLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["LighterLib"] = lighter_lib.address
            logger.info("Deployed LighterLib at %s", lighter_lib.address)
        else:
            library_addresses["LighterLib"] = ZERO_ADDRESS
            logger.info("LighterLib not needed, linking with zero address")

        if chain_id in (998, 999):  # Both testnet (998) and mainnet (999)
            # Only deploy if not already deployed via Forge
            logger.info("Deploying HypercoreVaultLib for HyperEVM chain %d", chain_id)
            if "HypercoreVaultLib" not in library_addresses:
                from eth_defi.hyperliquid.block import big_blocks_for_deployment as _big_blocks

                with _big_blocks(web3, _deployer_account._private_key.hex()):
                    hypercore_lib = deploy_contract(
                        web3,
                        "guard/HypercoreVaultLib.json",
                        deployer,
                        gas=module_gas,
                    )
                library_addresses["HypercoreVaultLib"] = hypercore_lib.address
                logger.info("Deployed HypercoreVaultLib at %s for HyperEVM", hypercore_lib.address)
        else:
            library_addresses["HypercoreVaultLib"] = ZERO_ADDRESS
            logger.info("HypercoreVaultLib not needed, linking with zero address")

        if velora:
            velora_lib = deploy_contract(
                web3,
                "guard/VeloraLib.json",
                deployer,
                gas=guard_gas,
            )
            library_addresses["VeloraLib"] = velora_lib.address
            logger.info("Deployed VeloraLib at %s", velora_lib.address)
        else:
            library_addresses["VeloraLib"] = ZERO_ADDRESS
            logger.info("VeloraLib not needed, linking with zero address")

        # TradingStrategyModuleV0 needs ~5.4M gas — exceeds small block limit on HyperEVM.
        # Enable big blocks only for this deployment; libraries above fit in small blocks.
        from eth_defi.hyperliquid.block import big_blocks_for_deployment

        with big_blocks_for_deployment(web3, _deployer_account._private_key.hex()):
            logger.info(
                "Deploying TradingStrategyModuleV0 with libraries %s and gas %s",
                library_addresses,
                module_gas if module_gas is not None else "node estimate",
            )
            module = deploy_contract(
                web3,
                "safe-integration/TradingStrategyModuleV0.json",
                deployer,
                owner,
                safe.address,
                gas=module_gas,
                libraries=library_addresses,
            )

    logger.info("Enabling TradingStrategyModuleV0 on Safe multisig")
    if enable_on_safe:
        gas_estimate = estimate_gas_price(web3)

        # Enable TradingStrategyModuleV0 as Safe module
        # Multisig owners can enable the module
        tx = safe.contract.functions.enableModule(module.address).build_transaction(
            {"from": _deployer_account.address, "gas": 1_500_000},
        )
        tx = apply_gas(tx, gas_estimate)

        safe_tx = safe.build_multisig_tx(safe.address, 0, tx["data"])
        safe_tx.sign(_deployer_account._private_key.hex())
        # Pass HotWallet so nonce comes from the internal counter
        # instead of a potentially stale RPC read.
        _hot_wallet = deployer if isinstance(deployer, HotWallet) else None
        tx_hash, tx = execute_safe_tx(
            safe_tx,
            tx_sender_private_key=_deployer_account._private_key.hex(),
            tx_gas=1_500_000,
            # eip1559_speed=TxSpeed.NORMAL,
            gas_fee=gas_estimate,
            hot_wallet=_hot_wallet,
        )
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    return module


def setup_guard(
    *,
    web3: Web3,
    safe: Safe,
    deployer: HotWallet,
    owner: HexAddress,
    asset_managers: list[HexAddress] | tuple[HexAddress, ...],
    vault: Contract | None,
    module: Contract,
    broadcast_func: Callable[[ContractFunction], HexBytes],
    any_asset: bool = False,
    uniswap_v2: UniswapV2Deployment | None = None,
    uniswap_v3: UniswapV3Deployment | None = None,
    aave_v3: AaveV3Deployment | None = None,
    erc_4626_vaults: Sequence[ERC4626Vault | ShiftVault] | None = None,
    group_generic_vaults: bool = False,
    cowswap: bool = False,
    velora: bool = False,
    gmx_deployment: GMXDeployment | None = None,
    lighter_deployment: "LighterDeployment | None" = None,
    cctp_deployment: CCTPDeployment | None = None,
    hypercore_vaults: list[HexAddress | str] | None = None,
    any_hypercore_vault: bool = False,
    hack_sleep: float = 20.0,
    assets: list[HexAddress | str] | None = None,
    multicall_chunk_size: int = 40,
    underlying_token_address: HexAddress | None = None,
    lagoon_pending_silo_address: HexAddress | None = None,
    lagoon_max_settlement_amount_raw: int | None = None,
    lagoon_settlement_window: int = DEFAULT_LAGOON_SETTLEMENT_WINDOW,
) -> list[WhitelistEntry]:
    """Set up a TradingStrategyModuleV0 guard for its paired Lagoon vault and Safe.

    This function applies the onchain policy after the module has been deployed
    and enabled on the Safe. The deployment topology is one Lagoon vault, one
    Safe, and one ``TradingStrategyModuleV0``; the module's
    ``avatar`` and ``target`` must both be the supplied Safe.

    Lagoon settlement safety requires an execution-aware module because it
    compares token balances before and after the Safe call in the same atomic
    transaction. A standalone ``GuardV0.validateCall()`` can perform only the
    pre-call half and must never be used to configure this guarantee. This
    function verifies the module/Safe pairing before broadcasting any policy
    transactions whenever a limit is requested.

    External vault callers pass ordinary ERC-4626 descriptors with known
    feature metadata. This shared setup resolves Atoma, Shift, T3tris and
    Upshift through the vault factory and installs their policies. Plain address
    descriptors without features are detected here. Other protocol descriptors
    retain the generic policy; metadata-only subclasses are not probed without
    features, so unsupported diagnostic adapters remain isolated.

    Resolve all required descriptors before the first policy broadcast.
    See ``.claude/docs/vault-integration.md`` for caller responsibilities.

    ``lagoon_max_settlement_amount_raw`` is deliberately a lower-level raw-unit
    argument. Public deployment callers normally use
    :func:`deploy_automated_lagoon_vault` or :class:`LagoonConfig`, which accept
    a human-readable :class:`~decimal.Decimal` and perform the token-decimal
    conversion. ``None`` selects the legacy unlimited allowlist call; zero is a
    valid strict cap. Every enabled cap also requires a positive window;
    ``lagoon_settlement_window`` defaults to 24 hours.

    :py:func:`deploy_automated_lagoon_vault` uses this lower-level entry point to apply owner-approved permissions after linking the module.

    :param web3: Connection for the chain receiving the deployment or policy transactions.
    :param safe: Custody Safe to pair with the execution module.
    :param deployer: Account funding and signing deployment transactions; HotWallet manages its nonce sequence.
    :param owner: Custody owner recorded in Guard policy, normally the Safe address.
    :param asset_managers: Manager addresses sharing the configured Guard trading permissions.
    :param vault:
        The stock Lagoon v0.5 vault paired with ``safe`` and ``module``.
        ``None`` is accepted only on satellite chains, where no Lagoon
        settlement selectors or settlement safety controls are configured.
    :param module: Deployed execution module whose onchain permissions will be configured.
    :param broadcast_func: Submit one ABI-bound policy call and return its transaction hash.
    :param any_asset: Enable the unsafe broad ERC-20 asset policy; explicit vault recovery authorisation is still required.
    :param uniswap_v2: Whitelist the deployment router for Uniswap V2 calls; token permissions are configured separately.
    :param uniswap_v3: Deployment whose router calls need Guard permissions; None omits this integration.
    :param aave_v3: Lending deployment whose supported asset operations need Guard permissions.
    :param group_generic_vaults: Enable group membership for generic vaults after resolving specialised policies.
    :param erc_4626_vaults: External vault descriptors to admit. An explicit recovery cap additionally configures the guarded public recovery call.
    :param cowswap: Whitelist CoW Swap calls using the validation library already linked into the module.
    :param velora: Whitelist Velora calls using the validation library already linked into the module.
    :param gmx_deployment: GMX contracts and markets to support; None leaves this integration disabled.
    :param lighter_deployment: Lighter integration descriptor; None leaves its Guard integration disabled.
    :param cctp_deployment: Bridge deployment whose contracts and messages need Guard permissions.
    :param hypercore_vaults: Explicit native HyperCore vault addresses available to the manager.
    :param any_hypercore_vault:
        Enable the narrow, HyperEVM-only dynamic native-vault policy. It
        bypasses only the CoreWriter action-2 vault address list and does not
        enable the unsafe generic ``any_asset`` ERC-20 policy.
    :param hack_sleep: Seconds to wait after live-chain policy batches so RPC readbacks can catch up.
    :param assets: Additional ERC-20 addresses permitted by the deployment policy.
    :param multicall_chunk_size: Maximum vault or asset descriptors per policy batch, subject to chain-specific limits.
    :param underlying_token_address:
        Address returned by the Lagoon vault's ``asset()`` function. It is also
        used for Hypercore whitelisting when ``vault`` is ``None``. The onchain
        Lagoon configuration call verifies that this address matches the vault.
    :param lagoon_pending_silo_address:
        Stock Lagoon v0.5 pending-deposit Silo whose underlying-token decrease
        measures the deposit side of a settlement. The onchain configuration
        call verifies that the Silo has approved the vault to pull the asset.
    :param lagoon_max_settlement_amount_raw:
        Maximum gross asset-manager settlement in the underlying ERC-20's
        smallest units. This is a safety limit, not a partial-settlement size.
        Gross settlement is ``Silo decrease + vault increase`` for one
        asset-manager ``performCall()`` transaction. ``None`` preserves the
        unlimited legacy policy; ``0`` enables a zero-movement-only policy.
    :param lagoon_settlement_window:
        Fixed duration in seconds for the capped asset-manager's cumulative
        gross settlement budget. Defaults to 24 hours. Empty and direct Safe
        governance transactions remain available.
    :return:
        List of :class:`WhitelistEntry` recording everything that was whitelisted.
    """

    assert isinstance(deployer, HotWallet), f"Got: {deployer}"
    assert isinstance(owner, str), f"Got: {owner}"
    assert isinstance(module, Contract)
    if vault is not None:
        assert isinstance(vault, Contract)
    assert callable(broadcast_func), "Must have a broadcast function for txs"
    validate_hypercore_guard_config(
        chain_id=web3.eth.chain_id,
        any_hypercore_vault=any_hypercore_vault,
        hypercore_vaults=hypercore_vaults,
    )

    if lagoon_max_settlement_amount_raw is not None:
        # Fail before broadcasting any whitelist transaction. A balance-delta
        # cap is a post-execution guarantee and cannot be provided by the
        # validation-only GuardV0/SimpleVaultV0 path.
        assert type(lagoon_max_settlement_amount_raw) is int, "lagoon_max_settlement_amount_raw must be an int"
        assert lagoon_max_settlement_amount_raw >= 0, "lagoon_max_settlement_amount_raw cannot be negative"
        assert type(lagoon_settlement_window) is int, "lagoon_settlement_window must be an int"
        assert lagoon_settlement_window > 0, "lagoon_settlement_window must be positive"
        assert vault is not None, "Lagoon settlement safety requires a Lagoon vault"
        assert underlying_token_address is not None, "Lagoon settlement safety requires underlying token"
        assert lagoon_pending_silo_address is not None, "Lagoon settlement safety requires pending Silo"

        internal_version = module.functions.getInternalVersion().call()
        assert internal_version >= LAGOON_SETTLEMENT_LIMIT_INTERNAL_VERSION, f"Lagoon settlement safety requires GuardV0 internal version {LAGOON_SETTLEMENT_LIMIT_INTERNAL_VERSION} or newer, got {internal_version}"

        # avatar()/target() are Zodiac module accessors and are not present on
        # standalone GuardV0. Besides excluding that unsafe execution path,
        # matching both addresses proves this module executes through the Safe
        # whose balances and Lagoon vault pairing deployment is configuring.
        assert module.functions.avatar().call() == safe.address, "TradingStrategyModuleV0 avatar must be the paired Safe"
        assert module.functions.target().call() == safe.address, "TradingStrategyModuleV0 target must be the paired Safe"
    # Resolve every policy before sending any guard configuration transaction.
    # Callers supply ordinary descriptors; only the supported specialised
    # policies need a protocol adapter. Other flags retain the generic binding.
    if erc_4626_vaults:
        erc_4626_vaults = list(erc_4626_vaults)
        for index, descriptor in enumerate(erc_4626_vaults):
            assert isinstance(descriptor, (ERC4626Vault, ShiftVault)), f"Invalid vault descriptor: {type(descriptor)}"
            if isinstance(descriptor, (AtomaVault, ShiftVault, T3trisVault, UpshiftVault)):
                continue
            logger.info("Resolving vault guard policy at %s", descriptor.vault_address)
            features = descriptor.features
            if not features and type(descriptor) is ERC4626Vault:
                features = detect_vault_features(web3, descriptor.vault_address, verbose=False)
            if features and features & {ERC4626Feature.atoma_like, ERC4626Feature.shift_like, ERC4626Feature.t3tris_like, ERC4626Feature.upshift_like}:
                resolved = create_vault_instance(web3, descriptor.vault_address, features=features, token_cache=descriptor.token_cache, default_block_identifier=descriptor.default_block_identifier, require_denomination_token=descriptor.require_denomination_token)
                assert isinstance(resolved, (AtomaVault, ShiftVault, T3trisVault, UpshiftVault)), f"Conflicting guard policy features for {descriptor.vault_address}: {features}"
                erc_4626_vaults[index] = resolved
        internal_version = module.functions.getInternalVersion().call()
        if internal_version >= 7:
            assert module.functions.supportsGenericVaultGroup().call(), "Vault policies require ERC4626Lib on v7 modules"
        if group_generic_vaults:
            assert internal_version >= 7, "Grouped vaults require guard version 7"
            policies = {}
            for descriptor in erc_4626_vaults:
                policy = (type(descriptor) if isinstance(descriptor, (AtomaVault, ShiftVault, T3trisVault, UpshiftVault)) else ERC4626Vault, descriptor.redemption_recovery_max_fee_bps)
                address = descriptor.vault_address.lower()
                if policies.setdefault(address, policy) != policy:
                    raise ValueError(f"Conflicting vault guard policies for {address}")
        if any(v.redemption_recovery_max_fee_bps is not None for v in erc_4626_vaults):
            assert module.functions.getInternalVersion().call() >= 6, "Public recovery needs GuardV0 internal version 6; deploy a new module"
            assert module.functions.supportsMorphoV2Recovery().call(), "MorphoLib is not linked; deploy a new module with redemption recovery enabled"
        shift_vaults = [descriptor for descriptor in erc_4626_vaults if isinstance(descriptor, ShiftVault)]
        if shift_vaults:
            assert internal_version >= 8, "Shift vaults need GuardV0 internal version 8"
            # Resolve the required approval token before sending policy transactions.
            for descriptor in shift_vaults:
                assert descriptor.denomination_token is not None, f"Shift denomination missing: {descriptor.vault_address}"
        if any(isinstance(descriptor, T3trisVault) for descriptor in erc_4626_vaults):
            internal_version = module.functions.getInternalVersion().call()
            assert internal_version >= T3TRIS_GUARD_INTERNAL_VERSION, f"T3tris vaults need GuardV0 internal version {T3TRIS_GUARD_INTERNAL_VERSION} or newer, got {internal_version}; deploy a new guard"

    _broadcast = broadcast_func
    entries: list[WhitelistEntry] = []

    logger.info("Setting up TradingStrategyModuleV0 guard: %s", module.address)

    # Enable all configured asset manager keys as whitelisted trade executors.
    #
    # Today this is mainly used to support separate FreqTrade and GMX trading
    # keys with identical Guard permissions. Future deployment setups may use
    # the same path for other multi-key trading workflows.
    for asset_manager in asset_managers:
        logger.info("Whitelisting trade-executor as sender: %s", asset_manager)
        tx_hash = _broadcast(module.functions.allowSender(asset_manager, "Whitelist trade-executor"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Sender", "trade-executor", asset_manager))

    # Enable safe as the receiver of tokens
    logger.info("Whitelist Safe as trade receiver")
    tx_hash = _broadcast(module.functions.allowReceiver(safe.address, "Whitelist Safe as trade receiver"))
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
    entries.append(WhitelistEntry("Receiver", "Safe", safe.address))

    anvil = is_anvil(web3)

    if any_asset:
        # SECURITY: Keep this mainnet-test escape hatch out of product
        # deployments. anyAsset bypasses ERC-20 approval target and call-site
        # checks because there is no fixed token list.
        assert not assets, f"Cannot use any_asset with specific assets whitelist, got: {assets}"

    # Whitelist Uniswap v2
    if uniswap_v2:
        logger.info("Whitelisting Uniswap v2 router: %s", uniswap_v2.router.address)
        tx_hash = _broadcast(module.functions.whitelistUniswapV2Router(uniswap_v2.router.address, "Allow Uniswap v2"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Uniswap V2 router", "Router02", uniswap_v2.router.address))
    else:
        logger.info("Not whitelisted: Uniswap v2")

    # Whitelist Uniswap v3
    if uniswap_v3:
        logger.info("Whitelisting Uniswap v3 router: %s", uniswap_v3.swap_router.address)
        tx_hash = _broadcast(module.functions.whitelistUniswapV3Router(uniswap_v3.swap_router.address, "Allow Uniswap v3"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Uniswap V3 router", "SwapRouter", uniswap_v3.swap_router.address))
    else:
        logger.info("Not whitelisted: Uniswap v3")

    # Whitelist Aave v3 with aUSDC deposits.
    # TODO: Add automatic whitelisting of any aToken and vToken
    if aave_v3:
        ausdc = aave_v3.ausdc
        assert ausdc is not None, f"Aave aUSDC configuration missing for chain {web3.eth.chain_id}"

        logger.info("Whitelisting Aave v3 deployment: %s (pool)", aave_v3.pool.address)
        note = "Allow Aave v3 pool"
        tx_hash = _broadcast(module.functions.whitelistAaveV3(aave_v3.pool.address, note))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

        entries.append(WhitelistEntry("Aave V3 pool", "Pool", aave_v3.pool.address))

        atokens = [ausdc]
        for token in atokens:
            logger.info("Aave whitelisting for pool %s, aUSDC %s", aave_v3.pool.address, token.address)
            note = f"Aave v3 pool whitelisting for {token.symbol}"
            tx_hash = _broadcast(module.functions.whitelistToken(ausdc.address, note))
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            entries.append(WhitelistEntry("Aave V3 aToken", token.symbol, token.address))

    else:
        logger.info("Not whitelisted: Aave v3")

    # Whitelist all ERC-4626 vaults
    if erc_4626_vaults:
        # Because we may list large number, do multicall bundling using built=in GuardV0Base.multicall()

        erc_4626_chunk_size = multicall_chunk_size
        if web3.eth.chain_id in (998, 999):
            erc_4626_chunk_size = min(erc_4626_chunk_size, HYPEREVM_ERC_4626_MULTICALL_CHUNK_SIZE)
        elif web3.eth.chain_id in (1, 143, 8453, 42161):
            erc_4626_chunk_size = min(erc_4626_chunk_size, GAS_LIMITED_ERC_4626_MULTICALL_CHUNK_SIZE)
        for chunk_id, chunk in enumerate(chunked(erc_4626_vaults, erc_4626_chunk_size), start=1):
            multicalls = []
            logger.info("Processing ERC-4626 vaults chunk #%d, size %d", chunk_id, len(chunk))

            for idx, erc_4626_vault in enumerate(chunk, start=1):
                # This will whitelist vault deposit/withdraw and its share and denomination token.
                # USDC may be whitelisted twice because denomination tokens are shared.
                logger.info(
                    "Whitelisting #%d ERC-4626 vault %s: %s",
                    idx,
                    erc_4626_vault.name,
                    erc_4626_vault.vault_address,
                )
                note = f"Whitelisting {erc_4626_vault.name}"
                if isinstance(erc_4626_vault, UpshiftVault):
                    multicalls.extend(fetch_upshift_guard_calls(module, erc_4626_vault, note))
                elif isinstance(erc_4626_vault, AtomaVault):
                    multicalls.append(module.functions.whitelistAtoma(erc_4626_vault.vault_address, note))
                elif isinstance(erc_4626_vault, ShiftVault):
                    multicalls.append(module.functions.whitelistShift(erc_4626_vault.vault_address, erc_4626_vault.denomination_token.address, note))
                elif isinstance(erc_4626_vault, T3trisVault):
                    multicalls.append(module.functions.whitelistT3tris(erc_4626_vault.vault_address, note))
                elif group_generic_vaults:
                    multicalls.append(module.functions.whitelistERC4626Group(erc_4626_vault.vault_address, note))
                else:
                    multicalls.append(module.functions.whitelistERC4626(erc_4626_vault.vault_address, note))
                if erc_4626_vault.redemption_recovery_max_fee_bps is not None:
                    multicalls.append(module.functions.whitelistMorphoV2Recovery(erc_4626_vault.vault_address, erc_4626_vault.redemption_recovery_max_fee_bps, note))

            call = module.functions.multicall(encode_multicalls(multicalls))
            tx_hash = _broadcast(call)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

            if not anvil:
                # Allow live-chain RPC readbacks to catch up with the confirmed policy batch.
                logger.info("Waiting %.1f seconds for live-chain policy readbacks", hack_sleep)
                time.sleep(hack_sleep)

        logger.info("Total %d ERC-4626 vaults whitelisted", len(erc_4626_vaults))

        # Double check we really whitelisted the vault,
        # e.g. not a bad contract version
        for idx, erc_4626_vault in enumerate(erc_4626_vaults, start=1):
            if group_generic_vaults:
                expected = not isinstance(erc_4626_vault, (AtomaVault, ShiftVault, T3trisVault, UpshiftVault))
                assert module.functions.isGenericVaultMember(erc_4626_vault.vault_address).call() == expected, f"Unexpected generic vault membership: {erc_4626_vault.vault_address}"
            result = module.functions.isAllowedApprovalDestination(erc_4626_vault.vault_address).call()
            assert result == True, f"Guard {module.address} approval check for ERC-4626 vault failed, attempted to whitelist: {erc_4626_vault.vault_address}, isAllowedApprovalDestination(): {result}"

        for erc_4626_vault in erc_4626_vaults:
            entries.append(WhitelistEntry("ERC-4626 vault", erc_4626_vault.name, erc_4626_vault.vault_address))
    else:
        logger.info("Not whitelisted: any ERC-4626 vaults")

    # Whitelist all ERC-4626 vaults
    if assets:
        # Because we may list large number, do multicall bundling using built=in GuardV0Base.multicall()

        # Do N vaults per one multicall
        for chunk_id, chunk in enumerate(chunked(assets, multicall_chunk_size), start=1):
            multicalls = []
            logger.info("Processing assets chunk #%d, size %d", chunk_id, len(chunk))

            for idx, asset in enumerate(chunk, start=1):
                assert asset.startswith("0x"), f"Expected hex address, got: {asset}"

                token = fetch_erc20_details(web3, asset)

                # This will whitelist vault deposit/withdraw and its share and denomination token.
                # USDC may be whitelisted twice because denomination tokens are shared.
                logger.info("Whitelisting #%d token %s:", idx, token)
                note = f"Whitelisting {token.name}"
                partial_cal = module.functions.whitelistToken(Web3.to_checksum_address(asset), note)
                multicalls.append(partial_cal)
                entries.append(WhitelistEntry("Token", token.symbol, asset))

            call = module.functions.multicall(encode_multicalls(multicalls))
            tx_hash = _broadcast(call)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

            if not anvil:
                # Allow live-chain RPC readbacks to catch up with the confirmed policy batch.
                logger.info("Waiting %.1f seconds for live-chain policy readbacks", hack_sleep)
                time.sleep(hack_sleep)

        logger.info("Total %d assets whitelisted", len(assets))

    else:
        logger.info("Not whitelisting specific ERC-20 tokens")

    if cowswap:
        logger.info("Whitelisting CowSwap: %s", COWSWAP_SETTLEMENT)
        tx_hash = _broadcast(module.functions.whitelistCowSwap(COWSWAP_SETTLEMENT, COWSWAP_VAULT_RELAYER, "Allow CowSwap"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("CowSwap", "Settlement", COWSWAP_SETTLEMENT))
        entries.append(WhitelistEntry("CowSwap", "VaultRelayer", COWSWAP_VAULT_RELAYER))

    if velora:
        chain_id = web3.eth.chain_id
        augustus = get_augustus_swapper(chain_id)
        proxy = get_token_transfer_proxy(chain_id)
        logger.info("Whitelisting Velora: Augustus %s, TokenTransferProxy %s", augustus, proxy)
        tx_hash = _broadcast(module.functions.whitelistVelora(augustus, proxy, "Allow Velora"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Velora", "Augustus", augustus))
        entries.append(WhitelistEntry("Velora", "TokenTransferProxy", proxy))

    # Whitelist GMX perpetuals trading
    if gmx_deployment:
        logger.info(
            "Whitelisting GMX: ExchangeRouter=%s, SyntheticsRouter=%s, OrderVault=%s",
            gmx_deployment.exchange_router,
            gmx_deployment.synthetics_router,
            gmx_deployment.order_vault,
        )
        collateral_tokens = gmx_deployment.tokens or []
        tx_hash = _broadcast(
            module.functions.whitelistGMX(
                gmx_deployment.exchange_router,
                gmx_deployment.synthetics_router,
                gmx_deployment.order_vault,
                collateral_tokens,
                "Allow GMX perpetuals",
            )
        )
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("GMX", "ExchangeRouter", gmx_deployment.exchange_router))
        for token in collateral_tokens:
            entries.append(WhitelistEntry("GMX token", "collateral", token))

        # Whitelist GMX markets with resolved names
        market_labels = resolve_gmx_market_labels(web3)
        for idx, market in enumerate(gmx_deployment.markets, start=1):
            checksum = Web3.to_checksum_address(market)
            market_name = market_labels.get(checksum, f"GMX market #{idx}")
            logger.info("Whitelisting %s: %s", market_name, market)
            tx_hash = _broadcast(module.functions.whitelistGMXMarket(market, market_name))
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            entries.append(WhitelistEntry("GMX market", market_name, market))

        logger.info("GMX whitelisting complete: %d markets", len(gmx_deployment.markets))
    else:
        logger.info("Not whitelisted: GMX")

    # Whitelist Lighter (zk-rollup perps DEX, Ethereum L1) deposits/withdrawals.
    # Delegates to the canonical helper in eth_defi.lighter.deployment so the
    # whitelisting logic lives in one place (shared with the Anvil-fork tests).
    if lighter_deployment:

        def _broadcast_and_assert(func: ContractFunction) -> HexBytes:
            tx_hash = _broadcast(func)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            return tx_hash

        # Wrap the Lagoon-independent rows into this module's WhitelistEntry
        # (WhitelistEntry must NOT be imported by eth_defi.lighter.deployment).
        lighter_rows = setup_lighter_whitelisting(
            web3,
            module=module,
            owner=owner,
            deployment=lighter_deployment,
            safe_address=safe.address,
            broadcast=_broadcast_and_assert,
        )
        for row in lighter_rows:
            entries.append(WhitelistEntry(row.category, row.name, row.address))
        logger.info("Lighter whitelisting complete: %d entries", len(lighter_rows))
    else:
        logger.info("Not whitelisted: Lighter")

    # Whitelist CCTP cross-chain USDC transfers
    if cctp_deployment:
        logger.info(
            "Whitelisting CCTP: TokenMessenger=%s",
            cctp_deployment.token_messenger,
        )
        tx_hash = _broadcast(
            module.functions.whitelistCCTP(
                cctp_deployment.token_messenger,
                "Allow CCTP cross-chain transfers",
            )
        )
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("CCTP", "TokenMessenger", cctp_deployment.token_messenger))

        for domain in cctp_deployment.allowed_destination_domains:
            logger.info("Whitelisting CCTP destination domain: %d", domain)
            tx_hash = _broadcast(module.functions.whitelistCCTPDestination(domain, f"CCTP domain {domain}"))
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            entries.append(WhitelistEntry("CCTP destination", f"domain {domain}"))

        logger.info(
            "CCTP whitelisting complete: %d destination(s)",
            len(cctp_deployment.allowed_destination_domains),
        )
    else:
        logger.info("Not whitelisted: CCTP")

    # Whitelist Hypercore native vault support (HyperEVM only).
    # The first batch configures CoreWriter and the required underlying token;
    # explicit vaults are split so they fit in HyperEVM fast blocks.
    if should_enable_hypercore_guard(
        chain_id=web3.eth.chain_id,
        any_hypercore_vault=any_hypercore_vault,
        hypercore_vaults=hypercore_vaults,
    ):
        chain_id = web3.eth.chain_id
        cdw_address = get_core_deposit_wallet(chain_id)
        logger.info(
            "Whitelisting Hypercore: CoreWriter=%s, CoreDepositWallet=%s",
            CORE_WRITER_ADDRESS,
            cdw_address,
        )

        initial_multicalls = []

        # The bridge flow starts with approve(USDC, CoreDepositWallet).
        # In explicit-asset mode we must whitelist the underlying token.
        # anyHypercoreVault does not relax ERC-20 validation. When the
        # separate anyAsset escape hatch is disabled, whitelist the underlying
        # token that the Safe approves to CoreDepositWallet.
        if not any_asset:
            if vault is not None:
                underlying_address = Web3.to_checksum_address(vault.functions.asset().call())
            elif underlying_token_address is not None:
                underlying_address = Web3.to_checksum_address(underlying_token_address)
            else:
                raise ValueError("Hypercore guard setup without any_asset requires either vault or underlying_token_address")

            initial_multicalls.append(
                module.functions.whitelistToken(
                    underlying_address,
                    "Underlying token for Hypercore deposit approve",
                )
            )

        initial_multicalls.append(
            module.functions.whitelistCoreWriter(
                Web3.to_checksum_address(CORE_WRITER_ADDRESS),
                Web3.to_checksum_address(cdw_address),
                "Hypercore vault trading",
            )
        )

        explicit_hypercore_vaults = hypercore_vaults or []
        if explicit_hypercore_vaults:
            hypercore_vault_chunks = chunked(
                explicit_hypercore_vaults,
                HYPERCORE_MULTICALL_CHUNK_SIZE,
            )
        else:
            # Dynamic Hypercore policy has no explicit vaults, but still needs
            # the underlying-token and CoreWriter configuration above.
            hypercore_vault_chunks = [[]]

        for chunk_id, chunk in enumerate(hypercore_vault_chunks, start=1):
            multicalls = list(initial_multicalls) if chunk_id == 1 else []
            logger.info(
                "Processing Hypercore vault batch #%d, size %d",
                chunk_id,
                len(chunk),
            )
            start_index = (chunk_id - 1) * HYPERCORE_MULTICALL_CHUNK_SIZE + 1
            for idx, hv_address in enumerate(chunk, start=start_index):
                logger.info("Whitelisting Hypercore vault #%d: %s", idx, hv_address)
                multicalls.append(
                    module.functions.whitelistHypercoreVault(
                        Web3.to_checksum_address(hv_address),
                        f"Hypercore vault: {hv_address}",
                    )
                )

            call = module.functions.multicall(encode_multicalls(multicalls))
            tx_hash = _broadcast(call)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

        entries.append(WhitelistEntry("Hypercore", "CoreWriter", CORE_WRITER_ADDRESS))
        entries.append(WhitelistEntry("Hypercore", "CoreDepositWallet", cdw_address))
        for hv_address in explicit_hypercore_vaults:
            entries.append(WhitelistEntry("Hypercore vault", str(hv_address), hv_address))

        logger.info(
            "Hypercore whitelisting complete: %d explicit vault(s)",
            len(explicit_hypercore_vaults),
        )
    else:
        logger.info("Not whitelisted: Hypercore")

    if any_hypercore_vault:
        logger.info("Allow any Hypercore vault")
        tx_hash = _broadcast(module.functions.setAnyHypercoreVaultAllowed(True, "Allow any Hypercore vault"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Any Hypercore vault", "enabled"))

    # Whitelist all assets
    if any_asset:
        logger.info("Allow any asset whitelist")
        tx_hash = _broadcast(module.functions.setAnyAssetAllowed(True, "Allow any asset"))
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Any asset", "enabled"))
    else:
        logger.info("Using only whitelisted assets")

    # Whitelist vault settle
    if vault is not None:
        logger.info("Whitelist vault settlement")
        if lagoon_max_settlement_amount_raw is None:
            # Backwards compatibility: keep using the original unlimited API
            # unless the caller explicitly opts into settlement safety.
            call = module.functions.whitelistLagoon(vault.address, "Whitelist vault settlement")
        else:
            # This atomic configuration call stores the singleton vault/token/Silo
            # relationship and enables all supported Lagoon v0.5 settlement
            # selectors. The contract independently validates asset() and the
            # Silo-to-vault allowance before accepting the policy.
            call = module.functions.whitelistLagoonWithSettlementLimitAndCooldown(
                vault.address,
                underlying_token_address,
                lagoon_pending_silo_address,
                lagoon_max_settlement_amount_raw,
                lagoon_settlement_window,
                "Enable vault settlement safety",
            )
        tx_hash = _broadcast(call)
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
        entries.append(WhitelistEntry("Vault settlement", "Lagoon vault", vault.address))
        if lagoon_max_settlement_amount_raw is not None:
            configured = module.functions.getLagoonSettlementSafetyConfig(vault.address).call()
            assert configured == [
                True,
                True,
                Web3.to_checksum_address(underlying_token_address),
                Web3.to_checksum_address(lagoon_pending_silo_address),
                lagoon_max_settlement_amount_raw,
                lagoon_settlement_window,
                0,
                0,
            ], f"Unexpected Lagoon settlement safety configuration: {configured}"
            limit_description = f"{lagoon_max_settlement_amount_raw} raw units; {lagoon_settlement_window}s settlement window; asset {underlying_token_address}; Silo {lagoon_pending_silo_address}"
            entries.append(WhitelistEntry("Vault settlement safety", limit_description, vault.address))
    else:
        logger.info("Skipping vault settlement whitelisting (satellite chain, no vault)")

    return entries


def _validate_lighter_api_key_deployment_config(
    *,
    web3: Web3,
    deployer: LocalAccount | HotWallet,
    parameters: LagoonDeploymentParameters,
    primary_asset_manager: HexAddress,
    lighter_deployment: LighterDeployment | None,
    generate_lighter_api_key: bool,
    lighter_api_key_index: int,
    guard_only: bool,
    satellite_chain: bool,
    existing_vault_address: HexAddress | str | None,
    existing_safe_address: HexAddress | str | None,
    max_settlement_amount: Decimal | None,
    lighter_sub_account_count: int = 0,
    lighter_sub_account_api_key_index: int = MIN_API_KEY_INDEX,
) -> None:
    """Validate the narrow Ethereum Lighter activation deployment topology.

    All checks execute before the first deployment transaction. The normal
    Lagoon deployer remains unchanged unless the opt-in flag is set.

    :param web3:
        Web3 connection for the prospective deployment.
    :param deployer:
        Deployment signer.
    :param parameters:
        Lagoon vault parameters.
    :param primary_asset_manager:
        First configured Lagoon asset manager.
    :param lighter_deployment:
        Lighter guard deployment configuration.
    :param generate_lighter_api_key:
        Whether Lighter activation is enabled.
    :param lighter_api_key_index:
        Requested Lighter API-key index.
    :param guard_only:
        Whether only a guard is being deployed.
    :param satellite_chain:
        Whether this is a satellite deployment.
    :param existing_vault_address:
        Optional existing Lagoon vault address.
    :param existing_safe_address:
        Optional existing Safe address.
    :param max_settlement_amount:
        Optional Lagoon asset-manager settlement cap.
    :param lighter_sub_account_count:
        Number of sub-accounts to create during activation.
    :param lighter_sub_account_api_key_index:
        API-key slot registered on each sub-account.
    :return:
        ``None`` after validation.
    """
    if lighter_sub_account_count and not generate_lighter_api_key:
        message = "lighter_sub_account_count requires generate_lighter_api_key"
        raise ValueError(message)
    if not generate_lighter_api_key:
        return
    if not 0 <= lighter_sub_account_count <= LIGHTER_MAX_SUB_ACCOUNTS:
        raise ValueError(f"lighter_sub_account_count must be 0..{LIGHTER_MAX_SUB_ACCOUNTS}")
    if not MIN_API_KEY_INDEX <= lighter_sub_account_api_key_index <= MAX_API_KEY_INDEX:
        raise ValueError(f"lighter_sub_account_api_key_index must be {MIN_API_KEY_INDEX}..{MAX_API_KEY_INDEX}")
    if lighter_sub_account_count:
        # Sub-account creation needs the optional SDK. Fail before any
        # contract deployment or USDC deposit rather than after activation.
        import_lighter_sdk()

    if not isinstance(deployer, HotWallet):
        message = "generate_lighter_api_key requires a HotWallet deployer"
        raise TypeError(message)
    if web3.eth.chain_id != LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID:
        message = f"generate_lighter_api_key is supported only on Ethereum chain ID {LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID}"
        raise ValueError(message)
    if lighter_deployment is None:
        message = "generate_lighter_api_key requires lighter_deployment"
        raise ValueError(message)
    canonical_lighter = LighterDeployment.create_ethereum()
    if Web3.to_checksum_address(lighter_deployment.zk_lighter) != canonical_lighter.zk_lighter or Web3.to_checksum_address(lighter_deployment.usdc) != canonical_lighter.usdc:
        message = "generate_lighter_api_key requires the canonical Ethereum Lighter deployment"
        raise ValueError(message)
    if Web3.to_checksum_address(parameters.underlying) != canonical_lighter.usdc:
        message = "generate_lighter_api_key requires native Ethereum USDC as Lagoon underlying"
        raise ValueError(message)
    if guard_only or satellite_chain or existing_vault_address or existing_safe_address:
        message = "generate_lighter_api_key requires a new full Lagoon vault deployment"
        raise ValueError(message)
    if Web3.to_checksum_address(primary_asset_manager) != Web3.to_checksum_address(deployer.address):
        message = "generate_lighter_api_key requires the deployer as the primary asset manager"
        raise ValueError(message)
    if Web3.to_checksum_address(parameters.valuationManager) != Web3.to_checksum_address(deployer.address):
        message = "generate_lighter_api_key requires the deployer as the valuation manager"
        raise ValueError(message)
    if not MIN_API_KEY_INDEX <= lighter_api_key_index <= MAX_API_KEY_INDEX:
        raise ValueError(f"lighter_api_key_index must be {MIN_API_KEY_INDEX}..{MAX_API_KEY_INDEX}")
    if max_settlement_amount is not None and max_settlement_amount < LIGHTER_BOOTSTRAP_SUBSCRIPTION:
        raise ValueError(f"max_settlement_amount must be at least {LIGHTER_BOOTSTRAP_SUBSCRIPTION} for Lighter bootstrap")

    usdc = fetch_erc20_details(web3, canonical_lighter.usdc, chain_id=LIGHTER_ETHEREUM_DEPLOYMENT_CHAIN_ID)
    if usdc.fetch_balance_of(deployer.address) < LIGHTER_BOOTSTRAP_SUBSCRIPTION:
        raise ValueError(f"Deployer needs at least {LIGHTER_BOOTSTRAP_SUBSCRIPTION} {usdc.symbol} for Lighter bootstrap")


def _activate_lighter_account(
    *,
    web3: Web3,
    deployer: HotWallet,
    safe: Safe,
    vault_address: HexAddress,
    module_address: HexAddress,
    vault_abi: str,
    lighter_deployment: LighterDeployment,
    api_key_index: int,
    sub_account_count: int = 0,
    sub_account_api_key_index: int = MIN_API_KEY_INDEX,
    sub_account_labels: Sequence[str] = (),
    api_key_callback: Callable[[LighterApiKey, str], None] | None = None,
) -> LighterAccountSetup:
    """Fund, activate and register a Lighter API key for a newly deployed Safe.

    This intentionally performs one linear, fail-fast ceremony while the
    deployer can execute the Safe as its initial sole owner. There is no
    automatic recovery state: an interrupted ceremony is reported as a failed
    deployment so an operator can inspect the onchain state before taking
    another action.

    :param web3:
        Ethereum Web3 connection.
    :param deployer:
        Initial sole Safe owner and Lagoon asset manager. The existing Lagoon
        deployment flow retains the deployer when adding requested owners.
    :param safe:
        Newly deployed Safe.
    :param vault_address:
        Newly deployed Lagoon vault address.
    :param module_address:
        Trading strategy module address.
    :param vault_abi:
        Packaged Lagoon vault ABI selection.
    :param lighter_deployment:
        Canonical Ethereum Lighter contracts.
    :param api_key_index:
        Lighter API-key slot to register.
    :param sub_account_count:
        Number of sub-accounts to create with the new master key. Each gets
        one API key registered by a Safe ``changePubKey`` transaction.
    :param sub_account_api_key_index:
        API-key slot registered on each sub-account.
    :return:
        Generated key material and confirmed activation metadata.
    """
    chain_id = web3.eth.chain_id
    lighter_vault = LagoonVault(
        web3,
        VaultSpec(chain_id, vault_address),
        trading_strategy_module_address=module_address,
        vault_abi=vault_abi,
        default_block_identifier="latest",
    )
    activation_token = fetch_erc20_details(web3, lighter_deployment.usdc, chain_id=chain_id)
    safe_balance_before = activation_token.fetch_balance_of(safe.address)
    fund_lagoon_vault(
        web3=web3,
        vault_address=vault_address,
        asset_manager=deployer.address,
        test_account_with_balance=deployer.address,
        trading_strategy_module_address=module_address,
        amount=LIGHTER_BOOTSTRAP_SUBSCRIPTION,
        hot_wallet=deployer,
    )
    expected_raw_amount = activation_token.convert_to_raw(LIGHTER_BOOTSTRAP_SUBSCRIPTION)
    balance_deadline = time.monotonic() + LIGHTER_ACTIVATION_BALANCE_TIMEOUT
    while True:
        safe_balance_after_funding = activation_token.fetch_balance_of(safe.address)
        funded_raw_amount = activation_token.convert_to_raw(safe_balance_after_funding - safe_balance_before)
        if funded_raw_amount >= expected_raw_amount:
            break
        if time.monotonic() >= balance_deadline:
            message = "Lagoon activation funding did not credit the expected Lighter deposit amount to the Safe"
            raise RuntimeError(message)
        logger.warning(
            "Lagoon activation funding is not visible on the read RPC; retrying in %d seconds",
            LIGHTER_ACTIVATION_BALANCE_POLL_SECONDS,
        )
        time.sleep(LIGHTER_ACTIVATION_BALANCE_POLL_SECONDS)

    deposit_tx_hash = deposit_usdc_from_lagoon_safe_into_lighter(
        web3=web3,
        hot_wallet=deployer,
        vault=lighter_vault,
        usdc=activation_token,
        deposit_usdc=LIGHTER_MIN_MAINNET_USDC,
        zk_lighter=lighter_deployment.zk_lighter,
    )

    session = create_lighter_session()
    try:
        account_index = wait_for_lighter_account(session, safe.address)
        observed_collateral = wait_for_lighter_collateral(
            session,
            account_index,
            LIGHTER_MIN_MAINNET_USDC,
        )
        api_key, change_pubkey_tx_hash = _register_lighter_api_key(
            web3=web3,
            deployer=deployer,
            safe=safe,
            session=session,
            account_index=account_index,
            api_key_index=api_key_index,
            zk_lighter=lighter_deployment.zk_lighter,
            api_key_callback=api_key_callback,
            role="master",
        )
        sub_accounts = []
        sub_account_count = len(sub_account_labels) or sub_account_count
        if sub_account_count:
            sub_account_indices = create_lighter_sub_accounts(
                session=session,
                l1_address=safe.address,
                master_account_index=account_index,
                api_key_index=api_key.api_key_index,
                api_private_key=api_key.private_key,
                count=sub_account_count,
            )
            for number, sub_index in enumerate(sub_account_indices):
                sub_key, sub_tx_hash = _register_lighter_api_key(
                    web3=web3,
                    deployer=deployer,
                    safe=safe,
                    session=session,
                    account_index=sub_index,
                    api_key_index=sub_account_api_key_index,
                    zk_lighter=lighter_deployment.zk_lighter,
                    api_key_callback=api_key_callback,
                    role=f"sub-account {sub_account_labels[number] if sub_account_labels else sub_index}",
                )
                sub_accounts.append(
                    LighterSubAccountSetup(
                        account_index=sub_index,
                        api_key_index=sub_key.api_key_index,
                        private_key=sub_key.private_key,
                        public_key=sub_key.public_key,
                        change_pubkey_tx_hash=Web3.to_hex(sub_tx_hash),
                        label=sub_account_labels[number] if sub_account_labels else None,
                    )
                )
    finally:
        session.close()

    return LighterAccountSetup(
        account_index=account_index,
        api_key_index=api_key.api_key_index,
        private_key=api_key.private_key,
        public_key=api_key.public_key,
        activation_amount=LIGHTER_MIN_MAINNET_USDC,
        deposit_tx_hash=deposit_tx_hash,
        change_pubkey_tx_hash=Web3.to_hex(change_pubkey_tx_hash),
        observed_collateral=observed_collateral,
        sub_accounts=tuple(sub_accounts),
    )


def _register_lighter_api_key(
    *,
    web3: Web3,
    deployer: HotWallet,
    safe: Safe,
    session: LighterSession,
    account_index: int,
    api_key_index: int,
    zk_lighter: HexAddress,
    api_key_callback: Callable[[LighterApiKey, str], None] | None = None,
    role: str = "master",
) -> tuple[LighterApiKey, HexBytes]:
    """Generate an API key and register it on a Safe-owned Lighter account.

    The key is registered by a Safe ``changePubKey`` transaction, executed
    while the deployer is still the sole Safe owner, and then awaited in the
    public API. ``account_index`` can be the master account or one of its
    sub-accounts.

    See https://apidocs.lighter.xyz/docs/api-keys

    :param web3:
        Ethereum Web3 connection.
    :param deployer:
        Sole Safe owner executing ``changePubKey``.
    :param safe:
        Safe owning the Lighter account.
    :param session:
        Public Lighter HTTP session.
    :param account_index:
        Master or sub-account index to key.
    :param api_key_index:
        API-key slot to register.
    :param zk_lighter:
        ZkLighter L1 contract address.
    :param api_key_callback:
        Receives the generated key and ``role`` before registration, see
        :attr:`LagoonConfig.lighter_api_key_callback`.
    :param role:
        ``master`` or ``sub-account <id>``, passed to ``api_key_callback``.
    :return:
        Generated key and the ``changePubKey`` transaction hash.
    """
    api_key = generate_lighter_api_key_pair(api_key_index)
    if api_key_callback is not None:
        # Before registration: once changePubKey lands, losing the key needs a Safe transaction to recover.
        api_key_callback(api_key, role)
    tx_hash = execute_change_pubkey(
        web3=web3,
        safe=safe,
        owner_private_key=deployer.private_key.hex(),
        account_index=account_index,
        api_key_index=api_key.api_key_index,
        pubkey=bytes.fromhex(api_key.public_key.removeprefix("0x")),
        zk_lighter=zk_lighter,
        hot_wallet=deployer,
    )
    wait_for_lighter_api_key(
        session,
        account_index,
        api_key.api_key_index,
        api_key.public_key,
        timeout=900,
    )
    return api_key, tx_hash


def deploy_automated_lagoon_vault(
    *,
    web3: Web3,
    deployer: LocalAccount | HotWallet,
    config: LagoonConfig | None = None,
    asset_manager: HexAddress | None = None,
    asset_managers: list[HexAddress | str] | None = None,
    parameters: LagoonDeploymentParameters | None = None,
    safe_owners: list[HexAddress | str] | None = None,
    safe_threshold: int | None = None,
    uniswap_v2: UniswapV2Deployment | None = None,
    uniswap_v3: UniswapV3Deployment | None = None,
    aave_v3: AaveV3Deployment | None = None,
    cowswap: bool = False,
    velora: bool = False,
    gmx_deployment: GMXDeployment | None = None,
    lighter_deployment: "LighterDeployment | None" = None,
    generate_lighter_api_key: bool = False,
    lighter_api_key_index: int = MIN_API_KEY_INDEX,
    lighter_sub_account_count: int = 0,
    lighter_sub_account_api_key_index: int = MIN_API_KEY_INDEX,
    lighter_sub_account_labels: Sequence[str] = (),
    lighter_api_key_callback: Callable[[LighterApiKey, str], None] | None = None,
    cctp_deployment: CCTPDeployment | None = None,
    hypercore_vaults: list[HexAddress | str] | None = None,
    any_hypercore_vault: bool = False,
    any_asset: bool = False,
    etherscan_api_key: str | None = None,
    verifier: Literal["etherscan", "blockscout", "sourcify", "oklink"] | None = None,
    verifier_url: str | None = None,
    use_forge: bool = False,
    between_contracts_delay_seconds: float = 5.0,
    erc_4626_vaults: list[ERC4626Vault] | None = None,
    group_generic_vaults: bool = False,
    guard_only: bool = False,
    existing_vault_address: HexAddress | str | None = None,
    existing_safe_address: HexAddress | str | None = None,
    vault_abi: str = DEFAULT_LAGOON_VAULT_JSON,
    factory_contract: bool = True,
    from_the_scratch: bool = False,
    assets: list[HexAddress | str] | None = None,
    safe_salt_nonce: int | None = None,
    safe_proxy_factory_address: HexAddress | str | None = None,
    max_settlement_amount: Decimal | None = None,
    settlement_window: int = DEFAULT_LAGOON_SETTLEMENT_WINDOW,
    _defer_safe_owners: bool = False,
    link_erc4626_lib: bool | None = None,
) -> LagoonAutomatedDeployment:
    """Deploy a full Lagoon setup with a guard.

    Lagoon automatised vault consists of

    - Safe multisig - we use 1.4.1 here
    - Vault module
    - Lagoon protocol smart contracts
    - TradingStrategyModuleV0 module enabling guarded automated trade executor for the Safe

    For roles
    - The primary asset manager and Valuation Manager (Lagoon) are the same role
    - Multiple asset-manager keys may share the same Guard rights; today this
      mainly supports separate FreqTrade and GMX trading keys, but other
      workflows may use the same pattern in the future
    - The Safe starts 1-of-1 with the deployer; requested owners and the final
      threshold are configured before this function returns.

    .. warning::

        Deployment combines Forge, Safe and Web3 signing. Reuse one deployer
        and let this coordinator keep their transaction nonces consistent.

    .. note ::

        Deployer account must be manually removed from the Safe by new owners.

    Settlement safety
    -----------------

    Set ``max_settlement_amount`` to opt into the Lagoon v0.5 asset-manager
    settlement safety feature. The value is a :class:`~decimal.Decimal` in human-readable
    underlying-token units. Deployment discovers the stock v0.5 pending Silo,
    converts the value with the token's actual ``decimals()``, configures the
    paired module, and reads the complete onchain configuration back before
    continuing.

    The cap is enforced atomically around an asset-manager call through
    ``TradingStrategyModuleV0``. It measures the gross sum of
    deposits and redemptions, so opposite flows cannot evade the limit by
    netting. A rejected settlement reverts the complete Lagoon transaction.
    ``None`` preserves the historical unlimited settlement behaviour, while
    ``Decimal(0)`` permits only zero measured movement. Every successful
    non-zero call consumes its gross flow from ``settlement_window``, which
    defaults to 24 hours. Empty settlements do not start, extend or reset it.

    The amount check is cumulative within the configured window. It does not validate the NAV passed to Lagoon or
    restrict transactions signed directly by Safe governance. It requires the
    stock Lagoon v0.5 ABI and is unavailable on satellite chains, which have no
    Lagoon vault.

    See the `canonical Lagoon smart contract source
    <https://github.com/hopperlabsxyz/lagoon-v0>`__ for the underlying v0.5
    settlement implementation.

    :param web3: Connection for the chain receiving the deployment or policy transactions.
    :param deployer: Account funding and signing deployment transactions; HotWallet manages its nonce sequence.
    :param config:
        Pass a :class:`LagoonConfig` object instead of individual kwargs.
        When provided, all individual deployment kwargs, including
        ``max_settlement_amount`` and ``settlement_window``, are ignored in favour of the values on the
        configuration object.
    :param asset_manager: Legacy single-manager address, superseded when asset_managers is provided.
    :param asset_managers: Manager addresses sharing the configured Guard trading permissions.
    :param parameters: Vault name, denomination asset, fee rates and role addresses, unless supplied through config.
    :param safe_owners: Final multisig owners to configure after temporary deployer-only setup.
    :param safe_threshold: Required signatures after final ownership configuration.
    :param uniswap_v2: Deployment whose routers and tokens need Guard permissions; None omits this integration.
    :param uniswap_v3: Deployment whose router calls need Guard permissions; None omits this integration.
    :param aave_v3: Lending deployment whose supported asset operations need Guard permissions.
    :param cowswap: Link and configure CoW Swap support for this execution module.
    :param velora: Link and configure Velora swap support for this execution module.
    :param gmx_deployment: GMX contracts and markets to support; None leaves this integration disabled.
    :param lighter_deployment: Lighter integration descriptor; None leaves its Guard integration disabled.
    :param generate_lighter_api_key:
        Activate a canonical Ethereum Lighter account after a fixed
        :data:`LIGHTER_BOOTSTRAP_SUBSCRIPTION` Lagoon bootstrap subscription,
        the 1 USDC activation minimum, and register a new API key before the
        Safe owners are finalised. Defaults to ``False``.
    :param lighter_api_key_index:
        Automated Lighter API-key slot to register when activation is enabled.
    :param lighter_sub_account_count:
        Number of Lighter sub-accounts to create during activation, each with
        one API key for an external trading process. Requires
        ``generate_lighter_api_key``.
    :param lighter_sub_account_api_key_index:
        API-key slot registered on each created sub-account.
    :param lighter_sub_account_labels:
        Stable ids of the sub-accounts to create, in creation order. When
        given, one sub-account is created per id and the count is ignored.
    :param lighter_api_key_callback:
        Called with each generated Lighter API key and its role before the
        key is registered, see :attr:`LagoonConfig.lighter_api_key_callback`.
    :param cctp_deployment: Bridge deployment whose contracts and messages need Guard permissions.
    :param hypercore_vaults: Explicit native HyperCore vault addresses available to the manager.
    :param any_hypercore_vault:
        Enable the narrow, HyperEVM-only dynamic native-vault policy instead
        of relying on the generic ``any_asset`` escape hatch. Ignored when
        ``config`` is supplied, like every other individual deployment kwarg.
    :param any_asset: Enable the unsafe broad ERC-20 asset policy; explicit vault recovery authorisation is still required.
    :param etherscan_api_key: Optional explorer credential for source verification; never include it in reports.
    :param verifier: Explorer verification backend used by the selected deployment tool.
    :param verifier_url: Custom verification API endpoint when the chain needs one.
    :param use_forge: Use Forge deployment with optional explorer source verification.
    :param between_contracts_delay_seconds: Seconds between live-chain deployment stages to allow nonce propagation; skipped on Anvil.
    :param link_erc4626_lib:
        Select vault validation on a chain with no initial external vault descriptors.
        By default, legacy deployments link it for future registrations and grouped
        deployments skip it. Configured external vaults always require the library.
    :param group_generic_vaults: Enable group membership for generic vaults after resolving specialised policies.
    :param erc_4626_vaults: External vault descriptors to admit. An explicit recovery cap additionally configures the guarded public recovery call.
    :param guard_only:
        Deploy a new version of the guard smart contract and skip deploying the actual vault.
    :param existing_vault_address: Existing Lagoon vault to reuse when replacing its execution module.
    :param existing_safe_address: Existing custody Safe paired with the reused vault.
    :param vault_abi: Stored ABI identifier for the selected Lagoon contract version.
    :param factory_contract: Use the chain factory deployment path instead of direct proxy deployment.
    :param from_the_scratch:
        Deploy a fee registry contract as well.

        A new chain deployment.
    :param assets: Additional ERC-20 addresses permitted by the deployment policy.
    :param safe_salt_nonce:
        If set, deploy the Safe using CREATE2 via the canonical SafeProxyFactory
        for a deterministic address. Use the same value across chains to get the
        same Safe address everywhere.
    :param safe_proxy_factory_address:
        Override the Safe ProxyFactory address. Defaults to the canonical v1.4.1
        factory (``0x4e1DCf7AD4e460CfD30791CCC4F9c8a4f820ec67``).
        See `Safe canonical deployments <https://github.com/safe-global/safe-deployments>`__
        and `Safe contract deployment docs <https://docs.safe.global/core-api/safe-contracts-deployment>`__.
    :param max_settlement_amount:
        Optional maximum gross Lagoon settlement for one asset-manager module
        transaction, expressed in human-readable underlying-token units as a
        :class:`~decimal.Decimal`. ``None`` keeps unlimited backwards-compatible
        behaviour. See :attr:`LagoonConfig.max_settlement_amount` for security
        semantics and supported topology.
    :param settlement_window:
        Positive fixed duration in seconds for the capped asset-manager's
        cumulative gross settlement budget. Defaults to 24 hours. Ignored when
        the maximum amount safety feature is disabled.
    :param _defer_safe_owners:
        Internal multichain hook: retain temporary sole deployer ownership until
        the coordinator completes funding and verifies the Lighter API key.
    :return: Deployment report containing the bound vault/Safe module, role addresses and deployment receipts.
    """

    if config is not None:
        # New-style: extract all fields from config into local variables
        # so the rest of the function body works unchanged
        parameters = config.parameters
        asset_manager = config.asset_manager
        asset_managers = config.asset_managers
        safe_owners = config.safe_owners
        safe_threshold = config.safe_threshold
        uniswap_v2 = config.uniswap_v2
        uniswap_v3 = config.uniswap_v3
        aave_v3 = config.aave_v3
        cowswap = config.cowswap
        velora = config.velora
        gmx_deployment = config.gmx_deployment
        lighter_deployment = config.lighter_deployment
        generate_lighter_api_key = config.generate_lighter_api_key
        lighter_api_key_index = config.lighter_api_key_index
        lighter_sub_account_count = config.lighter_sub_account_count
        lighter_sub_account_api_key_index = config.lighter_sub_account_api_key_index
        lighter_sub_account_labels = config.lighter_sub_account_labels
        lighter_api_key_callback = config.lighter_api_key_callback
        cctp_deployment = config.cctp_deployment
        any_hypercore_vault = config.any_hypercore_vault
        any_asset = config.any_asset
        etherscan_api_key = config.etherscan_api_key
        verifier = config.verifier
        verifier_url = config.verifier_url
        use_forge = config.use_forge
        between_contracts_delay_seconds = config.between_contracts_delay_seconds
        link_erc4626_lib = config.link_erc4626_lib
        group_generic_vaults = config.group_generic_vaults
        erc_4626_vaults = config.erc_4626_vaults
        guard_only = config.guard_only
        existing_vault_address = config.existing_vault_address
        existing_safe_address = config.existing_safe_address
        vault_abi = config.vault_abi
        factory_contract = config.factory_contract
        from_the_scratch = config.from_the_scratch
        assets = config.assets
        hypercore_vaults = config.hypercore_vaults
        safe_salt_nonce = config.safe_salt_nonce
        safe_proxy_factory_address = config.safe_proxy_factory_address
        forge_cache_dir = config.forge_cache_dir
        deploy_retries = config.deploy_retries
        satellite_chain = config.satellite_chain
        max_settlement_amount = config.max_settlement_amount
        settlement_window = config.settlement_window
    else:
        # Legacy kwargs: validate required arguments
        assert parameters is not None, "parameters required when config not provided"
        assert safe_owners is not None, "safe_owners required when config not provided"
        assert safe_threshold is not None, "safe_threshold required when config not provided"
        forge_cache_dir = None
        deploy_retries = 1
        satellite_chain = False

    _validate_lagoon_settlement_limit_config(
        max_settlement_amount,
        settlement_window,
        vault_abi,
        satellite_chain,
    )
    validate_hypercore_guard_config(
        chain_id=web3.eth.chain_id,
        any_hypercore_vault=any_hypercore_vault,
        hypercore_vaults=hypercore_vaults,
    )

    normalised_asset_managers = _normalise_asset_managers(asset_manager, asset_managers)
    primary_asset_manager = normalised_asset_managers[0]
    asset_manager = primary_asset_manager
    if parameters.valuationManager is None:
        parameters.valuationManager = primary_asset_manager

    _validate_lighter_api_key_deployment_config(
        web3=web3,
        deployer=deployer,
        parameters=parameters,
        primary_asset_manager=primary_asset_manager,
        lighter_deployment=lighter_deployment,
        generate_lighter_api_key=generate_lighter_api_key,
        lighter_api_key_index=lighter_api_key_index,
        guard_only=guard_only,
        satellite_chain=satellite_chain,
        existing_vault_address=existing_vault_address,
        existing_safe_address=existing_safe_address,
        max_settlement_amount=max_settlement_amount,
        lighter_sub_account_count=len(lighter_sub_account_labels) or lighter_sub_account_count,
        lighter_sub_account_api_key_index=lighter_sub_account_api_key_index,
    )
    if len(set(lighter_sub_account_labels)) != len(lighter_sub_account_labels):
        raise ValueError(f"lighter_sub_account_labels must be unique: {lighter_sub_account_labels}")

    legacy = vault_abi == LEGACY_LAGOON_VAULT_JSON

    logger.info("Beginning Lagoon vault deployment, legacy mode: %s, ABI is %s", legacy, vault_abi)

    start_balance = web3.eth.get_balance(deployer.address)

    if existing_vault_address:
        assert guard_only, "You cannot pass existing vault address without guard_only=True"
    elif not existing_safe_address:
        assert len(safe_owners) >= 1, "Multisig owners emptty"

    if guard_only:
        assert existing_safe_address, "You must pass existing safe address if guard_only=True"
        if not satellite_chain:
            assert existing_vault_address, "You must pass existing vault address on the source chain if guard_only=True"
    elif existing_safe_address:
        raise AssertionError("existing_safe_address is only supported when guard_only=True")

    if satellite_chain:
        assert not existing_vault_address, "satellite_chain does not use existing_vault_address"

    chain_id = web3.eth.chain_id

    if isinstance(deployer, HotWallet):
        # Production nonce hack
        deployer_local_account = deployer.account
    else:
        deployer_local_account = deployer

    # HyperEVM dual-block architecture: enable large blocks only around
    # contract deployments that exceed the small block gas limit (~2-3M).
    # When a pre-deployed factory exists (mainnet), Safe and Lagoon vault
    # deployment uses lightweight proxies that fit in small blocks — only
    # TradingStrategyModuleV0 (~5.4M gas) needs big blocks.
    # From-scratch deployment (testnet) needs big blocks for everything.
    # Configuration transactions (guard setup, ownership, approvals) always
    # use small blocks for fast ~1 second confirmation.
    # https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/hyperevm/dual-block-architecture
    from eth_defi.hyperliquid.block import big_blocks_for_deployment, preflight_check_big_blocks

    _private_key_hex = deployer_local_account._private_key.hex()

    # Fail early if HyperEVM big blocks cannot be toggled for the deployer.
    # Without this check, the deployment would proceed through several
    # contract deploys in small blocks and only fail later with an opaque
    # "exceeds block gas limit" error when big blocks are actually needed.
    preflight_check_big_blocks(web3, _private_key_hex)

    existing_guard_module = None
    beacon_proxy_factory_address = None
    vault_contract = None

    def _broadcast(bound_func: ContractFunction) -> HexBytes:
        """Broadcast and confirm a deployment configuration transaction.

        Synchronise the signer nonce and wait for a successful receipt. Live
        providers retain the propagation delay; Anvil needs no additional
        propagation sleep after the receipt is confirmed.

        :param bound_func:
            Configuration call bound to the deployed contract.
        :return:
            Confirmed transaction hash.
        """
        assert isinstance(bound_func, ContractFunction)
        assert bound_func.args is not None
        if isinstance(deployer, HotWallet):
            # Path must be taken with prod deployers
            deployer.sync_nonce(web3)
            # Apply a safety multiplier over the node's gas estimate. On Arbitrum
            # (incl. Sepolia) eth_estimateGas under-estimates guard-setup calls
            # like allowReceiver, which then revert onchain with "out of gas".
            # Falls back to the default auto-estimate if estimation raises.
            gas_limit = None
            try:
                estimated_gas = bound_func.estimate_gas({"from": deployer.address})
                gas_limit = int(estimated_gas * DEFAULT_DEPLOYMENT_GAS_MULTIPLIER)
                if web3.eth.chain_id in (998, 999) and bound_func.fn_name == "multicall":
                    # Guard configuration runs in a fast block. Do not let the
                    # generic multiplier create a transaction the node rejects
                    # before it can use the measured safe batch size.
                    gas_limit = min(gas_limit, HYPEREVM_FAST_BLOCK_GAS_LIMIT)
            except (ValueError, ContractLogicError) as e:
                logger.warning("Gas estimation failed for %s, using node auto-estimate: %s", bound_func.fn_name, e)
            tx_hash = deployer.transact_and_broadcast_with_contract(bound_func, gas_limit=gas_limit)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            # Receipt confirmation already serialises local Anvil writes.
            if not is_anvil(web3):
                logger.info("Sleeping for 2 seconds to wait for nonce to propagate")
                time.sleep(2)
            return tx_hash
        elif isinstance(deployer, LocalAccount):
            # Only for Anvil
            # Will cause nonce sync errors in proc
            return bound_func.transact({"from": deployer.address})
        else:
            raise NotImplementedError(f"No idea about: {deployer}")

    # Auto-detect from_the_scratch when no beacon proxy factory exists for the chain.
    # Must happen before _need_big_blocks_for_proxy is set, since from-scratch
    # deployment requires big blocks for both Safe and vault contract deployment.
    if not from_the_scratch and chain_id not in LAGOON_BEACON_PROXY_FACTORIES:
        logger.info(
            "No beacon proxy factory for chain %d, auto-enabling from_the_scratch deployment",
            chain_id,
        )
        from_the_scratch = True
        use_forge = True

    # When a pre-deployed factory exists, Safe proxy deployment fits in small blocks.
    # From-scratch deployment needs big blocks for the full Safe contract.
    _need_big_blocks_for_proxy = from_the_scratch

    def _resolve_existing_guard_module(safe: Safe, vault_contract: Contract | None = None) -> Contract:
        modules = safe.retrieve_modules()
        for module_addr in modules:
            module = get_deployed_contract(web3, "safe-integration/TradingStrategyModuleV0.json", module_addr)

            try:
                governance_address = module.functions.getGovernanceAddress().call()
            except Exception:
                continue

            if governance_address == safe.address:
                return module

        vault_label = f" with vault {vault_contract.address}" if vault_contract is not None else ""
        raise AssertionError(f"Cannot find TradingStrategyModuleV0 on Safe {safe.address}{vault_label}, modules {modules}")

    _hot_wallet = deployer if isinstance(deployer, HotWallet) else None

    if not existing_safe_address:
        # Deploy a Safe multisig that forms the core of Lagoon vault
        with big_blocks_for_deployment(web3, _private_key_hex) if _need_big_blocks_for_proxy else nullcontext():
            if safe_salt_nonce is not None:
                safe = deploy_safe_with_deterministic_address(
                    web3,
                    deployer_local_account,
                    owners=[deployer.address],
                    threshold=1,
                    salt_nonce=safe_salt_nonce,
                    proxy_factory_address=safe_proxy_factory_address or "0x4e1DCf7AD4e460CfD30791CCC4F9c8a4f820ec67",
                    hot_wallet=_hot_wallet,
                )
            else:
                safe = deploy_safe(
                    web3,
                    deployer_local_account,
                    owners=[deployer.address],
                    threshold=1,
                )

        parameters.safe = safe.address
        logger.info("Deployed new Safe: %s", safe.address)

        # When no HotWallet is available, Safe deployment bypasses nonce
        # tracking (uses LocalAccount directly via safe-eth-py).  Sync so
        # subsequent deploys use the correct onchain nonce.
        # When HotWallet IS available, nonce was already allocated via
        # hot_wallet.allocate_nonce() inside deploy_safe_with_deterministic_address.
        if isinstance(deployer, HotWallet) and safe_salt_nonce is None:
            deployer.sync_nonce(web3)
    else:
        safe = fetch_safe_deployment(
            web3,
            existing_safe_address,
            # Only added in Lagoon v0.5
            #  vault_contract.functions.safe().call()
        )
        logger.info("Using existing Safe: %s", safe.address)
        parameters.safe = safe.address

        if existing_vault_address:
            vault_contract = get_deployed_contract(
                web3,
                vault_abi,
                existing_vault_address,
            )

            try:
                vault_contract.functions.totalAssets().call()
            except Exception as e:
                raise RuntimeError(f"Does not look like Lagoon vault: {existing_vault_address}") from e

        existing_guard_module = _resolve_existing_guard_module(safe, vault_contract)

    # SECURITY: Lagoon intentionally has no Safe fallback handler. Do not add
    # one: Gnosis Pay traced its ERC-1271 bug to Zodiac Delay/Roles, while a
    # handler would still add an unnecessary authentication path. See:
    # https://www.gnosis.io/blog/post-mortem-gnosis-pay-vulnerability-exploit
    assert_safe_fallback_handler_disabled(safe)

    if not is_anvil(web3):
        logger.info("Between contracts deployment delay: Sleeping %s for new nonce to propagade", between_contracts_delay_seconds)
        time.sleep(between_contracts_delay_seconds)

    beacon_proxy_factory_abi = "lagoon/BeaconProxyFactory.json"  # Default ABI (legacy)
    if not existing_vault_address and not satellite_chain:
        with big_blocks_for_deployment(web3, _private_key_hex) if _need_big_blocks_for_proxy else nullcontext():
            if from_the_scratch:
                # Deploy the full Lagoon protocol with fee registry and beacon proxy factory,
                # setting out Safe as the protocol owner
                beacon_proxy_factory_contract = deploy_fresh_lagoon_protocol(
                    web3=web3,
                    deployer=deployer,
                    safe=safe,
                    etherscan_api_key=etherscan_api_key,
                    verifier=verifier,
                    verifier_url=verifier_url,
                    broadcast_func=_broadcast,
                    cache_dir=forge_cache_dir,
                    deploy_retries=deploy_retries,
                    use_forge=use_forge,
                )
                beacon_proxy_factory_address = beacon_proxy_factory_contract.address
            else:
                beacon_factory = LAGOON_BEACON_PROXY_FACTORIES.get(chain_id)
                assert beacon_factory, f"No beacon factory in LAGOON_BEACON_PROXY_FACTORIES for {chain_id}"
                beacon_proxy_factory_address = beacon_factory["address"]
                beacon_proxy_factory_abi = beacon_factory["abi"]

            assert beacon_proxy_factory_address, f"Cannot deploy Lagoon vault beacon proxy on chain {chain_id}, no factory address found. Registered factories: {pformat(LAGOON_BEACON_PROXY_FACTORIES)}"

            vault_contract = deploy_lagoon(
                web3=web3,
                deployer=deployer,
                safe=safe,
                asset_manager=asset_manager,
                parameters=parameters,
                owner=safe.address,
                etherscan_api_key=etherscan_api_key,
                use_forge=use_forge,
                vault_abi=vault_abi,
                factory_contract=factory_contract,
                legacy=legacy,
                beacon_proxy_factory_address=beacon_proxy_factory_address,
                beacon_proxy_factory_abi=beacon_proxy_factory_abi,
            )

    if not is_anvil(web3):
        logger.info("Between contracts deployment delay: Sleeping %s for new nonce to propagade", between_contracts_delay_seconds)
        time.sleep(between_contracts_delay_seconds)

    # Always use the non-Forge path for TradingStrategyModuleV0 because
    # ``forge create`` does not support dynamic library linking.
    # The Lagoon protocol contracts (ProtocolRegistry, Vault, BeaconProxyFactory)
    # can use Forge because they have no library dependencies.
    # Big blocks are handled inside deploy_safe_trading_strategy_module() —
    # only the module itself (~5.4M gas) needs big blocks, not the libraries.
    if link_erc4626_lib is None:
        # Legacy deployments allow owners to add their first external vault later.
        link_erc4626_lib = not group_generic_vaults
    erc4626_lib_linked = bool(erc_4626_vaults) or link_erc4626_lib
    module = deploy_safe_trading_strategy_module(
        web3=web3,
        deployer=deployer,
        safe=safe,
        etherscan_api_key=etherscan_api_key,
        verifier=verifier,
        verifier_url=verifier_url,
        use_forge=False,
        enable_on_safe=not guard_only,
        uniswap_v2=uniswap_v2,
        uniswap_v3=uniswap_v3,
        cowswap=cowswap,
        velora=velora,
        gmx_deployment=gmx_deployment,
        lighter_deployment=lighter_deployment,
        lagoon=not satellite_chain,
        link_erc4626_lib=erc4626_lib_linked,
        redemption_recovery=any(v.redemption_recovery_max_fee_bps is not None for v in (erc_4626_vaults or [])),
    )

    if not is_anvil(web3):
        logger.info("Between contracts deployment delay: Sleeping %s for new nonce to propagade", between_contracts_delay_seconds)
        time.sleep(between_contracts_delay_seconds)

    if isinstance(deployer, HotWallet):
        deployer.sync_nonce(web3)

    # These values remain unset for the backwards-compatible unlimited path.
    # When a public API caller supplies a human-readable cap, resolve all
    # contract-specific values here rather than asking callers to know Lagoon's
    # private v0.5 storage layout or hard-code the underlying token decimals.
    lagoon_pending_silo_address = None
    lagoon_max_settlement_amount_raw = None
    if vault_contract is not None and max_settlement_amount is not None:
        # Lagoon v0.5 removed the public Silo getter. LagoonVault.silo_address
        # is the canonical storage-slot reader used elsewhere in this package.
        lagoon_vault_for_setup = LagoonVault(
            web3,
            VaultSpec(chain_id, vault_contract.address),
            trading_strategy_module_address=module.address,
            vault_abi=vault_abi,
            default_block_identifier="latest",
        )
        underlying = fetch_erc20_details(web3, parameters.underlying, chain_id=chain_id)
        lagoon_pending_silo_address = lagoon_vault_for_setup.silo_address
        # TokenDetails performs the conversion from public human units to the
        # raw uint256 units stored and compared by LagoonLib. Never assume USDC
        # decimals here: Lagoon supports other underlying ERC-20 assets.
        lagoon_max_settlement_amount_raw = underlying.convert_to_raw(max_settlement_amount)

    # Configure TradingStrategyModuleV0 guard — runs in small blocks
    whitelisted_items = setup_guard(
        web3=web3,
        safe=safe,
        vault=vault_contract,
        deployer=deployer,
        owner=safe.address,
        asset_managers=normalised_asset_managers,
        module=module,
        uniswap_v2=uniswap_v2,
        uniswap_v3=uniswap_v3,
        aave_v3=aave_v3,
        cowswap=cowswap,
        velora=velora,
        gmx_deployment=gmx_deployment,
        lighter_deployment=lighter_deployment,
        cctp_deployment=cctp_deployment,
        hypercore_vaults=hypercore_vaults,
        any_hypercore_vault=any_hypercore_vault,
        erc_4626_vaults=erc_4626_vaults,
        group_generic_vaults=group_generic_vaults,
        any_asset=any_asset,
        broadcast_func=_broadcast,
        assets=assets,
        underlying_token_address=parameters.underlying,
        lagoon_pending_silo_address=lagoon_pending_silo_address,
        lagoon_max_settlement_amount_raw=lagoon_max_settlement_amount_raw,
        lagoon_settlement_window=settlement_window,
    )

    # Approve GMX collateral tokens for SyntheticsRouter via performCall.
    # The underlying token (e.g. USDC) is always approved; extra tokens from
    # gmx_deployment.tokens are approved too (deduplicated).
    if gmx_deployment and not guard_only:
        tokens_to_approve = {Web3.to_checksum_address(parameters.underlying)}
        if gmx_deployment.tokens:
            tokens_to_approve.update(Web3.to_checksum_address(t) for t in gmx_deployment.tokens)

        synthetics_router = Web3.to_checksum_address(gmx_deployment.synthetics_router)

        for token_address in sorted(tokens_to_approve):
            token = fetch_erc20_details(web3, token_address, chain_id=chain_id)
            approve_func = token.contract.functions.approve(synthetics_router, 2**256 - 1)
            approve_data = encode_function_call(approve_func, approve_func.arguments)
            wrapped = module.functions.performCall(token_address, approve_data, 0)
            tx_hash = _broadcast(wrapped)
            assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)
            logger.info("GMX collateral approved: %s (%s) for SyntheticsRouter", token.symbol, token_address)

    # After everything is deployed, fix ownership
    # 1. Transfer TradingStrategyModuleV0 module ownership to Gnosis
    # 2. Approve redemptions for Safe. USDC must be transferable to Vault (not Silo).
    # 3. Set Gnosis to a true multisig

    # 1. Transfer guard ownership to Gnosis
    assert module.functions.owner().call() == deployer.address
    tx_hash = _broadcast(module.functions.transferOwnership(safe.address))
    assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

    gas_estimate = estimate_gas_price(web3)
    lighter_account_setup = None

    if not guard_only and not satellite_chain:
        # 2. USDC.approve() for redemptions on Safe
        underlying = fetch_erc20_details(web3, parameters.underlying, chain_id=chain_id)
        tx_data = underlying.contract.functions.approve(vault_contract.address, 2**256 - 1).build_transaction(
            {
                "from": deployer.address,
                # "gas": 0,
                # "gasPrice": 0,
            }
        )

        gas_estimate = estimate_gas_price(web3)
        tx_data = apply_gas(tx_data, gas_estimate)
        safe_tx = safe.build_multisig_tx(underlying.address, 0, tx_data["data"])
        safe_tx.sign(deployer_local_account._private_key.hex())
        tx_hash, tx = execute_safe_tx(
            safe_tx,
            tx_sender_private_key=deployer_local_account._private_key.hex(),
            tx_gas=1_500_000,
            gas_fee=gas_estimate,
            hot_wallet=_hot_wallet,
        )
        assert_transaction_success_with_explanation(web3, tx_hash, timeout=DEFAULT_TX_CONFIRMATION_TIMEOUT)

        if not is_anvil(web3):
            gnosis_sleep = 20.0
            logger.info("Gnosis GS206 sync issue sleep %s seconds", gnosis_sleep)
            time.sleep(gnosis_sleep)

        if generate_lighter_api_key:
            assert isinstance(deployer, HotWallet)
            assert lighter_deployment is not None
            lighter_account_setup = _activate_lighter_account(
                web3=web3,
                deployer=deployer,
                safe=safe,
                vault_address=vault_contract.address,
                module_address=module.address,
                vault_abi=vault_abi,
                lighter_deployment=lighter_deployment,
                api_key_index=lighter_api_key_index,
                sub_account_count=lighter_sub_account_count,
                sub_account_labels=lighter_sub_account_labels,
                sub_account_api_key_index=lighter_sub_account_api_key_index,
                api_key_callback=lighter_api_key_callback,
            )

        # 3. Set owners after activation; multichain coordinates this after all workers.
        if not _defer_safe_owners:
            add_new_safe_owners(
                web3,
                safe,
                deployer_local_account,
                owners=safe_owners,
                threshold=safe_threshold,
                hot_wallet=_hot_wallet,
            )
    elif satellite_chain and not _defer_safe_owners:
        # Satellite chains still need Safe owners set up
        add_new_safe_owners(
            web3,
            safe,
            deployer_local_account,
            owners=safe_owners,
            threshold=safe_threshold,
            hot_wallet=_hot_wallet,
        )

    if satellite_chain:
        vault_or_satellite = LagoonSatelliteVault(
            web3,
            safe_address=safe.address,
            trading_strategy_module_address=module.address,
        )
    else:
        vault_or_satellite = LagoonVault(
            web3,
            VaultSpec(chain_id, vault_contract.address),
            trading_strategy_module_address=module.address,
            vault_abi=vault_abi,
            default_block_identifier="latest",
        )

    end_balance = web3.eth.get_balance(deployer.address)

    return LagoonAutomatedDeployment(
        chain_id=chain_id,
        vault=vault_or_satellite,
        trading_strategy_module=module,
        asset_managers=normalised_asset_managers,
        valuation_manager=parameters.valuationManager,
        multisig_owners=safe_owners,
        block_number=web3.eth.block_number,
        deployer=deployer.address,
        parameters=parameters,
        old_trading_strategy_module=existing_guard_module,
        vault_abi=vault_abi,
        safe_address=safe.address,
        beacon_proxy_factory=beacon_proxy_factory_address,
        gas_used=Decimal((start_balance - end_balance) / 10**18),
        safe_salt_nonce=safe_salt_nonce,
        whitelisted_items=tuple(whitelisted_items),
        group_generic_vaults=group_generic_vaults,
        erc4626_lib_linked=erc4626_lib_linked,
        lighter_account_setup=lighter_account_setup,
    )


#  https://github.com/hopperlabsxyz/lagoon-v0
LAGOON_BEACONS = {
    # Base
    8453: "0xD69BC314bdaa329EB18F36E4897D96A3A48C3eeF",
}

#  https://github.com/hopperlabsxyz/lagoon-v0
LAGOON_LEGACY_BEACONS = {
    # Base
    8453: "0xD69BC314bdaa329EB18F36E4897D96A3A48C3eeF",
}


# https://github.com/hopperlabsxyz/lagoon-v0
# https://basescan.org/address/0xc953fd298fdfa8ed0d38ee73772d3e21bf19c61b#readContract
LAGOON_FEE_REGISTRIES = {
    # Base
    8453: "0x6dA4D1859bA1d02D095D2246142CdAd52233e27C",
}

#: https://basescan.org/address/0xC953Fd298FdfA8Ed0D38ee73772D3e21Bf19c61b#writeContract
#: https://docs.lagoon.finance/vault/create-your-vault
LAGOON_BEACON_PROXY_FACTORIES = {
    # Ethereum
    # https://docs.lagoon.finance/resources/networks-and-addresses
    # https://etherscan.io/address/0x8D6f5479B14348186faE9BC7E636e947c260f9B1
    1: {
        "abi": "lagoon/OptinProxyFactory.json",
        "address": "0x8D6f5479B14348186faE9BC7E636e947c260f9B1",
    },
    # Base
    8453: {
        "abi": "lagoon/BeaconProxyFactory.json",
        "address": "0xC953Fd298FdfA8Ed0D38ee73772D3e21Bf19c61b",
    },
    # Arbitrum
    # 42161: "0x9De724B0efEe0FbA07FE21a16B9Bf9bBb5204Fb4",
    # Arbitrum new
    # Impl https://arbiscan.io/address/0xbb2de8e36eb36dbc20d71c503711763a4be3b1b2#readContract
    # Proxy https://arbiscan.io/address/0xb1ee4f77a1691696a737ab9852e389cf4cb1f1f5#writeProxyContract#F1
    42161: {
        "abi": "lagoon/OptinProxyFactory.json",
        "address": "0xb1ee4f77a1691696a737ab9852e389cf4cb1f1f5",
    },
    # Derive
    # https://explorer.derive.xyz/address/0x4058140097F313886536bd64a7C1D25FF7356931
    957: {
        "abi": "lagoon/BeaconProxyFactory.json",
        "address": "0x4058140097F313886536bd64a7C1D25FF7356931",
    },
    # HyperEVM
    # https://docs.lagoon.finance/resources/networks-and-addresses
    999: {
        "abi": "lagoon/OptinProxyFactory.json",
        "address": "0x90beB507A1BA7D64633540cbce615B574224CD84",
    },
    # Monad
    # https://docs.lagoon.finance/resources/networks-and-addresses
    143: {
        "abi": "lagoon/OptinProxyFactory.json",
        "address": "0xcCdC4d06cA12A29C47D5d105fED59a6D07E9cf70",
    },
}


def deploy_multichain_lagoon_vault(  # noqa: PLR0914 - keep phase ordering visible in the coordinator
    *,
    chain_web3: dict[str, Web3],
    deployer: LocalAccount,
    chain_configs: dict[str, LagoonConfig],
    max_workers: int | None = None,
    lighter_activation: "LagoonLighterActivation | None" = None,
) -> LagoonMultichainDeployment:
    """Deploy Lagoon vaults across multiple chains with a shared deterministic Safe.

    Uses CREATE2 via the canonical Safe v1.4.1 ProxyFactory to produce the
    same Safe address on every chain. Every chain gets a distinct Safe contract
    and guard module at matching addresses. Non-satellite chains additionally
    get a Lagoon vault paired with that chain's Safe.

    Deploys all chains in parallel using threads to minimise wall-clock time.

    Each chain receives its own :class:`LagoonConfig` with chain-specific
    whitelisting (ERC-4626 vaults, Hypercore vaults, CCTP, CowSwap, etc.) and
    an optional chain-specific Lagoon settlement safety policy.
    All configs must share the same ``safe_salt_nonce`` to ensure deterministic
    Safe addresses.

    ``LagoonConfig.max_settlement_amount`` and its settlement window are forwarded to the public
    single-chain deployment API and is converted using that chain's underlying
    token decimals. Configure it only for chains which deploy or reuse a Lagoon
    vault. Satellite chains contain only a Safe and guard module and therefore
    reject settlement-safety configuration instead of silently ignoring it.

    :param chain_web3:
        Mapping of chain names (lowercase, matching :data:`eth_defi.chain.CHAIN_NAMES`)
        to Web3 instances. Example: ``{"ethereum": w3_eth, "arbitrum": w3_arb}``.

    :param deployer:
        The deployer account. A separate :class:`HotWallet` is created per chain
        for nonce management.

    :param chain_configs:
        Per-chain :class:`LagoonConfig` instances. Keys must match ``chain_web3`` keys.
        All configs must have the same ``safe_salt_nonce`` set.
        The ``parameters.underlying`` field is auto-resolved per chain from
        :data:`eth_defi.token.USDC_NATIVE_TOKEN` if set to a zero/empty address.
        Set ``max_settlement_amount`` independently on each non-satellite config
        to enable the atomic cumulative gross-settlement window safety feature
        for that chain's Lagoon vault.

    :param max_workers:
        Maximum number of parallel deployment threads.
        Defaults to the number of chains.

    :param lighter_activation:
        Optional coordinated hub subscription, CCTP funding and Ethereum
        satellite activation. All contract workers finish before funding and
        owner finalisation follows verified key registration. The protected
        progress file supports explicit manual recovery after interruption.

    :return:
        :class:`LagoonMultichainDeployment` with per-chain results.
    """
    # The coordinator depends on this module's deployment dataclasses.
    from eth_defi.erc_4626.vault_protocol.lagoon.lighter import fund_and_activate_lighter, preflight_lighter_multichain
    from eth_defi.token import USDC_NATIVE_TOKEN

    assert len(chain_web3) >= 1, "Must deploy to at least one chain"
    assert set(chain_configs.keys()) == set(chain_web3.keys()), f"chain_configs and chain_web3 must have the same keys: configs={set(chain_configs.keys())}, web3={set(chain_web3.keys())}"

    # Validate all configs share the same safe_salt_nonce.
    # Guard-only redeploys that reuse an existing Safe do not need a nonce.
    salt_nonces = {name: c.safe_salt_nonce for name, c in chain_configs.items()}
    unique_nonces = set(salt_nonces.values())
    assert len(unique_nonces) == 1, f"All configs must share the same safe_salt_nonce: {salt_nonces}"
    safe_salt_nonce = next(iter(unique_nonces))
    if safe_salt_nonce is None:
        existing_safes = {name: c.existing_safe_address for name, c in chain_configs.items()}
        unique_existing_safes = set(existing_safes.values())
        assert len(unique_existing_safes) == 1, f"All configs must share the same existing_safe_address: {existing_safes}"
        existing_safe_address = next(iter(unique_existing_safes))
        assert existing_safe_address is not None, "safe_salt_nonce may only be omitted when reusing an existing Safe"
        assert all(c.guard_only for c in chain_configs.values()), "safe_salt_nonce may only be omitted for guard-only multichain redeploys"

    progress_lock = threading.Lock()
    wallets: dict[str, HotWallet] = {}

    def progress(stage: str, **details: Any) -> None:
        """Persist serialised cross-chain progress to the protected report."""
        assert lighter_activation is not None
        with progress_lock:
            record_activation(lighter_activation.report_path, stage, **details)

    if lighter_activation is not None:
        preflight_lighter_multichain(chain_web3, chain_configs, deployer, lighter_activation)
        create_activation_report(lighter_activation.report_path)
        progress("preflight_complete", deployer=deployer.address, safe_salt_nonce=safe_salt_nonce)

    if max_workers is None:
        max_workers = len(chain_web3)

    # When from_the_scratch configs use forge, concurrent processes would
    # conflict on the shared project cache.  Give each chain its own
    # cache/out directory under /tmp so they can run in parallel.
    needs_forge = any(c.from_the_scratch for c in chain_configs.values())
    if needs_forge:
        import tempfile

        forge_tmp_root = Path(tempfile.mkdtemp(prefix="lagoon-forge-"))
        logger.info("Using per-chain forge cache directories under %s", forge_tmp_root)
    else:
        forge_tmp_root = None

    def _deploy_single_chain(chain_name: str, web3: Web3) -> tuple[str, LagoonAutomatedDeployment]:
        import threading

        threading.current_thread().name = chain_name
        chain_id = web3.eth.chain_id
        logger.info("Deploying Lagoon vault on %s (chain %d)", chain_name, chain_id)

        # Create a per-chain HotWallet for nonce management
        wallet = HotWallet(deployer)
        wallet.sync_nonce(web3)
        wallets[chain_name] = wallet
        if lighter_activation is not None:
            progress("chain_setup_started", chain=chain_name, chain_id=chain_id, initial_nonce=wallet.current_nonce)

        # Shallow-copy the config so thread-local mutations don't leak.
        # Web3-bound objects (uniswap_v3, aave_v3, etc.) contain thread locks
        # and cannot be deep-copied. Only ``parameters`` needs a deep copy
        # because we mutate ``underlying`` below.
        per_chain_config = copy.copy(chain_configs[chain_name])
        per_chain_config.parameters = copy.deepcopy(chain_configs[chain_name].parameters)

        # Auto-resolve underlying token (USDC) per chain if not already set
        if per_chain_config.parameters.underlying is None or per_chain_config.parameters.underlying == "":
            usdc = USDC_NATIVE_TOKEN.get(chain_id)
            assert usdc is not None, f"No USDC address known for chain {chain_id}. Set parameters.underlying manually."
            per_chain_config.parameters.underlying = usdc

        # Isolate forge cache per chain to avoid lock contention
        if forge_tmp_root is not None and per_chain_config.from_the_scratch:
            per_chain_config.forge_cache_dir = forge_tmp_root / chain_name

        deployment = deploy_automated_lagoon_vault(
            web3=web3,
            deployer=wallet,
            config=per_chain_config,
            _defer_safe_owners=lighter_activation is not None,
        )
        if lighter_activation is not None:
            progress("chain_setup_complete", chain=chain_name, deployment=deployment.as_json_friendly_dict())

        if deployment.is_satellite:
            logger.info("Satellite Safe deployed on %s: safe=%s (no vault)", chain_name, deployment.safe_address)
        else:
            logger.info("Lagoon vault deployed on %s: vault=%s, safe=%s", chain_name, deployment.vault.address, deployment.safe_address)
        return chain_name, deployment

    # Deploy all chains in parallel
    deployments: dict[str, LagoonAutomatedDeployment] = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_deploy_single_chain, chain_name, web3): chain_name for chain_name, web3 in chain_web3.items()}
        for future in as_completed(futures):
            chain_name = futures[future]
            chain_name, deployment = future.result()
            deployments[chain_name] = deployment

    # Verify all Safe addresses are identical (deterministic deployment)
    safe_addresses = {name: d.safe_address for name, d in deployments.items()}
    unique_safe_addresses = set(safe_addresses.values())
    assert len(unique_safe_addresses) == 1, f"Safe addresses differ across chains — deterministic deployment failed: {safe_addresses}"

    funding = None
    if lighter_activation is not None:
        progress("all_contracts_complete")
        deployments, funding = fund_and_activate_lighter(chain_web3, deployments, wallets, lighter_activation, progress)
        for chain_name, deployment in deployments.items():
            config = chain_configs[chain_name]
            safe = deployment.safe
            progress("owner_finalisation_started", chain=chain_name, nonce=wallets[chain_name].current_nonce, safe_nonce=safe.retrieve_nonce())
            add_new_safe_owners(chain_web3[chain_name], safe, deployer, owners=config.safe_owners, threshold=config.safe_threshold, hot_wallet=wallets[chain_name])
            expected = {a.lower() for a in config.safe_owners} | {deployer.address.lower()}
            assert {a.lower() for a in safe.retrieve_owners()} == expected, f"Unexpected Safe owners on {chain_name}"
            assert safe.retrieve_threshold() == config.safe_threshold, f"Unexpected Safe threshold on {chain_name}"
            progress("owner_finalisation_complete", chain=chain_name, owners=sorted(expected), threshold=config.safe_threshold)
        progress("complete")

    return LagoonMultichainDeployment(
        safe_address=next(iter(unique_safe_addresses)),
        deployments=deployments,
        safe_salt_nonce=safe_salt_nonce,
        lighter_funding=funding,
        activation_report_path=lighter_activation.report_path if lighter_activation else None,
    )
