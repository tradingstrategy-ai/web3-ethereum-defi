"""Maple Finance Syrup vault support.

Maple Finance is an institutional-grade DeFi lending protocol. The Syrup protocol
provides permissionless access to yield-bearing tokens (syrupUSDC, syrupUSDT) that
represent deposits in Maple's institutional lending pools.

When users deposit USDC or USDT into Syrup, they receive syrup tokens in return.
These tokens are yield-bearing LP tokens, similar to Aave's aUSDC or Compound's cUSDC.
The underlying deposits are lent to vetted, institutional borrowers like market makers
and trading firms, with loans secured by overcollateralised digital asset collateral.

- Homepage: https://maple.finance/
- App: https://app.maple.finance/earn
- Documentation: https://docs.maple.finance/
- GitHub: https://github.com/maple-labs/maple-core-v2
- Twitter: https://x.com/maplefinance

Example vault contracts:

- syrupUSDC: https://etherscan.io/address/0x80ac24aa929eaf5013f6436cda2a7ba190f5cc0b
- syrupUSDT: https://etherscan.io/address/0x356b8d89c1e1239cbbb9de4815c39a1474d5ba7d
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)

#: Reviewed directly deployed Ethereum Syrup pools and their creation blocks.
SYRUP_MINIMUM_DEPOSIT_VAULTS = {
    "0x80ac24aa929eaf5013f6436cda2a7ba190f5cc0b": 19_920_366,
    "0x356b8d89c1e1239cbbb9de4815c39a1474d5ba7d": 20_434_756,
}

#: Reviewed Pool Manager implementations used by the Syrup pools.
SYRUP_MINIMUM_DEPOSIT_MANAGERS = frozenset(
    {
        "0x47feaa096efe5d44ed9378a29705c47c60ffc3b5",
        "0xfe02be1ad28edfd8e3dd6f29c402b244c2a258b8",
    }
)


class SyrupVault(ERC4626Vault):
    """Maple Finance Syrup vault.

    Syrup is a permissionless yield product by Maple Finance that provides access
    to institutional-grade lending yields. Users deposit stablecoins (USDC, USDT)
    and receive yield-bearing syrup tokens in return.

    Key features:

    - Institutional yield: Access to real-world lending rates typically higher than
      standard DeFi lending (10-15% APY)
    - Overcollateralised: Loans are secured by digital asset collateral (BTC, ETH)
      at ratios significantly above 100%
    - Permissionless: Unlike Maple's core institutional pools, Syrup is accessible
      to anyone with a DeFi wallet

    - Homepage: https://maple.finance/
    - App: https://app.maple.finance/earn
    - Documentation: https://docs.maple.finance/
    - GitHub: https://github.com/maple-labs/maple-core-v2
    - Twitter: https://x.com/maplefinance
    """

    def has_custom_fees(self) -> bool:
        """Maple Syrup vaults use internalised fee structure."""
        return False

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the minimum enforced by the reviewed Syrup pool and manager.

        `MaplePool._mint() <https://sourcify.dev/server/v2/contract/1/0x80ac24aa929eaf5013f6436cda2a7ba190f5cc0b?fields=sources>`__
        requires positive assets and shares. On an empty pool, the first
        deposit must also cover the immutable ``BOOTSTRAP_MINT`` share
        allocation. ``previewMint()`` gives the upward-rounded asset amount.

        The verified pool managers
        `0xfe02… <https://sourcify.dev/server/v2/contract/1/0xfe02be1ad28edfd8e3dd6f29c402b244c2a258b8?fields=sources>`__
        and `0x47fe… <https://sourcify.dev/server/v2/contract/1/0x47feAa096Efe5D44ED9378A29705C47C60ffC3B5?fields=sources>`__
        check permissions, activation and the liquidity cap in
        ``canCall()`` and ``_canDeposit()`` without adding a lower asset limit.

        :param block_identifier: Common block for the manager and preview reads.
        :return: Decimal denomination-token amount, or ``None`` for an
            unreviewed route.
        """
        deployment_block = SYRUP_MINIMUM_DEPOSIT_VAULTS.get(self.vault_address.lower())
        if self.chain_id != 1 or deployment_block is None:
            return None
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if block == "earliest" or (isinstance(block, int) and block < deployment_block):
            return None

        functions = get_deployed_contract(self.web3, "maple/MaplePool.json", self.address).functions
        manager = functions.manager().call(block_identifier=block)
        if fetch_eip1967_implementation(self.web3, manager, block) not in SYRUP_MINIMUM_DEPOSIT_MANAGERS:
            return None
        token = self.denomination_token
        if token is None:
            return None

        shares = 1
        if functions.totalSupply().call(block_identifier=block) == 0:
            shares = max(shares, functions.BOOTSTRAP_MINT().call(block_identifier=block))
        raw_minimum = functions.previewMint(shares).call(block_identifier=block)
        return token.convert_to_decimals(max(1, raw_minimum))

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Fees are internalised in the share price."""
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Fees are internalised in the share price."""
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Syrup has withdrawal request mechanism.

        While deposits can be made instantly, withdrawals may require going through
        a withdrawal queue depending on pool liquidity. The withdrawal window is
        typically cyclical.
        """
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Maple Syrup earn page."""
        return "https://app.maple.finance/earn"
