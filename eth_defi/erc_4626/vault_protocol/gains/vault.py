"""Gains/Ostium vault adapter.

For usage example ande details, see :py:class:`GainsVault`.

Notes:

- About epochs, fee and withdraw delays in gToken vaults https://medium.com/gains-network/introducing-gtoken-vaults-ea98f10a49d5

- gTrade contracts v6.1 https://github.com/GainsNetwork/gTrade-v6.1

- gUSDC vault implementation contract https://arbiscan.io/address/0xeb754588eff264793bb80be65866d11bc8d6cbdd#code

- gUSDC vault proxy contract https://arbiscan.io/address/0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0

- OstiumVault.sol https://github.com/0xOstium/smart-contracts-public/blob/da3b944623bef814285b7f418d43e6a95f4ad4b1/src/OstiumVault.sol#L243

- Ostium vault on Arbitrum https://arbiscan.io/address/0x20d419a8e12c45f88fda7c5760bb6923cee27f98

- Ostium implementation on Arbitrum https://arbiscan.io/address/0x738873f37b4b4bebe3545a277a27cdac77db99cd#code
"""

import datetime
import enum
import logging
from collections.abc import Iterable
from decimal import Decimal
from functools import cached_property

import eth_abi
from eth_typing import BlockIdentifier, HexAddress
from requests.exceptions import RequestException
from web3 import Web3
from web3.contract.contract import Contract
from web3.exceptions import BadFunctionCallOutput, ContractLogicError, Web3Exception

from eth_defi.abi import ZERO_ADDRESS_STR, fetch_eip1967_implementation, get_deployed_contract
from eth_defi.compat import native_datetime_utc_now
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626HistoricalReader, ERC4626Vault
from eth_defi.erc_4626.vault_protocol.gains.metadata import (
    GTRADE_VAULT_APP_URL as GTRADE_VAULT_APP_URL,  # noqa: PLC0414 - retain the existing public constant
)
from eth_defi.erc_4626.vault_protocol.gains.metadata import (
    REVIEWED_GAINS_VAULTS,
    format_gains_vault_note,
    lookup_gains_vault_metadata,
)
from eth_defi.erc_4626.vault_protocol.gains.tags import get_strategy_tags
from eth_defi.event_reader.conversion import convert_bytes32_to_address, convert_int256_bytes_to_int, convert_string_to_bytes32
from eth_defi.event_reader.multicall_batcher import EncodedCall, EncodedCallResult
from eth_defi.middleware import ProbablyNodeHasNoBlock
from eth_defi.utils import from_unix_timestamp
from eth_defi.vault.base import (
    DEPOSIT_CLOSED_CAP_REACHED,
    DEPOSIT_CLOSED_FUNCTION_DISABLED,
    REDEMPTION_CLOSED_EPOCH_WINDOW,
    RedemptionRequestObservation,
    VaultHistoricalRead,
    VaultHistoricalReader,
    VaultSpec,
    WithdrawalDelayType,
    WithdrawalPeriod,
)
from eth_defi.vault.strategy_tag import StrategyTag

logger = logging.getLogger(__name__)

#: gTrade USDC on Base, whose GToken and Open PnL feed were verified at the fork.
BASE_GTRADE_USDC = VaultSpec(8453, "0xad20523a7dc37babc1cc74897e4977232b3d02e5")

#: Contract and transport failures that leave optional reporting data unknown.
EPOCH_REPORT_READ_ERRORS = (Web3Exception, RequestException, ProbablyNodeHasNoBlock, ValueError)


def fetch_gains_epoch_parameters(feed: Contract, block_identifier: BlockIdentifier = "latest") -> tuple[int, int, int]:
    """Read the configured full epoch schedule shared with the redemption manager.

    :param feed: The vault's Open PnL feed.
    :param block_identifier: Source block number or tag.
    :return: Delay before sampling, sampling interval (both seconds), and sample count.
    """
    functions = feed.functions
    return (
        functions.requestsStart().call(block_identifier=block_identifier),
        functions.requestsEvery().call(block_identifier=block_identifier),
        functions.requestsCount().call(block_identifier=block_identifier),
    )


#: Compatibility projections of the reviewed inventory. Runtime lookups use
#: both chain and address through ``lookup_gains_vault_metadata()``.
GTRADE_VAULT_ADDRESSES: set[str] = {address for _, address in REVIEWED_GAINS_VAULTS}
GTRADE_VAULT_LINK_MATRIX: dict[str, str] = {address: metadata.app_url or f"https://routescan.io/address/{address}" for (_, address), metadata in REVIEWED_GAINS_VAULTS.items()}

#: Official gTrade proxies and the GToken implementations reviewed for the
#: minimum-deposit rule. Check the implementation at the requested block.
GTRADE_MINIMUM_DEPOSIT_IMPLEMENTATIONS: dict[tuple[int, str], str] = {
    (137, "0x91993f2101cc758d0deb7279d41e880f7defe827"): "0xc9f972fc319fd7321a4a89462181a2f3162a5a00",
    (137, "0x1544e1ff1a6f6bdbfb901622c12bb352a43464fb"): "0xc9f972fc319fd7321a4a89462181a2f3162a5a00",
    (137, "0x29019fe2e72e8d4d2118e8d0318bef389ffe2c81"): "0xc9f972fc319fd7321a4a89462181a2f3162a5a00",
    (42161, "0xd85e038593d7a098614721eae955ec2022b9b91b"): "0xeb754588eff264793bb80be65866d11bc8d6cbdd",
    (42161, "0x5977a9682d7af81d347cfc338c61692163a2784c"): "0xeb754588eff264793bb80be65866d11bc8d6cbdd",
    (42161, "0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0"): "0xeb754588eff264793bb80be65866d11bc8d6cbdd",
    (42161, "0x4beef1113f968326905224d2ca272f3032a9a9f4"): "0xeb754588eff264793bb80be65866d11bc8d6cbdd",
    (8453, "0xad20523a7dc37babc1cc74897e4977232b3d02e5"): "0x9be87673fd2129f47b8a8e914d50b27ebbf95ed6",
    (8453, "0xb7cb7cb7c3cd96e251c9bf8800b9631134bbadc6"): "0x496bfda33238adf534034ed859d8c12afee8906c",
    (4326, "0x46344456f130e9dcdea7f98cdb0e02fb9f4ab72d"): "0x6fa09bdb4cb3a57e892128c0a1b26cbaa5f48ec7",
}


#: Arbitrum Ostium OLP proxy with reviewed deposit routes.
_OSTIUM_VAULT_ADDRESS = HexAddress("0x20d419a8e12c45f88fda7c5760bb6923cee27f98")

#: Verified versions of the Ostium vault's direct and queued deposit routes.
_OSTIUM_MINIMUM_DEPOSIT_IMPLEMENTATIONS = frozenset(
    {
        HexAddress("0x738873f37b4b4bebe3545a277a27cdac77db99cd"),
        HexAddress("0x7912cf084eb45e7d2a2c10dda3e98136d12043fb"),
        HexAddress("0xd2619e2012a120504e043f61c8acb3ede2472bf7"),
        HexAddress("0xacff332d0d8c34162be6bbabf7d676fea7cd0f3e"),
    }
)


class OstiumVersion(enum.Enum):
    """Ostium vault implementation version.

    - V1: legacy epoch-based deposit/withdrawal (synchronous ``deposit()``, ``makeWithdrawRequest()``/``redeem()``)
    - V1.5: async settlement-based flow (``requestDeposit()``/``claimDeposit()``, ``requestWithdraw()``/``claimWithdraw()``)
    """

    #: Legacy epoch-based deposit and withdrawal
    v1 = "v1"

    #: Settlement-based async deposit and withdrawal (upgraded 2026-04-28)
    v1_5 = "v1_5"


class GainsHistoricalReader(ERC4626HistoricalReader):
    """Read Gains/Ostium vault core data + epoch-based deposit/redemption state.

    - Deposits are always open for Gains/Ostium vaults
    - Redemptions are open only when ``nextEpochValuesRequestCount() == 0``
      on the open PnL contract (first 2 days of 3-day epoch)
    - Trading state is not tracked (always ``None``)
    """

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()
        yield from self.construct_gains_epoch_calls()

    def construct_gains_epoch_calls(self) -> Iterable[EncodedCall]:
        """Add epoch state calls for deposit/redemption window detection.

        - Uses ``accPnlPerTokenUsed()`` and ``currentMaxSupply()`` for deposit state
        - Uses ``nextEpochValuesRequestCount()`` for redemption state
        - Works for both Gains (via ``openTradesPnlFeed()``) and Ostium (via registry)
        """
        from eth_defi.vault.risk import BROKEN_VAULT_CONTRACTS

        # Add accPnlPerTokenUsed call for deposit state
        acc_pnl_call = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.accPnlPerTokenUsed(),
            extra_data={
                "function": "accPnlPerTokenUsed",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield acc_pnl_call

        # Add currentMaxSupply call for deposit cap check
        max_supply_call = EncodedCall.from_contract_call(
            self.vault.vault_contract.functions.currentMaxSupply(),
            extra_data={
                "function": "currentMaxSupply",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield max_supply_call

        try:
            open_pnl = self.vault.open_pnl_contract
        except (NotImplementedError, Exception):
            # Some Gains-like vaults may not have an open PnL contract
            return

        if open_pnl.address.lower() in BROKEN_VAULT_CONTRACTS:
            logger.warning("Skipping broken open PnL contract %s for vault %s", open_pnl.address, self.vault.address)
            return

        next_epoch_values_request_count = EncodedCall.from_contract_call(
            open_pnl.functions.nextEpochValuesRequestCount(),
            extra_data={
                "function": "nextEpochValuesRequestCount",
                "vault": self.vault.address,
            },
            first_block_number=self.first_block,
        )
        yield next_epoch_values_request_count

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)

        # Decode common variables
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)

        # Epoch-based deposit logic:
        # Deposits closed when accPnlPerTokenUsed > 0 AND totalSupply >= currentMaxSupply
        deposits_open = True  # Default to open
        acc_pnl_result = call_by_name.get("accPnlPerTokenUsed")
        max_supply_result = call_by_name.get("currentMaxSupply")
        total_supply_result = call_by_name.get("totalSupply")

        if acc_pnl_result and acc_pnl_result.success and max_supply_result and max_supply_result.success:
            acc_pnl = convert_int256_bytes_to_int(acc_pnl_result.result)
            current_max_supply = convert_int256_bytes_to_int(max_supply_result.result)

            if acc_pnl > 0:
                # During PnL periods, deposits capped at currentMaxSupply - totalSupply
                if total_supply_result and total_supply_result.success:
                    raw_total_supply = convert_int256_bytes_to_int(total_supply_result.result)
                    if raw_total_supply >= current_max_supply:
                        deposits_open = False

        # Redemptions open when nextEpochValuesRequestCount == 0
        redemption_open = None
        epoch_result = call_by_name.get("nextEpochValuesRequestCount")
        if epoch_result and epoch_result.success:
            count = convert_int256_bytes_to_int(epoch_result.result)
            redemption_open = count == 0

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=None,
            management_fee=None,
            errors=errors or None,
            max_deposit=max_deposit,
            deposits_open=deposits_open,
            redemption_open=redemption_open,
        )


class OstiumV15HistoricalReader(ERC4626HistoricalReader):
    """Read Ostium V1.5 vault data using only core ERC-4626 multicalls.

    V1.5 deprecates ``currentMaxSupply()`` and ``nextEpochValuesRequestCount()``,
    so the Gains-specific epoch calls are skipped. In V1.5, ``requestDeposit()``
    and ``requestWithdraw()`` are always available (caps enforced at settlement),
    so both deposits and redemptions are reported as open.
    """

    def construct_multicalls(self) -> Iterable[EncodedCall]:
        yield from self.construct_core_erc_4626_multicall()

    def process_result(
        self,
        block_number: int,
        timestamp: datetime.datetime,
        call_results: list[EncodedCallResult],
    ) -> VaultHistoricalRead:
        call_by_name = self.dictify_multicall_results(block_number, call_results)
        share_price, total_supply, total_assets, errors, max_deposit = self.process_core_erc_4626_result(call_by_name)

        return VaultHistoricalRead(
            vault=self.vault,
            block_number=block_number,
            timestamp=timestamp,
            share_price=share_price,
            total_assets=total_assets,
            total_supply=total_supply,
            performance_fee=None,
            management_fee=None,
            errors=errors or None,
            max_deposit=None,  # V1.5 maxDeposit() returns max uint (ERC-4626 spec violation)
            deposits_open=True,
            redemption_open=True,
        )


class GainsVault(ERC4626Vault):  # noqa: PLR0904 - shared vault adapter interface
    """Gains-like vault support.

    This covers gToken smart contract based vaults:

    - Gains (gTrade) GToken vaults
    - Ostium LPs
    - For example see `gUSDC vault implementation contract <https://arbiscan.io/address/0xeb754588eff264793bb80be65866d1>`__

    GToken is an `ERC-4626 <https://tradingstrategy.ai/glossary/erc-4626>`__ compatible vault with a custom functions and logic
    for redemptions. We provide a logic to handle this custom logic in :py:class:`eth_defi.gains.deposit_redeem.GainsDepositManager`.

    - `Gains has custom withdrawal and PnL mechanism to smooth out losses, based on epochs <https://medium.com/gains-network/introducing-gtoken-vaults-ea98f10a49d5>`__

    For more examples see :ref:`tutorials`.

    Deposit and redeem example:

    .. code-block:: python

        vault: GainsVault = create_vault_instance_autodetect(web3, "0xd3443ee1e91af28e5fb858fbd0d72a63ba8046e0")

        amount = Decimal(100)

        tx_hash = usdc.approve(
            vault.address,
            amount,
        ).transact({"from": test_user})
        assert_transaction_success_with_explanation(web3, tx_hash)

        bound_func = deposit_4626(
            vault,
            test_user,
            amount,
        )
        tx_hash = bound_func.transact({"from": test_user})
        assert_transaction_success_with_explanation(web3, tx_hash)

        share_token = vault.share_token
        shares = share_token.fetch_balance_of(test_user)
        assert shares == pytest.approx(Decimal("81.54203"))

        # Withdrawals can be only executed on the first two days of an epoch.
        # We start in a state that is outside of this window, so we need to move to the next epoch first.
        assert vault.open_pnl_contract.functions.nextEpochValuesRequestCount().call() == 2
        assert vault.can_create_redemption_request(test_user) is False

        # 0. Clear epoch
        force_next_gains_epoch(
            vault,
            test_user,
        )

        # 1. Create a redemption request
        assert vault.open_pnl_contract.functions.nextEpochValuesRequestCount().call() == 0
        assert vault.can_create_redemption_request(test_user) is True, f"We have {vault.open_pnl_contract.functions.nextEpochValuesRequestCount().call()}"
        redemption_request = vault.create_redemption_request(
            owner=test_user,
            shares=shares,
        )
        assert isinstance(redemption_request, GainsRedemptionRequest)
        assert redemption_request.owner == test_user
        assert redemption_request.to == test_user
        assert redemption_request.shares == shares

        # 2.a) Broadcast and parse redemption request tx
        assert vault.open_pnl_contract.functions.nextEpochValuesRequestCount().call() == 0
        tx_hashes = []
        funcs = redemption_request.funcs
        tx_hash = funcs[0].transact({"from": test_user, "gas": 1_000_000})
        assert_transaction_success_with_explanation(web3, tx_hash)
        tx_hashes.append(tx_hash)

        # 2.b) Parse result
        redemption_ticket = redemption_request.parse_redeem_transaction(tx_hashes)
        assert redemption_ticket.raw_shares == pytest.approx(81.54203 * 10**6)
        assert redemption_ticket.owner == test_user
        assert redemption_ticket.to == test_user
        assert redemption_ticket.current_epoch == 197
        assert redemption_ticket.unlock_epoch == 200

        # Cannot redeem yet, need to wait for the next epoch
        assert vault.can_redeem(redemption_ticket) is False

        # 3. Move forward few epochs where our request unlocks
        for i in range(0, 3):
            force_next_gains_epoch(
                vault,
                test_user,
            )

        assert vault.fetch_current_epoch() >= 200

        # Cannot redeem yet, need to wait for the next epoch
        assert vault.can_redeem(redemption_ticket) is True

        # 4. Settle our redemption
        func = vault.settle_redemption(redemption_ticket)
        tx_hash = func.transact({"from": test_user})
        assert_transaction_success_with_explanation(web3, tx_hash)

        shares = share_token.fetch_balance_of(test_user)
        assert shares == 0
    """

    @property
    def name(self) -> str:
        return f"gTrade ({super().name})"

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return strategy tags established for this exact deployment.

        The review distinguishes official gTrade pools, independently operated
        forks and deployments whose published strategy is missing.

        :return:
            Copy of the tag set, or ``None`` when this deployment is unclassified.
        """
        return get_strategy_tags(self.chain_id, self.address)

    def get_link(self, referral: str | None = None) -> str:
        """Return a verified deposit app for this chain and address.

        Reviewed forks use their own operator's app. Unconfirmed deployments
        and unrelated Gains-like protocols retain the base adapter destination.

        :param referral:
            Referral code passed to the base adapter when no app was verified.
        :return:
            Verified app URL, or the existing base adapter destination.
        """
        metadata = lookup_gains_vault_metadata(self.chain_id, self.address)
        if metadata is not None and metadata.app_url:
            return metadata.app_url
        return super().get_link(referral)

    def get_notes(self) -> str | None:
        """Return reviewed strategy, operator and announcement notes.

        Preserve shared manual notes and warnings before adding protocol-owned
        information. The scanner persists this result in ``_notes``.

        :return:
            Markdown note, or ``None`` when this deployment has no maintained note.
        """
        return super().get_notes() or format_gains_vault_note(self.chain_id, self.address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for supported gTrade proxies with a reviewed GToken implementation.

        The reviewed GToken ``deposit()`` rejects raw zero and uses
        ``maxDeposit()`` for remaining capacity. It rounds ``previewDeposit()``
        down, and ``scaleVariables()`` and the inherited ``_deposit()`` permit a
        zero-share result when deposits are open. There is no positive asset floor.

        Verified implementations are
        `Arbitrum GToken <https://sourcify.dev/server/v2/contract/42161/0xeb754588efF264793bb80Be65866D11Bc8d6CBdD?fields=sources>`__,
        `Polygon GToken <https://sourcify.dev/server/v2/contract/137/0xC9f972fc319FD7321A4A89462181a2F3162a5A00?fields=sources>`__,
        `Base gUSDC <https://sourcify.dev/server/v2/contract/8453/0x9Be87673fd2129f47B8A8e914d50b27ebbf95ED6?fields=sources>`__,
        `Base gBTCUSD <https://sourcify.dev/server/v2/contract/8453/0x496BFdA33238adF534034eD859D8C12aFEE8906C?fields=sources>`__ and
        `MegaETH gUSDm <https://megaeth.blockscout.com/api/v2/smart-contracts/0x6fa09bdb4cb3a57e892128c0a1b26cbaa5f48ec7>`__.
        The implementation slot is checked at the requested block so a
        proxy upgraded to unreviewed logic does not inherit the result.

        :param block_identifier: Block at which to check the proxy implementation.
        :return: ``Decimal(0)`` for a mapped proxy running its reviewed GToken
            implementation, or ``None`` for an unreviewed proxy or implementation.
        """
        implementation = GTRADE_MINIMUM_DEPOSIT_IMPLEMENTATIONS.get((self.chain_id, self.address.lower()))
        if implementation is None:
            return None

        current_implementation = fetch_eip1967_implementation(self.web3, self.address, block_identifier)
        if current_implementation != implementation:
            return None

        return Decimal(0)

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="gains/GToken.json",
        )

    @cached_property
    def gains_open_trades_pnl_feed(self) -> Contract | None:
        """Get Gains PnL feed contract."""

        # OstiumVault has `registry()` call to get the registry address
        openTradesPnlFeed_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="openTradesPnlFeed()")[0:4],
            function="openTradesPnlFeed",
            data=b"",
            extra_data=None,
        )

        try:
            result = openTradesPnlFeed_call.call(
                web3=self.web3,
                block_identifier="latest",
            )
            addr = convert_bytes32_to_address(result)
            return get_deployed_contract(
                self.web3,
                "gains/OstiumOpenPnl.json",
                addr,
            )
        except (ValueError, BadFunctionCallOutput):
            pass

        return None

    @cached_property
    def open_pnl_contract(self) -> Contract:
        """Get OpenPNL contract.

        - Needed for epoch calls
        - See `OstiumOpenPnl.sol`
        """

        gains_open_trades_pnl_feed = self.gains_open_trades_pnl_feed
        if gains_open_trades_pnl_feed is not None:
            return gains_open_trades_pnl_feed

        raise NotImplementedError(f"Does not know this Gains-like vault structure")

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """No management fee.

        Ostium does not charge management fees to OLP holders.
        Returns are generated from 30% of trader opening fees (V1.5)
        or opening fees + rollover/liquidation fees + PnL exposure (V1).

        See https://docs.ostium.com/vault/reference/olp-token
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float:
        """No performance fee.

        Ostium does not charge performance fees to OLP holders.

        See https://docs.ostium.com/vault/reference/olp-token
        """
        return 0.0

    def fetch_current_epoch(self) -> int:
        """Get the current epoch number."""
        return self.vault_contract.functions.currentEpoch().call()

    def fetch_epoch_duration(self) -> datetime.timedelta:
        """How long are epochs for this vault."""
        # https://github.com/0xOstium/smart-contracts-public/blob/da3b944623bef814285b7f418d43e6a95f4ad4b1/src/OstiumOpenPnl.sol
        open_pnl = self.open_pnl_contract
        # 21600 uint256 on Gains
        request_every = open_pnl.functions.requestsEvery().call()
        return datetime.timedelta(seconds=request_every)

    def fetch_withdraw_epochs_time_lock(self) -> int:
        """Fetch withdraw time lock in epochs.

        - The currently available epochs
        - This depends on how overcollateralised the vault is currently
        - https://medium.com/gains-network/introducing-gtoken-vaults-ea98f10a49d5

        Epoch is set in function `updateAccPnlPerTokenUsed()` called by
        `openTradesPnlFeed` (Gains) or `registry.getContractAddress('openPnl')` (Ostium).

        :return:
            Number of epochs
        """
        return self.vault_contract.functions.withdrawEpochsTimelock().call()

    def fetch_current_epoch_start(self) -> datetime.datetime:
        """When the current epoch started."""
        unix_timestamp = self.vault_contract.functions.currentEpochStart().call()
        return from_unix_timestamp(unix_timestamp)

    def estimate_redemption_ready(self, now_: datetime.datetime = None) -> datetime.datetime | None:
        """How long we need to wait for withdraw if we start now."""
        epochs = self.fetch_withdraw_epochs_time_lock()
        if now_ is None:
            now_ = native_datetime_utc_now()
        # How much the current epoch has passed
        gone = now_ - self.fetch_current_epoch_start()
        assert gone > datetime.timedelta(0), f"Epoch start is in the future: {gone}"

        need_to_wait = epochs * self.fetch_epoch_duration()

        if need_to_wait < gone:
            # Wait is over
            return None

        return now_ + (epochs * self.fetch_epoch_duration()) - gone

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Return Gains' collateralisation-dependent withdrawal delay range.

        Gains permits redemption one, two or three epochs after a valid
        request, depending on the vault collateralisation ratio. The epoch
        duration is read from the deployed Open PnL contract so the exported
        range follows each vault's actual configuration.

        :return:
            One-to-three epoch delay bounds.
        """
        epoch_duration = self.fetch_epoch_duration()
        return WithdrawalPeriod(
            min_period=epoch_duration,
            max_period=3 * epoch_duration,
            delay_type=WithdrawalDelayType.delay,
        )

    def get_max_discount_percent(self) -> float:
        """Get max discount percent.

        Gains and Ostium allows you to lock LP for a discount:

            Staking DAI to the new vault and receiving gDAI can be done at any time during an epoch.

            You can also optionally receive a “discount” on your gDAI when staking DAI in the vault by choosing to lock your deposit for a certain period of time. The discount has two components: a time-based incentive and a collateralization-based incentive.

            Lock up your gDAI tokens when staking (from 2 weeks to 1 year).

            Mint gDAI anytime the collateralization ratio is below 150%. The discount is proportional to the collateralization level, with a maximum discount of 5%. At a collateralization ratio below 100%, the discount is 5%. Between 100%-150%, the discount linearly decreases from 5% to 0%.

        :return:
            0.05 for 5% discount
        """
        return self.vault_contract.functions.maxDiscountP().call() / 10**18 / 100

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        return GainsHistoricalReader(self, stateful)

    def get_deposit_manager(self) -> "eth_defi.gains.deposit_redeem.GainsDepositManager":
        from eth_defi.erc_4626.vault_protocol.gains.deposit_redeem import GainsDepositManager

        return GainsDepositManager(self)

    def is_whitelisted_deposit(self) -> bool:
        """Report the public depositor policy of supported Gains-like vaults.

        The verified Gains gToken implementation and the supported Ostium V1
        and V1.5 deposit routes are callable by depositors without an
        account-admission registry. Their supply caps, epoch scheduling,
        settlement and disabled legacy ``deposit()`` entry points describe
        availability or lifecycle, not investor eligibility.

        :return:
            ``False`` because the supported deposit routes are permissionless.
        """
        return False

    def get_deposit_manager_capability(self) -> "VaultDepositManagerCapability | None":
        """Declare Gains' direct deposit and epoch redemption lifecycle.

        :return:
            Two-way capability with synchronous deposits and asynchronous
            redemptions.
        """
        from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability

        return VaultDepositManagerCapability(
            can_deposit=True,
            can_redeem=True,
            deposit_flow="synchronous",
            redemption_flow="asynchronous",
            supports_anvil_settlement=True,
        )

    def fetch_deposit_closed_reason(self) -> str | None:
        """Check if deposits are closed.

        - First checks ``maxDeposit()`` for the standard ERC-4626 cap signal
        - Then does a static ``deposit()`` call to catch non-compliant vaults
          (e.g. Ostium) that disable ``deposit()`` at the contract level
          without updating ``maxDeposit()`` to return 0

        Deposits closed when vault reaches max supply during profitable periods,
        or when the vault has disabled the deposit function via a contract upgrade.
        """
        try:
            max_deposit = self.vault_contract.functions.maxDeposit(ZERO_ADDRESS_STR).call()
            if max_deposit == 0:
                return f"{DEPOSIT_CLOSED_CAP_REACHED} (maxDeposit=0)"
        except Exception:
            pass

        # Probe with a static call to catch disabled deposit functions.
        # Some vaults (Ostium) disable deposit() via contract upgrades
        # while leaving maxDeposit() returning a non-zero value,
        # violating the ERC-4626 spec.
        try:
            self.vault_contract.functions.deposit(0, ZERO_ADDRESS_STR).call()
        except (ContractLogicError, ValueError) as e:
            # ContractLogicError for standard web3 providers,
            # ValueError (ExtraValueError) for fallback providers
            error_str = str(e.args[0]) if e.args else str(e)
            if "bf241488" in error_str.lower():
                return f"{DEPOSIT_CLOSED_FUNCTION_DISABLED} (FunctionDisabled)"
        except Exception:
            pass

        return None

    def fetch_redemption_request_observation(self, block_identifier: BlockIdentifier) -> RedemptionRequestObservation | None:
        if self.spec != BASE_GTRADE_USDC:
            return None

        header = self.web3.eth.get_block(block_identifier)
        block_number = header["number"]
        observed_at = from_unix_timestamp(header["timestamp"])
        try:
            address = self.vault_contract.functions.openTradesPnlFeed().call(block_identifier=block_number)
            feed = get_deployed_contract(self.web3, "gains/OstiumOpenPnl.json", address)
            count = feed.functions.nextEpochValuesRequestCount().call(block_identifier=block_number)
        except EPOCH_REPORT_READ_ERRORS:
            logger.debug("Could not read gTrade request gate at block %d", block_number, exc_info=True)
            return RedemptionRequestObservation(block_number, observed_at, None, unlock_epochs=(1, 3))

        epoch_seconds = None
        next_open = None
        try:
            start, every, samples = fetch_gains_epoch_parameters(feed, block_number)
            if every > 0 and samples > 0:
                epoch_seconds = start + every * samples
                if count > 0:
                    epoch_start = self.vault_contract.functions.currentEpochStart().call(block_identifier=block_number)
                    estimated = from_unix_timestamp(epoch_start + epoch_seconds)
                    if estimated > observed_at:
                        next_open = estimated
        except EPOCH_REPORT_READ_ERRORS:
            logger.debug("Could not estimate gTrade request window at block %d", block_number, exc_info=True)
        return RedemptionRequestObservation(
            block_number,
            observed_at,
            count == 0,
            REDEMPTION_CLOSED_EPOCH_WINDOW if count > 0 else None,
            next_open,
            epoch_seconds,
            (1, 3),
        )

    def fetch_redemption_closed_reason(self) -> str | None:
        """Check epoch state - redemptions open when nextEpochValuesRequestCount == 0."""
        if self.spec == BASE_GTRADE_USDC:
            try:
                return self.fetch_redemption_request_observation("latest").closed_reason
            except EPOCH_REPORT_READ_ERRORS:
                return None

        try:
            count = self.open_pnl_contract.functions.nextEpochValuesRequestCount().call()
            if count > 0:
                next_open = self.fetch_redemption_next_open()
                if next_open:
                    remaining = next_open - native_datetime_utc_now()
                    hours = remaining.total_seconds() / 3600
                    if hours < 24:
                        return f"{REDEMPTION_CLOSED_EPOCH_WINDOW} (opens in {hours:.0f}h)"
                    return f"{REDEMPTION_CLOSED_EPOCH_WINDOW} (opens in {hours / 24:.1f}d)"
                return REDEMPTION_CLOSED_EPOCH_WINDOW
        except Exception:
            pass
        return None

    def fetch_deposit_next_open(self) -> datetime.datetime | None:
        """Deposit timing unpredictable - depends on vault supply vs cap."""
        return None

    def fetch_redemption_next_open(self) -> datetime.datetime | None:
        """Get when withdrawals will next be open.

        - Redemptions open at the start of the next epoch when nextEpochValuesRequestCount resets to 0
        """
        if self.spec == BASE_GTRADE_USDC:
            try:
                return self.fetch_redemption_request_observation("latest").next_open
            except EPOCH_REPORT_READ_ERRORS:
                return None

        try:
            count = self.open_pnl_contract.functions.nextEpochValuesRequestCount().call()
            if count == 0:
                return None  # Already open
            epoch_start = self.fetch_current_epoch_start()
            epoch_duration = self.fetch_epoch_duration()
            return epoch_start + epoch_duration
        except Exception:
            return None


class DominationFinanceVault(GainsVault):
    """Domination Finance dfUSDC vault support.

    Domination Finance is a dominance perpetual futures exchange on Base.
    Its dfUSDC vault is a Gains/Ostium-family ERC-4626 counterparty
    liquidity vault where depositors provide native USDC to traders.

    - Protocol homepage: https://domination.finance/
    - Vault app: https://app.domination.finance/vault
    - Developer docs: https://docs.domination.finance/docs/developers/addresses/
    - Vault contract: https://basescan.org/address/0xA194082Aabb75Dd1Ca9Dc1BA573A5528BeB8c2Fb
    """

    #: The reviewed native-USDC deployment on Base.
    _VAULT = VaultSpec(8453, "0xa194082aabb75dd1ca9dc1ba573a5528beb8c2fb")

    #: Earlier implementation that accepts deposits which round to zero shares.
    _LEGACY_IMPLEMENTATION = HexAddress("0xe2c590d6da2e0db4ed999a2c5d7d42d90392b219")

    #: Later implementation that requires a positive share amount.
    _POSITIVE_SHARES_IMPLEMENTATION = HexAddress("0x4a8babc6284db3d23bb7ef038906c69ecbf2c7ab")

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the USDC floor for the reviewed DomFi direct deposit route.

        The `earlier implementation
        <https://basescan.org/address/0xe2c590d6da2e0db4ed999a2c5d7d42d90392b219#code>`__
        requires positive assets and allows deposits that round to zero shares.
        The `later implementation
        <https://basescan.org/address/0x4a8babc6284db3d23bb7ef038906c69ecbf2c7ab#code>`__
        rejects zero shares in ``_deposit``. Its floor-rounded share conversion
        has the ceiling-rounded inverse ``previewMint(1)``. Both versions
        require a nonzero share price. This is the plain ERC-4626 deposit route
        used by :py:class:`~eth_defi.erc_4626.vault_protocol.gains.deposit_redeem.GainsDepositManager`.

        :param block_identifier: Block for the proxy and conversion reads.
        :return: Decimal native USDC, zero when only positivity is required,
            or ``None`` for an unresolved route or a zero share price.
        """
        if self.spec != self._VAULT:
            return None

        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation not in {self._LEGACY_IMPLEMENTATION, self._POSITIVE_SHARES_IMPLEMENTATION}:
            return None

        functions = self.vault_contract.functions
        if not functions.shareToAssetsPrice().call(block_identifier=block):
            return None
        if implementation == self._LEGACY_IMPLEMENTATION:
            return Decimal(0)

        denomination = self.denomination_token
        if denomination is None:
            return None
        raw_minimum = functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum)

    @property
    def name(self) -> str:
        return ERC4626Vault.name.fget(self)

    def get_link(self, referral: str | None = None) -> str:
        if referral:
            logger.debug("Domination Finance vault link does not support referral code: %s", referral)
        if self.chain_id != 8453:
            logger.warning("Domination Finance vault expected on Base, got chain id %d", self.chain_id)
        return "https://app.domination.finance/vault"

    @property
    def short_description(self) -> str | None:
        return "Counterparty liquidity vault for dominance perpetual futures on Base."

    @property
    def description(self) -> str | None:
        return "Domination Finance is a perpetual futures exchange for dominance indices, including BTCDOM and ETHDOM markets. The dfUSDC vault accepts native USDC on Base and acts as counterparty liquidity for leveraged traders. Vault returns come from trading-fee revenue and net trader PnL rather than token emissions."


class OstiumVault(GainsVault):
    """Ostium vault is a Gains-like vault.

    Supports both V1 (legacy epoch-based) and V1.5 (async settlement-based) versions.
    Version is auto-detected by probing ``targetSettlementId(bool)`` which only exists in V1.5.

    - `OstiumVault V1.5 source <https://github.com/0xOstium/smart-contracts-public/blob/main/src/OstiumVault.sol>`__
    - `OstiumVault V1 source <https://github.com/0xOstium/smart-contracts-public/blob/da3b944623bef814285b7f418d43e6a95f4ad4b1/src/OstiumVault.sol#L243>`__
    - OstiumVault on Arbitrum https://arbiscan.io/address/0x20d419a8e12c45f88fda7c5760bb6923cee27f98
    - OstiumOpenPnl https://arbiscan.io/address/0xe607ac9ff58697c5978afa1fc1c5c437a6d1858c

    What Ostium says:

        This repository is adapted from the Gains v5 open-source codebase. We credit the Gains Network contributors for their work, which served as a starting point for this implementation. Significant modifications and new functionality have been introduced to align with Ostium’s protocol architecture and design objectives. This includes integrations and components specific to our system. For reference, please consult the original Gains v5 repository for upstream logic and licensing information.
    """

    @property
    def name(self) -> str:
        return "Ostium Liquidity Pool Vault"

    def is_whitelisted_deposit(self) -> bool:
        """Report the public depositor policy of supported Ostium versions.

        Ostium V1 exposes its direct public deposit route, while V1.5 exposes
        the public asynchronous ``requestDeposit`` route. A disabled V1.5
        compatibility ``deposit()`` function or a settlement interval does not
        make either route account-restricted.

        :return:
            ``False`` because both supported Ostium versions are permissionless.
        """
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the amount floor for the reviewed Arbitrum Ostium vault.

        The `legacy implementation <https://sourcify.dev/server/v2/contract/42161/0x738873f37b4b4bebe3545a277a27cdac77db99cd?fields=sources>`__
        rejects zero assets and allows the inherited deposit hook to mint
        zero shares after rounding. The V1.5 request route in the
        `first <https://sourcify.dev/server/v2/contract/42161/0x7912cf084eb45e7d2a2c10dda3e98136d12043fb?fields=sources>`__,
        `second <https://sourcify.dev/server/v2/contract/42161/0xd2619e2012a120504e043f61c8acb3ede2472bf7?fields=sources>`__
        and `third reviewed implementation <https://sourcify.dev/server/v2/contract/42161/0xacff332d0d8c34162be6bbabf7d676fea7cd0f3e?fields=sources>`__
        also requires only a positive request amount. Settlement controls
        allocation and claims. The verified routes have no positive amount
        floor beyond that raw-unit check.

        :param block_identifier: Block at which to check the proxy implementation.
        :return: Zero for reviewed versions, or ``None`` for an unresolved route.
        """
        if self.chain_id != 42161 or self.address.lower() != _OSTIUM_VAULT_ADDRESS:
            return None
        implementation = fetch_eip1967_implementation(self.web3, self.address, block_identifier)
        return Decimal(0) if implementation in _OSTIUM_MINIMUM_DEPOSIT_IMPLEMENTATIONS else None

    @cached_property
    def version(self) -> OstiumVersion:
        """Detect Ostium vault implementation version.

        Probes ``targetSettlementId(bool)`` which only exists in V1.5.
        Uses raw keccak call to avoid ABI dependency (since ABI selection depends on version).

        Respects ``default_block_identifier`` so that archive-backed instances
        created at a pre-upgrade block correctly detect V1.
        """
        target_settlement_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="targetSettlementId(bool)")[0:4],
            function="targetSettlementId",
            data=eth_abi.encode(["bool"], [True]),
            extra_data=None,
        )

        try:
            target_settlement_call.call(
                web3=self.web3,
                block_identifier=self._get_block_identifier(),
            )
            return OstiumVersion.v1_5
        except (ValueError, BadFunctionCallOutput):
            return OstiumVersion.v1

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment with version-appropriate ABI."""
        if self.version == OstiumVersion.v1_5:
            abi_fname = "gains/OstiumVaultV1_5.json"
        else:
            abi_fname = "gains/OstiumVault.json"
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname=abi_fname,
        )

    @cached_property
    def ostium_registry(self) -> Contract | None:
        """Get Ostium registry contract.

        - https://github.com/0xOstium/smart-contracts-public/blob/da3b944623bef814285b7f418d43e6a95f4ad4b1/src/OstiumRegistry.sol
        """

        # Use self.address (not self.vault_contract.address) to avoid ABI-loading dependency
        registry_call = EncodedCall.from_keccak_signature(
            address=self.address,
            signature=Web3.keccak(text="registry()")[0:4],
            function="registry",
            data=b"",
            extra_data=None,
        )

        try:
            result = registry_call.call(
                web3=self.web3,
                block_identifier="latest",
            )
            registry_address = convert_bytes32_to_address(result)
            return get_deployed_contract(
                self.web3,
                "gains/OstiumRegistry.json",
                registry_address,
            )
        except (ValueError, BadFunctionCallOutput):
            pass

        return None

    @cached_property
    def open_pnl_contract(self) -> Contract:
        """Get OpenPNL contract.

        - Needed for epoch calls (V1 only)
        """

        ostium_registry = self.ostium_registry
        if ostium_registry is not None:
            marker = convert_string_to_bytes32("openPnl")
            open_pnl_address = ostium_registry.functions.getContractAddress(marker).call()
            return get_deployed_contract(
                self.web3,
                "gains/OstiumOpenPnl.json",
                open_pnl_address,
            )

        raise NotImplementedError("Does not know this Gains-like vault structure")

    def get_deposit_manager(self):
        """Return version-appropriate deposit manager."""
        if self.version == OstiumVersion.v1_5:
            from eth_defi.erc_4626.vault_protocol.gains.deposit_redeem import OstiumV15DepositManager

            return OstiumV15DepositManager(self)

        from eth_defi.erc_4626.vault_protocol.gains.deposit_redeem import GainsDepositManager

        return GainsDepositManager(self)

    def get_deposit_manager_capability(self) -> "VaultDepositManagerCapability | None":
        """Declare only the current Ostium V1.5 request lifecycle.

        Legacy V1 remains readable through the adapter but is intentionally not
        advertised as a public transaction integration.

        :return:
            V1.5 asynchronous two-way capability, or ``None`` for legacy V1.
        """
        if self.version != OstiumVersion.v1_5:
            return None

        from eth_defi.vault.deposit_redeem import VaultDepositManagerCapability

        return VaultDepositManagerCapability(
            can_deposit=True,
            can_redeem=True,
            deposit_flow="asynchronous",
            redemption_flow="asynchronous",
        )

    def get_historical_reader(self, stateful) -> VaultHistoricalReader:
        """Return version-appropriate historical reader."""
        if self.version == OstiumVersion.v1_5:
            return OstiumV15HistoricalReader(self, stateful)
        return GainsHistoricalReader(self, stateful)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        """Return the version-appropriate Ostium withdrawal wait range.

        Legacy V1 follows the Gains one-to-three epoch delay. V1.5 queues a
        withdrawal for a configurable number of settlement intervals; request
        timing adds at most one further interval before the target settlement.

        :return:
            Onchain-configured withdrawal delay bounds.
        """
        if self.version != OstiumVersion.v1_5:
            return super().get_withdrawal_period()

        interval = self.vault_contract.functions.maxSettlementInterval().call()
        configured_delay = self.vault_contract.functions.withdrawSettlementDelay().call()
        min_settlements = max(configured_delay, 1)
        return WithdrawalPeriod(
            min_period=datetime.timedelta(seconds=min_settlements * interval),
            max_period=datetime.timedelta(seconds=(min_settlements + 1) * interval),
            delay_type=WithdrawalDelayType.delay,
        )

    def fetch_deposit_closed_reason(self) -> str | None:
        """Check if deposits are closed.

        V1.5: ``deposit()`` always reverts with ``FunctionDisabled``, but deposits
        are open via ``requestDeposit()``. The ``FunctionDisabled`` revert is expected
        and should not be reported as closed.

        V1: checks ``maxDeposit()`` and probes ``deposit()`` for ``FunctionDisabled``.
        """
        if self.version == OstiumVersion.v1_5:
            # V1.5: deposits are always available via requestDeposit()
            # maxDeposit() returns max uint (ERC-4626 spec violation) so no cap check
            return None

        return super().fetch_deposit_closed_reason()

    def fetch_redemption_closed_reason(self) -> str | None:
        """Check if redemptions are closed.

        V1.5: ``requestWithdraw()`` can be called any time (settlement is separate).
        The epoch-based ``nextEpochValuesRequestCount`` check no longer applies.

        V1: epoch-based check via ``nextEpochValuesRequestCount``.
        """
        if self.version == OstiumVersion.v1_5:
            # V1.5: requestWithdraw() is always available
            return None

        return super().fetch_redemption_closed_reason()

    @property
    def short_description(self) -> str | None:
        if self.version == OstiumVersion.v1_5:
            return "Ostium liquidity pool vault where depositors provide USDC via async settlement, earning a share of trading opening fees."
        return "Ostium liquidity pool vault where depositors provide USDC as counterparty liquidity to perpetual traders, earning trading fees and trader PnL exposure."

    @property
    def description(self) -> str | None:
        if self.version == OstiumVersion.v1_5:
            return "Users deposit USDC to mint OLP tokens via an async settlement flow. Deposits are queued via requestDeposit() and settled through permissionless tryNewSettlement() once the vault's on-chain settlement interval has elapsed, after which shares can be claimed. Withdrawals follow the same pattern via requestWithdraw()/claimWithdraw(). OLP holders earn 30% of opening fees paid by traders, allocated at each settlement. Unlike V1, OLP holders have no direct trader PnL exposure — returns come solely from opening fee revenue. The 30% allocation is a tunable protocol parameter. There are no management fees, performance fees, deposit fees, or withdrawal fees. See [Ostium vault docs](https://docs.ostium.com/vault/overview) for details."
        return "Users deposit USDC to mint OLP tokens, representing a stake in a fund that generates returns through trading fees and trader PnL exposure. The vault operates on an epoch-based system (currently 3-day cycles) with two states: when undercollateralised (c-ratio < 100%), OLP holders act as direct counterparties to traders with higher fee capture but more volatility; when overcollateralised (c-ratio >= 100%), a buffer absorbs trader PnL first, insulating OLP from volatility. Fees include 30% of opening fees (continuous) and 100% of rollover/liquidation fees (end-of-epoch). Withdrawals require a request during the first 48 hours of an epoch, followed by a cool-off period before USDC redemption. See [Ostium vault documentation](https://docs.ostium.com/vault/overview) for more details."
