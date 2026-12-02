"""Read-only adapter for Fidelity's permissioned FDIT fund-share token."""

from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.tokenised_fund.fdit.constants import FDIT_ETHEREUM
from eth_defi.tokenised_fund.supply_only import SupplyOnlyTokenisedFundVault


class FditVault(SupplyOnlyTokenisedFundVault):
    """Expose FDIT identity and supply without fabricating a token NAV."""

    product = FDIT_ETHEREUM
    feature = ERC4626Feature.fdit_like
    protocol_name = "Fidelity FDIT"
    curator = "fidelity"
    manager = "Fidelity Investments"
    homepage = "https://institutional.fidelity.com/app/funds-and-products/9053/fidelity-treasury-digital-fund-onchain-class-fyoxx.html"
    restricted_flow_reason = "FDIT transfers, issuance and redemption are controlled by Fidelity and DTCC compliance workflows"

    # TODO: Fidelity's public FDIT token contract exposes ERC-20 supply but no
    # verified NAV/share accessor or issuer historical-NAV API. Add price rows
    # only after Fidelity documents a machine-readable, independently verifiable
    # NAV data source and its historical retention policy.
    nav_unavailable_reason = "FDIT has no verified public on-chain or historical NAV/share interface"

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:  # noqa: PLR6301 - VaultBase override
        """Report the minimum for the supply-only Ethereum FDIT share token.

        The `verified dispatcher
        <https://sourcify.dev/server/v2/contract/1/0x48ab4e39ac59f4e88974804b04a991b3a402717f?fields=compilation,sources>`__
        had no deposit or asset selectors assigned at block 26,539,788. Its
        `verified basic package
        <https://sourcify.dev/server/v2/contract/1/0x98712eb572de9b8a1df756d45da6e80dffd18645?fields=compilation,abi,sources>`__
        handles authorised share issuance and checks the configured compliance
        policy. The `June 2026 Fidelity prospectus
        <https://www.sec.gov/Archives/edgar/data/917286/000091728626000093/filing12075.htm>`__
        sets a waivable US$1 million initial minimum for subscriptions handled
        by the fund offchain.

        :param block_identifier: Unused by this supply-only reader.
        :return: ``None`` because FDIT shares have no onchain deposit denomination.
        """
        del block_identifier
        return None
