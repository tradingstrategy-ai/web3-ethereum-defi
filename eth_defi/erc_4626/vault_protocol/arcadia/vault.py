"""Arcadia Finance ERC-4626 lending tranche descriptions.

The `official pools API <https://api.arcadia.finance/redoc>`__ provides tranche
identities and optional narrative. When unavailable, the adapter explains
the strategy using onchain token and vault metadata.
"""

from decimal import Decimal
from functools import cached_property

from eth_typing import BlockIdentifier, HexAddress

from eth_defi.abi import get_deployed_contract
from eth_defi.erc_4626.vault import ERC4626Vault
from eth_defi.erc_4626.vault_protocol.arcadia.description import ArcadiaVaultDescriptions, resolve_arcadia_descriptions
from eth_defi.erc_4626.vault_protocol.arcadia.offchain_metadata import fetch_arcadia_vault_metadata


#: Verified, immutable Base senior tranches from the Arcadia creditor registry.
_BASE_TRANCHES = frozenset(
    HexAddress(address)
    for address in (
        "0x393893caeb06b5c16728bb1e354b6c36942b1382",
        "0xefe32813dba3a783059d50e5358b9e3661218dad",
        "0x9c63a4c499b323a25d389da759c2ac1e385eec92",
    )
)

#: Verified Base wrappers whose deposit paths delegate to reviewed tranches.
_BASE_TRANCHE_WRAPPERS = frozenset(
    HexAddress(address)
    for address in (
        "0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60",
        "0xbc10718571fcb3c3f67800e7c0887e450d2ff398",
        "0x7cc8013e784418dc9771403dd057f55ceb34ba3a",
    )
)


class ArcadiaVault(ERC4626Vault):
    """Arcadia lending tranche with provider or generated narrative copy.

    The protocol feature selects this adapter for descriptions and
    denomination-token minimums. Transaction construction uses the inherited
    ERC-4626 manager.
    """

    @cached_property
    def arcadia_descriptions(self) -> ArcadiaVaultDescriptions:
        """Resolve both descriptions from one shared metadata lookup.

        Description generation also works when the API is unavailable or the
        tranche is absent from its catalogue.

        :return: Provider narrative or deterministic fallback descriptions.
        """
        metadata = fetch_arcadia_vault_metadata(self.chain_id, self.vault_address)
        token = self.denomination_token
        return resolve_arcadia_descriptions(
            chain_id=self.chain_id,
            vault_name=self.name,
            asset_symbol=token.symbol if token else None,
            metadata=metadata,
        )

    @property
    def description(self) -> str:
        """Full lending-strategy narrative for the existing scanner export."""
        return self.arcadia_descriptions.description

    @property
    def short_description(self) -> str:
        """Compact lending-strategy summary for vault listings."""
        return self.arcadia_descriptions.short_description

    def fetch_minimum_deposit(self, block_identifier: BlockIdentifier = "latest") -> Decimal | None:
        """Read the smallest deposit that produces one raw Arcadia tranche share.

        `Tranche.deposit() <https://github.com/arcadia-finance/lending-v2/blob/v2.0.0/src/Tranche.sol>`__
        rejects amounts for which ``previewDepositAndSync()`` rounds to zero.
        ``previewMintAndSync(1)`` performs the inverse with ceiling rounding
        after syncing interest, so use it in a read-only RPC simulation.
        `TrancheWrapper.deposit() <https://github.com/arcadia-finance/lending-v2/blob/v2.0.1/src/periphery/tranche-wrapper/TrancheWrapper.sol>`__
        deposits through the underlying tranche and mints the same shares.
        The `Arcadia creditor registry <https://docs.arcadia.finance/developers/contract-addresses/creditors>`__
        identifies the reviewed Base deployments.

        :param block_identifier: Block at which both the tranche and its rate are read.
        :return: Decimal denomination-token amount, or None outside the reviewed scope.
        """
        if self.chain_id != 8453:
            return None
        address = self.vault_address.lower()
        if address not in _BASE_TRANCHES and address not in _BASE_TRANCHE_WRAPPERS:
            return None
        block = self.web3.eth.block_number if block_identifier == "latest" else block_identifier
        if address in _BASE_TRANCHE_WRAPPERS:
            wrapper = get_deployed_contract(self.web3, "arcadia/TrancheWrapper.json", self.address)
            address = wrapper.functions.TRANCHE().call(block_identifier=block).lower()
            if address not in _BASE_TRANCHES:
                return None
        tranche = get_deployed_contract(self.web3, "arcadia/Tranche.json", address)
        raw_minimum = tranche.functions.previewMintAndSync(1).call(block_identifier=block)
        denomination = self.denomination_token
        return denomination.convert_to_decimals(raw_minimum) if denomination else None
