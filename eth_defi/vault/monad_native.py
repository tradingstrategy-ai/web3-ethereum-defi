"""Price publication gate for the reviewed Monad native-denomination repair.

The scanner, cleaner and JSON exporter share this address policy so a live
scan can recover without exposing legacy base-unit prices. See
`issue #1915 <https://github.com/tradingstrategy-ai/web3-ethereum-defi/issues/1915>`__
for the audited vaults and evidence.
"""

from pathlib import Path

from eth_defi.vault.base import VaultSpec
from eth_defi.vault.publication_state import read_publication_state

#: aprMON and official shMON release together after the numbered migrations.
MONAD_NATIVE_REPAIR_VAULTS = (
    VaultSpec(143, "0x0c65a0bc65a5d819235b71f554d210d3f80e0852"),
    VaultSpec(143, "0x1b68626dca36c7fe922fd2d55e4f631d962de19c"),
)
#: The other ShMonad-labelled proxy has zero share supply and an implausible conversion.
MONAD_UNVERIFIED_NATIVE_VAULT = VaultSpec(143, "0x1ce060d47a0fd08b0869748fd7eccf151f4ec5d1")
#: Published by the numbered backfill only after both reviewed histories validate.
MONAD_NATIVE_RELEASE_FILE = "monad-native-price-release.json"


def monad_native_price_holds(data_dir: Path) -> frozenset[VaultSpec]:
    """Resolve temporarily held prices and the permanent reviewed exclusion.

    Keep the raw history intact while other Monad vaults advance. An absent
    or malformed release receipt leaves both repaired targets on hold.
    The unverified deployment cannot be released by the receipt.

    :param data_dir: Scanner pipeline directory containing the repair receipt.
    :return: Chain-scoped identities withheld from live prices and exports.
    """
    # The receipt is written after the scoped backfill validates both vaults.
    # Absence or a mismatched release list keeps the original hold active.
    state = read_publication_state(data_dir / MONAD_NATIVE_RELEASE_FILE)
    reviewed = [spec.as_string_id() for spec in MONAD_NATIVE_REPAIR_VAULTS]
    if state.get("version") == 1 and state.get("released") == reviewed:
        # A successful unit repair says nothing about the economics of the
        # third proxy. Keep it excluded until a separate review establishes
        # its deployment identity and validates its onchain valuations.
        return frozenset({MONAD_UNVERIFIED_NATIVE_VAULT})
    return frozenset((*MONAD_NATIVE_REPAIR_VAULTS, MONAD_UNVERIFIED_NATIVE_VAULT))
