"""Tests for the cached Axis StakedUSDx metadata migration."""

from eth_defi.erc_4626.vault_protocol.axis.constants import AXIS_NOTES_BY_CHAIN
from eth_defi.vault.flag import get_notes


def test_axis_deployment_notes_are_available_to_every_rescan() -> None:
    """Expose the correct deployment-specific redemption note on every rescan."""
    assert all(get_notes(address, chain_id=chain_id, protocol_name="Axis") == note for (chain_id, address), note in AXIS_NOTES_BY_CHAIN.items())
