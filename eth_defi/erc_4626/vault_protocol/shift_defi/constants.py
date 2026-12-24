"""Reviewed Shift DeFi Vault V1 deployment."""

import datetime

from eth_typing import HexAddress

#: Ethereum hosts the share token and user settlement for Liquid USDC.
SHIFT_DEFI_CHAIN_ID = 1

#: Liquid USDC proxy from https://docs.shiftdefi.com/security/deployments.
SHIFT_DEFI_VAULT_ADDRESS = HexAddress("0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3")

#: Reviewed Vault V1 implementation, including its public deposit entry point.
SHIFT_DEFI_IMPLEMENTATION = HexAddress("0x2ca2c32cf096c9fc4b07bf54398dbfa14258a318")

#: Proxy deployment block and corresponding naive UTC timestamp.
SHIFT_DEFI_DEPLOYMENT_BLOCK = 25_532_544
SHIFT_DEFI_DEPLOYED_AT = datetime.datetime(2026, 7, 14, 18, 1, 59, tzinfo=datetime.UTC).replace(tzinfo=None)

#: First funded DepositBatchProcessingFinished event, confirmed via Hypersync.
SHIFT_DEFI_FIRST_SETTLEMENT_BLOCK = 25_644_881

#: Explicit lead for discovery because Vault V1 uses custom batch events.
# Institutional Private stays outside discovery because it has no usable public share-price series.
SHIFT_DEFI_HARDCODED_LEADS = ((SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS, SHIFT_DEFI_DEPLOYMENT_BLOCK, SHIFT_DEFI_DEPLOYED_AT),)

#: Public Liquid USDC product page.
SHIFT_DEFI_APP_URL = f"https://app.shiftdefi.com/vault/{SHIFT_DEFI_CHAIN_ID}/{SHIFT_DEFI_VAULT_ADDRESS}"

#: Institutional Private's portfolio account. Used only to remove draft catalogue data.
SHIFT_DEFI_PRIVATE_ADDRESS = HexAddress("0x8fcc3aac6b16dc821b7e4a2841b2db3a9c999b4c")
