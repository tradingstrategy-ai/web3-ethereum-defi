"""Secured Finance vault support."""

import logging
from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.abi import fetch_eip1967_implementation, get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault

logger = logging.getLogger(__name__)


#: JPYC lender vault on Ethereum.
SECURED_FINANCE_JPYC_LENDER_VAULT_ADDRESS: HexAddress = "0x6f6046e59501e484152d46045ba5eecf1cab8935"

#: Verified strategy bytecode, including its immutable strategy and module addresses.
_SECURED_FINANCE_STRATEGY_RUNTIME_HASH = bytes.fromhex("a99b0bc133afcba763282b7912660ae077d7f31a969a71790a267aa1cf356cb7")

#: TokenVault for the JPYC deposit.
_SECURED_FINANCE_TOKEN_VAULT_PROXY = HexAddress("0xb74749b2213916b1da3b869e41c7c57f1db69393")

#: LendingMarketController that places the strategy's lending orders.
_SECURED_FINANCE_CONTROLLER_PROXY = HexAddress("0x35e9d8e0223a75e51a67aa731127c91ea0779fe2")

#: JPYC LendingMarket that fills the orders.
_SECURED_FINANCE_MARKET_PROXY = HexAddress("0xc4dbd1702a0a12c6c1e58a76cfd8b044ffb0a275")

#: Reviewed implementation tuples in TokenVault, controller and market order.
_SECURED_FINANCE_REVIEWED_IMPLEMENTATIONS = frozenset(
    {
        # Ethereum block 25,598,869.
        (
            "0x4675b1573c528c4d5b4fe60e647810e4cf3135d4",
            "0x60ccbf7e864df8c7223216baca4149a8190e5fc7",
            "0xd06dd40ba7c2cff3a6aa2f59c55d249aca57e521",
        ),
        # Ethereum block 26,540,706.
        (
            "0xddea7c419e9102c92b0a947e3e0202f7d560f1ca",
            "0xe79e831dd9ed1b5fd51261f53ebbcbd30b84a3b2",
            "0x9267f8b7d2f4c1536769f5b5274553f9ede72b3c",
        ),
    }
)


class SecuredFinanceVault(ERC4626Vault):
    """Secured Finance vault support.

    Secured Finance offers fixed-rate lending markets and lender vaults.

    - Homepage: https://secured.finance/
    - App: https://vaults.secured.finance/
    - Example vault: https://etherscan.io/address/0x6f6046e59501e484152d46045ba5eecf1cab8935#code
    """

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the positive-share deposit floor for the reviewed JPYC strategy.

        The `JPYC strategy
        <https://etherscan.io/address/0x6f6046e59501e484152d46045ba5eecf1cab8935#code>`__
        delegates to the `Yearn TokenizedStrategy
        <https://etherscan.io/address/0xd377919fa87120584b21279a491f82d5265a139c#code>`__,
        which rejects deposits that round down to zero shares.
        ``previewMint(1)`` rounds up to the JPYC cost of one raw share. The
        reviewed `TokenVault
        <https://etherscan.io/address/0xddea7c419e9102c92b0a947e3e0202f7d560f1ca#code>`__
        accepts positive amounts, and the `controller
        <https://etherscan.io/address/0xe79e831dd9ed1b5fd51261f53ebbcbd30b84a3b2#code>`__
        uses ordinary orders. The `LendingMarket implementation
        <https://etherscan.io/address/0x9267f8b7d2f4c1536769f5b5274553f9ede72b3c#code>`__
        checks its configurable floor on pre-orders only. Both reviewed
        versions of these modules follow the same deposit amount rules.

        :param block_identifier: Block used for the runtime, proxy and share-price reads.
        :return: Minimum JPYC amount in denomination-token units, or ``None`` outside the reviewed scope.
        """
        if self.chain_id != 1 or self.vault_address_checksumless != SECURED_FINANCE_JPYC_LENDER_VAULT_ADDRESS or block_identifier == "pending":
            return None

        # Resolve ``latest`` once so the code, proxy implementations and share
        # conversion all describe the same chain state.
        block = block_identifier
        if block == "latest":
            block = self.web3.eth.block_number
        elif block in {"safe", "finalized"}:
            block = self.web3.eth.get_block(block)["number"]
        runtime = self.web3.eth.get_code(self.address, block_identifier=block)
        if Web3.keccak(runtime) != _SECURED_FINANCE_STRATEGY_RUNTIME_HASH:
            return None

        market_proxy = get_deployed_contract(self.web3, "secured_finance/LendingMarketBeaconProxy.json", _SECURED_FINANCE_MARKET_PROXY)
        implementations = (
            fetch_eip1967_implementation(self.web3, _SECURED_FINANCE_TOKEN_VAULT_PROXY, block),
            fetch_eip1967_implementation(self.web3, _SECURED_FINANCE_CONTROLLER_PROXY, block),
            market_proxy.functions.implementation().call(block_identifier=block).lower(),
        )
        if implementations not in _SECURED_FINANCE_REVIEWED_IMPLEMENTATIONS:
            return None

        denomination = self.denomination_token
        if denomination is None:
            return None
        raw_minimum = self.vault_contract.functions.previewMint(1).call(block_identifier=block)
        return denomination.convert_to_decimals(raw_minimum) if raw_minimum > 0 else None

    def has_custom_fees(self) -> bool:
        """Fee model is not yet mapped for this protocol."""
        return False

    def get_management_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Management fee is not yet mapped for this protocol."""
        return None

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """Performance fee is not yet mapped for this protocol."""
        return None

    def get_link(self, referral: str | None = None) -> str:
        """Get link to the Secured Finance vault app."""
        return "https://vaults.secured.finance/"
