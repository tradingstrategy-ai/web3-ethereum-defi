"""Superform vault support."""

from decimal import Decimal

from eth_typing import BlockIdentifier, HexAddress
from web3 import Web3

from eth_defi.erc_4626.vault import ERC4626Vault

#: Verified runtime hashes of the WETH and two USDC MetaVaults on Base.
SUPERFORM_BASE_METAVAULT_CODE_HASHES: dict[HexAddress, bytes] = {
    HexAddress("0x84d7549557f0fb69efbd1229d8e2f350b483c09b"): bytes.fromhex("ab9366860d601412af9c5acc6f38f415b500f28f2cb4fe9726d951877237300b"),
    HexAddress("0x3a3c8fef7e0f5df9ce2dca6261dabe195d5b42a3"): bytes.fromhex("4dfb9136174bd6732d0ac6aa08681a68525fe23ff684850f001e19763f5bffb8"),
    HexAddress("0x7a63e8fc1d0a5e9be52f05817e8c49d9e2d6efae"): bytes.fromhex("abfe4ce61c78f34c09192ccdbfbeb8476da509e36179154d97bd92b87ec2bc40"),
}


class SuperformVault(ERC4626Vault):
    """Superform vaults.

    SuperVaults offer a simple way to get the best yields onchain without needing to check rates or rebalance your portfolio.

    Interest is primarily generated through fixed-rate and variable-rate onchain lending products, but it can be generated in other ways. It is important to research every opportunity before making a deposit to ensure you are making an informed decision. To view more details about any given strategy, select it to view the vault detail page.

    - See vaults here https://app.superform.xyz/
    - `Github <https://github.com/superform-xyz/v2-core>`__
    - `X <https://app.superform.xyz/>`
    """

    def get_performance_fee(self, block_identifier: BlockIdentifier) -> float | None:
        """TODO: Unsure"""
        return 0

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Return the amount floor for the three source-verified Base MetaVaults.

        The verified `WETH MetaVault <https://basescan.org/address/0x84d7549557f0fb69efbd1229d8e2f350b483c09b#code>`__,
        `USDC MetaVault <https://basescan.org/address/0x3a3c8fef7e0f5df9ce2dca6261dabe195d5b42a3#code>`__
        and `second USDC MetaVault <https://basescan.org/address/0x7a63e8fc1d0a5e9be52f05817e8c49d9e2d6efae#code>`__
        implement ``requestDeposit()`` directly. Their ERC-7540 request
        transfers positive assets and fulfils immediately with floor-rounded
        shares. It permits a request that rounds down to zero shares.

        Other routes use the parent accessor, including its reviewed Arbitrum
        static aToken. Static wrappers with unresolved lending routes return
        ``None``.

        :param block_identifier: Block at which to check the deployed runtime code.
        :return: Decimal denomination-token minimum, or ``None`` for an unreviewed route or code hash.
        """
        expected_hash = SUPERFORM_BASE_METAVAULT_CODE_HASHES.get(self.vault_address_checksumless)
        if self.chain_id != 8453 or expected_hash is None:
            return super().fetch_minimum_deposit(block_identifier)

        runtime = self.web3.eth.get_code(self.address, block_identifier=block_identifier)
        return Decimal(0) if Web3.keccak(runtime) == expected_hash else None

    def get_link(self, referral: str | None = None) -> str:
        return f"https://app.superform.xyz/vault/{self.chain_id}_{self.vault_address_checksumless}"
