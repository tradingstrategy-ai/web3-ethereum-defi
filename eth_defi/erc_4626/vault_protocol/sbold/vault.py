"""sBOLD protocol vault support.

sBOLD is a yield-bearing tokenised representation of deposits into Liquity V2 Stability Pools.
It allows users to deposit BOLD tokens across multiple stability pools (wstETH, rETH, wETH)
and receive ERC-4626 vault shares representing their position.

The protocol earns yield through two mechanisms:

1. Interest distributions from borrowers paid to stability pools
2. Liquidation penalties through automated collateral swaps

Key features:

- Entry fee is configurable (initially 0)
- Swap fees are configurable (initially 0)
- Automatic rebalancing across stability pools
- Collateral exposure limits to incentivise external swappers

- Homepage: https://www.k3.capital/
- GitHub: https://github.com/K3Capital/sBOLD
- Audit: https://www.chainsecurity.com/security-audit/k3-sbold
- Contract: https://etherscan.io/address/0x50bd66d59911f5e086ec87ae43c811e0d059dd11
"""

import datetime
import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import INSTANT_WITHDRAWAL_PERIOD, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: The verified non-proxy sBOLD deployment on Ethereum.
_REVIEWED_SBOLD_VAULT = HexAddress("0x50bd66d59911f5e086ec87ae43c811e0d059dd11")

#: First block containing the verified deployment.
_REVIEWED_SBOLD_VAULT_DEPLOYMENT_BLOCK = 22_639_160


class SBOLDVault(ERC4626Vault):
    """sBOLD protocol vault support.

    sBOLD is a yield-bearing stablecoin that aggregates and tokenises the stability
    pools of Liquity V2, automatically hedging liquidation premiums. It serves as
    a passive non-custodial savings account for BOLD token holders.

    The vault deposits BOLD across multiple stability pools:

    - wstETH pool (60% initial allocation)
    - rETH pool (30% initial allocation)
    - wETH pool (10% initial allocation)

    Yield is generated from:

    - Interest distributions from borrowers
    - Liquidation penalties via automated collateral swaps

    - Homepage: https://www.k3.capital/
    - GitHub: https://github.com/K3Capital/sBOLD
    - Audit: https://www.chainsecurity.com/security-audit/k3-sbold
    - Twitter: https://x.com/k3_capital
    - Contract: https://etherscan.io/address/0x50bd66d59911f5e086ec87ae43c811e0d059dd11
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Report zero as the source-verified amount floor for this deployment.

        Sourcify's exact deployed `sBold source <https://sourcify.dev/server/v2/contract/1/0x50Bd66D59911F5e086Ec87aE43C811e0D059DD11?fields=abi,proxyResolution,compilation,sources>`__
        shows that ``deposit()`` checks only the upper bound from ``maxDeposit``
        before applying its configurable fee and a share preview rounded down.
        Blockscout records its creation in this `deployment transaction <https://eth.blockscout.com/tx/0x2114b05e398449ece856153630272ecad906228e4640118e6f24cd0c395b4dc5>`__
        at block 22639160.
        Inherited OpenZeppelin ``_deposit()`` transfers the assets and mints the
        previewed shares without requiring either to be positive. The verified
        `BOLD asset source <https://sourcify.dev/server/v2/contract/1/0x6440f144b7e50d6a8439336510312d2f54beb01d?fields=compilation,sources>`__
        accepts a zero-value ERC-20 transfer. sBOLD's ``SpLogic`` rounds each
        configured pool allocation down and skips zero allocations. Each exact
        deployed pool source (`wstETH <https://sourcify.dev/server/v2/contract/1/0x5721cbbd64fc7ae3ef44a0a3f9a790a9264cf9bf?fields=compilation,sources>`__,
        `rETH <https://sourcify.dev/server/v2/contract/1/0x9502b7c397e9aa22fe9db7ef7daf21cd2aebe56b?fields=compilation,sources>`__,
        and `WETH <https://sourcify.dev/server/v2/contract/1/0xd442e41019b7f5c4dd78f50dc03726c446148695?fields=compilation,sources>`__)
        requires a positive routed top-up. Fee and share rounding can yield zero
        shares for small inputs but do not establish a rejected amount range.
        Pausing, collateral health, and oracle checks can make deposits
        unavailable independently of amount.

        :param block_identifier: Block of the requested metadata observation.
        :return: Zero in BOLD units for the reviewed deployment at or after
            creation, or ``None`` for another deployment or an earlier block.
        """
        if self.chain_id != 1 or self.address.lower() != _REVIEWED_SBOLD_VAULT:
            return None
        if block_identifier == "earliest" or (isinstance(block_identifier, int) and block_identifier < _REVIEWED_SBOLD_VAULT_DEPLOYMENT_BLOCK):
            return None
        return Decimal(0)

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        sBOLD has configurable entry fees (initially 0) and swap fees (initially 0).
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        sBOLD does not charge management fees. Yield comes directly from
        stability pool rewards.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        sBOLD has configurable swap rewards that are paid to the fee receiver
        when collateral is swapped back to BOLD. Initially set to 0.

        :return:
            0.1 = 10%
        """
        return 0.0

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        sBOLD vault has no lock-up period. Withdrawals are instant
        subject to available liquidity.
        """
        return datetime.timedelta(days=0)

    def get_withdrawal_period(self) -> WithdrawalPeriod:
        return INSTANT_WITHDRAWAL_PERIOD

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to K3 Capital homepage.
        """
        return "https://www.k3.capital/"
