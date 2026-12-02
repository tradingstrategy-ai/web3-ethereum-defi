"""BaseVol vault support on Base.

`BaseVol <https://basevol.com/>`__ is an onchain options protocol on Base,
offering zero-day-to-expiry (0DTE) binary options trading and AI-managed
yield vaults. The protocol was incubated by Base (Batch #001, 2nd place global)
and raised $3M in a seed round led by Neoclassic Capital.

The Genesis Vault systematically deploys funds using a 90/10 allocation:
90% to USDC lending on Morpho/Spark, and 10% to 0DTE options selling.
The vault is managed by A.T.M. (Autonomous Trading Machine), an AI agent
that handles trade sizing, hedging, and settlement.

Vault types:

- Genesis Vault (gVAULT) - neutral market strategy
- High Vol Vault (gVAULT-over101-under99) - high volatility strategy
- 99 Over Vault (gVAULT-over99) - directional strategy
- 101 Under Vault (gVAULT-under101) - directional strategy

The vaults use Diamond proxy (EIP-2535) architecture with multiple facets.

Security:

- Audited by `FailSafe <https://getfailsafe.com/basevol-smart-contract-audit/>`__

Vault addresses sourced from `DefiLlama adapters
<https://github.com/DefiLlama/DefiLlama-Adapters/blob/3a63c0665de8d6a89f85ff360c5dc61fd40e72dd/projects/basevol/index.js#L6>`__
and `BaseVol documentation <https://basevol.gitbook.io/docs/developers/contracts>`__.

- Homepage: https://basevol.com/
- Documentation: https://basevol.gitbook.io/docs/
- Twitter: https://x.com/BaseVolApp
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.exceptions import Web3Exception

from eth_defi.abi import ZERO_ADDRESS_STR, get_deployed_contract, get_function_selector
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.provider.fallback import ExtraValueError
from eth_defi.vault.rpc_scan_state import is_contract_read_failure

logger = logging.getLogger(__name__)

#: The network of the reviewed BaseVol deployments.
_BASE_CHAIN_ID = 8453

#: Verified Base Diamond routing (core facet, view facet, loupe facet).
BASEVOL_MINIMUM_DEPOSIT_FACETS: dict[str, tuple[str, str, str]] = {
    "0xf1be2622fd0f34d520ab31019a4ad054a2c4b1e0": (
        "0x38bbe286043f162500a46a7a3afb1578787c26bd",
        "0xf96f426134c6f442afce499f108febd4c772d829",
        "0xb5017c25a477f646a4f11c1e03003a6ea2244e9d",
    ),
    "0x052e7d7fbb4cf3be81a4ffc182bcc0fd802417ae": (
        "0x03c7a3b1c69f86c4baff0e1b58d71b278c106619",
        "0x904a57ecb77c9eeb65d4a7bd2e01f0b36f0380a8",
        "0x7c10c7be99bc15d22b7de156d0629d75349a70c9",
    ),
    "0xe34e510b1ef2e97911a646f120bd0da2ca4ac0ff": (
        "0x083f588353a36a6cfea2286049a89cc87ebc0467",
        "0xf60d4a5ee37116a5216aecbc159bccb9361c1369",
        "0xcdd56a2d1e559fedba6fe3be3a48e495667fc7b7",
    ),
    "0x82b394c5d4eac1b9755eb33bf70ad6d08b2d59f4": (
        "0x34d0639958d6ba009f6c870a2bc7c94217045e45",
        "0xbe59b8882505a6afcb1823caae1152da691e601d",
        "0x17ec120b2b525815e8f68cfb97929fbc38f9ce11",
    ),
}

#: Denomination of the reviewed BaseVol vaults.
_BASE_USDC = HexAddress("0x833589fcd6edb6e08f4c7c32d4f71b54bda02913")

#: Selectors of the three funding entry points in the verified core facet.
_DEPOSIT_SELECTORS = tuple(
    Web3.keccak(text=signature)[:4]
    for signature in (
        "requestDeposit(uint256,address,address)",
        "deposit(uint256,address)",
        "depositFromClearingHouse(uint256,address)",
    )
)


class BaseVolVault(ERC4626Vault):
    """BaseVol vault support on Base.

    BaseVol is an onchain options protocol offering AI-managed yield vaults
    that combine 0DTE binary options selling with stablecoin lending.

    The vaults use Diamond proxy (EIP-2535) architecture.
    Fee structure is not publicly documented in the smart contracts.

    - Homepage: https://basevol.com/
    - Documentation: https://basevol.gitbook.io/docs/
    - Twitter: https://x.com/BaseVolApp
    - Audit: https://getfailsafe.com/basevol-smart-contract-audit/
    """

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Fee structure is not publicly documented.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Fee structure is not publicly documented for BaseVol vaults.

        :return:
            None - fee unknown
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Fee structure is not publicly documented for BaseVol vaults.

        :return:
            None - fee unknown
        """
        return None

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the USDC request floor for the reviewed BaseVol Diamonds.

        The verified `VaultCoreFacet
        <https://basescan.org/address/0x38bbe286043f162500a46a7a3afb1578787c26bd#code>`__
        requires a positive request and subtracts the fixed raw ``entryCost``.
        Amounts below the fee revert by underflow, and equality queues zero
        net assets. The two-argument ERC-4626 deposit reverts. The first-issuance
        share threshold runs later at claim time. A configured ClearingHouse
        can bypass the fee, so that configuration has an unknown common floor.

        Each vault routes its calls to upgradable Diamond facets. Check the
        current routing against the verified addresses recorded in
        ``eth_defi/abi/basevol/README.md`` at the same block as the fee read.

        :param block_identifier: Block for both the facet and fee reads.
        :return: Decimal USDC amount, zero when only positivity is required,
            or ``None`` for an unresolved route.
        """
        if self.chain_id != _BASE_CHAIN_ID:
            return None

        expected_facets = BASEVOL_MINIMUM_DEPOSIT_FACETS.get(self.address.lower())
        if expected_facets is None:
            return None

        expected_core_facet, expected_view_facet, expected_loupe_facet = expected_facets
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if not self.web3.eth.get_code(self.address, block_identifier=block):
            return None

        view = get_deployed_contract(self.web3, "basevol/GenesisVaultViewFacet.json", self.address).functions
        facet_address = get_deployed_contract(self.web3, "basevol/DiamondLoupeFacet.json", self.address).functions.facetAddress

        try:
            loupe_facet = facet_address(get_function_selector(facet_address)).call(block_identifier=block)
        except (Web3Exception, ExtraValueError) as error:
            if not is_contract_read_failure(error):
                raise
            # An earlier or upgraded Diamond may lack the reviewed loupe facet.
            return None
        if loupe_facet.lower() != expected_loupe_facet:
            return None
        if any(facet_address(selector).call(block_identifier=block).lower() != expected_core_facet for selector in _DEPOSIT_SELECTORS):
            return None
        if any(facet_address(get_function_selector(function)).call(block_identifier=block).lower() != expected_view_facet for function in (view.asset, view.clearingHouse, view.entryCost)):
            return None

        if view.asset().call(block_identifier=block).lower() != _BASE_USDC:
            return None
        token = self.denomination_token
        if token is None or token.address.lower() != _BASE_USDC:
            return None

        if view.clearingHouse().call(block_identifier=block).lower() != ZERO_ADDRESS_STR:
            return None

        raw_minimum = view.entryCost().call(block_identifier=block)
        return token.convert_to_decimals(raw_minimum)

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Lock-up period is not documented.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the BaseVol homepage.
        """
        return "https://basevol.com/"
