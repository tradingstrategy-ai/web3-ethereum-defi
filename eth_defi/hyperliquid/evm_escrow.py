"""EVM escrow lifecycle for HyperEVM-to-HyperCore bridging.

When USDC is bridged from HyperEVM to HyperCore via ``CoreDepositWallet.deposit()``,
the funds do not appear in the user's HyperCore spot account immediately.
Instead they pass through an intermediate **EVM escrow** stage:

1. **EVM transaction lands** -- ``CoreDepositWallet.deposit(amount, SPOT_DEX)``
   burns USDC on HyperEVM and queues a bridge action.

2. **EVM escrow** -- the deposited amount appears in the
   ``evmEscrows`` field of the user's ``spotClearinghouseState``.
   The funds are locked here while HyperCore's L1 processes the bridge.

3. **HyperCore processing** -- within a few seconds (typically 2-4 s on
   mainnet, up to ~10 s on testnet under load) HyperCore picks up the
   queued action. The escrow entry disappears and the amount is credited
   to the user's HyperCore spot balance.

Contract activation prerequisite
---------------------------------

**Smart contract addresses** (such as Safe multisigs) must be **activated**
on HyperCore before ``CoreDepositWallet.deposit()`` bridge actions will
clear the EVM escrow. Without activation, deposited USDC gets **permanently
stuck** in the ``evmEscrows`` field and never reaches the spot account.

Activation is performed via ``CoreDepositWallet.depositFor(safe, amount, dex)``
which bridges USDC to the Safe's HyperCore spot and creates the account.
New HyperCore accounts incur a **1 USDC account creation fee**, so the
minimum activation amount must be **>1 USDC** (deposits ≤1 USDC to new
accounts fail silently). The default activation amount is 2 USDC.

.. note::

    ``CoreWriter.sendRawAction(spotSend)`` does **not** work for activation:
    HyperCore silently drops ``spotSend`` actions targeting non-existent
    addresses (the EVM transaction succeeds but no USDC is transferred).

Use :py:func:`is_account_activated` to check activation status and
:py:func:`activate_account` to perform the activation before depositing.

Why this matters for multi-step deposit flows
---------------------------------------------

The old 4-step single-multicall deposit batched *all* actions into one
EVM block:

1. ``approve`` USDC to CoreDepositWallet
2. ``CoreDepositWallet.deposit()`` -- bridge USDC to HyperCore spot
3. ``CoreWriter.sendRawAction(transferUsdClass)`` -- move from spot to perp
4. ``CoreWriter.sendRawAction(vaultTransfer)`` -- deposit into vault

Steps 3-4 depend on the USDC having cleared the EVM escrow and being
available in the spot account. Because all four steps land in the
**same EVM block**, HyperCore processes them in a single batch. In
practice this works *most* of the time, but under heavy load the
bridge step can take longer, causing steps 3-4 to silently fail on
HyperCore while the EVM transaction succeeds.

The fix is to split the deposit into two phases with an escrow wait:

- **Phase 1**: ``approve`` + ``CoreDepositWallet.deposit()``
- **Wait**: poll ``spotClearinghouseState`` until the ``evmEscrows``
  entry for USDC disappears (meaning funds arrived in spot).
- **Phase 2**: ``transferUsdClass`` + ``vaultTransfer``

Checking escrow status
----------------------

Use :py:func:`fetch_spot_clearinghouse_state` from :py:mod:`eth_defi.hyperliquid.api`::

    from eth_defi.hyperliquid.api import fetch_spot_clearinghouse_state
    from eth_defi.hyperliquid.session import create_hyperliquid_session

    session = create_hyperliquid_session()
    state = fetch_spot_clearinghouse_state(session, user="0xAbc...")

    if state.evm_escrows:
        for e in state.evm_escrows:
            print(f"{e.coin}: {e.total} in escrow")
    else:
        print("No EVM escrows -- funds have cleared")

Expected latencies
------------------

- **Mainnet**: 2-4 seconds typical, up to 10 seconds under load.
- **Testnet**: 2-10 seconds typical, can be slower during congestion.
- **Maximum observed**: ~30 seconds in extreme cases.

The :py:func:`wait_for_evm_escrow_clear` helper uses conservative defaults
(60 s timeout, 2 s poll interval) to handle worst-case scenarios.

Known issues
------------

- ``depositFor`` on HyperEVM **testnet** does not create HyperCore accounts
  for contract addresses (e.g. Safe multisigs). The EVM transaction succeeds
  but the account is never created and USDC is lost.
  See `hyperliquid-dex/node#138 <https://github.com/hyperliquid-dex/node/issues/138>`_.
"""

from __future__ import annotations

import logging
import time
from pprint import pformat
from typing import TYPE_CHECKING

from eth_abi import decode, encode
from eth_abi.exceptions import InsufficientDataBytes
from eth_typing import HexAddress
from web3 import Web3

from eth_defi.abi import get_deployed_contract
from eth_defi.event_reader.fast_json_rpc import get_last_headers
from eth_defi.hotwallet import HotWallet
from eth_defi.hyperliquid.api import fetch_spot_clearinghouse_state
from eth_defi.hyperliquid.core_writer import CORE_DEPOSIT_WALLET, SPOT_DEX, _get_hypercore_contracts, get_core_deposit_wallet_contract
from eth_defi.hyperliquid.session import HyperliquidSession
from eth_defi.provider.named import get_provider_name
from eth_defi.trace import assert_transaction_success_with_explanation
from eth_defi.utils import get_url_domain

if TYPE_CHECKING:
    from eth_defi.erc_4626.vault_protocol.lagoon.vault import LagoonSatelliteVault, LagoonVault

logger = logging.getLogger(__name__)

#: coreUserExists precompile address on HyperEVM.
#: Returns whether an address exists on HyperCore.
#: See PrecompileLib.sol in hyper-evm-lib.
CORE_USER_EXISTS_ADDRESS = "0x0000000000000000000000000000000000000810"

#: Gas limit sent with HyperCore read precompile ``eth_call`` requests.
#:
#: HyperCore read precompiles are cheap - a few thousand gas - so this is a
#: generous ceiling. It exists to bound the *failure* case, not the success
#: case: when a node cannot serve a HyperCore read, the precompile fails and
#: the EVM consumes all remaining gas, which the RPC then reports as an
#: out-of-gas error quoting whatever limit was in play. An ``eth_call`` with
#: no ``gas`` field is executed against the node's own RPC gas cap, so a
#: transient precompile failure surfaces as::
#:
#:     {'code': -32003, 'message': 'out of gas: gas exhausted during
#:      precompiled contract execution: 300000000'}
#:
#: That message reads like a caller mistake and hides the real cause, which is
#: an unhealthy HyperCore view on one upstream node (the same class of
#: node-dependent precompile behaviour documented in
#: ``docs/README-hyperevm-goldsky-failure.md``). Sending an explicit small
#: limit keeps the error honest and stops a node burning a 300M gas cap on a
#: read that should cost a few thousand.
CORE_PRECOMPILE_READ_GAS = 100_000

#: Default USDC amount (raw, 6 decimals) for account activation.
#: New HyperCore accounts incur a ~1 USDC fee, so the minimum
#: activation deposit must comfortably exceed that.
DEFAULT_ACTIVATION_AMOUNT = 2_000_000


class HypercorePrecompileReadError(RuntimeError):
    """Raised when a HyperCore precompile returns malformed data."""


def _get_loggable_rpc_provider_name(web3: Web3) -> str:
    """Return the current RPC provider domain without exposing secrets."""
    provider = web3.provider
    endpoint_uri = None

    if hasattr(provider, "call_endpoint_uri"):
        endpoint_uri = provider.call_endpoint_uri
    elif hasattr(provider, "endpoint_uri"):
        endpoint_uri = provider.endpoint_uri

    if endpoint_uri:
        domain = get_url_domain(endpoint_uri)
        if domain:
            return domain

    return get_provider_name(provider)


def _format_rpc_headers_for_error() -> str:
    """Format the last recorded RPC response headers for exception messages."""
    headers = get_last_headers()
    if not headers:
        return "No RPC response headers captured."
    return pformat(headers)


def is_account_activated(
    web3: Web3,
    user: str,
) -> bool:
    """Check if an address is activated on HyperCore.

    Uses the ``coreUserExists`` precompile at :py:data:`CORE_USER_EXISTS_ADDRESS`
    to definitively check whether the address exists on HyperCore.

    Smart contracts (like Safe multisigs) must be activated before
    ``CoreDepositWallet.deposit()`` bridge actions will clear the
    EVM escrow. See :py:func:`activate_account`.

    .. note::

        P12: Precompile reads return stale data within the same block as a
        CoreWriter action.  This should not affect activation checks in
        practice because activation (``depositFor``) and deposit
        (``CDW.deposit``) are in separate transactions, and the trade
        executor waits for activation receipt before proceeding.

    The read is issued with an explicit
    :py:data:`CORE_PRECOMPILE_READ_GAS` limit rather than the node's default
    ``eth_call`` gas cap, so that a node unable to serve the HyperCore read
    fails fast and legibly instead of reporting a 300M-gas out-of-gas error.

    Example::

        from eth_defi.hyperliquid.evm_escrow import is_account_activated
        from eth_defi.provider.multi_provider import create_multi_provider_web3

        web3 = create_multi_provider_web3("https://rpc.hyperliquid.xyz/evm")
        if is_account_activated(web3, user="0xAbc..."):
            print("Account is activated")
        else:
            print("Account needs activation")

    :param web3:
        Web3 connection to HyperEVM.

    :param user:
        On-chain address to check.

    :return:
        ``True`` if the address exists on HyperCore.
    """
    data = encode(["address"], [Web3.to_checksum_address(user)])
    result = web3.eth.call(
        {
            "to": Web3.to_checksum_address(CORE_USER_EXISTS_ADDRESS),
            "data": "0x" + data.hex(),
            # Bound the failure case - see CORE_PRECOMPILE_READ_GAS
            "gas": CORE_PRECOMPILE_READ_GAS,
        }
    )
    provider_name = _get_loggable_rpc_provider_name(web3)
    rpc_headers = _format_rpc_headers_for_error()

    if result == "0x" or len(result) == 0:
        logger.error(
            "Account %s coreUserExists returned empty reply from RPC provider %s. Last headers: %s",
            user,
            provider_name,
            rpc_headers,
        )
        raise HypercorePrecompileReadError(f"HyperCore coreUserExists precompile returned an empty reply for {user}. RPC provider: {provider_name}. This usually indicates a faulty HyperEVM RPC response, not a valid activation status. Last RPC headers: {rpc_headers}")

    try:
        exists = decode(["bool"], result)[0]
    except InsufficientDataBytes as e:
        logger.error(
            "Account %s coreUserExists returned malformed reply of %d bytes from RPC provider %s. Last headers: %s",
            user,
            len(result),
            provider_name,
            rpc_headers,
        )
        raise HypercorePrecompileReadError(f"HyperCore coreUserExists precompile returned malformed data for {user}. Reply length: {len(result)} bytes. RPC provider: {provider_name}. Last RPC headers: {rpc_headers}") from e

    logger.info("Account %s coreUserExists on HyperCore: %s", user, exists)
    return exists


def _assert_activation_guard_config(
    lagoon_vault: LagoonVault | LagoonSatelliteVault,
    core_deposit_wallet_address: HexAddress | str,
) -> None:
    """Preflight-check Lagoon guard permissions required for Hypercore activation."""
    module = lagoon_vault.trading_strategy_module
    safe_address = Web3.to_checksum_address(lagoon_vault.safe_address)
    core_deposit_wallet_address = Web3.to_checksum_address(core_deposit_wallet_address)

    if not module.functions.isAllowedApprovalDestination(core_deposit_wallet_address).call():
        raise RuntimeError(f"TradingStrategyModuleV0 {module.address} does not allow approving CoreDepositWallet {core_deposit_wallet_address}. Hypercore activation requires whitelistCoreWriter() to be configured on the guard. On HyperEVM deployments this should be enabled whenever Hypercore trading is intended, including anyHypercoreVault mode.")

    if not module.functions.isAllowedReceiver(safe_address).call():
        raise RuntimeError(f"TradingStrategyModuleV0 {module.address} does not allow Safe {safe_address} as a receiver. Hypercore activation via depositFor() requires the Safe to be whitelisted as an allowed receiver.")


def activate_account(
    web3: Web3,
    lagoon_vault: LagoonVault | LagoonSatelliteVault,
    deployer: HotWallet,
    session: HyperliquidSession | None = None,
    activation_amount: int = DEFAULT_ACTIVATION_AMOUNT,
    timeout: float = 60.0,
    poll_interval: float = 2.0,
) -> None:
    """Activate a Safe's HyperCore account via ``depositFor``.

    Smart contracts (like Safe multisigs) must be activated on HyperCore
    before ``CoreDepositWallet.deposit()`` bridge actions will work.
    Without activation, deposited USDC gets permanently stuck in the
    ``evmEscrows`` field.

    The activation flow uses ``transact_via_trading_strategy_module``
    to call ``CoreDepositWallet.depositFor(safe, amount, SPOT_DEX)``
    through the Safe's trading strategy module. This bridges USDC from
    the Safe's EVM balance to the Safe's HyperCore spot account,
    creating the account in the process.

    .. note::

        New HyperCore accounts incur a **1 USDC account creation fee**.
        Deposits ≤1 USDC to new accounts fail silently. The default
        ``activation_amount`` of 2 USDC comfortably exceeds the fee.

    .. warning::

        The Safe must hold sufficient EVM USDC for the activation amount.
        The guard must whitelist the CoreDepositWallet approval destination
        and ``depositFor`` target via ``whitelistCoreWriter()``.

    Example::

        from eth_defi.hyperliquid.evm_escrow import activate_account

        activate_account(
            web3=web3,
            lagoon_vault=lagoon_vault,
            deployer=deployer_wallet,
        )

    :param web3:
        Web3 connection to HyperEVM.

    :param lagoon_vault:
        Lagoon vault or satellite Safe with ``trading_strategy_module_address``
        configured. Satellite Safes use the destination chain's native USDC.

    :param deployer:
        Hot wallet for the asset manager / deployer EOA.

    :param session:
        Optional Hyperliquid API session. If provided, the function checks
        that the Safe has no existing EVM escrow entries before attempting
        activation. Stuck escrow entries from prior failed deposits will
        prevent activation from succeeding.

    :param activation_amount:
        USDC amount in raw units (6 decimals) to deposit for activation.
        Defaults to 2 USDC (:py:data:`DEFAULT_ACTIVATION_AMOUNT`).
        Must comfortably exceed the ~1 USDC account creation fee.

    :param timeout:
        Maximum seconds to wait for activation verification.
        Defaults to 60 seconds.

    :param poll_interval:
        Seconds between precompile polls. Defaults to 2 seconds.

    :raises TimeoutError:
        If the activation does not complete within the timeout period.
    """
    safe_address = lagoon_vault.safe_address

    # Activation is paid from the Safe's USDC. An existing account can
    # proceed to its vault deposit without paying for activation again.
    if is_account_activated(web3, safe_address):
        logger.info("Account %s is already activated on HyperCore", safe_address)
        return

    # Check for stuck EVM escrow entries from prior failed deposits.
    # If the Safe already has USDC stuck in escrow, the depositFor
    # will succeed on EVM but HyperCore will never process it.
    if session is not None:
        state = fetch_spot_clearinghouse_state(session, user=safe_address)
        assert not state.evm_escrows, f"Account {safe_address} has existing EVM escrow entries that must clear before activation can succeed: {', '.join(f'{e.coin}={e.total}' for e in state.evm_escrows)}. This typically means a prior deposit() was called before the account was activated, and the USDC is permanently stuck."

    logger.info(
        "Activating account %s on HyperCore via depositFor (%d raw USDC)",
        safe_address,
        activation_amount,
    )

    # A satellite has a Safe and trading module only, so vault_contract.asset()
    # would raise before the first approval. Resolve the token the same way
    # as build_hypercore_approve_deposit_wallet_call(). A satellite spends
    # HyperEVM native USDC, while a full Lagoon vault spends the denomination
    # token from its own vault contract.
    usdc_contract, core_deposit_wallet, _ = _get_hypercore_contracts(lagoon_vault)
    cdw_address = core_deposit_wallet.address

    # Check permissions on the module that will spend the Safe's USDC.
    _assert_activation_guard_config(lagoon_vault, cdw_address)

    # Approve from the Safe through its trading module. Confirm the
    # allowance transaction before asking CoreDepositWallet to use it.
    approve_fn = lagoon_vault.transact_via_trading_strategy_module(
        usdc_contract.functions.approve(
            Web3.to_checksum_address(cdw_address),
            activation_amount,
        ),
    )
    tx_hash = deployer.transact_and_broadcast_with_contract(approve_fn, gas_limit=200_000)
    assert_transaction_success_with_explanation(web3, tx_hash)
    logger.info("Activation: USDC approve tx %s", tx_hash.hex())

    # Refresh the signing nonce after the approval. depositFor creates and
    # credits the Safe's HyperCore spot account so it can start trading.
    deployer.sync_nonce(web3)
    deposit_for_fn = lagoon_vault.transact_via_trading_strategy_module(
        core_deposit_wallet.functions.depositFor(
            Web3.to_checksum_address(safe_address),
            activation_amount,
            SPOT_DEX,
        ),
    )
    tx_hash = deployer.transact_and_broadcast_with_contract(deposit_for_fn, gas_limit=200_000)
    assert_transaction_success_with_explanation(web3, tx_hash)
    logger.info("Activation: depositFor tx %s", tx_hash.hex())

    # A successful HyperEVM receipt only confirms that depositFor ran.
    # Wait for HyperCore to report the Safe active before the caller can
    # build the first vault deposit.
    deadline = time.time() + timeout
    while True:
        time.sleep(poll_interval)
        if is_account_activated(web3, safe_address):
            logger.info("Account %s successfully activated on HyperCore", safe_address)
            return
        if time.time() >= deadline:
            raise TimeoutError(f"Account {safe_address} was not activated within {timeout}s after depositFor transaction {tx_hash.hex()}")


def activate_account_sponsored(
    web3: Web3,
    target_address: HexAddress | str,
    deployer: HotWallet,
    usdc_address: HexAddress | str,
    session: HyperliquidSession | None = None,
    activation_amount: int = DEFAULT_ACTIVATION_AMOUNT,
    timeout: float = 60.0,
    poll_interval: float = 2.0,
) -> None:
    """Activate a HyperCore account via deployer-sponsored ``depositFor``.

    Unlike :py:func:`activate_account` which routes through the Safe's
    trading strategy module, this function has the **deployer EOA** call
    ``CoreDepositWallet.depositFor(target, amount, SPOT_DEX)`` directly.
    The USDC comes from the deployer's own EVM balance, not the Safe's.

    This is a workaround for the testnet issue where ``depositFor`` called
    through a Smart contract (Safe multisig) does not create HyperCore
    accounts. See `hyperliquid-dex/node#138
    <https://github.com/hyperliquid-dex/node/issues/138>`_.

    .. note::

        New HyperCore accounts incur a **1 USDC account creation fee**.
        Deposits ≤1 USDC to new accounts fail silently. The default
        ``activation_amount`` of 2 USDC comfortably exceeds the fee.

    Example::

        from eth_defi.hyperliquid.evm_escrow import activate_account_sponsored

        activate_account_sponsored(
            web3=web3,
            target_address="0xAbc...",
            deployer=deployer_wallet,
            usdc_address="0xDef...",
        )

    :param web3:
        Web3 connection to HyperEVM.

    :param target_address:
        The address to activate on HyperCore (e.g. a Safe multisig).

    :param deployer:
        Hot wallet for the deployer EOA that will pay for the activation.
        Must hold sufficient EVM USDC.

    :param usdc_address:
        USDC token contract address on HyperEVM.

    :param session:
        Optional Hyperliquid API session. If provided, checks that the
        target has no existing EVM escrow entries before attempting
        activation.

    :param activation_amount:
        USDC amount in raw units (6 decimals) to deposit for activation.
        Defaults to 2 USDC (:py:data:`DEFAULT_ACTIVATION_AMOUNT`).

    :param timeout:
        Maximum seconds to wait for activation verification.
        Defaults to 60 seconds.

    :param poll_interval:
        Seconds between precompile polls. Defaults to 2 seconds.

    :raises TimeoutError:
        If the activation does not complete within the timeout period.
    """
    target_address = Web3.to_checksum_address(target_address)

    # Already activated?
    if is_account_activated(web3, target_address):
        logger.info("Account %s is already activated on HyperCore", target_address)
        return

    # Check for stuck EVM escrow entries from prior failed deposits.
    if session is not None:
        state = fetch_spot_clearinghouse_state(session, user=target_address)
        if state.evm_escrows:
            logger.warning(
                "Account %s has existing EVM escrow entries: %s",
                target_address,
                ", ".join(f"{e.coin}={e.total}" for e in state.evm_escrows),
            )

    logger.info(
        "Sponsored activation: depositing %d raw USDC from deployer %s to target %s",
        activation_amount,
        deployer.address,
        target_address,
    )

    chain_id = web3.eth.chain_id

    # Get contract instances
    usdc_contract = get_deployed_contract(web3, "centre/ERC20.json", Web3.to_checksum_address(usdc_address))
    cdw_address = CORE_DEPOSIT_WALLET[chain_id]
    core_deposit_wallet = get_core_deposit_wallet_contract(web3, cdw_address)

    # Step 1: Deployer approves its own USDC to CoreDepositWallet
    approve_fn = usdc_contract.functions.approve(
        Web3.to_checksum_address(cdw_address),
        activation_amount,
    )
    tx_hash = deployer.transact_and_broadcast_with_contract(approve_fn, gas_limit=200_000)
    assert_transaction_success_with_explanation(web3, tx_hash)
    logger.info("Sponsored activation: approve tx %s", tx_hash.hex())

    # Step 2: Deployer calls depositFor(target, amount, SPOT_DEX) directly
    deployer.sync_nonce(web3)
    deposit_for_fn = core_deposit_wallet.functions.depositFor(
        target_address,
        activation_amount,
        SPOT_DEX,
    )
    tx_hash = deployer.transact_and_broadcast_with_contract(deposit_for_fn, gas_limit=200_000)
    assert_transaction_success_with_explanation(web3, tx_hash)
    logger.info("Sponsored activation: depositFor tx %s", tx_hash.hex())

    # Poll coreUserExists precompile to verify activation
    deadline = time.time() + timeout
    while True:
        time.sleep(poll_interval)
        if is_account_activated(web3, target_address):
            logger.info("Account %s successfully activated on HyperCore via sponsored depositFor", target_address)
            return
        if time.time() >= deadline:
            raise TimeoutError(f"Account {target_address} was not activated within {timeout}s after sponsored depositFor transaction {tx_hash.hex()}")


def _get_usdc_spot_balance(state: "SpotClearinghouseState") -> Decimal:
    """Extract USDC spot balance from a clearinghouse state.

    :param state:
        Spot clearinghouse state from the Hyperliquid API.
    :return:
        USDC balance, or ``Decimal(0)`` if no USDC balance found.
    """
    from decimal import Decimal as D

    for b in state.balances:
        if b.coin == "USDC":
            return b.total
    return D(0)


def wait_for_evm_escrow_clear(
    session: HyperliquidSession,
    user: str,
    timeout: float = 60.0,
    poll_interval: float = 2.0,
    expected_usdc: Decimal | None = None,
    baseline_usdc: Decimal | None = None,
) -> None:
    """Wait until the user's EVM escrow is empty (all bridged funds have cleared).

    Waits one ``poll_interval`` before the first check to give HyperCore
    time to register the escrow entry (the API can lag behind the EVM tx).
    Then polls ``spotClearinghouseState`` until ``evmEscrows`` is empty,
    indicating that all ``CoreDepositWallet.deposit()`` actions have been
    processed and funds are available in the user's spot account.

    P15: When ``expected_usdc`` is provided, also verifies that the user's
    HyperCore spot USDC balance increased by at least the expected amount.
    This provides a dual check: escrow empty **and** USDC arrived in spot.
    Without this, a race condition where the escrow entry disappears but
    USDC is lost (e.g. burned by a failed bridge action) would go undetected.

    Example::

        from eth_defi.hyperliquid.evm_escrow import wait_for_evm_escrow_clear
        from eth_defi.hyperliquid.session import create_hyperliquid_session

        session = create_hyperliquid_session()
        wait_for_evm_escrow_clear(session, user="0xAbc...", expected_usdc=Decimal("100"))
        # Now safe to proceed with CoreWriter actions that need spot balance

    :param session:
        Session from :py:func:`~eth_defi.hyperliquid.session.create_hyperliquid_session`.

    :param user:
        On-chain address whose escrow to monitor
        (the Safe address for Lagoon vaults).

    :param timeout:
        Maximum seconds to wait before raising :py:class:`TimeoutError`.
        Defaults to 60 seconds which is conservative for typical 2-10 s latency.

    :param poll_interval:
        Seconds between API polls. Defaults to 2 seconds.

    :param expected_usdc:
        Optional expected USDC increase in the spot balance (human units,
        e.g. ``Decimal("50")`` for 50 USDC). When provided, the function
        captures the pre-existing USDC spot balance and verifies that the
        balance increased by at least this amount after escrows clear.

    :param baseline_usdc:
        Optional explicit pre-phase baseline for the user's HyperCore spot
        USDC balance. Use this when the caller already captured the spot
        balance before the EVM deposit transaction was broadcast. This avoids
        a late-snapshot race where capturing the baseline after phase 1 has
        already settled would make the observed increase look like zero.

    :raises TimeoutError:
        If the escrow does not clear within the timeout period.
    """
    from decimal import Decimal as D

    deadline = time.time() + timeout
    attempt = 0

    # WARNING: The caller may already know the correct pre-phase-1 spot
    # baseline. Prefer that explicit baseline over a fresh read here.
    # Capturing the baseline after the phase 1 tx has already landed can
    # produce a false zero-delta reading when the deposit settled faster
    # than the receipt/verification pipeline.
    if expected_usdc is not None and baseline_usdc is not None:
        logger.info(
            "P15: Using caller-provided baseline USDC spot balance for %s: %s (expecting +%s)",
            user,
            baseline_usdc,
            expected_usdc,
        )
    elif expected_usdc is not None:
        try:
            baseline_state = fetch_spot_clearinghouse_state(session, user=user)
            baseline_usdc = _get_usdc_spot_balance(baseline_state)
            logger.info(
                "P15: Baseline USDC spot balance for %s: %s (expecting +%s)",
                user,
                baseline_usdc,
                expected_usdc,
            )
        except Exception as e:
            logger.warning(
                "P15: Could not capture baseline USDC spot balance: %s",
                e,
            )

    # Initial delay: the HyperCore API needs time to register the
    # escrow entry after the EVM transaction lands. Without this,
    # the first poll may see the pre-existing state (no escrow) and
    # return immediately, causing phase 2 to fire before the USDC
    # has actually arrived in spot.
    time.sleep(poll_interval)

    while True:
        attempt += 1
        state = fetch_spot_clearinghouse_state(session, user=user)

        if not state.evm_escrows:
            # Loud guard: escrow clearance alone is NOT enough to prove the
            # deposit reached HyperCore spot. We have seen cases where the
            # escrow entry disappears first and the expected USDC increase is
            # still missing, which would otherwise let phase 2 continue on a
            # false success signal.
            if expected_usdc is not None and baseline_usdc is not None:
                current_usdc = _get_usdc_spot_balance(state)
                increase = current_usdc - baseline_usdc
                # Use 1% tolerance for rounding/fee differences
                tolerance = expected_usdc * D("0.01")
                if increase < expected_usdc - tolerance:
                    remaining = deadline - time.time()
                    if remaining <= 0:
                        raise TimeoutError(f"EVM escrow for {user} cleared, but HyperCore spot USDC did not increase enough within {timeout}s. Expected +{expected_usdc}, observed +{increase}, baseline {baseline_usdc}, current {current_usdc}.")

                    logger.warning(
                        "P15: Escrow cleared but USDC spot balance increase (%s) is less than expected (%s) for %s. Baseline: %s, current: %s. Waiting for the actual spot balance update instead of returning success yet.",
                        increase,
                        expected_usdc,
                        user,
                        baseline_usdc,
                        current_usdc,
                    )
                    time.sleep(min(poll_interval, remaining))
                    continue
                else:
                    logger.info(
                        "P15: Escrow cleared AND spot USDC verified: +%s USDC (expected +%s) for %s",
                        increase,
                        expected_usdc,
                        user,
                    )

            logger.info(
                "EVM escrow cleared for %s after %d poll(s)",
                user,
                attempt,
            )
            return

        escrow_summary = ", ".join(f"{e.coin}={e.total}" for e in state.evm_escrows)
        remaining = deadline - time.time()

        if remaining <= 0:
            raise TimeoutError(f"EVM escrow for {user} did not clear within {timeout}s. Remaining escrows: {escrow_summary}")

        logger.info(
            "EVM escrow pending for %s: %s (%.0fs remaining, poll #%d)",
            user,
            escrow_summary,
            remaining,
            attempt,
        )
        time.sleep(min(poll_interval, remaining))
