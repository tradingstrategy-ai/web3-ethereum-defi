"""Nova Markets Conviction Pool, an independently operated Gains fork.

Reuses the compatible epoch reader and deposit/redemption manager while
maintaining an independent protocol identity. Nova documents the exact
deployment, administrative control and unchanged Gains code in its
`contract disclosures <https://docs.nova.markets/#/contracts>`__.
"""

import datetime
from decimal import Decimal

from eth_typing import BlockIdentifier
from web3 import Web3

from eth_defi.abi import fetch_eip1967_implementation
from eth_defi.erc_4626.vault_protocol.gains.vault import GainsVault
from eth_defi.erc_4626.vault_protocol.nova_markets.constants import (
    NOVA_MARKETS_CHAIN_ID,
    NOVA_POOL_ADDRESS,
    NOVA_POOL_APP,
    NOVA_POOL_IMPLEMENTATION,
    NOVA_POOL_IMPLEMENTATION_RUNTIME_HASH,
    NOVA_POOL_NOTES,
)
from eth_defi.erc_4626.vault_protocol.nova_markets.tags import STRATEGY_TAGS
from eth_defi.vault.fee import FeeData
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags


class NovaMarketsVault(GainsVault):
    """Nova's USDC counterparty pool on Arbitrum, with epoch withdrawals.

    This adapter covers the exact pool published at
    https://docs.nova.markets/#/contracts. Nova's separate NLP vault on
    HyperEVM continues to use its Lagoon adapter.
    """

    @property
    def name(self) -> str:
        return "Nova Conviction Pool"

    @property
    def short_description(self) -> str:
        return "USDC counterparty liquidity for Nova's perpetual markets on Arbitrum."

    @property
    def description(self) -> str:
        return "Nova Markets operates the Conviction Pool, which supplies USDC liquidity to its perpetual markets and earns trading and borrowing fees while bearing trader PnL. Withdrawals require an epoch-based request and claim."

    def get_link(self, referral: str | None = None) -> str:  # noqa: PLR6301 - protocol adapter interface
        """Return Nova's official pool app.

        The destination is published by Nova's pool documentation.

        :param referral: Unused optional referral code.
        :return: Nova's liquidity-pools page.
        """
        del referral
        return NOVA_POOL_APP

    def get_notes(self) -> str | None:
        """Return Nova's strategy and operator notes, preserving manual warnings.

        A matching Gains codebase does not imply Gains Network affiliation.

        :return: Markdown note with strategy, withdrawal and source context.
        """
        return super().get_notes() or NOVA_POOL_NOTES

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the reviewed counterparty-liquidity strategy tags.

        The maintained mapping covers the Conviction Pool only.

        :return: A copy of the reviewed tags, or ``None`` when unmapped.
        """
        if self.chain_id != NOVA_MARKETS_CHAIN_ID:
            return None
        return lookup_strategy_tags(STRATEGY_TAGS, self.address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return zero for Nova's reviewed Conviction Pool deposit path.

        The `Nova pool proxy <https://arbiscan.io/address/0x9ca80193712f372e2ff33a00127292884f6f8598#code>`__
        uses a runtime reproduced from the `verified Gains GToken source <https://sourcify.dev/server/v2/contract/42161/0xeb754588eff264793bb80be65866d11bc8d6cbdd?fields=sources,compilation>`__
        with two additional network cases for the wrapped-native token
        address. The `reproduction notes <https://github.com/tradingstrategy-ai/web3-ethereum-defi/blob/master/eth_defi/erc_4626/vault_protocol/nova_markets/README-Nova-Markets.md>`__
        identify the exact compiler, proxy implementation and bytecode match.
        The deposit path requires positive USDC and share price. Its
        floor-rounded conversion can mint zero shares. The supply cap is
        an upper bound.

        :param block_identifier: Block for verifying the proxy target and runtime.
        :return: Zero in USDC units for the reviewed runtime, or ``None`` for
            other deployments and versions.
        """
        if self.chain_id != NOVA_MARKETS_CHAIN_ID or self.address.lower() != NOVA_POOL_ADDRESS or block_identifier == "pending":
            return None

        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        implementation = fetch_eip1967_implementation(self.web3, self.address, block)
        if implementation != NOVA_POOL_IMPLEMENTATION:
            return None
        code = self.web3.eth.get_code(Web3.to_checksum_address(implementation), block_identifier=block)
        return Decimal(0) if Web3.keccak(code).hex() == NOVA_POOL_IMPLEMENTATION_RUNTIME_HASH else None

    def get_fee_data(self) -> FeeData:
        """Return the source-reviewed direct Conviction Pool fee schedule.

        The implementation reviewed on 2026-10-28 charges no management,
        performance, entry or exit fee. Trading rewards and PnL affect share
        value. Nova's separate flat platform-funding charge is documented at
        https://docs.nova.markets/#/get-started and is not a direct vault fee.
        See the protocol README for the reproducible executable-source match.

        :return: Zero depositor fees with the reviewed protocol fee mode.
        """
        return FeeData(fee_mode=self.get_fee_mode(), management=0.0, performance=0.0, deposit=0.0, withdraw=0.0, protocol=0.0)

    def fetch_epoch_duration(self) -> datetime.timedelta:
        """Read the complete Nova epoch rather than one oracle-request interval.

        Nova's pool combines an initial window and several PnL sampling
        intervals. Its current rules describe three-day epochs at
        https://docs.nova.markets/#/pool-mechanics.

        :return: Complete epoch duration from the deployed PnL feed.
        """
        functions = self.open_pnl_contract.functions
        seconds = functions.requestsStart().call() + functions.requestsEvery().call() * functions.requestsCount().call()
        return datetime.timedelta(seconds=seconds)
