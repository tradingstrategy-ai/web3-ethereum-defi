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


#: Verified WETH and USDC senior tranches deployed on Base, Optimism and Unichain.
_WETH_USDC_TRANCHES = frozenset(
    HexAddress(address)
    for address in (
        "0x393893caeb06b5c16728bb1e354b6c36942b1382",
        "0xefe32813dba3a783059d50e5358b9e3661218dad",
    )
)

#: Verified Base cbBTC senior tranche, the only reviewed cbBTC deployment.
_BASE_CBBTC_TRANCHES = frozenset({HexAddress("0x9c63a4c499b323a25d389da759c2ac1e385eec92")})

#: Verified wrappers whose deposit paths delegate to the corresponding tranches.
_WETH_USDC_TRANCHE_WRAPPERS = frozenset(
    HexAddress(address)
    for address in (
        "0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60",
        "0xbc10718571fcb3c3f67800e7c0887e450d2ff398",
    )
)
_BASE_CBBTC_TRANCHE_WRAPPERS = frozenset({HexAddress("0x7cc8013e784418dc9771403dd057f55ceb34ba3a")})

#: Verified Robinhood Chain USDG senior tranche and wrapper.
_ROBINHOOD_USDG_TRANCHES = frozenset({HexAddress("0xa5e1e1f92a244f192943899eb5810e2bab372ea4")})
_ROBINHOOD_USDG_TRANCHE_WRAPPERS = frozenset({HexAddress("0x490d997d69ed770cc510ff4a080416bb563b979b")})

#: The verified WETH tranche and wrapper are deployed on Robinhood as well.
_ROBINHOOD_WETH_TRANCHES = frozenset({HexAddress("0x393893caeb06b5c16728bb1e354b6c36942b1382")})
_ROBINHOOD_WETH_TRANCHE_WRAPPERS = frozenset({HexAddress("0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60")})

#: Verified direct tranches grouped by chain.
_TRANCHES_BY_CHAIN = {
    10: _WETH_USDC_TRANCHES,
    130: _WETH_USDC_TRANCHES,
    8453: _WETH_USDC_TRANCHES | _BASE_CBBTC_TRANCHES,
    4663: _ROBINHOOD_WETH_TRANCHES | _ROBINHOOD_USDG_TRANCHES,
}
#: Verified wrappers grouped by chain.
_TRANCHE_WRAPPERS_BY_CHAIN = {
    10: _WETH_USDC_TRANCHE_WRAPPERS,
    130: _WETH_USDC_TRANCHE_WRAPPERS,
    8453: _WETH_USDC_TRANCHE_WRAPPERS | _BASE_CBBTC_TRANCHE_WRAPPERS,
    4663: _ROBINHOOD_WETH_TRANCHE_WRAPPERS | _ROBINHOOD_USDG_TRANCHE_WRAPPERS,
}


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

        The verified Base `Tranche <https://sourcify.dev/server/v2/contract/8453/0x393893caeb06b5c16728bb1e354b6c36942b1382?fields=all>`__
        and `TrancheWrapper <https://sourcify.dev/server/v2/contract/8453/0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60?fields=all>`__
        deployments are non-proxy instances of Arcadia's
        `Tranche.sol v2.0.0 <https://github.com/arcadia-finance/lending-v2/blob/v2.0.0/src/Tranche.sol>`__
        and `TrancheWrapper.sol v2.0.1 <https://github.com/arcadia-finance/lending-v2/blob/v2.0.1/src/periphery/tranche-wrapper/TrancheWrapper.sol>`__.
        ``Tranche.deposit()`` rejects an asset amount when
        ``previewDepositAndSync(assets)`` rounds down to zero shares.
        ``previewMintAndSync(1)`` applies ceiling rounding to the same synced
        asset/share ratio, so its result is that check's minimum raw asset
        amount. Direct and wrapped deposits use the tranche's underlying ERC-20
        denomination. The wrapper transfers that token, calls the underlying
        tranche's ``deposit()``, and mints its returned share count.
        The delegated `LendingPool.depositInLendingPool() <https://github.com/arcadia-finance/lending-v2/blob/v2.0.0/src/LendingPool.sol>`__
        applies tranche admission and asset-transfer checks. The simulated
        preview uses the same once-per-block interest sync as a deposit.
        Sourcify also verifies the Base `cbBTC tranche <https://sourcify.dev/server/v2/contract/8453/0x9c63a4c499b323a25d389da759c2ac1e385eec92?fields=all>`__
        and `wrapper <https://sourcify.dev/server/v2/contract/8453/0x7cc8013e784418dc9771403dd057f55ceb34ba3a?fields=all>`__,
        the Optimism `WETH tranche <https://sourcify.dev/server/v2/contract/10/0x393893caeb06b5c16728bb1e354b6c36942b1382?fields=all>`__
        and `wrapper <https://sourcify.dev/server/v2/contract/10/0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60?fields=all>`__,
        and the Unichain `WETH tranche <https://sourcify.dev/server/v2/contract/130/0x393893caeb06b5c16728bb1e354b6c36942b1382?fields=all>`__
        and `wrapper <https://sourcify.dev/server/v2/contract/130/0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60?fields=all>`__
        as instances of the same source families.
        Sourcify also verifies the Robinhood `WETH tranche <https://sourcify.dev/server/v2/contract/4663/0x393893caeb06b5c16728bb1e354b6c36942b1382?fields=all>`__,
        `USDG tranche <https://sourcify.dev/server/v2/contract/4663/0xa5e1e1f92a244f192943899eb5810e2bab372ea4?fields=all>`__,
        and their `WETH wrapper <https://sourcify.dev/server/v2/contract/4663/0xd82bfa27d49e5a394ba371b293dae65e9b7a8c60?fields=all>`__
        and `USDG wrapper <https://sourcify.dev/server/v2/contract/4663/0x490d997d69ed770cc510ff4a080416bb563b979b?fields=all>`__
        as direct deployments of the same source families. The
        `creditor registry <https://docs.arcadia.finance/developers/contract-addresses/creditors>`__
        lists WETH and USDC on Base, Optimism and Unichain, Base cbBTC, and
        Robinhood WETH and USDG. Each configured address is restricted to that
        registry scope.

        :param block_identifier: Block at which the tranche and its rate are read.
        :return: Decimal denomination-token amount, or None outside this verified scope.
        """
        address = self.vault_address.lower()
        tranches = _TRANCHES_BY_CHAIN.get(self.chain_id)
        wrappers = _TRANCHE_WRAPPERS_BY_CHAIN.get(self.chain_id)
        if tranches is None or wrappers is None or (address not in tranches and address not in wrappers):
            return None
        block = block_identifier if isinstance(block_identifier, int) else self.web3.eth.get_block(block_identifier)["number"]
        if not self.web3.eth.get_code(self.address, block_identifier=block):
            return None
        if address in wrappers:
            wrapper = get_deployed_contract(self.web3, "arcadia/TrancheWrapper.json", self.address)
            address = wrapper.functions.TRANCHE().call(block_identifier=block).lower()
            if address not in tranches:
                return None
        tranche = get_deployed_contract(self.web3, "arcadia/Tranche.json", address)
        raw_minimum = tranche.functions.previewMintAndSync(1).call(block_identifier=block)
        denomination = self.denomination_token
        if denomination is None or tranche.functions.asset().call(block_identifier=block) != denomination.address:
            return None
        return denomination.convert_to_decimals(raw_minimum)
