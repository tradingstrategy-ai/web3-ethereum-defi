"""Centrifuge liquidity pool vault support.

Centrifuge is a protocol for real-world asset (RWA) tokenisation and financing.
Each pool can have multiple tranches, and each tranche is a separate deployment
of an ERC-7540 Vault and a Tranche Token. Additionally, each tranche of a
Centrifuge pool can have multiple Liquidity Pools (vaults) - one for each
supported investment currency.

- Homepage: https://centrifuge.io/
- Documentation: https://docs.centrifuge.io/
- Developer docs: https://developer.centrifuge.io/
- Github: https://github.com/centrifuge/liquidity-pools
- Example vault on Etherscan: https://etherscan.io/address/0xa702ac7953e6a66d2b10a478eb2f0e2b8c8fd23e
"""

import datetime
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.centrifuge.centrifuge_utils import fetch_pool_id, fetch_tranche_id
from eth_defi.erc_4626.vault_protocol.centrifuge.tags import STRATEGY_TAGS
from eth_defi.vault.strategy_tag import StrategyTag, lookup_strategy_tags

logger = logging.getLogger(__name__)


@dataclass(slots=True, frozen=True)
class CentrifugeVaultDescription:
    """Address-scoped display metadata for a Centrifuge vault.

    Centrifuge's onchain vault interface does not expose product strategy
    descriptions. Keep reviewed copy keyed by vault address because pools can
    share an asset class while having different investor and transfer models.

    :param short_description:
        Listing-friendly product summary.
    :param description:
        Longer Markdown product description with authoritative sources.
    """

    #: Listing-friendly product summary.
    short_description: str

    #: Longer Markdown product description with authoritative sources.
    description: str


#: Janus Henderson Anemoy S&P500 Fund USDC vault on Base.
#:
#: https://docs.centrifuge.io/developer/protocol/deployments/
SPXA_BASE_VAULT_ADDRESS = HexAddress("0x99e9092bae6d4394e54034ecb1e45441678323b9")

#: DeFi Janus Henderson Anemoy S&P500 Fund Token USDC vault on Base.
#:
#: https://docs.centrifuge.io/developer/protocol/deployments/
DESPXA_BASE_VAULT_ADDRESS = HexAddress("0x2da40f061536c2f3a8f95f23a5f4c133d07d393a")

#: Runtime pointers reviewed for the two verified Base async vaults.
#:
#: Values are ABI filenames followed by the expected share token and hook.
_BASE_MINIMUM_DEPOSIT_ROUTES: Final[dict[HexAddress, tuple[str, str, HexAddress, HexAddress]]] = {
    SPXA_BASE_VAULT_ADDRESS: (
        "centrifuge/AsyncVault_SPXA.json",
        "centrifuge/ShareToken_SPXA.json",
        HexAddress("0x09b61343097c1f9b159a3ae7151298efd10f0db2"),
        HexAddress("0xde6ef3cd7bc1b1a22c5aaf9fecc7d863251ba944"),
    ),
    DESPXA_BASE_VAULT_ADDRESS: (
        "centrifuge/AsyncVault_deSPXA.json",
        "centrifuge/ShareToken_deSPXA.json",
        HexAddress("0x9c5c365e764829876243d0b289733b9d2b729685"),
        HexAddress("0x2a9b9c14851baf7ad19f26607c9171ca1e7a1a61"),
    ),
}

#: The verified request manager shared by both reviewed Base vaults.
_BASE_ASYNC_REQUEST_MANAGER = HexAddress("0xf48256abddf96ecddc4b3dbd23e8c1921f9761ae")

#: Official Anemoy product page for the SPXA fund share class.
SPXA_FUND_PAGE_URL: Final[str] = "https://www.anemoy.io/funds/spxa"

#: Official Centrifuge launch announcement for deSPXA.
DESPXA_ANNOUNCEMENT_URL: Final[str] = "https://centrifuge.io/blog/despxa-on-base"

#: Human-readable product copy for the Base SPXA and deSPXA vaults.
#:
#: These products have related S&P 500 exposure but are separate Centrifuge
#: pools and share tokens. Keep the relationship explicit so downstream UIs do
#: not present them as duplicate vault contracts or aggregate their NAV as
#: independent fund assets.
CENTRIFUGE_VAULT_DESCRIPTION_OVERLAY: Final[dict[HexAddress, CentrifugeVaultDescription]] = {
    SPXA_BASE_VAULT_ADDRESS: CentrifugeVaultDescription(
        short_description="Tokenised S&P 500 index fund share class for professional investors.",
        description="\n\n".join(
            (
                f"[Janus Henderson Anemoy S&P500® Fund (SPXA)]({SPXA_FUND_PAGE_URL}) is a tokenised share class in an open-ended fund designed to track the S&P 500® Index. The fund is managed by Anemoy with Janus Henderson as sub-investment manager.",
                f"**Relationship to deSPXA:** [deSPXA]({DESPXA_ANNOUNCEMENT_URL}) is a separate, freely transferable DeFi debt instrument whose NAV is linked to SPXA's NAV. SPXA is the permissioned fund share class, while deSPXA provides a DeFi distribution layer and is issued through its own Centrifuge pool. Their reported NAVs should not be added together as independent S&P 500 fund assets.",
            )
        ),
    ),
    DESPXA_BASE_VAULT_ADDRESS: CentrifugeVaultDescription(
        short_description="Freely transferable DeFi token with NAV-linked S&P 500 fund exposure.",
        description="\n\n".join(
            (
                f"[deSPXA]({DESPXA_ANNOUNCEMENT_URL}) is a Base-native, freely transferable ERC-20 debt instrument that gives holders exposure linked to the NAV of the Janus Henderson Anemoy S&P500® Fund. Eligible authorised participants mint and redeem it in USDC, while it can be traded and used in compatible DeFi applications.",
                f"**Relationship to SPXA:** [SPXA]({SPXA_FUND_PAGE_URL}) is the permissioned share class of the underlying tokenised fund. deSPXA is a separately issued DeFi instrument linked to that share class's NAV, not a second independent S&P 500 portfolio. It has its own Centrifuge pool and contract, so it is listed separately; do not aggregate its NAV with SPXA as independent assets.",
            )
        ),
    ),
}


class CentrifugeVault(ERC4626Vault):
    """Centrifuge liquidity pool vault.

    Centrifuge is a protocol for real-world asset (RWA) tokenisation and financing.
    Each pool can have multiple tranches, and each tranche is a separate deployment
    of an ERC-7540 Vault and a Tranche Token. Additionally, each tranche of a
    Centrifuge pool can have multiple Liquidity Pools (vaults) - one for each
    supported investment currency.

    Centrifuge vaults implement ERC-7540 (asynchronous deposits/redemptions) on top
    of ERC-4626, enabling integration with the Centrifuge protocol's epoch-based
    investment system.

    This vault covers to detections
    - poolId() + tranceId() + wards(): https://etherscan.io/address/0xa702ac7953e6a66d2b10a478eb2f0e2b8c8fd23e
    - poolId() + wards(): https://etherscan.io/address/0x4880799ee5200fc58da299e965df644fbf46780b#readContract

    - Homepage: https://centrifuge.io/
    - Documentation: https://docs.centrifuge.io/
    - Developer docs: https://developer.centrifuge.io/developer/liquidity-pools/overview/
    - Github: https://github.com/centrifuge/liquidity-pools
    - Example vault on Etherscan: https://etherscan.io/address/0xa702ac7953e6a66d2b10a478eb2f0e2b8c8fd23e
    - Twitter: https://twitter.com/centrifuge
    """

    @property
    def description(self) -> str | None:
        """Return reviewed Markdown product copy for known Centrifuge vaults.

        :return:
            Full product description, or ``None`` when the vault has no
            address-scoped metadata overlay.
        """

        metadata = CENTRIFUGE_VAULT_DESCRIPTION_OVERLAY.get(HexAddress(str(self.vault_address).lower()))
        return metadata.description if metadata else None

    @property
    def short_description(self) -> str | None:
        """Return a concise product summary for known Centrifuge vaults.

        :return:
            Listing-friendly product summary, or ``None`` when the vault has
            no address-scoped metadata overlay.
        """

        metadata = CENTRIFUGE_VAULT_DESCRIPTION_OVERLAY.get(HexAddress(str(self.vault_address).lower()))
        return metadata.short_description if metadata else None

    def get_strategy_tags(self) -> set[StrategyTag] | None:
        """Return the maintained strategy tags for this Centrifuge vault.

        :return:
            Copy of the tag set, or ``None`` when this vault has not yet been
            classified.
        """
        return lookup_strategy_tags(STRATEGY_TAGS, self.vault_address)

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the zero request-submission floor for reviewed Base async vaults.

        The verified `SPXA <https://sourcify.dev/server/v2/contract/8453/0x99e9092bae6d4394e54034ecb1e45441678323b9?fields=sources>`__
        and `deSPXA <https://sourcify.dev/server/v2/contract/8453/0x2da40f061536c2f3a8f95f23a5f4c133d07d393a?fields=sources>`__
        vaults delegate ``requestDeposit()`` to their active manager. The
        reviewed `AsyncRequestManager <https://sourcify.dev/server/v2/contract/8453/0xf48256abddf96ecddc4b3dbd23e8c1921f9761ae?fields=sources>`__
        rejects zero raw assets and uses the resulting shares only to check
        transfer restrictions. The verified SPXA
        `FullRestrictions hook <https://sourcify.dev/server/v2/contract/8453/0xde6ef3cd7bc1b1a22c5aaf9fecc7d863251ba944?fields=sources>`__
        and deSPXA
        `FreelyTransferable hook <https://sourcify.dev/server/v2/contract/8453/0x2a9b9c14851baf7ad19f26607c9171ca1e7a1a61?fields=sources>`__
        check membership and freeze status. Neither imposes an amount floor.

        This is the onchain request-submission boundary. Investor eligibility
        and later Hub approval or settlement remain conditional. The manager
        and share hook can change, so the reader verifies both at one block.

        :param block_identifier:
            Block at which to read the active manager, share token and hook.
        :return:
            ``Decimal(0)`` for either reviewed Base deployment with the
            verified wiring, or ``None`` for all other deployments or changed
            wiring.
        """
        if self.chain_id != 8453:
            return None

        route = _BASE_MINIMUM_DEPOSIT_ROUTES.get(self.vault_address.lower())
        if route is None:
            return None

        vault_abi, share_abi, expected_share, expected_hook = route

        # Resolve tags such as ``latest`` once so every ABI-backed read uses
        # the same state, including calls made by the scanner at a source block.
        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        if block is None:
            return None

        vault = get_deployed_contract(self.web3, vault_abi, self.vault_address)
        manager = vault.functions.asyncManager().call(block_identifier=block)
        share = vault.functions.share().call(block_identifier=block)
        if manager.lower() != _BASE_ASYNC_REQUEST_MANAGER or share.lower() != expected_share:
            return None

        share_token = get_deployed_contract(self.web3, share_abi, share)
        hook = share_token.functions.hook().call(block_identifier=block)
        if hook.lower() != expected_hook:
            return None

        return Decimal(0)

    def has_custom_fees(self) -> bool:
        """Centrifuge fees are managed at the pool/protocol level, not vault level."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Centrifuge fees are managed at the pool/protocol level.

        Fee structure varies by pool and is not directly accessible from the vault contract.
        """
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Centrifuge fees are managed at the pool/protocol level.

        Fee structure varies by pool and is not directly accessible from the vault contract.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Centrifuge uses epoch-based redemptions.

        Redemption requests are processed at the end of each epoch,
        which typically runs daily but can vary by pool configuration.
        """
        return datetime.timedelta(days=1)

    def get_link(self, referral: str | None = None) -> str:
        """Get the link to this vault on the Centrifuge app.

        The vault link is in format: https://app.centrifuge.io/pool/{pool_id}
        """
        pool_id = self.fetch_pool_id()
        return f"https://app.centrifuge.io/pool/{pool_id}"

    def fetch_pool_id(self, block_identifier: BlockIdentifier = "latest") -> int:
        """Fetch the Centrifuge pool ID for this vault.

        :param block_identifier:
            Block number or 'latest'

        :return:
            The pool ID as an integer
        """
        return fetch_pool_id(self.web3, self.vault_address, block_identifier)

    def fetch_tranche_id(self, block_identifier: BlockIdentifier = "latest") -> bytes:
        """Fetch the Centrifuge tranche ID for this vault.

        :param block_identifier:
            Block number or 'latest'

        :return:
            The tranche ID as bytes
        """
        return fetch_tranche_id(self.web3, self.vault_address, block_identifier)
