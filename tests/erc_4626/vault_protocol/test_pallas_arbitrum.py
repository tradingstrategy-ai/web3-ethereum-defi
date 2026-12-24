"""Pallas Arbitrum vault characterisation test.

The Arbitrum Pallas vaults were deployed after the canonical Arbitrum fork
block in :mod:`eth_defi.testing.fork_blocks`, so this module pins its own
block. It stays separate from the HyperEVM tests so its fork and xdist group
are not shared with unrelated tests.
"""

import os
from decimal import Decimal

import pytest
from web3 import Web3

from eth_defi.erc_4626.classification import create_vault_instance_autodetect
from eth_defi.erc_4626.core import ERC4626Feature
from eth_defi.erc_4626.vault_protocol.pallas.constants import PALLAS_BASIS_FUNDING_VAULT
from eth_defi.erc_4626.vault_protocol.pallas.vault import PallasVault
from eth_defi.testing.anvil_fork_pool import AnvilForkPool
from eth_defi.vault.fee import HighWaterMark, VaultFeeMode
from eth_defi.vault.risk import VaultTechnicalRisk

JSON_RPC_ARBITRUM = os.environ.get("JSON_RPC_ARBITRUM")

#: First Arbitrum block of 4 December 2026, after the Basis & Funding deployment at block 515,742,013.
PALLAS_ARBITRUM_FORK_BLOCK = 530_000_000

pytestmark = [
    pytest.mark.skipif(JSON_RPC_ARBITRUM is None, reason="JSON_RPC_ARBITRUM needed to run this test"),
    # One group for this module's own fork block.
    pytest.mark.xdist_group("fork:arbitrum:pallas"),
]


@pytest.fixture(scope="module")
def web3(anvil_fork_pool: AnvilForkPool) -> Web3:
    """Return Web3 backed by a read-only Arbitrum fork after the Pallas deployment.

    :param anvil_fork_pool:
        Session-scoped shared Anvil fork registry.
    :return:
        Web3 client connected to the fixed Arbitrum fork.
    """
    return anvil_fork_pool.get_web3(JSON_RPC_ARBITRUM, PALLAS_ARBITRUM_FORK_BLOCK)


def test_pallas_basis_funding_fees(web3: Web3) -> None:
    """Read the Basis & Funding vault and its fees through the Pallas adapter.

    This vault showed as an unknown protocol with no fees before its address
    was listed. The newer Arbitrum implementation must still answer the fee
    getters the adapter reads: 150 and 1,700 basis points, accrued by minting
    shares above one high-water mark shared by all holders.

    :param web3:
        Web3 client connected to the fixed Arbitrum fork.
    :return:
        ``None``. Assertions validate classification and fee data.
    """
    vault = create_vault_instance_autodetect(web3, vault_address=PALLAS_BASIS_FUNDING_VAULT)

    assert isinstance(vault, PallasVault)
    assert vault.features == {ERC4626Feature.pallas_like}
    assert vault.get_protocol_name() == "Pallas"
    assert vault.name == "Pallas Basis & Funding"
    assert vault.denomination_token.symbol == "USDC"
    assert vault.fetch_total_assets(PALLAS_ARBITRUM_FORK_BLOCK) == Decimal("225794.484649")

    fees = vault.get_fee_data(PALLAS_ARBITRUM_FORK_BLOCK)
    assert fees.fee_mode is VaultFeeMode.internalised_minting
    assert fees.management == pytest.approx(0.015)
    assert fees.performance == pytest.approx(0.17)
    assert fees.deposit == 0
    assert fees.withdraw == 0
    assert vault.get_high_water_mark() is HighWaterMark.vault_shared
    assert vault.get_risk() is VaultTechnicalRisk.severe
    assert vault.get_link() == "https://app.pallas.fund/vault/basis-funding"
    assert vault.description.startswith("#### Vault's trading strategy\n\n")
    assert vault.short_description.startswith("Algorithmic, delta-neutral cross-venue basis and funding arbitrage")
