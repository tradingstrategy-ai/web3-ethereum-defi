"""Reviewed AlphaPrimer deployment constants."""

from eth_typing import HexAddress

#: Arbitrum One chain id.
ALPHAPRIMER_CHAIN_ID = 42161

#: AlphaPrimer USDC Vault (``apUSDC``), the protocol's only deployment.
#:
#: https://arbiscan.io/address/0x87Ef5c25203886b1026ad907E7f84fBAABdF1fa9
ALPHAPRIMER_VAULT_ADDRESS = HexAddress("0x87ef5c25203886b1026ad907e7f84fbaabdf1fa9")

#: Reviewed version 3.5.2 implementation behind the ERC-1967 proxy.
#:
#: https://arbiscan.io/address/0x4e2DC401A2c825bDE8e8352De7b068d6fa7758c2#code
ALPHAPRIMER_REVIEWED_IMPLEMENTATION = HexAddress("0x4e2dc401a2c825bde8e8352de7b068d6fa7758c2")
