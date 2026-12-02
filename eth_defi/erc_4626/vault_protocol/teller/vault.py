"""Teller protocol vault support.

Teller Protocol is a decentralised lending protocol that enables
long-tail lending pools where liquidity providers can deposit assets
and earn yield from borrower interest payments.

Teller's unique architecture separates lending and borrowing into
isolated pools with specific collateral/lending token pairs. Each pool
has pre-set terms including collateralisation ratio, APR range, and
maximum loan duration.

Key features:

- Long-tail lending pools: Each pool is isolated to a specific lending
  token and collateral token pair
- Time-based loans: All loans on Teller are time-based instead of
  price-based. Price will never cause a loan to default, only expiration
- Liquidation auctions: On default, collateral is transferred to a 24-hour
  Dutch auction where it is purchased to pay off the loan
- ERC-4626 compliant: Lenders receive vault shares representing their stake
- TWAP pricing: Uses Uniswap V3 TWAP for collateral price oracles

The protocol is built on top of TellerV2 which handles the core lending
mechanics, with LenderCommitmentGroup_Pool_V2 providing the ERC-4626
vault interface.

- Homepage: https://www.teller.org/
- Vault page: https://app.teller.org/base/earn
- Documentation: https://docs.teller.org/teller-v2
- GitHub: https://github.com/teller-protocol/teller-protocol-v2
- Twitter: https://x.com/useteller
- Example vault: https://basescan.org/address/0x13cd7cf42ccbaca8cd97e7f09572b6ea0de1097b
"""

import datetime
import logging
from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3
from web3.contract import Contract

from eth_defi.abi import get_deployed_contract
from eth_defi.chain import get_chain_name
from eth_defi.erc_4626.core import get_deployed_erc_4626_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.vault.base import WithdrawalDelayType, WithdrawalPeriod

logger = logging.getLogger(__name__)

#: Runtime hash shared by the reviewed Teller beacon proxies.
_TELLER_BEACON_PROXY_RUNTIME_HASH = bytes.fromhex("7634237e0c4d312ff6450301935f8cbf2387e0254fade02eff2e79f449cdb11b")

#: ERC-1967 beacon storage slot used by the reviewed Teller proxy family.
_TELLER_BEACON_SLOT = int.from_bytes(Web3.keccak(text="eip1967.proxy.beacon"), "big") - 1

#: Chain-specific beacon and verified implementation routes for the Teller
#: catalogue. Base also recognises its earlier verified implementation for
#: historical reads.
TELLER_MINIMUM_DEPOSIT_BEACONS: dict[int, tuple[HexAddress, frozenset[HexAddress]]] = {
    1: (
        HexAddress("0x4b07570d370347490a19e34b9add32af0afe497c"),
        frozenset({HexAddress("0x477e59a0cb9027e92e8c1e9b9140fa4f89092eca")}),
    ),
    56: (
        HexAddress("0x645b73af74d14b488ec296a5c0d00270ddd17cd6"),
        frozenset({HexAddress("0xf6e926d7282ba2dc1bd580da36420d2067bec4a3")}),
    ),
    42161: (
        HexAddress("0xcdc318ed513c7ccd908601ec400f4ccc23519a2d"),
        frozenset({HexAddress("0xb9636c8b00a838b8b30502a2dd3bf18aa473ae0c")}),
    ),
    747474: (
        HexAddress("0x8aadb10450dc7e9814ab77bdad8a96f006aebff0"),
        frozenset({HexAddress("0x7848585b707f54ccf7044f8c82cf53f43100dc83")}),
    ),
    8453: (
        HexAddress("0x7848585b707f54ccf7044f8c82cf53f43100dc83"),
        frozenset(
            {
                HexAddress("0xf5d3e8acf964d4b95ec87b2e849a5cee3e62239a"),
                HexAddress("0xd177f4b8e348b4c56c2ac8e03b58e41b79351a7f"),
            }
        ),
    ),
    999: (
        HexAddress("0x0efd3e33ba2ede028e50a3e7f81e084996d161aa"),
        frozenset({HexAddress("0x437b82f48cd7e60742c87f4df45ecf13b6ca935c")}),
    ),
}

#: Raw share supply at which the verified Teller pools permit ordinary deposits.
_TELLER_MINIMUM_ACTIVATED_SUPPLY = 1_000_000


class TellerVault(ERC4626Vault):
    """Teller protocol long-tail lending pool vault.

    Teller's LenderCommitmentGroup_Pool_V2 is an ERC-4626 compliant vault that
    enables pool-style lending on top of Teller's OTC loan infrastructure.

    Lenders deposit principal tokens (e.g. USDC) to earn yield from borrower
    interest payments. Borrowers post specific collateral tokens and agree to
    time-based loan terms. If a loan defaults (expires without repayment),
    the collateral goes to a 24-hour Dutch auction.

    Key characteristics:

    - No deposit/withdrawal fees at the smart contract level
    - Yield comes from borrower interest payments
    - Time-based defaults (not price-based liquidations)
    - Each pool is isolated to specific lending/collateral token pair
    - Uses Uniswap V3 TWAP for collateral pricing

    - Homepage: https://www.teller.org/
    - Documentation: https://docs.teller.org/teller-v2
    - GitHub: https://github.com/teller-protocol/teller-protocol-v2
    - Twitter: https://x.com/useteller
    """

    @cached_property
    def vault_contract(self) -> Contract:
        """Get vault deployment."""
        return get_deployed_erc_4626_contract(
            self.web3,
            self.spec.vault_address,
            abi_fname="teller/LenderCommitmentGroup_Pool_V2.json",
        )

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the activation-gated deposit floor for Teller beacon pools.

        The verified ``LenderCommitmentGroup_Pool_V2.deposit()`` paths on
        `Ethereum <https://etherscan.io/address/0x477e59a0cb9027e92e8c1e9b9140fa4f89092eca#code>`__,
        `Arbitrum <https://arbiscan.io/address/0xb9636c8b00a838b8b30502a2dd3bf18aa473ae0c#code>`__,
        `BNB Chain <https://bscscan.com/address/0xf6e926d7282ba2dc1bd580da36420d2067bec4a3#code>`__,
        `Katana <https://katanascan.com/address/0x7848585b707f54ccf7044f8c82cf53f43100dc83#code>`__,
        `Base <https://basescan.org/address/0xf5d3e8acf964d4b95ec87b2e849a5cee3e62239a#code>`__
        and `HyperEVM <https://hyperevmscan.io/address/0x437b82f48cd7e60742c87f4df45ecf13b6ca935c#code>`__
        reject zero raw assets and permit deposits that round to zero
        shares. Before ``totalSupply()`` reaches 1,000,000 raw shares, the
        owner must make a deposit large enough to activate the pool. The
        earlier verified `Base
        implementation <https://basescan.org/address/0xd177f4b8e348b4c56c2ac8e03b58e41b79351a7f#code>`__
        uses the same rules. Sender authorisation and exact transfer of the
        principal token are separate checks.

        :param block_identifier: Block used for the proxy, beacon, and supply reads.
        :return: Zero for an activated reviewed pool, or ``None`` for an unresolved route.
        """
        route = TELLER_MINIMUM_DEPOSIT_BEACONS.get(self.chain_id)
        if route is None or block_identifier == "pending":
            return None

        block = block_identifier
        if block == "latest":
            block = self.web3.eth.block_number
        elif block in {"safe", "finalized"}:
            block = self.web3.eth.get_block(block)["number"]
        expected_beacon, expected_implementations = route
        proxy_code = self.web3.eth.get_code(self.address, block_identifier=block)
        if Web3.keccak(proxy_code) != _TELLER_BEACON_PROXY_RUNTIME_HASH:
            return None

        beacon_slot = self.web3.eth.get_storage_at(self.address, _TELLER_BEACON_SLOT, block_identifier=block)
        if "0x" + beacon_slot[-20:].hex() != expected_beacon:
            return None

        beacon = get_deployed_contract(self.web3, "lagoon/IBeacon.json", expected_beacon, register_for_tracing=False)
        implementation = beacon.functions.implementation().call(block_identifier=block).lower()
        if implementation not in expected_implementations:
            return None

        total_supply = self.vault_contract.functions.totalSupply().call(block_identifier=block)
        return Decimal(0) if total_supply >= _TELLER_MINIMUM_ACTIVATED_SUPPLY else None

    def has_custom_fees(self) -> bool:
        """Whether this vault has deposit/withdrawal fees.

        Teller pools do not charge deposit/withdrawal fees at the smart
        contract level. Yield comes from borrower interest payments.
        """
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current management fee as a percent.

        Teller does not charge management fees. Yield comes directly from
        borrower interest payments.

        :return:
            0.1 = 10%
        """
        # Generated: Human can add details later if fees are discovered
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Get the current performance fee as a percent.

        Teller pools may have performance fees set by the pool owner.
        This information is not readily available on-chain in the current
        implementation.

        :return:
            0.1 = 10%
        """
        # Generated: Human can add details later if fees are discovered
        return None

    def get_estimated_lock_up(self) -> datetime.timedelta | None:
        """Get estimated lock-up period if any.

        Teller pools may have a withdraw delay time configured by the pool
        owner. This can be read from the withdrawDelayTime() function.
        """
        try:
            delay_seconds = self.vault_contract.functions.withdrawDelayTime().call()
            return datetime.timedelta(seconds=delay_seconds)
        except Exception:
            return None

    def get_withdrawal_period(self) -> WithdrawalPeriod | None:
        """Read Teller's pool-specific withdrawal delay.

        Teller's ``withdrawDelayTime()`` is measured in seconds and applies to
        the request-to-claim flow for the pool.
        See the `Teller V2 documentation <https://docs.teller.org/teller-v2>`__.

        :return:
            Fixed delay, or ``None`` when this deployment lacks the accessor.
        """
        try:
            period = datetime.timedelta(seconds=self.vault_contract.functions.withdrawDelayTime().call())
        except (AttributeError, ValueError):
            return None
        return WithdrawalPeriod(period, period, WithdrawalDelayType.delay)

    def get_link(self, referral: str | None = None) -> str:
        """Get the vault's web UI link.

        Teller vaults can be accessed via the Teller app at their earn page.

        :param referral:
            Optional referral code (not used currently).

        :return:
            Link to the Teller app earn page for this chain.
        """
        chain_id = self.web3.eth.chain_id
        chain_name = get_chain_name(chain_id).lower()
        return f"https://app.teller.org/{chain_name}/earn"
