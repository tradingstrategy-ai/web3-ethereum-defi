"""Read-only adapter for KAIO's permissioned CASHx fund-share token."""

from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.tokenised_fund.kaio.constants import CASHX_ETHEREUM
from eth_defi.tokenised_fund.supply_only import SupplyOnlyTokenisedFundVault


class KaioVault(SupplyOnlyTokenisedFundVault):
    """Expose CASHx identity and supply without inventing a public NAV."""

    product = CASHX_ETHEREUM
    feature = ERC4626Feature.kaio_like
    protocol_name = "KAIO"
    curator = "blackrock"
    manager = "BlackRock"
    homepage = "https://www.kaio.xyz/"
    restricted_flow_reason = "CASHx transfers, issuance and redemption require KAIO-approved investors and book-controlled settlement"
    # TODO: CASHx exposes ERC-20 supply, but KAIO has not published a verified
    # on-chain NAV oracle or historical issuer NAV endpoint for this share class.
    # Do not infer one-dollar NAV or TVL from the token supply.
    nav_unavailable_reason = "CASHx has no verified public on-chain or historical NAV/share interface"

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the unknown vault-wide minimum for CASHx subscriptions.

        At Ethereum block 26,540,091 the verified
        `SubscriptionBook <https://etherscan.io/address/0xa1ed4a797ffe04a129f2d9152948c6c85bcedbc6#code>`__
        passed the investor ID and settlement-token amount to the
        `OperationsEngine <https://etherscan.io/address/0x7898133ffa397f460a3f5888cc2fdd61f3f625c4#code>`__
        for both direct and dealer orders. The active
        `HoldingsModule <https://etherscan.io/address/0xa80e9ee4a8c1df073659b4d7c82ed8cab3de7f4b#code>`__
        applies initial, subsequent or top-up requirements based on the
        investor's net holdings. The `InstrumentRegistry <https://etherscan.io/address/0x4444e07d093e519581ff2ef975f92109c9f7ade2#code>`__
        reported 10,000,000,000 raw units for the initial, subsequent and
        local holding thresholds at that block. The active
        `SubscriptionsAggregationLimitModule <https://etherscan.io/address/0xccb0bee2ab6b12360a39038313f6be3ec0af73f8#code>`__
        requires a multiple of 100 raw settlement-token units. A top-up can
        be smaller than the initial threshold. The supply-only adapter also
        lacks a denomination token for this subscription route.

        :param block_identifier: Unused because the floor depends on the investor.
        :return: ``None`` because the route does not establish a vault-wide amount.
        """
        del block_identifier
        return None
