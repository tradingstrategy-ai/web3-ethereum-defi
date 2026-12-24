"""infiniFi staked token vault support.

infiniFi is a DeFi protocol that recreates fractional reserve banking on-chain,
enabling users to mint receipt tokens (iUSD) against collateral and stake them
for yield through siUSD (liquid staking) or liUSD (locked staking).
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)

#: The verified, directly deployed Ethereum siUSD vault.
_REVIEWED_SIUSD = HexAddress("0xdbdc1ef57537e34680b898e1febd3d68c7389bcb")

#: First block containing the reviewed vault deployment.
_REVIEWED_SIUSD_BLOCK = 22_540_416


class InfiniFiVault(ERC4626Vault):
    """infiniFi vault support.

    infiniFi is a DeFi protocol that replicates traditional fractional reserve
    banking on Ethereum. Users deposit stablecoins to mint iUSD receipt tokens,
    which can then be staked for yield:

    - siUSD (liquid staking): Lower yield, instant liquidity
    - liUSD (locked staking): Higher yield, locked for 1-13 weeks

    The protocol allocates capital into yield strategies through integrations
    with Aave, Pendle, Fluid, and Ethena, while maintaining reserves for
    redemptions.

    In case of losses, there is an explicit waterfall: locked liUSD holders
    absorb losses first, then siUSD stakers, and finally plain iUSD holders.

    - Homepage: https://infinifi.xyz/
    - App: https://app.infinifi.xyz/deposit
    - Documentation: https://research.nansen.ai/articles/understanding-infini-fi-the-on-chain-fractional-reserve-banking-protocol
    - Github: https://github.com/InfiniFi-Labs/infinifi-protocol
    - DefiLlama: https://defillama.com/protocol/infinifi
    - siUSD vault contract: https://etherscan.io/address/0xdbdc1ef57537e34680b898e1febd3d68c7389bcb
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report the absence of a minimum on the reviewed Ethereum siUSD vault.

        The `Sourcify-verified source bundle <https://sourcify.dev/server/v2/contract/1/0xdbdc1ef57537e34680b898e1febd3d68c7389bcb?fields=sources,compilation,proxyResolution>`__
        identifies the direct ``src/tokens/StakedToken.sol:StakedToken``
        deployment and includes its OpenZeppelin ERC-4626 v5.1.0 dependency.
        The `protocol Ethereum address map
        <https://github.com/InfiniFi-Labs/infinifi-protocol/blob/1473eb221324dcf77977d9a19a5c168ffdd508f5/deployment/configuration/addresses.1.json>`__
        identifies it as ``STAKED_TOKEN`` and maps ``RECEIPT_TOKEN`` to
        ``0x48f9e38f3070AD8945DFEae3FA70987722E3D89c``. The
        `matching deployment script
        <https://github.com/InfiniFi-Labs/infinifi-protocol/blob/1473eb221324dcf77977d9a19a5c168ffdd508f5/script/Deploy.s.sol#L64-L68>`__
        creates the iUSD receipt token and passes it to ``StakedToken`` as its
        ERC-4626 asset. The `creation transaction
        <https://eth.blockscout.com/tx/0xd504fbdef3f518088c9ec6e69db47e58d7d2fd3975a2fe633345f18c0e8609ed>`__
        originates from InfiniFi deployer
        ``0xdecaDAc8778D088A30eE811b8Cc4eE72cED9Bf22``, calls the deterministic
        CREATE2 factory ``0x4e59b44847b379578588920cA78FbF26c0B4956C``, and
        creates the vault at block 22,540,416.

        Inherited ``deposit()`` applies ``maxDeposit()``, then computes
        ``previewDeposit()`` with floor rounding before calling InfiniFi's
        ``_deposit()`` hook. The hook calls
        ``YieldSharing(yieldSharing).getCachedStakedReceiptTokens()`` before
        the inherited transfer and mint. The cache reads current holdings
        independently of the deposit amount. The deposit path permits
        rounded zero-share mints, so the amount floor is zero. Pause and
        the configured yield-sharing contract affect deposit availability
        separately.

        :param block_identifier: State block for the reviewed deployment.
        :return: Zero denomination-token units for the reviewed deployment, or
            None for another chain/address or a block before deployment.
        """
        if self.chain_id != 1 or self.vault_address.lower() != _REVIEWED_SIUSD:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < _REVIEWED_SIUSD_BLOCK):
            return None
        return Decimal(0)

    def has_custom_fees(self) -> bool:
        """infiniFi does not have explicit deposit/withdrawal fees."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float:
        """infiniFi management fees.

        infiniFi does not charge explicit management fees.
        Yield is generated through protocol integrations and distributed
        via epoch-based reward smoothing.
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """infiniFi performance fees.

        Fee information not publicly documented.
        """
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """siUSD (liquid staking) has no lock-up.

        Note: liUSD (locked staking) has 1-13 week lock-up periods,
        but this vault class represents the liquid siUSD staking.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get the link to the infiniFi deposit page."""
        return "https://app.infinifi.xyz/deposit"
