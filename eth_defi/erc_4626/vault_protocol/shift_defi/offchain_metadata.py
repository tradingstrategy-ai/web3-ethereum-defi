"""Reviewed first-stage catalogue metadata for Shift DeFi."""

from eth_typing import HexAddress

from eth_defi.erc_4626.vault_protocol.shift_defi.constants import SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS
from eth_defi.vault.handwritten_metadata import HandwrittenVaultMetadata

#: Liquid USDC descriptions, maintained independently of its onchain price reader.
_METADATA = {
    (SHIFT_DEFI_CHAIN_ID, SHIFT_DEFI_VAULT_ADDRESS): HandwrittenVaultMetadata(
        name="Liquid USDC",
        short_description="Liquid USDC earns borrower interest, trading fees and rewards from stablecoin strategies on Ethereum and Base.",
        description=(
            "#### Vault's trading strategy\n\n"
            "Liquid USDC earns borrower interest by lending PYUSD and RLUSD on [Morpho](https://morpho.org/) on Ethereum and USDC on Morpho on Base. "
            "The vault earns trading fees by supplying RLUSD and USDC to a [Curve](https://www.curve.finance/) pool on Ethereum. "
            "The [portfolio](https://api.shiftdefi.com/vault-service/vault/1/0x1d71c888961c4600cf0e31f6196b4da7fe72e4b3) can also earn token rewards.\n\n"
            "Shift DeFi's [Strategy Council](https://docs.shiftdefi.com/user-docs/governance-and-institutional-controls/the-strategy-council) approves new strategies and sets allocation limits. "
            "Shift DeFi can [move funds between strategies](https://docs.shiftdefi.com/user-docs/get-started/understanding-portfolio-reshuffling) when yields, risk ratings or position weights change.\n\n"
            "#### Withdrawals and risks\n\n"
            "Deposits and [withdrawals](https://docs.shiftdefi.com/user-docs/invest-with-confidence/the-platform/how-withdrawals-work) settle in batches. "
            "Withdrawals can take longer when the operator must exit positions, swap assets or move funds back to Ethereum. "
            "A stablecoin losing its dollar peg can reduce the value of the portfolio."
        ),
        link="",
    ),
}


def get_shift_defi_metadata(chain_id: int, address: HexAddress) -> HandwrittenVaultMetadata | None:
    """Return local catalogue text for a reviewed deployment.

    :param chain_id: EVM chain identifier.
    :param address: Vault proxy address.
    :return: Handwritten metadata, or None for an unreviewed deployment.
    """
    return _METADATA.get((chain_id, address.lower()))
