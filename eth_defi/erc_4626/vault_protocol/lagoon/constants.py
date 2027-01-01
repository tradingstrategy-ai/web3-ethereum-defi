"""Reviewed address constants for Lagoon vault integrations."""

from eth_typing import HexAddress

#: Operator sites that identify the exact Lagoon deployment independently of
#: its inclusion in Lagoon's public catalogue.
LAGOON_VERIFIED_OPERATOR_SITES: dict[tuple[int, HexAddress], str] = {
    # Regime Vault links this Base address on BaseScan and in the Lagoon app.
    (8453, HexAddress("0x87b433543660001cf64ad50afc51cc2a27e73e1d")): "https://regimevault.com",
}

#: Canonical Lagoon label, used by the manual flag and risk tables.
LAGOON_PROTOCOL_NAME = "Lagoon Finance"

#: Protocol labels of stored Lagoon rows. Older rows use the short form.
LAGOON_PROTOCOL_NAMES: frozenset[str] = frozenset({LAGOON_PROTOCOL_NAME, "Lagoon"})

#: Public note for a vault its curator has hidden from Lagoon's app.
LAGOON_HIDDEN_NOTE = "Not shown in the [Lagoon app](https://app.lagoon.finance/). Confirm who manages the vault and who it is intended for before depositing."

#: Public note for a Lagoon contract that Lagoon has no record of.
LAGOON_NOT_FOUND_NOTE = "Uses Lagoon's contracts, but the [Lagoon app](https://app.lagoon.finance/) has no record of it. Confirm who manages the vault before depositing."

#: Public note for a paused vault. Pausing blocks deposit and redemption
#: requests, claims and share transfers in every Lagoon version reviewed, from
#: v0.2.0 to v1.0.0: https://github.com/hopperlabsxyz/lagoon-v0
LAGOON_PAUSED_NOTE = "**Deposits, withdrawals and share transfers are paused.**"

#: Deposit reason while the owner winds the vault down. New deposit and
#: redemption requests are refused.
LAGOON_CLOSING_REASON = "Vault closing"

#: Deposit reason after the final settlement. Holders can still withdraw at the
#: final share price.
LAGOON_CLOSED_REASON = "Vault closed permanently"

#: Kamui's three permissioned Ethereum Lagoon vaults.
#:
#: These vaults are absent from Lagoon's paginated public catalogue and their
#: asynchronous capital flows do not emit the canonical vault-local ``Deposit``
#: events used by the generic activity gate. Keeping the addresses in one
#: chain-aware set ensures listing approval and activity-filter exemptions
#: cannot drift apart.
KAMUI_LAGOON_VAULTS: frozenset[tuple[int, HexAddress]] = frozenset(
    {
        #: Stable Vault.
        (1, HexAddress("0xcda323c2df692d989b24ba51d0acca924cf9a344")),
        #: Balanced Vault.
        (1, HexAddress("0xa5ae405242f42c47996a0c6857ff10a77f9bdee6")),
        #: Boosted Vault.
        (1, HexAddress("0x9e0db8f43bb91e2148b0db920e21370525cf3aab")),
    }
)


def is_kamui_lagoon_vault(chain_id: int, vault_address: HexAddress | str) -> bool:
    """Check whether an address is one of Kamui's reviewed Lagoon vaults.

    The match includes the chain ID and normalises checksum casing. This keeps
    address-scoped scanner exceptions from applying to an unrelated deployment
    that reuses the same address on another chain.

    :param chain_id:
        EVM chain ID of the Lagoon deployment.

    :param vault_address:
        Vault contract address in any checksum casing.

    :return:
        ``True`` only for a reviewed Kamui chain-address pair.
    """

    return (chain_id, HexAddress(vault_address.lower())) in KAMUI_LAGOON_VAULTS
